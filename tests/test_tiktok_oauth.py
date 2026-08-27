"""
REQ-015 against the PRODUCTION module, with mocks.

What is proven here, and what is not
------------------------------------
Proven: rotation exercised twice leaves the persisted refresh token equal to the
last one the transport issued; a crash in the dangerous window is DETECTED and
ESCALATED rather than silent; the pre-flight refuses to hand out a token inside
the skew window; and the whole cycle is driven through
`connectors/tiktok_oauth.py` itself -- not through a test-local reimplementation
of it, which is the failure mode `tests/test_outbox.py`'s own `TokenRefreshFlow`
was careful to declare (it is a fixture proving the primitive is sufficient, not
shipped code).

NOT proven, and not claimed: that a crash in the dangerous window is survivable.
It is not. TikTok has issued a replacement and may have killed what we hold;
nothing in this design can undo that. The bar D-13/D-14 and REQ-015 actually set
is that the system KNOWS and says so, and that is what
`test_crash_between_refresh_and_persist_is_detected_and_escalates` asserts.

Also not proven here: anything about the LIVE endpoint. Plan 02-06 is the live
two-rotation proof and it is operator-gated on a TikTok developer app. Every
portable half of REQ-015 is executable now, which is why it is.

The mock is adapted, with its assumptions still visible
-------------------------------------------------------
`MockTikTokOAuth` is adapted from `tests/test_outbox.py:91-157`, itself copied
from `.planning/spikes/002-tiktok-round-trip/mock_tiktok.py` (D-08: contract-
grounded, transcribed from developers.tiktok.com rather than invented). Both
behaviours stay configurable for the spike's Iteration-4 reason: a mock that
always rotates AND always invalidates would bake the brief's unverified `[M]`
claim into the fixture, making the tests agree with the brief by construction.
`rotate` is documented ("may be different"); `invalidate_old` is UNDOCUMENTED.
The one addition here is `issued`, the ordered history of every refresh token the
transport has handed out -- because "the persisted token is the LAST ISSUED one"
is REQ-015's actual verification contract, and a mock that cannot say what it
issued last cannot support that assertion.
"""

from __future__ import annotations

import ast
import contextlib
import datetime as dt
import itertools
import json
import pathlib
import re

import httpx
import pytest

import connectors.tiktok_oauth as tiktok_oauth
from connectors.fakes.fake_notification import FakeNotificationPort
from connectors.tiktok_oauth import (
    ACCESS_TTL_SECONDS,
    DEFAULT_SKEW_SECONDS,
    KIND,
    LAST_ISSUED_SUFFIX,
    NeedsOperator,
    TikTokOAuthError,
    TokenLifecycle,
    TokenRefreshFailed,
)
from db.client import get_conn
from db.outbox import AlreadyInFlight, CrashInjected

OPEN_ID = "mock-open-id"
CREDENTIAL_REF = "tiktok_direct_oauth_test"
REFRESH_TTL = 31536000  # documented: 365 days

# A deliberately ancient seed value, so "the result write landed" is a visible
# jump of years rather than a comparison of two timestamps a second apart.
SEED_EXPIRY = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)

FROZEN_NOW = dt.datetime(2026, 8, 27, 12, 0, 0, tzinfo=dt.timezone.utc)

MODULE_PATH = pathlib.Path(tiktok_oauth.__file__)
SPIKE_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / ".planning"
    / "spikes"
    / "002-tiktok-round-trip"
    / "live_tiktok.py"
)


# ---------------------------------------------------------------------------
# Doubles
# ---------------------------------------------------------------------------


class MockTikTokOAuth:
    """Stand-in for the token endpoint. Raises on rejection, like a 4xx would."""

    def __init__(self, open_id=OPEN_ID, scope="video.publish,video.upload",
                 rotate="always", invalidate_old=True):
        self.open_id = open_id
        self.scope = scope
        self.rotate = rotate
        self.invalidate_old = invalidate_old
        self._counter = itertools.count(1)
        self._issued_refresh = {"rt-0"}
        self._dead_refresh: set[str] = set()
        self.calls: list[str] = []
        #: Ordered history of every refresh token handed out, seed first.
        self.issued: list[str] = ["rt-0"]
        self.seed_refresh = "rt-0"

    def initial_payload(self):
        n = next(self._counter)
        return {
            "open_id": self.open_id,
            "scope": self.scope,
            "access_token": "at-%d" % n,
            "expires_in": ACCESS_TTL_SECONDS,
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

        self.issued.append(new_refresh)
        return {
            "open_id": self.open_id,
            "scope": self.scope,
            "access_token": "at-%d" % n,
            "expires_in": ACCESS_TTL_SECONDS,
            "refresh_token": new_refresh,
            "refresh_expires_in": REFRESH_TTL,
            "token_type": "Bearer",
        }

    def is_dead(self, refresh_token):
        return refresh_token in self._dead_refresh


class DictStore:
    """
    An in-memory `SecretStore`, standing in for the machine-scoped DPAPI store.

    Keyed by entry name exactly as `ops/secrets.py` is, so recovery genuinely
    RESOLVES the reference recorded in the marker rather than reaching for an
    attribute it happened to remember.
    """

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.reads: list[str] = []
        self.writes: list[str] = []

    def get(self, name: str) -> str | None:
        self.reads.append(name)
        return self.data.get(name)

    def set(self, name: str, value: str) -> None:
        self.writes.append(name)
        self.data[name] = value


class Clock:
    """A clock the test moves by hand. Injected so `now` is never a race."""

    def __init__(self, now: dt.datetime = FROZEN_NOW) -> None:
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += dt.timedelta(seconds=seconds)


@contextlib.contextmanager
def restart(crashed_conn):
    """
    A genuine process restart, at the session level.

    The crashed connection stays checked out, so the pool must hand back a
    different physical backend -- asserted, not assumed. If both ends were the
    same session, "the marker survived" would prove nothing about durability.
    """
    with get_conn() as fresh:
        assert fresh.info.backend_pid != crashed_conn.info.backend_pid, (
            "restart() handed back the same backend session; the durability "
            "assertions below would be vacuous"
        )
        yield fresh


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def account(clean_b5_tables):
    """An accounts row to persist refresh results into, plus its connection."""
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("tiktok-oauth-test", "TikTok OAuth Test Asset", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, "tiktok", "@tiktok_oauth_test", "active"),
    ).fetchone()[0]
    account_id = conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, token_expires_at, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (channel_id, CREDENTIAL_REF, SEED_EXPIRY, "active"),
    ).fetchone()[0]
    return conn, account_id


def build_lifecycle(conn, account_id, tt, *, clock=None, notifier=None, store=None):
    """
    A seeded lifecycle. The seed goes through the PRODUCTION `seed()` so the
    stored blob's shape is never a second, drifting copy written by the test.

    `token_expires_at` is then reset to the ancient seed value, because `seed()`
    legitimately writes a real expiry and these tests want the DB write of a
    later refresh to be visible as a jump of years.
    """
    life = TokenLifecycle(
        account_id,
        OPEN_ID,
        credential_ref=CREDENTIAL_REF,
        store=store if store is not None else DictStore(),
        notifier=notifier if notifier is not None else FakeNotificationPort(),
        clock=clock or Clock(),
    )
    life.seed(conn, tt.initial_payload())
    conn.execute(
        "UPDATE accounts SET token_expires_at = %s WHERE id = %s",
        (SEED_EXPIRY, account_id),
    )
    return life


@pytest.fixture()
def life(account):
    """A seeded lifecycle under the PESSIMISTIC reading of TikTok's rotation."""
    conn, account_id = account
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    notifier = FakeNotificationPort()
    clock = Clock()
    lifecycle = build_lifecycle(
        conn, account_id, tt, clock=clock, notifier=notifier
    )
    return conn, lifecycle, tt, notifier, clock


# ---------------------------------------------------------------------------
# REQ-015's verification contract, mock half
# ---------------------------------------------------------------------------


def test_two_rotations_persist_last_issued_token(life):
    """
    ROADMAP success criterion 4's mock half: rotate twice, and what we hold is
    what the transport issued LAST -- not merely "something changed".
    """
    conn, f, tt, _notifier, _clock = life
    seen = [f.held_refresh()]

    f.refresh(conn, tt.transport)
    seen.append(f.held_refresh())
    f.refresh(conn, tt.transport)
    seen.append(f.held_refresh())

    assert len(set(seen)) == 3, "expected 3 distinct tokens, got %r" % (seen,)
    assert f.held_refresh() == tt.issued[-1], "persisted != last issued"
    assert tt.is_dead(seen[0]) and tt.is_dead(seen[1]), "old tokens should be dead"
    assert not tt.is_dead(seen[2]), "current token must be live"
    assert f.generation == 2
    assert f.marker(conn) is None
    assert f.verify_persisted(conn)["ok"], f.verify_persisted(conn)["reasons"]


def test_crash_between_refresh_and_persist_is_detected_and_escalates(life):
    """
    The load-bearing test. THE DANGEROUS WINDOW: TikTok issued a replacement and
    we never recorded it.

    The bar is not survival -- under the pessimistic reading what we hold is now
    dead and nothing can undo that. The bar is that on restart the system knows,
    LOGS the detection durably, PAGES a human, and does not quietly drop the
    marker on the way out (REQ-015: detection is the requirement).
    """
    conn, f, tt, notifier, _clock = life
    spent = f.held_refresh()

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="after_post")

    with restart(conn) as fresh:
        assert tt.calls == [spent], "the POST did happen"
        assert tt.is_dead(spent), "the pessimistic mock should have killed it"
        assert f.held_refresh() == spent, "we still hold the dead one"
        assert f.db_expiry(fresh) == SEED_EXPIRY, "no result was persisted"

        marker = f.marker(fresh)
        assert marker is not None, "marker MUST survive -- this is the whole design"

        with pytest.raises(NeedsOperator) as exc:
            f.recover(fresh, tt.transport)
        assert "re-authorization required" in str(exc.value)

        # Not merely an exception: an explicit, durable escalation.
        assert notifier.pages, "the operator was never paged"
        assert "needs a human" in notifier.pages[-1]["title"]
        escalations = fresh.execute(
            "SELECT count(*) FROM events WHERE category = %s",
            ("token_refresh.escalated",),
        ).fetchone()[0]
        assert escalations == 1, "the detection was not recorded durably"

        # And the state stays DETECTED until a human resolves it.
        assert f.marker(fresh) is not None
        assert not f.verify_persisted(fresh)["ok"]


def test_same_token_response_self_heals_through_identical_path(account):
    """
    [edge REQ-015/adjacency] TikTok documents rotation only as "may be
    different". A response returning the SAME refresh token is not a failure and
    must travel the identical code path -- no branch, no special case, because a
    special case is where the two readings of the undocumented behaviour would
    start to disagree.
    """
    conn, account_id = account
    tt = MockTikTokOAuth(rotate="never", invalidate_old=False)
    f = build_lifecycle(conn, account_id, tt)
    before = f.held_refresh()

    f.refresh(conn, tt.transport)

    assert f.held_refresh() == before, "token should be unchanged"
    assert f.held_refresh() == tt.issued[-1]
    assert f.marker(conn) is None, "marker not cleared"
    assert f.generation == 1, "generation still advances"
    assert f.db_expiry(conn) > SEED_EXPIRY, "the result write did not land"
    assert f.verify_persisted(conn)["ok"]


@pytest.mark.parametrize("missing", ["access_token", "refresh_token"])
def test_missing_fields_in_response_leaves_marker(life, missing):
    """
    [edge REQ-015/empty] A body we cannot fully persist is a FAILURE, and it
    leaves exactly the state a failed POST leaves: the marker, and nothing else.
    A half-persisted rotation is the outcome this design exists to make
    impossible, so validation runs before the first write.
    """
    conn, f, tt, _notifier, _clock = life
    before_refresh = f.held_refresh()
    before_access = f.held_access()
    before_fingerprint = f.last_issued_fingerprint()

    def truncated(refresh_token):
        payload = tt.transport(refresh_token)
        payload.pop(missing)
        return payload

    with pytest.raises(TokenRefreshFailed) as exc:
        f.refresh(conn, truncated)
    assert missing in str(exc.value)

    assert f.marker(conn) is not None, "the marker must survive an unusable body"
    assert f.held_refresh() == before_refresh, "a partial credential was written"
    assert f.held_access() == before_access
    assert f.last_issued_fingerprint() == before_fingerprint
    assert f.db_expiry(conn) == SEED_EXPIRY, "a partial result write leaked"


@pytest.mark.parametrize(
    "offset_seconds, expect_refresh",
    [(DEFAULT_SKEW_SECONDS, True), (DEFAULT_SKEW_SECONDS + 1, False)],
)
def test_preflight_skew_boundary(account, offset_seconds, expect_refresh):
    """
    [edge REQ-015/boundary] `now + skew >= expiry`. A token expiring EXACTLY at
    the boundary refreshes; one second outside it does not.

    Both sides matter. Refreshing too eagerly burns rotations for nothing;
    refreshing one second too late hands out a token that dies mid-publish.
    """
    conn, account_id = account
    tt = MockTikTokOAuth()
    clock = Clock()
    f = build_lifecycle(conn, account_id, tt, clock=clock)
    conn.execute(
        "UPDATE accounts SET token_expires_at = %s WHERE id = %s",
        (clock.now + dt.timedelta(seconds=offset_seconds), account_id),
    )

    token = f.preflight(conn, tt.transport, skew=DEFAULT_SKEW_SECONDS)

    assert token == f.held_access()
    assert bool(tt.calls) is expect_refresh, (
        "expected refresh=%s at expiry now+%ss with skew %s"
        % (expect_refresh, offset_seconds, DEFAULT_SKEW_SECONDS)
    )
    assert f.generation == (1 if expect_refresh else 0)
    assert f.marker(conn) is None


def test_expiry_computed_once_absolute(life):
    """
    [edge REQ-015/precision] `expires_in` is a DURATION. It is resolved to an
    absolute TIMESTAMPTZ exactly once, at persist time, against this object's
    single clock -- so a later read returns the same instant rather than a value
    that has quietly slid forward with each `now()`.
    """
    conn, f, tt, _notifier, clock = life
    persist_time = clock.now

    f.refresh(conn, tt.transport)

    expiry = f.db_expiry(conn)
    expected = persist_time + dt.timedelta(seconds=ACCESS_TTL_SECONDS)
    assert abs((expiry - expected).total_seconds()) < 1, (expiry, expected)

    # Time passes; the stored instant does not move with it.
    clock.advance(3600)
    assert f.db_expiry(conn) == expiry
    blob = json.loads(f._store.get(CREDENTIAL_REF))
    assert dt.datetime.fromisoformat(blob["access_expires_at"]) == expected


def test_recover_twice_is_noop_second_time(life):
    """
    [edge REQ-015/idempotency] Recovery is a startup path, and startup paths get
    run twice -- by a supervisor restart, by a pre-flight following a boot check.
    The second call must not spend another token.
    """
    conn, f, tt, _notifier, _clock = life

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="after_marker")

    with restart(conn) as fresh:
        first = f.recover(fresh, tt.transport)
        assert first["status"] == "repaired", first
        assert f.marker(fresh) is None
        calls_after_first = list(tt.calls)

        second = f.recover(fresh, tt.transport)
        assert second == {"status": "clean"}
        assert tt.calls == calls_after_first, "the second recover spent a token"
        assert f.generation == 1, "the second recover advanced the generation"


def test_concurrent_refresh_raises_already_in_flight(life):
    """
    [edge REQ-015/concurrency] The same refresh token is never spent twice
    concurrently. The refusal is the unique index on the committed marker row,
    not a preceding read -- a check-then-insert races between its two statements
    and the index does not.
    """
    conn, f, tt, _notifier, _clock = life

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


def test_default_store_is_machine_scoped_secrets(account, monkeypatch):
    """
    The production-default half of the D-22 key link.

    A `TokenLifecycle` built with NO `store` argument must read and write through
    `ops.secrets`. The injected-dict tests above cannot catch a missing default:
    they would all pass against a class whose fallback was an in-memory dict,
    while production silently kept its tokens in a process that exits. So this
    patches the names as bound in `connectors.tiktok_oauth` -- the technique
    `tests/test_paging.py:86` establishes for notify.telegram -- and asserts the
    real accessors are the ones being used.
    """
    conn, account_id = account
    vault: dict[str, str] = {}
    reads: list[str] = []
    writes: list[str] = []

    def fake_get_secret(name):
        reads.append(name)
        return vault.get(name)

    def fake_set_secret(name, value):
        writes.append(name)
        vault[name] = value

    monkeypatch.setattr(tiktok_oauth, "get_secret", fake_get_secret)
    monkeypatch.setattr(tiktok_oauth, "set_secret", fake_set_secret)

    tt = MockTikTokOAuth()
    f = TokenLifecycle(
        account_id,
        OPEN_ID,
        credential_ref=CREDENTIAL_REF,
        notifier=FakeNotificationPort(),
        clock=Clock(),
    )  # deliberately NO store= argument
    f.seed(conn, tt.initial_payload())
    f.refresh(conn, tt.transport)

    assert CREDENTIAL_REF in writes, "tokens were not written through ops.secrets"
    assert CREDENTIAL_REF in reads, "tokens were not read through ops.secrets"
    assert CREDENTIAL_REF + LAST_ISSUED_SUFFIX in writes
    assert json.loads(vault[CREDENTIAL_REF])["refresh_token"] == tt.issued[-1]
    assert f.held_refresh() == tt.issued[-1]


def test_preflight_failure_pages_before_platform_call(life):
    """
    REQ-015's pre-flight clause, narrow reading, scoped to this track
    (02-RESEARCH Open Question 3).

    A scheduled post whose token cannot be refreshed must abort HERE and page,
    not fail at the platform call -- by then the publish is half-made and the
    failure arrives as somebody else's error message at 3am.
    """
    conn, f, tt, notifier, clock = life
    conn.execute(
        "UPDATE accounts SET token_expires_at = %s WHERE id = %s",
        (clock.now - dt.timedelta(seconds=60), f.account_id),
    )

    def dead(_refresh_token):
        raise RuntimeError("invalid_grant: refresh token has been revoked")

    with pytest.raises(TokenRefreshFailed):
        f.preflight(conn, dead)

    assert notifier.pages, "a pre-flight failure must page the same day"
    assert "pre-flight" in notifier.pages[-1]["title"]
    assert f.marker(conn) is not None, "the marker must survive for recovery"
    assert tt.calls == [], "no platform call should have been attempted"


# ---------------------------------------------------------------------------
# The fail-safe ordering (the mutation target)
# ---------------------------------------------------------------------------


def test_crash_inside_the_clear_transaction_self_heals(life):
    """
    Why the credential write is ordered BEFORE `clear_intent`.

    A death inside the clear transaction rolls back the accounts write and the
    marker delete together -- but NOT the DPAPI write, which is a different store
    with no shared transaction. That gap is real and is ordered to fail safe: we
    are left holding the NEW (live) token with the marker still set, so the probe
    succeeds and the state repairs itself unattended.

    Reverse the ordering and this test goes red: we would hold the OLD token,
    which the pessimistic mock has already killed, and an unattended self-heal
    would become a page. That is what makes this the mutation target for the
    ordering claim the module's docstring makes.
    """
    conn, f, tt, notifier, _clock = life
    before_expiry = f.db_expiry(conn)

    with pytest.raises(CrashInjected):
        f.refresh(conn, tt.transport, crash_at="before_commit")

    with restart(conn) as fresh:
        assert f.db_expiry(fresh) == before_expiry, "partial write leaked"
        assert f.marker(fresh) is not None, "marker should still be set"
        assert f.held_refresh() == tt.issued[-1], (
            "the fail-safe ordering requires the NEW token to be held already"
        )

        result = f.recover(fresh, tt.transport)
        assert result["status"] == "repaired", result
        assert f.marker(fresh) is None
        assert f.db_expiry(fresh) > before_expiry
        assert not notifier.pages, "a self-healing crash must not page"


def test_credentials_are_written_before_clear_intent():
    """
    A source-level assertion, because runtime cannot distinguish the two orders
    on the happy path: both end with the right token persisted and the marker
    cleared. Only a crash between them tells them apart, and only in one
    direction. The precedent is plan 02-01's same-transaction assertion.
    """
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
    klass = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "TokenLifecycle"
    )
    refresh = next(
        node
        for node in klass.body
        if isinstance(node, ast.FunctionDef) and node.name == "refresh"
    )

    write_lines = [
        node.lineno
        for node in ast.walk(refresh)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "_write_credentials"
    ]
    clear_lines = [
        node.lineno
        for node in ast.walk(refresh)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "clear_intent"
    ]

    assert write_lines and clear_lines, (write_lines, clear_lines)
    assert max(write_lines) < min(clear_lines), (
        "the credential write must precede clear_intent in refresh(): the "
        "opposite order leaves a possibly-dead token held with no marker, which "
        "is the silent state this design exists to eliminate"
    )


# ---------------------------------------------------------------------------
# Provenance and the live transport's error contract
# ---------------------------------------------------------------------------


def test_endpoint_constants_match_the_spike_transcription():
    """
    The endpoints are `[V]` because SPIKE-002 fetched them from live docs on
    2026-08-24 and transcribed them. That tag survives the hop to production only
    if the values did -- a URL retyped from memory is an unverified claim wearing
    a verified claim's tag.
    """
    spike = SPIKE_PATH.read_text(encoding="utf-8")
    production = MODULE_PATH.read_text(encoding="utf-8")
    for name in (
        "AUTHORIZE_URL",
        "TOKEN_URL",
        "CREATOR_INFO_URL",
        "INIT_URL",
        "STATUS_URL",
        "SCOPES",
    ):
        pattern = rf'^{name}\s*=\s*(".*?")$'
        origin = re.search(pattern, spike, re.M)
        ported = re.search(pattern, production, re.M)
        assert origin and ported, name
        assert origin.group(1) == ported.group(1), name


def test_a_200_carrying_an_error_field_is_a_failure(monkeypatch):
    """
    TikTok's token endpoint answers some failures with HTTP 200 and a non-empty
    `error`. Treating that as success would report a rotation that never
    happened -- the same class of bug `notify/telegram.py` closes for `ok: false`.

    Also checks the two things the response body must never do: appear in the
    exception text, and lose the documented error code (02-RESEARCH Pitfall 4 --
    `invalid_param`, SINGULAR).
    """
    monkeypatch.setattr(
        tiktok_oauth,
        "get_secret",
        lambda entry: {"tiktok_client_key": "ck-live", "tiktok_client_secret": "cs-live"}[
            entry
        ],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert b"ck-live" in request.content, "the client key must be sent"
        return httpx.Response(
            200,
            json={
                "error": "access_token_invalid",
                "error_description": "The access token is invalid or has expired.",
                "log_id": "202608271200",
            },
        )

    with pytest.raises(TikTokOAuthError) as exc:
        tiktok_oauth.live_transport(
            "rt-secret", transport=httpx.MockTransport(handler)
        )

    message = str(exc.value)
    assert "access_token_invalid" in message
    assert "a documented TikTok error code" in message
    assert "ck-live" not in message and "cs-live" not in message
    assert "rt-secret" not in message


def test_a_successful_live_transport_returns_the_parsed_payload(monkeypatch):
    """The negative control for the test above: the same path must pass a good
    body through untouched, or "errors are detected" would be indistinguishable
    from "everything is rejected"."""
    monkeypatch.setattr(tiktok_oauth, "get_secret", lambda entry: "value-" + entry)

    payload = {
        "access_token": "at-live",
        "refresh_token": "rt-live",
        "expires_in": ACCESS_TTL_SECONDS,
        "refresh_expires_in": REFRESH_TTL,
        "open_id": OPEN_ID,
    }
    handler = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))

    assert tiktok_oauth.live_transport("rt-old", transport=handler) == payload


def test_verify_persisted_catches_a_rotation_that_never_landed(life):
    """
    Plan 02-06's live gate, exercised against the failure it exists to catch: the
    transport issued a new token and the credential write never landed. Two
    independent records -- the blob and the fingerprint written just before it --
    disagree, and the verb says so instead of reporting a healthy system.
    """
    conn, f, tt, _notifier, _clock = life
    f.refresh(conn, tt.transport)
    assert f.verify_persisted(conn)["ok"]

    # Simulate the persist that did not happen: the fingerprint records what the
    # transport issued, the blob still holds the predecessor.
    f._store.set(CREDENTIAL_REF + LAST_ISSUED_SUFFIX, "0" * 16)

    result = f.verify_persisted(conn)
    assert not result["ok"]
    assert any("does not match the last issued" in r for r in result["reasons"])
