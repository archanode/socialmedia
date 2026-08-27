"""
Permanent tripwires for REQ-010, REQ-008, REQ-009 and the D-05 chokepoint.

These are not one-time checks. Every guarantee here is a property of the whole
codebase rather than of one function, and every one of them is the kind that
decays quietly: somebody adds a second `ClaudeAgentOptions(...)` in a hurry,
somebody allowlists `Write` to unblock an afternoon, somebody f-strings a table
name into a query. None of those break an existing test unless a test is looking
for them specifically. That is what this file is.

Why AST and not grep
--------------------
`agents/options.py` explains in its module docstring why `bypassPermissions` is
forbidden -- so it contains the word. A text grep flags that file and the obvious
fix is to delete the explanation, which is precisely backwards. Parsing to an AST
and inspecting only real string constants (docstrings excluded) means prose about
a forbidden value is free while a use of it is caught.

Self-match hygiene: the forbidden mode names are assembled by concatenation below
so that this file can never match itself, and the scan is scoped to production
packages -- tests are excluded by construction, not by hoping.
"""

from __future__ import annotations

import ast
import os
import pathlib
import subprocess
import sys

import pytest

from agents.options import (
    FORBIDDEN_ALLOWLIST_TOOLS,
    PERMISSION_MODE,
    READ_ONLY_TOOLS,
    build_agent_options,
)
from config import settings
from tools.hooks.gates import GATED_TOOL_NAMES, gate_privileged_tools, is_gated
from tools.hooks.invariants_guard import INVARIANTS_PATH, protect_invariants

REPO_ROOT = settings.REPO_ROOT

# First-party packages. `.venv`, `tests/`, `.planning/` and `site/` are excluded
# by listing what IS production rather than what is not -- an exclusion list
# silently stops covering a package somebody adds later.
PRODUCTION_PACKAGES = (
    "agents",
    "config",
    "connectors",
    "db",
    "notify",
    "orchestrator",
    "ops",
    # Phase 2's publish path. Added with the package rather than after it: the
    # docstring above says an exclusion list "silently stops covering a package
    # somebody adds later", and an inclusion list has the mirror-image failure --
    # it silently stops covering a package somebody adds later and forgets to
    # list. This is the WR-07 shape (guards keyed to today's names), applied to
    # the scan itself.
    "publish",
    "tools",
)

# Built by concatenation so this file cannot match itself. These are the modes
# REQ-010 forbids outright plus the two others that would weaken enforcement:
# `default` stalls a headless agent on a callback nobody answers, and
# `bypassPermissions` disables the hooks that are the entire governance model.
FORBIDDEN_PERMISSION_MODES = (
    "de" + "fault",
    "bypass" + "Permissions",
    "accept" + "Edits",
    "au" + "to",
)

# REQ-031's continuity knobs. Legal only inside the options factory, where they
# are pinned OFF.
CONTINUITY_KEYWORDS = ("resume", "continue_conversation", "fork_session")


def production_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for package in PRODUCTION_PACKAGES:
        files.extend(sorted((REPO_ROOT / package).rglob("*.py")))
    files.extend(sorted(REPO_ROOT.glob("*.py")))
    assert files, "the production scan found no files -- the scan itself is broken"
    return files


def parse(path: pathlib.Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list) or not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            ids.add(id(first.value))
    return ids


def string_constants(tree: ast.Module) -> list[str]:
    """Every real string literal, excluding docstrings. Comments never appear."""
    skip = _docstring_ids(tree)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skip
    ]


def call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def relative(path: pathlib.Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


# ---------------------------------------------------------------------------
# REQ-010 -- permission mode discipline
# ---------------------------------------------------------------------------


def test_no_forbidden_permission_mode_appears_in_production_code():
    offenders = []
    for path in production_files():
        for value in string_constants(parse(path)):
            if value in FORBIDDEN_PERMISSION_MODES:
                offenders.append(f"{relative(path)}: {value!r}")
    assert not offenders, (
        "Forbidden permission mode literal(s) in production code: "
        + "; ".join(offenders)
        + ". `default` stalls a headless agent forever on a callback nobody "
        "answers; `bypassPermissions` turns off the hooks that are the entire "
        "governance model."
    )


def test_permission_mode_is_only_ever_set_to_the_dont_ask_constant():
    """
    The stronger form of the check above: wherever `permission_mode=` is passed
    in production, its value must be the `PERMISSION_MODE` name -- not a literal,
    not a variable, not a config lookup. A value that can be computed is a value
    that can be computed wrong.
    """
    sites = []
    for path in production_files():
        for node in ast.walk(parse(path)):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg == "permission_mode":
                    sites.append((relative(path), keyword.value))

    assert sites, "no permission_mode is set anywhere -- the SDK default would apply"
    for where, value in sites:
        assert where == "agents/options.py", (
            f"permission_mode set outside the options factory, at {where}. "
            f"agents/options.py is the single construction point."
        )
        assert isinstance(value, ast.Name) and value.id == "PERMISSION_MODE", (
            f"permission_mode at {where} is not the PERMISSION_MODE constant"
        )

    assert PERMISSION_MODE == "dont" + "Ask"


def test_claude_agent_options_is_constructed_in_exactly_one_place():
    """
    The chokepoint. Every REQ-008/009/010/031 guarantee is a property of
    `build_agent_options`; a second construction site is a set of options with
    none of them.
    """
    sites = [
        relative(path)
        for path in production_files()
        for node in ast.walk(parse(path))
        if isinstance(node, ast.Call) and call_name(node) == "ClaudeAgentOptions"
    ]
    assert sites == ["agents/options.py"], sites


def test_the_sdk_query_entrypoint_is_used_in_exactly_one_place():
    """
    `query` and `ClaudeSDKClient` are how an agent is actually launched. Keeping
    them to one module is what makes "every query carries a budget and a schema"
    checkable at all rather than a claim about call sites nobody enumerated.
    """
    sites = set()
    for path in production_files():
        for node in ast.walk(parse(path)):
            if isinstance(node, ast.ImportFrom) and node.module == "claude_agent_sdk":
                for alias in node.names:
                    if alias.name in ("query", "ClaudeSDKClient"):
                        sites.add(relative(path))
    assert sites == {"orchestrator/agent_stage.py"}, sites


# ---------------------------------------------------------------------------
# REQ-009 -- budget and env caps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"output_schema": {"type": "object"}},
        {"extra_allowed": ["WebFetch"]},
        {"max_budget_usd": 1.0},
        {"system_prompt": "you are a test"},
    ],
)
def test_every_buildable_option_set_carries_a_positive_budget(kwargs):
    """
    There is no way to construct options without `max_budget_usd`, because the
    factory has no code path that omits it. Combined with the single-construction
    -site test above, that is what makes "every SDK query carries a budget" true
    rather than a convention.
    """
    options = build_agent_options(**kwargs)
    assert options.max_budget_usd is not None
    assert options.max_budget_usd > 0


def test_both_subagent_env_caps_are_set_by_importing_the_entrypoint():
    """
    REQ-009's env-cap clause, tested in a CHILD PROCESS with both variables
    deliberately removed from its environment first.

    Asserting `os.environ` in this process would pass vacuously: the variables
    may already be set by the shell, and `orchestrator.main` uses `setdefault`,
    so an in-process assertion cannot distinguish "main.py set them" from "they
    were already there". Stripping them from the child's environment makes the
    assertion about main.py and nothing else.
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env.pop("CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH", None)
    env.pop("CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS", None)

    probe = (
        "import os, json\n"
        "assert 'CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH' not in os.environ\n"
        "assert 'CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS' not in os.environ\n"
        "import orchestrator.main\n"
        "print(json.dumps({k: os.environ.get(k) for k in "
        "('CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH',"
        "'CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS')}))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr

    import json

    values = json.loads(completed.stdout.strip().splitlines()[-1])
    assert values["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"] == str(
        settings.SUBAGENT_SPAWN_DEPTH
    )
    assert values["CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"] == str(
        settings.MAX_CONCURRENT_SUBAGENTS
    )
    assert int(values["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"]) >= 1
    assert int(values["CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"]) >= 1


# ---------------------------------------------------------------------------
# REQ-010 / REQ-008 -- the allowlist must not contain what the hooks gate
# ---------------------------------------------------------------------------


def allowlists_under_test() -> list[list[str]]:
    """
    Every allowlist this codebase can produce. `extra_allowed` is the only input
    that can widen one, and the factory rejects anything dangerous -- so the
    reachable set is small and enumerable.
    """
    return [
        build_agent_options().allowed_tools,
        build_agent_options(extra_allowed=["WebFetch"]).allowed_tools,
        build_agent_options(extra_allowed=["Read(config/*.py)"]).allowed_tools,
        list(READ_ONLY_TOOLS),
    ]


def test_no_gated_tool_name_appears_in_any_allowlist():
    """
    REQ-010's second clause, and the one with real teeth: an allowlisted tool is
    AUTO-APPROVED and never reaches the permission callback. Allowlisting a
    gated name would not merely duplicate the gate, it would route around it.
    """
    for allowlist in allowlists_under_test():
        for entry in allowlist:
            assert not is_gated(entry), f"{entry!r} is gated and must not be allowlisted"
            base = entry.split("(")[0].strip()
            assert not is_gated(base), f"{entry!r} allowlists a gated tool"
            for gated in GATED_TOOL_NAMES:
                assert gated not in entry.lower(), f"{entry!r} mentions {gated!r}"


def test_the_gate_is_registered_as_a_pre_tool_use_hook_for_every_gated_name():
    """The other half: gated names must be denied by a hook, not merely omitted."""
    options = build_agent_options()
    pre_tool_use = options.hooks["PreToolUse"]
    registered = [cb for matcher in pre_tool_use for cb in matcher.hooks]

    assert gate_privileged_tools in registered
    assert protect_invariants in registered

    gate_matcher = next(
        m for m in pre_tool_use if gate_privileged_tools in m.hooks
    )
    # matcher=None matches every tool -- a name-list matcher could not cover the
    # mcp__* tool names Phase 2 introduces.
    assert gate_matcher.matcher is None

    for name in GATED_TOOL_NAMES:
        assert is_gated(name), f"{name!r} is in GATED_TOOL_NAMES but is not gated"


def test_no_write_capable_tool_is_allowlisted_anywhere():
    for allowlist in allowlists_under_test():
        for entry in allowlist:
            base = entry.split("(")[0].strip().lower()
            assert base not in FORBIDDEN_ALLOWLIST_TOOLS, entry


def test_the_invariants_path_is_absent_from_every_allowlist_and_glob_expansion():
    """REQ-008's allowlist clause, checked against real filesystem expansion."""
    target = os.path.normcase(str(INVARIANTS_PATH))

    for allowlist in allowlists_under_test():
        for entry in allowlist:
            assert "invariants" not in entry.lower(), entry

            argument = entry.partition("(")[2].rpartition(")")[0]
            for pattern in (p.strip().lstrip("./") for p in argument.split(":")):
                if not pattern or ".." in pattern:
                    continue
                expanded = {
                    os.path.normcase(str(p.resolve()))
                    for p in REPO_ROOT.glob(pattern)
                }
                assert target not in expanded, (
                    f"allowlist entry {entry!r} glob-expands to cover "
                    f"{INVARIANTS_PATH}"
                )


def test_the_glob_expansion_check_can_actually_find_the_file():
    """
    Negative control for the test above. Without it, that assertion would pass
    on a glob helper that silently expands to nothing.
    """
    expanded = {
        os.path.normcase(str(p.resolve())) for p in REPO_ROOT.glob("config/*.yaml")
    }
    assert os.path.normcase(str(INVARIANTS_PATH)) in expanded


# ---------------------------------------------------------------------------
# REQ-031 -- no session continuity outside the factory
# ---------------------------------------------------------------------------


def test_session_continuity_options_are_set_only_in_the_factory_and_only_off():
    offenders = []
    for path in production_files():
        for node in ast.walk(parse(path)):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg in CONTINUITY_KEYWORDS:
                    offenders.append((relative(path), keyword.arg, keyword.value))

    for where, name, value in offenders:
        assert where == "agents/options.py", (
            f"{name}= is set at {where}. REQ-031: a session must never be "
            f"resumed, continued or forked outside the options factory, where it "
            f"is pinned off."
        )

    options = build_agent_options()
    assert options.resume is None
    assert options.continue_conversation is False
    assert options.fork_session is False


# ---------------------------------------------------------------------------
# D-05 -- the database chokepoint
# ---------------------------------------------------------------------------


def test_connections_are_constructed_only_inside_the_db_module():
    """
    Supabase's service-role credential carries BYPASSRLS, so Postgres evaluates
    no policy for this system's own code. `db/client.py` is therefore not a tidy
    place to keep connection setup -- it is the ONLY place the spend guard, the
    invariants guard and the outbox can be enforced. A connection built anywhere
    else skips all three at the SQL level.
    """
    offenders = []
    for path in production_files():
        tree = parse(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = call_name(node)
            if name in ("connect", "ConnectionPool", "AsyncConnectionPool"):
                if relative(path) != "db/client.py":
                    offenders.append(f"{relative(path)}:{node.lineno} {name}(")
    assert not offenders, (
        "Connection constructed outside the D-05 chokepoint: " + "; ".join(offenders)
    )


# `db/migrate.py` executes migration files, whose text is read from disk rather
# than written as a literal. That is repo-controlled content, not user input,
# and there is no other way to apply a `.sql` file. Narrowly allowlisted by the
# method name so that `.format(...)` or an f-string in the same position still
# fails.
_ALLOWED_NON_LITERAL_SQL_CALLS = {"read_text"}


def test_no_dynamically_composed_sql_in_the_db_modules():
    """
    Parameter binding (`%s`) only. An f-string in a query is how a value that is
    trusted today becomes an injection tomorrow, and the reasoning that makes it
    safe ("the input is a hardcoded constant") stops being true the moment
    somebody edits the constant.
    """
    offenders = []
    for path in sorted((REPO_ROOT / "db").rglob("*.py")):
        for node in ast.walk(parse(path)):
            if not isinstance(node, ast.Call) or call_name(node) not in (
                "execute",
                "executemany",
            ):
                continue
            if not node.args:
                continue
            first = node.args[0]

            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                continue
            if (
                isinstance(first, ast.Call)
                and call_name(first) in _ALLOWED_NON_LITERAL_SQL_CALLS
            ):
                continue

            kind = type(first).__name__
            if isinstance(first, ast.JoinedStr):
                kind = "f-string"
            elif isinstance(first, ast.BinOp):
                kind = "concatenation or %-formatting"
            elif isinstance(first, ast.Call):
                kind = f"call to {call_name(first)}()"
            offenders.append(f"{relative(path)}:{node.lineno} -> {kind}")

    assert not offenders, (
        "Dynamically composed SQL in the DB module(s): "
        + "; ".join(offenders)
        + ". Use %s parameter binding, or psycopg.sql.Identifier for identifiers."
    )


def test_the_sql_scanner_would_catch_an_f_string(tmp_path):
    """
    Negative control. A scanner that never fires is indistinguishable from a
    codebase that is clean, and only one of those is worth trusting.
    """
    sample = tmp_path / "bad.py"
    sample.write_text(
        "table = 'events'\n"
        "def go(conn):\n"
        "    conn.execute(f'SELECT * FROM {table}')\n"
        "    conn.execute('SELECT * FROM ' + table)\n"
        "    conn.execute('SELECT * FROM {}'.format(table))\n",
        encoding="utf-8",
    )
    flagged = []
    for node in ast.walk(ast.parse(sample.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and call_name(node) == "execute" and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                continue
            if (
                isinstance(first, ast.Call)
                and call_name(first) in _ALLOWED_NON_LITERAL_SQL_CALLS
            ):
                continue
            flagged.append(node.lineno)
    assert len(flagged) == 3, flagged


# ---------------------------------------------------------------------------
# The settings actually reach the CLI
# ---------------------------------------------------------------------------


def build_cli_argv(options) -> list[str]:
    """
    The argv the SDK would spawn `claude` with, without spawning anything.

    This reaches into `_internal`, which is private API and may be renamed. That
    is an accepted cost: every other assertion in this suite checks a field on a
    dataclass, which proves the value was STORED, not that it is TRANSMITTED. A
    permission mode that never becomes `--permission-mode` on the command line
    is not a permission mode. If the SDK moves this, the test fails loudly and
    somebody re-points it -- which is the correct outcome, because the question
    it answers still needs answering.
    """
    from claude_agent_sdk._internal.transport.subprocess_cli import (
        SubprocessCLITransport,
    )

    transport = SubprocessCLITransport(prompt="probe", options=options)
    # Skip CLI discovery: the argv is fully determined without a real binary,
    # so this test does not require Claude Code to be installed.
    transport._cli_path = "claude"
    return transport._build_command()


def test_governance_settings_reach_the_command_line_not_just_the_dataclass():
    from agents.schemas import TracerReport, json_schema

    argv = build_cli_argv(build_agent_options(output_schema=json_schema(TracerReport)))

    def flag(name: str) -> str | None:
        return argv[argv.index(name) + 1] if name in argv else None

    assert flag("--permission-mode") == PERMISSION_MODE == "dont" + "Ask"

    budget = flag("--max-budget-usd")
    assert budget is not None and float(budget) > 0

    assert flag("--allowedTools") == ",".join(READ_ONLY_TOOLS)

    # Scan argv ELEMENTS, and skip the --json-schema payload. The schema
    # legitimately contains `"default": null` for an optional field, and a
    # substring scan over the joined command line reads that as the `default`
    # permission mode -- a false positive that would train somebody to loosen
    # this assertion. A mode is a whole argv token, so compare whole tokens.
    schema_index = argv.index("--json-schema") if "--json-schema" in argv else -1
    configuration_tokens = [
        token for i, token in enumerate(argv) if i != schema_index + 1
    ]
    for forbidden in FORBIDDEN_PERMISSION_MODES:
        assert forbidden not in configuration_tokens, (
            f"{forbidden!r} reached the command line as a configuration value"
        )
    assert not any("invariants" in t.lower() for t in configuration_tokens)
    assert "--resume" not in argv
    assert "--continue" not in argv
    assert "--fork-session" not in argv

    # The schema is transmitted too -- REQ-030's "every invocation site passes a
    # schema" is only true if the schema survives the trip.
    assert "--json-schema" in argv
    assert "headline" in flag("--json-schema")


def test_passing_none_for_the_optional_fields_is_identical_to_omitting_them():
    """
    `build_agent_options` passes `output_format`, `cwd`, `system_prompt` and
    `model` unconditionally, relying on None meaning "unset". That is true today
    (verified: the argv is byte-identical), but it is an assumption about SDK
    internals rather than a documented guarantee -- so it is pinned here. If a
    future SDK version makes an explicit None mean something different from
    omission, this fails instead of silently changing how every agent is
    configured.
    """
    from claude_agent_sdk import ClaudeAgentOptions

    omitted = build_cli_argv(ClaudeAgentOptions())
    explicit = build_cli_argv(
        ClaudeAgentOptions(
            output_format=None,
            cwd=None,
            system_prompt=None,
            model=None,
            resume=None,
            session_id=None,
            continue_conversation=False,
            fork_session=False,
        )
    )
    assert omitted == explicit


def test_the_production_scan_covers_the_modules_it_claims_to():
    """
    Guards every test in this file at once. If `production_files()` silently
    stopped returning anything -- a renamed package, a moved repo root -- every
    assertion above would pass on an empty list.
    """
    scanned = {relative(p) for p in production_files()}
    for expected in (
        "agents/options.py",
        "agents/schemas.py",
        "config/settings.py",
        "connectors/ports.py",
        "connectors/fakes/fake_tiktok.py",
        "db/client.py",
        "db/migrate.py",
        "orchestrator/agent_stage.py",
        "orchestrator/main.py",
        "orchestrator/state_machine.py",
        "ops/submit.py",
        "publish/guard.py",
        "publish/orchestrator.py",
        "tools/hooks/gates.py",
        "tools/hooks/invariants_guard.py",
    ):
        assert expected in scanned, f"{expected} is not being scanned"

    assert not any(s.startswith("tests/") for s in scanned), (
        "the production scan is reading the test tree -- these tests would "
        "match themselves"
    )
    assert not any(".venv" in s for s in scanned)
