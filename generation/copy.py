"""
Stage 4's copywriter: a BOUNDED function that returns publishable words.

Why this is a function and not an agent
----------------------------------------
CLAUDE.md's cost rule is explicit: stages 3-5 run several times a week per
channel and must be deterministic workflows calling specialists as bounded
functions, never open-ended deliberation per post. One post is one call here --
one prompt in, one schema-validated object out, no tool loop, no turn budget to
overrun. `orchestrator.agent_stage.run_structured_call` is the seam that makes
that literally true: it takes a prompt and a schema and it cannot do anything
else. Getting this wrong is the difference between cost scaling with post volume
and cost scaling with post volume x 15.

What is machine-generated and what is not
------------------------------------------
The MODEL writes the hook, the body, the CTA and the hashtags. It does NOT get
the last word on any of them:

  * the schema decides what shape counts as an answer (REQ-030 -- a response
    that fails validation is dead-lettered, never crashed on and never
    half-used);
  * `generation/compliance.check_caption` decides whether the words may be
    stored at all, against the binding asset record rather than against
    anything restated here;
  * the AI disclosure is INJECTED structurally, not requested. D-49 puts
    Facebook's disclosure in the caption and `publish/guard.py` refuses a
    publish whose caption lacks it. Asking a model to remember a legal
    obligation on every call, forever, is a control with a known failure rate;
    appending a constant is a control with none. The prompt still states the
    requirement, because a model that writes its own disclosure produces a
    better sentence than one bolted on -- but the append runs either way and is
    idempotent, so "the model remembered" and "the model forgot" produce the
    same compliant output.

The caption IS the published string
------------------------------------
`CopySet.caption` returned from `generate_copy` is the exact text a publisher
sends: body, disclosure, attribution link (where the channel policy allows one),
then hashtags. It is assembled once, judged once, and stored once. `hashtags`
survives as a separate field because Stage 6 tags attributes with it, NOT
because anything is expected to re-append it -- doing that would put a second
copy of the published string in the system, and this project has paid three
times for exactly that shape of defect.

Why compliance failure is a dead end and not a retry
-----------------------------------------------------
A DENY verdict means the model wrote something the asset record forbids. Looping
until it stops is a retry loop against a compliance control with a budget
attached, and its terminal state is "the wording that finally slipped past the
regex". So a non-PASS verdict raises `CopyRefused` with the verdict attached and
the event already written. An operator sees what was blocked and why; nothing
retries automatically.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, Callable, Sequence

from pydantic import BaseModel, Field, ValidationError

from config import settings
from db.spend_guard import check_spend_cap
from agents.roster import spec_for
from generation import compliance

#: `cost_ledger.agent_role` for every row this module writes. Declared BEFORE
#: `COPY_MODEL` because the model is now read off it.
AGENT_ROLE = "copywriter"

#: READ OFF THE ROSTER, not named here (operator model change, 2026-09-11).
#:
#: This was the literal `"claude-sonnet-5"`, on the reasoning that a model a
#: caller can override drifts one call site at a time. True, and the literal was
#: the drift: `agents/roster.py` assigns the copywriter a tier, this module made
#: the copywriter's actual calls, and nothing connected them. When the operator
#: moved every agent to Opus, the roster said Opus while every caption in the
#: system would have kept being written by Sonnet -- a model assignment that
#: LOOKS applied everywhere it is read and is applied nowhere it is used.
#:
#: So the constant survives, with the same no-override property, and the roster
#: is where its value comes from. `tests/test_agent_roster.py` asserts the two
#: agree, which is now true by construction rather than by vigilance.
COPY_MODEL = spec_for(AGENT_ROLE).model

#: Conservative fixed per-call ledger amount, inherited wholesale from
#: `qa_gates.run_gates`'s reasoning and carrying its stub with it: the SDK
#: reports cost per query, but a call that produced no usable output still
#: consumed tokens, and a ledger that under-records the failure path makes
#: REQ-009's breaker trip LATE. Metering it properly is plan 03-06's cost review.
COPY_LLM_COST_USD = Decimal("0.0200")

#: D-49's disclosure, appended verbatim when the channel discloses via caption.
#:
#: `compliance.AI_DISCLOSURE_CAPTION_MARKER` is the substring three independent
#: enforcement points look for; this is the SENTENCE that contains it. They are
#: separate constants because they answer different questions -- "is it there?"
#: and "what do we write?" -- and a test asserts the sentence satisfies the
#: marker, so a reworded sentence that no longer discloses is a test failure.
DISCLOSURE_SENTENCE = "Made with AI."


class CopyGenerationFailed(RuntimeError):
    """
    The copywriter produced nothing usable. Carries the dead_letter row id.

    Raised rather than returned as a sentinel: a caller that forgets to check a
    sentinel publishes an empty caption, and there is no shape of empty string
    that a downstream filter would recognise as a fault.
    """

    def __init__(
        self, message: str, *, reason: str, dead_letter_id: int | None = None
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.dead_letter_id = dead_letter_id


class CopyRefused(CopyGenerationFailed):
    """The generated copy did not pass `check_caption`. `.verdict` says why."""

    def __init__(
        self,
        message: str,
        *,
        verdict: compliance.ComplianceVerdict,
        dead_letter_id: int | None = None,
    ) -> None:
        super().__init__(
            message,
            reason=f"compliance_{verdict.status}",
            dead_letter_id=dead_letter_id,
        )
        self.verdict = verdict


class CopySet(BaseModel):
    """
    One post's words. The schema IS the contract with the model.

    Every field is length-bounded because an unbounded string field is not a
    schema, it is a suggestion: a model that answers a copywriting brief with a
    three-paragraph explanation of its reasoning satisfies `str` and satisfies
    nothing else. The bounds are engineering defaults chosen against platform
    caption limits, not evidence-derived facts, and they are deliberately
    generous -- their job is to refuse an essay, not to art-direct.
    """

    #: The opening line. Rendered as the composited HEADLINE, never asked of the
    #: image model (REQ-025).
    hook: str = Field(min_length=3, max_length=120)
    #: The caption body. `generate_copy` returns this field REWRITTEN as the
    #: full published string -- see the module docstring.
    caption: str = Field(min_length=10, max_length=1800)
    #: The call to action. Also composited, never generated into the image.
    cta: str = Field(min_length=2, max_length=80)
    hashtags: list[str] = Field(default_factory=list, max_length=12)


# ---------------------------------------------------------------------------
# The prompt
# ---------------------------------------------------------------------------

#: Markers delimiting the PROHIBITIVE half of the prompt.
#:
#: Everything between them is framed as "never do this": the record's
#: `must_never_imply` list, its prose rules, its off-limits topics, and the
#: literal blocked-term list. Everything outside them is PERMISSIVE -- the brand
#: voice, the approved framings, the disclosure requirement and the per-post
#: brief.
#:
#: The split exists so a test can be positional. "The prompt mentions 'casino'"
#: is true of a correct prompt and of a catastrophic one, and only the POSITION
#: tells them apart. It cannot be true that no blocked term appears anywhere:
#: quoting the record's own rule "never imply ... wagering, betting, staking, or
#: 'the house'" REQUIRES naming those words, and paraphrasing the rule to avoid
#: them would put a second, softer copy of the compliance record in the prompt.
#: What must be true is that no blocked term appears in the half of the prompt
#: that tells the model what it MAY write. HANDOFF's standing lesson -- never
#: search a region you did not delimit -- applied to a string instead of a
#: syntax tree.
PROHIBITION_OPEN = "<<<PROHIBITIONS>>>"
PROHIBITION_CLOSE = "<<<END-PROHIBITIONS>>>"


class OccasionBriefRefused(ValueError):
    """
    The per-post brief itself named a blocked term. Refused before any spend.

    The brief is the one part of this prompt that is neither the record nor this
    file: upstream it is written by the CMO/SMM stages, and today it is written
    by an operator. A brief reading "push the jackpot event" would otherwise be
    pasted verbatim into the permissive half of the prompt as an INSTRUCTION,
    where it outranks a term list the model is merely told to avoid.

    `build_generation_brief` refuses a text-render instruction for the same
    structural reason and at the same point in the pipeline: at construction,
    before a single credit or token is spent.
    """

    def __init__(self, message: str, *, term: str, matched: str) -> None:
        super().__init__(message)
        self.term = term
        self.matched = matched


def build_copy_prompt(
    rules: compliance.ComplianceRules,
    *,
    platform: str,
    occasion_brief: str,
    voice: dict[str, Any] | None = None,
) -> str:
    """
    Assemble the copywriter prompt, static content first, variable content last.

    The ordering is a caching decision, not a stylistic one: the cache is a
    PREFIX match, so anything that varies per post has to sit after everything
    that does not, or every call pays full price for a prefix that was
    identical. Brand voice and the compliance record are the same for every post
    of one asset; the occasion brief is the only part that changes, and it goes
    last.

    Everything quoted here is READ FROM THE RECORD at call time. A prompt that
    paraphrases a compliance record is a second copy of it -- the argument
    `build_safety_prompt` already made in `qa_gates`, and the reason this
    function takes loaded `rules` rather than a slug.
    """
    voice = voice or {}
    lines: list[str] = [
        "You are the copywriter for a social media account. Write the words for "
        "ONE post. Return only the structured object the schema asks for.",
        "",
        "## Brand voice",
    ]
    adjectives = voice.get("adjectives") or ()
    anti = voice.get("anti_adjectives") or ()
    if adjectives:
        lines.append(f"Sound: {', '.join(str(a) for a in adjectives)}.")
    if anti:
        lines.append(f"Never sound: {', '.join(str(a) for a in anti)}.")
    for note in voice.get("notes") or ():
        lines.append(f"- {note}")

    lines += [
        "",
        "## What you MAY say (the approved ceiling -- do not exceed it)",
        "These framings are pre-cleared. Anything stronger than them is not.",
    ]
    lines += [f"- {claim}" for claim in rules.may_lean_on]

    if platform in rules.caption_disclosure_platforms:
        lines += [
            "",
            f"## Disclosure ({platform})",
            f"The caption MUST contain the phrase "
            f"{compliance.AI_DISCLOSURE_CAPTION_MARKER!r} (any capitalisation). "
            f"Write it into the caption yourself; if you omit it the system "
            f"appends it, but a sentence you wrote reads better than one bolted "
            f"on.",
        ]

    # ---- everything from here to PROHIBITION_CLOSE is framed as "never" ----
    lines += [
        "",
        PROHIBITION_OPEN,
        "## Hard rules",
        f"- Audience is {rules.min_target_age}+ only. {rules.creative_rule}",
        "- Never imply any of the following:",
    ]
    lines += [f"    - {item}" for item in rules.must_never_imply]
    lines += [f"- {rule}" for rule in rules.prose_rules]
    if rules.topics_off_limits:
        lines.append("- Off-limits topics:")
        lines += [f"    - {topic}" for topic in rules.topics_off_limits]

    lines += [
        "",
        "## Forbidden words",
        "Do not write any of these words or phrases, in any inflection. They "
        "are listed so you can avoid them; listing is not permission:",
    ]
    lines += [f"- {term}" for term in (*rules.deny_terms, *rules.review_terms)]
    lines.append(PROHIBITION_CLOSE)

    # VARIABLE CONTENT LAST. Everything above is byte-identical for every post
    # of this asset on this platform, which is what makes the prefix cacheable.
    lines += [
        "",
        "## This post",
        f"Platform: {platform}",
        occasion_brief.strip(),
    ]
    return "\n".join(lines)


def refuse_blocked_brief(occasion_brief: str, rules: compliance.ComplianceRules) -> None:
    """
    Refuse a per-post brief that names a blocked term. Raises or returns None.

    Runs against the SAME compiled patterns the caption filter uses -- not a
    second, looser reading of the same lists. See `OccasionBriefRefused` for why
    the brief needs its own gate at all.
    """
    for term in (*rules.deny_terms, *rules.review_terms):
        match = compliance.term_pattern(term).search(occasion_brief or "")
        if match:
            raise OccasionBriefRefused(
                f"the occasion brief names the blocked term {term!r} "
                f"(matched {match.group(0)!r}). A brief is pasted into the "
                f"PERMISSIVE half of the copywriter prompt, where it reads as "
                f"an instruction and outranks a list the model is merely asked "
                f"to avoid. Rewrite the brief; do not weaken the list.",
                term=term,
                matched=match.group(0),
            )


# ---------------------------------------------------------------------------
# The call
# ---------------------------------------------------------------------------


def _default_model_call(
    prompt: str, schema: type[BaseModel], **kwargs: Any
) -> BaseModel:
    from orchestrator.agent_stage import run_structured_call

    return run_structured_call(prompt, schema, model=COPY_MODEL, **kwargs)


def _asset_id(conn: Any, asset_slug: str) -> int:
    row = conn.execute(
        "SELECT id FROM assets WHERE slug = %s", (asset_slug,)
    ).fetchone()
    if row is None:
        raise LookupError(
            f"no assets row with slug {asset_slug!r}. Copy cannot be billed to "
            f"an asset that does not exist, and REQ-009 meters per asset."
        )
    return int(row[0])


def _dead_letter(conn: Any, payload: dict[str, Any]) -> int | None:
    """
    Record a copywriter fault where an operator will find it (REQ-030).

    `stage_id` is NULL: a copy call is not a `pipeline_stages` row, and
    inventing one so the FK looks tidy would put a stage in the state machine
    that nothing drives. The column is nullable precisely for this.

    Never raises. A dead pool at the moment a fault is recorded would otherwise
    turn one bad model answer into an unhandled exception inside the error path,
    which is the least useful place in the system to have a second fault.
    """
    if conn is None:
        return None
    try:
        row = conn.execute(
            "INSERT INTO dead_letter (stage_id, error_payload) "
            "VALUES (NULL, %s) RETURNING id",
            (json.dumps(payload, default=str),),
        ).fetchone()
        return int(row[0]) if row else None
    except Exception:  # noqa: BLE001 - see the docstring
        return None


#: What precedes the tracked link in a caption. D-70.
#:
#: Two words, imperative, and deliberately not a sentence: it sits between the
#: AI disclosure and the hashtags, where every extra character pushes the tags
#: further behind the platform's "more" fold.
ATTRIBUTION_CALL_TO_ACTION = "Play Now:"


def assemble_caption(
    copy_set: CopySet,
    *,
    platform: str,
    rules: compliance.ComplianceRules,
    attribution_url: str | None = None,
    also_published_to: Sequence[str] = (),
) -> str:
    """
    Build the exact string that gets published, from the copy object's fields.

    Order is deliberate: body, then disclosure, then link, then hashtags. The
    disclosure sits high because every platform truncates a long caption behind
    a "more" link, and a disclosure nobody expands is a disclosure in name only.
    The hashtags sit last because that is where they are conventionally read and
    because they are the part a human would trim.

    Injection is idempotent -- a model that already wrote the phrase does not
    get a second copy.
    """
    parts: list[str] = [copy_set.caption.strip()]

    # EVERY platform this caption will reach, not just the one it was briefed
    # for. ONE caption is written per content item and the item is then
    # published to every channel its format allows -- so a reel briefed for
    # Instagram also goes to Facebook, and Facebook is the platform whose
    # disclosure lives in the words (D-49, because Zernio exposes no disclosure
    # field for it at all).
    #
    # Checked against the union on 2026-09-11, after the first reel was approved
    # by the operator, published to Instagram, and REFUSED on Facebook for a
    # missing disclosure. The refusal was correct; the caption was written
    # before anyone asked where it was going.
    #
    # WHY NOT APPEND IT AT PUBLISH TIME, which is where the destination is
    # certain: because the operator approves the caption in Telegram, and
    # editing it afterwards means the text that went out is not the text that
    # was approved. It also has to happen before `payload_builders` refuses to
    # build the post -- and that refusal is a real last line which stays exactly
    # as strict, rather than becoming unreachable because something upstream
    # always fixes its input.
    destinations = {platform, *(p for p in also_published_to if p)}
    if (
        destinations & set(rules.caption_disclosure_platforms)
        and compliance.AI_DISCLOSURE_CAPTION_MARKER
        not in copy_set.caption.casefold()
    ):
        parts.append(DISCLOSURE_SENTENCE)

    if attribution_url:
        # "Play Now: <url>", not a bare URL. D-70, operator 2026-09-11: "for the
        # link wrapped text use Play Now".
        #
        # A LEAD-IN rather than anchor text, and the difference is a platform
        # fact rather than a choice. Neither Instagram nor Facebook renders a
        # hyperlink with custom text in a post caption -- you get the raw URL or
        # nothing -- so `<a href>` is not available and a caption claiming to
        # have it would publish the markup. The one surface that DOES take
        # custom link text is an Instagram Story link sticker, which is a
        # separate publish path.
        parts.append(f"{ATTRIBUTION_CALL_TO_ACTION} {attribution_url}")

    tags = [
        f"#{str(t).lstrip('#').strip()}"
        for t in copy_set.hashtags
        if str(t).strip().strip("#")
    ]
    if tags:
        parts.append(" ".join(tags))

    return "\n\n".join(parts)


def generate_copy(
    conn: Any,
    *,
    asset_slug: str,
    platform: str,
    occasion_brief: str,
    content_uuid: str | None = None,
    attribution_url: str | None = None,
    also_published_to: Sequence[str] = (),
    model_call: Callable[..., Any] | None = None,
    max_budget_usd: float | None = None,
    llm_cost_usd: Decimal | str = COPY_LLM_COST_USD,
    check_cap: bool = True,
) -> CopySet:
    """
    One bounded call -> one compliance-cleared, disclosure-carrying CopySet.

    Returns a `CopySet` whose `caption` is the FULL published string. Raises
    `CopyGenerationFailed` (no usable model output, already dead-lettered) or
    `CopyRefused` (the words did not clear the asset record).

    `model_call` is the injectable seam: `(prompt, schema, **kwargs) -> CopySet`.
    """
    rules = compliance.load_compliance_rules(asset_slug)
    platform = platform.strip().lower()
    if platform not in rules.known_platforms:
        # Same refusal as `check_caption`, made EARLIER so an unknown platform
        # costs nothing. Defaulting here would pick a disclosure policy for a
        # channel whose policy we do not know, which is how D-49 gets switched
        # off for the one channel that needs it.
        raise ValueError(
            f"unknown platform {platform!r} for asset {asset_slug!r}; the "
            f"record knows {sorted(rules.known_platforms)}."
        )

    # Before the ledger row, before the cap check, before the call: a refused
    # brief costs nothing and must not appear in the spend record as though it
    # had been attempted.
    refuse_blocked_brief(occasion_brief, rules)

    record = compliance.load_asset_record(asset_slug)
    prompt = build_copy_prompt(
        rules,
        platform=platform,
        occasion_brief=occasion_brief,
        voice=record.get("voice"),
    )

    asset_id = _asset_id(conn, asset_slug) if conn is not None else None

    if conn is not None and asset_id is not None:
        if check_cap:
            # Fail-closed, before the call, exactly as `generate_variant` does.
            # There is no "proceed anyway" branch: REQ-009's breaker is only a
            # breaker if the thing it guards cannot run past it.
            cap_usd, window_days = settings.get_spend_cap()
            check_spend_cap(conn, asset_id, cap_usd, window_days)
        # BEFORE the model call. A call that crashed still consumed tokens, and
        # a ledger written afterwards misses precisely those. Same ordering
        # contract as `generation/pipeline.py`, asserted by the same kind of
        # observe-at-call-time test.
        conn.execute(
            "INSERT INTO cost_ledger "
            "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
            "VALUES (%s, %s, 'anthropic', 'llm', %s, %s)",
            (asset_id, AGENT_ROLE, Decimal(str(llm_cost_usd)), f"copy:{platform}"),
        )

    call = model_call or _default_model_call
    try:
        raw = call(prompt, CopySet, max_budget_usd=max_budget_usd)
        copy_set = raw if isinstance(raw, CopySet) else CopySet.model_validate(raw)
    except Exception as exc:
        # Every non-success outcome of asking a model for structured data is an
        # ORDINARY outcome (REQ-030), including the SDK giving up after retries
        # and a response that validates against nothing. Letting either escape
        # untyped would take the caller down over one bad answer.
        details = (
            exc.errors(include_url=False)
            if isinstance(exc, ValidationError)
            else f"{type(exc).__name__}: {exc}"
        )
        reason = (
            "schema_validation_failed"
            if isinstance(exc, ValidationError)
            else "structured_call_failed"
        )
        dl = _dead_letter(
            conn,
            {
                "error": reason,
                "reason": reason,
                "requirement": "REQ-030",
                "asset_slug": asset_slug,
                "platform": platform,
                "agent_role": AGENT_ROLE,
                "schema": CopySet.__name__,
                "details": details,
            },
        )
        _log(
            conn, "generation.copy_dead_lettered", asset_slug, platform, reason=reason
        )
        raise CopyGenerationFailed(
            f"the copywriter produced no usable {CopySet.__name__} "
            f"({reason}); dead_letter id {dl}. Details: {details}",
            reason=reason,
            dead_letter_id=dl,
        ) from exc

    # D-51. `content_uuid` builds the per-post link; an explicit
    # `attribution_url` overrides it (the pipeline already holds one, and
    # rebuilding it here would be a second construction of one string).
    #
    # `attribution_for_post` returns the URL AND whether this channel puts it in
    # the caption. Instagram gets a link built and stored but not written into
    # the caption, because Instagram captions do not linkify -- a dead URL there
    # costs characters and reads as a mistake.
    caption_link = attribution_url
    if caption_link is None and content_uuid:
        from generation.attribution import attribution_for_post

        url, in_caption = attribution_for_post(
            asset_slug, content_uuid, platform=platform
        )
        caption_link = url if in_caption else None

    caption = assemble_caption(
        copy_set,
        platform=platform,
        rules=rules,
        attribution_url=caption_link,
        also_published_to=also_published_to,
    )

    verdict = compliance.check_caption(
        caption, platform=platform, rules=rules, conn=conn
    )
    if not verdict.selectable:
        dl = _dead_letter(
            conn,
            {
                "error": f"compliance_{verdict.status}",
                "reason": f"compliance_{verdict.status}",
                "requirement": "REQ-002",
                "asset_slug": asset_slug,
                "platform": platform,
                "agent_role": AGENT_ROLE,
                "verdict": verdict.to_json(),
                # The refused text, verbatim. An operator cannot judge a
                # blocked-term report without the sentence it fired on, and this
                # row is the only place the refused copy still exists.
                "caption": caption,
            },
        )
        raise CopyRefused(
            f"generated caption did not clear compliance for {platform!r}: "
            f"{verdict.status} {list(verdict.reasons)}. It is NOT retried -- a "
            f"retry loop against a compliance filter terminates at the wording "
            f"that finally slips past it. dead_letter id {dl}.",
            verdict=verdict,
            dead_letter_id=dl,
        )

    _log(conn, "generation.copy_generated", asset_slug, platform, length=len(caption))
    return copy_set.model_copy(update={"caption": caption})


def _log(
    conn: Any, category: str, asset_slug: str, platform: str, **fields: Any
) -> None:
    """Diagnostics must never change the outcome. Same contract as elsewhere."""
    if conn is None:
        return
    try:
        from db.client import log_event

        log_event(conn, category, asset_slug=asset_slug, platform=platform, **fields)
    except Exception:  # noqa: BLE001
        pass
