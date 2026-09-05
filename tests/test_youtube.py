"""
YouTube Data API v3 ingestion: the rows, the quota, and the key's hygiene.

Everything here except the final `-m slow` test runs against the DOC-GROUNDED
envelopes in `tests/fixtures/research/youtube/` through the real
`google-api-python-client` request path -- there is no test-mode branch in
`research/youtube.py`.

THE TWO SCAN TESTS ARE THE POINT, and they exist because the first draft of this
plan's key-hygiene truth was VACUOUS: "the key appears in no code, env file, or
log" backed only by manual scrubbing before commit would have held with the
implementation stubbed out. They were replaced by two enforced tests:

  1. `test_the_sentinel_key_never_escapes` drives ingestion with a distinctive
     sentinel value through the HAPPY PATH and EVERY fail-mode path, with logging
     captured at root and DEBUG, and asserts the sentinel appears in no log
     record, no exception text, and no `events` detail. Error paths are where a
     credential most often escapes -- and on this SDK the happy path leaks too
     (see the measured note in `research/youtube.py`).

  2. `test_no_committed_fixture_carries_an_api_key` scans the REAL fixture
     directory on disk rather than a constructed copy, so a future live
     re-capture that forgets to scrub goes red here rather than into git history
     unnoticed. A scan over a hand-built temp dir would only ever validate
     today's frozen snapshot.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib
import re
import threading
import time

import pytest

from connectors.fakes.fake_youtube import (
    CHANNELS_FIXTURE,
    FIXTURE_DIR,
    FakeYouTube,
    load_fixture,
)
from db.client import get_conn
from research import youtube as yt
from research.scoring import read_views

# ---------------------------------------------------------------------------
# The sentinel
# ---------------------------------------------------------------------------

#: A value that could not plausibly occur in any fixture, log line or docstring
#: by accident, and that LOOKS like a Google API key (the `AIza` prefix) so the
#: fixture scan's key-shaped pattern is exercised by something real.
SENTINEL_KEY = "AIzaSyLEAKCANARY0000d0n0tsh1pth1sval"


@pytest.fixture()
def competitor_with_a_youtube_handle(clean_b5_tables):
    """One asset, one competitor carrying a YouTube handle and a TikTok one."""
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('yt-seed', 'YouTube Seed', 'devtools', 'active') RETURNING id"
    ).fetchone()[0]
    competitor_id = conn.execute(
        "INSERT INTO competitors (asset_id, name, platform_handles) "
        "VALUES (%s, %s, %s) RETURNING id",
        (
            asset_id,
            "Google for Developers",
            json.dumps(
                [
                    {"platform": "tiktok", "handle": "@googledevelopers"},
                    {"platform": "youtube", "handle": "@googledevelopers"},
                ]
            ),
        ),
    ).fetchone()[0]
    return conn, asset_id, competitor_id


def _ingest(conn, fake, **kwargs):
    """Run ingestion against a fake's transport with a throwaway key."""
    kwargs.setdefault("api_key", SENTINEL_KEY)
    return yt.ingest_youtube_competitors(conn, http=fake.as_http(), **kwargs)


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def test_ingestion_writes_competitor_posts_rows_with_verbatim_bodies(
    competitor_with_a_youtube_handle,
):
    conn, _asset_id, competitor_id = competitor_with_a_youtube_handle
    result = _ingest(conn, FakeYouTube())

    assert result.written_ids, f"nothing was written; unresolved={result.unresolved}"

    rows = conn.execute(
        "SELECT competitor_id, platform, url, captured_json, posted_at "
        "FROM competitor_posts ORDER BY id"
    ).fetchall()
    assert len(rows) == 3

    videos = {item["id"]: item for item in load_fixture("videos_list.json")["items"]}

    for competitor, platform, url, captured, posted_at in rows:
        assert competitor == competitor_id
        assert platform == "youtube", (
            "every row this module writes is a 'youtube' row -- 04-02 scores it "
            "inside its own (competitor_id, 'youtube') median partition"
        )
        video_id = url.rsplit("=", 1)[-1]
        assert url == f"https://www.youtube.com/watch?v={video_id}"

        # The VERBATIM documented item body is preserved, not a re-shaped
        # summary of it. A captured envelope that has been through a mapper is a
        # recording of the mapper.
        assert captured["video"] == videos[video_id]

        expected = dt.datetime.fromisoformat(
            videos[video_id]["snippet"]["publishedAt"].replace("Z", "+00:00")
        )
        assert posted_at == expected


def test_a_written_row_carries_the_caption_key_the_tagger_reads(
    competitor_with_a_youtube_handle,
):
    """
    04 review WR-07, the supply half. This writer produced no `caption` at all.

    `research/tagging.py::tag_posts` reads `captured_json["caption"]`, and this
    module wrote `{"source", "video", "views"}` -- so every YouTube post reached
    Haiku as `caption: ` and the five-layer answer it guessed was stored as a
    fact. Title plus description is the honest analogue of a caption here: it is
    the text the uploader wrote about the video. It is NOT a transcript and
    nothing claims it is.

    The seeded fixture used by the tagging and digest tests gave its YouTube
    posts a caption this writer never emitted, which is precisely why a green
    suite did not catch it. This assertion is made against the REAL writer so
    the fixture and production now agree for a checkable reason.
    """
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    _ingest(conn, FakeYouTube())

    videos = {item["id"]: item for item in load_fixture("videos_list.json")["items"]}
    rows = conn.execute(
        "SELECT url, captured_json FROM competitor_posts ORDER BY id"
    ).fetchall()
    assert rows

    for url, captured in rows:
        snippet = videos[url.rsplit("=", 1)[-1]]["snippet"]
        caption = captured["caption"]
        assert caption.strip(), "an empty caption defeats tag_posts' own refusal"
        assert snippet["title"] in caption
        assert snippet["description"] in caption
        # The verbatim item is still nested and untouched -- the caption is a
        # derived convenience, not a replacement for what the API said.
        assert captured["video"]["snippet"] == snippet


def test_a_video_with_no_title_or_description_gets_no_caption_key(
    competitor_with_a_youtube_handle,
):
    """
    No text means NO KEY, not an empty string.

    An empty `caption` would satisfy `tag_posts`' `.get("caption", "")` lookup
    and then be filtered by its `.strip()` anyway -- but writing one would claim
    the field had been populated. Absent is the honest record, and it is the
    same rule `views` already follows: only written when it parsed.
    """
    conn, _asset_id, competitor_id = competitor_with_a_youtube_handle

    result = yt.IngestResult()
    yt._write_post(
        conn,
        competitor_id,
        {
            "id": "notext00001",
            "snippet": {"title": "  ", "description": "", "publishedAt": "2026-09-01T00:00:00Z"},
            "statistics": {"viewCount": "12"},
        },
        result,
    )

    captured = conn.execute(
        "SELECT captured_json FROM competitor_posts WHERE url LIKE %s",
        ("%notext00001",),
    ).fetchone()[0]
    assert "caption" not in captured
    assert captured["views"] == 12


def test_view_counts_arrive_as_strings_and_are_coerced_for_the_scorer(
    competitor_with_a_youtube_handle,
):
    """
    `statistics.viewCount` is a JSON STRING. Grounded, and load-bearing.

    `research/scoring.py::read_views` rejects a non-numeric value, so a row
    written straight through would drop out of its own median with reason
    `not_a_number` -- and the partition would then refuse for insufficient
    history, which looks like a data-volume problem rather than a type bug.
    """
    raw = load_fixture("videos_list.json")["items"][0]["statistics"]["viewCount"]
    assert isinstance(raw, str), (
        "the fixture no longer models viewCount as a string; if the live "
        "surface changed, this test's premise moved with it"
    )

    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    _ingest(conn, FakeYouTube())

    for (captured,) in conn.execute(
        "SELECT captured_json FROM competitor_posts ORDER BY id"
    ).fetchall():
        views, reason = read_views(captured)
        assert views is not None, f"04-02's accessor could not read views: {reason}"
        assert views > 0


def test_reingesting_the_same_videos_writes_no_duplicate_rows(
    competitor_with_a_youtube_handle,
):
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    first = _ingest(conn, FakeYouTube())
    second = _ingest(conn, FakeYouTube())

    assert len(first.written_ids) == 3
    assert second.written_ids == []
    assert len(second.skipped_existing) == 3
    assert conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0] == 3


def test_two_concurrent_writers_do_not_poison_a_transaction(
    competitor_with_a_youtube_handle,
):
    """
    04 review WR-05. Genuine concurrency, because nothing weaker catches it.

    `_write_post` used `INSERT ... SELECT ... WHERE NOT EXISTS` and the
    docstring claimed that made a re-run unable "to interleave with itself into
    a duplicate". Under READ COMMITTED that is the textbook check-then-act race:
    two transactions both see no row and both insert. Since migration 008 added
    `uq_competitor_posts_competitor_url` the loser no longer merely duplicates
    -- it raises `UniqueViolation`, which in psycopg poisons the ENTIRE
    transaction, so every subsequent statement in `ingest_youtube_competitors`
    (including the quota `log_event` rows) fails too.

    MUTATION-DRIVEN. The first version of this test pre-inserted a COMMITTED row
    on the same connection and then called `_write_post`. It passed against the
    reverted `WHERE NOT EXISTS` -- the mutation SURVIVED -- because a single
    connection sees its own committed row, so the subquery finds it and both
    forms skip identically. The bug lives entirely in the window where the other
    writer's row exists but is NOT YET VISIBLE, which only a second connection
    holding an open transaction can produce.

    So: writer A inserts inside an uncommitted transaction; writer B then runs
    `_write_post` on a different connection, where A's row is invisible. With
    `ON CONFLICT` B blocks on the index until A commits and then does nothing.
    With `WHERE NOT EXISTS` B's subquery finds nothing, B inserts, and B raises
    `UniqueViolation` when A commits.
    """
    conn, _asset_id, competitor_id = competitor_with_a_youtube_handle
    item = load_fixture("videos_list.json")["items"][0]
    url = yt.video_url(item["id"])

    result = yt.IngestResult()

    with get_conn() as other:
        with other.transaction():
            # Writer A. Uncommitted, so invisible to `conn` under READ
            # COMMITTED -- this is the whole point of using a second connection.
            other.execute(
                "INSERT INTO competitor_posts "
                "(competitor_id, platform, url, captured_json, posted_at) "
                "VALUES (%s, 'youtube', %s, '{}', now())",
                (competitor_id, url),
            )
            assert (
                conn.execute(
                    "SELECT count(*) FROM competitor_posts WHERE url = %s", (url,)
                ).fetchone()[0]
                == 0
            ), "the premise failed: writer A's row is already visible to writer B"

            # Writer B, in a thread because `ON CONFLICT` correctly BLOCKS on
            # the index until A resolves. Running it inline would deadlock the
            # test rather than exercise it.
            error: list[BaseException] = []

            def _writer_b() -> None:
                try:
                    yt._write_post(conn, competitor_id, item, result)
                except BaseException as exc:  # noqa: BLE001 - recorded, re-raised below
                    error.append(exc)

            thread = threading.Thread(target=_writer_b)
            thread.start()
            # Give B time to reach the index and block before A commits.
            time.sleep(1.0)
        # A commits here, releasing B.
        thread.join(timeout=30)

    assert not thread.is_alive(), "writer B never resolved"
    assert not error, f"writer B raised instead of deferring to the index: {error}"

    assert result.written_ids == []
    assert result.skipped_existing == [url]
    assert conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0] == 1

    # The transaction survived. A `UniqueViolation` would have aborted it and
    # this read would raise instead of answering.
    assert conn.execute("SELECT 1").fetchone()[0] == 1


# ---------------------------------------------------------------------------
# Quota: engineered, logged, and refused before it is exhausted
# ---------------------------------------------------------------------------


def test_the_unit_cost_table_matches_the_published_quota_reference():
    """
    The VALUES are pinned, not merely referenced.

    04-01 caught this shape of vacuity by mutation: a test that computes its
    expectation from the constant it is checking pins the comparison operator
    and nothing else.
    """
    assert yt.UNIT_COSTS["channels.list"] == 1
    assert yt.UNIT_COSTS["playlistItems.list"] == 1
    assert yt.UNIT_COSTS["videos.list"] == 1
    assert yt.UNIT_COSTS["search.list"] == 100
    assert yt.DAILY_QUOTA_UNITS == 10000


def test_the_listing_flow_spends_only_one_unit_endpoints_and_logs_each_cost(
    competitor_with_a_youtube_handle,
):
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    result = _ingest(conn, FakeYouTube())

    events = conn.execute(
        "SELECT detail FROM events WHERE category = %s ORDER BY id",
        (yt.QUOTA_EVENT,),
    ).fetchall()
    endpoints = [detail["endpoint"] for (detail,) in events]

    assert endpoints == ["channels.list", "playlistItems.list", "videos.list"]
    assert "search.list" not in endpoints, (
        "search.list costs 100 units against a 10,000/day quota and has no place "
        "in the default flow"
    )

    logged_units = sum(detail["units"] for (detail,) in events)
    assert logged_units == 3
    assert result.units_spent == 3

    # A day's spend is answerable BY QUERY, which is the point of logging it.
    assert events[-1][0]["run_units_spent"] == 3


def test_the_run_budget_refuses_before_it_can_exhaust_the_day(
    competitor_with_a_youtube_handle,
):
    """
    REQ-009's shape applied to a non-monetary quota: refuse, do not drain.

    A run given room for two calls must stop at the third rather than spend it.
    """
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    with pytest.raises(yt.YouTubeQuotaExceeded) as exc:
        _ingest(conn, FakeYouTube(), budget_units=2)

    assert exc.value.scope == "budget"
    assert conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0] == 0


def test_a_quota_refusal_from_the_api_is_not_retried_today(
    competitor_with_a_youtube_handle,
):
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    fake = FakeYouTube(fail_mode="4xx")

    with pytest.raises(yt.YouTubeQuotaExceeded) as exc:
        _ingest(conn, fake)

    assert exc.value.scope == "api"
    assert len(fake.requests) == 1, (
        "the quota refusal was retried; every retry spends units the account "
        "does not have"
    )
    refusals = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'research.youtube_quota_exceeded'"
    ).fetchone()[0]
    assert refusals == 1


@pytest.mark.parametrize("mode", ["timeout", "network_reset"])
def test_a_transport_failure_raises_youtube_unavailable(
    competitor_with_a_youtube_handle, mode
):
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    with pytest.raises(yt.YouTubeUnavailable):
        _ingest(conn, FakeYouTube(fail_mode=mode))


def test_a_dns_failure_raises_youtube_unavailable_and_does_not_kill_the_stage():
    """
    04 review WR-02. `httplib2.ServerNotFoundError` is not an `OSError`.

    Verified against the installed package rather than assumed -- the assertion
    below states the MRO fact the handler depends on, so if a future httplib2
    reparents the class under `OSError` this test says so instead of quietly
    becoming redundant.

    The consequence is the one that matters: httplib2 converts `socket.gaierror`
    into `ServerNotFoundError`, so an ordinary DNS blip -- the single most
    common transient in an unattended 3am job -- escaped `_execute` as
    something `run_ingest` does not catch. `run_ingest` catches only
    `YouTubeUnavailable`, so the "a dead source DEGRADES, it does not kill the
    stage" contract did not hold for the most likely dead-source case: the
    stage failed, `resume_run` broke, and the weekly digest was lost. The
    comment that used to sit on the handler claimed a "broad clause below" that
    did not exist.
    """
    import httplib2

    assert not issubclass(httplib2.ServerNotFoundError, OSError), (
        "the handler lists HttpLib2Error explicitly BECAUSE it is not an "
        "OSError; if that changed, the explicit clause is what to re-examine"
    )
    assert issubclass(httplib2.ServerNotFoundError, httplib2.HttpLib2Error)

    fake = FakeYouTube(dns_failure=True)
    request = (
        yt.build_youtube_client(SENTINEL_KEY, http=fake.as_http())
        .channels()
        .list(part="id", forHandle="@GoogleDevelopers")
    )
    # `_execute` by name, not `request.execute()`. The conversion is what is
    # under test, and calling the SDK method directly would only re-prove that
    # httplib2 raises.
    with pytest.raises(yt.YouTubeUnavailable) as exc:
        yt._execute(request, endpoint="channels.list", key=SENTINEL_KEY)
    assert not isinstance(exc.value, yt.YouTubeQuotaExceeded)
    assert "ServerNotFoundError" in str(exc.value)
    assert SENTINEL_KEY not in str(exc.value), "the key rode out in the refusal"


def test_a_dns_failure_leaves_the_ingest_entry_point_as_youtube_unavailable(
    competitor_with_a_youtube_handle,
):
    """
    The same failure through the real entry point, which is the class boundary
    `run_ingest` depends on.

    `run_ingest` catches `YouTubeUnavailable` and nothing wider, so the whole
    degrade contract rests on `ingest_youtube_competitors` never letting any
    other class out. Exercising `_execute` alone would pass on a version whose
    refusal was re-wrapped somewhere between the two;
    `test_an_unavailable_api_source_degrades_rather_than_killing_the_stage` in
    `tests/test_research_stage.py` holds the other half of the chain.
    """
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    with pytest.raises(yt.YouTubeUnavailable):
        _ingest(conn, FakeYouTube(dns_failure=True))


def test_a_backend_error_raises_youtube_unavailable_and_is_not_a_quota_refusal(
    competitor_with_a_youtube_handle,
):
    """
    A 500 and a 403-quota are different facts and must not collapse into one.

    "Come back later" and "you have no units left today" lead to different
    operator actions, and a caller that catches only `YouTubeQuotaExceeded`
    must not silently swallow an outage.
    """
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    with pytest.raises(yt.YouTubeUnavailable) as exc:
        _ingest(conn, FakeYouTube(backend_error=True))
    assert not isinstance(exc.value, yt.YouTubeQuotaExceeded)


# ---------------------------------------------------------------------------
# The two 200-shaped nothings
# ---------------------------------------------------------------------------


def test_an_empty_channel_writes_no_rows_is_logged_and_does_not_raise(
    competitor_with_a_youtube_handle,
):
    conn, _asset_id, competitor_id = competitor_with_a_youtube_handle
    result = _ingest(conn, FakeYouTube(fail_mode="partial_write"))

    assert result.written_ids == []
    assert result.empty_channels == ["UC_x5XG1OV2P6uZZ5FSM9Ttw"]
    assert conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0] == 0

    logged = conn.execute(
        "SELECT detail FROM events WHERE category = 'research.youtube_empty_channel'"
    ).fetchall()
    assert len(logged) == 1
    assert logged[0][0]["competitor_id"] == competitor_id


def test_an_unresolvable_handle_is_logged_and_skipped_without_reaching_for_search(
    competitor_with_a_youtube_handle,
):
    """
    A handle that matches nothing arrives as HTTP 200 with `items: []`.

    The tempting recovery is `search.list`, which costs 100 units -- a third of
    a day's budget spent guessing at a handle somebody typed wrong. It is not in
    the default flow, and the fake raises rather than serving it, so a
    regression that reintroduces it cannot go green.
    """
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    fake = FakeYouTube(unresolvable=True)
    result = _ingest(conn, fake)

    assert result.written_ids == []
    assert result.unresolved == ["@googledevelopers"]
    assert result.units_spent == 1, "one channels.list call, and nothing else"
    assert not any("/search" in request["uri"] for request in fake.requests)

    logged = conn.execute(
        "SELECT detail FROM events "
        "WHERE category = 'research.youtube_handle_unresolved'"
    ).fetchall()
    assert len(logged) == 1


def test_a_competitor_with_no_youtube_handle_is_skipped_entirely(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('no-yt', 'No YouTube', 'devtools', 'active') RETURNING id"
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO competitors (asset_id, name, platform_handles) VALUES (%s, %s, %s)",
        (asset_id, "TikTok Only", json.dumps([{"platform": "tiktok", "handle": "@x"}])),
    )
    fake = FakeYouTube()
    result = _ingest(conn, fake)

    assert result.written_ids == []
    assert result.units_spent == 0
    assert fake.requests == [], "a competitor with no handle must cost no units"


# ---------------------------------------------------------------------------
# Grounding: the fake cannot invent a shape
# ---------------------------------------------------------------------------


def _key_paths(node, prefix=""):
    out = set()
    if isinstance(node, dict):
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else key
            out.add(path)
            out |= _key_paths(value, path)
    elif isinstance(node, list):
        for item in node:
            out |= _key_paths(item, f"{prefix}[]")
    return out


def test_the_fakes_emitted_keys_are_a_subset_of_the_fixture_keys():
    fake = FakeYouTube()
    emitted = _key_paths(fake.fetch({"handle": "@googledevelopers"})["envelope"])
    documented = _key_paths(load_fixture(CHANNELS_FIXTURE))
    assert emitted <= documented, f"the fake invented: {sorted(emitted - documented)}"


def test_the_grounding_check_would_actually_catch_an_invention():
    """
    The guard on the guard: a subset assertion passes trivially against an
    empty set, so it is fed a field the documented envelope has never carried.
    """
    documented = _key_paths(load_fixture(CHANNELS_FIXTURE))
    invented = _key_paths({"items": [{"engagementScore": 0.9}]})
    assert not invented <= documented


# ---------------------------------------------------------------------------
# THE KEY. Two enforced scans.
# ---------------------------------------------------------------------------


def test_the_api_key_travels_in_a_header_and_never_in_the_request_uri(
    competitor_with_a_youtube_handle,
):
    """
    Structural, not a scrub: the key is not in the URL to begin with.

    MEASURED 2026-09-04, and this is why the module does it this way.
    `build(..., developerKey=...)` puts the key in the query string, and from
    there it lands in three places at once: `HttpError.uri`, therefore
    `repr(HttpError)`, therefore any traceback -- and
    `googleapiclient.discovery` logs "URL being requested: <full uri>" at DEBUG
    ON EVERY CALL, so the happy path leaks it into any log an operator turned
    up to debug a 3am failure.
    """
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    fake = FakeYouTube()
    _ingest(conn, fake)

    assert fake.requests
    for request in fake.requests:
        assert SENTINEL_KEY not in request["uri"]
        assert "key=" not in request["uri"]
        assert request["headers"].get("X-goog-api-key") == SENTINEL_KEY


@pytest.mark.parametrize(
    "label,factory",
    [
        ("happy_path", lambda: FakeYouTube()),
        ("network_error", lambda: FakeYouTube(fail_mode="network_reset")),
        ("timeout", lambda: FakeYouTube(fail_mode="timeout")),
        ("quota_exceeded", lambda: FakeYouTube(fail_mode="4xx")),
        ("backend_error", lambda: FakeYouTube(backend_error=True)),
        ("unresolvable_handle", lambda: FakeYouTube(unresolvable=True)),
    ],
)
def test_the_sentinel_key_never_escapes(
    competitor_with_a_youtube_handle, caplog, label, factory
):
    """
    THE LEAK SCAN. Every path, not just the happy one.

    Captured at ROOT and at DEBUG, because the leak this defends against was
    measured on a third-party logger at DEBUG level, not on ours. Three
    surfaces are checked, because a key escapes through whichever one nobody
    looked at: log records, the exception a caller sees, and the `events` rows
    the forensic trail is made of.
    """
    conn, _asset_id, _competitor_id = competitor_with_a_youtube_handle
    fake = factory()

    with caplog.at_level(logging.DEBUG):
        try:
            _ingest(conn, fake)
        except yt.YouTubeUnavailable as exc:
            rendered = f"{exc!r} {exc}"
            assert SENTINEL_KEY not in rendered, (
                f"[{label}] the key rode out on the exception: {rendered[:300]}"
            )
            cause = exc.__cause__
            assert SENTINEL_KEY not in f"{cause!r}", (
                f"[{label}] the key rode out on the exception's __cause__, which "
                "a traceback prints"
            )

    assert caplog.records, f"[{label}] nothing was logged; the scan proved nothing"
    for record in caplog.records:
        rendered = f"{record.getMessage()} {record.args!r} {record.msg!r}"
        assert SENTINEL_KEY not in rendered, (
            f"[{label}] the key reached a log record from {record.name}: "
            f"{rendered[:300]}"
        )

    details = conn.execute("SELECT detail FROM events").fetchall()
    for (detail,) in details:
        assert SENTINEL_KEY not in json.dumps(detail), (
            f"[{label}] the key reached an events row"
        )


#: A key-bearing query parameter, and a Google API key's own shape. Two patterns
#: rather than one because a re-captured URL and a re-captured response body
#: leak differently.
_KEY_PARAM = re.compile(r"[?&]key=[^&\s\"']+")
_GOOGLE_KEY_SHAPE = re.compile(r"AIza[0-9A-Za-z_\-]{20,}")


def test_no_committed_fixture_carries_an_api_key():
    """
    Scans the REAL directory, so a future unscrubbed re-capture goes red here.

    Deliberately not a scan over a constructed temp tree: that would validate
    today's frozen snapshot and would keep passing forever while a live capture
    committed a credential straight into git history.
    """
    scanned = sorted(p for p in FIXTURE_DIR.rglob("*") if p.is_file())
    assert scanned, f"the fixture scan found no files under {FIXTURE_DIR}"

    for path in scanned:
        text = path.read_text(encoding="utf-8")
        assert not _KEY_PARAM.search(text), f"{path.name} carries a key parameter"
        assert not _GOOGLE_KEY_SHAPE.search(text), f"{path.name} carries a key-shaped value"
        assert SENTINEL_KEY not in text, f"{path.name} carries the leak-scan sentinel"


def test_the_fixture_scan_would_actually_catch_an_unscrubbed_capture(tmp_path):
    """
    The guard on the guard: the patterns are proven to match a real leak shape
    before the directory scan above is trusted to have found nothing.
    """
    leaked = 'GET https://youtube.googleapis.com/youtube/v3/channels?part=id&key=AIzaSyEXAMPLEEXAMPLEEXAMPLEEXAMPLE01'
    assert _KEY_PARAM.search(leaked)
    assert _GOOGLE_KEY_SHAPE.search(leaked)
    assert _GOOGLE_KEY_SHAPE.search(SENTINEL_KEY)


# ---------------------------------------------------------------------------
# The operator gate
# ---------------------------------------------------------------------------


def test_a_missing_key_refuses_fail_closed_and_names_the_setup_step():
    with pytest.raises(yt.YouTubeUnavailable) as exc:
        yt.get_api_key(reader=lambda name: None)
    message = str(exc.value)
    assert yt.API_KEY_ENTRY in message
    assert "ops/store_secret.py" in message


def test_the_key_entry_is_registered_in_the_secrets_tool():
    """
    `--list` must report the machine INCOMPLETE while the key is missing.

    An operator-gated dependency that nothing lists is one nobody knows to
    satisfy; 04-03 made the same argument for `research_proxy_url`.
    """
    from ops.store_secret import KNOWN

    assert yt.API_KEY_ENTRY in KNOWN


def test_the_skip_reason_names_the_secret_that_would_activate_the_live_check():
    """
    The skip reason is a contract. "Skipped for some reason" is not an
    instruction anyone can act on, and a skip must never read as a pass.
    """
    assert yt.API_KEY_ENTRY in yt.NO_KEY_SKIP_REASON
    assert "ops/store_secret.py" in yt.NO_KEY_SKIP_REASON
    assert "UNVERIFIED" in yt.NO_KEY_SKIP_REASON


# ---------------------------------------------------------------------------
# Live (slow): activates on a stored secret, with zero code change
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_live_youtube_channels_round_trip():
    """
    One real `channels.list` round-trip, re-capturing the envelope verbatim.

    SKIPS with an explicit reason while no key is stored, and the reason names
    the exact command that turns this into a live assertion. Nothing about the
    module changes when the key appears.
    """
    key = yt.get_api_key(required=False)
    if key is None:
        pytest.skip(yt.NO_KEY_SKIP_REASON)

    client = yt.build_youtube_client(key)
    envelope = (
        client.channels()
        .list(part="snippet,contentDetails,statistics", forHandle="@googledevelopers")
        .execute()
    )
    assert envelope.get("items"), "the live surface resolved no channel"

    body = json.dumps(envelope, indent=2, ensure_ascii=False) + "\n"
    assert not _KEY_PARAM.search(body)
    assert not _GOOGLE_KEY_SHAPE.search(body), (
        "the live response carries a key-shaped value; scrub before committing"
    )
    pathlib.Path(FIXTURE_DIR / CHANNELS_FIXTURE).write_text(body, encoding="utf-8")
