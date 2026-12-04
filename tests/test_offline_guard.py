"""
D-0119: offline test mode actually blocks what it claims to.

Only meaningful with `MEDIA_TESTS_OFFLINE=1` (the guard is armed in
tests/conftest.py `pytest_sessionstart`); skipped otherwise. Every blocked
action is refused by the audit hook BEFORE it reaches the OS, so nothing here
opens the secret store, resolves a name or connects anywhere. 192.0.2.1 is
TEST-NET-1 (RFC 5737), never routed.
"""

from __future__ import annotations

import pathlib
import socket
import subprocess
import sys
import tempfile

import pytest

from tests import _offline_guard
from tests._offline_guard import OfflineViolation

pytestmark = pytest.mark.skipif(
    not _offline_guard.enabled(), reason="run with MEDIA_TESTS_OFFLINE=1"
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_the_guard_is_armed():
    assert _offline_guard._state["armed"]


def test_secret_store_reads_fail_loudly():
    from ops import secrets

    with pytest.raises(OfflineViolation):
        secrets.get_secret("supabase_db_url_test")
    with pytest.raises(OfflineViolation):
        open(pathlib.Path(secrets.STORE_DIR) / "secrets.dat", "rb")  # noqa: SIM115


def test_network_and_database_connections_fail_loudly():
    with pytest.raises(OfflineViolation):
        socket.create_connection(("192.0.2.1", 5432), timeout=1)
    with pytest.raises(OfflineViolation):
        socket.getaddrinfo("db.example.invalid", 5432)
    import psycopg

    with pytest.raises(OfflineViolation):
        psycopg.connect("postgresql://u@192.0.2.1:5432/x")
    with pytest.raises(OfflineViolation):
        psycopg.Connection.connect("postgresql://u@192.0.2.1:5432/x")


def test_subprocesses_fail_loudly():
    with pytest.raises(OfflineViolation):
        subprocess.run([sys.executable, "-c", "pass"], check=False)


def test_writes_outside_the_temp_folder_fail_and_inside_it_succeed(tmp_path):
    with pytest.raises(OfflineViolation):
        open(REPO_ROOT / "tests" / "_offline_probe.txt", "w")  # noqa: SIM115
    with pytest.raises(OfflineViolation):
        (REPO_ROOT / "tests" / "_offline_probe_dir").mkdir()
    (tmp_path / "ok.txt").write_text("made-up", encoding="utf-8")
    scratch = pathlib.Path(tempfile.mkdtemp())
    assert str(scratch).startswith(str(pathlib.Path(tempfile.gettempdir())))
    # tempfile now lands inside pytest's base temp (tmp_path's parent).
    assert pathlib.Path(tempfile.gettempdir()).is_relative_to(tmp_path.parent)
