# Phase 2: Publish path - Pattern Map

**Mapped:** 2026-08-27
**Files analyzed:** 18 new/modified (9 production, 2 production-modified, 7 test)
**Analogs found:** 16 / 18 (2 files have partial analogs only — see "No Analog Found")

Every analog path below was verified git-tracked via `git ls-files` this session. Spike files
under `.planning/spikes/002-tiktok-round-trip/` are tracked prototype source being **ported**;
they are origins, never destinations.

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|-------------------|------|-----------|----------------|---------------|
| `connectors/zernio_client.py` | connector/adapter | request-response | `notify/telegram.py` (httpx discipline) + `connectors/ports.py` (Protocol it satisfies) | exact |
| `connectors/payload_builders.py` | utility/transform | transform + validation | `connectors/fakes/fake_tiktok.py` `build_post_info` | exact |
| `connectors/fakes/fake_zernio.py` | test-support fake | request-response | `connectors/fakes/base.py` + `connectors/fakes/fake_tiktok.py` | exact |
| `publish/guard.py` | guard/middleware | request-response (pre-call gate) | `db/spend_guard.py` + `tools/hooks/gates.py` | exact |
| `publish/upload.py` | service | file-I/O | none direct; secret-access pattern from `notify/telegram.py`, call shape from RESEARCH.md Code Examples | partial |
| `publish/orchestrator.py` | service/driver | request-response (outbox-wrapped) | `tests/test_outbox.py` `TokenRefreshFlow` + `db/outbox.py` | exact |
| `metrics/collector.py` | scheduled job + detector | batch | `ops/health.py` (checks/findings/paging) + `orchestrator/scheduler.py` (registration) | exact |
| `connectors/tiktok_oauth.py` | connector (separate track) | request-response (OAuth) | `.planning/spikes/002-tiktok-round-trip/live_tiktok.py` (origin) + `tests/test_outbox.py` `TokenRefreshFlow` (production shape) | exact |
| `ops/submit.py` | CLI entry point | request-response | `ops/store_secret.py` (argparse + bootstrap) + `notify/telegram.py` `main()` | exact |
| `orchestrator/scheduler.py` (modify) | config/wiring | event-driven (scheduling) | itself — the `register_ops` block | exact |
| `ops/store_secret.py` (modify) | config | — | itself — the `KNOWN` dict | exact |
| `tests/test_publish_idempotency.py` | test | — | `tests/test_outbox.py` (fixtures, `restart()`, crash seams) | exact |
| `tests/test_disclosure_guard.py` | test | — | `tests/test_fakes.py` disclosure tests (lines 354-403) | exact |
| `tests/test_fake_zernio.py` | test | — | `tests/test_fakes.py` `FAKES` matrix | exact |
| `tests/test_metrics_collector.py` | test | — | `tests/test_health.py` (findings-per-scenario shape) | role-match |
| `tests/test_facebook_payload.py` | test | — | `tests/test_fakes.py` refusal tests | role-match |
| `tests/test_visibility_probe.py` | test | — | `tests/test_fakes.py` refusal tests + `fake_tiktok.py` SELF_ONLY default | role-match |
| `tests/test_permission_discipline.py` (extend) | static tripwire | — | itself — AST scanner helpers (lines 76-127) | exact |

Also implied: registering the new fake in `connectors/fakes/__init__.py` and in
`tests/test_fakes.py`'s `FAKES` dict — `tests/test_fakes.py:144-160`
(`test_every_fake_in_the_package_is_in_the_matrix`) fails automatically if either is skipped.

## Pattern Assignments

### `connectors/zernio_client.py` (connector, request-response)

**Analogs:** `notify/telegram.py` (the project's only live HTTP adapter — the "raw httpx, no
vendor SDK" precedent D-33 repeats) and `connectors/ports.py` (the Protocol it must satisfy
structurally, not by subclassing).

**Protocol to satisfy verbatim** (`connectors/ports.py:109-139`) — note both signatures; RESEARCH
Pattern 2 resolves the zero-arg `creator_info()` vs D-31 tension with per-account instances, NOT
by widening this Protocol:

```python
def creator_info(self) -> dict:
    """Query the creator's current posting capabilities. Mandatory before a direct post."""
    ...

def publish(
    self,
    content_item_id: int,
    channel_id: int,
    asset_path: str,
    post_info: dict,
) -> dict:
```

`tests/test_fakes.py:126-141` compares signatures with `inspect.signature` against
`PublisherPort.__protocol_attrs__` — a live adapter whose parameter names diverge fails there,
so copy the parameter names exactly.

**Error type** (`connectors/ports.py:68-93`) — raise this for platform rejections; never invent
a status the platform has not been observed to send:

```python
class PlatformError(RuntimeError):
    def __init__(self, message, *, payload=None, status=None) -> None:
        super().__init__(message)
        self.payload = payload or {}
        self.status = status
```

**HTTP call pattern** (`notify/telegram.py:248-295`) — the `_call` method is the template: secret
fetched at call time (never cached, never a constructor arg), `transport=` injectable for
`httpx.MockTransport` tests, deliberately broad `except` with `from None` and secret-scrubbing,
and a 200-with-error-body check:

```python
def _call(self, method, *, json_body=None, params=None, timeout=TIMEOUT_SECONDS):
    token = self._secret(TOKEN_ENTRY)          # fetched OUTSIDE the try, at call time (D-22)
    url = f"{API_BASE}/bot{token}/{method}"
    try:
        with httpx.Client(transport=self._transport) as client:
            response = client.post(url, json=json_body, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:  # noqa: BLE001 -- deliberately broad
        # `from None`: the chained httpx exception holds `.request.url`
        raise TelegramError(
            f"Telegram {method} failed: {_scrub(str(exc), token, chat_id)}"
        ) from None
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise TelegramError(...)   # a 200 with ok=false is still a failure
```

For Zernio the secret entry is `zernio_api_key` (see `ops/store_secret.py` pattern below), the
Zernio `accountId` is a constructor argument closed over per instance (RESEARCH Pattern 2), and
the auth header shape is unconfirmed (RESEARCH Assumption A4) — confirm on first live call.

**Secret-in-logs guard** (`notify/telegram.py:121-154`) — httpx logs every request line at INFO
(threat T-01-22). Telegram's token rides in the URL path; if Zernio's key turns out to ride in a
URL or if any logged URL can carry it, replicate the redacting-filter pattern:

```python
_BOT_TOKEN_IN_URL = re.compile(r"/bot\d+:[A-Za-z0-9_\-]+")

class _RedactBotToken(logging.Filter):
    def filter(self, record):
        message = record.getMessage()
        if "/bot" in message:
            record.msg = _BOT_TOKEN_IN_URL.sub("/bot" + _REDACTION, message)
            record.args = ()          # args too -- structured handlers read args
        return True

def install_token_log_filter() -> None:   # idempotent, called at module import
    httpx_logger = logging.getLogger("httpx")
    if not any(isinstance(f, _RedactBotToken) for f in httpx_logger.filters):
        httpx_logger.addFilter(_RedactBotToken())
```

If the key is a header instead, verify httpx does not log headers before skipping this.

**Structural REQ-003 constraint:** only `creator_info`, `publish`, and the analytics read exist
as methods (D-33). No like/follow/comment/DM method is ever written — the tripwire extension in
`tests/test_permission_discipline.py` (below) asserts this against the module's AST.

---

### `connectors/payload_builders.py` (utility, transform + validation)

**Analog:** `connectors/fakes/fake_tiktok.py:165-207` (`build_post_info`) — the established
"builder refuses to build a non-compliant payload" pattern. This is where REQ-002 (disclosure
always true) and REQ-029 (no Facebook link posts) become structural.

**Refusal pattern** (`connectors/fakes/fake_tiktok.py:178-194`) — validate the enum, refuse the
override that would unset the invariant, cite the requirement in the message:

```python
if privacy_level not in PRIVACY_LEVELS:
    raise PlatformError(
        f"invalid privacy_level {privacy_level!r}",
        payload={"error": {"code": "invalid_params"}},
    )
if "is_aigc" in overrides and overrides["is_aigc"] is not True:
    raise PlatformError(
        "is_aigc cannot be disabled -- REQ-002 requires the AI-disclosure "
        "flag on every published item, and non-disclosure is the only "
        "documented distribution penalty this platform applies [V]",
        payload={"error": {"code": "invalid_params"}},
    )
```

Apply the same shape to: Zernio's `video_made_with_ai` (TikTok), `isAiGenerated` (Instagram),
`privacy_level` pinned to `SELF_ONLY` until the D-32 probe flag is set, and rejection of any
Facebook payload carrying a link-post shape (REQ-029). The exact Zernio field vocabularies are in
RESEARCH.md Code Examples (`docs.zernio.com`, fetched 2026-08-27) — copy those field names, not
TikTok's direct-API names (`is_aigc` belongs to the direct-API track, `video_made_with_ai` to
the Zernio track; do not mix them).

**Constants-as-module-level-tuples pattern** (`connectors/fakes/fake_tiktok.py:74-96`) — declare
`PRIVACY_LEVELS`, field lists etc. as module-level tuples with provenance tags in comments, so
tests parametrize over them and the evidence tag survives the hop:

```python
# `[V]` transcribed, SPIKE-002 README "Content Posting" table.
PRIVACY_LEVELS = (
    "PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY",
)
```

---

### `connectors/fakes/fake_zernio.py` (fake adapter, request-response)

**Analogs:** `connectors/fakes/base.py` (inherit `FakeAdapterBase`) and
`connectors/fakes/fake_tiktok.py` (the contract-grounded discipline, D-08/D-09).

**Class skeleton** (`connectors/fakes/base.py:29-87` + `fake_tiktok.py:102-121`):

```python
class FakeZernioPublisher(FakeAdapterBase):
    # Overridden per fake: the platform's own error body for the 4xx mode.
    # Zernio's error envelope was NOT found in the docs fetched 2026-08-27
    # (RESEARCH Open Question 7) -- mark it PLACEHOLDER exactly as fake_tiktok
    # marks untranscribed shapes, and set error_status = None rather than
    # inventing one.
    error_payload = {...}   # PLACEHOLDER until a live response is observed
    error_status = None

    def __init__(self, fail_mode: FailMode = "none", ...) -> None:
        super().__init__(fail_mode)
```

**Per-method template** (`fake_tiktok.py:209-255`) — `_record(...)` first (before any failure —
a timed-out request may have landed), invariant re-check at the boundary, then
`_fail_if_configured()`, then the `_partial` branch returning a 200-shaped body with the id
nulled:

```python
def publish(self, content_item_id, channel_id, asset_path, post_info):
    self._record("publish", content_item_id=content_item_id, ...)
    if post_info.get(...disclosure field...) is not True:
        raise PlatformError("...REQ-002...", payload=...)
    self._fail_if_configured()
    if self._partial:
        return {...same shape, id: None...}   # threat T-01-13
    return {...id present...}
```

**Ordering enforcement** (`fake_tiktok.py:125-160, 246-250`): `creator_info()` sets
`self.creator_info_queried = True` *after* the raising modes; `publish()` refuses if it was never
called. The Zernio fake keeps this — `creator_info` is mandatory pre-publish for TikTok `[V]` and
is the D-30 disqualification gate.

**Registration obligations** (or `tests/test_fakes.py:144-160` fails): export from
`connectors/fakes/__init__.py`, add an entry to `tests/test_fakes.py`'s `FAKES` dict
(lines 80-105) with `factory`, `port` (`PublisherPort`), `primary` callable, and `id_path`
locating the id that `partial_write` nulls.

**PLACEHOLDER discipline** (`fake_tiktok.py:24-33, 152-160`): any field Zernio's docs did not
confirm says `PLACEHOLDER` inline in comments AND in returned payload values —
`tests/test_fakes.py:467-484` asserts placeholders announce themselves.

---

### `publish/guard.py` (guard, pre-call gate — D-41, REQ-001 + REQ-002)

**Analogs:** `db/spend_guard.py` (the existing "one guard function called unconditionally before
an action, fail-closed, refusal logged before the raise" pattern) and `tools/hooks/gates.py`
(the hook layer Phase 5 will delegate through).

**Fail-closed exception design** (`db/spend_guard.py:66-118`) — copy the subclass trick: the
"not configured / cannot verify" case is a SUBCLASS of the refusal, so the obvious caller
(`except PublishRefused: refuse`) is also correct for the degenerate case:

```python
class SpendCapExceeded(Exception):
    reason = "cap_exceeded"           # machine-readable, consumed by the pager

class SpendCapNotConfigured(SpendCapExceeded):
    """Deliberately a SUBCLASS ... an unset cap is not an unlimited cap."""
    reason = "cap_not_configured"
```

**Entry-point shape** (`db/spend_guard.py:206-245`) — check, and on refusal write the forensic
event BEFORE the exception propagates, on the autocommit connection:

```python
def check_stage_launch(conn, *, asset_id, run_id=None, ...) -> Decimal:
    cap_usd, window_days = _configured_cap()
    try:
        return check_spend_cap(conn, asset_id, cap_usd, window_days)
    except SpendCapExceeded as exc:
        log_event(conn, "spend.refused", reason=exc.reason, ...)
        raise
```

The publish guard mirrors this: one function taking `(conn, content_item_id, channel_id,
post_info)`, performing the REQ-001 existing-publication check and the REQ-002 disclosure check,
returning the deterministic idempotency key, logging a `publish.refused` event before raising.
The idempotency-key derivation is dictated by the schema's own comment
(`db/migrations/002_full_schema.sql:418-422`):

```sql
-- idempotency_key is a DETERMINISTIC derivation of (content_item_id, channel_id)
-- -- e.g. f"{content_item_id}:{channel_id}" -- never a random value.
```

**Gate registration** (`tools/hooks/gates.py:77-80`) — D-41 requires Phase 2 call this at module
import time with the concrete tool name, regardless of whether the name happens to contain
"publish" (do not rely on the `_GATE_RE` coincidence — RESEARCH Pattern 1):

```python
def register_gated_tool(*tool_names: str) -> None:
    """Register a concrete tool name as gated (Phase 2 and later)."""
    for name in tool_names:
        _registered.add(name.lower())
```

Phase 5's `PreToolUse` hook (`tools/hooks/gates.py:107-132`, `gate_privileged_tools`) is written
to delegate — the guard's signature is therefore load-bearing (D-41 marks it "costly" to change).

---

### `publish/upload.py` (service, file-I/O — D-34/35/36)

**No direct in-repo analog** — Supabase Storage has never been exercised (RESEARCH Environment
Availability). Compose from:

- **Call shape:** RESEARCH.md Code Examples ("Supabase Storage upload") — `upsert: "true"` is
  REQUIRED or D-35's idempotent-retry claim is false (Pitfall 1: default duplicate-key behavior
  is HTTP 400, not overwrite); `content-type` is required or Supabase defaults to `text/plain`.
- **Secret access at call time:** `notify/telegram.py:231-239` (`_secret` raising a typed
  not-configured error with the exact `ops/store_secret.py` remediation command in the message).
  The `supabase` client needs `supabase_service_key` — already in `KNOWN`
  (`ops/store_secret.py:58-68`).
- **Object key:** the content UUID REQ-001 assigns at creation (D-35) — the key IS the
  idempotency mechanism for the upload, so the function takes the UUID, never generates one.

---

### `publish/orchestrator.py` (service/driver — D-39/D-40, REQ-001)

**Analog:** `tests/test_outbox.py:182-347` (`TokenRefreshFlow`) — the proven per-kind wrapper
over `db/outbox.py`, already exercised against 10/10 crash scenarios. The publish driver is this
flow with `kind='publish'` and a per-channel loop (D-40: each channel gets its own intent and its
own `publications` row; a crash mid-fan-out retries only the failed channels).

**The three-step outbox shape** (`tests/test_outbox.py:256-300` over `db/outbox.py:112-222`):

```python
def refresh(self, conn, transport, crash_at=None):
    attempt = begin_intent(
        conn, KIND, self.open_id,
        payload={...references, never credentials...},
        generation=self.generation,
        crash_after_begin=(_die("...") if crash_at == "after_marker" else None),
    )
    # --- the side effect, with NO transaction open ----------------------
    try:
        payload = transport(spent)
    except Exception as exc:
        # We do NOT know whether TikTok processed it. Leave the marker.
        raise RefreshFailed(str(exc)) from exc
    ...
    clear_intent(
        conn, KIND, self.open_id, attempt,
        self._apply_result(payload),     # writes publications row fields
        crash_before_clear=(_die("...") if crash_at == "before_commit" else None),
    )
```

Rules that transfer verbatim:
- `begin_intent` commits before returning; the platform HTTP call runs with **no transaction
  open** (`db/outbox.py:41-49` — an open transaction spanning an HTTP call holds row locks for
  someone else's outage).
- `AlreadyInFlight` (`db/outbox.py:74-83`) means look at `pending_intents`, never retry blind.
- `apply_result(conn)` does the DB half only — `UPDATE publications SET platform_post_id = ...,
  status = 'published'` — and performs no I/O of its own (`db/outbox.py:168-196`).
- The `crash_at` seams (`crash_after_begin` / mid-effect raise / `crash_before_clear`) are the
  test surface success criterion 2's crash-injection tests drive — keep them as parameters.

**Per-kind recovery lives here, not in db/outbox.py** (`tests/test_outbox.py:302-336`, per D-14):
for `kind='publish'` the probe is Zernio's post-status/analytics read by the id recorded in the
marker payload — "did the effect happen" is answered by asking the platform, and neither outcome
is silent.

**Partial-write check** (T-01-13, `connectors/fakes/base.py:41-45` + `fake_tiktok.py:252-255`):
the caller must check the platform id is PRESENT in the response before writing
`platform_post_id` — absence-of-exception is not success.

**Approval opens the transaction** (D-39): reuse
`notify/telegram.py:313-336` `request_approval` (inline keyboard with
`callback_data=f"approve:{content_item_id}"`), `poll_updates` (340-355),
`answer_callback_query` (357-369), and gate every acted-on update through
`from_operator` (371-387) — T-01-23: Telegram delivers updates from ANY chat the bot is in.
The approval row + `begin_intent` land in ONE transaction (REQ-001's same-transaction wording).

**Target table** (`db/migrations/002_full_schema.sql:428-443`):

```sql
CREATE TABLE IF NOT EXISTS publications (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_item_id  BIGINT NOT NULL REFERENCES content_items(id) ON DELETE RESTRICT,
    channel_id       BIGINT NOT NULL REFERENCES channels(id) ON DELETE RESTRICT,
    idempotency_key  TEXT NOT NULL UNIQUE,
    platform_post_id TEXT,
    ai_disclosed     BOOLEAN NOT NULL DEFAULT false,
    status           TEXT NOT NULL CHECK (status IN ('pending','published','failed')),
    published_at     TIMESTAMPTZ,
    error            TEXT
);
```

---

### `metrics/collector.py` (scheduled job + gap detector — D-42/43/44, REQ-016)

**Analogs:** `ops/health.py` (the whole shape: pure check functions returning findings, tiered
paging with suppression, "check what the data says, not what the process did") and
`orchestrator/scheduler.py` (job registration).

**Finding + suppression-key pattern** (`ops/health.py:110-128`):

```python
@dataclasses.dataclass(frozen=True)
class Finding:
    kind: str        # class of problem      e.g. "metrics.gap" / "metrics.terminal_loss"
    subject: str     # the instance          e.g. str(publication_id)
    title: str
    body: str
    detail: dict[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.subject}"    # the suppression key
```

D-43's warning-vs-alert tiers map onto distinct `kind` values; the cooldown mechanism
(`ops/health.py:106-107, 340-347` — a `health.paged` event per key, re-page only after
`COOLDOWN_MINUTES`) transfers directly, keeping the pager from crying wolf.

**The CR-01 constraint, in existing code** (`ops/health.py:218-231`) — the gap detector must ask
whether ROWS APPEARED, never whether the collector ran, and must exclude its own bookkeeping from
what it watches:

```python
row = conn.execute(
    """
    SELECT max(ts), EXTRACT(EPOCH FROM (now() - max(ts))) / 3600
      FROM events
     WHERE category NOT LIKE 'health.%%'   -- load-bearing: without it this
    """                                    -- check watches a timestamp it
).fetchone()                               -- refreshes itself
```

For the collector: the gap query reads `metrics_timeseries.collected_at` per live publication —
never a "collector last ran" timestamp.

**SQL-side aggregation** (`db/spend_guard.py:39-46` reasoning, `ops/health.py:136-147` shape):
one aggregate round trip over networked Postgres, `make_interval(...)` with parameterized
values, never per-row chatter.

**Job registration** (`orchestrator/scheduler.py:104-132`) — join `job:backup` / `job:health` in
the `register_ops` block, with the same load-bearing choices:

```python
scheduler.add_job(
    backup_job,
    trigger="cron",              # cron, NOT interval(hours=24): an interval counts
    hour=BACKUP_HOUR,            # from process start, so a service restarting every
    minute=BACKUP_MINUTE,        # few hours never reaches 24h and never fires, silently
    id="job:backup",
    replace_existing=True,       # restart converges instead of accumulating duplicates
)
```

`JOB_DEFAULTS` (`orchestrator/scheduler.py:53-58`): `coalesce=True`,
`misfire_grace_time=3600` — a trigger missed during a reboot fires once on recovery.

**Metric naming** (D-44 + RESEARCH Pattern 4): store Zernio's returned field names verbatim,
platform-prefixed (`instagram.reach`, `tiktok.views`) — never `zernio.*`, never normalized.
Target table (`db/migrations/002_full_schema.sql:446-455`): `metrics_timeseries(publication_id,
metric_name TEXT, value DOUBLE PRECISION, collected_at)`.

---

### `connectors/tiktok_oauth.py` (connector, separate direct-OAuth track — REQ-015)

**Origin (spike, tracked, being ported — not the destination):**
`.planning/spikes/002-tiktok-round-trip/live_tiktok.py` and
`.planning/spikes/002-tiktok-round-trip/token_store.py`.
**Production shape:** `tests/test_outbox.py:91-157` (`MockTikTokOAuth`) and `182-347`
(`TokenRefreshFlow`) — the token_store pattern already rebuilt on `db/outbox.py` with
`kind='token_refresh'`.

**Transcribed endpoints to carry over verbatim** (`live_tiktok.py:9-16, 50-56`, fetched from
live docs 2026-08-24):

```python
AUTHORIZE_URL    = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL        = "https://open.tiktokapis.com/v2/oauth/token/"
CREATOR_INFO_URL = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
INIT_URL         = "https://open.tiktokapis.com/v2/post/publish/video/init/"
STATUS_URL       = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
SCOPES = "user.info.basic,video.publish,video.upload"
```

**Transport function shape** (`live_tiktok.py:90-100`) — a drop-in for the mock's `transport`,
which is what makes the swap a transport change and nothing else (D-10):

```python
def live_transport(refresh_token):
    """Drop-in replacement for MockTikTokOAuth.transport."""
    data = _post_form(TOKEN_URL, {
        "client_key": ..., "client_secret": ...,
        "grant_type": "refresh_token", "refresh_token": refresh_token,
    })
    if "error" in data and data.get("error"):
        raise RuntimeError("%s: %s" % (data.get("error"), data.get("error_description")))
    return data
```

Porting changes (RESEARCH Standard Stack): stdlib `urllib` → `httpx` (with the telegram-style
scrubbed-exception discipline — a token endpoint response body contains secrets), spike SQLite →
`db/outbox.py` with `kind='token_refresh'` over the D-05 chokepoint, env vars → machine-scoped
secrets via `ops/secrets.get_secret` (env-var credential sourcing is exactly what D-22 forbids in
production). Credential writes ordered BEFORE `clear_intent` — the fail-safe ordering documented
at `tests/test_outbox.py:196-204`.

**Preflight** (`tests/test_outbox.py:338-347`) — recover if a marker exists, refresh if within
skew of expiry, only then return the token:

```python
def preflight(self, conn, transport, skew=300):
    """Returns a usable access token or raises. Never returns a stale one."""
    if self.marker(conn) is not None:
        self.recover(conn, transport)
    expiry = self.db_expiry(conn)
    if expiry is None or now + dt.timedelta(seconds=skew) >= expiry:
        self.refresh(conn, transport)
    return self.held_access()
```

Correct the existing fake's `invalid_params` placeholder to TikTok's actual `invalid_param`
(singular) if touched — RESEARCH Pitfall 4, with the fuller error vocabulary cited there.

---

### `ops/submit.py` (CLI entry point — D-38)

**Analogs:** `ops/store_secret.py` (the `ops/` CLI pattern) and `notify/telegram.py:395-433`
(`main(argv)` returning an int, `--check`-style verbs).

**Dual-invocation bootstrap** (`ops/store_secret.py:36-45`) — required so both
`python ops/submit.py` and `python -m ops.submit` work:

```python
_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
```

**argparse dispatch** (`ops/store_secret.py:140-160`): flat `argparse.ArgumentParser`, `cmd_*`
functions returning exit codes, `sys.exit(main())` guard. The submit command writes the
`content_items` row, assigns the REQ-001 UUID, and hands off to `publish/orchestrator.py` — it is
the REAL entry point the crash-injection tests drive, not a shim.

---

### `ops/store_secret.py` (modify — add the Zernio key)

Add to the `KNOWN` dict (`ops/store_secret.py:58-68`), matching the existing entries' style of
embedding the operational warning in the description:

```python
KNOWN = {
    "supabase_db_url": ("Supabase SESSION POOLER connection URI, port 5432. ..."),
    "supabase_service_key": "Supabase service_role key.",
    "telegram_bot_token": "Telegram bot token from @BotFather (plan 01-06).",
    "telegram_chat_id": "Telegram chat id to page (plan 01-06).",
    # + zernio_api_key, and (separate track) tiktok_client_key / tiktok_client_secret
}
```

Per RESEARCH Pattern 3: the per-account Zernio `accountId` is NOT a secret — it goes in
`accounts.credential_ref` (plain TEXT, no migration needed); only the one shared API key goes in
the secret store.

---

### Test files

**`tests/test_publish_idempotency.py`** — analog `tests/test_outbox.py`.

Seeding idiom (`tests/test_outbox.py:373-391`) — raw SQL, no factory helper; this is the
established convention new tests must match rather than inventing a fixture layer:

```python
@pytest.fixture()
def account(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("outbox-test", "Outbox Test Asset", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, "tiktok", "@outbox_test", "active"),     # lowercase platform string
    ).fetchone()[0]
    account_id = conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, token_expires_at, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (channel_id, CREDENTIAL_REF, SEED_EXPIRY, "active"),
    ).fetchone()[0]
    return conn, account_id
```

Crash-and-restart idiom (`tests/test_outbox.py:355-370`) — a genuine session-level restart with
a vacuousness guard:

```python
@contextlib.contextmanager
def restart(crashed_conn):
    with get_conn() as fresh:
        assert fresh.info.backend_pid != crashed_conn.info.backend_pid, (
            "restart() handed back the same backend session; the durability "
            "assertions below would be vacuous"
        )
        yield fresh
```

Fixtures come from `tests/conftest.py` (`db_conn` at 189-195, `clean_b5_tables` /
`clean_ops_tables` truncating `TRUNCATE ... RESTART IDENTITY CASCADE` BEFORE the test body —
failed-test rows are evidence). Note conftest's warning: the suite must not run in two pytest
processes concurrently.

**`tests/test_fake_zernio.py`** — analog `tests/test_fakes.py`. Most coverage comes free by
registering in the `FAKES` matrix (lines 80-105); the dedicated file covers Zernio-specific
contract details, following the fake-specific tests at `tests/test_fakes.py:289-484`
(transcribed-shape assertions, disclosure-refusal tests at 354-403, placeholder announcements at
467-484).

**`tests/test_disclosure_guard.py`** — analog `tests/test_fakes.py:354-403`
(`test_the_ai_disclosure_flag_cannot_be_turned_off`,
`test_publish_refuses_a_post_info_that_does_not_disclose`) — same refusal assertions pointed at
`publish/guard.py` and the payload builders, per platform, including the Facebook path once
RESEARCH Open Question 2 resolves.

**`tests/test_metrics_collector.py`** — analog `tests/test_health.py` shape (one scenario per
test: seed rows → run `check_*` with a `FakeNotificationPort` → assert findings/pages;
suppression tested by running twice, e.g. lines 144-165 pattern
`test_a_refusal_already_reported_is_not_reported_again`). Seed publications with the raw-SQL
idiom above.

**`tests/test_facebook_payload.py` / `tests/test_visibility_probe.py`** — analog: the refusal
tests in `tests/test_fakes.py` plus `fake_tiktok.py`'s SELF_ONLY-by-default precedent
(`fake_tiktok.py:165-178`). The probe-flag test asserts the adapter refuses
non-`SELF_ONLY` while the D-32 stored flag is unset, and permits it after — a stored flag, not a
code path.

**`tests/test_permission_discipline.py` (extend for REQ-003)** — the scanner machinery to reuse
is at lines 76-127:

```python
PRODUCTION_PACKAGES = ("agents", "config", "connectors", "db", "notify",
                       "orchestrator", "ops", "tools")   # lines 49-58 -- already
                                                          # covers connectors/, so the
                                                          # new module is scanned by
                                                          # construction

def production_files() -> list[pathlib.Path]: ...         # 76-82
def parse(path) -> ast.Module: ...                        # 85-86
def string_constants(tree) -> list[str]: ...              # 105-114, docstrings excluded
def call_name(node: ast.Call) -> str: ...                 # 117-123
```

The new REQ-003 tripwire walks the AST of every platform-client module and asserts no
`FunctionDef` whose name matches like/follow/outbound-comment/DM vocabulary exists — AST, not
grep, so prose about the forbidden methods stays free while a definition is caught (the file's
own docstring, lines 11-21, explains the principle; forbidden-name self-match hygiene by
concatenation, lines 60-69). Per the mutation-verified discipline, include a negative control the
way `test_the_sql_scanner_would_catch_an_f_string` (lines 486-507) proves its own scanner works.

## Shared Patterns

### Outbox / write-ahead intent (REQ-001)
**Source:** `db/outbox.py:112-284` — `begin_intent` / `clear_intent` / `pending_intents`,
exceptions `AlreadyInFlight` / `IntentNotFound` / `CrashInjected`.
**Apply to:** `publish/orchestrator.py` (`kind='publish'`), `connectors/tiktok_oauth.py`
(`kind='token_refresh'`). REUSED, never rebuilt; no `recover()` in the primitive — probing is
per-kind and owned by the caller (D-14).

### DB access chokepoint (D-05)
**Source:** `db/client.py:219-229` (`get_conn`), `248+` (`log_event`).
**Apply to:** every module touching Postgres. `get_conn()` is the only legal connection source —
enforced by `test_connections_are_constructed_only_inside_the_db_module`
(`tests/test_permission_discipline.py:412`). Parameterized SQL only — the AST tripwire at line
443 forbids composed SQL in `db/`; follow the same style everywhere (see
`db/outbox.py:243-251` for the two-literal-queries-over-composed-WHERE precedent).

### Forensic event logging
**Source:** `db/client.py:248+` (`log_event`), usage precedent `db/spend_guard.py:233-244`
(refusal logged before the raise, Decimals stringified for JSON) and `db/outbox.py:148-155`
(event written inside the same transaction as the state it describes).
**Apply to:** guard refusals (`publish.refused`), collector findings, intent lifecycle.

### Secrets at call time, never in constructors, never in env vars (D-22)
**Source:** `notify/telegram.py:231-239` + module docstring lines 31-37; store tooling
`ops/store_secret.py`.
**Apply to:** `zernio_client.py`, `publish/upload.py`, `tiktok_oauth.py`.

### Scrubbed exceptions + redacting log filter (T-01-22)
**Source:** `notify/telegram.py:121-154` (filter), `165-170` (`_scrub`), `271-282`
(broad except + `from None`).
**Apply to:** every module whose HTTP failures could carry a secret in a URL, header dump, or
response body.

### Contract-grounded fakes with configurable failure (D-08/D-09/D-10)
**Source:** `connectors/fakes/base.py` (all 87 lines), `connectors/ports.py:51-55`
(`FAIL_MODES` derived from the Literal), `tests/test_fakes.py:80-105` (registry) and 172-193
(every-fake x every-mode matrix).
**Apply to:** `fake_zernio.py` and any test double for Zernio analytics.

### Mutation-verified regression tests
**Source:** convention recorded in CONTEXT.md "Established Patterns"; in-file negative-control
precedent `tests/test_permission_discipline.py:486-507` and `tests/test_pool_staleness.py`.
**Apply to:** every new regression test — confirm it FAILS with the bug reintroduced before
trusting it green.

### Evidence tags survive every hop
**Source:** `connectors/fakes/fake_tiktok.py:1-55` (provenance block: `[V]` per transcribed
shape, `PLACEHOLDER` for everything else).
**Apply to:** every constant copied from Zernio/TikTok docs in `payload_builders.py`,
`zernio_client.py`, `fake_zernio.py`, `metrics/collector.py`. Zernio's audited-client claim and
pricing stay `[M]` in comments — never upgraded by repetition.

## No Analog Found

| File | Role | Data Flow | Reason |
|------|------|-----------|--------|
| `publish/upload.py` | service | file-I/O | No Supabase Storage code exists anywhere in the repo; the `supabase` package is pinned but never imported. Use RESEARCH.md's Code Example (with `upsert: "true"` and explicit `content-type`) plus the shared secret-access pattern. |
| Facebook disclosure handling in `payload_builders.py` | validation | transform | No confirmed disclosure field exists for Facebook (RESEARCH Open Question 2, absence-based). No pattern can be assigned until the planner resolves it — either a found field or a D-45-style REQUIREMENTS.md amendment. Do not code against an assumed field. |

## Metadata

**Analog search scope:** `connectors/`, `db/`, `notify/`, `ops/`, `orchestrator/`, `tools/`,
`tests/`, `.planning/spikes/002-tiktok-round-trip/` (tracked spike source, origins only)
**Files scanned:** 80 tracked production/test files enumerated; 16 read in full or in targeted
sections
**Tracked-source check:** all analog paths confirmed via `git ls-files` 2026-08-27; no
gitignored mirrors referenced
**Pattern extraction date:** 2026-08-27
