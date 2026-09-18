"""
The caption compliance filter, loaded from the binding asset record.

`config/assets/ginrummysuper.yaml` is the compliance record for this asset --
the file a lawyer would be shown. This module is the executable reading of it,
and the direction of that dependency is the whole design: the terms live in the
yaml and are loaded at call time, never copied into Python. A Python copy is a
second record of one fact, and this project has already paid three times for
exactly that shape of defect (two post-id extractors that disagreed on a live
publish, a health subject that could drift from the bucket it named, a
broken-windows ledger whose header disagreed with its own rows).

Why it raises instead of loading empty
---------------------------------------
The `never_say` block carries its own history in a comment: it was once written
as `- "term" / "term"`, which is not valid YAML, and the WHOLE FILE failed to
parse because of it. The most safety-critical structure in the asset record
could not have been loaded by anything, for an unknown length of time, while
looking entirely present. So every failure to load raises
`ComplianceRulesUnloadable` and the caller is expected to refuse the work. A
compliance control that reports "nothing blocked" because it could not read its
own rules is worse than an absent one, because it reads as covered.

Why the matching is word-boundary, and why that alone is not enough
--------------------------------------------------------------------
The filter this replaces was case-insensitive SUBSTRING matching, which the
yaml's own comment specifies. Substring matching means the blocked term `bet`
fires on "better" and `stake` fires on "mistake" -- and the failure mode of a
filter that cries wolf is not annoyance, it is that somebody eventually deletes
the term. T-03-11 in this plan's threat model is precisely "over-aggressive
matching forcing list-weakening under volume".

But naive `\\bstake\\b` LOSES "stakes", which substring matching caught. Trading
a false positive for a false negative in a compliance control is not a fix, and
the plan's prohibition is explicit that the lists must not be weakened. So the
matcher carries an enumerated inflection allowance (`INFLECTION_SUFFIXES`) and a
separator class that accepts the ways a human actually writes a phrase
("cash out", "cash-out"). Both are small, both are enumerated, neither is a
stemmer. `tests/test_compliance_filter.py` pins both directions.

DENY and REVIEW are the yaml's own tiers
------------------------------------------
`never_say.winnings_and_value` lists `convert`, `redeem` and `exchange` as terms
AND then says, in the record itself: "these three are listed as terms too, but
they are legitimate words in other contexts ('exchange a card'). Treat a
terms-hit as REVIEW, not auto-reject, and let the rule decide." That carve-out is
read from the record's structure, not invented here, and it is exactly three
words wide.

REVIEW is fail-closed for unattended publishing -- the variant is not selected,
because there is no human in the loop at 3am -- but it logs a DISTINCT event so
an operator can act. Collapsing REVIEW into DENY would lose the operator signal;
collapsing it into PASS would be T-03-12, a repudiation: a compliance hit nobody
can later prove was seen.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
from typing import Any, Iterable, Mapping

import yaml

from config.settings import ASSETS_DIR

#: Verdict statuses. Plain strings so they survive a JSONB round-trip into
#: `content_variants.qa_json` without a serializer hook.
PASS = "pass"
REVIEW = "review"
DENY = "deny"

#: D-49's Facebook caption disclosure, RESTATED here rather than imported from
#: `publish/guard.py`.
#:
#: The direction of the dependency is the reason, and it is the same argument
#: the guard itself makes about `connectors/payload_builders.py`: the guard is
#: the enforcement layer and must not import from the thing it guards.
#: `generation/` is upstream of publish; a generation-side check that imports
#: its rule FROM the publish guard is a check that can be disarmed by editing
#: the guard. Three independent copies, and
#: `tests/test_compliance_filter.py::test_the_disclosure_phrase_agrees_with_the_publish_guard`
#: compares all three, so drift is a test failure rather than a live surprise.
AI_DISCLOSURE_CAPTION_MARKER = "made with ai"

#: Inflections a blocked term is still a blocked term in.
#:
#: ENGINEERING DEFAULT, not an evidence-derived fact. This is the smallest set
#: that preserves what substring matching caught in the plural direction
#: ("stakes", "bets", "payouts", "wagers") while excluding the internal-substring
#: false positives the boundaries exist to kill. It is deliberately not a
#: stemmer: a stemmer would collapse "betting" and "bet" and also collapse
#: things nobody audited. Every yaml term's inflected forms are swept by the
#: parametrised battery, and the `better` / `mistake` / `stakeholder` exclusions
#: are pinned by name.
INFLECTION_SUFFIXES: tuple[str, ...] = ("s", "es")

#: What may sit between the words of a multi-word term. A phrase list is exactly
#: what naive word-boundary logic breaks, and it breaks silently: "cash-out" and
#: "cash out" are the same claim, and a filter that catches only one of them is
#: a filter with a documented bypass.
_WORD_SEPARATOR = r"[\s\-_]+"

#: The three words `never_say.winnings_and_value` explicitly carves out. Read
#: from the record's NOTE, asserted against the record by test. Not extendable
#: without editing the yaml's own note first.
_REVIEW_CARVE_OUT = ("convert", "redeem", "exchange")


class ComplianceRulesUnloadable(RuntimeError):
    """
    The asset's compliance record could not be read.

    Never caught-and-defaulted anywhere in this package. See the module
    docstring for why an unloadable compliance control must be loud.
    """


@dataclasses.dataclass(frozen=True)
class TermHit:
    """One blocked-term match, with enough context for an operator event."""

    term: str
    tier: str
    source: str
    matched: str

    def to_json(self) -> dict[str, str]:
        return {
            "term": self.term,
            "tier": self.tier,
            "source": self.source,
            "matched": self.matched,
        }


@dataclasses.dataclass(frozen=True)
class ComplianceRules:
    """The executable reading of one asset's compliance block."""

    asset_slug: str
    deny_terms: tuple[str, ...]
    review_terms: tuple[str, ...]
    prose_rules: tuple[str, ...]
    must_never_imply: tuple[str, ...]
    #: `gambling_positioning.may_lean_on` -- the framings the record APPROVES.
    #:
    #: Carried on the same object as the prohibitions on purpose. A copywriter
    #: prompt built only from `never_say` tells a model what not to write and
    #: leaves it to invent the rest, which is how a compliant-but-wrong framing
    #: ("play for real stakes with real people") gets generated and then caught
    #: at the filter instead of never being written. The record already states
    #: the approved ceiling; the prompt should quote it rather than paraphrase.
    may_lean_on: tuple[str, ...]
    topics_off_limits: tuple[str, ...]
    min_target_age: int
    creative_rule: str
    #: A standing disclosure this asset must carry on EVERY caption, or "".
    #:
    #: OPTIONAL, via `.get` rather than `_require`, and the asymmetry is the
    #: point: ginrummysuper and word-match declare no footer and must keep
    #: publishing exactly as they do. An asset that needs one says so in its own
    #: record. Requiring the key would make this reader refuse two records that
    #: are correct.
    #:
    #: ClickBid is the asset that needs one. Its source document mandates
    #: "18+ - Rewards earned by completing sponsored goals - Amounts vary by
    #: offer, device and country - No purchase required" on every asset, every
    #: channel, every format -- because a GPT platform's creative is defensible
    #: only while the terms of the reward are on the face of it. The key sat in
    #: the record from 2026-09-17 and was read by NOTHING until 2026-09-18: the
    #: disclosure that keeps this asset's advertising defensible was on no post.
    mandatory_footer: str
    caption_disclosure_platforms: frozenset[str]
    known_platforms: frozenset[str]
    term_sources: Mapping[str, str]


@dataclasses.dataclass(frozen=True)
class ComplianceVerdict:
    """
    One caption's verdict. `to_json` is what lands in `qa_json["compliance"]`.

    `selectable` is the only thing a publishing decision should read. It is a
    property rather than a stored field so that no caller can construct a
    verdict whose status and selectability disagree.
    """

    status: str
    platform: str
    hits: tuple[TermHit, ...] = ()
    reasons: tuple[str, ...] = ()

    @property
    def selectable(self) -> bool:
        return self.status == PASS

    def to_json(self) -> dict[str, Any]:
        return {
            "passed": self.selectable,
            "status": self.status,
            "platform": self.platform,
            "reasons": list(self.reasons),
            "hits": [hit.to_json() for hit in self.hits],
        }


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

#: Both caches are keyed on the FILE's identity, not just the slug (WR-07).
#:
#: They were plain `{slug: value}` dicts, populated on first read and never
#: invalidated except by an explicit `refresh=True` that no production call site
#: passes -- and the Windows service runs indefinitely. So an operator
#: tightening a `never_say` term on the running system changed nothing until the
#: next service restart, while `qa_gates.build_safety_prompt`'s docstring
#: promised the opposite: "Editing the yaml changes what the gate asks on the
#: next call, with no code change and no redeploy." For a file this module's own
#: docstring calls "the compliance record ... the file a lawyer would be shown",
#: silently not applying a tightening is the wrong direction to be wrong in.
#:
#: `(st_mtime_ns, st_size)` rather than a hash: it is one `stat` per call
#: instead of a re-read, and the two together do not coincide across an edit
#: that changes anything. The `stat` is also what makes a DELETED record raise
#: instead of serving the last good parse forever.
_CacheStamp = tuple[int, int]

_cache: dict[str, tuple[_CacheStamp, ComplianceRules]] = {}
_record_cache: dict[str, tuple[_CacheStamp, dict]] = {}


def _stamp(path: pathlib.Path) -> _CacheStamp:
    stat = path.stat()
    return (stat.st_mtime_ns, stat.st_size)


def load_asset_record(asset_slug: str, *, refresh: bool = False) -> dict:
    """
    Parse one asset's yaml record. The ONE reader of that file in this package.

    Public and cached because more than one thing needs the record and each of
    them needing its own `yaml.safe_load` would be a second reader of one file
    -- which is how two components end up disagreeing about what the record
    says. `generation/copy.py` wants `voice` and `content_pillars`; this module
    wants `never_say` and `gambling_positioning`; both go through here.

    The cache is invalidated by an EDIT to the file, not only by `refresh=True`
    (WR-07). `load_compliance_rules` and `attribution.load_attribution_config`
    both come through here, so all three consumers see the change.

    Raises `ComplianceRulesUnloadable` for a missing file or a parse error. The
    permissive path is deliberately absent -- see the module docstring.
    """
    path = ASSETS_DIR / f"{asset_slug}.yaml"
    if not path.exists():
        raise ComplianceRulesUnloadable(
            f"no asset record at {path}. Compliance rules cannot be defaulted."
        )

    stamp = _stamp(path)
    cached = _record_cache.get(asset_slug)
    if not refresh and cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        # safe_load, never load. Same reasoning as config/settings.py: a YAML
        # parser that can construct arbitrary Python objects has no business
        # switched on in a governance file's reader.
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ComplianceRulesUnloadable(
            f"{path} did not parse: {exc}. This is the failure mode the asset "
            f"record's own `never_say` comment records -- a syntax error once "
            f"made the whole file unloadable while the filter looked present."
        ) from exc
    if not isinstance(parsed, dict):
        raise ComplianceRulesUnloadable(f"{path} did not parse to a mapping")

    _record_cache[asset_slug] = (stamp, parsed)
    return parsed


def _require(mapping: Any, key: str, path: str) -> Any:
    if not isinstance(mapping, dict) or key not in mapping:
        raise ComplianceRulesUnloadable(
            f"{path}.{key} is absent from the asset record. Refusing to build a "
            f"compliance filter from a partial reading of it -- a filter missing "
            f"a block it does not know about is a filter that reports clean."
        )
    return mapping[key]


def _collect_terms(never_say: dict) -> tuple[list[tuple[str, str]], list[str]]:
    """
    Walk `never_say`, returning (term, yaml-path) pairs and the prose rules.

    Walks the block rather than naming its sub-keys: a new `never_say.foo` group
    added to the record is covered on the next load, without an edit here. A
    hardcoded list of sub-keys is a second copy of the record's shape, which is
    the thing this module exists not to have.
    """
    terms: list[tuple[str, str]] = []
    prose: list[str] = []
    for group, body in never_say.items():
        if not isinstance(body, dict):
            continue
        for term in body.get("terms") or ():
            terms.append((str(term).strip().lower(), f"never_say.{group}.terms"))
        for rule in body.get("rules") or ():
            prose.append(str(rule).strip())
        if body.get("rule"):
            prose.append(str(body["rule"]).strip())
    return terms, prose


def load_compliance_rules(
    asset_slug: str, *, refresh: bool = False
) -> ComplianceRules:
    """
    Parse one asset's compliance block. Cached until the yaml file changes.

    The cache key includes the file's `(st_mtime_ns, st_size)`, so an operator
    edit takes effect on the next call rather than on the next service restart
    (WR-07). `refresh=True` still forces a re-read.

    Raises `ComplianceRulesUnloadable` for a missing file, a parse error, or an
    absent expected key. There is deliberately no permissive path.
    """
    path = ASSETS_DIR / f"{asset_slug}.yaml"
    stamp = _stamp(path) if path.exists() else None
    cached = _cache.get(asset_slug)
    if not refresh and stamp is not None and cached is not None and cached[0] == stamp:
        return cached[1]

    # Not cached, or the file moved underneath the cache. `load_asset_record`
    # raises for a missing file, which is why a `None` stamp falls through to
    # here rather than being handled: one refusal, in one place.
    parsed = load_asset_record(asset_slug, refresh=refresh)

    never_say = _require(parsed, "never_say", asset_slug)
    positioning = _require(parsed, "gambling_positioning", asset_slug)
    policy = _require(positioning, "casino_word_policy", "gambling_positioning")
    social = _require(policy, "blocked_terms_social", "casino_word_policy")
    age = _require(_require(parsed, "age_rating", asset_slug), "consequence", "age_rating")

    sources: dict[str, str] = {}
    ordered: list[str] = []

    def add(term: str, source: str) -> None:
        term = term.strip().lower()
        if not term:
            return
        if term not in sources:
            sources[term] = source
            ordered.append(term)

    for term in social:
        add(
            str(term),
            "gambling_positioning.casino_word_policy.blocked_terms_social",
        )
    never_say_terms, prose = _collect_terms(never_say)
    for term, source in never_say_terms:
        add(term, source)

    review = tuple(t for t in _REVIEW_CARVE_OUT if t in sources)
    deny = tuple(t for t in ordered if t not in review)

    channels = parsed.get("channels") or ()
    caption_platforms = {
        str(ch["platform"]).strip().lower()
        for ch in channels
        if isinstance(ch, dict)
        and ch.get("platform")
        and str(ch.get("disclosure_via") or "").strip().lower() == "caption"
    }
    known_platforms = {
        str(ch["platform"]).strip().lower()
        for ch in channels
        if isinstance(ch, dict) and ch.get("platform")
    }

    rules = ComplianceRules(
        asset_slug=asset_slug,
        deny_terms=deny,
        review_terms=review,
        prose_rules=tuple(prose),
        must_never_imply=tuple(
            str(x).strip() for x in (positioning.get("must_never_imply") or ())
        ),
        # `_require`d, not `.get`-with-default. An asset record whose approved
        # framings are missing would silently produce a copywriter prompt with
        # prohibitions and no permissions, and a model given only prohibitions
        # invents the positive half -- which is the exact failure the record's
        # `fair_play_and_opponents` rule calls the HIGHEST EXPOSURE ITEM.
        may_lean_on=tuple(
            str(x).strip()
            for x in _require(positioning, "may_lean_on", "gambling_positioning")
        ),
        topics_off_limits=tuple(
            str(x).strip() for x in (parsed.get("topics_off_limits") or ())
        ),
        min_target_age=int(age.get("min_target_age", 18)),
        creative_rule=str(age.get("creative_rule", "")),
        mandatory_footer=str(parsed.get("mandatory_creative_footer") or "").strip(),
        caption_disclosure_platforms=frozenset(caption_platforms),
        known_platforms=frozenset(known_platforms),
        term_sources=dict(sources),
    )
    # Re-stamped AFTER the parse, not reused from the top of the function: if
    # the file was rewritten while we were reading it, caching under the older
    # stamp would pin a half-observed record until the NEXT edit.
    _cache[asset_slug] = (_stamp(path), rules)
    return rules


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

_pattern_cache: dict[str, re.Pattern[str]] = {}


def term_pattern(term: str) -> re.Pattern[str]:
    """
    Compile one blocked term to its case-insensitive, boundary-anchored regex.

    Public because `tests/test_compliance_filter.py` asserts the anchors are
    present on every compiled pattern -- the mutation that reintroduces the old
    substring filter is a one-character edit here, and it should be a test
    failure rather than a review finding.
    """
    cached = _pattern_cache.get(term)
    if cached is not None:
        return cached
    words = [w for w in re.split(r"[\s\-_]+", term.strip()) if w]
    if not words:
        raise ComplianceRulesUnloadable(f"empty blocked term in the asset record")
    body = _WORD_SEPARATOR.join(re.escape(w) for w in words)
    inflection = "|".join(re.escape(s) for s in INFLECTION_SUFFIXES)
    pattern = re.compile(rf"\b{body}(?:{inflection})?\b", re.IGNORECASE)
    _pattern_cache[term] = pattern
    return pattern


def _scan(caption: str, terms: Iterable[str], tier: str, rules: ComplianceRules):
    for term in terms:
        match = term_pattern(term).search(caption)
        if match:
            yield TermHit(
                term=term,
                tier=tier,
                source=rules.term_sources.get(term, "unknown"),
                matched=match.group(0),
            )


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------


def check_caption(
    caption: str,
    *,
    platform: str,
    rules: ComplianceRules | None = None,
    asset_slug: str | None = None,
    conn: Any = None,
) -> ComplianceVerdict:
    """
    Judge one caption for one platform.

    `platform` is required and validated against the asset record's own channel
    list. A typo'd platform silently skipping the disclosure requirement is how
    D-49 gets disabled for the one channel that needs it, so an unknown platform
    raises rather than defaulting to the permissive branch.

    `conn` is optional and diagnostic only: DENY and REVIEW each write their own
    event category so an operator can distinguish "we blocked something" from
    "something needs a human". A logging failure never changes the verdict.
    """
    if rules is None:
        if asset_slug is None:
            raise ValueError(
                "check_caption needs either loaded rules or an asset_slug. "
                "There is no default asset: guessing which compliance record "
                "applies is the one thing this function must never do."
            )
        rules = load_compliance_rules(asset_slug)

    platform = platform.strip().lower()
    if platform not in rules.known_platforms:
        raise ValueError(
            f"unknown platform {platform!r} for asset {rules.asset_slug!r}; "
            f"the record knows {sorted(rules.known_platforms)}. Refusing to "
            f"judge a caption against a channel whose disclosure rule is "
            f"unknown."
        )

    text = caption or ""
    hits = tuple(_scan(text, rules.deny_terms, "deny", rules)) + tuple(
        _scan(text, rules.review_terms, "review", rules)
    )

    reasons: list[str] = [f"blocked_term:{h.term}" for h in hits if h.tier == "deny"]
    review_reasons = [f"review_term:{h.term}" for h in hits if h.tier == "review"]

    if (
        platform in rules.caption_disclosure_platforms
        and AI_DISCLOSURE_CAPTION_MARKER not in text.lower()
    ):
        # D-49. Enforced HERE as well as in publish/guard.py on purpose: the
        # guard refuses at the boundary, which is correct but late -- by then
        # the image is generated, composited, signed and uploaded. Catching it
        # at compliance time means the two REQ-002 points agree and the wasted
        # spend never happens.
        reasons.append("disclosure_missing")

    if reasons:
        status = DENY
    elif review_reasons:
        status = REVIEW
        reasons = review_reasons
    else:
        status = PASS

    verdict = ComplianceVerdict(
        status=status,
        platform=platform,
        hits=hits,
        reasons=tuple(reasons),
    )

    if status == DENY:
        _log(conn, "generation.compliance_denied", verdict, rules)
    elif status == REVIEW:
        _log(conn, "generation.compliance_review", verdict, rules)
    return verdict


def _log(
    conn: Any, category: str, verdict: ComplianceVerdict, rules: ComplianceRules
) -> None:
    """
    Write the forensic event, but never let logging break the verdict.

    Same contract as `generation/higgsfield_cli.py::_log`: a dead pool
    connection at the moment a compliance hit fires would otherwise convert an
    observation into an outage, and would do it while refusing a caption.
    """
    if conn is None:
        return
    try:
        from db.client import log_event

        log_event(
            conn,
            category,
            asset_slug=rules.asset_slug,
            platform=verdict.platform,
            reasons=list(verdict.reasons),
            hits=[hit.to_json() for hit in verdict.hits],
        )
    except Exception:  # noqa: BLE001 - diagnostics must not mask the real fault
        pass
