"""
Durable repair of nodriver's Python 3.14 import breakage. T-04-11.

The defect, measured on this machine 2026-09-02 (SPIKE-003), not read off a page
--------------------------------------------------------------------------------
`nodriver` 0.50.3 installs clean and then::

    File ".venv/Lib/site-packages/nodriver/cdp/network.py", line 1345
      #: JSON (<0xB1>Inf).
    SyntaxError: Non-UTF-8 code starting with '\\xb1' on line 1345, but no
    encoding declared

A raw 0xB1 byte (a latin-1 `+/-`) sits in a generated docstring comment and the
generated file carries no PEP 263 encoding declaration. Prepending one line
fixes it. Reported upstream in February 2026 (issue #2293) and still unfixed two
releases later, which is itself the reason this module exists rather than a
"wait for the next release" note.

Why a module and not a one-line venv edit
-----------------------------------------
`pip install -r requirements.txt` overwrites the file and takes the hand edit
with it. Nothing warns; the next thing that happens is an unattended scheduled
scrape dying at 3am on a SyntaxError. CLAUDE.md states the rule this module is
built around: **a patch that silently stops applying is worse than the crash it
fixes, because the crash is loud.** So:

* `ensure_nodriver_importable()` runs at EVERY worker start, so any reinstall is
  repaired on the next run rather than discovered by an outage;
* the defect is detected by CONTENT (does this file's bytes decode as UTF-8, and
  does it declare an encoding?) rather than by filename or line number, because
  the generated file's byte offsets drift with every upstream regeneration and a
  detector pinned to line 1345 stops detecting silently;
* the repair NEVER reports success without verifying that `import nodriver`
  actually works afterwards. Writing bytes is not the outcome; an importable
  nodriver is.

Licence note (D-52, operator, 2026-09-04)
-----------------------------------------
This module MODIFIES nodriver, which is AGPL-3.0 -- verified two ways, not
assumed: PyPI's metadata for 0.50.3 carries the full AGPL text, and GitHub's
licence API returns `spdx_id: AGPL-3.0`. AGPL is accepted for this project:
internal tooling, never distributed, no third party interacting with it over a
network, so §13's trigger is not met. The modification is what makes that a real
decision rather than a formality, and it is recorded here at the modification
site because that is where the next reader will be standing.
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import logging
import pathlib
import re
import sys
from collections.abc import Callable

log = logging.getLogger(__name__)

#: The line prepended to a defective file. latin-1 rather than utf-8 because the
#: offending byte IS latin-1: 0xB1 is not a valid standalone UTF-8 sequence, so
#: declaring utf-8 would leave the file exactly as unparseable as it was.
ENCODING_DECLARATION = b"# -*- coding: latin-1 -*-\n"

#: PEP 263's own recognised form, restricted to the first two lines because that
#: is where CPython looks. A declaration on line three is not a declaration.
_DECLARATION_RE = re.compile(rb"^[ \t\f]*#.*?coding[:=][ \t]*([-_.a-zA-Z0-9]+)")


class NodriverPatchFailed(RuntimeError):
    """
    The repair could not be completed, or completed and did not work.

    Raised rather than returned, and never swallowed by a caller, because the
    only alternative to a loud failure here is a worker that starts, does
    nothing useful, and reports nothing wrong.
    """


@dataclasses.dataclass(frozen=True)
class PatchResult:
    """What the repair actually did, for the caller's log line."""

    package_root: pathlib.Path
    #: Files rewritten on THIS call. Empty is the steady state; non-empty means
    #: the environment was reinstalled since the last worker start.
    repaired: tuple[pathlib.Path, ...]
    #: How many files were examined, so a scan that silently found nothing to
    #: look at is distinguishable from a scan that found nothing wrong.
    inspected: int


def locate_nodriver_package() -> pathlib.Path:
    """
    Find the installed package directory without hardcoding a site-packages path.

    `find_spec` does NOT execute the package, which matters: `import nodriver` is
    the very thing that is broken before the repair runs.
    """
    try:
        spec = importlib.util.find_spec("nodriver")
    except (ImportError, ValueError) as exc:  # pragma: no cover - defensive
        raise NodriverPatchFailed(f"could not locate the nodriver package: {exc}") from exc
    if spec is None or not spec.submodule_search_locations:
        raise NodriverPatchFailed(
            "nodriver is not installed in this interpreter "
            f"({sys.executable}); the scraper cannot start"
        )
    return pathlib.Path(next(iter(spec.submodule_search_locations)))


def has_encoding_declaration(raw: bytes) -> bool:
    """True when PEP 263 would honour a coding declaration in `raw`."""
    lines = raw.split(b"\n", 2)[:2]
    for index, line in enumerate(lines):
        if _DECLARATION_RE.match(line):
            return True
        # A declaration is only allowed on line 2 when line 1 is a comment or
        # blank -- any real code on line 1 ends the search.
        if index == 0:
            stripped = line.strip()
            if stripped and not stripped.startswith(b"#"):
                return False
    return False


def decodes_as_utf8(raw: bytes) -> bool:
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def is_defective(raw: bytes) -> bool:
    """
    The whole detection rule, in one line of logic and no line numbers.

    A file is defective exactly when CPython would refuse it: its bytes are not
    valid UTF-8 (the default source encoding) and it declares no alternative.
    """
    return not decodes_as_utf8(raw) and not has_encoding_declaration(raw)


def _repair(path: pathlib.Path, raw: bytes) -> None:
    """
    Prepend the declaration, respecting a shebang if one is present.

    A shebang must stay on line 1; a declaration on line 2 is still honoured.
    """
    if raw.startswith(b"#!"):
        head, _, tail = raw.partition(b"\n")
        new = head + b"\n" + ENCODING_DECLARATION + tail
    else:
        new = ENCODING_DECLARATION + raw
    try:
        path.write_bytes(new)
    except OSError as exc:
        raise NodriverPatchFailed(
            f"could not write the encoding declaration to {path}: {exc}"
        ) from exc


def _import_nodriver(*, purge: bool) -> None:
    """
    The production verification: actually import the thing.

    `purge` drops any half-built `nodriver.*` entries before retrying, so a
    repair applied inside a process that already tried and failed to import is
    verified against the files on disk rather than against a cached corpse.
    """
    if purge:
        for name in [
            name
            for name in sys.modules
            if name == "nodriver" or name.startswith("nodriver.")
        ]:
            del sys.modules[name]
    importlib.invalidate_caches()
    importlib.import_module("nodriver")


def ensure_nodriver_importable(
    *,
    package_root: pathlib.Path | None = None,
    verify: Callable[[], None] | None = None,
) -> PatchResult:
    """
    Make `import nodriver` work, or raise `NodriverPatchFailed` saying why.

    Call this at every worker start, BEFORE anything imports a browser driver.
    It is cheap when there is nothing to do (a scan of ~120 small files) and it
    is the only thing standing between a `pip install -r requirements.txt` and a
    silently dead scheduled scrape.

    `verify` is injectable for tests only; the default is a real import, and
    `tests/test_nodriver_patch.py` asserts that separately so the injection seam
    cannot hollow out the production path.
    """
    root = package_root if package_root is not None else locate_nodriver_package()
    if not root.is_dir():
        raise NodriverPatchFailed(
            f"the nodriver package directory does not exist: {root}"
        )

    repaired: list[pathlib.Path] = []
    inspected = 0
    for path in sorted(root.rglob("*.py")):
        inspected += 1
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise NodriverPatchFailed(f"could not read {path}: {exc}") from exc
        if is_defective(raw):
            _repair(path, raw)
            repaired.append(path)

    if repaired:
        # Deliberately a WARNING. In the steady state this never fires; when it
        # does, the environment was reinstalled under a running system and that
        # is worth a line somebody can find afterwards. All worker logging goes
        # to stderr -- stdout carries the result envelope and nothing else.
        log.warning(
            "research.nodriver_patched files=%s root=%s "
            "(a reinstall reverted the Python 3.14 encoding repair; "
            "re-applied at worker start)",
            [str(p) for p in repaired],
            root,
        )

    probe = verify if verify is not None else (
        lambda: _import_nodriver(purge=bool(repaired))
    )
    try:
        probe()
    except BaseException as exc:  # noqa: BLE001 - re-raised as NodriverPatchFailed
        raise NodriverPatchFailed(
            f"nodriver still fails verification after inspecting {inspected} "
            f"file(s) under {root} and repairing {len(repaired)}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc

    return PatchResult(
        package_root=root, repaired=tuple(repaired), inspected=inspected
    )
