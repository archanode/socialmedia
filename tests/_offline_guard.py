"""
Offline test mode (D-0119): `MEDIA_TESTS_OFFLINE=1`.

The normal suite reads the machine's secret store and migrates a real Supabase
database before the first test (tests/conftest.py `_migrated_database`). The
INC-0008 security tests need neither, and must be runnable by someone who may
not hold those credentials. In this mode `tests/conftest.py` skips the secret
reads and the migration ENTIRELY and calls `install()` instead, which makes the
following fail loudly (`OfflineViolation`) for the rest of the process:

  * any open/read/write of a path under the secret store folder
    (`ops.secrets.STORE_DIR`, normally C:\\ProgramData\\media-system), plus
    `ops.secrets._load/_save` themselves;
  * any socket connect or name lookup to a non-loopback address
    (loopback is allowed: on Windows `socket.socketpair`, which every asyncio
    loop uses for its self-pipe, is built from a loopback connect);
  * any database connection: `psycopg.Connection.connect` and
    `AsyncConnection.connect` (libpq opens its own sockets in C, below the
    Python audit layer, so it is blocked at the Python entry point instead);
  * any subprocess or `os.system` (a child process would not carry this guard);
  * any file write, mkdir, rename, delete or link OUTSIDE pytest's base temp
    folder. `tempfile.tempdir` is pointed inside it, so code that calls
    `tempfile.mkdtemp()` writes there too.

Implemented with `sys.addaudithook` because it sees `open()` / `socket.connect`
from every module, including ones imported before this ran. An audit hook
cannot be removed; it stays armed until the interpreter exits.
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
from typing import Any

ENV_FLAG = "MEDIA_TESTS_OFFLINE"

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
_LOOPBACK = ("127.", "::1", "localhost")
#: Audit event -> indexes of the args that name a path being CHANGED. A copy or
#: link only changes its destination; a rename or move changes both ends.
_FS_WRITE_EVENTS = {
    "os.mkdir": (0,), "os.remove": (0,), "os.rmdir": (0,), "os.truncate": (0,),
    "os.chmod": (0,), "shutil.rmtree": (0,), "os.rename": (0, 1),
    "shutil.move": (0, 1), "os.symlink": (1,), "os.link": (1,),
    "shutil.copyfile": (1,),
}

_state: dict[str, Any] = {"armed": False, "write_root": None, "store_dir": None}


class OfflineViolation(RuntimeError):
    """Offline test mode refused a secret read, a connection or a stray write."""


def enabled() -> bool:
    return os.environ.get(ENV_FLAG) == "1"


def _norm(path: Any) -> str | None:
    if isinstance(path, int) or path is None:
        return None  # an already-open descriptor; its open was checked
    try:
        return os.path.normcase(os.path.abspath(os.fsdecode(path)))
    except Exception:  # noqa: BLE001
        return None


def _under(path: str | None, root: str | None) -> bool:
    return bool(path and root) and (path == root or path.startswith(root.rstrip("\\/") + os.sep))


def _is_write(mode: Any, flags: Any) -> bool:
    if isinstance(mode, str) and any(c in mode for c in "wax+"):
        return True
    return isinstance(flags, int) and bool(flags & _WRITE_FLAGS)


def _host_of(address: Any) -> str:
    if isinstance(address, tuple) and address:
        return str(address[0])
    return str(address)


def _hook(event: str, args: tuple) -> None:
    if not _state["armed"]:
        return
    if event == "open":
        path = _norm(args[0])
        if _under(path, _state["store_dir"]):
            raise OfflineViolation(f"offline test mode: the secret store was opened ({path})")
        mode = args[1] if len(args) > 1 else None
        flags = args[2] if len(args) > 2 else None
        if path and _is_write(mode, flags) and not _under(path, _state["write_root"]):
            raise OfflineViolation(f"offline test mode: write outside the temp folder ({path})")
    elif event in _FS_WRITE_EVENTS:
        for index in _FS_WRITE_EVENTS[event]:
            arg = args[index] if len(args) > index else None
            path = _norm(arg) if isinstance(arg, (str, bytes, os.PathLike)) else None
            if path and not _under(path, _state["write_root"]):
                raise OfflineViolation(f"offline test mode: {event} outside the temp folder ({path})")
    elif event == "socket.connect":
        host = _host_of(args[1] if len(args) > 1 else "")
        if not host.startswith(_LOOPBACK):
            raise OfflineViolation(f"offline test mode: network connection to {host!r} refused")
    elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex"):
        host = str(args[0]) if args else ""
        if host and not host.startswith(_LOOPBACK):
            raise OfflineViolation(f"offline test mode: name lookup of {host!r} refused")
    elif event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.startfile"):
        raise OfflineViolation(f"offline test mode: {event} refused")


def _refuse(what: str):
    def _raise(*_a: Any, **_k: Any) -> Any:
        raise OfflineViolation(f"offline test mode: {what} refused")
    return _raise


def install(write_root: pathlib.Path) -> None:
    """Arm the guard. Idempotent. `write_root` is pytest's base temp folder."""
    root = pathlib.Path(write_root)
    scratch = root / "tempfile"
    scratch.mkdir(parents=True, exist_ok=True)  # before arming
    tempfile.tempdir = str(scratch)
    # Bytecode caches would be writes into the repository. Run with `-B` too;
    # this covers modules imported after arming.
    sys.dont_write_bytecode = True
    _state["write_root"] = os.path.normcase(os.path.abspath(root))

    store_dir = pathlib.Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "media-system"
    try:
        import ops.secrets as secrets  # import only; nothing is read

        store_dir = pathlib.Path(secrets.STORE_DIR)
        secrets._load = _refuse("secret store read")  # type: ignore[attr-defined]
        secrets._save = _refuse("secret store write")  # type: ignore[attr-defined]
    except ImportError:
        pass
    _state["store_dir"] = os.path.normcase(os.path.abspath(store_dir))

    try:
        import psycopg

        psycopg.connect = _refuse("database connection")  # type: ignore[assignment]
        psycopg.Connection.connect = classmethod(_refuse("database connection"))  # type: ignore[assignment]
        psycopg.AsyncConnection.connect = classmethod(_refuse("database connection"))  # type: ignore[assignment]
    except ImportError:
        pass

    if not _state["armed"]:
        sys.addaudithook(_hook)
        _state["armed"] = True
