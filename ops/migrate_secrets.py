"""
Move the secret store (and the C2PA signing material) to another machine.

WHY THIS EXISTS. `secrets.dat` is DPAPI machine-scoped (ops/secrets.py): it
decrypts only on the OS install that wrote it, so copying the file to a new PC
yields nothing. Migration therefore means: decrypt here, carry the plaintext
across inside a DIFFERENT envelope, re-encrypt with the new machine's key there.

THE ENVELOPE. AES-256-GCM, key derived with scrypt from a random 24-word-ish
passphrase. The passphrase is written to a SEPARATE file and never printed, so
it does not land in a terminal transcript or a Claude session log. Carry the two
files over separately if you can; either one alone is useless.

The C2PA signer key and chain (REQ-002: every post's AI disclosure is signed
with them) travel in the same bundle because the private key is as sensitive as
any token, and a plain file copy would leave it lying in a Downloads folder.

    python -m ops.migrate_secrets export --out <dir>
    python -m ops.migrate_secrets import <bundle> --passphrase-file <file>

Import OVERWRITES same-named secrets on the target and refuses to overwrite
existing C2PA files unless --force is given.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import secrets as _rand
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from ops.secrets import STORE_DIR, _harden, get_secret, list_secret_names, set_secret

C2PA_DIR = STORE_DIR / "c2pa"
FORMAT = "media-system-secrets/1"


def _key(passphrase: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(passphrase.encode())


def export(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "format": FORMAT,
        "secrets": {name: get_secret(name) for name in list_secret_names()},
        "c2pa": {
            p.name: base64.b64encode(p.read_bytes()).decode("ascii")
            for p in sorted(C2PA_DIR.glob("*")) if p.is_file()
        },
    }
    passphrase = "-".join(_rand.token_urlsafe(6) for _ in range(6))
    salt, nonce = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(passphrase, salt)).encrypt(nonce, json.dumps(payload).encode(), FORMAT.encode())
    bundle = out_dir / "media-secrets.bundle"
    bundle.write_bytes(FORMAT.encode() + b"\n" + salt + nonce + ct)
    (out_dir / "media-secrets.passphrase.txt").write_text(passphrase + "\n", encoding="utf-8")
    print(f"exported {len(payload['secrets'])} secrets and {len(payload['c2pa'])} C2PA files")
    print(f"  bundle:     {bundle}")
    print(f"  passphrase: {out_dir / 'media-secrets.passphrase.txt'}  (not printed on purpose)")
    print("Delete both files from every machine once the import has been verified.")


def _read(bundle: Path, passphrase: str) -> dict:
    raw = bundle.read_bytes()
    header, _, rest = raw.partition(b"\n")
    if header.decode(errors="replace") != FORMAT:
        sys.exit(f"{bundle} is not a {FORMAT} bundle")
    salt, nonce, ct = rest[:16], rest[16:28], rest[28:]
    try:
        return json.loads(AESGCM(_key(passphrase, salt)).decrypt(nonce, ct, FORMAT.encode()))
    except Exception:  # noqa: BLE001 -- InvalidTag says nothing more useful
        sys.exit("decryption failed: wrong passphrase or damaged bundle")


def import_(bundle: Path, passphrase: str, force: bool) -> None:
    payload = _read(bundle, passphrase)
    existing = [n for n in payload["c2pa"] if (C2PA_DIR / n).exists()]
    if existing and not force:
        sys.exit(f"C2PA files already present ({', '.join(existing)}); rerun with --force")
    for name, value in payload["secrets"].items():
        if value is not None:
            set_secret(name, value)   # re-encrypts with THIS machine's DPAPI key
    _harden(STORE_DIR)                # c2pa/ inherits the store's ACL
    C2PA_DIR.mkdir(parents=True, exist_ok=True)
    for name, b64 in payload["c2pa"].items():
        (C2PA_DIR / name).write_bytes(base64.b64decode(b64))
    missing = [n for n in payload["secrets"] if get_secret(n) != payload["secrets"][n]]
    if missing:
        sys.exit(f"round-trip check FAILED for: {', '.join(missing)}")
    print(f"imported {len(payload['secrets'])} secrets (round-trip verified) "
          f"and {len(payload['c2pa'])} C2PA files into {STORE_DIR}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ops.migrate_secrets")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--out", type=Path, required=True)
    i = sub.add_parser("import")
    i.add_argument("bundle", type=Path)
    i.add_argument("--passphrase-file", type=Path)
    i.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "export":
        export(a.out)
    else:
        pw = (a.passphrase_file.read_text(encoding="utf-8").strip() if a.passphrase_file
              else getpass.getpass("bundle passphrase: "))
        import_(a.bundle, pw, a.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
