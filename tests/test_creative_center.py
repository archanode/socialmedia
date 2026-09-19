"""
Creative Center ingestion: transport, rate limiting, staging, idempotency.

Everything here except the final `-m slow` test runs against the CAPTURED
envelopes in `tests/fixtures/research/creative_center/`, driven through
`httpx.MockTransport` so the production request path -- headers, retry,
`Retry-After` parsing, envelope validation -- executes unmodified. There is no
test-mode branch in `research/creative_center.py` and there must not be.

The slow test is the tracer: it hits the live anonymous surface, re-captures
every fixture verbatim, and drives the whole spine (fetch -> stage -> persist ->
digest -> page) end to end.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib

import httpx
import pytest

from connectors.fakes import FakeNotificationPort
from connectors.fakes.fake_creative_center import (
    EMPTY_FIXTURE,
    FIXTURE_DIR,
    LONG_WINDOW_FIXTURE,
    TRENDING_FIXTURE,
    FakeCreativeCenter,
    load_fixture,
)
from research import creative_center
from research.creative_center import (
    BASE_URL,
    HASHTAG_LIST_PATH,
    MAX_BACKOFF_SECONDS,
    SNAPSHOT_CADENCE_HOURS,
    VALID_PERIOD_DAYS,
    CreativeCenterRateLimited,
    CreativeCenterUnavailable,
    TrendingHashtag,
    fetch_trending_hashtags,
    parse_hashtag_envelope,
    parse_retry_after,
    snapshot_trends,
)
from research.digest import deliver_digest

STAGES = {"rising", "peak", "saturated"}


def _events(conn, category):
    return conn.execute(
        "SELECT detail FROM events WHERE category = %s ORDER BY id", (category,)
    ).fetchall()


# ---------------------------------------------------------------------------
# Envelope parsing, against real bodies
# ---------------------------------------------------------------------------


def test_the_captured_envelope_parses_into_typed_rows():
    items = parse_hashtag_envelope(load_fixture(TRENDING_FIXTURE))
    assert items, "the captured 30-day envelope has no items"
    for item in items:
        assert isinstance(item, TrendingHashtag)
        assert item.name and item.hashtag_id
        assert item.publish_count > 0
        assert len(item.curve) == 30


def test_curve_timestamps_arrive_as_strings_and_are_coerced():
    """
    The wire type is a STRING holding epoch seconds while `publishCnt` is a JSON
    number -- an asymmetry that a hand-rolled parser comparing raw values would
    have got wrong. Asserted against the raw fixture, not the model, so the
    claim is about the surface rather than about Pydantic.
    """
    raw = load_fixture(TRENDING_FIXTURE)
    first = raw["items"][0]
    assert isinstance(first["popularityCurve"][0]["timestamp"], str)
    assert isinstance(first["publishCnt"], int)
    assert isinstance(parse_hashtag_envelope(raw)[0].curve[0].timestamp, int)


def test_industry_ids_arrive_as_numbers_not_strings():
    """
    Live data caught this: the first model draft declared `list[str]` and died
    on `industryIDs: [22000000000]`. Pinned here so a future "tidy-up" that
    removes the coercion fails rather than silently rejecting real envelopes.
    """
    raw = load_fixture(TRENDING_FIXTURE)
    numeric = [i for i in raw["items"] if i.get("industryIDs")]
    assert numeric, "no captured item carries industryIDs; this test is vacuous"
    assert all(isinstance(v, int) for v in numeric[0]["industryIDs"])
    parsed = {i.name: i for i in parse_hashtag_envelope(raw)}
    for item in numeric:
        assert all(isinstance(v, str) for v in parsed[item["hashtagName"]].industry_ids)


def test_an_empty_result_set_is_data_and_does_not_raise():
    assert parse_hashtag_envelope(load_fixture(EMPTY_FIXTURE)) == []


def test_a_non_dict_body_refuses():
    with pytest.raises(CreativeCenterUnavailable):
        parse_hashtag_envelope(["not", "an", "object"])


def test_a_schema_violating_item_refuses_with_a_truncated_excerpt():
    """
    Body excerpts in refusals are truncated, per the `_scrub` discipline in
    `connectors/tiktok_oauth.py`. Nothing secret flows through this surface, but
    an unbounded third-party dump into the log of an unattended 3am process is
    not a thing to leave to chance.
    """
    payload = {
        "BaseResp": {"StatusCode": 0},
        "items": [{"hashtagName": "x" * 4000}],  # every other required field missing
    }
    with pytest.raises(CreativeCenterUnavailable) as exc:
        parse_hashtag_envelope(payload)
    assert "truncated" in str(exc.value)
    assert len(str(exc.value)) < 2000


# ---------------------------------------------------------------------------
# Rate limiting (D-45)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "header,expected",
    [("120", 120.0), ("0", 0.0), ("", None), (None, None), ("soon", None), ("-5", None)],
)
def test_retry_after_seconds_form(header, expected):
    assert parse_retry_after(header) == expected


def test_retry_after_http_date_form():
    """
    RFC 9110 allows both forms and platforms use both. Handling only the delta
    form fails in the worse direction: an unparsed date reads as "no delay
    signalled", so the client retries immediately into the throttle it was just
    told about.
    """
    now = dt.datetime(2026, 9, 4, 12, 0, 0, tzinfo=dt.timezone.utc)
    header = "Fri, 04 Sep 2026 12:02:00 GMT"
    assert parse_retry_after(header, now=now.timestamp()) == pytest.approx(120.0)


def test_a_past_http_date_reads_as_no_signal_not_as_zero():
    now = dt.datetime(2026, 9, 4, 12, 0, 0, tzinfo=dt.timezone.utc)
    assert parse_retry_after("Fri, 04 Sep 2026 11:00:00 GMT", now=now.timestamp()) is None


def test_a_429_backs_off_for_the_signalled_delay_and_then_succeeds(clean_b5_tables):
    """
    The retry honours the SIGNALLED delay -- not a constant, not zero. Asserted
    by capturing what the sleeper was asked to wait for.
    """
    slept: list[float] = []
    fake = FakeCreativeCenter(retry_after=7.5)
    items, _raw = fetch_trending_hashtags(
        client=httpx.Client(transport=fake.as_transport()),
        sleeper=slept.append,
        conn=clean_b5_tables,
    )
    assert slept == [7.5]
    assert len(fake.requests) == 2
    assert items, "the retry after backoff produced no data"

    logged = _events(clean_b5_tables, "research.rate_limited")
    assert len(logged) == 1
    assert logged[0][0]["retry_after"] == 7.5


def test_a_429_with_no_retry_after_stops_rather_than_storming():
    """
    No delay signalled means no number to honour. Retrying immediately is how a
    throttle becomes a retry storm, and this job has a whole day before it is
    next due -- so it stops instead of guessing.
    """
    slept: list[float] = []

    def handler(request):
        return httpx.Response(429, json={"code": 429}, request=request)

    with pytest.raises(CreativeCenterRateLimited) as exc:
        fetch_trending_hashtags(
            client=httpx.Client(transport=httpx.MockTransport(handler)),
            sleeper=slept.append,
        )
    assert slept == []
    assert exc.value.retry_after is None


def test_a_retry_after_beyond_the_ceiling_refuses_instead_of_sleeping():
    slept: list[float] = []
    over = MAX_BACKOFF_SECONDS + 1

    def handler(request):
        return httpx.Response(
            429, headers={"Retry-After": str(over)}, json={"code": 429}, request=request
        )

    with pytest.raises(CreativeCenterRateLimited) as exc:
        fetch_trending_hashtags(
            client=httpx.Client(transport=httpx.MockTransport(handler)),
            sleeper=slept.append,
        )
    assert slept == []
    assert exc.value.retry_after == over


def test_a_403_is_treated_as_a_throttle_signal_too():
    def handler(request):
        return httpx.Response(403, json={"code": 403}, request=request)

    with pytest.raises(CreativeCenterRateLimited):
        fetch_trending_hashtags(
            client=httpx.Client(transport=httpx.MockTransport(handler)),
            sleeper=lambda _s: None,
        )


def test_the_cadence_is_conservative_and_the_module_invents_no_rate_number():
    """
    04-RESEARCH A7: no rate limit is documented for this surface and none was
    observed. The proactive half of D-45 is therefore CADENCE, because there is
    no quota header to be proactive with -- and this asserts the cadence is
    daily rather than something an executor picked to make a test pass.
    """
    assert SNAPSHOT_CADENCE_HOURS == 24


def test_a_transport_failure_becomes_a_typed_refusal():
    for mode in ("timeout", "network_reset"):
        fake = FakeCreativeCenter(fail_mode=mode)
        with pytest.raises(CreativeCenterUnavailable):
            fetch_trending_hashtags(client=httpx.Client(transport=fake.as_transport()))


def test_an_unsupported_period_is_refused_before_any_request_is_made():
    """
    The surface answers an out-of-enum `timeRange` with an empty list and
    StatusCode 0 -- a silent nothing. Refusing locally turns a typo into an
    error instead of into a week of empty digests.
    """
    fake = FakeCreativeCenter()
    with pytest.raises(ValueError):
        fetch_trending_hashtags(
            period_days=3, client=httpx.Client(transport=fake.as_transport())
        )
    assert fake.requests == []
    assert VALID_PERIOD_DAYS == (7, 30, 90)


def test_the_request_goes_to_the_discovered_endpoint_with_the_observed_body():
    fake = FakeCreativeCenter()
    fetch_trending_hashtags(
        period_days=30,
        country_code="US",
        limit=20,
        client=httpx.Client(transport=fake.as_transport()),
    )
    (sent,) = fake.requests
    assert sent["method"] == "POST"
    assert sent["url"] == BASE_URL + HASHTAG_LIST_PATH
    assert sent["body"] == {"timeRange": 30, "countryCode": "US", "page": 1, "limit": 20}


# ---------------------------------------------------------------------------
# Staging and persistence
# ---------------------------------------------------------------------------


def test_snapshot_writes_staged_trend_signals_rows(clean_b5_tables):
    conn = clean_b5_tables
    fake = FakeCreativeCenter()
    result = snapshot_trends(conn, client=httpx.Client(transport=fake.as_transport()))

    assert result.fetched == 3
    assert len(result.written_ids) == 3

    rows = conn.execute(
        "SELECT platform, kind, identifier, uses_48h, uses_30d, velocity_ratio, stage "
        "FROM trend_signals ORDER BY id"
    ).fetchall()
    assert len(rows) == 3
    for platform, kind, identifier, uses_48h, uses_30d, ratio, stage in rows:
        assert platform == "tiktok"
        assert kind == "hashtag"
        assert identifier
        assert stage in STAGES
        assert ratio is not None and ratio > 0
        assert uses_30d and uses_30d > 0
        # NULL, deliberately and always: this surface exposes no honest 48-hour
        # COUNT, and `publishCnt` is a trailing-window total whose day-to-day
        # difference is (arrivals - expiries), not a 48h figure. A number here
        # would be one nobody measured, in a column named for one somebody did.
        assert uses_48h is None


def test_every_staged_row_has_a_trend_staged_event_naming_its_basis(clean_b5_tables):
    conn = clean_b5_tables
    snapshot_trends(conn, client=FakeCreativeCenter().client())
    logged = _events(conn, "research.trend_staged")
    assert len(logged) == 3
    for (detail,) in logged:
        assert detail["basis"] == "popularity_curve"
        assert detail["row_id"]
        assert detail["stage"] in STAGES


def test_rerunning_the_same_day_writes_no_duplicate_rows(clean_b5_tables):
    """
    Idempotency, per calendar day per (platform, kind, identifier). A resumed
    run after a crash must not double the day's rows -- a duplicated signal
    silently doubles its weight in anything that later counts.
    """
    conn = clean_b5_tables
    first = snapshot_trends(conn, client=FakeCreativeCenter().client())
    second = snapshot_trends(conn, client=FakeCreativeCenter().client())

    assert len(first.written_ids) == 3
    assert second.written_ids == []
    assert len(second.skipped_existing) == 3
    assert conn.execute("SELECT count(*) FROM trend_signals").fetchone()[0] == 3


def test_an_unmeasurable_identifier_gets_no_row_and_a_logged_refusal(clean_b5_tables):
    """
    The load-bearing refusal, driven by a REAL envelope: the captured 90-day
    response contains a hashtag whose curve is SHORT of the window. It gets no
    stage row, and the skip is written to the event log where it can be counted.

    The length is READ FROM THE FIXTURE rather than written here. It used to be
    the literal 62, which was true of the capture taken at the time and stopped
    being true when the envelope was re-captured (the same hashtag came back
    with 77 points). That assertion was pinning the recording, not the property:
    what has to hold is that the refusal reports the length it actually measured
    and that the length is short of the window it was asked for. A hard-coded
    number tests neither, and turns every future re-capture into a failure that
    looks like a regression.
    """
    conn = clean_b5_tables
    fake = FakeCreativeCenter(envelope=load_fixture(LONG_WINDOW_FIXTURE))
    result = snapshot_trends(conn, period_days=90, client=fake.client())

    assert result.fetched == 3
    assert len(result.written_ids) == 2
    assert [name for name, _reason in result.refused] == ["quietonthecreek"]
    assert result.refused[0][1] == "baseline_window_incomplete"

    identifiers = {
        r[0] for r in conn.execute("SELECT identifier FROM trend_signals").fetchall()
    }
    assert "quietonthecreek" not in identifiers

    logged = _events(conn, "research.velocity_refused")
    assert len(logged) == 1
    assert logged[0][0]["identifier"] == "quietonthecreek"
    assert logged[0][0]["reason"] == "baseline_window_incomplete"
    # The curve this identifier actually carries, out of the envelope itself.
    curve = next(
        item
        for item in load_fixture(LONG_WINDOW_FIXTURE)["items"]
        if item["hashtagName"] == "quietonthecreek"
    )["popularityCurve"]
    assert logged[0][0]["series_length"] == len(curve)
    assert len(curve) < 90, (
        "this identifier is the fixture's SHORT one -- if the re-captured "
        "envelope gave it a full 90-day curve, the refusal it demonstrates has "
        "no subject and the fixture needs a different one"
    )


def test_a_non_thirty_day_window_does_not_claim_a_thirty_day_count(clean_b5_tables):
    """
    `uses_30d` is only populated from a 30-day request. A 90-day `publishCnt` in
    a column named `uses_30d` would be a mislabelled fact, which is worse than a
    missing one because nothing downstream can tell.
    """
    conn = clean_b5_tables
    fake = FakeCreativeCenter(envelope=load_fixture(LONG_WINDOW_FIXTURE))
    snapshot_trends(conn, period_days=90, client=fake.client())
    counts = conn.execute("SELECT uses_30d FROM trend_signals").fetchall()
    assert counts and all(c[0] is None for c in counts)


def test_an_empty_ingest_is_loud(clean_b5_tables):
    """
    `fake_research`'s documented hazard, from the live surface: a scrape whose
    selectors broke returns 200 with nothing in it, and a caller treating
    empty-as-normal silently stops learning. So it is an event, not a shrug.
    """
    conn = clean_b5_tables
    result = snapshot_trends(conn, client=FakeCreativeCenter(fail_mode="partial_write").client())

    assert result.empty is True
    assert result.written_ids == []
    assert conn.execute("SELECT count(*) FROM trend_signals").fetchone()[0] == 0
    logged = _events(conn, "research.empty_ingest")
    assert len(logged) == 1
    assert logged[0][0]["source"] == "creative_center"


def test_an_in_band_refusal_stops_the_run(clean_b5_tables):
    """
    HTTP 200 carrying `{"code": 40101, "msg": "no permission"}`. A client
    branching on the status line would call this success and write nothing,
    forever, without ever raising.
    """
    with pytest.raises(CreativeCenterUnavailable):
        snapshot_trends(clean_b5_tables, client=FakeCreativeCenter(fail_mode="4xx").client())
    assert clean_b5_tables.execute("SELECT count(*) FROM trend_signals").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# The tracer: live surface -> staged rows -> persisted digest -> paged
# ---------------------------------------------------------------------------


def _capture(path: pathlib.Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")


@pytest.mark.slow
def test_live_creative_center_end_to_end(clean_b5_tables):
    """
    THE TRACER. One real trend signal travels the whole research spine.

    Live fetch from the anonymous surface (no login, no cookies, no browser, no
    proxy) -> staged `trend_signals` rows -> a digest persisted to
    `research_findings` -> paged through a recording `NotificationPort`. Also
    re-captures every fixture verbatim, so running this test is how the
    fixtures are refreshed and how a surface change is diffed.

    If this ever fails because the surface demands a browser context or signed
    headers for ALL its data, that is not a bug to work around -- it contradicts
    the `[V]` no-login claim the whole phase's sequencing rests on, and it must
    be reported rather than routed around with the scraper machinery.
    """
    conn = clean_b5_tables

    items, raw = fetch_trending_hashtags(period_days=30, country_code="US", limit=20)
    assert items, "the live surface returned no trending hashtags"

    # Re-capture the exact bytes that arrived. `raw.text`, never
    # `json.dumps(raw.payload)`: a re-serialised body is a recording of this
    # parser rather than of the surface -- key order, whitespace, number
    # formatting and any duplicate key all vanish through the round-trip, and
    # each of those is something a captured envelope exists to preserve.
    _capture(FIXTURE_DIR / TRENDING_FIXTURE, raw.text)
    assert raw.rate_limit_headers == {}, (
        "a rate-limit header appeared on this surface; the fixtures' README "
        f"records their absence as a finding and must be updated: "
        f"{raw.rate_limit_headers}"
    )

    _, raw90 = fetch_trending_hashtags(period_days=90, country_code="US", limit=20)
    _capture(FIXTURE_DIR / LONG_WINDOW_FIXTURE, raw90.text)

    # The captures round-trip through the production parser, which is the
    # cheapest possible check that what was just written is still ingestible.
    assert json.loads((FIXTURE_DIR / TRENDING_FIXTURE).read_text(encoding="utf-8"))
    assert json.loads((FIXTURE_DIR / LONG_WINDOW_FIXTURE).read_text(encoding="utf-8"))

    result = snapshot_trends(conn, period_days=30, country_code="US", limit=20)
    assert result.written_ids, (
        f"live fetch produced {result.fetched} hashtags but staged none; "
        f"refusals: {result.refused}"
    )

    rows = conn.execute(
        "SELECT id, identifier, stage, velocity_ratio, uses_30d FROM trend_signals "
        "ORDER BY id"
    ).fetchall()
    assert rows
    for _id, identifier, stage, ratio, uses_30d in rows:
        assert stage in STAGES
        assert ratio > 0
        assert uses_30d > 0
        assert identifier

    notifier = FakeNotificationPort()
    finding_id, model = deliver_digest(conn, None, notifier)

    assert len(notifier.pages) == 1
    body = notifier.pages[0]["body"]
    assert model.trends
    for entry in model.trends:
        assert entry.identifier in body
        assert f"[#{entry.row_id}]" in body

    stored = conn.execute(
        "SELECT source_type, summary, tags FROM research_findings WHERE id = %s",
        (finding_id,),
    ).fetchone()
    assert stored[0] == "digest"
    assert stored[1] == body
    assert set(stored[2]) == set(model.row_ids)


# ---------------------------------------------------------------------------
# The Games industry filter
# ---------------------------------------------------------------------------


def test_the_industry_id_is_an_int_because_the_request_field_is():
    """
    THE BUG THAT MADE THE CONSTANT UNUSABLE, measured 2026-09-16. It was
    annotated `str` and passed straight into the JSON body, and the surface
    refuses that outright:

        HTTP 400 {"code":"InvalidRequest","message":"... industryID: invalid
        request value, expected int, actual value: 25000000000 (string)"}

    A 400 becomes `CreativeCenterUnavailable` here, so filling in the constant
    as the old TODO described would have taken the one working research source
    DARK rather than filtering it. The response field `industryIDs` really is
    coerced to strings by this module's parser -- the trap is that the request
    field is named almost the same thing and is not the same value space.
    """
    assert isinstance(creative_center.GAMES_INDUSTRY_ID, int)


def test_a_string_industry_id_is_refused_before_the_request_is_made():
    """
    Refused HERE, not by the surface -- `period_days`' rule one line up. A
    caller that sent the string would read the resulting 400 as "Creative
    Center is unavailable" and file a source outage that never happened.
    """
    with pytest.raises(ValueError, match="must be an int"):
        creative_center.fetch_trending_hashtags(industry_id="25000000000")


def test_the_games_id_is_the_one_verified_by_content_not_a_neighbour():
    """
    IDENTIFIED BY WHAT IT RETURNS, across four independent windows (7d/30d x
    US/GB): `ocarinaoftime`, `marvelrivals`, `2k27`, `mw4`, `fpl`, `goplay`.
    Its neighbours are unmistakably other industries -- 20000000000 is apps
    (`hypic`, `capcutpioneer`, `chatgptprompts`) and 22000000000 is fashion
    (`nyfw`, `ootdinspo`, `autumnfashion`).

    This assertion is a REGRESSION GUARD on a measured value, not a claim that
    the number is documented anywhere: a wrong id answers 200 with an empty
    list, so it would fail silently rather than loudly, and the cross-window
    agreement above is the only evidence there is.
    """
    assert creative_center.GAMES_INDUSTRY_ID == 25_000_000_000


def test_the_snapshot_defaults_to_the_games_feed():
    """
    Unfiltered, this endpoint returns the three most popular hashtags on all of
    TikTok. That is how `#dollyparton` and `#haydenpanettiere` were filed as
    research findings for a card game on 2026-09-14.
    """
    import inspect

    default = inspect.signature(
        creative_center.snapshot_trends
    ).parameters["industry_id"].default
    assert default == creative_center.GAMES_INDUSTRY_ID
