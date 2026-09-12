"""
The digest: traceability, structural quality, and the absence of an LLM.

Criterion 1's "worth reading" is asserted STRUCTURALLY here, never by word
count or by a model's opinion. The three properties under test are:

  1. every rendered claim traces to a `trend_signals` row id, and the persisted
     `research_findings` row carries those ids so the trace survives the
     message scrolling away;
  2. a section with nothing in it renders an explicit "no data" line rather than
     vanishing, because a vanished section and an empty one look identical to a
     reader and mean opposite things;
  3. nothing in the assembly path can make a model call -- proven by AST, not by
     reading the file and trusting it.
"""

from __future__ import annotations

import ast
import datetime as dt
import pathlib

import pytest

from connectors.fakes import FakeNotificationPort
from connectors.ports import NotificationPort
from research.digest import (
    DEFAULT_LOOKBACK_HOURS,
    DigestModel,
    TrendEntry,
    build_digest,
    deliver_digest,
    render_digest,
)

DIGEST_SOURCE = pathlib.Path(__file__).resolve().parents[1] / "research" / "digest.py"


def _seed(conn, identifier, stage, ratio, uses_30d=1234, age_hours=1):
    row = conn.execute(
        "INSERT INTO trend_signals "
        "(platform, kind, identifier, uses_48h, uses_30d, velocity_ratio, stage, detected_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, now() - make_interval(hours => %s)) "
        "RETURNING id",
        ("tiktok", "hashtag", identifier, None, uses_30d, ratio, stage, age_hours),
    ).fetchone()
    return row[0]


# ---------------------------------------------------------------------------
# Traceability
# ---------------------------------------------------------------------------


def test_every_entry_carries_the_row_it_came_from(clean_b5_tables):
    conn = clean_b5_tables
    ids = {
        _seed(conn, "alpha", "rising", 2.4),
        _seed(conn, "beta", "peak", 1.0),
        _seed(conn, "gamma", "saturated", 0.3),
    }
    model = build_digest(conn, None)
    assert {e.row_id for e in model.trends} == ids


def test_an_entry_cannot_be_constructed_without_a_row_id():
    """
    The traceability contract, enforced by the type rather than by review. If
    `row_id` had a default there would be a path by which an untraceable claim
    reaches the rendered text, and nothing would fail when it did.
    """
    with pytest.raises(Exception):
        TrendEntry(identifier="x", kind="hashtag", platform="tiktok", stage="peak")


def test_every_named_trend_in_the_text_carries_its_row_id(clean_b5_tables):
    conn = clean_b5_tables
    _seed(conn, "alpha", "rising", 2.4)
    _seed(conn, "beta", "saturated", 0.2)
    model = build_digest(conn, None)
    text = render_digest(model)

    for entry in model.trends:
        assert entry.identifier in text
        assert f"[#{entry.row_id}]" in text
        # And on the SAME line -- an id elsewhere in the message is not a trace.
        line = next(ln for ln in text.splitlines() if entry.identifier in ln)
        assert f"[#{entry.row_id}]" in line
        assert entry.stage in line


def test_the_persisted_finding_carries_the_source_row_ids(clean_b5_tables):
    conn = clean_b5_tables
    ids = {_seed(conn, "alpha", "rising", 2.4), _seed(conn, "beta", "peak", 1.05)}
    notifier = FakeNotificationPort()
    finding_id, model = deliver_digest(conn, None, notifier)

    source_type, summary, tags = conn.execute(
        "SELECT source_type, summary, tags FROM research_findings WHERE id = %s",
        (finding_id,),
    ).fetchone()
    assert source_type == "digest"
    assert summary == render_digest(model)
    assert set(tags) == ids


def test_the_notifier_is_paged_exactly_once(clean_b5_tables):
    conn = clean_b5_tables
    _seed(conn, "alpha", "rising", 2.4)
    notifier = FakeNotificationPort()
    finding_id, _model = deliver_digest(conn, None, notifier)

    assert len(notifier.pages) == 1
    assert notifier.pages[0]["meta"]["finding_id"] == finding_id
    assert isinstance(notifier, NotificationPort)


def test_the_finding_is_persisted_before_the_page_is_attempted(clean_b5_tables):
    """
    Order matters: a page that fails must not cost the artefact. The other order
    loses the digest on any notification failure, and a research run whose only
    output was a message that never arrived produced nothing at all.
    """
    conn = clean_b5_tables
    _seed(conn, "alpha", "rising", 2.4)
    notifier = FakeNotificationPort(fail_mode="timeout")

    with pytest.raises(TimeoutError):
        deliver_digest(conn, None, notifier)

    # The monolith AND the per-section structured rows all exist despite the
    # failed page -- both artefacts are persisted before the notifier is
    # touched, for the same reason.
    assert conn.execute(
        "SELECT count(*) FROM research_findings WHERE source_type = 'digest'"
    ).fetchone()[0] == 1
    assert conn.execute(
        "SELECT count(*) FROM research_findings WHERE source_type = 'digest_trend'"
    ).fetchone()[0] == 1


# ---------------------------------------------------------------------------
# Structural quality
# ---------------------------------------------------------------------------


def test_an_empty_section_renders_explicitly_rather_than_vanishing(clean_b5_tables):
    conn = clean_b5_tables
    model = build_digest(conn, None)
    text = render_digest(model)

    assert model.trends == []
    assert "TRENDS" in text
    assert "No trend signals staged" in text


def test_an_empty_digest_is_still_persisted_and_still_paged(clean_b5_tables):
    """
    Silence is a finding. If an empty digest were suppressed, "the ingest broke
    three weeks ago" and "it was a quiet three weeks" would look the same from
    the operator's phone -- which is the failure T-04-03 names.
    """
    conn = clean_b5_tables
    notifier = FakeNotificationPort()
    finding_id, model = deliver_digest(conn, None, notifier)
    assert model.trends == []
    assert len(notifier.pages) == 1
    assert conn.execute(
        "SELECT tags FROM research_findings WHERE id = %s", (finding_id,)
    ).fetchone()[0] == []


def test_a_null_count_renders_as_absent_not_as_zero():
    """
    `uses_30d` is NULL when the source supplied no honest count for the window.
    Printing `0` would turn an absent measurement into a measured zero -- the
    exact laundering the velocity refusal exists to prevent, arriving through
    the renderer instead.
    """
    model = DigestModel(
        generated_at=dt.datetime(2026, 9, 4, tzinfo=dt.timezone.utc),
        trends=[
            TrendEntry(row_id=1, identifier="alpha", kind="hashtag", platform="tiktok",
                       stage="rising", velocity_ratio=2.0, uses_30d=None)
        ],
    )
    text = render_digest(model)
    assert "no 30d count" in text
    assert "0 uses/30d" not in text


def test_an_unmeasured_ratio_renders_as_unmeasured():
    model = DigestModel(
        generated_at=dt.datetime(2026, 9, 4, tzinfo=dt.timezone.utc),
        trends=[
            TrendEntry(row_id=1, identifier="alpha", kind="hashtag", platform="tiktok",
                       stage="peak", velocity_ratio=None)
        ],
    )
    assert "unmeasured" in render_digest(model)


def test_rendering_is_deterministic():
    """
    Same model in, same bytes out. This is what "no LLM in assembly" buys, and
    it is what makes the digest reviewable at all.
    """
    model = DigestModel(
        generated_at=dt.datetime(2026, 9, 4, 8, 30, tzinfo=dt.timezone.utc),
        trends=[
            TrendEntry(row_id=7, identifier="alpha", kind="hashtag", platform="tiktok",
                       stage="rising", velocity_ratio=2.4, uses_30d=1234)
        ],
    )
    assert render_digest(model) == render_digest(model)


def test_rising_signals_lead_the_section(clean_b5_tables):
    conn = clean_b5_tables
    _seed(conn, "gamma", "saturated", 0.3)
    _seed(conn, "alpha", "rising", 2.4)
    _seed(conn, "beta", "peak", 1.0)
    model = build_digest(conn, None)
    assert [e.stage for e in model.trends] == ["rising", "peak", "saturated"]


def test_rows_outside_the_lookback_window_are_not_claimed_as_current(clean_b5_tables):
    conn = clean_b5_tables
    fresh = _seed(conn, "fresh", "rising", 2.0, age_hours=1)
    _seed(conn, "stale", "rising", 2.0, age_hours=DEFAULT_LOOKBACK_HOURS + 5)
    model = build_digest(conn, None)
    assert [e.row_id for e in model.trends] == [fresh]


def test_a_hostile_identifier_is_stored_and_rendered_verbatim(clean_b5_tables):
    """
    T-04-02: trend identifiers are third-party strings. They are stored
    verbatim and rendered verbatim; escaping is `notify/telegram.py`'s job and
    happens exactly once, at the transport that needs it. Pre-escaping here
    would double-escape and turn an `&` into visible noise.
    """
    conn = clean_b5_tables
    nasty = "<b>pwn</b> & \"quotes\""
    _seed(conn, nasty, "rising", 2.0)
    text = render_digest(build_digest(conn, None))
    assert nasty in text
    assert "&amp;" not in text


# ---------------------------------------------------------------------------
# No model call anywhere in assembly -- by AST, not by trust
# ---------------------------------------------------------------------------


def test_the_digest_module_makes_no_agent_or_model_call():
    """
    Generated prose is the one thing that can make a digest look valuable while
    containing nothing, and a digest whose value cannot be checked manufactures
    the feeling of being informed. So the absence is enforced structurally.

    AST rather than grep, for the reason `tests/test_permission_discipline.py`
    gives: prose ABOUT a forbidden thing must stay free, or the obvious fix is
    to delete the explanation.
    """
    tree = ast.parse(DIGEST_SOURCE.read_text(encoding="utf-8"))

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    forbidden = ("claude", "anthropic", "agents", "orchestrator.agent_stage", "openai")
    offenders = [m for m in imported if any(f in m.lower() for f in forbidden)]
    assert not offenders, f"digest assembly imports a model path: {offenders}"

    called = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert "run_structured_call" not in called
    assert "query" not in called


# ===========================================================================
# 04-02: the full digest -- competitor outliers, trusted patterns,
# own-performance movement. Extends the model and renderer above rather than
# duplicating them.
#
# Criterion 1 ("a digest the operator would actually read") is subjective. Its
# checkable proxy lives in `test_every_claim_line_traces_to_a_row` below: every
# claim line carries a resolvable row reference AND the entities rendered on
# that line are the referenced row's own. That is the phase's answer to the
# criterion and it must never be diluted into a word count or a
# "contains a number" check -- both of which a fabricated line passes.
# ===========================================================================

import re  # noqa: E402
from decimal import Decimal  # noqa: E402

from config import settings  # noqa: E402
from research.digest import (  # noqa: E402
    MOVEMENT_WINDOW_DAYS,
    OUTLIER_MIN_SCORE,
    OutlierEntry,
)
from research.scoring import compute_outlier_scores  # noqa: E402
from research.tagging import tag_posts  # noqa: E402
from tests.seeded_research import SEED_NOW, seed_research  # noqa: E402
from tests.test_tagging import COMBO_A, COMBO_C, FakeClassifier  # noqa: E402

TT_PREFIX = "https://www.tiktok.com/@crossposter/video/"
CROSS_BEST = f"{TT_PREFIX}1006"  # 30,000 views -> 12.0x its TikTok median
CROSS_MEDIAN_YT = "https://www.youtube.com/watch?v=cross0003"  # exactly 1.0x

CLAIM_LINE = re.compile(r"^ {2}(?P<body>\S.*)$")
REFERENCE = re.compile(r"\[#(?:(?P<kind>post|posts|pub):)?(?P<ids>[\d,]+)\]$")


def _full_digest(conn, monkeypatch, *, tag=True, score=True):
    """Seed, score, tag, and build the whole digest for the seeded asset."""
    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("1000.00"), 7))
    seeded = seed_research(conn)
    if score:
        compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)
    if tag:
        tag_posts(conn, seeded.asset_id, classifier=FakeClassifier(), now=SEED_NOW)
    return seeded


def _publish(conn, asset_id, *, platform, days_ago, handle=None):
    """One published publication on `platform`, `days_ago` old. Returns its id."""
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, 'active') RETURNING id",
        (asset_id, platform, handle or f"@own_{platform}_{days_ago}"),
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'published') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, idempotency_key, "
        "platform_post_id, ai_disclosed, status, published_at) "
        "VALUES (%s, %s, %s, %s, true, 'published', %s) RETURNING id",
        (
            item_id,
            channel_id,
            f"{item_id}:{channel_id}",
            f"post-{item_id}",
            SEED_NOW - dt.timedelta(days=days_ago),
        ),
    ).fetchone()[0]


def _reading(conn, publication_id, metric_name, value, *, days_ago):
    conn.execute(
        "INSERT INTO metrics_timeseries (publication_id, metric_name, value, collected_at) "
        "VALUES (%s, %s, %s, %s)",
        (publication_id, metric_name, value, SEED_NOW - dt.timedelta(days=days_ago)),
    )


def _claim_lines(text):
    """Every indented body line: the lines that make a claim about a row."""
    return [
        m.group("body")
        for m in (CLAIM_LINE.match(line) for line in text.splitlines())
        if m
    ]


# ---------------------------------------------------------------------------
# Competitor outliers
# ---------------------------------------------------------------------------


def test_the_outlier_section_carries_scores_names_urls_and_tags(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)

    by_url = {e.url: e for e in model.competitor_outliers}
    assert CROSS_BEST in by_url
    best = by_url[CROSS_BEST]
    assert best.row_id == seeded.post_id(CROSS_BEST)
    assert best.competitor_id == seeded.competitors["cross"]
    assert best.competitor_name == "Crossposter"
    assert best.platform == "tiktok"
    assert best.outlier_score == pytest.approx(12.0)
    assert best.views == pytest.approx(30000.0)
    # Tagged posts carry their five layers into the digest. `cross0005` is
    # YouTube's 12x post and carries COMBO_C; note it is an outlier on its OWN
    # platform's median, which is the grain the whole phase turns on.
    assert by_url["https://www.youtube.com/watch?v=cross0005"].tags == COMBO_C
    # And COMBO_A's five posts are all AT OR BELOW their own medians, so the
    # digest's best-evidenced pattern contributes no outliers at all -- the two
    # sections are threshold-gated independently and deliberately.
    assert not {e.url for e in model.competitor_outliers} & {
        f"{TT_PREFIX}1001",
        f"{TT_PREFIX}1002",
        f"{TT_PREFIX}1003",
    }
    assert COMBO_A  # imported for the pattern tests below; asserted here as used


def test_outliers_are_ordered_by_score(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)

    scores = [e.outlier_score for e in model.competitor_outliers]
    assert scores == sorted(scores, reverse=True)
    assert scores[0] == pytest.approx(12.0)


def test_a_post_at_or_below_its_own_median_is_not_an_outlier(
    clean_b5_tables, monkeypatch
):
    """
    `OUTLIER_MIN_SCORE` is 1.0 by DEFINITION, not by tuning: at 1.0 the post
    performed exactly at its account's own median, and a "breakthrough" list
    containing median posts is a list of every post.
    """
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)

    assert OUTLIER_MIN_SCORE == 1.0
    assert all(e.outlier_score > 1.0 for e in model.competitor_outliers)
    urls = {e.url for e in model.competitor_outliers}
    assert f"{TT_PREFIX}1001" not in urls  # 0.36x
    assert CROSS_MEDIAN_YT not in urls  # exactly 1.0x


def test_a_refused_partition_contributes_no_outliers(clean_b5_tables, monkeypatch):
    """
    Threshold gating, end to end: scored at min_n=6, `cross`/youtube refuses, so
    its 12x post -- tied for the highest multiple in the seed -- is ABSENT from
    the digest rather than present with a caveat.
    """
    conn = clean_b5_tables
    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("1000.00"), 7))
    seeded = seed_research(conn)
    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=6)
    tag_posts(conn, seeded.asset_id, classifier=FakeClassifier(), now=SEED_NOW)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)

    assert {e.platform for e in model.competitor_outliers} == {"tiktok"}
    assert "https://www.youtube.com/watch?v=cross0005" not in {
        e.url for e in model.competitor_outliers
    }


def test_an_unscored_asset_renders_the_outlier_section_explicitly_empty(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch, score=False)

    text = render_digest(build_digest(conn, seeded.asset_id, now=SEED_NOW))

    assert "COMPETITOR OUTLIERS" in text
    assert "No competitor post above" in text


# ---------------------------------------------------------------------------
# Trusted patterns
# ---------------------------------------------------------------------------


def test_only_patterns_above_the_floor_reach_the_digest(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)

    assert [p.tags for p in model.trusted_patterns] == [COMBO_A]
    entry = model.trusted_patterns[0]
    assert (entry.examples, entry.creators) == (5, 2)
    assert len(entry.post_ids) == 5


def test_an_untagged_asset_renders_the_pattern_section_explicitly_empty(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch, tag=False)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)
    text = render_digest(model)

    assert "RECURRING PATTERNS" in text
    assert "No tag combination has reached" in text
    # An untagged outlier renders as UNTAGGED rather than as a plausible guess.
    assert model.competitor_outliers
    assert all(e.tags is None for e in model.competitor_outliers)
    assert "untagged" in text


# ---------------------------------------------------------------------------
# REQ-004: nothing is compared before its maturation window closes
# ---------------------------------------------------------------------------


def test_an_immature_publication_shows_no_numbers_and_no_delta(
    clean_b5_tables, monkeypatch
):
    """
    REQ-004, at the display layer. TikTok's window is 10 days; a 2-day-old post
    has readings, and they must not be COMPARED. It appears in a pending list
    with its age and nothing else.
    """
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    young = _publish(conn, seeded.asset_id, platform="tiktok", days_ago=2)
    _reading(conn, young, "tiktok.views", 5000.0, days_ago=0)
    _reading(conn, young, "tiktok.views", 1000.0, days_ago=1)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)
    text = render_digest(model)

    assert [p.row_id for p in model.pending_maturation] == [young]
    assert [p.row_id for p in model.own_performance] == []
    pending = model.pending_maturation[0]
    assert pending.maturation_days == 10
    assert pending.platform == "tiktok"

    line = next(ln for ln in text.splitlines() if f"[#pub:{young}]" in ln)
    assert "5,000" not in line and "5000" not in line
    assert "4,000" not in line and "4000" not in line


def test_a_matured_publication_shows_movement_against_the_prior_week(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    grown = _publish(conn, seeded.asset_id, platform="instagram", days_ago=30)
    _reading(conn, grown, "instagram.reach", 1200.0, days_ago=MOVEMENT_WINDOW_DAYS)
    _reading(conn, grown, "instagram.reach", 1850.0, days_ago=0)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)

    entry = next(p for p in model.own_performance if p.row_id == grown)
    movement = next(m for m in entry.metrics if m.metric_name == "instagram.reach")
    assert movement.latest == pytest.approx(1850.0)
    assert movement.prior == pytest.approx(1200.0)
    assert movement.delta == pytest.approx(650.0)

    line = next(
        ln
        for ln in render_digest(model).splitlines()
        if f"[#pub:{grown}]" in ln and "instagram.reach" in ln
    )
    assert "+650" in line


def test_a_single_reading_is_a_first_reading_not_a_zero_delta(
    clean_b5_tables, monkeypatch
):
    """
    One collection point is not "no movement". A rendered `+0` would assert a
    measured flat week that nobody measured.
    """
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    once = _publish(conn, seeded.asset_id, platform="instagram", days_ago=30)
    _reading(conn, once, "instagram.reach", 900.0, days_ago=0)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)

    movement = next(
        m for p in model.own_performance if p.row_id == once for m in p.metrics
    )
    assert movement.prior is None
    assert movement.delta is None
    line = next(
        ln for ln in render_digest(model).splitlines() if f"[#pub:{once}]" in ln
    )
    assert "first reading" in line
    assert "+0" not in line


def test_the_maturation_window_is_the_platforms_own_and_the_strictest_default(
    clean_b5_tables, monkeypatch
):
    """
    Instagram matures at 3 days, TikTok at 10. A 5-day-old post on each must
    split -- one compared, one pending. An unknown platform takes the LONGEST
    known window, not the shortest (the 03-05 strictest-not-loosest lesson).
    """
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    ig = _publish(conn, seeded.asset_id, platform="instagram", days_ago=5)
    tt = _publish(conn, seeded.asset_id, platform="tiktok", days_ago=5)
    unknown = _publish(conn, seeded.asset_id, platform="threads", days_ago=5)
    for pub in (ig, tt, unknown):
        _reading(conn, pub, "x.views", 100.0, days_ago=0)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)

    assert [p.row_id for p in model.own_performance] == [ig]
    assert {p.row_id for p in model.pending_maturation} == {tt, unknown}
    assert (
        next(p.maturation_days for p in model.pending_maturation if p.row_id == unknown)
        == 10
    )


def test_an_asset_with_no_publications_renders_the_section_explicitly_empty(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)

    text = render_digest(build_digest(conn, seeded.asset_id, now=SEED_NOW))

    assert "OWN PERFORMANCE" in text
    assert "No publication has passed its maturation window" in text


# ---------------------------------------------------------------------------
# Traceability -- the criterion-1 proxy
# ---------------------------------------------------------------------------


def _resolve(model):
    """Reference token -> the entity it must be describing."""
    resolved = {}
    for entry in model.trends:
        resolved[("trend", entry.row_id)] = entry
    for entry in model.competitor_outliers:
        resolved[("post", entry.row_id)] = entry
    for entry in model.own_performance:
        resolved[("pub", entry.row_id)] = entry
    for entry in model.pending_maturation:
        resolved[("pub", entry.row_id)] = entry
    for entry in model.trusted_patterns:
        resolved[("posts", tuple(sorted(entry.post_ids)))] = entry
    return resolved


def test_every_claim_line_traces_to_a_row(clean_b5_tables, monkeypatch):
    """
    THE criterion-1 test. Two halves, and both are needed:

    1. every indented claim line carries a reference token, and that token
       resolves to a row the model actually read;
    2. the entities rendered ON that line -- the competitor's name, its url, the
       platform, the trend identifier, the pattern's tag values -- are the
       referenced row's OWN.

    Half 1 alone is passed by a fabricated line that borrows a real id. Half 2
    alone is passed by a line with no id at all. Together they leave no way to
    render a sentence with nothing behind it.

    Mutation-verified: a hardcoded invented competitor line added to
    `render_digest` turns this red.
    """
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    _seed(conn, "solderasmr", "rising", 2.4)
    matured = _publish(conn, seeded.asset_id, platform="instagram", days_ago=30)
    _reading(conn, matured, "instagram.reach", 1200.0, days_ago=MOVEMENT_WINDOW_DAYS)
    _reading(conn, matured, "instagram.reach", 1850.0, days_ago=0)
    young = _publish(conn, seeded.asset_id, platform="tiktok", days_ago=1)
    _reading(conn, young, "tiktok.views", 10.0, days_ago=0)

    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)
    text = render_digest(model)
    resolved = _resolve(model)

    claims = [body for body in _claim_lines(text) if not body.startswith("No ")]
    assert len(claims) >= 5, "the fixture must actually exercise every section"

    for body in claims:
        match = REFERENCE.search(body)
        assert match is not None, f"claim line with no row reference: {body!r}"
        kind = match.group("kind") or "trend"
        ids = tuple(int(x) for x in match.group("ids").split(","))
        key = (kind, ids if kind == "posts" else ids[0])
        assert key in resolved, f"line references a row the model never read: {body!r}"

        entry = resolved[key]
        if kind == "post":
            quoted = re.search(r'"(.*)"', body)
            assert quoted is not None, body
            assert quoted.group(1) == entry.competitor_name, body
            assert entry.url in body, body
            assert entry.platform in body, body
        elif kind == "pub":
            assert entry.platform in body, body
        elif kind == "posts":
            for value in entry.tags.values():
                assert value in body, body
        else:
            assert entry.identifier in body, body


def test_the_traceability_checker_would_actually_catch_an_invention(
    clean_b5_tables, monkeypatch
):
    """
    Guards the test above against being vacuous, the way 04-01's grounding check
    guards its own subset assertion. Feeds the same checker the two shapes an
    invented line can take and asserts both are rejected.
    """
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)
    resolved = _resolve(model)

    borrowed_id = '[9.90x] "Rival Studios" on tiktok https://rival.example/1 [#post:424242]'
    match = REFERENCE.search(borrowed_id)
    assert match is not None
    assert ("post", int(match.group("ids"))) not in resolved

    no_id = "Competitors are leaning into shorter hooks this week."
    assert REFERENCE.search(no_id) is None

    # And the third shape: a REAL id with somebody else's name on the line.
    real = next(iter(model.competitor_outliers))
    swapped = f'[2.00x] "Rival Studios" on {real.platform} {real.url} [#post:{real.row_id}]'
    quoted = re.search(r'"(.*)"', swapped)
    assert quoted.group(1) != real.competitor_name


def test_an_outlier_entry_cannot_be_built_without_its_row_id():
    with pytest.raises(Exception):
        OutlierEntry(
            competitor_id=1,
            competitor_name="x",
            platform="tiktok",
            url="https://x",
            outlier_score=2.0,
        )


def test_the_persisted_finding_carries_ids_from_every_section(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    _seed(conn, "solderasmr", "rising", 2.4)
    matured = _publish(conn, seeded.asset_id, platform="instagram", days_ago=30)
    _reading(conn, matured, "instagram.reach", 1200.0, days_ago=0)

    finding_id, model = deliver_digest(
        conn, seeded.asset_id, FakeNotificationPort(), now=SEED_NOW
    )

    tags = conn.execute(
        "SELECT tags FROM research_findings WHERE id = %s", (finding_id,)
    ).fetchone()[0]
    assert set(tags) == set(model.row_ids)
    assert model.trends and model.competitor_outliers and model.trusted_patterns
    for entry in model.trends:
        assert entry.row_id in tags
    for entry in model.competitor_outliers:
        assert entry.row_id in tags
    for entry in model.trusted_patterns:
        assert set(entry.post_ids) <= set(tags)
    assert matured in tags


def test_the_delivered_event_breaks_the_ids_down_by_table(clean_b5_tables, monkeypatch):
    """
    `tags` is a flat list of ints -- 04-01's contract, and ambiguous across
    tables on its own. The event log carries the qualified form, so an id in the
    persisted digest can always be resolved back to the table it came from.
    """
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    matured = _publish(conn, seeded.asset_id, platform="instagram", days_ago=30)
    _reading(conn, matured, "instagram.reach", 1200.0, days_ago=0)
    deliver_digest(conn, seeded.asset_id, FakeNotificationPort(), now=SEED_NOW)

    detail = conn.execute(
        "SELECT detail FROM events WHERE category = 'research.digest_delivered' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert set(detail["source_rows"]) >= {
        "trend_signals",
        "competitor_posts",
        "publications",
    }
    assert matured in detail["source_rows"]["publications"]


def test_the_digest_still_makes_no_model_call_after_gaining_three_sections():
    """
    The AST guard above, restated for what 04-02 added: `research/tagging.py`
    holds this phase's only model call, and the digest must reach its OUTPUT
    (`trusted_patterns`) without ever reaching its INPUT (`tag_posts`).
    """
    tree = ast.parse(DIGEST_SOURCE.read_text(encoding="utf-8"))
    called = {
        node.func.attr
        if isinstance(node.func, ast.Attribute)
        else getattr(node.func, "id", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert "tag_posts" not in called
    assert "compute_outlier_scores" not in called


# ===========================================================================
# T-04-02, closed at the layer it actually lives at: LINE STRUCTURE
#
# The register's declared mitigation was "escaping delegated to
# notify/telegram.py". That escaping is real and it is at the wrong layer:
# HTML-escaping a string does not touch the newline inside it, and the digest
# is `"\n".join(lines)` with a POSITIONAL traceability contract -- a two-space
# indent IS a claim about a row. So a third-party string carrying a newline
# plus a well-formed `[#<n>]` token emits an extra line the operator reads as a
# fact, AND satisfies `test_every_claim_line_traces_to_a_row`, which is the one
# test whose whole purpose is catching a fabricated claim.
#
# The control is the model boundary (`SingleLine`) -- not the renderer, and not
# these tests.
# ===========================================================================

import types  # noqa: E402
import typing  # noqa: E402
from typing import Annotated, get_args, get_origin  # noqa: E402

from pydantic import AfterValidator  # noqa: E402
from pydantic import BaseModel as _PydanticBaseModel  # noqa: E402

import research.digest as digest_module  # noqa: E402
from research.digest import (  # noqa: E402
    MetricMovement,
    PatternEntry,
    PendingEntry,
    PerformanceEntry,
    SkippedSource,
    _single_line,
)

#: A line shaped EXACTLY like a real trend claim, to be smuggled BETWEEN two
#: newlines. Both newlines are load-bearing and the second one is the part a
#: first attempt at this test missed:
#:
#: The identifier is interpolated MID-LINE (`#{identifier} on {platform} - ...`),
#: so a payload with a leading newline only splits the real line in two and the
#: forged half ends up with ` on tiktok - 2.00x baseline...[#<real id>]` glued to
#: its tail -- ugly, but it still ends in a resolvable reference, so a checker
#: counting referenced claim lines sees one line and passes. Closing the payload
#: with a second newline pushes the real line's remainder onto a THIRD,
#: unindented line and leaves the forged line clean, complete, and terminated by
#: a `[#<n>]` token of the attacker's choosing.
#:
#: Found by mutation: with the one-newline payload, removing the sanitiser from
#: `TrendEntry.identifier` left this test GREEN.
FORGED_TREND_LINE = (
    "  [rising] #totallyreal on tiktok - 99.00x baseline, 9,999,999 uses/30d"
)


def _row_claim_lines(text: str) -> list[str]:
    """
    Indented lines that ALSO carry a row reference -- the ones a reader takes
    as a fact about a stored row, and exactly the shape a forged line imitates.

    Narrower than `_claim_lines`, which also matches the honest "No competitor
    post above 1.0x..." empty-section lines. Those carry no reference token by
    design (they are statements about the absence of rows), so counting them
    here would drown the signal.
    """
    return [body for body in _claim_lines(text) if REFERENCE.search(body)]


def _section_lines(text: str, header: str) -> list[str]:
    """
    One section's own lines: everything between its header and the blank line
    that ends it. One line per row the model read, or one explicit empty-section
    line -- nothing else may appear there.

    COUNTING THE SECTION'S LINES is the assertion that actually holds, and
    `_row_claim_lines` is not a substitute for it. Mutation-found, twice: an
    injected newline splits the real line, and the half that keeps the
    `[#<n>]` suffix is whichever half the payload was placed before. Filter to
    "lines carrying a reference" and the OTHER half -- a real, indented,
    reference-less line an operator still reads as a claim -- is silently
    dropped from the count, so the forged line lands in the slot the real one
    vacated and the count stays at one.
    """
    return text.split(header + "\n", 1)[1].split("\n\n", 1)[0].splitlines()


def _trends_section(text: str) -> list[str]:
    return _section_lines(text, "TRENDS")


def test_a_hostile_identifier_cannot_forge_an_extra_claim_line(clean_b5_tables):
    """
    `identifier` is `hashtagName` off TikTok's trending surface. Anyone can
    create a hashtag, so this is attacker-INFLUENCABLE input, not a
    hypothetical one.

    The payload borrows a REAL row id, so the forged line resolves: it would
    have satisfied `test_every_claim_line_traces_to_a_row` in both halves --
    reference present, reference resolvable -- which is precisely why the
    renderer, not the test, had to become the control.

    Mutation-verified: dropping `AfterValidator(_single_line)` from
    `TrendEntry.identifier` turns this red with two lines in the TRENDS section.
    """
    conn = clean_b5_tables
    borrowed = _seed(conn, "innocuous", "rising", 3.0)
    row_id = _seed(
        conn,
        f"alpha\n{FORGED_TREND_LINE} [#{borrowed}]\ntail",
        "rising",
        2.0,
    )

    text = render_digest(build_digest(conn, None))
    section = _trends_section(text)

    assert len(section) == 2, (
        f"a third-party string added a line to the TRENDS section: {section}"
    )
    assert section[0].endswith(f"[#{borrowed}]"), section
    assert section[1].endswith(f"[#{row_id}]"), section
    # And nothing landed in another section either.
    assert _row_claim_lines(text) == [line[2:] for line in section]

    # The hostile content is still VISIBLE rather than silently dropped --
    # folded onto the one line it belongs to, where an operator can see what
    # the source actually said.
    assert any("totallyreal" in line for line in section)


def test_a_hostile_competitor_name_or_url_cannot_forge_a_claim_line():
    """
    The same vector through the other two third-party strings the renderer
    interpolates. `CompetitorPostExtract.url` enforces an `https://` prefix and
    a `min_length`; it constrains no character set, so a newline survives it.
    """
    # Same two-newline shape as FORGED_TREND_LINE, and borrowing row 9's own
    # reference so the forged line resolves.
    forged = (
        '\n  [42.00x] "ghost" on tiktok - 1,000,000 views - a/b/c/d/e - '
        "https://www.tiktok.com/@ghost/video/1 [#post:9]\ntail"
    )
    for hostile_name, hostile_url in (
        ("real" + forged, "https://www.tiktok.com/@real/video/9"),
        ("real", "https://www.tiktok.com/@real/video/9" + forged),
    ):
        model = DigestModel(
            asset_id=1,
            generated_at=dt.datetime(2026, 9, 5, tzinfo=dt.timezone.utc),
            competitor_outliers=[
                OutlierEntry(
                    row_id=9,
                    competitor_id=3,
                    competitor_name=hostile_name,
                    platform="tiktok",
                    url=hostile_url,
                    outlier_score=2.0,
                    views=10.0,
                )
            ],
        )
        section = _section_lines(render_digest(model), "COMPETITOR OUTLIERS")
        assert len(section) == 1, (
            f"a competitor name or url added a line to the section: {section}"
        )
        assert section[0].endswith("[#post:9]")
        assert "ghost" in section[0], "the hostile content must stay visible"


def test_the_fold_covers_the_separators_a_newline_only_replacement_misses():
    r"""
    `\n` is the obvious one and the only one an obvious fix would handle.
    `str.splitlines` -- which `_claim_lines`, `notify/telegram.py`'s chunker and
    any log reader use -- also breaks on `\r`, `\v`, `\f`, NEL (U+0085), LINE
    SEPARATOR (U+2028) and PARAGRAPH SEPARATOR (U+2029).

    Mutation-verified: narrowing `_LINE_BREAKERS` to `[\n]` turns this red on
    the `\r` case.
    """
    # ESCAPES, never literals: a raw U+2028 in a test file is invisible
    # in every editor and every diff, so a coverage claim written
    # with one is unreviewable.
    for breaker in ("\n", "\r", "\v", "\f", "\x85", "\u2028", "\u2029", "\x00"):
        folded = _single_line(f"a{breaker}b")
        assert folded == "a b", (breaker, folded)
        assert len(folded.splitlines()) == 1, breaker


# ---------------------------------------------------------------------------
# The scope of the control is DERIVED from the models, not listed in a test
# ---------------------------------------------------------------------------


def _sanitised(metadata) -> bool:
    return any(
        isinstance(m, AfterValidator) and m.func is _single_line for m in metadata
    )


def _bare_text_slots(annotation, path: str) -> list[str]:
    """
    Every place a `str` VALUE can sit in `annotation` without the fold applied.

    Dict KEYS are deliberately excluded: the only `dict[str, ...]` fields here
    are the five-layer tag maps, whose keys come from `research.tagging.LAYERS`
    -- this project's own constants -- and the renderer reads them by
    subscripting with a `LAYERS` value rather than by printing them.
    """
    origin = get_origin(annotation)
    if origin is Annotated:
        base, *metadata = get_args(annotation)
        if base is str:
            return [] if _sanitised(metadata) else [path]
        return _bare_text_slots(base, path)
    if annotation is str:
        return [path]
    if origin is dict:
        _key, value = get_args(annotation)
        return _bare_text_slots(value, f"{path}[value]")
    if origin in (list, tuple, set, frozenset):
        found: list[str] = []
        for index, arg in enumerate(get_args(annotation)):
            if arg is Ellipsis:
                continue
            found += _bare_text_slots(arg, f"{path}[{index}]")
        return found
    if origin in (typing.Union, types.UnionType):
        found = []
        for arg in get_args(annotation):
            found += _bare_text_slots(arg, path)
        return found
    return []


def test_every_free_text_field_on_the_digest_models_is_single_line():
    """
    The scope of the fold is DERIVED from the models rather than listed here,
    so it cannot be outlived.

    A hand-maintained list of "the fields that need sanitising" is a list
    somebody has to remember to extend, and the failure mode of "remembered" is
    silent -- the same argument `research/worker_launch.py` makes for an
    allowlist over a denylist. Add a `str` field to any model in
    `research/digest.py` without the `SingleLine` annotation and this fails,
    naming it.

    Mutation-verified: reverting `SkippedSource.detail` to a bare `str` turns
    this red naming `SkippedSource.detail`, and reverting `PatternEntry.tags`
    to `dict[str, str]` names `PatternEntry.tags[value]`.
    """
    models = [
        DigestModel,
        MetricMovement,
        OutlierEntry,
        PatternEntry,
        PendingEntry,
        PerformanceEntry,
        SkippedSource,
        TrendEntry,
    ]
    # The model list above must itself be complete, and is checked the same way
    # rather than trusted.
    discovered = {
        obj
        for obj in vars(digest_module).values()
        if isinstance(obj, type)
        and issubclass(obj, _PydanticBaseModel)
        and obj.__module__ == digest_module.__name__
    }
    assert discovered == set(models), (
        "a pydantic model was added to research/digest.py without being covered "
        f"here: {sorted(m.__name__ for m in discovered.symmetric_difference(models))}"
    )

    unsanitised: list[str] = []
    for model in models:
        for name, field in model.model_fields.items():
            annotation = field.annotation
            if field.metadata:
                annotation = Annotated[tuple([annotation, *field.metadata])]
            unsanitised += _bare_text_slots(annotation, f"{model.__name__}.{name}")

    assert not unsanitised, (
        "these digest fields carry free text into a rendered line without the "
        f"newline fold, so a third-party string can forge a claim: {unsanitised}"
    )


# ===========================================================================
# The structured write side: what the STRATEGY reader receives
#
# `strategy/cmo.py::load_findings` truncates every summary to ~400 chars. The
# monolithic digest row leads with a header and (on a degraded run) SOURCE
# SKIPPED lines, so the strategy's whole view of a week's research was
# housekeeping. The fix is on the WRITE side: one self-contained row per
# finding, substance first, each under the reader's cap, with the skip lines
# in ONE housekeeping row that is never read ahead of substance.
# ===========================================================================

from research.digest import (  # noqa: E402
    SKIPS_FINDING_SOURCE,
    STRUCTURED_SUMMARY_CHARS,
    STRUCTURED_TOP_N,
    persist_section_findings,
)

STRUCTURED_SOURCE_TYPES = (
    "digest_trend",
    "digest_outlier",
    "digest_pattern",
    "digest_performance",
)


def _structured_rows(conn):
    """Every structured finding, in the order `strategy/cmo.py` reads them."""
    return conn.execute(
        "SELECT id, source_type, summary, tags FROM research_findings "
        "WHERE source_type <> 'digest' "
        "ORDER BY discovered_at DESC, id DESC"
    ).fetchall()


def test_every_section_persists_self_contained_rows_under_the_reader_cap(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    _seed(conn, "solderasmr", "rising", 2.4)
    matured = _publish(conn, seeded.asset_id, platform="instagram", days_ago=30)
    _reading(conn, matured, "instagram.reach", 1200.0, days_ago=MOVEMENT_WINDOW_DAYS)
    _reading(conn, matured, "instagram.reach", 1850.0, days_ago=0)

    deliver_digest(conn, seeded.asset_id, FakeNotificationPort(), now=SEED_NOW)

    rows = _structured_rows(conn)
    by_type = {}
    for _id, source_type, summary, tags in rows:
        by_type.setdefault(source_type, []).append((summary, tags))
        # THE property under test: the whole claim survives the read-side
        # truncation, so what the CMO sees is the finding, not its header.
        assert len(summary) <= STRUCTURED_SUMMARY_CHARS, summary
    for source_type in STRUCTURED_SOURCE_TYPES:
        assert source_type in by_type, f"no {source_type} rows were persisted"

    # Each row is traceable exactly as the digest line it mirrors is: the
    # trace token is INSIDE the 400-char window, and tags carry the ids.
    for summary, tags in by_type["digest_trend"]:
        assert re.search(r"\[#\d+\]$", summary), summary
        assert tags, summary
    for summary, tags in by_type["digest_outlier"]:
        assert re.search(r"\[#post:\d+\]$", summary), summary
    for summary, tags in by_type["digest_pattern"]:
        assert re.search(r"\[#posts:[\d,]+\]$", summary), summary
    for summary, tags in by_type["digest_performance"]:
        assert re.search(r"\[#pub:\d+\]$", summary), summary
        # REQ-004 at this layer too: only MATURED publications get numbers.
        assert "matured" in summary


def test_skip_lines_land_in_one_housekeeping_row_behind_the_substance(
    clean_b5_tables, monkeypatch
):
    """
    The original defect, inverted and pinned: SOURCE SKIPPED text rendered
    FIRST in the one row the CMO read, so housekeeping was all the strategy
    ever saw. Now the skips are one row, and in the reader's newest-first
    order every substantive row comes before it.
    """
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)

    deliver_digest(
        conn,
        seeded.asset_id,
        FakeNotificationPort(),
        now=SEED_NOW,
        skipped_sources=[
            SkippedSource(source="scrape", reason="no_proxy_configured"),
            SkippedSource(source="youtube", reason="YouTubeUnavailable"),
        ],
    )

    rows = _structured_rows(conn)
    types_in_read_order = [r[1] for r in rows]
    assert SKIPS_FINDING_SOURCE in types_in_read_order
    # Substance first: the housekeeping row is the LAST structured row the
    # newest-first reader reaches, never the first.
    assert types_in_read_order[-1] == SKIPS_FINDING_SOURCE
    skips_summary = rows[-1][2]
    assert "no_proxy_configured" in skips_summary
    assert len(skips_summary) <= STRUCTURED_SUMMARY_CHARS
    # And no substantive row leads with housekeeping text.
    for _id, source_type, summary, _tags in rows[:-1]:
        assert not summary.startswith("SOURCE SKIPPED"), summary
        assert not summary.startswith("HOUSEKEEPING"), summary


def test_the_monolith_reads_behind_every_structured_row(clean_b5_tables, monkeypatch):
    """
    The rendered digest survives (operators, re-reads, the paged message), but
    in the strategy reader's order it sits BEHIND the structured rows -- its
    header can no longer bury the findings.
    """
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)

    finding_id, model = deliver_digest(
        conn, seeded.asset_id, FakeNotificationPort(), now=SEED_NOW
    )

    rows = conn.execute(
        "SELECT id, source_type FROM research_findings "
        "ORDER BY discovered_at DESC, id DESC"
    ).fetchall()
    assert rows, "nothing persisted"
    assert rows[-1] == (finding_id, "digest"), (
        "the monolith must be the LAST row in the reader's order"
    )
    assert model.competitor_outliers, "fixture must exercise the outlier section"


def test_a_section_larger_than_the_cap_persists_only_the_top_rows(
    clean_b5_tables, monkeypatch
):
    """
    STRUCTURED_TOP_N is a LENGTH cap on the reader's window, not an evidence
    threshold: everything above it is still in the monolith and its tags.
    """
    conn = clean_b5_tables
    for i in range(STRUCTURED_TOP_N + 3):
        _seed(conn, f"trend{i}", "rising", 2.0 + i)

    deliver_digest(conn, None, FakeNotificationPort())

    count = conn.execute(
        "SELECT count(*) FROM research_findings WHERE source_type = 'digest_trend'"
    ).fetchone()[0]
    assert count == STRUCTURED_TOP_N


def test_an_oversized_finding_is_clipped_but_never_loses_its_trace():
    """
    The trace token is appended AFTER the body is clipped, so truncation can
    eat prose but never the row id -- an untraceable claim must stay
    unconstructable through arithmetic as well as through the models.
    """
    entry = TrendEntry(
        row_id=424242,
        identifier="x" * 600,
        kind="hashtag",
        platform="tiktok",
        stage="rising",
        velocity_ratio=2.0,
        uses_30d=10,
    )
    from research.digest import _trend_summary

    summary = _trend_summary(entry)
    assert len(summary) <= STRUCTURED_SUMMARY_CHARS
    assert summary.endswith("[#424242]")


def test_structured_rows_are_not_written_when_there_is_nothing_to_write(
    clean_b5_tables,
):
    """An empty digest persists the monolith alone -- no phantom findings."""
    conn = clean_b5_tables
    deliver_digest(conn, None, FakeNotificationPort())
    assert conn.execute(
        "SELECT count(*) FROM research_findings WHERE source_type <> 'digest'"
    ).fetchone()[0] == 0


def test_persist_section_findings_is_a_pure_function_of_the_model(
    clean_b5_tables, monkeypatch
):
    """Same model, same rows -- the writer adds nothing the model lacks."""
    conn = clean_b5_tables
    seeded = _full_digest(conn, monkeypatch)
    model = build_digest(conn, seeded.asset_id, now=SEED_NOW)

    ids = persist_section_findings(conn, seeded.asset_id, model)
    rows = conn.execute(
        "SELECT id FROM research_findings WHERE source_type <> 'digest' ORDER BY id"
    ).fetchall()
    assert [r[0] for r in rows] == sorted(ids)
    expected = (
        min(len(model.competitor_outliers), STRUCTURED_TOP_N)
        + min(len(model.trusted_patterns), STRUCTURED_TOP_N)
        + min(len(model.trends), STRUCTURED_TOP_N)
        + min(len(model.own_performance), STRUCTURED_TOP_N)
        + (1 if model.skipped_sources else 0)
    )
    assert len(ids) == expected
