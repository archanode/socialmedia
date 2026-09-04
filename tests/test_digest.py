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

    assert conn.execute("SELECT count(*) FROM research_findings").fetchone()[0] == 1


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
