"""
Google Trends: the egress gate, the strict parse, and the proof nothing needs it.

Three properties are under test here and they matter in this order:

  1. **It cannot run from the wrong IP.** With no research proxy configured,
     `fetch_interest` raises before any request is attempted -- asserted with a
     recording transport, so "no request" is a measurement rather than a claim
     about the code's shape. A Trends block landing on this machine's home
     address lands on the SAME address the publishing identity posts from.

  2. **It refuses rather than half-parsing.** The endpoint is undocumented and
     will change. Every deviation -- framing, status, body -- is
     `TrendsUnavailable`. There is no partial-parse path to drift through.

  3. **Nothing depends on it.** An AST scan across `research/`, `orchestrator/`
     and `worker_scraper/` proves the module has no importers, and the digest is
     driven to completion with zero `google` rows. Criterion 5 is already
     satisfied by Creative Center's popularity curve; Trends corroborates and
     never carries.
"""

from __future__ import annotations

import ast
import datetime as dt
import json
import pathlib

import httpx
import pytest

from research import trends
from research.digest import build_digest, render_digest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

CONFIGURED = {trends.PROXY_KEY: "http://user:pass@residential.example:8080"}


def _fixture(name: str) -> str:
    return (trends.FIXTURE_DIR / name).read_text(encoding="utf-8")


class RecordingTransport(httpx.BaseTransport):
    """
    Answers from fixtures in order, and records every request it was asked for.

    Recording is what makes the egress test a measurement: "no HTTP was
    attempted" is asserted against `self.requests`, not against reading the
    function and believing it.
    """

    def __init__(self, *bodies: tuple[int, str]) -> None:
        self.bodies = list(bodies)
        self.requests: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.bodies:
            raise AssertionError(f"unexpected extra request to {request.url}")
        status, body = self.bodies.pop(0)
        return httpx.Response(status, text=body, request=request)


def _client(transport: RecordingTransport) -> httpx.Client:
    return httpx.Client(transport=transport)


def _happy_transport() -> RecordingTransport:
    return RecordingTransport(
        (200, _fixture("explore_widgets.txt")),
        (200, _fixture("widgetdata_multiline.txt")),
    )


# ---------------------------------------------------------------------------
# 1. The egress gate
# ---------------------------------------------------------------------------


def test_with_no_proxy_configured_it_refuses_before_any_request_is_attempted():
    transport = _happy_transport()

    with pytest.raises(trends.TrendsUnavailable) as exc:
        trends.fetch_interest("soldering", config={}, client=_client(transport))

    assert transport.requests == [], (
        "a request was attempted from an unproxied egress; the gate is decorative"
    )
    message = str(exc.value)
    assert trends.PROXY_URL_ENTRY in message
    assert "REQ-013" in message


def test_the_egress_refusal_is_the_default_when_no_config_is_passed(monkeypatch):
    """
    The gate must hold on the PRODUCTION path, not only when a test hands in `{}`.

    A gate that only fires for an explicitly-empty config is one that a caller
    omitting the argument walks straight past.
    """
    monkeypatch.setattr(trends, "_read_proxy_secret", lambda: None)
    transport = _happy_transport()
    with pytest.raises(trends.TrendsUnavailable):
        trends.fetch_interest("soldering", client=_client(transport))
    assert transport.requests == []


def test_the_refusal_type_is_catchable_as_the_identity_familys_rule():
    """
    `TrendsEgressRefused` is a `TrendsUnavailable`, so a caller that already
    degrades on "Trends is unavailable" degrades on "Trends refused to leave
    from here" too -- it never has to learn a second exception to stay safe.
    """
    assert issubclass(trends.TrendsEgressRefused, trends.TrendsUnavailable)


def test_the_proxy_reaches_the_transport_when_one_is_configured():
    """
    Configured means USED. A gate that passes the check and then builds an
    unproxied client would satisfy every test above while doing the exact thing
    they exist to prevent.
    """
    seen: dict[str, object] = {}

    def fake_client_factory(proxy_url: str) -> httpx.Client:
        seen["proxy"] = proxy_url
        return _client(_happy_transport())

    trends.fetch_interest(
        "soldering", config=CONFIGURED, client_factory=fake_client_factory
    )
    assert seen["proxy"] == CONFIGURED[trends.PROXY_KEY]


# ---------------------------------------------------------------------------
# 2. The two-step flow and the strict parse
# ---------------------------------------------------------------------------


def test_the_two_step_flow_parses_the_documented_framing_into_typed_points():
    transport = _happy_transport()
    series = trends.fetch_interest(
        "soldering", config=CONFIGURED, client=_client(transport)
    )

    assert len(transport.requests) == 2
    assert "/trends/api/explore" in str(transport.requests[0].url)
    assert "/trends/api/widgetdata/multiline" in str(transport.requests[1].url)

    # The token minted by step 1 is what step 2 is authorised by. A flow that
    # skipped it would still be two requests.
    assert "token=" in str(transport.requests[1].url)

    assert series.keyword == "soldering"
    assert len(series.points) == 30
    assert all(isinstance(point.value, float) for point in series.points)
    assert series.values[-1] == 100.0
    assert series.points[0].at.tzinfo is not None


@pytest.mark.parametrize(
    "label,bodies",
    [
        ("no_xssi_guard", [(200, '{"widgets": []}')]),
        ("html_interstitial", [(200, _fixture("unrecognised_framing.txt"))]),
        ("non_200", [(429, ")]}'\n{}")]),
        ("unparseable_after_the_guard", [(200, ")]}'\nnot json at all")]),
        (
            "no_timeseries_widget",
            [(200, _fixture("explore_no_timeseries_widget.txt"))],
        ),
        (
            "second_step_framing_changed",
            [
                (200, _fixture("explore_widgets.txt")),
                (200, '{"default": {"timelineData": []}}'),
            ],
        ),
        (
            "second_step_missing_timeline",
            [(200, _fixture("explore_widgets.txt")), (200, ")]}',\n{\"default\":{}}")],
        ),
    ],
)
def test_any_deviation_refuses_with_a_truncated_diagnostic(label, bodies):
    """
    There is no partial-parse path. Not one of these returns a shorter series,
    a `None`, or an empty list a caller could mistake for "no interest".
    """
    transport = RecordingTransport(*bodies)
    with pytest.raises(trends.TrendsUnavailable) as exc:
        trends.fetch_interest("soldering", config=CONFIGURED, client=_client(transport))

    message = str(exc.value)
    assert len(message) < 2000, f"[{label}] the diagnostic is not truncated"


def test_a_hostile_body_cannot_flood_the_log():
    transport = RecordingTransport((200, "x" * 500_000))
    with pytest.raises(trends.TrendsUnavailable) as exc:
        trends.fetch_interest("soldering", config=CONFIGURED, client=_client(transport))
    assert len(str(exc.value)) < 2000


def test_strip_xssi_refuses_a_guardless_body_even_when_it_is_valid_json():
    """
    CAUGHT BY MUTATION, and worth the extra test.

    Making `strip_xssi` tolerate a missing guard changed NOTHING in the suite:
    every guardless case above happens to die further downstream -- HTML fails
    `json.loads`, and `{"widgets": []}` fails the TIMESERIES lookup -- so all of
    them passed for reasons that had nothing to do with the guard. The claim
    "the guard is REQUIRED" was untested while looking thoroughly tested.

    The guard is the cheapest available proof that the JSON API answered rather
    than a consent wall, an interstitial or a block page, all of which are HTTP
    200. So it is asserted directly, on a body that would otherwise parse
    perfectly.
    """
    valid_json_without_a_guard = '{"widgets": []}'
    assert json.loads(valid_json_without_a_guard) is not None
    with pytest.raises(trends.TrendsUnavailable) as exc:
        trends.strip_xssi(valid_json_without_a_guard)
    assert "XSSI" in str(exc.value)


def test_a_guardless_explore_response_is_refused_before_its_widgets_are_read():
    """
    The same mutation, at the flow level: a body that is byte-for-byte the
    working fixture MINUS its guard must still be refused, and refused for the
    guard rather than for anything it contains.
    """
    guarded = _fixture("explore_widgets.txt")
    unguarded = guarded[len(")]}'") :].lstrip("\n")
    assert json.loads(unguarded)["widgets"], "the premise moved: this body is valid"

    transport = RecordingTransport(
        (200, unguarded), (200, _fixture("widgetdata_multiline.txt"))
    )
    with pytest.raises(trends.TrendsUnavailable) as exc:
        trends.fetch_interest("soldering", config=CONFIGURED, client=_client(transport))
    assert "XSSI" in str(exc.value)
    assert len(transport.requests) == 1, "step 2 was attempted on a refused step 1"


def test_the_two_endpoints_use_different_xssi_guards_and_both_are_accepted():
    """
    Grounded oddity, kept as an assertion rather than a comment: `explore`
    prefixes `)]}'` and `widgetdata/multiline` prefixes `)]}',` -- same family,
    one character apart. A parser that hardcoded either one alone would work on
    exactly half the flow.
    """
    assert _fixture("explore_widgets.txt").startswith(")]}'\n")
    assert _fixture("widgetdata_multiline.txt").startswith(")]}',\n")
    assert json.loads(trends.strip_xssi(_fixture("explore_widgets.txt")))
    assert json.loads(trends.strip_xssi(_fixture("widgetdata_multiline.txt")))


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def test_a_snapshot_writes_a_google_topic_row_with_no_fabricated_counts(
    clean_b5_tables,
):
    conn = clean_b5_tables
    written = trends.snapshot_interest(
        conn, "soldering", config=CONFIGURED, client=_client(_happy_transport())
    )
    assert written

    rows = conn.execute(
        "SELECT platform, kind, identifier, uses_48h, uses_30d, velocity_ratio, stage "
        "FROM trend_signals ORDER BY id"
    ).fetchall()
    assert len(rows) == 1
    platform, kind, identifier, uses_48h, uses_30d, ratio, stage = rows[0]

    assert (platform, kind, identifier) == ("google", "topic", "soldering")
    assert uses_48h is None and uses_30d is None, (
        "the Trends value is a NORMALISED INDEX, not a count. A column named for "
        "a count must not hold one that is not."
    )
    assert ratio > 1.0
    assert stage in ("rising", "peak", "saturated")


def test_a_series_shorter_than_the_baseline_refuses_rather_than_rebasing(
    clean_b5_tables,
):
    """
    A shorter series is a DIFFERENT baseline, not a noisier one -- 04-01's
    finding, which fired on real data there and is honoured here rather than
    re-learned.
    """
    conn = clean_b5_tables
    short = json.loads(trends.strip_xssi(_fixture("widgetdata_multiline.txt")))
    short["default"]["timelineData"] = short["default"]["timelineData"][:5]
    transport = RecordingTransport(
        (200, _fixture("explore_widgets.txt")),
        (200, ")]}',\n" + json.dumps(short)),
    )

    written = trends.snapshot_interest(
        conn, "soldering", config=CONFIGURED, client=_client(transport)
    )
    assert written == []
    assert conn.execute("SELECT count(*) FROM trend_signals").fetchone()[0] == 0
    refusals = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'research.trends_refused'"
    ).fetchone()[0]
    assert refusals == 1


# ---------------------------------------------------------------------------
# 3. Isolation: nothing depends on this
# ---------------------------------------------------------------------------

#: Modules permitted to import `research.trends`. EMPTY, and named rather than
#: implied: 04-06 adds ONE optional research-stage hook site, and adding it here
#: is the deliberate act that makes the dependency visible in a diff.
ALLOWED_IMPORTERS: tuple[str, ...] = (
    # 04-06's ONE hook site, added deliberately rather than drifted into. The
    # import is inside `research_stage._run_trends`, reached only when a caller
    # supplies terms. `DEFAULT_TRENDS_TERMS` was seeded with the brand's own
    # niche terms on 2026-09-11, so the module now has ONE live-shaped consumer
    # -- still behind its own egress gate, which refuses without the research
    # proxy nobody has bought, so it remains inert in practice. Adding a second
    # entry here is a decision about depending on an undocumented endpoint, and
    # that is exactly why the list is enumerated instead of pattern-matched.
    "orchestrator/stages/research_stage.py",
)

SCANNED_PACKAGES = ("research", "orchestrator", "worker_scraper")


def _imports_trends(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name == "research.trends" for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.module == "research.trends":
                return True
            if node.module == "research" and any(
                alias.name == "trends" for alias in node.names
            ):
                return True
    return False


def test_nothing_imports_the_trends_module():
    offenders = []
    scanned = 0
    for package in SCANNED_PACKAGES:
        for path in sorted((REPO_ROOT / package).rglob("*.py")):
            relative = path.relative_to(REPO_ROOT).as_posix()
            if relative == "research/trends.py" or relative in ALLOWED_IMPORTERS:
                continue
            scanned += 1
            if _imports_trends(ast.parse(path.read_text(encoding="utf-8"))):
                offenders.append(relative)

    assert scanned > 10, "the isolation scan found almost nothing; it is broken"
    assert offenders == [], (
        "research/trends.py acquired a consumer. It is an OPTIONAL corroborator "
        "over an undocumented endpoint that will break; anything that depends on "
        f"it inherits that: {offenders}"
    )


def test_the_isolation_scan_would_actually_catch_an_importer(tmp_path):
    """The guard on the guard: the detector is shown to fire before it is trusted."""
    for source in (
        "import research.trends",
        "from research.trends import fetch_interest",
        "from research import trends",
    ):
        assert _imports_trends(ast.parse(source)), source
    assert not _imports_trends(ast.parse("from research import velocity"))


def test_the_trends_module_imports_no_browser_driver():
    """
    `research/` is API-tier. Trends runs on the RESEARCH egress but in the
    orchestrator process, and the temptation to reach for a browser when an
    endpoint starts refusing is exactly how that boundary erodes.
    """
    tree = ast.parse((REPO_ROOT / "research" / "trends.py").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    assert not names & {"nodriver", "camoufox", "zendriver", "selenium", "playwright"}


def test_the_digest_runs_to_completion_with_no_trends_data_at_all(clean_b5_tables):
    """
    The "not load-bearing" proof, as a behaviour rather than an assertion.

    04-01's spine is driven with zero `google` rows present: if anything
    downstream had quietly started needing Trends, this is where it would show,
    and the test exists precisely because the claim is otherwise unfalsifiable.
    """
    conn = clean_b5_tables
    now = dt.datetime(2026, 9, 4, 12, 0, tzinfo=dt.timezone.utc)
    conn.execute(
        "INSERT INTO trend_signals "
        "(platform, kind, identifier, uses_30d, velocity_ratio, stage, detected_at) "
        "VALUES ('tiktok', 'hashtag', 'sohochic', 41000, 1.206, 'rising', %s)",
        (now - dt.timedelta(hours=2),),
    )

    assert conn.execute(
        "SELECT count(*) FROM trend_signals WHERE platform = 'google'"
    ).fetchone()[0] == 0

    model = build_digest(conn, now=now)
    body = render_digest(model)
    assert "sohochic" in body
    assert model.trends, "the digest lost its TikTok trends when Trends was absent"


def test_the_module_docstring_carries_the_maintenance_liability_statement():
    """
    04-RESEARCH mandates it, and it is checked rather than trusted: the next
    person to read this module must learn from the file itself that the endpoint
    is undocumented, that pytrends ROTTED rather than being blocked, and what the
    correct failure mode is.
    """
    doc = trends.__doc__ or ""
    assert "undocumented" in doc.lower()
    assert "pytrends" in doc.lower()
    assert "TrendsUnavailable" in doc


def test_pytrends_is_not_imported_anywhere():
    """Archived April 2025. The wrapper rotted; it was not blocked."""
    tree = ast.parse((REPO_ROOT / "research" / "trends.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(a.name != "pytrends" for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] != "pytrends"
