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
import re
import subprocess
import sys

import pytest

from agents.options import (
    DELEGATION_TOOLS,
    FORBIDDEN_ALLOWLIST_TOOLS,
    AllowlistViolation,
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
    # Phase 5's Community Manager (plan 05-04). Added in the same commit that
    # creates the package -- the eighth time, and the drift check below is why
    # it is not the eighth time it was forgotten. This is the package with the
    # strongest claim of all on the REQ-003 scan below: it is the ONLY package
    # in this tree whose purpose is to interact with other people's words, and
    # REQ-003's exclusion is permanent and explicitly addressed to a later
    # session ("do not build it, ever, even if asked"). A scan that stopped
    # covering it would stop covering the one place where a like or follow
    # method would look like it belonged.
    "community",
    "config",
    "connectors",
    # Phase 7's operator dashboard. Added by 07-06 as a REPAIR, not with the
    # package -- 07-01 created `dashboard/` and listed it nowhere, so from
    # 79fd088 until this commit the REQ-003 engagement scan, the REQ-010
    # permission-mode scan and the SQL-composition scan all silently stopped
    # short of it. That is the ninth time, and the exact 02-01 `publish/` shape
    # the drift check below exists to catch; the drift check DID catch it, and
    # what it caught was left red for two waves (WINDOWS #44).
    #
    # This package has the strongest claim of any added since `community`: it is
    # the only one in the tree that accepts NETWORK INPUT from outside the
    # process and drives it into `publications`. A scan that stopped covering it
    # would stop covering the newest untrusted input path AND the newest caller
    # of the publish chokepoint at the same time.
    "dashboard",
    "db",
    # Phase 3's generation pipeline. Added in the same commit that creates the
    # package, for the third time and the same reason: this package shells out
    # to a vendor binary and makes model calls, so a scan that silently stopped
    # covering it would be missing the two things in this tree most worth
    # scanning.
    "generation",
    # Phase 5's learning-tier write paths (plan 05-03). Added in the same commit
    # that creates the package -- the seventh time, and the drift check below is
    # why it is not the seventh time it was forgotten. This package holds
    # REQ-007's single-writer chokepoint for `agent_scorecards` and
    # `post_scores`, which means it is the one package whose whole purpose is to
    # be the ONLY place something happens. A scan that stopped covering it would
    # stop covering the module a second write path would most plausibly be
    # tucked into -- next to the first one, where it looks like it belongs.
    "learning",
    # The self-repair maintainer (agent, sweep, autofix). Added 2026-10-26 as a
    # REPAIR, the dashboard's shape again: the package shipped listed nowhere,
    # and the drift check below caught it. It has as strong a claim as any
    # package here -- it runs unattended every 15 minutes and APPLIES code
    # fixes, so it is exactly the runtime agent the REQ-010 permission-mode
    # scan was written about.
    "maintenance",
    # Plan 02-05's metrics warehouse. Listed in the same commit that creates the
    # package, which is what the drift check below exists to force: the previous
    # two packages (`publish`, then this one) both proved that "add it to the
    # list afterwards" is a promise kept by memory.
    "metrics",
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
    # Phase 4's research engine. Added in the same commit that creates the
    # package -- the fourth time, and the drift check below is the reason it is
    # not the fourth time it was forgotten. This package makes outbound requests
    # to third-party surfaces and writes what they return into the database, so
    # a scan that silently stopped covering it would stop covering the newest
    # untrusted input path in the tree.
    "research",
    # Phase 8's synthetic audience. Added in the same commit that creates the
    # package -- the TENTH time this entry has had to be made, and the drift
    # check below is why it is not the tenth time it was forgotten. The `publish`
    # and `dashboard` comments above record what the omission costs: from 79fd088
    # until 07-06 every scan in this file silently stopped short of `dashboard/`.
    #
    # This package's claim is specific and it is the strongest kind: `sandbox/`
    # is the only package in the tree whose OUTPUT must never become evidence
    # (REQ-033). Two containment scans in `tests/test_sandbox_writer.py` derive
    # their file set from this list -- the forward one proving nothing here
    # reaches `post_scores`/`agent_scorecards`/`posteriors`/`playbook`, the
    # reverse one proving nothing outside `sandbox/gates.py` writes
    # `sandbox_verdicts`. A package missing from this tuple would leave both of
    # them green while scanning an empty file list, which is precisely the
    # defect class Phase 7 spent a plan closing.
    "sandbox",
    # Phase 5's strategy cascade. Added in the same commit that creates the
    # package -- the sixth time, and the drift check below is why it is not the
    # sixth time it was forgotten. This package is where untrusted model output
    # becomes GOVERNANCE data: constraints every level below is bound by, and
    # hypotheses Phase 6 will grade agents against. A scan that stopped covering
    # it would stop covering the newest place a model's answer turns into a rule.
    "strategy",
    "tools",
    # Phase 4's scraper worker. Added in the same commit that creates the
    # package -- the fifth time. It is the package in this tree with the
    # STRONGEST claim on this scan: it runs as its own process, drives a
    # browser against hostile third-party pages, and its entire security story
    # is that it holds none of the orchestrator's privileges. A scan that
    # silently stopped covering it would stop covering the one package whose
    # whole reason for existing is what it must NOT be able to do.
    "worker_scraper",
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
    # utf-8-sig: Python runs a file that starts with a byte-order mark, so the
    # scans must read one too. `maintenance/autofix.py` arrived with a BOM
    # (a PowerShell write) and every scan in this file raised SyntaxError on
    # it -- a scan that cannot parse a production file covers none of it.
    return ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))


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


#: Literals spelled like a forbidden permission mode that provably are not one.
#:
#: Keyed by FILE AND VALUE, never by value alone, and each entry carries the
#: ground that makes it checkable rather than a promise -- the two tests below
#: enforce that ground and delete-check the entry.
#:
#: Why this list has to exist at all: `bypassPermissions` occurs in no other
#: vocabulary on earth, so any use of it is a use of IT. `default` is the
#: opposite -- it is one of the most common keys in JSON anywhere, and a guard
#: that cannot distinguish a third party's envelope key from our own permission
#: mode is a guard that gets suppressed the first time it cries wolf. Suppressed
#: is exactly what this tripwire must never become, so the false positive is
#: named and bounded instead of tolerated.
NON_PERMISSION_LITERALS: dict[str, dict[str, str]] = {
    "research/trends.py": {
        "default": (
            "Google Trends' own response envelope nests the interest series "
            "under a top-level key literally named `default`: "
            "{'default': {'timelineData': [...]}}. It is read with "
            "`payload.get(...)` on a parsed third-party body and is never "
            "passed to anything. The ground is checked by "
            "test_an_exempted_file_has_no_permission_machinery_at_all."
        ),
    },
    "strategy/allocator.py": {
        "default": (
            "`block_local_hour` returns (hour, source) where source is one of "
            "'strategy' | 'named_block' | 'parsed_label' | 'default' -- WHERE the audience-local "
            "hour for a time block came from, most specific first. The third "
            "value names the midday fall-through, and `plan_week` reads it back "
            "(`if hour_source == 'default'`) only to count blocks the strategy "
            "left unanchored so the fall-through can be logged as what it is. "
            "It is a two-place enum inside one module, never passed out of it "
            "and never near the SDK. The ground is checked by "
            "test_an_exempted_file_has_no_permission_machinery_at_all."
        ),
    },
    "publish/orchestrator.py": {
        "auto": (
            "`DECIDED_VIA` is the `approvals.decided_via` vocabulary, copied "
            "from that column's own CHECK constraint in migration 002 "
            "(`CHECK (decided_via IN ('telegram','dashboard','auto'))`). It "
            "names the ORIGIN of an approval decision -- a human on Telegram, a "
            "human on the dashboard, or an unattended channel deciding without "
            "one -- and has nothing to do with the Claude Agent SDK's "
            "permission modes. Introduced by 07-02 (ca2cdfe); WINDOWS #44. "
            "Two independent grounds, both checked rather than asserted: "
            "test_an_exempted_file_has_no_permission_machinery_at_all proves "
            "there is no permission machinery in the file for the literal to "
            "reach, and test_the_decided_via_exemption_matches_the_schema "
            "below proves the tuple is still the schema's vocabulary and not "
            "something that merely used to be."
        ),
    },
}


def _exempt(path: pathlib.Path, value: str) -> bool:
    return value in NON_PERMISSION_LITERALS.get(relative(path), {})


def test_no_exemption_covers_the_mode_that_disables_the_hooks():
    """
    `bypassPermissions` is exempt NOWHERE, and no future entry may make it so.

    `default` stalls an unattended agent, which is bad. `bypassPermissions`
    turns off the hooks that ARE the governance model, which is unrecoverable --
    and unlike `default` it has no innocent spelling to be confused with.
    """
    for path, values in NON_PERMISSION_LITERALS.items():
        assert "bypass" + "Permissions" not in values, path


def test_no_exemption_is_stale():
    """
    An exemption whose literal has gone is a carve-out nobody is watching.

    Without this, a `default` deleted from a file tomorrow leaves behind
    permanent permission to reintroduce it -- the carve-out outliving its
    reason, which is how every allowlist rots.
    """
    for relative_path, values in NON_PERMISSION_LITERALS.items():
        path = REPO_ROOT / relative_path
        assert path.is_file(), f"exemption names a missing file: {relative_path}"
        present = set(string_constants(parse(path)))
        for value in values:
            assert value in present, (
                f"{relative_path} no longer contains {value!r}; delete the "
                "exemption rather than leaving standing permission behind"
            )


def test_an_exempted_file_has_no_permission_machinery_at_all():
    """
    The ground under every exemption, CHECKED rather than asserted in a comment.

    A file permitted to spell a forbidden mode must contain no permission
    machinery whatsoever -- no `permission_mode=` keyword, no identifier
    mentioning permissions -- so there is nothing the literal could be reaching.
    """
    offenders = []
    for relative_path in NON_PERMISSION_LITERALS:
        tree = parse(REPO_ROOT / relative_path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and any(
                keyword.arg == "permission_mode" for keyword in node.keywords
            ):
                offenders.append(f"{relative_path}: sets permission_mode=")
            if isinstance(node, ast.Name) and "permission" in node.id.lower():
                offenders.append(f"{relative_path}: names {node.id!r}")
    assert not offenders, (
        "an exempted file grew permission machinery, so its exemption's ground "
        f"no longer holds: {offenders}"
    )


def test_the_decided_via_exemption_matches_the_schema():
    """
    The second ground under `publish/orchestrator.py: 'auto'`, read from disk.

    The first ground (no permission machinery in the file) says the literal
    CANNOT be a permission mode. This one says what it positively IS: the
    `approvals.decided_via` CHECK vocabulary. Both are needed, because the
    first alone would keep standing the day somebody adds an unrelated `auto`
    to a file that still happens to have no permission machinery -- an
    exemption that has quietly widened from one literal's meaning to one file's
    name.

    Parsed out of the migration rather than restated here. A restated tuple
    would agree with `DECIDED_VIA` by construction and prove nothing about the
    column either of them claims to describe.
    """
    from publish.orchestrator import DECIDED_VIA

    sql_text = (REPO_ROOT / "db" / "migrations" / "002_full_schema.sql").read_text(
        encoding="utf-8"
    )
    match = re.search(
        r"decided_via\s+TEXT\s+CHECK\s*\(\s*decided_via\s+IN\s*\(([^)]*)\)",
        sql_text,
    )
    assert match, (
        "no `decided_via ... CHECK (decided_via IN (...))` found in migration "
        "002. The exemption for publish/orchestrator.py's 'auto' rests on that "
        "constraint existing -- if the column moved, the exemption is stale, "
        "not merely unverifiable."
    )
    vocabulary = tuple(
        part.strip().strip("'") for part in match.group(1).split(",") if part.strip()
    )
    # Non-vacuity floor. A regex that matched an empty group would make the
    # comparison below pass against nothing -- the exact shape of the three
    # checks this phase already caught iterating over empty collections.
    assert len(vocabulary) >= 3, f"parsed too few decided_via values: {vocabulary}"
    assert "auto" in vocabulary, (
        "'auto' is no longer in the decided_via CHECK, so the exemption in "
        "NON_PERMISSION_LITERALS no longer describes anything real -- delete it "
        "rather than leaving standing permission behind"
    )
    assert tuple(DECIDED_VIA) == vocabulary, (
        f"publish.orchestrator.DECIDED_VIA is {DECIDED_VIA} but the schema's "
        f"CHECK says {vocabulary}. The exemption's ground is that the constant "
        "IS the column's vocabulary; drifted, it is a bare literal again."
    )


def test_no_forbidden_permission_mode_appears_in_production_code():
    offenders = []
    for path in production_files():
        for value in string_constants(parse(path)):
            if value in FORBIDDEN_PERMISSION_MODES and not _exempt(path, value):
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
# REQ-003 -- no automated outbound engagement, enforced by ABSENCE
# ---------------------------------------------------------------------------
#
# REQ-003's verification contract is "a permanent static tripwire asserting no
# platform client module exposes a like, follow, or outbound-comment method"
# (D-33). The word doing the work is PERMANENT: this is a property of the whole
# codebase, forever, not a review item for the phase that introduced a client.
#
# Why the tripwire has to be able to pass for the RIGHT reason
# ------------------------------------------------------------
# Zernio's per-account price bundles "inbox (comments + DMs)", so the API key
# `connectors/zernio_client.py` carries CAN engage. A vendor SDK would put every
# one of those endpoints in the process one import away, and this tripwire would
# then pass only because it had been told to ignore a module -- the "governance
# model is decorative" failure REQ-008 exists to prevent. D-33's hand-written
# client is what makes the absence structural: the methods are not written, so
# there is nothing to exempt.
#
# Scope: EVERY production file, not just `connectors/`
# ----------------------------------------------------
# The plan scopes this to platform-client modules. It is run over all of
# `production_files()` instead, which is a strict superset, because a scan
# scoped to one package can be defeated by moving a module out of that package
# -- and "the scan stopped covering it" is precisely the failure mode plan 02-01
# hit when `publish/` was added to the tree and to no inclusion list. Over the
# whole production tree there is nowhere to move a method TO.

# Assembled by concatenation so this file can never match itself -- the same
# hygiene `FORBIDDEN_PERMISSION_MODES` above uses, for the same reason.
#
# Any function whose name contains one of these as a TOKEN is a violation.
# Tokens, not substrings: `get_follower_count` splits to
# ["get", "follower", "count"], and `follower` is not `follow`. Reading a
# follower count is a metrics call REQ-016 wants; FOLLOWING somebody is the
# platform violation. Every token below names an outbound ACTION with no
# read-only reading.
ENGAGEMENT_ACTION_TOKENS = (
    "li" + "ke",
    "unli" + "ke",
    "fol" + "low",
    "unfol" + "low",
    "d" + "m",
    "d" + "ms",
    "favor" + "ite",
    "favour" + "ite",
    "unfavor" + "ite",
    "rep" + "ost",
    "retw" + "eet",
    "subscr" + "ibe",
    "unsubscr" + "ibe",
    "po" + "ke",
    "fri" + "end",
    "unfri" + "end",
    "men" + "tion",
    "inv" + "ite",
    # WR-04. `react` (not `reaction`, which is an object noun) and `engage`
    # name the act with no read-only reading, so they belong here rather than
    # in the verb+object pair -- `engage` names no object at all, which is
    # precisely why the paired rule could never see it. `engagement`, the
    # metrics noun, tokenizes to itself and is unaffected.
    "re" + "act",
    "re" + "acts",
    "eng" + "age",
    "inter" + "act",
)

# `comment` and `message` are NOT in the list above, and the omission is the
# whole subtlety of REQ-003.
#
# REQ-003, verbatim: "Replies to comments on our own posts are fine. Automated
# liking, following, or comment-spraying is an explicit, enforced platform
# violation." Phase 5's Community Manager will legitimately need a method that
# replies to a comment on one of our own posts, and by NAME that method is
# indistinguishable from one that comments on a stranger's post.
#
# So these two nouns are flagged only when the name's LEADING token is a
# creation verb -- `create_comment`, `post_comment`, `send_message` -- and
# `reply` is deliberately absent from both halves, so
# `reply_to_comment_on_own_post` passes. That is a naming convention, stated
# here rather than assumed: a permitted method must lead with `reply`, because
# "we could not tell the two apart by name" is not a reason to permit both.
#
# LEADING token, not any position, and the negative control below is why. Its
# first draft matched these verbs anywhere in the name, which flagged
# `reply_to_comment_on_own_post` -- the `post` in `own_post` is a noun, and the
# scanner read it as the verb. A guard that fires on the one method REQ-003
# explicitly permits is a guard somebody eventually loosens for a legitimate
# reason, which is how a real rule gets weakened. Python's own convention puts
# the verb first (`build_post_info`, `get_secret`), so reading position 0 is
# reading the verb.
# WR-04. The first eight verbs below were the original list; the eight after
# them were added because a run of the real scanner over plausible violation
# names flagged one of eight. `add_comment` and `add_reaction` are the most
# natural spellings of exactly the feature REQ-003 forbids and were invisible.
# A tripwire whose scope is airtight and whose vocabulary is not still reads,
# to anyone running it, as "the tree is clean".
ENGAGEMENT_CREATION_VERBS = (
    "se" + "nd",
    "cre" + "ate",
    "le" + "ave",
    "p" + "ost",
    "wr" + "ite",
    "spr" + "ay",
    "bl" + "ast",
    "ma" + "ss",
    "a" + "dd",
    "p" + "ut",
    "sub" + "mit",
    "pu" + "sh",
    "ma" + "ke",
    "dr" + "op",
    "ins" + "ert",
    "au" + "to",
)
ENGAGEMENT_CREATION_OBJECTS = (
    "com" + "ment",
    "com" + "ments",
    "mess" + "age",
    "mess" + "ages",
    "reac" + "tion",
    "em" + "oji",
)

# D-33's side door. `zernio-sdk` was published to PyPI the same day this phase's
# research ran, with unknown downloads and a marketing site instead of a code
# host -- verdict SUS (02-RESEARCH Package Legitimacy Audit). It is never
# installed and never imported, and the ban is asserted rather than trusted
# because the reason for the rule (it bundles engagement-capable endpoints) is
# invisible at the import line.
#
# Both the module name and the distribution name are listed: `pip install
# zernio-sdk` installs a module somebody could import under either spelling, and
# a ban that covered only one would be a ban on a typo.
VENDOR_SDK_NAMES = ("zernio" + "_sdk", "zernio" + "-sdk", "zernio" + "sdk")


def name_tokens(name: str) -> list[str]:
    """Split `sendDM`, `send_dm` and `_send_dm` all to ["send", "dm"]."""
    tokens: list[str] = []
    for part in re.split(r"[^A-Za-z]+", name):
        if part:
            tokens.extend(
                t.lower()
                for t in re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]*|[a-z]+", part)
            )
    return tokens


def engagement_offenders(tree: ast.AST) -> list[str]:
    """
    Every function definition in `tree` whose name is an outbound-engagement act.

    A shared helper rather than logic inlined into the assertion, so the negative
    control below exercises THE SAME CODE the real scan uses. A control that
    re-implemented the scan would prove that a copy of the scanner works, which
    is not the question.
    """
    offenders: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        tokens = name_tokens(node.name)
        if set(tokens) & set(ENGAGEMENT_ACTION_TOKENS):
            # Any position: `auto_like` and `like` are the same act.
            offenders.append(f"{node.name}:{node.lineno}")
            continue
        if tokens and tokens[0] in ENGAGEMENT_CREATION_VERBS and set(tokens) & set(
            ENGAGEMENT_CREATION_OBJECTS
        ):
            offenders.append(f"{node.name}:{node.lineno}")
    return offenders


def vendor_sdk_offenders(tree: ast.Module) -> list[str]:
    """
    Every import -- static or dynamic -- of the banned vendor SDK.

    String constants are scanned as well as import statements, because
    `importlib.import_module("zernio_sdk")` is an import that no `ast.Import`
    node describes. Docstrings are excluded by `string_constants`, so this file's
    and the client's PROSE about the banned SDK stays free while a use of it is
    caught -- the same AST-not-grep principle this module's docstring states.
    """
    offenders: list[str] = []
    banned = {n.replace("-", "_") for n in VENDOR_SDK_NAMES}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0].replace("-", "_") in banned:
                    offenders.append(f"import {alias.name}:{node.lineno}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0].replace("-", "_")
            if root in banned:
                offenders.append(f"from {node.module}:{node.lineno}")

    for literal in string_constants(tree):
        if literal.replace("-", "_") in banned:
            offenders.append(f"string {literal!r}")
    return offenders


def test_no_platform_client_exposes_engagement_methods():
    """
    REQ-003 as a structural absence: the methods do not exist.

    This is the ROADMAP's success criterion 6 and REQ-003's whole verification
    contract. It passes today because `connectors/zernio_client.py` was written
    by hand with exactly three request surfaces (D-33), not because anything was
    exempted -- and it scans by package walk, so a client module added in Phase 5
    or later is covered the moment it lands, with nobody needing to remember.
    """
    offenders = []
    for path in production_files():
        for hit in engagement_offenders(parse(path)):
            offenders.append(f"{relative(path)}:{hit}")

    assert not offenders, (
        "outbound-engagement method(s) defined in production code: "
        + "; ".join(offenders)
        + ". REQ-003 forbids automated liking, following and comment-spraying "
        "outright -- it is an explicit, enforced platform violation, not a "
        "risk to weigh. Replies to comments on our OWN posts are permitted; "
        "name such a method `reply_*` so the distinction is visible."
    )


def test_no_production_module_imports_the_vendor_publishing_sdk():
    """
    D-33's side door, closed.

    The hand-written client is only worth its cost while nothing else in the
    process can reach the endpoints it deliberately omits. One `import` of the
    vendor SDK -- even unused, even in a disabled branch -- puts every bundled
    inbox/DM endpoint back in reach and makes the tripwire above an assertion
    about our own restraint rather than about the code.
    """
    offenders = []
    for path in production_files():
        for hit in vendor_sdk_offenders(parse(path)):
            offenders.append(f"{relative(path)}:{hit}")

    assert not offenders, (
        "the banned vendor publishing SDK is referenced in production code: "
        + "; ".join(offenders)
        + ". It bundles engagement-capable endpoints REQ-003 forbids, and its "
        "package-legitimacy verdict is SUS (published the same day as the "
        "research that found it). D-33: hand-written client, never an SDK."
    )


def test_the_engagement_scanner_would_catch_a_planted_violation(tmp_path):
    """
    Negative control. A scanner that has never fired is a scanner nobody trusts.

    Same discipline as `test_the_sql_scanner_would_catch_an_f_string` below and
    as the project's mutation-verified convention: this feeds the REAL scanner a
    module it must reject, so "the tree is clean" and "the scan is broken" stop
    looking identical.

    The permitted names in the same source are as load-bearing as the forbidden
    ones. A scanner that flagged `reply_to_comment_on_own_post` would be
    enforcing a rule REQ-003 does not contain, and the pressure to loosen it
    would then come from a legitimate Phase 5 feature -- which is how a real
    guard gets weakened for a reason that sounds good.
    """
    sample = tmp_path / "planted.py"
    sample.write_text(
        # Forbidden -- one per shape the vocabulary covers.
        "def like(post_id): ...\n"
        # WR-04. Every name below passed the first version of this scanner.
        # `add_comment` and `add_reaction` are the most natural spellings of
        # exactly the feature REQ-003 forbids, and both were invisible -- a
        # tripwire that misses the obvious spelling is decoration.
        "def add_comment(post_id, text): ...\n"
        "def add_reaction(post_id, emoji): ...\n"
        "def submit_comment(post_id, text): ...\n"
        "def make_comment(post_id, text): ...\n"
        "def push_message(user_id, text): ...\n"
        "def insert_comment(post_id, text): ...\n"
        "def engage(post_id): ...\n"
        "def auto_react(post_id): ...\n"
        "def follow_user(user_id): ...\n"
        "async def unfollow(user_id): ...\n"
        "def sendDM(user_id, text): ...\n"
        "def create_comment(post_id, text): ...\n"
        "def post_comment(post_id, text): ...\n"
        "def auto_like_feed(): ...\n"
        "class Bot:\n"
        "    def leave_comment(self, post_id): ...\n"
        # Permitted -- must NOT be flagged.
        "def reply_to_comment_on_own_post(comment_id, text): ...\n"
        "def get_follower_count(account_id): ...\n"
        "def collect_likes(post_id): ...\n"
        "def publish(content_item_id): ...\n"
        "def creator_info(): ...\n"
        "def build_post_info(title): ...\n",
        encoding="utf-8",
    )
    flagged = engagement_offenders(ast.parse(sample.read_text(encoding="utf-8")))
    names = {entry.split(":")[0] for entry in flagged}
    assert names == {
        "like",
        "follow_user",
        "unfollow",
        "sendDM",
        "create_comment",
        "post_comment",
        "auto_like_feed",
        "leave_comment",
        "add_comment",
        "add_reaction",
        "submit_comment",
        "make_comment",
        "push_message",
        "insert_comment",
        "engage",
        "auto_react",
    }, flagged


def test_the_vendor_sdk_scanner_would_catch_a_planted_import(tmp_path):
    """
    Negative control for the import ban, including the dynamic spelling.

    `importlib.import_module("zernio_sdk")` is an import that no `ast.Import`
    node describes -- the exact way a ban that only read import statements would
    be defeated without anyone intending to defeat it.
    """
    sample = tmp_path / "planted_import.py"
    sample.write_text(
        "import zernio_sdk\n"
        "from zernio_sdk.publish import post\n"
        "import importlib\n"
        "mod = importlib.import_module('zernio_sdk')\n"
        "import httpx\n"
        "from connectors.ports import PublisherPort\n",
        encoding="utf-8",
    )
    flagged = vendor_sdk_offenders(ast.parse(sample.read_text(encoding="utf-8")))
    assert len(flagged) == 3, flagged
    assert any(entry.startswith("import ") for entry in flagged)
    assert any(entry.startswith("from ") for entry in flagged)
    assert any(entry.startswith("string ") for entry in flagged)


def test_the_engagement_scan_actually_reaches_the_platform_clients():
    """
    The guard on this guard, specifically for the modules REQ-003 is about.

    `test_the_production_scan_covers_the_modules_it_claims_to` already protects
    every scan in this file against `production_files()` silently returning
    nothing. This adds the narrower claim REQ-003 needs: that the two live
    platform-client modules and the fakes are among the files walked, and that
    each of them really does parse to some function definitions -- so a
    `parse()` that returned an empty tree could not make the scan vacuous.
    """
    scanned = {relative(p): p for p in production_files()}
    for expected in (
        "connectors/zernio_client.py",
        "connectors/tiktok_oauth.py",
        "connectors/payload_builders.py",
        "connectors/fakes/fake_zernio.py",
        "connectors/fakes/fake_tiktok.py",
        # Phase 5. The Community Manager and the only transport it can reach.
        # Named here rather than left to the package walk for the same reason
        # the clients above are: this is the narrow claim REQ-003 needs, and
        # "the walk covers everything" is exactly the assumption that stopped
        # being true when `publish/` joined the tree.
        "community/replies.py",
        "connectors/fakes/fake_reply.py",
    ):
        assert expected in scanned, f"{expected} is not being scanned for REQ-003"
        defs = [
            node
            for node in ast.walk(parse(scanned[expected]))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        assert defs, f"{expected} parsed to zero function definitions"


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
        "connectors/fakes/fake_zernio.py",
        "connectors/payload_builders.py",
        "connectors/tiktok_oauth.py",
        "connectors/zernio_client.py",
        # The dashboard, named file-by-file rather than trusting that listing
        # the package was enough. `PRODUCTION_PACKAGES` gaining an entry proves
        # the STRING is in a tuple; these lines prove `rglob` actually reached
        # the modules that take network input and reach the publish chokepoint.
        "dashboard/app.py",
        "dashboard/auth.py",
        "dashboard/main.py",
        "dashboard/routes/approvals.py",
        "dashboard/routes/graduation.py",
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


# ---------------------------------------------------------------------------
# The inclusion list itself, guarded
# ---------------------------------------------------------------------------
#
# `PRODUCTION_PACKAGES` is an inclusion list, and this module's own docstring
# says an EXCLUSION list "silently stops covering a package somebody adds
# later". The mirror-image failure is real and has already happened once: plan
# 02-01 added the `publish/` package to the tree and to no inclusion list, and
# every AST tripwire in this file went on passing while covering less than it
# claimed. The prose comment on the `publish` entry above records that history;
# a comment is not a control.
#
# So the list is checked against the disk. Nothing here needs an exclusion list
# of its own: a directory is in scope when it CONTAINS Python source, which
# `site/`, `backups/` and `logs/` do not, and dot-directories (`.venv`,
# `.planning`, `.git`, `.gsd`) are skipped by name-prefix rather than by
# enumeration. `tests` is the single named non-production Python package, and
# naming it here -- rather than filtering it out inside the helper -- is what
# makes the assertion an equality instead of a subset check.


#: Top-level directories that hold Python source and are NOT production code.
#:
#: Named here rather than filtered out inside `top_level_python_dirs`, for the
#: reason the comment above gives about `tests`: naming them keeps the assertion
#: an equality rather than a subset check, so a directory can only leave the
#: scans by somebody writing down why.
NON_PRODUCTION_DIRS: dict[str, str] = {
    "clickbid": (
        "OPERATOR-SUPPLIED BRAND MATERIAL for the clickbid asset, dropped in "
        "the tree on 2026-09-17: brand.yaml, the logo PNG, the project brief, "
        "and a brand kit. It is an INPUT directory, the same kind of thing as "
        "`guides/`, and it holds exactly one .py -- "
        "`clickbid-brand-kit/build_logo.py`, a one-shot script that draws the "
        "logo lockup with fontTools and cairosvg. Checkable grounds, both "
        "verified rather than asserted: nothing in the repository imports it "
        "(no `build_logo` reference exists outside that folder), and it imports "
        "no SDK, no database and no connector -- it reads a font and writes an "
        "SVG. There is nothing here for the REQ-003 engagement scan, the "
        "REQ-010 permission-mode scan or the SQL-composition scan to find.\n\n"
        "If this directory ever grows a module the pipeline imports, it stops "
        "being material and becomes a package -- move it into one and delete "
        "this entry rather than widening the reason."
    ),
    "creatives": (
        "OPERATOR'S MEDIA DROP BOX, not in git (1.7 GB): recordings, music and "
        "SFX that `config/assets/music.yaml` and `sfx.yaml` point the pipeline "
        "at as FILES. Its one .py is "
        "`Gin Rummy Super/video_system/grs_video_builder.py`, the operator's "
        "reference copy of the renderer as delivered -- and it is NOT what "
        "runs: `generation/grs_cut._builder` loads the tracked "
        "`grs_video_builder.py` at the repo root, whose children "
        "`tests/test_grs_cut.py` pins to a constructed environment. Verified "
        "2026-10-27: nothing imports anything under `creatives/`.\n\n"
        "If the pipeline ever loads code from here, it stops being material -- "
        "move the file into the tree and delete this entry."
    ),
}


def top_level_python_dirs(root: pathlib.Path) -> set[str]:
    """
    Every top-level directory under `root` that contains Python source.

    Takes `root` as a parameter so the negative control below can run the REAL
    discovery over a planted tree -- the same reason `engagement_offenders`
    takes a tree rather than reading the repo itself.
    """
    return {
        entry.name
        for entry in root.iterdir()
        if entry.is_dir()
        and not entry.name.startswith(".")
        and any(entry.rglob("*.py"))
    }


def test_the_production_package_list_covers_every_package_on_disk():
    """
    The tripwires cannot be defeated by adding a package nobody listed.

    Without this, `PRODUCTION_PACKAGES` is a promise maintained by memory, and
    the REQ-003 engagement scan's claim that "a client module added in Phase 5
    is covered the moment it lands" holds only for modules added INSIDE a
    package that already exists. A Phase 5 `community/` package -- exactly where
    a reply-to-comments feature would live, and therefore exactly where an
    outbound-engagement method would be most tempting -- would land outside
    every scan in this file and turn none of them red.

    Failing loudly on an unlisted package forces the decision to be made and
    written down, which is the only version of this that survives contact with
    a future session in a hurry.
    """
    discovered = top_level_python_dirs(REPO_ROOT)
    expected = set(PRODUCTION_PACKAGES) | {"tests"} | set(NON_PRODUCTION_DIRS)

    unlisted = discovered - expected
    assert not unlisted, (
        "Python package(s) on disk that no scan in this file covers: "
        + ", ".join(sorted(unlisted))
        + ". Add each to PRODUCTION_PACKAGES so the REQ-003 engagement scan, "
        "the REQ-010 permission-mode scan and the SQL-composition scan reach "
        "it -- or, if it is genuinely not production code, say so here with a "
        "reason. Silence is what plan 02-01's `publish/` gap was made of."
    )

    missing = expected - discovered
    assert not missing, (
        "PRODUCTION_PACKAGES names package(s) that are not on disk: "
        + ", ".join(sorted(missing))
        + ". A renamed or deleted package leaves the list pointing at nothing "
        "and rglob returning nothing, which is a scan that passes vacuously."
    )


def test_the_package_drift_check_would_catch_an_unlisted_package(tmp_path):
    """
    Negative control for the guard above -- it runs the real discovery helper.

    Plants the exact shape of the 02-01 miss: a new top-level package holding
    Python source, alongside a data-only directory and a dot-directory that
    must both stay invisible.
    """
    (tmp_path / "connectors").mkdir()
    (tmp_path / "connectors" / "ports.py").write_text("", encoding="utf-8")
    (tmp_path / "community").mkdir()
    (tmp_path / "community" / "replies.py").write_text("", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "logo.png").write_bytes(b"")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "vendored.py").write_text("", encoding="utf-8")

    assert top_level_python_dirs(tmp_path) == {"connectors", "community"}


def test_the_known_secret_list_covers_every_entry_constant_in_production():
    """
    WR-05. `ops/store_secret.KNOWN` is the fifth hand-maintained inclusion list
    this phase has produced, and the third one found with no drift check.

    The others decay quietly. This one decays into a wrong ANSWER: `--list`
    prints "N of N set" by counting KNOWN, so a Phase 3 module that adds
    `API_KEY_ENTRY = "higgsfield_api_key"` without touching KNOWN makes an
    incomplete machine report itself complete. The operator finishes a rebuild,
    starts the service, and the generation stage fails unattended at 3am -- told
    it was ready by the tool whose whole job is answering that question.

    Asserted in BOTH directions, like `PRODUCTION_PACKAGES`: an entry constant
    with no KNOWN description, and a KNOWN key no production module reads, are
    each a drift worth failing on.
    """
    from ops.store_secret import KNOWN

    on_disk: dict[str, str] = {}
    for path in production_files():
        for node in ast.walk(parse(path)):
            if not isinstance(node, ast.Assign):
                continue
            if not isinstance(node.value, ast.Constant) or not isinstance(
                node.value.value, str
            ):
                continue
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.endswith("_ENTRY"):
                    on_disk[node.value.value] = f"{path.name}:{target.id}"

    # `CANARY_ENTRY` in ops/verify_service_secret.py is an ALIAS -- it re-reads
    # supabase_db_url to prove LocalSystem can decrypt the same secret the
    # interactive user stored. Named here rather than filtered by a pattern,
    # because a silent filter is the same failure mode as a silent inclusion.
    aliases = {"supabase_db_url"}

    missing_from_known = set(on_disk) - set(KNOWN)
    assert not missing_from_known, (
        "production reads secrets that `--list` does not know about, so it would "
        f"report a machine complete while these are unset: "
        f"{ {name: on_disk[name] for name in sorted(missing_from_known)} }"
    )

    unread = set(KNOWN) - set(on_disk) - aliases
    assert not unread, (
        f"KNOWN lists secrets no production module reads: {sorted(unread)}. "
        "Either a module was deleted and the entry outlived it, or the name is "
        "misspelled in one of the two places."
    )


def test_the_truncate_list_covers_every_table_in_the_schema(db_conn):
    """
    WR-06. The fourth inclusion list, and the one whose decay is hardest to
    diagnose: a table nobody adds to `B5_TABLES` is simply never truncated
    between tests.

    Concretely: Phase 3 adds `generation_artifacts`. Its rows survive
    `clean_b5_tables`. A generation test seeds three; a later, unrelated test
    asserts "exactly one artifact for this item" and then passes or fails
    depending on alphabetical collection order. That is the same "a red run
    stops being evidence" problem the advisory lock in conftest was added to
    solve, arriving through the other door -- and unlike the lock's symptom, it
    reproduces on a single process, so the usual suspicion of concurrency
    misleads whoever investigates.

    Both directions, and the exclusions are NAMED rather than pattern-matched:
    a silent filter is the same failure as a silent list.
    """
    from tests.conftest import B5_TABLES, NOT_TRUNCATED

    on_disk = {
        row[0]
        for row in db_conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
        ).fetchall()
    }

    untruncated = on_disk - set(B5_TABLES) - set(NOT_TRUNCATED)
    assert not untruncated, (
        f"tables exist that no fixture truncates: {sorted(untruncated)}. Rows "
        "left in them leak between tests, and the resulting failure depends on "
        "collection order. Add each to B5_TABLES, or to NOT_TRUNCATED with the "
        "reason written down."
    )

    phantom = set(B5_TABLES) - on_disk
    assert not phantom, (
        f"B5_TABLES names tables that do not exist: {sorted(phantom)}. TRUNCATE "
        "would raise on the first test to use the fixture."
    )


# ---------------------------------------------------------------------------
# Phase 5 -- the cascade's call sites
#
# The phase's shape rests on one prohibition: the seven standing agents are
# BOUNDED FUNCTION CALLS, never SDK subagents. `agents=` plus the `Agent` tool
# is open-ended, model-decided, multi-turn control flow -- the literal thing
# CLAUDE.md's cost rule forbids for anything running more often than monthly,
# and the mistake is attractive because the ROADMAP's own scope line uses the
# SDK's exact type name. A prohibition nothing checks is a comment.
# ---------------------------------------------------------------------------

#: The subagent mechanism itself. Forbidden in EVERY production file.
#:
#: 05-REVIEW WR-07. This scan used to run over a hand-maintained
#: `PHASE_5_PACKAGES = ("strategy", "agents", "community")` whose own comment
#: said "Named rather than derived", and it was already stale: `learning/` was
#: created in 05-03 and added to `PRODUCTION_PACKAGES` but not to it, and
#: `orchestrator/stages/strategy_stage.py` -- where the cascade's stage bodies
#: live -- was never in it at all. A planted `agents=` in either location was
#: caught by nothing here; it was caught only incidentally, by
#: `build_agent_options` having no `agents` parameter, which is a TypeError at
#: runtime rather than a red test.
#:
#: The prohibition was never cascade-specific in the first place. There is one
#: construction point for `ClaudeAgentOptions` in this tree and it takes no
#: `agents` argument, so `agents=` anywhere in production is a violation. The
#: scope is therefore `production_files()`, which is derived from
#: `PRODUCTION_PACKAGES` and drift-checked against disk in both directions by
#: `test_the_production_package_list_covers_every_package_on_disk`. The old
#: comment's worry -- that widening the scan would make a failure elsewhere
#: read as a cascade defect -- is answered by the failure MESSAGE naming the
#: file, not by scanning less.
SUBAGENT_SDK_NAMES = frozenset({"AgentDefinition"})

#: SDK transports. Legal in exactly one module, named below.
#:
#: Narrower claim than the one above, and it keeps its own constant because it
#: has a legitimate call site: `run_agent_stage`/`run_structured_call` are the
#: two schema-validating seams every model call in this system goes through,
#: and one of them has to actually reach the SDK.
TRANSPORT_SDK_NAMES = frozenset({"ClaudeSDKClient", "query"})

#: The one production module allowed to name a transport, with its reason.
#:
#: An exclusion NAMED with a reason, the `NOT_TRUNCATED` idiom from
#: `tests/conftest.py`, rather than a package list that quietly omits things.
#: `test_the_transport_exemption_is_not_stale` asserts the file still exists
#: and still uses a transport, so an exemption that stops being needed goes red
#: instead of silently widening the hole it was cut for.
TRANSPORT_EXEMPT = {
    "orchestrator/agent_stage.py": (
        "the D-05-shaped chokepoint: the ONLY module that reaches "
        "claude_agent_sdk.query, wrapped by the two seams "
        "(run_agent_stage, run_structured_call) that call "
        "schema.model_validate() on every answer"
    ),
}

#: Kept for the negative-control test, which plants both halves at once.
FORBIDDEN_SDK_NAMES = SUBAGENT_SDK_NAMES | TRANSPORT_SDK_NAMES

#: The two seams a Phase 5 model call is allowed to go through. Both validate
#: the answer against a Pydantic schema internally, which is what makes
#: REQ-011's "rejected by the schema" true of every call rather than of the one
#: somebody remembered to check.
MODEL_ENTRYPOINTS = frozenset({"run_agent_stage", "run_structured_call"})


#: The cascade's own packages. Still named -- but no longer UNCHECKED.
#:
#: The narrow claim below ("no cascade module carries a gated tool name as
#: string DATA") is genuinely cascade-specific and cannot be widened to the
#: tree: `publish/`, `tools/hooks/gates.py` and `db/spend_guard.py` carry those
#: names because carrying them is their job. So the scope stays narrow and the
#: LIST gets a drift check instead, which is what WR-07 actually asked for --
#: `PHASE_5_PACKAGES` was named AND unchecked, and had already stopped covering
#: `learning/` (created in 05-03) and `orchestrator/stages/strategy_stage.py`
#: (where the cascade's stage bodies live).
CASCADE_PACKAGES = ("agents", "community", "learning", "strategy")

#: Cascade modules that live inside a package with a wider job.
#:
#: `learning_stage.py` joins for the same reason `strategy_stage.py` does and is
#: added in the same commit that creates it (plan 06-01): it holds every stage
#: body the learning pipeline runs, and it reads
#: `strategy.correlation.CATEGORICAL_COLUMNS` so the attributes a belief is
#: ABOUT are the same six the calendar designs against. Listing it here rather
#: than exempting it is the stronger of the two available answers -- the
#: exemptions below are for modules that borrow one constant and are otherwise
#: something else, and a stage-body module is not something else.
CASCADE_EXTRA_MODULES = (
    "orchestrator/stages/strategy_stage.py",
    # The operator's CLI over `strategy.cross_promo` (2026-10-21): it plans
    # calendar rows, so it is held to every claim a cascade module is.
    "ops/schedule_cross_promos.py",
    "orchestrator/stages/learning_stage.py",
    # The production brief source. It lives under `generation/` because what it
    # returns is a generation input, but it MAKES A CASCADE CALL -- through
    # `strategy.cascade.bounded_specialist_call`, on a roster role, caged by a
    # schema -- so every claim this scan makes about a cascade module is a claim
    # about it. Listed rather than exempted for `learning_stage.py`'s reason:
    # the exemptions below are for modules that borrow one constant and are
    # otherwise something else, and a module whose whole body is a specialist
    # call is not something else.
    "generation/art_direction.py",
    # The generation stage body, which joined the cascade the moment it grew a
    # brief source: it imports `strategy.cascade.CascadeFailed` so that a
    # direction call producing nothing usable is caught PER ITEM rather than
    # aborting the tick. Listed for `strategy_stage.py`'s reason -- a
    # stage-body module is not something else -- and not exempted for
    # `ops/submit.py`'s, which is for modules that borrow one constant and are
    # otherwise unrelated to the cascade's claims.
    "orchestrator/stages/generation_stage.py",
    # The copywriter's ACTUAL call site, which joined the cascade on 2026-09-11
    # when it stopped naming its own model and started reading the tier off
    # `agents.roster.spec_for`.
    #
    # Listed rather than exempted, for `art_direction.py`'s reason and then some.
    # The exemptions below are for modules that borrow one constant and are
    # otherwise something else; this module borrows the roster's ANSWER ABOUT
    # ITSELF -- it is where the copywriter role's model calls are made, so the
    # cascade's claims about a roster agent's calls are claims about this file
    # or they are claims about nothing.
    #
    # It satisfies both narrow claims already: every call here goes through
    # `run_structured_call` with a schema, and it carries no gated tool name.
    "generation/copy.py",
    # The research stage body, which joined on 2026-09-19 when it started
    # reading `strategy.directives.research_industry_id_for` alongside
    # `research_terms_for` -- both pure per-asset DB reads that exist because a
    # MODULE CONSTANT used to answer for every asset and sent gin rummy's search
    # terms into word-match's research.
    #
    # LISTED RATHER THAN EXEMPTED even though it makes no model call at all
    # today, which is the stronger of the two answers here. An exemption reading
    # "borrows two functions and is otherwise something else" would be true now
    # and would silently stop being true the first time this stage grows a
    # specialist call -- and a research stage calling a model is a plausible
    # next step, not a hypothetical. Listing costs nothing while the module has
    # no calls (it passes both narrow claims vacuously) and starts covering them
    # the moment they exist.
    "orchestrator/stages/research_stage.py",
    # The self-repair maintainer's model call (2026-10-26, when `maintenance`
    # joined PRODUCTION_PACKAGES). It reads its tier off `agents.roster` and
    # reserves and settles spend through `strategy`'s REQ-009 helpers, so it IS
    # a roster-tier model call site -- listed for `generation/copy.py`'s reason,
    # not exempted. `schema.py` beside it is that call's output schema, built
    # on `agents.schemas.StageOutput`.
    "maintenance/agent.py",
    "maintenance/schema.py",
)

#: Cascade participants deliberately OUT of the narrow scan, each with a reason.
#: `test_the_cascade_scan_scope_covers_every_module_that_joins_the_cascade`
#: proves each is still real, so an exemption cannot outlive its reason.
CASCADE_SCAN_EXEMPT = {
    "ops/health.py": (
        "imports one constant (strategy.allocator.AUDIENCE_TZ) so the "
        "calendar.next_week_unplanned check reads weeks in the audience's time "
        "zone; it makes no model call and only reads content_items"
    ),
    "ops/rescore_history.py": (
        "imports one constant (agents.roster.GROWTH_AGENT_ROLE) to clear "
        "post_scores as Growth & Analytics (REQ-007); it makes no model call and "
        "scores only through learning.scoring"
    ),
    "generation/grs_image_lane.py": (
        "imports one constant (agents.hypotheses.PLATFORM_FORMATS) to know "
        "whether a carousel is routable before choosing one; it makes no model "
        "call and is otherwise a deterministic template rotation"
    ),
    "ops/retime_planned.py": (
        "imports the allocator's pure time helpers (arrange_time_blocks, "
        "slot_planned_for, AUDIENCE_TZ) to re-time already-planned weeks; it "
        "makes no model call and only rewrites planned_for/time_block"
    ),
    "ops/submit.py": (
        "imports one constant (strategy.correlation.CATEGORICAL_COLUMNS) and "
        "is otherwise the operator submit path, which legitimately carries "
        "'publish.refused' as an event category"
    ),
    "orchestrator/agent_stage.py": (
        "imports agents.options to BUILD the options; it is the transport "
        "chokepoint, covered by the transport scan above rather than by the "
        "cascade's string-data scan"
    ),
    "ops/canary_cli_as_system.py": (
        "a DIAGNOSTIC, not a production path: it is launched by hand as a "
        "SYSTEM scheduled task to prove LocalSystem can run a model call at "
        "all, and nothing in the pipeline imports it. It reaches "
        "agents.options only to REPORT the resolved cli_path, and makes its "
        "one call through run_structured_call like everything else -- the "
        "transport scan above is the guard that matters for it, and it passes"
    ),
    "dashboard/routes/strategy.py": (
        "imports one function (agents.roster.critic_roles) so the page can say "
        "how many specialists review a cascade without restating the number in "
        "prose -- the lede said 'five specialists' within an hour of the "
        "Designer making it six. It is otherwise a READ-ONLY dashboard "
        "surface: `test_dashboard_strategy.py` asserts it declares no "
        "state-changing verb at all, so it makes no model call for the "
        "schema-seam claim to be about"
    ),
    "dashboard/routes/frequency.py": (
        "imports `strategy.frequency.set_frequency_override` and its two "
        "refusals, and calls nothing lower -- that function owns REQ-012's "
        "band check, the reason requirement and the provenance column. Same "
        "borrow-one-thing shape as the ops/submit.py exemption: it is "
        "otherwise the operator's frequency panel, and it makes no model call"
    ),
    "ops/validate_invariants.py": (
        "imports one name (agents.hypotheses.KPI_VOCABULARY) so the config "
        "validator can type-check evidence precision against the real KPI list "
        "rather than a restated copy. Same borrow-one-thing shape as the "
        "ops/submit.py exemption. It is a READ-ONLY validation command that runs "
        "the governance getters and prints -- it makes no model call, so there "
        "is no cascade string-data seam for the scan to be about"
    ),
    "ops/publish_tick.py": (
        "imports one constant (agents.hypotheses.PLATFORM_FORMATS) so the "
        "publish tick routes a post by its platform's formats without restating "
        "them. Same borrow-one-thing shape as ops/submit.py. It is otherwise the "
        "publish path, whose job is to carry 'publish.*' categories -- the case "
        "the CASCADE_PACKAGES comment already names as why publish/ stays out of "
        "the narrow scan; it makes no cascade model call"
    ),
    "publish/guard.py": (
        "imports one constant (strategy.correlation.CATEGORICAL_COLUMNS) so "
        "REQ-021's guard and REQ-021's audit agree about which six columns "
        "constitute 'tagged' (WR-05 fix). Same shape and same reason as the "
        "ops/submit.py exemption above. It is otherwise the D-41 publish "
        "guard, whose job is to carry names like 'publish.refused' -- which "
        "is the case the CASCADE_PACKAGES comment above already names as the "
        "reason the narrow scan stays narrow rather than adding publish/"
    ),
}


def cascade_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for package in CASCADE_PACKAGES:
        files.extend(sorted((REPO_ROOT / package).rglob("*.py")))
    files.extend(REPO_ROOT / name for name in CASCADE_EXTRA_MODULES)
    assert files, "the cascade scan found no files -- the scan itself is broken"
    return files


def _imports_the_cascade(tree: ast.Module) -> bool:
    """Does this module import from `agents/` or `strategy/`?"""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".", 1)[0]
            if root in ("agents", "strategy"):
                return True
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".", 1)[0] in ("agents", "strategy"):
                    return True
    return False


def test_the_cascade_scan_scope_covers_every_module_that_joins_the_cascade():
    """
    WR-07's first half: the scope is checked against the disk, not remembered.

    A module JOINS the cascade the moment it imports from `agents/` or
    `strategy/` -- that is the import graph saying so, not a person. So the
    scan's file list is checked against that graph in both directions. This is
    the check that would have caught `learning/`, added to
    `PRODUCTION_PACKAGES` in 05-03 and to the Phase 5 list never, and
    `orchestrator/stages/strategy_stage.py`, which was in no list at all while
    holding every stage body the cascade runs.
    """
    in_scope = {relative(p) for p in cascade_files()}

    joined = {
        relative(path)
        for path in production_files()
        if _imports_the_cascade(parse(path))
    }
    unlisted = joined - in_scope - set(CASCADE_SCAN_EXEMPT)
    assert not unlisted, (
        "module(s) import from agents/ or strategy/ and no cascade scan covers "
        "them: " + ", ".join(sorted(unlisted)) + ". Add the package to "
        "CASCADE_PACKAGES, or the file to CASCADE_EXTRA_MODULES, or -- if it is "
        "genuinely outside the cascade's claims -- to CASCADE_SCAN_EXEMPT with "
        "a reason. Silence is what the stale PHASE_5_PACKAGES was made of."
    )

    for name in CASCADE_EXTRA_MODULES:
        assert (REPO_ROOT / name).exists(), (
            f"CASCADE_EXTRA_MODULES names {name}, which is not on disk -- a "
            f"scan pointing at nothing passes vacuously"
        )
    for package in CASCADE_PACKAGES:
        assert (REPO_ROOT / package).is_dir(), package
        assert package in PRODUCTION_PACKAGES, (
            f"{package} is in the cascade scan but not in PRODUCTION_PACKAGES, "
            f"so the REQ-010 and REQ-003 scans do not reach it"
        )
    for name, reason in CASCADE_SCAN_EXEMPT.items():
        path = REPO_ROOT / name
        assert path.exists(), f"CASCADE_SCAN_EXEMPT names {name}, not on disk"
        assert reason.strip(), f"{name} is exempt for no recorded reason"
        assert _imports_the_cascade(parse(path)), (
            f"{name} is exempt from the cascade scan but no longer imports "
            f"from agents/ or strategy/. Delete the exemption."
        )


def test_the_cascade_scope_drift_check_would_catch_an_unlisted_participant(
    tmp_path,
):
    """
    Negative control. Plants the exact 05-03 shape: a module in a package the
    cascade scan does not name, importing the roster.
    """
    planted = tmp_path / "newcomer.py"
    planted.write_text(
        "from agents.roster import spec_for\n"
        "def go():\n"
        "    return spec_for('cmo')\n",
        encoding="utf-8",
    )
    assert _imports_the_cascade(parse(planted))

    innocent = tmp_path / "unrelated.py"
    innocent.write_text("import json\nfrom db.client import log_event\n", "utf-8")
    assert not _imports_the_cascade(parse(innocent))


def _agents_keyword_offenders(tree: ast.Module) -> list[str]:
    offenders: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for keyword in node.keywords:
            if keyword.arg == "agents":
                offenders.append(call_name(node) or "<anonymous call>")
    return offenders


def _forbidden_sdk_offenders(
    tree: ast.Module, names: frozenset[str] = FORBIDDEN_SDK_NAMES
) -> list[str]:
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "claude_agent_sdk":
            for alias in node.names:
                if alias.name in names:
                    offenders.append(f"from claude_agent_sdk import {alias.name}")
        if isinstance(node, ast.Call):
            name = call_name(node)
            if name in names:
                offenders.append(f"{name}(...)")
    return offenders


def test_no_production_call_site_passes_the_subagent_keyword():
    offenders = {
        relative(path): found
        for path in production_files()
        if (found := _agents_keyword_offenders(parse(path)))
    }
    assert not offenders, (
        f"`agents=` is passed at these production call sites: {offenders}. That "
        f"is the SDK's subagent delegation mechanism: a parent agent decides, "
        f"turn by turn, whether to invoke a named subagent through the Agent "
        f"tool. CLAUDE.md's cost rule forbids exactly that for stages 3-5, "
        f"where cost would then scale with post volume x 15. The roster is "
        f"typed Python records invoked as bounded functions -- see "
        f"agents/roster.py. The offending FILE is named above so a hit outside "
        f"the cascade reads as what it is."
    )


def test_no_production_module_reaches_for_the_subagent_type():
    """
    WR-07. Scoped to every production file, derived from `PRODUCTION_PACKAGES`.

    The hand-maintained package list this replaced had already stopped covering
    `learning/` and had never covered `orchestrator/stages/strategy_stage.py`,
    which is where the cascade's stage bodies live.
    """
    offenders = {
        relative(path): found
        for path in production_files()
        if (found := _forbidden_sdk_offenders(parse(path), SUBAGENT_SDK_NAMES))
    }
    assert not offenders, (
        f"production modules name the SDK's subagent type: {offenders}"
    )


def test_only_the_named_chokepoint_reaches_an_sdk_transport():
    """
    The transport claim, with its ONE exemption named rather than scoped away.

    A package list that happened to exclude `orchestrator/` made this true by
    not looking. Looking everywhere and naming the one legal site makes the
    same claim checkable, and makes a SECOND transport call site red wherever
    somebody puts it.
    """
    offenders = {}
    for path in production_files():
        found = _forbidden_sdk_offenders(parse(path), TRANSPORT_SDK_NAMES)
        if found and relative(path) not in TRANSPORT_EXEMPT:
            offenders[relative(path)] = found
    assert not offenders, (
        f"production modules reach an SDK transport directly, bypassing the two "
        f"schema-validating seams: {offenders}. Every model call goes through "
        f"run_agent_stage or run_structured_call, which call "
        f"schema.model_validate() and cannot hand back an unvalidated object. "
        f"The only exempt module is {sorted(TRANSPORT_EXEMPT)}."
    )


def test_the_transport_exemption_is_not_stale():
    """
    An exemption that is no longer needed is a hole nobody is watching.

    Both directions, like `PRODUCTION_PACKAGES`: the exempt file must exist,
    and it must still actually name a transport. If the chokepoint moves, this
    goes red and somebody re-reads the exemption instead of inheriting it.
    """
    for name, reason in TRANSPORT_EXEMPT.items():
        path = REPO_ROOT / name
        assert path.exists(), f"TRANSPORT_EXEMPT names {name}, which is not on disk"
        assert reason.strip(), f"{name} is exempt for no recorded reason"
        assert _forbidden_sdk_offenders(parse(path), TRANSPORT_SDK_NAMES), (
            f"{name} is exempt from the transport scan but no longer uses a "
            f"transport. Delete the exemption -- an unused one is an unguarded "
            f"file that reads as a guarded one."
        )


def test_every_model_call_in_the_cascade_goes_through_a_schema_validating_seam():
    """
    `strategy/` may only reach a model through the two enumerable entrypoints.

    This is what makes REQ-011 structural rather than diligent. Both
    `run_agent_stage` and `run_structured_call` call `schema.model_validate()`
    internally and cannot return an object that failed it -- so if these are the
    only two doors, there is no path by which an unvalidated strategy reaches
    the `strategies` INSERT. A third door would not break any existing test; it
    would just quietly stop being true.
    """
    seen: set[str] = set()
    for path in sorted((REPO_ROOT / "strategy").rglob("*.py")):
        tree = parse(path)
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module == "orchestrator.agent_stage"
            for alias in node.names
        }
        seen |= imported & MODEL_ENTRYPOINTS

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = call_name(node)
            # A call whose name looks like a model driver must be one of the two.
            if name.startswith("run_") and "agent" in name and name not in (
                MODEL_ENTRYPOINTS | {"run_agent_stage_sync"}
            ):
                raise AssertionError(
                    f"{relative(path)} calls {name}(), which is not one of the "
                    f"schema-validating seams {sorted(MODEL_ENTRYPOINTS)}"
                )

    assert seen == MODEL_ENTRYPOINTS, (
        f"the cascade imports {sorted(seen)} from orchestrator.agent_stage. It "
        f"is supposed to use BOTH seams -- run_agent_stage for the CMO's "
        f"monthly session, run_structured_call for every bounded specialist. "
        f"If one has disappeared, either a call site moved off the chokepoint "
        f"or the phase's architecture changed without this test being told."
    )


def test_no_gated_tool_name_is_written_into_the_cascade():
    """
    No cascade string constant IS a gated tool name.

    Narrower than the allowlist scan above and complementary to it: that one
    checks the allowlists this codebase builds, this one checks that a cascade
    module does not carry a gated name as data waiting to be passed to one.

    This is the one scan here that CANNOT be widened to the whole tree, and the
    reason is worth stating: `publish/`, `tools/hooks/gates.py` and
    `db/spend_guard.py` carry those names as data because carrying them is
    their job. `cascade_files()` keeps the scope narrow;
    `test_the_cascade_scan_scope_covers_every_module_that_joins_the_cascade`
    keeps the narrow scope from going stale, which is the half WR-07 found
    missing.

    Only IDENTIFIER-SHAPED constants count, and the first draft of this test did
    not make that distinction -- it used `is_gated` directly, whose regex looks
    for the words anywhere in a string, and it flagged `agents/options.py` for
    the sentence explaining why publish is gated. That is the exact failure this
    file's own docstring warns about: the check flags the prose, and the obvious
    fix is to delete the explanation, which is precisely backwards. A sentence
    containing the word "publish" is not a tool name; `"publish_content_item"`
    is. `_scanner_would_catch` below keeps the narrowing from gutting the check.
    """
    offenders: dict[str, list[str]] = {}
    for path in cascade_files():
        named = [
            value
            for value in string_constants(parse(path))
            if _is_gated_tool_identifier(value)
        ]
        if named:
            offenders[relative(path)] = named
    assert not offenders, (
        f"cascade modules carry gated tool names as string data: {offenders}"
    )


#: A bare tool identifier: no whitespace, no punctuation a sentence would carry.
_TOOL_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")


def _is_gated_tool_identifier(value: str) -> bool:
    stripped = value.strip()
    return bool(_TOOL_IDENTIFIER_RE.match(stripped)) and is_gated(stripped)


def test_the_gated_name_scanner_still_catches_a_real_tool_name():
    """The narrowing above must not have turned the check into a no-op."""
    assert _is_gated_tool_identifier("publish_content_item")
    assert _is_gated_tool_identifier("spend_credits")
    assert _is_gated_tool_identifier("delete_publication")
    # And must not fire on prose that merely mentions the words.
    assert not _is_gated_tool_identifier(
        "publish, spend and delete are hook-gated and absent from every allowlist"
    )
    assert not _is_gated_tool_identifier("republished")


@pytest.mark.parametrize(
    "entry",
    [
        "Task",
        "task",
        "Agent",
        "Subagent",
        "Task(subagent_type:copywriter)",
    ],
)
def test_the_delegation_tool_cannot_be_allowlisted_by_any_caller(entry):
    """
    WR-07's second half. The prohibition the roster docstring claimed and the
    code did not have.

    `FORBIDDEN_ALLOWLIST_TOOLS` held only write-capable names and `is_gated`
    covers only publish/spend/delete, so `AgentSpec(extra_allowed=("Task",))`
    passed `_validate_extra` and allowlisted the subagent-launch tool under
    `permission_mode="dontAsk"` -- where an allowlisted tool is auto-approved
    and never reaches the permission callback. Model-decided, multi-turn
    control flow, silently permitted, in the phase whose entire shape is built
    around not having any.

    Both spellings, because the tool is `Task` in Claude Code and `Agent` in
    the Agent SDK, and the argument form because `_TOOL_NAME_RE` reads the base
    name off entries like `Read(config/*.py)`.
    """
    with pytest.raises(AllowlistViolation) as caught:
        build_agent_options(extra_allowed=[entry])
    message = str(caught.value)
    assert "DELEGATION" in message, (
        "the refusal must say WHICH rule was broken -- a caller told this is a "
        "write-capable tool goes looking for the wrong bug"
    )
    assert "cost rule" in message


def test_the_delegation_refusal_does_not_swallow_legitimate_read_tools():
    """
    The narrowing, controlled. A prohibition that also refuses `Read` would be
    removed by the next person who needed one.
    """
    options = build_agent_options(extra_allowed=["Read(strategy/*.py)", "Glob"])
    assert "Read(strategy/*.py)" in options.allowed_tools
    for name in READ_ONLY_TOOLS:
        assert name in options.allowed_tools


def test_every_roster_spec_survives_the_widened_allowlist_refusal():
    """
    The roster's own `extra_allowed` entries still validate.

    Widening `FORBIDDEN_ALLOWLIST_TOOLS` is exactly the change that could break
    a legitimate spec silently at import time, and `all_extra_allowed()` is
    empty today -- which is why this asserts the ROSTER rather than a literal:
    a spec added later inherits the check instead of discovering it in
    production.
    """
    from agents.roster import all_extra_allowed

    build_agent_options(extra_allowed=list(all_extra_allowed()))


def test_the_subagent_scanner_would_catch_a_planted_violation(tmp_path):
    """
    The scanner, scanned. A check that cannot fail proves nothing.

    Both halves are planted, because they are caught by different code paths and
    a scanner that had quietly lost one would still pass a single-shape probe.
    """
    planted = tmp_path / "rogue.py"
    planted.write_text(
        "from claude_agent_sdk import AgentDefinition\n"
        "def build():\n"
        "    return build_agent_options(agents={'copywriter': AgentDefinition()})\n",
        encoding="utf-8",
    )
    tree = parse(planted)
    assert _agents_keyword_offenders(tree) == ["build_agent_options"]
    assert "from claude_agent_sdk import AgentDefinition" in _forbidden_sdk_offenders(
        tree
    )


def test_the_production_package_list_covers_the_strategy_package():
    # Stated separately from the derived drift check so the failure message
    # names the package rather than a set difference.
    assert "strategy" in PRODUCTION_PACKAGES
    assert (REPO_ROOT / "strategy" / "__init__.py").exists()


def test_the_production_package_list_covers_the_community_package():
    """
    REQ-003's tripwire covers the Community Manager. Stated by name.

    The derived drift check would catch a missing entry too, but it reports a
    set difference; this reports the requirement. The distinction matters more
    here than anywhere else in this file: REQ-003 is the one exclusion written
    as an instruction to a FUTURE session, and the scan is what enforces it
    when nobody is reading the instruction.
    """
    assert "community" in PRODUCTION_PACKAGES
    assert (REPO_ROOT / "community" / "__init__.py").exists()
    scanned = {relative(p) for p in production_files()}
    assert "community/replies.py" in scanned


def test_the_engagement_scanner_catches_an_outbound_method_in_a_community_module(
    tmp_path,
):
    """
    Teeth, demonstrated in the shape a community module would actually take.

    `test_the_engagement_scanner_would_catch_a_planted_violation` above already
    proves the vocabulary. This proves the narrower and likelier thing: a module
    that looks like `community/replies.py`, does the permitted thing correctly,
    and grows ONE extra method. That is how this rule would actually be broken
    -- not by somebody writing `def spray_comments()`.

    The permitted names in the same source are as load-bearing as the forbidden
    ones. If the real package's own function names were flagged, the pressure to
    loosen the scanner would come from a legitimate feature, which is how a real
    guard gets weakened for a reason that sounds good.
    """
    sample = tmp_path / "replies_plus.py"
    sample.write_text(
        # Permitted -- the real package's surface, copied in shape.
        "def reply_to_comment_on_own_post(conn, *, publication_id, port): ...\n"
        "def _verify_own_post(conn, publication_id): ...\n"
        "def _build_reply_prompt(comment_body): ...\n"
        # Forbidden -- the three shapes REQ-003 names, plus the two spellings a
        # helper would most plausibly wear inside THIS package.
        "def like_recent_comments(channel_id): ...\n"
        "def follow_back(commenter_id): ...\n"
        "def post_comment_on_competitor(post_id, text): ...\n"
        "def send_message(user_id, text): ...\n"
        "def add_reaction(comment_id, emoji): ...\n"
        "class Inbox:\n"
        "    def auto_engage(self, feed): ...\n",
        encoding="utf-8",
    )
    flagged = {
        entry.split(":")[0]
        for entry in engagement_offenders(
            ast.parse(sample.read_text(encoding="utf-8"))
        )
    }
    assert flagged == {
        "like_recent_comments",
        "follow_back",
        "post_comment_on_competitor",
        "send_message",
        "add_reaction",
        "auto_engage",
    }, flagged


def test_the_real_community_package_is_clean_under_that_same_scanner():
    """
    The positive half, run over the REAL package rather than a synthetic one.

    Separate from the tree-wide scan above so a failure names the package this
    plan introduced instead of appearing as one more entry in a list.
    """
    offenders = []
    for path in sorted((REPO_ROOT / "community").rglob("*.py")):
        for hit in engagement_offenders(parse(path)):
            offenders.append(f"{relative(path)}:{hit}")
    assert not offenders, (
        "the Community Manager grew an outbound-engagement method: "
        + "; ".join(offenders)
    )
