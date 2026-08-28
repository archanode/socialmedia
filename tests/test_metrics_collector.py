"""
The metrics collector and its gap detector (REQ-016, D-42/43/44/45).

The one test that matters most
------------------------------
`test_gap_detector_reads_rows_not_collector_ran`. Everything else here proves
the collector does its job; that one proves the WATCHER cannot be fooled by a
collector that runs, fails and reports having run -- Phase 1's CR-01 arriving in
a new place. It carries its own mutation control: a detector variant keyed on
the `metrics.collected` event is built inside the test and asserted to pass
vacuously on the exact cycle that lost the data, so "our detector fires" is a
claim with a counterexample attached rather than a green tick.

Why the fake needs a numeric wrapper
------------------------------------
`FakeZernioPublisher.get_analytics` returns Zernio's documented field names
(`[CITED]`) with `"PLACEHOLDER"` string VALUES, on purpose: no live response has
ever been observed, so any number it returned would be fabricated evidence
(D-08). A collector test needs numbers, so `NumericZernio` below substitutes
values while inheriting the KEY SET from the fake -- the grounded half stays
grounded, and the invented half is confined to one class with this note on it.

Note which direction that mismatch fails in, because it is the 02-08 lesson
inverted. A fake MORE capable than the live transport hides a broken production
path behind green tests. Here the fake is LESS capable: if the live endpoint
turns out to return numbers as strings, `_observations` records them under
`skipped_non_numeric` and writes nothing -- and writing nothing is precisely
what `check_metric_gaps` pages about. The failure is loud, which is the only
acceptable direction for an unobserved assumption.
"""

from __future__ import annotations

import ast
import datetime as dt
import inspect
import textwrap

import pytest

from connectors.fakes.fake_notification import FakeNotificationPort
from connectors.fakes.fake_zernio import (
    ANALYTICS_FIELDS,
    INSTAGRAM_ANALYTICS_FIELDS,
    FakeZernioPublisher,
)
from connectors.ports import AnalyticsResult, PlatformError, RateLimit
from connectors.zernio_client import RateLimited, ZernioNotConfigured
from metrics import collector

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 8, 27, 4, 15, tzinfo=UTC)

# Fields whose values are genuinely not measurements. `lastUpdated` is a
# timestamp and `postId` an identifier; both come back from the endpoint and
# neither belongs in a numeric time series.
NON_METRIC_FIELDS = {"lastUpdated", "postId"}


def expected_metric_names(platform: str) -> set[str]:
    """The metric_name set D-44 requires for one platform, derived from the fake."""
    fields = set(ANALYTICS_FIELDS)
    if platform == "instagram":
        fields |= set(INSTAGRAM_ANALYTICS_FIELDS)
    return {f"{platform}.{name}" for name in fields - NON_METRIC_FIELDS}


class NumericZernio(FakeZernioPublisher):
    """
    The contract fake with numbers where it returns PLACEHOLDER strings.

    Keys come from the fake (and therefore from Zernio's docs `[CITED]`); only
    the VALUES are substituted, and `lastUpdated`/`postId` keep their string
    shape because they are not measurements. `values` lets a test pin an exact
    number so the no-rounding assertion has something to be about.
    """

    def __init__(self, *args, values: dict[str, float] | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.values = values or {}
        self.analytics_calls: list[str] = []

    def get_analytics(self, post_id: str) -> AnalyticsResult:
        self.analytics_calls.append(post_id)
        result = super().get_analytics(post_id)
        if result.pending:
            return result
        data = dict(result.payload.get("data", {}))
        for index, name in enumerate(sorted(data)):
            if name in NON_METRIC_FIELDS:
                continue
            data[name] = self.values.get(name, 100.0 + index)
        return AnalyticsResult(
            payload={**result.payload, "data": data},
            pending=False,
            rate_limit=result.rate_limit,
        )


class ExhaustedBudgetZernio(NumericZernio):
    """Answers normally but reports no budget left -- D-45's proactive stop."""

    def get_analytics(self, post_id: str) -> AnalyticsResult:
        result = super().get_analytics(post_id)
        return AnalyticsResult(
            payload=result.payload,
            pending=result.pending,
            rate_limit=RateLimit(limit=1000, remaining=0, reset="PLACEHOLDER"),
        )


class RateLimitedZernio(FakeZernioPublisher):
    """Raises 429 with a `Retry-After`, the shape `zernio_client` raises."""

    def get_analytics(self, post_id: str) -> AnalyticsResult:
        raise RateLimited(
            "Zernio GET /analytics/get-analytics rate limited",
            status=429,
            retry_after=42.0,
        )


class AllPlatformsFailedZernio(FakeZernioPublisher):
    """HTTP 424: every platform sync failed `[CITED]`. Nothing to read."""

    def get_analytics(self, post_id: str) -> AnalyticsResult:
        raise PlatformError("Zernio analytics: all platforms failed (424)", status=424)


def factory_for(*clients):
    """A client_factory handing out the given clients in publication order."""
    remaining = list(clients)

    def factory(publication):
        return remaining.pop(0) if len(remaining) > 1 else remaining[0]

    return factory


# ---------------------------------------------------------------------------
# Seeding -- raw SQL, the established convention
# ---------------------------------------------------------------------------


def seed_publication(
    conn,
    *,
    platform: str = "instagram",
    handle: str | None = None,
    credential_ref: str | None = "zernio-acct",
    published_days_ago: float = 1.0,
    post_id: str | None = "platform-post-1",
    now: dt.datetime = NOW,
) -> int:
    handle = handle or f"@seed_{platform}_{published_days_ago}"
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) "
        "ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        ("metrics-asset", "Metrics Asset", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, platform, handle, "active"),
    ).fetchone()[0]
    if credential_ref is not None:
        conn.execute(
            "INSERT INTO accounts (channel_id, credential_ref, status) "
            "VALUES (%s, %s, %s)",
            (channel_id, credential_ref, "active"),
        )
    content_item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) VALUES (%s, %s, %s) "
        "RETURNING id",
        (asset_id, "video", "published"),
    ).fetchone()[0]
    published_at = now - dt.timedelta(days=published_days_ago)
    return conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, idempotency_key, "
        "platform_post_id, ai_disclosed, status, published_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (
            content_item_id,
            channel_id,
            f"{content_item_id}:{channel_id}",
            post_id,
            True,
            "published",
            published_at,
        ),
    ).fetchone()[0]


def seed_reading(conn, publication_id: int, *, hours_ago: float, now=NOW) -> None:
    conn.execute(
        "INSERT INTO metrics_timeseries (publication_id, metric_name, value, "
        "collected_at) VALUES (%s, %s, %s, %s)",
        (
            publication_id,
            "instagram.reach",
            1.0,
            now - dt.timedelta(hours=hours_ago),
        ),
    )


def metric_rows(conn, publication_id: int | None = None):
    if publication_id is None:
        rows = conn.execute(
            "SELECT publication_id, metric_name, value FROM metrics_timeseries "
            "ORDER BY id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT publication_id, metric_name, value FROM metrics_timeseries "
            "WHERE publication_id = %s ORDER BY id",
            (publication_id,),
        ).fetchall()
    return [{"publication_id": r[0], "metric_name": r[1], "value": r[2]} for r in rows]


def events(conn, category: str):
    return [
        row[0]
        for row in conn.execute(
            "SELECT detail FROM events WHERE category = %s ORDER BY id", (category,)
        ).fetchall()
    ]


def kinds(findings) -> list[str]:
    return sorted(finding.kind for finding in findings)


# ===========================================================================
# Collection (D-42/D-44)
# ===========================================================================


def test_collector_writes_rows_for_every_live_publication(clean_b5_tables):
    """
    REQ-016's contract, directly: every live publication gets rows on its cadence.

    Two publications on two platforms, so a collector that happened to handle one
    channel and drop the rest cannot pass.
    """
    conn = clean_b5_tables
    ig = seed_publication(conn, platform="instagram", post_id="ig-post")
    tt = seed_publication(conn, platform="tiktok", post_id="tt-post")

    clients = {
        "instagram": NumericZernio(platform="instagram"),
        "tiktok": NumericZernio(platform="tiktok"),
    }
    result = collector.collect_metrics(
        conn, lambda pub: clients[pub.platform], now=NOW
    )

    assert result.collected == 2
    assert {r["metric_name"] for r in metric_rows(conn, ig)} == expected_metric_names(
        "instagram"
    )
    assert {r["metric_name"] for r in metric_rows(conn, tt)} == expected_metric_names(
        "tiktok"
    )
    assert result.rows_written == len(metric_rows(conn))
    assert clients["instagram"].analytics_calls == ["ig-post"]
    assert clients["tiktok"].analytics_calls == ["tt-post"]


def test_metric_names_platform_prefixed_verbatim(clean_b5_tables):
    """
    D-44, in both halves: the NAME is the provider's own, the VALUE is untouched.

    `zernio.` is asserted absent explicitly. The bridge is the transport, not the
    source -- prefixing by it would orphan every historical row the day D-29's
    `api` endgame replaces the bridge, and would also assert that the number came
    from somewhere it did not.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram")
    client = NumericZernio(
        platform="instagram", values={"reach": 123.456789, "views": 987654321.0}
    )

    collector.collect_metrics(conn, lambda _p: client, now=NOW)

    rows = {r["metric_name"]: r["value"] for r in metric_rows(conn, pub)}
    assert rows["instagram.reach"] == 123.456789, "the value was rounded or converted"
    assert rows["instagram.views"] == 987654321.0
    assert not any(name.startswith("zernio.") for name in rows), (
        "metric names are prefixed by the PLATFORM, never by the bridge (D-44)"
    )
    assert not any(name.startswith("instagram.instagram") for name in rows)
    # Instagram's exclusive fields survive verbatim rather than being folded into
    # a cross-platform vocabulary.
    assert "instagram.ig_reels_avg_watch_time" in rows


def test_a_stringified_number_is_recorded_as_skipped_not_coerced(clean_b5_tables):
    """
    The unobserved-envelope assumption fails LOUD, and says so in the event log.

    Zernio's response has never been seen live (02-RESEARCH Open Question 7). If
    it returns numbers as strings, coercing them would silently invent the claim
    that the string was a measurement; dropping them silently would lose the
    warehouse without a trace. So they are dropped and NAMED, and the gap
    detector pages about the resulting absence.
    """
    conn = clean_b5_tables
    seed_publication(conn, platform="instagram")
    client = FakeZernioPublisher(platform="instagram")  # every value PLACEHOLDER

    result = collector.collect_metrics(conn, lambda _p: client, now=NOW)

    assert result.rows_written == 0
    skipped = events(conn, "metrics.collected")[-1]["skipped_non_numeric"]
    assert "reach" in skipped and "impressions" in skipped


def test_sync_pending_skips_the_publication_without_a_finding(clean_b5_tables):
    """
    HTTP 202 is "come back later", not a failure `[CITED]`.

    Writing zeros would invent observations; treating it as a gap would page
    about a reading that was merely early -- the exact false alarm that gets an
    alert channel muted.
    """
    conn = clean_b5_tables
    seed_publication(conn, platform="instagram", published_days_ago=0.5)
    client = NumericZernio(platform="instagram", analytics_pending=True)

    result = collector.collect_metrics(conn, lambda _p: client, now=NOW)

    assert (result.pending, result.rows_written, result.failed) == (1, 0, 0)
    assert metric_rows(conn) == []
    assert check_kinds(conn) == []


def check_kinds(conn, now=NOW) -> list[str]:
    return kinds(collector.check_metric_gaps(conn, now=now))


def test_all_platforms_failed_logs_metrics_fetch_failed(clean_b5_tables):
    """424: recorded per publication, and the cycle keeps going for the others."""
    conn = clean_b5_tables
    seed_publication(conn, platform="instagram", handle="@a", post_id="a")
    ok = seed_publication(conn, platform="tiktok", handle="@b", post_id="b")

    clients = {
        "instagram": AllPlatformsFailedZernio(platform="instagram"),
        "tiktok": NumericZernio(platform="tiktok"),
    }
    result = collector.collect_metrics(
        conn, lambda pub: clients[pub.platform], now=NOW
    )

    assert result.failed == 1 and result.collected == 1
    failures = events(conn, "metrics.fetch_failed")
    assert len(failures) == 1
    assert failures[0]["reason"] == "PlatformError"
    assert metric_rows(conn, ok), "one publication's 424 stopped its siblings"


def test_rate_limit_deferral_recorded(clean_b5_tables):
    """
    D-45, both halves: honour a 429's Retry-After, and stop BEFORE the next one.

    The reactive half (a raised `RateLimited` stops the cycle and records
    `retry_after`) and the proactive half (an exhausted `X-RateLimit-Remaining`
    stops the cycle after the call that reported it) are asserted separately,
    because only the second one is what "never discover a limit by hitting a 429
    blind" actually asks for.
    """
    conn = clean_b5_tables
    seed_publication(conn, platform="instagram", handle="@a", post_id="a")
    seed_publication(conn, platform="instagram", handle="@b", post_id="b")

    limited = collector.collect_metrics(
        conn, lambda _p: RateLimitedZernio(platform="instagram"), now=NOW
    )

    assert limited.deferred is True
    assert limited.retry_after == 42.0
    assert metric_rows(conn) == [], "rows were written past a 429"
    deferral = events(conn, "metrics.deferred")[-1]
    assert deferral["reason"] == "rate_limited"
    assert deferral["retry_after"] == 42.0

    # Proactive: the budget ran out on the FIRST call, so the second publication
    # is left for the next cycle rather than being discovered by a 429.
    proactive = collector.collect_metrics(
        conn, lambda _p: ExhaustedBudgetZernio(platform="instagram"), now=NOW
    )

    assert proactive.deferred is True
    assert proactive.collected == 1, "the cycle continued past an exhausted budget"
    assert events(conn, "metrics.deferred")[-1]["reason"] == (
        "rate_limit_remaining_exhausted"
    )


def test_zero_live_publications_is_clean(clean_b5_tables):
    """
    An empty cycle is a normal cycle. `[edge REQ-016/empty]`

    A fresh install has no publications, and a collector that errored or paged on
    that would page on every install and every truncated test database -- which
    is how an alert earns its mute before it has ever been right.
    """
    conn = clean_b5_tables

    result = collector.collect_metrics(conn, lambda _p: NumericZernio(), now=NOW)
    findings = collector.check_metric_gaps(conn, now=NOW)
    notifier = FakeNotificationPort()
    collector.page_findings(conn, findings, notifier)

    assert result == collector.CollectionResult(
        considered=0, collected=0, rows_written=0, pending=0, failed=0
    )
    assert findings == []
    assert notifier.pages == []
    assert metric_rows(conn) == []
    # The cycle still leaves a trace: "nothing to do" and "did not run" must be
    # distinguishable after the fact.
    assert events(conn, "metrics.collected")[-1]["considered"] == 0


def test_the_taper_phase_does_not_collect_daily(clean_b5_tables):
    """
    D-42's cadence, at the boundary that decides an API call.

    An Instagram post 30 days old with a reading two days back is on the weekly
    taper and is NOT due; the same post with a reading nine days back is.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", published_days_ago=30)
    seed_reading(conn, pub, hours_ago=48)
    client = NumericZernio(platform="instagram")

    assert collector.collect_metrics(conn, lambda _p: client, now=NOW).collected == 0

    conn.execute("DELETE FROM metrics_timeseries WHERE publication_id = %s", (pub,))
    seed_reading(conn, pub, hours_ago=9 * 24)
    assert collector.collect_metrics(conn, lambda _p: client, now=NOW).collected == 1


# ===========================================================================
# Gap detection (D-43, CR-01)
# ===========================================================================


def test_gap_detection_tiers(clean_b5_tables):
    """
    D-43's two tiers, and the day boundary between flagged and not.

    `[edge REQ-016/boundary]` a publication at/past maturation close with ZERO
    readings is terminal -- REQ-004 will never be able to score it.
    `[edge REQ-016/adjacency]` rows through today are clean; the SAME publication
    with rows only through yesterday is a warning. The nearest neighbour on
    either side of the boundary is what the tier rule has to get right, so both
    are asserted on one publication rather than on two conveniently different
    ones.
    """
    conn = clean_b5_tables

    fresh = seed_publication(conn, handle="@fresh", published_days_ago=2)
    seed_reading(conn, fresh, hours_ago=1)
    assert collector.check_metric_gaps(conn, now=NOW) == [], (
        "a publication with rows through today was flagged"
    )

    # Same publication, one day older reading: the adjacent case is a WARNING.
    conn.execute("DELETE FROM metrics_timeseries WHERE publication_id = %s", (fresh,))
    seed_reading(conn, fresh, hours_ago=30)
    warnings = collector.check_metric_gaps(conn, now=NOW)
    assert kinds(warnings) == ["metrics.gap"]
    assert warnings[0].subject == str(fresh)

    # Past the maturation window with nothing at all: ALERT.
    matured = seed_publication(conn, handle="@matured", published_days_ago=5)
    findings = collector.check_metric_gaps(conn, now=NOW)
    by_subject = {f.subject: f.kind for f in findings}
    assert by_subject[str(matured)] == "metrics.terminal_loss"
    assert by_subject[str(fresh)] == "metrics.gap", (
        "a still-backfillable miss escalated to the alert tier"
    )

    # Approaching the 90-day retention edge with holes: ALERT, even though rows
    # exist -- what is missing there can never be recovered from anyone.
    edge = seed_publication(conn, handle="@edge", published_days_ago=85)
    seed_reading(conn, edge, hours_ago=10 * 24)
    at_edge = {f.subject: f.kind for f in collector.check_metric_gaps(conn, now=NOW)}
    assert at_edge[str(edge)] == "metrics.terminal_loss"


def test_gap_detector_reads_rows_not_collector_ran(clean_b5_tables):
    """
    CR-01, with its own mutation control. `[edge REQ-016/ordering]`

    The cycle here is the exact failure shape: the collector RUNS, every fetch
    fails, `metrics.collected` is written saying so, and zero rows land. A
    detector that asked "did the collector run" would see a job that ran on
    schedule and report a healthy system on the one cycle that lost the data --
    which is Phase 1's CR-01 verbatim, where a failing stage refreshed the
    heartbeat that was supposed to reveal it.

    Three assertions, escalating in strength:
      1. ours fires
      2. the event-keyed variant does NOT -- built here so the claim has a
         counterexample attached instead of a green tick
      3. the detector's own code contains no reference to `events` at all, so
         the property is structural rather than a rule someone must remember
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, handle="@lost", published_days_ago=5)

    findings = collector.metrics_job(
        conn,
        client_factory=lambda _p: AllPlatformsFailedZernio(platform="instagram"),
        notifier=FakeNotificationPort(),
        now=NOW,
    )

    ran = events(conn, "metrics.collected")
    assert ran and ran[-1]["rows_written"] == 0, (
        "the setup is wrong: the collector must have RUN and written nothing"
    )
    assert metric_rows(conn, pub) == []
    assert kinds(findings) == ["metrics.terminal_loss"]

    # 2. The mutation control. This is what a plausible-looking wrong detector
    #    does, and it must NOT reproduce our result.
    def detector_keyed_on_the_collector_having_run(conn) -> list[str]:
        row = conn.execute(
            "SELECT max(ts) FROM events WHERE category = 'metrics.collected'"
        ).fetchone()
        return [] if row and row[0] is not None else ["metrics.gap"]

    assert detector_keyed_on_the_collector_having_run(conn) == [], (
        "the mutation control was supposed to pass vacuously here; if it fires, "
        "this test is no longer proving the difference it claims to prove"
    )

    # 3. Structural: no `events` anywhere in the detector's own source.
    tree = ast.parse(
        textwrap.dedent(inspect.getsource(collector.check_metric_gaps))
    )
    body = tree.body[0].body
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
    ):
        body = body[1:]  # the docstring explains the rule; it is not code
    literals = [
        node.value
        for stmt in body
        for node in ast.walk(stmt)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    assert not any("events" in text for text in literals), (
        "check_metric_gaps names the events table; CR-01 requires it read rows"
    )
    assert "events" not in collector._LIVE_PUBLICATIONS_SQL.lower(), (
        "the detector's query joins the event log -- it can now be fooled by "
        "bookkeeping, which is the whole failure CR-01 names"
    )


def test_gap_finding_suppressed_within_cooldown(clean_b5_tables):
    """
    Findings are always logged; the PAGE is rate-limited to one per hour per key.

    Alert fatigue is not cosmetic -- 144 identical pages a day gets the channel
    muted, and a muted channel is a broken alert path for everything after it.
    The finding still comes back on the second run, because the caller is asking
    "what is wrong", not "what did we just shout about".
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, handle="@repeat", published_days_ago=2)
    seed_reading(conn, pub, hours_ago=30)

    first = FakeNotificationPort()
    findings = collector.check_metric_gaps(conn, now=NOW)
    collector.page_findings(conn, findings, first)
    assert len(first.pages) == 1
    assert findings[0].key == f"metrics.gap:{pub}"

    second = FakeNotificationPort()
    again = collector.check_metric_gaps(conn, now=NOW)
    collector.page_findings(conn, again, second)

    assert kinds(again) == ["metrics.gap"], "the finding disappeared, not just the page"
    assert second.pages == [], "the same finding paged twice inside the cooldown"
    assert len(events(conn, "metrics.finding")) == 2, "findings must always be logged"


# ===========================================================================
# The production default (RESEARCH Pattern 2/3, D-31 -- the 02-08 gap class)
# ===========================================================================


def test_job_metrics_default_client_factory_constructs_zernio(
    clean_b5_tables, monkeypatch
):
    """
    The REGISTERED job's own defaults are the production path -- asserted, not assumed.

    Plan 02-08 found this gap class twice in this phase: a factory declared as a
    key link, injected past by every test, and implemented by nothing. A test
    that exercised `collect_metrics(conn, some_fake)` would pass identically
    whether or not `job:metrics` had any production wiring at all, so this test
    resolves the callable APScheduler actually holds and drives it with NOTHING
    injected.

    Four assertions, each ruling out a different broken shape:
      * the registered callable's `client_factory` default IS
        `production_client_factory`             -> the seam is not the path
      * `db.client.get_conn` is what it opened   -> the D-05 chokepoint, verified
                                                    on the default rather than
                                                    assumed from an import
      * one construction, with (credential_ref, platform) from the seeded row
                                                 -> RESEARCH Pattern 2/3, per
                                                    account, never a singleton
      * rows landed through that instance        -> it was used, not merely built
    """
    import contextlib

    from orchestrator.scheduler import build_scheduler

    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", credential_ref="zernio-acct-42", post_id="ig-42"
    )

    scheduler = build_scheduler(register_tracer=False, register_reaper=False)
    try:
        job = {j.id: j for j in scheduler.get_jobs()}["job:metrics"]
    finally:
        scheduler.remove_all_jobs()

    default = inspect.signature(job.func).parameters["client_factory"].default
    assert default is collector.production_client_factory, (
        "job:metrics does not default to the production client factory, so the "
        "scheduler runs something no test covers"
    )

    constructed: list[dict] = []
    built: list[NumericZernio] = []

    def spy(*, account_id, platform, **kwargs):
        constructed.append({"account_id": account_id, "platform": platform})
        client = NumericZernio(platform=platform, account_id=account_id)
        built.append(client)
        return client

    monkeypatch.setattr(collector, "ZernioPublisher", spy)

    opened: list[bool] = []

    @contextlib.contextmanager
    def fake_get_conn():
        opened.append(True)
        yield conn

    monkeypatch.setattr(collector, "get_conn", fake_get_conn)
    monkeypatch.setattr(collector, "build_notifier", FakeNotificationPort)

    job.func(now=NOW)

    assert opened == [True], (
        "the registered job did not source its connection from db.client.get_conn"
    )
    assert constructed == [{"account_id": "zernio-acct-42", "platform": "instagram"}], (
        "one ZernioPublisher per (account, platform), built from credential_ref"
    )
    assert built[0].analytics_calls == ["ig-42"]
    assert {r["metric_name"] for r in metric_rows(conn, pub)} == expected_metric_names(
        "instagram"
    )


def test_a_publication_with_no_credential_ref_is_recorded_not_guessed(clean_b5_tables):
    """
    No Zernio accountId means no reading, and the CAUSE is logged where it is knowable.

    A publisher pointed at an invented account id reads somebody else's numbers;
    `ops/submit.production_adapters` refuses the same way for the same reason.
    Recording it now is what turns a later `metrics.terminal_loss` alert from a
    mystery into a one-line fix.
    """
    conn = clean_b5_tables
    seed_publication(conn, handle="@orphan", credential_ref=None)

    result = collector.collect_metrics(conn, now=NOW)

    assert result.failed == 1 and result.rows_written == 0
    assert events(conn, "metrics.fetch_failed")[-1]["reason"] == (
        "MetricsAccountNotConfigured"
    )


# ===========================================================================
# Scheduling
# ===========================================================================


def test_the_scheduler_registers_job_metrics_on_cron():
    """
    Cron, never `interval(hours=24)`.

    An interval counts from PROCESS START, so a service NSSM keeps restarting --
    exactly what a bad patch produces -- never reaches 24 hours and never
    collects, silently. `replace_existing=True` is what makes a restart converge
    on the declared schedule instead of accumulating duplicate jobs.
    """
    import pathlib

    from orchestrator.scheduler import build_scheduler

    scheduler = build_scheduler()
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
    finally:
        scheduler.remove_all_jobs()

    assert "job:metrics" in jobs
    assert jobs["job:metrics"].trigger.__class__.__name__ == "CronTrigger"

    # Source assertion for `replace_existing`, which APScheduler consumes at
    # registration and does not expose on the Job.
    source = pathlib.Path("orchestrator/scheduler.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    registrations = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and any(
            kw.arg == "id"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value == "job:metrics"
            for kw in node.keywords
        )
    ]
    assert len(registrations) == 1, "job:metrics is registered zero or twice"
    keywords = {
        kw.arg: kw.value.value
        for kw in registrations[0].keywords
        if isinstance(kw.value, ast.Constant)
    }
    assert keywords["trigger"] == "cron"
    assert keywords["replace_existing"] is True


# ---------------------------------------------------------------------------
# WR-02 -- one publication's configuration failure must not discard the cycle
# ---------------------------------------------------------------------------


def test_an_unreadable_secret_on_one_publication_keeps_the_others_rows(clean_b5_tables):
    """
    WR-02. `collect_metrics` promises "one post whose sync failed must not stop
    the other twenty from being collected". The `except` clause named three
    types and `ZernioNotConfigured` -- what `ZernioPublisher._api_key()` raises
    when the DPAPI store is unreadable -- is a plain RuntimeError, so it escaped.

    Because the `executemany` sits AFTER the loop, an escape discarded every row
    already fetched. Fifteen collected publications thrown away by the sixteenth,
    at 04:15, with no `metrics.collected` event at all -- which makes "the
    collector did not run" and "it ran and lost everything" the same thing in
    the event log. That distinction is the one this module was built to keep.
    """
    conn = clean_b5_tables
    first = seed_publication(conn, platform="instagram", post_id="ig-1", credential_ref="acct-1")
    second = seed_publication(conn, platform="tiktok", post_id="tt-1", credential_ref="acct-2")

    def factory(pub):
        if pub.credential_ref == "acct-2":
            raise ZernioNotConfigured("zernio_api_key is not readable")
        return NumericZernio(platform=pub.platform)

    result = collector.collect_metrics(conn, factory, now=NOW)

    assert metric_rows(conn, first), "the first publication's rows were discarded"
    assert metric_rows(conn, second) == []
    assert result.failed == 1
    assert result.collected == 1

    failures = events(conn, "metrics.fetch_failed")
    assert any(e["reason"] == "ZernioNotConfigured" for e in failures)


def test_an_unexpected_escape_still_flushes_rows_and_says_so(clean_b5_tables):
    """
    The general defence behind the specific fix. Widening one `except` clause
    answers the exception we know about; the flush-on-every-exit answers the
    next one, which by definition is not in the clause.

    The `metrics.collected` event is still written, carrying `aborted` so the
    record does not claim a clean cycle. Silence would be the worse lie: the
    gap detector reads ROWS, so it would page about publications whose readings
    were actually fetched and then dropped on the floor.
    """
    conn = clean_b5_tables
    first = seed_publication(conn, platform="instagram", post_id="ig-1", credential_ref="acct-1")
    seed_publication(conn, platform="tiktok", post_id="tt-1", credential_ref="acct-2")

    def factory(pub):
        if pub.credential_ref == "acct-2":
            raise MemoryError("something nobody enumerated")
        return NumericZernio(platform=pub.platform)

    with pytest.raises(MemoryError):
        collector.collect_metrics(conn, factory, now=NOW)

    assert metric_rows(conn, first), "rows fetched before the escape were lost"
    collected = events(conn, "metrics.collected")
    assert len(collected) == 1
    assert collected[0]["aborted"] == "MemoryError"
