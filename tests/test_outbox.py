"""
SPIKE-002's ten crash scenarios, ported to the generalized primitive (D-12).

Why port all ten rather than a representative few
-------------------------------------------------
Each scenario in `.planning/spikes/002-tiktok-round-trip/test_rotation.py` exists
because a specific earlier draft passed without it. Scenario 4 is the one that
caught the original "persist after the POST in one transaction" design; scenario
5 is the one that caught the mock smuggling in an unverified assumption;
scenario 7 was added after noticing a scheduler and a pre-flight check can both
fire a refresh. Dropping any of them drops the reason it was written, and the
generalized primitive is a REWRITE of the code they were written against -- a
rewrite is exactly when the old tests earn their keep.

Numbering below matches the spike's s1..s10 so the two files can be diffed by a
human asking "did the generalization lose anything".

What is being proven, and what is not
-------------------------------------
Proven: the marker is durably committed before the side effect, survives into a
genuinely different database session, is atomic with the result write, and
structurally refuses a concurrent second attempt.

NOT proven, and not claimed (D-14): that a crash in the dangerous window is
survivable. It is not. Scenario 4 asserts the system DETECTS the loss and
escalates -- that is the property REQ-015 actually needs.

The caller half of the pattern lives in this file on purpose
------------------------------------------------------------
`TokenRefreshFlow` below is the "thin wrapper calling begin_intent/clear_intent"
that RESEARCH §2 says `TokenStore` becomes. It is a TEST fixture, not shipped
code: probing semantics are per-kind (D-14), Phase 3 owns the real token
adapter, and inventing it here would be inventing a Phase 3 design under cover
of a Phase 1 test. What it demonstrates is that the primitive is sufficient to
build such a caller -- including recovery and pre-flight -- without the
primitive itself knowing anything about TikTok.

A genuine second session, not a mocked restart
----------------------------------------------
`restart()` checks out a SECOND pooled connection while the "crashed" one is
still held, so the two are different physical backends -- asserted by comparing
`backend_pid`, not assumed. This is the Postgres analog of the spike's
`reopen()` (close the SQLite handle, open the file again). It is what makes
"the marker survived" mean committed state rather than rollback-isolated state.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import itertools

import pytest

from db.client import get_conn
from db.outbox import (
    AlreadyInFlight,
    CrashInjected,
    IntentNotFound,
    begin_intent,
    clear_intent,
    pending_intents,
)

KIND = "token_refresh"
OPEN_ID = "mock-open-id"
CREDENTIAL_REF = "tiktok_mock_open_id"

# A deliberately ancient seed value, so "the result write landed" is a visible
# jump of years rather than a comparison of two timestamps a second apart.
SEED_EXPIRY = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------------------
# The TikTok OAuth mock, copied from
# .planning/spikes/002-tiktok-round-trip/mock_tiktok.py (D-08: contract-grounded,
# transcribed from developers.tiktok.com rather than invented).
#
# Both behaviours stay configurable for the reason the spike's Iteration 4 gives:
# a mock that always rotates AND always invalidates bakes the brief's unverified
# `[M]` claim into the fixture, which would make the test agree with the brief by
# construction. `rotate` is documented ("may be different"); `invalidate_old` is
# UNDOCUMENTED, and scenarios 4 and 5 exist to show the design is correct under
# both readings.
# ---------------------------------------------------------------------------

ACCESS_TTL = 86400  # documented: 24 hours
REFRESH_TTL = 31536000  # documented: 365 days


class MockTikTokOAuth:
    def __init__(
        self,
        open_id=OPEN_ID,
        scope="video.publish,video.upload",
        rotate="always",
        invalidate_old=True,
    ):
        self.open_id = open_id
        self.scope = scope
        self.rotate = rotate
        self.invalidate_old = invalidate_old
        self._counter = itertools.count(1)
        self._issued_refresh = {"rt-0"}
        self._dead_refresh = set()
        self.calls = []
        self.seed_refresh = "rt-0"

    def initial_payload(self):
        n = next(self._counter)
        return {
            "open_id": self.open_id,
            "scope": self.scope,
            "access_token": "at-%d" % n,
            "expires_in": ACCESS_TTL,
            "refresh_token": self.seed_refresh,
            "refresh_expires_in": REFRESH_TTL,
            "token_type": "Bearer",
        }

    def _should_rotate(self, n):
        if self.rotate == "always":
            return True
        if self.rotate == "never":
            return False
        return n % 2 == 1

    def transport(self, refresh_token):
        """Stand-in for the HTTP POST. Raises on rejection, like a 4xx would."""
        self.calls.append(refresh_token)

        if refresh_token in self._dead_refresh:
            raise RuntimeError("invalid_grant: refresh token has been revoked")
        if refresh_token not in self._issued_refresh:
            raise RuntimeError("invalid_grant: unknown refresh token")

        n = next(self._counter)
        if self._should_rotate(n):
            new_refresh = "rt-%d" % n
            self._issued_refresh.add(new_refresh)
            if self.invalidate_old:
                self._dead_refresh.add(refresh_token)
        else:
            new_refresh = refresh_token

        return {
            "open_id": self.open_id,
            "scope": self.scope,
            "access_token": "at-%d" % n,
            "expires_in": ACCESS_TTL,
            "refresh_token": new_refresh,
            "refresh_expires_in": REFRESH_TTL,
            "token_type": "Bearer",
        }

    def is_dead(self, refresh_token):
        return refresh_token in self._dead_refresh


# ---------------------------------------------------------------------------
# The caller: a per-kind wrapper over the primitive.
# ---------------------------------------------------------------------------


class RefreshFailed(Exception):
    """The POST failed. Whether TikTok processed it is unknown."""


class NeedsOperator(Exception):
    """Unrecoverable without a human. The page-the-operator path."""


def _die(message):
    """Build a crash seam callable for begin_intent/clear_intent."""

    def crash():
        raise CrashInjected(message)

    return crash


class TokenRefreshFlow:
    """
    `token_store.py`'s refresh cycle, rebuilt on `db/outbox.py`.

    Two stores, deliberately
    ------------------------
    The refresh token lives in an in-memory dict standing in for Windows
    Credential Manager (D-22), NOT in Postgres. That is not test convenience --
    `accounts.credential_ref`'s own column comment says a secret written into
    that table has been moved into a database the service-role key reads with
    RLS bypassed. The durable, DB-visible result of a refresh is therefore
    `accounts.token_expires_at` and `accounts.status`, and that is what
    `apply_result` writes inside the transaction.

    The honest consequence, stated rather than hidden: a credential-manager
    write and a Postgres transaction CANNOT be made atomic with each other. The
    credential write is ordered BEFORE `clear_intent` because that ordering
    fails safe -- if the transaction then rolls back we hold the NEW (live)
    token with the marker still set, which recovery repairs. The opposite order
    would leave us holding a possibly-dead token with no marker, which is the
    silent state this whole design exists to eliminate. Scenario 6 exercises
    exactly this.
    """

    def __init__(self, account_id, initial_payload, open_id=OPEN_ID):
        self.account_id = account_id
        self.open_id = open_id
        self.credential_ref = CREDENTIAL_REF
        # Keyed by credential_ref, exactly as keyring is keyed by entry name, so
        # that recovery genuinely RESOLVES the reference recorded in the marker
        # instead of reaching for an attribute it happened to remember.
        self.vault = {self.credential_ref: dict(initial_payload)}
        self.generation = 0

    # -- credential manager stand-in ---------------------------------------

    def held_refresh(self, ref=None):
        return self.vault[ref or self.credential_ref]["refresh_token"]

    def held_access(self):
        return self.vault[self.credential_ref]["access_token"]

    def _write_credentials(self, payload):
        self.vault[self.credential_ref] = dict(payload)
        self.generation += 1

    # -- the DB half of the result -----------------------------------------

    def _apply_result(self, payload):
        def apply(conn):
            conn.execute(
                "UPDATE accounts "
                "SET token_expires_at = now() + make_interval(secs => %s), "
                "    status = %s "
                "WHERE id = %s",
                (payload["expires_in"], "active", self.account_id),
            )

        return apply

    def db_expiry(self, conn):
        return conn.execute(
            "SELECT token_expires_at FROM accounts WHERE id = %s",
            (self.account_id,),
        ).fetchone()[0]

    def marker(self, conn):
        for row in pending_intents(conn, KIND):
            if row["intent_key"] == self.open_id:
                return row
        return None

    # -- the cycle ----------------------------------------------------------

    def refresh(self, conn, transport, crash_at=None):
        attempt = begin_intent(
            conn,
            KIND,
            self.open_id,
            payload={
                "open_id": self.open_id,
                # A REFERENCE to the credential about to be spent, never the
                # credential. Recovery resolves it through the credential store.
                "credential_ref": self.credential_ref,
                "generation": self.generation,
            },
            generation=self.generation,
            crash_after_begin=(
                _die("died after writing intent, before POST")
                if crash_at == "after_marker"
                else None
            ),
        )

        # --- the side effect, with NO transaction open ----------------------
        spent = self.held_refresh()
        try:
            payload = transport(spent)
        except Exception as exc:
            # We do NOT know whether TikTok processed it. Leave the marker.
            raise RefreshFailed(str(exc)) from exc

        if crash_at == "after_post":
            raise CrashInjected("died after POST succeeded, before persist")

        self._write_credentials(payload)
        clear_intent(
            conn,
            KIND,
            self.open_id,
            attempt,
            self._apply_result(payload),
            crash_before_clear=(
                _die("died inside the transaction, before COMMIT")
                if crash_at == "before_commit"
                else None
            ),
        )
        return payload

    def recover(self, conn, transport):
        """
        Startup repair. Lives HERE, not in db/outbox.py, per D-14.

        There is no generic answer to "did the side effect happen" -- for this
        kind it is answered by spending the token we still hold and seeing what
        comes back. Neither outcome is silent.
        """
        marker = self.marker(conn)
        if marker is None:
            return {"status": "clean"}

        # The marker says WHICH credential the dead attempt was about to spend.
        # That is the one to probe with -- not whatever the in-memory object
        # currently thinks it holds, because after a real restart there is no
        # in-memory object.
        ref = marker["payload_json"]["credential_ref"]
        try:
            payload = transport(self.held_refresh(ref))
        except Exception as exc:
            raise NeedsOperator(
                "refresh token spent and replacement never persisted; "
                "re-authorization required (attempt %s): %s"
                % (marker["attempt_id"], exc)
            ) from exc

        self._write_credentials(payload)
        clear_intent(
            conn,
            KIND,
            self.open_id,
            marker["attempt_id"],
            self._apply_result(payload),
        )
        return {"status": "repaired", "payload": payload}

    def preflight(self, conn, transport, skew=300):
        """Returns a usable access token or raises. Never returns a stale one."""
        if self.marker(conn) is not None:
            self.recover(conn, transport)

        expiry = self.db_expiry(conn)
        now = dt.datetime.now(dt.timezone.utc)
        if expiry is None or now + dt.timedelta(seconds=skew) >= expiry:
            self.refresh(conn, transport)
        return self.held_access()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def restart(crashed_conn):
    """
    A genuine process restart, at the session level.

    The crashed connection stays checked out, so the pool must hand back a
    different physical backend -- which is asserted, not assumed. If both ends
    were the same session, "the marker survived" would prove nothing about
    commit durability.
    """
    with get_conn() as fresh:
        assert fresh.info.backend_pid != crashed_conn.info.backend_pid, (
            "restart() handed back the same backend session; the durability "
            "assertions below would be vacuous"
        )
        yield fresh


@pytest.fixture()
def account(clean_b5_tables):
    """An accounts row to persist refresh results into, plus its connection."""
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("outbox-test", "Outbox Test Asset", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, "tiktok", "@outbox_test", "active"),
    ).fetchone()[0]
    account_id = conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, token_expires_at, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (channel_id, CREDENTIAL_REF, SEED_EXPIRY, "active"),
    ).fetchone()[0]
    return conn, account_id


@pytest.fixture()
def flow(account):
    """A seeded flow under the pessimistic reading of TikTok's rotation."""
    conn, account_id = account
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    return conn, TokenRefreshFlow(account_id, tt.initial_payload()), tt


# ---------------------------------------------------------------------------
# s1 -- happy path
# ---------------------------------------------------------------------------


def test_s1_happy_path_rotates_persists_and_clears(flow):
    conn, f, tt = flow
    before = f.held_refresh()

    f.refresh(conn, tt.transport)

    assert f.held_refresh() != before, "token did not rotate"
    assert f.marker(conn) is None, "marker not cleared"
    assert f.generation == 1
    assert f.db_expiry(conn) > SEED_EXPIRY, "result write did not land"


def test_s1b_the_marker_carries_its_payload_and_generation(flow):
    """
    Phase 2's recovery reads the marker, not the caller's memory -- so what the
    marker carries has to round-trip through JSONB intact.
    """
    conn, f, tt = flow

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="after_marker")

    marker = f.marker(conn)
    assert marker is not None
    assert marker["payload_json"] == {
        "open_id": OPEN_ID,
        "credential_ref": CREDENTIAL_REF,
        "generation": 0,
    }
    assert marker["kind"] == KIND
    assert marker["intent_key"] == OPEN_ID
    assert marker["generation"] == 0


# ---------------------------------------------------------------------------
# s2 -- rotation exercised twice (the kickoff's literal requirement)
# ---------------------------------------------------------------------------


def test_s2_rotation_twice_leaves_only_the_newest_token_live(flow):
    conn, f, tt = flow
    seen = [f.held_refresh()]

    f.refresh(conn, tt.transport)
    seen.append(f.held_refresh())
    f.refresh(conn, tt.transport)
    seen.append(f.held_refresh())

    assert len(set(seen)) == 3, "expected 3 distinct tokens, got %r" % (seen,)
    assert f.generation == 2
    assert tt.is_dead(seen[0]) and tt.is_dead(seen[1]), "old tokens should be dead"
    assert not tt.is_dead(seen[2]), "current token must be live"
    assert f.held_refresh() == seen[2]
    assert f.marker(conn) is None


# ---------------------------------------------------------------------------
# s3 -- crash BEFORE the POST
# ---------------------------------------------------------------------------


def test_s3_crash_before_the_post_is_harmless_but_still_visible(flow):
    conn, f, tt = flow
    original = f.held_refresh()

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="after_marker")

    with restart(conn) as fresh:
        assert tt.calls == [], "no POST should have happened"
        marker = f.marker(fresh)
        assert marker is not None, "marker must survive into a new session"

        result = f.recover(fresh, tt.transport)
        assert result["status"] == "repaired", result
        assert f.marker(fresh) is None, "marker not cleared by recover"
        assert f.held_refresh() != original


# ---------------------------------------------------------------------------
# s4 -- crash AFTER the POST: the dangerous window
# ---------------------------------------------------------------------------


def test_s4_crash_after_the_post_is_detected_and_escalated_not_silent(flow):
    """
    The load-bearing test of the entire plan.

    The bar is NOT that the system survives. TikTok has issued a replacement and
    killed what we hold; nothing in this design can undo that. The bar is that
    on restart the system KNOWS, and says so (D-13, D-14).
    """
    conn, f, tt = flow
    spent = f.held_refresh()

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="after_post")

    with restart(conn) as fresh:
        assert tt.calls == [spent], "the POST did happen"
        assert tt.is_dead(spent), "pessimistic mock should have killed it"
        assert f.held_refresh() == spent, "we still hold the dead one"
        assert f.db_expiry(fresh) == SEED_EXPIRY, "no result was persisted"

        marker = f.marker(fresh)
        assert marker is not None, "marker MUST survive -- this is the whole design"

        with pytest.raises(NeedsOperator) as exc:
            f.recover(fresh, tt.transport)
        assert "re-authorization required" in str(exc.value)

        # And the escalation does not quietly drop the marker on the way out:
        # the state stays detected until a human resolves it.
        assert f.marker(fresh) is not None


# ---------------------------------------------------------------------------
# s5 -- the same crash under the optimistic reading
# ---------------------------------------------------------------------------


def test_s5_same_crash_self_heals_if_tiktok_does_not_invalidate(account):
    """
    Identical code path to s4. The outcome differs only in TikTok's undocumented
    behaviour, which is why the design does not have to wait on resolving it.
    """
    conn, account_id = account
    tt = MockTikTokOAuth(rotate="always", invalidate_old=False)
    f = TokenRefreshFlow(account_id, tt.initial_payload())
    spent = f.held_refresh()

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="after_post")

    with restart(conn) as fresh:
        result = f.recover(fresh, tt.transport)
        assert result["status"] == "repaired", result
        assert f.held_refresh() != spent
        assert f.marker(fresh) is None
        assert f.db_expiry(fresh) > SEED_EXPIRY


# ---------------------------------------------------------------------------
# s6 -- crash inside the clear transaction
# ---------------------------------------------------------------------------


def test_s6_crash_inside_the_clear_transaction_leaves_no_partial_write(flow):
    """
    Atomicity of `clear_intent`: the result write and the marker delete are one
    transaction, so a death between them applies neither.

    Note what is deliberately NOT asserted: that the credential-manager write
    also rolled back. It did not -- it cannot, it is a different store with no
    shared transaction. That gap is real, it is ordered to fail safe, and the
    surviving marker is precisely what makes it recoverable rather than silent.
    """
    conn, f, tt = flow
    before_expiry = f.db_expiry(conn)

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="before_commit")

    with restart(conn) as fresh:
        assert f.db_expiry(fresh) == before_expiry, "partial write leaked"
        assert f.marker(fresh) is not None, "marker should still be set"

        # The fail-safe ordering pays off: we hold the NEW token, so the probe
        # succeeds and the state repairs itself unattended.
        result = f.recover(fresh, tt.transport)
        assert result["status"] == "repaired", result
        assert f.marker(fresh) is None
        assert f.db_expiry(fresh) > before_expiry


# ---------------------------------------------------------------------------
# s7 -- concurrent attempt refusal
# ---------------------------------------------------------------------------


def test_s7_a_second_attempt_cannot_start_while_one_is_in_flight(flow):
    conn, f, tt = flow

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="after_marker")

    with restart(conn) as fresh:
        with pytest.raises(AlreadyInFlight) as exc:
            f.refresh(fresh, tt.transport)
        assert "already in flight" in str(exc.value)

        rows = fresh.execute(
            "SELECT count(*) FROM write_ahead_intents "
            "WHERE kind = %s AND intent_key = %s",
            (KIND, OPEN_ID),
        ).fetchone()[0]
        assert rows == 1, "a second marker row was written"
        assert tt.calls == [], "the refused attempt must not have spent anything"


def test_s7b_the_refusal_is_the_unique_index_not_a_prior_read(flow):
    """
    Two `begin_intent` calls on two DIFFERENT sessions, the second while the
    first is uncleared. A check-then-insert would race here; the index does not.
    """
    conn, f, tt = flow
    begin_intent(conn, KIND, OPEN_ID, {"open_id": OPEN_ID})

    with restart(conn) as fresh:
        with pytest.raises(AlreadyInFlight):
            begin_intent(fresh, KIND, OPEN_ID, {"open_id": OPEN_ID})

    # A different key of the same kind is unaffected -- the mutex is per-key,
    # not a global lock on the outbox.
    other = begin_intent(conn, KIND, "another-open-id", {})
    assert other


# ---------------------------------------------------------------------------
# s8 -- the documented "may be different" non-rotating response
# ---------------------------------------------------------------------------


def test_s8_a_non_rotating_response_is_not_mistaken_for_a_failure(account):
    conn, account_id = account
    tt = MockTikTokOAuth(rotate="never", invalidate_old=False)
    f = TokenRefreshFlow(account_id, tt.initial_payload())
    before = f.held_refresh()

    f.refresh(conn, tt.transport)

    assert f.held_refresh() == before, "token should be unchanged"
    assert f.marker(conn) is None, "marker not cleared"
    assert f.generation == 1, "generation still advances"
    assert f.db_expiry(conn) > SEED_EXPIRY


# ---------------------------------------------------------------------------
# s9 -- ambiguous network failure
# ---------------------------------------------------------------------------


def test_s9_an_ambiguous_network_failure_leaves_the_marker_for_startup(flow):
    conn, f, tt = flow

    def flaky(_token):
        raise ConnectionResetError("connection reset by peer")

    with pytest.raises(RefreshFailed):
        f.refresh(conn, flaky)

    with restart(conn) as fresh:
        assert f.marker(fresh) is not None, (
            "marker MUST survive -- a connection reset does not tell us whether "
            "TikTok processed the request"
        )
        result = f.recover(fresh, tt.transport)
        assert result["status"] == "repaired", result
        assert f.marker(fresh) is None


# ---------------------------------------------------------------------------
# s10 -- pre-flight
# ---------------------------------------------------------------------------


def test_s10_preflight_never_hands_out_an_about_to_expire_token(flow):
    conn, f, tt = flow
    conn.execute(
        "UPDATE accounts SET token_expires_at = now() + make_interval(secs => %s) "
        "WHERE id = %s",
        (60, f.account_id),
    )
    old_access = f.held_access()

    token = f.preflight(conn, tt.transport, skew=300)

    assert token != old_access, "preflight should have refreshed"
    assert f.generation == 1
    assert f.marker(conn) is None


def test_s10b_preflight_recovers_a_surviving_marker_before_using_a_token(flow):
    """A pre-flight that ignored a marker would spend a token of unknown state."""
    conn, f, tt = flow

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="after_marker")

    with restart(conn) as fresh:
        token = f.preflight(fresh, tt.transport, skew=300)
        assert token == f.held_access()
        assert f.marker(fresh) is None


# ---------------------------------------------------------------------------
# Primitive-level properties the spike could not express (one table, many kinds)
# ---------------------------------------------------------------------------


def test_clear_refuses_a_stale_attempt_and_rolls_back_the_result_write(flow):
    """
    A marker cleared by somebody else means this attempt's result may already
    have been superseded. Applying it anyway is a silent double-apply, so the
    whole transaction is refused -- including the caller's writes.
    """
    conn, f, tt = flow
    attempt = begin_intent(conn, KIND, OPEN_ID, {"open_id": OPEN_ID})
    stale_attempt = "00000000-0000-0000-0000-000000000000"

    def apply(inner):
        inner.execute(
            "UPDATE accounts SET status = %s WHERE id = %s",
            ("should-not-persist", f.account_id),
        )

    with pytest.raises(IntentNotFound):
        clear_intent(conn, KIND, OPEN_ID, stale_attempt, apply)

    status = conn.execute(
        "SELECT status FROM accounts WHERE id = %s", (f.account_id,)
    ).fetchone()[0]
    assert status == "active", "the refused clear leaked its result write"
    assert f.marker(conn)["attempt_id"] == attempt, "the real marker was disturbed"


def test_kinds_are_independent_namespaces(flow):
    """
    D-12's whole claim is that REQ-001 and REQ-015 can share one table. They can
    only share it if an in-flight publish cannot block a token refresh that
    happens to use the same key string.
    """
    conn, f, tt = flow
    begin_intent(conn, "publish", "7:3", {"content_item_id": 7, "channel_id": 3})
    begin_intent(conn, KIND, "7:3", {"open_id": "7:3"})

    assert {r["kind"] for r in pending_intents(conn)} == {"publish", KIND}
    assert [r["kind"] for r in pending_intents(conn, "publish")] == ["publish"]


def test_every_transition_writes_a_categorised_event(flow):
    conn, f, tt = flow
    f.refresh(conn, tt.transport)

    categories = [
        r[0]
        for r in conn.execute(
            "SELECT category FROM events ORDER BY id"
        ).fetchall()
    ]
    assert "intent.begin" in categories
    assert "intent.clear" in categories
    assert categories.index("intent.begin") < categories.index("intent.clear")


def test_detection_itself_is_logged_but_a_clean_poll_is_not(flow):
    conn, f, tt = flow

    assert pending_intents(conn, KIND) == []
    assert (
        conn.execute(
            "SELECT count(*) FROM events WHERE category = %s",
            ("intent.pending_on_startup",),
        ).fetchone()[0]
        == 0
    ), "a healthy poll should not fill the forensic log with silence"

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="after_marker")

    with restart(conn) as fresh:
        assert pending_intents(fresh, KIND)
        detail = fresh.execute(
            "SELECT detail FROM events WHERE category = %s ORDER BY id DESC LIMIT 1",
            ("intent.pending_on_startup",),
        ).fetchone()[0]
        assert detail["count"] == 1
        assert detail["intents"][0]["intent_key"] == OPEN_ID
