"""
Direct TikTok OAuth with transactional refresh rotation (REQ-015).

What this module is, and what it deliberately is NOT
----------------------------------------------------
This is SPIKE-002's `live_tiktok.py` + `token_store.py` PORTED to production. It
is the **separate direct-OAuth track** resolved in 02-RESEARCH Open Question 1:
the Zernio-routed publish path (D-29/D-30/D-31) never holds a TikTok token --
Zernio's own audited app owns that OAuth relationship entirely -- so nothing here
is imported by, or imports from, the publish path. REQ-015 and ROADMAP success
criterion 4 are satisfied HERE, and the two tracks share only the generic
`db/outbox.py` primitive. Threading a TikTok token through the Zernio adapter
"just in case" is an anti-pattern 02-RESEARCH names explicitly; the absence of
any import edge between the two is what keeps that structural rather than
remembered.

Per D-33's spirit this module carries ONLY the OAuth / creator-info / publish-
status surface. There is no like, follow, outbound-comment or DM code here and
there never will be (REQ-003); plan 02-04's AST tripwire scans `connectors/`.

The guarantee: DETECTION, not survival
--------------------------------------
    1. `begin_intent`  -- record which credential we are about to spend.
                          COMMITTED before the POST.
    2. the POST to TikTok, with NO transaction open.
    3. secret-store write, then `clear_intent` -- the accounts row update and the
       marker deletion in ONE transaction.

If the process dies between 2 and 3, TikTok has issued a replacement and we never
recorded it. Nothing in this design can undo that -- there is no distributed
transaction between Supabase and TikTok, and pretending otherwise is the failure
D-14 names. What IS guaranteed is that the crash leaves a committed marker, so
`recover()` finds it, probes, and either repairs the state or PAGES. Neither
outcome is silent. That is the property REQ-015 actually requires.

Why the credential write is ordered BEFORE `clear_intent`
---------------------------------------------------------
A DPAPI write and a Postgres transaction cannot be made atomic with each other.
The ordering is chosen so the non-atomic gap fails SAFE: if the transaction then
rolls back we hold the NEW (live) token with the marker still set, which recovery
repairs unattended. The opposite order would leave us holding a possibly-dead
token with no marker -- the silent state this whole design exists to eliminate.
The ordering is asserted at the SOURCE level by
`tests/test_tiktok_oauth.py::test_credentials_are_written_before_clear_intent`,
because no runtime observation of the happy path can distinguish the two.

Three porting substitutions (02-PATTERNS)
-----------------------------------------
  * stdlib `urllib` -> `httpx`, with `notify/telegram.py`'s discipline: a
    deliberately broad `except`, `from None` so the chained exception cannot drag
    a secret back into the traceback, and every message scrubbed. The token
    endpoint's RESPONSE BODY contains `access_token` and `refresh_token`, so it
    is never formatted into an exception or a log line.
    `urllib` is not imported at all -- `httpx.QueryParams` does the query
    encoding and the percent-decoding the docs call for.
  * the spike's SQLite `refresh_inflight` table -> `db/outbox.py` rows with
    `kind='token_refresh'`, over the D-05 chokepoint (`db.client.get_conn`).
  * environment variables -> the machine-scoped DPAPI store (`ops/secrets.py`).
    Sourcing credentials from the process environment is exactly what D-22
    forbids in production, so there is no code path here that reads one.

On httpx logging (T-02-04)
--------------------------
`notify/telegram.py` installs a redacting filter on httpx's logger because
Telegram puts its bot token in the URL PATH, which httpx logs at INFO. TikTok
does not: the client key, client secret and refresh token all ride in a
form-encoded request BODY, and httpx logs only the request line. So the leak
vector here is our own exception and log text, and that is what the scrubbing
below addresses. This is a reasoned absence, not an oversight -- if a future call
site ever puts a secret in a URL, the telegram filter pattern is the template.

Operator CLI
------------
    python -m connectors.tiktok_oauth authorize          # consent URL + grant
    python -m connectors.tiktok_oauth rotate             # one live refresh
    python -m connectors.tiktok_oauth status             # marker + expiry
    python -m connectors.tiktok_oauth verify-persisted    # plan 02-06's gate

No verb ever prints a token value. Equality is reported through a truncated
SHA-256 fingerprint (the `[Phase 1]` session-id precedent), so the live proof in
plan 02-06 can be recorded in a SUMMARY without recording a credential.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import pathlib
import sys
from typing import Any, Callable, Protocol

import httpx

# Running this as a SCRIPT (`python connectors/tiktok_oauth.py`) puts
# `connectors/` on sys.path rather than the repo root, so `from db.client import
# ...` would fail. Running it as a MODULE works without this. Both are supported
# for the reason `ops/store_secret.py:36-45` gives: a tool that only works when
# invoked the less obvious way is a tool that gets abandoned at the first error
# message.
_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from db.client import log_event  # noqa: E402  (imports follow the bootstrap)
from db.outbox import (  # noqa: E402
    AlreadyInFlight,
    CrashInjected,
    begin_intent,
    clear_intent,
    pending_intents,
)
from ops.secrets import get_secret, set_secret  # noqa: E402

logger = logging.getLogger(__name__)

__all__ = [
    "AUTHORIZE_URL",
    "CREATOR_INFO_URL",
    "INIT_URL",
    "KIND",
    "NeedsOperator",
    "STATUS_URL",
    "SCOPES",
    "TOKEN_URL",
    "TikTokOAuthError",
    "TokenLifecycle",
    "TokenRefreshFailed",
    "live_transport",
    "main",
]

# ---------------------------------------------------------------------------
# Transcribed constants
# ---------------------------------------------------------------------------
#
# `[V]` transcribed from the live TikTok docs on 2026-08-24 during SPIKE-002 and
# carried over VERBATIM from `.planning/spikes/002-tiktok-round-trip/
# live_tiktok.py:50-56` (whose own module docstring, lines 9-16, records the
# fetch). Copied rather than re-derived from memory: a URL retyped from memory is
# an unverified claim wearing a verified claim's tag.

AUTHORIZE_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
CREATOR_INFO_URL = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"

SCOPES = "user.info.basic,video.publish,video.upload"

# `[V]` Registered redirect URIs must be absolute, HTTPS, static (no query
# parameters) and fragment-free -- so no localhost callback can ever work
# (SPIKE-002 README, "Hard constraint discovered during research"). This is the
# Phase 1 Vercel site's route, which is why REQ-032's public site was a blocking
# dependency rather than parallel paperwork.
REDIRECT_URI = "https://media-agency-ops.vercel.app/callback"

# `[V]` developers.tiktok.com/doc/oauth-user-access-token-management: the ACCESS
# token expires in 24h and the REFRESH token in 365 days. The brief's §B7 claim
# of a daily-expiring single-use refresh token was corrected in REQ-015 after
# SPIKE-002 read the primary source. Rotation is documented only as "may be
# different" -- predecessor invalidation is UNDOCUMENTED and stays `[M]`, which
# is why `recover()` is built correct under the pessimistic reading while still
# attempting the optimistic probe.
ACCESS_TTL_SECONDS = 86400
REFRESH_TTL_SECONDS = 31536000

# `[V]` developers.tiktok.com/doc/content-posting-api-reference-direct-post,
# fetched 2026-08-27 (02-RESEARCH Common Pitfalls #4). Note `invalid_param`
# SINGULAR. `connectors/fakes/fake_tiktok.py` carried the plural `invalid_params`
# as a self-declared PLACEHOLDER until plan 02-04, which corrected it against
# this same primary source -- so the fake now agrees with this tuple rather than
# standing as a second, wrong spelling of the same code.
TIKTOK_ERROR_CODES = (
    "invalid_param",
    "spam_risk_too_many_posts",
    "spam_risk_user_banned_from_posting",
    "reached_active_user_cap",
    "unaudited_client_can_only_post_to_private_accounts",
    "url_ownership_unverified",
    "privacy_level_option_mismatch",
    "access_token_invalid",
    "scope_not_authorized",
    "rate_limit_exceeded",
)

#: The outbox `kind` for this track. Joins `publish` as a second kind; the
#: primitive itself is unchanged (D-12), and kinds are independent namespaces.
KIND = "token_refresh"

#: Secret-store entry names, registered in `ops/store_secret.py`'s KNOWN dict.
CLIENT_KEY_ENTRY = "tiktok_client_key"
CLIENT_SECRET_ENTRY = "tiktok_client_secret"

#: The default `accounts.credential_ref` for this track -- the NAME of the store
#: entry holding the tokens, never the tokens themselves
#: (`db/migrations/002_full_schema.sql:109-113`).
DEFAULT_CREDENTIAL_REF = "tiktok_direct_oauth"

#: Suffix of the companion entry holding the fingerprint of the refresh token the
#: LAST transport response issued. Written before the credential blob, so a crash
#: between the two writes is visible as a mismatch rather than as nothing.
LAST_ISSUED_SUFFIX = ".last_issued_fp"

# There is deliberately no `.oauth_state` store entry any more. `cmd_authorize`
# used to persist the pending `state` nonce and then compare the returned value
# against its own in-process variable, never against what it had written -- so
# the entry had no reader anywhere in the tree, accumulated one stale nonce per
# `authorize` run, and read from the outside like a persisted CSRF control it
# was not (WR-13, prior IN-02).
#
# The in-process comparison is the correct check for this flow: `authorize`
# issues the nonce, prompts for the redirect URL and verifies the round trip in
# one process. A two-invocation flow would not be helped by the entry either --
# passing `--code` regenerates `state` before comparing, so it could never match
# a nonce issued by an earlier run. Persisting it would have to come with that
# flow actually existing.
#
# Entries left in the store by earlier versions are inert and can be deleted.

#: REQ-015's pre-flight margin. A token that expires inside this window is
#: refreshed rather than handed out.
DEFAULT_SKEW_SECONDS = 300

TIMEOUT_SECONDS = 20.0

_REDACTION = "<REDACTED>"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class TikTokOAuthError(RuntimeError):
    """A TikTok OAuth call failed. The message has been scrubbed of secrets."""


class TikTokNotConfigured(TikTokOAuthError):
    """A required secret is absent from the machine-scoped store."""


class TokenRefreshFailed(TikTokOAuthError):
    """
    The refresh POST failed, or returned an unusable body.

    Whether TikTok processed it is UNKNOWN, which is why the marker is left in
    place: `recover()` decides, not the call that failed.
    """


class NeedsOperator(TikTokOAuthError):
    """
    Unrecoverable without a human. This is the page-the-operator path.

    Raised when the spent refresh token no longer works AND its replacement was
    never persisted -- the dangerous window. The state stays DETECTED (the marker
    is not dropped on the way out) until a human re-authorizes.
    """


def _scrub(text: str, *secrets: str | None) -> str:
    """Replace every occurrence of each secret with a redaction marker."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, _REDACTION)
    return text


def _fingerprint(value: str | None) -> str | None:
    """
    Truncated SHA-256 of a token: correlation without a usable handle.

    The `[Phase 1]` session-id precedent -- enough to answer "is this the same
    value as the one the transport issued?" in a log line, a CLI verb and a
    SUMMARY, with nothing that can be replayed if any of those leak.
    """
    if not value:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _die(message: str) -> Callable[[], None]:
    """Build a crash seam callable for begin_intent/clear_intent."""

    def crash() -> None:
        raise CrashInjected(message)

    return crash


# ---------------------------------------------------------------------------
# The credential store
# ---------------------------------------------------------------------------


class SecretStore(Protocol):
    """The two operations this module needs from a credential store."""

    def get(self, name: str) -> str | None: ...

    def set(self, name: str, value: str) -> None: ...


class MachineScopedStore:
    """
    The PRODUCTION DEFAULT: `ops/secrets.py`, the machine-scoped DPAPI store.

    `get_secret` / `set_secret` are resolved as module globals at CALL time
    rather than captured at import, so a test can monkeypatch
    `connectors.tiktok_oauth.get_secret` and observe that a `TokenLifecycle`
    built with NO `store` argument really does read and write through them
    (`tests/test_paging.py` establishes the same technique for notify.telegram).
    An injected-dict test alone cannot catch a missing production default.
    """

    def get(self, name: str) -> str | None:
        return get_secret(name)

    def set(self, name: str, value: str) -> None:
        set_secret(name, value)


def _require_secret(entry: str) -> str:
    value = get_secret(entry)
    if not value:
        raise TikTokNotConfigured(
            f"No {entry!r} in the machine-scoped secret store. Store it with:  "
            f".venv\\Scripts\\python.exe -m ops.store_secret {entry}"
        )
    return value.strip()


# ---------------------------------------------------------------------------
# The live transport (D-10: swapping the mock for this is a transport change
# and nothing else)
# ---------------------------------------------------------------------------


def _post_form(
    url: str,
    fields: dict[str, str],
    *,
    secrets: tuple[str | None, ...] = (),
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """
    Form-encoded POST returning the parsed body, with nothing leaking out.

    The broad `except` is deliberate, for `notify/telegram.py:271-282`'s reason:
    the point is not to classify the failure, it is to guarantee that no
    exception carrying a request or response detail escapes this module. `from
    None` rather than `from exc` because the chained httpx exception holds the
    request -- chaining would put back exactly what this line exists to remove.
    """
    try:
        with httpx.Client(transport=transport) as client:
            response = client.post(
                url,
                data=fields,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:  # noqa: BLE001 -- deliberately broad, see above
        raise TikTokOAuthError(
            f"TikTok POST {url} failed: {_scrub(str(exc), *secrets)}"
        ) from None

    _raise_for_error_field(payload, url, secrets)
    if not isinstance(payload, dict):
        raise TikTokOAuthError(f"TikTok POST {url} returned a non-object body")
    return payload


def _raise_for_error_field(
    payload: Any, url: str, secrets: tuple[str | None, ...] = ()
) -> None:
    """
    A 200 carrying a non-empty `error` is a FAILURE.

    TikTok uses two shapes: the token endpoint returns a flat
    `{"error": "...", "error_description": "..."}`, while the content-posting
    endpoints nest `{"error": {"code": "ok"|..., "message": ...}}` where `ok`
    means success. Treating either as success would report a rotation that never
    happened -- the same class of bug as Telegram's `ok: false` on a 200.
    """
    if not isinstance(payload, dict):
        return
    error = payload.get("error")
    if not error:
        return

    if isinstance(error, dict):
        code = error.get("code")
        if code in (None, "ok"):
            return
        description = error.get("message", "")
    else:
        code = str(error)
        description = str(payload.get("error_description", ""))

    known = " (a documented TikTok error code)" if code in TIKTOK_ERROR_CODES else ""
    raise TikTokOAuthError(
        f"TikTok POST {url} returned error {code!r}{known}: "
        f"{_scrub(str(description), *secrets)}"
    )


def live_transport(
    refresh_token: str, *, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """
    Drop-in replacement for the mock's `transport(refresh_token) -> dict`.

    Identical signature to `MockTikTokOAuth.transport`, which is what makes the
    live swap a transport change and nothing else (D-10). Credentials are fetched
    at CALL time from the machine-scoped store (D-22) -- never cached on an
    object, never passed in, never read from the environment.
    """
    client_key = _require_secret(CLIENT_KEY_ENTRY)
    client_secret = _require_secret(CLIENT_SECRET_ENTRY)
    return _post_form(
        TOKEN_URL,
        {
            "client_key": client_key,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        secrets=(client_key, client_secret, refresh_token),
        transport=transport,
    )


def exchange_code(
    code: str, *, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """The one-time authorization_code grant. Returns the token payload."""
    client_key = _require_secret(CLIENT_KEY_ENTRY)
    client_secret = _require_secret(CLIENT_SECRET_ENTRY)
    return _post_form(
        TOKEN_URL,
        {
            "client_key": client_key,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": REDIRECT_URI,
        },
        secrets=(client_key, client_secret, code),
        transport=transport,
    )


def consent_url(state: str) -> str:
    """
    Build the consent URL an operator opens in a browser.

    `httpx.QueryParams` rather than `urllib.parse.urlencode`: this module imports
    no `urllib` at all, so there is exactly one HTTP stack in it and no second
    way for a URL to get built.
    """
    params = httpx.QueryParams(
        {
            "client_key": _require_secret(CLIENT_KEY_ENTRY),
            "scope": SCOPES,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "state": state,
        }
    )
    return f"{AUTHORIZE_URL}?{params}"


def parse_callback(pasted: str) -> tuple[str, str | None]:
    """
    Accept either a bare `code` or the whole redirect URL. Returns (code, state).

    TikTok's docs are explicit that the code "should be URL decoded". A bare code
    is decoded with `+` protected first, so this matches `unquote` (percent-
    decoding only) rather than form decoding -- a literal `+` in a code must stay
    a `+`, not silently become a space.
    """
    pasted = pasted.strip()
    if pasted.lower().startswith("http"):
        params = httpx.URL(pasted).params
        return params.get("code", ""), params.get("state")
    protected = pasted.replace("+", "%2B")
    return httpx.QueryParams("code=" + protected).get("code", ""), None


# ---------------------------------------------------------------------------
# The lifecycle
# ---------------------------------------------------------------------------

REQUIRED_TOKEN_FIELDS = ("access_token", "refresh_token", "expires_in")


class TokenLifecycle:
    """
    `token_store.py`'s refresh cycle, rebuilt on `db/outbox.py` for production.

    Two stores, deliberately
    ------------------------
    Tokens live in the machine-scoped DPAPI store (D-22); the DB holds only
    `accounts.credential_ref` (the entry NAME) and `accounts.token_expires_at`.
    That split is not test convenience -- `accounts.credential_ref`'s own column
    comment says a secret written into that table has been moved into a database
    the service-role key reads with RLS bypassed.

    Everything external is injectable, so the tests drive this class rather than
    a test-local reimplementation of it: `store` (defaulting to the real DPAPI
    store), `notifier` (defaulting to the composition root's fail-closed
    factory), `clock` (defaulting to the wall clock), and the `transport`
    argument on every method that makes a call.
    """

    def __init__(
        self,
        account_id: int,
        open_id: str,
        *,
        credential_ref: str = DEFAULT_CREDENTIAL_REF,
        store: SecretStore | None = None,
        notifier: Any | None = None,
        clock: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.account_id = account_id
        self.open_id = open_id
        self.credential_ref = credential_ref
        # PRODUCTION DEFAULT. A caller that passes nothing gets ops.secrets.
        self._store: SecretStore = store if store is not None else MachineScopedStore()
        self._notifier = notifier
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))

    # -- clock ---------------------------------------------------------------

    def _now(self) -> dt.datetime:
        now = self._clock()
        if now.tzinfo is None:  # a naive clock would compare wrong against TIMESTAMPTZ
            now = now.replace(tzinfo=dt.timezone.utc)
        return now

    # -- the credential store ------------------------------------------------

    def held(self, ref: str | None = None) -> dict[str, Any] | None:
        """The stored credential blob, or None if this account has never seeded."""
        raw = self._store.get(ref or self.credential_ref)
        if not raw:
            return None
        return json.loads(raw)

    def _require_held(self, ref: str | None = None) -> dict[str, Any]:
        blob = self.held(ref)
        if blob is None:
            raise TikTokNotConfigured(
                f"no TikTok credentials stored under {ref or self.credential_ref!r}. "
                f"Run:  python -m connectors.tiktok_oauth authorize"
            )
        return blob

    def held_refresh(self, ref: str | None = None) -> str:
        return self._require_held(ref)["refresh_token"]

    def held_access(self) -> str:
        return self._require_held()["access_token"]

    @property
    def generation(self) -> int:
        blob = self.held()
        return int(blob["generation"]) if blob else 0

    def last_issued_fingerprint(self) -> str | None:
        return self._store.get(self.credential_ref + LAST_ISSUED_SUFFIX)

    # -- persistence ---------------------------------------------------------

    def _write_credentials(self, payload: dict[str, Any]) -> dt.datetime:
        """
        Persist a validated token payload. Returns the absolute access expiry.

        The fingerprint of what the transport just issued is written FIRST, so a
        crash between the two writes shows up as a `verify-persisted` mismatch
        rather than as silence. Expiry is computed ONCE here, from `expires_in`,
        against this object's single clock -- so the DB column and every later
        pre-flight comparison agree instead of drifting apart across repeated
        `now()` calls on two different machines' clocks.
        """
        now = self._now()
        access_expires_at = now + dt.timedelta(seconds=int(payload["expires_in"]))
        refresh_expires_in = payload.get("refresh_expires_in")
        refresh_expires_at = (
            now + dt.timedelta(seconds=int(refresh_expires_in))
            if refresh_expires_in
            else None
        )
        previous = self.held()

        self._store.set(
            self.credential_ref + LAST_ISSUED_SUFFIX,
            _fingerprint(payload["refresh_token"]) or "",
        )
        self._store.set(
            self.credential_ref,
            json.dumps(
                {
                    "open_id": payload.get(
                        "open_id", previous.get("open_id") if previous else self.open_id
                    ),
                    "scope": payload.get(
                        "scope", previous.get("scope") if previous else ""
                    ),
                    "access_token": payload["access_token"],
                    "refresh_token": payload["refresh_token"],
                    "access_expires_at": access_expires_at.isoformat(),
                    "refresh_expires_at": (
                        refresh_expires_at.isoformat() if refresh_expires_at else None
                    ),
                    "generation": (int(previous["generation"]) + 1) if previous else 0,
                    "updated_at": now.isoformat(),
                }
            ),
        )
        return access_expires_at

    def _apply_result(
        self, access_expires_at: dt.datetime
    ) -> Callable[[Any], None]:
        """
        The DB half of the result, run INSIDE `clear_intent`'s transaction.

        No I/O of its own (`db/outbox.py:168-196`): anything here holds row locks.
        The timestamp is passed as a bound parameter rather than computed with
        SQL `now()`, so the value the pre-flight later compares against was
        produced by the same clock that will do the comparing.
        """

        def apply(conn: Any) -> None:
            conn.execute(
                "UPDATE accounts SET token_expires_at = %s, status = %s WHERE id = %s",
                (access_expires_at, "active", self.account_id),
            )
            log_event(
                conn,
                "token_refresh.persisted",
                open_id=self.open_id,
                credential_ref=self.credential_ref,
                account_id=self.account_id,
                token_expires_at=access_expires_at.isoformat(),
            )

        return apply

    def db_expiry(self, conn: Any) -> dt.datetime | None:
        row = conn.execute(
            "SELECT token_expires_at FROM accounts WHERE id = %s", (self.account_id,)
        ).fetchone()
        return row[0] if row else None

    def marker(self, conn: Any) -> dict[str, Any] | None:
        for row in pending_intents(conn, KIND):
            if row["intent_key"] == self.open_id:
                return row
        return None

    # -- the initial grant ---------------------------------------------------

    def seed(self, conn: Any, payload: dict[str, Any]) -> None:
        """
        Record the authorization_code grant's tokens.

        No write-ahead marker: nothing was SPENT here. An authorization code is
        single-use and short-lived, so a crash mid-seed costs one repeat of the
        browser consent -- there is no state that could be silently wrong, which
        is the only thing the marker exists to prevent.
        """
        validated = validate_token_payload(payload)
        access_expires_at = self._write_credentials(validated)
        with conn.transaction():
            self._apply_result(access_expires_at)(conn)

    # -- the refresh cycle ---------------------------------------------------

    def refresh(
        self,
        conn: Any,
        transport: Callable[[str], dict[str, Any]],
        crash_at: str | None = None,
    ) -> dict[str, Any]:
        """
        One rotation, write-ahead. Raises `AlreadyInFlight` if one is pending.

        `crash_at` in {"after_marker", "after_post", "before_commit"} is the test
        seam carried over from `token_store.py`; an injected exception hits the
        exact instruction boundary a test means to hit, every time.
        """
        held = self._require_held()
        spent = held["refresh_token"]

        attempt = begin_intent(
            conn,
            KIND,
            self.open_id,
            payload={
                "open_id": self.open_id,
                # A REFERENCE to the credential about to be spent, never the
                # credential. Recovery resolves it through the store, because
                # after a real restart there is no in-memory object to ask.
                "credential_ref": self.credential_ref,
                "generation": int(held["generation"]),
            },
            generation=int(held["generation"]),
            crash_after_begin=(
                _die("died after writing intent, before POST")
                if crash_at == "after_marker"
                else None
            ),
        )

        # --- the side effect, with NO transaction open ----------------------
        try:
            payload = transport(spent)
        except Exception as exc:
            # We do NOT know whether TikTok processed it. Leave the marker:
            # recover() decides, not this call.
            log_event(
                conn,
                "token_refresh.post_failed",
                open_id=self.open_id,
                attempt_id=attempt,
                error=_scrub(str(exc), spent),
            )
            raise TokenRefreshFailed(_scrub(str(exc), spent)) from None

        # A body missing either token is a FAILURE, checked before anything is
        # written: a half-persisted rotation is the state this design exists to
        # make impossible, so "nothing partial" has to include the validation.
        payload = validate_token_payload(payload)

        if crash_at == "after_post":
            # THE DANGEROUS WINDOW. TikTok has issued new tokens and we have not
            # recorded them. Without the marker this is a silent outage.
            raise CrashInjected("died after POST succeeded, before persist")

        access_expires_at = self._write_credentials(payload)
        clear_intent(
            conn,
            KIND,
            self.open_id,
            attempt,
            self._apply_result(access_expires_at),
            crash_before_clear=(
                _die("died inside the transaction, before COMMIT")
                if crash_at == "before_commit"
                else None
            ),
        )
        return payload

    # -- startup recovery ----------------------------------------------------

    def recover(
        self, conn: Any, transport: Callable[[str], dict[str, Any]]
    ) -> dict[str, Any]:
        """
        Turn an uncertain state into a known one. Lives here, not in the
        primitive, because probing is per-kind (D-14).

        There is no TikTok endpoint that answers "did you rotate?", so the probe
        is to spend the token we still hold:

          * it works  -> either TikTok never rotated, or it does not invalidate
            the predecessor. Either way we now hold a fresh pair; clear the
            marker.
          * it fails  -> the old token is dead and the replacement was never
            persisted. Unrecoverable without a human. PAGE, and LEAVE the marker:
            the state stays detected until somebody resolves it.

        Called twice on the same marker, the second call is a no-op -- the first
        one either cleared it or left an escalation that raises again on the same
        evidence, never a second silent probe.
        """
        marker = self.marker(conn)
        if marker is None:
            return {"status": "clean"}

        ref = marker["payload_json"].get("credential_ref", self.credential_ref)
        held = self._require_held(ref)
        log_event(
            conn,
            "token_refresh.recover_start",
            open_id=self.open_id,
            attempt_id=marker["attempt_id"],
        )

        try:
            payload = validate_token_payload(transport(held["refresh_token"]))
        except Exception as exc:
            self._escalate(conn, marker, exc)
            raise NeedsOperator(
                "refresh token spent and replacement never persisted; "
                "re-authorization required (attempt %s): %s"
                % (marker["attempt_id"], _scrub(str(exc), held["refresh_token"]))
            ) from None

        access_expires_at = self._write_credentials(payload)
        clear_intent(
            conn,
            KIND,
            self.open_id,
            marker["attempt_id"],
            self._apply_result(access_expires_at),
        )
        return {"status": "repaired", "payload": payload}

    # -- pre-flight before every scheduled post (REQ-015) --------------------

    def preflight(
        self,
        conn: Any,
        transport: Callable[[str], dict[str, Any]],
        skew: int = DEFAULT_SKEW_SECONDS,
    ) -> str:
        """
        Return a usable access token, or raise. Never returns a stale one.

        This is the NARROW reading of REQ-015's pre-flight clause, scoped to this
        track (02-RESEARCH Open Question 3): our own token's freshness. The broad
        reading -- is the account still connected -- belongs to the Zernio path's
        `creator_info` pre-flight and is not this module's business.

        A failure here aborts BEFORE any platform call and pages, because the
        alternative is discovering the dead token at the moment of publishing,
        when the post is already half-made and nobody is awake.
        """
        if self.marker(conn) is not None:
            # recover() pages on its own unrecoverable path; do not double-page.
            self.recover(conn, transport)

        expiry = self.db_expiry(conn)
        if expiry is None or self._now() + dt.timedelta(seconds=skew) >= expiry:
            try:
                self.refresh(conn, transport)
            except (TokenRefreshFailed, AlreadyInFlight, TikTokNotConfigured) as exc:
                self._page(
                    "TikTok pre-flight could not obtain a fresh token",
                    "A scheduled post was aborted before any platform call. "
                    "REQ-015: a refresh failure pages the same day.",
                    open_id=self.open_id,
                    error=str(exc),
                )
                raise
        return self.held_access()

    # -- reporting -----------------------------------------------------------

    def status(self, conn: Any) -> dict[str, Any]:
        """Everything an operator needs, with no token value in it."""
        blob = self.held()
        marker = self.marker(conn)
        db_expiry = self.db_expiry(conn)
        return {
            "configured": blob is not None,
            "open_id": blob.get("open_id") if blob else None,
            "generation": int(blob["generation"]) if blob else None,
            "access_expires_at": blob.get("access_expires_at") if blob else None,
            "refresh_expires_at": blob.get("refresh_expires_at") if blob else None,
            "db_token_expires_at": db_expiry.isoformat() if db_expiry else None,
            "marker_pending": marker is not None,
            "marker_attempt_id": marker["attempt_id"] if marker else None,
            "held_refresh_fingerprint": (
                _fingerprint(blob["refresh_token"]) if blob else None
            ),
            "last_issued_fingerprint": self.last_issued_fingerprint(),
        }

    def verify_persisted(self, conn: Any) -> dict[str, Any]:
        """
        Plan 02-06's live gate: is what we hold what the transport last issued?

        Two independent records are compared -- the credential blob, and the
        fingerprint written just before it. A crash between the two writes, or a
        rotation whose persist never landed, shows up here as `ok: False` rather
        than as a system that looks fine until the next refresh fails.
        """
        blob = self.held()
        marker = self.marker(conn)
        held_fp = _fingerprint(blob["refresh_token"]) if blob else None
        issued_fp = self.last_issued_fingerprint()
        reasons = []
        if blob is None:
            reasons.append("no credentials stored")
        if not issued_fp:
            reasons.append("no last-issued fingerprint recorded")
        if blob is not None and issued_fp and held_fp != issued_fp:
            reasons.append(
                "persisted refresh token does not match the last issued one "
                f"(held {held_fp}, issued {issued_fp})"
            )
        if marker is not None:
            reasons.append(f"a {KIND} marker is still pending ({marker['attempt_id']})")
        return {
            "ok": not reasons,
            "reasons": reasons,
            "held_refresh_fingerprint": held_fp,
            "last_issued_fingerprint": issued_fp,
            "marker_pending": marker is not None,
        }

    # -- escalation ----------------------------------------------------------

    def _escalate(self, conn: Any, marker: dict[str, Any], exc: Exception) -> None:
        """
        Record the detection, then page. In that order, and never silently.

        The event is written FIRST because it is the durable half: a pager that
        is down must not be able to erase the fact that the system knew.
        """
        log_event(
            conn,
            "token_refresh.escalated",
            open_id=self.open_id,
            credential_ref=self.credential_ref,
            attempt_id=marker["attempt_id"],
            reason="probe_failed",
            error=_scrub(str(exc)),
        )
        self._page(
            "TikTok token rotation needs a human",
            "A refresh was in flight when the process died, and the token we "
            "still hold no longer works. The replacement was never persisted, so "
            "re-authorization is required: "
            "python -m connectors.tiktok_oauth authorize",
            open_id=self.open_id,
            attempt_id=marker["attempt_id"],
        )

    def _page(self, title: str, body: str, **meta: Any) -> None:
        """
        Page the operator, never raising into the caller's failure path.

        `ops/health.py:434-440`'s shape: a pager that is down must not turn a
        detected problem into an undetected one. The failure to page is itself
        logged, loudly.
        """
        notifier = self._notifier
        if notifier is None:
            try:
                # `notify`, never `notify.telegram`: an AST tripwire asserts that
                # nothing outside `notify/` depends on the transport (D-10).
                from notify import build_notifier

                notifier = build_notifier()
            except Exception:  # noqa: BLE001 -- a missing pager must not mask this
                logger.exception("no notifier available; page not delivered: %s", title)
                return
        try:
            notifier.page(title, body, **meta)
        except Exception:  # noqa: BLE001
            logger.exception("paging failed; the escalation is in the event log")


def validate_token_payload(payload: Any) -> dict[str, Any]:
    """
    A token response is usable only if it carries both tokens and an expiry.

    Raised as `TokenRefreshFailed` so the caller's marker survives: a body we
    cannot persist is indistinguishable, from here, from a POST whose effect we
    cannot confirm. Nothing partial is written on this path.
    """
    if not isinstance(payload, dict):
        raise TokenRefreshFailed("token response was not a JSON object")
    missing = [field for field in REQUIRED_TOKEN_FIELDS if not payload.get(field)]
    if missing:
        raise TokenRefreshFailed(
            "token response is missing required field(s): " + ", ".join(missing)
        )
    return payload


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

#: Rows the direct-OAuth track needs in order to have an `accounts.id` to hang
#: `token_expires_at` on. Deliberately named so nobody mistakes them for a real
#: brand asset: the asset roster does not exist yet (02-CONTEXT "Specifics") and
#: this track is not part of it.
BOOTSTRAP_ASSET_SLUG = "direct-oauth-track"
BOOTSTRAP_ASSET_NAME = "Direct TikTok OAuth track (REQ-015, not a brand asset)"
BOOTSTRAP_CHANNEL_HANDLE = "@direct_oauth_track"


def resolve_account(
    conn: Any, credential_ref: str = DEFAULT_CREDENTIAL_REF, *, create: bool = False
) -> int | None:
    """
    Find (or, for `authorize` only, create) the accounts row for this track.

    Creation is confined to the seeding verb and is idempotent. The alternative
    -- inventing the row lazily from `rotate` -- would let a typo'd
    `--credential-ref` silently create a second account and rotate the wrong one.
    """
    row = conn.execute(
        "SELECT id FROM accounts WHERE credential_ref = %s ORDER BY id LIMIT 1",
        (credential_ref,),
    ).fetchone()
    if row is not None:
        return row[0]
    if not create:
        return None

    with conn.transaction():
        asset = conn.execute(
            "SELECT id FROM assets WHERE slug = %s", (BOOTSTRAP_ASSET_SLUG,)
        ).fetchone()
        if asset is None:
            asset = conn.execute(
                "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) "
                "RETURNING id",
                (BOOTSTRAP_ASSET_SLUG, BOOTSTRAP_ASSET_NAME, "active"),
            ).fetchone()
        channel = conn.execute(
            "SELECT id FROM channels WHERE asset_id = %s AND platform = %s "
            "AND handle = %s",
            (asset[0], "tiktok", BOOTSTRAP_CHANNEL_HANDLE),
        ).fetchone()
        if channel is None:
            channel = conn.execute(
                "INSERT INTO channels (asset_id, platform, handle, status) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (asset[0], "tiktok", BOOTSTRAP_CHANNEL_HANDLE, "active"),
            ).fetchone()
        account = conn.execute(
            "INSERT INTO accounts (channel_id, credential_ref, status) "
            "VALUES (%s, %s, %s) RETURNING id",
            (channel[0], credential_ref, "pending"),
        ).fetchone()
    return account[0]


def _lifecycle(conn: Any, credential_ref: str, *, create: bool = False):
    """Build a TokenLifecycle from what is already stored, or explain why not."""
    account_id = resolve_account(conn, credential_ref, create=create)
    if account_id is None:
        raise TikTokNotConfigured(
            f"no accounts row with credential_ref={credential_ref!r}. "
            f"Run:  python -m connectors.tiktok_oauth authorize"
        )
    raw = get_secret(credential_ref)
    open_id = json.loads(raw).get("open_id", "") if raw else ""
    return TokenLifecycle(account_id, open_id, credential_ref=credential_ref)


def cmd_authorize(args: argparse.Namespace) -> int:
    from db.client import get_conn

    state = os.urandom(16).hex()
    try:
        url = consent_url(state)
    except TikTokNotConfigured as exc:
        print(f"authorize: {exc}", file=sys.stderr)
        return 1
    # `state` stays in this variable and is compared below. It is NOT written to
    # the secret store: see the note at OAUTH_STATE_SUFFIX's former definition.

    print("\nOpen this in a browser, approve, then read the /callback page:\n")
    print(url)
    print(
        "\nThe callback page shows the `code` and, under 'All parameters "
        "received', the `state`.\nPaste the whole redirect URL to get the "
        "state checked automatically.\n"
    )

    pasted = args.code or input("code (or full redirect URL): ")
    code, returned_state = parse_callback(pasted)
    if not code:
        print("authorize: no code found in what you pasted", file=sys.stderr)
        return 1

    if returned_state is None and not args.code:
        returned_state = input("state (Enter to skip the CSRF check): ").strip() or None
    if returned_state is None:
        # T-02-11: without the state we cannot tell our own round trip from
        # somebody else's. Say so rather than implying a check that did not run.
        print(
            "WARNING: `state` was not supplied, so the authorization round trip "
            "was NOT verified. Paste the full redirect URL next time.",
            file=sys.stderr,
        )
    elif returned_state != state:
        print(
            "authorize: returned `state` does not match the one just issued. "
            "Refusing the code -- start over.",
            file=sys.stderr,
        )
        return 1

    payload = exchange_code(code)
    payload = validate_token_payload(payload)
    open_id = payload.get("open_id", "")
    if not open_id:
        print("authorize: the grant returned no open_id", file=sys.stderr)
        return 1

    with get_conn() as conn:
        account_id = resolve_account(conn, args.credential_ref, create=True)
        life = TokenLifecycle(account_id, open_id, credential_ref=args.credential_ref)
        life.seed(conn, payload)
        print(
            "Seeded open_id=%s scope=%s account_id=%s"
            % (open_id, payload.get("scope"), account_id)
        )
        _print_status(life.status(conn))
    return 0


def cmd_rotate(args: argparse.Namespace) -> int:
    from db.client import get_conn

    with get_conn() as conn:
        life = _lifecycle(conn, args.credential_ref)
        if life.marker(conn) is not None:
            print("a token_refresh marker is pending; recovering first...")
            life.recover(conn, live_transport)

        before = _fingerprint(life.held_refresh())
        before_generation = life.generation
        life.refresh(conn, live_transport)
        after = _fingerprint(life.held_refresh())

        print("generation %d -> %d" % (before_generation, life.generation))
        print("refresh token rotated: %s" % (before != after))
        print("  before fingerprint: %s" % before)
        print("  after  fingerprint: %s" % after)
        print(
            "\nRECORD THIS: whether the value changed answers what the brief "
            "assumed. TikTok documents rotation only as 'may be different'."
        )
        _print_status(life.status(conn))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from db.client import get_conn

    with get_conn() as conn:
        try:
            life = _lifecycle(conn, args.credential_ref)
        except TikTokNotConfigured as exc:
            print(f"status: {exc}", file=sys.stderr)
            return 1
        state = life.status(conn)
        _print_status(state)
        return 0 if state["configured"] else 1


def cmd_verify_persisted(args: argparse.Namespace) -> int:
    from db.client import get_conn

    with get_conn() as conn:
        try:
            life = _lifecycle(conn, args.credential_ref)
        except TikTokNotConfigured as exc:
            print(f"verify-persisted: {exc}", file=sys.stderr)
            return 1
        result = life.verify_persisted(conn)
        for line in result["reasons"]:
            print("  FAIL: %s" % line, file=sys.stderr)
        print(
            "verify-persisted: %s (held %s, last issued %s, marker pending %s)"
            % (
                "OK" if result["ok"] else "FAILED",
                result["held_refresh_fingerprint"],
                result["last_issued_fingerprint"],
                result["marker_pending"],
            )
        )
        return 0 if result["ok"] else 1


def _print_status(state: dict[str, Any]) -> None:
    print("\nstatus:")
    for key in (
        "configured",
        "open_id",
        "generation",
        "access_expires_at",
        "refresh_expires_at",
        "db_token_expires_at",
        "marker_pending",
        "marker_attempt_id",
        "held_refresh_fingerprint",
        "last_issued_fingerprint",
    ):
        print("  %-26s %s" % (key, state.get(key)))
    if state.get("marker_pending"):
        print(
            "\n  A token_refresh marker is PENDING. A refresh may have completed "
            "on TikTok's\n  side that was never recorded. Run `rotate` to probe "
            "and repair, or expect a page."
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="connectors.tiktok_oauth",
        description=(
            "Direct TikTok OAuth with transactional refresh rotation (REQ-015). "
            "Separate from the Zernio publish path, which never holds a TikTok "
            "token. No verb ever prints a token value."
        ),
    )
    parser.add_argument(
        "--credential-ref",
        default=DEFAULT_CREDENTIAL_REF,
        help="secret-store entry name holding this account's tokens",
    )
    sub = parser.add_subparsers(dest="verb")

    p_authorize = sub.add_parser(
        "authorize", help="print the consent URL and complete the initial grant"
    )
    p_authorize.add_argument(
        "code", nargs="?", help="authorization code or full redirect URL"
    )
    p_authorize.set_defaults(func=cmd_authorize)

    sub.add_parser(
        "rotate", help="exercise one live refresh through live_transport"
    ).set_defaults(func=cmd_rotate)

    sub.add_parser(
        "status", help="print marker state and expiry (no token values)"
    ).set_defaults(func=cmd_status)

    sub.add_parser(
        "verify-persisted",
        help="exit non-zero unless the persisted token is the last issued one "
        "and no marker is pending",
    ).set_defaults(func=cmd_verify_persisted)

    args = parser.parse_args(argv)
    if not getattr(args, "verb", None):
        parser.print_help()
        return 1

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        return args.func(args)
    except TikTokOAuthError as exc:
        # Already scrubbed. Printed rather than raised so an operator sees one
        # clear line instead of a traceback through httpx.
        print("%s: %s" % (args.verb, exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
