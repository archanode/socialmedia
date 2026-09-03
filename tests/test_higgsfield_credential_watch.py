"""
The rotation-window crash battery: every way the credential file can betray us.

The risk this exists for
------------------------
`higgsfield auth login` writes a 24-hour access token and a refresh token as
plaintext JSON, and the CLI REWRITES THAT FILE IN PLACE with no transactional
guarantee. Rotation is `[V]` -- measured 2026-09-03, when a plain read-only
`workspace list` came back with both fingerprints changed. Whether the
predecessor refresh token is INVALIDATED on rotation (true single-use) is
**UNCONFIRMED** and is not asserted anywhere in this file; it is designed for
pessimistically because the engineering response is identical either way.

If a crash lands inside that in-place rewrite, the account is lost until a human
re-authenticates in a browser -- and an unattended system at 3am has no human.
We cannot make the CLI's write atomic. What we can do is guarantee the loss is
DETECTED rather than silent, which is the same guarantee
`connectors/tiktok_oauth.py` settles for and for the same reason: there, our
code initiates the refresh and can write an intent marker before the POST; here
the CLI decides on its own when to rotate, so there is no "before" to hook.
A before/after fingerprint around every invocation is what is left.

Why the after-snapshot must be in a `finally`, and why success-only is not proof
--------------------------------------------------------------------------------
A crash inside the rotation window is exactly the event most likely to ALSO
produce a nonzero exit. The two failures are CORRELATED, not independent, so a
watch that only inspects calls that returned is decorative precisely where it is
supposed to earn its place.

03-01 already measured that removing the `finally` leaves the success-path
rotation test GREEN. So a success-only battery is not evidence, and this file
does not write one: every scenario below is run TWICE, once with a wrapped call
that returns and once with a wrapped call that raises, and the raising half is
what a non-`finally` wrapper fails.

Synthetic tokens only
---------------------
No fixture here contains real credential material, and none of these tests reads
`C:\\Users\\dangh\\.config\\higgsfield\\credentials.json`. A test that wrote
there could destroy the operator's live session; one that merely read it would
be asserting against a file the CLI rewrites underneath it.
"""

from __future__ import annotations

import json
import types

import pytest

from generation import higgsfield_cli
from generation.higgsfield_cli import (
    CredentialsTorn,
    _fingerprint,
    call_with_credential_watch,
)

#: Synthetic, and distinctive enough that a substring scan cannot produce a
#: false negative by accident -- a token like "abc" would appear in unrelated
#: text and make the leak scan meaningless.
ACCESS_1 = "synthetic-access-token-QQQ111-zzz-do-not-log-me"
REFRESH_1 = "synthetic-refresh-token-WWW222-yyy-do-not-log-me"
ACCESS_2 = "synthetic-access-token-EEE333-xxx-rotated"
REFRESH_2 = "synthetic-refresh-token-RRR444-www-rotated"

TORN_JSON = '{"access_token": "half-writ'


class Boom(RuntimeError):
    """The wrapped call's own failure, distinguishable from the watch's."""


@pytest.fixture()
def creds(tmp_path, monkeypatch):
    """A credential file this test owns, in place of the operator's real one."""
    path = tmp_path / "credentials.json"

    def write(
        access: str = ACCESS_1,
        refresh: str = REFRESH_1,
        expires_at: int = 1788471863,
    ) -> None:
        path.write_text(
            json.dumps(
                {
                    "access_token": access,
                    "refresh_token": refresh,
                    "expires_at": expires_at,
                    "token_type": "Bearer",
                }
            ),
            encoding="utf-8",
        )

    write()
    monkeypatch.setattr(higgsfield_cli, "CRED_PATH", path)
    return types.SimpleNamespace(path=path, write=write)


@pytest.fixture()
def events(monkeypatch):
    """Capture what the watch would have written, without a database."""
    captured: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        higgsfield_cli,
        "_log",
        lambda conn, category, **detail: captured.append((category, detail)),
    )
    return captured


class Conn:
    """A non-None stand-in; the watch only checks that a connection exists."""


def categories(events) -> list[str]:
    return [category for category, _ in events]


# ---------------------------------------------------------------------------
# The `finally` contract, run against BOTH outcomes of the wrapped call.
#
# `raises=True` is the half that matters. A wrapper that takes its after
# snapshot on the straight-line success path -- which is what 03-RESEARCH
# Pattern 2's example code does -- passes every `raises=False` row below and
# fails every `raises=True` one.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raises", [False, True])
def test_a_rotation_is_detected_whether_or_not_the_call_survived(creds, events, raises):
    """
    HARD REQUIREMENT: no alternative contract is accepted here.

    A crash inside the CLI's rotation window is correlated with a nonzero exit,
    so the raising row is not an edge case -- it is the main case.
    """

    def rotate():
        creds.write(access=ACCESS_2, refresh=REFRESH_2)
        if raises:
            raise Boom("the CLI died mid-rotation")
        return "ok"

    if raises:
        with pytest.raises(Boom):
            call_with_credential_watch(rotate, conn=Conn(), context="unit")
    else:
        assert call_with_credential_watch(rotate, conn=Conn(), context="unit") == "ok"

    assert categories(events) == ["higgsfield.credential_rotated"]
    detail = events[0][1]
    assert detail["before"]["refresh_fp"] != detail["after"]["refresh_fp"]
    assert detail["call_raised"] == ("Boom" if raises else None), (
        "the event must record whether the wrapped call also failed -- a "
        "rotation during a crash is a different incident from a clean one"
    )


@pytest.mark.parametrize("raises", [False, True])
def test_a_torn_file_pages_whether_or_not_the_call_survived(creds, events, raises):
    """A half-written credential is the signature of a crash mid-rewrite."""

    def tear():
        creds.path.write_text(TORN_JSON, encoding="utf-8")
        if raises:
            raise Boom("the CLI died mid-rotation")
        return "ok"

    with pytest.raises(CredentialsTorn) as excinfo:
        call_with_credential_watch(tear, conn=Conn(), context="unit")

    assert "unreadable" in str(excinfo.value)
    assert "do not retry" in str(excinfo.value).lower()
    assert categories(events) == ["higgsfield.credential_torn"]


@pytest.mark.parametrize("raises", [False, True])
def test_a_DELETED_file_is_the_same_detection_class_as_a_torn_one(
    creds, events, raises
):
    """
    Missing and torn are ONE class: the credential is gone, page, do not retry.

    This is the failure the watch got wrong. `_snapshot` reports a missing file
    as `{"present": False}` rather than as unreadable, so a file that VANISHED
    across a call fell through to the difference branch and was logged as
    `higgsfield.credential_rotated` -- a reassuring event name for an account
    that had just become unusable, and one that an alert rule tuned to ignore
    routine rotations would swallow entirely.
    """

    def delete():
        creds.path.unlink()
        if raises:
            raise Boom("the CLI died and took the file with it")
        return "ok"

    with pytest.raises(CredentialsTorn):
        call_with_credential_watch(delete, conn=Conn(), context="unit")

    assert categories(events) == ["higgsfield.credential_torn"], (
        "a vanished credential must not be reported as a rotation"
    )


def test_a_torn_file_is_never_retried(creds, events):
    """
    Retrying against a half-written credential is how a recoverable incident
    becomes a lost account. The watch must call `fn` exactly once.
    """
    calls: list[int] = []

    def tear():
        calls.append(1)
        creds.path.write_text(TORN_JSON, encoding="utf-8")

    with pytest.raises(CredentialsTorn):
        call_with_credential_watch(tear, conn=Conn(), context="unit")

    assert calls == [1]


def test_the_torn_error_chains_the_wrapped_calls_exception(creds):
    """
    Losing "the CLI failed with X" to report only "the credential file is torn"
    would hide the cause behind the symptom, and the cause is what an operator
    needs at 3am. `raise ... from exc`, never `from None`.

    Asserted on `__cause__` structurally, not on the message: a message can be
    reworded without anyone noticing the chain was dropped.
    """

    def tear_and_fail():
        creds.path.write_text(TORN_JSON, encoding="utf-8")
        raise Boom("hf.exe exited 1")

    with pytest.raises(CredentialsTorn) as excinfo:
        call_with_credential_watch(tear_and_fail, context="unit")

    assert isinstance(excinfo.value.__cause__, Boom)
    assert "hf.exe exited 1" in str(excinfo.value.__cause__)


# ---------------------------------------------------------------------------
# Telling the routine event apart from the dangerous one
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raises", [False, True])
def test_an_access_refresh_alone_is_logged_DISTINCTLY_from_a_full_rotation(
    creds, events, raises
):
    """
    The refresh token surviving is the whole difference.

    An access token renewed against an UNCHANGED refresh token is the routine
    hourly event; a refresh token that changed is the one that can strand the
    account if a crash lands in its window (REQ-015). Logging both as
    `credential_rotated` buries the dangerous event inside the noise of the
    routine one -- and an operator who mutes the noisy category mutes both.
    """

    def refresh_access_only():
        creds.write(access=ACCESS_2, refresh=REFRESH_1, expires_at=1788475555)
        if raises:
            raise Boom("died after renewing the access token")
        return "ok"

    if raises:
        with pytest.raises(Boom):
            call_with_credential_watch(refresh_access_only, conn=Conn(), context="unit")
    else:
        call_with_credential_watch(refresh_access_only, conn=Conn(), context="unit")

    assert categories(events) == ["higgsfield.access_token_refreshed"]
    detail = events[0][1]
    assert detail["before"]["refresh_fp"] == detail["after"]["refresh_fp"]
    assert detail["before"]["access_fp"] != detail["after"]["access_fp"]


def test_nothing_is_logged_when_nothing_changed(creds, events):
    """A watch that fired on every call would train an operator to ignore it."""
    assert call_with_credential_watch(lambda: "ok", conn=Conn(), context="unit") == "ok"
    assert events == []


def test_an_already_torn_file_that_stays_torn_does_not_page(creds, events):
    """
    The BEFORE snapshot must not be the thing that fails a call.

    If the file was already unreadable when we started, the useful signal is
    that it stayed that way -- and whatever broke it happened outside this
    call's window, so attributing it here would send an operator to the wrong
    place. `health_check`/`ensure_workspace` are what refuse in that state.
    """
    creds.path.write_text(TORN_JSON, encoding="utf-8")
    call_with_credential_watch(lambda: "ok", conn=Conn(), context="unit")
    assert events == []


def test_a_fresh_login_creating_the_file_is_not_a_rotation(creds, events):
    """
    MISSING -> USABLE is `higgsfield auth login` doing its job. Calling it a
    rotation would report a token that never existed as having changed.
    """
    creds.path.unlink()
    call_with_credential_watch(
        lambda: creds.write(), conn=Conn(), context="auth login"
    )
    assert events == []


# ---------------------------------------------------------------------------
# T-03-07: the telemetry must leak nothing
# ---------------------------------------------------------------------------


def _walk(node):
    """Every scalar anywhere in a nested structure, as a string."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield str(key)
            yield from _walk(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item)
    else:
        yield str(node)


@pytest.mark.parametrize("raises", [False, True])
def test_no_event_payload_contains_a_substring_of_any_token(
    creds, events, capsys, raises
):
    """
    G-02-2's lesson applied to the new credential surface: "no verb prints a
    token" is a promise, and a promise gets a scan, not a comment.

    Scans the event payloads AND stdout/stderr. The vacuity guard matters as
    much as the scan -- a watch that logged nothing at all would pass a
    leak test trivially, so the fingerprints are asserted PRESENT and asserted
    to be the ones `_fingerprint` produces.
    """

    def rotate():
        creds.write(access=ACCESS_2, refresh=REFRESH_2)
        if raises:
            raise Boom("died mid-rotation")

    if raises:
        with pytest.raises(Boom):
            call_with_credential_watch(rotate, conn=Conn(), context="unit")
    else:
        call_with_credential_watch(rotate, conn=Conn(), context="unit")

    haystack = "\n".join(_walk(events))
    captured = capsys.readouterr()
    haystack += "\n" + captured.out + "\n" + captured.err

    for secret in (ACCESS_1, REFRESH_1, ACCESS_2, REFRESH_2):
        assert secret not in haystack, "a raw token reached the telemetry"
        # The tail alone, in case a truncating logger kept only part of it. A
        # 24-character fragment of a token is still credential material.
        assert secret[-24:] not in haystack

    # Vacuity guard: the event must actually carry the fingerprints it claims.
    detail = events[0][1]
    assert detail["after"]["refresh_fp"] == _fingerprint(REFRESH_2)
    assert detail["before"]["refresh_fp"] == _fingerprint(REFRESH_1)


def test_the_fingerprint_is_not_reversible_and_still_discriminates():
    """
    `sha256(value)[:16]`: enough to answer "is this the same token as before"
    in a log line, useless to anyone who reads the log.
    """
    assert _fingerprint(REFRESH_1) != _fingerprint(REFRESH_2)
    assert _fingerprint(REFRESH_1) == _fingerprint(REFRESH_1)
    assert len(_fingerprint(REFRESH_1)) == 16
    assert REFRESH_1 not in _fingerprint(REFRESH_1)
    assert _fingerprint(None) is None
    assert _fingerprint("") is None


def test_the_torn_page_message_names_the_recovery_and_carries_no_token(creds):
    """
    The exception message is the single most likely thing to be logged
    verbatim, so it is both the highest-value place to put the recovery step
    and the highest-risk place to leak.
    """

    def tear():
        creds.path.write_text(TORN_JSON, encoding="utf-8")

    with pytest.raises(CredentialsTorn) as excinfo:
        call_with_credential_watch(tear, context="generate create")

    message = str(excinfo.value)
    assert "higgsfield auth login" in message, "an operator needs the way out"
    assert "generate create" in message, "and which call was in flight"
    for secret in (ACCESS_1, REFRESH_1):
        assert secret not in message


# ---------------------------------------------------------------------------
# The watch must never become the reason a call fails
# ---------------------------------------------------------------------------


def test_a_logging_failure_does_not_mask_the_call_it_describes(creds, monkeypatch):
    """
    A dead pool connection at exactly the moment a token rotated would
    otherwise convert an observation into an outage -- and would do it inside a
    `finally`, where the raised exception REPLACES whatever the wrapped call was
    already failing with. That is how the real cause disappears.
    """

    def explode(*args, **kwargs):
        raise RuntimeError("the connection pool is dead")

    monkeypatch.setattr(higgsfield_cli, "log_event", explode, raising=False)
    monkeypatch.setattr("db.client.log_event", explode, raising=False)

    def rotate_then_fail():
        creds.write(access=ACCESS_2, refresh=REFRESH_2)
        raise Boom("hf.exe exited 1")

    with pytest.raises(Boom):
        call_with_credential_watch(rotate_then_fail, conn=Conn(), context="unit")


def test_the_watch_returns_the_wrapped_calls_value_untouched(creds):
    """It is a watch, not a filter."""
    sentinel = {"credits": 0.12}
    assert call_with_credential_watch(lambda: sentinel) is sentinel


def test_a_BaseException_still_gets_the_file_checked(creds, events):
    """
    `KeyboardInterrupt` and `subprocess.TimeoutExpired` are the realistic ways
    an unattended run dies mid-call, and `KeyboardInterrupt` does not subclass
    `Exception`. A watch that caught only `Exception` would miss the shutdown
    path -- which is precisely when a half-written file is most likely.
    """

    def rotate_then_interrupt():
        creds.write(access=ACCESS_2, refresh=REFRESH_2)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        call_with_credential_watch(rotate_then_interrupt, conn=Conn(), context="unit")

    assert categories(events) == ["higgsfield.credential_rotated"]


def test_the_watch_works_without_a_database(creds):
    """
    `conn` is optional so a health check with no pool can still be watched. The
    detection must not depend on being able to record it.
    """

    def tear():
        creds.path.write_text(TORN_JSON, encoding="utf-8")

    with pytest.raises(CredentialsTorn):
        call_with_credential_watch(tear)  # no conn at all
