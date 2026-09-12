"""
REQ-004's gate, and the three-way distinction between scored, deferred and
permanently excluded.

Why this file exists separately from test_learning_scoring.py
---------------------------------------------------------------
Because it is the file that would have caught the error. An earlier draft of
plan 06-01 treated `sync_stalled` as terminal for scoring. That is wrong --
migration 013's comment argues the split at length: `unreadable` stops POLLING,
`sync_stalled` stops REPORTING ONLY and clears itself the moment a reading lands
-- and it is wrong in a way that a suite of constructed data would happily
ratify. Nothing would have failed. Publications the metrics layer was still
actively collecting for would simply have left the reward pool, permanently and
silently, starving REQ-005's `n_obs` and REQ-019/REQ-020's evidence.

So the distinction gets its own file, its own name, and tests that assert BOTH
directions:

  * an `unreadable` publication with no series is excluded ONCE, permanently;
  * an `unreadable` publication that already holds a matured series is SCORED;
  * a `sync_stalled` publication is DEFERRED, is offered to the scorer again on
    the next run, and becomes scoreable the moment a reading lands.

The third is the one that proves the deferral is not an exclusion wearing a
softer word.

CONSTRUCTED DATA. Production holds zero `metrics_timeseries` rows and the two
publications it ever had were deleted from the platforms; every row here was
built by this file.
"""

from __future__ import annotations

import datetime as dt

import pytest

from learning.scoring import (
    NotYetMatured,
    ScoringUnmeasurable,
    score_newly_matured,
    score_publication,
)
from metrics import collector
from metrics.collector import (
    COLLECTION_ENDING_STATES,
    METRICS_STATE_SYNC_STALLED,
    METRICS_STATE_UNREADABLE,
)
from tests.test_learning_scoring import (
    NOW,
    WINSORIZE,
    construct_channel,
    construct_comparison_set,
    construct_publication,
    construct_reading,
)


def _prose_string_ids(tree) -> set[int]:
    """
    String constants that are PROSE: docstrings plus `raise`/`assert` text.

    The same delimitation `tests/test_audio_rights.py` established and
    `tests/test_scorecard_writer.py` reuses, restated here rather than imported
    so the two source checks below carry their own definition of what a module
    is allowed to SAY as opposed to what it is allowed to RUN. A check whose
    only available fix is "stop explaining the rule" is a check that deletes
    the rule.
    """
    import ast

    ids: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body:
            first = body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                ids.add(id(first.value))
        if isinstance(node, (ast.Raise, ast.Assert)):
            for child in ast.walk(node):
                if isinstance(child, ast.Constant) and isinstance(child.value, str):
                    ids.add(id(child))
    return ids


# ---------------------------------------------------------------------------
# 1. REQ-004: the gate itself
# ---------------------------------------------------------------------------


def test_a_day_two_tiktok_publication_cannot_reach_post_scores(clean_b5_tables):
    """
    Criterion 4, closed at the MECHANISM level.

    TikTok's window is 10 days `[E]`. The refusal happens before any read of the
    comparison set and before any write, so there is no path on which a
    provisional number becomes a row.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn, platform="tiktok")
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)

    young = construct_publication(conn, channel, days_ago=2.0)
    construct_reading(conn, young, 250.0, platform="tiktok")

    with pytest.raises(NotYetMatured) as caught:
        score_publication(conn, young, now=NOW, winsorize_fraction=WINSORIZE)

    message = str(caught.value)
    assert "tiktok" in message
    assert "10" in message, "the refusal must name the platform's window"
    assert "2.00 days" in message, "and the age it was asked about"
    assert (
        conn.execute(
            "SELECT count(*) FROM post_scores WHERE publication_id = %s", (young,)
        ).fetchone()[0]
        == 0
    )


def test_the_same_publication_scores_once_its_window_has_closed(clean_b5_tables):
    """
    The boundary is `published_at + MATURATION_DAYS[platform]`, imported. Day 11
    on TikTok scores; day 2 does not; and it is the SAME row.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn, platform="tiktok")
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)

    publication_id = construct_publication(conn, channel, days_ago=11.0)
    construct_reading(conn, publication_id, 250.0, platform="tiktok")

    two_days_in = NOW - dt.timedelta(days=9)
    with pytest.raises(NotYetMatured):
        score_publication(
            conn, publication_id, now=two_days_in, winsorize_fraction=WINSORIZE
        )

    score = score_publication(
        conn, publication_id, now=NOW, winsorize_fraction=WINSORIZE
    )
    assert score.publication_id == publication_id
    assert (
        conn.execute(
            "SELECT count(*) FROM post_scores WHERE publication_id = %s",
            (publication_id,),
        ).fetchone()[0]
        == 1
    )


def test_a_safety_pull_is_not_gated_on_maturation(clean_b5_tables):
    """
    REQ-004's second half, which is easy to lose: "An earlier reading may
    trigger a SAFETY PULL, never a strategy change."

    So the day-2 publication must remain fully actionable in the publish
    vocabulary while being unscoreable. Driven against the publications row
    itself, and asserted BOTH ways: the pull lands, and no `post_scores` row
    appears anywhere along the way.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn, platform="tiktok")
    young = construct_publication(conn, channel, days_ago=2.0)
    construct_reading(conn, young, 5.0, platform="tiktok")

    with pytest.raises(NotYetMatured):
        score_publication(conn, young, now=NOW, winsorize_fraction=WINSORIZE)

    # The safety pull: an operator-initiated state change on the publication,
    # available immediately and independent of the scoring gate.
    conn.execute(
        "UPDATE publications SET metrics_state = %s, metrics_state_reason = %s, "
        "metrics_state_at = %s WHERE id = %s",
        (
            METRICS_STATE_UNREADABLE,
            "CONSTRUCTED: safety pull at day 2, before any score existed",
            NOW,
            young,
        ),
    )
    state = conn.execute(
        "SELECT metrics_state, status FROM publications WHERE id = %s", (young,)
    ).fetchone()
    assert state[0] == METRICS_STATE_UNREADABLE
    assert state[1] == "published", (
        "REQ-001: publications.status is the publish path's idempotency "
        "vocabulary and a metrics decision may never edit it"
    )
    assert conn.execute("SELECT count(*) FROM post_scores").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 2. The exclusion set is IMPORTED, and holds one word
# ---------------------------------------------------------------------------


def test_the_scorer_applies_the_collectors_own_frozenset_by_identity():
    """
    IDENTITY, not equality. A copy would pass an equality check today and stop
    agreeing the moment somebody adds a third value upstream -- which is exactly
    the drift the import exists to prevent. Extending the frozenset in
    `metrics.collector` must extend the scorer with it, for free.
    """
    from learning import scoring

    assert scoring.COLLECTION_ENDING_STATES is collector.COLLECTION_ENDING_STATES
    assert COLLECTION_ENDING_STATES == frozenset(
        {METRICS_STATE_UNREADABLE, collector.METRICS_STATE_WITHDRAWN}
    )
    assert METRICS_STATE_SYNC_STALLED not in COLLECTION_ENDING_STATES


def test_the_scorer_spells_no_metrics_state_name_of_its_own():
    """
    A scorer carrying its own hardcoded terminal-state list permanently drops
    publications the metrics layer is still actively collecting for. The only
    durable defence is that no state name appears in the module at all -- so
    this asserts it against the SOURCE, which is the one place the rule can be
    broken without a behavioural test noticing.

    Docstrings are exempt: the module explains the rule, and a scan whose only
    fix is "stop explaining the rule" is a scan that deletes the rule
    (`tests/test_scorecard_writer.py`'s prose delimitation, same reasoning).
    """
    import ast
    import pathlib

    from learning import scoring

    source = pathlib.Path(scoring.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    prose = _prose_string_ids(tree)

    offenders = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in prose
        and node.value
        in (METRICS_STATE_UNREADABLE, METRICS_STATE_SYNC_STALLED)
    ]
    assert not offenders, (
        f"learning/scoring.py contains metrics-state string literals "
        f"{offenders} outside prose. The exclusion set is imported from "
        f"metrics.collector.COLLECTION_ENDING_STATES; a second copy is how the "
        f"two layers drift into disagreeing about which posts still have data "
        f"coming."
    )
    # Non-vacuity: the module DOES discuss these states in prose, so the
    # exemption is being exercised rather than trivially satisfied.
    assert METRICS_STATE_SYNC_STALLED in source


def test_the_scorer_never_uses_metrics_state_is_not_null_as_the_predicate():
    """
    `metrics_state IS NOT NULL` is `terminal_reported`, which is TRUE FOR EVERY
    STATE and gates the gap detector's reporting -- a different question with a
    different answer. `collection_stopped` is the one that asks "can another
    reading ever arrive", and it is the one the scorer must use.

    Checked over the module's non-prose string constants, i.e. its SQL. The
    module DOES name the wrong predicate in its docstring, in order to say why
    it is wrong, and a check that forbade that would have exactly one available
    fix: delete the explanation.
    """
    import ast
    import pathlib

    from learning import scoring

    tree = ast.parse(
        pathlib.Path(scoring.__file__).read_text(encoding="utf-8")
    )
    prose = _prose_string_ids(tree)
    offenders = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in prose
        and "metrics_state is not null" in node.value.lower()
    ]
    assert not offenders, (
        f"learning/scoring.py runs `metrics_state IS NOT NULL` as SQL: "
        f"{offenders}. That predicate is `terminal_reported` -- true for EVERY "
        f"state, including the one still being polled -- and using it as the "
        f"exclusion test drops publications the metrics layer is still "
        f"collecting for."
    )
    # Non-vacuity: the module discusses the wrong predicate in prose, so the
    # prose exemption is being exercised rather than trivially satisfied.
    assert (
        "metrics_state is not null"
        in pathlib.Path(scoring.__file__).read_text(encoding="utf-8").lower()
    )


# ---------------------------------------------------------------------------
# 3. Excluded, deferred, and the difference
# ---------------------------------------------------------------------------


def test_an_unreadable_publication_with_no_series_is_excluded_permanently(
    clean_b5_tables,
):
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)

    gone = construct_publication(
        conn, channel, days_ago=20.0, metrics_state=METRICS_STATE_UNREADABLE
    )

    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert [pid for pid, _ in outcome.excluded] == [gone]
    assert gone not in [pid for pid, _ in outcome.deferred]

    events = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'learning.scoring_excluded'"
    ).fetchone()[0]
    assert events == 1, "the exclusion is evented ONCE, at the transition"


def test_an_unreadable_publication_that_already_has_a_series_is_scored(
    clean_b5_tables,
):
    """
    `_mark_unreadable` fires on a 404 REGARDLESS of prior readings -- its own
    finding body prints the reading count and offers the operator a by-hand
    state clear. So a post deleted AFTER its window closed carries `unreadable`
    alongside a complete, valid, matured series, and that post is real.

    The 404 stopped FUTURE collection. It did not invalidate readings already
    taken. The exclusion predicate is "matured AND no usable series AND
    collection_stopped", never "metrics_state IS NOT NULL".
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)

    deleted_after_maturing = construct_publication(
        conn, channel, days_ago=20.0, metrics_state=METRICS_STATE_UNREADABLE
    )
    construct_reading(
        conn, deleted_after_maturing, 250.0, platform=channel.platform
    )

    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert deleted_after_maturing in [s.publication_id for s in outcome.scored]
    assert outcome.excluded == ()
    assert (
        conn.execute(
            "SELECT count(*) FROM post_scores WHERE publication_id = %s",
            (deleted_after_maturing,),
        ).fetchone()[0]
        == 1
    )


def test_a_sync_stalled_publication_is_deferred_and_stays_a_candidate(
    clean_b5_tables,
):
    """
    DEFERRED, not excluded, and still offered to the scorer on the next run.

    Asserted by calling `score_newly_matured` TWICE and showing the publication
    is a candidate both times. An exclusion would have removed it after the
    first pass, and no single-pass test can tell the two apart.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)

    stalled = construct_publication(
        conn, channel, days_ago=20.0, metrics_state=METRICS_STATE_SYNC_STALLED
    )

    first = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert [pid for pid, _ in first.deferred] == [stalled]
    assert first.excluded == ()

    second = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert [pid for pid, _ in second.deferred] == [stalled], (
        "a deferred publication must be offered to the scorer again; an "
        "exclusion wearing a softer word would be absent here"
    )
    assert second.excluded == ()
    assert (
        conn.execute(
            "SELECT count(*) FROM events "
            " WHERE category = 'learning.scoring_excluded'"
        ).fetchone()[0]
        == 0
    )


def test_the_deferral_resolves_when_a_reading_finally_lands(clean_b5_tables):
    """
    THE TEST THAT PROVES THE DEFERRAL IS NOT AN EXCLUSION.

    A stalled publication with no readings is deferred. A reading then lands and
    `_clear_sync_stalled` returns `metrics_state` to NULL -- the collector's own
    function, called here rather than simulated, because the recovery path is
    the half that makes the deferral honest. The NEXT `score_newly_matured`
    scores it normally.

    This is the test the earlier draft of plan 06-01 would have failed.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)

    stalled = construct_publication(
        conn, channel, days_ago=20.0, metrics_state=METRICS_STATE_SYNC_STALLED
    )

    first = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert [pid for pid, _ in first.deferred] == [stalled]

    # The reading lands, and the collector's own recovery clears the state.
    construct_reading(conn, stalled, 250.0, platform=channel.platform)
    publication = collector.LivePublication(
        publication_id=stalled,
        channel_id=channel.channel_id,
        platform=channel.platform,
        platform_post_id=f"post-{stalled}",
        credential_ref="constructed",
        published_at=NOW - dt.timedelta(days=20),
        age_days=20.0,
        last_collected=NOW,
        readings=1,
        metrics_state=METRICS_STATE_SYNC_STALLED,
    )
    collector._clear_sync_stalled(conn, publication, rows_written=1)

    assert (
        conn.execute(
            "SELECT metrics_state FROM publications WHERE id = %s", (stalled,)
        ).fetchone()[0]
        is None
    )

    second = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert stalled in [s.publication_id for s in second.scored], (
        "a stalled publication that recovered must score normally; if it does "
        "not, the deferral was an exclusion after all"
    )
    assert second.excluded == ()


def test_a_thin_publication_with_no_state_at_all_is_deferred_not_excluded(
    clean_b5_tables,
):
    """
    The third conjunct of the exclusion predicate carrying its weight. A plain
    pending publication -- no state, no readings yet -- is quiet, not gone.
    Excluding it would be REQ-005's evidence pool bleeding out one silent row
    at a time.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)
    quiet = construct_publication(conn, channel, days_ago=20.0)

    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert [pid for pid, _ in outcome.deferred] == [quiet]
    assert outcome.excluded == ()


def test_deferrals_surface_as_a_named_backlog_and_not_as_silence(
    clean_b5_tables,
):
    """
    A publication deferred every cycle toward the retention edge is permanent
    loss (REQ-016), and "the scoring stage completed" reads identically whether
    it scored everything or nothing. So the ids travel in `output_json`, not
    just a count.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)
    quiet = construct_publication(conn, channel, days_ago=20.0)
    young = construct_publication(conn, channel, days_ago=1.0)

    output = score_newly_matured(
        conn, now=NOW, winsorize_fraction=WINSORIZE
    ).as_output()
    assert output["deferred"] == 2
    deferred_ids = {d["publication_id"] for d in output["deferred_publications"]}
    assert deferred_ids == {quiet, young}
    reasons = {d["reason"] for d in output["deferred_publications"]}
    assert reasons == {ScoringUnmeasurable.NO_SERIES, "not_yet_matured"}
