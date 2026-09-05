"""
Machine-scoped secret store. The single chokepoint for reading credentials.

WHY THIS EXISTS (amends D-22)
-----------------------------
The original design used `keyring` -> Windows Credential Manager, which encrypts
through DPAPI in **user** scope: only the Windows account that stored a secret can
decrypt it. That forced the NSSM service to run as the operator's own account,
which in turn required that account to have a service-usable password.

It does not have one. This machine has `DevicePasswordLessBuildVersion = 2` --
Windows Hello-only sign-in. The lock-screen credential is a PIN, not a password,
so `nssm set ObjectName .\\dangh <password>` can never succeed. Event 7038
confirmed it twice: "The user name or password is incorrect."

Two ways out were considered:

  * A dedicated local service account. Preserves user-scoped DPAPI and gives the
    strongest isolation, but puts a SECOND Windows password into the Service
    Control Manager and requires every secret to be stored as that account via
    `runas`, forever.

  * Machine scope (this file). The service runs as LocalSystem with NO password
    in its configuration -- one fewer credential on the system rather than one
    more -- and `store_secret.py` keeps working from a normal shell.

Machine scope was chosen. The honest trade-off is stated below rather than buried.

WHAT MACHINE SCOPE ACTUALLY COSTS
---------------------------------
`CRYPTPROTECT_LOCAL_MACHINE` means any process **on this machine** that can read
the ciphertext can decrypt it. The key is held by the OS, not by a user.

That is a real reduction from user scope, so it is narrowed rather than accepted
wholesale: the blob file is ACLed to Administrators and SYSTEM only. A non-admin
process cannot read the ciphertext in the first place, so the practical exposure
is "any process running elevated on this box", not "any process at all".

What is unchanged: the data is still encrypted at rest. A stolen disk, a copied
backup, or the file lifted onto another machine yields nothing -- the DPAPI
machine key never leaves this OS install. That was always the primary threat here.

WHAT WOULD MAKE THIS WRONG
--------------------------
If this system ever runs somewhere multi-tenant, or on a box where untrusted
admin-level code runs, machine scope stops being an acceptable trade and the
dedicated-service-account route becomes correct. Single-operator desktop is the
assumption; if that changes, revisit this file first.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import subprocess
from ctypes import wintypes
from pathlib import Path

from ops.child_env import os_utility_env

SERVICE = "media-system"

# ProgramData, not the repo and not a user profile: LocalSystem must reach it,
# and a secret inside the working tree is one `git add -A` away from disaster.
STORE_DIR = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / SERVICE
STORE_PATH = STORE_DIR / "secrets.dat"

CRYPTPROTECT_UI_FORBIDDEN = 0x01
CRYPTPROTECT_LOCAL_MACHINE = 0x04

_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    @classmethod
    def of(cls, data: bytes) -> "_Blob":
        buf = ctypes.create_string_buffer(data, len(data))
        return cls(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    def value(self) -> bytes:
        return ctypes.string_at(self.pbData, self.cbData)


_crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob),
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob),
]
_crypt32.CryptProtectData.restype = wintypes.BOOL
_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(_Blob), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_Blob),
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob),
]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL


class SecretsError(RuntimeError):
    pass


def _protect(plaintext: str) -> bytes:
    out = _Blob()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(_Blob.of(plaintext.encode("utf-8"))),
        f"{SERVICE} secret", None, None, None,
        CRYPTPROTECT_LOCAL_MACHINE | CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out),
    )
    if not ok:
        raise SecretsError(
            f"CryptProtectData failed (winerror {ctypes.get_last_error()})"
        )
    try:
        return out.value()
    finally:
        _kernel32.LocalFree(out.pbData)


def _unprotect(blob: bytes) -> str:
    out = _Blob()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(_Blob.of(blob)), None, None, None, None,
        CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out),
    )
    if not ok:
        raise SecretsError(
            f"CryptUnprotectData failed (winerror {ctypes.get_last_error()}). "
            "The blob was encrypted on a different machine, or the DPAPI machine "
            "key changed (a Windows reinstall does this). Re-store the secrets."
        )
    try:
        return out.value().decode("utf-8")
    finally:
        _kernel32.LocalFree(out.pbData)


def _harden(directory: Path) -> None:
    """Restrict the store DIRECTORY; files created inside inherit from it.

    Machine-scope DPAPI puts the decryption key in the OS, so the ciphertext is
    the only thing standing between an unprivileged process and the plaintext.
    This narrows 'any process on the box' to 'SYSTEM, admins, and the operator',
    which is the difference between a bad trade and an acceptable one.

    Hardening the directory rather than the file matters for two reasons. The
    file is replaced atomically on every write, so a per-file ACL would have to
    be re-applied each time and would leave a window where a fresh file carried
    ProgramData's default permissions -- under which `Users` can read. And
    `os.replace` needs write access to the target, so ACLing the temp file
    before the rename locks out the very process doing the rename.

    The operator's own account is granted explicitly and deliberately. Granting
    only Administrators would not work: an admin running a NON-elevated shell has
    a UAC-filtered token in which the Administrators SID is deny-only, so
    `store_secret.py` would fail for the person who owns the secrets. Since that
    account stored them in the first place, letting it read them concedes nothing.
    """
    grants = [
        "/grant:r", "*S-1-5-18:(OI)(CI)(F)",      # NT AUTHORITY\\SYSTEM -- the service
        "/grant:r", "*S-1-5-32-544:(OI)(CI)(F)",  # BUILTIN\\Administrators
    ]
    user = os.environ.get("USERNAME")
    if user:
        grants += ["/grant:r", f"{user}:(OI)(CI)(F)"]
    # `env=` for the same reason every other child in this tree has one (WR-06,
    # extended to `ops/` by T-03-25). icacls is a Microsoft-signed System32
    # binary handed a fixed argv, so the exfiltration path is not obvious -- and
    # that is exactly why it gets an allowlist rather than an exemption. The
    # exemption is the thing that grows; the tuple costs nothing. `USERNAME` is
    # read in THIS process above and travels in argv, so the child needs none of
    # the parent's environment to do its job.
    try:
        subprocess.run(
            ["icacls", str(directory), "/inheritance:r", *grants],
            check=True, capture_output=True, text=True,
            env=os_utility_env(),
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        # Loud, not silent: a store readable by everyone while claiming to be
        # hardened is worse than one that never claimed it.
        raise SecretsError(
            f"could not restrict permissions on {directory}: {detail.strip()}. "
            "Refusing to leave an unhardened secret store in place."
        ) from exc


def _load() -> dict[str, str]:
    if not STORE_PATH.exists():
        return {}
    try:
        return json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SecretsError(f"{STORE_PATH} is corrupt: {exc}") from exc


def _save(data: dict[str, str]) -> None:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    # Harden UNCONDITIONALLY, on every write, BEFORE the secret lands -- so no
    # plaintext-adjacent file ever exists under ProgramData's default ACL, where
    # Users can read.
    #
    # This used to be gated on `fresh = not STORE_DIR.exists()`, computed before
    # the mkdir. That inverted the whole guarantee on the second attempt:
    # `_harden` REFUSES loudly rather than leave an unhardened store (see its
    # SecretsError below), but by the time it raises, `mkdir` has already created
    # the directory. The operator retries the command, `exists()` is now True,
    # hardening is SKIPPED, and the secret is written into the very directory the
    # previous call refused to write to -- reporting success. A loud failure that
    # becomes silent when you retry it is worse than one that never spoke.
    #
    # Existence was never a proxy for hardened, in either direction: a directory
    # pre-created by a restore, an installer step, or a bare `mkdir` would also
    # have skipped hardening forever.
    #
    # Doing it every time is safe and cheap: `icacls /inheritance:r /grant:r` is
    # idempotent, it is one local process spawn on a path that already does a
    # DPAPI round trip and a disk write, and secrets are written by hand, not in
    # a loop.
    _harden(STORE_DIR)
    tmp = STORE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, STORE_PATH)   # atomic; never a half-written store


def get_secret(name: str) -> str | None:
    blob = _load().get(name)
    return _unprotect(base64.b64decode(blob)) if blob else None


def set_secret(name: str, value: str) -> None:
    data = _load()
    data[name] = base64.b64encode(_protect(value)).decode("ascii")
    _save(data)


def delete_secret(name: str) -> bool:
    data = _load()
    if name not in data:
        return False
    del data[name]
    _save(data)
    return True


def list_secret_names() -> list[str]:
    return sorted(_load())


def store_location() -> str:
    return str(STORE_PATH)
