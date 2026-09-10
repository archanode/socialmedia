"""
The real 15-20 persona panel (D-62), its evidence floor, and criterion 1's
defence proved by TYPE SHAPE rather than by scanning values.

WHAT THIS FILE IS ACTUALLY GUARDING
-----------------------------------
Criterion 1 says a persona carries no identifiable individual attribute. There
are two ways to hold that and only one of them survives contact with a later
session:

  * A RUNTIME FILTER that inspects each value and rejects anything shaped like a
    name or a handle. That is a blocklist. This project has already learned
    twice what blocklists miss -- the banned-hashtag lists no platform has ever
    published (CLAUDE.md, `[F]`), and the first draft of the REQ-003 engagement
    scan whose vocabulary was airtight everywhere except the two most natural
    spellings of the forbidden feature.

  * FIELD ABSENCE. There is nowhere to put one. Every field of every record in
    `sandbox/personas.py` is a closed `Literal` vocabulary or a bounded numeric
    count, so a name, a handle, a follower count or a link to somebody's post is
    not a member of any of them and cannot be made one without editing that file
    -- a visible, reviewable act rather than a value slipping past a filter.

`learning/evidence.py`'s `OwnEvidence` is the precedent: its blended alpha and
beta are ABSENT rather than merely unused, for exactly this reason.

WHY THE WALK IS RECURSIVE AND WHY IT HAS FLOORS
-----------------------------------------------
Seven checks in this codebase have passed while examining nothing. A loop over
an empty collection passes every assertion inside it, so every walk below
asserts it walked something -- a non-zero dataclass count, a non-zero field
count per record, `PersonaRecord` present by name -- and
`test_the_field_shape_predicate_reports_every_planted_identifying_field` runs
the REAL predicate against a planted record to prove it can go red.

The walk is recursive because `AggregateCohort` holds a tuple of
`AudienceSegment`s. A non-recursive walk would see `tuple[AudienceSegment, ...]`,
fail to classify it, and either pass it (blind to every field inside) or reject
it (and then nothing could be nested at all).

WHY THE INPUT TYPE IS WALKED TOO, NOT JUST `PersonaRecord`
----------------------------------------------------------
`research.tagging.TrustedPattern` -- the shape the aggregate producer actually
emits -- carries `post_ids` and `competitor_ids`, because the research digest's
traceability contract needs a row id per claim. Those are individual references.
The boundary where they are DROPPED is `sandbox.personas`' own input type, one
step earlier than `PersonaRecord`, so identity never enters the package at all.
A test that walked only the output record would be blind to a cohort type that
carried a competitor handle in and merely happened not to use it.
"""

from __future__ import annotations

import ast
import dataclasses
import pathlib
import typing

import pytest

from research import tagging
from sandbox import personas as sandbox_personas
from sandbox.personas import (
    AggregateCohort,
    AudienceSegment,
    InsufficientAggregateEvidence,
    PERSONA_MIN_AGGREGATE_POSTS,
    PERSONA_MIN_CREATORS,
    PERSONA_PANEL_MAX,
    PERSONA_PANEL_MIN,
    PersonaRecord,
    build_personas,
    fixture_cohort,
)

PERSONAS_SOURCE = pathlib.Path(sandbox_personas.__file__)


# ---------------------------------------------------------------------------
# The field-shape predicate -- written here, not imported from the thing it
# checks. A scan that takes its rule FROM its subject can be disarmed by
# editing its subject (tests/test_sandbox_writer.py's own discipline).
# ---------------------------------------------------------------------------

#: Types a field may be. Everything else is open by default -- `str`, `dict`,
#: `list`, `Any`, `object`, `Optional[...]`, a union, a bare `tuple`. Fail
#: CLOSED: an unrecognised annotation is reported, never waved through, because
#: the whole value of this check is that a NEW kind of field has to be argued
#: for rather than defaulted in.
_CLOSED_SCALARS = (int, float, bool)


def _module_dataclasses(module) -> tuple[type, ...]:
    return tuple(
        obj
        for obj in vars(module).values()
        if isinstance(obj, type)
        and dataclasses.is_dataclass(obj)
        and obj.__module__ == module.__name__
    )


def _is_closed(hint, *, owner_module: str, seen: frozenset[str]) -> bool:
    """True iff `hint` has nowhere an individual's identity could be put."""
    if hint in _CLOSED_SCALARS:
        return True

    origin = typing.get_origin(hint)

    if origin is typing.Literal:
        members = typing.get_args(hint)
        return bool(members) and all(isinstance(m, (str, int, bool)) for m in members)

    if origin is tuple:
        args = typing.get_args(hint)
        # Homogeneous `tuple[X, ...]` only. A heterogeneous tuple is a record
        # with no field names, which is a worse place to hide a handle.
        if len(args) == 2 and args[1] is Ellipsis:
            return _is_closed(args[0], owner_module=owner_module, seen=seen)
        return False

    if isinstance(hint, type) and dataclasses.is_dataclass(hint):
        if hint.__module__ != owner_module:
            return False  # a foreign record is not this file's to vouch for
        if hint.__qualname__ in seen:
            return True  # cycle; already being checked further up the stack
        return not _field_shape_failures(
            hint, seen=seen | {hint.__qualname__}
        )

    return False


def _field_shape_failures(record: type, *, seen: frozenset[str] = frozenset()) -> list[str]:
    """Every field of `record` that could hold an individual's identity."""
    hints = typing.get_type_hints(record)
    failures: list[str] = []
    fields = dataclasses.fields(record)
    assert fields, f"{record.__qualname__} has no fields; this walk would be vacuous"
    for field in fields:
        hint = hints[field.name]
        if not _is_closed(hint, owner_module=record.__module__, seen=seen):
            failures.append(f"{record.__qualname__}.{field.name}: {hint!r}")
    return failures


# ---------------------------------------------------------------------------
# 1. Criterion 1, by type shape
# ---------------------------------------------------------------------------


def test_persona_schema_has_no_individual_identifying_field():
    """
    THE criterion 1 proof. Every record in `sandbox/personas.py`, every field.

    Not just `PersonaRecord`: a cohort type carrying a competitor handle in
    would put identity inside the package whether or not a persona ever showed
    it, and the point of field absence is that there is no such place anywhere.
    """
    records = _module_dataclasses(sandbox_personas)
    assert len(records) >= 3, (
        f"expected the panel's record types (persona, segment, cohort); found "
        f"{[r.__qualname__ for r in records]}. A walk over one record is a walk "
        f"that stopped covering the module."
    )
    assert PersonaRecord in records
    assert AudienceSegment in records
    assert AggregateCohort in records

    failures: list[str] = []
    for record in records:
        assert record.__dataclass_params__.frozen, (
            f"{record.__qualname__} is mutable; a field's value can be assigned "
            f"after construction, which is the same hole with an extra step"
        )
        failures.extend(_field_shape_failures(record))

    assert not failures, (
        "these fields could hold an individual's name, handle or post "
        f"reference: {failures}. Criterion 1 (D-53.2) is enforced by there "
        "being nowhere to put one -- not by a filter that looks for one."
    )


def test_the_field_shape_predicate_reports_every_planted_identifying_field():
    """
    THE NEGATIVE CONTROL. A predicate that has never said no is a predicate
    nobody has evidence is looking.

    Each planted field is a real shape identity arrives in: a handle, a display
    name, an optional one, a link to somebody's post, a free-form bag, a
    follower count precise enough to be a fingerprint in a niche.
    """

    @dataclasses.dataclass(frozen=True)
    class Planted:
        age_bracket: typing.Literal["18_24", "25_34"]  # closed: must NOT flag
        handle: str
        display_name: str | None
        post_url: str
        extra: dict[str, str]
        follower_count: list[int]

    failures = _field_shape_failures(Planted)
    flagged = {f.split(": ", 1)[0].rsplit(".", 1)[-1] for f in failures}
    assert flagged == {
        "handle",
        "display_name",
        "post_url",
        "extra",
        "follower_count",
    }, failures


def test_the_field_shape_predicate_accepts_the_real_record():
    """
    The other half of the control. A predicate that rejects everything would
    pass the test above and prove nothing about the shape it is guarding.
    """
    assert _field_shape_failures(PersonaRecord) == []


def test_no_module_in_the_sandbox_package_can_reach_a_scraper():
    """
    "FIXTURE-based in this phase" asserted structurally, not promised in prose.

    A live scrape here would be this system's first unsupervised contact with
    third-party channels and sits directly against D-53.2's GDPR line. REQ-013
    also puts every scrape behind the identity-isolated `research/` worker, so
    a browser driver imported into `sandbox/` is a second scraping path by
    definition -- whether or not it is called today.
    """
    forbidden = {
        "nodriver",
        "zendriver",
        "camoufox",
        "playwright",
        "selenium",
        "requests",
        "httpx",
        "urllib.request",
        "research.scrape_ingest",
        "research.selectors",
        "research.selector_heal",
        "research.worker_launch",
        "research.identity",
        "research.egress",
    }
    files = sorted(pathlib.Path(sandbox_personas.__file__).parent.glob("*.py"))
    assert len(files) >= 3, f"the sandbox package scan sees only {files}"

    seen_imports: set[str] = set()
    offences: list[str] = []
    for path in files:
        for name, lineno in _imported_names(path.read_text(encoding="utf-8")):
            seen_imports.add(name)
            if name in forbidden or any(
                name.startswith(f"{f}.") for f in forbidden
            ):
                offences.append(f"{path.name}:{lineno} imports {name}")

    assert seen_imports, "the import walk found no imports at all; it is vacuous"
    assert not offences, offences


def test_the_scraper_import_scan_catches_a_planted_import():
    """The floor for the scan above, run against a real violation."""
    planted = "import dataclasses\nimport nodriver\nfrom research import identity\n"
    names = {name for name, _line in _imported_names(planted)}
    assert "nodriver" in names
    assert "research.identity" in names


def _imported_names(source: str) -> list[tuple[str, int]]:
    """Every module name an `import` statement in `source` brings in."""
    found: list[tuple[str, int]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.module, node.lineno))
            found.extend(
                (f"{node.module}.{alias.name}", node.lineno) for alias in node.names
            )
    return found


# ---------------------------------------------------------------------------
# 2. The evidence floor
# ---------------------------------------------------------------------------


def _segment(
    age: str = "25_34",
    interest: str = "card_games",
    engagement: str = "medium",
    *,
    posts: int,
    creators: int,
) -> AudienceSegment:
    return AudienceSegment(
        age_bracket=age,  # type: ignore[arg-type]
        interest=interest,  # type: ignore[arg-type]
        engagement_bucket=engagement,  # type: ignore[arg-type]
        observed_posts=posts,
        observed_creators=creators,
    )


def _cohort(n_segments: int, *, posts_each: int = 120, creators: int = 4) -> AggregateCohort:
    """A floor-clearing cohort of `n_segments` distinct segments."""
    ages = typing.get_args(typing.get_type_hints(PersonaRecord)["age_bracket"])
    interests = typing.get_args(typing.get_type_hints(PersonaRecord)["interest"])
    buckets = typing.get_args(typing.get_type_hints(PersonaRecord)["engagement_bucket"])
    combos = [(a, i, b) for a in ages for i in interests for b in buckets]
    assert len(combos) >= n_segments, "not enough distinct combinations to build with"
    return AggregateCohort(
        segments=tuple(
            _segment(a, i, b, posts=posts_each, creators=creators)
            for a, i, b in combos[:n_segments]
        )
    )


def test_a_cohort_below_the_post_floor_refuses_by_name():
    thin = AggregateCohort(
        segments=(_segment(posts=PERSONA_MIN_AGGREGATE_POSTS - 1, creators=9),)
    )
    with pytest.raises(InsufficientAggregateEvidence) as caught:
        build_personas(thin)
    message = str(caught.value)
    assert str(PERSONA_MIN_AGGREGATE_POSTS) in message, message
    assert "post" in message.lower(), message


def test_a_cohort_below_the_creator_floor_refuses_by_name():
    """
    Volume is not diversity. A cohort of one competitor's audience clears any
    post floor and is still one competitor's audience -- twenty clones, which
    is precisely the confident-looking-thin-cohort failure (T-08-11).
    """
    single_creator = AggregateCohort(
        segments=tuple(
            _segment(posts=200, creators=PERSONA_MIN_CREATORS - 1)
            for _ in range(4)
        )
    )
    with pytest.raises(InsufficientAggregateEvidence) as caught:
        build_personas(single_creator)
    message = str(caught.value)
    assert str(PERSONA_MIN_CREATORS) in message, message
    assert "creator" in message.lower(), message


def test_an_empty_cohort_refuses_rather_than_returning_an_empty_panel():
    with pytest.raises(InsufficientAggregateEvidence):
        build_personas(AggregateCohort(segments=()))


def test_the_floor_is_the_actual_boundary_not_a_coincidence():
    """
    One post either side of the line. A floor asserted only far below its
    threshold is a floor whose threshold nobody has checked.
    """
    at = AggregateCohort(
        segments=(
            _segment(posts=PERSONA_MIN_AGGREGATE_POSTS, creators=PERSONA_MIN_CREATORS),
        )
    )
    assert len(build_personas(at)) >= PERSONA_PANEL_MIN

    below = AggregateCohort(
        segments=(
            _segment(
                posts=PERSONA_MIN_AGGREGATE_POSTS - 1, creators=PERSONA_MIN_CREATORS
            ),
        )
    )
    with pytest.raises(InsufficientAggregateEvidence):
        build_personas(below)


def test_the_creator_count_is_not_summed_across_segments():
    """
    Summing `observed_creators` would count one competitor once per segment it
    appears in -- which is exactly how a ONE-creator cohort clears a creator
    floor of three. The cohort's creator evidence is therefore the largest
    single-segment count, a genuine lower bound on distinct creators.
    """
    one_creator_everywhere = AggregateCohort(
        segments=tuple(
            _segment(posts=100, creators=1)
            for _ in range(PERSONA_MIN_CREATORS + 2)
        )
    )
    assert one_creator_everywhere.creator_evidence == 1
    with pytest.raises(InsufficientAggregateEvidence):
        build_personas(one_creator_everywhere)


def test_the_aggregate_floor_is_derived_from_this_projects_own_pattern_floor():
    """
    The floor is not a number somebody liked. It is the largest panel D-62
    permits, times the smallest amount of evidence this codebase already trusts
    a single aggregate claim to rest on (`research.tagging.PATTERN_MIN_EXAMPLES`).

    Asserted rather than commented, because the two constants live in different
    modules and either can be edited without the other.
    """
    assert PERSONA_MIN_AGGREGATE_POSTS == PERSONA_PANEL_MAX * tagging.PATTERN_MIN_EXAMPLES
    assert PERSONA_MIN_AGGREGATE_POSTS != tagging.PATTERN_MIN_EXAMPLES, (
        "a thematically close question, deliberately not the same number"
    )
    assert PERSONA_MIN_CREATORS > tagging.PATTERN_MIN_CREATORS, (
        "a panel is a claim about a POPULATION, so it takes the upper bound of "
        "the roadmap's 2-3 creator range where the pattern floor took the lower"
    )


# ---------------------------------------------------------------------------
# 3. D-62: always 15-20
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("n_segments", [1, 2, 5, 14, 15, 16, 19, 20, 21, 40])
def test_build_personas_always_returns_a_panel_within_d62s_range(n_segments):
    panel = build_personas(_cohort(n_segments))
    assert PERSONA_PANEL_MIN <= len(panel) <= PERSONA_PANEL_MAX, (
        f"{n_segments} segments produced {len(panel)} personas; D-62 sets the "
        f"panel at {PERSONA_PANEL_MIN}-{PERSONA_PANEL_MAX}"
    )
    assert all(isinstance(p, PersonaRecord) for p in panel)


def test_d62s_range_is_what_the_constants_say():
    assert (PERSONA_PANEL_MIN, PERSONA_PANEL_MAX) == (15, 20)


def test_every_persona_is_a_real_member_of_the_closed_vocabularies():
    """
    The panel's negative control. Records that satisfied every type assertion
    above while carrying values outside their own `Literal`s would describe no
    persona at all -- `Literal` is not enforced at runtime.
    """
    hints = typing.get_type_hints(PersonaRecord)
    panel = build_personas(fixture_cohort())
    assert panel, "an empty panel would satisfy the loop below vacuously"
    for persona in panel:
        for field in dataclasses.fields(PersonaRecord):
            value = getattr(persona, field.name)
            assert value in typing.get_args(hints[field.name]), (field.name, value)


def test_the_panel_mirrors_the_observed_distribution():
    """
    A panel that ignored the evidence it was built from would be 15-20 records
    of nothing. The dominant segment must hold more seats than the rare one.
    """
    cohort = AggregateCohort(
        segments=(
            _segment("25_34", "card_games", "high", posts=900, creators=6),
            _segment("55_plus", "family_content", "low", posts=100, creators=3),
        )
    )
    panel = build_personas(cohort)
    dominant = sum(1 for p in panel if p.interest == "card_games")
    rare = sum(1 for p in panel if p.interest == "family_content")
    assert dominant > rare > 0, (dominant, rare)


def test_every_observed_segment_keeps_a_seat_when_the_panel_has_room():
    """
    REQ-012's principle applied to the panel: diversity is an explicit quota,
    not a by-product of proportional sampling that a dominant segment can
    quietly starve. With room for every segment, every segment gets a seat.
    """
    cohort = AggregateCohort(
        segments=(
            _segment("25_34", "card_games", "high", posts=5000, creators=8),
            _segment("18_24", "casual_puzzle", "medium", posts=60, creators=3),
            _segment("45_54", "daily_deals", "low", posts=40, creators=3),
        )
    )
    panel = build_personas(cohort)
    for segment in cohort.segments:
        assert any(
            p.age_bracket == segment.age_bracket
            and p.interest == segment.interest
            and p.engagement_bucket == segment.engagement_bucket
            for p in panel
        ), f"{segment} was starved out of the panel"


def test_build_personas_is_deterministic():
    """
    Same cohort, same panel. A verdict is only interpretable against the panel
    that produced it (`PERSONA_SET_VERSION`), and a panel that reshuffles per
    call makes two runs of the same variant incomparable for no gain.
    """
    cohort = _cohort(7)
    assert build_personas(cohort) == build_personas(cohort)


def test_the_panel_spans_more_than_one_attention_bracket():
    """
    `attention` is the one attribute no aggregate competitor field supplies, so
    it is spread across the panel rather than correlated with anything. A panel
    that was all `skims` would be encoding a claim nobody has evidence for.
    """
    panel = build_personas(fixture_cohort())
    assert len({p.attention for p in panel}) > 1, sorted(p.attention for p in panel)


def test_the_fixture_cohort_is_named_for_what_it_is_and_clears_the_floor():
    """
    `fixture_cohort` is constructed, not sampled. It clears the floor because a
    fixture that could not build a panel would make every test above vacuous --
    and it is named `fixture_` so no result about any real audience can be read
    off a run that used it.
    """
    cohort = fixture_cohort()
    assert cohort.total_posts >= PERSONA_MIN_AGGREGATE_POSTS
    assert cohort.creator_evidence >= PERSONA_MIN_CREATORS
    assert len(build_personas(cohort)) >= PERSONA_PANEL_MIN
    assert "fixture" in fixture_cohort.__name__


def test_the_module_still_exposes_the_tracer_persona_wave_one_depends_on():
    """08-01's `tests/test_sandbox_pipeline.py` builds its one-persona panel
    from `fixture_persona()`. Extending this module must not remove it."""
    assert isinstance(sandbox_personas.fixture_persona(), PersonaRecord)
