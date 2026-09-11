"""
ONE constructed learning cycle, built twice: once with a real effect, once without.

THIS MODULE IS THE PHASE 6 GATE'S CONTROL GROUP, and its whole design is about
one sentence in the roadmap:

    "The same system, fed pure noise at the same volume, does NOT fire a change.
     This negative result is as much the deliverable as the positive one."

A null result is worth exactly nothing if it would also occur with the detector
switched off, and the easiest way to produce a worthless one is to build the
noise fixture and the signal fixture separately. Two builders drift: different
volumes, different windows, a governance value supplied in one and not the
other, and the negative result becomes an artefact of the difference rather than
of the absence of signal. Nobody would notice, and the suite would be green.

So there is ONE builder. `cycle_plan(seed, effect)` is a PURE function -- no
database, no clock, no randomness beyond a seeded `random.Random` -- returning
the complete description of a cycle. `build_cycle` writes that description to
the database and does nothing else. The positive and negative legs call the same
two functions with the same seed, the same volumes and the same governance
values, and differ in ONE ARGUMENT: `effect`.

`tests/test_learning_noise_negative.py::
test_the_two_fixtures_differ_in_the_injected_effect_and_in_nothing_else`
asserts that mechanically, field by field, over the pure plan -- so "the only
difference is the effect" is a measurement rather than a promise.

WHAT "A REAL EFFECT" MEANS HERE
--------------------------------
The effect is injected into the METRIC VALUES, never into a label. A post
carrying the challenger's attribute genuinely gets more views; nothing tells the
scorer which posts those are. The scorer ranks the post against its own
channel's trailing history exactly as it would in production, the fold decides
success from the winsorized composite exactly as it would in production, and
the evidence gate reads a posterior built from those successes. Every step
between the injected number and the promotion decision is production code.

Setting `effect=0.0` removes that and nothing else: the holdout posts are drawn
from the identical distribution, at the identical volume, on the identical days,
with the identical attributes, from the identical seeded generator.

CONSTRUCTED DATA, AND NOT A SMALL AMOUNT OF IT
------------------------------------------------
Production holds zero `metrics_timeseries` rows, zero `post_scores` rows, zero
`posteriors` rows and zero `strategies` rows (re-verified 2026-09-07), and the
two publications this system has ever made were deleted from the platforms
before any metric was collected. EVERY row this module writes was invented by
this module. Nothing here is evidence about content, about attributes, about a
platform or about what works. It is evidence about MECHANISM: that a signal of
this shape reaches a promotion and that noise of the same shape does not.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import random
from typing import Any

from learning.scoring import CENTRAL_METRIC_BY_PLATFORM

__all__ = [
    "BASE_VALUE",
    "CHALLENGER_HOOK",
    "FULL_BLOCKS",
    "SMALL_BLOCKS",
    "EFFECT_STRENGTH",
    "HOLDOUT_POSTS",
    "INCUMBENT_HOOK",
    "NOISE_SEEDS",
    "NOW",
    "PLATFORM",
    "SHORT_OF_MINIMUM_SPAN_DAYS",
    "SPAN_DAYS",
    "PlannedPost",
    "SeededCycle",
    "TEST_FREEZE_CYCLES",
    "TEST_PRECISION",
    "TEST_STEP_CHANGE_SENSITIVITY",
    "TEST_SUPPORT_THRESHOLD",
    "build_cycle",
    "construct_break_series",
    "cycle_plan",
]

#: A fixed "now" so every constructed age is exact rather than clock-dependent.
NOW = dt.datetime(2026, 9, 7, 12, 0, tzinfo=dt.timezone.utc)

PLATFORM = "tiktok"

# ---------------------------------------------------------------------------
# The test-scoped governance values
# ---------------------------------------------------------------------------
#
# ALL FOUR OF THESE ARE NULL IN `config/invariants.yaml` AND ALL FOUR REFUSE ON
# THE PRODUCTION PATH. Every one is supplied EXPLICITLY, from here, at a call
# site that says so -- the convention Phase 5 set for `exploration_floor` and
# 06-02 kept for `evidence_verdict`'s precision. Nothing in this module or in
# any test that imports it writes a number into the invariants file, and
# `tests/test_learning_cycle.py`'s refusal inventory goes RED the day an
# operator sets one, so these values cannot quietly become the system's.

#: REQ-005's precision target, `(credible_level, target_halfwidth)`.
#: `evidence_thresholds` is `{}` on disk, so no KPI has one.
TEST_PRECISION = (0.9, 0.15)

#: REQ-006's support bar. `playbook_rule_threshold` is null on disk. 0.80 is the
#: requirement's own "~80%" with the tilde removed FOR THIS TEST ONLY -- the
#: tilde is exactly why the key exists, and a number chosen here is not a
#: statement about what the operator should choose.
TEST_SUPPORT_THRESHOLD = 0.80

#: REQ-024's MAD multiplier. `step_change_sensitivity` is null on disk.
TEST_STEP_CHANGE_SENSITIVITY = 3.0

#: REQ-024's freeze window, in monthly cycles. `step_change_freeze_cycles` is
#: null on disk.
TEST_FREEZE_CYCLES = 2

# ---------------------------------------------------------------------------
# The cycle's shape
# ---------------------------------------------------------------------------

#: The three blocks, oldest first, and the number of posts in each.
#:
#: HISTORY is the comparator baseline -- REQ-020 ranks a post against its own
#: channel's trailing window, so a cycle with no history is a cycle where every
#: percentile is computed against the posts under test.
#: MOTIVATING is what a proposal could have been made from; it matures BEFORE
#: the challenger row exists.
#: HOLDOUT matures AFTER, so it could not have motivated anything.
#:
#: THE SIZES ARE BOUNDED FROM THREE SIDES AND EVERY BOUND WAS MEASURED.
#:
#: (1) THE HOLDOUT MUST BE A MINORITY OF THE COMPARATOR POOL, and this one was
#: found the hard way. REQ-020 ranks a post against its own channel's trailing
#: window, `SUCCESS_PERCENTILE` is the channel's own MEDIAN, and every post in
#: the cycle is a comparator for every other. So when the boosted block is more
#: than half the channel, THE MEDIAN MOVES INSIDE IT: the bottom of the boosted
#: group ranks below the pool's midpoint and stops counting as a success,
#: however large the lift. Measured at (6, 3, 12) -- 12 boosted of 21 -- the
#: signal leg produced 10 or 11 successes out of 12 depending on the seed, and
#: raising the lift from 5x to 10x did not fix it, because the problem is
#: ordinal and a monotone transform cannot change a rank. At (10, 4, 10) the
#: base block is 14 against 10, the median sits in the base group, and all ten
#: boosted posts succeed on ALL THREE seeds at BOTH lifts. That is the
#: structural fix; inflating the effect would have been the cosmetic one.
#:
#: (2) From below, by the evidence gate: a 10-post holdout that succeeds
#: unanimously gives a 90% credible half-width of 0.1169 against the 0.15 target
#: and a mean of 0.9167 against the 0.80 bar, so the signal leg clears BOTH
#: halves; the same 10 posts split evenly give 0.2288, so the noise leg is
#: refused on sufficiency with a wide margin. At 8 the signal leg's own
#: half-width is 0.1387 -- inside 0.15, but close enough that the pair would be
#: measuring the target rather than the effect.
#:
#: (3) From above, by round-trip cost against a network Postgres (the cost
#: Brief deviation 1 warns about in as many words -- "batch reads, do not
#: chatter per row"). `_comparator_values` originally issued one
#: `_latest_reading` query PER COMPARATOR -- O(n^2) round trips, and a 78-post
#: cycle was MEASURED at 517 seconds per test. The as-of batching
#: (`_readings_as_of`) collapsed the per-comparator chatter to a handful of
#: statements per scored post, but scoring a channel of n posts is still O(n)
#: statements per post, so the bound stays: 24 posts lands under a minute,
#: which is what keeps criterion 2's battery in the default suite where
#: T-06-20 needs it.
HISTORY_POSTS = 10
MOTIVATING_POSTS = 4
HOLDOUT_POSTS = 10

#: The default block sizes as one tuple, for `build_cycle(blocks=...)`.
FULL_BLOCKS = (HISTORY_POSTS, MOTIVATING_POSTS, HOLDOUT_POSTS)

#: A minimal cycle for tests about STRUCTURE rather than about evidence.
#:
#: Stage ordering, the temporal split, the skip of a too-short series, the shape
#: of a scorecard rollup and the four null-key refusals are all properties that
#: do not depend on how many posts there are, and paying the O(n^2) scoring cost
#: to re-demonstrate that would buy nothing. Every test that uses this says so
#: in its own docstring, and NO test that compares the signal and noise legs may
#: use it -- that pair runs at `FULL_BLOCKS` on both sides or it is not a
#: comparison.
SMALL_BLOCKS = (3, 2, 3)

#: The attribute value the challenger's posts carry, and the one everything
#: before it carried. `hook_type` because it is the first of
#: `strategy.correlation.CATEGORICAL_COLUMNS` and therefore the one a reader
#: meets first in the fold's output; nothing depends on which was chosen.
CHALLENGER_HOOK = "question"
INCUMBENT_HOOK = "statement"

#: The base scale of a constructed reading, and the spread around it. Lognormal
#: because view counts are, and because a symmetric generator would make the
#: log transform in `learning.scoring` a no-op and hide any defect in it.
BASE_VALUE = 1000.0
LOG_SIGMA = 0.5

#: The multiplicative lift applied to a holdout post in the POSITIVE cycle.
#:
#: MEASURED, not chosen for comfort, and deliberately NOT raised when the
#: signal leg first came up short. At 4.0 every holdout post outranks the whole
#: base block, all ten clear the success bar on all three seeds, and the
#: resulting Beta(11, 1) has a 90% half-width of 0.1169 against a 0.15 target
#: and a mean of 0.9167 against a 0.80 bar.
#:
#: Doubling it to 9.0 (a 10x lift) was tried and changes NOTHING -- 10 of 10 at
#: both strengths, and 10 or 11 of 12 at both strengths under the old block
#: sizes. That measurement is the reason `HISTORY_POSTS` carries the paragraph
#: it does: the failure was ordinal, a bigger multiplier is a monotone
#: transform, and a monotone transform cannot move a rank. Turning up the effect
#: until a test passes is exactly the move that would have made the positive leg
#: an artefact of its own tuning.
EFFECT_STRENGTH = 4.0

#: The seeds the noise battery runs. THREE, named, because "did not fire" on one
#: draw is a fact about one draw. 06-RESEARCH's criterion-2 row asks for exactly
#: this and for the reason: a single-seed null is indistinguishable from luck.
NOISE_SEEDS = (11, 2027, 90210)

#: Publications are laid out over this many days ending `SPAN_END_DAYS_AGO`
#: before `NOW`.
#:
#: THE WINDOW IS BOUNDED FROM THREE SIDES NOW, AND THE THIRD ONE IS NEW.
#:
#: (1) From below by REQ-004: nothing may be younger than TikTok's 10-day
#: maturation window or it is deferred rather than scored. Hence
#: `SPAN_END_DAYS_AGO = 11`.
#:
#: (2) From above by the 90-day comparison window
#: (`learning.scoring.COMPARISON_WINDOW_DAYS`): a post published earlier than
#: that stops being a comparator for the rest of the cycle, which would change
#: what the ranks mean. The oldest post here sits at `SPAN_DAYS +
#: SPAN_END_DAYS_AGO` = 79 days, inside 90 with room.
#:
#: (3) FROM BELOW BY `learning.step_change.MINIMUM_SPAN_DAYS` (60), AND THIS
#: BOUND REVERSED (06-REVIEW CR-03). It used to be an upper bound: the span was
#: 47 days SPECIFICALLY so the detector could never run, because a long series
#: carrying the lift "would have the detector call the improvement a platform
#: step-change and freeze the promotion". That was true, it was a real defect in
#: the detector, and sizing the fixture under the threshold meant **the
#: roadmap's criterion 1 was proven end to end with one of its four stages
#: structurally unable to fire.** A proof that holds because a component could
#: not run is not a proof of the pipeline; it is a proof of the pipeline minus
#: that component, and the exclusion lived in this comment and in no SUMMARY.
#:
#: The detector was fixed instead: a channel-side RISE is now detected,
#: classified and reported and does NOT write a freeze
#: (`learning.step_change.FREEZE_DIRECTIONS`). So the span is now long enough
#: that `run_stepcheck` genuinely judges this channel, and
#: `test_a_constructed_real_effect_promotes_on_held_out_data_and_rolls_back`
#: asserts it did. 68 days gives 69 days of collected span against a 60-day
#: floor -- clear of the boundary, and still 79 days at the oldest post against
#: the 90-day ceiling.
SPAN_DAYS = 68.0
SPAN_END_DAYS_AGO = 11.0

#: A span deliberately SHORTER than `MINIMUM_SPAN_DAYS`, for the one test whose
#: subject is the too-short refusal itself.
#:
#: Passed explicitly by that test rather than left as the default, which is the
#: whole point: "the detector did not run" is now something a test has to ASK
#: for, not something every fixture in the suite silently inherits.
SHORT_OF_MINIMUM_SPAN_DAYS = 47.0

#: Readings are collected the moment the maturation window closes.
COLLECTION_LAG_DAYS = 10.0


@dataclasses.dataclass(frozen=True)
class PlannedPost:
    """
    One constructed post, fully described, before any database exists.

    Frozen and comparable, because the criterion-2 proof is a field-by-field
    comparison of two plans and a mutable record would let a test compare
    something other than what was built.
    """

    block: str
    index: int
    published_at: dt.datetime
    matured_at: dt.datetime
    collected_at: dt.datetime
    hook_type: str
    #: The CONSTRUCTED metric reading. The one field the injected effect touches.
    value: float


@dataclasses.dataclass(frozen=True)
class SeededCycle:
    """What one written cycle left in the database."""

    seed: int
    effect: float
    asset_id: int
    channel_id: int
    platform: str
    incumbent_id: int
    challenger_id: int
    challenger_created_at: dt.datetime
    history_ids: tuple[int, ...]
    motivating_ids: tuple[int, ...]
    holdout_ids: tuple[int, ...]
    plan: tuple[PlannedPost, ...]

    @property
    def publication_ids(self) -> tuple[int, ...]:
        return self.history_ids + self.motivating_ids + self.holdout_ids


def cycle_plan(
    *,
    seed: int,
    effect: float,
    now: dt.datetime = NOW,
    blocks: tuple[int, int, int] = FULL_BLOCKS,
    span_days: float = SPAN_DAYS,
) -> tuple[PlannedPost, ...]:
    """
    The whole cycle as data. PURE: same arguments, same tuple, no side effects.

    The generator is drawn ONCE, in a fixed order, for every post in the plan --
    including the holdout posts -- and the effect is applied AFTERWARDS as a
    multiplication. That ordering is what makes the two plans comparable: if the
    effect were applied by drawing from a different distribution, the two plans
    would diverge in every subsequent draw and "identical except for the effect"
    would be false in a way no assertion could repair.
    """
    rng = random.Random(seed)
    history, motivating, holdout = blocks
    total = history + motivating + holdout
    step = span_days / (total - 1)

    layout = (
        ("history", history, INCUMBENT_HOOK, False),
        ("motivating", motivating, INCUMBENT_HOOK, False),
        ("holdout", holdout, CHALLENGER_HOOK, True),
    )

    plan: list[PlannedPost] = []
    ordinal = 0
    for block, count, hook, boosted in layout:
        for index in range(count):
            days_ago = SPAN_END_DAYS_AGO + span_days - ordinal * step
            published_at = now - dt.timedelta(days=days_ago)
            matured_at = published_at + dt.timedelta(days=COLLECTION_LAG_DAYS)
            draw = BASE_VALUE * math.exp(rng.gauss(0.0, LOG_SIGMA))
            plan.append(
                PlannedPost(
                    block=block,
                    index=index,
                    published_at=published_at,
                    matured_at=matured_at,
                    collected_at=matured_at,
                    hook_type=hook,
                    value=draw * (1.0 + effect) if boosted else draw,
                )
            )
            ordinal += 1
    return tuple(plan)


def _bulk(conn: Any, prefix: str, columns: int, rows: list[tuple], suffix: str = ""):
    """
    One multi-row INSERT instead of N single-row ones. Returns whatever it selects.

    BULK BECAUSE OF THE NETWORK, not because of the row count. This project's
    Postgres is Supabase over the wire (Brief deviation 1), so a round trip is
    ~80ms and building a cycle row-by-row cost more than scoring it. The
    placeholder string is composed here, which is legal in a test file and would
    not be in a production one -- `tests/test_playbook_writer.py`'s rule D
    scans `PRODUCTION_PACKAGES` plus the repo root and deliberately does not
    reach `tests/`.
    """
    if not rows:
        return []
    placeholder = "(" + ", ".join(["%s"] * columns) + ")"
    values = ", ".join([placeholder] * len(rows))
    flat: list[Any] = [item for row in rows for item in row]
    cursor = conn.execute(f"{prefix} VALUES {values} {suffix}", flat)
    # Only a RETURNING clause produces records; fetching without one raises
    # `ProgrammingError: the last operation didn't produce records`.
    return cursor.fetchall() if "RETURNING" in suffix.upper() else []


#: The five `content_attributes` columns held CONSTANT across a whole cycle.
#:
#: Constant on purpose: the fold builds a belief per (attribute, value) pair, so
#: a second varying column would give the noise leg a second place to
#: accidentally produce a strong belief and would make "the effect is on one
#: attribute" untrue. `hook_type` is the sixth and the only one that varies.
CONSTANT_ATTRIBUTES = (
    "single_image",
    "card_strategy",
    "comment_prompt",
    "short",
    "evening",
)


def _insert_strategy(
    conn: Any,
    *,
    asset_id: int,
    channel_id: int,
    version: int,
    status: str,
    created_at: dt.datetime,
    parent_version_id: int | None = None,
) -> int:
    """
    One CONSTRUCTED channel-level `strategies` row.

    `evidence_refs` is non-empty because `strategies_active_needs_evidence`
    refuses an active row without one and `promote_challenger` refuses a
    challenger without one -- and both refusals are real behaviour this fixture
    must not route around. `[1]` is a fabricated research-finding id and no
    `research_findings` row backs it; the column is JSONB with no foreign key,
    which is what makes that possible and is recorded here rather than relied on
    silently.
    """
    row = conn.execute(
        "INSERT INTO strategies "
        "(asset_id, channel_id, level, version, parent_version_id, "
        " constraints_json, hypotheses_json, status, created_by_agent, "
        " evidence_refs, created_at) "
        "VALUES (%s, %s, 'channel', %s, %s, %s, %s, %s, 'smm', %s, %s) "
        "RETURNING id",
        (
            asset_id,
            channel_id,
            version,
            parent_version_id,
            json.dumps(
                {
                    "posts_per_week": 4,
                    # T-06-15. The BINDING half of REQ-011: what this
                    # strategy's posts look like, in the six columns
                    # `content_attributes` actually has. `_temporal_split`
                    # selects the held-out evidence BY this, so the verdict's
                    # `attribute="strategy"` label describes rows a filter
                    # chose rather than every post on the channel. `hook_type`
                    # is the one column this fixture varies, and
                    # CHALLENGER_HOOK is the value the holdout block carries.
                    "content_attributes": {"hook_type": CHALLENGER_HOOK},
                }
            ),
            json.dumps(
                [
                    {
                        "claim": (
                            "posts opening on a question outperform the "
                            "channel's median (CONSTRUCTED hypothesis)"
                        ),
                        "target_kpi": "composite_score",
                        "threshold": 0.5,
                        "evaluation_window_days": 30,
                    }
                ]
            ),
            status,
            json.dumps([1]),
            created_at,
        ),
    ).fetchone()
    return int(row[0])


def build_cycle(
    conn: Any,
    *,
    seed: int,
    effect: float,
    now: dt.datetime = NOW,
    slug: str = "constructed-cycle",
    blocks: tuple[int, int, int] = FULL_BLOCKS,
    span_days: float = SPAN_DAYS,
) -> SeededCycle:
    """
    Write one whole constructed cycle: asset, channel, posts, readings, strategies.

    WRITES THE PLAN AND NOTHING ELSE. Every value in the database comes from
    `cycle_plan`, so the two legs of the criterion-2 comparison cannot diverge
    here either -- this function has no branch on `effect` at all.

    The challenger's `created_at` sits strictly between the last MOTIVATING
    post's maturity and the first HOLDOUT post's, which is what makes
    `learning_stage._temporal_split` produce the two sets this fixture names. It
    is a fact about the timeline rather than a list handed to the promotion
    call: a fixture that passed the id lists directly would prove the gate reads
    the arguments it is given and nothing about how a production run finds them.
    """
    plan = cycle_plan(
        seed=seed, effect=effect, now=now, blocks=blocks, span_days=span_days
    )

    asset_id = int(
        conn.execute(
            "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
            "RETURNING id",
            (slug, "Constructed Cycle Asset"),
        ).fetchone()[0]
    )
    channel_id = int(
        conn.execute(
            "INSERT INTO channels (asset_id, platform, handle, status) "
            "VALUES (%s, %s, %s, 'active') RETURNING id",
            (asset_id, PLATFORM, f"@{slug}"),
        ).fetchone()[0]
    )

    metric_name = CENTRAL_METRIC_BY_PLATFORM[PLATFORM]

    # FOUR ROUND TRIPS, not four per post. The ids come back in insertion order
    # -- Postgres returns multi-row INSERT ... RETURNING in the order the VALUES
    # list gave -- so the plan and the ids stay aligned without a second query.
    item_ids = [
        int(row[0])
        for row in _bulk(
            conn,
            "INSERT INTO content_items (asset_id, kind, status)",
            3,
            [(asset_id, "video", "published") for _ in plan],
            "RETURNING id",
        )
    ]
    _bulk(
        conn,
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block)",
        7,
        [
            (item_id, post.hook_type, *CONSTANT_ATTRIBUTES)
            for item_id, post in zip(item_ids, plan)
        ],
    )
    publication_ids = [
        int(row[0])
        for row in _bulk(
            conn,
            "INSERT INTO publications (content_item_id, channel_id, "
            "idempotency_key, platform_post_id, ai_disclosed, status, "
            "published_at)",
            7,
            [
                (
                    item_id,
                    channel_id,
                    f"constructed:{slug}:{item_id}",
                    f"post-{item_id}",
                    True,
                    "published",
                    post.published_at,
                )
                for item_id, post in zip(item_ids, plan)
            ],
            "RETURNING id",
        )
    ]
    _bulk(
        conn,
        "INSERT INTO metrics_timeseries "
        "(publication_id, metric_name, value, collected_at)",
        4,
        [
            (publication_id, metric_name, post.value, post.collected_at)
            for publication_id, post in zip(publication_ids, plan)
        ],
    )

    by_block: dict[str, list[int]] = {"history": [], "motivating": [], "holdout": []}
    for publication_id, post in zip(publication_ids, plan):
        by_block[post.block].append(publication_id)

    last_motivating = max(p.matured_at for p in plan if p.block == "motivating")
    first_holdout = min(p.matured_at for p in plan if p.block == "holdout")
    assert last_motivating < first_holdout, (
        "the two blocks overlap in time, so no temporal split can separate them"
    )
    challenger_created_at = last_motivating + (first_holdout - last_motivating) / 2

    incumbent_id = _insert_strategy(
        conn,
        asset_id=asset_id,
        channel_id=channel_id,
        version=1,
        status="active",
        created_at=now - dt.timedelta(days=span_days + SPAN_END_DAYS_AGO + 1),
    )
    challenger_id = _insert_strategy(
        conn,
        asset_id=asset_id,
        channel_id=channel_id,
        version=2,
        status="challenger",
        created_at=challenger_created_at,
    )

    return SeededCycle(
        seed=seed,
        effect=effect,
        asset_id=asset_id,
        channel_id=channel_id,
        platform=PLATFORM,
        incumbent_id=incumbent_id,
        challenger_id=challenger_id,
        challenger_created_at=challenger_created_at,
        history_ids=tuple(by_block["history"]),
        motivating_ids=tuple(by_block["motivating"]),
        holdout_ids=tuple(by_block["holdout"]),
        plan=plan,
    )


def construct_break_series(
    conn: Any,
    *,
    channel_id: int,
    publication_id: int,
    now: dt.datetime = NOW,
    days: int = 70,
    level: float = 1000.0,
    drop_to: float = 0.35,
    break_days: int = 25,
    readings_per_day: int = 3,
    seed: int = 4242,
) -> None:
    """
    A long, dense reading series carrying an injected step-change. For the FREEZE.

    Separate from `cycle_plan` on purpose. A break needs at least
    `MINIMUM_SPAN_DAYS` of span and a sustained departure at the end, and the
    signal-versus-noise fixture deliberately does not have one -- tangling the
    two would mean the criterion-2 comparison also differed in how long its
    series was.

    Attached to ONE publication because `_channel_verdict` reads
    `metrics_timeseries` joined to `publications` on the channel and takes the
    daily median across whatever it finds; nothing in the detector cares how
    many posts the readings belong to, and giving one post a dense series is a
    smaller, more obviously constructed lie than inventing 90 days of posts that
    never existed.

    `readings_per_day` = 3 IS LOAD-BEARING, not tidiness. The detector takes the
    MEDIAN of each day's values, and a cycle fixture laid over the same channel
    contributes at most one reading per day at these block sizes. At one reading
    per day the break series would be outnumbered on exactly the recent days
    that decide the verdict, the daily median would be the midpoint of a broken
    series and an unbroken one, and the break would vanish -- silently, into a
    green test asserting no freeze. Three is a majority of any day this fixture
    can produce; a test asserts the break IS found, so a fixture that grew past
    it fails loudly.
    """
    rng = random.Random(seed)
    metric_name = CENTRAL_METRIC_BY_PLATFORM[PLATFORM]
    rows = [
        (
            publication_id,
            metric_name,
            (level if offset > break_days else level * drop_to)
            * (1.0 + rng.gauss(0.0, 0.06)),
            now - dt.timedelta(days=offset, hours=reading),
        )
        for offset in range(days, 0, -1)
        for reading in range(readings_per_day)
    ]
    _bulk(
        conn,
        "INSERT INTO metrics_timeseries "
        "(publication_id, metric_name, value, collected_at)",
        4,
        rows,
    )
    assert channel_id  # the caller's own bookkeeping; the join is by publication
