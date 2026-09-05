"""
REQ-007, both clauses, proven independently.

Why "independently" is the whole design of this file
------------------------------------------------------
REQUIREMENTS.md's verification text for REQ-007 asks for two things:

    test asserts no `AgentDefinition` other than Growth & Analytics has write
    access to `agent_scorecards` or `post_scores`, and that Growth cannot write
    its own scorecard row through the same path it writes others'.

Those read like restatements of each other and they are not. One is about WHO
CALLS; the other is about WHOSE ROW IS WRITTEN. 05-RESEARCH's Pitfall 4 records
the failure mode: a scan proving `learning/scorecards.py` is the only module
holding the table names passes perfectly happily while `write_scorecard` writes
a row for `agent_role="growth_analytics"` on request.

The second clause is the one that is easy to get wrong in a way that looks
right. **A caller-identity check cannot catch Growth grading Growth**, because
Growth is the legitimate caller -- a "was it Growth who called?" check answers
YES on exactly the call that must be refused. Section 2 below drives
`scored_by=GROWTH_AGENT_ROLE` deliberately, so the caller check passes and only
the row-keyed refusal can stop it.

The two clauses are mutation-tested against each other: deleting the
self-refusal branch must turn section 2 red while section 1 stays green, and
vice versa. A single test standing in for both would make either mutation
survive under cover of the other.

What counts as a WRITE, for section 1's scan
----------------------------------------------
Recorded here because the scan's scope IS its meaning, and because Phase 6's
readers of these tables must stay legal.

  Rule W. Every non-prose string constant in a production module, lowercased
          with whitespace runs collapsed, is a write if it matches
          `(insert into | update | delete from | truncate [table]) [only]
          [public.] <guarded table>`. Prose is delimited exactly as
          `tests/test_audio_rights.py` delimits it -- docstrings plus strings
          inside `raise`/`assert` -- so a module may NAME these tables in order
          to explain why it must not write them. A scan whose only fix is
          "stop explaining the rule" is a scan that deletes the rule.

  Rule D. Any `execute`/`executemany` call whose SQL argument is not a single
          plain string literal, in a module that mentions a guarded table name
          anywhere. Composed SQL cannot be read by Rule W at all, and "cannot be
          scanned" has to land in the same branch as "violates" -- the
          fail-closed-by-inheritance argument `publish/guard.PlatformUnknown`
          already makes. `db/`'s own no-dynamic-SQL scan in
          `test_permission_discipline.py` covers only `db/`, so this hole is not
          closed anywhere else.

Deliberately NOT a write: `SELECT ... FROM post_scores`, and any JOIN against
either table. Phase 6's scorecard consumers read constantly; a scan that
forbade reading would be routed around within a week.
"""

from __future__ import annotations

import ast
import pathlib
import re

import psycopg
import pytest

from agents.roster import AGENT_ROLES, GROWTH_AGENT_ROLE
from learning import scorecards
from learning.scorecards import (
    AlreadyScored,
    NotTheScoringRole,
    ScorecardRefused,
    SelfAssessmentRefused,
    UnregisteredAgentRole,
    write_post_score,
    write_scorecard,
)
from tests.test_permission_discipline import (
    PRODUCTION_PACKAGES,
    REPO_ROOT,
    production_files,
)

# ---------------------------------------------------------------------------
# Clause 1: the static single-writer scan
# ---------------------------------------------------------------------------

#: The two tables REQ-007 names. Restated here rather than imported from the
#: module under test: a scan that takes its list of forbidden things FROM the
#: thing it is scanning can be disarmed by editing the thing it is scanning.
#: `test_the_guarded_tables_are_the_two_REQ_007_names` compares this against the
#: schema so the restatement cannot silently drift into naming nothing.
GUARDED_TABLES = ("agent_scorecards", "post_scores")

#: The one module permitted to contain a write to either.
CHOKEPOINT = "learning/scorecards.py"

_WRITE_VERBS = r"insert\s+into|update|delete\s+from|truncate(?:\s+table)?"

_WRITE_RE = re.compile(
    rf"\b(?:{_WRITE_VERBS})\s+(?:only\s+)?(?:public\.)?[\"']?"
    rf"(?:{'|'.join(GUARDED_TABLES)})\b"
)


def _relative(path: pathlib.Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _prose_ids(tree: ast.AST) -> set[int]:
    """
    String constants that are PROSE, not data: docstrings and raise/assert text.

    The delimitation `tests/test_audio_rights.py` established, and the reason it
    established it: `learning/scorecards.py`'s own refusal messages and this
    file's docstring both name the guarded tables in order to forbid writing
    them. Comments never reach here at all -- `ast` discards them, which is why
    this is an AST scan and not a grep.
    """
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


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def guarded_table_writes(tree: ast.Module, source: str) -> list[tuple[str, str]]:
    """
    Every write to a guarded table this module contains, as (rule, evidence).

    Takes the source text as well as the tree so Rule D can ask "does this
    module mention a guarded table at all" without re-reading the file -- and so
    the synthetic-module tests below can run the REAL function over a string
    that was never on disk.
    """
    found: list[tuple[str, str]] = []
    prose = _prose_ids(tree)

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in prose
            and _WRITE_RE.search(_normalize(node.value))
        ):
            found.append(("W", _normalize(node.value)[:120]))

    if any(table in source for table in GUARDED_TABLES):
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
            found.append(
                ("D", f"line {node.lineno}: composed SQL ({type(first).__name__})")
            )

    return found


def test_only_one_production_module_writes_the_guarded_tables():
    """
    REQ-007 clause 1. The claim no functional test can make.

    A functional test can prove the code we wrote behaves. Only a scan can say
    something about the code nobody has written yet, and Phase 6 is where the
    scorer, the playbook and the cadence pyramid all arrive -- three plausible
    homes for a second `INSERT INTO post_scores`.
    """
    offenders: list[str] = []
    for path in production_files():
        if _relative(path) == CHOKEPOINT:
            continue
        source = path.read_text(encoding="utf-8")
        for rule, evidence in guarded_table_writes(
            ast.parse(source, filename=str(path)), source
        ):
            offenders.append(f"{_relative(path)}: [rule {rule}] {evidence}")

    assert not offenders, (
        "Write(s) to agent_scorecards/post_scores outside "
        + CHOKEPOINT
        + ": "
        + "; ".join(offenders)
        + ". REQ-007: only Growth & Analytics writes these tables, and the "
        "enforcement tier is this chokepoint because db/client.py's pooled "
        "connection is the Supabase service role carrying BYPASSRLS -- RLS is "
        "never evaluated, so a database grant would be decorative."
    )


def test_the_chokepoint_itself_would_be_flagged_if_it_were_scanned():
    """
    Non-vacuity for the exclusion above, which is the whole scan's load-bearing
    line.

    If `learning/scorecards.py` stopped containing a write -- refactored behind
    a helper, moved to a sibling, replaced by an ORM call -- the scan would go
    on passing while covering a codebase in which nothing is chokepointed and
    the exclusion protects nothing. That failure is silent in every other test
    in this file.
    """
    path = REPO_ROOT / CHOKEPOINT
    source = path.read_text(encoding="utf-8")
    hits = guarded_table_writes(ast.parse(source, filename=str(path)), source)
    rules = {rule for rule, _ in hits}
    assert "W" in rules, (
        f"{CHOKEPOINT} contains no scannable write to a guarded table. Either "
        f"the writes moved -- in which case the exclusion now shields a module "
        f"that is not the chokepoint -- or the SQL is composed rather than "
        f"literal, in which case Rule W can no longer read it. Found: {hits}"
    )
    tables_written = {
        table
        for table in GUARDED_TABLES
        for rule, evidence in hits
        if rule == "W" and table in evidence
    }
    assert tables_written == set(GUARDED_TABLES), (
        f"the chokepoint writes only {sorted(tables_written)}; REQ-007 names "
        f"both {list(GUARDED_TABLES)}, and an unwritten table is one the "
        f"exclusion covers for no reason"
    )


@pytest.mark.parametrize(
    "source",
    [
        'conn.execute("INSERT INTO agent_scorecards (agent_role) VALUES (%s)", (r,))',
        'conn.execute("UPDATE post_scores SET composite_score = %s '
        'WHERE publication_id = %s", (s, p))',
        'conn.execute("DELETE FROM agent_scorecards WHERE id = %s", (i,))',
        'conn.execute("TRUNCATE post_scores")',
        # Case and newlines: the shape a real multi-line SQL literal has.
        '_SQL = """insert into\n    post_scores\n    (publication_id)\n'
        '    values (%s)"""',
        # Schema-qualified, and quoted, which a copy-paste from psql produces.
        'conn.execute(\'INSERT INTO public."post_scores" (publication_id) '
        "VALUES (%s)', (p,))",
        # The adjacent-literal concatenation this codebase writes everywhere --
        # Python folds it into ONE Constant at parse time.
        'conn.execute(\n    "INSERT INTO agent_scorecards "\n'
        '    "(agent_role, period) VALUES (%s, %s)",\n    (r, p),\n)',
    ],
)
def test_the_scan_catches_a_real_write(source: str):
    """
    Mutation-verified in the test itself. A scanner that has never caught
    anything is the most convincing kind of vacuous test: green, fast, and
    proving nothing.

    Every case runs the REAL `guarded_table_writes` over a synthetic in-memory
    module, so what is exercised is the function the scan above calls and not a
    re-implementation of it.
    """
    hits = guarded_table_writes(ast.parse(source), source)
    assert hits, f"the scan missed {source!r}"


def test_the_scan_catches_a_write_it_cannot_read():
    """
    Rule D: composed SQL, which Rule W is structurally unable to see.

    `"INSERT INTO " + table` puts the table name in a Name node and the verb in
    a literal that names no table. Rule W matches neither. The honest response
    is not a cleverer regex -- it is to refuse the construct near these two
    tables at all, exactly as `db/`'s own scan refuses it inside `db/`.
    """
    source = (
        'TABLE = "post_scores"\n'
        "def go(conn, p):\n"
        '    conn.execute("INSERT INTO " + TABLE + " (publication_id) VALUES (%s)", (p,))\n'
    )
    hits = guarded_table_writes(ast.parse(source), source)
    assert [rule for rule, _ in hits] == ["D"], hits


@pytest.mark.parametrize(
    "source",
    [
        'conn.execute("SELECT composite_score FROM post_scores WHERE publication_id = %s", (p,))',
        'conn.execute("SELECT agent_role, verdict FROM agent_scorecards WHERE period = %s", (q,))',
        'conn.execute("SELECT p.id FROM publications p '
        'JOIN post_scores s ON s.publication_id = p.id")',
        # A write to a DIFFERENT table in a module that also reads a guarded one.
        'conn.execute("SELECT 1 FROM post_scores")\n'
        'conn.execute("INSERT INTO posteriors (scope) VALUES (%s)", (s,))',
    ],
)
def test_the_scan_leaves_phase_six_readers_alone(source: str):
    """
    The other direction, and it matters as much: a scan that flagged reads would
    be a scan Phase 6 routes around on its first day.
    """
    assert guarded_table_writes(ast.parse(source), source) == []


def test_prose_that_names_a_write_in_order_to_forbid_it_is_not_a_write():
    """
    The prose delimitation as a direct assertion over a synthetic module.

    `test_the_scan_does_not_flag_the_module_that_forbids_the_write` below checks
    the same property against the real chokepoint, but it can only fail via its
    own non-vacuity guard when the delimitation is removed -- because with
    `_prose_ids` empty there is no prose left for it to collect. This one fails
    on its PRIMARY assertion instead, which is the difference between a test
    that notices a mutation and a test that names it.

    Both a docstring and a `raise` message, because they reach `_prose_ids`
    through different branches.
    """
    source = (
        '"""Nothing outside this module may INSERT INTO post_scores."""\n'
        "def refuse():\n"
        '    raise RuntimeError("an UPDATE agent_scorecards here would be a '
        'second writer")\n'
    )
    assert _WRITE_RE.search(_normalize(source)), (
        "the fixture no longer contains a write-shaped mention; this test would "
        "pass against a scan with no prose handling at all"
    )
    assert guarded_table_writes(ast.parse(source), source) == []


def test_the_scan_does_not_flag_the_module_that_forbids_the_write():
    """
    The prose delimitation, checked against the real file.

    `learning/scorecards.py`'s docstring and its refusal messages both name
    these tables in order to explain the rule. So does this test file. A scan
    that flagged them would have exactly one fix available -- stop explaining
    the rule -- and a rule nobody explains is one somebody deletes. This is
    05-01 deviation 6 and 05-02 deviation 1, the third time.
    """
    source = pathlib.Path(scorecards.__file__).read_text(encoding="utf-8")
    assert "agent_scorecards" in source and "BYPASSRLS" in source, (
        "the module no longer explains itself; this test is checking nothing"
    )
    tree = ast.parse(source)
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
        "the delimitation is not being exercised: no docstring or refusal "
        "message in the chokepoint names a guarded table, so this test would "
        "pass against a scan with no prose handling at all"
    )
    # At least one of those prose strings must LOOK like a write, or the
    # delimitation is untested: excluding prose that would never have matched
    # anyway proves nothing about excluding prose that would.
    assert any(
        _WRITE_RE.search(_normalize(text)) for text in prose_naming_a_table
    ), (
        "no docstring or refusal message in the chokepoint contains a "
        "write-shaped mention of a guarded table, so the prose exclusion is "
        "not being exercised by this test"
    )
    # The operative assertion: none of those prose strings is REPORTED.
    reported = [
        evidence
        for rule, evidence in guarded_table_writes(tree, source)
        if rule == "W"
    ]
    for text in prose_naming_a_table:
        assert _normalize(text)[:120] not in reported


def test_the_learning_package_is_inside_the_permission_perimeter():
    """
    The scan derives its files from `PRODUCTION_PACKAGES`, so a package nobody
    listed is a package nobody scans.

    `test_permission_discipline.test_the_production_package_list_covers_every_
    package_on_disk` already fails loudly on an unlisted package -- that check
    is the control. This is the specific claim THIS file depends on, stated
    where a reader of this file will see it.
    """
    assert "learning" in PRODUCTION_PACKAGES
    scanned = {_relative(p) for p in production_files()}
    assert CHOKEPOINT in scanned


def test_the_guarded_tables_are_the_two_REQ_007_names():
    """
    `GUARDED_TABLES` is restated rather than imported, so it needs a drift test
    or it is just a copy.

    Checked against the SCHEMA, which is the thing REQ-007's two names actually
    refer to -- not against the module under test, which is what the
    restatement exists to avoid depending on.
    """
    schema = (REPO_ROOT / "db" / "migrations" / "002_full_schema.sql").read_text(
        encoding="utf-8"
    )
    for table in GUARDED_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in schema, table


# ---------------------------------------------------------------------------
# Clause 2: the row-keyed self-grading refusal
# ---------------------------------------------------------------------------

# Every test below calls `write_scorecard` / `write_post_score` DIRECTLY. That
# is the point rather than a shortcut: a direct call is the most privileged
# caller this system has, with no stage, no hook and no permission layer in
# between. A refusal that survives it survives everything.


@pytest.fixture()
def seeded_asset(clean_b5_tables) -> int:
    conn = clean_b5_tables
    return conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('scorecard-subject', 'Gin Rummy Super', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]


def _non_growth_role() -> str:
    for role in AGENT_ROLES:
        if role != GROWTH_AGENT_ROLE:
            return role
    raise AssertionError("the roster holds only Growth; this file is meaningless")


def test_growth_grading_growth_is_refused_by_the_most_privileged_caller(
    clean_b5_tables, seeded_asset
):
    """
    REQ-007 clause 2, in the exact configuration a caller check cannot catch.

    `scored_by` IS Growth here, deliberately. That is the legitimate scorer
    making the call it is supposed to be allowed to make -- every
    caller-identity check in the world says yes. The only thing that can refuse
    is a check that reads the ROW's subject, which is what this asserts.
    """
    conn = clean_b5_tables
    with pytest.raises(SelfAssessmentRefused) as caught:
        write_scorecard(
            conn,
            scored_by=GROWTH_AGENT_ROLE,
            agent_role=GROWTH_AGENT_ROLE,
            asset_id=seeded_asset,
            period="2026-09",
            kpi_json={"follower_growth_rate": 0.04},
            verdict="on track",
        )
    assert caught.value.reason == "self_assessment_refused"
    assert "REQ-007" in str(caught.value)
    assert conn.execute("SELECT count(*) FROM agent_scorecards").fetchone()[0] == 0


def test_the_self_grade_refusal_is_not_a_permissions_refusal(
    clean_b5_tables, seeded_asset
):
    """
    The two refusals stay distinguishable.

    `SelfAssessmentRefused` is NOT a `NotTheScoringRole`. A caller that reported
    a self-grade as a permissions problem would invite the fix that widens
    permissions, which is the opposite of the rule.
    """
    conn = clean_b5_tables
    with pytest.raises(SelfAssessmentRefused) as caught:
        write_scorecard(
            conn,
            scored_by=GROWTH_AGENT_ROLE,
            agent_role=GROWTH_AGENT_ROLE,
            asset_id=seeded_asset,
            period="2026-09",
            kpi_json={},
        )
    assert not isinstance(caught.value, NotTheScoringRole)
    assert isinstance(caught.value, ScorecardRefused)
    assert issubclass(SelfAssessmentRefused, ValueError)


def test_a_non_growth_subject_is_written_and_returns_its_id(
    clean_b5_tables, seeded_asset
):
    """
    The other direction. A control that refuses the legitimate case gets
    switched off, and a switched-off control reads as covered.
    """
    conn = clean_b5_tables
    subject = _non_growth_role()
    row_id = write_scorecard(
        conn,
        scored_by=GROWTH_AGENT_ROLE,
        agent_role=subject,
        asset_id=seeded_asset,
        period="2026-09",
        kpi_json={"follower_growth_rate": 0.031, "n": 42},
        verdict="below target",
    )
    stored = conn.execute(
        "SELECT agent_role, asset_id, period, kpi_json, verdict "
        "FROM agent_scorecards WHERE id = %s",
        (row_id,),
    ).fetchone()
    assert stored[0] == subject
    assert stored[1] == seeded_asset
    assert stored[2] == "2026-09"
    assert stored[3] == {"follower_growth_rate": 0.031, "n": 42}
    assert stored[4] == "below target"
    assert conn.execute("SELECT count(*) FROM agent_scorecards").fetchone()[0] == 1


@pytest.mark.parametrize(
    "bad_role",
    [
        "growth",
        "Growth_Analytics",
        "chief_of_staff",
        "",
        "copywriter ",
        None,
        7,
    ],
)
def test_a_role_outside_the_roster_is_refused_before_any_sql(
    clean_b5_tables, seeded_asset, bad_role
):
    """
    T-05-11. A free-string role laundering an unmeasured verdict under a name
    nobody registered -- which can never be reconciled against a real agent, so
    it reads as measured forever.

    "Before any SQL" is asserted by the row count, not by inspection, because
    that is the part a mutation moves: validating after the INSERT leaves the
    row AND raises, which is strictly worse than either.
    """
    conn = clean_b5_tables
    with pytest.raises(UnregisteredAgentRole):
        write_scorecard(
            conn,
            scored_by=GROWTH_AGENT_ROLE,
            agent_role=bad_role,
            asset_id=seeded_asset,
            period="2026-09",
            kpi_json={},
        )
    assert conn.execute("SELECT count(*) FROM agent_scorecards").fetchone()[0] == 0


def test_a_non_growth_scored_by_is_refused(clean_b5_tables, seeded_asset):
    """
    Clause 1 at the function boundary. See `learning/scorecards.py`'s docstring
    on what this is and is not: a declaration, not authentication. The
    enforcement tier for "who calls" is the scan in section 1, and no assertion
    here claims otherwise.
    """
    conn = clean_b5_tables
    with pytest.raises(NotTheScoringRole):
        write_scorecard(
            conn,
            scored_by=_non_growth_role(),
            agent_role=_non_growth_role(),
            asset_id=seeded_asset,
            period="2026-09",
            kpi_json={},
        )
    assert conn.execute("SELECT count(*) FROM agent_scorecards").fetchone()[0] == 0


def test_the_role_arguments_are_keyword_only(clean_b5_tables, seeded_asset):
    """
    `scored_by` and `agent_role` are two strings from one vocabulary. Positional
    arguments would let a caller swap them -- filing the grade against the
    grader with no type error to show for it, which is the exact row clause 2
    refuses, arriving by accident.
    """
    conn = clean_b5_tables
    with pytest.raises(TypeError):
        write_scorecard(conn, GROWTH_AGENT_ROLE, _non_growth_role())  # type: ignore[misc]
    with pytest.raises(TypeError):
        write_post_score(conn, GROWTH_AGENT_ROLE, 1)  # type: ignore[misc]


# ---------------------------------------------------------------------------
# post_scores: the same role discipline, and the re-scoring boundary
# ---------------------------------------------------------------------------


@pytest.fixture()
def seeded_publication(clean_b5_tables, seeded_asset) -> int:
    conn = clean_b5_tables
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'instagram', '@scorecard_probe', 'active') RETURNING id",
        (seeded_asset,),
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'published') RETURNING id",
        (seeded_asset,),
    ).fetchone()[0]
    return conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, status, ai_disclosed) "
        "VALUES (%s, %s, %s, 'published', true) RETURNING id",
        (item_id, channel_id, f"{item_id}:{channel_id}"),
    ).fetchone()[0]


def test_growth_writes_one_post_score_row(clean_b5_tables, seeded_publication):
    conn = clean_b5_tables
    returned = write_post_score(
        conn,
        scored_by=GROWTH_AGENT_ROLE,
        publication_id=seeded_publication,
        percentile_rank=0.82,
        composite_score=0.61,
        breakout=True,
    )
    assert returned == seeded_publication
    stored = conn.execute(
        "SELECT percentile_rank, composite_score, breakout, negative_signal_flag "
        "FROM post_scores WHERE publication_id = %s",
        (seeded_publication,),
    ).fetchone()
    assert stored == (0.82, 0.61, True, False)


def test_a_non_growth_role_cannot_write_a_post_score(
    clean_b5_tables, seeded_publication
):
    conn = clean_b5_tables
    with pytest.raises(NotTheScoringRole):
        write_post_score(
            conn,
            scored_by=_non_growth_role(),
            publication_id=seeded_publication,
            composite_score=0.9,
        )
    assert conn.execute("SELECT count(*) FROM post_scores").fetchone()[0] == 0


def test_an_unregistered_role_cannot_write_a_post_score(
    clean_b5_tables, seeded_publication
):
    conn = clean_b5_tables
    with pytest.raises(UnregisteredAgentRole):
        write_post_score(
            conn,
            scored_by="growth",
            publication_id=seeded_publication,
            composite_score=0.9,
        )
    assert conn.execute("SELECT count(*) FROM post_scores").fetchone()[0] == 0


def test_a_second_score_for_one_publication_is_refused_not_updated(
    clean_b5_tables, seeded_publication
):
    """
    The re-scoring boundary, deferred to Phase 6 explicitly rather than decided
    here by an `ON CONFLICT DO UPDATE` nobody would notice.

    The stored value is asserted UNCHANGED, not just "an exception was raised":
    a refusal that had already overwritten the row would satisfy the raises-
    check and lose the original score.
    """
    conn = clean_b5_tables
    write_post_score(
        conn,
        scored_by=GROWTH_AGENT_ROLE,
        publication_id=seeded_publication,
        composite_score=0.61,
    )
    with pytest.raises(AlreadyScored) as caught:
        write_post_score(
            conn,
            scored_by=GROWTH_AGENT_ROLE,
            publication_id=seeded_publication,
            composite_score=0.99,
        )
    assert "REQ-004" in str(caught.value)
    assert (
        conn.execute(
            "SELECT composite_score FROM post_scores WHERE publication_id = %s",
            (seeded_publication,),
        ).fetchone()[0]
        == 0.61
    )
    assert conn.execute("SELECT count(*) FROM post_scores").fetchone()[0] == 1


def test_there_is_no_override_parameter_on_either_writer():
    """
    A bypass with a polite name is still a bypass.

    Asserted on the signatures rather than in prose, so adding `force=True` to
    either function turns this red instead of being reviewed on its merits by
    nobody.
    """
    import inspect

    for func in (write_scorecard, write_post_score):
        names = set(inspect.signature(func).parameters)
        assert not (
            names & {"force", "overwrite", "upsert", "allow_self", "on_conflict"}
        ), f"{func.__name__} grew an override parameter: {sorted(names)}"


def test_matured_at_is_not_defaulted_by_the_writer(clean_b5_tables, seeded_publication):
    """
    REQ-004: nothing is scored before its maturation window closes. A
    `matured_at` the writer filled in with now() is a row that cannot be audited
    against that rule, so an omitted one stays NULL and stays visibly absent.
    """
    conn = clean_b5_tables
    write_post_score(
        conn,
        scored_by=GROWTH_AGENT_ROLE,
        publication_id=seeded_publication,
        composite_score=0.5,
    )
    assert (
        conn.execute(
            "SELECT matured_at FROM post_scores WHERE publication_id = %s",
            (seeded_publication,),
        ).fetchone()[0]
        is None
    )


def test_the_writers_make_no_model_call():
    """
    Grading is a measurement of external KPIs (REQ-007), never a model's opinion
    of the work. A `run_structured_call` in this module would be the agent
    grading itself with extra steps.
    """
    source = pathlib.Path(scorecards.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    reached = [
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").split(".")[0]
        in ("claude_agent_sdk", "orchestrator", "strategy")
    ]
    assert not reached, reached


def test_a_refused_write_leaves_the_connection_usable(
    clean_b5_tables, seeded_asset
):
    """
    Every refusal happens before SQL, so none of them can leave an aborted
    transaction behind. Asserted rather than assumed, because a refusal raised
    mid-statement would poison the connection for the caller's next query -- and
    the caller here is a stage that goes on to write other tables.
    """
    conn = clean_b5_tables
    with pytest.raises(ScorecardRefused):
        write_scorecard(
            conn,
            scored_by=GROWTH_AGENT_ROLE,
            agent_role=GROWTH_AGENT_ROLE,
            asset_id=seeded_asset,
            period="2026-09",
            kpi_json={},
        )
    assert conn.execute("SELECT 1").fetchone()[0] == 1
    assert isinstance(conn, psycopg.Connection)
