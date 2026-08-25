"""
Tests for the machine-scoped secret store (amended D-22).

The store replaced `keyring`/Credential Manager after Windows Hello-only sign-in
made the user-scoped design unusable -- see `ops/secrets.py` for the full
reasoning. It is hand-written ctypes over DPAPI, it holds every credential the
system has, and it was initially shipped with no direct tests at all. This file
closes that.

Every test redirects the store to a temp directory. A test that wrote to
C:\\ProgramData\\media-system would destroy the operator's real credentials, and
"the test suite deleted my production secrets" is not a recoverable class of
mistake.
"""

from __future__ import annotations

import base64
import json
import subprocess

import pytest

from ops import secrets


@pytest.fixture()
def temp_store(tmp_path, monkeypatch):
    """Point the module at a throwaway directory for the duration of one test."""
    store_dir = tmp_path / "media-system"
    monkeypatch.setattr(secrets, "STORE_DIR", store_dir)
    monkeypatch.setattr(secrets, "STORE_PATH", store_dir / "secrets.dat")
    return store_dir


def test_a_secret_round_trips(temp_store):
    secrets.set_secret("alpha", "hunter2")
    assert secrets.get_secret("alpha") == "hunter2"


def test_an_absent_secret_is_none_not_an_error(temp_store):
    """Callers branch on None. Raising would make 'not configured yet' -- an
    ordinary state during setup -- indistinguishable from a real failure."""
    assert secrets.get_secret("never_stored") is None


def test_the_plaintext_is_not_in_the_file(temp_store):
    """The whole point. If the value is readable in the blob, the encryption is
    decorative and every other test here is measuring the wrong thing."""
    secret = "postgresql://user:S3cr3tP4ss@host:5432/postgres"
    secrets.set_secret("supabase_db_url", secret)

    raw = secrets.STORE_PATH.read_bytes()
    assert secret.encode() not in raw
    assert b"S3cr3tP4ss" not in raw
    # Not merely absent from the JSON envelope -- absent from the decoded blob too.
    blob = base64.b64decode(json.loads(raw)["supabase_db_url"])
    assert b"S3cr3tP4ss" not in blob


def test_values_survive_a_second_process_reading_the_same_file(temp_store):
    """Machine scope is the entire reason for this module: a DIFFERENT process,
    under a different principal, must be able to decrypt. Same-process
    round-tripping would still pass if the scope were accidentally per-user, so
    it proves nothing about the property that matters."""
    secrets.set_secret("beta", "cross-process-value")
    code = (
        "import sys; sys.path.insert(0, r'%s');"
        "from ops import secrets;"
        "secrets.STORE_DIR = __import__('pathlib').Path(r'%s');"
        "secrets.STORE_PATH = secrets.STORE_DIR / 'secrets.dat';"
        "print(secrets.get_secret('beta'))"
    ) % (str(secrets.Path(__file__).resolve().parent.parent), str(temp_store))
    out = subprocess.run(
        [str(secrets.Path(__file__).resolve().parent.parent / ".venv/Scripts/python.exe"),
         "-c", code],
        capture_output=True, text=True, timeout=60,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "cross-process-value"


def test_overwriting_replaces_rather_than_duplicates(temp_store):
    secrets.set_secret("gamma", "first")
    secrets.set_secret("gamma", "second")
    assert secrets.get_secret("gamma") == "second"
    assert secrets.list_secret_names().count("gamma") == 1


def test_delete_removes_it_and_reports_whether_it_was_there(temp_store):
    secrets.set_secret("delta", "x")
    assert secrets.delete_secret("delta") is True
    assert secrets.get_secret("delta") is None
    # False rather than an exception: deleting something already absent is the
    # state the caller wanted, not an error.
    assert secrets.delete_secret("delta") is False


def test_other_secrets_survive_a_delete(temp_store):
    secrets.set_secret("keep", "kept")
    secrets.set_secret("drop", "dropped")
    secrets.delete_secret("drop")
    assert secrets.get_secret("keep") == "kept"


def test_a_corrupt_store_raises_rather_than_silently_returning_none(temp_store):
    """Returning None here would look exactly like 'not configured' and send the
    operator to re-store secrets that are actually still on disk."""
    secrets.set_secret("epsilon", "v")
    secrets.STORE_PATH.write_text("{ this is not json", encoding="utf-8")
    with pytest.raises(secrets.SecretsError, match="corrupt"):
        secrets.get_secret("epsilon")


def test_a_blob_from_another_machine_raises_a_useful_error(temp_store):
    """DPAPI cannot decrypt a blob produced by a different machine key -- which
    is precisely what makes a stolen disk useless. The error must say so, or the
    operator debugs the database instead of the store."""
    secrets.STORE_DIR.mkdir(parents=True, exist_ok=True)
    secrets.STORE_PATH.write_text(
        json.dumps({"zeta": base64.b64encode(b"not a real dpapi blob").decode()}),
        encoding="utf-8",
    )
    with pytest.raises(secrets.SecretsError, match="different machine|machine key"):
        secrets.get_secret("zeta")


def test_the_store_directory_is_not_world_readable(temp_store):
    """Machine scope puts the key in the OS, so the ciphertext is the only thing
    between an unprivileged process and the plaintext. If `Users` can read the
    file, the trade-off accepted in ops/secrets.py was never actually made."""
    secrets.set_secret("eta", "v")
    acl = subprocess.run(
        ["icacls", str(secrets.STORE_DIR)], capture_output=True, text=True, timeout=30
    ).stdout
    assert "SYSTEM" in acl, acl
    for over_broad in ("Everyone", "BUILTIN\\Users", "Authenticated Users"):
        assert over_broad not in acl, f"{over_broad} can reach the secret store:\n{acl}"


def test_a_pre_existing_directory_is_still_hardened_before_a_secret_lands(temp_store):
    """
    The retry path. `_harden` refuses loudly rather than leave an unhardened
    store -- but `mkdir` has already run by the time it raises, so the directory
    survives the refusal. If hardening were gated on the directory being NEW,
    the operator's retry would find it existing, SKIP hardening, and write the
    secret into exactly the directory the previous call refused to write to,
    reporting success. A loud failure that goes quiet when you retry it is worse
    than one that never spoke.

    Asserted by spying on `_harden` rather than by inspecting the resulting ACL.
    An ACL assertion looks stronger and is in fact weaker here: `tmp_path` already
    sits under a user-restricted profile directory, so the Users group is absent
    from the result whether hardening ran or not, and the test passes with the bug
    reintroduced. (Confirmed by mutation, which is why this note exists.) The
    directory's real ACL is covered by
    `test_the_store_directory_is_not_world_readable` against a genuinely fresh
    store; what is under test HERE is the one thing that regressed: whether
    hardening is reached at all on a non-fresh directory.
    """
    calls = []
    real_harden = secrets._harden
    secrets._harden = lambda directory: (calls.append(directory), real_harden(directory))[1]
    try:
        # Precondition: the directory exists BEFORE any secret is stored -- the
        # state left by a failed _harden, a bare mkdir, a restore, an installer.
        secrets.STORE_DIR.mkdir(parents=True, exist_ok=True)
        assert secrets.STORE_DIR.exists(), "precondition: the directory is NOT fresh"

        secrets.set_secret("retry", "v")

        assert calls, (
            "a secret was written into a PRE-EXISTING directory without hardening "
            "it first -- this is the retry after a failed _harden, and the store "
            "the previous call refused to write to just silently accepted one"
        )
        assert calls[0] == secrets.STORE_DIR
        assert secrets.get_secret("retry") == "v"

        # And every subsequent write too -- not just the first one to notice.
        calls.clear()
        secrets.set_secret("retry2", "v2")
        assert calls, "hardening was skipped on a later write"
    finally:
        secrets._harden = real_harden


def test_the_module_documents_why_machine_scope_was_chosen():
    """This weakened the isolation the brief originally specified. An undocumented
    security downgrade is one a future reader assumes was an oversight and
    'fixes' -- back into a design that cannot work on this machine."""
    text = (secrets.Path(__file__).resolve().parent.parent / "ops/secrets.py").read_text(
        encoding="utf-8"
    )
    assert "DevicePasswordLessBuildVersion" in text, "the forcing constraint is not recorded"
    assert "WHAT WOULD MAKE THIS WRONG" in text, "the limits of the trade-off are not recorded"
