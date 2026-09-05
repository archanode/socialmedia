r"""
One-time, idempotent acquisition of ffmpeg + ffprobe into the machine-scoped path.

Why this module exists at all
------------------------------
03-RESEARCH's "Environment Availability" measured the gap: ffmpeg and ffprobe
are not installed on this machine, `choco` is absent, `winget` may need
elevation, and `imageio-ffmpeg` bundles ffmpeg but **not** ffprobe -- which is
the one REQ-018 gate 5 actually needs. So there is no pip-shaped answer, and
"the operator will install it" is a ritual that has to be remembered on every
new machine. This makes it a command.

Why `C:\ProgramData\media-system\ffmpeg\bin`
---------------------------------------------
CLAUDE.md deviation 3's pattern, for deviation 3's reason. The service runs as
LocalSystem, and LocalSystem does not inherit the operator's user PATH or the
operator's profile. A per-user install (npm-global-style, `%LOCALAPPDATA%`,
winget's user scope) works every time a developer tries it interactively and
raises `FileNotFoundError` the first time the scheduler does -- the exact
production-only failure 03-RESEARCH Pitfall 1 describes and the reason
`generation/higgsfield_cli.py` calls `hf.exe` by absolute vendored path.

So: machine-scoped location, ACLed like the secret store, and **`FFMPEG` /
`FFPROBE` exported as absolute-path constants that every consumer imports.**
There is deliberately no PATH lookup, no `shutil.which`, and no "fall back to
whatever is on PATH" branch anywhere in this package. A fallback that finds a
different ffmpeg on a developer's box is a fallback that makes the production
failure unreproducible.

Supply chain (T-03-17), and the limits of what this checks
------------------------------------------------------------
The archive is the official Windows release-essentials static build from
gyan.dev -- the build ffmpeg.org itself links to -- fetched over HTTPS, and its
SHA-256 is checked against the publisher's own `.sha256` sidecar before a single
byte is extracted. Both the archive and the sidecar come from the same host, so
this detects a corrupted or truncated download and does **not** detect a
compromised publisher. That is a real limit and it is written here rather than
implied away; the honest additional controls are the version-verify after
extract (a binary that does not answer `-version` never gets used) and the
recorded hash in `install.json`, which makes "what exactly is on this machine"
answerable later.

Extraction is by explicit member -> explicit basename, never `extractall`. A zip
member named `..\..\Windows\System32\ffmpeg.exe` therefore has nowhere to go:
the destination path is computed from a constant, not from the archive.

Failure is typed and names the manual command
-----------------------------------------------
Automation first, a clear human fallback second, never a silent absence.
`FfmpegUnavailable` always carries the exact command an operator can run
instead. And WINDOWS-#19's lesson -- a dependency that fails at use-time after
approval must be a health finding before it -- is why `ops/health.py` grew an
`ffmpeg_toolchain` check that runs on every sweep.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import re
import subprocess
import tempfile
import zipfile
from typing import Any, Callable

import httpx

from ops.child_env import ffmpeg_env

#: Machine-scoped root, same as `ops/secrets.py` and `generation/c2pa_embed.py`.
INSTALL_ROOT = (
    pathlib.Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "media-system"
    / "ffmpeg"
)
BIN_DIR = INSTALL_ROOT / "bin"

#: THE constants. Every consumer imports these; nothing resolves a name on PATH.
FFMPEG = BIN_DIR / "ffmpeg.exe"
FFPROBE = BIN_DIR / "ffprobe.exe"

#: Where the provenance record lands. Next to the binaries, so a machine can
#: answer "which build is this and where did it come from" without a database.
INSTALL_LOG = INSTALL_ROOT / "install.json"

#: The official Windows static build ffmpeg.org links to.
ARCHIVE_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
CHECKSUM_URL = ARCHIVE_URL + ".sha256"

#: The manual fallback, quoted verbatim into every failure message.
MANUAL_FALLBACK = (
    f"Manual fallback: download {ARCHIVE_URL} , verify its SHA-256 against "
    f"{CHECKSUM_URL} , and copy ffmpeg.exe and ffprobe.exe out of the archive's "
    f"bin\\ directory into {BIN_DIR}. Then re-run "
    f"`.venv\\Scripts\\python.exe -m ops.install_ffmpeg --verify-only`."
)

_VERSION_TIMEOUT_S = 30
_DOWNLOAD_TIMEOUT_S = 600

#: `ffmpeg version 9.0.1-essentials_build-www.gyan.dev ...` -> `9.0.1-essentials...`
_VERSION_RE = re.compile(r"^\s*(?:ffmpeg|ffprobe)\s+version\s+(\S+)", re.IGNORECASE)


class FfmpegUnavailable(RuntimeError):
    """
    The toolchain is not usable, and this says what to do about it.

    Typed rather than a bare `RuntimeError` because the callers differ: the
    health check wants to report it, `generation/assembly.py` wants to fail the
    stage, and the CLI wants to print it. Every message ends with
    `MANUAL_FALLBACK` -- an automation failure that leaves an operator guessing
    is only half an automation.
    """


# ---------------------------------------------------------------------------
# Reading what is already there
# ---------------------------------------------------------------------------


def _probe_version(exe: pathlib.Path) -> str | None:
    """
    Run `<exe> -version` by ABSOLUTE path. Returns the version, or None.

    None rather than an exception for every negative case -- missing file,
    nonzero exit, timeout, unparseable banner -- because every one of them means
    the same thing to every caller: this binary cannot be relied on. Which of
    them it was is interesting for a log line and never for a branch.

    `env=ffmpeg_env()` is not decoration on a "harmless" `-version` call. This
    function is on the RENDER path: `generation.assembly.assemble` calls
    `require_toolchain()` -> `toolchain_status` -> here, twice, before it
    launches the encode. Without it, every video render launched two children
    holding the orchestrator's whole `os.environ` -- the Agent SDK's credentials
    included -- immediately before launching one that had been carefully
    stripped. `ops/health.py` reaches the same code on every sweep. WR-06's
    finding, in the location its tripwire could not see (T-03-25).
    """
    if not exe.is_file():
        return None
    try:
        result = subprocess.run(  # noqa: S603 - absolute path, fixed argv, no shell
            [str(exe), "-version"],
            capture_output=True,
            text=True,
            timeout=_VERSION_TIMEOUT_S,
            shell=False,
            env=ffmpeg_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    match = _VERSION_RE.match((result.stdout or "").splitlines()[0] if result.stdout else "")
    return match.group(1) if match else None


def toolchain_status(*, bin_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """
    What is on this machine right now. Never raises; the caller decides.

    Returns `{"present": bool, "ffmpeg": <version|None>, "ffprobe": <version|None>,
    "ffmpeg_path": str, "ffprobe_path": str}`.

    `present` requires BOTH. ffprobe is the one gate 5 needs and it is also the
    one every convenience wrapper omits, so "ffmpeg answered, close enough" is
    precisely the wrong reading.
    """
    directory = bin_dir or BIN_DIR
    ffmpeg = directory / FFMPEG.name
    ffprobe = directory / FFPROBE.name
    ffmpeg_v = _probe_version(ffmpeg)
    ffprobe_v = _probe_version(ffprobe)
    return {
        "present": bool(ffmpeg_v and ffprobe_v),
        "ffmpeg": ffmpeg_v,
        "ffprobe": ffprobe_v,
        "ffmpeg_path": str(ffmpeg),
        "ffprobe_path": str(ffprobe),
    }


def require_toolchain(*, bin_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """
    Assert the toolchain is usable, or raise `FfmpegUnavailable` naming the fix.

    The read-only counterpart of `ensure_ffmpeg`: consumers that must not
    trigger a 90MB download from inside a pipeline stage call this instead.
    """
    status = toolchain_status(bin_dir=bin_dir)
    if status["present"]:
        return status
    missing = [
        name
        for name, key in ((FFMPEG.name, "ffmpeg"), (FFPROBE.name, "ffprobe"))
        if not status[key]
    ]
    raise FfmpegUnavailable(
        f"{' and '.join(missing)} did not answer `-version` at "
        f"{bin_dir or BIN_DIR}. Install once with "
        f"`.venv\\Scripts\\python.exe -m ops.install_ffmpeg`. {MANUAL_FALLBACK}"
    )


# ---------------------------------------------------------------------------
# Acquiring it
# ---------------------------------------------------------------------------


def _default_fetch_text(url: str) -> str:
    response = httpx.get(url, timeout=60, follow_redirects=True)
    response.raise_for_status()
    return response.text


def _default_download(url: str, dest: pathlib.Path) -> pathlib.Path:
    """Stream to disk. The archive is ~90MB; holding it in RAM buys nothing."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream(
        "GET", url, timeout=_DOWNLOAD_TIMEOUT_S, follow_redirects=True
    ) as response:
        response.raise_for_status()
        with dest.open("wb") as fh:
            for chunk in response.iter_bytes(chunk_size=1 << 20):
                fh.write(chunk)
    return dest


def _sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_binaries(archive: pathlib.Path, bin_dir: pathlib.Path) -> list[str]:
    """
    Pull exactly ffmpeg.exe and ffprobe.exe out, by explicit basename.

    NOT `extractall`, and not `extract(member, path)` either -- both derive the
    destination from a name inside the archive, which is where zip-slip lives.
    Here the destination is `bin_dir / <constant>` and the archive contributes
    only the bytes.
    """
    wanted = {FFMPEG.name.lower(): FFMPEG.name, FFPROBE.name.lower(): FFPROBE.name}
    written: list[str] = []
    bin_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            base = pathlib.PurePosixPath(info.filename.replace("\\", "/")).name.lower()
            target_name = wanted.get(base)
            if target_name is None:
                continue
            # Only from a `bin/` directory. The archive also ships a `doc/` tree
            # and a `presets/` tree; requiring the parent narrows what a future
            # layout change can accidentally match.
            parent = pathlib.PurePosixPath(
                info.filename.replace("\\", "/")
            ).parent.name.lower()
            if parent != "bin":
                continue
            destination = bin_dir / target_name
            with zf.open(info) as source, destination.open("wb") as sink:
                while True:
                    chunk = source.read(1 << 20)
                    if not chunk:
                        break
                    sink.write(chunk)
            written.append(target_name)
    return sorted(written)


def _harden(directory: pathlib.Path) -> None:
    """
    ACL the install root to SYSTEM / Administrators / the operator.

    Reuses `ops.secrets._harden` -- the same reasoning `generation/c2pa_embed.py`
    records for reaching across for it: a second hand-written icacls grant
    string is a second place to get a security control subtly wrong, and the two
    would drift the first time one was fixed.

    Unlike the c2pa signing directory, a failure here is FATAL rather than
    best-effort, and the difference is what lives in the directory. That one
    holds a private key for a signature nobody trusts yet. This one holds
    **executables that LocalSystem runs**. A directory where an unprivileged
    account can replace `ffmpeg.exe` is a privilege escalation into SYSTEM, so
    refusing to install beats installing something we then have to describe as
    hardened.
    """
    from ops.secrets import _harden as harden_dir

    try:
        harden_dir(directory)
    except Exception as exc:  # noqa: BLE001 - re-typed with the manual fallback
        raise FfmpegUnavailable(
            f"could not restrict permissions on {directory}: {exc}. Refusing to "
            f"leave SYSTEM-executed binaries in a directory whose ACL is "
            f"unknown -- an account that can replace ffmpeg.exe there runs code "
            f"as SYSTEM. {MANUAL_FALLBACK}"
        ) from exc


def ensure_ffmpeg(
    *,
    install_root: pathlib.Path | None = None,
    download: Callable[[str, pathlib.Path], pathlib.Path] | None = None,
    fetch_text: Callable[[str], str] | None = None,
    harden: bool = True,
) -> dict[str, Any]:
    """
    Make ffmpeg and ffprobe usable at the machine-scoped path. Idempotent.

    Returns the install record. `already_present` distinguishes the two happy
    paths, and it is the field the idempotency test asserts on -- alongside the
    stronger assertion that the injected transport was never touched.

    `download` and `fetch_text` are the transport seams. They exist so the unit
    tests can prove the idempotent branch downloads NOTHING and the failure
    branch raises the typed error, without a 90MB request in a non-slow test.

    Raises:
        FfmpegUnavailable: any failure, always carrying `MANUAL_FALLBACK`.
    """
    root = install_root or INSTALL_ROOT
    bin_dir = root / "bin"

    status = toolchain_status(bin_dir=bin_dir)
    if status["present"]:
        # The early return is the whole idempotency contract. Nothing above this
        # line touches the network, which is what makes it safe to call from a
        # startup path or a test fixture.
        return {
            "already_present": True,
            "installed": False,
            "ffmpeg_version": status["ffmpeg"],
            "ffprobe_version": status["ffprobe"],
            "ffmpeg_path": status["ffmpeg_path"],
            "ffprobe_path": status["ffprobe_path"],
        }

    do_download = download or _default_download
    do_fetch_text = fetch_text or _default_fetch_text

    # Fail-closed on the checksum. If the sidecar cannot be read we do not
    # proceed unverified: "the integrity check was skipped because it was
    # unavailable" is how an integrity check stops being one.
    try:
        expected = do_fetch_text(CHECKSUM_URL).strip().split()[0].lower()
    except Exception as exc:  # noqa: BLE001
        raise FfmpegUnavailable(
            f"could not read the publisher's checksum at {CHECKSUM_URL}: "
            f"{type(exc).__name__}: {exc}. Refusing to install an unverified "
            f"binary. {MANUAL_FALLBACK}"
        ) from exc
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise FfmpegUnavailable(
            f"{CHECKSUM_URL} did not return a SHA-256 hex digest (got "
            f"{expected[:80]!r}). {MANUAL_FALLBACK}"
        )

    with tempfile.TemporaryDirectory(prefix="ffmpeg-install-") as tmp:
        archive = pathlib.Path(tmp) / "ffmpeg-release-essentials.zip"
        try:
            do_download(ARCHIVE_URL, archive)
        except Exception as exc:  # noqa: BLE001
            raise FfmpegUnavailable(
                f"downloading {ARCHIVE_URL} failed: {type(exc).__name__}: "
                f"{exc}. {MANUAL_FALLBACK}"
            ) from exc

        observed = _sha256(archive)
        if observed != expected:
            raise FfmpegUnavailable(
                f"SHA-256 mismatch on {ARCHIVE_URL}: publisher says {expected}, "
                f"downloaded bytes hash to {observed}. Nothing was extracted. "
                f"{MANUAL_FALLBACK}"
            )

        root.mkdir(parents=True, exist_ok=True)
        if harden:
            # BEFORE the binaries land, not after. Hardening afterwards leaves a
            # window in which an executable that SYSTEM will run sits under
            # ProgramData's default ACL.
            _harden(root)

        try:
            written = _extract_binaries(archive, bin_dir)
        except (OSError, zipfile.BadZipFile) as exc:
            raise FfmpegUnavailable(
                f"extracting {archive.name} failed: {type(exc).__name__}: "
                f"{exc}. {MANUAL_FALLBACK}"
            ) from exc

        missing = {FFMPEG.name, FFPROBE.name} - set(written)
        if missing:
            raise FfmpegUnavailable(
                f"the archive contained no bin/{' and no bin/'.join(sorted(missing))}. "
                f"The gyan.dev layout may have changed. {MANUAL_FALLBACK}"
            )

        archive_bytes = archive.stat().st_size

    after = toolchain_status(bin_dir=bin_dir)
    if not after["present"]:
        raise FfmpegUnavailable(
            f"extracted to {bin_dir} but "
            f"{'ffmpeg' if not after['ffmpeg'] else 'ffprobe'} did not answer "
            f"`-version` afterwards. An extracted file that will not run is not "
            f"an install. {MANUAL_FALLBACK}"
        )

    record = {
        "already_present": False,
        "installed": True,
        "installed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "source_url": ARCHIVE_URL,
        "checksum_url": CHECKSUM_URL,
        # Both, deliberately. `expected` is what the publisher claims and
        # `sha256` is what actually landed; recording only the match loses the
        # ability to say later WHICH bytes this machine has.
        "expected_sha256": expected,
        "sha256": observed,
        "archive_bytes": archive_bytes,
        "ffmpeg_version": after["ffmpeg"],
        "ffprobe_version": after["ffprobe"],
        "ffmpeg_path": after["ffmpeg_path"],
        "ffprobe_path": after["ffprobe_path"],
    }
    (root / INSTALL_LOG.name).write_text(
        json.dumps(record, indent=2), encoding="utf-8"
    )
    return record


# ---------------------------------------------------------------------------
# CLI -- so the one-time install is a command, not a ritual
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ops.install_ffmpeg",
        description=(
            "Install ffmpeg/ffprobe to the machine-scoped, LocalSystem-reachable "
            "path used by generation/assembly.py and REQ-018's spec gate."
        ),
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="report what is installed; download nothing",
    )
    args = parser.parse_args(argv)

    if args.verify_only:
        status = toolchain_status()
        print(json.dumps(status, indent=2))
        return 0 if status["present"] else 1

    try:
        record = ensure_ffmpeg()
    except FfmpegUnavailable as exc:
        print(f"FAILED: {exc}")
        return 1
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
