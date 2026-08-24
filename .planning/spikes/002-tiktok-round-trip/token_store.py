"""
Transactional TikTok token store.

The property under test (Brief §B7 risk table, REQ-015): a crash anywhere in the
refresh cycle must never leave the system holding a refresh token the server has
already replaced, without the system *knowing* that happened.

TikTok's documented behaviour:
  - access_token  expires_in         = 86400  (24 hours)
  - refresh_token refresh_expires_in = 31536000 (365 days)
  - "The returned refresh_token may be different than the one passed in the
     payload. You must use the newly-returned token if the value is different
     than the previous one."   -- developers.tiktok.com/doc/oauth-user-access-token-management

Note "may be different". TikTok documents that rotation *can* happen and that we
must honour it. It does NOT document that the old token is invalidated when it
does. That is the load-bearing unknown, and it is why this store is built to be
correct under the pessimistic reading (old token dead the moment a new one is
issued) while still attempting the optimistic recovery path.

Design: the same outbox/intent pattern REQ-001 uses for publishing.

    1. BEGIN IMMEDIATE -> write a refresh-in-flight marker holding the token we
       are about to spend, plus a monotonically increasing attempt id. COMMIT.
    2. POST to TikTok. (Crash window B lives here.)
    3. BEGIN IMMEDIATE -> write the new tokens AND clear the marker in the same
       transaction. COMMIT.

If the process dies between 2 and 3, the marker survives. On startup, a marker
means: "a refresh may have completed on TikTok's side that we never recorded."
That is a known-uncertain state, not a silent one. recover() turns it into
either a repaired state or a page to the operator.

Pure stdlib on purpose -- no pip install, no wheel risk on Python 3.14.
"""

import json
import os
import sqlite3
import time
import uuid

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS tokens (
    open_id             TEXT PRIMARY KEY,
    access_token        TEXT NOT NULL,
    access_expires_at   REAL NOT NULL,
    refresh_token       TEXT NOT NULL,
    refresh_expires_at  REAL NOT NULL,
    scope               TEXT,
    generation          INTEGER NOT NULL DEFAULT 0,
    updated_at          REAL NOT NULL
);

-- At most one in-flight refresh per account. The PRIMARY KEY is the lock.
CREATE TABLE IF NOT EXISTS refresh_inflight (
    open_id        TEXT PRIMARY KEY,
    attempt_id     TEXT NOT NULL,
    spent_refresh  TEXT NOT NULL,   -- the token we are about to hand to TikTok
    generation     INTEGER NOT NULL,
    started_at     REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL NOT NULL,
    category   TEXT NOT NULL,
    open_id    TEXT,
    detail     TEXT
);
"""


class CrashInjected(Exception):
    """Raised by a test hook to simulate the process dying at a chosen point."""


class RefreshFailed(Exception):
    pass


class NeedsOperator(Exception):
    """Unrecoverable without a human. This is the page-the-operator path."""


class TokenStore:
    def __init__(self, path):
        self.path = path
        self._conn = sqlite3.connect(path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)

    # ---- plumbing ---------------------------------------------------------

    def close(self):
        self._conn.close()

    def log(self, category, open_id=None, **detail):
        self._conn.execute(
            "INSERT INTO events (ts, category, open_id, detail) VALUES (?,?,?,?)",
            (time.time(), category, open_id, json.dumps(detail, default=str)),
        )

    def events(self):
        rows = self._conn.execute(
            "SELECT ts, category, open_id, detail FROM events ORDER BY id"
        ).fetchall()
        return [
            {
                "ts": r["ts"],
                "category": r["category"],
                "open_id": r["open_id"],
                "detail": json.loads(r["detail"]),
            }
            for r in rows
        ]

    def get(self, open_id):
        r = self._conn.execute(
            "SELECT * FROM tokens WHERE open_id = ?", (open_id,)
        ).fetchone()
        return dict(r) if r else None

    def inflight(self, open_id):
        r = self._conn.execute(
            "SELECT * FROM refresh_inflight WHERE open_id = ?", (open_id,)
        ).fetchone()
        return dict(r) if r else None

    # ---- initial seed from the authorization_code exchange ----------------

    def seed(self, open_id, payload):
        now = time.time()
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                """INSERT OR REPLACE INTO tokens
                   (open_id, access_token, access_expires_at, refresh_token,
                    refresh_expires_at, scope, generation, updated_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    open_id,
                    payload["access_token"],
                    now + payload["expires_in"],
                    payload["refresh_token"],
                    now + payload["refresh_expires_in"],
                    payload.get("scope", ""),
                    0,
                    now,
                ),
            )
            self.log("seed", open_id, scope=payload.get("scope", ""))
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    # ---- the refresh cycle ------------------------------------------------

    def refresh(self, open_id, transport, crash_at=None):
        """Refresh with write-ahead intent.

        transport(refresh_token) -> dict   (the TikTok POST, injected for testing)
        crash_at in {"after_marker", "after_post", "before_commit"} simulates the
        process dying at that point by raising CrashInjected.
        """
        cur = self.get(open_id)
        if cur is None:
            raise RefreshFailed("no tokens for %s" % open_id)

        stale = self.inflight(open_id)
        if stale is not None:
            raise NeedsOperator(
                "refresh already in flight (attempt %s) -- run recover() first"
                % stale["attempt_id"]
            )

        attempt_id = uuid.uuid4().hex
        spent = cur["refresh_token"]
        generation = cur["generation"]

        # --- step 1: durably record what we are about to spend -------------
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                """INSERT INTO refresh_inflight
                   (open_id, attempt_id, spent_refresh, generation, started_at)
                   VALUES (?,?,?,?,?)""",
                (open_id, attempt_id, spent, generation, time.time()),
            )
            self.log("refresh.intent", open_id, attempt=attempt_id, generation=generation)
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

        if crash_at == "after_marker":
            raise CrashInjected("died after writing intent, before POST")

        # --- step 2: spend it ---------------------------------------------
        try:
            payload = transport(spent)
        except Exception as exc:
            # The POST failed. We do NOT know whether TikTok processed it.
            # Leave the marker in place: recover() decides, not this call.
            self.log("refresh.post_failed", open_id, attempt=attempt_id, error=str(exc))
            raise RefreshFailed(str(exc))

        self.log(
            "refresh.post_ok",
            open_id,
            attempt=attempt_id,
            rotated=payload["refresh_token"] != spent,
        )

        if crash_at == "after_post":
            # THE DANGEROUS WINDOW. TikTok has issued new tokens. We have not
            # recorded them. Without the marker this is a silent outage.
            raise CrashInjected("died after POST succeeded, before persist")

        # --- step 3: persist new tokens and clear the marker, atomically ---
        now = time.time()
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            if crash_at == "before_commit":
                raise CrashInjected("died inside the transaction, before COMMIT")
            self._conn.execute(
                """UPDATE tokens SET access_token=?, access_expires_at=?,
                       refresh_token=?, refresh_expires_at=?, scope=?,
                       generation=?, updated_at=?
                   WHERE open_id=?""",
                (
                    payload["access_token"],
                    now + payload["expires_in"],
                    payload["refresh_token"],
                    now + payload["refresh_expires_in"],
                    payload.get("scope", cur["scope"]),
                    generation + 1,
                    now,
                    open_id,
                ),
            )
            self._conn.execute(
                "DELETE FROM refresh_inflight WHERE open_id=? AND attempt_id=?",
                (open_id, attempt_id),
            )
            self.log("refresh.persisted", open_id, attempt=attempt_id,
                     generation=generation + 1)
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

        return payload

    # ---- startup recovery -------------------------------------------------

    def recover(self, open_id, transport):
        """Called on process start. Turns an uncertain state into a known one.

        A marker means a refresh may have completed on TikTok's side that we
        never recorded. We cannot ask TikTok "did you rotate?" -- there is no
        such endpoint. So we probe: try the token we still hold.

          - probe succeeds -> either TikTok never rotated, or it does not
            invalidate the old token. Either way we are fine, and we now hold a
            fresh pair. Clear the marker.
          - probe fails     -> the old token is dead and the replacement was
            never persisted. Unrecoverable without a human re-auth. PAGE.

        The critical property is that neither outcome is silent.
        """
        marker = self.inflight(open_id)
        if marker is None:
            return {"status": "clean"}

        self.log("recover.start", open_id, attempt=marker["attempt_id"])
        try:
            payload = transport(marker["spent_refresh"])
        except Exception as exc:
            self.log("recover.failed", open_id, attempt=marker["attempt_id"],
                     error=str(exc))
            raise NeedsOperator(
                "refresh token spent and replacement never persisted; "
                "re-authorization required (attempt %s): %s"
                % (marker["attempt_id"], exc)
            )

        now = time.time()
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                """UPDATE tokens SET access_token=?, access_expires_at=?,
                       refresh_token=?, refresh_expires_at=?,
                       generation=?, updated_at=?
                   WHERE open_id=?""",
                (
                    payload["access_token"],
                    now + payload["expires_in"],
                    payload["refresh_token"],
                    now + payload["refresh_expires_in"],
                    marker["generation"] + 1,
                    now,
                    open_id,
                ),
            )
            self._conn.execute(
                "DELETE FROM refresh_inflight WHERE open_id=?", (open_id,)
            )
            self.log("recover.repaired", open_id, attempt=marker["attempt_id"])
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

        return {"status": "repaired", "payload": payload}

    # ---- pre-flight check before every scheduled post (REQ-015) -----------

    def preflight(self, open_id, transport, skew=300):
        """Returns a usable access token or raises. Never returns a stale one."""
        marker = self.inflight(open_id)
        if marker is not None:
            self.recover(open_id, transport)

        cur = self.get(open_id)
        if cur is None:
            raise NeedsOperator("no tokens for %s" % open_id)
        if time.time() > cur["refresh_expires_at"]:
            raise NeedsOperator("refresh token expired; re-authorization required")
        if time.time() + skew >= cur["access_expires_at"]:
            self.log("preflight.refreshing", open_id)
            self.refresh(open_id, transport)
            cur = self.get(open_id)
        return cur["access_token"]


def fresh_store(path):
    if os.path.exists(path):
        os.remove(path)
    for suffix in ("-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.remove(path + suffix)
    return TokenStore(path)
