"""
`[ADDED 2026-09-08 by the plan-checker, BLOCKING]` Task 3 -- the containment
scan lands in wave 1, not wave 4, and with a non-vacuity floor under it.

WHY THIS IS HERE INSTEAD OF 09-07. The property this file proves -- nothing
under `dashboard/` can write `agent_scorecards`, `post_scores`, `posteriors` or
`playbook` -- was originally slated for 09-07, alone, at the end of the phase.
That left it UNGUARDED for waves 2 and 3, during an unattended run in which
09-04 and 09-06 both add new dashboard routes. 09-04's own threat model rates
"dashboard reaching a guarded writer" HIGH and names this scan as its
structural proof -- a proof that would not have existed for two more waves. A
scan that arrives at the end can only tell you a violation happened; it cannot
stop one being written. Landing it now means every later plan in this phase
writes against a scan that is already red-hot, not one that might catch up.

D-67: COPY THE FIXED PATTERN, NEVER THE ORIGINAL. `tests/test_sandbox_writer.py`
fixed a real blind spot in `tests/test_scorecard_writer.py` (2026-09-08,
`dc98d65`, CR-01 in 08-REVIEW.md): Rule W and Rule D only see a table written as
a SQL string literal. A module that instead does
`from learning.scorecards import write_scorecard` and calls it is doing in
Python what Rule W catches in SQL, and lands clean through every string-based
rule with nothing to see. `tests/test_scorecard_writer.py` still has that blind
spot and is open in `WINDOWS.md` -- this file follows `test_sandbox_writer.py`'s
NAME-BASED `GUARDED_TABLE_WRITERS` pattern instead, restated (not imported) for
the same reason that file restates its own constants: a scan whose forbidden
list comes FROM the thing it might need to flag can be disarmed by editing the
thing it scans.

ONE DIRECTION ONLY, and that is a narrower claim than `test_sandbox_writer.py`
makes on purpose. There is no `dashboard`-owned governed table, so there is no
REVERSE scan here -- nothing to prove "only dashboard/ writes X" about, because
dashboard/ never legitimately writes any of the four. There is also no Rule R
(the belief-read rule `test_sandbox_writer.py` applies to `posteriors`/
`playbook`): this plan's own text names exactly two failure shapes to refuse --
"a raw SQL write AND a named call" -- and no third. `dashboard/` reading a
`post_scores` aggregate through `learning.scorecards.read_matured_post_scores`
(the one legal accessor, `ops/reporting.py`'s own module docstring) is the
NORMAL, LEGITIMATE path this scan must never flag; a Rule R here would either
false-positive on that accessor call or need an exemption carved for it, and
carving exemptions into a containment scan is the opposite of what a
containment scan is for.

THE NON-VACUITY FLOORS, both mandatory (09-CONTEXT.md, D-67's own text:
"plant a real violation, watch the named check go RED, revert before
committing"). This project has closed eight checks that passed while examining
nothing; a ninth one inside the control that keeps a dashboard out of the
evidence tables would be the worst place for it.

  * The parametrized synthetic-evasion tests below (`FORWARD_EVASIONS`,
    `test_the_forward_scan_catches_a_real_write`, and the writer-name
    equivalent `test_the_writer_check_would_catch_every_spelling`) are the
    PERMANENT floor -- they run the REAL scan functions over synthetic
    in-memory modules on every test run, forever.
  * FLOOR 1's REAL-FILE floor -- planting an actual
    `from learning.scorecards import write_scorecard` plus a call inside a real
    file under `dashboard/`, observing the scan name it by line, and reverting
    before this commit -- is a ONE-TIME manual verification recorded in
    09-01-SUMMARY.md, not a permanent test (a permanently-planted violation
    would BE the violation this file exists to forbid).
"""

from __future__ import annotations

import ast
import pathlib
import re

import pytest

from tests.test_permission_discipline import (
    PRODUCTION_PACKAGES,
    REPO_ROOT,
    production_files,
)
from tests.test_scorecard_writer import _call_name, _normalize, _prose_ids

# ---------------------------------------------------------------------------
# The restated constants -- restated, never imported, for the reason the
# module docstring gives.
# ---------------------------------------------------------------------------

#: REQ-007's two measured tables plus REQ-006's two belief tables -- the same
#: four `tests/test_sandbox_writer.py` guards, restated here rather than
#: imported from it (a sibling test file, not production code, but the
#: "restate so an edit to the thing scanned cannot disarm the scan" argument
#: applies just as hard to a copy-paste import between two test files: a typo
#: fixed in one silently stops being fixed in the other).
GUARDED_TABLES = ("post_scores", "agent_scorecards", "posteriors", "playbook")

#: The package with no legitimate writer for any of the four. Unlike REQ-007's
#: single named chokepoint (`learning/scorecards.py::write_post_score`), there
#: is no dashboard-side exemption to carve: `dashboard/` is a CALLER of
#: business logic, never a home for it (`dashboard/__init__.py`), and REQ-007 /
#: REQ-006 both restrict who WRITES a measured KPI or a belief to modules
#: below the web surface.
DASHBOARD_PACKAGE = "dashboard"

#: CR-01's insight, restated for this scan: the known legitimate writer of each
#: of the four guarded tables, checked BY NAME. None of these five names
#: contains its table's plural as a substring (`write_post_score` does not
#: contain `post_scores`; `update_posterior` does not contain `posteriors`),
#: so Rule D's own coarse trigger (`any(table in source for table in
#: GUARDED_TABLES)`) misses a call to one of these just as completely as Rule W
#: misses it. Grep-confirmed against the real modules:
#: `learning/scorecards.py` (`write_post_score`, `write_scorecard`),
#: `learning/playbook.py` (`write_playbook_entry`), `learning/posteriors.py`
#: (`update_posterior`, `seed_prior`).
#: `test_the_guarded_table_writers_still_exist_by_that_name` is the drift
#: control.
GUARDED_TABLE_WRITERS = (
    "write_post_score",
    "write_scorecard",
    "write_playbook_entry",
    # The REQ-006 status gate (2026-09-11): a callable that UPDATEs playbook
    # rows with no SQL literal at any call site, exactly the shape this list
    # exists to catch.
    "judge_playbook_entry",
    "update_posterior",
    "seed_prior",
)

_WRITE_VERBS = r"insert\s+into|update|delete\s+from|truncate(?:\s+table)?"

_FORWARD_WRITE_RE = re.compile(
    rf"\b(?:{_WRITE_VERBS})\s+(?:only\s+)?(?:public\.)?[\"']?"
    rf"(?:{'|'.join(GUARDED_TABLES)})\b"
)


def _relative(path: pathlib.Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _composed_sql(tree: ast.AST) -> list[tuple[str, str]]:
    """
    Rule D. Every `execute`/`executemany` whose SQL argument is not one plain
    string literal, in a module that mentions a guarded table at all.

    Same shape as `test_sandbox_writer.py::_composed_sql` and the same
    fail-closed argument: composed SQL cannot be read by Rule W, and "cannot be
    scanned" has to land in the same branch as "violates".
    """
    found: list[tuple[str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if _call_name(node) not in ("execute", "executemany"):
            continue
        if not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            continue
        found.append(("D", f"line {node.lineno}: composed SQL ({type(first).__name__})"))
    return found


def forbidden_dashboard_access(tree: ast.Module, source: str) -> list[tuple[str, str]]:
    """
    Every access to the four governed tables from `dashboard/`, as
    (rule, evidence).

    Rule W  a non-prose string constant matching
            `(insert into|update|delete from|truncate) <governed table>`.
    Rule D  composed SQL in a module that mentions any of the four table names.

    Prose -- docstrings plus `raise`/`assert` text -- is exempt under W via
    `_prose_ids`. `ops/reporting.py`'s own module docstring names all four
    tables in order to explain why `dashboard/` must reach them only through
    `learning.scorecards.read_matured_post_scores`; a scan whose only available
    fix were "stop explaining the rule" would be a scan that deletes the rule.
    """
    found: list[tuple[str, str]] = []
    prose = _prose_ids(tree)

    for node in ast.walk(tree):
        if (
            not isinstance(node, ast.Constant)
            or not isinstance(node.value, str)
            or id(node) in prose
        ):
            continue
        text = _normalize(node.value)
        if _FORWARD_WRITE_RE.search(text):
            found.append(("W", f"line {node.lineno}: {text[:120]}"))

    if any(table in source for table in GUARDED_TABLES):
        found.extend(_composed_sql(tree))

    return found


def writer_function_references(tree: ast.Module) -> list[str]:
    """
    Every route by which a `dashboard/` module could call one of the four
    guarded tables' own legitimate writer functions, by NAME.

    Three shapes, `test_sandbox_writer.py::writer_function_references`'s exact
    pattern: attribute access (`scorecards.write_scorecard`), a bare name after
    `from ... import write_scorecard`, and the import itself -- because a check
    that read only one of them is defeated by spelling it another way, without
    anybody intending to defeat it.
    """
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in GUARDED_TABLE_WRITERS:
            found.append(f"line {node.lineno}: .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in GUARDED_TABLE_WRITERS:
            found.append(f"line {node.lineno}: {node.id}")
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in GUARDED_TABLE_WRITERS:
                    found.append(f"line {node.lineno}: from ... import {alias.name}")
    return found


def dashboard_files() -> list[pathlib.Path]:
    """
    Every production file under `dashboard/`, derived from the same
    `PRODUCTION_PACKAGES` walk every other tripwire uses -- so a package nobody
    listed is a package nobody scans, and that failure would show up in
    `test_permission_discipline.py`'s own drift check rather than silently here.
    """
    return [p for p in production_files() if _relative(p).startswith("dashboard/")]


# ---------------------------------------------------------------------------
# FORWARD: nothing under dashboard/ reaches the four governed tables
# ---------------------------------------------------------------------------


def test_nothing_under_dashboard_touches_the_four_governed_tables():
    """
    The claim no functional test can make. A functional test proves the code
    we wrote behaves; only a scan can say something about the code nobody has
    written yet -- and 09-04 (Team view) and 09-06 (Frequency tab) are two
    plausible homes for a well-meaning `write_scorecard(...)` call reached
    straight from a route, which is exactly the `[M]`-laundered-into-fact
    failure class CLAUDE.md names as this project's most likely death, applied
    to REQ-007/REQ-006 instead of REQ-005.

    NO EXEMPTION. There is no legitimate dashboard writer for any of these
    four tables, so there is no chokepoint to carve one out for.
    """
    offenders: list[str] = []
    for path in dashboard_files():
        source = path.read_text(encoding="utf-8")
        for rule, evidence in forbidden_dashboard_access(
            ast.parse(source, filename=str(path)), source
        ):
            offenders.append(f"{_relative(path)}: [rule {rule}] {evidence}")

    assert not offenders, (
        "dashboard/ touches a governed table directly: "
        + "; ".join(offenders)
        + ". dashboard/__init__.py: this package is a CALLER of the business "
        "logic, never a home for it. The repair is never an exemption added "
        "here -- it is to route the write through the ops/learning layer that "
        "already owns the table, or to stop writing it from the web surface "
        "at all."
    )


def test_nothing_under_dashboard_calls_a_guarded_tables_own_writer_function():
    """
    The Python-shaped hole no SQL rule can see.

    `forbidden_dashboard_access` catches a route composing its own
    `INSERT INTO post_scores`. It has no rule for the far easier route: calling
    the legitimate writer function `learning.scorecards.write_post_score`
    already exports for exactly this table. `from learning.scorecards import
    write_scorecard` inside `dashboard/routes/team.py` would pass every other
    check this file runs.
    """
    offenders: list[str] = []
    for path in dashboard_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for hit in writer_function_references(tree):
            offenders.append(f"{_relative(path)}: {hit}")
    assert not offenders, (
        "dashboard/ calls a guarded table's own writer function directly: "
        + "; ".join(offenders) + ". dashboard/__init__.py: this package is a "
        "CALLER of the business logic, never a home for it. The repair is "
        "never an exemption added here -- it is to stop reaching for the "
        "writer from the web surface."
    )


def test_the_dashboard_scan_actually_reads_the_dashboard_package():
    """
    FLOOR: the file set. If `dashboard_files()` returned nothing -- a renamed
    package, a dropped `PRODUCTION_PACKAGES` entry, a moved repo root -- every
    assertion above would pass over an empty list, which is precisely the shape
    of the eight checks this project has already closed for examining nothing.
    """
    scanned = {_relative(p) for p in dashboard_files()}
    assert scanned, "the dashboard scan found no files under dashboard/"
    assert "dashboard/app.py" in scanned, sorted(scanned)
    assert "dashboard/asset_scope.py" in scanned, sorted(scanned)
    assert "dashboard/routes/performance.py" in scanned, sorted(scanned)

    # FLOOR 2, Plan 09-07's own scope: the corpus must reach the files added
    # AFTER the scan was written. A scan whose file set silently misses the
    # newest modules is the ninth vacuous check this project would have shipped,
    # and every one of these arrived in a wave the scan was already running
    # through -- `team.py` and `frequency.py` from Phase 9's own plans, and
    # `posts.py`, `advisory.py` and `strategy.py` added 2026-09-10/11.
    #
    # NAMED rather than derived from the directory, deliberately. Deriving the
    # expectation from the same walk the scan uses would make this assertion
    # true by construction -- it would pass over an empty directory. The names
    # are the independent statement of what ought to be there.
    for added_later in (
        "dashboard/routes/team.py",
        "dashboard/routes/frequency.py",
        "dashboard/routes/posts.py",
        "dashboard/routes/advisory.py",
        "dashboard/routes/strategy.py",
    ):
        assert added_later in scanned, (
            f"{added_later} exists but the writer scan does not reach it; "
            f"every route added since the scan was written is unguarded"
        )

    #: Every `__init__.py` under `dashboard/` is an empty package marker;
    #: `app.py` is module-level FastAPI/Jinja2 wiring with no `def`/`class` of
    #: its own (`dashboard/app.py`, read this session) -- both legitimately
    #: parse to zero definitions, unlike every route/service module.
    definition_free_names = {"__init__.py", "app.py"}
    for path in dashboard_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if path.name in definition_free_names:
            continue
        defs = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ]
        assert defs, f"{_relative(path)} parsed to zero definitions"


#: The modules that legitimately write or hold the accessor for each of the
#: four guarded tables -- `test_sandbox_writer.py::REAL_ACCESSORS`, restated.
REAL_ACCESSORS = (
    "learning/scorecards.py",
    "learning/playbook.py",
    "learning/posteriors.py",
)


def test_the_real_writers_of_all_four_tables_would_be_flagged_if_scanned():
    """
    FLOOR: the scan can see EVERY guarded table, not a subset. The forward
    direction has no exemption to prove non-empty, so this is the equivalent
    floor -- it points the REAL scan function at the modules that really do
    write these four tables and requires a hit for each one. Without it, a typo
    in `GUARDED_TABLES` would make the test above pass for the worst possible
    reason: it would be guarding a name nothing can ever match.
    """
    seen: set[str] = set()
    for relative_path in REAL_ACCESSORS:
        path = REPO_ROOT / relative_path
        assert path.is_file(), f"{relative_path} is gone; this floor names nothing"
        source = path.read_text(encoding="utf-8")
        hits = forbidden_dashboard_access(ast.parse(source, filename=str(path)), source)
        assert hits, (
            f"{relative_path} trips no rule at all. Either its writes moved -- "
            f"in which case something else now writes a governed table -- or "
            f"the SQL became composed and Rule W can no longer read it."
        )
        for table in GUARDED_TABLES:
            if any(table in evidence for rule, evidence in hits if rule == "W"):
                seen.add(table)

    assert seen == set(GUARDED_TABLES), (
        f"the forward scan can only see writes to {sorted(seen)}; this file "
        f"names all four of {list(GUARDED_TABLES)}. A table the scan cannot "
        f"see in a module that really does write it is a table dashboard/ "
        f"could write with nothing to notice."
    )


def test_the_guarded_table_writers_still_exist_by_that_name():
    """
    The name check is worth nothing if a writer has been renamed. Confirmed
    against the real modules rather than restated a second time, so a future
    rename turns this red instead of leaving the check guarding a name nobody
    can call.
    """
    sources = {
        "learning/scorecards.py": ("write_post_score", "write_scorecard"),
        "learning/playbook.py": ("write_playbook_entry", "judge_playbook_entry"),
        "learning/posteriors.py": ("update_posterior", "seed_prior"),
    }
    for relative_path, names in sources.items():
        source = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
        for name in names:
            assert f"def {name}(" in source, (
                f"{relative_path} no longer defines {name}; the writer-name "
                f"check now guards a name that cannot be called"
            )


def test_the_guarded_tables_are_four_real_tables_in_the_schema():
    """
    `GUARDED_TABLES` is restated rather than imported, so it needs its own
    drift test. Checked against the SCHEMA -- what the four names actually
    refer to -- rather than against any module.
    """
    schema = (REPO_ROOT / "db" / "migrations" / "002_full_schema.sql").read_text(
        encoding="utf-8"
    )
    for table in GUARDED_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in schema, table


def test_the_dashboard_package_is_covered_by_the_production_package_list():
    """
    The claim the whole scan rests on, stated where the next reader sees it.
    `test_permission_discipline.test_the_production_package_list_covers_every_
    package_on_disk` is the control that makes it true; a `dashboard` missing
    from that tuple would leave this scan iterating an empty list with nothing
    going red to say so.
    """
    assert DASHBOARD_PACKAGE in PRODUCTION_PACKAGES
    assert dashboard_files()


# ---------------------------------------------------------------------------
# The permanent non-vacuity floor: synthetic evasions, run through the REAL
# scan functions on every test run.
# ---------------------------------------------------------------------------

#: Seven evasion shapes, `test_sandbox_writer.py::FORWARD_EVASIONS`'s exact
#: corpus -- every one of the four guarded tables appears at least once
#: (`test_every_guarded_table_appears_in_the_corpus` below is the floor under
#: THAT claim).
FORWARD_EVASIONS = [
    'conn.execute("INSERT INTO post_scores (publication_id) VALUES (%s)", (p,))',
    'conn.execute("UPDATE agent_scorecards SET verdict = %s WHERE id = %s", (v, i))',
    'conn.execute("DELETE FROM playbook WHERE id = %s", (i,))',
    'conn.execute("TRUNCATE posteriors")',
    # Case and newlines: the shape a real multi-line SQL literal has.
    '_SQL = """insert into\n    playbook\n    (scope)\n    values (%s)"""',
    # Schema-qualified and quoted, which a copy-paste from psql produces.
    'conn.execute(\'INSERT INTO public."posteriors" (scope) VALUES (%s)\', (s,))',
    # Adjacent-literal concatenation, which Python folds into ONE Constant.
    'conn.execute(\n    "INSERT INTO agent_scorecards "\n'
    '    "(agent_role, period) VALUES (%s, %s)",\n    (r, p),\n)',
]


@pytest.mark.parametrize("source", FORWARD_EVASIONS)
def test_the_forward_scan_catches_a_real_write(source: str):
    """
    FLOOR: the scan has caught something, in all seven shapes a real write has
    been spelled in this codebase or in a psql copy-paste. Every case runs the
    REAL `forbidden_dashboard_access` over a synthetic in-memory module, so
    what is exercised is the function the scan above calls and not a
    re-implementation of it.
    """
    hits = forbidden_dashboard_access(ast.parse(source), source)
    assert any(rule == "W" for rule, _ in hits), f"the forward scan missed {source!r}"


def test_every_guarded_table_appears_in_the_corpus():
    """
    The floor under the floor. Seven cases that all named one table would leave
    three of the four completely untested by the parametrization above.
    """
    corpus = " ".join(FORWARD_EVASIONS)
    for table in GUARDED_TABLES:
        assert table in corpus, table


def test_the_forward_scan_catches_a_write_it_cannot_read():
    """
    Rule D: composed SQL, which Rule W is structurally unable to see. The
    honest response is not a cleverer regex -- it is to refuse the construct
    near these tables at all.
    """
    source = (
        'TABLE = "post_scores"\n'
        "def go(conn, p):\n"
        '    conn.execute("INSERT INTO " + TABLE + " (publication_id) VALUES (%s)", (p,))\n'
    )
    hits = forbidden_dashboard_access(ast.parse(source), source)
    assert [rule for rule, _ in hits] == ["D"], hits


@pytest.mark.parametrize(
    "source",
    [
        'conn.execute("SELECT count(*) FROM playbook")',
        'conn.execute("SELECT id FROM posteriors WHERE attribute = %s", (a,))',
        'conn.execute("SELECT count(*) FROM posteriors WHERE scope = %s", (s,))',
        'conn.execute("SELECT alpha, beta FROM experiments")',
        'LABEL = "the playbook is where beliefs live"',
    ],
)
def test_the_forward_scan_leaves_reads_and_prose_alone(source: str):
    """
    The other direction, and it matters as much. A rule that flags everything
    is not a rule, it is a thing people turn off -- and the first thing turned
    off would be the one guarding the four tables that matter. Reads are legal
    here (unlike `test_sandbox_writer.py`'s Rule R for `posteriors`/`playbook`;
    see the module docstring for why this scan has no Rule R at all) -- the
    dashboard's legitimate read path is
    `learning.scorecards.read_matured_post_scores`, and a rule that flagged
    reads would flag that accessor's own call site in `ops/reporting.py`.
    """
    hits = [rule for rule, _ in forbidden_dashboard_access(ast.parse(source), source)]
    assert "W" not in hits, f"over-fired on {source!r}: {hits}"


def test_prose_that_names_a_governed_table_in_order_to_explain_the_rule_is_not_a_write():
    """
    The prose delimitation, asserted against the REAL `ops/reporting.py`,
    whose module docstring names all four tables (`post_scores` explicitly,
    the others by class) in order to explain why the query functions below it
    read them only through the accessor. A scan that flagged the docstring
    would have exactly one fix available -- stop explaining the rule -- and a
    rule nobody explains is one somebody deletes.
    """
    path = REPO_ROOT / "ops" / "reporting.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))

    prose = _prose_ids(tree)
    prose_naming_a_table = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) in prose
        and any(table in node.value for table in GUARDED_TABLES)
    ]
    assert prose_naming_a_table, (
        "ops/reporting.py no longer names a guarded table in prose, so the "
        "delimitation is not being exercised and this test would pass against "
        "a scan with no prose handling at all"
    )
    # ops/reporting.py itself is NOT under dashboard/, so the forward scan does
    # not run on it -- but the prose-detection machinery it shares with the
    # dashboard scan (`_prose_ids`) must not flag its own docstring either,
    # which is what `forbidden_dashboard_access` re-run against it here proves.
    assert not forbidden_dashboard_access(tree, source)


def test_the_writer_check_would_catch_every_spelling():
    """
    FLOOR for the writer-name check, over all three routes it claims to cover
    -- `test_sandbox_writer.py::test_the_writer_check_would_catch_every_
    spelling`'s exact shape.
    """
    source = (
        "from learning.scorecards import write_post_score\n"
        "from learning import posteriors\n"
        "def go(conn):\n"
        "    write_post_score(conn, scored_by='x', publication_id=1, composite_score=0.9)\n"
        "    posteriors.update_posterior(conn, scope='x')\n"
    )
    hits = writer_function_references(ast.parse(source))
    assert len(hits) >= 3, hits
    assert any("import" in hit for hit in hits)
    assert any(hit.endswith(".update_posterior") for hit in hits)


# ---------------------------------------------------------------------------
# FLOOR 2 (Plan 09-07): the rules fire on the files added AFTER the scan
# ---------------------------------------------------------------------------

#: Route modules that did not exist when this scan was written. FLOOR 1 proved
#: the rules work; this proves they work on the code they were added for.
#:
#: `strategy.py` is the plant target rather than an older module for the reason
#: 09-07 gives: re-planting in a file 09-01 already used would re-prove FLOOR 1
#: and say nothing about whether the corpus grew with the package.
NEWER_ROUTE_MODULES = (
    "dashboard/routes/team.py",
    "dashboard/routes/frequency.py",
    "dashboard/routes/posts.py",
    "dashboard/routes/advisory.py",
    "dashboard/routes/strategy.py",
)


@pytest.mark.parametrize("relative", NEWER_ROUTE_MODULES)
def test_a_planted_writer_call_is_caught_in_each_newer_route_module(relative):
    """
    A REAL file's real source, mutated in memory, must trip the scan.

    Plan 09-07 asks for a violation planted in one of the new files, observed
    RED, then reverted. That was done by hand for `routes/strategy.py` on
    2026-09-11 and the scan named both the import and the call by line -- but a
    manual act proves the scan worked once, on one afternoon. This is the same
    proof made repeatable, and made over EVERY module added since the scan was
    written rather than the one somebody happened to pick.

    In memory rather than on disk, deliberately: a plant-and-revert against a
    real file is one crash away from committing the violation it was
    demonstrating, and this file's own header warns about exactly that shape of
    risk for `generation/qa_gates.py`.
    """
    path = REPO_ROOT / relative
    assert path.exists(), f"{relative} is gone; update NEWER_ROUTE_MODULES"

    clean = path.read_text(encoding="utf-8")
    clean_tree = ast.parse(clean)
    assert not writer_function_references(clean_tree), (
        f"{relative} already references a guarded writer"
    )

    planted = clean + (
        "\n\ndef _planted_violation(conn):\n"
        "    write_scorecard(conn, agent_role='cmo', period='x', kpi_json={})\n"
    )
    hits = writer_function_references(ast.parse(planted))
    assert hits, f"the scan did not catch a planted writer call in {relative}"
    assert any("write_scorecard" in hit for hit in hits), hits


def test_the_newer_modules_are_the_ones_the_corpus_reaches():
    """
    Non-vacuity for the parametrisation above: every module it plants into must
    actually be in the scanned corpus. Otherwise this file could prove the rules
    fire on source the real scan never reads -- which is the exact failure
    FLOOR 2 exists to prevent, committed inside FLOOR 2's own test.
    """
    scanned = {_relative(p) for p in dashboard_files()}
    for relative in NEWER_ROUTE_MODULES:
        assert relative in scanned, relative
