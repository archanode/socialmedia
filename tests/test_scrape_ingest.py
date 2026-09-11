"""
The seam: worker fetches, orchestrator decides.

Why the call ORDER is asserted rather than the end state
---------------------------------------------------------
03-05's lesson, in that plan's own words: "a module tested in isolation looks
identical to a wired one in a green suite". An assembly that was built but never
called was nearly shipped, and the tests were green throughout because every
piece worked when called directly.

So the tests here wrap the REAL functions and record the sequence. The claims
that matter are ordering claims and nothing else can check them:

    happy path   launch -> extract -> validate -> persist, with heal ABSENT
    heal path    launch -> extract -> HEAL -> extract -> validate -> persist,
                 with no persist before the heal

The second is criterion 2's structural half. "Routes to heal before any
persistence decision" is a statement about sequence; a test that only checked
the final row count would pass identically against an implementation that wrote
the malformed rows and then healed.
"""

from __future__ import annotations

import datetime as dt
import pathlib

import pytest

from research import identity, scrape_ingest, selectors
from research.scrape_ingest import ScrapeJob, ingest_competitor_posts
from research.selector_heal import HealAttempts
from research.selectors import load_selector, seed_default_selectors
from research.worker_launch import WorkerFailed

PAGES = pathlib.Path(__file__).resolve().parent / "fixtures" / "research" / "pages"
TIKTOK = "tiktok-profile"
INSTAGRAM = "instagram-post"


def page(name: str) -> str:
    return (PAGES / name).read_text(encoding="utf-8")


class RecordingNotifier:
    """A NotificationPort that remembers instead of sending."""

    def __init__(self) -> None:
        self.pages: list[tuple[str, str, dict]] = []

    def page(self, title: str, body: str, **meta) -> None:
        self.pages.append((title, body, meta))

    def request_approval(
        self, text: str, content_item_id: int, *, media_path: str | None = None
    ) -> dict:
        raise AssertionError("ingest must never ask for an approval")


def seed_asset_and_competitor(conn, handle: str = "brightfoldstudio") -> tuple[int, int]:
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('scrape-asset', 'Scrape Asset', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    competitor_id = conn.execute(
        "INSERT INTO competitors (asset_id, name, platform_handles) "
        "VALUES (%s, %s, %s) RETURNING id",
        (asset_id, handle, '{"tiktok": "brightfoldstudio"}'),
    ).fetchone()[0]
    return asset_id, competitor_id


def fake_launch(pages_by_job: dict[str, list[dict]], recorder: list[str] | None = None):
    """A worker that returns pre-baked pages without a browser or a subprocess."""

    def launch(spec, **kwargs):
        if recorder is not None:
            recorder.append("launch")
        job = spec["job"]
        return {
            "job": job,
            "status": "ok",
            "fetched_at": dt.datetime.now(dt.UTC).isoformat(),
            "results": {"pages": pages_by_job[job]},
        }

    return launch


def one_page(url: str, html: str) -> dict:
    return {
        "url": url,
        "html": html,
        "fetched_at": dt.datetime.now(dt.UTC).isoformat(),
    }


TIKTOK_JOB = "scrape-tiktok-profile"
IG_JOB = "scrape-instagram-post"


def tiktok_job(competitor_id: int) -> ScrapeJob:
    return ScrapeJob(
        competitor_id=competitor_id,
        template_id=TIKTOK,
        job=TIKTOK_JOB,
        targets=("https://www.tiktok.com/@brightfoldstudio",),
    )


def wrap_seams(monkeypatch, recorder: list[str]):
    """
    Wrap the REAL functions at the seam and record the order they are called in.

    Wrapping, not replacing: every assertion below is about a run that actually
    did the work. A test built on stubs proves the orchestration and nothing
    about whether the orchestration produces rows.
    """
    real_extract = scrape_ingest.extract
    real_validate = scrape_ingest.validated_rows
    real_persist = scrape_ingest.persist_posts
    real_heal = scrape_ingest.heal_selector

    def extract(*args, **kwargs):
        recorder.append("extract")
        return real_extract(*args, **kwargs)

    def validate(*args, **kwargs):
        recorder.append("validate")
        return real_validate(*args, **kwargs)

    def persist(*args, **kwargs):
        recorder.append("persist")
        return real_persist(*args, **kwargs)

    def heal(*args, **kwargs):
        recorder.append("heal")
        return real_heal(*args, **kwargs)

    monkeypatch.setattr(scrape_ingest, "extract", extract)
    monkeypatch.setattr(scrape_ingest, "validated_rows", validate)
    monkeypatch.setattr(scrape_ingest, "persist_posts", persist)
    monkeypatch.setattr(scrape_ingest, "heal_selector", heal)


# ---------------------------------------------------------------------------
# The happy path, and its order
# ---------------------------------------------------------------------------


def test_the_happy_path_runs_launch_extract_validate_persist_and_never_heals(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    asset_id, competitor_id = seed_asset_and_competitor(conn)
    seed_default_selectors(conn)

    order: list[str] = []
    wrap_seams(monkeypatch, order)

    report = ingest_competitor_posts(
        conn,
        asset_id=asset_id,
        jobs=[tiktok_job(competitor_id)],
        notifier=RecordingNotifier(),
        launch=fake_launch(
            {
                TIKTOK_JOB: [
                    one_page(
                        "https://www.tiktok.com/@brightfoldstudio",
                        page("tiktok_profile_ok.html"),
                    )
                ]
            },
            order,
        ),
    )

    assert order == ["launch", "extract", "validate", "persist"]
    assert "heal" not in order
    assert report.rows_written == 3
    assert report.outcomes[0].status == "ingested"
    assert report.outcomes[0].healed is False

    rows = conn.execute(
        "SELECT competitor_id, platform, url, captured_json, posted_at "
        "FROM competitor_posts ORDER BY url"
    ).fetchall()
    assert len(rows) == 3
    assert {row[0] for row in rows} == {competitor_id}
    assert {row[1] for row in rows} == {"tiktok"}
    assert rows[0][4] is not None, "posted_at was parsed, not left null"


def test_captured_json_holds_the_schema_s_fields_and_no_page_dump(
    clean_b5_tables,
):
    """
    RESEARCH V12 / Brief SA2's GDPR guidance, enforced by construction rather
    than by intention: `captured_json` is the schema's own `model_dump`, so
    there is no code path by which a page dump, a creator profile or anything
    else the schema does not name reaches the column.
    """
    conn = clean_b5_tables
    asset_id, competitor_id = seed_asset_and_competitor(conn)
    seed_default_selectors(conn)

    ingest_competitor_posts(
        conn,
        asset_id=asset_id,
        jobs=[tiktok_job(competitor_id)],
        notifier=RecordingNotifier(),
        launch=fake_launch(
            {
                TIKTOK_JOB: [
                    one_page(
                        "https://www.tiktok.com/@brightfoldstudio",
                        page("tiktok_profile_ok.html"),
                    )
                ]
            }
        ),
    )

    captured = conn.execute(
        "SELECT captured_json FROM competitor_posts LIMIT 1"
    ).fetchone()[0]
    assert set(captured) == set(selectors.CompetitorPostExtract.model_fields)
    blob = repr(captured)
    assert "<script" not in blob and "<html" not in blob
    assert "followerCount" not in blob, "no account-level dossier fields"


# ---------------------------------------------------------------------------
# Criterion 2 at the seam: heal BEFORE any persistence decision
# ---------------------------------------------------------------------------


def test_an_empty_extraction_heals_before_anything_is_persisted(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    asset_id, competitor_id = seed_asset_and_competitor(conn)
    seed_default_selectors(conn)

    order: list[str] = []
    wrap_seams(monkeypatch, order)

    from research.selector_heal import SelectorFix

    def model_call(prompt, schema, *, max_budget_usd, model):
        return SelectorFix(
            selector="script#__UNIVERSAL_DATA_V2__",
            selector_kind="css",
            rationale="the container id rotated",
        )

    report = ingest_competitor_posts(
        conn,
        asset_id=asset_id,
        jobs=[tiktok_job(competitor_id)],
        notifier=RecordingNotifier(),
        launch=fake_launch(
            {
                TIKTOK_JOB: [
                    one_page(
                        "https://www.tiktok.com/@brightfoldstudio",
                        page("tiktok_profile_selector_drift.html"),
                    )
                ]
            },
            order,
        ),
        model_call=model_call,
    )

    # Heal happens after the failing extract and BEFORE any validate or persist.
    assert order == ["launch", "extract", "heal", "extract", "validate", "persist"]
    assert order.index("heal") < order.index("persist")
    assert order.index("heal") < order.index("validate")

    # And it is the HEALED selector's re-extraction that produced the rows.
    assert report.rows_written == 2
    assert report.outcomes[0].healed is True
    assert load_selector(conn, TIKTOK).selector == "script#__UNIVERSAL_DATA_V2__"
    assert conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0] == 2


def test_a_malformed_page_never_persists_its_raw_output(clean_b5_tables, monkeypatch):
    """
    Criterion 2's second clause end to end. The page produces non-empty records
    that fail the schema; no selector fixes that, so the heal is rejected and
    NOTHING is written -- specifically not the "1.2M" the malformed extraction
    produced.
    """
    conn = clean_b5_tables
    asset_id, competitor_id = seed_asset_and_competitor(conn)
    seed_default_selectors(conn)

    order: list[str] = []
    wrap_seams(monkeypatch, order)

    from research.selector_heal import SelectorFix

    def model_call(prompt, schema, *, max_budget_usd, model):
        return SelectorFix(
            selector="script#__UNIVERSAL_DATA_FOR_REHYDRATION__",
            selector_kind="css",
            rationale="looks right to me",
        )

    notifier = RecordingNotifier()
    report = ingest_competitor_posts(
        conn,
        asset_id=asset_id,
        jobs=[tiktok_job(competitor_id)],
        notifier=notifier,
        launch=fake_launch(
            {
                TIKTOK_JOB: [
                    one_page(
                        "https://www.tiktok.com/@brightfoldstudio",
                        page("tiktok_profile_malformed.html"),
                    )
                ]
            },
            order,
        ),
        model_call=model_call,
    )

    assert "persist" not in order
    assert report.rows_written == 0
    assert report.outcomes[0].status == "dead_lettered"
    assert conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0] == 0
    assert notifier.pages, "a dead-lettered template must page"


def test_the_in_band_refusal_page_dead_letters_rather_than_ingesting_an_empty_week(
    clean_b5_tables,
):
    """
    HTTP 200 + {"code":40101,"msg":"no permission"}. The whole point: this must
    not look like a quiet week. Zero rows AND a page.
    """
    conn = clean_b5_tables
    asset_id, competitor_id = seed_asset_and_competitor(conn)
    seed_default_selectors(conn)

    from research.selector_heal import SelectorFix

    notifier = RecordingNotifier()
    report = ingest_competitor_posts(
        conn,
        asset_id=asset_id,
        jobs=[tiktok_job(competitor_id)],
        notifier=notifier,
        launch=fake_launch(
            {
                TIKTOK_JOB: [
                    one_page(
                        "https://www.tiktok.com/@brightfoldstudio",
                        page("tiktok_profile_inband_refusal.html"),
                    )
                ]
            }
        ),
        model_call=lambda *a, **k: SelectorFix(
            selector="script#__UNIVERSAL_DATA_FOR_REHYDRATION__",
            selector_kind="css",
            rationale="nothing to fix",
        ),
    )

    assert report.rows_written == 0
    assert report.outcomes[0].status == "dead_lettered"
    assert "in_band_refusal" in (report.outcomes[0].reason or "")
    assert len(notifier.pages) == 1


def test_one_broken_template_does_not_kill_the_weekly_run(clean_b5_tables):
    """
    A dead letter is per template. The next competitor still gets scraped --
    otherwise one platform's redesign silently costs a whole week of every other
    platform's data too.
    """
    conn = clean_b5_tables
    asset_id, competitor_id = seed_asset_and_competitor(conn)
    seed_default_selectors(conn)

    from research.selector_heal import SelectorFix

    jobs = [
        tiktok_job(competitor_id),
        ScrapeJob(
            competitor_id=competitor_id,
            template_id=INSTAGRAM,
            job=IG_JOB,
            targets=("https://www.instagram.com/p/Cx7bR2LqAAA/",),
        ),
    ]
    notifier = RecordingNotifier()
    report = ingest_competitor_posts(
        conn,
        asset_id=asset_id,
        jobs=jobs,
        notifier=notifier,
        launch=fake_launch(
            {
                TIKTOK_JOB: [
                    one_page(
                        "https://www.tiktok.com/@brightfoldstudio",
                        page("tiktok_profile_inband_refusal.html"),
                    )
                ],
                IG_JOB: [
                    one_page(
                        "https://www.instagram.com/p/Cx7bR2LqAAA/",
                        page("instagram_post_ok.html"),
                    )
                ],
            }
        ),
        model_call=lambda *a, **k: SelectorFix(
            selector="script#__UNIVERSAL_DATA_FOR_REHYDRATION__",
            selector_kind="css",
            rationale="x",
        ),
    )

    statuses = {out.template_id: out.status for out in report.outcomes}
    assert statuses == {TIKTOK: "dead_lettered", INSTAGRAM: "ingested"}
    assert report.rows_written == 1
    assert conn.execute(
        "SELECT count(*) FROM competitor_posts WHERE platform = 'instagram'"
    ).fetchone()[0] == 1


def test_a_failed_worker_is_dead_lettered_and_the_next_job_still_ingests(
    clean_b5_tables,
):
    """
    04 review CR-04. `WorkerFailed` is a bare `RuntimeError`, not a `HealRejected`.

    `launch()` raises it for a timeout, a nonzero exit, unparseable stdout, a
    malformed envelope or a job-level error, and until this fix
    `ingest_competitor_posts` caught only `HealRejected` -- so a worker failure
    escaped the per-template dead letter, escaped `run_scrape`, and made
    `resume_run` fail the stage and `break`. `research_score` and
    `research_digest` never ran, so one competitor's bad night cost the whole
    weekly digest INCLUDING the trends and own-performance sections that need no
    scraper at all. The trigger is routine: `DEFAULT_TIMEOUT_S` is 900s and
    `browser.pace()` sleeps a jittered 20-55s between every page.

    The second job is the assertion that matters. A test that only checked
    "does not raise" would pass on a version that swallowed the failure and
    stopped the sweep, which is the same outage wearing a quieter face.
    """
    conn = clean_b5_tables
    asset_id, competitor_id = seed_asset_and_competitor(conn)
    seed_default_selectors(conn)

    jobs = [
        tiktok_job(competitor_id),
        ScrapeJob(
            competitor_id=competitor_id,
            template_id=INSTAGRAM,
            job=IG_JOB,
            targets=("https://www.instagram.com/p/Cx7bR2LqAAA/",),
        ),
    ]

    healthy = fake_launch(
        {
            IG_JOB: [
                one_page(
                    "https://www.instagram.com/p/Cx7bR2LqAAA/",
                    page("instagram_post_ok.html"),
                )
            ]
        }
    )

    def launch(spec, **kwargs):
        if spec["job"] == TIKTOK_JOB:
            raise WorkerFailed("worker exited 1 after 900s: navigation timed out")
        return healthy(spec, **kwargs)

    notifier = RecordingNotifier()
    report = ingest_competitor_posts(
        conn,
        asset_id=asset_id,
        jobs=jobs,
        notifier=notifier,
        launch=launch,
    )

    statuses = {out.template_id: out.status for out in report.outcomes}
    assert statuses == {TIKTOK: "dead_lettered", INSTAGRAM: "ingested"}
    assert report.rows_written == 1
    assert (
        conn.execute(
            "SELECT count(*) FROM competitor_posts WHERE platform = 'instagram'"
        ).fetchone()[0]
        == 1
    )

    # And it is recorded, not only survived. A failure whose only trace is a
    # non-crash is indistinguishable from a competitor that had no new posts.
    rows = conn.execute(
        "SELECT detail FROM events WHERE category = 'research.template_dead_lettered'"
    ).fetchall()
    assert len(rows) == 1
    assert rows[0][0]["template_id"] == TIKTOK
    assert "worker_failed" in rows[0][0]["reason"]


def test_a_dead_letter_is_logged_as_an_event_not_only_paged(clean_b5_tables):
    """A page can be muted, missed or rate-limited. The forensic row is what an
    operator queries in the morning."""
    conn = clean_b5_tables
    asset_id, competitor_id = seed_asset_and_competitor(conn)
    seed_default_selectors(conn)

    from research.selector_heal import SelectorFix

    ingest_competitor_posts(
        conn,
        asset_id=asset_id,
        jobs=[tiktok_job(competitor_id)],
        notifier=RecordingNotifier(),
        launch=fake_launch(
            {
                TIKTOK_JOB: [
                    one_page(
                        "https://www.tiktok.com/@brightfoldstudio",
                        page("tiktok_profile_inband_refusal.html"),
                    )
                ]
            }
        ),
        model_call=lambda *a, **k: SelectorFix(
            selector="script#__UNIVERSAL_DATA_FOR_REHYDRATION__",
            selector_kind="css",
            rationale="x",
        ),
    )

    rows = conn.execute(
        "SELECT detail FROM events WHERE category = 'research.template_dead_lettered'"
    ).fetchall()
    assert len(rows) == 1
    assert rows[0][0]["template_id"] == TIKTOK


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


def test_reingesting_the_same_posts_does_not_duplicate_rows(clean_b5_tables):
    conn = clean_b5_tables
    asset_id, competitor_id = seed_asset_and_competitor(conn)
    seed_default_selectors(conn)

    launch = fake_launch(
        {
            TIKTOK_JOB: [
                one_page(
                    "https://www.tiktok.com/@brightfoldstudio",
                    page("tiktok_profile_ok.html"),
                )
            ]
        }
    )
    for _ in range(2):
        ingest_competitor_posts(
            conn,
            asset_id=asset_id,
            jobs=[tiktok_job(competitor_id)],
            notifier=RecordingNotifier(),
            launch=launch,
        )

    assert conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0] == 3


def test_idempotency_is_a_unique_index_not_a_check_then_insert(clean_b5_tables):
    """
    REQ-001's lesson applied one table over: structural, not remembered. A
    SELECT-then-INSERT is correct until two things run at once, and the symptom
    is a duplicated competitor post quietly doubling a median's sample.
    """
    conn = clean_b5_tables
    indexes = conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE tablename = 'competitor_posts'"
    ).fetchall()
    unique = [
        row[0]
        for row in indexes
        if "UNIQUE" in row[0] and "competitor_id" in row[0] and "url" in row[0]
    ]
    assert unique, f"no unique (competitor_id, url) index: {indexes}"


# ---------------------------------------------------------------------------
# The worker side
# ---------------------------------------------------------------------------


def test_the_tiktok_handler_returns_the_envelope_the_ingest_seam_expects(tmp_path):
    from worker_scraper import tiktok

    captured: list[str] = []

    def fake_fetch(url, *, spec, profile):
        captured.append(url)
        return page("tiktok_profile_ok.html")

    result = tiktok.scrape_profile(
        {
            "job": TIKTOK_JOB,
            "targets": ["https://www.tiktok.com/@brightfoldstudio"],
            "proxy_url": "http://user:pass@proxy.test:9000",
        },
        profile=tmp_path,
        fetch=fake_fetch,
    )

    assert result["template_id"] == TIKTOK
    assert result["platform"] == "tiktok"
    assert len(result["pages"]) == 1
    assert set(result["pages"][0]) == {"url", "html", "fetched_at"}
    assert "__UNIVERSAL_DATA_FOR_REHYDRATION__" in result["pages"][0]["html"]
    assert captured == ["https://www.tiktok.com/@brightfoldstudio"]


def test_the_instagram_handler_returns_the_same_envelope_shape(tmp_path):
    from worker_scraper import instagram

    def fake_fetch(url, *, spec, profile):
        return page("instagram_post_ok.html")

    result = instagram.scrape_posts(
        {
            "job": IG_JOB,
            "targets": ["https://www.instagram.com/p/Cx7bR2LqAAA/"],
            "proxy_url": "http://user:pass@proxy.test:9000",
        },
        profile=tmp_path,
        fetch=fake_fetch,
    )
    assert result["template_id"] == INSTAGRAM
    assert set(result["pages"][0]) == {"url", "html", "fetched_at"}


def test_the_facebook_handler_returns_the_same_envelope_shape(tmp_path):
    """The 2026-09-11 lane: public Page timelines, same contract as its siblings."""
    from worker_scraper import facebook

    captured: list[str] = []

    def fake_fetch(url, *, spec, profile):
        captured.append(url)
        return page("facebook_page_ok.html")

    result = facebook.scrape_pages(
        {
            "job": "scrape-facebook-page",
            # A bare page handle expands to the mobile URL; that expansion is
            # the seeding contract `scrape_jobs_for`'s docstring pins.
            "targets": ["GinRummyPlus"],
            "proxy_url": "http://user:pass@proxy.test:9000",
        },
        profile=tmp_path,
        fetch=fake_fetch,
    )
    assert result["template_id"] == "facebook-page"
    assert result["platform"] == "facebook"
    assert set(result["pages"][0]) == {"url", "html", "fetched_at"}
    assert captured == ["https://m.facebook.com/GinRummyPlus"]


def test_a_facebook_com_fragment_is_refused_not_repaired(tmp_path):
    """
    `facebook.com/GinRummyPlus` carries a slash, so it is a URL, and a URL
    without https is refused -- `worker_scraper/targets.py`'s rule. Pinned
    here because the asset yaml records handles in exactly that fragment
    form, and the seeding step must strip them to bare names.
    """
    from worker_scraper import facebook

    with pytest.raises(facebook.OffTargetURL):
        facebook.scrape_pages(
            {
                "job": "scrape-facebook-page",
                "targets": ["facebook.com/GinRummyPlus"],
                "proxy_url": "http://p.test:9000",
            },
            profile=tmp_path,
            fetch=lambda url, *, spec, profile: "<html></html>",
        )


def test_the_handler_extracts_nothing_and_decides_nothing(tmp_path):
    """
    04-03's boundary, restated as a check rather than a promise: the worker
    returns BYTES. If a handler ever grew a selector the heal path would lose
    the page context it validates against, and the extraction logic would exist
    in two processes.
    """
    import ast

    from worker_scraper import facebook, instagram, tiktok

    for module in (tiktok, instagram, facebook):
        source = pathlib.Path(module.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
        assert "research.selectors" not in imported, (
            f"{module.__name__} imports the extraction module; the worker must "
            "return raw html and decide nothing"
        )
        assert not any(name.startswith("db") for name in imported)


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.test/@brightfoldstudio",
        "https://tiktok.com.evil.test/@x",
        "http://www.tiktok.com/@x",
        "https://www.instagram.com/p/x/",
        "//evil.test/x",
    ],
)
def test_an_off_target_url_is_refused_before_any_fetch(tmp_path, target):
    """
    T-04-15. The scrape targets are configuration, not scraped values -- and
    this refusal is what keeps it that way, so a target list that ever becomes
    derived from page content cannot silently start fetching elsewhere.
    """
    from worker_scraper import tiktok

    fetched: list[str] = []

    def fake_fetch(url, *, spec, profile):
        fetched.append(url)
        return "<html></html>"

    with pytest.raises(tiktok.OffTargetURL):
        tiktok.scrape_profile(
            {"job": TIKTOK_JOB, "targets": [target], "proxy_url": "http://p.test:9000"},
            profile=tmp_path,
            fetch=fake_fetch,
        )
    assert fetched == []


def test_no_follow_up_fetch_is_derived_from_scraped_content():
    """
    The other half of T-04-15, asserted structurally: nothing in the worker
    parses hrefs out of a page. `targets` comes from the job spec and from
    nowhere else.
    """
    import ast

    from worker_scraper import browser, facebook, instagram, tiktok

    for module in (tiktok, instagram, facebook, browser):
        tree = ast.parse(pathlib.Path(module.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                assert node.attr not in {"find_all", "select", "xpath"}, (
                    f"{module.__name__} parses the page it fetched; a follow-up "
                    "fetch derived from scraped content is T-04-15"
                )


def test_the_worker_refuses_to_fetch_without_a_proxy(tmp_path):
    """04-03's `browser_proxy_for`, still load-bearing on the real fetch path."""
    from worker_scraper import browser

    with pytest.raises(identity.EgressIsolationUnverifiable):
        browser.fetch_page(
            "https://www.tiktok.com/@x", spec={"job": TIKTOK_JOB}, profile=tmp_path
        )


def test_the_pacing_constants_are_jittered_and_measured_in_tens_of_seconds():
    """
    SPIKE-003's protocol. A fixed delay is a fingerprint: a request every
    exactly 30.0 seconds is more identifiable than no delay at all.
    """
    from worker_scraper import browser

    assert browser.PAGE_DELAY_MIN_S >= 10
    assert browser.PAGE_DELAY_MAX_S > browser.PAGE_DELAY_MIN_S
    samples = {browser.page_delay_s() for _ in range(50)}
    assert len(samples) > 40, "the delay is not actually jittered"
    assert all(
        browser.PAGE_DELAY_MIN_S <= value <= browser.PAGE_DELAY_MAX_S
        for value in samples
    )


def test_the_scrape_jobs_are_registered_in_the_worker_dispatch_table():
    """
    04-03 built the boundary with two diagnostic jobs. A scrape handler that
    exists but is not in JOBS is unreachable from the launcher, which is the
    built-but-unwired shape 03-05 nearly shipped.
    """
    from worker_scraper.__main__ import JOBS

    assert TIKTOK_JOB in JOBS
    assert IG_JOB in JOBS


def test_media_is_blocked_at_the_browser_so_the_proxy_bill_is_bytes_not_video():
    from worker_scraper import browser

    patterns = " ".join(browser.BLOCKED_MEDIA_PATTERNS)
    for extension in ("mp4", "jpg", "png", "webp", "woff"):
        assert extension in patterns


# ---------------------------------------------------------------------------
# The proxy CREDENTIAL never reaches a command line -- 04 review CR-03
# ---------------------------------------------------------------------------

#: A proxy URL shaped like a real residential subscription: userinfo in the URL,
#: percent-encoded password, host:port. The credential fragments are distinctive
#: strings so a substring assertion cannot pass by accident.
CREDENTIALED_PROXY = "http://sub-user-42:s3cr3t%2Dpw@gate.residential.test:8080"
PROXY_USER = "sub-user-42"
PROXY_PASSWORD = "s3cr3t-pw"  # decoded form of `s3cr3t%2Dpw`


def test_split_proxy_credential_separates_the_endpoint_from_the_subscription():
    """
    The pure half of CR-03: `server` is what may be logged or put on an argv.

    Percent-decoding is asserted because a residential-pool password routinely
    contains characters that have to be escaped to survive inside a URL, and
    handing Chrome the still-escaped form would authenticate against the wrong
    secret while looking correct.
    """
    from worker_scraper.proxy import split_proxy_credential

    endpoint = split_proxy_credential(CREDENTIALED_PROXY)
    assert endpoint.server == "http://gate.residential.test:8080"
    assert endpoint.username == PROXY_USER
    assert endpoint.password == PROXY_PASSWORD
    assert PROXY_USER not in endpoint.server
    assert PROXY_PASSWORD not in endpoint.server

    # A pool with no credential must not grow empty-string ones -- Playwright
    # treats `username: ""` as an attempt to authenticate.
    plain = split_proxy_credential("http://gate.residential.test:8080")
    assert plain == ("http://gate.residential.test:8080", None, None)


def test_the_proxy_credential_is_never_placed_on_the_browser_argv(tmp_path, monkeypatch):
    """
    04 review CR-03, at the driver boundary where the leak actually was.

    `--proxy-server={proxy_url}` put the residential subscription credential on
    Chrome's command line, readable by every process on the machine through the
    process list and captured by any crash dump. That is the exact leak the job
    spec travels on STDIN to avoid (`research/worker_launch.py`'s own docstring
    says so), and it is the one place `_scrub` cannot reach, because the leak is
    not in our stderr.

    `nodriver.start` is intercepted rather than stubbed at the module level so
    the assertion is made against the arguments the REAL driver builds.
    """
    nodriver = pytest.importorskip(
        "nodriver",
        reason=(
            "nodriver's import is fragile on 3.14 (SPIKE-003 / upstream #2293). "
            "The argv guarantee is still asserted structurally by "
            "test_split_proxy_credential_separates_the_endpoint_from_the_subscription."
        ),
    )
    from worker_scraper import browser

    captured: dict = {}

    class _Abort(Exception):
        pass

    async def _fake_start(**kwargs):
        captured.update(kwargs)
        raise _Abort("stop before a real Chrome is launched")

    monkeypatch.setattr(nodriver, "start", _fake_start)

    with pytest.raises(browser.BrowserUnavailable):
        browser._fetch_with_nodriver(
            "https://www.tiktok.com/@brightfoldstudio",
            proxy_url=CREDENTIALED_PROXY,
            profile=tmp_path,
        )

    argv = " ".join(captured["browser_args"])
    # BOTH forms. Mutation-found: asserting only the DECODED password lets a
    # verbatim `--proxy-server={proxy_url}` through, because what sits on the
    # argv in that case is the still-percent-encoded `s3cr3t%2Dpw`. A leak in
    # escaped form is a leak.
    assert PROXY_PASSWORD not in argv, "the subscription password is on Chrome's argv"
    assert "s3cr3t%2Dpw" not in argv, "the ENCODED password is on Chrome's argv"
    assert PROXY_USER not in argv, "the subscription username is on Chrome's argv"
    assert "@" not in argv, "userinfo survived into --proxy-server"
    # And the proxy is still actually configured -- a fix that dropped the proxy
    # entirely would pass every assertion above and breach REQ-013 instead.
    assert "--proxy-server=http://gate.residential.test:8080" in argv


def test_the_camoufox_driver_passes_the_credential_as_playwright_keys(
    tmp_path, monkeypatch
):
    """
    Same guarantee on the fallback driver, plus Playwright's actual contract.

    Playwright takes `username` and `password` as separate keys; embedding
    userinfo in `server` was both a leak and, by its own API, not how
    authentication is supplied -- so the old code would have failed a real 407
    even if nobody had been reading the process list.
    """
    camoufox_sync = pytest.importorskip("camoufox.sync_api")
    from worker_scraper import browser

    captured: dict = {}

    class _Abort(Exception):
        pass

    class _FakeCamoufox:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def __enter__(self):
            raise _Abort("stop before a real Firefox is launched")

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(camoufox_sync, "Camoufox", _FakeCamoufox)

    with pytest.raises(browser.BrowserUnavailable):
        browser._fetch_with_camoufox(
            "https://www.tiktok.com/@brightfoldstudio",
            proxy_url=CREDENTIALED_PROXY,
            profile=tmp_path,
        )

    proxy = captured["proxy"]
    assert proxy["server"] == "http://gate.residential.test:8080"
    assert PROXY_PASSWORD not in proxy["server"]
    assert PROXY_USER not in proxy["server"]
    assert proxy["username"] == PROXY_USER
    assert proxy["password"] == PROXY_PASSWORD


# ---------------------------------------------------------------------------
# Live -- skips until the proxy is purchased
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_a_live_scrape_through_the_real_worker_and_a_configured_proxy():
    """
    The only test here that opens a browser. It activates on the purchase with
    no code change, exactly like 04-03's egress test, and it keys off the SAME
    skip reason so one grep finds everything the proxy unblocks.
    """
    from ops.secrets import get_secret

    proxy_url = get_secret(identity.PROXY_URL_ENTRY)
    if not proxy_url:
        pytest.skip(identity.NO_PROXY_SKIP_REASON)

    from research.worker_launch import launch_scrape_job

    envelope = launch_scrape_job(
        {
            "job": TIKTOK_JOB,
            "targets": ["https://www.tiktok.com/@tiktok"],
            "proxy_url": proxy_url,
            "browser": "nodriver",
        }
    )
    pages = envelope["results"]["pages"]
    assert pages and pages[0]["html"]


# ---------------------------------------------------------------------------
# T-04-12: the publishing identifiers actually travel in the spec
#
# `research/identity.publishing_identifiers`'s docstring has always said "the
# worker receives the resulting tuple in its job spec". `_build_spec` set
# `job`, `targets`, `template_id`, `proxy_url` and `browser` and nothing else,
# and the REQ-017 canary hand-rolled a near-copy of the same dict. The
# docstring described a wire that did not exist, and the worker's post-run
# credential scan therefore had nothing to match against.
# ---------------------------------------------------------------------------

import ast  # noqa: E402

from research.identity import publishing_identifiers  # noqa: E402
from research.scrape_ingest import build_worker_spec  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_the_spec_carries_the_publishing_identifiers_the_scan_needs():
    spec = build_worker_spec(
        job=TIKTOK_JOB,
        targets=["https://www.tiktok.com/@x"],
        template_id=TIKTOK,
        proxy_url=None,
        browser=None,
    )
    assert spec["publishing_identifiers"] == list(publishing_identifiers())
    assert spec["publishing_identifiers"], (
        "the known business-host floor must always be present, even with no "
        "asset files configured -- an empty list would make clause 2's "
        "identifier half vacuous"
    )


def test_only_one_place_in_the_codebase_builds_a_worker_spec():
    """
    A DERIVED tripwire rather than a reviewed convention.

    Two builders is how T-04-12 happened in the first place: add the key to
    the production sweep, miss the REQ-017 canary, and the canary -- which
    launches a real worker against a real page -- scans its profile against an
    empty identifier list. Nothing fails, and the control is half-wired.

    So the shape of a spec is defined in exactly one function, and this finds
    any second construction of one. It matches on the KEY SET, not on a name,
    so a copy-paste under a different variable name is caught too, and it
    covers both the `{...}` and the `dict(...)` spellings -- one form escaping
    the tripwire is how a tripwire becomes decoration.

    Mutation-verified in both spellings: restoring the canary's hand-rolled
    spec in `orchestrator/stages/research_stage.py` turns this red either way.
    """
    offenders: list[str] = []
    for path in sorted(
        [*(REPO_ROOT / "research").rglob("*.py"), *(REPO_ROOT / "orchestrator").rglob("*.py")]
    ):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                keys = {
                    k.value
                    for k in node.keys
                    if isinstance(k, ast.Constant) and isinstance(k.value, str)
                }
            elif isinstance(node, ast.Call) and getattr(node.func, "id", None) == "dict":
                keys = {kw.arg for kw in node.keywords if kw.arg}
            else:
                continue
            if {"job", "targets"} <= keys:
                offenders.append(
                    f"{path.relative_to(REPO_ROOT).as_posix()}:{node.lineno}"
                )

    assert offenders == ["research/scrape_ingest.py:%d" % _builder_dict_lineno()], (
        "a worker job spec is built somewhere other than "
        f"`build_worker_spec`: {offenders}"
    )


def _builder_dict_lineno() -> int:
    """The line of `build_worker_spec`'s own dict literal, found not hardcoded."""
    source = (REPO_ROOT / "research" / "scrape_ingest.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    builder = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "build_worker_spec"
    )
    return next(
        node.lineno for node in ast.walk(builder) if isinstance(node, ast.Dict)
    )
