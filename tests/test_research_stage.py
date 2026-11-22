"""
The research engine as one unattended weekly pipeline.

What these tests are for, in one sentence each
------------------------------------------------
* The four sub-stages run in order on the REAL state machine and produce a real
  digest -- criterion 1's structural proxy asserted at the integration level,
  where the unit suite's fixtures cannot hide a wiring gap.
* A kill between stages resumes without repeating a completed stage or
  duplicating a row -- REQ-014's pattern, applied to a pipeline that spends.
* A missing residential proxy DEGRADES the run loudly instead of killing it or,
  far worse, quietly producing a digest that reads like a quiet week.
* REQ-017's canary exercises every stored selector once per scrape stage, and a
  canary failure takes the SAME heal path a production failure takes.
* The weekly trigger ships DARK, and when enabled drives the real `create_run`
  path -- resume before create.

Why the median grain is asserted HERE as well as in `tests/test_scoring.py`
-----------------------------------------------------------------------------
04-02's blocker was invisible because every fixture in the repo was
single-platform. The unit suite now has a two-platform seed, but the INGEST
seams are what actually decide which platform a row lands on, and those seams
are only wired together in this file. So the end-to-end test drives one
competitor through BOTH a scraped TikTok page and the YouTube API at scales ~30x
apart, and asserts the scores against `competitor_medians` rows per platform. If
the two ingest paths ever start writing the same `platform` value, this is where
it shows up -- as `assert 0.77 == 7.5`, not as a subtly duller digest.
"""

from __future__ import annotations

import ast
import datetime as dt
import json
import math
import pathlib
import re
from decimal import Decimal

import pytest
import yaml

from config import settings
from config.settings import ASSETS_DIR
from db.client import get_conn
from orchestrator import state_machine
from orchestrator.stages import research_stage
from research.instagram_graph import IngestResult as InstagramIngestResult
from orchestrator.stages.research_stage import (
    PIPELINE_TYPE,
    SCRAPE_SKIP_REASON_CODE,
    STAGE_DIGEST,
    STAGE_INGEST,
    STAGE_NAMES,
    STAGE_SCORE,
    STAGE_SCRAPE,
    CanaryOutcome,
    canary_target_for,
    collected_skips,
    run_digest,
    run_ingest,
    run_score,
    run_scrape,
    scrape_jobs_for,
)
from orchestrator.state_machine import (
    PIPELINES,
    STAGE_REGISTRY,
    create_run,
    resume_run,
)
from research import identity, scrape_ingest, selectors, tagging, youtube as yt
from research.creative_center import CreativeCenterUnavailable, SnapshotResult
from research.scrape_ingest import ScrapeJob
from research.selector_heal import HealAttempts, SelectorFix
from research.selectors import seed_default_selectors
from research.youtube import YouTubeUnavailable

from connectors.fakes.fake_youtube import FakeYouTube

PAGES = pathlib.Path(__file__).resolve().parent / "fixtures" / "research" / "pages"

TIKTOK_TEMPLATE = "tiktok-profile"
INSTAGRAM_TEMPLATE = "instagram-post"
FACEBOOK_TEMPLATE = "facebook-page"
TIKTOK_JOB = "scrape-tiktok-profile"
INSTAGRAM_JOB = "scrape-instagram-post"
FACEBOOK_JOB = "scrape-facebook-page"

#: A throwaway key shaped like Google's so the leak scans in
#: `tests/test_youtube.py` have something real to be exercised by if this file's
#: rows ever reach them. Nothing here dials Google.
SENTINEL_KEY = "AIzaSyRESEARCHSTAGE00000000000000000"

#: A proxy URL that is never dialled. Every test in this file that exercises the
#: scrape path injects the launcher, so nothing opens a socket -- the value's
#: only job is to be non-empty, which is what `run_scrape` branches on.
FAKE_PROXY = "http://user:secret@proxy.invalid:8080"

#: REQ-013 clause 1, injected. Two DIFFERENT documentation-range addresses
#: (RFC 5737), because the whole control is a string inequality and a fixture
#: that reused one value would make every scrape test assert a breach.
#:
#: These are REQUIRED, not conveniences: `run_scrape` measures egress behind the
#: proxy branch, and a test passing `proxy_url=FAKE_PROXY` without them dials
#: `proxy.invalid` for real and refuses. That is the control working.
SCRAPER_EGRESS_IP = "203.0.113.9"
PUBLISHER_EGRESS_IP = "198.51.100.4"


def diverging_egress() -> dict:
    """The `run_scrape` kwargs for a MEASURED, divergent egress pair."""
    return {
        "egress_probe": lambda _proxy_url: SCRAPER_EGRESS_IP,
        "publisher_ip_reader": lambda: PUBLISHER_EGRESS_IP,
    }


#: The competitor handle whose TikTok page the fixture describes, and whose
#: YouTube channel the doc-grounded fake answers for.
TIKTOK_HANDLE = "smallformat"

#: `now` for every scored assertion. Pinned rather than `utcnow()` so a window
#: boundary asserts the same thing at every hour of the day. It sits a few days
#: after the newest fixture post on either platform.
NOW = dt.datetime(2026, 9, 6, 12, 0, 0, tzinfo=dt.timezone.utc)


def page(name: str) -> str:
    return (PAGES / name).read_text(encoding="utf-8")


#: Criterion 1's structural proxy, in the form `tests/test_digest.py` defines it.
#: Duplicated as a REGEX rather than imported so a change to the rendered format
#: has to be made in both places deliberately -- the live test below applies the
#: identical rule to live data, and a checker that quietly loosened would loosen
#: for the live case too, which is the one that matters.
CLAIM_LINE = re.compile(r"^ {2}(?P<body>\S.*)$")
REFERENCE = re.compile(r"\[#(?:(?:post|posts|pub):)?[\d,]+\]$")


def assert_every_claim_traces(body: str) -> list[str]:
    """Every indented claim line carries a row reference. Returns the claims."""
    claims = [
        m.group("body")
        for m in (CLAIM_LINE.match(line) for line in body.splitlines())
        if m and not m.group("body").startswith("No ")
    ]
    assert claims, "the digest carried no claims at all"
    for line in claims:
        assert REFERENCE.search(line), f"claim line with no row reference: {line!r}"
    return claims


class RecordingNotifier:
    """A NotificationPort that remembers instead of sending."""

    def __init__(self) -> None:
        self.pages: list[tuple[str, str, dict]] = []

    def page(self, title: str, body: str, **meta) -> None:
        self.pages.append((title, body, meta))

    def request_approval(
        self, text: str, content_item_id: int, *, media_path: str | None = None
    ) -> dict:
        raise AssertionError("research must never ask for an approval")


def fake_launch(pages_by_job: dict[str, list[dict]], recorder: list | None = None):
    """A worker that returns pre-baked pages without a browser or a subprocess."""

    def launch(spec, **kwargs):
        if recorder is not None:
            # `canary` is recorded because it is the ONLY thing that
            # distinguishes a canary fetch from a production one at this seam,
            # and "the canary ran first" is otherwise unassertable: both use the
            # same job name against the same host.
            recorder.append(
                ("launch", spec["job"], bool(spec.get("canary")), tuple(spec["targets"]))
            )
        # T-04-12: EVERY launch, canary or production, must carry the
        # publishing-identity surface the worker's post-run profile scan
        # matches against. Asserted here rather than in one test because the
        # gap was precisely that one of the two spec builders had it and the
        # other did not -- so the check belongs at the seam every launch
        # crosses, not at a call site somebody remembered.
        assert spec.get("publishing_identifiers"), (
            f"a worker spec reached launch() without publishing_identifiers: "
            f"{sorted(spec)}"
        )
        return {
            "job": spec["job"],
            "status": "ok",
            "fetched_at": dt.datetime.now(dt.UTC).isoformat(),
            "results": {"pages": pages_by_job[spec["job"]]},
        }

    return launch


def one_page(url: str, html: str) -> dict:
    return {"url": url, "html": html, "fetched_at": dt.datetime.now(dt.UTC).isoformat()}


def fixed_model(selector: str, kind: str = "css"):
    """A heal model that always proposes one selector, and counts its calls."""

    calls: list[str] = []

    def model_call(prompt: str, schema, *, max_budget_usd, model):
        calls.append(prompt)
        return SelectorFix(
            selector=selector, selector_kind=kind, rationale="the container moved"
        )

    model_call.calls = calls  # type: ignore[attr-defined]
    return model_call


#: One closed-vocabulary combination, every layer a real member of its enum.
#: Pinned as data rather than spelled inline so a vocabulary change breaks this
#: file loudly instead of silently tagging nothing.
ONE_COMBO = {
    "topic_cluster": "craft_technique",
    "viewer_job": "learn_a_skill",
    "hook_type": "question",
    "structure": "step_sequence",
    "packaging": "talking_head",
}


class FakeTagger:
    """
    Answers by IDENTITY, from `posts=`, never by parsing the prompt.

    `tag_posts` hands the batch to the classifier as `posts=` precisely so a
    double can answer by identity, and it rejects an answer whose url it did not
    ask about. A fake that read urls out of the prompt text would agree with a
    `tag_posts` that mislabelled every post -- which is the exact bug the url
    echo exists to catch (04-02).
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, prompt, schema, *, posts, **kwargs):
        urls = tuple(url for url, _caption in posts)
        self.calls.append(urls)
        return {"items": [{"url": url, **ONE_COMBO} for url in urls]}


# ---------------------------------------------------------------------------
# Seeding: ONE competitor on two platforms, at scales 30x apart
# ---------------------------------------------------------------------------


def seed_two_platform_competitor(conn) -> tuple[int, int]:
    """
    One asset, one competitor carrying both a TikTok handle and a YouTube one.

    The YouTube handle is what `connectors/fakes/fake_youtube.py` answers for;
    the TikTok handle is what `tiktok_profile_small_account.html` describes. Both
    ingest paths therefore write rows for the SAME competitor, which is the only
    arrangement in which a pooled median could do its damage.
    """
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('research-stage', 'Research Stage Asset', 'devtools', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    competitor_id = conn.execute(
        "INSERT INTO competitors (asset_id, name, platform_handles) "
        "VALUES (%s, %s, %s) RETURNING id",
        (
            asset_id,
            "Small Format Studio",
            json.dumps(
                [
                    {"platform": "tiktok", "handle": TIKTOK_HANDLE},
                    {"platform": "youtube", "handle": "@googledevelopers"},
                ]
            ),
        ),
    ).fetchone()[0]
    return asset_id, competitor_id


def creative_center_client():
    """
    An `httpx` client wired to the CAPTURED Creative Center envelopes.

    Not a stubbed `snapshot_trends`: the fake's `MockTransport` means the real
    client code -- headers, `Retry-After` parsing, envelope validation, the
    in-band-refusal check -- runs unmodified over bytes that came off the live
    wire on 2026-09-04. A stub would prove the stub works.
    """
    from connectors.fakes.fake_creative_center import FakeCreativeCenter

    return FakeCreativeCenter().client()


# ---------------------------------------------------------------------------
# 1. The whole weekly run
# ---------------------------------------------------------------------------


#: The fixture asset's record on disk, written and removed per test.
#:
#: WHY A FILE AND NOT A MONKEYPATCH, 2026-09-17. The Creative Center tier now
#: resolves its industry from the asset's OWN record via
#: `strategy.directives.research_industry_id_for`, and refuses -- loudly, by
#: name -- when the asset declares none, rather than inheriting the Games
#: default that used to apply to every asset unconditionally. Stubbing the
#: reader would leave the production resolution path untested in the one test
#: that drives the whole weekly run through the real state machine, which is
#: the only place it is exercised end to end.
_FIXTURE_RECORD = ASSETS_DIR / "research-stage.yaml"


@pytest.fixture(autouse=True)
def _fixture_asset_record():
    """
    Every test in this module drives the asset `seed_two_platform_competitor`
    creates, so every test needs its record on disk.
    """
    _FIXTURE_RECORD.write_text(
        yaml.safe_dump({"research_industry_id": 25_000_000_000}),
        encoding="utf-8",
    )
    try:
        yield
    finally:
        if _FIXTURE_RECORD.exists():
            _FIXTURE_RECORD.unlink()


@pytest.fixture()
def wired(clean_b5_tables, monkeypatch):
    """A DB with a two-platform competitor, a spend cap, and the store seeded."""
    conn = clean_b5_tables
    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("1000.00"), 7))
    asset_id, competitor_id = seed_two_platform_competitor(conn)
    seed_default_selectors(conn)
    return conn, asset_id, competitor_id


def drive_run(conn, asset_id, *, monkeypatch, notifier, **stage_kwargs):
    """
    Create a research run and drive it through the REAL state machine.

    The bodies are bound to their fakes with `functools.partial` and installed in
    `STAGE_REGISTRY`, so `resume_run` executes the production functions, in
    production order, with production transitions -- only the outermost seams
    (the HTTP clients, the worker launcher, the classifier) are replaced.
    """
    import functools

    for name, extra in stage_kwargs.items():
        monkeypatch.setitem(
            STAGE_REGISTRY, name, functools.partial(STAGE_REGISTRY[name], **extra)
        )
    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    status = resume_run(conn, run_id, notifier=notifier)
    return run_id, status


def full_run_kwargs(*, notifier, recorder=None, tagger=None):
    """Every seam this pipeline has, resolved to a fake, in one place."""
    launch = fake_launch(
        {
            TIKTOK_JOB: [
                one_page(
                    f"https://www.tiktok.com/@{TIKTOK_HANDLE}",
                    page("tiktok_profile_small_account.html"),
                )
            ]
        },
        recorder,
    )
    fake_yt = FakeYouTube()
    cc_client = creative_center_client()
    return {
        STAGE_INGEST: {
            "snapshot": lambda conn, **kw: research_stage.snapshot_trends(
                conn, client=cc_client, **kw
            ),
            "youtube": lambda conn, **kw: yt.ingest_youtube_competitors(
                conn, api_key=SENTINEL_KEY, http=fake_yt.as_http(), **kw
            ),
            # DEFAULT_TRENDS_TERMS is seeded in production now (2026-09-11),
            # and `snapshot_interest` reads the machine secret store for its
            # egress gate -- on a machine where the operator HAS stored a
            # proxy, defaulted terms would send a live Google request from a
            # unit test. Empty here: the Trends hook has its own tests, and
            # this fixture's job is the four-stage sequence, not corroboration.
            "trends_terms": (),
        },
        STAGE_SCRAPE: {
            "proxy_url": FAKE_PROXY,
            # REQ-013 clause 1 is measured behind the proxy branch, so a seam
            # that supplies a proxy must supply the measurement too. Injected
            # rather than defaulted for the same reason `launch` is: the
            # production leg opens a socket.
            **diverging_egress(),
            "launch": launch,
            "notifier": notifier,
            # The instagram-post template has no competitor target (a post URL
            # cannot be derived from a handle -- T-04-15), so the canary would
            # report `no_target` for it. Supplying one here is what makes the
            # "every template is exercised" clause true in this run.
            "canary_targets": {},
        },
        STAGE_SCORE: {
            # The operator's floor is null and REFUSES (04-02). Three posts per
            # partition is the fixtures' depth; injecting it is the test seam,
            # and `test_the_config_floor_is_still_unset` guards this from going
            # vacuous the day somebody sets the invariant.
            "min_n": 3,
            "classifier": tagger if tagger is not None else FakeTagger(),
            # Pinned to the fixtures' own clock: their YouTube posts (Aug 2026) left
            # the real 90-day window on 2026-11-18 and the scores went NULL.
            "now": NOW,
        },
        STAGE_DIGEST: {"notifier": notifier, "now": NOW},
    }


def test_a_full_weekly_run_completes_all_four_stages_and_delivers_one_digest(
    wired, monkeypatch
):
    conn, asset_id, competitor_id = wired
    notifier = RecordingNotifier()

    run_id, status = drive_run(
        conn,
        asset_id,
        monkeypatch=monkeypatch,
        notifier=notifier,
        **full_run_kwargs(notifier=notifier),
    )

    assert status == "completed", _stage_debug(conn, run_id)
    stages = {
        s["stage_name"]: s["status"] for s in state_machine.load_stages(conn, run_id)
    }
    assert stages == {name: "completed" for name in STAGE_NAMES}

    # Rows from every tier.
    assert conn.execute("SELECT count(*) FROM trend_signals").fetchone()[0] > 0
    platforms = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT platform FROM competitor_posts"
        ).fetchall()
    }
    assert platforms == {"tiktok", "youtube"}, (
        "both ingest tiers must write for the SAME competitor, or the pooled-"
        "median regression below cannot fire"
    )

    # Exactly one digest, persisted and paged once.
    findings = conn.execute(
        "SELECT id, summary FROM research_findings WHERE source_type = 'digest'"
    ).fetchall()
    assert len(findings) == 1
    assert len(notifier.pages) == 1
    title, body, meta = notifier.pages[0]
    assert meta["finding_id"] == findings[0][0]
    assert body == findings[0][1], "the paged text and the persisted text must be one"


def test_the_scores_are_per_platform_at_the_integration_level(wired, monkeypatch):
    """
    Migration 006's grain, asserted where the two ingest seams meet.

    TikTok median 1,000 and YouTube median 30,000 for ONE competitor. Pooled,
    the median of all six posts is 9,750 -- and the 7,500-view TikTok post,
    which is a genuine 7.5x breakout on its own platform, scores 0.77x and
    vanishes from the digest. This asserts the numbers themselves so the failure
    reads as `assert 0.77 == 7.5` rather than as a slightly duller digest.
    """
    conn, asset_id, competitor_id = wired
    notifier = RecordingNotifier()

    drive_run(
        conn,
        asset_id,
        monkeypatch=monkeypatch,
        notifier=notifier,
        **full_run_kwargs(notifier=notifier),
    )

    # The SCORE is asserted first, deliberately. Under a pooled median the
    # medians query raises KeyError('tiktok') -- a true failure, but one that
    # says "a dict key is missing" rather than "a 7.5x breakout was filed as a
    # 0.77x flop". 04-02's mutation 3 reads `assert 0.25 == 3.0` on purpose;
    # this keeps that legibility at the integration level.
    scores = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT url, outlier_score FROM competitor_posts WHERE competitor_id = %s",
            (competitor_id,),
        ).fetchall()
    }
    tiktok_breakout = next(u for u in scores if "7412000000000000203" in u)
    assert scores[tiktok_breakout] == pytest.approx(7.5)
    # And the pooled answer, computed here so the comment above is checkable
    # rather than asserted in prose.
    pooled = 7500 / 9750
    assert pooled == pytest.approx(0.769, abs=1e-3)
    assert scores[tiktok_breakout] != pytest.approx(pooled)

    youtube_best = next(u for u in scores if u.endswith("aQvGIIdgFDM"))
    assert scores[youtube_best] == pytest.approx(3.0)

    # And the denominators themselves, at the grain migration 006 introduced.
    medians = {
        r[0]: (r[1], r[2])
        for r in conn.execute(
            "SELECT platform, median_value, sample_n FROM competitor_medians "
            "WHERE competitor_id = %s",
            (competitor_id,),
        ).fetchall()
    }
    assert medians["tiktok"] == (1000.0, 3)
    assert medians["youtube"] == (30000.0, 3)


def test_every_claim_line_in_the_delivered_digest_traces_to_a_row(wired, monkeypatch):
    """
    Criterion 1's structural proxy, on a digest the PIPELINE produced.

    Same rule the unit suite applies in `tests/test_digest.py`: every indented
    claim line carries a reference token that resolves to a row the model
    actually read. Re-asserted here because the unit test builds its model
    directly, and a wiring bug between the stages could produce a digest whose
    lines are individually well-formed and collectively about nothing.
    """
    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()
    drive_run(
        conn,
        asset_id,
        monkeypatch=monkeypatch,
        notifier=notifier,
        **full_run_kwargs(notifier=notifier),
    )

    _title, body, _meta = notifier.pages[0]
    assert_every_claim_traces(body)


def _stage_debug(conn, run_id) -> str:
    rows = conn.execute(
        "SELECT stage_name, status, error FROM pipeline_stages WHERE run_id = %s "
        "ORDER BY id",
        (run_id,),
    ).fetchall()
    dead = conn.execute(
        "SELECT error_payload FROM dead_letter ORDER BY id DESC LIMIT 3"
    ).fetchall()
    return f"stages={rows} dead_letter={dead}"


# ---------------------------------------------------------------------------
# 2. Crash and resume
# ---------------------------------------------------------------------------


class _SimulatedKill(BaseException):
    """
    A BaseException, deliberately.

    `resume_run` catches `Exception` and turns it into a failed stage with a
    dead letter -- which is a DIFFERENT outcome from a kill. A BaseException
    propagates straight out, leaving the stage row committed as 'running' with
    no completion and no error: exactly the wreckage `taskkill /F` leaves, and
    exactly what the reaper exists to adjudicate. Using a plain Exception here
    would test the failure path while claiming to test the crash path.
    """


def test_a_kill_between_stages_resumes_without_repeating_or_duplicating(
    wired, monkeypatch
):
    import functools

    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()
    seams = full_run_kwargs(notifier=notifier)

    executions: list[str] = []

    def counting(name, body):
        @functools.wraps(body)
        def wrapper(**kwargs):
            executions.append(name)
            return body(**kwargs)

        return wrapper

    for name in STAGE_NAMES:
        monkeypatch.setitem(
            STAGE_REGISTRY,
            name,
            counting(name, functools.partial(STAGE_REGISTRY[name], **seams[name])),
        )

    # -- the kill: the score stage dies mid-body, hard -----------------------
    killed = STAGE_REGISTRY[STAGE_SCORE]

    def kill(**kwargs):
        executions.append(STAGE_SCORE)
        raise _SimulatedKill("power cut mid-scoring")

    monkeypatch.setitem(STAGE_REGISTRY, STAGE_SCORE, kill)

    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    with pytest.raises(_SimulatedKill):
        resume_run(conn, run_id, notifier=notifier)

    stages = {
        s["stage_name"]: s["status"] for s in state_machine.load_stages(conn, run_id)
    }
    assert stages[STAGE_INGEST] == "completed"
    assert stages[STAGE_SCRAPE] == "completed"
    assert stages[STAGE_SCORE] == "running", (
        "a hard kill leaves 'running' wreckage; 'failed' would mean the process "
        "got a chance to clean up and this is not testing a crash"
    )

    trends_after_kill = conn.execute("SELECT count(*) FROM trend_signals").fetchone()[0]
    posts_after_kill = conn.execute(
        "SELECT count(*) FROM competitor_posts"
    ).fetchone()[0]

    # -- the reaper's verdict, which is what makes it claimable again --------
    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted' WHERE run_id = %s "
        "AND status = 'running'",
        (run_id,),
    )

    # -- relaunch ------------------------------------------------------------
    monkeypatch.setitem(STAGE_REGISTRY, STAGE_SCORE, killed)
    status = resume_run(conn, run_id, notifier=notifier)

    assert status == "completed", _stage_debug(conn, run_id)
    assert executions.count(STAGE_INGEST) == 1, (
        "the resume re-ran a COMPLETED stage; every ingest is idempotent so the "
        "row counts would not have noticed, which is why this counts executions"
    )
    assert executions.count(STAGE_SCRAPE) == 1
    assert executions.count(STAGE_SCORE) == 2  # once killed, once completed
    assert executions.count(STAGE_DIGEST) == 1

    # And the counters agree: one clean run's worth of rows, no duplication.
    assert (
        conn.execute("SELECT count(*) FROM trend_signals").fetchone()[0]
        == trends_after_kill
    )
    assert (
        conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0]
        == posts_after_kill
    )
    assert (
        conn.execute(
            "SELECT count(*) FROM research_findings WHERE source_type = 'digest'"
        ).fetchone()[0]
        == 1
    )


# ---------------------------------------------------------------------------
# 3. The scrape degrade
# ---------------------------------------------------------------------------


def test_with_no_proxy_the_scrape_stage_completes_loudly_and_the_digest_says_so(
    wired, monkeypatch
):
    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()
    monkeypatch.setattr(research_stage, "read_proxy_url", lambda: None)

    seams = full_run_kwargs(notifier=notifier)
    seams[STAGE_SCRAPE].pop("proxy_url")

    run_id, status = drive_run(
        conn, asset_id, monkeypatch=monkeypatch, notifier=notifier, **seams
    )

    assert status == "completed", _stage_debug(conn, run_id)

    # The event, for the morning query.
    skipped = conn.execute(
        "SELECT detail FROM events WHERE category = 'research.scrape_skipped'"
    ).fetchall()
    assert len(skipped) == 1
    detail = json.dumps(skipped[0][0])
    assert identity.PROXY_URL_ENTRY in detail
    assert "ops.store_secret" in detail

    # The digest, for the phone. The section whose empty state is most easily
    # misread as a finding says which it is, in its own header.
    _title, body, _meta = notifier.pages[0]
    assert f"SOURCE SKIPPED: scrape ({SCRAPE_SKIP_REASON_CODE})" in body
    assert "COMPETITOR SCRAPE SKIPPED THIS RUN" in body

    # And it still assembled from the tier that needs nothing bought.
    assert conn.execute("SELECT count(*) FROM trend_signals").fetchone()[0] > 0
    assert "TRENDS" in body


def test_the_skip_survives_a_crash_because_it_was_committed_not_remembered(
    wired, monkeypatch
):
    """
    `collected_skips` reads `pipeline_stages.output_json`, not a variable.

    A process killed after the scrape stage and restarted has no memory of the
    skip -- but the digest still has to name it, because a resumed run that
    quietly drops the degrade notice produces the exact artefact this whole
    design exists to prevent.
    """
    conn, asset_id, _competitor_id = wired
    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    stage_id = conn.execute(
        "SELECT id FROM pipeline_stages WHERE run_id = %s AND stage_name = %s",
        (run_id, STAGE_SCRAPE),
    ).fetchone()[0]

    monkeypatch.setattr(research_stage, "read_proxy_url", lambda: None)
    output = run_scrape(run_id, stage_id, conn, asset_id=asset_id, notifier=RecordingNotifier())
    # Claimed first: complete_stage refuses non-'running' stages now (the
    # reaping-race CAS), and production claims before it completes.
    assert state_machine.claim_stage(conn, stage_id)
    state_machine.complete_stage(conn, stage_id, output)

    # A brand-new caller with no memory of the run at all.
    skips = collected_skips(conn, run_id)
    assert [s.source for s in skips] == ["scrape"]
    assert skips[0].reason == SCRAPE_SKIP_REASON_CODE
    assert identity.PROXY_URL_ENTRY in (skips[0].detail or "")


def test_an_unavailable_api_source_degrades_rather_than_killing_the_stage(wired):
    conn, asset_id, _competitor_id = wired
    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    stage_id = conn.execute(
        "SELECT id FROM pipeline_stages WHERE run_id = %s AND stage_name = %s",
        (run_id, STAGE_INGEST),
    ).fetchone()[0]

    def dead_creative_center(conn, **kw):
        raise CreativeCenterUnavailable("the endpoint moved again")

    def no_youtube_key(conn, **kw):
        raise YouTubeUnavailable(
            f"no YouTube API key is stored under {yt.API_KEY_ENTRY!r}"
        )

    # The Instagram seam is injected too, and it is not incidental. This test
    # ran against the REAL ingest from 65b0bce until 2026-09-19 and only stayed
    # offline by luck: the seeded competitor happens to carry no Instagram
    # handle, so the source returned `no_handle` without reaching the network. A
    # different seed would have made a hermetic unit test call a live API.
    def quiet_instagram(conn, asset_id, **kw):
        # The REAL return type, not a dict shaped like its output. The stage
        # calls `.as_output()` on whatever comes back, so a dict double would
        # pass this seam by accident of never being asked -- and then fail the
        # moment the stage did ask, which is exactly what it did.
        return InstagramIngestResult()

    output = run_ingest(
        run_id,
        stage_id,
        conn,
        asset_id=asset_id,
        snapshot=dead_creative_center,
        youtube=no_youtube_key,
        instagram=quiet_instagram,
    )

    # NAMED, not counted. `assert output["sources"] == {}` was true while there
    # were exactly two sources and both were dead; the Instagram ingest made it
    # false without anything being wrong -- the same shape as every other
    # "constant that was right for one and wrong for two" in this repository.
    # What is under test is that a DEAD source contributes nothing and is
    # recorded as unavailable, which stays true however many live ones there
    # are.
    assert "creative_center" not in output["sources"]
    assert "youtube" not in output["sources"]
    skipped = {s["source"] for s in output["skipped_sources"]}
    assert {"creative_center", "youtube"} <= skipped, skipped
    # A SUPERSET, and every other entry still has to be NAMED. Set equality was
    # the right shape when two sources existed and both were dead; this seed
    # also declares no research terms, so `google_trends:research-stage` records
    # its own `NoResearchTermsDeclared` skip -- a refusal working, not a
    # surprise. Requiring a source and a reason on every entry keeps the
    # "recorded rather than swallowed" property without pinning the census.
    for entry in output["skipped_sources"]:
        assert entry["source"], entry
        assert entry["reason"], entry

    categories = [
        r[0]
        for r in conn.execute(
            "SELECT category FROM events WHERE category = 'research.source_unavailable'"
        ).fetchall()
    ]
    assert len(categories) == len(output["skipped_sources"]), (
        "every skipped source must leave an event; a skip recorded only in "
        "output_json is invisible to anything that reads the event trail"
    )
    # The refusal names the secret entry, so the digest line is an instruction.
    youtube_skip = next(
        s for s in output["skipped_sources"] if s["source"] == "youtube"
    )
    assert yt.API_KEY_ENTRY in youtube_skip["detail"]


# ---------------------------------------------------------------------------
# 4. REQ-017's weekly canary
# ---------------------------------------------------------------------------


def test_the_canary_exercises_every_stored_template_even_with_no_queued_target(
    wired,
):
    """
    The instagram-post selector has no competitor to reach it -- ever.

    A post URL cannot be derived from a handle without parsing hrefs out of a
    fetched page, which T-04-15 forbids, so `scrape_jobs_for` queues TikTok jobs
    only. Without a canary that selector would sit in the store for months and
    first execute during an incident. With a configured canary target it is
    exercised every scrape stage.
    """
    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()
    recorder: list = []
    launch = fake_launch(
        {
            TIKTOK_JOB: [one_page("https://www.tiktok.com/@smallformat", page("tiktok_profile_small_account.html"))],
            INSTAGRAM_JOB: [one_page("https://www.instagram.com/p/CANARY/", page("instagram_post_ok.html"))],
            FACEBOOK_JOB: [one_page("https://m.facebook.com/canarypage", page("facebook_page_ok.html"))],
        },
        recorder,
    )

    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    stage_id = _stage_id(conn, run_id, STAGE_SCRAPE)

    output = run_scrape(
        run_id,
        stage_id,
        conn,
        asset_id=asset_id,
        proxy_url=FAKE_PROXY,
        **diverging_egress(),
        launch=launch,
        notifier=notifier,
        canary_targets={
            INSTAGRAM_TEMPLATE: "https://www.instagram.com/p/CANARY/",
            FACEBOOK_TEMPLATE: "https://m.facebook.com/canarypage",
        },
    )

    canary = {c["template_id"]: c["status"] for c in output["canary"]}
    assert canary == {
        TIKTOK_TEMPLATE: "ok",
        INSTAGRAM_TEMPLATE: "ok",
        FACEBOOK_TEMPLATE: "ok",
    }, output["canary"]

    events = [
        r[0]
        for r in conn.execute(
            "SELECT detail FROM events WHERE category = 'research.canary_ok' "
            "ORDER BY id"
        ).fetchall()
    ]
    assert {e["template_id"] for e in events} == {
        TIKTOK_TEMPLATE,
        INSTAGRAM_TEMPLATE,
        FACEBOOK_TEMPLATE,
    }

    # And EVERY canary fetch ran before EVERY production fetch, so a heal the
    # canary performs is already in force for every competitor the sweep visits.
    #
    # Asserted on the canary FLAG rather than on job names, and that distinction
    # is not cosmetic: the obvious version of this test ("the instagram launch
    # comes before the last tiktok launch") PASSES when the two blocks are
    # swapped, because the canary's own tiktok fetch then sits after the
    # production one and the index comparison still holds. Mutation-found.
    flags = [entry[2] for entry in recorder if entry[0] == "launch"]
    assert flags == sorted(flags, reverse=True), (
        f"canary and production fetches are interleaved or reversed: {recorder}"
    )
    assert flags.count(True) == 3 and flags.count(False) == 1


def test_a_template_with_no_target_is_reported_unexercised_never_invented(wired):
    """
    An honest `no_target` beats a hardcoded URL that rots into a weekly false alarm.
    """
    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()
    launch = fake_launch(
        {TIKTOK_JOB: [one_page("https://www.tiktok.com/@smallformat", page("tiktok_profile_small_account.html"))]}
    )

    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    output = run_scrape(
        run_id,
        _stage_id(conn, run_id, STAGE_SCRAPE),
        conn,
        asset_id=asset_id,
        proxy_url=FAKE_PROXY,
        **diverging_egress(),
        launch=launch,
        notifier=notifier,
    )

    canary = {c["template_id"]: (c["status"], c["reason"]) for c in output["canary"]}
    assert canary[INSTAGRAM_TEMPLATE] == ("no_target", "no_canary_target")
    # The Facebook lane is target-less here too: the seeded competitor carries
    # no facebook handle and no canary target is configured, so the honest
    # answer is the same one Instagram gets.
    assert canary[FACEBOOK_TEMPLATE] == ("no_target", "no_canary_target")
    assert canary[TIKTOK_TEMPLATE][0] == "ok"

    details = [
        r[0]
        for r in conn.execute(
            "SELECT detail FROM events WHERE category = 'research.canary_no_target' "
            "ORDER BY id"
        ).fetchall()
    ]
    assert {d["template_id"] for d in details} == {
        INSTAGRAM_TEMPLATE,
        FACEBOOK_TEMPLATE,
    }
    for detail in details:
        assert "first execute during an incident" in detail["detail"]


def test_a_canary_failure_routes_into_the_same_heal_path(wired, monkeypatch):
    """
    Observed at the SEAM: the real `heal_selector` is wrapped and its call
    recorded, so this asserts the canary reaches the production repair path
    rather than a parallel one that happens to produce a similar row.
    """
    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()
    calls: list[str] = []
    real_heal = research_stage.heal_selector

    def wrapped(conn, *, template, **kwargs):
        calls.append(template.template_id)
        return real_heal(conn, template=template, **kwargs)

    monkeypatch.setattr(research_stage, "heal_selector", wrapped)

    launch = fake_launch(
        {
            TIKTOK_JOB: [
                one_page(
                    "https://www.tiktok.com/@smallformat",
                    page("tiktok_profile_selector_drift.html"),
                )
            ]
        }
    )

    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    output = run_scrape(
        run_id,
        _stage_id(conn, run_id, STAGE_SCRAPE),
        conn,
        asset_id=asset_id,
        proxy_url=FAKE_PROXY,
        **diverging_egress(),
        launch=launch,
        notifier=notifier,
        model_call=fixed_model("script#__UNIVERSAL_DATA_V2__"),
    )

    canary = {c["template_id"]: c["status"] for c in output["canary"]}
    assert canary[TIKTOK_TEMPLATE] == "healed"
    assert calls == [TIKTOK_TEMPLATE], (
        "the canary must call the production heal, and the shared HealAttempts "
        "bound must stop the production sweep healing the same template again"
    )

    stored = selectors.load_selector(conn, TIKTOK_TEMPLATE)
    assert stored.selector == "script#__UNIVERSAL_DATA_V2__"
    assert stored.heal_count == 1
    assert conn.execute(
        "SELECT count(*) FROM events WHERE category = 'research.canary_healed'"
    ).fetchone()[0] == 1


def test_the_canary_persists_nothing(wired):
    """
    A canary that ingested would make "is the selector good?" and "did we scrape
    this week?" the same question.
    """
    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()
    launch = fake_launch(
        {
            INSTAGRAM_JOB: [
                one_page("https://www.instagram.com/p/CANARY/", page("instagram_post_ok.html"))
            ]
        }
    )
    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])

    output = run_scrape(
        run_id,
        _stage_id(conn, run_id, STAGE_SCRAPE),
        conn,
        asset_id=asset_id,
        proxy_url=FAKE_PROXY,
        **diverging_egress(),
        launch=launch,
        notifier=notifier,
        jobs=[],  # no production sweep at all
        canary_targets={INSTAGRAM_TEMPLATE: "https://www.instagram.com/p/CANARY/"},
    )

    assert any(c["status"] == "ok" for c in output["canary"])
    assert output["rows_written"] == 0
    assert conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0] == 0


def test_canary_target_resolution_order():
    jobs = [
        ScrapeJob(
            competitor_id=1,
            template_id=TIKTOK_TEMPLATE,
            job=TIKTOK_JOB,
            targets=("https://www.tiktok.com/@fromroster",),
        )
    ]
    assert (
        canary_target_for(TIKTOK_TEMPLATE, jobs=jobs, configured={TIKTOK_TEMPLATE: "https://x"})
        == "https://x"
    )
    assert (
        canary_target_for(TIKTOK_TEMPLATE, jobs=jobs, configured=None)
        == "https://www.tiktok.com/@fromroster"
    )
    assert canary_target_for(INSTAGRAM_TEMPLATE, jobs=jobs, configured=None) is None


def _stage_id(conn, run_id, stage_name) -> int:
    return conn.execute(
        "SELECT id FROM pipeline_stages WHERE run_id = %s AND stage_name = %s",
        (run_id, stage_name),
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# 4b. REQ-013 clause 1, measured -- the control the purchase must ACTIVATE
#
# `check_egress_isolation` was a correct, fail-closed harness with no
# production caller. What enforced clause 1 was `browser_proxy_for`'s refusal,
# which enforces "a proxy is configured", not "the egress diverges". The two
# come apart on exactly the day the control is first needed.
#
# Every test here asserts TWO things, and the second is the one that matters:
# the stage refused, AND no fetch left the machine. A refusal after the first
# page has gone is a report.
# ---------------------------------------------------------------------------


def _scrape_with_egress(wired, notifier, **egress):
    """Run the scrape sub-stage with a recording launcher and injected egress."""
    conn, asset_id, _competitor_id = wired
    launched: list = []

    def launch(spec, **kwargs):
        launched.append(spec)
        raise AssertionError(
            "a worker was launched before REQ-013 clause 1 was established"
        )

    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    output = run_scrape(
        run_id,
        _stage_id(conn, run_id, STAGE_SCRAPE),
        conn,
        asset_id=asset_id,
        proxy_url=FAKE_PROXY,
        launch=launch,
        notifier=notifier,
        **egress,
    )
    return conn, output, launched


def test_a_shared_egress_address_refuses_the_scrape_and_pages(wired):
    """
    Both legs MEASURED and identical: a live REQ-013 breach.

    It pages, because "the pool is routing through the publishing address" is
    not a wait-till-morning fact, and both measured addresses land on the event
    row so a handler can tell this from "we could not measure".

    Mutation-verified: deleting the `check_egress_isolation` call from
    `run_scrape` turns this red -- the launcher is reached and raises.
    """
    notifier = RecordingNotifier()
    conn, output, launched = _scrape_with_egress(
        wired,
        notifier,
        egress_probe=lambda _p: PUBLISHER_EGRESS_IP,
        publisher_ip_reader=lambda: PUBLISHER_EGRESS_IP,
    )

    assert launched == [], "a browser session opened despite a shared egress IP"
    assert output["skipped"] is True
    assert output["rows_written"] == 0
    assert output["skipped_sources"][0]["reason"] == "shared_egress_ip"

    detail = conn.execute(
        "SELECT detail FROM events WHERE category = 'research.scrape_skipped'"
    ).fetchone()[0]
    assert detail["reason"] == "shared_egress_ip"
    assert detail["scraper_ip"] == PUBLISHER_EGRESS_IP
    assert detail["publisher_ip"] == PUBLISHER_EGRESS_IP

    titles = [t for t, _b, _m in notifier.pages]
    assert any("REQ-013 BREACH" in t for t in titles), titles


@pytest.mark.parametrize(
    ("egress", "expected_reason"),
    [
        (
            {
                "egress_probe": lambda _p: (_ for _ in ()).throw(OSError("no route")),
                "publisher_ip_reader": lambda: PUBLISHER_EGRESS_IP,
            },
            "scraper_ip_unreadable",
        ),
        (
            {
                "egress_probe": lambda _p: None,
                "publisher_ip_reader": lambda: PUBLISHER_EGRESS_IP,
            },
            "scraper_ip_unreadable",
        ),
        (
            {
                "egress_probe": lambda _p: SCRAPER_EGRESS_IP,
                "publisher_ip_reader": lambda: None,
            },
            "publisher_ip_unknown",
        ),
    ],
    ids=["probe_raises", "probe_returns_nothing", "publisher_unknown"],
)
def test_an_unmeasurable_egress_refuses_rather_than_assuming_isolation(
    wired, egress, expected_reason
):
    """
    An unreachable proxy is not evidence of isolation, and neither is an unknown
    publisher address. Both refuse, and the UNMEASURED leg stays `None` on the
    event row -- never a zero, never an empty string. A zero reads as a
    measurement and this is the absence of one.
    """
    notifier = RecordingNotifier()
    conn, output, launched = _scrape_with_egress(wired, notifier, **egress)

    assert launched == []
    assert output["skipped"] is True
    assert output["skipped_sources"][0]["reason"] == expected_reason

    detail = conn.execute(
        "SELECT detail FROM events WHERE category = 'research.scrape_skipped'"
    ).fetchone()[0]
    assert detail["reason"] == expected_reason
    assert detail["scraper_ip"] is None, (
        "an unmeasured scraper leg must stay None on the event row"
    )
    if expected_reason == "publisher_ip_unknown":
        assert detail["publisher_ip"] is None

    # It refuses, but it does NOT fail the stage: that would halt the run and
    # cost the operator the three sections that need no scraper (the same
    # trade the missing-purchase skip already makes, for the same reason).
    assert output["jobs"] == 0
    assert notifier.pages == [] or all(
        "REQ-013 BREACH" not in t for t, _b, _m in notifier.pages
    ), "an unmeasured egress is not a measured breach and must not page as one"


def test_a_measured_divergence_records_the_proof_and_lets_the_scrape_run(wired):
    """
    The purchase activates a MEASUREMENT, not merely a permission -- so the
    passing case has to leave evidence too. `proxy_host` only: the proxy URL
    carries the subscription credential and this row is built to be read.
    """
    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()
    launch = fake_launch(
        {
            TIKTOK_JOB: [
                one_page(
                    f"https://www.tiktok.com/@{TIKTOK_HANDLE}",
                    page("tiktok_profile_small_account.html"),
                )
            ]
        }
    )
    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    output = run_scrape(
        run_id,
        _stage_id(conn, run_id, STAGE_SCRAPE),
        conn,
        asset_id=asset_id,
        proxy_url=FAKE_PROXY,
        launch=launch,
        notifier=notifier,
        **diverging_egress(),
    )

    assert output["skipped"] is False
    detail = conn.execute(
        "SELECT detail FROM events WHERE category = 'research.egress_verified'"
    ).fetchone()[0]
    assert detail["scraper_ip"] == SCRAPER_EGRESS_IP
    assert detail["publisher_ip"] == PUBLISHER_EGRESS_IP
    assert detail["proxy_host"] == "proxy.invalid:8080"
    assert "secret" not in json.dumps(detail), (
        "the subscription credential reached an event row"
    )


def test_the_egress_check_is_reached_before_anything_is_seeded_or_fetched(wired):
    """
    ORDER, read off the source, because the behavioural half above can be
    satisfied by luck of exception ordering.

    `seed_default_selectors` writes to the database and `run_selector_canary`
    fetches. Both must sit after the clause-1 measurement inside `run_scrape`.
    """
    source = (
        REPO_ROOT / "orchestrator" / "stages" / "research_stage.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    body = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "run_scrape"
    )
    order = [
        name
        for _l, _c, name in sorted(
            (node.lineno, node.col_offset, getattr(node.func, "id", ""))
            for node in ast.walk(body)
            if isinstance(node, ast.Call)
        )
    ]
    for after in ("seed_default_selectors", "run_selector_canary", "ingest_competitor_posts"):
        assert after in order, f"{after} is not called in run_scrape at all"
        assert order.index("check_egress_isolation") < order.index(after), (
            f"{after} runs before REQ-013 clause 1 is established: {order}"
        )


def test_the_production_egress_seams_are_the_real_ones():
    """
    The defaults must be the LIVE probes, not a placeholder. A wired control
    whose production default is a stub is the same gap this fix closed, one
    layer down.
    """
    import inspect

    from research.egress import probe_egress_ip, publisher_egress_ip

    source = inspect.getsource(run_scrape)
    assert "probe_egress_ip" in source and "publisher_egress_ip" in source
    assert research_stage.probe_egress_ip is probe_egress_ip
    assert research_stage.publisher_egress_ip is publisher_egress_ip


# ---------------------------------------------------------------------------
# 5. The refusal that is NOT a degrade, and the standard failure path
# ---------------------------------------------------------------------------


def test_an_unset_scoring_floor_fails_the_stage_through_the_standard_handler(
    wired, monkeypatch
):
    """
    `ScoringConfigNotSet` propagates: no bespoke error path, no silent skip.

    An unset `competitor_median_min_n` is an operator item with nothing to wait
    for. Swallowing it would render an empty outlier section every week with a
    footnote nobody reads -- which is how a refusal stops being a refusal.
    """
    import functools

    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()
    seams = full_run_kwargs(notifier=notifier)
    seams[STAGE_SCORE].pop("min_n")  # the invariant decides

    # Stage 3 (2026-09-12): competitor_median_min_n is now SET on disk (10), so
    # the refusal can no longer come from the real null key. Force it null via
    # the one reader every getter routes through, so this still tests the
    # unset-floor refusal path rather than an accident of disk state.
    _forced = dict(settings.load_invariants(refresh=True))
    _forced["competitor_median_min_n"] = None
    monkeypatch.setattr(settings, "load_invariants", lambda **_: _forced)

    for name, extra in seams.items():
        monkeypatch.setitem(
            STAGE_REGISTRY, name, functools.partial(STAGE_REGISTRY[name], **extra)
        )
    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    status = resume_run(conn, run_id, notifier=notifier)

    assert status == "failed"
    stages = {
        s["stage_name"]: s["status"] for s in state_machine.load_stages(conn, run_id)
    }
    assert stages[STAGE_SCORE] == "failed"
    assert stages[STAGE_DIGEST] == "pending", "a failure halts the run at the failure"

    dead = conn.execute(
        "SELECT error_payload FROM dead_letter ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert "ScoringConfigNotSet" in dead["error"]
    assert any("Pipeline stage failed" in title for title, _b, _m in notifier.pages)


def test_a_transient_tagging_failure_degrades_the_section_and_still_delivers(
    wired, monkeypatch
):
    """
    The digest survives a bad week at the vendor. 04-VERIFICATION's new finding.

    That verifier ran the phase's live end-to-end test twice: once it passed,
    once it died with `ResultError: Reached maximum budget ($0.1)` out of the
    live Haiku tagging call. `tag_posts` had no `except`, so the error went
    through `run_score`, failed the stage, and `research_digest` never ran --
    the operator got NOTHING, roughly as often as they got a digest. Trends and
    own-performance need no classifier at all and were lost with it.

    This is CR-04's argument for the scrape stage applied to the score stage.
    So the run must COMPLETE, the digest must be DELIVERED, and the degradation
    must be VISIBLE in the one artefact the operator reads -- all three, because
    any two without the third is a worse outcome than failing loudly.
    """
    from orchestrator.agent_stage import StructuredCallFailed
    from research.tagging import TAGGING_SOURCE

    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()

    class DeadVendor:
        def __call__(self, prompt, schema, *, posts, **kwargs):
            raise StructuredCallFailed("Reached maximum budget ($0.1)")

    run_id, status = drive_run(
        conn,
        asset_id,
        monkeypatch=monkeypatch,
        notifier=notifier,
        **full_run_kwargs(notifier=notifier, tagger=DeadVendor()),
    )

    assert status == "completed", _stage_debug(conn, run_id)
    stages = {
        s["stage_name"]: s["status"] for s in state_machine.load_stages(conn, run_id)
    }
    assert stages[STAGE_SCORE] == "completed"
    assert stages[STAGE_DIGEST] == "completed", (
        "the digest is the whole point -- losing it to a transient tagging "
        "error is the defect, not the fallback"
    )

    # Recorded in the stage's own output, which is what survives a crash and a
    # resume, and is where `collected_skips` reads it from.
    score_out = conn.execute(
        "SELECT output_json FROM pipeline_stages "
        "WHERE run_id = %s AND stage_name = %s",
        (run_id, STAGE_SCORE),
    ).fetchone()[0]
    skipped = {s["source"] for s in score_out.get("skipped_sources", [])}
    assert TAGGING_SOURCE in skipped

    # And it reaches the phone. Both places: the run-level SOURCE SKIPPED line
    # and the section header, because a reader scanning only the sections would
    # otherwise read "No tag combination has reached the trust floor" as a
    # finding about the data rather than about the run.
    _title, body, _meta = notifier.pages[-1]
    assert f"SOURCE SKIPPED: {TAGGING_SOURCE}" in body
    assert "RECURRING PATTERNS — TAGGING DID NOT COMPLETE THIS RUN" in body

    # Scoring is a SEPARATE source and must not have been collaterally skipped.
    assert "posts_scored" in score_out


def test_a_tagging_bug_in_our_own_code_still_fails_the_stage(wired, monkeypatch):
    """
    The non-vacuity half of the test above, at the stage boundary.

    If the degradation were written as `except Exception`, a `TypeError` in
    this system's own tagging code would become "the vendor was unavailable
    this week" -- forever, silently, with a plausible SOURCE SKIPPED line
    blaming Anthropic. The run would go green every week while the patterns
    section was permanently dead. Only vendor errors degrade.
    """
    import functools

    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()

    class OurBug:
        def __call__(self, prompt, schema, *, posts, **kwargs):
            raise TypeError("argument of type 'NoneType' is not iterable")

    seams = full_run_kwargs(notifier=notifier, tagger=OurBug())
    for name, extra in seams.items():
        monkeypatch.setitem(
            STAGE_REGISTRY, name, functools.partial(STAGE_REGISTRY[name], **extra)
        )
    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    status = resume_run(conn, run_id, notifier=notifier)

    assert status == "failed"
    stages = {
        s["stage_name"]: s["status"] for s in state_machine.load_stages(conn, run_id)
    }
    assert stages[STAGE_SCORE] == "failed"
    dead = conn.execute(
        "SELECT error_payload FROM dead_letter ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert "TypeError" in dead["error"]


def test_the_operator_has_set_the_scoring_floor():
    """
    UPDATED 2026-09-12 (Stage 3): competitor_median_min_n has been SET (10).

    This used to assert the invariant was still NULL, guarding the refusal test
    above from going vacuous the day an operator set it. That day has come: the
    refusal test now forces the key null itself (via load_invariants), so it no
    longer depends on disk state and cannot go vacuous. The live invariant here
    is that the operator HAS decided a positive integer, so real scoring runs on
    the operator's number rather than a test-injected one. If it reverts to
    null, restore the must-decide guard.
    """
    n = settings.load_invariants(refresh=True).get("competitor_median_min_n")
    assert n is not None, "competitor_median_min_n is null again; restore the guard"
    assert settings.get_competitor_median_min_n() > 0


def test_a_stage_body_exception_uses_the_state_machines_own_failure_path(
    wired, monkeypatch
):
    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()

    def exploding(**kwargs):
        raise RuntimeError("the ingest exploded")

    monkeypatch.setitem(STAGE_REGISTRY, STAGE_INGEST, exploding)
    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    status = resume_run(conn, run_id, notifier=notifier)

    assert status == "failed"
    dead = conn.execute(
        "SELECT error_payload FROM dead_letter ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert dead["error"] == "RuntimeError: the ingest exploded"
    assert dead["stage"] == STAGE_INGEST
    titles = [t for t, _b, _m in notifier.pages]
    assert titles == [f"Pipeline stage failed: {STAGE_INGEST}"]


# ---------------------------------------------------------------------------
# 6. Registration
# ---------------------------------------------------------------------------


def test_the_pipeline_and_every_stage_body_are_registered():
    assert PIPELINES[PIPELINE_TYPE] == STAGE_NAMES
    assert STAGE_REGISTRY[STAGE_INGEST] is run_ingest
    assert STAGE_REGISTRY[STAGE_SCRAPE] is run_scrape
    assert STAGE_REGISTRY[STAGE_SCORE] is run_score
    assert STAGE_REGISTRY[STAGE_DIGEST] is run_digest


def test_the_stage_names_are_prefixed_so_a_later_pipeline_cannot_shadow_them():
    """
    `STAGE_REGISTRY` is one flat namespace. `ingest`, `score` and `digest` are
    exactly the words Phase 5 and Phase 6 will reach for, and a collision would
    not raise -- the later import would simply overwrite this one and research
    runs would execute somebody else's body with no error anywhere.
    """
    assert all(name.startswith("research_") for name in STAGE_NAMES)
    others = {
        stage
        for pipeline, stages in PIPELINES.items()
        if pipeline != PIPELINE_TYPE
        for stage in stages
    }
    assert not (set(STAGE_NAMES) & others)


# ---------------------------------------------------------------------------
# 7. The weekly trigger, which ships DARK
# ---------------------------------------------------------------------------


def test_the_research_trigger_is_off_by_default_and_absent_reads_as_off(monkeypatch):
    """
    T-04-24. The switch is a config edit, made once and visibly.

    Both halves matter and they fail in different directions: `false` in the
    file is the shipped state, and an ABSENT key must read as off too -- a
    missing key that switched an unattended, spending, third-party-touching,
    operator-paging cadence on would be the inversion `spend_cap_usd` refuses to
    make, wearing different clothes.
    """
    from orchestrator.scheduler import build_scheduler

    # ABSENT AND NULL READ AS OFF -- injected, because the operator armed
    # research and this used to assert the shipped `false` was still on disk.
    # Whether the cadence is on is the operator's decision; that silence cannot
    # turn it on is the property T-04-24 is actually about, and it is the one
    # that would be an inversion of `spend_cap_usd`'s posture if it broke.
    for quiet in ({}, {"research_trigger_enabled": None}):
        monkeypatch.setattr(settings, "_cache", dict(quiet))
        assert settings.research_trigger_enabled() is False

    settings.load_invariants(refresh=True)
    assert isinstance(settings.research_trigger_enabled(), bool)

    # `register_research=False` EXPLICITLY. Leaving it to the default made this
    # a test of the operator's current setting as much as of the gate, and on
    # the day the setting changed the gate's test went red while the gate was
    # fine.
    dark = {
        j.id
        for j in build_scheduler(
            register_ops=False, register_research=False
        ).get_jobs()
    }
    assert "trigger:research" not in dark

    lit = {
        j.id
        for j in build_scheduler(register_ops=False, register_research=True).get_jobs()
    }
    assert "trigger:research" in lit

    monkeypatch.setattr(settings, "load_invariants", lambda **kw: {})
    assert settings.research_trigger_enabled() is False


def test_the_registered_trigger_carries_the_documented_weekly_cadence():
    from orchestrator.scheduler import build_scheduler

    job = next(
        j
        for j in build_scheduler(
            register_ops=False, register_tracer=False, register_reaper=False,
            register_research=True,
        ).get_jobs()
        if j.id == "trigger:research"
    )
    fields = {f.name: str(f) for f in job.trigger.fields}
    assert fields["day_of_week"] == research_stage.RESEARCH_DAY_OF_WEEK
    assert fields["hour"] == str(research_stage.RESEARCH_HOUR)
    assert fields["minute"] == str(research_stage.RESEARCH_MINUTE)
    # The cadence lives beside the stage, not beside the scheduler: two copies
    # of a schedule disagree eventually, and the wrong one is the one nobody
    # reads. Asserted by IDENTITY with the stage module's constants above.


def test_the_scheduled_job_body_creates_a_real_research_run(wired, monkeypatch):
    """
    WIRING, not naming. The 03-05 lesson: a module tested in isolation and one
    wired into production look identical in a green suite. So this drives the
    REGISTERED CALLABLE against a test database and asserts a `pipeline_runs`
    row of type 'research' appeared through the same `create_run` path every
    other pipeline uses -- rather than asserting that a job with the right id
    exists.
    """
    from orchestrator.main import trigger_research_pipeline
    from orchestrator.scheduler import build_scheduler

    conn, asset_id, _competitor_id = wired
    job = next(
        j
        for j in build_scheduler(
            register_ops=False, register_tracer=False, register_reaper=False,
            register_research=True,
        ).get_jobs()
        if j.id == "trigger:research"
    )
    assert job.func is trigger_research_pipeline

    notifier = RecordingNotifier()
    monkeypatch.setattr(research_stage, "read_proxy_url", lambda: None)
    _install_seams(monkeypatch, full_run_kwargs(notifier=notifier), skip_scrape=True)
    monkeypatch.setattr(
        "orchestrator.main.get_conn", lambda *a, **kw: _BorrowedConn(conn)
    )

    statuses = job.func(notifier=notifier)

    assert statuses == {"research-stage": "completed"}
    runs = conn.execute(
        "SELECT pipeline_type, asset_id, status FROM pipeline_runs"
    ).fetchall()
    assert runs == [("research", asset_id, "completed")]
    stages = [
        r[0]
        for r in conn.execute(
            "SELECT stage_name FROM pipeline_stages ORDER BY id"
        ).fetchall()
    ]
    assert stages == STAGE_NAMES


def test_the_job_resumes_an_incomplete_run_before_creating_a_new_one(
    wired, monkeypatch
):
    """
    Resume-before-create, asserted on the ROW, not on the code.

    A weekly cadence makes this concrete: a run interrupted by a Windows Update
    reboot on Monday is still owed its scrape, scoring and digest. A trigger
    that created a fresh run would abandon that work while looking like success,
    and would do it again every Monday.
    """
    conn, asset_id, _competitor_id = wired
    notifier = RecordingNotifier()

    existing = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])
    conn.execute(
        "UPDATE pipeline_runs SET status = 'interrupted' WHERE id = %s", (existing,)
    )

    monkeypatch.setattr(research_stage, "read_proxy_url", lambda: None)
    _install_seams(monkeypatch, full_run_kwargs(notifier=notifier), skip_scrape=True)
    monkeypatch.setattr(
        "orchestrator.main.get_conn", lambda *a, **kw: _BorrowedConn(conn)
    )

    from orchestrator.main import trigger_research_pipeline

    statuses = trigger_research_pipeline(notifier=notifier)

    assert statuses == {"research-stage": "completed"}
    run_ids = [r[0] for r in conn.execute("SELECT id FROM pipeline_runs").fetchall()]
    assert run_ids == [existing], (
        "the trigger created a SECOND run instead of resuming the interrupted "
        "one; the first would then sit interrupted forever, re-abandoned weekly"
    )


def _install_seams(monkeypatch, seams, *, skip_scrape=False):
    import functools

    for name, extra in seams.items():
        if skip_scrape and name == STAGE_SCRAPE:
            extra = {k: v for k, v in extra.items() if k != "proxy_url"}
        monkeypatch.setitem(
            STAGE_REGISTRY, name, functools.partial(STAGE_REGISTRY[name], **extra)
        )


class _BorrowedConn:
    """
    Hands `orchestrator.main` the test's own connection and refuses to close it.

    `trigger_research_pipeline` owns its connection via `with get_conn()`, which
    is correct in production and would roll the test's transaction back here.
    Borrowing rather than stubbing the whole function keeps the REAL trigger
    body under test -- the connection is the only thing replaced.
    """

    def __init__(self, conn):
        self._conn = conn

    def __enter__(self):
        return self._conn

    def __exit__(self, *exc):
        return False


def test_scrape_jobs_are_built_from_the_roster_and_only_for_tiktok(wired):
    """A YouTube handle queues nothing (API-tier), and a competitor with no
    facebook entry queues no facebook job -- absence stays a fact."""
    conn, asset_id, competitor_id = wired
    jobs = scrape_jobs_for(conn, asset_id)
    assert [(j.competitor_id, j.template_id, j.job) for j in jobs] == [
        (competitor_id, TIKTOK_TEMPLATE, TIKTOK_JOB)
    ]
    assert jobs[0].targets == (TIKTOK_HANDLE,)


def test_a_facebook_handle_queues_a_facebook_page_job(wired):
    """
    The lane the first asset actually needs: its research says Facebook is
    where this niche lives (`config/assets/ginrummysuper.yaml`), and until
    2026-09-11 `scrape_jobs_for` could not queue a job there at all -- the
    competitor lane was structurally blind on the publishing platform.
    """
    conn, asset_id, _competitor_id = wired
    fb_competitor = conn.execute(
        "INSERT INTO competitors (asset_id, name, platform_handles) "
        "VALUES (%s, %s, %s) RETURNING id",
        (
            asset_id,
            "Rival Rummy Publisher",
            json.dumps(
                [
                    {"platform": "facebook", "handle": "GinRummyPlus"},
                    # A facebook.com/... fragment is NOT a bare handle; the
                    # worker's target validation refuses it as a non-https
                    # URL. Recorded here so the seeding contract is pinned:
                    # bare page names only.
                ]
            ),
        ),
    ).fetchone()[0]

    jobs = scrape_jobs_for(conn, asset_id)
    fb_jobs = [j for j in jobs if j.template_id == FACEBOOK_TEMPLATE]
    assert [(j.competitor_id, j.job, j.targets) for j in fb_jobs] == [
        (fb_competitor, FACEBOOK_JOB, ("GinRummyPlus",))
    ]
    # And the TikTok lane is untouched by the addition.
    assert [j.template_id for j in jobs if j.competitor_id != fb_competitor] == [
        TIKTOK_TEMPLATE
    ]


# ---------------------------------------------------------------------------
# 8. The skip-reason inventory: "deferred, not forgotten", machine-checked
# ---------------------------------------------------------------------------
#
# Three checks in this phase cannot run because an operator has not bought or
# created something. Every one of them SKIPS with a reason rather than passing,
# and that is the whole basis on which criterion 3 is recorded PARTIAL and
# REQ-013 / REQ-017 are left unchecked.
#
# The failure mode this section closes is not a skip that fails. It is a skip
# that QUIETLY STOPS BEING A SKIP -- somebody renames the reason constant, or
# replaces `pytest.skip(...)` with a `return`, and a check nobody can run starts
# reporting green in a suite of 1,900 dots. Nothing else in the repo notices.
#
# So the inventory is bound to the SOURCE by AST rather than to a copy of the
# strings: each named test must still contain a `pytest.skip()` whose argument
# is the named constant, and each constant must still read as an instruction
# that cannot be mistaken for a pass.

#: (module, test function, gate secret entry, module holding the reason, name).
#: A table rather than a scan, because the point is to enumerate what is OWED --
#: a pattern match would silently shrink if a test were deleted.
OPERATOR_GATED = (
    (
        "tests/test_research_identity.py",
        "test_live_egress_divergence_through_the_configured_proxy",
        "research_proxy_url",
        "research.identity",
        "NO_PROXY_SKIP_REASON",
    ),
    (
        "tests/test_scrape_ingest.py",
        "test_a_live_scrape_through_the_real_worker_and_a_configured_proxy",
        "research_proxy_url",
        "research.identity",
        "NO_PROXY_SKIP_REASON",
    ),
)

#: Rows that have LEFT `OPERATOR_GATED` because the operator supplied the
#: secret and the live check was run. Kept rather than deleted, for the reason
#: the section header gives about the gated list itself: the point is to
#: enumerate what is owed, and "this was owed and has been paid" is a different
#: state from "this was never owed at all".
#:
#: Each row still carries an obligation -- the secret must still be stored, and
#: the check must still be runnable -- so a key withdrawn later surfaces here
#: rather than turning a verified claim quietly back into an unverified one.
VERIFIED_SINCE: tuple[tuple[str, str, str, str], ...] = (
    (
        "tests/test_youtube.py",
        "test_live_youtube_channels_round_trip",
        "youtube_api_key",
        "2026-09-19: the operator had stored `youtube_api_key`, the ledger "
        "fired as designed, and the live round trip was run with `-m slow` and "
        "PASSED. The YouTube half of criterion 3 is no longer unverified. The "
        "PROXY rows above are untouched and still owed.",
    ),
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def _skip_constants_in(path: pathlib.Path, func_name: str) -> list[str]:
    """
    The names passed to `pytest.skip(...)` inside one test function.

    AST, not a substring search: `pytest.skip(NO_PROXY_SKIP_REASON)` sitting in
    a docstring, a comment or a neighbouring function would satisfy a grep and
    prove nothing about the function that is supposed to skip.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    target = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == func_name
        ),
        None,
    )
    assert target is not None, f"{func_name} has vanished from {path.name}"

    names: list[str] = []
    for node in ast.walk(target):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_skip = (isinstance(func, ast.Attribute) and func.attr == "skip") or (
            isinstance(func, ast.Name) and func.id == "skip"
        )
        if not is_skip or not node.args:
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Name):
            names.append(arg.id)
        elif isinstance(arg, ast.Attribute):
            names.append(arg.attr)
    return names


@pytest.mark.parametrize(
    "rel_path,func_name,entry,module_name,constant",
    OPERATOR_GATED,
    ids=[row[1] for row in OPERATOR_GATED],
)
def test_every_operator_gated_check_still_skips_with_its_named_reason(
    rel_path, func_name, entry, module_name, constant
):
    import importlib

    from ops.secrets import get_secret

    path = REPO_ROOT / rel_path
    assert path.is_file(), f"{rel_path} has been deleted; the check is now unowned"

    # 1. The skip is still there, and still keyed off the named constant.
    assert constant in _skip_constants_in(path, func_name), (
        f"{func_name} no longer skips with {constant}. A gated check that stops "
        f"skipping starts reporting green for something nobody can run."
    )

    # 2. The reason is still an INSTRUCTION, not a shrug.
    reason = getattr(importlib.import_module(module_name), constant)
    assert isinstance(reason, str) and reason.strip()
    assert entry in reason, "the reason must name the secret that activates it"
    assert "store_secret" in reason, "the reason must name the command"
    assert "UNVERIFIED" in reason.upper(), (
        "the reason must say plainly that nothing has been verified -- a skip "
        "that reads like a pass is worse than a failure"
    )

    # 3. And the live state: still gated, or has the purchase happened?
    if get_secret(entry):
        pytest.fail(
            f"{entry!r} IS NOW STORED, so {func_name} is no longer skipping. Run "
            f"it with `-m slow`, then move this row out of OPERATOR_GATED and "
            f"revisit the phase's PARTIAL verdicts. This failure is the ledger "
            f"working, not a bug."
        )


@pytest.mark.parametrize(
    "rel_path,func_name,entry,note",
    VERIFIED_SINCE,
    ids=[row[1] for row in VERIFIED_SINCE],
)
def test_every_verified_check_still_has_the_secret_it_was_verified_with(
    rel_path, func_name, entry, note
):
    """
    A check that LEFT the gated list keeps an obligation of its own.

    The gated ledger's failure mode is a skip that quietly stops being a skip.
    This one is the mirror image: a live check recorded as VERIFIED whose
    credential has since been withdrawn or rotated away. It would go back to
    skipping -- silently, because a skip is not a failure -- and the verdict it
    was moved out of the gated list to support would still read as proven.

    So the row asserts the two things that made the move legitimate: the test
    still exists, and the secret is still stored. It deliberately does NOT run
    the live check; that costs an API call on every suite run, and the point
    here is the ledger's integrity rather than a re-verification.
    """
    from ops.secrets import get_secret

    path = REPO_ROOT / rel_path
    assert path.is_file(), f"{rel_path} has been deleted; the check is now unowned"
    assert note.strip(), "a verified row must say when and what was proven"
    assert get_secret(entry), (
        f"{entry!r} is no longer stored, so {func_name} has gone back to "
        f"skipping and the verdict this row supports is unverified again. "
        f"Either restore the secret or move this row back into OPERATOR_GATED. "
        f"Note on record: {note}"
    )


def test_the_skip_inventory_would_actually_catch_a_removed_skip(tmp_path):
    """
    Guard on the guard, 04-01's discipline: the detector is shown to FIRE before
    it is trusted to have found nothing.
    """
    good = tmp_path / "good.py"
    good.write_text(
        "import pytest\n"
        "def test_x():\n"
        "    if not key:\n"
        "        pytest.skip(NO_PROXY_SKIP_REASON)\n",
        encoding="utf-8",
    )
    assert _skip_constants_in(good, "test_x") == ["NO_PROXY_SKIP_REASON"]

    silent = tmp_path / "silent.py"
    silent.write_text(
        "import pytest\n"
        "def test_x():\n"
        "    if not key:\n"
        "        return  # pytest.skip(NO_PROXY_SKIP_REASON)\n",
        encoding="utf-8",
    )
    assert _skip_constants_in(silent, "test_x") == []

    renamed = tmp_path / "renamed.py"
    renamed.write_text(
        "import pytest\ndef test_x():\n    pytest.skip(SOME_OTHER_REASON)\n",
        encoding="utf-8",
    )
    assert _skip_constants_in(renamed, "test_x") == ["SOME_OTHER_REASON"]


def test_the_proxy_gates_two_checks_and_one_secret_activates_both():
    """
    One purchase, one grep. Both proxy-gated checks key off the SAME constant,
    which is what makes "what does the proxy unblock?" answerable.
    """
    proxy_rows = [row for row in OPERATOR_GATED if row[2] == "research_proxy_url"]
    assert len(proxy_rows) == 2
    assert {row[4] for row in proxy_rows} == {"NO_PROXY_SKIP_REASON"}
    assert identity.PROXY_URL_ENTRY == "research_proxy_url"


def test_the_operator_gated_secrets_are_registered_so_list_reports_them():
    """
    `ops/store_secret.py --list` is where an operator finds out what is missing.
    A gated check whose secret is not in KNOWN is deferred work with no surface.
    """
    from ops.store_secret import KNOWN

    for _p, _f, entry, _m, _c in OPERATOR_GATED:
        assert entry in KNOWN, f"{entry} is gated but absent from --list"


# ---------------------------------------------------------------------------
# 9. The live weekly run
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_live_the_weekly_research_run_end_to_end(clean_b5_tables, monkeypatch):
    """
    One research pipeline run with the PRODUCTION seams, on the real machine.

    What is LIVE here and what is not IS the test, so both are asserted rather
    than described:

      ingest / Creative Center  LIVE. A real anonymous HTTPS fetch of the
                                endpoint 04-01 discovered. No key, no proxy.
      ingest / YouTube          PRODUCTION path, degrading: no API key is
                                stored, so it refuses fail-closed and the run
                                records the source unavailable.
      scrape                    PRODUCTION `read_proxy_url()`, degrading: no
                                residential proxy, so the sub-stage COMPLETES
                                with `research.scrape_skipped`.
      score / tagging           LIVE Haiku through the REAL `_default_classifier`
                                -- its first live execution anywhere (04-02
                                shipped it exercised only structurally and said
                                so). One bounded batch, ledger asserted.
      digest                    PRODUCTION `deliver_digest`, to a RECORDING port
                                rather than Telegram. Deliberate, and notify's
                                own docstring is the argument: a suite that
                                pages a real phone on every run gets muted, and
                                a muted alert channel is a broken one that
                                passes all its tests.

    The competitor tier is FIXTURE-SEEDED through the production extract ->
    validate -> persist path, because the only live route to competitor rows is
    the scraper and the scraper needs the unpurchased proxy. Those rows are
    `[M]`; the trend rows are `[V]`. The digest built over them is a real
    digest either way, which is what the traceability assertion checks.
    """
    conn = clean_b5_tables
    asset_id, competitor_id = seed_two_platform_competitor(conn)
    seed_default_selectors(conn)
    notifier = RecordingNotifier()

    # -- competitor rows, through the production extract -> persist path -----
    template = selectors.TEMPLATES[TIKTOK_TEMPLATE]
    stored = selectors.load_selector(conn, TIKTOK_TEMPLATE)
    outcome = selectors.extract(
        page("tiktok_profile_small_account.html"),
        stored.selector,
        stored.selector_kind,
        template=template,
    )
    rows = scrape_ingest.validated_rows(outcome, template_id=TIKTOK_TEMPLATE)
    assert (
        scrape_ingest.persist_posts(
            conn, competitor_id=competitor_id, platform="tiktok", rows=rows
        )
        == 3
    )

    run_id = create_run(conn, asset_id, PIPELINE_TYPE, PIPELINES[PIPELINE_TYPE])

    # -- 1. ingest: Creative Center LIVE, YouTube degrading -------------------
    ingest_out = run_ingest(
        run_id, _stage_id(conn, run_id, STAGE_INGEST), conn, asset_id=asset_id
    )
    assert state_machine.claim_stage(conn, _stage_id(conn, run_id, STAGE_INGEST))
    state_machine.complete_stage(conn, _stage_id(conn, run_id, STAGE_INGEST), ingest_out)

    live_trends = conn.execute("SELECT count(*) FROM trend_signals").fetchone()[0]
    creative_center_ran = "creative_center" in ingest_out["sources"]
    assert creative_center_ran or any(
        # `startswith`, because a refusal that names WHICH asset declared no
        # industry is recorded as `creative_center:<slug>` -- the same shape
        # `google_trends:<slug>` has used since 2026-09-16.
        str(s["source"]).startswith("creative_center")
        for s in ingest_out.get("skipped_sources", [])
    ), "Creative Center neither answered nor recorded why not"
    assert "youtube" not in ingest_out["sources"] or live_trends >= 0

    # -- 2. scrape: no proxy, so this must COMPLETE and say so ----------------
    scrape_out = run_scrape(
        run_id,
        _stage_id(conn, run_id, STAGE_SCRAPE),
        conn,
        asset_id=asset_id,
        notifier=notifier,
    )
    assert state_machine.claim_stage(conn, _stage_id(conn, run_id, STAGE_SCRAPE))
    state_machine.complete_stage(conn, _stage_id(conn, run_id, STAGE_SCRAPE), scrape_out)
    if scrape_out["skipped"]:
        assert scrape_out["skipped_sources"][0]["reason"] == SCRAPE_SKIP_REASON_CODE

    # -- 3. score: the REAL classifier, bounded -------------------------------
    #
    # COUNTED FROM THE DATABASE, NOT HARD-CODED. This asserted `posts_tagged ==
    # 3` and `tagging_calls == 1`, which were the right numbers on the day it
    # was written: three untagged competitor posts existed, and three fit in one
    # batch of `BATCH_SIZE` (8).
    #
    # Both numbers come from LIVE API responses, so neither was ever a property
    # of the code. Once the Instagram ingest started populating
    # `competitor_posts` (65b0bce) the same run had 53 posts to tag, which is
    # seven batches -- and the test failed while the stage did exactly what it
    # is supposed to do. The relationships below hold whatever the live sources
    # return today.
    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("5.00"), 7))
    ledger_before = conn.execute("SELECT count(*) FROM cost_ledger").fetchone()[0]

    score_out = run_score(
        run_id, _stage_id(conn, run_id, STAGE_SCORE), conn, asset_id=asset_id, min_n=3
    )
    assert state_machine.claim_stage(conn, _stage_id(conn, run_id, STAGE_SCORE))
    state_machine.complete_stage(conn, _stage_id(conn, run_id, STAGE_SCORE), score_out)

    # HOW MANY POSTS EXIST IS NOT A PROPERTY OF THE CODE, so nothing here
    # asserts a count. It asserted `posts_tagged == 3` and `tagging_calls == 1`,
    # which were the right numbers the day it was written -- three untagged
    # competitor posts, and three fit in one batch of `BATCH_SIZE` (8). Both
    # came from live API responses. Once the Instagram ingest started populating
    # `competitor_posts` (65b0bce) the same run had 53 to tag, which is seven
    # batches, and the test failed while the stage did exactly its job.
    #
    # A count measured from the database here is no better, and the attempt to
    # do that is worth recording: `tags_json IS NULL` looks like the tagger's
    # selection and is not it. The tagger selects
    # `jsonb_typeof(p.tags_json) <> 'object'` inside a posted_at window, so a
    # test-side count either re-implements the query -- and then asserts its own
    # copy of it -- or silently measures a different set, which is what happened
    # (0 by one predicate, 53 by the other, in the same run).
    #
    # What IS a property of the code is the relationship between the numbers the
    # stage reports and the money it spent.
    tagged = score_out["posts_tagged"]
    calls = score_out["tagging_calls"]

    # BATCHED, and the arithmetic says by how much. "One bounded batch, not a
    # call per post" was the original claim; with a batch size it is a formula,
    # and the formula is what stops a regression to per-post calls passing here.
    # It also covers the quiet week: nothing to tag is zero calls, and a stage
    # that called a model with nothing to classify would be spending on an empty
    # prompt.
    expected_calls = math.ceil(tagged / tagging.BATCH_SIZE)
    assert calls == expected_calls, (
        f"{tagged} posts at BATCH_SIZE={tagging.BATCH_SIZE} is "
        f"{expected_calls} call(s), got {calls}"
    )
    assert (
        conn.execute("SELECT count(*) FROM cost_ledger").fetchone()[0]
        == ledger_before + calls
    ), "REQ-009: exactly one ledger row per model call, no more and no fewer"
    role, provider, category, amount = conn.execute(
        "SELECT agent_role, provider, category, amount_usd FROM cost_ledger "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert (role, provider, category) == ("researcher", "anthropic", "llm")
    assert amount > 0

    # -- 4. digest ------------------------------------------------------------
    digest_out = run_digest(
        run_id,
        _stage_id(conn, run_id, STAGE_DIGEST),
        conn,
        asset_id=asset_id,
        notifier=notifier,
    )
    assert state_machine.claim_stage(conn, _stage_id(conn, run_id, STAGE_DIGEST))
    state_machine.complete_stage(conn, _stage_id(conn, run_id, STAGE_DIGEST), digest_out)
    assert state_machine.sync_run_status(conn, run_id) == "completed"

    # The live digest passes the SAME traceability rule the unit suite applies.
    # Live data must not weaken criterion 1's proxy.
    _title, body, _meta = notifier.pages[-1]
    assert_every_claim_traces(body)

    # And every degraded source is NAMED in it. This is the assertion that makes
    # the run honest rather than merely green.
    for skipped in digest_out["skipped_sources"]:
        assert f"SOURCE SKIPPED: {skipped['source']}" in body

    print(
        "\n[04-06 live run] "
        f"creative_center={'LIVE' if creative_center_ran else 'DEGRADED'} "
        f"trend_rows={live_trends} "
        f"youtube={'LIVE' if 'youtube' in ingest_out['sources'] else 'DEGRADED'} "
        f"scrape={'SKIPPED' if scrape_out['skipped'] else 'LIVE'} "
        f"tagging=LIVE calls={score_out['tagging_calls']} spend={amount} "
        f"outliers={digest_out['outliers']} finding_id={digest_out['finding_id']}"
    )
