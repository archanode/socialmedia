"""
The daily metrics collector and its gap detector (D-42/D-43/D-44/D-45, REQ-016).

    .venv\\Scripts\\python.exe -m metrics.collector             # collect, then check
    .venv\\Scripts\\python.exe -m metrics.collector --dry-run   # check gaps, page nobody

What this is for
----------------
Instagram retains Insights for **90 days** `[V]`. After that the number is gone
from the platform, and no amount of asking retrieves it. So the warehouse is the
system of record from day one (REQ-016), and every reading it does not take
before the retention edge is permanent data loss -- not a delayed read.

Two halves, and the second one is the point
-------------------------------------------
`collect_metrics` pulls per-post analytics through the Zernio bridge and writes
raw observations. `check_metric_gaps` asks whether those rows APPEARED.

The second half exists because the first half can fail in the one way that
looks exactly like success: a collector that runs on schedule, logs that it ran,
and writes nothing. That is Phase 1's CR-01 in a new place -- a failed stage
refreshed `heartbeat_at` on every no-op resume, so the act of failing to make
progress was what kept the run looking alive. D-43 carries the constraint
forward verbatim:

    **The gap detector checks whether ROWS APPEARED, never whether the
    COLLECTOR RAN.**

Mechanically that means `check_metric_gaps` reads `max(collected_at)` per
publication out of `metrics_timeseries` and consults NO event, NO job-run
timestamp and NO in-process counter. `ops/health.py`'s silent-stream check needs
a `category NOT LIKE 'health.%'` clause to avoid watching a timestamp it
refreshes itself; the equivalent here is stronger and structural -- the detector
never touches the `events` table at all, so there is no bookkeeping for it to
accidentally count. `tests/test_metrics_collector.py::
test_gap_detector_reads_rows_not_collector_ran` pins both the behaviour and the
absence, including the mutation control: a detector keyed on the
`metrics.collected` event passes vacuously on the exact cycle that lost the data.

Tiering, because an alert channel that cries wolf is a broken alert channel
--------------------------------------------------------------------------
D-43 tiers by RECOVERABILITY, not by severity-in-the-abstract:

  * `metrics.gap`            WARNING. A missed reading that is still
                             backfillable -- the platform still holds the
                             number, so tomorrow's run recovers it. Always
                             logged, paged under the one-per-hour cooldown.
  * `metrics.terminal_loss`  ALERT. The loss is permanent or decision-relevant:
                             a publication at/past its maturation window with
                             ZERO readings (REQ-004 will never be able to score
                             it), or one approaching the 90-day retention edge
                             with holes.

Paging every miss was rejected: the rational response to 144 identical pages is
to mute the channel, which disables the alert path for everything after it.

Terminal-vs-transient, which the tiering above quietly assumed
--------------------------------------------------------------
D-43's tiers are about how BAD a miss is. They said nothing about whether asking
again could ever help, and until 2026-09-06 nothing here could: every platform
refusal arrived as a generic `PlatformError`, so a post that no longer exists
and a bad gateway were the same event. Both were retried daily to window close
and then weekly to `RETENTION_DAYS = 90`, and both paged. Live, on two posts the
operator published and then deleted on 2026-08-31: `metrics.paged` five times,
`metrics.terminal_loss` twice.

`connectors/zernio_client.py::_raise_for_404` now types the three things an HTTP
404 can be, and this module acts on each differently:

  * `PostUnreadable`         Zernio's application layer answered 404 for ONE
                             postId. Collection for that publication STOPS --
                             `publications.metrics_state = 'unreadable'`
                             (migration 012) -- and the operator is paged ONCE,
                             at the transition. The state is called `unreadable`
                             and not `deleted` because Zernio's response to a
                             read for a deleted post has never been observed;
                             the reason recorded on the row says UNVERIFIED and
                             the page quotes the `UPDATE` that resumes.
  * `AnalyticsEndpointGone`  the PATH is not routed `[V, observed 2026-08-31]`.
                             The whole cycle stops and ONE finding is raised,
                             subject'd on the path. No publication is marked --
                             the posts are fine, a constant is wrong.
  * anything else            unchanged. Recorded per publication, retried
                             tomorrow. A 404 whose body was not JSON is
                             deliberately in this bucket: an HTML page from an
                             edge appliance is not Zernio answering, and typing
                             it terminal would silently lose a live post's
                             history.

"Page once" is structural rather than time-based, and that distinction is the
point. The finding is raised at the TRANSITION; a finding re-derived from the
state would be re-derived every cycle and re-paged whenever the hour cooldown
lapsed. `check_metric_gaps` therefore skips any publication carrying a
`metrics_state` -- reading `publications`, never `events`, so CR-01 stays
structural.

The 202 that never ends, which is what was ACTUALLY paging (2026-09-07)
------------------------------------------------------------------------
The 404 machinery above is real and it was not what was happening. Checked
against the production event timeline and payloads: the deleted posts answer
**HTTP 202 "still syncing"**, every day since 2026-09-01, and are still doing
it. `PostUnreadable` never fires. So the pending branch below wrote
`metrics.pending`, moved on, and believed the provider indefinitely, while
`check_metric_gaps` re-derived the same finding from the same row every cycle:

    {"kind": "metrics.terminal_loss",
     "detail": {"age_days": 5.49, "platform": "instagram", "readings": 0,
                "publication_id": 2, "maturation_days": 3}, "subject": "2"}

NOTHING BOUNDED HOW LONG `pending` MAY PERSIST. `_stall_pending` bounds it, with
migration 013's second state and NO new number:

  * `sync_stalled`  the provider answered 202 past the maturation window with
                    ZERO readings. Recorded on the row, paged ONCE at the
                    transition. Called `sync_stalled` and not `deleted` because
                    this project has watched Zernio answer 202 for posts that
                    WERE deleted -- which shows a 202 cannot establish a post is
                    alive, not that it can establish one is dead (WINDOWS #34).

Two things make that safe without inventing a bound:

  1. The threshold is not new. `readings == 0 and age_days >= maturation_days`
     is the exact condition `check_metric_gaps` has raised `metrics.terminal_loss`
     on since day one, and D-43 justifies it: REQ-004 can never score a post
     with no rows at window close, and the in-window series is not backfillable.
     Only WHERE it is evaluated changed -- from a state re-derived daily to a
     transition recorded once.

  2. Polling is untouched. `sync_stalled` is deliberately NOT in
     `COLLECTION_ENDING_STATES`, so `_is_due` keeps asking on the D-42 cadence
     to `RETENTION_DAYS`. The bound that WOULD have needed evidence is "how long
     may a legitimate sync take before we stop asking" -- unmeasured, no SLA in
     the docs, and the only 202 duration ever observed here is the failing one.
     By not stopping, the "too tight" direction (abandoning a slow sync, which
     REQ-016 makes permanent loss) is removed rather than traded off. A
     premature mark costs one page, and `_clear_sync_stalled` reverses it the
     moment a reading lands.

So the column now answers two questions, and `LivePublication` has a property
for each: `terminal_reported` (any state -- stop REPORTING) gates the detector,
`collection_stopped` (`COLLECTION_ENDING_STATES` only -- stop POLLING) gates
`_is_due`.

Raw names, raw values (D-44)
----------------------------
`metric_name` is the provider's own field name, VERBATIM, platform-prefixed:
`instagram.reach`, `tiktok.views`. Never `zernio.*` (the bridge is a transport,
not a source), never renamed, never rounded, never unit-converted. Any
cross-platform notion of "views" is a mapping applied at READ time and kept in
one documented place.

That is an evidence-discipline rule before it is a schema rule. If TikTok's
"views" later turns out to count something different from Instagram's, every
historical row written under a normalized name would already have asserted they
were the same -- the `[M]`-laundered-into-fact failure `CLAUDE.md` names as this
project's most likely way to fail. The warehouse holds observations;
interpretation happens on the way out, where being wrong is a re-read instead of
unrecoverable loss.

Rate limits (D-45)
------------------
REQ-016 as written says to read Meta's `X-Business-Use-Case-Usage` header and
back off proactively. Through the Zernio bridge (D-29/D-31) **that header goes
to Zernio, not to us** -- the named mechanism is not visible on the path this
project chose. The requirement's INTENT is preserved by honoring Zernio's own
signalling: `Retry-After` on a 429, and a proactive stop when
`X-RateLimit-Remaining` runs down, so a limit is never discovered by hitting one
blind. The gap between the named mechanism and the substituted one is recorded
in `.planning/REQUIREMENTS.md` under REQ-016 rather than papered over by a test
that quietly means less than it claims.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import logging
import sys
from typing import Any, Callable, Iterable

import psycopg

from connectors.ports import (
    AnalyticsEndpointGone,
    AnalyticsResult,
    PlatformError,
    PostUnreadable,
)
from connectors.zernio_client import (
    ANALYTICS_PATH,
    RateLimited,
    ZernioNotConfigured,
    ZernioPublisher,
)
from db.client import get_conn, log_event
from notify import build_notifier
from ops.health import COOLDOWN_MINUTES, Finding

logger = logging.getLogger(__name__)

__all__ = [
    "COLLECTION_ENDING_STATES",
    "CollectionResult",
    "DAILY_MARGIN_DAYS",
    "LivePublication",
    "MATURATION_DAYS",
    "METRICS_STATE_SYNC_STALLED",
    "METRICS_STATE_UNCONFIGURED",
    "METRICS_STATE_UNREADABLE",
    "METRICS_STATE_WITHDRAWN",
    "RETENTION_DAYS",
    "withdraw_publication",
    "TAPER_INTERVAL_DAYS",
    "check_metric_gaps",
    "collect_metrics",
    "metrics_job",
    "production_client_factory",
    "record_follower_count",
]


# ---------------------------------------------------------------------------
# Cadence (D-42)
# ---------------------------------------------------------------------------

#: How long after publication a post's numbers are still moving enough that
#: REQ-004 forbids scoring it. `tiktok` and `instagram` are REQ-004's own
#: windows `[E]`.
#:
#: `facebook` is `[ASSUMED]`, mirroring Instagram: REQ-029 makes Facebook a
#: redistribution channel for the same Reel, and no primary source publishes a
#: Facebook maturation window. It is tagged rather than silently equated because
#: an assumed number that stops being visible as an assumption is exactly how an
#: `[M]` gets laundered into a fact. If a Facebook-specific window is ever
#: evidenced, this is the one place to change.
MATURATION_DAYS = {
    "tiktok": 10,  # [E] REQ-004
    "instagram": 3,  # [E] REQ-004
    "facebook": 3,  # [ASSUMED] mirrors instagram; no primary source
}

#: The window for a platform nobody has given us a number for. The LONGEST known
#: window, not the shortest: guessing short would stop collecting while the post
#: was still moving, and the reading we failed to take is the one that cannot be
#: recovered. Over-collecting costs one API call a day.
DEFAULT_MATURATION_DAYS = max(MATURATION_DAYS.values())

#: Daily collection continues past window close by this margin. The window is
#: when numbers stop MOVING much, not when they stop moving at all, and a few
#: extra daily readings make the difference between "this post grew" and "this
#: post spiked and died" legible in the series.
DAILY_MARGIN_DAYS = 4

#: After the daily phase, one reading a week until the retention edge.
TAPER_INTERVAL_DAYS = 7

#: Instagram's Insights retention `[V]`. Past this there is nothing left to
#: collect, from anyone, ever.
RETENTION_DAYS = 90

#: A daily job does not fire at exactly the same second each day, and a reading
#: taken 24h05m after the last one must not be treated as "already done today".
#: Slightly under a day, so the daily cadence is genuinely daily.
DAILY_INTERVAL_HOURS = 20

#: Grace added to the EXPECTED interval before the gap detector calls a reading
#: overdue. Two hours of scheduler jitter is not a gap.
OVERDUE_GRACE_HOURS = 2

#: How close to the retention edge counts as "approaching" for the terminal
#: tier. A week of runway: enough for an operator to notice and act, not so
#: early that a taper-phase publication with one missed week alerts.
RETENTION_EDGE_DAYS = RETENTION_DAYS - TAPER_INTERVAL_DAYS

#: How long a terminal loss keeps being reported after it became permanent.
#:
#: Without a bound, a publication that lost its numbers alerts forever and
#: nothing an operator does can ever clear it -- which is the alert-fatigue
#: failure D-43 tiers to avoid, arriving through the back door of an
#: unresolvable finding. The LOSS is not forgotten: every finding is written to
#: `events` as `metrics.finding` and stays there. What expires is the paging,
#: not the record.
TERMINAL_REPORT_DAYS = 7

#: `publications.metrics_state` value 1 of 2 (migration 012).
#:
#: `unreadable`, never `deleted`. The collector asked about one post and Zernio's
#: application layer answered 404; what that MEANS is unverified, because
#: Zernio's response to a read for a deleted post has never been observed. The
#: word here is what was seen, and `metrics_state_reason` carries the sentence
#: that says so -- including the word UNVERIFIED -- so nothing downstream can
#: read the row as a claim that a post was deleted.
METRICS_STATE_UNREADABLE = "unreadable"

#: `publications.metrics_state` value 2 of 2 (migration 013).
#:
#: The provider answered HTTP 202 "accepted, still syncing" `[CITED]`, kept
#: answering it past the post's maturation window, and produced ZERO rows.
#: `sync_stalled` is what was OBSERVED. It is not `deleted` and not `gone`:
#: WINDOWS #34 is still open, and the two live rows that produced this fix are
#: posts the operator DID delete and which Zernio nevertheless reports as
#: syncing -- which proves only that a 202 does not establish a post is alive,
#: never that it establishes one is dead. A provider-side sync fault answers
#: identically.
#:
#: Unlike `unreadable` this state does NOT stop polling. See
#: `COLLECTION_ENDING_STATES`.
METRICS_STATE_SYNC_STALLED = "sync_stalled"

#: `publications.metrics_state` value 3 of 3 (migration 026).
#:
#: OUR configuration cannot read this account: the channel has no active
#: account with a `credential_ref`, or the machine-scoped store could not
#: serve the API key. The post is alive and the platform was never even asked
#: -- which is why this is its own state and not `unreadable` (the platform
#: refused a postId) and not `sync_stalled` (the provider answered and is
#: syncing). This is the value WINDOWS #35 named as a candidate and 013
#: declined for lack of an observation; the observation since arrived as this
#: module's own "RECORDED, NOT FIXED" comment and the daily terminal-loss
#: pages it predicted.
#:
#: Like `sync_stalled` it does NOT stop polling (the defect is ours, the fix
#: is one operator UPDATE, and the state clears itself on the first fetch that
#: gets through). Like every state it DOES stop the gap detector re-deriving
#: a finding -- the operator is told once, at the transition, with the remedy
#: quoted, instead of once a day for ~94 days.
METRICS_STATE_UNCONFIGURED = "unconfigured"

#: The states that end POLLING, as distinct from the states that end REPORTING.
#:
#: Every `metrics_state` stops the gap detector re-deriving a finding about the
#: publication (`LivePublication.terminal_reported`). Only these stop `_is_due`
#: (`LivePublication.collection_stopped`). One column, two questions, because
#: the two questions have different answers:
#:
#:   * `unreadable` -- Zernio's application layer refused this specific postId
#:     with a 404. Another call gets the same refusal, so the call buys nothing
#:     and polling ends.
#:   * `sync_stalled` -- the provider says it is still syncing. It may be lying,
#:     it may be broken, or it may be slow, and NOBODY HAS MEASURED how long a
#:     legitimate Zernio sync can take: 202 carries no SLA in the docs, and the
#:     only 202 duration this project has ever observed is the failing one. So
#:     polling is left exactly where D-42 put it, ending at `RETENTION_DAYS`
#:     where there is provably nothing left to fetch.
#:
#: That asymmetry is what removes the need to invent a bound. Marking a
#: publication `sync_stalled` too early costs ONE page and then clears itself
#: when a reading lands; it cannot cost a reading, because no reading is skipped.
#: The "too tight" error direction -- abandoning a genuinely slow sync, which
#: REQ-016 makes permanent rather than delayed -- is removed rather than traded
#: against the "too loose" one.
#:
#:   * `unconfigured` (migration 026) is likewise ABSENT, for the same
#:     structure one seam over: the post is alive, the fix is one operator
#:     UPDATE on `accounts.credential_ref`, and polling is what NOTICES the fix
#:     -- the first fetch that gets through clears the state
#:     (`_clear_unconfigured`). Stopping polling would turn a five-minute
#:     configuration repair into a repair plus a manual re-arm nobody is told
#:     about.
#: `publications.metrics_state` value 4 of 4 (migration 030).
#:
#: The OPERATOR set this: they deleted the post from the platform, an assertion
#: the collector could never derive from the wire (a deleted post answers 202
#: "still syncing", identical to a live one -- 013's own two rows prove it). So
#: unlike `sync_stalled` and `unconfigured`, which keep polling because a 202 or
#: a config fault might resolve, `withdrawn` STOPS polling: the object is gone,
#: and every further fetch is spend that can never land a reading. Set via
#: `withdraw_publication`; cleared by an operator UPDATE if they were wrong.
METRICS_STATE_WITHDRAWN = "withdrawn"

#: The states that end POLLING, as distinct from the states that end REPORTING.
#: `unreadable` (Zernio's own 404) and `withdrawn` (the operator's assertion the
#: post is deleted) both mean no future fetch can succeed; the other two states
#: keep polling because their premise can still be falsified by a reading.
COLLECTION_ENDING_STATES = frozenset(
    {METRICS_STATE_UNREADABLE, METRICS_STATE_WITHDRAWN}
)


#: Stop calling when the provider says this much budget is left. `remaining` is
#: `None` when the header was absent, which means NOT OBSERVED and never zero --
#: a fabricated default is a number the caller cannot tell from an observation.
RATE_LIMIT_RESERVE = 1


# ---------------------------------------------------------------------------
# Scheduler slot
# ---------------------------------------------------------------------------

#: 04:15 local. After the 03:30 backup rather than alongside it -- a job that
#: reads every publication and one that reads every table should not contend --
#: and off the hour for the same reason `ops/backup.py` is.
METRICS_HOUR = 4
METRICS_MINUTE = 15


class MetricsAccountNotConfigured(RuntimeError):
    """
    A live publication whose channel has no Zernio accountId to read it with.

    Typed rather than skipped silently: a publication nobody can collect for is
    a publication heading for `metrics.terminal_loss`, and the operator needs
    the cause recorded at the moment it is knowable, not inferred later from an
    alert about the consequence.
    """


@dataclasses.dataclass(frozen=True)
class LivePublication:
    """One published post the collector may have work to do for."""

    publication_id: int
    channel_id: int
    platform: str
    platform_post_id: str
    credential_ref: str | None
    published_at: dt.datetime
    age_days: float
    last_collected: dt.datetime | None
    readings: int
    #: `publications.metrics_state` (migrations 012 and 013). None for every
    #: publication nothing has been concluded about; `METRICS_STATE_UNREADABLE`
    #: once the platform answered 404 for this specific post, or
    #: `METRICS_STATE_SYNC_STALLED` once the provider kept answering 202 past
    #: the maturation window with nothing to show for it.
    metrics_state: str | None = None
    metrics_state_reason: str | None = None

    @property
    def terminal_reported(self) -> bool:
        """
        Has a terminal finding for this publication ALREADY been raised, once?

        Read by `check_metric_gaps` to stop reporting. Every `metrics_state`
        value sets it, because every value is written at a TRANSITION that
        raised exactly one finding -- and re-deriving that finding from the
        resulting state is the daily-page defect twice over (2026-09-06 for the
        404, 2026-09-07 for the stalled sync).

        Read from `publications`, never from `events`. That is not incidental:
        D-43/CR-01 makes "the detector never reads its own bookkeeping"
        structural, and a terminal state stored as an event would have forced
        the detector to break it. It is exactly why migration 012 put the state
        on the row.
        """
        return self.metrics_state is not None

    @property
    def collection_stopped(self) -> bool:
        """
        Has POLLING for this publication ended? Narrower than `terminal_reported`.

        Read by `_is_due` to stop the D-42 cadence. Only the states in
        `COLLECTION_ENDING_STATES` qualify: a publication whose sync stalled is
        still asked, every cycle, on the unchanged cadence, because nobody has
        measured how long a legitimate sync can take and a reading not taken
        before the retention edge is permanent loss rather than a delayed read
        (REQ-016).
        """
        return self.metrics_state in COLLECTION_ENDING_STATES

    @property
    def maturation_days(self) -> int:
        return MATURATION_DAYS.get(self.platform, DEFAULT_MATURATION_DAYS)

    @property
    def in_daily_phase(self) -> bool:
        return self.age_days <= self.maturation_days + DAILY_MARGIN_DAYS

    @property
    def expected_interval_hours(self) -> float:
        """The cadence the collector is on right now (D-42)."""
        if self.in_daily_phase:
            return 24.0
        return TAPER_INTERVAL_DAYS * 24.0

    def hours_since_last(self, now: dt.datetime) -> float | None:
        if self.last_collected is None:
            return None
        return (now - self.last_collected).total_seconds() / 3600.0


@dataclasses.dataclass(frozen=True)
class CollectionResult:
    """What one cycle did. Returned for the caller and for the tests."""

    considered: int
    collected: int
    rows_written: int
    pending: int
    failed: int
    deferred: bool = False
    retry_after: float | None = None
    #: Publications whose collection ENDED this cycle -- the platform answered
    #: 404 for the post itself and `metrics_state` was written. Counted apart
    #: from `failed` because they are the opposite of a failure to be retried:
    #: `failed` means "ask again tomorrow", this means "never ask again".
    stopped: int = 0
    #: Publications marked `sync_stalled` this cycle: still `pending`, still
    #: zero readings, now past their maturation window. Counted apart from both
    #: `pending` and `stopped` because it is neither -- the provider is still
    #: being asked (unlike `stopped`) and the operator has now been told once
    #: (unlike `pending`, which is silent by design).
    stalled: int = 0
    #: Publications whose `sync_stalled` state CLEARED this cycle because a
    #: reading finally landed. The premise of the state was "zero readings"; one
    #: row falsifies it, so the state removes itself and normal gap detection
    #: resumes. Counted so a cycle can say the recovery happened.
    unstalled: int = 0
    #: Publications marked `unconfigured` this cycle: a typed configuration
    #: exception (`MetricsAccountNotConfigured` / `ZernioNotConfigured`) with
    #: no prior state on the row. Counted apart from `failed` because the
    #: remedy owner differs -- `failed` is the provider having a minute,
    #: this is OUR configuration, and only an operator can fix it.
    unconfigured: int = 0
    #: Findings raised BY COLLECTION, as distinct from the gap detector's.
    #:
    #: They travel on the result rather than being paged here because paging
    #: lives in `page_findings`, once, with the cooldown -- and because this is
    #: what makes "page ONCE" structural instead of time-based. A publication
    #: transitions to `unreadable` exactly once (afterwards `_is_due` is False,
    #: so it is never called about again), so a finding raised at the transition
    #: is raised exactly once in the life of that publication. A finding derived
    #: from the STATE instead would be re-derived every cycle, which is the
    #: daily-page half of the defect this fixes.
    findings: tuple[Finding, ...] = ()


# ---------------------------------------------------------------------------
# The production edge (RESEARCH Pattern 2/3, D-31)
# ---------------------------------------------------------------------------


def production_client_factory(publication: LivePublication) -> ZernioPublisher:
    """
    One real `ZernioPublisher` per (account, platform). The scheduler's default.

    `client_factory` is an injectable seam so tests can hand in a fake -- but the
    seam existing proves nothing about what runs at 04:15. Plan 02-08 found that
    exact gap twice in this phase: a factory declared as a key link by earlier
    plans and implemented by no task, invisible because every test injected past
    it. So this is a concrete module-level function, it is the registered job's
    DEFAULT, and `test_job_metrics_default_client_factory_constructs_zernio`
    resolves that default and exercises it rather than trusting the signature.

    `accounts.credential_ref` holds Zernio's `accountId` -- a REFERENCE, not a
    secret (RESEARCH Pattern 3). The API key is fetched from the machine-scoped
    store at CALL time (D-22), so construction here touches no secret at all,
    which is what lets a test build real instances without a store.

    Never a shared singleton: `PublisherPort.creator_info()` takes no arguments
    because one adapter speaks for exactly one account (RESEARCH Pattern 2), and
    a shared instance with a call-time account id would need the Protocol
    widened.
    """
    account_id = (publication.credential_ref or "").strip()
    if not account_id:
        raise MetricsAccountNotConfigured(
            f"publication {publication.publication_id} is on channel "
            f"{publication.channel_id} ({publication.platform}), which has no "
            f"active account with a credential_ref -- so no Zernio accountId is "
            f"known and its metrics cannot be read. Fix it with:  UPDATE "
            f"accounts SET credential_ref = '<zernio accountId>' WHERE "
            f"channel_id = {publication.channel_id};"
        )
    return ZernioPublisher(account_id=account_id, platform=publication.platform)


ClientFactory = Callable[[LivePublication], Any]


# ---------------------------------------------------------------------------
# Reading the world: ONE query, no per-row chatter
# ---------------------------------------------------------------------------

# Supabase is across the network (the operator-approved deviation 1), so the
# cost model is round trips, not rows. `db/spend_guard.py` aggregates in SQL for
# the same reason. `DISTINCT ON` picks one active account per channel with the
# same `ORDER BY ... acc.id` tie-break `ops/submit.production_adapters` uses, so
# the collector and the publisher resolve the same account for a channel.
_LIVE_PUBLICATIONS_SQL = """
SELECT DISTINCT ON (p.id)
       p.id,
       p.channel_id,
       c.platform,
       p.platform_post_id,
       acc.credential_ref,
       p.published_at,
       EXTRACT(EPOCH FROM (%(now)s::timestamptz - p.published_at)) / 86400.0,
       m.last_collected,
       COALESCE(m.readings, 0),
       p.metrics_state,
       p.metrics_state_reason
  FROM publications p
  JOIN channels c ON c.id = p.channel_id
  LEFT JOIN accounts acc
         ON acc.channel_id = c.id AND acc.status = 'active'
  LEFT JOIN LATERAL (
       SELECT max(mt.collected_at) AS last_collected, count(*) AS readings
         FROM metrics_timeseries mt
        WHERE mt.publication_id = p.id
  ) m ON true
 WHERE p.status = 'published'
   AND p.published_at IS NOT NULL
   AND p.published_at >= %(now)s::timestamptz
                         - make_interval(days => %(horizon)s)
 ORDER BY p.id, acc.id
"""


class MetricsSchemaOutOfDate(RuntimeError):
    """
    The database has no `publications.metrics_state`. Migration 012 is unapplied.

    Typed, and loud, because of WINDOWS #33: NOTHING BUT THE TEST SUITE APPLIES
    MIGRATIONS. The suite migrates its own database, so every test here passes
    against a fully-migrated schema while production can sit several behind and
    nothing reports the drift until a runtime error.

    Without this, that runtime error would be an `UndefinedColumn` raised inside
    `_live_publications`, caught by `metrics_job`'s outer handler, logged, and
    turned into an empty finding list -- a collector that runs on schedule, logs
    that it ran, and collects nothing. That is CR-01's failure exactly, and it
    would be introduced BY the commit that fixed a different one.

    So the message names the command instead:

        .venv\\Scripts\\python.exe -m db.migrate
    """


def _live_publications(
    conn: psycopg.Connection, now: dt.datetime, horizon_days: int
) -> list[LivePublication]:
    try:
        rows = conn.execute(
            _LIVE_PUBLICATIONS_SQL, {"now": now, "horizon": horizon_days}
        ).fetchall()
    except psycopg.errors.UndefinedColumn as exc:
        raise MetricsSchemaOutOfDate(
            "metrics collection needs publications.metrics_state, added by "
            "db/migrations/012_publications_metrics_state.sql, and this "
            "database does not have it. Nothing applies migrations "
            "automatically (WINDOWS #33) -- run:  "
            ".venv\\Scripts\\python.exe -m db.migrate\n"
            f"Postgres said: {exc}"
        ) from exc
    return [
        LivePublication(
            publication_id=row[0],
            channel_id=row[1],
            platform=row[2],
            platform_post_id=row[3],
            credential_ref=row[4],
            published_at=row[5],
            age_days=float(row[6]),
            last_collected=row[7],
            readings=int(row[8]),
            metrics_state=row[9],
            metrics_state_reason=row[10],
        )
        for row in rows
    ]


def _now(now: dt.datetime | None) -> dt.datetime:
    """
    ONE clock for ages, cadence and `collected_at`.

    Injectable, and used for the WRITE as well as the comparisons: plan 02-04's
    token work found that computing an instant on one machine and comparing it
    against `now()` on another makes the comparison a statement about clock
    skew. `collected_at` is bound explicitly rather than left to the column
    default for exactly that reason.
    """
    if now is None:
        return dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=dt.timezone.utc)
    return now


# ---------------------------------------------------------------------------
# Collection (D-42/D-44/D-45)
# ---------------------------------------------------------------------------


def _is_due(publication: LivePublication, now: dt.datetime) -> bool:
    """D-42's cadence: daily through window close + margin, then weekly to day 90."""
    if publication.collection_stopped:
        # THE FIX. Previously nothing here could ever stop short of day 90, so a
        # post the platform kept answering 404 for was asked about every day
        # through window close and then every week to the retention edge -- 90
        # days of calls that could not succeed, and a page on most of them.
        #
        # Checked BEFORE the retention test on purpose: the retention test is
        # about how old the post is, and this is about what the platform said.
        # Ordering them the other way would make the stop depend on age, which
        # is exactly the accident that let a two-day-old deleted post keep
        # generating traffic.
        return False
    if publication.age_days > RETENTION_DAYS:
        # Past the retention edge there is nothing left to collect. Stopping is
        # correct; the absence of readings by now is the gap detector's problem,
        # not something another API call can fix.
        return False
    if publication.last_collected is None:
        return True
    hours = publication.hours_since_last(now) or 0.0
    if publication.in_daily_phase:
        return hours >= DAILY_INTERVAL_HOURS
    return hours >= TAPER_INTERVAL_DAYS * 24.0


def _observations(payload: Any) -> tuple[dict[str, float], list[str]]:
    """
    The numeric fields of an analytics payload, VERBATIM (D-44).

    Returns `(numeric, skipped)`. Nothing is renamed, nothing is rounded,
    nothing is unit-converted -- `metric_name` gets the provider's own spelling
    with a platform prefix bolted on the front, and `value` gets the number
    exactly as it arrived.

    Non-numeric fields (`lastUpdated`, `postId`, and the fake's PLACEHOLDER
    stand-ins) are NOT coerced. A provider that starts returning numbers as
    strings would be silently dropped by that rule, so the skipped names are
    returned and logged rather than discarded -- an absence that shows up in the
    event log is one somebody can notice.

    The `{"data": {...}}` envelope is `[ASSUMED]` (02-RESEARCH Open Question 7:
    no live Zernio response has been observed). Both shapes are accepted, so a
    flat body loses nothing if the assumption is wrong.
    """
    body = payload
    if isinstance(body, dict) and isinstance(body.get("data"), dict):
        body = body["data"]
    if not isinstance(body, dict):
        return {}, []

    numeric: dict[str, float] = {}
    skipped: list[str] = []
    for name, value in body.items():
        if name.startswith("_"):
            # `_shape`/`_raw` are this repo's own markers, not provider fields.
            continue
        # `bool` is an `int` subclass in Python, and a flag stored as 1.0 in a
        # numeric time series is a category masquerading as a measurement.
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            skipped.append(name)
            continue
        numeric[name] = float(value)
    return numeric, sorted(skipped)


def _rate_limit_exhausted(result: AnalyticsResult) -> bool:
    """
    D-45: stop BEFORE the 429, not after it.

    `remaining is None` means the header was absent -- not observed, never zero.
    Treating an absent header as exhaustion would stop the cycle on every
    provider that does not send one.
    """
    remaining = getattr(result.rate_limit, "remaining", None)
    return remaining is not None and remaining <= RATE_LIMIT_RESERVE


def withdraw_publication(
    conn: psycopg.Connection,
    publication_id: int,
    *,
    reason: str = "operator confirmed the post was deleted from the platform",
) -> str:
    """
    Stop all metrics activity for a publication the OPERATOR deleted.

    The one thing the collector cannot derive from the wire (a deleted post
    answers 202 "still syncing", identical to a live one), set by the human who
    knows the post is gone. Writes `metrics_state = 'withdrawn'` (migration 030),
    which is in `COLLECTION_ENDING_STATES`, so `_is_due` stops the retry cadence
    AND `check_metric_gaps` stops re-deriving a finding -- no more nightly pages,
    and no more fetches spent on an object that no longer exists.

    Does NOT touch `publications.status`: the post WAS published (REQ-001's
    idempotency vocabulary is not something a metrics decision may edit); it is
    the METRICS lifecycle that ends here, not the publication record. Reversible
    by an operator UPDATE setting `metrics_state = NULL` (migration 030's header
    quotes it) if the post was reposted as the same object or the call was wrong.

    Returns a one-line human summary. Raises `ValueError` if the id is unknown.
    """
    row = conn.execute(
        "SELECT status, metrics_state, platform_post_id FROM publications "
        "WHERE id = %s",
        (publication_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"no publication with id {publication_id}")
    status, existing_state, post_id = row

    conn.execute(
        "UPDATE publications SET metrics_state = %s, metrics_state_reason = %s, "
        "metrics_state_at = now() WHERE id = %s",
        (METRICS_STATE_WITHDRAWN, reason, publication_id),
    )
    log_event(
        conn,
        "metrics.withdrawn",
        publication_id=publication_id,
        platform_post_id=post_id,
        previous_metrics_state=existing_state,
        reason=reason,
    )
    return (
        f"publication {publication_id} (post {post_id!r}) withdrawn: metrics "
        f"collection and alerts stopped. Was {existing_state or 'actively polled'}."
    )


def _stop_collecting(
    conn: psycopg.Connection,
    publication: LivePublication,
    exc: PostUnreadable,
    moment: dt.datetime,
) -> Finding:
    """
    End this publication's retry cadence, record why, and return ONE finding.

    Called only from the `PostUnreadable` handler -- that is, only when Zernio's
    own application layer answered 404 for this specific `postId`. Not for a
    transient failure, not for a 424, not for a 404 whose body was not JSON;
    `connectors/zernio_client.py::_raise_for_404` refuses to classify that last
    one precisely so it keeps being retried.

    What is written, and what is deliberately NOT
    ---------------------------------------------
    `metrics_state = 'unreadable'`, the reason, and the moment. NOT
    `publications.status`, which stays 'published' forever: the post WAS
    published, and REQ-001's idempotency vocabulary is not something a metrics
    read may edit. Nothing here can create a path that writes a post.

    Why the finding is built here rather than derived later
    -------------------------------------------------------
    Because "page once" has to be structural. The transition happens exactly
    once -- after it, `_is_due` is False and this publication is never called
    about again -- so a finding raised AT the transition is raised once. The
    same finding derived from the resulting STATE would be re-derived on every
    cycle and re-paged whenever the hour-long cooldown lapsed, which is the
    daily-page half of the defect being fixed.

    It uses `metrics.terminal_loss`, the kind D-43 already defines for a loss
    that is permanent or decision-relevant, rather than a new kind. The
    difference is in `detail['reason']`. A parallel kind would need its own
    tier, its own suppression key and its own place in the operator's head, and
    the tiering D-43 chose is by RECOVERABILITY -- which is the same answer for
    both: not recoverable by another call.
    """
    reason = (
        f"Zernio answered 404 for post {publication.platform_post_id!r} on "
        f"{publication.platform}. CAUSE UNVERIFIED: the post may have been "
        f"deleted from the account, platform_post_id may be wrong, or the "
        f"provider may have faulted. Zernio's response to a read for a deleted "
        f"post has never been observed, so this is not a claim that the post "
        f"is gone. Collection stopped pending a human decision. "
        f"[{type(exc).__name__}] {str(exc)[:200]}"
    )
    conn.execute(
        "UPDATE publications SET metrics_state = %s, metrics_state_reason = %s, "
        "metrics_state_at = %s WHERE id = %s",
        (METRICS_STATE_UNREADABLE, reason, moment, publication.publication_id),
    )
    log_event(
        conn,
        "metrics.collection_stopped",
        publication_id=publication.publication_id,
        platform=publication.platform,
        platform_post_id=publication.platform_post_id,
        metrics_state=METRICS_STATE_UNREADABLE,
        readings=publication.readings,
        age_days=round(publication.age_days, 2),
        reason=reason,
    )
    return Finding(
        kind="metrics.terminal_loss",
        subject=str(publication.publication_id),
        title=(
            f"Publication {publication.publication_id} is unreadable on "
            f"{publication.platform}; collection stopped"
        ),
        body=(
            f"Publication {publication.publication_id} ({publication.platform}, "
            f"post {publication.platform_post_id}) is {publication.age_days:.1f} "
            f"days old with {publication.readings} reading(s), and Zernio "
            f"answers 404 for it.\n\n"
            f"THE CAUSE IS UNVERIFIED. A deleted post, a wrong "
            f"platform_post_id and a provider-side fault are indistinguishable "
            f"in this response -- Zernio's answer for a deleted post has never "
            f"been observed. Retrying cannot tell them apart; you can.\n\n"
            f"Automatic collection has STOPPED for this publication so it does "
            f"not page again. It was previously retried daily and then weekly "
            f"to the {RETENTION_DAYS}-day retention edge, paging on the way.\n\n"
            f"If the post is really gone, nothing further is needed -- "
            f"publications.status stays 'published' and the reason is on the "
            f"row. If it is still live, resume collection with:\n"
            f"    UPDATE publications SET metrics_state = NULL, "
            f"metrics_state_reason = NULL, metrics_state_at = NULL "
            f"WHERE id = {publication.publication_id};\n\n"
            f"Instagram drops Insights after {RETENTION_DAYS} days [V], so a "
            f"post that IS live loses its history if this sits."
        ),
        detail={
            "publication_id": publication.publication_id,
            "platform": publication.platform,
            "platform_post_id": publication.platform_post_id,
            "age_days": round(publication.age_days, 2),
            "readings": publication.readings,
            "reason": "post_unreadable",
            "cause": "UNVERIFIED",
            "metrics_state": METRICS_STATE_UNREADABLE,
        },
    )


def _stall_pending(
    conn: psycopg.Connection, publication: LivePublication, moment: dt.datetime
) -> Finding:
    """
    Record that a `pending` sync has run out of window, and return ONE finding.

    THE DEFECT THIS EXISTS TO CLOSE (live, 2026-09-01 to 2026-09-06)
    ----------------------------------------------------------------
    The 2026-09-06 pass fixed a 404 path that is real and was not what was
    happening. Production answers HTTP 202 "accepted, still syncing" for the two
    posts the operator published on 2026-08-31 and then deleted, and it has
    answered 202 every day since -- so `PostUnreadable` never fires, the pending
    branch below writes `metrics.pending` and moves on, `_is_due` stays True
    forever, and `check_metric_gaps` re-derives this from the row's STATE every
    single cycle:

        {"kind": "metrics.terminal_loss",
         "detail": {"age_days": 5.49, "platform": "instagram", "readings": 0,
                    "publication_id": 2, "maturation_days": 3}, "subject": "2"}

    One page a day, forever, about a decision nothing could ever settle.
    NOTHING BOUNDED HOW LONG `pending` MAY PERSIST.

    WHAT THRESHOLD THIS USES, AND WHY IT IS NOT A NEW NUMBER
    ---------------------------------------------------------
    `readings == 0 and age_days >= maturation_days`. That is not invented here.
    It is the EXACT condition `check_metric_gaps` has been raising
    `metrics.terminal_loss` on since this module was written, and D-43 defines
    it: REQ-004 scores a post once its window closes, a post with zero rows at
    window close can never be scored, and the per-day series inside the window
    is not retrievable afterwards. The loss is already permanent at that instant.

    All that changes is WHERE the condition is evaluated. It used to be a STATE
    re-derived every cycle by the detector; it is now a TRANSITION, recorded on
    the row, that happens exactly once -- matching `_stop_collecting`, and
    matching the module docstring's own rule that "page once" must be structural
    rather than time-based.

    WHAT THIS DELIBERATELY DOES NOT DO
    -----------------------------------
    It does not stop polling. `METRICS_STATE_SYNC_STALLED` is absent from
    `COLLECTION_ENDING_STATES`, so `_is_due` is unaffected and the D-42 cadence
    runs on to `RETENTION_DAYS` exactly as before.

    That is the whole reason no bound had to be invented -- no multiple of
    `maturation_days`, no flat day count, no null invariant key standing in for
    a number nobody has. The bound that WOULD have needed evidence is "how long
    may a legitimate sync take before we stop asking", and nobody has measured
    it: 202 carries no SLA in Zernio's docs and the only 202 duration this
    project has observed is the failing one. By leaving polling alone, the
    "too tight" error direction -- abandoning a slow sync and losing readings
    REQ-016 makes unrecoverable -- does not exist in this design. A premature
    mark costs one page, and `_clear_sync_stalled` undoes it the moment a row
    lands.

    It also does not touch `publications.status`, which stays 'published'
    forever (REQ-001, migration 012's own reasoning). And it does not claim the
    post is deleted: the two live rows ARE deleted posts that Zernio reports as
    syncing, which shows a 202 cannot establish a post is alive -- not that it
    can establish one is dead. WINDOWS #34 stays open.
    """
    reason = (
        f"Zernio has answered HTTP 202 'still syncing' for post "
        f"{publication.platform_post_id!r} on {publication.platform} while "
        f"producing ZERO readings, and the post is now {publication.age_days:.1f} "
        f"days old -- past its {publication.maturation_days}-day maturation "
        f"window (REQ-004). CAUSE UNVERIFIED: the provider may be genuinely slow, "
        f"the sync may have faulted, or the post may no longer exist. Zernio "
        f"answers 202 for posts the operator has deleted (observed 2026-09-01 to "
        f"2026-09-06), so a 202 does not establish that a post is alive -- and it "
        f"does not establish that one is gone either. Collection CONTINUES on the "
        f"unchanged D-42 cadence; only the repeated alert stops. This state "
        f"clears itself if a reading ever lands."
    )
    conn.execute(
        "UPDATE publications SET metrics_state = %s, metrics_state_reason = %s, "
        "metrics_state_at = %s WHERE id = %s",
        (METRICS_STATE_SYNC_STALLED, reason, moment, publication.publication_id),
    )
    log_event(
        conn,
        "metrics.sync_stalled",
        publication_id=publication.publication_id,
        platform=publication.platform,
        platform_post_id=publication.platform_post_id,
        metrics_state=METRICS_STATE_SYNC_STALLED,
        readings=publication.readings,
        age_days=round(publication.age_days, 2),
        maturation_days=publication.maturation_days,
        reason=reason,
    )
    return Finding(
        kind="metrics.terminal_loss",
        subject=str(publication.publication_id),
        title=(
            f"Publication {publication.publication_id} matured with no metrics; "
            f"{publication.platform} sync has stalled"
        ),
        body=(
            f"Publication {publication.publication_id} ({publication.platform}, "
            f"post {publication.platform_post_id}) is {publication.age_days:.1f} "
            f"days old -- past its {publication.maturation_days}-day maturation "
            f"window -- and metrics_timeseries holds ZERO rows for it. Zernio has "
            f"answered HTTP 202 'accepted, still syncing' on every attempt.\n\n"
            f"REQ-004 scores a post once its window closes and there is nothing "
            f"to score. The in-window daily series is already permanently lost; "
            f"it cannot be backfilled by anyone.\n\n"
            f"THE CAUSE IS UNVERIFIED. A genuinely slow provider, a faulted sync "
            f"and a post that no longer exists all answer 202. This project has "
            f"WATCHED Zernio answer 202 for posts that were deleted (2026-09-01 "
            f"to 2026-09-06), so the answer proves nothing in either direction.\n\n"
            f"COLLECTION HAS NOT STOPPED. Unlike a per-post 404, this publication "
            f"is still asked on the D-42 cadence all the way to the "
            f"{RETENTION_DAYS}-day retention edge, because nobody has measured "
            f"how long a legitimate Zernio sync can take. If a reading ever "
            f"lands, this state clears itself and normal gap detection resumes -- "
            f"you will not need to do anything.\n\n"
            f"WHAT STOPS is the daily alert. You are being told once. Before this "
            f"fix the same finding was re-derived from the row every cycle and "
            f"re-paged whenever the {COOLDOWN_MINUTES}-minute cooldown lapsed.\n\n"
            f"If you want to be told again, re-arm it with:\n"
            f"    UPDATE publications SET metrics_state = NULL, "
            f"metrics_state_reason = NULL, metrics_state_at = NULL "
            f"WHERE id = {publication.publication_id};\n"
            f"That is not a repair -- collection never stopped. The repair, if "
            f"the post is really live, is on the provider's side.\n\n"
            f"Instagram drops Insights after {RETENTION_DAYS} days [V], so if the "
            f"sync is going to recover it has until then."
        ),
        detail={
            "publication_id": publication.publication_id,
            "platform": publication.platform,
            "platform_post_id": publication.platform_post_id,
            "age_days": round(publication.age_days, 2),
            "maturation_days": publication.maturation_days,
            "readings": publication.readings,
            "reason": "sync_stalled",
            "cause": "UNVERIFIED",
            "metrics_state": METRICS_STATE_SYNC_STALLED,
            "collection_continues": True,
        },
    )


def _clear_sync_stalled(
    conn: psycopg.Connection, publication: LivePublication, rows_written: int
) -> None:
    """
    A reading landed on a stalled publication. Remove the state; say so.

    NOT optional bookkeeping -- it is what makes the mark safe to apply at the
    already-decided maturation threshold. `terminal_reported` makes the gap
    detector skip any publication carrying a `metrics_state`, so a stalled row
    that recovered and kept the state would be invisible to gap detection for
    the rest of its 90 days. The state's premise is literally "zero readings";
    one row falsifies it, and a state that outlived its own premise would be
    exactly the silent-suppression failure D-43/CR-01 exists to prevent.

    Only `sync_stalled` is cleared. `unreadable` cannot reach here: it stops
    polling, so it can never produce a reading, and clearing it is a human
    decision the page spells out.
    """
    if publication.metrics_state != METRICS_STATE_SYNC_STALLED:
        return
    conn.execute(
        "UPDATE publications SET metrics_state = NULL, metrics_state_reason = "
        "NULL, metrics_state_at = NULL WHERE id = %s",
        (publication.publication_id,),
    )
    log_event(
        conn,
        "metrics.sync_recovered",
        publication_id=publication.publication_id,
        platform=publication.platform,
        platform_post_id=publication.platform_post_id,
        rows_written=rows_written,
        age_days=round(publication.age_days, 2),
    )


def _mark_unconfigured(
    conn: psycopg.Connection,
    publication: LivePublication,
    exc: Exception,
    moment: dt.datetime,
) -> Finding:
    """
    Record that OUR configuration cannot read this publication's account, once.

    THE DEFECT THIS CLOSES is the one this module's own catch-all comment
    mapped and deferred ("RECORDED, NOT FIXED -- the same terminal-vs-transient
    collapse a fourth time"): `MetricsAccountNotConfigured` and
    `ZernioNotConfigured` landed in the generic `metrics.fetch_failed` bucket
    with no `metrics_state` transition, so `terminal_reported` stayed false and
    `check_metric_gaps` re-derived `metrics.terminal_loss` from the row EVERY
    cycle -- one page a day per publication, for up to RETENTION_DAYS +
    TERMINAL_REPORT_DAYS (~94 days), all from one unset `credential_ref`.

    Built on `_stop_collecting`'s pattern, as that comment prescribed, with the
    two differences the semantics force:

      * POLLING CONTINUES. `METRICS_STATE_UNCONFIGURED` is absent from
        `COLLECTION_ENDING_STATES` -- the post is alive, the fix is one
        operator UPDATE, and the next cycle after the fix is what clears the
        state (`_clear_unconfigured`). `sync_stalled`'s self-clearing
        contract, one seam over.
      * The finding's SUBJECT is the CHANNEL, not the publication. The broken
        thing is the channel's account configuration; twenty publications on
        one unconfigured channel are one fact, and the `kind:subject` cooldown
        plus the caller's per-channel dedupe make them one page. (The 404 path
        is correctly per-publication -- each 404 is a fact about one post.)

    The transition is guarded by the caller on `metrics_state is None`, so a
    publication is marked once and, because the state survives on the row, the
    gap detector skips it from the first report onward.
    """
    reason = (
        f"metrics for post {publication.platform_post_id!r} on "
        f"{publication.platform} cannot be collected because THIS SYSTEM's "
        f"configuration cannot reach the account: [{type(exc).__name__}] "
        f"{str(exc)[:300]}. The post itself is fine and was never asked "
        f"about. Collection CONTINUES on the unchanged D-42 cadence and this "
        f"state clears itself on the first fetch that gets through; the "
        f"repair is on our side, e.g.:  UPDATE accounts SET credential_ref = "
        f"'<zernio accountId>' WHERE channel_id = {publication.channel_id};"
    )
    conn.execute(
        "UPDATE publications SET metrics_state = %s, metrics_state_reason = %s, "
        "metrics_state_at = %s WHERE id = %s",
        (METRICS_STATE_UNCONFIGURED, reason, moment, publication.publication_id),
    )
    log_event(
        conn,
        "metrics.unconfigured",
        publication_id=publication.publication_id,
        channel_id=publication.channel_id,
        platform=publication.platform,
        platform_post_id=publication.platform_post_id,
        metrics_state=METRICS_STATE_UNCONFIGURED,
        readings=publication.readings,
        age_days=round(publication.age_days, 2),
        reason=reason,
    )
    return Finding(
        kind="metrics.unconfigured",
        subject=str(publication.channel_id),
        title=(
            f"Channel {publication.channel_id} ({publication.platform}) has no "
            f"working metrics configuration; its posts cannot be measured"
        ),
        body=(
            f"Collecting metrics for publication "
            f"{publication.publication_id} on channel "
            f"{publication.channel_id} ({publication.platform}) failed before "
            f"the provider was even reached:\n"
            f"    [{type(exc).__name__}] {str(exc)[:300]}\n\n"
            f"This is a configuration fact about THIS SYSTEM, not about the "
            f"post -- the post is presumed alive and every post on this "
            f"channel is equally unreadable until the configuration is "
            f"fixed.\n\n"
            f"COLLECTION HAS NOT STOPPED. The cadence is unchanged, and the "
            f"moment a fetch gets through this state clears itself -- fixing "
            f"the configuration is the whole repair. Typically:\n"
            f"    UPDATE accounts SET credential_ref = '<zernio accountId>' "
            f"WHERE channel_id = {publication.channel_id};\n\n"
            f"WHAT STOPS is the daily alert: you are being told once, at this "
            f"transition, instead of once per cycle per post as a "
            f"terminal-loss page naming the consequence.\n\n"
            f"Instagram drops Insights after {RETENTION_DAYS} days [V], so "
            f"readings not taken while this sits are permanently lost "
            f"(REQ-016) -- the clock is real even though the post is fine."
        ),
        detail={
            "publication_id": publication.publication_id,
            "channel_id": publication.channel_id,
            "platform": publication.platform,
            "platform_post_id": publication.platform_post_id,
            "age_days": round(publication.age_days, 2),
            "readings": publication.readings,
            "reason": "unconfigured",
            "error": f"{type(exc).__name__}: {str(exc)[:300]}",
            "metrics_state": METRICS_STATE_UNCONFIGURED,
            "collection_continues": True,
        },
    )


def _clear_unconfigured(
    conn: psycopg.Connection, publication: LivePublication
) -> None:
    """
    A fetch got through for an `unconfigured` publication. Remove the state.

    `_clear_sync_stalled`'s contract, one state over, and load-bearing for the
    same reason: `terminal_reported` makes the gap detector skip any
    publication carrying a `metrics_state`, so a repaired configuration that
    kept the state would leave the row invisible to gap detection for the rest
    of its 90 days. The state's premise is "our configuration cannot reach the
    account"; one answered call -- ANY answered call, a 202 included --
    falsifies it.

    Only `unconfigured` is cleared here. `sync_stalled` has its own clearer
    with a stricter premise (rows actually written), and `unreadable` cannot
    reach a fetch at all.
    """
    if publication.metrics_state != METRICS_STATE_UNCONFIGURED:
        return
    conn.execute(
        "UPDATE publications SET metrics_state = NULL, metrics_state_reason = "
        "NULL, metrics_state_at = NULL WHERE id = %s",
        (publication.publication_id,),
    )
    log_event(
        conn,
        "metrics.configuration_recovered",
        publication_id=publication.publication_id,
        channel_id=publication.channel_id,
        platform=publication.platform,
        platform_post_id=publication.platform_post_id,
        age_days=round(publication.age_days, 2),
    )


def _endpoint_gone_finding(exc: AnalyticsEndpointGone, remaining: int) -> Finding:
    """
    The SIBLING failure: the analytics PATH is dead, which is not about a post.

    `[V]` Zernio answers an unrouted request with `error: "No such API endpoint:
    <METHOD> <path>"`, observed 2026-08-31 -- which is how `ANALYTICS_PATH` was
    found wrong after being tagged `[CITED]` from a docs page of that name
    (WINDOWS #18). It has happened here once already.

    Subject is the PATH, not a publication, and that is the whole content of the
    fix. Under the old collapse this arrived as a generic `PlatformError` per
    publication, so one broken constant produced N `metrics.fetch_failed` rows a
    day and then N gap findings -- an alert whose shape said "twenty posts lost
    their metrics" when the truth was "one string is wrong". With the path as
    the subject there is one finding however many publications are waiting, the
    `kind:subject` cooldown collapses repeats, and the title names the cause.
    """
    return Finding(
        kind="metrics.terminal_loss",
        subject=ANALYTICS_PATH,
        title=f"Zernio does not route {ANALYTICS_PATH}; metrics collection is dead",
        body=(
            f"Zernio answered a metrics read on {ANALYTICS_PATH} with its "
            f"not-routed envelope [V, the shape observed 2026-08-31]:\n"
            f"    {str(exc)[:300]}\n\n"
            f"This is a fact about the TRANSPORT and says nothing about any "
            f"post. Every publication on this path gets the same answer, so the "
            f"cycle stopped rather than recording {remaining} identical "
            f"per-publication failures. {remaining} publication(s) were not "
            f"read this cycle.\n\n"
            f"This has happened before: ANALYTICS_PATH was "
            f"'/analytics/get-analytics', tagged [CITED] from a documentation "
            f"page of that name, and the live API had no such route (WINDOWS "
            f"#18). Check ANALYTICS_PATH in connectors/zernio_client.py against "
            f"zernio.com/openapi.json before assuming an outage.\n\n"
            f"Nothing is lost yet -- but Instagram drops Insights after "
            f"{RETENTION_DAYS} days [V], and every day this stays broken is a "
            f"day of readings that cannot be recovered from anyone."
        ),
        detail={
            "path": ANALYTICS_PATH,
            "reason": "analytics_endpoint_gone",
            "publications_not_read": remaining,
            "error": str(exc)[:500],
        },
    )


def collect_metrics(
    conn: psycopg.Connection,
    client_factory: ClientFactory = production_client_factory,
    now: dt.datetime | None = None,
) -> CollectionResult:
    """
    Pull analytics for every due live publication and write raw observations.

    One cycle. Never raises for a single publication's failure: one post whose
    sync failed must not stop the other twenty from being collected, or a
    per-post problem becomes a whole-warehouse gap.

    The one thing that DOES stop the cycle is a rate limit, deliberately --
    continuing past a 429 (or past an exhausted budget) trades the remaining
    posts' readings for nothing.
    """
    moment = _now(now)
    publications = _live_publications(conn, moment, RETENTION_DAYS)
    due = [p for p in publications if _is_due(p, moment)]

    clients: dict[tuple[str, str], Any] = {}
    rows: list[tuple[int, str, float, dt.datetime]] = []
    collected = pending = failed = stopped = stalled = unstalled = 0
    unconfigured = 0
    #: Channels already given their ONE `metrics.unconfigured` finding this
    #: cycle. The broken thing is the channel's account configuration, so N
    #: publications on one unconfigured channel are one fact and one page --
    #: the per-row state is still written for each, because that is what stops
    #: the gap detector per publication.
    unconfigured_channels: set[int] = set()
    findings: list[Finding] = []
    deferred = False
    retry_after: float | None = None
    skipped_fields: set[str] = set()

    aborted: str | None = None
    try:
        for publication in due:
            if not publication.platform_post_id:
                # Nothing to ask about. A published row with no platform post id is
                # a publish that half-landed; the publish path owns that, and
                # guessing an id here would attribute numbers to the wrong post.
                failed += 1
                log_event(
                    conn,
                    "metrics.fetch_failed",
                    publication_id=publication.publication_id,
                    platform=publication.platform,
                    reason="no_platform_post_id",
                )
                continue

            key = (publication.credential_ref or "", publication.platform)
            try:
                if key not in clients:
                    clients[key] = client_factory(publication)
                client = clients[key]
                # D-72: read the WORKING per-day account endpoint, keyed on the
                # publication's own publish date, instead of the per-post
                # endpoint that answers 202 forever. `platform_post_id` travels
                # for the fake's bookkeeping; the live client ignores it. Later
                # cycles re-query the same day and see its numbers grown -- the
                # maturation series the collector records.
                result = client.get_analytics_for_day(
                    publication.published_at.date(),
                    publication.platform_post_id,
                )
            except RateLimited as exc:
                # D-45. `retry_after` is honored by stopping now and letting the next
                # scheduled cycle pick the work up -- a daily cadence has a whole day
                # of slack, so sleeping inside the job would buy nothing and would
                # hold a pooled connection while doing it.
                deferred = True
                retry_after = getattr(exc, "retry_after", None)
                log_event(
                    conn,
                    "metrics.deferred",
                    publication_id=publication.publication_id,
                    platform=publication.platform,
                    reason="rate_limited",
                    retry_after=retry_after,
                    remaining=len(due) - due.index(publication),
                )
                break
            except AnalyticsEndpointGone as exc:
                # The PATH is dead, not the post. Break rather than continue,
                # for `RateLimited`'s reason inverted: a rate limit says "not
                # now", this says "not on this URL, ever" -- and every remaining
                # publication would get the identical answer. Continuing would
                # write N copies of one fact and, worse, would spell that fact
                # as N publications losing their metrics.
                #
                # Deliberately does NOT touch metrics_state. The publications are
                # fine; the constant is wrong. Marking them unreadable here would
                # need a human to clear every row after a one-line code fix, and
                # would put a transport bug on the record as N post-level ones.
                remaining_count = len(due) - due.index(publication)
                deferred = True
                findings.append(_endpoint_gone_finding(exc, remaining_count))
                log_event(
                    conn,
                    "metrics.deferred",
                    publication_id=publication.publication_id,
                    platform=publication.platform,
                    reason="analytics_endpoint_gone",
                    path=ANALYTICS_PATH,
                    remaining=remaining_count,
                    error=str(exc)[:500],
                )
                break
            except PostUnreadable as exc:
                # THE FIX. Before the client typed this, it arrived as a generic
                # PlatformError, was recorded as `metrics.fetch_failed`, and the
                # publication stayed in the retry set -- asked about daily to
                # window close and then weekly to day 90, paging on the way.
                #
                # Now collection ends here, once, with the reason on the row and
                # ONE page. The page names the ambiguity and quotes the UPDATE
                # that resumes collection, because the direction this can be
                # wrong in -- a provider blip typed as terminal -- has to be
                # recoverable by the person who was told about it.
                #
                # Before `except PlatformError` below, which it subclasses.
                stopped += 1
                findings.append(_stop_collecting(conn, publication, exc, moment))
                continue
            except (MetricsAccountNotConfigured, ZernioNotConfigured) as exc:
                # THE FIX the old catch-all's "RECORDED, NOT FIXED" comment
                # prescribed for itself ("the fix is a second state plus its
                # own finding; the pattern to copy is `_stop_collecting`").
                # These two are CONFIGURATION facts about our own side -- a
                # channel with no `credential_ref`, a store that cannot serve
                # the API key -- and before migration 026 they fell through to
                # the generic bucket below: `metrics.fetch_failed` daily, no
                # `metrics_state` transition, and so `check_metric_gaps`
                # re-deriving `metrics.terminal_loss` from the row every
                # cycle for up to ~94 days, all from one unset value.
                #
                # Now the transition is recorded ONCE (guarded on
                # `metrics_state is None`, because unlike a 404 this does not
                # stop polling and this branch is reached again tomorrow), the
                # gap detector skips the row from the first report onward, and
                # the state clears itself on the first fetch that gets
                # through. Still `failed` as well: the reading was not taken,
                # and the cycle summary must not undercount that.
                failed += 1
                log_event(
                    conn,
                    "metrics.fetch_failed",
                    publication_id=publication.publication_id,
                    platform=publication.platform,
                    reason=type(exc).__name__,
                    error=str(exc)[:500],
                )
                if publication.metrics_state is None:
                    unconfigured += 1
                    finding = _mark_unconfigured(conn, publication, exc, moment)
                    # ONE finding per CHANNEL per cycle: the broken thing is
                    # the channel's account, and twenty posts on it are one
                    # fact. Every row still gets its state above this dedupe.
                    if publication.channel_id not in unconfigured_channels:
                        unconfigured_channels.add(publication.channel_id)
                        findings.append(finding)
                continue
            except (PlatformError, ValueError) as exc:
                # 424 "all platforms failed" lands here, as does an unknown
                # platform. Recorded per publication and the cycle continues:
                # the provider having a minute is tomorrow's retry, not a
                # state transition.
                failed += 1
                log_event(
                    conn,
                    "metrics.fetch_failed",
                    publication_id=publication.publication_id,
                    platform=publication.platform,
                    reason=type(exc).__name__,
                    error=str(exc)[:500],
                )
                continue

            # ANY answered call -- a 202 included -- falsifies `unconfigured`'s
            # premise ("our configuration cannot reach the account"), so the
            # state clears here, before the pending/numeric split.
            _clear_unconfigured(conn, publication)

            if result.pending:
                # HTTP 202: accepted, still syncing `[CITED]`. The numbers are
                # not ready -- tomorrow's run may get them. Writing zeros here
                # would be inventing observations, and treating it as a failure
                # would make D-43 page about a reading that was merely early.
                #
                # This branch used to say "the post exists and the numbers are
                # not ready", and believe it indefinitely. It does not establish
                # that the post exists: production answered 202 for two deleted
                # posts every day from 2026-09-01 to 2026-09-06 and is still
                # answering it.
                pending += 1
                log_event(
                    conn,
                    "metrics.pending",
                    publication_id=publication.publication_id,
                    platform=publication.platform,
                )
                if (
                    publication.metrics_state is None
                    and publication.readings == 0
                    and publication.age_days >= publication.maturation_days
                ):
                    # THE FIX. Nothing bounded how long `pending` could persist,
                    # so a publication that will never produce a reading sat
                    # here forever while `check_metric_gaps` re-derived
                    # `metrics.terminal_loss` from its row every cycle and
                    # re-paged whenever the hour cooldown lapsed.
                    #
                    # The threshold is D-43's own, unchanged: zero readings at
                    # maturation close is already terminal, because REQ-004 can
                    # never score it and the in-window series is not
                    # backfillable. What is new is that crossing it is a
                    # TRANSITION recorded on the row -- so the page happens
                    # exactly once -- rather than a state re-derived daily.
                    #
                    # Guarded on `metrics_state is None` because unlike
                    # `PostUnreadable` this does NOT stop polling, so this branch
                    # is reached again tomorrow and must not re-fire.
                    stalled += 1
                    findings.append(_stall_pending(conn, publication, moment))
                if _rate_limit_exhausted(result):
                    deferred = True
                    log_event(
                        conn,
                        "metrics.deferred",
                        publication_id=publication.publication_id,
                        platform=publication.platform,
                        reason="rate_limit_remaining_exhausted",
                        remaining_budget=result.rate_limit.remaining,
                    )
                    break
                continue

            numeric, skipped = _observations(result.payload)
            skipped_fields.update(skipped)
            if numeric and publication.metrics_state == METRICS_STATE_SYNC_STALLED:
                # The stalled sync delivered. The state said "zero readings";
                # these rows falsify it, so it removes itself and the gap
                # detector starts watching this publication again. Conditioned
                # on `numeric` rather than on "did not raise": a 200 whose every
                # field was non-numeric writes no rows, which leaves the premise
                # standing.
                unstalled += 1
                _clear_sync_stalled(conn, publication, len(numeric))
            for field, value in numeric.items():
                # D-44: platform prefix + the provider's own field name, verbatim.
                # NOT `zernio.*` -- the bridge is the transport, not the source, and
                # a direct-adapter swap later must not orphan the history.
                rows.append(
                    (publication.publication_id, f"{publication.platform}.{field}",
                     value, moment)
                )
            collected += 1

            if _rate_limit_exhausted(result):
                deferred = True
                log_event(
                    conn,
                    "metrics.deferred",
                    publication_id=publication.publication_id,
                    platform=publication.platform,
                    reason="rate_limit_remaining_exhausted",
                    remaining_budget=result.rate_limit.remaining,
                )
                break

    except Exception as exc:  # noqa: BLE001 -- re-raised immediately below
        # WR-02. Widening one `except` clause answers the exception we know
        # about; this answers the next one. Whatever escapes, the readings
        # already fetched are written and the cycle says what happened.
        aborted = type(exc).__name__
        raise
    finally:
        if rows:
            # One round trip for the whole cycle.
            conn.cursor().executemany(
                "INSERT INTO metrics_timeseries "
                "(publication_id, metric_name, value, collected_at) "
                "VALUES (%s, %s, %s, %s)",
                rows,
            )

        # Bookkeeping. The gap detector must never read this -- see the module
        # docstring and `check_metric_gaps`. `aborted` exists so that a cycle
        # that died partway is not recorded as a clean one; silence here would
        # make "did not run" and "ran and lost everything" the same event.
        log_event(
            conn,
            "metrics.collected",
            considered=len(publications),
            due=len(due),
            collected=collected,
            rows_written=len(rows),
            pending=pending,
            failed=failed,
            stopped=stopped,
            stalled=stalled,
            unstalled=unstalled,
            unconfigured=unconfigured,
            deferred=deferred,
            skipped_non_numeric=sorted(skipped_fields),
            aborted=aborted,
        )

    return CollectionResult(
        considered=len(publications),
        collected=collected,
        rows_written=len(rows),
        pending=pending,
        failed=failed,
        deferred=deferred,
        retry_after=retry_after,
        stopped=stopped,
        stalled=stalled,
        unstalled=unstalled,
        unconfigured=unconfigured,
        findings=tuple(findings),
    )


# ---------------------------------------------------------------------------
# Gap detection (D-43, CR-01)
# ---------------------------------------------------------------------------


def check_metric_gaps(
    conn: psycopg.Connection, now: dt.datetime | None = None
) -> list[Finding]:
    """
    Did rows APPEAR? -- never "did the collector run?" (CR-01).

    Reuses `ops.health.Finding` so a metrics finding and a health finding are
    the same object with the same `kind:subject` suppression key, and one paging
    discipline covers both.

    This function reads `publications`, `channels` and `metrics_timeseries`. It
    reads no events, no job history and no in-process state. That is not an
    oversight to be tidied up later -- it is the whole mechanism. A detector that
    consulted `metrics.collected` would report a healthy cycle for the exact
    failure it exists to catch: a collector that ran, wrote nothing, and said so.
    """
    moment = _now(now)
    publications = _live_publications(
        conn, moment, RETENTION_DAYS + TERMINAL_REPORT_DAYS
    )
    findings: list[Finding] = []

    for pub in publications:
        if pub.terminal_reported:
            # `collect_metrics` already raised this publication's ONE finding,
            # at the transition that wrote `metrics_state`. Re-deriving a
            # finding from the resulting state would re-page it whenever the
            # hour-long cooldown lapsed -- daily, for the rest of the 90-day
            # window, about a decision already taken and already recorded. That
            # is the alert-fatigue failure D-43 tiers to avoid, arriving through
            # the back door of an unresolvable finding, and it is the same
            # reasoning TERMINAL_REPORT_DAYS is built on: what expires is the
            # paging, not the record.
            #
            # `terminal_reported`, NOT `collection_stopped`. The two came apart
            # in migration 013 and the difference is the point: `sync_stalled`
            # publications are still being POLLED (nobody has measured how long
            # a legitimate 202 can last), so `_is_due` still returns True for
            # them -- but the operator has been told, once, and must not be told
            # again. Using `collection_stopped` here would restore the daily
            # page this fix removes.
            #
            # This is NOT a way to silence a gap. Both states are written only
            # at a typed provider answer -- a 404 for one postId, or a 202 that
            # outlived the maturation window with zero rows -- the reason is on
            # the row in words including UNVERIFIED, the transition event is
            # permanent, and `sync_stalled` CLEARS ITSELF the moment a reading
            # lands, which puts this detector straight back on the publication.
            #
            # Read from `publications`, never from `events`: CR-01 makes "the
            # detector consults no bookkeeping of its own" structural, and that
            # is exactly why migration 012 put the state on the row.
            continue

        window = pub.maturation_days
        hours = pub.hours_since_last(moment)
        allowance = pub.expected_interval_hours + OVERDUE_GRACE_HOURS

        if pub.readings == 0:
            # Nothing has ever been written for this publication. Not yet a
            # problem if it was published minutes ago -- the first reading is
            # not late until a cadence interval has passed.
            age_hours = pub.age_days * 24.0
            if age_hours < allowance:
                continue
        elif hours is not None and hours <= allowance:
            # Rows through today (or through this week, in the taper phase).
            # Unflagged -- this is the adjacency boundary the tests pin.
            continue

        # --- alert tier: the loss is permanent or about to be ---------------
        if pub.readings == 0 and pub.age_days >= window:
            findings.append(
                Finding(
                    kind="metrics.terminal_loss",
                    subject=str(pub.publication_id),
                    title=(
                        f"Publication {pub.publication_id} matured with no "
                        f"metrics at all"
                    ),
                    body=(
                        f"Publication {pub.publication_id} ({pub.platform}, "
                        f"post {pub.platform_post_id}) is {pub.age_days:.1f} days "
                        f"old -- past its {window}-day maturation window -- and "
                        f"metrics_timeseries holds ZERO rows for it. REQ-004 "
                        f"scores a post once its window closes, and there is "
                        f"nothing to score. Instagram drops Insights after "
                        f"{RETENTION_DAYS} days [V], so whatever is still "
                        f"retrievable will not be for long."
                    ),
                    detail={
                        "publication_id": pub.publication_id,
                        "platform": pub.platform,
                        "age_days": round(pub.age_days, 2),
                        "maturation_days": window,
                        "readings": 0,
                    },
                )
            )
            continue

        if pub.age_days >= RETENTION_EDGE_DAYS:
            findings.append(
                Finding(
                    kind="metrics.terminal_loss",
                    subject=str(pub.publication_id),
                    title=(
                        f"Publication {pub.publication_id} is at the retention "
                        f"edge with holes"
                    ),
                    body=(
                        f"Publication {pub.publication_id} ({pub.platform}) is "
                        f"{pub.age_days:.1f} days old and its last reading was "
                        f"{_hours_phrase(hours)}. Instagram retains Insights for "
                        f"{RETENTION_DAYS} days [V]; past that the missing "
                        f"readings cannot be recovered from anyone. This is the "
                        f"last window in which a backfill is still possible."
                    ),
                    detail={
                        "publication_id": pub.publication_id,
                        "platform": pub.platform,
                        "age_days": round(pub.age_days, 2),
                        "readings": pub.readings,
                        "hours_since_last": (
                            None if hours is None else round(hours, 2)
                        ),
                    },
                )
            )
            continue

        # --- warning tier: still backfillable ------------------------------
        findings.append(
            Finding(
                kind="metrics.gap",
                subject=str(pub.publication_id),
                title=f"Publication {pub.publication_id} missed a metrics reading",
                body=(
                    f"Publication {pub.publication_id} ({pub.platform}) is on a "
                    f"{int(pub.expected_interval_hours)}-hour cadence and its "
                    f"last reading was {_hours_phrase(hours)}. The platform "
                    f"still holds the number -- the next cycle recovers it. "
                    f"Logged rather than escalated because the loss is not yet "
                    f"permanent (D-43)."
                ),
                detail={
                    "publication_id": pub.publication_id,
                    "platform": pub.platform,
                    "age_days": round(pub.age_days, 2),
                    "readings": pub.readings,
                    "expected_interval_hours": pub.expected_interval_hours,
                    "hours_since_last": None if hours is None else round(hours, 2),
                },
            )
        )

    return findings


def _hours_phrase(hours: float | None) -> str:
    if hours is None:
        return "never taken"
    if hours < 48:
        return f"{hours:.1f} hours ago"
    return f"{hours / 24:.1f} days ago"


# ---------------------------------------------------------------------------
# Follower counts (channel grain, migration 025)
# ---------------------------------------------------------------------------
#
# WHY THIS LIVES IN THE COLLECTOR: a follower count is a metric observation,
# and this module is where metric observations are taken and where their
# absence is reasoned about. It does NOT go into `metrics_timeseries` -- that
# table is publication-grained by schema (`publication_id BIGINT NOT NULL`),
# and a follower count is a fact about a CHANNEL; migration 025's
# `follower_counts` is the channel-grained sibling.
#
# AUTOMATED 2026-10-30. The TODO that stood here said the bridge had no
# account/profile read. It has one: `GET /v1/accounts` carries `followersCount`
# and `followersLastUpdated` per connected account when the analytics add-on is
# active `[VERIFIED live 2026-10-30]` (34,845 on Gin Rummy Super's Facebook Page,
# refreshed daily by Zernio). `collect_follower_counts` reads it once per
# collector cycle and writes `source='bridge'` rows, at most one per channel
# per `FOLLOWER_REFRESH`. The manual CLI below stays for corrections.

#: `follower_counts.source` vocabulary (migration 025). Two values, closed by
#: CHECK.
FOLLOWER_SOURCE_MANUAL = "manual"
FOLLOWER_SOURCE_BRIDGE = "bridge"


def record_follower_count(
    conn: psycopg.Connection,
    channel_id: int,
    count: int,
    *,
    source: str = FOLLOWER_SOURCE_MANUAL,
    now: dt.datetime | None = None,
) -> int:
    """
    Record one follower-count observation for a channel. Returns the row id.

    APPEND-ONLY: a count is an observation at a moment, so a correction is a
    new row and the latest row per channel is the current belief. This is the
    manual entry path (the operator reading the number off the profile page);
    it exists because "grow followers" is a stated goal of this system that
    previously had NO sensor anywhere -- `learning/scoring.py`'s REQ-020
    section records the absence, and `retier_channel`, which REQ-020's
    re-tiering depends on, had no production caller that could supply its
    `follower_count` argument. This table is where that caller's number can
    now come from. Wiring an automatic re-tier off it is deliberately NOT done
    here: tier boundaries are a governance value (`account_tier_boundaries`,
    null on disk) and the re-tier stays an explicit act.

        .venv\\Scripts\\python.exe -m metrics.collector --record-followers <channel_id> <count>

    The count is validated as a non-negative int BEFORE any SQL, and the
    channel must exist -- a count filed against a channel nobody registered
    would read as measured forever, `UnregisteredAgentRole`'s argument one
    table over.
    """
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError(
            f"count={count!r} is not a non-negative integer; that is not a "
            f"follower count."
        )
    if source not in (FOLLOWER_SOURCE_MANUAL, FOLLOWER_SOURCE_BRIDGE):
        raise ValueError(
            f"source={source!r} is outside the closed vocabulary "
            f"('{FOLLOWER_SOURCE_MANUAL}', '{FOLLOWER_SOURCE_BRIDGE}') that "
            f"migration 025's CHECK enforces."
        )
    exists = conn.execute(
        "SELECT 1 FROM channels WHERE id = %s", (channel_id,)
    ).fetchone()
    if exists is None:
        raise LookupError(f"no channels row with id {channel_id}")
    moment = _now(now)
    row = conn.execute(
        "INSERT INTO follower_counts (channel_id, count, collected_at, source) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (channel_id, count, moment, source),
    ).fetchone()
    log_event(
        conn,
        "metrics.follower_count_recorded",
        channel_id=channel_id,
        count=count,
        source=source,
    )
    return int(row[0])


# ---------------------------------------------------------------------------
# Paging, with the health job's cooldown
# ---------------------------------------------------------------------------


def _suppressed_keys(conn: psycopg.Connection) -> set[str]:
    """
    Keys paged inside the cooldown window.

    This is the ONLY place in this module that reads `events`, and it decides
    whether to SHOUT -- never whether a finding exists. `check_metric_gaps` has
    already returned by the time this runs, so no event can suppress a finding
    into non-existence. Keeping the two apart is what makes CR-01 structural
    rather than a rule someone has to remember.
    """
    rows = conn.execute(
        "SELECT DISTINCT detail->>'key' FROM events "
        "WHERE category = 'metrics.paged' "
        "AND ts > now() - make_interval(mins => %s)",
        (COOLDOWN_MINUTES,),
    ).fetchall()
    return {r[0] for r in rows if r[0]}


def page_findings(
    conn: psycopg.Connection, findings: Iterable[Finding], notifier: Any | None
) -> None:
    """
    Log every finding; page about the ones not already shouted about this hour.

    Findings are ALWAYS logged and pages are rate-limited, for `ops/health.py`'s
    reason: alert fatigue is not cosmetic, it is the mechanism by which a working
    pager becomes a broken one.
    """
    suppressed = _suppressed_keys(conn)
    for finding in findings:
        log_event(
            conn,
            "metrics.finding",
            kind=finding.kind,
            subject=finding.subject,
            detail=finding.detail,
        )
        if finding.key in suppressed:
            logger.info("finding %s suppressed by cooldown", finding.key)
            continue
        if notifier is None:
            continue
        try:
            notifier.page(
                finding.title,
                finding.body,
                kind=finding.kind,
                subject=finding.subject,
            )
        except Exception as exc:  # noqa: BLE001 -- a dead pager must not stop the rest
            logger.exception("failed to page about %s", finding.key)
            log_event(
                conn,
                "metrics.page_failed",
                title=finding.title,
                page_error=f"{type(exc).__name__}: {exc}",
                kind=finding.kind,
            )
        else:
            log_event(conn, "metrics.paged", key=finding.key, kind=finding.kind)


# ---------------------------------------------------------------------------
# The scheduler entry point
# ---------------------------------------------------------------------------


def metrics_job(
    conn: psycopg.Connection | None = None,
    client_factory: ClientFactory = production_client_factory,
    notifier: Any | None = None,
    now: dt.datetime | None = None,
) -> list[Finding]:
    """
    Collect, then check for gaps, then page. Never raises into APScheduler.

    `client_factory` defaults to `production_client_factory` because THIS is the
    callable the scheduler registers -- if the default were absent or were a
    fake, every test could pass while nothing collected in production. The
    connection comes from `db.client.get_conn`, the D-05 chokepoint, imported at
    module level so the wiring is visible (and monkeypatchable) rather than
    hidden inside the function body.

    Gap detection runs AFTER collection and in the same job on purpose: the run
    that could have filled a hole is the run best placed to notice it did not.
    """
    if conn is not None:
        return _run_cycle(conn, client_factory, notifier, now)

    if notifier is None:
        try:
            notifier = build_notifier()
        except Exception:  # noqa: BLE001 -- a missing pager must not stop collection
            logger.exception("no notifier available; collecting without paging")
            notifier = None

    try:
        with get_conn() as owned:
            return _run_cycle(owned, client_factory, notifier, now)
    except Exception:  # noqa: BLE001
        logger.exception("metrics collection failed")
        return []


#: Zernio refreshes follower counts once a day, so a second read inside a day
#: records the same number twice.
FOLLOWER_REFRESH = dt.timedelta(hours=20)


def _bridge_accounts() -> list[dict[str, Any]]:
    """`GET /v1/accounts` through the Zernio client (read-only)."""
    from connectors.zernio_client import ZernioPublisher

    # The endpoint lists every account under the key; the client needs SOME
    # account id to construct, and the path ignores it.
    payload, _status, _rl = ZernioPublisher(
        account_id="accounts-list", platform="facebook"
    )._request("GET", "/v1/accounts")
    return [a for a in (payload.get("accounts") or []) if isinstance(a, dict)]


def collect_follower_counts(
    conn: psycopg.Connection,
    fetch_accounts: Callable[[], list[dict[str, Any]]] = _bridge_accounts,
    now: dt.datetime | None = None,
) -> int:
    """
    Record each channel's follower count from the bridge. Returns rows written.

    Channels are matched by `accounts.credential_ref` (the Zernio account id).
    An account with no `followersCount` (no analytics add-on, or a platform
    that does not report one) writes nothing: an absent count is not zero.
    """
    moment = _now(now)
    channels = conn.execute(
        "SELECT acc.credential_ref, ch.id, "
        "       (SELECT max(fc.collected_at) FROM follower_counts fc "
        "         WHERE fc.channel_id = ch.id AND fc.source = %s) "
        "  FROM accounts acc JOIN channels ch ON ch.id = acc.channel_id",
        (FOLLOWER_SOURCE_BRIDGE,),
    ).fetchall()
    due = {
        str(ref).strip(): channel_id
        for ref, channel_id, last in channels
        if ref and (last is None or moment - last >= FOLLOWER_REFRESH)
    }
    if not due:
        return 0
    written = 0
    for account in fetch_accounts():
        channel_id = due.pop(str(account.get("_id") or account.get("id") or ""), None)
        count = account.get("followersCount")
        if channel_id is None or isinstance(count, bool):
            continue
        if isinstance(count, float) and count.is_integer():
            count = int(count)
        if not isinstance(count, int) or count < 0:
            continue
        record_follower_count(
            conn, channel_id, count, source=FOLLOWER_SOURCE_BRIDGE, now=moment
        )
        written += 1
    return written


def _run_cycle(
    conn: psycopg.Connection,
    client_factory: ClientFactory,
    notifier: Any | None,
    now: dt.datetime | None,
) -> list[Finding]:
    collection_findings: tuple[Finding, ...] = ()
    try:
        collection_findings = collect_metrics(conn, client_factory, now).findings
    except Exception:  # noqa: BLE001
        # A collection that blew up is precisely when the gap check matters
        # most. Letting the exception escape here would skip it -- the failure
        # would be loud in the log and invisible in the alert channel.
        logger.exception("metrics collection cycle failed; checking gaps anyway")
    # Only on the production path: a cycle driven with a fake client factory
    # (every test) must not reach the live bridge through a second door.
    if client_factory is production_client_factory:
        try:
            collect_follower_counts(conn, now=now)
        except Exception:  # noqa: BLE001 -- a follower read never blocks metrics
            logger.exception("follower count collection failed")
    # Collection's findings come FIRST so that if a publication somehow produced
    # both (it should not -- the gap detector skips stopped publications), the
    # one naming the actual cause is the one that gets paged and the duplicate
    # is swallowed by the shared `kind:subject` cooldown rather than the reverse.
    findings = [*collection_findings, *check_metric_gaps(conn, now)]
    page_findings(conn, findings, notifier)
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="metrics.collector")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="check for gaps and report them; collect nothing, page nobody",
    )
    parser.add_argument(
        "--record-followers",
        nargs=2,
        type=int,
        metavar=("CHANNEL_ID", "COUNT"),
        help=(
            "record one manual follower-count observation for a channel "
            "(migration 025); the bridge exposes no profile read, so the "
            "operator is the sensor"
        ),
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.record_followers is not None:
        channel_id, count = args.record_followers
        with get_conn() as conn:
            row_id = record_follower_count(conn, channel_id, count)
        print(
            f"recorded follower count {count} for channel {channel_id} "
            f"(follower_counts.id={row_id}, source={FOLLOWER_SOURCE_MANUAL})"
        )
        return 0

    with get_conn() as conn:
        if args.dry_run:
            findings = check_metric_gaps(conn)
        else:
            findings = metrics_job(conn)

    for finding in findings:
        print(f"{finding.kind}  {finding.subject}  {finding.title}")
    if not findings:
        print("no metrics gaps")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
