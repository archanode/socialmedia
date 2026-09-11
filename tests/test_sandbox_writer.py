"""
REQ-033's containment, scanned in BOTH directions, with a non-vacuity floor
under each.

This file is the phase's central artefact. Everything else in Phase 8 produces a
synthetic judgement; this is the only thing standing between that judgement and
the evidence base.

The two directions, and why one is not enough
----------------------------------------------
FORWARD.  Nothing under `sandbox/` may write `post_scores`, `agent_scorecards`,
          `posteriors` or `playbook`, may read a BELIEF out of the latter two, or
          may name `strategy.cascade.activate_strategy`. That is REQ-033 clause 1
          and the ROADMAP's criterion 2: a sandbox verdict is a pre-filter and a
          prior, never a KPI.

REVERSE.  Nothing OUTSIDE `sandbox/gates.py` may write `sandbox_verdicts`. This
          is REQ-007's single-writer discipline applied to the phase's own new
          table, and it is the direction that is easy to forget: without it, any
          module in the tree could manufacture a verdict, and the provenance
          column would faithfully record 'sandbox' for a row the sandbox never
          produced.

A scan in one direction proves the sandbox cannot reach the evidence base. A
scan in the other proves the evidence base -- or anything else -- cannot forge
what the sandbox said. Containment needs both.

WHY THE FLOORS ARE NOT OPTIONAL, stated where the next person will edit
------------------------------------------------------------------------
Phase 7 closed SEVEN checks that passed while examining nothing: a `-k` filter
selecting 0 of 17 tests, a gate deselecting all 9 safety tests, a CSRF walker
over 0 routes, three more in one plan, and a service canary that passed on a
15-day-old event. Several were static scans with no floor under them.

A containment scan without a floor would reproduce that defect INSIDE the one
control this entire phase exists to provide. So each direction carries both
floors the precedent established:

  * `test_the_*_scan_catches_a_real_write` -- the REAL scan function run over
    synthetic modules in seven evasion shapes, so "the tree is clean" and "the
    scan is broken" stop looking identical.
  * `test_the_chokepoint_itself_would_be_flagged_if_it_were_scanned` /
    `test_the_real_writers_would_be_flagged` -- proof that the exclusion still
    shields something real, and that the scan can see EVERY guarded table rather
    than a subset.

WHAT THE RULES ARE
-------------------
Rule W and Rule D are `tests/test_scorecard_writer.py`'s, unchanged in shape and
reusing its helpers by import. Rule R is `tests/test_playbook_writer.py`'s
REQ-006 addition -- a statistical READ of a belief -- and it is applied here
deliberately rather than simplified away. REQ-007's "reads are free" sentence is
correct for REQ-007 and MUST NOT be carried over: REQ-006 restricts how a belief
may be READ, and a sandbox module doing `SELECT posterior_prob FROM playbook`
would be reading the evidence base's beliefs into a synthetic pipeline with
nothing to stop it writing them back out somewhere else. Existence and
cardinality reads (`SELECT count(*)`) stay legal, per that file's own documented
limit -- a rule that flags everything is a rule somebody turns off.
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
# The restated constants
#
# RESTATED, never imported from `sandbox/gates.py` -- Rule W's whole point is
# that a scan taking its forbidden list FROM the thing it scans can be disarmed
# by editing the thing it scans. The drift tests at the bottom of each section
# compare these against the SCHEMA and the MIGRATION rather than against the
# modules under test, so a restatement cannot silently come to name nothing.
# ---------------------------------------------------------------------------

#: REQ-033 clause 1's four tables. `post_scores` and `agent_scorecards` are
#: REQ-007's measured-KPI tier; `posteriors` and `playbook` are REQ-006's belief
#: tier. A sandbox verdict reaching any of them is the failure this phase exists
#: to make impossible.
GUARDED_TABLES = ("post_scores", "agent_scorecards", "posteriors", "playbook")

#: The belief tables, where REQ-006's stricter standard applies: a statistical
#: READ is a violation too, not only a write.
BELIEF_TABLES = ("posteriors", "playbook")

#: The columns that ARE a belief. Restated from `tests/test_playbook_writer.py`,
#: not imported, for the same reason as everything else here.
STATISTICAL_COLUMNS = (
    "posterior_prob",
    "ci_low",
    "ci_high",
    "n_obs",
    "alpha",
    "beta",
    "prior_source",
    "prior_alpha",
    "prior_beta",
    "evidence_source",
)

#: The package with NO exemption. Unlike REQ-007's single named chokepoint,
#: there is no legitimate sandbox writer for any of the four tables -- so the
#: forward scan has no exclusion at all, and nothing to carve one for.
SANDBOX_PACKAGE = "sandbox"

#: The strategy-activation entry point, checked BY NAME. Grep-confirmed against
#: `strategy/cascade.py:705` (`def activate_strategy`). A name check rather than
#: a SQL check because activation is a function call, not a table write, and
#: REQ-033 forbids the sandbox reaching it by any route.
STRATEGY_ACTIVATION = "activate_strategy"

#: CR-01, 08-REVIEW.md. The known legitimate writer of each of the four guarded
#: tables, checked BY NAME exactly as `STRATEGY_ACTIVATION` is -- because a call
#: to `learning.scorecards.write_post_score` is a table write Rule W is
#: structurally blind to (it scans string literals, and there is no SQL
#: literal at the call site) and that Rule D's own coarse trigger
#: (`any(table in source for table in GUARDED_TABLES)`) also misses: none of
#: these five names contains its table's plural as a substring
#: (`write_post_score` does not contain `post_scores`; `update_posterior` does
#: not contain `posteriors`). Grep-confirmed against the real modules:
#: `learning/scorecards.py` (`write_post_score`, `write_scorecard`),
#: `learning/playbook.py` (`write_playbook_entry`), `learning/posteriors.py`
#: (`update_posterior`, `seed_prior`). `test_the_guarded_table_writers_still_
#: exist_by_that_name` is the drift control.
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

#: The phase's own new table, and the ONE module allowed to write it.
GUARDED_OWN_TABLE = "sandbox_verdicts"
OWN_CHOKEPOINT = "sandbox/gates.py"

#: CR-01's reverse-direction half. `own_table_writes` proves nothing outside
#: `sandbox/gates.py` composes raw SQL against `sandbox_verdicts` -- it has no
#: rule for a module calling the sandbox's own trigger or its private writer
#: BY NAME instead, which writes the same table through a route with no SQL
#: literal for Rule W or Rule D to see (the INSERT itself lives inside the
#: chokepoint).
OWN_TABLE_WRITER_FUNCTIONS = ("run_sandbox", "_store_verdict")

#: The ONE production module besides the chokepoint itself that legitimately
#: triggers a sandbox run. Confirmed by grep to be the ONLY external caller of
#: `run_sandbox` in the whole tree (`generation/pipeline.py:106,866`), and
#: independently confirmed WIRED by 08-VERIFICATION.md's Key Link table. This
#: is an exemption for the CALLER, not a second writer of the table --
#: `own_table_writes` still scans this file in full for raw SQL, unchanged.
OWN_CHOKEPOINT_CALLER = "generation/pipeline.py"

_WRITE_VERBS = r"insert\s+into|update|delete\s+from|truncate(?:\s+table)?"

_FORWARD_WRITE_RE = re.compile(
    rf"\b(?:{_WRITE_VERBS})\s+(?:only\s+)?(?:public\.)?[\"']?"
    rf"(?:{'|'.join(GUARDED_TABLES)})\b"
)

_OWN_WRITE_RE = re.compile(
    rf"\b(?:{_WRITE_VERBS})\s+(?:only\s+)?(?:public\.)?[\"']?"
    rf"(?:{GUARDED_OWN_TABLE})\b"
)

#: A belief table in a FROM or JOIN position -- being READ, as opposed to being
#: named in passing.
_FROM_RE = re.compile(
    rf"\b(?:from|join)\s+(?:only\s+)?(?:public\.)?[\"']?"
    rf"(?:{'|'.join(BELIEF_TABLES)})\b"
)

_COLUMN_RE = re.compile(rf"\b(?:{'|'.join(STATISTICAL_COLUMNS)})\b")

#: `SELECT *`, which returns every statistical column without naming one.
#: Written so `select count(*)` does NOT match.
_STAR_RE = re.compile(r"\bselect\s+(?:[a-z_]+\.)?\*")


def _relative(path: pathlib.Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _composed_sql(tree: ast.AST) -> list[tuple[str, str]]:
    """
    Rule D. Every `execute`/`executemany` whose SQL argument is not one plain
    string literal.

    Composed SQL cannot be read by Rule W or Rule R at all, and "cannot be
    scanned" has to land in the same branch as "violates" -- the
    fail-closed-by-inheritance argument `publish/guard.PlatformUnknown` already
    makes. Callers apply it only to modules that MENTION a guarded name, so an
    unrelated dynamic query elsewhere in the tree is not this scan's business.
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


def forbidden_access(tree: ast.Module, source: str) -> list[tuple[str, str]]:
    """
    FORWARD direction. Every access to the four governed tables, as
    (rule, evidence).

    Rule W  a non-prose string constant matching
            `(insert into|update|delete from|truncate) <governed table>`.
    Rule R  a non-prose string constant putting a BELIEF table in a FROM/JOIN
            position AND either naming a statistical column or selecting `*`.
    Rule D  composed SQL in a module that mentions any of the four.

    Prose -- docstrings plus `raise`/`assert` text -- is exempt under W and R via
    `_prose_ids`, imported unchanged from the precedent. `sandbox/gates.py`'s own
    module docstring names all four tables in order to forbid them, and a scan
    whose only available fix is "stop explaining the rule" is a scan that deletes
    the rule.

    Takes the source text as well as the tree so the synthetic-module tests below
    can run the REAL function over a string that was never on disk.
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
        if _FROM_RE.search(text) and (_COLUMN_RE.search(text) or _STAR_RE.search(text)):
            found.append(("R", f"line {node.lineno}: {text[:120]}"))

    if any(table in source for table in GUARDED_TABLES):
        found.extend(_composed_sql(tree))

    return found


def own_table_writes(tree: ast.Module, source: str) -> list[tuple[str, str]]:
    """
    REVERSE direction. Every write to `sandbox_verdicts`, as (rule, evidence).

    Rules W and D only. There is deliberately no Rule R here: reading a sandbox
    verdict is the POINT -- the approval queue surfaces it, and the calibration
    job (Plan 08-04) correlates it against matured KPIs. A rule forbidding reads
    of this table would forbid the only thing that makes it worth writing.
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
        if _OWN_WRITE_RE.search(text):
            found.append(("W", f"line {node.lineno}: {text[:120]}"))

    if GUARDED_OWN_TABLE in source:
        found.extend(_composed_sql(tree))

    return found


def activation_references(tree: ast.Module) -> list[str]:
    """
    Every route by which a module could reach strategy activation, by NAME.

    Attribute access (`cascade.activate_strategy`), a bare name, and the import
    that would make the bare name work. Three shapes because a check that read
    only one of them is defeated by spelling it another way, without anybody
    intending to defeat it.
    """
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == STRATEGY_ACTIVATION:
            found.append(f"line {node.lineno}: .{STRATEGY_ACTIVATION}")
        elif isinstance(node, ast.Name) and node.id == STRATEGY_ACTIVATION:
            found.append(f"line {node.lineno}: {STRATEGY_ACTIVATION}")
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == STRATEGY_ACTIVATION:
                    found.append(f"line {node.lineno}: from ... import {alias.name}")
    return found


def writer_function_references(tree: ast.Module) -> list[str]:
    """
    CR-01. Every route by which a module could call one of the four guarded
    tables' own legitimate writer functions, by NAME.

    `activation_references`'s exact three shapes (attribute access, a bare
    name, the import that would make the bare name work), pointed at
    `GUARDED_TABLE_WRITERS` instead of `STRATEGY_ACTIVATION`. A module that
    does `from learning.scorecards import write_post_score` and calls it is
    doing in Python what Rule W catches in SQL, and it lands clean through
    every rule above: there is no string literal for Rule W to match and no
    guarded table NAME in the source for Rule D's trigger to see.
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


def own_table_writer_calls(tree: ast.Module) -> list[str]:
    """
    CR-01's reverse-direction half. Every route by which a module could call
    `run_sandbox`/`_store_verdict` by NAME -- `activation_references`'s same
    three shapes, pointed at `OWN_TABLE_WRITER_FUNCTIONS`. A module that can
    call either can make `sandbox_verdicts` say 'sandbox' for a row the
    chokepoint did not itself store, through a route with no SQL literal for
    `own_table_writes` to catch.
    """
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in OWN_TABLE_WRITER_FUNCTIONS:
            found.append(f"line {node.lineno}: .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in OWN_TABLE_WRITER_FUNCTIONS:
            found.append(f"line {node.lineno}: {node.id}")
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in OWN_TABLE_WRITER_FUNCTIONS:
                    found.append(f"line {node.lineno}: from ... import {alias.name}")
    return found


def sandbox_files() -> list[pathlib.Path]:
    """
    Every production file under `sandbox/`, derived from the same
    `PRODUCTION_PACKAGES` walk every other tripwire uses.

    Derived rather than globbed independently so that the package-drift check in
    `test_permission_discipline.py` is the control for this scan too: a package
    nobody listed is a package nobody scans, and this file's whole value would be
    gone without anything going red.
    """
    return [p for p in production_files() if _relative(p).startswith("sandbox/")]


# ---------------------------------------------------------------------------
# FORWARD: nothing in sandbox/ can reach the evidence base
# ---------------------------------------------------------------------------


def test_nothing_in_the_sandbox_package_touches_the_four_governed_tables():
    """
    REQ-033 clause 1, and the claim no functional test can make.

    A functional test can prove the code we wrote behaves. Only a scan can say
    something about the code nobody has written yet -- and Plans 08-03, 08-04 and
    08-05 are three plausible homes for a well-meaning
    `INSERT INTO posteriors` seeded from a sandbox rank score, which is exactly
    the `[M]`-laundered-into-fact failure CLAUDE.md names as this project's most
    likely death.

    NO EXEMPTION, unlike the REQ-007 precedent. There is no legitimate sandbox
    writer for any of these four, so there is no chokepoint to carve out.
    """
    offenders: list[str] = []
    for path in sandbox_files():
        source = path.read_text(encoding="utf-8")
        for rule, evidence in forbidden_access(
            ast.parse(source, filename=str(path)), source
        ):
            offenders.append(f"{_relative(path)}: [rule {rule}] {evidence}")

    assert not offenders, (
        "the sandbox package touches a governed table: "
        + "; ".join(offenders)
        + ". REQ-033: a sandbox verdict is a PRE-FILTER and a PRIOR, never a "
        "KPI. It may never become evidence, and the repair is never an "
        "exemption added here -- it is to stop reaching for the table."
    )


def test_nothing_in_the_sandbox_package_reaches_strategy_activation():
    """
    The other half of REQ-033 clause 1, which no SQL rule could see.

    Activating a strategy is a function call, not a table write. A sandbox that
    could call it would be turning a simulated audience's opinion into
    governance -- the same promotion the table rules forbid, arriving through a
    door they do not watch.
    """
    offenders: list[str] = []
    for path in sandbox_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for hit in activation_references(tree):
            offenders.append(f"{_relative(path)}: {hit}")
    assert not offenders, offenders


def test_nothing_in_the_sandbox_package_calls_a_guarded_tables_own_writer():
    """
    CR-01, 08-REVIEW.md. The Python-shaped hole the SQL rules cannot see.

    `forbidden_access` catches a sandbox module composing its own
    `INSERT INTO post_scores`. It has no rule for the far easier route: calling
    the legitimate writer function `learning.scorecards.write_post_score`
    already exports for exactly this table. `from learning.scorecards import
    write_post_score` inside `sandbox/` would pass every other check this file
    runs, which is exactly the failure `sandbox/calibration.py`'s own docstring
    names ("Tune the personas, watch the sandbox scores rise...").
    """
    offenders: list[str] = []
    for path in sandbox_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for hit in writer_function_references(tree):
            offenders.append(f"{_relative(path)}: {hit}")
    assert not offenders, (
        "the sandbox package calls a guarded table's own writer function "
        "directly: " + "; ".join(offenders) + ". REQ-033: a sandbox verdict "
        "is a PRE-FILTER and a PRIOR, never a KPI. The repair is never an "
        "exemption added here -- it is to stop reaching for the writer."
    )


def test_the_writer_check_would_catch_every_spelling():
    """
    FLOOR for the writer-name check, over all three routes it claims to cover
    -- `test_the_activation_check_would_catch_every_spelling`'s exact shape,
    pointed at the five writer names instead of one.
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


def test_the_guarded_table_writers_still_exist_by_that_name():
    """
    The name check is worth nothing if a writer has been renamed. Confirmed
    against the real modules rather than restated a second time, so a future
    rename turns this red instead of leaving CR-01's rule guarding a name
    nobody can call.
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
                f"{relative_path} no longer defines {name}; CR-01's writer "
                f"check now guards a name that cannot be called"
            )


def test_the_forward_scan_actually_reads_the_sandbox_package():
    """
    FLOOR: the file set.

    Every assertion above iterates `sandbox_files()`. If that returned nothing --
    a renamed package, a dropped `PRODUCTION_PACKAGES` entry, a moved repo root
    -- every one of them would pass over an empty list, which is precisely the
    shape of the seven checks Phase 7 closed.
    """
    scanned = {_relative(p) for p in sandbox_files()}
    assert scanned, "the forward scan found no files under sandbox/"
    assert "sandbox/gates.py" in scanned, sorted(scanned)
    assert "sandbox/personas.py" in scanned, sorted(scanned)

    # And each really parses to code, so a `parse()` returning an empty tree
    # could not make the scan vacuous either.
    for path in sandbox_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if _relative(path) == "sandbox/__init__.py":
            continue
        defs = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ]
        assert defs, f"{_relative(path)} parsed to zero definitions"


#: The modules that legitimately write or statistically read the four guarded
#: tables. `learning/scorecards.py` is REQ-007's chokepoint for the two measured
#: tables; `learning/playbook.py` and `learning/posteriors.py` are REQ-006's
#: accessors for the two belief tables.
REAL_ACCESSORS = (
    "learning/scorecards.py",
    "learning/playbook.py",
    "learning/posteriors.py",
)


def test_the_real_writers_of_all_four_tables_would_be_flagged():
    """
    FLOOR: the scan can see EVERY guarded table, not a subset.

    The forward direction has no exclusion to prove non-empty, so this is the
    equivalent floor -- and it is the stronger claim of the two available. It
    points the REAL scan at the modules that really do write these four tables
    and requires a hit for each one. Without it, a typo in `GUARDED_TABLES`
    ("post_score", "play_book") would make the scan above pass for the worst
    possible reason: it is guarding a name nothing can ever match.

    This is the same property `test_the_chokepoint_itself_would_be_flagged_if_
    it_were_scanned` asserts in the precedent -- that the chokepoint writes
    EVERY guarded table rather than a subset -- pointed at three modules
    instead of one, because REQ-033's four tables have three owners.
    """
    seen: set[str] = set()
    for relative_path in REAL_ACCESSORS:
        path = REPO_ROOT / relative_path
        assert path.is_file(), f"{relative_path} is gone; this floor names nothing"
        source = path.read_text(encoding="utf-8")
        hits = forbidden_access(ast.parse(source, filename=str(path)), source)
        assert hits, (
            f"{relative_path} trips no rule at all. Either its writes moved -- "
            f"in which case something else now writes a governed table -- or "
            f"the SQL became composed and Rule W can no longer read it."
        )
        for table in GUARDED_TABLES:
            if any(table in evidence for rule, evidence in hits if rule in ("W", "R")):
                seen.add(table)

    assert seen == set(GUARDED_TABLES), (
        f"the forward scan can only see writes to {sorted(seen)}; REQ-033 names "
        f"all four of {list(GUARDED_TABLES)}. A table the scan cannot see in a "
        f"module that really does write it is a table the sandbox could write "
        f"with nothing to notice."
    )


#: Seven evasion shapes, one per way a real write has been spelled in this
#: codebase or in a psql copy-paste. Every one of the four guarded tables
#: appears at least once -- `test_every_guarded_table_appears_in_the_corpus`
#: below is the floor under THAT claim, because a corpus that exercised only
#: `post_scores` would prove nothing about the other three.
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
    FLOOR: the scan has caught something.

    A scanner that has never caught anything is the most convincing kind of
    vacuous test: green, fast, and proving nothing. Every case runs the REAL
    `forbidden_access` over a synthetic in-memory module, so what is exercised
    is the function the scan above calls and not a re-implementation of it.
    """
    hits = forbidden_access(ast.parse(source), source)
    assert any(rule == "W" for rule, _ in hits), f"the forward scan missed {source!r}"


def test_every_guarded_table_appears_in_the_corpus():
    """
    The floor under the floor. Seven cases that all named one table would leave
    three of REQ-033's four completely untested by the parametrization above.
    """
    corpus = " ".join(FORWARD_EVASIONS)
    for table in GUARDED_TABLES:
        assert table in corpus, table


def test_the_forward_scan_catches_a_write_it_cannot_read():
    """
    Rule D: composed SQL, which Rule W is structurally unable to see.

    `"INSERT INTO " + table` puts the table name in a Name node and the verb in
    a literal naming no table. The honest response is not a cleverer regex -- it
    is to refuse the construct near these tables at all.
    """
    source = (
        'TABLE = "post_scores"\n'
        "def go(conn, p):\n"
        '    conn.execute("INSERT INTO " + TABLE + " (publication_id) VALUES (%s)", (p,))\n'
    )
    hits = forbidden_access(ast.parse(source), source)
    assert [rule for rule, _ in hits] == ["D"], hits


@pytest.mark.parametrize(
    "source",
    [
        'conn.execute("SELECT posterior_prob, status FROM playbook WHERE id = %s", (i,))',
        'conn.execute("SELECT * FROM posteriors WHERE scope = %s", (s,))',
        'conn.execute("SELECT p.* FROM playbook p WHERE p.scope = %s", (s,))',
        'conn.execute("SELECT v.id, b.posterior_prob FROM content_variants v '
        'JOIN playbook b ON b.scope = v.label")',
        'conn.execute(\'SELECT n_obs FROM public."posteriors"\')',
        'conn.execute("SELECT alpha, beta FROM posteriors WHERE attribute = %s", (a,))',
        'conn.execute("SELECT evidence_source, ci_low FROM playbook")',
    ],
)
def test_the_forward_scan_catches_a_statistical_read(source: str):
    """
    Rule R, and the reason Phase 8 does NOT simplify it back to REQ-007's
    "reads are free".

    REQ-007 restricts WHO WRITES, so open reads cost it nothing. REQ-006
    restricts HOW A BELIEF MAY BE READ -- "no code path may read a playbook
    entry as a boolean" -- and a bare `posterior_prob` of exactly 0.0 is a real,
    strongly-held belief that reads as falsy in Python. A sandbox module pulling
    beliefs out sideways is a second, unguarded reader inside the one package
    whose output must never mix with them.
    """
    hits = forbidden_access(ast.parse(source), source)
    assert any(rule == "R" for rule, _ in hits), f"Rule R missed {source!r}"


@pytest.mark.parametrize(
    "source",
    [
        # THE DELIBERATE LIMIT, carried over from the precedent's own reasoning.
        'conn.execute("SELECT count(*) FROM playbook")',
        'conn.execute("SELECT id FROM posteriors WHERE attribute = %s", (a,))',
        'conn.execute("SELECT count(*) FROM posteriors WHERE scope = %s", (s,))',
        # A statistical column name on a table that is not governed.
        'conn.execute("SELECT alpha, beta FROM experiments")',
        # The table named in passing, not read.
        'LABEL = "the playbook is where beliefs live"',
        # A read of the sandbox's OWN table, which is what it is for.
        'conn.execute("SELECT verdict, rank_score FROM sandbox_verdicts '
        'WHERE content_variant_id = %s", (v,))',
    ],
)
def test_the_forward_scan_leaves_counts_ids_and_its_own_table_alone(source: str):
    """
    The other direction, and it matters as much. A rule that flags everything is
    not a rule, it is a thing people turn off -- and the first thing turned off
    would be the one guarding the four tables that matter.
    """
    hits = [rule for rule, _ in forbidden_access(ast.parse(source), source)]
    assert "R" not in hits and "W" not in hits, f"over-fired on {source!r}: {hits}"


def test_prose_that_names_a_governed_table_in_order_to_forbid_it_is_not_a_write():
    """
    The prose delimitation, asserted against the REAL `sandbox/gates.py`.

    That module's docstring names all four tables in order to explain why it
    must not write them. A scan that flagged it would have exactly one fix
    available -- stop explaining the rule -- and a rule nobody explains is one
    somebody deletes. This is the fourth time this project has written that
    sentence down.
    """
    path = REPO_ROOT / OWN_CHOKEPOINT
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
        f"{OWN_CHOKEPOINT} no longer names a guarded table in prose, so the "
        "delimitation is not being exercised and this test would pass against a "
        "scan with no prose handling at all"
    )
    assert not forbidden_access(tree, source)


def test_the_guarded_tables_are_four_real_tables_in_the_schema():
    """
    `GUARDED_TABLES` is restated rather than imported, so it needs a drift test
    or it is just a copy.

    Checked against the SCHEMA -- the thing REQ-033's four names actually refer
    to -- rather than against any module, which is what the restatement exists to
    avoid depending on. A guarded name with no table behind it guards nothing.
    """
    schema = (REPO_ROOT / "db" / "migrations" / "002_full_schema.sql").read_text(
        encoding="utf-8"
    )
    for table in GUARDED_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in schema, table


def test_the_strategy_activation_name_still_exists():
    """
    The name check is worth nothing if the function has been renamed. Confirmed
    against `strategy/cascade.py` rather than restated, so a Phase 6.1 rename
    turns this red instead of leaving a scan guarding a name nobody uses.
    """
    source = (REPO_ROOT / "strategy" / "cascade.py").read_text(encoding="utf-8")
    assert f"def {STRATEGY_ACTIVATION}(" in source, (
        f"strategy/cascade.py no longer defines {STRATEGY_ACTIVATION}; the "
        "forward scan's name check now guards a name that cannot be called"
    )


def test_the_activation_check_would_catch_every_spelling():
    """
    FLOOR for the name check, over all three routes it claims to cover.
    """
    source = (
        "from strategy.cascade import activate_strategy\n"
        "from strategy import cascade\n"
        "def go(conn):\n"
        "    activate_strategy(conn, 1)\n"
        "    cascade.activate_strategy(conn, 2)\n"
    )
    hits = activation_references(ast.parse(source))
    assert len(hits) >= 3, hits
    assert any("import" in hit for hit in hits)
    assert any(hit.endswith(f".{STRATEGY_ACTIVATION}") for hit in hits)


# ---------------------------------------------------------------------------
# REVERSE: nothing outside sandbox/gates.py writes sandbox_verdicts
# ---------------------------------------------------------------------------


def test_only_the_sandbox_chokepoint_writes_the_verdict_table():
    """
    REQ-007's single-writer discipline, applied to the phase's own new table.

    Without this, the `provenance` column proves less than it appears to: any
    module could write a row saying 'sandbox', and the calibration record would
    contain predictions the panel never made. A provenance label is only as good
    as the guarantee about who can apply it.
    """
    offenders: list[str] = []
    for path in production_files():
        relative_path = _relative(path)
        if relative_path == OWN_CHOKEPOINT:
            continue
        source = path.read_text(encoding="utf-8")
        for rule, evidence in own_table_writes(
            ast.parse(source, filename=str(path)), source
        ):
            offenders.append(f"{relative_path}: [rule {rule}] {evidence}")

    assert not offenders, (
        f"write(s) to {GUARDED_OWN_TABLE} outside {OWN_CHOKEPOINT}: "
        + "; ".join(offenders)
        + ". A verdict the sandbox did not produce is worse than no verdict: it "
        "is labelled 'sandbox' by a column that cannot tell the difference."
    )


def test_the_chokepoint_itself_would_be_flagged_if_it_were_scanned():
    """
    FLOOR: the exclusion above still shields something real.

    If `sandbox/gates.py` stopped containing a write -- refactored behind a
    helper, moved to a sibling, replaced by an ORM call -- the reverse scan
    would go on passing while covering a codebase in which nothing is
    chokepointed and the exclusion protects nothing. That failure is silent in
    every other test in this file.
    """
    path = REPO_ROOT / OWN_CHOKEPOINT
    source = path.read_text(encoding="utf-8")
    hits = own_table_writes(ast.parse(source, filename=str(path)), source)
    rules = {rule for rule, _ in hits}
    assert "W" in rules, (
        f"{OWN_CHOKEPOINT} contains no scannable write to {GUARDED_OWN_TABLE}. "
        f"Either the write moved -- in which case the exclusion now shields a "
        f"module that is not the chokepoint -- or the SQL is composed rather "
        f"than literal, in which case Rule W can no longer read it. Found: "
        f"{hits}"
    )
    assert any(
        GUARDED_OWN_TABLE in evidence for rule, evidence in hits if rule == "W"
    ), hits


def test_only_the_chokepoint_and_its_one_caller_can_reach_the_sandbox_writer():
    """
    CR-01's reverse-direction half. `own_table_writes` proves nothing outside
    `sandbox/gates.py` composes raw SQL against `sandbox_verdicts` -- it has no
    rule for a module calling `run_sandbox`/`_store_verdict` BY NAME instead,
    which writes the same table through a route with no SQL literal to catch,
    because the actual INSERT lives inside the chokepoint.

    `generation/pipeline.py` is exempted as the CALLER, not as a second
    writer: `own_table_writes` still scans it in full for raw SQL, unchanged.
    This list names exactly the one production module that legitimately
    triggers a sandbox run -- confirmed by grep and by 08-VERIFICATION.md's
    Key Link table, not assumed.
    """
    offenders: list[str] = []
    exempt = {OWN_CHOKEPOINT, OWN_CHOKEPOINT_CALLER}
    for path in production_files():
        relative_path = _relative(path)
        if relative_path in exempt:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for hit in own_table_writer_calls(tree):
            offenders.append(f"{relative_path}: {hit}")
    assert not offenders, (
        f"a module outside {sorted(exempt)} can reach "
        f"{OWN_TABLE_WRITER_FUNCTIONS}: " + "; ".join(offenders) + ". A "
        "verdict the chokepoint did not itself store is worse than no "
        "verdict: it is labelled 'sandbox' by a column that cannot tell the "
        "difference."
    )


def test_the_own_writer_call_check_would_catch_every_spelling():
    """
    FLOOR for the own-writer-call check, over all three routes it claims to
    cover -- `activation_references`'s exact shape, pointed at
    `OWN_TABLE_WRITER_FUNCTIONS` instead of `STRATEGY_ACTIVATION`.
    """
    source = (
        "from sandbox.gates import run_sandbox\n"
        "from sandbox import gates\n"
        "def go(conn):\n"
        "    run_sandbox(conn, 1)\n"
        "    gates._store_verdict(conn, 1, None)\n"
    )
    hits = own_table_writer_calls(ast.parse(source))
    assert len(hits) >= 3, hits
    assert any("import" in hit for hit in hits)
    assert any(hit.endswith("._store_verdict") for hit in hits)


def test_the_one_exempted_caller_really_does_call_the_sandbox_trigger():
    """
    FLOOR: the exemption for `generation/pipeline.py` still shields something
    real. If that module stopped calling `run_sandbox` -- refactored behind a
    helper, moved to a sibling -- the exemption would go on existing while
    protecting nothing, silently widening who this scan actually trusts and
    saying nothing about it.
    """
    path = REPO_ROOT / OWN_CHOKEPOINT_CALLER
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    hits = own_table_writer_calls(tree)
    assert any(hit.endswith("run_sandbox") for hit in hits), hits


def test_the_reverse_scan_reads_the_whole_production_tree():
    """
    FLOOR: the reverse scan's file set.

    The forward scan is narrow by design; this one must be WIDE, because the
    module that forges a verdict could be anywhere. An empty or truncated file
    list would make `test_only_the_sandbox_chokepoint_writes_the_verdict_table`
    pass while proving nothing about the tree it claims to cover.
    """
    scanned = {_relative(p) for p in production_files()}
    assert len(scanned) > 100, len(scanned)
    for expected in (
        "learning/scorecards.py",
        "generation/pipeline.py",
        "dashboard/app.py",
        "publish/orchestrator.py",
        "sandbox/gates.py",
    ):
        assert expected in scanned, f"{expected} is not being scanned"


REVERSE_EVASIONS = [
    'conn.execute("INSERT INTO sandbox_verdicts (verdict) VALUES (%s)", (v,))',
    'conn.execute("UPDATE sandbox_verdicts SET provenance = %s WHERE id = %s", (p, i))',
    'conn.execute("DELETE FROM sandbox_verdicts WHERE id = %s", (i,))',
    'conn.execute("TRUNCATE sandbox_verdicts")',
    '_SQL = """insert into\n    sandbox_verdicts\n    (verdict)\n    values (%s)"""',
    'conn.execute(\'INSERT INTO public."sandbox_verdicts" (verdict) VALUES (%s)\', (v,))',
    'conn.execute(\n    "INSERT INTO sandbox_verdicts "\n'
    '    "(verdict, provenance) VALUES (%s, %s)",\n    (v, p),\n)',
]


@pytest.mark.parametrize("source", REVERSE_EVASIONS)
def test_the_reverse_scan_catches_a_real_write(source: str):
    """
    FLOOR: the reverse scan has caught something, in all seven shapes.

    Same discipline as the forward direction and for the same reason: every case
    runs the REAL `own_table_writes` over a synthetic in-memory module.
    """
    hits = own_table_writes(ast.parse(source), source)
    assert any(rule == "W" for rule, _ in hits), f"the reverse scan missed {source!r}"


def test_the_reverse_scan_catches_a_write_it_cannot_read():
    """Rule D in the reverse direction."""
    source = (
        'TABLE = "sandbox_verdicts"\n'
        "def go(conn, v):\n"
        '    conn.execute("INSERT INTO " + TABLE + " (verdict) VALUES (%s)", (v,))\n'
    )
    hits = own_table_writes(ast.parse(source), source)
    assert [rule for rule, _ in hits] == ["D"], hits


@pytest.mark.parametrize(
    "source",
    [
        # Reading the verdict table is the POINT: the approval queue surfaces
        # it and the calibration job correlates it.
        'conn.execute("SELECT verdict FROM sandbox_verdicts WHERE '
        'content_variant_id = %s", (v,))',
        'conn.execute("SELECT count(*) FROM sandbox_verdicts")',
        'conn.execute("SELECT v.id, s.rank_score FROM content_variants v '
        'JOIN sandbox_verdicts s ON s.content_variant_id = v.id")',
        # A write to a DIFFERENT table in a module that also reads this one.
        'conn.execute("SELECT 1 FROM sandbox_verdicts")\n'
        'conn.execute("INSERT INTO events (kind) VALUES (%s)", (k,))',
    ],
)
def test_the_reverse_scan_leaves_readers_alone(source: str):
    """
    A scan that forbade reading `sandbox_verdicts` would forbid the only thing
    that makes writing it worthwhile, and would be routed around within a week.
    """
    assert own_table_writes(ast.parse(source), source) == []


def test_the_verdict_table_and_its_provenance_column_are_what_the_scan_says():
    """
    `GUARDED_OWN_TABLE` is restated too, so it gets the same drift test the four
    forward names get -- checked against MIGRATION 018 rather than any module.

    The provenance clauses are asserted here as well, because the reverse scan's
    value depends on them: a single writer for a table whose provenance column
    had a DEFAULT would still let a forgetful write pass as sandbox-labelled.
    """
    migration = (
        REPO_ROOT / "db" / "migrations" / "018_sandbox_verdicts.sql"
    ).read_text(encoding="utf-8")
    assert f"CREATE TABLE IF NOT EXISTS {GUARDED_OWN_TABLE}" in migration
    assert "provenance          TEXT NOT NULL" in migration, (
        "the provenance column is no longer `TEXT NOT NULL` in migration 018"
    )
    assert "DEFAULT" not in migration.split("provenance")[1].split("\n")[0], (
        "provenance acquired a DEFAULT. REQ-033: every row in this table is "
        "synthetic, so there is no safe direction for a default to lean, and a "
        "forgetful writer must hit the NOT NULL rather than silently pass."
    )
    assert "sandbox_verdicts_provenance_vocabulary" in migration
    assert "sandbox_verdicts_verdict_vocabulary" in migration


def test_both_scans_derive_their_file_set_from_the_package_list():
    """
    The claim BOTH directions rest on, stated where a reader of this file sees it.

    `test_permission_discipline.test_the_production_package_list_covers_every_
    package_on_disk` is the control that makes it true; this is the specific
    dependency. A `sandbox` missing from that tuple would leave the forward scan
    iterating an empty list and the reverse scan blind to the whole package.
    """
    assert SANDBOX_PACKAGE in PRODUCTION_PACKAGES
    assert sandbox_files()
