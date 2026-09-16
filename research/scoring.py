"""
Competitor outlier scoring: `value / that account's median, same window`.

WHICH VALUE depends on the platform and is recorded per partition -- see
`METRIC_BY_PLATFORM`. Views everywhere a source reports them; ENGAGEMENT
(likes + comments) on Instagram, whose `business_discovery` edge exposes no
view count at all. Before 2026-09-16 this module was views-only, and the first
175 competitor posts the system ever held scored nothing at all because of it.

Criterion 4 in one line, and the whole file is about the two ways that line goes
wrong quietly.

**Wrong denominator GRAIN.** `competitors.platform_handles` is JSONB whose
schema comment reads "one competitor, many platform handles", and
`competitor_posts.platform` is per row -- so a competitor posting to TikTok and
YouTube is the designed normal case. `competitors.median_views` is one column.
A median pooled across two view distributions an order of magnitude apart
calibrates every score by PLATFORM MIX rather than by performance: a TikTok post
at 3x its own TikTok median reads 0.25, a median YouTube post reads 8.3. That is
criterion 4's "big accounts get big numbers" with platform scale substituted for
account scale, and it is worse than the failure the criterion names because the
output still looks like scores. So the denominator lives at
`(competitor_id, platform)` in `competitor_medians` (migration 006), and
`competitors.median_views` is a display-only rollup that nothing here reads.

**Fabricated denominator.** A median over two posts, one of which went viral, is
a float with decimal places and is indistinguishable on sight from a median over
thirty. `competitor_median_min_n` is the floor, it ships NULL, and NULL REFUSES
(REQ-005, REQ-008). Below the floor a partition gets an `InsufficientHistory`
outcome and no score -- per partition, so one platform can refuse while its
sibling scores.

Structural note on how the refusal is implemented
--------------------------------------------------
A refused partition writes a `competitor_medians` row with `median_value` NULL,
and the score UPDATE divides by that column. So refusal falls out of the
ARITHMETIC (`x / NULL IS NULL`) instead of out of a branch somebody has to
remember to write on every future code path through this file.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import logging
import math
import statistics
from typing import Any

from db.client import log_event

__all__ = [
    "BaselineZero",
    "InsufficientHistory",
    "PartitionRefused",
    "ScoredPartition",
    "ScoringConfigNotSet",
    "ScoringRefused",
    "ScoringResult",
    "VIEW_KEY",
    "WINDOW_DAYS",
    "compute_outlier_scores",
    "partition_median",
    "read_views",
]

logger = logging.getLogger(__name__)

#: The trailing window the median is taken over, and the window a scored post
#: must fall inside.
#:
#: 90 days, matching REQ-020's trailing-90-day convention so that "recent" means
#: the same span everywhere in this system. **This is an ADOPTED ASSUMPTION, not
#: a sourced fact** -- 04-RESEARCH logs it as Assumption A3 and is explicit that
#: it is borrowed from a different phase's requirement for consistency rather
#: than independently evidenced for competitor baselines. Recorded here in the
#: same breath as the number so the borrowing stays visible: a shorter window
#: makes the baseline twitchier, a longer one lets a format that stopped working
#: six weeks ago keep propping the denominator up. Neither is measured yet.
WINDOW_DAYS = 90

#: The key `captured_json` carries a view count under, where the source has one.
#:
#: Deliberately ONE key with no alias list. The ingest seams (04-03/04-04's
#: scrapers, 04-05's YouTube API) each know their own source's spelling and
#: normalise at the boundary; an alias table here would be this module guessing
#: at field names for sources that do not exist yet, and a wrong guess reads as
#: "no views" -- which is at least honest -- while a RIGHT guess for the wrong
#: unit (impressions, plays, reach) reads as views and is not.
VIEW_KEY = "views"

#: The measurements a partition may be scored on, IN PREFERENCE ORDER.
#:
#: ADDED 2026-09-16, because a single hardcoded `VIEW_KEY` could not express
#: Instagram. `business_discovery` reports `like_count` and `comments_count`
#: and NOTHING about reach, impressions or plays, so the first 175 competitor
#: posts this system ever held scored ZERO partitions -- every row skipped as
#: "views missing", correctly, with the outlier machinery idle on a full table.
#:
#: NOT AN ALIAS TABLE, which the `VIEW_KEY` comment forbade in advance and was
#: right to: engagement is not views, and an outlier computed on one and
#: labelled the other is this project's top stated risk written into a column.
#: The metric is chosen per partition, RECORDED on the `competitor_medians`
#: row, and carried on the result object, so a 3.0 is always readable as 3x
#: WHAT.
#:
#: RESOLVED FROM THE DATA, NOT FROM THE PLATFORM, and the first version of this
#: change got that wrong. A platform map saying "instagram -> engagement" is
#: false the moment 04-03's scraper runs: it CAN see view counts on Instagram
#: reels, and mapping the platform would have thrown away the better metric and
#: silently rescored a partition the day the source changed. What decides is
#: what the rows actually carry.
METRIC_PREFERENCE: tuple[str, ...] = (VIEW_KEY, "engagement")

#: Why views first: it is the closest thing to reach these sources expose, and
#: reach is what criterion 4's "breakout" means. Engagement is the fallback for
#: a source that cannot report reach at all -- a real measurement of a
#: different thing, not a proxy for the first one, which is why it is labelled
#: rather than substituted.


def resolve_partition_metric(
    available: list[set[str]],
) -> tuple[str | None, str | None]:
    """
    Which metric a partition scores on, given each row's available metrics.

    Returns `(metric, None)` or `(None, reason)`. The rule is UNANIMITY: the
    chosen metric must be present on EVERY usable row in the partition. A
    median over a mixture of units is not a median of anything, and it would be
    a float with decimal places that looks exactly like an honest one -- the
    failure this module's header already calls "fabricated denominator", one
    level down.

    A partition whose rows share no metric REFUSES rather than falling back to
    scoring the subset that happens to agree. Dropping rows to make a
    denominator work changes the denominator, which is the one number the whole
    score is calibrated against.
    """
    if not available:
        return None, "no_usable_rows"
    for metric in METRIC_PREFERENCE:
        if all(metric in row for row in available):
            return metric, None
    return None, "no_metric_common_to_every_post"


class _FromConfig:
    """Sentinel: 'nobody passed a floor, go read the invariant (which refuses)'."""

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "<from config/invariants.yaml>"


_FROM_CONFIG = _FromConfig()


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


class ScoringRefused(Exception):
    """Base for every reason this module declines to produce a number."""


class ScoringConfigNotSet(ScoringRefused):
    """
    No usable `competitor_median_min_n`, so NOTHING may be scored.

    `db/spend_guard.py` makes `SpendCapNotConfigured` a SUBCLASS of
    `SpendCapExceeded` so that the obvious handler catches the dangerous case
    too. That rule INVERTS here and the inversion is deliberate: the obvious
    handler in this file is a per-partition `except PartitionRefused: skip`, and
    a missing floor caught by it would skip every partition in silence -- a run
    that scored nothing, refused nothing it could name, and looked fine. So this
    is a SIBLING of the partition refusals, not a parent, and it escapes.
    """


class PartitionRefused(ScoringRefused):
    """
    One (competitor, platform) partition produced no usable denominator.

    Carries the partition rather than only a message, for `SpendCapExceeded`'s
    reason: an operator reading the event log needs "competitor 7, youtube, 5
    posts against a floor of 10", not "insufficient history".
    """

    reason = "refused"

    def __init__(
        self, competitor_id: int, platform: str, sample_n: int, min_n: int
    ) -> None:
        super().__init__(
            f"{self.reason}: competitor_id={competitor_id} platform={platform!r} "
            f"sample_n={sample_n} min_n={min_n} window_days={WINDOW_DAYS}"
        )
        self.competitor_id = competitor_id
        self.platform = platform
        self.sample_n = sample_n
        self.min_n = min_n


class InsufficientHistory(PartitionRefused):
    """Fewer usable in-window posts than the operator's floor. REQ-005's outcome."""

    reason = "insufficient_history"


class BaselineZero(PartitionRefused):
    """
    Enough posts, but their median is zero -- there is nothing to divide by.

    Named after `research/velocity.py`'s refusal of the same shape and for the
    same reason: 0/0 is not "steady", and `inf` is not "a big outlier". A
    partition whose median view count is zero has no baseline, and saying so is
    the only honest output.
    """

    reason = "baseline_zero"


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class ScoredPartition:
    """One (competitor, platform) partition that produced a denominator."""

    competitor_id: int
    platform: str
    median_value: float
    #: WHICH measurement `median_value` is a median of. Carried on the result
    #: and not only in the database, because a caller reporting "median 412"
    #: without it is reporting a number whose unit depends on a platform the
    #: sentence no longer mentions.
    metric: str
    sample_n: int
    scored: int


@dataclasses.dataclass(frozen=True)
class ScoringResult:
    """What one `compute_outlier_scores` run did, per partition."""

    asset_id: int
    window_days: int
    scored: tuple[ScoredPartition, ...]
    refused: tuple[PartitionRefused, ...]
    skipped_posts: int

    @property
    def scored_posts(self) -> int:
        return sum(p.scored for p in self.scored)


# ---------------------------------------------------------------------------
# Reading a view count out of captured_json
# ---------------------------------------------------------------------------


def read_metric(
    captured: Any, key: str = VIEW_KEY
) -> tuple[float | None, str | None]:
    """
    Return `(value, None)` or `(None, reason)`. Never guesses, never returns 0.

    `key` names WHICH measurement -- see `METRIC_BY_PLATFORM`. One reader for
    every metric rather than one per metric: the refusal rules below are about
    numbers, not about views, and duplicating them per metric is how one copy
    eventually stops rejecting booleans.

    A post with no usable view count is SKIPPED, not counted as zero. The
    difference is the whole module: a zero is a measurement that drags a median
    down and then makes every other post in the partition look like a breakout,
    and it is unrecoverable afterwards because nothing distinguishes a genuine
    zero-view post from an unparsed one.

    `bool` is rejected explicitly. `isinstance(True, int)` is True in Python, so
    a `{"views": true}` from a malformed scrape would otherwise arrive as one view.
    """
    if not isinstance(captured, dict):
        return None, "missing"
    if key not in captured:
        return None, "missing"
    value = captured[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "not_a_number"
    number = float(value)
    if not math.isfinite(number):
        return None, "not_finite"
    if number < 0:
        return None, "negative"
    return number, None


def read_views(captured: Any) -> tuple[float | None, str | None]:
    """
    `read_metric` for the views case. Kept because it is the name the rest of
    this codebase and its tests already use, and because "views" remains the
    metric for every source except Instagram.
    """
    return read_metric(captured, VIEW_KEY)


# ---------------------------------------------------------------------------
# The floor
# ---------------------------------------------------------------------------


def _resolve_floor(min_n: Any) -> int:
    """
    Turn the caller's floor (or the invariant) into an int, or refuse.

    `check_spend_cap`'s shape: `None` is not a permissive default, it is the
    absence of a circuit breaker, and the absence of a circuit breaker refuses.
    """
    if isinstance(min_n, _FromConfig):
        from config.settings import InvariantNotSet, get_competitor_median_min_n

        try:
            return get_competitor_median_min_n()
        except InvariantNotSet as exc:
            raise ScoringConfigNotSet(str(exc)) from exc

    if min_n is None:
        raise ScoringConfigNotSet(
            "competitor_median_min_n is None. Outlier scoring is refused: an "
            "unset floor is not a floor of one, and a median over two posts "
            "still returns a confident-looking number."
        )
    floor = int(min_n)
    if floor < 1:
        raise ScoringConfigNotSet(
            f"competitor_median_min_n is {min_n!r}. A floor below one post is a "
            f"floor nothing can fail, i.e. no floor at all."
        )
    return floor


def _median_or_refuse(
    values: list[float], competitor_id: int, platform: str, floor: int
) -> float:
    if len(values) < floor:
        raise InsufficientHistory(competitor_id, platform, len(values), floor)
    median = float(statistics.median(values))
    if median <= 0:
        raise BaselineZero(competitor_id, platform, len(values), floor)
    return median


# ---------------------------------------------------------------------------
# Single-partition entrypoint
# ---------------------------------------------------------------------------


def partition_median(
    conn: Any,
    competitor_id: int,
    platform: str,
    *,
    min_n: Any = _FROM_CONFIG,
    now: dt.datetime | None = None,
) -> tuple[float, int]:
    """
    The median for ONE (competitor, platform) partition. Returns (median, n).

    Raises `InsufficientHistory` / `BaselineZero` rather than returning a
    sentinel, so a caller scoring a single partition cannot mistake a refusal
    for a denominator (`run_structured_call`'s rule, applied to arithmetic).
    """
    floor = _resolve_floor(min_n)
    generated_at = now or dt.datetime.now(dt.timezone.utc)
    rows = conn.execute(
        "SELECT captured_json FROM competitor_posts "
        "WHERE competitor_id = %s AND platform = %s "
        "AND posted_at IS NOT NULL AND posted_at >= %s AND posted_at <= %s",
        (
            competitor_id,
            platform,
            generated_at - dt.timedelta(days=WINDOW_DAYS),
            generated_at,
        ),
    ).fetchall()

    available = []
    for (captured,) in rows:
        present = {
            metric
            for metric in METRIC_PREFERENCE
            if read_metric(captured, metric)[0] is not None
        }
        if present:
            available.append(present)
    key, _reason = resolve_partition_metric(available)
    values = []
    if key is not None:
        for (captured,) in rows:
            value, _r = read_metric(captured, key)
            if value is not None:
                values.append(value)

    median = _median_or_refuse(values, competitor_id, platform, floor)
    return median, len(values)


# ---------------------------------------------------------------------------
# The batch entrypoint
# ---------------------------------------------------------------------------


def compute_outlier_scores(
    conn: Any,
    asset_id: int,
    *,
    now: dt.datetime | None = None,
    min_n: Any = _FROM_CONFIG,
) -> ScoringResult:
    """
    Score every in-window competitor post for one asset. Returns the outcomes.

    `min_n` defaults to the invariant, which ships NULL and refuses. Passing it
    explicitly is the test seam; passing `None` explicitly still refuses,
    because an explicit None is not more of a floor than an absent one.

    One query loads every in-window post for the asset, and one UPDATE runs per
    partition. Supabase is over a network (deviation 1) -- a per-row round trip
    is the documented way to make a weekly job take minutes.
    """
    floor = _resolve_floor(min_n)
    generated_at = now or dt.datetime.now(dt.timezone.utc)
    cutoff = generated_at - dt.timedelta(days=WINDOW_DAYS)

    rows = conn.execute(
        "SELECT p.id, p.competitor_id, p.platform, p.captured_json, p.url "
        "FROM competitor_posts p "
        "JOIN competitors c ON c.id = p.competitor_id "
        "WHERE c.asset_id = %s "
        "AND p.posted_at IS NOT NULL AND p.posted_at >= %s AND p.posted_at <= %s "
        "ORDER BY p.id",
        (asset_id, cutoff, generated_at),
    ).fetchall()

    # (competitor_id, platform) -> [(post_id, captured, metrics present on it)]
    # Collected BEFORE any metric is chosen, because the choice is a property
    # of the partition and cannot be made one row at a time.
    candidates: dict[tuple[int, str], list[tuple[int, Any, set[str]]]] = {}
    # (competitor_id, platform) -> [(post_id, value)] in the resolved metric
    partitions: dict[tuple[int, str], list[tuple[int, float]]] = {}
    # competitor_id -> [value] across ALL its platforms, for the display rollup
    rollup: dict[int, list[float]] = {}
    unusable: list[int] = []

    for post_id, competitor_id, platform, captured, url in rows:
        present = {
            metric
            for metric in METRIC_PREFERENCE
            if read_metric(captured, metric)[0] is not None
        }
        rollup.setdefault(competitor_id, [])
        if not present:
            unusable.append(post_id)
            log_event(
                conn,
                "research.views_unusable",
                post_id=post_id,
                competitor_id=competitor_id,
                platform=platform,
                url=url,
                # The reason the PREFERRED metric was unusable. A post with no
                # metric at all is almost always "missing", and the distinction
                # between missing and not_a_number is what says whether the
                # ingest is broken or the source is silent.
                reason=read_metric(captured, VIEW_KEY)[1],
                # Every key that was looked for, not one. A post skipped for
                # want of `views` alone would send whoever reads this hunting
                # for a broken ingest, when the truth is that its source
                # reports neither of the metrics this module can use.
                view_key="|".join(METRIC_PREFERENCE),
            )
            continue
        candidates.setdefault((competitor_id, platform), []).append(
            (post_id, captured, present)
        )

    # Second pass: one metric per partition, then the values in that metric.
    partition_metric: dict[tuple[int, str], str] = {}
    for key, entries in candidates.items():
        metric, reason = resolve_partition_metric([present for _, _, present in entries])
        if metric is None:
            # Every post here HAS a usable number; what it lacks is a number
            # the others share. Recorded as unusable for the same reason a
            # missing metric is: a partition scored on a subset of its own
            # posts has a denominator computed from a different population
            # than the numerators, and nothing downstream could tell.
            competitor_id, platform = key
            for post_id, _captured, _present in entries:
                unusable.append(post_id)
            log_event(
                conn,
                "research.partition_metric_unresolved",
                competitor_id=competitor_id,
                platform=platform,
                posts=len(entries),
                reason=reason,
                tried=list(METRIC_PREFERENCE),
            )
            continue
        partition_metric[key] = metric
        competitor_id, _platform = key
        for post_id, captured, _present in entries:
            value, _r = read_metric(captured, metric)
            partitions.setdefault(key, []).append((post_id, float(value)))
            # The display rollup pools ACROSS platforms and therefore across
            # metrics. That was already true of a views-only rollup spanning
            # YouTube and TikTok, and 006 records why it is tolerable: nothing
            # in the scorer reads `competitors.median_views`, it is Brief
            # §B5's display field. It is NOT a denominator, and this is the
            # second reason it must never become one.
            rollup[competitor_id].append(float(value))

    scored: list[ScoredPartition] = []
    refused: list[PartitionRefused] = []

    for (competitor_id, platform), posts in sorted(partitions.items()):
        values = [views for _post_id, views in posts]
        median: float | None
        try:
            median = _median_or_refuse(values, competitor_id, platform, floor)
        except PartitionRefused as refusal:
            median = None
            refused.append(refusal)
            log_event(
                conn,
                f"research.{refusal.reason}",
                competitor_id=competitor_id,
                platform=platform,
                sample_n=refusal.sample_n,
                min_n=refusal.min_n,
                window_days=WINDOW_DAYS,
                reason=refusal.reason,
            )

        # Written for refusals too, with a NULL median: the row records that the
        # partition was LOOKED AT and how far short it fell, and the UPDATE
        # below then produces NULL scores by arithmetic rather than by a branch.
        conn.execute(
            "INSERT INTO competitor_medians "
            "(competitor_id, platform, median_value, metric, sample_n, "
            " window_days, computed_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (competitor_id, platform) DO UPDATE SET "
            "median_value = EXCLUDED.median_value, "
            "metric = EXCLUDED.metric, "
            "sample_n = EXCLUDED.sample_n, "
            "window_days = EXCLUDED.window_days, "
            "computed_at = EXCLUDED.computed_at",
            (
                competitor_id,
                platform,
                median,
                partition_metric[(competitor_id, platform)],
                len(values),
                WINDOW_DAYS,
                generated_at,
            ),
        )

        # The denominator comes out of competitor_medians, by JOIN, at the
        # (competitor_id, platform) grain. There is no expression here into
        # which a cross-platform median could be substituted.
        conn.execute(
            "UPDATE competitor_posts AS p "
            "SET outlier_score = v.views / cm.median_value "
            "FROM unnest(%s::bigint[], %s::double precision[]) AS v(post_id, views), "
            "competitor_medians cm "
            "WHERE p.id = v.post_id "
            "AND cm.competitor_id = %s AND cm.platform = %s",
            (
                [post_id for post_id, _views in posts],
                [views for _post_id, views in posts],
                competitor_id,
                platform,
            ),
        )

        if median is not None:
            scored.append(
                ScoredPartition(
                    competitor_id=competitor_id,
                    platform=platform,
                    median_value=median,
                    metric=partition_metric[(competitor_id, platform)],
                    sample_n=len(values),
                    scored=len(posts),
                )
            )

    if unusable:
        # A post whose views could not be read has no score, and any score it
        # carries from an earlier run is now unsupported by anything.
        conn.execute(
            "UPDATE competitor_posts SET outlier_score = NULL WHERE id = ANY(%s::bigint[])",
            (unusable,),
        )

    for competitor_id, values in rollup.items():
        # DISPLAY ONLY (migration 006). Deliberately the cross-platform median --
        # the very number that must never reach a score -- kept somewhere
        # labelled, so "this is a ~30k-views account overall" is answerable
        # without anyone being tempted to divide by it.
        conn.execute(
            "UPDATE competitors SET median_views = %s WHERE id = %s",
            (float(statistics.median(values)) if values else None, competitor_id),
        )

    # `last_scraped_at` is deliberately NOT touched. Scoring did not scrape, and
    # bumping it would tell 04-03's scraper that a competitor it has never
    # fetched is freshly fetched -- skipping it for as long as scoring kept
    # running. A column named for one event must only be written by that event.

    log_event(
        conn,
        "research.outliers_scored",
        asset_id=asset_id,
        window_days=WINDOW_DAYS,
        min_n=floor,
        partitions=len(partitions),
        scored_partitions=len(scored),
        refused_partitions=len(refused),
        scored_posts=sum(p.scored for p in scored),
        skipped_posts=len(unusable),
    )

    return ScoringResult(
        asset_id=asset_id,
        window_days=WINDOW_DAYS,
        scored=tuple(scored),
        refused=tuple(refused),
        skipped_posts=len(unusable),
    )
