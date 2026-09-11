"""
Closing dead letters, which until 2026-09-11 nothing could do.

`dead_letter` has a `resolved_at` column and `ops/health.py` nags on
`WHERE resolved_at IS NULL`. Nothing ever WROTE that column, so every failure
ever recorded stayed open forever and the alert counted causes fixed hours
earlier. An alert nobody can clear is one people learn to ignore.
"""

from __future__ import annotations

import pytest

from ops.deadletter import (
    ResolutionReasonRequired,
    open_dead_letters,
    resolve_dead_letters,
)


@pytest.fixture()
def letters(clean_b5_tables, clean_ops_tables, db_conn):
    db_conn.execute("DELETE FROM dead_letter")
    ids = []
    for _ in range(3):
        ids.append(
            db_conn.execute(
                "INSERT INTO dead_letter (stage_id, error_payload, surfaced_at) "
                "VALUES (NULL, '{\"error\": \"boom\"}', now()) RETURNING id"
            ).fetchone()[0]
        )
    db_conn.commit()
    return ids


def test_resolving_removes_it_from_the_open_list(letters, db_conn):
    assert len(open_dead_letters(db_conn)) == 3
    resolve_dead_letters(db_conn, letters[:2], reason="cause fixed", author="cmo")
    db_conn.commit()
    assert len(open_dead_letters(db_conn)) == 1


def test_the_count_returned_is_what_actually_closed(letters, db_conn):
    """
    The normal way this is used wrong is two people clearing the same backlog.
    A caller that believed it closed three when it closed one would report a
    cleaner queue than exists.
    """
    assert resolve_dead_letters(db_conn, letters, reason="r", author="cmo") == 3
    assert resolve_dead_letters(db_conn, letters, reason="r", author="cmo") == 0


def test_an_already_resolved_row_keeps_its_first_resolution(letters, db_conn):
    """The first call is the true one; re-stamping would lose who decided."""
    resolve_dead_letters(db_conn, [letters[0]], reason="first", author="cmo")
    db_conn.commit()
    first = db_conn.execute(
        "SELECT resolved_at FROM dead_letter WHERE id = %s", (letters[0],)
    ).fetchone()[0]
    resolve_dead_letters(db_conn, [letters[0]], reason="second", author="someone")
    db_conn.commit()
    again = db_conn.execute(
        "SELECT resolved_at FROM dead_letter WHERE id = %s", (letters[0],)
    ).fetchone()[0]
    assert first == again


def test_a_resolution_without_a_reason_is_refused(letters, db_conn):
    """
    A resolved row with no sentence is indistinguishable from a forgotten one,
    and these rows record work that was never finished.
    """
    with pytest.raises(ResolutionReasonRequired):
        resolve_dead_letters(db_conn, letters, reason="  ", author="cmo")


def test_the_age_filter_selects_only_old_ones(letters, db_conn):
    db_conn.execute(
        "UPDATE dead_letter SET surfaced_at = now() - INTERVAL '30 hours' "
        "WHERE id = %s",
        (letters[0],),
    )
    db_conn.commit()
    old = open_dead_letters(db_conn, older_than_hours=24)
    assert [row["id"] for row in old] == [letters[0]]


def test_nothing_resolves_itself(letters, db_conn):
    """
    Deliberately manual. A later success on a DIFFERENT item says nothing about
    whether this abandoned run was ever dealt with, so auto-resolving on a
    subsequent green stage would close rows nobody looked at -- which is worse
    than the nag, because it looks like the work was done.
    """
    import ast
    import inspect

    from ops import deadletter

    tree = ast.parse(inspect.getsource(deadletter))
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "resolve_dead_letters" not in called, (
        "this module calls its own resolver -- resolution must come from a "
        "human, not from another code path in here"
    )
