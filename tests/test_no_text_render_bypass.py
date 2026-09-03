"""
A permanent structural tripwire: `build_generation_brief` is the ONLY prompt
constructor, and nothing reaches `hf.exe` except by the vendored absolute path.

Why this file exists at all
----------------------------
`generation/briefs.py` refuses text-render instructions. That refusal is worth
exactly as much as the guarantee that every prompt goes through it -- and that
guarantee cannot be tested by calling the function. It is a property of the
whole tree, of the kind that decays silently: somebody adds a second module
that builds an `args` list with `--prompt` in it, and no existing test turns
red. This file is what turns red.

Why AST and not grep
---------------------
`generation/briefs.py`'s own docstring discusses building prompts, so it
contains every string a text scan would look for. A grep flags the file that
implements the rule, and the obvious fix is to delete the explanation, which is
exactly backwards. Parsing to an AST and inspecting real Call nodes and real
string constants -- docstrings excluded -- means prose about the rule is free
while a violation of it is caught.

This is `tests/test_permission_discipline.py`'s method, deliberately. HANDOFF's
standing lesson is "never a substring search over a region you did not
delimit"; the AST delimits it.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from config import settings

REPO_ROOT = settings.REPO_ROOT

#: Packages that may legitimately reach a generation port. An INCLUSION list,
#: and the drift check at the bottom is what stops it from quietly covering
#: less than it claims -- the exact failure `test_permission_discipline.py`
#: records happening when `publish/` was added to the tree and to no list.
SCANNED_PACKAGES = ("generation", "orchestrator")

#: The single sanctioned prompt constructor.
BUILDER = "build_generation_brief"

#: Keyword and CLI-flag spellings of the prompt argument.
PROMPT_KEYWORD = "prompt"
PROMPT_FLAG = "--prompt"


def scanned_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for package in SCANNED_PACKAGES:
        files.extend(sorted((REPO_ROOT / package).rglob("*.py")))
    assert files, "the scan found no files -- the scan itself is broken"
    return files


def parse(path: pathlib.Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def relative(path: pathlib.Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _docstring_ids(tree: ast.AST) -> set[int]:
    """Identity of every docstring constant, so prose is never a violation."""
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


def _call_name(node: ast.Call) -> str:
    """`f(...)` -> "f"; `mod.f(...)` -> "f". The bare name is what we match."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


# ---------------------------------------------------------------------------
# 1. Nothing constructs a submit request except through the builder
# ---------------------------------------------------------------------------


def test_submit_is_only_ever_called_with_a_brief_built_by_the_builder():
    """
    Every `.submit(x)` in scope passes a name, and that name is a brief.

    The check is on the ARGUMENT, not on proximity: a call site that passes a
    dict literal, or a dict built inline with a `prompt` key, is a second
    prompt constructor wearing a different hat, and it is exactly what REQ-025
    forbids. Passing a variable is required, and the variable must trace to a
    `build_generation_brief` call in the same function.
    """
    violations: list[str] = []

    for path in scanned_files():
        tree = parse(path)
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            # Names bound from a build_generation_brief(...) call in this scope.
            brief_names: set[str] = set()
            for node in ast.walk(func):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                    if _call_name(node.value) == BUILDER:
                        for target in node.targets:
                            if isinstance(target, ast.Name):
                                brief_names.add(target.id)

            for node in ast.walk(func):
                if not (isinstance(node, ast.Call) and _call_name(node) == "submit"):
                    continue
                if not node.args:
                    continue  # `self.submit()` with no request is not a prompt
                arg = node.args[0]
                if isinstance(arg, ast.Dict):
                    violations.append(
                        f"{relative(path)}:{node.lineno} submit() is handed a "
                        f"dict literal -- a second prompt constructor"
                    )
                elif isinstance(arg, ast.Name) and arg.id not in brief_names:
                    # Allowed only where the name IS the port's own parameter,
                    # i.e. the adapter forwarding what it was given.
                    params = {a.arg for a in func.args.args}
                    if arg.id not in params:
                        violations.append(
                            f"{relative(path)}:{node.lineno} submit({arg.id}) -- "
                            f"{arg.id!r} does not come from {BUILDER}() in this "
                            f"scope and is not a parameter of {func.name}()"
                        )

    assert not violations, (
        "REQ-025: every Higgsfield prompt must be constructed by "
        f"{BUILDER}(), which is the only place the text-render deny-list is "
        "checked. Offending call sites:\n  " + "\n  ".join(violations)
    )


def test_the_prompt_flag_appears_in_exactly_one_module():
    """
    `"--prompt"` as a real string constant lives only in the adapter.

    A second module assembling `[..., "--prompt", something]` would reach
    hf.exe without passing the builder, and no test above would see it because
    it would never call `.submit()` at all.
    """
    sites: set[str] = set()
    for path in scanned_files():
        tree = parse(path)
        skip = _docstring_ids(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value == PROMPT_FLAG
                and id(node) not in skip
            ):
                sites.add(relative(path))

    assert sites == {"generation/higgsfield_cli.py"}, (
        f"the {PROMPT_FLAG!r} CLI flag must be built in exactly one module, "
        f"which is the module that also calls the credential watch. Found: "
        f"{sorted(sites)}"
    )


def test_the_builder_is_defined_exactly_once():
    """One deny-list, one choke point. A second definition is a second policy."""
    definitions = [
        f"{relative(path)}:{node.lineno}"
        for path in scanned_files()
        for node in ast.walk(parse(path))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == BUILDER
    ]
    assert definitions == ["generation/briefs.py:0"] or len(definitions) == 1, (
        f"{BUILDER} is defined {len(definitions)} times: {definitions}"
    )


# ---------------------------------------------------------------------------
# 2. The binary is reached by absolute path, never by PATH resolution
# ---------------------------------------------------------------------------


def test_nothing_invokes_the_bare_higgsfield_command():
    """
    RESEARCH Pitfall 1, as a permanent control rather than a note.

    `npm i -g` puts its shims in %APPDATA%\\npm, which npm adds to the USER
    PATH. The service runs as LocalSystem and inherits the MACHINE PATH, which
    does not contain that directory -- so a bare `higgsfield` (or the `.cmd`
    shim) works every single time a developer tries it and raises
    FileNotFoundError the first time the scheduler does. That asymmetry is why
    this needs a test and not a code review.
    """
    forbidden = {"higgsfield", "higgsfield.cmd", "hf", "hf.cmd", "hf.exe"}
    launchers = {"run", "Popen", "call", "check_call", "check_output"}
    violations: list[str] = []

    # ARGV POSITION ZERO ONLY, not "the string appears somewhere".
    #
    # The first draft of this test scanned every string constant and flagged
    # two innocent lines: `PROVIDER = "higgsfield"` (the value written to
    # cost_ledger.provider) and the `.config / "higgsfield"` path segment.
    # Both are the word used correctly. The rule is about what gets EXECUTED,
    # so the test has to look at the command position -- which is exactly
    # HANDOFF's standing lesson about never searching a region you did not
    # delimit. The AST delimits it.
    for path in scanned_files():
        tree = parse(path)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _call_name(node) in launchers):
                continue
            if not node.args:
                continue
            argv = node.args[0]
            head = None
            if isinstance(argv, (ast.List, ast.Tuple)) and argv.elts:
                head = argv.elts[0]
            elif isinstance(argv, ast.Constant):
                head = argv  # a bare string command
            if (
                isinstance(head, ast.Constant)
                and isinstance(head.value, str)
                and head.value.strip().lower() in forbidden
            ):
                violations.append(f"{relative(path)}:{node.lineno} {head.value!r}")

    assert not violations, (
        "the Higgsfield binary must be invoked by its absolute vendored path "
        "(generation/higgsfield_cli.HF_EXE), never by a name PATH has to "
        "resolve:\n  " + "\n  ".join(violations)
    )


def test_no_subprocess_call_uses_a_shell():
    """
    Prompt text is operator- and agent-authored and lands in argv.

    With a shell in the path, prompt content becomes executable. `shell=False`
    is subprocess's default, so this catches an explicit `shell=True` rather
    than requiring one to be written everywhere.
    """
    violations: list[str] = []
    for path in scanned_files():
        for node in ast.walk(parse(path)):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if (
                    kw.arg == "shell"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                ):
                    violations.append(f"{relative(path)}:{node.lineno}")
    assert not violations, (
        "shell=True makes prompt text executable: " + ", ".join(violations)
    )


# ---------------------------------------------------------------------------
# 3. No hardcoded credit table (the T-03-04 prohibition)
# ---------------------------------------------------------------------------


def test_pricing_never_comes_from_a_literal_credit_table():
    """
    The live `generate cost` dry-run is the only authority on price.

    RESEARCH measured Kling 3.0's real cost varying with mode/sound/duration in
    ways the published table does not capture. A ledger priced from a stale
    table under-counts, which makes REQ-009's breaker trip LATE -- the one
    direction that costs real money.

    The check is narrow on purpose: a module-level mapping whose keys look like
    job-type slugs and whose values are numbers. That is what a credit table
    IS, and it is specific enough not to flag every dict in the package.
    """
    violations: list[str] = []
    for path in scanned_files():
        tree = parse(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict):
                continue
            keys = [
                k.value
                for k in node.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            ]
            values_numeric = node.values and all(
                isinstance(v, ast.Constant) and isinstance(v.value, (int, float))
                for v in node.values
            )
            looks_like_job_types = keys and all(
                ("2image" in k or "2video" in k or k.startswith(("kling", "nano", "seedream")))
                for k in keys
            )
            if values_numeric and looks_like_job_types:
                violations.append(f"{relative(path)}:{node.lineno}")

    assert not violations, (
        "a hardcoded job-type -> credits mapping was found. Price from the "
        "live `generate cost` dry-run: " + ", ".join(violations)
    )


# ---------------------------------------------------------------------------
# 4. The scan covers what it claims to cover
# ---------------------------------------------------------------------------


def test_the_scanned_package_list_has_not_drifted():
    """
    An inclusion list stops covering a package somebody adds and forgets.

    This is the mirror-image of the exclusion-list problem and it has already
    bitten this repo once, when `publish/` joined the tree and no scan list.
    A comment is not a control; this is.
    """
    on_disk = {
        entry.name
        for entry in REPO_ROOT.iterdir()
        if entry.is_dir()
        and not entry.name.startswith(".")
        and any(entry.rglob("*.py"))
    }
    # Packages that legitimately never touch generation. Named, so "excluded on
    # purpose" is distinguishable from "nobody noticed".
    irrelevant = {
        "agents",
        "backups",
        "config",
        "connectors",
        "db",
        "metrics",
        "notify",
        "ops",
        "publish",
        "site",
        "tests",
        "tools",
    }
    unaccounted = on_disk - set(SCANNED_PACKAGES) - irrelevant
    assert not unaccounted, (
        f"package(s) {sorted(unaccounted)} exist on disk and are neither "
        f"scanned by this tripwire nor listed as irrelevant to it. Decide "
        f"which, and say so here."
    )


@pytest.mark.parametrize("package", SCANNED_PACKAGES)
def test_each_scanned_package_actually_exists(package: str):
    assert (REPO_ROOT / package).is_dir(), (
        f"{package!r} is in SCANNED_PACKAGES but not on disk -- the scan is "
        f"quietly covering less than it says"
    )
