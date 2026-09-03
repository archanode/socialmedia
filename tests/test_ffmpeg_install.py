r"""
The ffmpeg/ffprobe acquisition: idempotent, verified, and loud when it fails.

Three properties are worth pinning here and only one of them is "it works".

**Idempotency is asserted against the TRANSPORT, not the return value.** A
function that re-downloads 90MB every call would still return the right version
strings and set `already_present` however the author felt. So the injected
`download`/`fetch_text` seams raise if they are touched at all -- the assertion
is that no network call happened, which is the property that makes it safe to
call `ensure_ffmpeg()` from a startup path.

**Every failure path names the manual command.** An automation failure that
leaves the operator guessing is half an automation, and "the error message
contains the fix" is exactly the kind of promise that rots silently unless a
test reads it.

**The checksum is fail-closed.** A sidecar that cannot be read must not become
"the integrity check was skipped because it was unavailable", which is how an
integrity check stops being one.

The live download+verify is `slow`-marked and runs once at wave merge.
"""

from __future__ import annotations

import hashlib
import io
import json
import pathlib
import zipfile

import pytest

from ops import health, install_ffmpeg
from ops.install_ffmpeg import (
    FfmpegUnavailable,
    ensure_ffmpeg,
    require_toolchain,
    toolchain_status,
)


def _exploding(*_args, **_kwargs):
    raise AssertionError(
        "the transport was used. `ensure_ffmpeg` must download nothing when the "
        "toolchain already answers -version."
    )


def _fake_archive(
    *, members: dict[str, bytes] | None = None
) -> bytes:
    """A zip shaped like gyan.dev's: binaries under `<root>/bin/`."""
    if members is None:
        members = {
            "ffmpeg-9.0.1-essentials_build/bin/ffmpeg.exe": b"MZ-fake-ffmpeg",
            "ffmpeg-9.0.1-essentials_build/bin/ffprobe.exe": b"MZ-fake-ffprobe",
            "ffmpeg-9.0.1-essentials_build/doc/readme.txt": b"docs",
            # A same-named decoy OUTSIDE bin/, deliberately LAST so that if the
            # `bin/` parent guard were dropped this would be the surviving write.
            # Without the ordering the guard is untested: the real binary
            # overwrites the decoy and the suite stays green either way, which
            # is how a "security" assertion becomes decorative.
            "ffmpeg-9.0.1-essentials_build/doc/ffprobe.exe": b"DECOY-not-the-binary",
        }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, payload in members.items():
            zf.writestr(name, payload)
    return buffer.getvalue()


@pytest.fixture()
def archive_server(tmp_path):
    """
    A transport pair over an in-memory archive, plus a call ledger.

    The ledger is what lets a test say "nothing was fetched" rather than
    "nothing appeared to change".
    """
    payload = _fake_archive()
    digest = hashlib.sha256(payload).hexdigest()
    calls: list[str] = []

    def fetch_text(url: str) -> str:
        calls.append(f"text:{url}")
        # gyan.dev's sidecar is a bare digest with a trailing newline.
        return digest + "\n"

    def download(url: str, dest: pathlib.Path) -> pathlib.Path:
        calls.append(f"get:{url}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        return dest

    return {
        "payload": payload,
        "sha256": digest,
        "calls": calls,
        "fetch_text": fetch_text,
        "download": download,
    }


# ---------------------------------------------------------------------------
# Idempotency, asserted at the transport
# ---------------------------------------------------------------------------


def test_a_present_toolchain_downloads_nothing(tmp_path, monkeypatch):
    root = tmp_path / "ffmpeg"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "ffmpeg.exe").write_bytes(b"x")
    (root / "bin" / "ffprobe.exe").write_bytes(b"x")

    monkeypatch.setattr(
        install_ffmpeg, "_probe_version", lambda exe: "9.0.1-essentials_build"
    )

    record = ensure_ffmpeg(
        install_root=root, download=_exploding, fetch_text=_exploding, harden=False
    )

    assert record["already_present"] is True
    assert record["installed"] is False
    assert record["ffprobe_version"] == "9.0.1-essentials_build"


def test_ffmpeg_alone_is_not_present_enough(tmp_path, monkeypatch):
    """
    The partial state that every convenience wrapper produces.

    `imageio-ffmpeg` and most portable bundles ship ffmpeg and omit ffprobe, and
    ffprobe is the one REQ-018 gate 5 needs. A `present` that only consulted
    ffmpeg would report green on precisely the machine state that breaks the
    gate -- so this asserts the install proceeds rather than short-circuiting.
    """
    root = tmp_path / "ffmpeg"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "ffmpeg.exe").write_bytes(b"x")

    monkeypatch.setattr(
        install_ffmpeg,
        "_probe_version",
        lambda exe: "9.0.1" if exe.name == "ffmpeg.exe" else None,
    )

    status = toolchain_status(bin_dir=root / "bin")
    assert status["ffmpeg"] == "9.0.1"
    assert status["ffprobe"] is None
    assert status["present"] is False


# ---------------------------------------------------------------------------
# The install proper, over an injected transport
# ---------------------------------------------------------------------------


def test_extract_writes_both_binaries_and_records_provenance(
    tmp_path, monkeypatch, archive_server
):
    root = tmp_path / "ffmpeg"
    monkeypatch.setattr(
        install_ffmpeg, "_probe_version", _probe_after_extract(root)
    )

    record = ensure_ffmpeg(
        install_root=root,
        download=archive_server["download"],
        fetch_text=archive_server["fetch_text"],
        harden=False,
    )

    assert record["installed"] is True
    assert (root / "bin" / "ffmpeg.exe").read_bytes() == b"MZ-fake-ffmpeg"
    assert (root / "bin" / "ffprobe.exe").read_bytes() == b"MZ-fake-ffprobe"
    # The doc/ member must NOT have been written: extraction is by explicit
    # basename out of a `bin/` parent, not `extractall`.
    assert not (root / "bin" / "readme.txt").exists()

    logged = json.loads((root / "install.json").read_text(encoding="utf-8"))
    assert logged["sha256"] == archive_server["sha256"]
    assert logged["expected_sha256"] == archive_server["sha256"]
    assert logged["source_url"] == install_ffmpeg.ARCHIVE_URL


def _probe_after_extract(root: pathlib.Path):
    """`-version` answers only once the file is actually on disk."""

    def probe(exe: pathlib.Path) -> str | None:
        return "9.0.1-essentials_build" if exe.is_file() else None

    return probe


def test_a_zip_slip_member_cannot_escape_the_install_dir(
    tmp_path, monkeypatch
):
    """
    The destination is computed from a constant; the archive supplies only bytes.

    A member named `../../evil/ffmpeg.exe` is where zip-slip lives, and both
    `extractall` and `extract(member, path)` derive the destination from the
    name inside the archive. This asserts the traversal lands nowhere -- the
    member is not under a `bin/` parent, so it is not even a candidate.
    """
    root = tmp_path / "ffmpeg"
    outside = tmp_path / "escaped"
    payload = _fake_archive(
        members={
            "ffmpeg-9.0.1/bin/ffmpeg.exe": b"MZ-fake-ffmpeg",
            "ffmpeg-9.0.1/bin/ffprobe.exe": b"MZ-fake-ffprobe",
            # LAST. Ordered so the traversal member would win if the destination
            # were derived from the archive name instead of from a constant.
            "../../escaped/ffmpeg.exe": b"pwned",
        }
    )
    digest = hashlib.sha256(payload).hexdigest()

    def download(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        return dest

    monkeypatch.setattr(install_ffmpeg, "_probe_version", _probe_after_extract(root))

    ensure_ffmpeg(
        install_root=root,
        download=download,
        fetch_text=lambda url: digest,
        harden=False,
    )

    assert not outside.exists()
    assert (root / "bin" / "ffmpeg.exe").read_bytes() == b"MZ-fake-ffmpeg"


# ---------------------------------------------------------------------------
# Failure paths -- each one typed, each one carrying the manual command
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case",
    ["checksum_unreachable", "checksum_garbage", "hash_mismatch", "download_fails",
     "archive_missing_ffprobe", "extracted_binary_will_not_run"],
)
def test_every_failure_is_typed_and_names_the_manual_fallback(
    case, tmp_path, monkeypatch, archive_server
):
    root = tmp_path / "ffmpeg"
    download = archive_server["download"]
    fetch_text = archive_server["fetch_text"]
    probe = _probe_after_extract(root)

    if case == "checksum_unreachable":
        def fetch_text(url):  # noqa: F811
            raise OSError("connection reset")
    elif case == "checksum_garbage":
        fetch_text = lambda url: "<html>404 not found</html>"  # noqa: E731
    elif case == "hash_mismatch":
        fetch_text = lambda url: "0" * 64  # noqa: E731
    elif case == "download_fails":
        def download(url, dest):  # noqa: F811
            raise TimeoutError("read timed out")
    elif case == "archive_missing_ffprobe":
        payload = _fake_archive(
            members={"ffmpeg-9.0.1/bin/ffmpeg.exe": b"MZ-fake-ffmpeg"}
        )
        digest = hashlib.sha256(payload).hexdigest()
        fetch_text = lambda url: digest  # noqa: E731

        def download(url, dest):  # noqa: F811
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(payload)
            return dest
    elif case == "extracted_binary_will_not_run":
        # The one that matters most: the bytes landed and the binary is not a
        # binary. An extracted file that will not run is not an install.
        probe = lambda exe: None  # noqa: E731

    monkeypatch.setattr(install_ffmpeg, "_probe_version", probe)

    with pytest.raises(FfmpegUnavailable) as excinfo:
        ensure_ffmpeg(
            install_root=root, download=download, fetch_text=fetch_text, harden=False
        )

    message = str(excinfo.value)
    assert "-m ops.install_ffmpeg" in message, (
        f"{case}: the failure must name the command an operator can run. "
        f"Got: {message}"
    )
    assert install_ffmpeg.ARCHIVE_URL in message


def test_a_hash_mismatch_extracts_nothing(tmp_path, monkeypatch, archive_server):
    """
    Refusal has to happen BEFORE extraction, not be reported after it.

    A checksum that fires only after the binaries are on disk is a log line
    about a machine that is already compromised.
    """
    root = tmp_path / "ffmpeg"
    monkeypatch.setattr(install_ffmpeg, "_probe_version", _probe_after_extract(root))

    with pytest.raises(FfmpegUnavailable):
        ensure_ffmpeg(
            install_root=root,
            download=archive_server["download"],
            fetch_text=lambda url: "a" * 64,
            harden=False,
        )

    assert not (root / "bin" / "ffmpeg.exe").exists()
    assert not (root / "bin" / "ffprobe.exe").exists()


def test_require_toolchain_names_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(install_ffmpeg, "_probe_version", lambda exe: None)
    with pytest.raises(FfmpegUnavailable) as excinfo:
        require_toolchain(bin_dir=tmp_path)
    assert "ffprobe.exe" in str(excinfo.value)
    assert "-m ops.install_ffmpeg" in str(excinfo.value)


# ---------------------------------------------------------------------------
# The health finding (WINDOWS #19's lesson, one dependency over)
# ---------------------------------------------------------------------------


def test_health_reports_a_missing_toolchain(monkeypatch):
    monkeypatch.setattr(
        install_ffmpeg,
        "toolchain_status",
        lambda: {
            "present": False,
            "ffmpeg": "9.0.1",
            "ffprobe": None,
            "ffmpeg_path": r"C:\ProgramData\media-system\ffmpeg\bin\ffmpeg.exe",
            "ffprobe_path": r"C:\ProgramData\media-system\ffmpeg\bin\ffprobe.exe",
        },
    )
    findings = health._ffmpeg_toolchain(None)

    assert len(findings) == 1
    assert findings[0].kind == "ffmpeg_toolchain"
    # ffprobe alone is missing, and the title must say so rather than reporting
    # a generic "toolchain missing" that sends the operator looking for ffmpeg.
    assert findings[0].title.startswith("ffprobe ")
    assert "-m ops.install_ffmpeg" in findings[0].body


def test_health_is_quiet_when_the_toolchain_is_present(monkeypatch):
    monkeypatch.setattr(
        install_ffmpeg,
        "toolchain_status",
        lambda: {
            "present": True,
            "ffmpeg": "9.0.1",
            "ffprobe": "9.0.1",
            "ffmpeg_path": "a",
            "ffprobe_path": "b",
        },
    )
    assert health._ffmpeg_toolchain(None) == []


def test_the_toolchain_check_is_wired_into_the_sweep():
    """
    An unwired check and a wired one look identical in a green suite.

    WINDOWS #19 happened with the bucket check written but not running.
    """
    assert health._ffmpeg_toolchain in health.CHECKS


# ---------------------------------------------------------------------------
# The real thing, once
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_live_the_real_toolchain_is_installed_and_answers():
    """
    The environment gap 03-RESEARCH flagged, closed and measured.

    Not skipped when absent: `ensure_ffmpeg` is idempotent, so on a machine
    without it this test performs the one-time install and on a machine with it
    this costs two `-version` calls.
    """
    record = ensure_ffmpeg()
    assert record["ffmpeg_version"]
    assert record["ffprobe_version"]

    status = toolchain_status()
    assert status["present"] is True
    assert status["ffprobe_path"].endswith(r"media-system\ffmpeg\bin\ffprobe.exe"), (
        "the toolchain must live at the machine-scoped path LocalSystem can "
        "reach -- a per-user install works interactively and fails under the "
        "service (03-RESEARCH Pitfall 1)"
    )
