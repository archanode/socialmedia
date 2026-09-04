"""
T-04-11: the nodriver import landmine, and the durability of its repair.

SPIKE-003 measured the defect on this machine (2026-09-02): `nodriver` 0.50.3
installs clean and then fails to import on Python 3.14 with

    SyntaxError: Non-UTF-8 code starting with '\\xb1' on line 1345, but no
    encoding declared

because `nodriver/cdp/network.py` carries a raw 0xB1 byte in a generated comment
and no PEP 263 declaration. A one-line declaration fixes it.

Why this file is longer than a one-line fix deserves
----------------------------------------------------
CLAUDE.md states the governing rule directly: **a patch that silently stops
applying is worse than the crash it fixes, because the crash is loud.** A hand
edit inside `.venv` does not survive `pip install -r requirements.txt`, and the
place it stops surviving is an unattended 3am scheduled run.

So the tests below are not "does the patch work once". They are:

* a REINSTALL SIMULATION that strips the declaration off the *actually
  installed* file, proves a fresh interpreter then fails to import, calls the
  repair, and proves a fresh interpreter now succeeds -- every import check in
  its own subprocess, because a warm module cache in this process would fake a
  pass in both directions;
* a LOUD-FAILURE test, so a repair that writes cleanly but leaves nodriver
  unimportable raises instead of returning success;
* an AST TRIPWIRE, so no module in the tree imports nodriver at file scope --
  a top-level import would crash before the repair could ever run.
"""

from __future__ import annotations

import ast
import os
import pathlib
import stat
import subprocess
import sys

import pytest

from config import settings
from worker_scraper.nodriver_patch import (
    ENCODING_DECLARATION,
    NodriverPatchFailed,
    ensure_nodriver_importable,
    has_encoding_declaration,
    is_defective,
    locate_nodriver_package,
)

REPO_ROOT = settings.REPO_ROOT

# The exact byte SPIKE-003 measured, in the exact shape it appears upstream: a
# generated comment containing a plus-minus sign written as latin-1.
DEFECTIVE_LINE = b"#: JSON (\xb1Inf).\n"

_CHILD_TIMEOUT_S = 120


def _child(code: str) -> subprocess.CompletedProcess[str]:
    """Run `code` in a FRESH interpreter -- no module cache from this process."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(  # noqa: S603 - absolute interpreter, shell=False
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(REPO_ROOT),
        env=env,
        shell=False,
        timeout=_CHILD_TIMEOUT_S,
    )


def _strip_declaration(raw: bytes) -> bytes:
    """The exact inverse of the repair, for simulating a clean reinstall."""
    assert raw.startswith(ENCODING_DECLARATION), (
        "expected the installed file to carry the repair's own declaration; "
        "got: " + repr(raw[:60])
    )
    return raw[len(ENCODING_DECLARATION) :]


def _defective_installed_files() -> list[pathlib.Path]:
    """
    The installed nodriver files this repair is responsible for.

    Identified by the property that makes them defective in the first place --
    bytes that are not valid UTF-8 -- rather than by a hardcoded filename, so
    the test tracks the same thing the production detector tracks.
    """
    root = locate_nodriver_package()
    found = []
    for path in sorted(root.rglob("*.py")):
        raw = path.read_bytes()
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError:
            found.append(path)
    return found


# ---------------------------------------------------------------------------
# 1. Reinstall survival -- the reason this module exists
# ---------------------------------------------------------------------------


def test_a_simulated_clean_reinstall_is_repaired_and_then_imports():
    """
    THE test. Strip the declaration off the installed file (which is exactly
    what `pip install -r requirements.txt` does to a hand patch), and assert:

      1. a fresh interpreter importing nodriver FAILS with the measured error;
      2. after `ensure_nodriver_importable()`, a fresh interpreter SUCCEEDS.

    Step 1 is not decoration. Without it the test would pass just as happily
    against a repair that had quietly become a no-op, because nodriver would
    already have been importable -- which is the precise way a monkeypatch
    stops applying without anybody noticing.
    """
    # Reach the steady state a worker start produces, whatever the venv looked
    # like when this test began -- a freshly pip-installed nodriver is NOT
    # repaired yet, and the simulation below has to strip something real.
    ensure_nodriver_importable()

    targets = _defective_installed_files()
    assert targets, (
        "no non-UTF-8 file found in the installed nodriver package -- either "
        "upstream fixed the defect (delete this whole module and the patch) or "
        "the package is not installed"
    )

    originals = {path: path.read_bytes() for path in targets}
    try:
        for path, raw in originals.items():
            path.write_bytes(_strip_declaration(raw))

        broken = _child("import nodriver")
        assert broken.returncode != 0, (
            "with the encoding declaration stripped, importing nodriver should "
            f"have failed; it exited 0. stdout={broken.stdout!r}"
        )
        assert "SyntaxError" in broken.stderr and "Non-UTF-8" in broken.stderr, (
            "the failure is not the one this patch repairs: " + broken.stderr[-600:]
        )

        repaired = _child(
            "from worker_scraper.nodriver_patch import ensure_nodriver_importable\n"
            "result = ensure_nodriver_importable()\n"
            "import nodriver\n"
            "print('IMPORT_OK', len(result.repaired))\n"
        )
        assert repaired.returncode == 0, (
            "the repair did not restore importability: " + repaired.stderr[-1200:]
        )
        assert "IMPORT_OK" in repaired.stdout
        assert repaired.stdout.split()[1] != "0", (
            "the repair reported zero files repaired while the declaration was "
            "stripped -- it is not detecting the defect it exists for"
        )
    finally:
        for path, raw in originals.items():
            path.write_bytes(raw)


def test_the_default_verification_really_imports_nodriver():
    """
    The fixture-backed tests below inject a `verify` probe. This one proves the
    PRODUCTION default is a real import and not a stub, in a fresh interpreter
    where nodriver was demonstrably absent from sys.modules beforehand.
    """
    child = _child(
        "import sys\n"
        "assert 'nodriver' not in sys.modules\n"
        "from worker_scraper.nodriver_patch import ensure_nodriver_importable\n"
        "ensure_nodriver_importable()\n"
        "print('IMPORTED', 'nodriver' in sys.modules)\n"
    )
    assert child.returncode == 0, child.stderr[-800:]
    assert "IMPORTED True" in child.stdout


# ---------------------------------------------------------------------------
# 2. Idempotency
# ---------------------------------------------------------------------------


def test_running_the_repair_twice_leaves_exactly_one_declaration(tmp_path):
    root = tmp_path / "nodriver"
    (root / "cdp").mkdir(parents=True)
    target = root / "cdp" / "network.py"
    target.write_bytes(b"# generated\n" + DEFECTIVE_LINE)

    first = ensure_nodriver_importable(package_root=root, verify=lambda: None)
    after_first = target.read_bytes()
    second = ensure_nodriver_importable(package_root=root, verify=lambda: None)
    after_second = target.read_bytes()

    assert first.repaired == (target,)
    assert second.repaired == (), "the second pass repaired an already-repaired file"
    assert after_first == after_second
    assert after_second.count(ENCODING_DECLARATION) == 1


def test_a_file_that_already_declares_its_encoding_is_left_alone(tmp_path):
    """
    Upstream may fix this itself, or ship a different declaration than ours.
    Either way the file is not defective and must not be touched.
    """
    root = tmp_path / "nodriver"
    root.mkdir()
    target = root / "network.py"
    target.write_bytes(b"# -*- coding: cp1252 -*-\n" + DEFECTIVE_LINE)
    before = target.read_bytes()

    result = ensure_nodriver_importable(package_root=root, verify=lambda: None)

    assert result.repaired == ()
    assert target.read_bytes() == before


def test_a_clean_utf8_file_is_a_no_op_that_still_verifies(tmp_path):
    root = tmp_path / "nodriver"
    root.mkdir()
    (root / "__init__.py").write_bytes(b"# plain ascii\nX = 1\n")
    calls: list[int] = []

    result = ensure_nodriver_importable(
        package_root=root, verify=lambda: calls.append(1)
    )

    assert result.repaired == ()
    assert calls == [1], (
        "verification was skipped because nothing needed repairing -- but "
        "'nothing to repair' and 'nodriver imports' are different claims"
    )


# ---------------------------------------------------------------------------
# 3. Loud failure -- never a silent success
# ---------------------------------------------------------------------------


def test_a_verification_failure_raises_even_when_the_write_succeeded():
    """
    Mutation target (a). The repair can write a perfectly good declaration and
    nodriver can still not import -- a second defective file upstream, a broken
    dependency, a half-deleted package. The function must never return success
    on the strength of having written some bytes.
    """
    def exploding_verify() -> None:
        raise ImportError("nodriver still broken")

    with pytest.raises(NodriverPatchFailed) as excinfo:
        ensure_nodriver_importable(verify=exploding_verify)

    assert "verif" in str(excinfo.value).lower()
    assert isinstance(excinfo.value.__cause__, ImportError)


def test_a_missing_package_root_fails_loudly(tmp_path):
    with pytest.raises(NodriverPatchFailed) as excinfo:
        ensure_nodriver_importable(
            package_root=tmp_path / "not-installed", verify=lambda: None
        )
    assert "not-installed" in str(excinfo.value)


@pytest.mark.skipif(
    os.name != "nt" and os.geteuid() == 0,  # type: ignore[attr-defined]
    reason="root ignores the read-only bit, so the write would succeed",
)
def test_an_unwritable_target_fails_loudly_naming_the_file(tmp_path):
    root = tmp_path / "nodriver"
    root.mkdir()
    target = root / "network.py"
    target.write_bytes(DEFECTIVE_LINE)
    os.chmod(target, stat.S_IREAD)
    try:
        with pytest.raises(NodriverPatchFailed) as excinfo:
            ensure_nodriver_importable(package_root=root, verify=lambda: None)
        assert "network.py" in str(excinfo.value)
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)


# ---------------------------------------------------------------------------
# 4. Detection is content-based, not line-number-based
# ---------------------------------------------------------------------------


def test_the_defect_is_detected_wherever_the_byte_sits(tmp_path):
    """
    SPIKE-003 measured the byte at line 1345. Pinning that number would make
    the repair stop applying the moment upstream regenerates the file one line
    longer -- silently, which is the failure mode this whole module guards.
    """
    for line_number in (1, 2, 500):
        raw = b"# filler\n" * (line_number - 1) + DEFECTIVE_LINE
        assert is_defective(raw), f"defect at line {line_number} went undetected"


def test_prose_about_the_defect_is_not_mistaken_for_the_defect():
    """
    Negative control. A file that merely TALKS about 0xB1 decodes as UTF-8 and
    must not be rewritten -- this file is itself such a file.
    """
    raw = pathlib.Path(__file__).read_bytes()
    assert b"\\xb1" in raw
    assert not is_defective(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"# -*- coding: latin-1 -*-\n", True),
        (b"#!/usr/bin/env python\n# -*- coding: latin-1 -*-\n", True),
        (b"# coding=utf-8\n", True),
        (b"# nothing\n# -*- coding: latin-1 -*-\n", True),
        (b"# a\n# b\n# -*- coding: latin-1 -*-\n", False),
        (b"x = 1\n", False),
    ],
)
def test_pep263_declaration_detection(raw: bytes, expected: bool):
    """A declaration is only honoured by CPython on line 1 or 2."""
    assert has_encoding_declaration(raw) is expected


# ---------------------------------------------------------------------------
# 5. Nothing imports nodriver before the repair can run
# ---------------------------------------------------------------------------

_BROWSER_MODULES = {"nodriver", "camoufox", "zendriver"}


def _top_level_imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in tree.body:  # module scope ONLY -- function bodies are fine
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


@pytest.mark.parametrize("package", ["worker_scraper", "research"])
def test_no_module_imports_a_browser_driver_at_file_scope(package: str):
    """
    A module-level `import nodriver` executes before `main()` gets a chance to
    call the repair, so a clean reinstall would crash at import time -- exactly
    the situation the repair exists to survive. Browser drivers are imported
    inside functions, after `ensure_nodriver_importable()`.
    """
    offenders = []
    for path in sorted((REPO_ROOT / package).rglob("*.py")):
        leaked = _top_level_imports(path) & _BROWSER_MODULES
        if leaked:
            offenders.append(f"{path.relative_to(REPO_ROOT)}: {sorted(leaked)}")
    assert not offenders, (
        "browser drivers imported at module scope, which runs before the "
        f"nodriver repair can: {offenders}"
    )


def test_the_file_scope_scan_would_actually_catch_an_offender(tmp_path):
    """Negative control: the scan above passes trivially if it sees nothing."""
    offender = tmp_path / "leaky.py"
    offender.write_text("import nodriver\n\ndef f():\n    pass\n", encoding="utf-8")
    assert _top_level_imports(offender) & _BROWSER_MODULES == {"nodriver"}

    inner = tmp_path / "fine.py"
    inner.write_text("def f():\n    import nodriver\n    return nodriver\n", encoding="utf-8")
    assert not _top_level_imports(inner) & _BROWSER_MODULES
