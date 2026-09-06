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
point. The finding is raised at the TRANSITION, which happens exactly once
because `_is_due` is False forever after; a finding re-derived from the state
would be re-derived every cycle and re-paged whenever the hour cooldown lapsed.
`check_metric_gaps` therefore skips a publication whose collection has stopped
-- reading `publications`, never `events`, so CR-01 stays structural.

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
    "CollectionResult",
    "DAILY_MARGIN_DAYS",
    "LivePublication",
    "MATURATION_DAYS",
    "METRICS_STATE_UNREADABLE",
    "RETENTION_DAYS",
    "TAPER_INTERVAL_DAYS",
    "check_metric_gaps",
    "collect_metrics",
    "metrics_job",
    "production_client_factory",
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

#: The one value `publications.metrics_state` may take (migration 012).
#:
#: `unreadable`, never `deleted`. The collector asked about one post and Zernio's
#: application layer answered 404; what that MEANS is unverified, because
#: Zernio's response to a read for a deleted post has never been observed. The
#: word here is what was seen, and `metrics_state_reason` carries the sentence
#: that says so -- including the word UNVERIFIED -- so nothing downstream can
#: read the row as a claim that a post was deleted.
METRICS_STATE_UNREADABLE = "unreadable"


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
    #: `publications.metrics_state` (migration 012). None for every publication
    #: still being collected; `METRICS_STATE_UNREADABLE` once the platform
    #: answered 404 for this specific post and the collector stopped asking.
    metrics_state: str | None = None
    metrics_state_reason: str | None = None

    @property
    def collection_stopped(self) -> bool:
        """
        Has collection for this publication been ended by a typed platform answer?

        Read by BOTH halves of this module, which is unusual here and is the
        point. `_is_due` consults it to stop the D-42 cadence, and
        `check_metric_gaps` consults it to stop reporting -- and because it is a
        column on `publications`, the gap detector can read it without touching
        `events`. That constraint is not incidental: D-43/CR-01 makes "the
        detector never reads its own bookkeeping" structural, and a terminal
        state stored as an event would have forced the detector to break it.
        """
        return self.metrics_state is not None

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
    collected = pending = failed = stopped = 0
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
                result = client.get_analytics(publication.platform_post_id)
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
            except (
                PlatformError,
                MetricsAccountNotConfigured,
                ZernioNotConfigured,
                ValueError,
            ) as exc:
                # 424 "all platforms failed" lands here, as does an unconfigured
                # account and an unknown platform. Recorded per publication and the
                # cycle continues.
                #
                # WR-02: ZernioNotConfigured is in this list because it is a plain
                # RuntimeError, not a PlatformError -- it is what _api_key() raises
                # when the DPAPI store under C:\ProgramData is momentarily
                # unreadable, which is a per-account configuration fact, not a
                # reason to abandon the other nineteen publications.
                #
                # RECORDED, NOT FIXED -- the same terminal-vs-transient collapse
                # a fourth time, and this one contradicts a docstring in this
                # module. `MetricsAccountNotConfigured` says of itself that it is
                # "typed rather than skipped silently: a publication nobody can
                # collect for is a publication heading for
                # `metrics.terminal_loss`, and the operator needs the cause
                # recorded at the moment it is knowable, not inferred later from
                # an alert about the consequence." It lands here instead, is
                # recorded as one more `metrics.fetch_failed`, and the operator
                # learns about it exactly as that docstring says they must not --
                # from a gap alert days later, naming the consequence.
                #
                # Not fixed in this pass because the remedy differs. A missing
                # `credential_ref` is an operator configuration fact about a post
                # that is perfectly alive, so `metrics_state = 'unreadable'`
                # would be the wrong word on the wrong row, and migration 012's
                # CHECK deliberately closes the vocabulary at one value so a
                # second one has to be an explicit decision rather than a new
                # string in an UPDATE. The fix is a second state plus its own
                # finding; the pattern to copy is `_stop_collecting`.
                #
                # This is the fourth seam where one control was built and its
                # sibling left absent (404-for-a-post, the routing 404, 401/403
                # in `connectors/zernio_client.py`, and this).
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

            if result.pending:
                # HTTP 202: accepted, still syncing `[CITED]`. The post exists and
                # the numbers are not ready -- tomorrow's run gets them. Writing
                # zeros here would be inventing observations, and treating it as a
                # failure would make D-43 page about a reading that was merely early.
                pending += 1
                log_event(
                    conn,
                    "metrics.pending",
                    publication_id=publication.publication_id,
                    platform=publication.platform,
                )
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
        if pub.collection_stopped:
            # Collection for this publication ended at a typed platform answer,
            # and `collect_metrics` already raised its ONE finding at that
            # transition. Re-deriving a finding from the resulting state would
            # re-page it whenever the hour-long cooldown lapsed -- daily, for the
            # rest of the 90-day window, about a decision already taken and
            # already recorded. That is the alert-fatigue failure D-43 tiers to
            # avoid, arriving through the back door of an unresolvable finding,
            # which is the same reasoning TERMINAL_REPORT_DAYS is built on:
            # what expires is the paging, not the record.
            #
            # This is NOT a way to silence a gap. The state is only ever written
            # from `PostUnreadable` -- Zernio's own application layer answering
            # 404 for one postId -- the reason is on the row in words including
            # UNVERIFIED, the `metrics.collection_stopped` event is permanent,
            # and clearing the column resumes both collection and this detector.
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
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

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
