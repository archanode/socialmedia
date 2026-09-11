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

import ast
import dataclasses
import datetime as dt
import inspect
import pathlib
import textwrap

import pytest

from agents.roster import GROWTH_AGENT_ROLE
from learning.scorecards import (
    MaturedPostScore,
    PublicationAssetAmbiguous,
    read_matured_post_scores,
    write_post_score,
)
from tests.test_scorecard_writer import (
    CHOKEPOINT,
    GUARDED_TABLES,
    guarded_table_writes,
)
from tests.test_permission_discipline import REPO_ROOT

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


def test_an_unscoped_read_is_refused_rather_than_returning_everything(
    clean_b5_tables, seeded_asset
):
    """
    `None` is not a spelling of "every asset".

    A reader that answered a `None` scope with the whole table would be the
    escape hatch this design exists to close, and it would arrive by accident:
    `read_matured_post_scores(conn, asset_id=some_lookup.get("id"))` is one
    missing key away from dumping every brand's measured KPIs into one
    comparison. `True` is checked too -- `isinstance(True, int)` is True in
    Python, so a bare int check would accept it and scope the read to asset 1.
    """
    conn = clean_b5_tables
    for bad in (None, "1", 1.0, True):
        with pytest.raises(TypeError):
            read_matured_post_scores(conn, asset_id=bad)  # type: ignore[arg-type]


def test_another_assets_matured_scores_do_not_come_back(clean_b5_tables, seeded_asset):
    """
    REQ-013's identity isolation at the read boundary.

    The second asset's row is MATURED and scored, so it clears every other
    filter this reader applies -- the only thing keeping it out is the scope.
    A test whose foreign row was unmatured would pass against a reader with no
    scoping at all.
    """
    conn = clean_b5_tables
    other_asset = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('reader-other', 'Other Brand', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    mine = _seed_publication(conn, seeded_asset, "mine")
    theirs = _seed_publication(conn, other_asset, "theirs")
    _score(conn, mine, matured_at=MATURED_AT, composite_score=0.61)
    _score(conn, theirs, matured_at=MATURED_AT, composite_score=0.42)

    assert [r.publication_id for r in read_matured_post_scores(conn, asset_id=seeded_asset)] == [mine]
    assert [
        r.publication_id for r in read_matured_post_scores(conn, asset_id=other_asset)
    ] == [theirs]


def test_an_asset_with_no_matured_scores_reads_as_empty(clean_b5_tables, seeded_asset):
    """
    `()`, not a raise and not a fabricated row. This is what every real call
    returns today: production holds zero `post_scores` rows.
    """
    assert read_matured_post_scores(clean_b5_tables, asset_id=seeded_asset) == ()


def test_a_row_whose_two_asset_columns_disagree_is_raised_not_dropped(
    clean_b5_tables, seeded_asset
):
    """
    Two columns in this schema can answer "which asset is this score for", and
    this reader must not pick one quietly.

    `learning/agent_kpis.py` scopes matured scores by `channels.asset_id`; this
    reader scopes by `content_items.asset_id` (plan 08-02). They agree on every
    row the system can currently produce. A row where they disagree belongs to
    no asset in particular, and the two failure modes are not equal: dropping it
    hides a cross-brand misattribution from BOTH assets, while raising puts it
    in front of somebody. Constructed by hand here precisely because no
    production path builds it.
    """
    conn = clean_b5_tables
    other_asset = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('reader-crossed', 'Crossed Brand', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    foreign_channel = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'instagram', '@reader_probe_crossed', 'active') RETURNING id",
        (other_asset,),
    ).fetchone()[0]
    my_item = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'published') RETURNING id",
        (seeded_asset,),
    ).fetchone()[0]
    crossed = conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, status, ai_disclosed) "
        "VALUES (%s, %s, %s, 'published', true) RETURNING id",
        (my_item, foreign_channel, f"{my_item}:{foreign_channel}"),
    ).fetchone()[0]
    _score(conn, crossed, matured_at=MATURED_AT, composite_score=0.61)

    with pytest.raises(PublicationAssetAmbiguous) as caught:
        read_matured_post_scores(conn, asset_id=seeded_asset)
    assert str(crossed) in str(caught.value)


# ---------------------------------------------------------------------------
# The shape of the query itself -- what prose cannot promise
# ---------------------------------------------------------------------------


def _reader_sql() -> str:
    """
    The SQL the REAL function passes to `execute`, and the assertion that there
    is exactly one such call.

    Asserted structurally rather than read out of a constant: the batch-read
    rule (CLAUDE.md -- Supabase is over the network, do not chatter per row) is
    a claim about how many round trips happen, and a docstring promising one
    stays true-looking after somebody adds a per-row lookup in a loop.
    """
    tree = ast.parse(textwrap.dedent(inspect.getsource(read_matured_post_scores)))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("execute", "executemany")
    ]
    assert len(calls) == 1, (
        f"the reader makes {len(calls)} execute call(s); it must make exactly "
        f"one. Supabase is over the network and a second statement -- or one "
        f"inside a loop over the rows -- is the per-row chatter CLAUDE.md names."
    )
    argument = calls[0].args[0]
    assert isinstance(argument, ast.Constant) and isinstance(argument.value, str), (
        "the reader's SQL is not a single plain string literal. That is a Rule D "
        "violation in tests/test_scorecard_writer.py, and the rule holds here "
        "even though this module is excluded from that scan: SQL a scanner "
        "cannot read has to land in the same branch as SQL that violates."
    )
    return argument.value


def test_the_reader_makes_one_batched_round_trip():
    sql = _reader_sql()
    assert "post_scores" in sql, (
        "the reader's single statement does not name post_scores; this test "
        "would be examining something other than the read it exists to check"
    )


def test_the_maturation_filter_is_in_the_query_and_takes_no_parameter():
    """
    REQ-004 stated in the SQL, not in Python around it.

    A filter applied after the fetch would still pass the behavioural tests
    above while pulling every unmatured row across the network first, and the
    next optimisation pass would find the post-filter easy to "simplify" out.
    """
    sql = _reader_sql()
    assert "s.matured_at IS NOT NULL" in sql
    assert "matured_at = %s" not in sql
    assert "matured_at >" not in sql


def test_the_query_carries_no_predicate_that_would_drop_a_measured_zero():
    """
    The 0.0-preservation property, asserted a second way -- against the SQL.

    `test_a_composite_score_of_zero_survives_the_round_trip` proves today's
    behaviour. This names the specific future edit that would break it: a
    `composite_score IS NOT NULL` or `composite_score > 0` predicate added to
    "skip the empty rows", which is exactly what `learning/agent_kpis.py`'s
    rollup query does for its own (different, legitimate) reason. Copying that
    predicate here would silently delete both the measured zero and the honest
    NULL, and the behavioural test would still pass because there would be no
    row left to disagree with it.
    """
    sql = _reader_sql().lower()
    assert "composite_score is not null" not in sql
    assert "composite_score >" not in sql
    assert "percentile_rank is not null" not in sql


def test_the_reader_reaches_no_synthetic_source():
    """
    REQ-033: this reader supplies the MEASURED half of the calibration
    comparison and nothing else.

    Two independent checks, because either alone is evadable. The SQL may not
    name a sandbox table or join to one -- so a verdict cannot be blended into a
    measured number in the database. And the record type has no field a verdict
    could occupy -- so it cannot be attached in Python afterwards and travel
    onward looking like part of the measurement. The field set is asserted
    EXACTLY rather than by forbidden-substring: a `predicted_rank` that somebody
    named `expected_rank` passes a blocklist, and this project has already
    learned twice what blocklists miss.
    """
    sql = _reader_sql().lower()
    for forbidden in ("sandbox", "verdict", "persona", "synthetic", "predict"):
        assert forbidden not in sql, f"the reader's SQL mentions {forbidden!r}"

    assert {f.name for f in dataclasses.fields(MaturedPostScore)} == {
        "publication_id",
        "matured_at",
        "percentile_rank",
        "composite_score",
        "breakout",
        "negative_signal_flag",
        "negative_signal_unmeasurable",
        # Migration 024's persisted measurements. Measured, never synthetic:
        # an engagement rate with its basis label and the comparator n are
        # facts a platform reported and a rank was taken over -- no field here
        # is one a sandbox verdict could occupy.
        "engagement_rate",
        "engagement_basis",
        "comparators",
    }


def test_the_negative_signal_flag_never_travels_without_its_absence_marker():
    """
    The pair, asserted as a pair.

    `negative_signal_flag` is `BOOLEAN NOT NULL DEFAULT false`, so on every row
    this system can currently write it reads `false` while meaning "nothing here
    can measure one" (REQ-019, migration 014). A record carrying the flag alone
    hands its caller a fabricated measurement, and the fabrication is the
    CLAUDE.md failure mode exactly: an absence laundered into a fact.
    """
    names = {f.name for f in dataclasses.fields(MaturedPostScore)}
    assert ("negative_signal_flag" in names) == (
        "negative_signal_unmeasurable" in names
    )
    assert "negative_signal_flag" in names


# ---------------------------------------------------------------------------
# The floor: adding a reader to the chokepoint must not soften the writer scan
# ---------------------------------------------------------------------------


def test_the_req_007_scan_floor_survives_the_widened_module():
    """
    The one check this plan owes the guard it widened.

    `learning/scorecards.py` is EXCLUDED by name from
    `test_only_one_production_module_writes_the_guarded_tables`, so everything
    added to it is, by construction, outside that scan. Two ways this addition
    could have quietly cost something, both checked here against the REAL scan
    function rather than a re-implementation:

      1. The chokepoint could stop tripping Rule W for both guarded tables --
         `test_the_chokepoint_itself_would_be_flagged_if_it_were_scanned` owns
         that claim, and it is restated here so a reader of THIS file can see
         that widening the module was checked against it rather than assumed
         harmless.

      2. The reader could have introduced composed SQL. Rule D would report it
         if this module were scanned -- and because it is not, a Rule D
         construct here is the one shape that could sit in the exempt module
         permanently unread. So the assertion is that the chokepoint trips Rule
         W and NOTHING else.
    """
    path = REPO_ROOT / CHOKEPOINT
    source = path.read_text(encoding="utf-8")
    hits = guarded_table_writes(ast.parse(source, filename=str(path)), source)

    assert {rule for rule, _ in hits} == {"W"}, (
        f"the chokepoint now trips a rule other than W: {hits}. A Rule D hit "
        f"here is composed SQL inside the one module no scan reads."
    )
    tables_written = {
        table
        for table in GUARDED_TABLES
        for rule, evidence in hits
        if rule == "W" and table in evidence
    }
    assert tables_written == set(GUARDED_TABLES), (
        f"the chokepoint writes only {sorted(tables_written)} after this plan "
        f"widened it; the exclusion has to keep shielding a real writer of both"
    )


def test_the_reader_is_the_only_typed_accessor_this_plan_added():
    """
    One reader, in one module, and no second privileged home.

    The `[DEFAULTED]` decision this plan implements is that the accessor lives
    in the existing chokepoint rather than in a new module, because every AST
    scan here derives its scope by excluding named chokepoints and a second
    exclusion is a second hole to keep honest. If a later session moves this
    function into `sandbox/` or into a new `learning/post_scores.py`, that
    decision should be made deliberately -- this fails first.
    """
    assert pathlib.Path(inspect.getsourcefile(read_matured_post_scores)).as_posix().endswith(
        CHOKEPOINT
    )
