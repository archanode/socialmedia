"""
REQ-027's verification contract, proved at the schema layer.

The requirement reads: "schema test asserts the parent chain is walkable to root
and that `evidence_refs` is non-empty for any strategy in `active` status."

Two deliberate choices about HOW that is tested:

1. The chain walk is an actual recursive CTE, not a Python loop that reads
   parent_version_id and issues another SELECT. A Python loop tests the loop.
   The CTE tests the database's own ability to traverse the lineage, which is
   what "walkable" means and what Phase 5/6 will actually run when it needs to
   answer "what did this strategy descend from".

2. The evidence gate is asserted by watching the DATABASE reject the write, not
   by calling a validator. If the rule lives in application code, then every
   future code path -- a migration script, a manual fix in the Supabase SQL
   editor, an agent with a write tool -- can produce an unevidenced active
   strategy. REQ-027 exists because an active strategy with no evidence behind
   it is a decision nobody can audit, so the constraint has to sit where nothing
   can route around it.
"""

from __future__ import annotations

import psycopg
import pytest

# Walk depth ceiling. Load-bearing rather than cosmetic: parent_version_id is a
# self-referencing FK with nothing stopping it from pointing at a descendant, so
# an unbounded recursive CTE over a cycle does not return -- it spins until the
# connection or the server gives out. See test_a_parent_cycle_is_detectable.
MAX_CHAIN_DEPTH = 100

# The walk itself. Anchored on one strategy, stepping to its parent each round.
# `depth` serves two purposes: it bounds the recursion, and it gives the walk an
# explicit order so "the last row" means "the row furthest from the start",
# which is the row that must be the root.
CHAIN_CTE = """
WITH RECURSIVE chain AS (
    SELECT s.id, s.version, s.parent_version_id, s.status, 1 AS depth
      FROM strategies s
     WHERE s.id = %s
    UNION ALL
    SELECT s.id, s.version, s.parent_version_id, s.status, c.depth + 1
      FROM strategies s
      JOIN chain c ON s.id = c.parent_version_id
     WHERE c.depth < %s
)
SELECT id, version, parent_version_id, status, depth
  FROM chain
 ORDER BY depth
"""


def _seed_asset(conn, slug: str = "strategy-test-asset") -> int:
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        (slug, "Strategy Test Asset", "active"),
    ).fetchone()[0]


def _insert_strategy(
    conn,
    asset_id: int,
    version: int,
    parent_version_id: int | None,
    status: str = "superseded",
    evidence_refs: str = '["seed"]',
) -> int:
    return conn.execute(
        """
        INSERT INTO strategies
            (asset_id, level, version, parent_version_id, status,
             created_by_agent, evidence_refs)
        VALUES (%s, 'asset', %s, %s, %s, 'cmo', %s::jsonb)
        RETURNING id
        """,
        (asset_id, version, parent_version_id, status, evidence_refs),
    ).fetchone()[0]


def _seed_chain(conn, asset_id: int) -> tuple[int, int, int]:
    """A three-version lineage: v1 (root) <- v2 <- v3."""
    v1 = _insert_strategy(conn, asset_id, 1, None, status="superseded")
    v2 = _insert_strategy(conn, asset_id, 2, v1, status="superseded")
    v3 = _insert_strategy(conn, asset_id, 3, v2, status="active")
    return v1, v2, v3


# ---------------------------------------------------------------------------
# Test 1 -- the parent chain is walkable to root
# ---------------------------------------------------------------------------


def test_parent_chain_walks_to_root(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    v1, v2, v3 = _seed_chain(conn, asset_id)

    rows = conn.execute(CHAIN_CTE, (v3, MAX_CHAIN_DEPTH)).fetchall()

    # Three versions in, three versions out -- the walk visited every ancestor
    # and stopped, rather than truncating early or looping.
    assert len(rows) == 3

    # Walk order is newest-first, because each step moves toward the parent.
    assert [r[0] for r in rows] == [v3, v2, v1]
    assert [r[1] for r in rows] == [3, 2, 1]

    # The requirement's actual words: walkable TO ROOT. The final row of the
    # walk is the one with no parent.
    assert rows[-1][2] is None, "the walk did not terminate at a root strategy"
    assert rows[-1][0] == v1

    # And the same rows, read as a version history rather than a walk, are a
    # contiguous ascending sequence -- no gaps, so nothing in the lineage was
    # skipped by the traversal.
    assert sorted(r[1] for r in rows) == [1, 2, 3]


def test_the_walk_terminates_from_every_node_in_the_chain(clean_b5_tables):
    """
    Walkable from the tip is the requirement; walkable from ANY node is what
    makes the lineage useful for rollback (REQ-023), which starts from whichever
    version is being rolled back, not always the newest.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    v1, v2, v3 = _seed_chain(conn, asset_id)

    for start, expected_len in ((v3, 3), (v2, 2), (v1, 1)):
        rows = conn.execute(CHAIN_CTE, (start, MAX_CHAIN_DEPTH)).fetchall()
        assert len(rows) == expected_len
        assert rows[-1][2] is None, f"walk from {start} did not reach a root"


def test_a_root_strategy_is_its_own_complete_chain(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    root = _insert_strategy(conn, asset_id, 1, None)

    rows = conn.execute(CHAIN_CTE, (root, MAX_CHAIN_DEPTH)).fetchall()
    assert len(rows) == 1
    assert rows[0][2] is None


# ---------------------------------------------------------------------------
# Test 2 -- an active strategy must carry evidence
# ---------------------------------------------------------------------------


def test_active_status_with_empty_evidence_is_rejected_by_the_database(
    clean_b5_tables,
):
    """
    The core of REQ-027's second clause, and the reason it is a CHECK.

    This asserts the REFUSAL comes from the constraint -- pytest.raises catches
    psycopg's CheckViolation, which only the database can produce. An
    application-layer guard raising ValueError would not satisfy this test, and
    that distinction is the whole point: application guards are bypassable by
    every write path that does not go through them.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)

    with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
        _insert_strategy(
            conn, asset_id, 1, None, status="active", evidence_refs="[]"
        )

    # Named constraint, so the failure says WHICH rule was broken rather than
    # just "some check failed on strategies".
    assert "strategies_active_needs_evidence" in str(excinfo.value)


def test_active_status_with_evidence_is_accepted(clean_b5_tables):
    """The constraint gates the unevidenced case only -- it does not block the
    legitimate one, which is the other half of proving it is correctly written."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)

    sid = _insert_strategy(
        conn,
        asset_id,
        1,
        None,
        status="active",
        evidence_refs='["playbook:17", "experiment:4"]',
    )

    row = conn.execute(
        "SELECT status, jsonb_array_length(evidence_refs) FROM strategies "
        "WHERE id = %s",
        (sid,),
    ).fetchone()
    assert row == ("active", 2)


@pytest.mark.parametrize(
    "status", ["draft", "challenger", "superseded", "rolled_back"]
)
def test_non_active_statuses_may_have_empty_evidence(clean_b5_tables, status):
    """
    A draft with no evidence yet is the normal starting state -- the gate is on
    PROMOTION to active, not on existence. A constraint that also blocked drafts
    would make the table unusable and would get dropped, which is how a
    correctness rule turns into a removed rule.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    sid = _insert_strategy(
        conn, asset_id, 1, None, status=status, evidence_refs="[]"
    )
    assert sid is not None


def test_promoting_an_unevidenced_strategy_to_active_is_also_rejected(
    clean_b5_tables,
):
    """
    CHECK constraints are evaluated on UPDATE too. Worth asserting explicitly,
    because promotion is the operation REQ-027 actually cares about -- a
    strategy is far more likely to be promoted into `active` later than to be
    inserted as `active` on day one.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    sid = _insert_strategy(
        conn, asset_id, 1, None, status="draft", evidence_refs="[]"
    )

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "UPDATE strategies SET status = 'active' WHERE id = %s", (sid,)
        )

    assert (
        conn.execute(
            "SELECT status FROM strategies WHERE id = %s", (sid,)
        ).fetchone()[0]
        == "draft"
    )


def test_evidence_refs_must_be_a_json_array(clean_b5_tables):
    """
    Separate constraint, separate test. jsonb_array_length() raises on a
    non-array rather than returning 0, so without this shape check the evidence
    gate would surface as an opaque "cannot get array length of a scalar"
    instead of a named constraint violation.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)

    with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
        _insert_strategy(
            conn, asset_id, 1, None, status="draft", evidence_refs='{"a": 1}'
        )
    assert "strategies_evidence_refs_is_array" in str(excinfo.value)


@pytest.mark.parametrize("bad_status", ["published", "ACTIVE", "", "live"])
def test_status_vocabulary_is_enforced(clean_b5_tables, bad_status):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert_strategy(conn, asset_id, 1, None, status=bad_status)


def test_level_vocabulary_is_enforced(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            """
            INSERT INTO strategies
                (asset_id, level, version, status, created_by_agent)
            VALUES (%s, 'campaign', 1, 'draft', 'cmo')
            """,
            (asset_id,),
        )


# ---------------------------------------------------------------------------
# Test 3 -- deleting history is loud, never silent
# ---------------------------------------------------------------------------


def test_deleting_a_parent_with_children_is_refused(clean_b5_tables):
    """
    ON DELETE RESTRICT, exercised.

    Nothing in the requirements ever hard-deletes a strategy: rollback is a
    status transition (REQ-023). So this constraint should never fire in normal
    operation. Its job is the abnormal case -- it converts an accidental DELETE
    from silently orphaning a lineage (leaving children whose parent_version_id
    points nowhere, and a chain walk that can no longer reach root) into an
    immediate error at the statement that caused it.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    v1, v2, v3 = _seed_chain(conn, asset_id)

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("DELETE FROM strategies WHERE id = %s", (v1,))

    # The lineage is intact and still walkable after the refused delete.
    rows = conn.execute(CHAIN_CTE, (v3, MAX_CHAIN_DEPTH)).fetchall()
    assert len(rows) == 3
    assert rows[-1][2] is None


def test_deleting_a_leaf_is_permitted(clean_b5_tables):
    """RESTRICT protects history, it does not freeze the table -- the newest
    version, which nothing descends from, can still be removed."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    v1, v2, v3 = _seed_chain(conn, asset_id)

    conn.execute("DELETE FROM strategies WHERE id = %s", (v3,))
    assert (
        conn.execute("SELECT count(*) FROM strategies").fetchone()[0] == 2
    )


# ---------------------------------------------------------------------------
# Test 4 -- cycles: what is true today, stated honestly
# ---------------------------------------------------------------------------


def test_a_parent_cycle_can_currently_be_created(clean_b5_tables):
    """
    NOT a passing feature -- a recorded limitation, asserted so it cannot change
    silently.

    A self-referencing FK guarantees every parent_version_id points at a row
    that EXISTS. It does not guarantee the graph is acyclic: pointing the root
    at its own descendant satisfies the FK perfectly. Nothing in migration 002
    prevents it.

    This matters because an unbounded recursive CTE over such a cycle does not
    terminate. Every walk in this module therefore carries a depth bound, and
    that bound is the reason this test exists rather than a stylistic choice.

    Real prevention (a cycle-checking trigger, or a materialized path column)
    belongs with the code that actually writes strategies -- Phase 5/6. Until
    then, the honest statement is "cycles are possible and every reader must
    bound its walk", not "the FK prevents cycles".
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    v1, v2, v3 = _seed_chain(conn, asset_id)

    # Point the root at its own grandchild. The FK is satisfied; the graph is
    # now v1 -> v3 -> v2 -> v1.
    conn.execute(
        "UPDATE strategies SET parent_version_id = %s WHERE id = %s", (v3, v1)
    )

    parent = conn.execute(
        "SELECT parent_version_id FROM strategies WHERE id = %s", (v1,)
    ).fetchone()[0]
    assert parent == v3, "the database accepted a cycle -- see this test's docstring"


def test_the_depth_bound_makes_a_cyclic_walk_terminate(clean_b5_tables):
    """
    The mitigation, proved rather than assumed.

    With the bound in place, walking a cyclic lineage returns MAX_CHAIN_DEPTH
    rows and stops. Without it the same query never returns, which in production
    is a hung stage holding a pooled connection -- a far worse failure than a
    truncated result.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    v1, v2, v3 = _seed_chain(conn, asset_id)
    conn.execute(
        "UPDATE strategies SET parent_version_id = %s WHERE id = %s", (v3, v1)
    )

    rows = conn.execute(CHAIN_CTE, (v3, MAX_CHAIN_DEPTH)).fetchall()

    assert len(rows) == MAX_CHAIN_DEPTH
    # No row has a NULL parent, which is the signature a caller can use to tell
    # "walk was truncated" from "walk reached root".
    assert all(r[2] is not None for r in rows)


def test_postgres_cycle_detection_identifies_the_looping_row(clean_b5_tables):
    """
    A stronger tool than the depth bound, available because D-01 chose Postgres
    (17.6 here): SQL:1999 `CYCLE ... SET ... USING ...` marks the row at which
    the traversal revisits a node.

    Recorded here so Phase 5/6 does not have to rediscover it when it builds the
    real prevention -- a detector that names the offending row is what turns a
    corrupt lineage into a fixable one.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    v1, v2, v3 = _seed_chain(conn, asset_id)
    conn.execute(
        "UPDATE strategies SET parent_version_id = %s WHERE id = %s", (v3, v1)
    )

    rows = conn.execute(
        """
        WITH RECURSIVE chain AS (
            SELECT s.id, s.parent_version_id
              FROM strategies s WHERE s.id = %s
            UNION ALL
            SELECT s.id, s.parent_version_id
              FROM strategies s JOIN chain c ON s.id = c.parent_version_id
        )
        CYCLE id SET is_cycle USING path
        SELECT id, is_cycle FROM chain
        """,
        (v3,),
    ).fetchall()

    # Terminates without any depth bound, and flags exactly the revisit.
    assert any(is_cycle for _, is_cycle in rows)
    cycling = [rid for rid, is_cycle in rows if is_cycle]
    assert cycling == [v3], cycling
