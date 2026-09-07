"""
REQ-004's maturation gate and REQ-020's percentile/log/winsorize scoring.

Writes through `learning.scorecards.write_post_score` and nowhere else -- that
is REQ-007's single writer for `post_scores`, and this module is a caller of it
rather than a second door into the table.

THREE OUTCOMES, AND TWO OF THEM ARE NOT THE SAME KIND OF NOT-SCORED
---------------------------------------------------------------------
The distinction below is the one a plan check caught this plan getting wrong,
and every proof in this phase runs on constructed rows -- so a suite encoding
the wrong rule would have been green and would have starved the reward pool in
production without ever failing.

  SCORED                the window closed, a usable series exists, and there
                        are enough comparators.

  PERMANENTLY EXCLUDED  the window closed, NO usable series exists, AND
                        `metrics_state` is in the IMPORTED
                        `metrics.collector.COLLECTION_ENDING_STATES`. Polling
                        has stopped, so no reading can ever arrive; the
                        exclusion is evented once and the publication never
                        becomes a candidate again.

  DEFERRED              everything else. Too young, no series yet, a stalled
                        sync, or too few comparators. Still a candidate on the
                        next run, counted rather than evented.

`COLLECTION_ENDING_STATES` holds `unreadable` ONLY. `sync_stalled` is
deliberately not in it: migration 013's comment argues that split at length --
that state stops REPORTING, not polling, and `_clear_sync_stalled` erases it the
moment a reading lands. A scorer carrying its own hardcoded terminal-state list
would permanently drop publications the metrics layer is still actively
collecting for. So no state name is spelled anywhere in this module. The set is
imported, membership is tested, and extending the frozenset upstream extends
this scorer with it.

Two further traps, both live in the code above:

  * `LivePublication.terminal_reported` is the WRONG property here. It is true
    for EVERY `metrics_state` value and it gates the gap detector's reporting.
    `collection_stopped` is the one that answers "can another reading ever
    arrive". `metrics_state IS NOT NULL` as a SQL predicate is the same wrong
    question wearing SQL.

  * `unreadable` does NOT mean "never produced readings". `_mark_unreadable`
    fires on a 404 regardless of prior readings -- its own finding body prints
    the reading count -- so a post deleted AFTER its window closed carries
    `unreadable` alongside a complete, valid, matured series. That post IS
    scored. The 404 stopped future collection; it did not invalidate readings
    already taken. The exclusion predicate is "matured AND no usable series AND
    collection_stopped", never "metrics_state IS NOT NULL".

WHAT IS PROVEN AND WHAT IS NOT
--------------------------------
Every mechanism here is proven against CONSTRUCTED rows. Production holds zero
`metrics_timeseries` rows and zero `post_scores` rows (verified 2026-09-06), and
the two publications that ever existed were deleted from the platforms. Nothing
in this module has scored a real post, and no number it produces today is
evidence about anything.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import math
from typing import Any

import psycopg

from agents.roster import GROWTH_AGENT_ROLE
from db.client import log_event
from learning.scorecards import write_post_score
from metrics.collector import (
    COLLECTION_ENDING_STATES,
    DEFAULT_MATURATION_DAYS,
    MATURATION_DAYS,
    RETENTION_DAYS,
)

__all__ = [
    "BREAKOUT_PERCENTILE",
    "CENTRAL_METRIC_BY_PLATFORM",
    "COMPOSITE_WEIGHTS",
    "CompositeOutOfRange",
    "MIN_COMPARATORS",
    "NotYetMatured",
    "PublicationScore",
    "SUCCESS_PERCENTILE",
    "ScoringPass",
    "ScoringUnmeasurable",
    "WINSORIZE_FRACTION",
    "WINSORIZE_FRACTION_RANGE",
    "score_newly_matured",
    "score_publication",
]


#: The read-time cross-platform metric mapping the collector asked somebody to
#: own, in the one documented place it asked for.
#:
#: `metrics/collector.py`'s docstring (D-44) is explicit that `metric_name` is
#: the provider's own spelling, never normalised on write, and that "any
#: cross-platform notion of 'views' is a mapping applied at READ time and kept
#: in one documented place". This is that place. Writing a normalised name into
#: `metrics_timeseries` would assert that TikTok's views and Instagram's reach
#: count the same thing, permanently and unrecoverably.
#:
#: `[UNVERIFIED]` against live payloads: these spellings are the collector
#: docstring's own examples (`instagram.reach`, `tiktok.views`), and production
#: holds ZERO `metrics_timeseries` rows, so no row has ever confirmed them. A
#: mismatch surfaces as `ScoringUnmeasurable("no usable series")` and a growing
#: deferral count -- loudly -- rather than as a silent zero. The first live
#: collection is what settles it.
#:
#: No default and no `.get(platform, ...)` fallback: a platform nobody has
#: chosen a central metric for must refuse, not score against a guess.
CENTRAL_METRIC_BY_PLATFORM: dict[str, str] = {
    "tiktok": "tiktok.views",
    "instagram": "instagram.reach",
    "facebook": "facebook.reach",
}

#: How far back the comparison set reaches. IMPORTED, not 90.
#:
#: `RETENTION_DAYS` is Instagram Insights' retention `[V]` -- past it there is
#: nothing left to collect from anyone, ever, so a comparison window could not
#: be extended beyond it even if somebody wanted to. Restating the number would
#: let the two drift.
COMPARISON_WINDOW_DAYS = RETENTION_DAYS

#: The smallest comparison set a percentile may be computed over.
#:
#: A MODULE CONSTANT, not a governance number, and the difference matters. A
#: percentile against a single comparator is not imprecise -- it is undefined in
#: the only sense that counts, because it can take exactly two values, 0.0 or
#: 1.0, whatever the underlying numbers are. That is a structural fact about
#: rank statistics, not an operator's risk appetite.
#:
#: Where "how much evidence is enough" genuinely begins is REQ-005's separate
#: question, whose answer must be derived from the attribute's own observed
#: variance rather than read from a constant -- see
#: `settings.get_evidence_precision`. This floor is below that question, not a
#: cheap version of it.
MIN_COMPARATORS = 2

#: Above this percentile of its own channel's trailing history, a post is a
#: breakout. The 90th percentile, per Brief §B5's breakout definition.
BREAKOUT_PERCENTILE = 0.9

#: A scored post counts as a SUCCESS for the Beta update at or above this rank.
#:
#: 0.5 -- above the channel's own trailing median. CLAUDE'S DISCRETION, flagged
#: for operator review in 06-01-SUMMARY and deliberately not a governance key.
#: The median is the one cut point that requires no number to be invented: any
#: other threshold (0.6, the top third, the top quartile) would be a constant
#: nothing in this project sources, i.e. exactly the `[M]`-into-fact move the
#: evidence discipline forbids. If an operator wants a different bar, that is a
#: decision to make explicitly, in `config/invariants.yaml`, with reasons.
SUCCESS_PERCENTILE = 0.5

#: The brief's winsorization band `[E]` (MEDIA_SYSTEM_BRIEF.md:419): trim the
#: top 1-5% for trend inputs. A RANGE, enforced, rather than a single number,
#: because the brief gives a range.
WINSORIZE_FRACTION_RANGE = (0.01, 0.05)

#: The production composite's winsorization fraction. Callers may override, and
#: every test supplies its own explicitly rather than inheriting this one.
WINSORIZE_FRACTION = 0.05

#: The composite, as a WEIGHTED AVERAGE of `[0, 1]` inputs.
#:
#: Weights sum to 1.0 and that is asserted at import. This is REQ-020's whole
#: bound argument in one line: a weighted average of numbers in [0, 1] is in
#: [0, 1], and an unbounded SUM of three [0, 1] inputs would be in [0, 3].
#: `agents.hypotheses.THRESHOLD_RANGE` pins `composite_score` to [0, 1] as a
#: CROSS-PHASE CONTRACT, so an out-of-range composite does not merely look odd
#: -- it dead-letters every Phase 5 cascade that evaluates a hypothesis against
#: it.
COMPOSITE_WEIGHTS: dict[str, float] = {
    #: Log-then-percentile rank of the central metric.
    "central": 0.7,
    #: The same rank recomputed over a winsorized comparison set, so one viral
    #: outlier in the trailing window cannot compress everything below it.
    "trend": 0.3,
}

if abs(sum(COMPOSITE_WEIGHTS.values()) - 1.0) > 1e-9:
    raise AssertionError(
        "COMPOSITE_WEIGHTS must sum to 1.0; a weighted average is what keeps "
        "composite_score inside agents.hypotheses.THRESHOLD_RANGE"
    )


class NotYetMatured(Exception):
    """
    REQ-004: the maturation window has not closed, so nothing may be scored.

    Raised BEFORE any write, including before the comparison set is read. An
    earlier reading may trigger a safety pull -- REQ-004 says so explicitly --
    and nothing in this module is on a safety pull's path.
    """


class ScoringUnmeasurable(Exception):
    """
    The window closed but a score cannot honestly be computed.

    Carries a `reason` from a closed vocabulary, because the caller has to
    decide between DEFERRAL and PERMANENT EXCLUSION and those turn on WHY. A
    single untyped "could not score" would force `score_newly_matured` to guess,
    and the guess it would make is the one that quietly shrinks the reward pool.

    The `strategy/correlation.py` precedent: a "could not measure" that refuses
    rather than collapsing into a plausible-looking 0.0.
    """

    #: No reading of the central metric exists for this publication.
    NO_SERIES = "no_series"
    #: Fewer than `MIN_COMPARATORS` comparable posts in the trailing window.
    TOO_FEW_COMPARATORS = "too_few_comparators"
    #: No central metric is defined for this platform.
    NO_CENTRAL_METRIC = "no_central_metric"

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


class CompositeOutOfRange(Exception):
    """
    A composite escaped `[0, 1]`. A typed refusal, never a bare `assert`.

    `assert` is stripped by `python -O`, and the one place this project must not
    lose a check is the boundary where a number becomes a row that a later phase
    range-validates. 06-RESEARCH's Pitfall 2 in mechanical form.
    """


@dataclasses.dataclass(frozen=True)
class PublicationScore:
    """One scored publication, with the inputs that produced it."""

    publication_id: int
    matured_at: dt.datetime
    percentile_rank: float
    composite_score: float
    breakout: bool
    comparators: int
    #: `percentile_rank >= SUCCESS_PERCENTILE`. What the Beta update folds in.
    is_success: bool


@dataclasses.dataclass(frozen=True)
class ScoringPass:
    """
    One sweep of `score_newly_matured`, with its three outcomes kept apart.

    `deferred` is a tuple and not a count so the stage's `output_json` can name
    the publications: a deferral backlog growing toward the retention edge is
    silent loss, and REQ-016 makes a reading not taken before that edge
    permanent. A number would say the backlog exists; the ids say which posts.
    """

    scored: tuple[PublicationScore, ...]
    deferred: tuple[tuple[int, str], ...]
    excluded: tuple[tuple[int, str], ...]

    def as_output(self) -> dict[str, Any]:
        return {
            "scored": len(self.scored),
            "scored_publication_ids": [s.publication_id for s in self.scored],
            "deferred": len(self.deferred),
            "deferred_publications": [
                {"publication_id": pid, "reason": reason}
                for pid, reason in self.deferred
            ],
            "excluded": len(self.excluded),
            "excluded_publications": [
                {"publication_id": pid, "reason": reason}
                for pid, reason in self.excluded
            ],
        }


# ---------------------------------------------------------------------------
# Arithmetic
# ---------------------------------------------------------------------------


def maturation_window_days(platform: str) -> int:
    """
    REQ-004's window for a platform. IMPORTED from the collector, never restated.

    One source of truth: a second copy is how the collector's polling cadence
    and the scorer's gate drift into disagreeing about when a post is done.
    """
    return MATURATION_DAYS.get(platform, DEFAULT_MATURATION_DAYS)


def _log_transform(value: float) -> float:
    """
    `log1p` of a raw count, before the percentile step.

    Before, not after, and the order is the bound argument: the percentile of a
    log-transformed value is still a percentile, so `[0, 1]` survives. A
    transform applied after ranking would be an unbounded function of a bounded
    one.
    """
    return math.log1p(max(0.0, value))


def _percentile_rank(value: float, population: list[float]) -> float:
    """
    Rank of `value` within `population`, with ties split. `[0, 1]` by construction.

    `population` excludes `value` itself: a post is not its own comparator, and
    including it would put a floor under every rank that scales with how few
    comparators there are.
    """
    if not population:
        raise ValueError("a percentile needs a population")
    below = sum(1 for other in population if other < value)
    equal = sum(1 for other in population if other == value)
    return (below + 0.5 * equal) / len(population)


def _winsorize(values: list[float], fraction: float) -> list[float]:
    """
    Cap the top `fraction` of `values` at the largest uncapped value.

    At small n this is a NO-OP, by construction and not by accident: `int(n *
    fraction)` is zero until n is large enough for the fraction to name at least
    one observation. Trimming "the top 5%" of three posts is not a thing that
    can be done, and pretending otherwise -- by always capping the maximum, say
    -- would delete the single most informative observation in a thin window.
    """
    low, high = WINSORIZE_FRACTION_RANGE
    if not math.isfinite(fraction) or not (low <= fraction <= high):
        raise ValueError(
            f"winsorize fraction {fraction!r} is outside the brief's "
            f"[{low}, {high}] band (MEDIA_SYSTEM_BRIEF.md:419, tagged [E]). "
            f"Trimming more than the brief's band is a different estimator."
        )
    n = len(values)
    capped_count = int(n * fraction)
    if capped_count < 1:
        return list(values)
    ordered = sorted(values)
    cap = ordered[n - capped_count - 1]
    return [min(value, cap) for value in values]


def _composite(central: float, trend: float) -> float:
    """
    Weighted average of `[0, 1]` inputs, with the bound CHECKED, not assumed.

    The check is here rather than at the call site because this is where a
    future edit to `COMPOSITE_WEIGHTS` -- or to the combination itself -- would
    land, and a guarantee checked somewhere else is a guarantee an edit can
    silently step outside of.
    """
    for name, value in (("central", central), ("trend", trend)):
        if not math.isfinite(value) or not (0.0 <= value <= 1.0):
            raise CompositeOutOfRange(
                f"composite input {name!r} is {value!r}, outside [0, 1]. Every "
                f"input to the composite is a rank statistic and a rank "
                f"statistic that left [0, 1] is a bug upstream of this line."
            )
    composite = (
        COMPOSITE_WEIGHTS["central"] * central + COMPOSITE_WEIGHTS["trend"] * trend
    )
    if not math.isfinite(composite) or not (0.0 <= composite <= 1.0):
        raise CompositeOutOfRange(
            f"composite_score is {composite!r}, outside [0, 1]. "
            f"agents.hypotheses.THRESHOLD_RANGE pins this column to [0, 1] as a "
            f"cross-phase contract: an out-of-range value dead-letters every "
            f"cascade that evaluates a composite_score hypothesis against it. "
            f"Weights were {COMPOSITE_WEIGHTS}."
        )
    return composite


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class _Candidate:
    publication_id: int
    channel_id: int
    platform: str
    kind: str
    published_at: dt.datetime
    metrics_state: str | None

    @property
    def collection_stopped(self) -> bool:
        """
        Mirrors `metrics.collector.LivePublication.collection_stopped` exactly.

        Membership in the IMPORTED frozenset. Not `metrics_state is not None`
        -- that is `terminal_reported`, a different question whose answer is
        true for every state, including the one that is still being polled.
        """
        return self.metrics_state in COLLECTION_ENDING_STATES


def _load_candidate(conn: psycopg.Connection, publication_id: int) -> _Candidate:
    row = conn.execute(
        "SELECT p.id, p.channel_id, c.platform, i.kind, p.published_at, "
        "       p.metrics_state "
        "  FROM publications p "
        "  JOIN channels c ON c.id = p.channel_id "
        "  JOIN content_items i ON i.id = p.content_item_id "
        " WHERE p.id = %s",
        (publication_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no publications row with id {publication_id}")
    if row[4] is None:
        raise ScoringUnmeasurable(
            f"publication {publication_id} has no published_at, so its "
            f"maturation window has no start. REQ-004's gate is a comparison "
            f"against that timestamp and there is nothing to compare to.",
            reason=ScoringUnmeasurable.NO_SERIES,
        )
    return _Candidate(
        publication_id=int(row[0]),
        channel_id=int(row[1]),
        platform=str(row[2]),
        kind=str(row[3]),
        published_at=row[4],
        metrics_state=row[5],
    )


def _central_metric(platform: str) -> str:
    metric = CENTRAL_METRIC_BY_PLATFORM.get(platform)
    if metric is None:
        raise ScoringUnmeasurable(
            f"no central metric is defined for platform {platform!r} "
            f"(configured: {sorted(CENTRAL_METRIC_BY_PLATFORM)}). Scoring "
            f"refuses rather than picking one: a comparison set built from a "
            f"metric nobody chose is a number with no meaning attached.",
            reason=ScoringUnmeasurable.NO_CENTRAL_METRIC,
        )
    return metric


def _latest_reading(
    conn: psycopg.Connection, publication_id: int, metric_name: str
) -> float | None:
    row = conn.execute(
        "SELECT value FROM metrics_timeseries "
        " WHERE publication_id = %s AND metric_name = %s "
        " ORDER BY collected_at DESC, id DESC LIMIT 1",
        (publication_id, metric_name),
    ).fetchone()
    return None if row is None else float(row[0])


def _comparator_values(
    conn: psycopg.Connection,
    candidate: _Candidate,
    metric_name: str,
    now: dt.datetime,
) -> list[float]:
    """
    The trailing-window comparison set: same channel, same kind, matured, read.

    Same channel because REQ-020 scores a post against comparable performance,
    and the same brand on the same platform is the tightest comparable set this
    system can build from its own data. Same `kind` because a still image and a
    30-second video do not share a distribution of the same metric.
    """
    rows = conn.execute(
        "SELECT p.id, p.published_at, c.platform "
        "  FROM publications p "
        "  JOIN channels c ON c.id = p.channel_id "
        "  JOIN content_items i ON i.id = p.content_item_id "
        " WHERE p.channel_id = %s "
        "   AND i.kind = %s "
        "   AND p.status = 'published' "
        "   AND p.published_at IS NOT NULL "
        "   AND p.published_at >= %s "
        "   AND p.id <> %s",
        (
            candidate.channel_id,
            candidate.kind,
            now - dt.timedelta(days=COMPARISON_WINDOW_DAYS),
            candidate.publication_id,
        ),
    ).fetchall()

    values: list[float] = []
    for publication_id, published_at, platform in rows:
        window = maturation_window_days(str(platform))
        if published_at + dt.timedelta(days=window) > now:
            # Not matured. An unmatured comparator is REQ-004's rule arriving
            # through the back door: its numbers are still moving, so ranking
            # against them would let a provisional reading change a score.
            continue
        reading = _latest_reading(conn, int(publication_id), metric_name)
        if reading is not None:
            values.append(reading)
    return values


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def score_publication(
    conn: psycopg.Connection,
    publication_id: int,
    *,
    now: dt.datetime,
    winsorize_fraction: float = WINSORIZE_FRACTION,
) -> PublicationScore:
    """
    Score one matured publication, or refuse. Writes exactly one `post_scores` row.

    Refusals, in the order they are checked:
      `NotYetMatured`        the window is still open (REQ-004). Nothing is
                             read, nothing is written.
      `ScoringUnmeasurable`  the window closed but the evidence will not carry a
                             percentile. Carries `reason`; the caller decides
                             deferral vs exclusion from it.

    `matured_at` is computed here and PASSED to `write_post_score` rather than
    letting the writer default it. That seam is Phase 5's, built on purpose
    (`learning/scorecards.py:275-278`): a score row whose maturity timestamp the
    writer filled in cannot be audited against REQ-004 afterwards.

    `negative_signal_unmeasurable=True` on every row this function writes.
    Nothing upstream can measure REQ-019's negative signals through the bridge
    provider today, so `negative_signal_flag=False` would assert a measurement
    nobody took. 06-02 owns the veto depth; this records the typed absence.
    """
    candidate = _load_candidate(conn, publication_id)

    window = maturation_window_days(candidate.platform)
    matured_at = candidate.published_at + dt.timedelta(days=window)
    if now < matured_at:
        age = (now - candidate.published_at).total_seconds() / 86400.0
        raise NotYetMatured(
            f"publication {publication_id} on {candidate.platform} is "
            f"{age:.2f} days old; its REQ-004 maturation window is {window} "
            f"days and closes at {matured_at.isoformat()}. Scoring is refused "
            f"until then. An earlier reading may trigger a SAFETY PULL -- "
            f"REQ-004 permits that explicitly -- but never a score and never a "
            f"strategy change."
        )

    metric_name = _central_metric(candidate.platform)
    own_value = _latest_reading(conn, publication_id, metric_name)
    if own_value is None:
        raise ScoringUnmeasurable(
            f"publication {publication_id} has no {metric_name!r} reading in "
            f"metrics_timeseries, so there is nothing to rank. Whether this is "
            f"permanent depends on whether polling has stopped, which is "
            f"metrics_state's question and not this function's.",
            reason=ScoringUnmeasurable.NO_SERIES,
        )

    comparators = _comparator_values(conn, candidate, metric_name, now)
    if len(comparators) < MIN_COMPARATORS:
        raise ScoringUnmeasurable(
            f"publication {publication_id} has {len(comparators)} comparable "
            f"post(s) in the trailing {COMPARISON_WINDOW_DAYS} days on its own "
            f"channel; {MIN_COMPARATORS} is the floor. A percentile over fewer "
            f"can take only the values 0.0 and 1.0 whatever the numbers are, "
            f"which is undefined rather than imprecise.",
            reason=ScoringUnmeasurable.TOO_FEW_COMPARATORS,
        )

    logged_own = _log_transform(own_value)
    logged_comparators = [_log_transform(value) for value in comparators]
    percentile_rank = _percentile_rank(logged_own, logged_comparators)

    winsorized = _winsorize(logged_comparators + [logged_own], winsorize_fraction)
    trend_own = winsorized[-1]
    trend_rank = _percentile_rank(trend_own, winsorized[:-1])

    composite = _composite(percentile_rank, trend_rank)
    breakout = percentile_rank >= BREAKOUT_PERCENTILE

    write_post_score(
        conn,
        scored_by=GROWTH_AGENT_ROLE,
        publication_id=publication_id,
        matured_at=matured_at,
        percentile_rank=percentile_rank,
        composite_score=composite,
        breakout=breakout,
        negative_signal_flag=False,
        negative_signal_unmeasurable=True,
    )

    return PublicationScore(
        publication_id=publication_id,
        matured_at=matured_at,
        percentile_rank=percentile_rank,
        composite_score=composite,
        breakout=breakout,
        comparators=len(comparators),
        is_success=percentile_rank >= SUCCESS_PERCENTILE,
    )


def _unscored_candidates(conn: psycopg.Connection) -> list[int]:
    """
    Every published publication with no `post_scores` row yet, oldest first.

    A LEFT JOIN against `post_scores` rather than a `metrics_state` filter. The
    candidate set is deliberately wide: narrowing it here would make an
    exclusion out of a state that is merely quiet, and the whole point of the
    deferral branch is that a quiet publication comes back next run.
    """
    rows = conn.execute(
        "SELECT p.id "
        "  FROM publications p "
        "  LEFT JOIN post_scores s ON s.publication_id = p.id "
        " WHERE p.status = 'published' "
        "   AND p.published_at IS NOT NULL "
        "   AND s.publication_id IS NULL "
        " ORDER BY p.id"
    ).fetchall()
    return [int(row[0]) for row in rows]


def score_newly_matured(
    conn: psycopg.Connection,
    *,
    now: dt.datetime,
    winsorize_fraction: float = WINSORIZE_FRACTION,
) -> ScoringPass:
    """
    Score everything that can be scored; defer or exclude everything else.

    The exclusion predicate, in full and in one place:

        matured AND no usable series AND `collection_stopped`

    All three conjuncts are load-bearing. Drop the first and a young post is
    written off. Drop the second and a post that WAS read before it 404'd loses
    the readings it already has -- `_mark_unreadable` fires regardless of prior
    readings, so that row is real and it is scoreable. Drop the third and every
    thin post becomes permanent, which is REQ-005's evidence pool bleeding out
    one silent row at a time.
    """
    scored: list[PublicationScore] = []
    deferred: list[tuple[int, str]] = []
    excluded: list[tuple[int, str]] = []

    for publication_id in _unscored_candidates(conn):
        try:
            scored.append(
                score_publication(
                    conn,
                    publication_id,
                    now=now,
                    winsorize_fraction=winsorize_fraction,
                )
            )
            continue
        except NotYetMatured:
            deferred.append((publication_id, "not_yet_matured"))
            continue
        except ScoringUnmeasurable as refusal:
            reason = refusal.reason

        candidate = _load_candidate(conn, publication_id)
        if reason == ScoringUnmeasurable.NO_SERIES and candidate.collection_stopped:
            excluded.append((publication_id, reason))
            log_event(
                conn,
                "learning.scoring_excluded",
                publication_id=publication_id,
                platform=candidate.platform,
                metrics_state=candidate.metrics_state,
                reason=reason,
                detail=(
                    "no usable series and polling has ended, so no reading can "
                    "ever arrive; this publication leaves the reward pool "
                    "permanently"
                ),
            )
        else:
            deferred.append((publication_id, reason))

    return ScoringPass(
        scored=tuple(scored),
        deferred=tuple(deferred),
        excluded=tuple(excluded),
    )
