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
from config.settings import ACCOUNT_TIERS, get_account_tier_boundaries
from db.client import log_event
from learning.evidence import UNINFORMATIVE_BASE, OwnEvidence, own_evidence
from learning.posteriors import (
    PRIOR_SOURCE_UNINFORMATIVE,
    PosteriorRecord,
    update_posterior,
)
from learning.scorecards import write_post_score
from metrics.collector import (
    COLLECTION_ENDING_STATES,
    DAILY_MARGIN_DAYS,
    DEFAULT_MATURATION_DAYS,
    MATURATION_DAYS,
    RETENTION_DAYS,
)

#: The seven categorical columns of `content_attributes` -- what a belief in this
#: system is ABOUT. IMPORTED, never restated: `strategy.correlation` owns this
#: list and the calendar designs against it, so a second copy is how a new
#: attribute becomes invisible to the learning loop.
from strategy.correlation import CATEGORICAL_COLUMNS, NESTED_COLUMNS

__all__ = [
    "AS_OF_MARGIN_DAYS",
    "AssetBackfillPending",
    "AssetBackfillPlan",
    "BREAKOUT_PERCENTILE",
    "Benchmark",
    "BeliefUpdate",
    "SAFETY_GATE_FAILED",
    "CENTRAL_METRIC_BY_PLATFORM",
    "COMPOSITE_SIGNAL_WEIGHTS",
    "COMPOSITE_WEIGHTS",
    "ChannelScoreboard",
    "CompositeOutOfRange",
    "ENGAGEMENT_BASIS_IMPRESSIONS",
    "ENGAGEMENT_BASIS_REACH",
    "ENGAGEMENT_NUMERATOR_FIELDS",
    "EngagementRate",
    "FoldResult",
    "HoldoutNotAMinority",
    "HoldoutUnaccounted",
    "MIN_COMPARATORS",
    "MIN_TIER_MATES",
    "NEGATIVE_SIGNAL_FIELDS_ABSENT",
    "NotYetMatured",
    "PublicationScore",
    "RewardObservation",
    "RewardPool",
    "SIGNAL_CENTRAL_METRIC_RANK",
    "SIGNAL_CLICKS_PER_REACH_PERCENTILE",
    "SIGNAL_ENGAGEMENT_COUNT_PERCENTILE",
    "SIGNAL_ENGAGEMENT_RATE_PERCENTILE",
    "SUCCESS_PERCENTILE",
    "SafetyExcluded",
    "ScoringPass",
    "ScoringUnmeasurable",
    "WINSORIZE_FRACTION",
    "WINSORIZE_FRACTION_RANGE",
    "already_folded",
    "asset_backfill_pending",
    "mark_asset_folded",
    "plan_asset_backfill",
    "build_reward_pool",
    "channel_scoreboard",
    "engagement_rate",
    "fold_scored_publications",
    "holdout_evidence",
    "resolve_tier",
    "retier_channel",
    "score_newly_matured",
    "score_publication",
    "tier_benchmark_channels",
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

#: Cross-promotions never enter scoring or a comparison pool
#: (`_unscored_candidates`). The template id is written at planning time by
#: `strategy.cross_promo`, so the exclusion holds from the first publish.
CROSS_PROMO_TEMPLATE_LIKE = "tpl:cross_promo:%"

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

#: `ScoringPass.excluded` reason for REQ-019's brand-safety floor.
#:
#: A distinct reason string from the `no_series` exclusion the tracer already
#: had, because the two are permanent for completely different causes and an
#: operator reading the events must be able to tell "we can never measure this"
#: from "we must never learn from this".
SAFETY_GATE_FAILED = "safety_gate_failed"

#: The smallest number of OTHER channels in a tier before a tier-relative
#: benchmark means anything. A MODULE CONSTANT for `MIN_COMPARATORS`' reason,
#: not the operator's: a "tier benchmark" against one other account is that
#: account, named differently.
MIN_TIER_MATES = 2

#: The Zernio analytics fields that make up an engagement numerator.
#:
#: `[CITED]` docs.zernio.com/analytics/get-analytics, the same field list
#: `connectors/fakes/fake_zernio.py` captured. Stored platform-prefixed and
#: VERBATIM by the collector (D-44), so the metric names read here are
#: `f"{platform}.{field}"` -- the same construction `CENTRAL_METRIC_BY_PLATFORM`
#: spells out, and `[UNVERIFIED]` against live payloads for the same reason:
#: production holds zero `metrics_timeseries` rows.
#:
#: `audience_comments` REPLACED the provider's `comments` 2026-10-30: that
#: metric counts our own first comment. It is not a provider field; both
#: lookups resolve it from `own_post_comments` (`_audience_comments_as_of`).
AUDIENCE_COMMENTS_FIELD = "audience_comments"

ENGAGEMENT_NUMERATOR_FIELDS: tuple[str, ...] = (
    "likes",
    AUDIENCE_COMMENTS_FIELD,
    "shares",
    "saves",
)

#: REQ-020: "Engagement rate is reach-based, not follower-based, wherever the
#: API exposes reach." Zernio exposes `reach` on every platform, so reach is the
#: denominator whenever a reading exists; `impressions` is the fallback and the
#: basis is CARRIED ON THE OUTPUT rather than assumed by the reader. Two
#: denominators producing one unlabelled number is how a series silently
#: changes meaning halfway through.
#:
#: Follower-based is not merely disfavoured here, it is unavailable: nothing in
#: this system stores an account follower count (checked across the schema and
#: every connector). See `retier_channel` for the same absence, stated once.
ENGAGEMENT_BASIS_REACH = "reach"
ENGAGEMENT_BASIS_IMPRESSIONS = "impressions"

#: WHY `negative_signal_flag` IS ALWAYS FALSE AND ALWAYS UNMEASURABLE.
#:
#: REQ-019 names four negative signals -- unfollows, "see less often",
#: negative-sentiment ratio, reports -- and gives them VETO POWER over
#: reinforcing an otherwise high-engagement post. The veto mechanism is real,
#: tested, and total (see `build_reward_pool`). The SIGNAL SOURCE does not
#: exist: Zernio's documented analytics are `impressions, reach, likes,
#: comments, shares, saves, clicks, views, engagementRate, lastUpdated` plus
#: Instagram's `follows, reposts, reels_skip_rate, ig_reels_avg_watch_time,
#: ig_reels_video_view_total_time`, and NOT ONE of them is an unfollow count, a
#: "see less" signal, a sentiment ratio or a report count.
#:
#: So this module ships the TYPED ABSENCE, matching REQ-015's
#: `AccountStatusUnavailable` precedent and D-45's recorded gap:
#: `negative_signal_unmeasurable=true` on every scored row, and NO PROXY.
#:
#: 06-RESEARCH A6 raises a substitute -- a Haiku-classified negative-sentiment
#: ratio over the post's own comment thread, or a low-saves heuristic. That is
#: an OPERATOR DECISION and this plan does not make it. A proxy adopted here
#: would encode an unvalidated `[M]` correlation directly into the reward
#: function that decides what the whole system optimizes toward, which is
#: CLAUDE.md's named worst failure aimed at the one place it does most damage.
NEGATIVE_SIGNAL_FIELDS_ABSENT = (
    "unfollows",
    "see_less_often",
    "negative_sentiment_ratio",
    "reports",
)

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


#: Comparators (and the scored post itself) are read AS-OF a common age --
#: `published_at + maturation window + this margin` -- rather than at whatever
#: reading happens to be latest.
#:
#: THE BIAS THIS CLOSES: `_comparator_values` used each comparator's LATEST
#: reading, which for a comparator deep in the 90-day window is a day-60 or
#: day-90 number, while the post being scored has only just matured and is
#: read at ~day 3 (Instagram) or ~day 10 (TikTok). Reach only accumulates, so
#: every fresh post was systematically ranked against numbers taken at ages it
#: had not reached yet -- a downward bias on every score the system will ever
#: take at the moment it matters (REQ-004 scores AT window close), quietly
#: teaching the learner that new posts underperform.
#:
#: The margin is IMPORTED from the collector, not invented: `DAILY_MARGIN_DAYS`
#: is how far past window close the collector keeps reading DAILY, so a
#: reading inside `window + margin` exists whenever the daily series exists at
#: all, and the as-of read lands on the same cadence tier for every post.
#:
#: A comparator whose series only BEGINS after the cutoff (a late-syncing
#: provider; a reading seeded at day 30 by a test or a backfill) falls back to
#: its EARLIEST available reading -- the one closest to the common age from
#: above. That keeps a sparse comparator comparable instead of silently
#: dropping it into `TOO_FEW_COMPARATORS`, and the fallback can only be LESS
#: biased than the old latest-read, never more.
AS_OF_MARGIN_DAYS = DAILY_MARGIN_DAYS

#: The composite's SIGNAL-FAMILY weights -- the seam through which anything
#: other than reach can ever reach the reward signal.
#:
#: `central_metric_rank` -- the `COMPOSITE_WEIGHTS` blend of the central
#: metric's rank and its winsorized trend rank, i.e. EXACTLY the composite
#: this module has always produced -- is today's sole weighted input `[V]`
#: (verified against this module's own history: nothing else has ever entered
#: `composite_score`). The two new signals are computed and STORED on every
#: scored row and in the stage output, and enter the composite at weight 0.0.
#:
#: THE ZEROS ARE NOT PLACEHOLDERS AND MUST NOT BE "FIXED" HERE. How much the
#: learner should optimize toward engagement or toward link clicks relative to
#: reach is a GOVERNANCE number with nobody's evidence behind it -- no source
#: in this project ranks these signals, and "sends/shares is the #1 IG signal"
#: is `[M]`: the signal is tracked below, the rank is deliberately not encoded
#: anywhere. An operator who wants a nonzero weight sets it in THIS dict, in a
#: reviewed commit, with reasons -- the same discipline as
#: `SUCCESS_PERCENTILE`'s note. FAIL-CLOSED: a signal name absent from this
#: dict weighs 0.0 (`_composite_from_signals` uses `.get(name, 0.0)`), so a
#: new signal is report-only until somebody decides otherwise, and no code
#: path can invent a weight by misspelling a key.
#:
#: SET 2026-10-30 by the operator: "i want to achieve more likes and comments
#: for each post". Reach alone was the reward, so the bandit could only ever
#: learn which posts got SEEN, never which got answered. Half the reward is
#: now the post's engagement COUNT (likes + audience comments + shares +
#: saves) ranked against the same comparators -- a count, not a rate, because
#: the goal is per post and because a rate over a reach of 3 is noise. Reach
#: keeps the other half: on pages this small most counts are 0, the ties split
#: at mid-rank, and reach is what separates them. 0.5/0.5 is a governance
#: choice, not a measurement; nothing ranks these signals.
#:
#: RE-SET 2026-11-24 by the operator, 0.5/0.5 -> 0.1/0.9: success while
#: audiences are tiny is "any likes shares or comments". Engagement COUNT now
#: carries the reward. Reach keeps 0.1 only as the tie-breaker: it cannot go to
#: zero (the assert below -- it is the one signal every scored post has), and
#: with most counts at 0 it is what still separates the tied posts. Still a
#: governance choice, not a measurement.
COMPOSITE_SIGNAL_WEIGHTS: dict[str, float] = {
    "central_metric_rank": 0.1,
    "engagement_count_percentile": 0.9,
}

#: The three signal-family names, spelled once. Keys into
#: `COMPOSITE_SIGNAL_WEIGHTS` and into the stage output's
#: `composite_signal_weights` echo.
SIGNAL_CENTRAL_METRIC_RANK = "central_metric_rank"
SIGNAL_ENGAGEMENT_RATE_PERCENTILE = "engagement_rate_percentile"
SIGNAL_CLICKS_PER_REACH_PERCENTILE = "clicks_per_reach_percentile"
SIGNAL_ENGAGEMENT_COUNT_PERCENTILE = "engagement_count_percentile"

if COMPOSITE_SIGNAL_WEIGHTS.get(SIGNAL_CENTRAL_METRIC_RANK, 0.0) <= 0.0:
    raise AssertionError(
        "central_metric_rank must carry positive weight: it is the one signal "
        "every scored publication is guaranteed to have, and a composite with "
        "no guaranteed input refuses every score."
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
    #: Neither reach nor impressions has ever been read for this publication.
    NO_ENGAGEMENT_DENOMINATOR = "no_engagement_denominator"

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


class SafetyExcluded(Exception):
    """
    REQ-019's brand-safety floor: this publication is out of the reward pool.

    A SEPARATE exception from `ScoringUnmeasurable`, because it answers a
    different question. `ScoringUnmeasurable` means "the evidence will not carry
    a number"; this means "there is evidence and it must not be used". Folding
    the two would let a safety exclusion be retried next cycle as though it were
    a deferral -- and a retried exclusion is not an exclusion.

    EXCLUDED ENTIRELY, never down-weighted. REQ-019 says "excluded from the
    reward pool entirely, not down-weighted", and a weighting scheme is the same
    defect with a smaller coefficient: content that failed a brand-safety gate
    would still be teaching the system what to make more of.
    """

    def __init__(self, message: str, *, failed_gates: tuple[str, ...]) -> None:
        super().__init__(message)
        self.failed_gates = failed_gates


class CompositeOutOfRange(Exception):
    """
    A composite escaped `[0, 1]`. A typed refusal, never a bare `assert`.

    `assert` is stripped by `python -O`, and the one place this project must not
    lose a check is the boundary where a number becomes a row that a later phase
    range-validates. 06-RESEARCH's Pitfall 2 in mechanical form.
    """


class HoldoutNotAMinority(Exception):
    """
    The held-out set is more than half of the population it is RANKED AGAINST.

    06-REVIEW CR-02. This is arithmetic, not a tuning knob, and the whole
    argument fits in two sentences:

      * `is_success` is `capped_composite >= SUCCESS_PERCENTILE`, and the
        composite is a weighted average of two PERCENTILE RANKS of a post
        against its own channel's other posts. Over any population, the ranks
        average 0.5 by construction.
      * The median of a population lies inside any subset comprising more than
        half of it. So once the holdout is a majority of its own comparator
        population, its success rate is pinned near 0.5 BY CONSTRUCTION,
        `posterior_prob = (1+s)/(2+n)` converges on 0.5, and REQ-006's ~0.80
        support bar becomes unclearable however good the strategy actually is.

    The 0.5 in `len(holdout) * 2 > pool` is therefore NOT an invented constant
    of the kind CLAUDE.md's evidence discipline forbids -- it is the point at
    which a subset must contain the median of its superset. Nothing here was
    chosen for comfort.

    The steady state without this refusal is the dangerous part: the comparison
    window is `COMPARISON_WINDOW_DAYS` and the holdout only ever grows, so
    ninety days after a challenger is created EVERY post in the window is a
    holdout post and the gate returns `reason="unsupported"` forever, for every
    challenger, with a clean audit trail saying the evidence was sufficient and
    against it. A wrong answer that looks like a careful one. Refusing by name
    was the only honest thing available while the holdout was the whole
    channel; since T-06-15 (2026-09-08) the holdout is filtered to the
    challenger's own attribute predicate, which makes the regime rarer without
    making it unreachable -- a challenger is free to write a BROAD predicate,
    and this still refuses it. See `holdout_evidence`.

    THE COUNTS ARE PER `kind` AND INSIDE THE COMPARISON WINDOW (06-VERIFICATION
    NF-1). The first version of this guard counted every scored post on the
    channel, ALL TIME and ALL KINDS, against a holdout drawn from a trailing
    window -- so it reduced to `post_challenger <= pre_challenger` and stayed
    SILENT on any channel with more history behind the challenger than ahead of
    it, which is every channel this system will ever have. It was therefore
    quietest in exactly the steady state the paragraph above names. The pool is
    now counted with the RANKS' OWN PREDICATES.
    """

    def __init__(
        self,
        message: str,
        *,
        holdout_size: int,
        pool_size: int,
        kind: str | None = None,
    ) -> None:
        super().__init__(message)
        self.holdout_size = holdout_size
        self.pool_size = pool_size
        self.kind = kind


class HoldoutUnaccounted(Exception):
    """
    A held-out publication reached neither the reward pool nor the veto list.

    06-REVIEW WR-11. `own_evidence`'s provenance audit is airtight for rows read
    out of `posteriors` and VACUOUS on the promotion path, because
    `holdout_evidence` builds the record it audits from two locals one line
    apart -- `implied == n_obs` cannot fail there by construction. The origin of
    promotion evidence is `build_reward_pool`, and that is what this checks.

    A smaller `n` than the caller handed over is the direction that matters: it
    flows straight into REQ-005's sufficiency threshold and the credible
    interval's width. "Twelve posts said this" and "twelve posts were offered
    and nine were readable" are different claims, and without this the gate
    could not tell them apart.
    """

    def __init__(self, message: str, *, unaccounted: tuple[int, ...]) -> None:
        super().__init__(message)
        self.unaccounted = unaccounted


@dataclasses.dataclass(frozen=True)
class Benchmark:
    """
    WHICH population a post was measured against, and whether that was the
    population REQ-020 asked for.

    REQ-020 wants benchmarks tier-relative, and a channel with too few tier-mates
    has no such benchmark available. The answer is to DEGRADE VISIBLY -- own
    channel, labelled, with the reason on the record -- rather than to widen the
    comparison set silently across tiers, which would compare a 500-follower
    account against a 500,000-follower one and call the result a percentile.
    """

    #: `tier` or `own_channel`. Read it; do not infer it from `tier`.
    basis: str
    tier: str | None
    #: How many channels the comparison set spans.
    channels: int
    degraded: bool
    #: Why it degraded, in words, or None when it did not.
    reason: str | None

    BASIS_TIER = "tier"
    BASIS_OWN_CHANNEL = "own_channel"


@dataclasses.dataclass(frozen=True)
class EngagementRate:
    """
    REQ-020's engagement rate, with the DENOMINATOR IT USED written on it.

    `basis` is not decoration. Reach-based and impressions-based rates are
    different statistics over the same numerator, and a series that switches
    between them without saying so has a step change in it that nobody can
    attribute -- which is exactly the artefact REQ-024's step-change detector
    would later go looking for a platform cause of.
    """

    publication_id: int
    value: float
    basis: str
    numerator: float
    denominator: float


@dataclasses.dataclass(frozen=True)
class ChannelScoreboard:
    """
    REQ-020's TWO metrics for one channel, kept as two numbers.

    "Two metrics are tracked because they sometimes conflict... optimizing the
    median alone systematically suppresses the risk-taking that produces
    breakouts." A blended single figure would re-introduce exactly the tradeoff
    the requirement splits apart, so `central_metric` and `breakout_rate` are
    reported side by side and nothing in this module combines them.
    """

    channel_id: int
    posts: int
    #: The robust central figure: the MEDIAN composite over the window.
    #:
    #: `None` -- NOT NaN -- when the window holds no scored post (06-REVIEW
    #: WR-05). NaN was the honest arithmetic and the wrong VALUE to leave in a
    #: dataclass that ends up inside `pipeline_stages.output_json`:
    #: `json.dumps` defaults to `allow_nan=True` and emits the bare literal
    #: `NaN`, which is not valid JSON, so Postgres rejects the JSONB and the
    #: whole scoring stage dead-letters. `posts == 0` already distinguishes
    #: "nothing to measure" from "measured and zero", and `None` serialises.
    central_metric: float | None
    breakouts: int
    #: Share of the window's scored posts that were breakouts. Its own number.
    breakout_rate: float


@dataclasses.dataclass(frozen=True)
class PublicationScore:
    """One scored publication, with the inputs that produced it."""

    publication_id: int
    matured_at: dt.datetime
    percentile_rank: float
    composite_score: float
    breakout: bool
    comparators: int
    #: `percentile_rank >= SUCCESS_PERCENTILE`. The per-post view.
    #:
    #: NOT what the posterior folds in. The reward pool winsorizes BEFORE
    #: deciding success (`build_reward_pool`), so a top-tail spike is capped
    #: first; this field is the uncapped per-post reading and the two are
    #: allowed to disagree for exactly that reason.
    is_success: bool
    #: Which population REQ-020's benchmark used, and whether it degraded.
    benchmark: Benchmark | None = None
    #: Reach-based where reach exists, impressions-based and labelled where not.
    #: Computed AS-OF the maturation age (the same common age the comparators
    #: are read at) and PERSISTED on the `post_scores` row -- before migration
    #: 024 this was computed, put in the stage output, and lost.
    engagement: EngagementRate | None = None
    #: REPORT-ONLY SIGNALS (weight 0.0 in `COMPOSITE_SIGNAL_WEIGHTS` unless an
    #: operator decides otherwise -- see that dict's docstring). Each is None
    #: when it honestly cannot be computed: too few comparators carrying the
    #: input, or no denominator. None, never 0.0 -- a rate nobody could
    #: measure and a rate measured at zero are opposite pieces of news.
    engagement_rate_percentile: float | None = None
    #: Bot-excluded first-party link clicks by the as-of cutoff (D-70's
    #: sensor, finally read). An int because an absent row IS the measurement
    #: (zero humans clicked), unlike an absent metric reading.
    clicks: int | None = None
    clicks_per_reach: float | None = None
    clicks_per_reach_percentile: float | None = None
    #: Read-time engagement decomposition: shares_rate, saves_rate, ctr,
    #: watch-time and per-post follows, from raw rows that already exist.
    #: Shares are tracked as ONE signal among several -- "sends/shares is the
    #: #1 IG signal" is `[M]`, so the signal travels and the rank does not.
    decomposition: dict[str, float | None] | None = None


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
    #: REQ-020's second metric, per channel, beside the central one.
    scoreboards: tuple[ChannelScoreboard, ...] = ()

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
            # TWO NUMBERS PER CHANNEL, never one. See `ChannelScoreboard`.
            "channel_metrics": [
                {
                    "channel_id": board.channel_id,
                    "posts": board.posts,
                    "central_metric": board.central_metric,
                    "breakouts": board.breakouts,
                    "breakout_rate": board.breakout_rate,
                }
                for board in self.scoreboards
            ],
            "benchmarks": [
                {
                    "publication_id": s.publication_id,
                    "basis": None if s.benchmark is None else s.benchmark.basis,
                    "tier": None if s.benchmark is None else s.benchmark.tier,
                    "degraded": None if s.benchmark is None else s.benchmark.degraded,
                    "reason": None if s.benchmark is None else s.benchmark.reason,
                }
                for s in self.scored
            ],
            "engagement_rates": [
                {
                    "publication_id": s.publication_id,
                    "value": s.engagement.value,
                    # LABELLED. A rate whose denominator is not on the record is
                    # a number two different statistics can produce.
                    "basis": s.engagement.basis,
                }
                for s in self.scored
                if s.engagement is not None
            ],
            # The signals the composite could weigh but today does not.
            # Emitted per publication so an operator deciding whether to set
            # a nonzero weight in COMPOSITE_SIGNAL_WEIGHTS has the measured
            # history to decide FROM -- that decision is theirs, and nothing
            # below is a recommendation. None means "could not be measured",
            # never zero.
            "engagement_signals": [
                {
                    "publication_id": s.publication_id,
                    "engagement_rate_percentile": s.engagement_rate_percentile,
                    "clicks": s.clicks,
                    "clicks_per_reach": s.clicks_per_reach,
                    "clicks_per_reach_percentile": s.clicks_per_reach_percentile,
                    # Read-time decomposition: shares_rate, saves_rate, ctr,
                    # ig_reels_avg_watch_time, follows.
                    "decomposition": s.decomposition,
                }
                for s in self.scored
            ],
            # The weights in force when this pass ran, echoed for the audit
            # trail: a stage output claiming a composite must say what could
            # have entered it. An unset key means 0.0 (fail-closed).
            "composite_signal_weights": dict(COMPOSITE_SIGNAL_WEIGHTS),
            # REQ-019's negative signals have no source. Stated in the stage
            # output, not only in a docstring: an operator reading a learning
            # run must see that the veto has never had anything to veto WITH.
            "negative_signal_unmeasurable": True,
            "negative_signal_absent_fields": list(NEGATIVE_SIGNAL_FIELDS_ABSENT),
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


def _composite_from_signals(
    signals: dict[str, float | None], weights: dict[str, float]
) -> float:
    """
    The signal-family seam: a normalized weighted average of `[0, 1]` inputs.

    FAIL-CLOSED on the weight lookup: `weights.get(name, 0.0)` -- a signal
    whose weight nobody set weighs nothing and stays report-only. With the
    shipped `COMPOSITE_SIGNAL_WEIGHTS` (`central_metric_rank: 1.0`, nothing
    else) this returns the central blend EXACTLY, bit for bit, so today's
    composite is unchanged by the seam existing.

    A POSITIVELY-WEIGHTED signal whose value is None for this post is dropped
    and the remaining weights renormalized. That is `_engagement_or_none`'s
    argument moved up a level: refusing the whole score because a secondary
    signal has no denominator would shrink the reward pool for a reason
    REQ-020 never asked for -- but it only ever applies to the OPTIONAL
    signals, because `central_metric_rank` is computed for every publication
    that reaches this line and carries positive weight by the import-time
    assertion above.

    Normalizing by the USED weight sum is what keeps the result in [0, 1]
    whatever weights an operator chooses (a weighted average of [0, 1] inputs
    is in [0, 1]); the bound is still CHECKED, not assumed, because this is
    the line a future edit lands on.
    """
    used: list[tuple[str, float, float]] = []
    for name, value in signals.items():
        weight = float(weights.get(name, 0.0))
        if weight < 0.0 or not math.isfinite(weight):
            raise CompositeOutOfRange(
                f"signal weight {name}={weight!r} is negative or non-finite; "
                f"a negative weight would let a composite leave [0, 1] and "
                f"means an anti-signal nobody has defined."
            )
        if weight == 0.0 or value is None:
            continue
        if not math.isfinite(value) or not (0.0 <= value <= 1.0):
            raise CompositeOutOfRange(
                f"composite signal {name!r} is {value!r}, outside [0, 1]. "
                f"Every signal here is a rank statistic or a blend of them, "
                f"and one that left [0, 1] is a bug upstream of this line."
            )
        used.append((name, weight, value))
    if not used:
        raise CompositeOutOfRange(
            f"no weighted composite signal has a value; weights={weights}, "
            f"signals={signals}. central_metric_rank is guaranteed present "
            f"and positively weighted, so reaching this line means both "
            f"guarantees were edited away."
        )
    total_weight = sum(weight for _, weight, _ in used)
    composite = sum(weight * value for _, weight, value in used) / total_weight
    if not math.isfinite(composite) or not (0.0 <= composite <= 1.0):
        raise CompositeOutOfRange(
            f"composite_score is {composite!r}, outside [0, 1], from signals "
            f"{[(name, weight) for name, weight, _ in used]}. "
            f"agents.hypotheses.THRESHOLD_RANGE pins this column to [0, 1] as "
            f"a cross-phase contract."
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


def _readings_as_of(
    conn: psycopg.Connection,
    targets: list[tuple[int, dt.datetime]],
    metric_names: tuple[str, ...],
) -> dict[tuple[int, str], float]:
    """
    One reading per (publication, metric), AS-OF each publication's own cutoff.
    ONE round trip for the whole comparison set.

    The pick, per (publication, metric), in order:
      1. the LATEST reading with `collected_at <= cutoff` -- the reading taken
         at the common age `AS_OF_MARGIN_DAYS` documents;
      2. failing that, the EARLIEST reading after the cutoff -- the closest
         available to that age, for a series that only starts later.
    A publication with no reading at all for a metric is simply absent from
    the result, which is the same honest absence `_latest_reading`'s None is.

    Batched because Supabase is across the network (D-01) and the signals this
    feeds read up to eight metrics per comparator -- a per-row loop here would
    be the chatter CLAUDE.md names outright, multiplied by the comparison set.

    The window-function ORDER BY encodes the two-step pick: readings at or
    before the cutoff sort first (`false < true`); within them the second CASE
    is NULL for the whole group (Postgres sorts NULLs last under ASC, so it
    decides nothing there) and the third CASE orders latest-first; for
    readings after the cutoff the second CASE orders earliest-first.
    """
    if not targets or not metric_names:
        return {}
    pids = [int(pid) for pid, _ in targets]
    cutoffs = [cutoff for _, cutoff in targets]
    rows = conn.execute(
        "SELECT publication_id, metric_name, value FROM ("
        "  SELECT m.publication_id, m.metric_name, m.value,"
        "         row_number() OVER ("
        "             PARTITION BY m.publication_id, m.metric_name"
        "             ORDER BY (m.collected_at > c.cutoff) ASC,"
        "                      CASE WHEN m.collected_at > c.cutoff"
        "                           THEN m.collected_at END ASC,"
        "                      CASE WHEN m.collected_at <= c.cutoff"
        "                           THEN m.collected_at END DESC,"
        "                      m.id DESC"
        "         ) AS rn"
        "    FROM metrics_timeseries m"
        "    JOIN (SELECT unnest(%s::bigint[]) AS pid,"
        "                 unnest(%s::timestamptz[]) AS cutoff) c"
        "      ON c.pid = m.publication_id"
        "   WHERE m.metric_name = ANY(%s)"
        ") ranked WHERE rn = 1",
        (pids, cutoffs, list(metric_names)),
    ).fetchall()
    return {(int(row[0]), str(row[1])): float(row[2]) for row in rows}


def _clicks_as_of(
    conn: psycopg.Connection, targets: list[tuple[int, dt.datetime]]
) -> dict[int, int]:
    """
    Bot-excluded first-party link clicks per publication, up to each
    publication's own as-of cutoff. ONE round trip.

    The join is the one migration 020 designed for: `link_clicks.post_uuid` is
    the CONTENT ITEM's uuid as it appears in the published `/g/<uuid>` URL
    (TEXT, no FK, so a stranger's fuzzed path cannot error an INSERT), resolved
    at read time through `content_items.uuid` to the publication.

    `user_agent_family IS DISTINCT FROM 'bot'`: link unfurlers hit every URL a
    caption contains within seconds of publishing, and `site/api/g.js` records
    them as what they are precisely so this read can leave them out. `IS
    DISTINCT FROM` rather than `<>` so a row with no recorded family (an older
    writer) counts as a click rather than vanishing.

    KNOWN GRAIN LIMIT, stated rather than hidden: the uuid names the CONTENT
    ITEM, so when one item is published to several channels the same clicks
    count against each of its publications -- the redirector cannot know which
    caption was tapped. Same-channel comparators all share this property, so
    the PERCENTILE built on these counts is not skewed by it; treating the
    count as an absolute per-channel figure would be.

    The cutoff is the same common age the metric readings use (REQ-004's read
    is at maturation; a click landing on day 60 must not retroactively make a
    matured score wrong, and comparators must not out-click the scored post
    merely by being older). Clicks have no fallback branch: an absent row
    means zero humans clicked by that age, which -- unlike an absent metric
    reading -- is itself the measurement.
    """
    if not targets:
        return {}
    pids = [int(pid) for pid, _ in targets]
    cutoffs = [cutoff for _, cutoff in targets]
    rows = conn.execute(
        "SELECT p.id, count(*)"
        "  FROM link_clicks lc"
        "  JOIN content_items i ON i.uuid::text = lc.post_uuid"
        "  JOIN publications p ON p.content_item_id = i.id"
        "  JOIN (SELECT unnest(%s::bigint[]) AS pid,"
        "               unnest(%s::timestamptz[]) AS cutoff) c"
        "    ON c.pid = p.id"
        " WHERE lc.user_agent_family IS DISTINCT FROM 'bot'"
        "   AND lc.clicked_at <= c.cutoff"
        " GROUP BY p.id",
        (pids, cutoffs),
    ).fetchall()
    return {int(row[0]): int(row[1]) for row in rows}



def _audience_comments_as_of(
    conn: psycopg.Connection, targets: list[tuple[int, dt.datetime]]
) -> dict[int, int]:
    """
    Comments by PEOPLE on each publication, up to its as-of cutoff. ONE trip.

    Why not the provider's `comments` metric (2026-10-30): it counts the
    system's OWN first comment -- the install link every post carries (D-71)
    -- and live reads showed it at 2-4 on posts whose only visible comment was
    ours. Across ~240 posts in three weeks there were two comments by people.
    Scored on the metric, a post seen by three people "earned" 333 engagements
    per thousand from our own link. `own_post_comments` holds only audience
    comments (`community.zernio_comments` drops `from.isOwner`), so it is the
    count. An absent row is zero people, as with clicks.
    """
    if not targets:
        return {}
    pids = [int(pid) for pid, _ in targets]
    cutoffs = [cutoff for _, cutoff in targets]
    rows = conn.execute(
        "SELECT oc.publication_id, count(*)"
        "  FROM own_post_comments oc"
        "  JOIN (SELECT unnest(%s::bigint[]) AS pid,"
        "               unnest(%s::timestamptz[]) AS cutoff) c"
        "    ON c.pid = oc.publication_id"
        " WHERE COALESCE(oc.commented_at, oc.fetched_at) <= c.cutoff"
        " GROUP BY oc.publication_id",
        (pids, cutoffs),
    ).fetchall()
    return {int(row[0]): int(row[1]) for row in rows}


def _failed_safety_gates(
    conn: psycopg.Connection, publication_id: int
) -> tuple[str, ...]:
    """
    Phase 3's QA verdict, READ. Never re-derived, never re-run.

    The verdict lives on the SELECTED `content_variants` row -- the variant that
    was actually published. A failing verdict on an unselected variant is a
    verdict about something nobody saw.

    THE GATE NAMES ARE DERIVED FROM THE ROW, NOT FROM AN IMPORT, and that is not
    laziness about coupling -- it is the only version of this that works.
    `tests/test_no_text_render_bypass.py` proves by import graph that no module
    under `learning/` can reach `generation`, which is the checkable ground for
    excluding this package from REQ-025's renderer tripwire; importing
    `qa_gates.GATE_ORDER` here to get the names would invalidate that exclusion
    outright (measured: it turned
    `test_a_phase_five_package_cannot_reach_a_renderer[learning]` red). Reading
    the keys off the stored verdict is also STRICTLY BETTER than the import
    would have been: a sixth gate added upstream is covered here the moment a
    row carries it, with nothing to keep in step.

    ASYMMETRY WITH `qa_gates.all_passed`, ON PURPOSE. That function requires
    every gate to be present and passing, because it decides `is_selected` and
    "we never got around to checking" must not select a variant. This function
    asks the opposite-direction question -- does a RECORDED FAILURE exist -- and
    a missing verdict is not one. A publication that reached `published` already
    cleared `publish/guard.py`; treating an absent `qa_json` as a failure here
    would silently drain the reward pool of every publication made before Phase
    3's gates existed, which is a way of starving REQ-005 that no test would
    ever show as an error.

    A `skipped` verdict is not counted as the failure either. `run_gates` marks
    every gate after a failure as `{"passed": False, "skipped": True}`, so
    counting those would report five failures for one, and the one that actually
    fired is the one an operator needs named.
    """
    row = conn.execute(
        "SELECT v.qa_json FROM publications p "
        "  JOIN content_variants v ON v.content_item_id = p.content_item_id "
        " WHERE p.id = %s AND v.is_selected "
        " ORDER BY v.id LIMIT 1",
        (publication_id,),
    ).fetchone()
    if row is None or not row[0]:
        return ()
    verdicts = dict(row[0])
    return tuple(
        sorted(
            key
            for key, verdict in verdicts.items()
            if isinstance(verdict, dict)
            and verdict.get("passed") is False
            and not verdict.get("skipped")
        )
    )


def _as_of_cutoff(published_at: dt.datetime, platform: str) -> dt.datetime:
    """The common-age read point: window close plus the collector's daily margin."""
    return published_at + dt.timedelta(
        days=maturation_window_days(platform) + AS_OF_MARGIN_DAYS
    )


def _comparator_rows(
    conn: psycopg.Connection,
    candidate: _Candidate,
    now: dt.datetime,
    channel_ids: tuple[int, ...] | None = None,
) -> list[tuple[int, dt.datetime, str]]:
    """
    The MATURED trailing-window comparison set as `(id, published_at, platform)`.

    Split out of `_comparator_values` so the report-only signals (engagement
    and clicks percentiles) can rank against the SAME set the central metric
    ranks against -- two selections of "comparable posts" that could drift
    would let the composite's inputs describe different populations.
    """
    channels = (
        (candidate.channel_id,) if channel_ids is None else tuple(channel_ids)
    )
    rows = conn.execute(
        "SELECT p.id, p.published_at, c.platform "
        "  FROM publications p "
        "  JOIN channels c ON c.id = p.channel_id "
        "  JOIN content_items i ON i.id = p.content_item_id "
        "  LEFT JOIN content_attributes ca ON ca.content_item_id = i.id "
        " WHERE p.channel_id = ANY(%s) "
        "   AND i.kind = %s "
        "   AND p.status = 'published' "
        "   AND p.published_at IS NOT NULL "
        "   AND p.published_at >= %s "
        "   AND p.boosted_at IS NULL "  # Stage 1.1: a boosted post's paid reach
        "   AND COALESCE(ca.template_id, '') NOT LIKE %s "  # cross-promotions
        "   AND p.id <> %s",            # would inflate every other post's baseline
        (
            list(channels),
            candidate.kind,
            now - dt.timedelta(days=COMPARISON_WINDOW_DAYS),
            CROSS_PROMO_TEMPLATE_LIKE,
            candidate.publication_id,
        ),
    ).fetchall()
    matured: list[tuple[int, dt.datetime, str]] = []
    for publication_id, published_at, platform in rows:
        window = maturation_window_days(str(platform))
        if published_at + dt.timedelta(days=window) > now:
            # Not matured. An unmatured comparator is REQ-004's rule arriving
            # through the back door: its numbers are still moving, so ranking
            # against them would let a provisional reading change a score.
            continue
        matured.append((int(publication_id), published_at, str(platform)))
    return matured


def _comparator_values(
    conn: psycopg.Connection,
    candidate: _Candidate,
    metric_name: str,
    now: dt.datetime,
    channel_ids: tuple[int, ...] | None = None,
) -> list[float]:
    """
    The trailing-window comparison set: same channel, same kind, matured, read
    AS-OF a common age.

    Same channel because REQ-020 scores a post against comparable performance,
    and the same brand on the same platform is the tightest comparable set this
    system can build from its own data. Same `kind` because a still image and a
    30-second video do not share a distribution of the same metric.

    AS-OF, not latest (see `AS_OF_MARGIN_DAYS`): each comparator is read at
    `published_at + its window + margin`, the same age the scored post is read
    at, because reach only accumulates and a day-60 reading ranked against a
    day-3 one is a comparison of ages wearing a comparison of posts. The old
    latest-read biased EVERY fresh score downward -- systematically, since
    REQ-004 means scoring always happens at the young end.
    """
    rows = _comparator_rows(conn, candidate, now, channel_ids)
    readings = _readings_as_of(
        conn,
        [(pid, _as_of_cutoff(published_at, platform)) for pid, published_at, platform in rows],
        (metric_name,),
    )
    return [
        readings[(pid, metric_name)]
        for pid, _published_at, _platform in rows
        if (pid, metric_name) in readings
    ]


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def score_publication(
    conn: psycopg.Connection,
    publication_id: int,
    *,
    now: dt.datetime,
    winsorize_fraction: float = WINSORIZE_FRACTION,
    signal_weights: dict[str, float] | None = None,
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
    nobody took. `NEGATIVE_SIGNAL_FIELDS_ABSENT` records what is missing and
    why; `build_reward_pool` holds the veto the absent signal would drive.

    `SafetyExcluded` is raised FIRST, before REQ-004's gate and before any
    reading is touched. The order is the requirement: "failing content is
    excluded from the reward pool entirely", and a safety-failed publication
    that is merely NOT YET MATURED is still excluded rather than deferred --
    waiting ten days changes nothing about a failed gate, and a deferral is a
    row that comes back.

    `signal_weights` overrides `COMPOSITE_SIGNAL_WEIGHTS` -- for TESTS, which
    supply weights explicitly the way they supply `winsorize_fraction`. The
    production path passes None and gets the module dict, which is where the
    governance numbers live and are reviewed.
    """
    failed_gates = _failed_safety_gates(conn, publication_id)
    if failed_gates:
        raise SafetyExcluded(
            f"publication {publication_id} was published from a variant whose "
            f"QA verdict FAILED on {list(failed_gates)} "
            f"(content_variants.qa_json, written by generation.qa_gates). "
            f"REQ-019's brand-safety floor removes it from the reward pool "
            f"ENTIRELY -- not down-weighted, which would be the same defect "
            f"with a smaller coefficient. No post_scores row is written and no "
            f"metric is read.",
            failed_gates=failed_gates,
        )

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
    # AS-OF, for the scored post as well as its comparators: the same
    # common-age rule (`AS_OF_MARGIN_DAYS`), so a long-DEFERRED post finally
    # scored at day 40 does not get its day-40 reading ranked against
    # everyone else's maturation-age ones -- that would be the comparator
    # bias inverted, not fixed. In the normal case (scored right at window
    # close, one cadence of readings) this reads the same row the old
    # latest-read did.
    own_cutoff = _as_of_cutoff(candidate.published_at, candidate.platform)
    own_value = _readings_as_of(
        conn, [(publication_id, own_cutoff)], (metric_name,)
    ).get((publication_id, metric_name))
    if own_value is None:
        raise ScoringUnmeasurable(
            f"publication {publication_id} has no {metric_name!r} reading in "
            f"metrics_timeseries, so there is nothing to rank. Whether this is "
            f"permanent depends on whether polling has stopped, which is "
            f"metrics_state's question and not this function's.",
            reason=ScoringUnmeasurable.NO_SERIES,
        )

    comparator_rows = _comparator_rows(conn, candidate, now)
    comparator_readings = _readings_as_of(
        conn,
        [
            (pid, _as_of_cutoff(published_at, platform))
            for pid, published_at, platform in comparator_rows
        ],
        (metric_name,),
    )
    comparators = [
        comparator_readings[(pid, metric_name)]
        for pid, _published_at, _platform in comparator_rows
        if (pid, metric_name) in comparator_readings
    ]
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

    central_blend = _composite(percentile_rank, trend_rank)
    breakout = percentile_rank >= BREAKOUT_PERCENTILE

    benchmark = _benchmark_for(conn, candidate, metric_name, now, own_value)
    signals = _report_only_signals(conn, candidate, comparator_rows, own_cutoff)

    # The signal-family seam. With the shipped weights (central 1.0, all else
    # unset-therefore-0.0) this IS `central_blend`; a nonzero weight for the
    # other two is the operator's decision, made in
    # `COMPOSITE_SIGNAL_WEIGHTS`, never here.
    composite = _composite_from_signals(
        {
            SIGNAL_CENTRAL_METRIC_RANK: central_blend,
            SIGNAL_ENGAGEMENT_RATE_PERCENTILE: signals.engagement_rate_percentile,
            SIGNAL_CLICKS_PER_REACH_PERCENTILE: signals.clicks_per_reach_percentile,
            SIGNAL_ENGAGEMENT_COUNT_PERCENTILE: signals.engagement_count_percentile,
        },
        weights=COMPOSITE_SIGNAL_WEIGHTS if signal_weights is None else signal_weights,
    )

    engagement = signals.engagement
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
        # Migration 024: the measurements that used to be computed here and
        # then dropped on the floor now persist with the score.
        engagement_rate=None if engagement is None else engagement.value,
        engagement_basis=None if engagement is None else engagement.basis,
        comparators=len(comparators),
    )

    return PublicationScore(
        publication_id=publication_id,
        matured_at=matured_at,
        percentile_rank=percentile_rank,
        composite_score=composite,
        breakout=breakout,
        comparators=len(comparators),
        is_success=percentile_rank >= SUCCESS_PERCENTILE,
        benchmark=benchmark,
        engagement=engagement,
        engagement_rate_percentile=signals.engagement_rate_percentile,
        clicks=signals.clicks,
        clicks_per_reach=signals.clicks_per_reach,
        clicks_per_reach_percentile=signals.clicks_per_reach_percentile,
        decomposition=signals.decomposition,
    )


def _unscored_candidates(
    conn: psycopg.Connection, asset_id: int | None = None
) -> list[int]:
    """
    Every published publication with no `post_scores` row yet, oldest first.

    PER BRAND since 037 (`asset_id`): a brand's learning run scores its own
    posts, plus every post of a brand that is no longer `active` -- a paused
    brand gets no learning run of its own, and its matured posts would
    otherwise wait forever. `None` is every brand, the pre-037 behaviour. The
    measured fault this ends: the first brand's weekly run scored the whole
    portfolio and every later brand's run scored nothing (runs 6245-6248).

    A LEFT JOIN against `post_scores` rather than a `metrics_state` filter. The
    candidate set is deliberately wide: narrowing it here would make an
    exclusion out of a state that is merely quiet, and the whole point of the
    deferral branch is that a quiet publication comes back next run.

    BOOSTED posts are the one deliberate exclusion (migration 031, Stage 1.1):
    `boosted_at IS NULL`. A post the operator paid to amplify has organic
    performance that can no longer be measured -- paid reach inflates the exact
    engagement the loop ranks on -- so it never enters scoring, never reaches a
    posterior, and never writes a playbook rule from paid lift misread as
    quality. This narrowing is safe unconditionally (excluding contaminated data
    always is), which is why it lives in the query rather than behind a
    governance flag, and why it is the one filter here that is not "merely quiet".

    CROSS-PROMOTIONS are the second (operator 2026-10-21): a post on one game's
    page about ANOTHER game (`template_id` `tpl:cross_promo:*`) measures the
    other game's pull, not the host's content, so scoring it would fold its
    format and time block into the host's posteriors. Same reasoning, same
    place: excluding data that describes something else is always safe.
    """
    rows = conn.execute(
        "SELECT p.id "
        "  FROM publications p "
        "  LEFT JOIN post_scores s ON s.publication_id = p.id "
        "  LEFT JOIN content_attributes ca ON ca.content_item_id = p.content_item_id "
        "  JOIN channels c ON c.id = p.channel_id "
        "  JOIN assets a ON a.id = c.asset_id "
        " WHERE p.status = 'published' "
        "   AND p.published_at IS NOT NULL "
        "   AND s.publication_id IS NULL "
        "   AND p.boosted_at IS NULL "
        "   AND COALESCE(ca.template_id, '') NOT LIKE %s "
        "   AND (%s::bigint IS NULL OR c.asset_id = %s OR a.status <> 'active') "
        " ORDER BY p.id",
        (CROSS_PROMO_TEMPLATE_LIKE, asset_id, asset_id),
    ).fetchall()
    return [int(row[0]) for row in rows]


def score_newly_matured(
    conn: psycopg.Connection,
    *,
    now: dt.datetime,
    winsorize_fraction: float = WINSORIZE_FRACTION,
    asset_id: int | None = None,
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

    `asset_id` narrows the candidates to one brand and the paused brands'
    leftovers (`_unscored_candidates`); `None` scores every brand.
    """
    scored: list[PublicationScore] = []
    deferred: list[tuple[int, str]] = []
    excluded: list[tuple[int, str]] = []

    for publication_id in _unscored_candidates(conn, asset_id):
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
        except SafetyExcluded as refusal:
            # REQ-019's floor. EXCLUDED, evented, and never a candidate again --
            # `_unscored_candidates` returns it every run, and every run it
            # leaves here before a single metric is read.
            excluded.append((publication_id, SAFETY_GATE_FAILED))
            log_event(
                conn,
                "learning.scoring_excluded",
                publication_id=publication_id,
                reason=SAFETY_GATE_FAILED,
                failed_gates=list(refusal.failed_gates),
                detail=(
                    "the published variant's QA verdict failed; REQ-019 "
                    "removes it from the reward pool entirely rather than "
                    "down-weighting it"
                ),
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

    # REQ-020's second metric, computed for every channel this pass touched.
    # Beside the central figure, never folded into it.
    touched = sorted(_channels_of(conn, [s.publication_id for s in scored]))
    boards = tuple(channel_scoreboard(conn, channel_id, now=now) for channel_id in touched)

    return ScoringPass(
        scored=tuple(scored),
        deferred=tuple(deferred),
        excluded=tuple(excluded),
        scoreboards=boards,
    )


# ---------------------------------------------------------------------------
# REQ-020: tiers, benchmarks, engagement rate, breakout rate
# ---------------------------------------------------------------------------
#
# NO FOLLOWER COUNT EXISTS ANYWHERE IN THIS SYSTEM. Checked across the schema
# (`channels` has `follower_tier` and no count), every connector and every
# metrics field: Zernio's analytics are per-POST, and Instagram's `follows` is
# per-post follow attribution rather than an account total. So `retier_channel`
# takes the follower count from its CALLER and this module refuses to invent a
# source. Same typed absence the negative signal has, recorded the same honest
# way rather than papered over with a plausible-looking query.


def resolve_tier(follower_count: int, *, boundaries: dict[str, int]) -> str:
    """
    The tier a follower count falls in. Boundaries are INCLUSIVE lower bounds.

    `boundaries` is required and is never resolved from settings here -- callers
    wanting the operator's numbers go through `retier_channel`, the single place
    `get_account_tier_boundaries` is consulted. A defaulted boundary set inside
    a pure function is a governance number with nobody's name on it.
    """
    if follower_count < 0:
        raise ValueError(
            f"follower_count {follower_count!r} is negative; that is not a "
            f"follower count."
        )
    resolved = None
    for tier in ACCOUNT_TIERS:
        if follower_count >= boundaries[tier]:
            resolved = tier
    if resolved is None:
        raise ValueError(
            f"follower_count {follower_count} falls below every boundary in "
            f"{boundaries}. `get_account_tier_boundaries` refuses a set whose "
            f"lowest bound is above zero, so this is unreachable through the "
            f"operator's path and means a hand-built boundary set."
        )
    return resolved


def retier_channel(
    conn: psycopg.Connection,
    channel_id: int,
    *,
    follower_count: int,
    boundaries: dict[str, int] | None = None,
) -> tuple[str | None, str]:
    """
    Re-derive `channels.follower_tier` from a follower count. Returns (old, new).

    REQ-020: "accounts are re-tiered as they grow", and a re-tiering has to
    CHANGE THE BENCHMARK or it is bookkeeping. `tier_benchmark_channels` reads
    this column, so the comparison set moves the moment this function does.

    `boundaries=None` resolves them from `config.settings`, which is where the
    fail-closed refusal lives: `account_tier_boundaries` is null on disk, so the
    production path raises `TierBoundariesNotSet`. Every test supplies its own
    explicitly and says so -- the numbers are the operator's, and every
    published nano/micro/macro table is unsourced marketing prose.
    """
    resolved = get_account_tier_boundaries() if boundaries is None else boundaries
    tier = resolve_tier(follower_count, boundaries=resolved)
    previous = conn.execute(
        "SELECT follower_tier FROM channels WHERE id = %s", (channel_id,)
    ).fetchone()
    if previous is None:
        raise LookupError(f"no channels row with id {channel_id}")
    conn.execute(
        "UPDATE channels SET follower_tier = %s WHERE id = %s", (tier, channel_id)
    )
    return (None if previous[0] is None else str(previous[0])), tier


def tier_benchmark_channels(
    conn: psycopg.Connection, channel_id: int, *, min_tier_mates: int = MIN_TIER_MATES
) -> tuple[tuple[int, ...], str | None, str | None]:
    """
    The channels a post is benchmarked against: `(channel_ids, tier, reason)`.

    Returns the channel's own id alone, WITH A REASON, whenever a tier-relative
    set is unavailable -- no tier assigned, or too few tier-mates. Never a
    silent widening: comparing across tiers is measuring a small account against
    a large one and calling the difference performance.
    """
    row = conn.execute(
        "SELECT follower_tier FROM channels WHERE id = %s", (channel_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"no channels row with id {channel_id}")
    tier = row[0]
    if tier is None:
        return (
            (channel_id,),
            None,
            "channel has no follower_tier; account_tier_boundaries is null so "
            "nothing has been tiered",
        )

    mates = [
        int(other[0])
        for other in conn.execute(
            "SELECT id FROM channels WHERE follower_tier = %s AND id <> %s "
            "ORDER BY id",
            (tier, channel_id),
        ).fetchall()
    ]
    if len(mates) < min_tier_mates:
        return (
            (channel_id,),
            str(tier),
            f"tier {tier!r} has {len(mates)} other channel(s); "
            f"{min_tier_mates} is the floor for a tier-relative comparison",
        )
    return tuple(sorted([channel_id, *mates])), str(tier), None


def _benchmark_for(
    conn: psycopg.Connection,
    candidate: _Candidate,
    metric_name: str,
    now: dt.datetime,
    own_value: float,
) -> Benchmark:
    """
    REQ-020's tier-relative benchmark, or a LABELLED degradation to own-channel.

    Separate from `percentile_rank`, which stays same-channel/same-kind per
    REQ-020's own verification text. The two answer different questions -- "how
    did this do for us" and "how did this do for accounts our size" -- and
    collapsing them would lose the first the moment the second became
    available.
    """
    channels, tier, reason = tier_benchmark_channels(conn, candidate.channel_id)
    degraded = reason is not None
    if not degraded:
        values = _comparator_values(
            conn, candidate, metric_name, now, channel_ids=channels
        )
        if len(values) < MIN_COMPARATORS:
            degraded = True
            reason = (
                f"tier {tier!r} spans {len(channels)} channels but only "
                f"{len(values)} matured, read comparator(s); "
                f"{MIN_COMPARATORS} is the floor"
            )
            channels = (candidate.channel_id,)
    return Benchmark(
        basis=Benchmark.BASIS_OWN_CHANNEL if degraded else Benchmark.BASIS_TIER,
        tier=tier,
        channels=len(channels),
        degraded=degraded,
        reason=reason,
    )


def _engagement_rate_from(
    lookup: Any, publication_id: int, platform: str
) -> EngagementRate:
    """
    The one arithmetic behind both engagement reads.

    `lookup(field) -> float | None` abstracts WHEN the reading was taken --
    latest for the standalone `engagement_rate`, as-of the common maturation
    age for the scorer's batched path -- so the two cannot drift into
    different definitions of the same rate.
    """
    numerator = sum(
        value
        for value in (lookup(field) for field in ENGAGEMENT_NUMERATOR_FIELDS)
        if value is not None
    )
    denominator = lookup(ENGAGEMENT_BASIS_REACH)
    basis = ENGAGEMENT_BASIS_REACH
    if denominator is None:
        denominator = lookup(ENGAGEMENT_BASIS_IMPRESSIONS)
        basis = ENGAGEMENT_BASIS_IMPRESSIONS
    if denominator is None or denominator <= 0:
        raise ScoringUnmeasurable(
            f"publication {publication_id} has neither a "
            f"{platform}.{ENGAGEMENT_BASIS_REACH} nor a "
            f"{platform}.{ENGAGEMENT_BASIS_IMPRESSIONS} reading, so its "
            f"engagement rate has no denominator. REQ-020 asks for a "
            f"reach-based rate; a rate over an unknown base is not a rate.",
            reason=ScoringUnmeasurable.NO_ENGAGEMENT_DENOMINATOR,
        )
    return EngagementRate(
        publication_id=publication_id,
        value=numerator / denominator,
        basis=basis,
        numerator=float(numerator),
        denominator=float(denominator),
    )


def engagement_rate(
    conn: psycopg.Connection, publication_id: int, *, platform: str
) -> EngagementRate:
    """
    REQ-020's engagement rate: REACH-BASED where reach exists, labelled always.

    The numerator is `likes + comments + shares + saves` in the provider's own
    field spellings, platform-prefixed the way the collector stores them (D-44).
    A missing numerator field contributes nothing rather than refusing -- a post
    with no shares has no `shares` row -- but a missing DENOMINATOR refuses,
    because a rate over an unknown base is not a smaller rate, it is not a rate.

    Reads LATEST values. The scorer computes the same rate through
    `_engagement_rate_from` over the as-of batch, so a persisted
    `post_scores.engagement_rate` is the maturation-age reading while this
    standalone answers "what is it now".
    """

    def latest(field: str) -> float | None:
        if field == AUDIENCE_COMMENTS_FIELD:
            row = conn.execute(
                "SELECT count(*) FROM own_post_comments WHERE publication_id = %s",
                (publication_id,),
            ).fetchone()
            return float(row[0] if row else 0)
        return _latest_reading(conn, publication_id, f"{platform}.{field}")

    return _engagement_rate_from(latest, publication_id, platform)


@dataclasses.dataclass(frozen=True)
class _ReportSignals:
    """What `_report_only_signals` measured. Every field may honestly be None."""

    engagement: EngagementRate | None
    engagement_rate_percentile: float | None
    engagement_count_percentile: float | None
    clicks: int
    clicks_per_reach: float | None
    clicks_per_reach_percentile: float | None
    decomposition: dict[str, float | None]


#: The instagram-vocabulary extras the decomposition reads when the
#: platform carries them (D-44: stored verbatim, platform-prefixed).
#: `follows` is Zernio's per-post follow ATTRIBUTION -- the closest thing this
#: system has to "this post grew the account" -- and is NOT an account
#: follower total (that absence is `follower_counts`' reason to exist).
_DECOMPOSITION_EXTRA_FIELDS: tuple[str, ...] = (
    "follows",
    "ig_reels_avg_watch_time",
)


def _report_only_signals(
    conn: psycopg.Connection,
    candidate: _Candidate,
    comparator_rows: list[tuple[int, dt.datetime, str]],
    own_cutoff: dt.datetime,
) -> _ReportSignals:
    """
    The measurements beyond reach, computed at score time, entering the
    composite ONLY through `COMPOSITE_SIGNAL_WEIGHTS` (0.0 today).

    Before this existed the learner was blind to everything but reach: the
    engagement rate was computed and dropped, `link_clicks` was written by
    `site/api/g.js` and read by nobody, and installs/followers/engagement --
    three of the system's stated GOALS -- had no path into scoring at all.

    A missing signal does NOT stop a post being scored (`_engagement_or_none`'s
    old argument, kept): the guaranteed input is the central metric, and
    refusing a whole score because a secondary figure is unavailable would
    shrink the reward pool for a reason REQ-020 never asked for. Absences are
    None, never 0.0 -- except `clicks`, where an absent row IS the
    measurement: zero humans followed the link by the cutoff.

    Percentiles are ranked against THE SAME comparator set the central metric
    used (`comparator_rows`, passed in rather than re-selected), at the same
    common as-of age, and refuse to exist below `MIN_COMPARATORS` for the same
    reason the central rank does. Two round trips for everything: one batched
    metrics read, one batched clicks read.
    """
    platform = candidate.platform
    fields = (
        *ENGAGEMENT_NUMERATOR_FIELDS,
        ENGAGEMENT_BASIS_REACH,
        ENGAGEMENT_BASIS_IMPRESSIONS,
        *_DECOMPOSITION_EXTRA_FIELDS,
    )
    metric_names = tuple(f"{platform}.{field}" for field in fields)

    targets = [(candidate.publication_id, own_cutoff)] + [
        (pid, _as_of_cutoff(published_at, row_platform))
        for pid, published_at, row_platform in comparator_rows
    ]
    readings = _readings_as_of(conn, targets, metric_names)
    clicks_by_pid = _clicks_as_of(conn, targets)
    audience_by_pid = _audience_comments_as_of(conn, targets)

    def rate_or_none(publication_id: int) -> EngagementRate | None:
        def lookup(field: str) -> float | None:
            if field == AUDIENCE_COMMENTS_FIELD:
                return float(audience_by_pid.get(publication_id, 0))
            return readings.get((publication_id, f"{platform}.{field}"))

        try:
            return _engagement_rate_from(lookup, publication_id, platform)
        except ScoringUnmeasurable as refusal:
            if refusal.reason != ScoringUnmeasurable.NO_ENGAGEMENT_DENOMINATOR:
                raise
            return None

    def clicks_per_reach_or_none(publication_id: int) -> float | None:
        # REACH specifically, not the impressions fallback: "clicks per
        # reach" against two different denominators would be two statistics
        # wearing one percentile, `EngagementRate.basis`'s argument without
        # the label that makes it honest.
        reach = readings.get((publication_id, f"{platform}.{ENGAGEMENT_BASIS_REACH}"))
        if reach is None or reach <= 0:
            return None
        return clicks_by_pid.get(publication_id, 0) / reach

    engagement = rate_or_none(candidate.publication_id)
    comparator_rates = [
        rate.value
        for pid, _published_at, _platform in comparator_rows
        if (rate := rate_or_none(pid)) is not None
    ]
    engagement_rate_percentile = (
        _percentile_rank(engagement.value, comparator_rates)
        if engagement is not None and len(comparator_rates) >= MIN_COMPARATORS
        else None
    )
    comparator_counts = [
        rate.numerator
        for pid, _published_at, _platform in comparator_rows
        if (rate := rate_or_none(pid)) is not None
    ]
    engagement_count_percentile = (
        _percentile_rank(engagement.numerator, comparator_counts)
        if engagement is not None and len(comparator_counts) >= MIN_COMPARATORS
        else None
    )

    clicks = clicks_by_pid.get(candidate.publication_id, 0)
    clicks_per_reach = clicks_per_reach_or_none(candidate.publication_id)
    comparator_cpr = [
        value
        for pid, _published_at, _platform in comparator_rows
        if (value := clicks_per_reach_or_none(pid)) is not None
    ]
    clicks_per_reach_percentile = (
        _percentile_rank(clicks_per_reach, comparator_cpr)
        if clicks_per_reach is not None and len(comparator_cpr) >= MIN_COMPARATORS
        else None
    )

    def reading(field: str) -> float | None:
        return readings.get((candidate.publication_id, f"{platform}.{field}"))

    denominator = None if engagement is None else engagement.denominator
    shares = reading("shares")
    saves = reading("saves")
    decomposition: dict[str, float | None] = {
        # Shares tracked as ONE signal among several; "sends/shares is the #1
        # IG signal" is [M], so the signal is here and the rank is nowhere.
        "shares_rate": (
            None if denominator is None or shares is None else shares / denominator
        ),
        "saves_rate": (
            None if denominator is None or saves is None else saves / denominator
        ),
        # CTR = clicks / reach, the same figure the percentile signal ranks.
        "ctr": clicks_per_reach,
        # Raw, not a rate: an average watch time is already normalized.
        "ig_reels_avg_watch_time": reading("ig_reels_avg_watch_time"),
        # Per-post follow attribution -- the per-post follower signal the
        # review found collected daily and surfaced nowhere.
        "follows": reading("follows"),
    }

    return _ReportSignals(
        engagement=engagement,
        engagement_rate_percentile=engagement_rate_percentile,
        engagement_count_percentile=engagement_count_percentile,
        clicks=clicks,
        clicks_per_reach=clicks_per_reach,
        clicks_per_reach_percentile=clicks_per_reach_percentile,
        decomposition=decomposition,
    )


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    middle = n // 2
    if n % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _channels_of(conn: psycopg.Connection, publication_ids: list[int]) -> set[int]:
    if not publication_ids:
        return set()
    return {
        int(row[0])
        for row in conn.execute(
            "SELECT DISTINCT channel_id FROM publications WHERE id = ANY(%s)",
            (list(publication_ids),),
        ).fetchall()
    }


def channel_scoreboard(
    conn: psycopg.Connection,
    channel_id: int,
    *,
    now: dt.datetime,
    window_days: int = COMPARISON_WINDOW_DAYS,
) -> ChannelScoreboard:
    """
    REQ-020's TWO metrics for one channel: a central figure AND a breakout rate.

    Two numbers, computed separately, returned separately, and never combined
    anywhere in this module. The requirement's own argument is that they
    sometimes conflict and that optimizing the central one alone suppresses the
    risk-taking that produces breakouts -- a blend would silently restore that
    failure while appearing to satisfy the clause.

    The central figure is the MEDIAN composite, not the mean: this is the
    "robust central metric" REQ-020 names, and a mean over a window containing
    one breakout is dragged by exactly the observation the second metric exists
    to count separately.
    """
    rows = conn.execute(
        "SELECT s.composite_score, s.breakout "
        "  FROM post_scores s "
        "  JOIN publications p ON p.id = s.publication_id "
        " WHERE p.channel_id = %s "
        "   AND p.published_at >= %s "
        "   AND s.composite_score IS NOT NULL",
        (channel_id, now - dt.timedelta(days=window_days)),
    ).fetchall()
    if not rows:
        # `None` for the central figure and 0.0 for the rate, with `posts` at
        # zero telling them apart from "measured and zero". A rate over nothing
        # that reported 0.0 with no count beside it would read as a channel that
        # never breaks out.
        #
        # NOT NaN, AND THE REASON IS THE SEAM RATHER THAN THE STATISTIC
        # (06-REVIEW WR-05). NaN is the honest arithmetic for "median of
        # nothing", and this value travels into `ScoringPass.as_output()` and
        # then through `json.dumps(output, default=str)` in
        # `state_machine.complete_stage`. `json.dumps` defaults to
        # `allow_nan=True` and emits the bare token `NaN`, which is not valid
        # JSON; `output_json` is JSONB, so Postgres rejects it and the whole
        # scoring stage dead-letters on a syntax error naming a byte offset.
        #
        # It is REACHABLE, not theoretical: `touched` is the channels of
        # publications scored THIS pass, while this window counts publications
        # PUBLISHED in the trailing `window_days`. Nothing bounds a candidate's
        # own age -- `score_publication` checks only that the maturation window
        # has closed, never that the post is inside the comparison window -- so
        # a long-deferred publication that finally finds two matured comparators
        # is scored, puts its channel in `touched`, and is itself outside this
        # query. With no other scored post in the window, `rows` is empty.
        return ChannelScoreboard(
            channel_id=channel_id,
            posts=0,
            central_metric=None,
            breakouts=0,
            breakout_rate=0.0,
        )
    composites = [float(row[0]) for row in rows]
    breakouts = sum(1 for row in rows if bool(row[1]))
    return ChannelScoreboard(
        channel_id=channel_id,
        posts=len(rows),
        central_metric=_median(composites),
        breakouts=breakouts,
        breakout_rate=breakouts / len(rows),
    )


# ---------------------------------------------------------------------------
# REQ-019: the reward pool, and the two total exclusions that guard it
# ---------------------------------------------------------------------------
#
# The safety floor removed content BEFORE it was scored (`SafetyExcluded`,
# above). This is the second gate: the negative-signal veto, applied at the
# boundary where scores become BELIEF. Both are total.
#
# ORDER IS PART OF THE REQUIREMENT. REQ-019 asks for "the same winsorization
# applied to the reward signal, so one clickbait-adjacent spike cannot drag
# strategy toward it" -- which is only true if the capping happens BEFORE the
# update reads the series. `fold_scored_publications` therefore takes both
# `winsorize` and `update` as injectable seams, so a test can record the ORDER
# they were called in rather than inferring it. `tests/test_generation_cost_
# ledger.py` established that technique for the outbox write, with the same
# argument: after-the-fact recording is not recording, and a presence assertion
# passes with the steps swapped.


@dataclasses.dataclass(frozen=True)
class RewardObservation:
    """One post's contribution to the reward pool, capped before it counts."""

    publication_id: int
    #: The composite as scored. Kept so the capping is auditable afterwards.
    raw_reward: float
    #: The winsorized reward. THIS is what decides success.
    reward: float
    is_success: bool


@dataclasses.dataclass(frozen=True)
class RewardPool:
    """
    What the posterior update is allowed to see, and what was removed from it.

    `vetoed` is a tuple of ids rather than a count for `ScoringPass.deferred`'s
    reason: a growing veto list is a fact about the content being made, and a
    number would say only that the fact exists.
    """

    observations: tuple[RewardObservation, ...]
    #: Removed ENTIRELY by `negative_signal_flag`. Not down-weighted.
    vetoed: tuple[int, ...]
    winsorize_fraction: float
    #: Rows whose negative signal could not be measured -- every row today.
    unmeasurable: int

    @property
    def rewards(self) -> tuple[float, ...]:
        return tuple(o.reward for o in self.observations)


@dataclasses.dataclass(frozen=True)
class BeliefUpdate:
    """
    One (attribute, value) belief moved by this fold.

    Carries the whole `PosteriorRecord` rather than copies of its numbers. The
    record is REQ-006's typed accessor object, and pulling `alpha`/`beta` out
    into loose floats here would create the second unguarded read path that
    `tests/test_playbook_writer.py`'s Rule R exists to prevent -- one level
    further from the SQL, which is exactly where it would stop looking like one.
    """

    attribute: str
    value: str
    successes: int
    failures: int
    record: PosteriorRecord
    #: The brand this belief is about; `None` for the portfolio row.
    asset_id: int | None = None


@dataclasses.dataclass(frozen=True)
class FoldResult:
    """The pool that was folded, the beliefs it moved, and what it skipped."""

    pool: RewardPool
    updates: tuple[BeliefUpdate, ...]
    #: Scored publications with no `content_attributes` row. Counted, never
    #: guessed at: an attribute inferred here is a belief about a choice nobody
    #: made.
    missing_attributes: tuple[int, ...]
    #: Publications this call SKIPPED because `posterior_folds` already held
    #: them (06-REVIEW CR-01). Non-empty means a re-entry after an interrupted
    #: stage, and it must stay distinguishable from a month in which nothing
    #: matured -- both produce zero belief updates and they mean opposite
    #: things.
    already_folded: tuple[int, ...] = ()
    #: The brand rows moved by this fold (037), one per (brand, belief).
    #: `updates` stays the PORTFOLIO rows, as it always was.
    asset_updates: tuple[BeliefUpdate, ...] = ()
    #: Each brand's own pool -- winsorized within the brand (decision 6).
    #: `pool` is their union.
    pools_by_asset: tuple[tuple[int, RewardPool], ...] = ()


class AssetBackfillPending(Exception):
    """
    The fold refused: folded history has not been counted at the brand level.

    `posterior_folds` rows with `asset_folded_at IS NULL` are posts the
    portfolio rows hold and no brand row does. Folding new posts on top would
    write brand rows, after which `backfill_asset_level` refuses for good and
    those posts never reach their brand. So nothing folds until
    `ops/backfill_asset_posteriors.py --apply` has run; the scored posts stay in
    `post_scores`, and the ledger sweep picks them up on the next run.
    """

    def __init__(self, pending: int) -> None:
        self.pending = pending
        super().__init__(
            f"{pending} folded publications have not been counted at the brand "
            f"level yet (posterior_folds.asset_folded_at IS NULL). Run "
            f"`python -m ops.backfill_asset_posteriors --apply` first; folding "
            f"now would lock their history out of the brand rows."
        )


def build_reward_pool(
    conn: psycopg.Connection,
    publication_ids: list[int],
    *,
    winsorize_fraction: float,
    winsorize: Any = None,
) -> RewardPool:
    """
    The reward pool: vetoed rows REMOVED, then the survivors winsorized.

    Two steps, in this order, and both matter.

    THE VETO IS TOTAL. REQ-019 gives negative signals "veto power over
    reinforcing an otherwise high-engagement post", and a vetoed row contributes
    ZERO observations -- it is not in `observations`, so it moves neither
    `alpha` nor `beta` nor `n_obs`. A 0.5 weight would be the same defect with a
    smaller coefficient, and would be invisible in every count-based assertion.
    A vetoed row is also removed BEFORE winsorization, so it cannot set the cap
    for everyone else either.

    WINSORIZATION DECIDES SUCCESS. The success flag is computed from the
    WINSORIZED reward, not the raw one, which is what makes the capping do
    anything at all: a run whose top tail is a handful of clickbait-adjacent
    spikes has those spikes pulled down into the body and they stop counting as
    successes. `PublicationScore.is_success` is the uncapped per-post view and
    the two are allowed to disagree -- that disagreement IS the guardrail.

    `[ASSUMED]`: that the composite is the right reward signal to winsorize,
    and that capping the top band should be able to change a success flag. The
    brief gives the 1-5% band `[E]` for "trend inputs" and does not say what a
    reward signal is; this is the planner's and executor's reading of REQ-019's
    "the same winsorization applied to the reward signal", flagged for operator
    confirmation rather than presented as settled.
    """
    winsorize_fn = _winsorize if winsorize is None else winsorize
    if not publication_ids:
        return RewardPool(
            observations=(),
            vetoed=(),
            winsorize_fraction=winsorize_fraction,
            unmeasurable=0,
        )

    rows = conn.execute(
        "SELECT publication_id, composite_score, negative_signal_flag, "
        "       negative_signal_unmeasurable "
        "  FROM post_scores "
        " WHERE publication_id = ANY(%s) AND composite_score IS NOT NULL "
        " ORDER BY publication_id",
        (list(publication_ids),),
    ).fetchall()

    vetoed = tuple(int(row[0]) for row in rows if bool(row[2]))
    unmeasurable = sum(1 for row in rows if bool(row[3]))
    kept = [row for row in rows if not bool(row[2])]

    raw = [float(row[1]) for row in kept]
    capped = list(winsorize_fn(raw, winsorize_fraction))

    observations = tuple(
        RewardObservation(
            publication_id=int(row[0]),
            raw_reward=raw_value,
            reward=capped_value,
            is_success=capped_value >= SUCCESS_PERCENTILE,
        )
        for row, raw_value, capped_value in zip(kept, raw, capped)
    )
    return RewardPool(
        observations=observations,
        vetoed=vetoed,
        winsorize_fraction=winsorize_fraction,
        unmeasurable=unmeasurable,
    )


def _require_holdout_is_a_minority(
    conn: psycopg.Connection, holdout: list[int], *, now: dt.datetime
) -> None:
    """
    Refuse a holdout that is a majority of the population its ranks came from.

    THE POOL IS COUNTED WITH THE RANKS' OWN PREDICATES: same channel, same
    `kind`, inside the trailing `COMPARISON_WINDOW_DAYS`, scored. That is what
    `_comparator_values` selects, so the count is a mirror of the denominator
    the percentile ranks were actually taken against, and the comparison is
    made PER KIND -- a still image and a thirty-second video do not share a
    distribution, so they do not share a majority test either.

    WHY THIS IS NOT THE ALL-TIME COUNT IT USED TO BE (06-VERIFICATION NF-1)
    ------------------------------------------------------------------------
    The first version counted every scored post on the holdout's channels with
    no window predicate and no `kind` predicate. Against a holdout that is
    every scored post since the challenger's birth, that comparison reduces to

        len(holdout) * 2 <= pre_challenger + len(holdout)
          <=>  len(holdout) <= pre_challenger

    -- it passed whenever the challenger had less history ahead of it than
    behind it. A channel with a year of scored posts before the challenger
    therefore had a full year of silence available, while the degenerate state
    this guard exists to catch arrives after `COMPARISON_WINDOW_DAYS`. The
    guard was quietest in precisely the steady state its own docstring names.

    STILL AN APPROXIMATION, AND IN WHICH DIRECTION
    -----------------------------------------------
    `_comparator_values` builds a comparator list PER POST and excludes each
    candidate that had not matured at the moment that post was scored, so no
    single count reproduces every one of them. `composite_score IS NOT NULL`
    stands in for that -- a post has no composite until its window closed --
    and the remaining slack is the ordering WITHIN the window. Holdout members
    that fall outside the window are not counted on either side: they were
    ranked against a window that has since rolled past, and counting them
    against today's pool would refuse for a reason that is not this one.

    An EMPTY holdout is not refused: zero observations give Beta(1,1) and
    `evidence_verdict` refuses that on sufficiency, naming the evidence
    threshold, which is the refusal an operator can act on. A holdout entirely
    outside the window reaches the same refusal by the same route.
    """
    if not holdout:
        return
    ids = [int(value) for value in holdout]
    rows = conn.execute(
        "SELECT i.kind, "
        "       count(*) FILTER (WHERE p.id = ANY(%s)) AS holdout_n, "
        "       count(*) AS pool_n "
        "  FROM post_scores s "
        "  JOIN publications p ON p.id = s.publication_id "
        "  JOIN content_items i ON i.id = p.content_item_id "
        " WHERE p.channel_id IN ("
        "         SELECT DISTINCT p2.channel_id FROM publications p2 "
        "          WHERE p2.id = ANY(%s))"
        "   AND s.composite_score IS NOT NULL "
        "   AND p.published_at IS NOT NULL "
        "   AND p.published_at >= %s "
        " GROUP BY i.kind "
        " ORDER BY i.kind",
        (ids, ids, now - dt.timedelta(days=COMPARISON_WINDOW_DAYS)),
    ).fetchall()

    for kind, holdout_n, pool_n in rows:
        holdout_n = int(holdout_n)
        pool_n = int(pool_n)
        if holdout_n == 0 or holdout_n * 2 <= pool_n:
            continue
        raise HoldoutNotAMinority(
            f"the held-out set is {holdout_n} of the {pool_n} scored "
            f"{kind!r} publication(s) on its own channel(s) inside the "
            f"trailing {COMPARISON_WINDOW_DAYS} days. Success is a percentile "
            f"RANK against that same population, so a holdout holding more "
            f"than half of it contains the population's own median: its "
            f"success rate is pinned near {SUCCESS_PERCENTILE} by "
            f"construction and REQ-006's support bar cannot be cleared "
            f"however good the strategy is. This is refused rather than "
            f"answered, because the number that would come back reads exactly "
            f"like a strategy the evidence is against.",
            holdout_size=holdout_n,
            pool_size=pool_n,
            kind=str(kind),
        )


def _require_pool_accounts_for_every_id(
    holdout: list[int], pool: RewardPool
) -> None:
    """
    Every id handed to the gate is either an observation or a veto. Or it refuses.

    06-REVIEW WR-11. `own_evidence`'s provenance audit is a real guarantee for
    rows read out of `posteriors`, and it is VACUOUS here: `holdout_evidence`
    builds the `PosteriorRecord` it audits, with `alpha = 1 + successes` and
    `n_obs = successes + failures` computed from the same two locals one line
    apart, so `implied == n_obs` cannot fail by construction. The construction
    token still guarantees the SHAPE -- nothing can hand the gate a blended
    record -- but not what the audit's docstring claims, that the gate refuses
    "evidence whose origin it cannot account for".

    The origin of promotion evidence is `build_reward_pool`, so the real check
    belongs here. Its query filters `composite_score IS NOT NULL`, while
    `_temporal_split` selects on `matured_at IS NOT NULL` and does not, so a
    holdout id with no `post_scores` row or a NULL composite is DROPPED
    SILENTLY -- and a smaller `n` is exactly the direction that matters, because
    it flows straight into REQ-005's sufficiency test and its credible interval.
    "Twelve posts said this" and "twelve posts were offered and nine were
    readable" are different statements and the gate could not tell them apart.

    Note that the OBVIOUS assertion is the vacuous one: `successes + failures ==
    len(pool.observations)` holds by arithmetic, since `failures` is defined as
    the difference. The check that can fail is against the ids the CALLER
    passed, which is information the pool does not otherwise carry.
    """
    offered = set(holdout)
    accounted = {o.publication_id for o in pool.observations} | set(pool.vetoed)
    unaccounted = sorted(offered - accounted)
    if not unaccounted:
        return
    raise HoldoutUnaccounted(
        f"{len(unaccounted)} of {len(offered)} held-out publication(s) reached "
        f"neither the reward pool nor the veto list: {unaccounted}. "
        f"`build_reward_pool` reads `post_scores` where `composite_score IS NOT "
        f"NULL`, so an id with no score row or an unwritten composite "
        f"disappears without a trace and the gate sees a smaller n than it was "
        f"handed -- which is the direction REQ-005's sufficiency threshold and "
        f"its credible interval both move on. Refusing: 'these posts said this' "
        f"and 'these posts were offered and some were unreadable' are different "
        f"claims and a promotion must not be decided on the second while "
        f"reporting the first.",
        unaccounted=tuple(unaccounted),
    )


def holdout_evidence(
    conn: psycopg.Connection,
    publication_ids: list[int] | tuple[int, ...],
    *,
    attribute: str,
    value: str,
    winsorize_fraction: float,
    now: dt.datetime,
) -> OwnEvidence:
    """
    The OWN-EVIDENCE a set of scored publications carries. REQ-023's seam, filled.

    `strategy/promotion.py` takes an `EvidenceFor` callable -- ids in,
    `OwnEvidence` out -- and 06-04 deliberately shipped without a production
    implementation of it, because the only honest one has to answer "what does a
    set of publications say" and that question belongs to whichever module owns
    what a scored publication CONTRIBUTES. That is this one.

    THIS LIVES HERE AND NOT IN THE STAGE BODY, for 06-02's reason verbatim: the
    two REQ-019 guardrails have to hold at the boundary where a score becomes a
    belief, and a guardrail implemented in an orchestration body is a guardrail
    the next caller does not get. So the evidence is built from
    `build_reward_pool` -- the same veto, the same winsorization, the same
    success rule the posterior fold uses -- rather than from a second reading of
    `post_scores` that could drift from it. A vetoed publication contributes
    nothing to a promotion for exactly the reason it contributes nothing to a
    posterior.

    The record it constructs is NEVER WRITTEN and never read back; `id=0` is not
    a row id and is there because `PosteriorRecord` is the shape `own_evidence`
    audits. Routing through `own_evidence` rather than building an `OwnEvidence`
    directly is the point: that function is the one place the prior comes off,
    it is the one place the subtraction is audited against `n_obs`, and its
    construction token means there is no second way to make the gate's input.
    Here the prior IS uninformative -- these observations are ours, they are the
    only thing in the record, and `prior_alpha`/`prior_beta` are the Beta(1,1)
    base -- so the subtraction is a no-op and the audit still runs.

    AN EMPTY SET IS NOT REFUSED HERE, and that is deliberate. Zero observations
    give Beta(1, 1): the widest interval there is, so `evidence_verdict` refuses
    it as insufficient and the refusal an operator reads names the evidence
    threshold rather than an argument shape. A second refusal here would say the
    same thing in a different vocabulary one gate earlier.

    A MAJORITY HOLDOUT *IS* REFUSED HERE, BY NAME (06-REVIEW CR-02)
    ----------------------------------------------------------------
    `is_success` compares a WINSORIZED COMPOSITE against `SUCCESS_PERCENTILE`,
    and the composite is a weighted average of two percentile ranks of a post
    against its own channel's other posts. Ranks average 0.5 over their own
    population, and the median of a population lies inside any subset
    comprising more than half of it -- so once the holdout is a majority of the
    posts it is ranked against, its success rate is pinned near 0.5 BY
    CONSTRUCTION and REQ-006's ~0.80 bar is unclearable however good the
    strategy is. The comparison window is fixed and the holdout only grows, so
    that is not an edge case; it is the STEADY STATE, reached about
    `COMPARISON_WINDOW_DAYS` after any challenger is created, and it returns
    `reason="unsupported"` with an audit trail claiming the evidence was
    sufficient and against the challenger.

    So this refuses, loudly and by name, rather than returning a number whose
    meaning has quietly inverted. `HoldoutNotAMinority` carries both counts.

    WHAT CLOSED IT, AND WHAT IS STILL OPEN (T-06-15, 2026-09-08)
    --------------------------------------------------------------
    06-REVIEW CR-02 had three parts. All three now have an answer.

      (a) THE HOLDOUT IS FILTERED TO THE CHALLENGER'S ATTRIBUTES.
          `learning_stage._attribute_predicate` reads a `content_attributes`
          predicate off the challenger's own `constraints_json` and
          `_temporal_split` puts it in the `WHERE` clause, so the rows this
          function scores were selected BY the attribute the verdict is
          labelled with. A challenger naming no predicate is REFUSED by name;
          there is no permissive default, because "no predicate" and "every
          post on the channel" select the same population and that population
          was the defect. The Phase-5 cascade does not emit the key yet, so in
          production every challenger takes that refusal -- which is the point:
          nothing can be promoted on channel-wide evidence in the meantime.

      (b) THE HOLDOUT POSTS WERE MADE UNDER THE INCUMBENT, and that remains
          true. A challenger is by definition not active. What (a) selects is
          the REQ-012 exploration-slot posts carrying the challenger's
          attribute combination, published while the incumbent ran, so the
          evidence is about the ATTRIBUTES and not about the strategy's
          execution. No split can close that -- it needs the challenger to have
          run -- and the honest reading of a promotion is therefore "these
          attributes performed", not "this strategy would".

      (c) A MAJORITY HOLDOUT IS REFUSED, and since 06-VERIFICATION NF-1 the
          count that decides it uses the RANKS' own predicates rather than an
          all-time all-kind count that reduced to `post <= pre`.

    Both are recorded rather than papered over, and the refusal below means the
    gate now fails LOUDLY in the regime where its answer had become meaningless,
    instead of quietly returning the wrong reason forever.
    """
    holdout = list(publication_ids)
    _require_holdout_is_a_minority(conn, holdout, now=now)
    pool = build_reward_pool(
        conn,
        holdout,
        winsorize_fraction=winsorize_fraction,
    )
    _require_pool_accounts_for_every_id(holdout, pool)
    successes = sum(1 for observation in pool.observations if observation.is_success)
    failures = len(pool.observations) - successes
    record = PosteriorRecord(
        id=0,
        scope="global",
        attribute=attribute,
        value=value,
        alpha=UNINFORMATIVE_BASE + successes,
        beta=UNINFORMATIVE_BASE + failures,
        n_obs=successes + failures,
        prior_source=PRIOR_SOURCE_UNINFORMATIVE,
        prior_alpha=UNINFORMATIVE_BASE,
        prior_beta=UNINFORMATIVE_BASE,
    )
    return own_evidence(record)


def already_folded(
    conn: psycopg.Connection, publication_ids: list[int] | tuple[int, ...]
) -> frozenset[int]:
    """
    Which of these publications have already been folded into the beliefs.

    Reads `posterior_folds` (migration 016). Public because "has this been
    counted" is a question an operator and a test both have to be able to ask
    without going through the fold.
    """
    if not publication_ids:
        return frozenset()
    rows = conn.execute(
        "SELECT publication_id FROM posterior_folds "
        " WHERE publication_id = ANY(%s)",
        ([int(value) for value in publication_ids],),
    ).fetchall()
    return frozenset(int(row[0]) for row in rows)


def fold_scored_publications(
    conn: psycopg.Connection,
    publication_ids: list[int],
    *,
    winsorize_fraction: float,
    winsorize: Any = None,
    update: Any = None,
    run_id: int | None = None,
) -> FoldResult:
    """
    Fold a run's scored publications into per-attribute Beta posteriors. ONCE.

    THE ONE ENTRY POINT where a score becomes a belief, and therefore the one
    place the two REQ-019 guardrails have to hold together: the pool is built
    (veto applied, then winsorization) and only then is `update` called. Both
    steps are injectable so the ORDER is observable from outside -- see the
    section comment above for why presence assertions are not enough.

    `update` defaults to `learning.posteriors.update_posterior`, which is the
    only writer of `posteriors`. Injecting a recorder does not create a second
    write path; it wraps the same one.

    IDEMPOTENT BY LEDGER, AND THIS IS THE ONE STAGE THAT NEEDED IT BUILT
    ---------------------------------------------------------------------
    06-REVIEW CR-01. `state_machine.py`'s contract says a re-entered stage may
    re-run a body that already had its effect, and that a naturally idempotent
    body needs no more. The other three learning stages ARE naturally idempotent
    -- `post_scores`' primary key, the already-frozen skip, `_swap`'s CAS -- and
    this one was a pure accumulation with no natural key at all, re-deriving its
    whole tally from `scored_publication_ids` on every entry. A crash partway
    through counted those attributes twice, permanently, in the direction that
    PROMOTES.

    And nothing downstream could see it: `own_evidence`'s provenance audit
    compares `n_obs` against the own-evidence mass, and a double fold doubles
    both, so the audit stays consistent. That is the audit's blind spot, stated
    plainly here because the audit's own docstring does not state it -- it proves
    a row's internal arithmetic, never how many times the world was counted into
    it.

    So: publications already in `posterior_folds` are SKIPPED before the pool is
    built, and the ledger rows are written INSIDE the same transaction as the
    belief updates. Those two together are what make it safe. The skip alone
    would leave a window between the last `update_posterior` and the ledger
    write; the transaction alone would leave a second run free to fold again.

    THE WHOLE FOLD IS ONE TRANSACTION. These are autocommit connections, so each
    `update_posterior` used to commit independently and a crash could leave the
    beliefs half-moved -- a state no reader could identify and no operator could
    undo. `conn.transaction()` nests via savepoints, so wrapping the loop does
    not disturb `update_posterior`'s own transaction, and N is the number of
    categorical attributes (six), not the number of publications.

    TWO LEVELS SINCE 037, ONE COUNT. Each post moves its brand's row
    (`scope='asset'`) and the portfolio row (`scope='global'`) by the same
    outcome, inside that one transaction, so the portfolio is always the sum of
    its brands (`learning.posteriors.audit_hierarchy`). The pool is built PER
    BRAND -- veto, then winsorization within the brand (operator decision 6) --
    and the portfolio counts whatever the brands counted. Until the one-time
    backfill has counted pre-037 history at the brand level, the fold refuses
    (`AssetBackfillPending`) rather than lock that history out.

    `run_id` is FORENSIC and optional: it records which run folded a publication.
    The guarantee does not depend on it, which is deliberate -- a protection a
    caller has to remember to opt into is a protection the next caller does not
    get.
    """
    update_fn = update_posterior if update is None else update

    pending_backfill = asset_backfill_pending(conn)
    if pending_backfill:
        raise AssetBackfillPending(pending_backfill)

    requested = [int(value) for value in publication_ids]
    seen = already_folded(conn, requested)
    # Order preserved, duplicates within one call dropped: an id listed twice in
    # `scored_publication_ids` would otherwise be counted twice inside a single
    # fold, which the ledger cannot catch because it is checked once up front.
    pending: list[int] = []
    for publication_id in requested:
        if publication_id not in seen and publication_id not in pending:
            pending.append(publication_id)

    # PER BRAND, decision 6 (REQ-019's reading since 037): each brand's posts
    # are pooled -- vetoed, then winsorized -- among themselves. One brand's
    # viral week is not the cap on another brand's top tail.
    brand_of = _assets_of(conn, pending)
    by_asset: dict[int, list[int]] = {}
    for publication_id in pending:
        by_asset.setdefault(brand_of[publication_id], []).append(publication_id)
    pools = tuple(
        (
            asset_id,
            build_reward_pool(
                conn,
                ids,
                winsorize_fraction=winsorize_fraction,
                winsorize=winsorize,
            ),
        )
        for asset_id, ids in sorted(by_asset.items())
    )
    pool = _union_of(pools, winsorize_fraction=winsorize_fraction)

    asset_tally: dict[tuple[int, str, str], list[int]] = {}
    missing: list[int] = []
    for asset_id, asset_pool in pools:
        for observation in asset_pool.observations:
            values = _attributes_of(conn, observation.publication_id)
            if values is None:
                missing.append(observation.publication_id)
                log_event(
                    conn,
                    "learning.attributes_missing",
                    publication_id=observation.publication_id,
                    detail="scored publication has no content_attributes row",
                )
                continue
            for column, value in _belief_attributes(values):
                counts = asset_tally.setdefault((asset_id, column, value), [0, 0])
                counts[0 if observation.is_success else 1] += 1

    # The portfolio row is the SUM of its brands' rows -- the invariant
    # `learning.posteriors.audit_hierarchy` checks.
    tally: dict[tuple[str, str], list[int]] = {}
    for (_, attribute, value), (successes, failures) in asset_tally.items():
        counts = tally.setdefault((attribute, value), [0, 0])
        counts[0] += successes
        counts[1] += failures

    updates: list[BeliefUpdate] = []
    asset_updates: list[BeliefUpdate] = []
    # ONE TRANSACTION over every belief moved -- brand rows AND portfolio rows
    # -- AND the ledger rows that say they were moved. If this commits, the
    # beliefs and the record of them agree; if it does not, neither happened
    # and the re-entry folds cleanly. A ledger written after a separate commit
    # would leave exactly the window CR-01 is about, one statement narrower.
    with conn.transaction():
        for (asset_id, attribute, value), (successes, failures) in sorted(
            asset_tally.items()
        ):
            record = update_fn(
                conn,
                scope="asset",
                asset_id=asset_id,
                attribute=attribute,
                value=value,
                successes=successes,
                failures=failures,
            )
            asset_updates.append(
                BeliefUpdate(
                    attribute=attribute,
                    value=value,
                    successes=successes,
                    failures=failures,
                    record=record,
                    asset_id=asset_id,
                )
            )
        for (attribute, value), (successes, failures) in sorted(tally.items()):
            record = update_fn(
                conn,
                scope="global",
                attribute=attribute,
                value=value,
                successes=successes,
                failures=failures,
            )
            updates.append(
                BeliefUpdate(
                    attribute=attribute,
                    value=value,
                    successes=successes,
                    failures=failures,
                    record=record,
                )
            )

        # EVERY pending id, not only the ones that moved a belief. A vetoed
        # publication and one with no `content_attributes` row both contributed
        # nothing, and both were PROCESSED -- leaving them out of the ledger
        # would make every later run re-read them forever and would make
        # "already folded" mean "already changed something", which is a
        # different and much weaker claim. `asset_folded_at` says the brand
        # level was counted in the same breath as the portfolio level.
        for publication_id in pending:
            conn.execute(
                "INSERT INTO posterior_folds "
                "(publication_id, run_id, asset_folded_at) "
                "VALUES (%s, %s, now()) ON CONFLICT (publication_id) DO NOTHING",
                (publication_id, run_id),
            )

    return FoldResult(
        pool=pool,
        updates=tuple(updates),
        missing_attributes=tuple(missing),
        already_folded=tuple(sorted(seen)),
        asset_updates=tuple(asset_updates),
        pools_by_asset=pools,
    )


def _assets_of(conn: psycopg.Connection, publication_ids: list[int]) -> dict[int, int]:
    """Each publication's brand. `channels.asset_id` is NOT NULL, so every id has one."""
    if not publication_ids:
        return {}
    rows = conn.execute(
        "SELECT p.id, c.asset_id "
        "  FROM publications p "
        "  JOIN channels c ON c.id = p.channel_id "
        " WHERE p.id = ANY(%s)",
        (list(publication_ids),),
    ).fetchall()
    found = {int(row[0]): int(row[1]) for row in rows}
    absent = [pid for pid in publication_ids if pid not in found]
    if absent:
        raise ValueError(
            f"publications {absent} do not exist; a scored post with no "
            f"publication row has no brand to be counted at."
        )
    return found


def _attributes_of(
    conn: psycopg.Connection, publication_id: int
) -> tuple[Any, ...] | None:
    """
    The categorical values of a publication's item, or None if it has none.

    In `CATEGORICAL_COLUMNS` order. The SELECT must stay a literal (the
    writer-guard tests refuse composed SQL in this module), so it restates the
    columns, and `tests/test_story_type.py` holds it to the constant: a column
    added to the constant alone used to be dropped silently by `zip` and never
    scored.
    """
    row = conn.execute(
        "SELECT a.hook_type, a.format, a.topic_cluster, a.cta_type, "
        "       a.length_bucket, a.time_block, a.story_type "
        "  FROM publications p "
        "  JOIN content_attributes a ON a.content_item_id = p.content_item_id "
        " WHERE p.id = %s",
        (publication_id,),
    ).fetchone()
    return None if row is None else tuple(row)


def _belief_attributes(values: tuple[Any, ...]) -> list[tuple[str, str]]:
    """
    The (column, value) pairs a scored publication moves beliefs for.

    Every categorical column, minus a nested column's NON-LEVELS: a still's
    `story_type` is `none` and a pre-038 row's is `unspecified`, and a posterior
    on either would be a finding about the image lane or about history,
    labelled as a story type.
    """
    return [
        (column, str(value))
        for column, value in zip(CATEGORICAL_COLUMNS, values, strict=True)
        if str(value) not in NESTED_COLUMNS.get(column, ())
    ]


def _union_of(
    pools: tuple[tuple[int, RewardPool], ...], *, winsorize_fraction: float
) -> RewardPool:
    """Several brands' pools as one, for the readers that count across brands."""
    return RewardPool(
        observations=tuple(
            sorted(
                (o for _, pool in pools for o in pool.observations),
                key=lambda o: o.publication_id,
            )
        ),
        vetoed=tuple(sorted(v for _, pool in pools for v in pool.vetoed)),
        winsorize_fraction=winsorize_fraction,
        unmeasurable=sum(pool.unmeasurable for _, pool in pools),
    )


# ---------------------------------------------------------------------------
# 037's one-time backfill: the brand level for history the portfolio holds
# ---------------------------------------------------------------------------


def asset_backfill_pending(conn: psycopg.Connection) -> int:
    """How many folded publications have not been counted at the brand level."""
    return int(
        conn.execute(
            "SELECT count(*) FROM posterior_folds WHERE asset_folded_at IS NULL"
        ).fetchone()[0]
    )


@dataclasses.dataclass(frozen=True)
class AssetBackfillPlan:
    """What `ops/backfill_asset_posteriors.py` would write, before it writes it."""

    #: (asset_id, attribute, value) -> (successes, failures).
    tallies: dict[tuple[int, str, str], tuple[int, int]]
    #: Every ledger row the plan covers -- `mark_asset_folded`'s argument.
    publication_ids: tuple[int, ...]
    #: Historic fold calls re-run, one per `posterior_folds.run_id`.
    folds_replayed: int
    observations: int
    vetoed: tuple[int, ...]
    missing_attributes: tuple[int, ...]


def plan_asset_backfill(
    conn: psycopg.Connection,
    *,
    winsorize_fraction: float = WINSORIZE_FRACTION,
) -> AssetBackfillPlan:
    """
    Re-count folded history per brand, EXACTLY as the portfolio counted it.

    Each pre-037 fold pooled one run's posts across every brand, and that pool's
    winsorization decided which posts were successes. For the brand rows to add
    up to the portfolio rows (`audit_hierarchy`), the backfill must reproduce
    those success flags, not recompute them per brand: so the ledger is grouped
    by `run_id` -- one group is one historic fold call's pending set -- each
    group is pooled whole, with the same veto and the same winsorization, and
    only THEN are its outcomes split by brand. Per-brand winsorization
    (decision 6) starts with the first fold after the backfill; history is
    recorded as it was counted.

    Whether that reproduction is exact is MEASURED, not assumed: the script
    writes the plan inside a transaction, runs `audit_hierarchy`, and rolls back
    on any discrepancy. Ledger rows with no `run_id` (folds called outside a
    run) form one group of their own.
    """
    rows = conn.execute(
        "SELECT publication_id, run_id FROM posterior_folds "
        " WHERE asset_folded_at IS NULL "
        " ORDER BY publication_id"
    ).fetchall()
    groups: dict[int | None, list[int]] = {}
    for publication_id, run_id in rows:
        key = None if run_id is None else int(run_id)
        groups.setdefault(key, []).append(int(publication_id))

    tallies: dict[tuple[int, str, str], list[int]] = {}
    observations = 0
    vetoed: list[int] = []
    missing: list[int] = []
    for key in sorted(groups, key=lambda run: (run is None, run or 0)):
        pool = build_reward_pool(conn, groups[key], winsorize_fraction=winsorize_fraction)
        vetoed.extend(pool.vetoed)
        brand_of = _assets_of(conn, [o.publication_id for o in pool.observations])
        for observation in pool.observations:
            values = _attributes_of(conn, observation.publication_id)
            if values is None:
                missing.append(observation.publication_id)
                continue
            observations += 1
            asset_id = brand_of[observation.publication_id]
            for column, value in _belief_attributes(values):
                counts = tallies.setdefault((asset_id, column, value), [0, 0])
                counts[0 if observation.is_success else 1] += 1

    return AssetBackfillPlan(
        tallies={key: (s, f) for key, (s, f) in tallies.items()},
        publication_ids=tuple(int(row[0]) for row in rows),
        folds_replayed=len(groups),
        observations=observations,
        vetoed=tuple(sorted(vetoed)),
        missing_attributes=tuple(sorted(missing)),
    )


def clear_fold_ledger_for_rescore(conn: psycopg.Connection) -> dict[int, int | None]:
    """
    Empty `posterior_folds`, returning {publication_id: run_id} as it was.

    Only for the 2026-11-22 re-score, and only in the same transaction as
    `learning.posteriors.reset_posteriors_for_rescore`: a ledger cleared while
    the counts stay would refold every post on top of itself. The returned map
    lets the caller refold in the ORIGINAL run groups, so each pool is
    winsorized the way it first was.
    """
    rows = conn.execute(
        "DELETE FROM posterior_folds RETURNING publication_id, run_id"
    ).fetchall()
    return {int(r[0]): (int(r[1]) if r[1] is not None else None) for r in rows}


def mark_asset_folded(
    conn: psycopg.Connection, publication_ids: tuple[int, ...]
) -> int:
    """Record that these ledger rows are now counted at the brand level too."""
    if not publication_ids:
        return 0
    cursor = conn.execute(
        "UPDATE posterior_folds SET asset_folded_at = now() "
        " WHERE publication_id = ANY(%s) AND asset_folded_at IS NULL",
        (list(publication_ids),),
    )
    return int(cursor.rowcount)
