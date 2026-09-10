"""
The persona record: criterion 1 enforced by TYPE SHAPE, not by a runtime filter.

THE RULE, and why it is a type and not a check
------------------------------------------------
Criterion 1 says a persona carries no identifiable individual attribute. The
tempting implementation is a validator that inspects each value and rejects
anything that looks like a name or a handle. That is a BLOCKLIST, and this
project has already learned twice what blocklists miss -- the banned-hashtag
lists that no platform has ever published, and the first draft of the REQ-003
engagement scan whose vocabulary was airtight everywhere except the two most
natural spellings of the forbidden feature.

So the defence here is that THERE IS NOWHERE TO PUT ONE. Every field of
`PersonaRecord` is a closed `Literal` vocabulary of aggregate, categorical
values. A name, a handle, a follower count or a link to somebody's post is not a
member of any of them, and cannot be made one without editing this file -- which
is a visible, reviewable act rather than a value slipping through a filter.

The precedent is `learning/evidence.py`'s `OwnEvidence`, whose blended alpha and
beta are ABSENT rather than merely unused, for exactly this reason:
`test_the_persona_record_has_no_field_an_identifying_attribute_could_occupy`
asserts the absence by walking the annotations, the same "prove absence, not
filter presence" move.

THE PANEL, AND WHERE ITS EVIDENCE MUST COME FROM
------------------------------------------------
D-62 sets the panel at 15-20 personas built from AGGREGATE competitor data.
`build_personas` is that construction, and `PERSONA_MIN_AGGREGATE_POSTS` /
`PERSONA_MIN_CREATORS` are the floor below which it refuses to build one at all
rather than producing a thin panel that looks exactly like a well-evidenced one.

PERSONA CONSTRUCTION IS FIXTURE-BASED IN THIS PHASE. No live scrape of
competitor channels feeds it. That is a standing constraint, not a convenience:
an unattended live scrape would be this system's first unsupervised contact with
third-party channels, and it sits against D-53.2's GDPR line.

**When real aggregate data IS wired in, it MUST arrive through the existing
identity-isolated `research/` scraper worker and a `research/tagging.py`-style
aggregation, per REQ-013. Not a new scraping path, and not a bypass.** This is
written here because the temptation at that moment is to fetch what this module
needs directly -- a second scraper, outside the isolated identity, is REQ-013
broken by an implementer who never saw the requirement. `sandbox/` imports no
browser driver and no `research` scraping module today, and
`tests/test_personas.py::test_no_module_in_the_sandbox_package_can_reach_a_scraper`
is what keeps that true rather than this paragraph.

`fixture_persona()` and `fixture_cohort()` are deliberately named for what they
are. Neither is sampled, neither is derived from any scrape, and no result about
any real audience may be read off a run that used them.
"""

from __future__ import annotations

import dataclasses
from typing import Literal

#: The version stamped on every verdict this persona set produces.
#:
#: A verdict is only interpretable against the panel that produced it -- two
#: verdicts on the same variant from different panels are not comparable, and
#: the calibration job (Plan 08-04) must never pool them as though they were.
#: Stored per row rather than derived at read time, so a panel revision cannot
#: silently re-label the history that preceded it.
#:
#: It is a MODULE constant rather than a field on the record on purpose: a
#: free-text field on `PersonaRecord` would be precisely the open-typed slot the
#: field-absence defence above exists to deny.
#:
#: BUMPED BY PLAN 08-05, IN THE SAME COMMIT THAT WIRED THE REAL PANEL INTO
#: `generate_variant`. The two changes are one change and must never be split.
#:
#: While the pipeline default was `()`, `"08-01-tracer"` was TRUE: no verdict row
#: existed that had not been produced by `fixture_persona()`, so Plan 08-03 was
#: right to leave it -- bumping it early would have made history claim rows came
#: from a panel that had not run. The instant `generate_variant` judges with
#: `build_personas(fixture_cohort())`, the same label becomes false in the
#: SILENT direction: Plan 08-04's calibration compares verdicts WITHIN a version,
#: so one string spanning both panels has it averaging fifteen-persona verdicts
#: together with single-persona ones and reporting a number that means nothing.
#: Nothing errors. The numbers just stop meaning what they say.
#:
#: `tests/test_sandbox_gates.py::test_the_persona_version_cannot_still_claim_the_
#: tracer_once_the_real_panel_is_wired` ties the two facts together so the split
#: is a RED test rather than a quiet corruption of the calibration record.
PERSONA_SET_VERSION = "08-05-panel-fixture-cohort"

#: Aggregate audience attributes. Each one is a bracket or a bucket that
#: describes a POPULATION, and none of them can be narrowed to a person.
AgeBracket = Literal["18_24", "25_34", "35_44", "45_54", "55_plus"]

#: Stated-interest categories, from the same closed vocabulary the tagging tier
#: uses for aggregate patterns. A category, never a page, a creator or a handle.
InterestCategory = Literal[
    "card_games",
    "casual_puzzle",
    "sports_fandom",
    "daily_deals",
    "family_content",
]

#: Aggregate engagement-rate bucket. A BUCKET, deliberately, not a rate: a
#: sufficiently precise engagement rate paired with a niche interest is
#: identifying in the way a bracket is not.
EngagementBucket = Literal["low", "medium", "high"]

#: How much scrolling the persona does before it decides. An aggregate
#: behavioural bracket, and the only attribute here that is about the ACT of
#: viewing rather than the viewer.
AttentionBracket = Literal["skims", "reads", "studies"]

#: The same vocabulary as a tuple, so the panel can SPREAD across it.
#:
#: No aggregate competitor field this project collects measures attention, so
#: there is no observed distribution to mirror. Spreading is the "we are not
#: claiming anything" choice: a panel that was all `skims` would be encoding an
#: unevidenced correlation between attention and whatever else varies, which is
#: the `[F]`-promoted-to-fact move CLAUDE.md names as this project's most likely
#: death arriving through an implementation detail.
ATTENTION_BRACKETS: tuple[AttentionBracket, ...] = ("skims", "reads", "studies")


@dataclasses.dataclass(frozen=True)
class PersonaRecord:
    """
    One synthetic audience member, described entirely in closed vocabularies.

    Frozen, because a mutable record can be given a field's value after
    construction -- the same hole the closed types close, with one extra step.

    Every field below is a `Literal`. That is the invariant this class exists to
    hold, and it is asserted by a test that walks the annotations rather than
    trusted to review: an open type (`str`, `dict`, `list`, `Any`) added here
    would be a place an identifiable individual attribute could live, and
    criterion 1 would then rest on nobody putting one there.
    """

    age_bracket: AgeBracket
    interest: InterestCategory
    engagement_bucket: EngagementBucket
    attention: AttentionBracket


# ---------------------------------------------------------------------------
# The aggregate evidence a panel may be built from
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class AudienceSegment:
    """
    One aggregate slice of an observed competitor audience, WITH its evidence.

    The evidence counts travel with the slice rather than being re-derivable,
    for `research.tagging.TrustedPattern`'s reason: a claim whose support cannot
    be named is exactly the plausible, uncheckable sentence this project exists
    not to produce.

    Note what is NOT here, and note that it is a deliberate subtraction rather
    than an omission. `TrustedPattern` -- the shape the aggregate producer
    actually emits -- carries `post_ids` and `competitor_ids`, because the
    research digest needs a row id per claim. THIS type carries counts only.
    That is where an individual's identity is dropped: at the sandbox's INPUT
    boundary, one step earlier than `PersonaRecord`, so identity never enters
    this package at all rather than entering and then going unused.
    """

    age_bracket: AgeBracket
    interest: InterestCategory
    engagement_bucket: EngagementBucket

    #: Aggregate posts observed in this slice.
    observed_posts: int

    #: Distinct competitors contributing to this slice.
    observed_creators: int


@dataclasses.dataclass(frozen=True)
class AggregateCohort:
    """The whole observed cohort a panel is drawn from."""

    segments: tuple[AudienceSegment, ...]

    @property
    def total_posts(self) -> int:
        """Aggregate posts across every slice."""
        return sum(segment.observed_posts for segment in self.segments)

    @property
    def creator_evidence(self) -> int:
        """
        A LOWER BOUND on the distinct competitors behind this cohort.

        The largest single-slice count, not the sum. Summing would count one
        competitor once per slice it appears in -- which is precisely how a
        ONE-competitor cohort clears a three-competitor floor, and a floor that
        the thinnest possible input clears is not a floor.

        `max` is conservative in the safe direction: it can only UNDERSTATE the
        real number of distinct creators, so a cohort it lets through has at
        least this many.
        """
        return max((segment.observed_creators for segment in self.segments), default=0)


class InsufficientAggregateEvidence(ValueError):
    """
    The cohort is too thin to build a panel from, so no panel is built.

    Raised, never degraded into a small or hedged panel. `research/tagging.py`'s
    rule is the precedent and the reason: "a pattern below the floor is ABSENT,
    not hedged". A fifteen-persona panel built from six posts is
    indistinguishable, downstream, from one built from six thousand -- the
    verdict row records the panel VERSION, not the panel's evidence -- so the
    thin panel's weakness would be invisible at exactly the moment somebody
    correlated its predictions against reality (criterion 3).
    """


# ---------------------------------------------------------------------------
# The trust floor
# ---------------------------------------------------------------------------

#: D-62's panel bounds. Not tuning knobs: the operator chose 15-20 over a 5-7
#: default at roughly 3x per-post LLM spend, buying more calibration signal for
#: criterion 3 rather than more veto power (the sandbox has none -- D-61).
PERSONA_PANEL_MIN = 15
PERSONA_PANEL_MAX = 20

#: Minimum aggregate posts behind a cohort before a panel may be built from it.
#:
#: DERIVED, not chosen: `PERSONA_PANEL_MAX` seats times
#: `research.tagging.PATTERN_MIN_EXAMPLES` (5), the smallest amount of evidence
#: this codebase already trusts a single aggregate claim to rest on. Every seat
#: in the largest panel D-62 permits should stand on at least as much evidence
#: as this project's own weakest trusted pattern.
#:
#: The derivation is ASSERTED in `tests/test_personas.py`, not just described
#: here, because the two constants live in different modules and either can be
#: edited without the other. It is a thematically close but numerically distinct
#: trust question, so it is a floor of our own rather than a copy of theirs.
#:
#: `research.tagging` is deliberately NOT imported to compute this. That module
#: pulls in `config.settings` and `db.spend_guard`, and a package whose job is
#: typed records should not acquire a spend guard in its import graph.
PERSONA_MIN_AGGREGATE_POSTS = 100

#: Minimum distinct competitors behind a cohort. Volume is not diversity.
#:
#: `research/tagging.py` took the LOWER bound of the roadmap's "2-3 creators"
#: range because the conservative end of a stated range needs no argument of our
#: own. This takes the UPPER bound, and the difference is the difference in the
#: claim: a trusted pattern is a claim about a repeated PATTERN, where one
#: creator repeating something is still a real observation of that pattern. A
#: panel is a claim about a POPULATION, and what a one- or two-competitor cohort
#: most easily produces is twenty clones of one competitor's followers wearing
#: the costume of an audience (T-08-11).
#:
#: Unlike tagging's floors this one does NOT gate what reaches a strategy -- the
#: sandbox is advisory (D-61) and REQ-033 forbids its output from becoming a KPI
#: -- so it stays a module constant rather than moving to
#: `config/invariants.yaml`. Were the sandbox ever given authority, that would
#: change, and this comment is where to notice it.
PERSONA_MIN_CREATORS = 3


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------


def _segment_rank(segment: AudienceSegment) -> tuple:
    """Most-evidenced first, ties broken by the values themselves.

    A total order over the segment's own contents, so two runs over the same
    cohort produce the same panel in the same order. A verdict is interpretable
    only against the panel that produced it, and a panel that reshuffled per
    call would make two runs of the same variant incomparable for no gain.
    """
    return (
        -segment.observed_posts,
        -segment.observed_creators,
        segment.age_bracket,
        segment.interest,
        segment.engagement_bucket,
    )


def _seats(cohort: AggregateCohort, target: int) -> list[tuple[AudienceSegment, int]]:
    """
    Allocate `target` seats across the cohort's segments.

    Largest-remainder over observed volume, but with ONE SEAT RESERVED for every
    segment before any proportional allocation happens. That reservation is
    REQ-012's principle applied to the panel: diversity is an explicit quota,
    not a by-product of proportional sampling that a dominant segment can
    quietly starve as its share grows. Purely proportional allocation would give
    a 40-post segment beside a 5000-post one a rounded-down zero, and the panel
    would then be twenty variations of the majority.

    When the cohort has MORE segments than the panel has seats, the panel takes
    the best-evidenced `target` of them, one seat each. Nothing else is
    defensible: at that point every seat is already a distinct observed slice.
    """
    ranked = sorted(cohort.segments, key=_segment_rank)

    if len(ranked) >= target:
        return [(segment, 1) for segment in ranked[:target]]

    seats = [1] * len(ranked)
    remaining = target - len(ranked)
    total = sum(segment.observed_posts for segment in ranked)

    if remaining and total:
        exact = [segment.observed_posts * remaining / total for segment in ranked]
        floors = [int(value) for value in exact]
        short = remaining - sum(floors)
        # Largest fractional remainder first; index breaks ties, and `ranked` is
        # already a total order, so this is deterministic.
        order = sorted(
            range(len(ranked)), key=lambda i: (-(exact[i] - floors[i]), i)
        )
        for index in order[:short]:
            floors[index] += 1
        seats = [seat + extra for seat, extra in zip(seats, floors)]

    return list(zip(ranked, seats))


def build_personas(cohort: AggregateCohort) -> tuple[PersonaRecord, ...]:
    """
    The 15-20 persona panel (D-62), built from AGGREGATE evidence or not at all.

    Deterministic and arithmetic. NOT a model call, and deliberately so: this
    runs per panel, but CLAUDE.md's cost rule for stages 3-5 is what governs the
    stage it feeds, where 15-20 bounded calls per post already make the sandbox
    the most call-dense thing in the system. Spending model calls to INVENT the
    panel as well would put a second open-ended cost surface upstream of the
    first, for a construction that is a distribution and a sort.

    Refuses below the floor. See `InsufficientAggregateEvidence` for why the
    refusal is loud rather than a smaller panel.
    """
    if cohort.total_posts < PERSONA_MIN_AGGREGATE_POSTS:
        raise InsufficientAggregateEvidence(
            f"the cohort carries {cohort.total_posts} aggregate posts and "
            f"PERSONA_MIN_AGGREGATE_POSTS is {PERSONA_MIN_AGGREGATE_POSTS}. A "
            f"panel is not built from thinner evidence, because a thin panel is "
            f"indistinguishable downstream from a well-evidenced one."
        )
    if cohort.creator_evidence < PERSONA_MIN_CREATORS:
        raise InsufficientAggregateEvidence(
            f"the cohort evidences {cohort.creator_evidence} distinct creators "
            f"and PERSONA_MIN_CREATORS is {PERSONA_MIN_CREATORS}. Volume is not "
            f"diversity: a cohort this narrow yields clones of one competitor's "
            f"followers, not an audience."
        )

    target = min(PERSONA_PANEL_MAX, max(PERSONA_PANEL_MIN, len(cohort.segments)))

    panel: list[PersonaRecord] = []
    for segment, seats in _seats(cohort, target):
        for _ in range(seats):
            panel.append(
                PersonaRecord(
                    age_bracket=segment.age_bracket,
                    interest=segment.interest,
                    engagement_bucket=segment.engagement_bucket,
                    # Spread, not sampled: nothing observed measures attention.
                    attention=ATTENTION_BRACKETS[len(panel) % len(ATTENTION_BRACKETS)],
                )
            )

    return tuple(panel)


def fixture_cohort() -> AggregateCohort:
    """
    A CONSTRUCTED aggregate cohort. From no data, for tests and the tracer.

    Named `fixture_` for the same reason as `fixture_persona` below: it is not
    sampled, it is not derived from any scrape, and no claim about any real
    audience may be read off a run that used it. It clears both floors because a
    fixture that could not build a panel would make every test that depends on
    it vacuous.

    The numbers are plausible shapes, not measurements. When real aggregate data
    arrives it arrives through `research/`, per the module docstring.
    """
    return AggregateCohort(
        segments=(
            AudienceSegment("25_34", "card_games", "high", 420, 6),
            AudienceSegment("35_44", "card_games", "medium", 310, 5),
            AudienceSegment("45_54", "card_games", "low", 180, 4),
            AudienceSegment("18_24", "casual_puzzle", "high", 260, 5),
            AudienceSegment("25_34", "casual_puzzle", "medium", 150, 4),
            AudienceSegment("55_plus", "daily_deals", "medium", 130, 3),
            AudienceSegment("35_44", "family_content", "low", 90, 3),
            AudienceSegment("18_24", "sports_fandom", "medium", 70, 3),
        )
    )


def fixture_persona() -> PersonaRecord:
    """
    ONE constructed persona, for this plan's tracer and for nothing else.

    Hand-written, from no data. It exists so the end-to-end path -- migration,
    record, bounded call, verdict row, pipeline wiring -- can be proven with a
    real object before Plan 08-03 builds the real panel. No claim about any
    audience may be drawn from a run that used it.
    """
    return PersonaRecord(
        age_bracket="25_34",
        interest="card_games",
        engagement_bucket="medium",
        attention="skims",
    )
