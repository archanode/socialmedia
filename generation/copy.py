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

import inspect
import json
from decimal import Decimal
from typing import Any, Callable, Sequence

from pydantic import BaseModel, Field, ValidationError

from config import settings
from config.story_types import is_level as is_story_level
from db.spend_guard import check_spend_cap
from agents.roster import spec_for
from generation import compliance, guides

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

#: Per-call ledger RESERVATION, reconciled to the SDK's measurement in place.
#:
#: This was a fixed $0.0200 written once and never corrected -- a figure
#: calibrated when the copywriter ran on Sonnet, kept unchanged through the
#: operator's move of every roster agent to Opus 5, and sitting BELOW the
#: floor of the possible: the 2026-09-11 roster probe measured that a trivial
#: one-turn call costs more than $0.05 through this SDK on every verified
#: model, before a single word of a real prompt. A ledger under-recording
#: every copy call makes REQ-009's rolling-sum breaker trip LATE, which
#: authorises spend it has no record of.
#:
#: So the constant survives as the RESERVATION the row is written at before
#: the call, and `_cost_sink` (the `sandbox/gates.py` / `strategy`
#: reserve-then-reconcile shape) replaces it with `ResultMessage
#: .total_cost_usd` the moment the SDK reports one. $0.15 is bounded below by
#: the >$0.05 SDK overhead and leaves room for a real prompt on Opus; it is a
#: CEILING that errs high until the measurement lands, never a forecast, and a
#: call nothing measured (a crash, an injected fake) leaves it standing --
#: the honest record, and the safe direction for a breaker.
COPY_LLM_COST_USD = Decimal("0.1500")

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

    #: The opening line. Composited as the HEADLINE by default -- but for the
    #: two model-rendered archetypes it is DRAWN INTO THE PICTURE by the image
    #: model, which is D-68's amendment to REQ-025 and the reason
    #: `hook_ceiling` exists. The `max_length` here bounds an essay, not a
    #: layout; the render ceiling is far tighter and arrives via the prompt.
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


#: Plain-language glosses for the COMMON attribute values, keyed by value.
#:
#: The vocabularies are OPEN -- each channel's SMM writes its own
#: (`ChannelVocabulary` is free text by design) -- so these maps cannot be
#: exhaustive and do not try to be: an unlisted value degrades to a generic
#: instruction that quotes the value itself, which still binds the model to
#: the assigned attribute rather than silently dropping it. What the glosses
#: add for the values that recur is a concrete behaviour ("open with a
#: question a reader would answer in the comments") instead of a bare label
#: the model may interpret loosely.
#:
#: Deliberately NO numbers anywhere in these strings. Hook-timing percentages
#: and character-count prescriptions are `[F]` in the brief; the length
#: buckets speak in relative terms and the learning loop measures what each
#: bucket actually earns.
HOOK_TYPE_GUIDANCE: dict[str, str] = {
    "question": (
        "open with a question a reader would actually answer in the comments, "
        "not a rhetorical one"
    ),
    "statement": "open with a single declarative statement, no preamble",
    "bold_claim": (
        "open with a confident claim about the game or the moment -- one the "
        "rest of the caption backs up, and one that stays inside the approved "
        "framings above"
    ),
    "stat": (
        "open with a concrete number or count from the game itself (cards, "
        "melds, points, turns) -- never an invented audience or performance "
        "statistic"
    ),
    "curiosity": (
        "open by withholding the payoff -- set up something the reader has to "
        "keep reading to resolve"
    ),
    "challenge": "open by challenging the reader to do or judge something",
    "how_to": "open by naming the thing the reader is about to learn",
}

CTA_TYPE_GUIDANCE: dict[str, str] = {
    # NO BAIT SHAPES (Meta Content Distribution Guidelines, "Engagement
    # Bait", checked 2026-10-06; operator decision the same day): tag, vote,
    # react, share, and "comment with a specific answer" asks are demoted, and
    # a Page that repeats them is demoted more. A real question asked for the
    # reader's own answer is exempt.
    "comment": (
        "ask a real question the reader would want to answer in her own words "
        "-- never ask her to comment a letter, number or emoji, to vote, react "
        "or tag anyone. The CTA is an invitation to reply, not to click"
    ),
    "follow": "ask the reader to follow the account for more",
    "share": (
        "make the post worth passing on -- a moment or tip she'd want someone "
        "else to see -- without asking her to share, send or tag it"
    ),
    "save": "ask the reader to save the post for later",
    "play": "point the reader at playing the game",
    "download": "point the reader at getting the game",
}

LENGTH_BUCKET_GUIDANCE: dict[str, str] = {
    "short": (
        "keep the caption SHORT: a line or two beyond the hook, readable "
        "without expanding the platform's fold"
    ),
    "medium": (
        "write a MEDIUM caption: a few sentences with one idea developed, "
        "still comfortably scannable"
    ),
    "long": (
        "write a LONG caption: several short paragraphs that earn the "
        "expansion tap -- but every sentence still has to work"
    ),
}


#: What the caption does for a reel built in each story type (reels.md G). The
#: video carries the shape; the caption only has to agree with it. Keys are
#: `config.story_types.STORY_TYPES`; a test holds them in step.
STORY_TYPE_GUIDANCE: dict[str, str] = {
    "listicle": "the reel is a list, so the caption names what the list is",
    "before_after": (
        "the reel turns from without to with, so the caption sets up the "
        "'before' and lets the video deliver the 'after'"
    ),
    "photo_dump": "the reel is a fast run of moments, so keep the caption light and short",
    "qa": "the reel answers a player's question, so the caption asks it",
    "day_in_the_life": "the reel follows one day, so the caption frames whose day it is",
    "app_demo": (
        "the reel shows the app working, so the caption says what that "
        "feature means for the viewer, not what they can already see"
    ),
    "mockumentary": (
        "the reel is played straight as a documentary or broadcast, so the "
        "caption keeps the deadpan and does not explain the joke"
    ),
    "product_showcase": "the reel walks through features, so the caption names the one to watch for",
}


def _voice_items(value: Any) -> list[str]:
    """
    One voice field as a list of lines, whether the record wrote one or many.

    THE BUG THIS FIXES, 2026-09-14. `voice.notes` is a LIST of three sentences
    in `ginrummysuper.yaml` and a single multi-paragraph STRING in
    `word-match.yaml` -- both perfectly reasonable YAML, written by operators
    at different times. The old line was `for note in voice.get("notes") or ()`,
    which iterates a list by item and a string BY CHARACTER: word-match's copy
    prompt carried 807 bullet points reading "- S", "- k", "- i", "- l", "- l".
    Every word-match copy call then came back refused by a safety classifier,
    which is what a prompt that looks like that deserves, and the prompt is not
    stored so nothing showed the cause.

    A string is ONE item, not a sequence of characters. That is the whole rule,
    and it is applied to `adjectives` and `anti_adjectives` as well -- both are
    lists in both shipped records today, and both would fail the same way the
    day an operator writes one of them as a sentence.
    """
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    # A mapping or a number: one item, stringified, rather than silently
    # dropped. The record said something and the prompt should carry it.
    return [str(value)]


def build_copy_prompt(
    rules: compliance.ComplianceRules,
    *,
    platform: str,
    occasion_brief: str,
    voice: dict[str, Any] | None = None,
    hook_type: str | None = None,
    cta_type: str | None = None,
    length_bucket: str | None = None,
    hook_ceiling: tuple[int, int] | None = None,
    learnings: str | None = None,
    story_type: str | None = None,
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
    lines: list[str] = []

    # THE IMAGE-AND-TEXT PLAYBOOK, whatever lane this post is on, and the
    # asymmetry is deliberate. That document is the one carrying hooks, CTAs,
    # emoji rules and banned vocabulary -- caption concerns, which is this
    # agent's entire job. The VIDEO playbook governs shot lists, beat
    # structures and runtimes, and goes to the Art Director, who is the one
    # making those decisions. Handing the copywriter a shot list would spend
    # tokens on instructions it cannot act on and bury the ones it can.
    #
    # First in the prompt, for `art_direction`'s reason: static per asset while
    # the occasion brief below varies per post, so the prefix cache carries it.
    playbook = guides.guide_block(rules.asset_slug, "image")
    if playbook:
        lines += [playbook, ""]
    # Craft notes + voice checklist (docs/SKILL_ROUTING.md): static per asset,
    # so they sit in the cached prefix beside the playbook.
    craft = guides.craft_block(rules.asset_slug)
    if craft:
        lines += [craft, ""]

    lines += [
        "You are the copywriter for a social media account. Write the words for "
        "ONE post. Return only the structured object the schema asks for.",
        "",
        "## Brand voice",
    ]
    adjectives = _voice_items(voice.get("adjectives"))
    anti = _voice_items(voice.get("anti_adjectives"))
    if adjectives:
        lines.append(f"Sound: {', '.join(adjectives)}.")
    if anti:
        lines.append(f"Never sound: {', '.join(anti)}.")
    for note in _voice_items(voice.get("notes")):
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
    #
    # The calendar's copy attributes ride in this tail as EXPLICIT constraints.
    # `strategy/allocator.py` assigned them under REQ-012's quota and Stage 6
    # credits them per post -- a caption written without them means the
    # learning loop scores hook/cta/length values the words never obeyed,
    # which is a posterior built on labels rather than posts. An attribute the
    # allocator left unassigned contributes NO line: silence, not "unassigned",
    # because to a copywriter prompt a named absence reads as an instruction
    # to mention it. The glosses come from the maps above; an unlisted value
    # still binds by being quoted verbatim.
    # WHAT THE LEARNING LOOP BELIEVES about this post's own attributes
    # (operator 2026-10-06, docs/SKILL_ROUTING.md). Variable per post, so it
    # sits here after the cached prefix. REQ-006: every line already carries
    # its posterior, CI, n and status word from `learning.playbook`; the
    # framing below says what those labels mean, because a model handed a
    # number with no instruction reads it as a fact.
    if learnings:
        lines += [
            "",
            "## What the learning loop believes about this post's attributes",
            "Measured on this account's own posts. A HYPOTHESIS UNDER TEST is "
            "not a rule: let it inform emphasis, never state it as a fact, and "
            "never quote its numbers in the caption.",
            learnings,
        ]
    lines += [
        "",
        "## This post",
        f"Platform: {platform}",
    ]
    if hook_type:
        gloss = HOOK_TYPE_GUIDANCE.get(str(hook_type).strip().lower())
        lines.append(
            f"Assigned hook type: {hook_type}. "
            + (
                f"For the opening line, {gloss}."
                if gloss
                else "The opening line must be recognisably that kind of hook."
            )
        )
    if cta_type:
        gloss = CTA_TYPE_GUIDANCE.get(str(cta_type).strip().lower())
        lines.append(
            f"Assigned CTA type: {cta_type}. "
            + (
                f"For the call to action, {gloss}."
                if gloss
                else "The call to action must be recognisably that kind of ask."
            )
        )
    if story_type and str(story_type).strip().lower() in STORY_TYPE_GUIDANCE:
        lines.append(
            f"Assigned story type: {story_type}. For the caption, "
            f"{STORY_TYPE_GUIDANCE[str(story_type).strip().lower()]}."
        )
    if length_bucket:
        gloss = LENGTH_BUCKET_GUIDANCE.get(str(length_bucket).strip().lower())
        lines.append(
            f"Assigned caption length: {length_bucket}. "
            + (f"{gloss}." if gloss else "Target that length for the caption body.")
        )
    # THE ONE PLACE A NUMBER BELONGS IN THIS PROMPT, and the reason is in
    # `text_overlays.hook_ceiling_for`: this item's layout has the IMAGE MODEL
    # draw the hook, and a diffusion model cannot spell a sentence. It is a
    # mechanical limit on what can be rendered, not a claim about what performs
    # -- the `[F]` prohibition above is about the second and is untouched.
    #
    # Present ONLY for the two model-rendered archetypes; `None` for the
    # composited two, where Pillow fits the text to its box and any ceiling
    # here would be an invented constraint on two thirds of the output.
    #
    # The CAPTION is deliberately not bounded by this. Only `hook` and `cta`
    # are drawn into the picture; the caption is published as text and keeps
    # the length bucket the calendar assigned it.
    if hook_ceiling is not None:
        max_chars, max_words = hook_ceiling
        lines.append(
            f"THIS POST'S LAYOUT HAS THE IMAGE MODEL DRAW THE HOOK AND THE CTA "
            f"INTO THE PICTURE, so both must be short enough to be spelled "
            f"correctly: at most {max_chars} characters AND at most "
            f"{max_words} words, each. Write them as plain words -- no curly "
            f"quotes, no em dashes, no ellipsis characters, which are where "
            f"'spelled exactly as written' stops being true. This bounds the "
            f"hook and the CTA only; the caption keeps its assigned length."
        )
    # WHAT WILL BE ADDED AFTER YOU. Told to the copywriter because it is the
    # only party that can act on it, and because not telling it produced two
    # distinct failures waiting to happen:
    #
    #   1. It writes the footer itself, in its own words, and the exact wording
    #      that is being relied on for compliance becomes approximate -- the
    #      same argument the module docstring makes about the AI disclosure.
    #   2. It writes to the full length budget, `assemble_caption` appends ~26
    #      words of disclosure, footer and link, and the finished caption busts
    #      the length bucket the strategy recorded for it. On ClickBid that
    #      leaves 14 words for the body of a `short` caption, which nobody
    #      could have guessed from the brief.
    if rules.mandatory_footer:
        lines += [
            "",
            "## Appended after you -- do not write these yourself",
            "This caption will have the following added to it verbatim, in "
            "this order, AFTER your text:",
            "",
            f"1. the AI disclosure: {DISCLOSURE_SENTENCE}",
            f"2. this brand's standing compliance footer: {rules.mandatory_footer}",
            "3. the tracking link, where the channel allows one",
            "",
            "Do not reproduce any of them in your caption -- they are added "
            "structurally and a second copy is what the reader sees. Do budget "
            "for them: together they are roughly 26 words, and they count "
            "toward the length the brief asked you for. Write the BODY to fit "
            "what is left.",
        ]

    lines.append(occasion_brief.strip())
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


def _call_with_optional_cost(
    call: Callable[..., Any],
    prompt: str,
    *,
    max_budget_usd: float | None,
    on_cost: Callable[[Any], None],
) -> Any:
    """
    Invoke the `model_call` seam, handing it `on_cost` ONLY if it takes one.

    The seam's documented contract is `(prompt, schema, **kwargs)`, which
    accepts the callback -- and the production default forwards it to
    `run_structured_call`, so live calls always reconcile. But the seam
    predates cost reconciliation and a narrower injected callable is not a
    defect: a fake that cannot report a cost spends nothing, and withholding
    the callback just leaves the reservation at its ceiling, the honest
    reading of "nothing measured this call". Introspection failure counts as
    "does not accept" -- erring that way costs an unreconciled ceiling,
    erring the other way puts a TypeError inside the copywriter.
    """
    accepts = False
    try:
        params = inspect.signature(call).parameters
        accepts = "on_cost" in params or any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts = False
    if accepts:
        return call(prompt, CopySet, max_budget_usd=max_budget_usd, on_cost=on_cost)
    return call(prompt, CopySet, max_budget_usd=max_budget_usd)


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

    Order is deliberate: body, disclosure, the asset's standing compliance
    footer (when it declares one), then link, then hashtags. The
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

    # THE ASSET'S STANDING COMPLIANCE FOOTER, if it declares one.
    #
    # INJECTED STRUCTURALLY, NOT REQUESTED, for the reason the module docstring
    # already gives about the AI disclosure: "a model that writes its own
    # disclosure produces a different one every time". A footer whose exact
    # wording is the thing being relied on cannot be left to a model that is
    # also trying to be interesting.
    #
    # PLACED HIGH, above the link and the hashtags, on this function's own
    # stated logic: every platform truncates a long caption behind a "more"
    # link, and a disclosure nobody expands is a disclosure in name only. The
    # same sentence that put the AI disclosure here puts this here.
    #
    # IDEMPOTENT, matching the disclosure's rule: a copywriter that has already
    # written the footer -- the prompt shows it the approved framings, so it
    # can -- does not get a second copy.
    if rules.mandatory_footer and rules.mandatory_footer.casefold() not in (
        copy_set.caption.casefold()
    ):
        parts.append(rules.mandatory_footer)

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

    # IDEMPOTENT like the disclosure and the footer (2026-10-06): when the
    # operator's caption rules name the hashtags, the model writes them into
    # the body too, and a Word Match caption shipped the same tag line twice.
    # A tag already in the caption is not appended again.
    already = {w.casefold().rstrip(".,!?") for w in copy_set.caption.split() if w.startswith("#")}
    tags = [
        f"#{str(t).lstrip('#').strip()}"
        for t in copy_set.hashtags
        if str(t).strip().strip("#")
        and f"#{str(t).lstrip('#').strip()}".casefold() not in already
    ]
    if tags:
        parts.append(" ".join(tags))

    return "\n\n".join(parts)


def _attribute_learnings(conn: Any, asset_slug: str, attributes: dict[str, Any]) -> str | None:
    """
    The playbook lines for this post's attributes, or None. Never raises.

    Fails OPEN to "no learnings" rather than closed: a caption is still
    writable without them, and a database hiccup here must not stop a post
    the spend cap and compliance would otherwise allow.
    """
    if conn is None:
        return None
    try:
        from learning.playbook import attribute_beliefs_region

        return attribute_beliefs_region(
            conn, asset_id=_asset_id(conn, asset_slug), attributes=attributes
        )
    except Exception:  # noqa: BLE001
        return None


def generate_copy(
    conn: Any,
    *,
    asset_slug: str,
    platform: str,
    occasion_brief: str,
    content_uuid: str | None = None,
    attribution_url: str | None = None,
    also_published_to: Sequence[str] = (),
    hook_type: str | None = None,
    cta_type: str | None = None,
    length_bucket: str | None = None,
    hook_ceiling: tuple[int, int] | None = None,
    story_type: str | None = None,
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

    `hook_type` / `cta_type` / `length_bucket` are the calendar's copy
    attributes for this item, threaded into the prompt as constraints (see
    `build_copy_prompt`'s tail). `None` means unassigned and adds nothing.
    `story_type` likewise, for a reel the art-directed lane builds in that
    shape; a non-level (`none`, `unspecified`) adds nothing either.

    `hook_ceiling` is `(max_chars, max_words)` when this item's LAYOUT has the
    image model draw the hook, from `text_overlays.hook_ceiling_for`. `None`
    for the composited archetypes, which is most of them. Without it the
    copywriter wrote blind to its own layout and the model-rendered lane ran at
    7% instead of ~50% -- see that function for the measurement.

    `model_call` is the injectable seam: `(prompt, schema, **kwargs) -> CopySet`.
    It receives `on_cost` when it accepts one -- the reconcile half of the
    ledger reservation below; a seam that does not accept it simply leaves the
    reservation standing at its ceiling.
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
        hook_type=hook_type,
        cta_type=cta_type,
        length_bucket=length_bucket,
        hook_ceiling=hook_ceiling,
        story_type=story_type,
        learnings=_attribute_learnings(
            conn, asset_slug,
            {"hook_type": hook_type, "cta_type": cta_type, "length_bucket": length_bucket}
            | ({"story_type": story_type} if is_story_level(story_type) else {}),
        ),
    )

    asset_id = _asset_id(conn, asset_slug) if conn is not None else None

    ledger_id: int | None = None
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
        # observe-at-call-time test. Written at the RESERVATION ceiling
        # (`COPY_LLM_COST_USD`'s docstring carries the history) and reconciled
        # in place by the sink below the moment the SDK reports what the call
        # really cost -- reserve-then-reconcile, the `sandbox/gates.py` /
        # `strategy.reserve_model_call` shape, at this module's third copy of
        # the same defect.
        row = conn.execute(
            "INSERT INTO cost_ledger "
            "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
            "VALUES (%s, %s, 'anthropic', 'llm', %s, %s) RETURNING id",
            (asset_id, AGENT_ROLE, Decimal(str(llm_cost_usd)), f"copy:{platform}"),
        ).fetchone()
        ledger_id = int(row[0]) if row else None

    def _cost_sink(amount_usd: Any) -> None:
        # Fires from INSIDE the call, while the SDK driver is still on the
        # stack, so a call that reports a cost and THEN fails (a budget
        # refusal, retries exhausted) still leaves its measurement on the row.
        # A reported `None` updates nothing: "no measurement was available"
        # and "the call cost nothing" are different facts and only one of
        # them is safe to sum -- the reservation stands at its ceiling.
        if amount_usd is None or ledger_id is None:
            return
        conn.execute(
            "UPDATE cost_ledger SET amount_usd = %s WHERE id = %s",
            (Decimal(str(amount_usd)), ledger_id),
        )

    call = model_call or _default_model_call
    try:
        raw = _call_with_optional_cost(
            call, prompt, max_budget_usd=max_budget_usd, on_cost=_cost_sink
        )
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
