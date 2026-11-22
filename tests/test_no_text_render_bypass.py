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
#:
#: `ops` joined on 2026-09-05 (T-03-25). It was listed as irrelevant below, and
#: it was not: `ops/install_ffmpeg._probe_version` launches `ffmpeg.exe
#: -version` and `ffprobe.exe -version`, and `generation.assembly.assemble`
#: reaches it through `require_toolchain()` before EVERY render. So the
#: constructed-environment scan below was reporting green on a package that
#: launched two unallowlisted children per video, and the list said so in a
#: comment nobody re-read. That is the failure mode an inclusion list has.
#:
#: `strategy` joined on 2026-10-27. It was excluded on the checkable ground that
#: nothing under it imported `generation`; `strategy/cross_promo.py` (b89437e,
#: 2026-10-21) now builds its promo images through `generation.grs_image_lane`,
#: and `test_a_phase_five_package_cannot_reach_a_renderer` turned red as it was
#: written to.
SCANNED_PACKAGES = ("generation", "ops", "orchestrator", "strategy")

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
        # A module DECLARING its own `--prompt` option (argparse's
        # `add_argument`) builds no hf.exe command line: that is a flag it
        # receives, not one it sends. `ops/audio_library.py`'s Soundza
        # `generate` subcommand (2026-11-22) is the case. Building a command
        # list with the flag in it is still caught.
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_argument"
            ):
                skip |= {id(a) for a in node.args}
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


def _subprocess_launches(tree: ast.AST) -> list[ast.Call]:
    """Every `subprocess.run` / `.Popen` / `.call` / `.check_*` Call node."""
    launchers = {"run", "Popen", "call", "check_call", "check_output"}
    found: list[ast.Call] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr in launchers
            and isinstance(func.value, ast.Name)
            and func.value.id == "subprocess"
        ):
            found.append(node)
    return found


#: Packages a human has looked at and accepted as launching child processes.
#:
#: NOT the scan's scope -- `packages_with_a_subprocess_launcher()` is, and it is
#: derived, so the environment scan below cannot under-cover the way
#: SCANNED_PACKAGES did. This tuple is the LEDGER: the drift test asserts the
#: derived set is a subset of it, so a package that grows its first subprocess
#: launcher turns red until somebody writes it down here and says why the child
#: is allowed to exist. `research` is on it because `worker_launch` spawns the
#: scraper worker -- REQ-013's own launcher, which has built its environment by
#: allowlist since Phase 4. `dashboard` is on it because `main.py` shells out to
#: the tailscale binary to report its bind IP -- a fixed argv that reads no
#: credential, and it builds its environment from `os_utility_env` (2026-09-12),
#: so the child inherits none of the SDK's tokens.
#: `maintenance` joined on 2026-10-27: the maintainer runs `git` to stage and
#: commit its own patches and `pytest` to prove them, and the pytest child runs
#: MODEL-WRITTEN test code -- the child in this tree with the strongest reason
#: never to hold the Agent SDK's tokens. Both build their environment by
#: allowlist (`ops.child_env.git_env`, `maintenance.proof._PYTEST_ALLOWED_ENV`).
ENV_SCANNED_PACKAGES = (
    "dashboard", "generation", "maintenance", "ops", "orchestrator", "research",
)


def _first_party_packages() -> set[str]:
    """Top-level directories in this repo that contain Python."""
    return {
        entry.name
        for entry in REPO_ROOT.iterdir()
        if entry.is_dir()
        and not entry.name.startswith(".")
        and any(entry.rglob("*.py"))
    }


def packages_with_a_subprocess_launcher() -> dict[str, list[str]]:
    """
    Every first-party package containing a `subprocess.<launcher>` call site.

    DERIVED, walked fresh on every run, because the alternative is what
    T-03-25 found: `ops/` launched `ffmpeg.exe` and `icacls` for two phases
    while an inclusion list two files away said it was irrelevant to this scan.
    A scanner that silently stops covering a package is worse than no scanner,
    because it reads as enforced.

    `tests/` is excluded: a test that shells something is exercising a launcher,
    not shipping one, and this repo's own fixtures run `icacls` to inspect an
    ACL.
    """
    found: dict[str, list[str]] = {}
    # `creatives/` is the operator's media drop box, not in git: its one .py is
    # a reference copy of the renderer, and the copy the pipeline runs is the
    # tracked root `grs_video_builder.py`, pinned by `tests/test_grs_cut.py`.
    for package in sorted(_first_party_packages() - {"tests", "creatives"}):
        for path in sorted((REPO_ROOT / package).rglob("*.py")):
            for call in _subprocess_launches(parse(path)):
                found.setdefault(package, []).append(
                    f"{relative(path)}:{call.lineno}"
                )
    return found


def env_scanned_files() -> list[pathlib.Path]:
    """Every file in every package that actually launches a child process."""
    files: list[pathlib.Path] = []
    for package in sorted(packages_with_a_subprocess_launcher()):
        files.extend(sorted((REPO_ROOT / package).rglob("*.py")))
    return files


def test_no_subprocess_call_inherits_the_parent_environment():
    """
    WR-06. Every child launched from this package gets a CONSTRUCTED environment.

    Omitting `env=` hands the child `os.environ` whole, and the parent here is
    the orchestrator -- the process running the Agent SDK, started by NSSM, so
    on the production machine its environment plausibly carries
    `ANTHROPIC_API_KEY` / `CLAUDE_CODE_OAUTH_TOKEN` and whatever else the
    service configuration contributes. Both children are third-party binaries,
    one of them vendored inside an npm tree that `higgsfield_cli`'s own
    docstring says "an npm operation can restructure".

    This is Phase 4's measured finding one package over: with a single launcher
    mutated to `env=None`, a child inherited live tokens including
    `CLAUDE_CODE_MESSAGING_TOKEN` and `MEDIA_DB_SECRET_ENTRY`. So the control is
    structural rather than a note: adding a subprocess call here without an
    `env=` turns this red.

    `env=` PRESENT is what is checked, not what it is set to -- the allowlists
    and the credential assertion live in `_hf_env` / `ffmpeg_env`, which have
    their own tests. An AST scan cannot evaluate a dict; it can prove nobody
    skipped the seam.

    SCOPE IS DERIVED, not `SCANNED_PACKAGES` (T-03-25). Whichever packages hold
    a launcher today are the packages scanned today, so this control cannot be
    outlived by a list -- which is exactly how `ops/install_ffmpeg.py:136` and
    `ops/secrets.py:168` stayed uncovered while this test was green.
    """
    scope = packages_with_a_subprocess_launcher()
    assert {"generation", "ops"} <= set(scope), (
        f"the derived scope no longer sees the packages this control was "
        f"written for; it found {sorted(scope)}. A scan that cannot find the "
        f"launchers is a scan that passes for the wrong reason."
    )

    violations: list[str] = []
    for path in env_scanned_files():
        for node in _subprocess_launches(parse(path)):
            if not any(kw.arg == "env" for kw in node.keywords):
                violations.append(f"{relative(path)}:{node.lineno}")
    assert not violations, (
        "these subprocess calls inherit os.environ from the orchestrator "
        "process, which holds the Agent SDK's credentials. Build the child's "
        "environment from an allowlist -- `higgsfield_cli._hf_env`, "
        "`ops.child_env.ffmpeg_env` and `ops.child_env.os_utility_env` are the "
        "ones that exist:\n  "
        + "\n  ".join(violations)
    )


def test_every_package_that_launches_a_child_is_written_down():
    """
    The coverage-drift check, and the half of T-03-25 that matters most.

    The scan above derives its own scope, so it cannot under-cover. What it
    CANNOT do is make anybody notice that a new package started launching child
    processes -- and "a package nobody decided about is spawning children with
    the orchestrator's credentials in reach" is the decision, not the `env=`.
    This is `test_audio_rights.py::test_the_scan_covers_every_package_that_can_build_a_payload`'s
    pattern: derive the fact from the tree, compare it against the written-down
    list, fail on the difference.

    Non-vacuity first. A derivation that finds nothing would satisfy every
    assertion after it.
    """
    scope = packages_with_a_subprocess_launcher()
    assert scope, (
        "no package in this repo appears to launch a subprocess, which is "
        "false -- the derivation is broken, and every check built on it is "
        "passing vacuously."
    )
    for package in ENV_SCANNED_PACKAGES:
        assert (REPO_ROOT / package).is_dir(), (
            f"{package!r} is written down as launching child processes but is "
            f"not on disk"
        )

    undeclared = {
        package: sites
        for package, sites in scope.items()
        if package not in ENV_SCANNED_PACKAGES
    }
    assert not undeclared, (
        f"package(s) {sorted(undeclared)} launch child processes and are not in "
        f"ENV_SCANNED_PACKAGES. Add them and say why the child is allowed to "
        f"exist -- an unallowlisted child of the orchestrator inherits the "
        f"Agent SDK's credentials (WR-06, measured). Call sites: "
        + "; ".join(
            f"{package}: {', '.join(sites)}" for package, sites in sorted(undeclared.items())
        )
    )


def test_the_coverage_drift_check_notices_a_new_launcher_package(tmp_path, monkeypatch):
    """
    Mutation-verified in the test itself. The check above is green today and
    would stay green if `packages_with_a_subprocess_launcher` quietly stopped
    walking the tree -- so plant a package that launches a child and assert the
    derivation finds it and the comparison rejects it.

    The plant is a REAL directory with a REAL `subprocess.run` in it, walked by
    the same code the production check uses. A stubbed return value would test
    the assertion and not the derivation, which is the half that broke.
    """
    import tests.test_no_text_render_bypass as module

    (tmp_path / "generation").mkdir()
    (tmp_path / "generation" / "a.py").write_text(
        "import subprocess\nsubprocess.run(['x'], env={})\n", encoding="utf-8"
    )
    (tmp_path / "newthing").mkdir()
    (tmp_path / "newthing" / "b.py").write_text(
        "import subprocess\nsubprocess.run(['x'])\n", encoding="utf-8"
    )
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    scope = module.packages_with_a_subprocess_launcher()
    assert "newthing" in scope, "the derivation missed a package that shells out"
    assert scope["newthing"] == ["newthing/b.py:2"]
    assert "newthing" not in module.ENV_SCANNED_PACKAGES

    # And the env scan itself sees the un-`env=`'d call in the new package,
    # rather than only the packages somebody remembered to list.
    unenvd = [
        f"{module.relative(path)}:{node.lineno}"
        for path in module.env_scanned_files()
        for node in module._subprocess_launches(module.parse(path))
        if not any(kw.arg == "env" for kw in node.keywords)
    ]
    assert unenvd == ["newthing/b.py:2"]


def test_the_env_scanner_finds_a_launcher_that_skips_it():
    """
    Non-vacuity. The test above also passes on a scanner that recognises no
    subprocess call at all, and that is the failure mode a structural control
    dies of quietly.
    """
    bad = ast.parse(
        "import subprocess\n"
        "def go():\n"
        "    return subprocess.run(['hf.exe'], capture_output=True)\n"
    )
    calls = _subprocess_launches(bad)
    assert len(calls) == 1
    assert not any(kw.arg == "env" for kw in calls[0].keywords)

    good = ast.parse(
        "import subprocess\n"
        "def go():\n"
        "    return subprocess.run(['hf.exe'], env=_hf_env())\n"
    )
    assert any(kw.arg == "env" for kw in _subprocess_launches(good)[0].keywords)


def test_both_constructed_environments_refuse_a_credential_marker(monkeypatch):
    """
    The half the AST cannot see: what the constructed environment CONTAINS.

    Both builders run the same `assert_no_publishing_token_in_env` REQ-013 uses
    on the scraper worker -- one marker list, so a credential family added for
    one child covers the other on the next run. Asserted through the real
    builders, because an allowlist that silently grew an entry is exactly the
    regression worth catching.
    """
    from research.identity import IdentityIsolationViolation

    from generation import assembly, higgsfield_cli

    # Planted, not hoped for. Asserting these are absent from a parent that
    # never had them is a test of nothing -- and "the CI box has no
    # ANTHROPIC_API_KEY" is precisely why the production-only leak survived.
    # These are the exact names Phase 4 measured a child inheriting.
    leaks = {
        "ANTHROPIC_API_KEY": "sk-ant-planted",
        "CLAUDE_CODE_OAUTH_TOKEN": "oauth-planted",
        "CLAUDE_CODE_MESSAGING_TOKEN": "msg-planted",
        "MEDIA_DB_SECRET_ENTRY": "entry-planted",
    }
    for name, value in leaks.items():
        monkeypatch.setenv(name, value)

    for builder in (higgsfield_cli._hf_env, assembly.ffmpeg_env):
        env = builder()
        for name, value in leaks.items():
            assert name not in env, f"{builder.__name__} passed {name} to the child"
            assert value not in env.values()

    # And the assertion is live, not decoration: force a marker into the
    # allowlist's source and the builder refuses rather than passing it on.
    monkeypatch.setattr(
        higgsfield_cli, "_HF_ALLOWED_ENV", ("SystemRoot", "ANTHROPIC_API_KEY")
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-a-real-key")
    with pytest.raises(IdentityIsolationViolation) as caught:
        higgsfield_cli._hf_env()
    assert "ANTHROPIC_API_KEY" in str(caught.value)
    assert "sk-ant-not-a-real-key" not in str(caught.value)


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
        # Phase 5's Community Manager (plan 05-04). Irrelevant on the same
        # CHECKABLE ground as `strategy` and `learning` below, and proved by the
        # same parametrized test: no module under `community/` imports
        # `generation`. What it produces is a `ReplyDraft` -- two fields, one of
        # them a boolean -- that goes to a text reply transport and to nothing
        # that renders.
        #
        # Revisit if a reply ever becomes an image or a video (a "reply with a
        # clip" feature is the obvious spelling). On that day `community` moves
        # into SCANNED_PACKAGES, and it would need to, because a reply's text
        # originates in a prompt containing a STRANGER'S words -- the shortest
        # untrusted-input-to-output path in this system.
        "community",
        "config",
        "connectors",
        "db",
        # Phase 5's learning-tier write paths (plan 05-03). Irrelevant on the
        # same CHECKABLE ground as `strategy` below, and proved by the same
        # parametrized test: no module under `learning/` imports `generation`,
        # so it cannot compose a generation prompt or hand text to a renderer
        # even by accident. What it writes is numbers and verdicts -- KPI JSON
        # Growth measured, a percentile, a composite score.
        #
        # Revisit if a learning module ever feeds a playbook string into
        # `build_generation_brief`. That is a plausible Phase 6 future -- "this
        # hook type outperforms" is exactly the sort of learned text somebody
        # would want in a brief -- and on that day `learning` moves into
        # SCANNED_PACKAGES.
        # Phase 7's read-only dashboard. Irrelevant to the RENDER tripwire on a
        # checkable ground: it renders HTML views of already-stored data and
        # composes no generation prompt -- it hands nothing to an image or video
        # model. Its one subprocess (tailscale, for its bind IP) is the ENV
        # tripwire's concern, not this one, and is ledgered in ENV_SCANNED_PACKAGES.
        "dashboard",
        "learning",
        "metrics",
        "notify",
        "publish",
        # Phase 8's synthetic-audience sandbox. Irrelevant to the RENDER tripwire:
        # it JUDGES an already-rendered image with a text-only persona panel (D-53)
        # and composes no generation prompt -- it hands text to no image or video
        # model. It is a critic of rendered content, never a producer of it.
        "sandbox",
        # Phase 4's research engine. Irrelevant to THIS tripwire on a specific
        # and checkable ground, not on a vibe: nothing in `research/` composes a
        # generation prompt or hands text to an image/video model. It ingests
        # third-party signal, computes over it, and renders a plain-text digest
        # for a human -- `tests/test_digest.py` proves by AST that the digest
        # path makes no model call at all.
        #
        # Revisit the moment that stops being true. 04-02's `research/tagging.py`
        # DOES make a `run_structured_call` -- it classifies scraped captions --
        # and it is still out of scope here for the reason this tripwire exists:
        # its output is a closed enum per layer that never reaches a renderer,
        # and it hands nothing to an image or video model. REQ-017's selector
        # self-heal (plan 04-04) is the same shape. A research module that ever
        # fed a scraped string into a RENDER would belong in SCANNED_PACKAGES,
        # not here.
        "research",
        "site",
        "tests",
        "tools",
        # Phase 4's scraper worker. Irrelevant on a checkable ground: it holds
        # no model key at all and `tests/test_worker_launch.py` proves by AST
        # that nothing under the package imports the Agent SDK, so it cannot
        # compose a generation prompt even by accident. It fetches bytes and
        # returns them; every model call in this system is orchestrator-side.
        #
        # Revisit if a browser driver ever hands scraped text to a renderer
        # inside the worker rather than returning it.
        "worker_scraper",
        # Operator-supplied brand material for the clickbid asset, not a
        # package: brand.yaml, a logo, a project brief, and one one-shot script
        # (`clickbid-brand-kit/build_logo.py`) that draws the logo lockup with
        # fontTools and cairosvg. Irrelevant on the same checkable ground this
        # tripwire uses elsewhere -- nothing in the repository imports it, and
        # it reaches no model: it reads a font and writes an SVG, so it cannot
        # compose a generation prompt even by accident.
        #
        # Revisit if anything under it is ever imported by the pipeline; at
        # that point it is a package and belongs in a scan, not in this list.
        "clickbid",
        # The maintainer (2026-09-23). Irrelevant on the same CHECKABLE ground
        # as `learning` and `community`, proved by the parametrized test below:
        # nothing under `maintenance/` imports `generation`. It diagnoses
        # health findings and writes CODE patches through `guard.py`, whose
        # denylist already covers `generation/compliance.py` and `qa_gates.py`;
        # it never composes a generation request.
        "maintenance",
        # The operator's media drop box (not in git). Its one .py is a reference
        # copy of the renderer; the one the pipeline runs is the tracked
        # `grs_video_builder.py` at the repo root. Nothing imports `creatives/`.
        # Same revisit rule as `clickbid` above.
        "creatives",
    }
    unaccounted = on_disk - set(SCANNED_PACKAGES) - irrelevant
    assert not unaccounted, (
        f"package(s) {sorted(unaccounted)} exist on disk and are neither "
        f"scanned by this tripwire nor listed as irrelevant to it. Decide "
        f"which, and say so here."
    )


@pytest.mark.parametrize("package", ["learning", "community", "maintenance"])
def test_a_phase_five_package_cannot_reach_a_renderer(package: str):
    """
    The checkable ground for excluding the Phase 5 packages from this
    tripwire. (`strategy` was the third until it began importing `generation`.)

    The exclusion notes above claim neither package can hand text to an image or
    video model. This is that claim as a test rather than as a comment, because
    a comment is not a control -- which is the argument the note two lines up
    makes about inclusion lists, applied to the exclusion beside it.

    Import graph, not call graph, deliberately: a module that cannot IMPORT
    `generation` cannot call anything in it, and that is checkable without
    reasoning about which functions reach a renderer.
    """
    offenders: dict[str, list[str]] = {}
    for path in sorted((REPO_ROOT / package).rglob("*.py")):
        reached = []
        for node in ast.walk(parse(path)):
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[
                0
            ] == "generation":
                reached.append(node.module or "")
            if isinstance(node, ast.Import):
                reached += [
                    a.name for a in node.names if a.name.split(".")[0] == "generation"
                ]
            if isinstance(node, ast.Call) and getattr(
                node.func, "id", getattr(node.func, "attr", "")
            ) == BUILDER:
                reached.append(f"{BUILDER}()")
        if reached:
            offenders[relative(path)] = reached

    assert not offenders, (
        f"`{package}/` now reaches the generation package: {offenders}. That "
        f"invalidates the exclusion in `test_the_scanned_package_list_has_not_"
        f"drifted` -- move {package!r} into SCANNED_PACKAGES and let this "
        f"tripwire cover it."
    )


@pytest.mark.parametrize("package", SCANNED_PACKAGES)
def test_each_scanned_package_actually_exists(package: str):
    assert (REPO_ROOT / package).is_dir(), (
        f"{package!r} is in SCANNED_PACKAGES but not on disk -- the scan is "
        f"quietly covering less than it says"
    )


# ---------------------------------------------------------------------------
# 5. No copy object's text ever becomes a generation prompt
# ---------------------------------------------------------------------------
#
# WHY THIS EXISTS ON TOP OF EVERYTHING ABOVE
# -------------------------------------------
# Section 1 proves `build_generation_brief` is the ONLY prompt constructor.
# `generation/briefs.py` proves that constructor refuses text-render PHRASINGS.
# Neither proves the thing that actually matters once a copywriter exists: that
# no caption, headline or CTA is ever handed to the choke point AS the scene
# prompt.
#
# `_TEXT_RENDER_MARKERS` is a fixed literal deny-list. A headline reading
# "Deal yourself in this Sunday" contains not one of its phrases, so passing it
# as `scene_prompt` sails through the builder, reaches the image model as a
# scene description, and gets rendered as lettering -- precisely the outcome
# REQ-025 exists to prevent, arrived at by a route the deny-list cannot see.
# One control gates PHRASING; this one gates DATA FLOW. REQ-025 needs both, and
# until plan 03-04 there was no copy object for the second one to be about.

from generation.copy import CopySet  # noqa: E402  (section-local by design)

#: Attribute/key names that carry human-readable copy.
#:
#: DERIVED from the schema, not typed out. A fixed literal list would be the
#: same mistake one layer up: it would silently stop covering a field somebody
#: adds to `CopySet` next quarter, and the gap would be invisible. The extras
#: are names for the same content used elsewhere in the tree
#: (`content_variants.caption_text`) plus the synonyms a future call site would
#: plausibly reach for.
COPY_FIELD_NAMES = frozenset(CopySet.model_fields) | {
    "caption_text",
    "headline",
    "body",
    "copy_text",
    "cta_text",
}

#: Local names that ARE a copy object rather than one of its fields.
COPY_OBJECT_NAMES = frozenset({"copy", "copyset", "copy_set", "copyobj", "copy_obj"})

#: `build_generation_brief(job_type, scene_prompt, **params)`
SCENE_PROMPT_PARAM = "scene_prompt"
SCENE_PROMPT_POSITION = 1


def _scene_prompt_arg(node: ast.Call):
    """The node passed as `scene_prompt`, positionally or by keyword."""
    for kw in node.keywords:
        if kw.arg == SCENE_PROMPT_PARAM:
            return kw.value
    if len(node.args) > SCENE_PROMPT_POSITION:
        return node.args[SCENE_PROMPT_POSITION]
    return None


def _describe_copy_source(node, tainted: set[str]) -> str | None:
    """
    Name the reason `node` is copy text, or None if it is not.

    Several shapes, because there are several ways to spell one mistake:
    `copy.caption`, `copy["caption"]`, a bare `headline` local, a name assigned
    from any of those earlier in the same scope, and the same smuggled inside an
    f-string alongside a legitimate scene description.
    """
    if isinstance(node, ast.Attribute):
        if node.attr in COPY_FIELD_NAMES:
            return f"attribute .{node.attr}"
        base = node.value
        if isinstance(base, ast.Name) and base.id.lower() in COPY_OBJECT_NAMES:
            return f"attribute .{node.attr} on copy object {base.id!r}"
        if isinstance(base, ast.Name) and base.id in tainted:
            return f"attribute .{node.attr} on CopySet-valued {base.id!r}"
    if isinstance(node, ast.Subscript):
        key = node.slice
        if (
            isinstance(key, ast.Constant)
            and isinstance(key.value, str)
            and key.value in COPY_FIELD_NAMES
        ):
            return f"subscript [{key.value!r}]"
    if isinstance(node, ast.Name):
        if node.id in COPY_FIELD_NAMES:
            return f"local named {node.id!r}"
        if node.id in tainted:
            return f"local {node.id!r} bound from copy text"
    if isinstance(node, ast.JoinedStr):
        for value in node.values:
            if isinstance(value, ast.FormattedValue):
                inner = _describe_copy_source(value.value, tainted)
                if inner:
                    return f"f-string interpolating {inner}"
    return None


def _tainted_names(scope) -> set[str]:
    """
    Names in this scope holding copy text or a copy object.

    Two settling passes, deliberately shallow. It catches the realistic accident
    -- `prompt = copy.caption` two lines above the call -- without pretending to
    be a dataflow analysis. What it cannot follow, a reviewer has to; the
    direct-shape checks cover every spelling that needs no hop at all.
    """
    tainted: set[str] = set()
    for _ in range(2):
        for node in ast.walk(scope):
            if not isinstance(node, ast.Assign):
                continue
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if not targets:
                continue
            if (
                isinstance(node.value, ast.Call)
                and _call_name(node.value) == "generate_copy"
            ):
                tainted.update(targets)
            elif _describe_copy_source(node.value, tainted):
                tainted.update(targets)
    return tainted


def find_copy_into_scene_prompt(tree, label: str) -> list[str]:
    """
    Every place a copy field reaches `build_generation_brief`'s scene prompt.

    Split out from the test so the checker can be exercised against a KNOWN
    violation. An AST tripwire that has never been shown catching anything is a
    tripwire nobody has tested -- and this project has already caught five
    vacuous tests by asking that question.
    """
    violations: list[str] = []
    scopes = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module))
    ]
    # A call inside a function is walked twice -- once from the Module scope and
    # once from the function's own -- so one violation would be reported twice.
    # Reported findings are what a person reads under pressure; a duplicated
    # line invites the reading "there are two problems here".
    seen: set[int] = set()
    for scope in scopes:
        tainted = _tainted_names(scope)
        for node in ast.walk(scope):
            if not (isinstance(node, ast.Call) and _call_name(node) == BUILDER):
                continue
            if id(node) in seen:
                continue
            arg = _scene_prompt_arg(node)
            if arg is None:
                continue
            reason = _describe_copy_source(arg, tainted)
            if reason:
                seen.add(id(node))
                violations.append(f"{label}:{node.lineno} {BUILDER}(... {reason} ...)")
    return violations


def test_no_copy_field_is_ever_passed_as_a_generation_scene_prompt():
    """REQ-025's data-flow half. Section header says why the deny-list cannot."""
    violations: list[str] = []
    for path in scanned_files():
        violations.extend(find_copy_into_scene_prompt(parse(path), relative(path)))

    assert not violations, (
        "REQ-025: text reaches pixels EXCLUSIVELY through Pillow compositing. A "
        "CopySet field passed as a scene prompt asks the image model to draw the "
        "words, in wording the text-render deny-list cannot recognise. Offending "
        "call sites:\n  " + "\n  ".join(violations)
    )


@pytest.mark.parametrize(
    "snippet",
    [
        "def f(copy_set):\n"
        "    return build_generation_brief('t2i', copy_set.caption)\n",
        "def f(c):\n    return build_generation_brief('t2i', c.hook)\n",
        "def f(c):\n    return build_generation_brief('t2i', scene_prompt=c.cta)\n",
        "def f(headline):\n    return build_generation_brief('t2i', headline)\n",
        "def f(d):\n    return build_generation_brief('t2i', d['caption_text'])\n",
        "def f(c):\n    p = c.caption\n    return build_generation_brief('t2i', p)\n",
        "def f(conn):\n"
        "    cs = generate_copy(conn)\n"
        "    return build_generation_brief('t2i', cs.whatever)\n",
        "def f(c):\n"
        "    return build_generation_brief('t2i', f'a card table, {c.caption}')\n",
    ],
)
def test_the_dataflow_checker_actually_catches_a_violation(snippet):
    """
    Non-vacuity, built in rather than asserted in a summary.

    The test above passes on a tree containing no violation AND on a checker
    that cannot see one. Only this tells those apart -- and enumerating the
    spellings means a checker narrowed to just `.caption` fails here instead of
    passing quietly.
    """
    found = find_copy_into_scene_prompt(ast.parse(snippet), "<synthetic>")
    assert found, f"the checker missed a real violation:\n{snippet}"


@pytest.mark.parametrize(
    "snippet",
    [
        "def f(job_type, scene_prompt, **p):\n"
        "    return build_generation_brief(job_type, scene_prompt, **p)\n",
        "def f():\n"
        "    scene = 'an autumn card table still life, no people'\n"
        "    return build_generation_brief('t2i', scene)\n",
    ],
)
def test_the_dataflow_checker_does_not_cry_wolf(snippet):
    """
    The other direction, and it matters as much. A checker that flags the
    legitimate call site gets suppressed, and a suppressed control is worse than
    an absent one because it reads as covered -- the argument
    `generation/briefs.py` already makes about false refusals in its deny-list.
    """
    assert find_copy_into_scene_prompt(ast.parse(snippet), "<synthetic>") == []


def test_the_forbidden_field_list_tracks_the_schema():
    """
    Derived, not typed out. A field added to `CopySet` is covered on the next
    run with no edit here -- which is the whole difference between this list and
    the fixed marker list it exists to compensate for.
    """
    for field in CopySet.model_fields:
        assert field in COPY_FIELD_NAMES
