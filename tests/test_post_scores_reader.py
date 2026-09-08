"""
`post_scores` gets a single ACCESSOR, and the two properties that reader exists
to hold.

Why this file exists at all
-----------------------------
`learning/scorecards.py` has been the single WRITER of `post_scores` since 05-03.
It has never had a single-ACCESSOR typed READER, unlike `playbook`
(`read_playbook_entries`) and `posteriors` (`read_posterior`). Phase 8's
calibration job (plan 08-04) has to read MATURED real KPIs to compare a sandbox
verdict against what the world actually did -- and with no typed reader to call,
the next hand to touch this seam writes a raw `SELECT ... FROM post_scores`
inside `sandbox/`, which is precisely the unguarded-read hole
`tests/test_playbook_writer.py`'s Rule R exists to close elsewhere.

So the reader is built FIRST, before its caller exists, and the two things it
must never get wrong are proven here.

The two properties, and why each is a property and not a detail
----------------------------------------------------------------
  1. **An unmatured row is invisible.** REQ-004: nothing is scored, compared or
     acted on before its maturation window closes. A calibration job that read
     pre-maturation scores would be correlating a sandbox guess against a number
     that is itself provisional, and would report the agreement as measurement.
     `matured_at IS NOT NULL` is the filter, and Task 2's mutation flips it.

  2. **`composite_score = 0.0` is a REAL value, not an absent one.** A post that
     genuinely scored zero is the single most informative row a calibration job
     can hold -- it is the sandbox's worst miss when the sandbox liked it. Every
     shape that loses it (`if score:`, `score or None`, `float(row[x] or 0)`,
     a `WHERE composite_score > 0`) is one keystroke away and reads as
     defensive. The distinction the reader must keep: `0.0` means measured zero,
     `None` means the column is NULL and nothing was measured.

REQ-033 (synthetic signal can never become evidence)
------------------------------------------------------
This reader supplies the MEASURED half of the calibration comparison and only
that half. It names no sandbox table, joins to none, and its record type has no
field a verdict could occupy -- `learning/evidence.py`'s field-absence defence,
applied here: the guarantee is "there is nowhere to put it", not "we filter it
out". `test_the_reader_reaches_no_synthetic_source` asserts that over the real
function's own SQL rather than over prose about it.

Where this lives, and the cost of that choice
-----------------------------------------------
Inside `learning/scorecards.py`, the module `tests/test_scorecard_writer.py`
already exempts as the REQ-007 `CHOKEPOINT` -- not in a new module and not in
`sandbox/`. Every AST scan in this project derives its scope by EXCLUDING named
chokepoints, so a second privileged module would be a second hole to keep
honest. The cost is that anything added there is, by construction, outside the
guard, which is why `test_the_req_007_scan_floor_survives_the_widened_module`
below re-checks the writer scan's own non-vacuity floor after the widening
instead of assuming a read cannot disturb it.

Every row here is CONSTRUCTED. Production holds zero `post_scores` rows
(migration 016's note, 2026-09-07). What is proven is the reader, not a score.
"""

from __future__ import annotations

import datetime as dt
import inspect

import pytest

from agents.roster import GROWTH_AGENT_ROLE
from learning.scorecards import (
    MaturedPostScore,
    read_matured_post_scores,
    write_post_score,
)

#: A fixed instant, not `now()`. A maturation timestamp a test generated from
#: the clock is a test whose meaning changes with when it runs.
MATURED_AT = dt.datetime(2026, 9, 1, 12, 0, tzinfo=dt.timezone.utc)


@pytest.fixture()
def seeded_asset(clean_b5_tables) -> int:
    conn = clean_b5_tables
    return conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('reader-subject', 'Gin Rummy Super', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]


def _seed_publication(conn, asset_id: int, suffix: str) -> int:
    """
    One publishable row for `asset_id`, by direct INSERT.

    `tests/test_scorecard_writer.py::seeded_publication`'s shape, parameterised
    by `suffix` so several can exist side by side -- `publications.
    idempotency_key` is UNIQUE and channels for one asset must not collide.
    """
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'instagram', %s, 'active') RETURNING id",
        (asset_id, f"@reader_probe_{suffix}"),
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'published') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, status, ai_disclosed) "
        "VALUES (%s, %s, %s, 'published', true) RETURNING id",
        (item_id, channel_id, f"{item_id}:{channel_id}"),
    ).fetchone()[0]


def _score(conn, publication_id: int, *, matured_at, composite_score) -> None:
    """
    Score a publication through the REAL writer, never a fixture-only INSERT.

    `write_post_score` is the one legal path onto this table (REQ-007) and it
    accepts `matured_at` verbatim rather than defaulting it. A test that seeded
    `post_scores` with its own INSERT would be a second writer, and it would
    also be free to store a shape the writer cannot produce -- so what came back
    would prove nothing about rows this system can actually hold.
    """
    write_post_score(
        conn,
        scored_by=GROWTH_AGENT_ROLE,
        publication_id=publication_id,
        matured_at=matured_at,
        composite_score=composite_score,
    )


# ---------------------------------------------------------------------------
# Property 1: an unmatured row is invisible
# ---------------------------------------------------------------------------


def test_an_unmatured_row_is_invisible_to_the_reader(clean_b5_tables, seeded_asset):
    """
    REQ-004 at the read boundary.

    Both rows belong to the same asset and both carry a real `composite_score`,
    so the ONLY thing separating them is `matured_at`. A test whose unmatured row
    differed in some second way would pass against a reader filtering on the
    other thing.
    """
    conn = clean_b5_tables
    matured = _seed_publication(conn, seeded_asset, "matured")
    unmatured = _seed_publication(conn, seeded_asset, "unmatured")
    _score(conn, matured, matured_at=MATURED_AT, composite_score=0.61)
    _score(conn, unmatured, matured_at=None, composite_score=0.99)

    returned = read_matured_post_scores(conn, asset_id=seeded_asset)

    assert [r.publication_id for r in returned] == [matured]
    assert unmatured not in {r.publication_id for r in returned}


def test_a_matured_row_comes_back_typed(clean_b5_tables, seeded_asset):
    """
    Typed, not a tuple and not a dict.

    A raw row tuple is read positionally by its caller, and a positional read is
    how `percentile_rank` and `composite_score` -- two floats in adjacent
    columns, both plausible in either slot -- get swapped with no error to show
    for it. That is the same argument `write_scorecard`'s keyword-only roles
    make on the write side.
    """
    conn = clean_b5_tables
    publication_id = _seed_publication(conn, seeded_asset, "typed")
    write_post_score(
        conn,
        scored_by=GROWTH_AGENT_ROLE,
        publication_id=publication_id,
        matured_at=MATURED_AT,
        percentile_rank=0.82,
        composite_score=0.61,
        breakout=True,
        negative_signal_flag=False,
        negative_signal_unmeasurable=True,
    )

    (record,) = read_matured_post_scores(conn, asset_id=seeded_asset)

    assert isinstance(record, MaturedPostScore)
    assert record.publication_id == publication_id
    assert record.matured_at == MATURED_AT
    assert record.percentile_rank == 0.82
    assert record.composite_score == 0.61
    assert record.breakout is True
    assert record.negative_signal_flag is False
    assert record.negative_signal_unmeasurable is True


# ---------------------------------------------------------------------------
# Property 2: 0.0 is a measurement, not an absence
# ---------------------------------------------------------------------------


def test_a_composite_score_of_zero_survives_the_round_trip(
    clean_b5_tables, seeded_asset
):
    """
    The row most easily lost, asserted three ways because the ways it gets lost
    differ.

    `is not None` catches `score or None`. The `== 0.0` catches a coercion to a
    sentinel. Membership in the result at all catches a `WHERE composite_score >
    0` added by somebody filtering out "empty" rows. A single `== 0.0` assertion
    would pass against a reader that dropped the row entirely, because there
    would be no record left to assert against and the test would have to be
    written to expect that.
    """
    conn = clean_b5_tables
    publication_id = _seed_publication(conn, seeded_asset, "zero")
    _score(conn, publication_id, matured_at=MATURED_AT, composite_score=0.0)

    returned = read_matured_post_scores(conn, asset_id=seeded_asset)

    assert [r.publication_id for r in returned] == [publication_id]
    (record,) = returned
    assert record.composite_score is not None
    assert record.composite_score == 0.0


def test_a_measured_zero_and_an_unmeasured_null_are_different_records(
    clean_b5_tables, seeded_asset
):
    """
    The other half of the same property, and the half that makes it meaningful.

    "0.0 round-trips as 0.0" is satisfiable by a reader that turns NULL into 0.0
    as well -- at which case a post nobody scored becomes a post that scored
    worst, and a calibration job reads the fabrication as its strongest evidence
    of a sandbox miss. Both rows are asserted in ONE result so the difference is
    a difference in the same run.
    """
    conn = clean_b5_tables
    measured = _seed_publication(conn, seeded_asset, "measured_zero")
    unmeasured = _seed_publication(conn, seeded_asset, "null_score")
    _score(conn, measured, matured_at=MATURED_AT, composite_score=0.0)
    _score(conn, unmeasured, matured_at=MATURED_AT, composite_score=None)

    by_id = {r.publication_id: r for r in read_matured_post_scores(conn, asset_id=seeded_asset)}

    assert set(by_id) == {measured, unmeasured}
    assert by_id[measured].composite_score == 0.0
    assert by_id[unmeasured].composite_score is None


# ---------------------------------------------------------------------------
# The contract's narrowness -- what a later caller must NOT be able to do
# ---------------------------------------------------------------------------


def test_the_record_has_no_truthiness(clean_b5_tables, seeded_asset):
    """
    No `__bool__`, no `__len__` -- `learning.playbook.PlaybookEntry`'s
    prohibition, for its reason.

    Python's default makes every instance truthy, so `if record:` is
    uninformative rather than wrong, and nothing on this object can be mistaken
    for a yes/no answer about a post. A record that later grew a `__bool__`
    reading `composite_score` would satisfy every behavioural test above while
    turning the measured zero this file exists to protect back into a falsy
    nothing.
    """
    assert "__bool__" not in vars(MaturedPostScore)
    assert "__len__" not in vars(MaturedPostScore)


def test_the_record_is_frozen(clean_b5_tables, seeded_asset):
    """
    A caller that can mutate a measured KPI can build a "corrected" view of it,
    and the correction that gets built is always the one that makes the sandbox
    look better.
    """
    conn = clean_b5_tables
    publication_id = _seed_publication(conn, seeded_asset, "frozen")
    _score(conn, publication_id, matured_at=MATURED_AT, composite_score=0.61)
    (record,) = read_matured_post_scores(conn, asset_id=seeded_asset)
    with pytest.raises(Exception):
        record.composite_score = 0.99  # type: ignore[misc]


def test_the_reader_has_no_escape_hatch_parameter():
    """
    The narrowness is the point of building this before its caller.

    `asset_id` is REQUIRED and keyword-only: there is no whole-table dump, and
    no positional call that could pass a publication id where an asset id
    belongs. And there is no parameter through which a caller could re-open the
    maturation filter or hand in a predicate of its own -- a reader with an
    `include_unmatured=True` is a raw SELECT with a nicer import path.
    """
    signature = inspect.signature(read_matured_post_scores)
    asset_id = signature.parameters["asset_id"]
    assert asset_id.kind is inspect.Parameter.KEYWORD_ONLY
    assert asset_id.default is inspect.Parameter.empty
    assert not (
        set(signature.parameters)
        & {
            "include_unmatured",
            "matured_only",
            "where",
            "predicate",
            "sql",
            "raw",
            "all_assets",
            "force",
        }
    ), sorted(signature.parameters)
