"""
SPIKE-002 half A: prove the refresh-token persistence is transactional.

Run:  python test_rotation.py

Every scenario kills the process at a different point in the refresh cycle by
raising CrashInjected, then reopens the store from disk -- a genuine restart, not
an in-memory rollback -- and asserts what the system knows afterwards.

The bar is NOT "nothing ever breaks". TikTok can hand out a token we fail to
record no matter how tight the window is. The bar is: the system never ends up
in that state *silently*.
"""

import os
import sys
import tempfile

from mock_tiktok import MockTikTokOAuth
from token_store import (
    CrashInjected,
    NeedsOperator,
    RefreshFailed,
    TokenStore,
    fresh_store,
)

RESULTS = []


def scenario(name):
    def deco(fn):
        def wrapped():
            tmp = os.path.join(tempfile.gettempdir(), "spike002_%s.db" % fn.__name__)
            store = fresh_store(tmp)
            try:
                detail = fn(store, tmp)
                RESULTS.append((name, "PASS", detail))
            except AssertionError as exc:
                RESULTS.append((name, "FAIL", str(exc)))
            except Exception as exc:
                RESULTS.append((name, "ERROR", "%s: %s" % (type(exc).__name__, exc)))
            finally:
                try:
                    store.close()
                except Exception:
                    pass
        wrapped.__name__ = fn.__name__
        return wrapped
    return deco


def reopen(store, path):
    """Simulate a process restart: close the handle, open the file again."""
    store.close()
    return TokenStore(path)


# ---------------------------------------------------------------------------

@scenario("1. Happy path rotates and persists")
def s1(store, path):
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    store.seed("acct", tt.initial_payload())
    before = store.get("acct")["refresh_token"]

    store.refresh("acct", tt.transport)

    after = store.get("acct")["refresh_token"]
    assert after != before, "token did not rotate"
    assert store.inflight("acct") is None, "marker not cleared"
    assert store.get("acct")["generation"] == 1, "generation not bumped"
    return "rt %s -> %s, generation 0 -> 1, marker cleared" % (before, after)


@scenario("2. Rotation exercised TWICE (kickoff requirement)")
def s2(store, path):
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    store.seed("acct", tt.initial_payload())
    seen = [store.get("acct")["refresh_token"]]

    store.refresh("acct", tt.transport)
    seen.append(store.get("acct")["refresh_token"])
    store.refresh("acct", tt.transport)
    seen.append(store.get("acct")["refresh_token"])

    assert len(set(seen)) == 3, "expected 3 distinct tokens, got %r" % (seen,)
    assert store.get("acct")["generation"] == 2, "generation should be 2"
    # The first two are dead on TikTok's side; only the last one is live.
    assert tt.is_dead(seen[0]) and tt.is_dead(seen[1]), "old tokens should be dead"
    assert not tt.is_dead(seen[2]), "current token must be live"
    assert store.get("acct")["refresh_token"] == seen[2], "store must hold the newest"
    return "chain %s, store holds newest, generation 2" % (" -> ".join(seen),)


@scenario("3. Crash BEFORE the POST is harmless")
def s3(store, path):
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    store.seed("acct", tt.initial_payload())
    original = store.get("acct")["refresh_token"]

    try:
        store.refresh("acct", tt.transport, crash_at="after_marker")
        raise AssertionError("crash was not injected")
    except CrashInjected:
        pass

    store = reopen(store, path)
    assert len(tt.calls) == 0, "no POST should have happened"
    assert store.inflight("acct") is not None, "marker should survive the crash"

    result = store.recover("acct", tt.transport)
    assert result["status"] == "repaired", result
    assert store.inflight("acct") is None, "marker not cleared by recover"
    assert store.get("acct")["refresh_token"] != original, "should now hold a new token"
    return "marker survived, recover() repaired without operator involvement"


@scenario("4. Crash AFTER the POST -- the dangerous window -- is LOUD, not silent")
def s4(store, path):
    # Pessimistic reading: TikTok rotates AND kills the old token.
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    store.seed("acct", tt.initial_payload())
    spent = store.get("acct")["refresh_token"]

    try:
        store.refresh("acct", tt.transport, crash_at="after_post")
        raise AssertionError("crash was not injected")
    except CrashInjected:
        pass

    store = reopen(store, path)

    # TikTok issued a replacement we never recorded, and killed what we hold.
    assert len(tt.calls) == 1, "the POST did happen"
    assert tt.is_dead(spent), "mock should have killed the spent token"
    assert store.get("acct")["refresh_token"] == spent, "store still holds the dead one"

    marker = store.inflight("acct")
    assert marker is not None, "marker MUST survive -- this is the whole design"

    try:
        store.recover("acct", tt.transport)
        raise AssertionError("recover() should have escalated, not succeeded")
    except NeedsOperator as exc:
        assert "re-authorization required" in str(exc), str(exc)

    return ("lockout detected at startup and escalated to the operator; "
            "without the marker this would have been a silent outage")


@scenario("5. Same crash, optimistic reading -- recovers by itself")
def s5(store, path):
    # If TikTok does NOT invalidate the old token, the same crash self-heals.
    tt = MockTikTokOAuth(rotate="always", invalidate_old=False)
    store.seed("acct", tt.initial_payload())
    spent = store.get("acct")["refresh_token"]

    try:
        store.refresh("acct", tt.transport, crash_at="after_post")
        raise AssertionError("crash was not injected")
    except CrashInjected:
        pass

    store = reopen(store, path)
    result = store.recover("acct", tt.transport)
    assert result["status"] == "repaired", result
    assert store.get("acct")["refresh_token"] != spent, "should hold a new token"
    assert store.inflight("acct") is None, "marker not cleared"
    return "recovered unattended; same code path, outcome depends only on TikTok"


@scenario("6. Crash inside the transaction leaves NO partial write")
def s6(store, path):
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    store.seed("acct", tt.initial_payload())
    before = dict(store.get("acct"))

    try:
        store.refresh("acct", tt.transport, crash_at="before_commit")
        raise AssertionError("crash was not injected")
    except CrashInjected:
        pass

    store = reopen(store, path)
    after = dict(store.get("acct"))
    assert after["refresh_token"] == before["refresh_token"], "partial write leaked"
    assert after["access_token"] == before["access_token"], "partial write leaked"
    assert after["generation"] == before["generation"], "generation leaked"
    assert store.inflight("acct") is not None, "marker should still be set"
    return "SQLite rolled the whole transaction back; row untouched, marker intact"


@scenario("7. A second refresh cannot start while one is in flight")
def s7(store, path):
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    store.seed("acct", tt.initial_payload())

    try:
        store.refresh("acct", tt.transport, crash_at="after_marker")
    except CrashInjected:
        pass

    store = reopen(store, path)
    try:
        store.refresh("acct", tt.transport)
        raise AssertionError("second refresh should have been refused")
    except NeedsOperator as exc:
        assert "already in flight" in str(exc), str(exc)
    return "double-spend of a refresh token is structurally prevented"


@scenario("8. Non-rotating response is handled (docs say 'may be different')")
def s8(store, path):
    tt = MockTikTokOAuth(rotate="never", invalidate_old=False)
    store.seed("acct", tt.initial_payload())
    before = store.get("acct")["refresh_token"]

    store.refresh("acct", tt.transport)
    after = store.get("acct")["refresh_token"]

    assert after == before, "token should be unchanged when TikTok does not rotate"
    assert store.inflight("acct") is None, "marker not cleared"
    assert store.get("acct")["generation"] == 1, "generation still advances"
    return "no-rotation path is not mistaken for a failure"


@scenario("9. Network failure mid-POST leaves the marker for recover()")
def s9(store, path):
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    store.seed("acct", tt.initial_payload())

    def flaky(_token):
        raise RuntimeError("connection reset by peer")

    try:
        store.refresh("acct", flaky)
        raise AssertionError("should have raised RefreshFailed")
    except RefreshFailed:
        pass

    store = reopen(store, path)
    assert store.inflight("acct") is not None, (
        "marker MUST survive -- a connection reset does not tell us whether "
        "TikTok processed the request"
    )
    result = store.recover("acct", tt.transport)
    assert result["status"] == "repaired", result
    return "ambiguous network failure resolved by probing, not by assuming"


@scenario("10. preflight() never hands out an expired access token")
def s10(store, path):
    tt = MockTikTokOAuth(rotate="always", invalidate_old=True)
    payload = tt.initial_payload()
    store.seed("acct", payload)

    # Force the access token to look 10 minutes from expiry.
    import time as _t
    store._conn.execute(
        "UPDATE tokens SET access_expires_at = ? WHERE open_id = 'acct'",
        (_t.time() + 60,),
    )
    old_access = store.get("acct")["access_token"]

    token = store.preflight("acct", tt.transport, skew=300)
    assert token != old_access, "preflight should have refreshed"
    assert store.get("acct")["generation"] == 1, "refresh should have happened"
    return "expiring token refreshed before use, not after a 401"


# ---------------------------------------------------------------------------

def main():
    for fn in (s1, s2, s3, s4, s5, s6, s7, s8, s9, s10):
        fn()

    width = max(len(n) for n, _, _ in RESULTS)
    print()
    print("SPIKE-002 half A -- transactional refresh-token persistence")
    print("=" * (width + 60))
    failed = 0
    for name, status, detail in RESULTS:
        mark = {"PASS": "PASS", "FAIL": "FAIL", "ERROR": "ERR "}[status]
        if status != "PASS":
            failed += 1
        print("[%s] %-*s  %s" % (mark, width, name, detail))
    print("=" * (width + 60))
    print("%d/%d scenarios passed" % (len(RESULTS) - failed, len(RESULTS)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
