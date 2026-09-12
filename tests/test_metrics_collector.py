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
from connectors.ports import (
    AnalyticsResult,
    PlatformError,
    PostUnreadable,
    RateLimit,
)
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


# ===========================================================================
# Terminal vs transient (the 2026-09-06 defect)
# ===========================================================================
#
# Verified live: the operator published two posts on 2026-08-31 and deleted them
# from the accounts. `_raise_for_status` raised a generic `PlatformError` for the
# 404s that followed, this module caught it, recorded `metrics.fetch_failed` and
# left both publications in the retry set -- so D-42's cadence asked again daily
# to window close and then weekly toward `RETENTION_DAYS = 90`. `metrics.paged`
# fired five times and `metrics.terminal_loss` twice, about posts that were never
# coming back.
#
# Both directions are dangerous and both are tested here. Treating a transient
# failure as terminal would silently stop collecting a live post, and REQ-016
# makes an un-taken reading permanent loss rather than a delayed one. So every
# test in this block that proves the terminal path has a sibling proving the
# transient path is untouched.


def metrics_state(conn, publication_id: int):
    return conn.execute(
        "SELECT metrics_state, metrics_state_reason, metrics_state_at, status "
        "FROM publications WHERE id = %s",
        (publication_id,),
    ).fetchone()


class UnreadablePostZernio(FakeZernioPublisher):
    """
    Zernio answers 404 for this postId, cause UNVERIFIED.

    Uses the fake's own knob rather than raising by hand, so the exception type,
    the status and the invented-and-labelled payload are the ones every other
    consumer of the fake would see. Counts its calls, because the whole claim is
    about how many times the collector asks.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("analytics_post_unreadable", True)
        super().__init__(*args, **kwargs)
        self.analytics_calls: list[str] = []

    def get_analytics(self, post_id: str):
        self.analytics_calls.append(post_id)
        return super().get_analytics(post_id)


class EndpointGoneZernio(FakeZernioPublisher):
    """The analytics PATH is not routed `[V, observed 2026-08-31]`."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("analytics_endpoint_gone", True)
        super().__init__(*args, **kwargs)
        self.analytics_calls: list[str] = []

    def get_analytics(self, post_id: str):
        self.analytics_calls.append(post_id)
        return super().get_analytics(post_id)


class TransientlyBrokenZernio(FakeZernioPublisher):
    """A bad gateway. The post is fine; the provider is having a minute."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.analytics_calls: list[str] = []

    def get_analytics(self, post_id: str):
        self.analytics_calls.append(post_id)
        raise PlatformError("Zernio GET /v1/analytics returned 502", status=502)


def test_a_post_the_platform_404s_is_never_asked_about_again(clean_b5_tables):
    """
    THE DEFECT, directly: ninety days of retries become one.

    Two cycles a full cadence interval apart. The first gets the 404 and stops;
    the second must not call the client at all. `analytics_calls` is asserted
    rather than the row count, because the harm being fixed was API traffic and
    pages, and a test on rows would pass for a collector that kept asking and
    kept writing nothing -- which is exactly what it was doing.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", post_id="deleted-post")
    client = UnreadablePostZernio(platform="instagram")

    first = collector.collect_metrics(conn, lambda p: client, now=NOW)
    assert first.stopped == 1
    assert first.failed == 0, (
        "an unreadable post is not a failure to retry; counting it as one is "
        "how it stayed in the retry set"
    )
    assert client.analytics_calls == ["deleted-post"]

    # A week later -- past the daily interval, past the taper interval, and well
    # inside the 90-day retention window where the old code kept asking.
    later = collector.collect_metrics(
        conn, lambda p: client, now=NOW + dt.timedelta(days=7)
    )
    assert client.analytics_calls == ["deleted-post"], (
        "the collector asked again about a post the platform says is not there"
    )
    assert later.stopped == 0
    assert later.considered >= 1, "the publication must still be visible, just not due"


def test_the_stop_is_recorded_on_the_row_with_the_cause_unverified(clean_b5_tables):
    """
    The reason has to survive the process that decided it, and stay honest.

    `unreadable`, never `deleted`: Zernio's response to a read for a deleted post
    has never been observed, so the row records what was seen. The word
    UNVERIFIED is asserted because this is the exact seam where an `[M]` gets
    laundered into a fact -- a row saying `deleted` would make every downstream
    reader believe a cause nobody measured.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", post_id="deleted-post")

    collector.collect_metrics(
        conn, lambda p: UnreadablePostZernio(platform="instagram"), now=NOW
    )

    state, reason, at, status = metrics_state(conn, pub)
    assert state == collector.METRICS_STATE_UNREADABLE
    assert state != "deleted", "a cause nobody observed was written to the schema"
    assert "UNVERIFIED" in reason
    assert "deleted-post" in reason, "the reason must name the post it is about"
    assert at == NOW, "the moment is bound explicitly, from the collector's one clock"

    stopped = events(conn, "metrics.collection_stopped")
    assert len(stopped) == 1
    assert stopped[0]["publication_id"] == pub
    assert stopped[0]["metrics_state"] == collector.METRICS_STATE_UNREADABLE


class SilentlyUnreadableZernio(FakeZernioPublisher):
    """
    Raises `PostUnreadable` with a message that says NOTHING about uncertainty.

    Exists for one mutation. The exception the real client raises already
    contains "The CAUSE IS UNVERIFIED", so a test that only greps the recorded
    reason for "UNVERIFIED" passes on the client's words even when the collector
    contributes none of its own -- see the test below for the mutation that
    proved it. This fake strips that borrowed evidence away.
    """

    def get_analytics(self, post_id: str):
        raise PostUnreadable("404", status=404)


def test_the_collector_writes_the_caveat_itself_not_borrowed_from_the_message(
    clean_b5_tables,
):
    """
    A DIRECT test, added because a mutation survived. Recorded verbatim:

        M16-reason-drops-unverified -- delete "CAUSE UNVERIFIED:" from the reason
        string `_stop_collecting` composes. 30 passed, 0 failed. SURVIVOR.

    `test_the_stop_is_recorded_on_the_row_with_the_cause_unverified` asserts
    `"UNVERIFIED" in reason` and looked like it covered this. It does not: the
    reason appends `str(exc)`, and the client's own `PostUnreadable` message
    already contains "The CAUSE IS UNVERIFIED", so the assertion was satisfied by
    the exception's words while the collector contributed none of its own.

    That matters beyond tidiness. `PlatformError`'s docstring is explicit that
    forcing callers to read messages "is how a message reword becomes a
    production incident" -- and here a reword of the client's message would
    silently strip the caveat from every row this column ever holds, which is the
    one place a future reader decides whether 'unreadable' meant 'deleted'.

    So this drives an exception carrying NO uncertainty language at all. The
    caveat has to come from the collector or it does not come.

    The original assertion is left exactly as it was: it is still true, and
    weakening or rewriting it would trade one blind spot for another.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", post_id="deleted-post")

    collector.collect_metrics(
        conn, lambda p: SilentlyUnreadableZernio(platform="instagram"), now=NOW
    )

    _state, reason, _at, _status = metrics_state(conn, pub)
    assert "UNVERIFIED" in reason, (
        "the collector borrowed its only statement of uncertainty from the "
        "exception message; a reword upstream would silently strip it from the "
        "row a human reads to decide whether the post was really deleted"
    )


def test_stopping_metrics_collection_never_touches_publication_status(
    clean_b5_tables,
):
    """
    REQ-001. Nothing about reading a number may create a path that writes a post.

    `publications.status` is one half of the publish path's vocabulary and the
    idempotency key is the other. Moving a row out of 'published' because its
    METRICS became unreadable would invent a state the publish path has to
    interpret, and the direction that fails in is a republish.

    A direct test rather than a comment, because the cheapest way to implement
    this fix badly is to reuse the status column that was already there.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", post_id="deleted-post")
    before = conn.execute(
        "SELECT status, platform_post_id, idempotency_key FROM publications "
        "WHERE id = %s",
        (pub,),
    ).fetchone()

    collector.collect_metrics(
        conn, lambda p: UnreadablePostZernio(platform="instagram"), now=NOW
    )

    after = conn.execute(
        "SELECT status, platform_post_id, idempotency_key FROM publications "
        "WHERE id = %s",
        (pub,),
    ).fetchone()
    assert after == before
    assert after[0] == "published", (
        "the post WAS published -- a fact about the past that a later 404 "
        "cannot amend, and one REQ-001's idempotency check depends on"
    )


def test_a_transient_failure_is_still_retried_tomorrow(clean_b5_tables):
    """
    The other direction, and the one that is worse to get wrong.

    A 502 is the provider having a minute. Stopping here would silently end
    collection for a live post, and REQ-016 makes every reading not taken before
    the retention edge permanent loss rather than a delayed read.

    Without this test the whole fix could be implemented as "any platform error
    is terminal" and every other test in this block would still pass.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", post_id="live-post")
    client = TransientlyBrokenZernio(platform="instagram")

    first = collector.collect_metrics(conn, lambda p: client, now=NOW)
    assert first.failed == 1
    assert first.stopped == 0

    state, reason, at, _status = metrics_state(conn, pub)
    assert state is None, "a transient failure ended collection for a live post"
    assert reason is None and at is None

    collector.collect_metrics(conn, lambda p: client, now=NOW + dt.timedelta(days=1))
    assert client.analytics_calls == ["live-post", "live-post"], (
        "a retryable failure must be retried on the next cadence tick"
    )


def test_a_424_all_platforms_failed_is_still_transient(clean_b5_tables):
    """
    The third state, kept separate from the other two.

    HTTP 424 means every platform's SYNC failed for a post that EXISTS `[CITED]`.
    It is not a 404 and it is not terminal; tomorrow's sync may well work. A fix
    that swept 424 into the terminal path would stop collecting posts that are
    alive and merely un-synced.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", post_id="unsynced-post")

    result = collector.collect_metrics(
        conn, lambda p: AllPlatformsFailedZernio(platform="instagram"), now=NOW
    )

    assert result.failed == 1
    assert result.stopped == 0
    assert metrics_state(conn, pub)[0] is None


def test_a_stopped_publication_pages_once_not_once_a_day(clean_b5_tables):
    """
    The half the operator actually felt: `metrics.paged` five times.

    Eight daily cycles over the window in which the live incident produced five
    pages and two `metrics.terminal_loss` escalations. Exactly one page, from the
    transition, naming the cause.

    This is why the finding is raised AT the transition rather than derived from
    the resulting state. A state-derived finding would be re-derived every cycle
    and re-paged whenever the hour-long cooldown lapsed -- which is the daily
    page, arriving through a different door.

    KNOWN LIMIT OF THIS TEST, found by mutation and recorded rather than papered
    over. `now` is injected but `_suppressed_keys` compares `events.ts` against
    the DATABASE's `now()`, so all eight cycles land in the same real second and
    the hour-long cooldown suppresses repeats that a genuinely day-apart
    schedule would not. Removing the exclusion
    (`check_metric_gaps` no longer skipping a stopped publication) makes this
    assertion read 2 rather than 8 -- it still fails, so the test has teeth, but
    the NUMBER understates the production harm. `metrics.finding` is asserted
    below because it is logged unconditionally and is therefore the
    cooldown-independent half of the claim, and
    `test_a_stopped_publication_does_not_page_again_once_the_cooldown_lapses`
    is the direct test of the count this one cannot make honestly.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="deleted-post", published_days_ago=0.1
    )
    notifier = FakeNotificationPort()
    client = UnreadablePostZernio(platform="instagram")

    for day in range(8):
        collector.metrics_job(
            conn,
            client_factory=lambda p: client,
            notifier=notifier,
            now=NOW + dt.timedelta(days=day),
        )

    paged = events(conn, "metrics.paged")
    assert len(paged) == 1, (
        f"paged {len(paged)} times over 8 cycles; the live incident paged 5 "
        f"times for exactly this reason"
    )
    assert len(notifier.pages) == 1
    assert client.analytics_calls == ["deleted-post"], (
        "eight cycles, one call: the 90-day retry storm is what paged"
    )

    # The record is NOT what expires -- only the paging. `metrics.finding` fires
    # once at the transition and the reason stays on the row forever.
    assert len(events(conn, "metrics.finding")) == 1
    assert metrics_state(conn, pub)[0] == collector.METRICS_STATE_UNREADABLE


def test_a_stopped_publication_does_not_page_again_once_the_cooldown_lapses(
    clean_b5_tables,
):
    """
    The count the test above cannot make honestly, made directly.

    Its weakness is a wall-clock one: `now` is injected but `_suppressed_keys`
    compares `events.ts` against the DATABASE's `now()`, so eight cycles run in
    one real second and the hour cooldown hides repeats a real daily schedule
    would not. That confound is removed here by ageing every `metrics.paged`
    row out of the cooldown window between cycles -- which is precisely what
    twenty-four hours does in production.

    With the confound gone the claim is unambiguous: a publication whose
    collection has stopped produces NO further findings, so there is nothing
    left for a lapsed cooldown to release. That is the difference between "page
    once" and "page once an hour forever", and only the first one is a fix.
    """
    conn = clean_b5_tables
    seed_publication(
        conn, platform="instagram", post_id="deleted-post", published_days_ago=0.1
    )
    notifier = FakeNotificationPort()
    client = UnreadablePostZernio(platform="instagram")

    for day in range(8):
        collector.metrics_job(
            conn,
            client_factory=lambda p: client,
            notifier=notifier,
            now=NOW + dt.timedelta(days=day),
        )
        # Age every page out of the cooldown window, as a day would.
        conn.execute(
            "UPDATE events SET ts = ts - make_interval(days => 1) "
            "WHERE category = 'metrics.paged'"
        )

    assert len(notifier.pages) == 1, (
        f"paged {len(notifier.pages)} times with the cooldown neutralised; "
        f"the page is being re-derived from the state rather than raised once "
        f"at the transition"
    )
    assert len(events(conn, "metrics.finding")) == 1, (
        "a finding kept being produced for a publication nothing can fix"
    )


def test_the_one_page_names_the_ambiguity_and_how_to_resume(clean_b5_tables):
    """
    The page is the only place a wrong classification can be caught by a human.

    Stopping on a single 404 is defensible ONLY because the operator is told, in
    the same message, that the cause is unverified and exactly how to undo it. A
    page that said "post deleted" would be asserting the thing this whole design
    refuses to assert, and one that omitted the UPDATE would make the one
    recoverable direction unrecoverable in practice.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", post_id="deleted-post")
    notifier = FakeNotificationPort()

    collector.metrics_job(
        conn,
        client_factory=lambda p: UnreadablePostZernio(platform="instagram"),
        notifier=notifier,
        now=NOW,
    )

    assert len(notifier.pages) == 1
    body = notifier.pages[0]["body"]
    assert "UNVERIFIED" in body
    assert "metrics_state = NULL" in body, "the page must quote the way back"
    assert f"WHERE id = {pub};" in body, "the resume command must name the row"


def test_clearing_the_state_resumes_collection(clean_b5_tables):
    """
    The undo the page promises has to actually work.

    Otherwise the mitigation for the one direction this design can be wrong in
    is a sentence in an alert nobody can act on -- and a post that was merely
    behind a provider blip loses its history to the retention edge.
    """
    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", post_id="not-really-gone")

    collector.collect_metrics(
        conn, lambda p: UnreadablePostZernio(platform="instagram"), now=NOW
    )
    assert metrics_state(conn, pub)[0] == collector.METRICS_STATE_UNREADABLE

    conn.execute(
        "UPDATE publications SET metrics_state = NULL, metrics_state_reason = NULL, "
        "metrics_state_at = NULL WHERE id = %s",
        (pub,),
    )

    healthy = NumericZernio(platform="instagram")
    result = collector.collect_metrics(
        conn, lambda p: healthy, now=NOW + dt.timedelta(days=1)
    )
    assert result.collected == 1
    assert metric_rows(conn, pub), "clearing the state did not resume collection"


def test_the_gap_detector_stops_reporting_a_publication_it_cannot_fix(
    clean_b5_tables,
):
    """
    D-43's own reasoning: an unresolvable finding is the alert-fatigue failure.

    A stopped publication has zero readings past its maturation window, which is
    precisely the `metrics.terminal_loss` shape -- so without this the detector
    would re-raise it every cycle for the rest of the 90-day window, about a
    decision already taken and already recorded on the row.

    The detector reads `publications`, never `events`. That is not incidental:
    CR-01 makes "the detector consults no bookkeeping of its own" structural, and
    it is why the terminal state is a COLUMN and not an event.
    """
    conn = clean_b5_tables
    stopped_pub = seed_publication(
        conn, platform="instagram", post_id="deleted-post", published_days_ago=5.0
    )
    live_pub = seed_publication(
        conn, platform="instagram", post_id="live-post", published_days_ago=5.0
    )

    before = collector.check_metric_gaps(conn, now=NOW)
    assert {f.subject for f in before} == {str(stopped_pub), str(live_pub)}, (
        "both should flag while both are collectable -- otherwise this test "
        "proves nothing about the exclusion"
    )

    conn.execute(
        "UPDATE publications SET metrics_state = %s, metrics_state_reason = %s, "
        "metrics_state_at = %s WHERE id = %s",
        (collector.METRICS_STATE_UNREADABLE, "UNVERIFIED: 404", NOW, stopped_pub),
    )

    after = collector.check_metric_gaps(conn, now=NOW)
    assert {f.subject for f in after} == {str(live_pub)}, (
        "the detector kept reporting a publication nothing can fix, or stopped "
        "reporting one it can"
    )


def test_the_gap_detector_still_reads_rows_for_a_publication_it_can_fix(
    clean_b5_tables,
):
    """
    The mutation control for the exclusion above.

    An exclusion keyed too broadly -- on any non-null column, on the presence of
    a reason string, on `status` -- would silence the detector for publications
    that are perfectly collectable, and the module's single most important
    property is that the watcher cannot be fooled into silence.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="live-post", published_days_ago=5.0
    )
    # A reason and a timestamp WITHOUT the state: incoherent, and deliberately
    # so. Only `metrics_state` may stop the detector.
    conn.execute(
        "UPDATE publications SET metrics_state_reason = %s, metrics_state_at = %s "
        "WHERE id = %s",
        ("a stray note", NOW, pub),
    )

    findings = collector.check_metric_gaps(conn, now=NOW)
    assert [f.subject for f in findings] == [str(pub)]


def test_an_unmigrated_database_says_so_instead_of_collecting_nothing(
    clean_b5_tables,
):
    """
    The trap this fix would otherwise have set, per WINDOWS #33.

    Nothing but the test suite applies migrations. The suite migrates its own
    database, so every test above is green against a schema production may not
    have -- and `_live_publications` now selects `publications.metrics_state`.

    Untyped, that is an `UndefinedColumn` raised inside `_live_publications`,
    swallowed by `metrics_job`'s outer handler, and turned into an empty finding
    list: a collector that runs on schedule, logs that it ran, and collects
    nothing. CR-01's exact failure, introduced by the commit that fixed a
    different one.

    The column is dropped by real DDL inside a transaction that unwinds -- the
    idiom REQ-021's guard test established -- because a check that never meets a
    missing column proves nothing about what happens when one is missing.
    """
    conn = clean_b5_tables
    seed_publication(conn, platform="instagram", post_id="p")

    with conn.transaction(force_rollback=True):
        conn.execute("ALTER TABLE publications DROP COLUMN metrics_state")
        with pytest.raises(collector.MetricsSchemaOutOfDate) as caught:
            collector.collect_metrics(
                conn, lambda p: NumericZernio(platform="instagram"), now=NOW
            )

    message = str(caught.value)
    assert "012" in message, "the message must name the migration that is missing"
    assert "db.migrate" in message, "and the command that applies it"

    # The column is back, and collection works again -- so the test proves the
    # rollback as well as the refusal.
    assert collector.collect_metrics(
        conn, lambda p: NumericZernio(platform="instagram"), now=NOW
    ).collected == 1


def test_a_dead_analytics_path_stops_the_cycle_and_blames_the_path(clean_b5_tables):
    """
    The SIBLING collapse, and the one that scales badly.

    `[V]` Zernio answers an unrouted request with `error: "No such API endpoint:
    <METHOD> <path>"` -- observed 2026-08-31, and how ANALYTICS_PATH was found
    wrong after being tagged `[CITED]` from a docs page of that name (WINDOWS
    #18). One wrong constant, every publication affected.

    Under the old collapse that was N per-publication failures a day and then N
    gap findings: an alert whose shape said "twenty posts lost their metrics"
    when the truth was "one string is wrong". Three things are asserted -- the
    cycle stops, the subject is the PATH, and no publication is marked -- and the
    third is the one that matters most, because marking them would need a human
    to clear every row by hand after a one-line code fix.
    """
    conn = clean_b5_tables
    first = seed_publication(conn, platform="instagram", post_id="post-1")
    second = seed_publication(conn, platform="instagram", post_id="post-2")
    client = EndpointGoneZernio(platform="instagram")

    result = collector.collect_metrics(conn, lambda p: client, now=NOW)

    assert len(client.analytics_calls) == 1, (
        "the cycle continued after the path answered 'no such endpoint'; every "
        "remaining call gets the identical answer"
    )
    assert result.deferred is True
    assert result.stopped == 0
    assert metrics_state(conn, first)[0] is None
    assert metrics_state(conn, second)[0] is None, (
        "a transport bug was recorded as N post-level terminal states"
    )

    assert len(result.findings) == 1
    finding = result.findings[0]
    assert finding.subject == collector.ANALYTICS_PATH
    assert finding.detail["reason"] == "analytics_endpoint_gone"
    assert finding.detail["publications_not_read"] == 2


def test_a_dead_path_pages_once_however_many_publications_are_waiting(
    clean_b5_tables,
):
    """
    The fleet-scale half: one finding, not one per publication.

    Five publications, one broken constant. The `kind:subject` suppression key is
    the path, so the alert channel gets one message that names the cause instead
    of five that name symptoms -- and the rational response to five identical
    pages is to mute the channel, which is how a working pager becomes a broken
    one (D-43).
    """
    conn = clean_b5_tables
    for index in range(5):
        seed_publication(conn, platform="instagram", post_id=f"post-{index}")
    notifier = FakeNotificationPort()

    findings = collector.metrics_job(
        conn,
        client_factory=lambda p: EndpointGoneZernio(platform="instagram"),
        notifier=notifier,
        now=NOW,
    )

    endpoint_findings = [
        f for f in findings if f.detail.get("reason") == "analytics_endpoint_gone"
    ]
    assert len(endpoint_findings) == 1
    assert len(notifier.pages) == 1, (
        f"paged {len(notifier.pages)} times for one wrong constant"
    )
    assert collector.ANALYTICS_PATH in notifier.pages[0]["title"]


# ===========================================================================
# The 202 that never ends (the 2026-09-07 defect)
# ===========================================================================
#
# The block above fixed a 404 path that is real and that production is not
# taking. Checked against the live event timeline and payloads: the two posts
# the operator published on 2026-08-31 and deleted answer HTTP 202 "accepted,
# still syncing", have answered it every day since 2026-09-01, and are still
# answering it. So `PostUnreadable` never fires, `metrics_state` is never
# written, and nothing bounded how long `pending` could persist:
#
#     2026-09-01 02:15  metrics.pending
#     2026-09-02 02:15  metrics.pending + finding + paged
#     ... identical, every day since ...
#
#     {"kind": "metrics.terminal_loss",
#      "detail": {"age_days": 5.49, "platform": "instagram", "readings": 0,
#                 "publication_id": 2, "maturation_days": 3}, "subject": "2"}
#
# Note what a pending publication does to the cadence, because it is why this
# ran daily rather than tapering: `last_collected` is `max(collected_at)` from
# `metrics_timeseries`, and a 202 writes NO ROWS. So `last_collected` stays NULL
# forever and `_is_due` returns True on every single cycle. The tests below rely
# on that -- eight cycles are eight calls -- and it is the production behaviour,
# not a fixture artefact.
#
# Same discipline as the block above: every test proving the terminal path has a
# sibling proving the transient path is untouched. Here the "transient path" is
# larger than usual, because `sync_stalled` deliberately does NOT stop polling.


class PendingForeverZernio(NumericZernio):
    """
    Zernio answers 202 "still syncing" and never delivers. Counts its calls.

    A subclass rather than `NumericZernio(analytics_pending=True)` at the call
    site so a test can flip `analytics_pending` mid-run and watch the recovery,
    which is the half that makes marking at the maturation threshold safe.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("analytics_pending", True)
        super().__init__(*args, **kwargs)


def test_a_pending_sync_past_its_window_with_no_readings_is_marked_stalled(
    clean_b5_tables,
):
    """
    THE DEFECT, directly: `pending` is now bounded.

    Five days old, Instagram's three-day maturation window closed, zero rows,
    and the provider still saying "syncing". Before this the collector believed
    it indefinitely.

    The threshold is not a new number. `readings == 0 and age_days >=
    maturation_days` is the exact condition `check_metric_gaps` has raised
    `metrics.terminal_loss` on since this module was written, and D-43 justifies
    it -- REQ-004 can never score a post with no rows at window close, and the
    in-window daily series is not backfillable by anyone. What changed is that
    crossing it is now a TRANSITION recorded on the row instead of a state
    re-derived every cycle.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="stuck-post", published_days_ago=5.0
    )
    client = PendingForeverZernio(platform="instagram")

    result = collector.collect_metrics(conn, lambda p: client, now=NOW)

    assert result.stalled == 1
    assert result.pending == 1, "a stalled sync is still a pending answer"
    assert result.failed == 0 and result.stopped == 0, (
        "a stalled sync is neither a failure to retry nor an ended collection"
    )
    assert metrics_state(conn, pub)[0] == collector.METRICS_STATE_SYNC_STALLED
    assert metric_rows(conn) == [], "202 must never be written as an observation"


def test_a_pending_sync_inside_its_window_is_left_alone(clean_b5_tables):
    """
    The transient sibling, and the one that is worse to get wrong.

    A post half a day old that is still syncing is doing exactly what 202 means.
    Marking it would page about a reading that was merely early -- the false
    alarm D-43 says gets an alert channel muted -- and would put a word on the
    row that the evidence does not support.

    Without this test the whole fix could be implemented as "any 202 is stalled"
    and every other test in this block would still pass.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="fresh-post", published_days_ago=0.5
    )

    result = collector.collect_metrics(
        conn, lambda p: PendingForeverZernio(platform="instagram"), now=NOW
    )

    assert result.pending == 1
    assert result.stalled == 0
    assert metrics_state(conn, pub)[0] is None
    assert collector.check_metric_gaps(conn, now=NOW) == []


def test_a_pending_sync_that_has_already_produced_readings_is_never_marked(
    clean_b5_tables,
):
    """
    The zero-readings/some-readings split, decided and pinned.

    A post that gave three readings and then stalled has partial data worth
    keeping and a loss that is still accumulating; one that never gave any has
    nothing, and REQ-004 can never score it. They are different situations and
    they get different treatment.

    A publication with readings stays with the gap detector, where its missed
    readings surface as `metrics.gap` -- the recoverable WARNING tier -- and stop
    on their own the moment collection resumes. Those findings repeat because
    each new missed reading is a NEW fact, which is not the unresolvable
    forever-alert this fix is about.

    This is also the narrowness control for `_stall_pending`: a mark keyed on
    "pending past maturation" alone would silence the detector for publications
    it can still legitimately report on.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="stalled-late", published_days_ago=5.0
    )
    seed_reading(conn, pub, hours_ago=96.0)

    result = collector.collect_metrics(
        conn, lambda p: PendingForeverZernio(platform="instagram"), now=NOW
    )

    assert result.stalled == 0
    assert metrics_state(conn, pub)[0] is None, (
        "a publication with real history was silenced by the stall mark"
    )
    assert collector.check_metric_gaps(conn, now=NOW), (
        "the detector must keep reporting a publication whose loss is still "
        "accumulating and still partly recoverable"
    )


def test_a_stalled_publication_pages_once_not_once_a_day(clean_b5_tables):
    """
    The half the operator actually felt: one identical page every day since
    2026-09-01, and still arriving.

    Eight daily cycles with the cooldown neutralised between them -- the
    confound `test_a_stopped_publication_pages_once_not_once_a_day` documents,
    removed the same way, because `_suppressed_keys` compares `events.ts` against
    the DATABASE's `now()` while `now` is injected, so eight cycles would
    otherwise land in one real second.

    `metrics.finding` is asserted alongside the page count because it is logged
    unconditionally: it is the cooldown-independent half of the claim, and the
    one that distinguishes "page once" from "page once an hour forever".
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="stuck-post", published_days_ago=5.0
    )
    notifier = FakeNotificationPort()
    client = PendingForeverZernio(platform="instagram")

    for day in range(8):
        collector.metrics_job(
            conn,
            client_factory=lambda p: client,
            notifier=notifier,
            now=NOW + dt.timedelta(days=day),
        )
        conn.execute(
            "UPDATE events SET ts = ts - make_interval(days => 1) "
            "WHERE category = 'metrics.paged'"
        )

    assert len(notifier.pages) == 1, (
        f"paged {len(notifier.pages)} times over 8 cycles with the cooldown "
        f"neutralised; production paged once a day for six days for exactly "
        f"this reason"
    )
    assert len(events(conn, "metrics.finding")) == 1, (
        "the finding is being re-derived from the row every cycle rather than "
        "raised once at the transition"
    )
    assert metrics_state(conn, pub)[0] == collector.METRICS_STATE_SYNC_STALLED


def test_without_the_bound_the_same_harness_reproduces_the_daily_page(
    clean_b5_tables,
):
    """
    The teeth control for the test above, and a reproduction of the live bug.

    An assertion that something happened ONCE is worth only as much as the proof
    that the harness could have counted more. Here the bound is removed the only
    way a test can remove it without touching the code -- by clearing
    `metrics_state` after every cycle, which is precisely the world before this
    fix: nothing bounded how long `pending` could persist, so the transition was
    never recorded and the detector re-derived the finding from the row forever.

    Eight cycles, eight pages. That is the shape of the production timeline.
    """
    conn = clean_b5_tables
    seed_publication(
        conn, platform="instagram", post_id="stuck-post", published_days_ago=5.0
    )
    notifier = FakeNotificationPort()
    client = PendingForeverZernio(platform="instagram")

    for day in range(8):
        collector.metrics_job(
            conn,
            client_factory=lambda p: client,
            notifier=notifier,
            now=NOW + dt.timedelta(days=day),
        )
        conn.execute(
            "UPDATE events SET ts = ts - make_interval(days => 1) "
            "WHERE category = 'metrics.paged'"
        )
        # Un-bound it: forget the transition ever happened.
        conn.execute(
            "UPDATE publications SET metrics_state = NULL, "
            "metrics_state_reason = NULL, metrics_state_at = NULL"
        )

    assert len(notifier.pages) == 8, (
        f"the harness counted {len(notifier.pages)} pages with the bound "
        f"removed; if it cannot count more than one, the 'pages once' "
        f"assertion above proves nothing"
    )


def test_a_stalled_publication_is_still_asked_every_cycle(clean_b5_tables):
    """
    The difference between `sync_stalled` and `unreadable`, and the reason no
    bound had to be invented.

    A per-post 404 ends polling: another call gets the same refusal. A stalled
    sync does not, because NOBODY HAS MEASURED how long a legitimate Zernio sync
    can take -- 202 carries no SLA in the docs and the only 202 duration this
    project has ever observed is the failing one. Stopping on a guess would
    abandon a slow sync, and REQ-016 makes an un-taken reading permanent loss
    rather than a delayed read.

    So the "too tight" error direction is REMOVED rather than traded off: the
    mark costs one page and no readings at all. This test is what holds that
    open, and it is asserted against the 404 client in the same cycle count so
    the contrast is a measurement rather than a claim.
    """
    conn = clean_b5_tables
    # Distinct `credential_ref`s on purpose: `collect_metrics` caches one client
    # per (credential_ref, platform), so two publications sharing an account
    # would share an instance and this test would be measuring one client's
    # calls twice.
    stalled_pub = seed_publication(
        conn,
        platform="instagram",
        handle="@stalled",
        credential_ref="acct-stalled",
        post_id="stuck-post",
        published_days_ago=5.0,
    )
    stalled_client = PendingForeverZernio(platform="instagram")
    unreadable_client = UnreadablePostZernio(platform="instagram")
    seed_publication(
        conn,
        platform="instagram",
        handle="@unreadable",
        credential_ref="acct-unreadable",
        post_id="deleted-post",
        published_days_ago=5.0,
    )

    def factory(pub):
        if pub.publication_id == stalled_pub:
            return stalled_client
        return unreadable_client

    for day in range(8):
        collector.collect_metrics(conn, factory, now=NOW + dt.timedelta(days=day))

    assert len(stalled_client.analytics_calls) == 8, (
        "polling stopped for a publication whose sync merely stalled; a "
        "provider that recovers on day nine would then be invisible forever"
    )
    assert unreadable_client.analytics_calls == ["deleted-post"], (
        "the 404 control regressed -- the two states must not have collapsed "
        "into one behaviour"
    )


def test_the_stalled_state_clears_itself_when_a_reading_finally_lands(
    clean_b5_tables,
):
    """
    What makes marking at the already-decided maturation threshold safe.

    `terminal_reported` makes the gap detector skip ANY publication carrying a
    `metrics_state`, so a stalled row that recovered and kept the state would be
    invisible to gap detection for the rest of its ninety days -- the silent
    suppression D-43/CR-01 exists to prevent, introduced by the commit that
    stopped a false alarm.

    The state's premise is literally "zero readings". One row falsifies it, so
    the state removes itself, with no human in the loop: the operator was told
    once that the sync had stalled and must not have to remember to undo it.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="slow-post", published_days_ago=5.0
    )
    client = PendingForeverZernio(platform="instagram")

    collector.collect_metrics(conn, lambda p: client, now=NOW)
    assert metrics_state(conn, pub)[0] == collector.METRICS_STATE_SYNC_STALLED

    # The provider delivers on day six.
    client.analytics_pending = False
    later = NOW + dt.timedelta(days=1)
    result = collector.collect_metrics(conn, lambda p: client, now=later)

    assert result.unstalled == 1
    assert result.collected == 1
    assert metric_rows(conn, pub), "the recovered reading was not written"
    state, reason, at, _status = metrics_state(conn, pub)
    assert (state, reason, at) == (None, None, None), (
        "the state outlived its own premise; the gap detector is now blind to "
        "this publication for the rest of its retention window"
    )
    assert len(events(conn, "metrics.sync_recovered")) == 1

    # And the detector is watching it again: age it out of its cadence and it
    # must flag, exactly as an ordinary publication would.
    assert [
        f.subject
        for f in collector.check_metric_gaps(conn, now=later + dt.timedelta(days=9))
    ] == [str(pub)]


def test_a_stalled_publication_that_answers_with_no_numbers_stays_stalled(
    clean_b5_tables,
):
    """
    The narrowness control for the self-clear.

    A 200 whose every field is non-numeric writes no rows -- `_observations`
    records the names under `skipped_non_numeric` and returns nothing. The
    state's premise, zero readings, still holds, so clearing on "the call did not
    raise" rather than on "rows were produced" would re-arm the daily page for a
    publication that is still producing nothing.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="stringy-post", published_days_ago=5.0
    )
    client = PendingForeverZernio(platform="instagram")

    collector.collect_metrics(conn, lambda p: client, now=NOW)
    assert metrics_state(conn, pub)[0] == collector.METRICS_STATE_SYNC_STALLED

    # The bare fake: CITED key names, PLACEHOLDER string values, no numbers.
    bare = FakeZernioPublisher(platform="instagram")
    result = collector.collect_metrics(
        conn, lambda p: bare, now=NOW + dt.timedelta(days=1)
    )

    assert result.unstalled == 0
    assert metric_rows(conn, pub) == []
    assert metrics_state(conn, pub)[0] == collector.METRICS_STATE_SYNC_STALLED


def test_the_stall_reason_says_unverified_and_never_claims_deletion(
    clean_b5_tables,
):
    """
    The `[M]`-into-fact seam, and this state's is worse than the 404's.

    A 202 is the provider saying the post is FINE and merely late, and the
    temptation is to record either that reassurance or its opposite. Neither is
    supported. This project has watched Zernio answer 202 for two posts the
    operator deleted, every day for six days -- which establishes that a 202
    cannot establish a post is alive, and establishes nothing whatever about a
    post being dead. WINDOWS #34 is still open.

    Note what this test does NOT have to defend against, and why. The 404 path
    needed `test_the_collector_writes_the_caveat_itself_not_borrowed_from_the_message`
    because its reason appends `str(exc)` and the client's own message already
    contained "The CAUSE IS UNVERIFIED", so the assertion was satisfied by
    borrowed words. There is no exception on this path at all -- a 202 is a
    success -- so every word in the reason is composed by `_stall_pending` and
    the caveat cannot be borrowed from anywhere. The absence is asserted below
    against the function's signature so it stays an absence.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="stuck-post", published_days_ago=5.0
    )

    collector.collect_metrics(
        conn, lambda p: PendingForeverZernio(platform="instagram"), now=NOW
    )

    state, reason, at, _status = metrics_state(conn, pub)
    assert state == collector.METRICS_STATE_SYNC_STALLED
    assert state not in ("deleted", "gone", "missing"), (
        "a cause nobody observed was written to the schema"
    )
    assert "UNVERIFIED" in reason
    assert "stuck-post" in reason, "the reason must name the post it is about"
    assert at == NOW, "the moment is bound explicitly, from the collector's one clock"

    stalled_events = events(conn, "metrics.sync_stalled")
    assert len(stalled_events) == 1
    assert stalled_events[0]["publication_id"] == pub
    assert stalled_events[0]["readings"] == 0
    assert stalled_events[0]["maturation_days"] == 3

    # The caveat is the collector's own words, structurally: `_stall_pending`
    # takes no exception, so there is no message for it to borrow one from.
    signature = inspect.signature(collector._stall_pending)
    assert "exc" not in signature.parameters, (
        "if this function starts taking an exception, the UNVERIFIED assertion "
        "above can be satisfied by the exception's words instead of its own -- "
        "the mutation that survived on the 404 path"
    )


def test_the_stall_page_says_collection_continues_and_will_self_heal(
    clean_b5_tables,
):
    """
    The page is the only place a wrong classification meets a human, and this
    one has to say something the 404 page does not.

    The 404 page says "collection STOPPED, here is the UPDATE that resumes it".
    Saying that here would be false -- collection never stopped -- and an
    operator who ran the quoted UPDATE expecting a repair would only re-arm the
    alert. So this page has to state that polling continues, that the state
    clears itself, and that the quoted UPDATE is a re-arm rather than a fix.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="stuck-post", published_days_ago=5.0
    )
    notifier = FakeNotificationPort()

    collector.metrics_job(
        conn,
        client_factory=lambda p: PendingForeverZernio(platform="instagram"),
        notifier=notifier,
        now=NOW,
    )

    assert len(notifier.pages) == 1
    body = notifier.pages[0]["body"]
    assert "UNVERIFIED" in body
    assert "COLLECTION HAS NOT STOPPED" in body
    assert "clears itself" in body, (
        "the operator must be told the recovery is automatic, or they will wait "
        "for a repair nobody has to perform"
    )
    assert "not a repair" in body, (
        "the quoted UPDATE re-arms the alert; presenting it as a fix would send "
        "the operator after a problem that is on the provider's side"
    )
    assert f"WHERE id = {pub};" in body


def test_marking_a_stalled_sync_never_touches_publication_status(clean_b5_tables):
    """
    REQ-001, for the second `metrics_state` value as well as the first.

    `status` is one half of the publish path's vocabulary and the idempotency key
    is the other. Nothing about reading a number may create a path that writes a
    post, and the cheapest way to implement this badly is to reuse the status
    column that was already there.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn, platform="instagram", post_id="stuck-post", published_days_ago=5.0
    )
    before = conn.execute(
        "SELECT status, platform_post_id, idempotency_key, ai_disclosed "
        "FROM publications WHERE id = %s",
        (pub,),
    ).fetchone()

    collector.collect_metrics(
        conn, lambda p: PendingForeverZernio(platform="instagram"), now=NOW
    )

    after = conn.execute(
        "SELECT status, platform_post_id, idempotency_key, ai_disclosed "
        "FROM publications WHERE id = %s",
        (pub,),
    ).fetchone()
    assert after == before
    assert after[0] == "published", (
        "the post WAS published -- a fact about the past that a stalled metrics "
        "sync cannot amend, and one REQ-001's idempotency check depends on"
    )


def test_the_two_states_gate_different_things(clean_b5_tables):
    """
    The semantic split migration 013 introduces, asserted as a property of the
    module rather than inferred from the behaviour tests above.

    One column, two questions: `terminal_reported` (any state -- stop REPORTING)
    gates the detector, `collection_stopped` (`COLLECTION_ENDING_STATES` only --
    stop POLLING) gates `_is_due`. Collapsing them in either direction is a
    regression with a different name each way: using `collection_stopped` in the
    detector restores the daily page, and putting `sync_stalled` into
    `COLLECTION_ENDING_STATES` abandons a slow sync's readings permanently.
    """

    def make(state):
        return collector.LivePublication(
            publication_id=1,
            channel_id=1,
            platform="instagram",
            platform_post_id="p",
            credential_ref="acct",
            published_at=NOW - dt.timedelta(days=5),
            age_days=5.0,
            last_collected=None,
            readings=0,
            metrics_state=state,
        )

    unreadable = make(collector.METRICS_STATE_UNREADABLE)
    stalled = make(collector.METRICS_STATE_SYNC_STALLED)
    live = make(None)

    assert (unreadable.terminal_reported, unreadable.collection_stopped) == (
        True,
        True,
    )
    assert (stalled.terminal_reported, stalled.collection_stopped) == (True, False), (
        "a stalled publication must be silent to the detector and still visible "
        "to the cadence"
    )
    assert (live.terminal_reported, live.collection_stopped) == (False, False)

    assert (
        collector.METRICS_STATE_SYNC_STALLED not in collector.COLLECTION_ENDING_STATES
    )
    assert collector._is_due(stalled, NOW) is True
    assert collector._is_due(unreadable, NOW) is False


def test_the_metrics_state_vocabulary_is_closed_at_three(clean_b5_tables):
    """
    Migration 026 widens 013's CHECK; it does not open it.

    012 closed the vocabulary at one value on purpose, so that every later
    value would be an explicit decision made in a migration rather than a new
    string typed into an UPDATE. 013 took the second ('sync_stalled', from an
    observed 202-forever) and 026 takes the third ('unconfigured', from the
    collector's own "RECORDED, NOT FIXED" comment and the daily terminal-loss
    pages it predicted -- WINDOWS #35's credential candidate, now with the
    observation behind it). A FOURTH value still has to arrive the same way.

    Only the database can produce a `CheckViolation`, so this test can only pass
    against real DDL.
    """
    import psycopg

    conn = clean_b5_tables
    pub = seed_publication(conn, platform="instagram", post_id="p")

    for value in ("deleted", "credential_rejected", "misconfigured", ""):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "UPDATE publications SET metrics_state = %s WHERE id = %s",
                (value, pub),
            )

    # And all three legal values, plus NULL, are accepted -- otherwise the loop
    # above would pass against a CHECK that rejected everything.
    for value in (
        collector.METRICS_STATE_UNREADABLE,
        collector.METRICS_STATE_SYNC_STALLED,
        collector.METRICS_STATE_UNCONFIGURED,
        None,
    ):
        conn.execute(
            "UPDATE publications SET metrics_state = %s WHERE id = %s", (value, pub)
        )
    assert metrics_state(conn, pub)[0] is None


def test_the_migration_file_the_live_check_and_the_constants_all_agree(
    clean_b5_tables,
):
    """
    A DIRECT test, added because a mutation survived. Recorded verbatim:

        M12-migration-keeps-vocabulary-at-one -- revert migration 013's CHECK to
        `metrics_state IN ('unreadable')`, leaving the second value out.
        44 passed, 0 failed. SURVIVOR.

    `test_the_metrics_state_vocabulary_is_closed_at_two` looked like it covered
    this. It does not, and the reason is WINDOWS #33 wearing a different hat.
    `tests/conftest.py::_migrated_database` calls `db.migrate.apply_pending`,
    which applies only UNAPPLIED files, and the suite's database PERSISTS
    between sessions. So once 013 has run, its file can be edited to say
    anything at all and every assertion about the CHECK still passes -- because
    they are assertions about the DATABASE, which no longer has any connection
    to the text that produced it. The migration file is not under test; the
    residue of an old run is.

    That is not a curiosity. It is the same drift WINDOWS #33 records between
    the migrations directory and production, discovered here between the
    migrations directory and the suite's own database -- and it means a wrong
    or reverted migration ships green.

    So this asserts a THREE-WAY agreement instead: the vocabulary the file
    declares, the vocabulary the live constraint enforces, and the constants the
    collector writes must all be the same set. Any two of them drifting apart is
    red, whichever one moved.

    The original test is left exactly as it was. It is still true, and it still
    proves something this one cannot -- that the database REFUSES an illegal
    value, which only real DDL can demonstrate.
    """
    import pathlib
    import re

    conn = clean_b5_tables

    repo_root = pathlib.Path(collector.__file__).resolve().parent.parent
    # 030 is the migration that last (re)declared the constraint -- it drops
    # every CHECK mentioning metrics_state and re-adds its own (adding
    # 'withdrawn'), so ITS text is the one the live constraint must agree with.
    # 026's declaration is superseded the same way 013's and 012's were.
    migration = (
        repo_root
        / "db"
        / "migrations"
        / "030_metrics_state_withdrawn.sql"
    )
    declared = re.search(
        r"ADD CONSTRAINT\s+publications_metrics_state_vocabulary\s+CHECK\s*\("
        r"(.*?)\);",
        migration.read_text(encoding="utf-8"),
        re.S,
    )
    assert declared is not None, (
        f"{migration.name} no longer adds a constraint named "
        f"publications_metrics_state_vocabulary; the live CHECK below is then "
        f"the residue of a migration this repository no longer contains"
    )
    file_values = set(re.findall(r"'([^']*)'", declared.group(1)))

    live = conn.execute(
        "SELECT c.conname, pg_get_constraintdef(c.oid) "
        "  FROM pg_constraint c "
        "  JOIN pg_class t ON t.oid = c.conrelid "
        "  JOIN pg_namespace n ON n.oid = t.relnamespace "
        " WHERE t.relname = 'publications' AND n.nspname = current_schema() "
        "   AND c.contype = 'c' "
        "   AND pg_get_constraintdef(c.oid) LIKE '%metrics_state%'"
    ).fetchall()
    assert len(live) == 1, (
        f"expected exactly one CHECK on publications.metrics_state, found "
        f"{[row[0] for row in live]} -- 013 drops every one it finds before "
        f"adding its own, so more than one means it did not run"
    )
    assert live[0][0] == "publications_metrics_state_vocabulary", (
        f"the live constraint is {live[0][0]!r}, which is 012's auto-generated "
        f"name -- migration 013 has not been applied to this database"
    )
    db_values = set(re.findall(r"'([^']*)'", live[0][1]))

    constants = {
        collector.METRICS_STATE_UNREADABLE,
        collector.METRICS_STATE_SYNC_STALLED,
        collector.METRICS_STATE_UNCONFIGURED,
        collector.METRICS_STATE_WITHDRAWN,
    }
    assert file_values == constants, (
        f"migration 030 declares {sorted(file_values)} and the collector writes "
        f"{sorted(constants)}; the suite's database cannot notice because "
        f"apply_pending never re-runs an applied file"
    )
    assert db_values == constants, (
        f"the live CHECK enforces {sorted(db_values)} and the collector writes "
        f"{sorted(constants)}"
    )
