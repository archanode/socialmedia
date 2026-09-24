r"""
The production guard runs before any bypass. Asserted on the SOURCE, not by running.

Why this file exists
--------------------
On 2026-09-24 the operator's live Supabase project was truncated by the test
suite. `assets`, `channels`, `content_items`, `content_variants`,
`publications`, `cost_ledger` and `events` were emptied; the orchestrator's
next tick reported a single asset called `healthtest` where three real ones had
been.

The cause was an edit to `_migrated_database` the evening before. That fixture
holds the G-02-1 isolation guard -- the pool-already-built check, the
`setdefault` redirecting `MEDIA_DB_SECRET_ENTRY` to the suite's OWN database,
and the resolved-DSN comparison that refuses a production target. A deadlock
fix added an early `yield; return` at the TOP of the fixture for
`MEDIA_TESTS_NESTED=1`, and every one of those protections sits below it.

`maintenance/proof.py` sets `MEDIA_TESTS_NESTED=1` on every child pytest it
spawns. So running the proof suite skipped the redirect, the child session
resolved the DEFAULT entry -- production -- and its cleanup fixtures truncated
it.

A BYPASS PLACED ABOVE A SAFETY CHECK DISABLES THE SAFETY CHECK. That is the
whole lesson and it is not specific to this flag: the next person adding an
early exit to this fixture for some other good reason will do the same damage.

THIS TEST READS THE SOURCE AND NEVER CONNECTS. A test that verified the guard
by running the suite would have to point at a database to prove anything, which
is the one thing it must not do. `ast` is the right instrument here for the
same reason `test_pipeline_video_lane.py` uses it: the property is about the
code's SHAPE, and shape is checkable without execution.
"""

from __future__ import annotations

import ast
import pathlib

CONFTEST = pathlib.Path(__file__).resolve().parent / "conftest.py"
SOURCE = CONFTEST.read_text(encoding="utf-8")
LINES = SOURCE.splitlines()


def _line_of(needle: str) -> int:
    for number, text in enumerate(LINES, start=1):
        if needle in text:
            return number
    raise AssertionError(f"{needle!r} is not in conftest.py any more")


def _fixture() -> ast.FunctionDef:
    for node in ast.walk(ast.parse(SOURCE)):
        if isinstance(node, ast.FunctionDef) and node.name == "_migrated_database":
            return node
    raise AssertionError("_migrated_database is gone")


def test_the_redirect_to_the_test_database_precedes_every_bypass():
    """
    THE ONE THAT WOULD HAVE CAUGHT IT. `setdefault(MEDIA_DB_SECRET_ENTRY,
    TEST_DB_SECRET_ENTRY)` is what points the suite at its own project. Any
    `return` reachable before it leaves the session pointed at production.
    """
    fixture = _fixture()
    redirect = _line_of("environ.setdefault(DB_SECRET_ENTRY_ENV")

    assert fixture.lineno < redirect < fixture.end_lineno

    returns = [
        node.lineno
        for node in ast.walk(fixture)
        if isinstance(node, ast.Return) and node.lineno < redirect
    ]
    assert not returns, (
        f"a `return` at line(s) {returns} can run BEFORE the test-database "
        f"redirect at line {redirect}. A session taking that path truncates "
        f"whatever MEDIA_DB_SECRET_ENTRY resolves to by default -- production. "
        f"This is exactly the 2026-09-24 data loss."
    )


def test_the_production_dsn_refusal_precedes_every_bypass():
    """The comparison is worthless if a bypass can jump it."""
    fixture = _fixture()
    refusal = _line_of("Point {entry!r} at a separate Supabase project.")

    returns = [
        node.lineno
        for node in ast.walk(fixture)
        if isinstance(node, ast.Return) and node.lineno < refusal
    ]
    assert not returns, (
        f"a `return` at line(s) {returns} skips the production-DSN refusal at "
        f"line {refusal}"
    )


def test_the_nested_flag_only_skips_the_lock_and_the_migration():
    """
    What the bypass is ALLOWED to skip. Those two deadlock under a nested run
    -- the outer session holds the advisory lock and has already migrated --
    and nothing else in this fixture does.
    """
    guarded = [
        line
        for line in LINES
        if "_nested" in line and not line.strip().startswith("#")
    ]
    assert any("GSD_TEST_NO_DB_LOCK" in line for line in guarded), (
        "the nested flag no longer guards the advisory lock"
    )
    assert any("if not _nested" in line for line in guarded), (
        "the nested flag no longer guards the migration"
    )
    # The flag may be READ before the guard -- it has to be, to be usable
    # later -- but it must not be ACTED on there. "Acted on" means a branch
    # that can leave the fixture, and the two tests above already assert no
    # `return` precedes either protection. This one pins what it is for.
    assert len(guarded) <= 4, (
        f"`_nested` is consulted in {len(guarded)} places; it exists to skip "
        f"exactly two things. Every extra use is a new way to leave the guard "
        f"behind."
    )


def test_prove_patch_still_sets_the_flag_this_file_is_about():
    """
    Non-vacuity. If `proof.py` stopped setting `MEDIA_TESTS_NESTED`, these
    assertions would guard a path nothing takes -- and the real risk would have
    moved somewhere this file is not looking.
    """
    proof = (CONFTEST.parent.parent / "maintenance" / "proof.py").read_text(
        encoding="utf-8"
    )
    assert "MEDIA_TESTS_NESTED" in proof
