"""
G-02-2: the TikTok OAuth CLI's own claim about its output.

`connectors.tiktok_oauth.main()`'s argparse description promises, in the text an
operator reads first:

    "No verb ever prints a token value."

That was TRUE at HEAD when UAT test 3 checked it by hand -- every print/log site
touching a token routes through `_fingerprint()`. Nothing KEPT it true. An added
`print(access_token)` would have left the suite green while the `--help` text
went on promising the opposite: the program making a false claim about itself,
in the one place an operator would look to check. Recorded as G-02-2 in
`02-UAT.md`; this module closes it.

Why a separate file from `test_tiktok_oauth.py`
-----------------------------------------------
That module proves REQ-015's token LIFECYCLE -- rotation, crash detection,
persistence -- against a live database. This one proves a property of the CLI's
OUTPUT and needs no database at all. Keeping them apart means these tests stay
runnable when the suite's DB half cannot safely run (see G-02-1: the suite
shares one Supabase project with the running orchestrator).

Two design choices, both deliberate
------------------------------------
1. **A property, not an inventory.** These tests do not enumerate the module's
   print sites and assert each one is safe -- that inventory goes stale the
   moment somebody adds a print. They plant SENTINEL token values in every
   source a verb could draw one from (the secret store, the transport response,
   the lifecycle's held token) and assert the sentinel reaches neither stdout nor
   stderr. A new print site is covered the day it is written, without anyone
   remembering to extend a list.

2. **Each test also asserts the verb PRODUCED its expected output.** A test that
   only asserts absence passes perfectly against a verb that prints nothing at
   all -- or that crashed before reaching the print. This project has been bitten
   by exactly that shape once already: CR-03's first regression test passed
   against the unguarded code because it raised before reaching the guard it
   claimed to protect, and only the mutation run caught it. So every case below
   pins a positive marker too. Absence of the token is only meaningful alongside
   presence of the output.
"""

from __future__ import annotations

import argparse
import contextlib
import json

import pytest

import connectors.tiktok_oauth as tiktok_oauth

OPEN_ID = "mock-open-id"

#: Distinctive enough that a substring hit cannot be a coincidence, and shaped
#: like the real thing (TikTok's tokens are long opaque strings).
SENTINEL_ACCESS = "SENTINELacc-6f1d2c9b84e7a05fSENTINEL"
SENTINEL_REFRESH = "SENTINELref-3a8e05c7d21b9f64SENTINEL"

#: Planted where a SECOND token could enter: the value the transport issues on
#: rotation, distinct from the one already held.
SENTINEL_ROTATED = "SENTINELrot-b92c47e0a1d85f36SENTINEL"

SENTINELS = (SENTINEL_ACCESS, SENTINEL_REFRESH, SENTINEL_ROTATED)

#: Every verb the parser exposes. `test_every_verb_is_covered` reads the parser
#: itself and compares, so a verb added without an output test fails the suite --
#: the drift guard for this whole module. Kept as a literal deliberately: a list
#: derived from the parser would agree with it by construction and guard nothing.
CLI_VERBS = ("authorize", "rotate", "status", "verify-persisted")


def _assert_no_token(capsys):
    """Return (out, err) after asserting no sentinel appears in either stream."""
    captured = capsys.readouterr()
    blob = captured.out + captured.err
    for sentinel in SENTINELS:
        assert sentinel not in blob, (
            "a raw token value reached the CLI's output, which breaks the claim "
            "main()'s own --help text makes: 'No verb ever prints a token "
            f"value.'\nsentinel: {sentinel}\noutput:\n{blob}"
        )
    return captured.out, captured.err


class _FakeConn:
    """Enough connection for the verbs; they never reach real SQL here."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeLifecycle:
    """
    A TokenLifecycle that HOLDS the sentinels.

    Every accessor a verb calls returns something carrying a real token value, so
    a verb that prints what it is handed will fail these tests. The fingerprints
    it reports are the truncated-hash form the module actually uses, so the
    positive assertions pin the SAFE representation rather than merely the
    absence of the unsafe one.
    """

    def __init__(self, *, marker=None, verify_ok=True):
        self.generation = 3
        self._marker = marker
        self._verify_ok = verify_ok
        self.refreshed = False

    def held_refresh(self):
        return SENTINEL_REFRESH

    def marker(self, _conn):
        return self._marker

    def recover(self, _conn, _transport):
        self._marker = None

    def refresh(self, _conn, _transport):
        self.refreshed = True
        self.generation += 1

    def seed(self, _conn, _payload):
        return None

    def status(self, _conn):
        return {
            "configured": True,
            "open_id": OPEN_ID,
            "generation": self.generation,
            "access_expires_at": "2026-09-01T00:00:00+00:00",
            "refresh_expires_at": "2027-08-28T00:00:00+00:00",
            "db_token_expires_at": "2026-09-01T00:00:00+00:00",
            "marker_pending": self._marker is not None,
            "marker_attempt_id": self._marker,
            "held_refresh_fingerprint": tiktok_oauth._fingerprint(SENTINEL_REFRESH),
            "last_issued_fingerprint": tiktok_oauth._fingerprint(SENTINEL_REFRESH),
        }

    def verify_persisted(self, _conn):
        return {
            "ok": self._verify_ok,
            # Shaped like the REAL thing. Production `verify_persisted`
            # (connectors/tiktok_oauth.py:882-893) builds its reasons from
            # fingerprints and a marker attempt id -- never a token value -- so a
            # fake that planted raw tokens here would be asserting the verb
            # SANITIZES its input, which it does not and does not claim to.
            # See the note on the failure-path test below: this half of the
            # contract is upheld by the producer, not by the verb.
            "reasons": (
                []
                if self._verify_ok
                else [
                    "held refresh does not match the last issued "
                    f"(held {tiktok_oauth._fingerprint(SENTINEL_REFRESH)}, "
                    f"issued {tiktok_oauth._fingerprint(SENTINEL_ROTATED)})",
                ]
            ),
            "held_refresh_fingerprint": tiktok_oauth._fingerprint(SENTINEL_REFRESH),
            "last_issued_fingerprint": tiktok_oauth._fingerprint(SENTINEL_ROTATED),
            "marker_pending": self._marker is not None,
        }


@pytest.fixture()
def cli(monkeypatch):
    """
    Wire the verbs to fakes holding the sentinels, with no database.

    Deliberately requests NO db fixture. These are output assertions over
    `main()`; a live connection would add nothing and would put this module back
    in contention with the running orchestrator (G-02-1).
    """
    fake = _FakeLifecycle()

    monkeypatch.setattr("db.client.get_conn", lambda *a, **k: _FakeConn())
    monkeypatch.setattr(tiktok_oauth, "_lifecycle", lambda *a, **k: fake)
    monkeypatch.setattr(tiktok_oauth, "resolve_account", lambda *a, **k: 1)
    monkeypatch.setattr(
        tiktok_oauth,
        "get_secret",
        lambda *_a, **_k: json.dumps(
            {
                "open_id": OPEN_ID,
                "access_token": SENTINEL_ACCESS,
                "refresh_token": SENTINEL_REFRESH,
            }
        ),
    )
    monkeypatch.setattr(tiktok_oauth, "set_secret", lambda *_a, **_k: None)
    monkeypatch.setattr(
        tiktok_oauth,
        "live_transport",
        lambda *_a, **_k: {
            "access_token": SENTINEL_ACCESS,
            "refresh_token": SENTINEL_ROTATED,
        },
    )
    return fake


def test_status_prints_fingerprints_and_never_a_token(cli, capsys):
    """`status`'s own help text says "no token values" outright."""
    assert tiktok_oauth.main(["status"]) == 0
    out, _err = _assert_no_token(capsys)

    # Positive half: it really did print the status block, and the SAFE form of
    # the token is present. Without this the test passes on a silent verb.
    assert "held_refresh_fingerprint" in out
    assert tiktok_oauth._fingerprint(SENTINEL_REFRESH) in out


def test_rotate_reports_the_change_as_a_boolean_and_fingerprints(cli, capsys):
    """
    `rotate` HANDLES two token values at once -- the one held before and the one
    issued after -- so it is the likeliest verb to print one.
    """
    assert tiktok_oauth.main(["rotate"]) == 0
    out, _err = _assert_no_token(capsys)

    assert cli.refreshed, "the verb must have actually rotated, or this proves nothing"
    assert "refresh token rotated:" in out
    assert "generation 3 -> 4" in out


def test_rotate_recovers_a_pending_marker_without_printing_a_token(
    monkeypatch, capsys
):
    """The marker-pending branch prints an extra line; cover it too."""
    fake = _FakeLifecycle(marker="attempt-7")
    monkeypatch.setattr("db.client.get_conn", lambda *a, **k: _FakeConn())
    monkeypatch.setattr(tiktok_oauth, "_lifecycle", lambda *a, **k: fake)
    monkeypatch.setattr(tiktok_oauth, "live_transport", lambda *_a, **_k: {})

    assert tiktok_oauth.main(["rotate"]) == 0
    out, _err = _assert_no_token(capsys)
    assert "marker is pending" in out


def test_verify_persisted_prints_fingerprints_and_never_a_token(cli, capsys):
    assert tiktok_oauth.main(["verify-persisted"]) == 0
    out, _err = _assert_no_token(capsys)

    assert "verify-persisted: OK" in out
    assert tiktok_oauth._fingerprint(SENTINEL_REFRESH) in out


def test_verify_persisted_failure_reasons_go_to_stderr_without_a_token(
    monkeypatch, capsys
):
    """
    The failure path, which prints to stderr as well as stdout.

    A conduit worth naming, found while writing this test. `cmd_verify_persisted`
    prints each reason string VERBATIM:

        for line in result["reasons"]:
            print("  FAIL: %s" % line, file=sys.stderr)

    So on this path the no-token promise is upheld by the PRODUCER, not by the
    verb. It holds today because `verify_persisted` builds every reason out of
    fingerprints and a marker attempt id (tiktok_oauth.py:882-893) -- verified,
    not assumed. But the verb sanitizes nothing, so a future reason string that
    interpolated a raw token would leak straight through, and no amount of
    testing the VERB would catch it.

    This test deliberately does NOT plant raw tokens in `reasons` to force a
    failure: that would assert the verb sanitizes its input, which it does not
    do and does not claim to. It asserts the realistic shape instead. The
    producer's half of the contract is stated here so the next person to add a
    reason string knows they are inside it.
    """
    fake = _FakeLifecycle(verify_ok=False)
    monkeypatch.setattr("db.client.get_conn", lambda *a, **k: _FakeConn())
    monkeypatch.setattr(tiktok_oauth, "_lifecycle", lambda *a, **k: fake)

    assert tiktok_oauth.main(["verify-persisted"]) == 1
    captured = capsys.readouterr()
    assert "verify-persisted: FAILED" in captured.out
    assert "FAIL:" in captured.err, "the reasons must actually have been printed"

    for sentinel in SENTINELS:
        assert sentinel not in captured.out + captured.err, (
            "verify-persisted echoed a raw token through a FAILURE reason. The "
            "reason strings are free text built next to the token values; they "
            "are inside the no-token contract, not outside it."
        )


def test_authorize_seeds_without_printing_the_granted_tokens(monkeypatch, capsys):
    """
    `authorize` receives the initial grant, so it holds a freshly issued access
    AND refresh token in a local variable at the moment it prints. It prints
    `open_id` and `scope`, which are identifiers, not credentials.
    """
    fake = _FakeLifecycle()
    monkeypatch.setattr("db.client.get_conn", lambda *a, **k: _FakeConn())
    monkeypatch.setattr(tiktok_oauth, "resolve_account", lambda *a, **k: 1)
    monkeypatch.setattr(tiktok_oauth, "TokenLifecycle", lambda *a, **k: fake)
    monkeypatch.setattr(tiktok_oauth, "set_secret", lambda *_a, **_k: None)
    monkeypatch.setattr(
        tiktok_oauth,
        "consent_url",
        lambda state: f"https://example.test/?state={state}",
    )
    monkeypatch.setattr(
        tiktok_oauth,
        "exchange_code",
        lambda _code: {
            "open_id": OPEN_ID,
            "scope": "video.publish",
            "access_token": SENTINEL_ACCESS,
            "refresh_token": SENTINEL_REFRESH,
        },
    )
    monkeypatch.setattr(tiktok_oauth, "validate_token_payload", lambda p: p)

    # `code` positional supplied, so the verb never reaches its input() prompts.
    assert tiktok_oauth.main(["authorize", "code=abc123&state=zz"]) == 0
    out, _err = _assert_no_token(capsys)

    assert "Seeded open_id=" in out, "the verb must have reached its seed print"


def test_authorize_refuses_an_unparseable_paste_without_echoing_it(
    monkeypatch, capsys
):
    """
    The error path prints a message ABOUT the paste, never the paste itself.

    The input is a real redirect that carries no `code` -- the shape TikTok
    returns when consent is DENIED -- with a token-like value in `state`, so
    something secret-shaped is in scope at the moment the refusal prints.

    Note on what a bare paste does, learned while writing this: `parse_callback`
    treats ANY non-http string as the code itself (tiktok_oauth.py:480-481), so
    pasting a token would not reach this branch at all -- it would become the
    `code` and be sent to the token endpoint. That is not an output leak and so
    not G-02-2's business, but it is why this case uses a URL rather than a bare
    string to reach the refusal.
    """
    monkeypatch.setattr(
        tiktok_oauth,
        "consent_url",
        lambda state: f"https://example.test/?state={state}",
    )
    monkeypatch.setattr(tiktok_oauth, "set_secret", lambda *_a, **_k: None)

    denied = (
        "https://media-agency-ops.vercel.app/callback"
        f"?error=access_denied&state={SENTINEL_REFRESH}"
    )
    assert tiktok_oauth.main(["authorize", denied]) == 1
    _out, err = _assert_no_token(capsys)
    assert "no code found in what you pasted" in err


def test_every_verb_is_covered_by_a_no_token_test():
    """
    The drift guard. A verb added to the parser without an output test would
    otherwise inherit the `--help` promise while nothing checked it -- precisely
    how G-02-2 arose in the first place.

    Reads the parser itself rather than trusting a hand-kept list, so it cannot
    go stale the way the thing it guards did.
    """
    parser_verbs: set[str] = set()
    original = argparse.ArgumentParser.parse_args

    def _capture(self, args=None, namespace=None):
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                parser_verbs.update(action.choices)
        return original(self, args, namespace)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(argparse.ArgumentParser, "parse_args", _capture)
        with contextlib.suppress(SystemExit):
            tiktok_oauth.main([])

    assert parser_verbs == set(CLI_VERBS), (
        f"the CLI's verbs changed: parser has {sorted(parser_verbs)}, this module "
        f"covers {sorted(CLI_VERBS)}. Every verb inherits main()'s 'No verb ever "
        f"prints a token value' promise, so every verb needs a test asserting it."
    )
