# Phase 7: Dashboard, graduation and hardening - Pattern Map

**Mapped:** 2026-09-08
**Files analyzed:** ~19 (new/modified, derived from CONTEXT.md D-56..D-60, RESEARCH.md's
Recommended Project Structure, UI-SPEC.md, VALIDATION.md's Wave 0 list)
**Analogs found:** 12 / 19 (rest are explicit NO ANALOG EXISTS — this is the project's first web
surface)

All analogs below were read this session and are git-TRACKED source (verified with
`git ls-files`), never a `.gsd/` mirror.

---

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|---|---|---|---|---|
| `ops/graduation.py` (autonomy state machine) | service | CRUD + gate/chokepoint | `db/spend_guard.py`-style guard + `publish/orchestrator.py::approve_and_begin`'s insertion point | role-match (see Pattern 1) |
| `publish/orchestrator.py::approve_and_begin` (EDIT: insert gate check) | service/chokepoint | request-response | itself — existing file, existing function, add one call | exact (extend, don't parallel) |
| `dashboard/app.py`, `dashboard/main.py` (FastAPI app + uvicorn entrypoint) | config/bootstrap | request-response | **NO ANALOG EXISTS** | — |
| `dashboard/routes/approvals.py` (bulk review, approve/reject POST) | controller | request-response, CRUD (delegates to outbox) | **NO ANALOG EXISTS** for the HTTP layer; **`publish/orchestrator.py::approve_and_begin`** is the function it must call underneath | partial (HTTP shape: none; business logic: exact) |
| `dashboard/routes/performance.py` (cost/performance views) | controller | read-only aggregation | **NO ANALOG EXISTS** for HTTP; `db/client.py::get_conn` for the read convention | partial |
| `dashboard/routes/graduation.py` (read-only autonomy status view) | controller | read-only | **NO ANALOG EXISTS** for HTTP; `ops/graduation.py` for what it reads | partial |
| `dashboard/templates/*.html` (Jinja2) | view/template | server-rendered HTML | **NO ANALOG EXISTS** | — |
| `dashboard/static/tokens.css` | config/style | static asset | `site/assets/style.css` | role-match (see Pattern 5) |
| `dashboard/static/htmx.min.js`, `icons.svg` | static asset | static file serving | **NO ANALOG EXISTS** (vendored 3rd-party file; no precedent for `StaticFiles` mounting in this repo) | — |
| `dashboard/auth.py` (CSRF token issuance/verification) | middleware | request-response | **NO ANALOG EXISTS** for HTTP CSRF; `tools/hooks/invariants_guard.py` for the "deny-by-default, canonicalize before compare" shape of a gate function | partial (see Pattern 4) |
| `ops/health.py` (EXTEND: `_stale_token`, `_scraper_block_rate`, `_build_identity` checks) | service | batch/poll | `ops/health.py` itself — extend the existing `CHECKS` tuple | exact |
| `ops/backup.py` (EXTEND: `restore_backup()`, `verify_restore()`) | service/ops | batch, file I/O | `ops/backup.py` itself — extend `run_backup()`/`sweep_retention()` | exact |
| `ops/install_service.ps1` (or a second script) for the dashboard NSSM service | config/ops | OS service registration | `ops/install_service.ps1` | exact (parameterize or sibling-script, per Pitfall 3) |
| `db/migrations/017_*.sql` (autonomy_level CHECK constraint + vocabulary) | migration | schema | `db/migrations/002_full_schema.sql` (the column this adds a CHECK to) + any later numbered migration for house style | exact |
| `tests/conftest.py` (EXTEND: FastAPI `TestClient` fixture, if needed) | test infra | fixture/setup | `tests/conftest.py` itself | exact |
| `tests/test_graduation.py` | test | unit | `tests/test_invariants_guard.py` (for the REQ-008-style "unreachable by any agent" test shape) + `learning/step_change.py`'s own test module for rolling-window judging | role-match |
| `tests/test_dashboard_approvals.py`, `test_dashboard_performance.py`, `test_dashboard_csrf.py` | test | integration | **NO ANALOG EXISTS** (no FastAPI `TestClient` precedent in this repo — first module sets the convention) | — |
| `tests/test_backup_restore.py` | test | integration, `slow` | `ops/backup.py`'s own module (function under test) + `tests/conftest.py`'s `supabase_db_url_test` isolation pattern for how to get a second/scratch DB safely | role-match |
| `tests/test_health.py` (EXTEND) | test | unit | `tests/test_health.py` itself (existing file, extend) | exact |

---

## Pattern Assignments

### `ops/graduation.py` (service, gate/chokepoint) — REQ-028's state machine

**Analog:** `publish/orchestrator.py::approve_and_begin` (the insertion point) and
`db/client.py` (the connection/logging convention every new module in this codebase follows).

**Why this analog and not a fresh design.** RESEARCH's own Pattern 1 names the exact insertion
point: a single check at the top of `approve_and_begin`, deciding "ask" vs "auto-publish" before
the Telegram round trip. `ops/graduation.py` must be importable from `publish/orchestrator.py`
without `publish/orchestrator.py` importing anything from `dashboard/` — this is the same
layering argument RESEARCH gives for `notify/telegram.py`: business logic that both the scheduled
pipeline and the dashboard must reach lives below both of them, not inside one caller.

**Imports pattern** (`publish/orchestrator.py:48-65`, verified this session):
```python
from __future__ import annotations

import dataclasses
import json
import pathlib
from typing import Any, Callable, Iterable, Sequence

import psycopg

from connectors.ports import AccountStatusUnavailable, extract_post_id
from db.client import log_event
from db.outbox import CrashInjected, begin_intent, clear_intent, pending_intents
```
`ops/graduation.py` should follow the same shape: `from db.client import log_event`, a
`conn: psycopg.Connection` first parameter on every function (never a module-level connection —
see `db/client.py`'s chokepoint doctrine), and `log_event(conn, "graduation.<event>", **detail)`
for every promotion/demotion, mirroring how every state transition in this codebase is written to
`events` (D-05's "no query outside `db/client.py`'s chokepoint" rule — a new module reaching for
`psycopg.connect()` directly would silently skip every guard this project depends on).

**The chokepoint insertion, illustrative** (RESEARCH `07-RESEARCH.md:293-307`, itself marked
`[ASSUMED — illustrative, not written]`; the REAL current code is `publish/orchestrator.py:326-419`
verified this session, unmodified as of this read):
```python
# publish/orchestrator.py — approve_and_begin, current signature (line 326)
def approve_and_begin(
    conn: psycopg.Connection,
    content_item_id: int,
    channels: Sequence[ChannelTarget],
    notifier: Any,
    *,
    text: str | None = None,
    max_polls: int = 10,
) -> ApprovalOutcome:
```
The gate belongs as the FIRST statement inside this function (or a wrapper both `run_submit` and
`submit_variant` call before it — `ops/submit.py:800` and `:938` are the two call sites, both
verified this session), splitting `channels` into "auto-publish" (skip Telegram, go straight to
`begin_intent`) and "still gated" (existing flow, unchanged). **The unrecognised-value rule is
non-negotiable and is stated in the schema comment itself** — see below.

**The schema contract this module must honor** (`db/migrations/002_full_schema.sql:86-100`,
quoted verbatim, verified this session):
```sql
CREATE TABLE IF NOT EXISTS channels (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id       BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,
    platform       TEXT NOT NULL,
    handle         TEXT NOT NULL,
    follower_tier  TEXT,
    -- REQ-028 owns this column's vocabulary and its transitions (Phase 7).
    -- Whatever reads it must treat an unrecognised value as the GATED state,
    -- never as unattended -- the unsafe direction must not be the default.
    autonomy_level TEXT,
    status         TEXT NOT NULL
);
```
Any `autonomy_level_for(conn, channel_id) -> str` function this phase writes must default to
`"gated"` on `NULL` or any string it does not recognize — the comment is explicit that the unsafe
direction (defaulting to unattended) must never be the fallback.

**"Unreachable by any agent" — REQ-028's third verification clause.** This is REQ-008's exact
two-layer shape, applied to a new governed surface. Analog: `tools/hooks/invariants_guard.py` +
`.claude/settings.json`'s deny-list + `tests/test_invariants_guard.py`.

`tools/hooks/invariants_guard.py:94-119` (verified this session, quoted):
```python
async def protect_invariants(
    input_data: dict[str, Any],
    tool_use_id: str | None,
    context: Any,
) -> dict[str, Any]:
    """PreToolUse hook. Denies any Write/Edit-family call targeting invariants.yaml."""
    tool_input = input_data.get("tool_input") or {}
    if not targets_invariants(tool_input, input_data.get("cwd")):
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": input_data.get("hook_event_name", "PreToolUse"),
            "permissionDecision": "deny",
            "permissionDecisionReason": DENY_REASON,
        }
    }
```
If graduation thresholds land in a config file (rather than a DB table only code writes), this is
the pattern to copy: a `PreToolUse` hook denial (first layer, evaluated before allow rules) plus a
`tests/test_invariants_guard.py`-shaped test that calls the hook function directly with a realistic
`PreToolUseHookInput` payload and asserts `permissionDecision == "deny"` — never a test that only
prompts an agent and checks it declined politely. If thresholds instead live in a DB table with no
agent-facing write tool at all, the "unreachable" property is structural (no tool grants write
access) and the test should assert that via an allowlist-scan (`agents/options.py`'s
`FORBIDDEN_ALLOWLIST_TOOLS` pattern), not a hook.

**Rolling-window arithmetic — don't hand-roll.** RESEARCH's own Don't-Hand-Roll table names
`learning/step_change.py`'s 30-day rolling median and `metrics/collector.py`'s
`RETENTION_DAYS`-scoped trailing history as the two existing, tested trailing-window
implementations in this codebase. REQ-028's "rolling quality-gate pass rate ... above threshold for
N cycles" is the same shape (a trailing window over a rate, judged against a threshold) — point at
`learning/step_change.py`'s windowing helpers rather than writing a third one.

---

### `dashboard/routes/approvals.py` (controller, request-response) — the ONE thing not to parallel

**Analog:** `publish/orchestrator.py::approve_and_begin` — this is the single most important
mapping in this phase.

**What NOT to do.** Write a route handler that reaches into `db/outbox.py::begin_intent` or
`INSERT INTO publications` directly. That reimplements REQ-001's idempotency check and REQ-010's
hook-gate outside the one place both are proven (SPIKE-002's ten crash scenarios,
`tests/test_outbox.py`).

**What the route must do.** Call `publish.orchestrator.approve_and_begin` (or a thin variant of it
that skips the Telegram round trip since the dashboard IS the human) followed by
`publish.orchestrator.publish_item` — the exact two functions `ops/submit.py:800-820` already
calls for the CLI path. The dashboard is a second caller of the same chokepoint, not a second
implementation of it.

**The three-step shape it inherits** (`publish/orchestrator.py:11-24`, module docstring, verified
this session):
```
    1. begin_intent   -- COMMITTED before the platform call
    2. the platform call, with NO transaction open
    3. clear_intent   -- the publications row AND the marker deletion, one txn
```
This is why the dashboard's approve/reject route cannot be "a POST that writes a row" — it must be
a POST that calls the real orchestrator function, inheriting the crash-safety properties for free.

**Fragment-not-status HTTP shape** (UI-SPEC's own Interaction Contract, not from existing code —
see NO ANALOG EXISTS below) still needs to translate a `ChannelResult` (dataclass,
`publish/orchestrator.py:216-236`, verified this session) into the row-fragment HTML the spec
describes. `ChannelResult.status` vocabulary (`published`/`refused`/`failed`/`needs_operator`) is
the existing closed set the route's template branches on — do not invent a second status
vocabulary in the dashboard layer.

---

### `dashboard/routes/performance.py`, `dashboard/routes/graduation.py` (controllers, read-only)

**Analog:** `db/client.py::get_conn` — the ONLY sanctioned way to open a Postgres connection in
this codebase (D-05 chokepoint doctrine).

**Imports/connection pattern** (`db/client.py:240-250`, verified this session):
```python
@contextlib.contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    """
    Yield a pooled connection, returning it to the pool on exit.

    Connections are in autocommit; open an explicit `with conn.transaction():`
    block for anything that must be atomic.
    """
    with get_pool().connection() as conn:
        yield conn
```
Every dashboard read route uses `with get_conn() as conn: ...` — never a second connection pool,
never a raw `psycopg.connect()`. **CLAUDE.md's own constraint applies directly here: "batch reads,
do not chatter per row."** `ops/submit.py:1220-1240`'s `production_adapters` is the concrete
precedent for this — "ONE query for the whole set... per-row chatter is the cost model this
project was told to design around" — the Cost & Performance panel (per-asset stat tiles + a
per-asset table) must be built as one or two batched queries across all assets, not N queries in a
loop.

---

### `ops/health.py` (EXTEND — stale-token, block-rate, build-identity checks)

**Analog:** `ops/health.py` itself. Extend the `CHECKS` tuple; do not create a parallel framework.

**The extension point** (`ops/health.py:523-531`, verified this session, quoted verbatim):
```python
CHECKS = (
    _stalled_runs,
    _spend_refusals,
    _silent_event_stream,
    _unresolved_dead_letters,
    _stale_intents,
    _asset_bucket,
    _ffmpeg_toolchain,
)
```
Every check has signature `(conn) -> list[Finding]` (one stateful exception, `_spend_refusals`,
special-cased with `(conn, since_id)` in `check_health` at line 568-571). New checks append to this
tuple with the same signature; `check_health`'s cooldown/suppression logic (keyed on
`Finding.key = f"{kind}:{subject}"`) applies automatically with no other changes.

**The `Finding` dataclass to reuse** (`ops/health.py:111-129`, verified, quoted):
```python
@dataclasses.dataclass(frozen=True)
class Finding:
    kind: str
    subject: str
    title: str
    body: str
    detail: dict[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.subject}"
```

**Stale-token check — the data source is private, wrap it, don't reach in.**
`generation/higgsfield_cli.py:302-322` (verified, quoted):
```python
def _snapshot() -> dict[str, Any]:
    try:
        data = json.loads(CRED_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"present": False}
    except (OSError, json.JSONDecodeError, ValueError):
        return {"present": True, "unreadable": True}
    return {
        "present": True,
        "access_fp": _fingerprint(data.get("access_token")),
        "refresh_fp": _fingerprint(data.get("refresh_token")),
        "expires_at": data.get("expires_at"),
    }
```
Leading underscore = private. Add a public wrapper (e.g. `credential_snapshot()`, no leading
underscore) exported from `generation/higgsfield_cli.py`, and have the new health check import
that — the same "don't reach into a private name from another package" convention
`connectors/ports.py` already establishes for post-id extraction (RESEARCH's own note, verified
against `publish/orchestrator.py:456-486`'s `_platform_post_id`, which now delegates to
`connectors.ports.extract_post_id` for exactly this reason).

**Block-rate check — a named proxy, per D-59.** D-59 rejected the `research.heal_rejected` /
`research.canary_failed` proxy as insufficient; the CONTEXT decision requires a real counter
(challenge pages, 403/429, captcha interstitials) added to the scraper worker
(`worker_scraper/browser.py`, not read this session but named in RESEARCH's Pitfall 2 as the
existing "media-request blocking" module whose *different* meaning of "blocked" a careless grep
collides with). The health-check shape is still the same `(conn) -> list[Finding]` pattern above —
only the underlying event category changes (a new `scrape.blocked` category, not
`research.heal_rejected`).

**Build-identity check (D-56, VALIDATION.md's added row) — no existing analog for "read the
orchestrator's build/version from the dashboard's own process."** This is new: some marker (git
SHA, a version file, an `events` row the orchestrator writes on startup) the dashboard's health
panel reads to report the ORCHESTRATOR's build rather than its own. **NO ANALOG EXISTS** for this
specific cross-process identity check; the `Finding`-returning shape is the only piece to reuse.

---

### `ops/backup.py` (EXTEND — `restore_backup()`, `verify_restore()`)

**Analog:** `ops/backup.py` itself — the module's own docstring names Phase 7 as the owner of this
exact gap.

**The manifest structure to restore against** (`ops/backup.py:262-274`, verified, quoted):
```python
manifest = {
    "taken_at": taken_at,
    "tables": len(tables),
    "rows": rows,
    "total_rows": sum(rows.values()),
    "migrations": _applied_migrations(conn),
    "method": "COPY TO STDOUT WITH CSV HEADER",
    "restore_verified": False,
    "restore_verification_phase": 7,
}
```
`restore_backup()` reads this manifest, restores each table's CSV via `COPY <table> FROM STDIN`,
and `verify_restore()` must flip `restore_verified` to `True` only after asserting on CONTENT (row
counts per table against `manifest["rows"]`, plus at least one referential spot-check) — per D-60,
"the command returned 0" is explicitly insufficient.

**What CSV does not carry — FK ordering and sequence positions must be derived, not
re-invented.** `ops/backup.py`'s own docstring (lines 18-25, verified) states the gap; RESEARCH's
Don't-Hand-Roll table points at the fact that table creation order in
`db/migrations/002_full_schema.sql` is already dependency-safe ("three FKs point backwards...
attached in one clearly marked section" — migration 002's own comment). Restore in that same order
with FKs deferred/disabled for the load, then re-enable and validate; do not re-derive a topological
sort from `information_schema` at restore time.

**Scratch-target isolation — reuse the test suite's own precedent, never the production DSN.**
`tests/conftest.py:70` (verified, quoted): `TEST_DB_SECRET_ENTRY = "supabase_db_url_test"`, and the
whole fail-closed guard at `tests/conftest.py:308-385` (comparing resolved DSNs, not entry names,
before allowing any TRUNCATE) is the exact shape `verify_restore()` needs: resolve the scratch
target's DSN, assert it differs from `KEYRING_DB_URL_ENTRY`'s resolution, refuse to proceed if they
match. This is Pitfall 4 in RESEARCH, directly grounded in this project's own G-02-1 incident.

**Job entrypoint shape to copy** (`ops/backup.py:309-333`, verified, quoted — `backup_job()`):
```python
def backup_job() -> dict | None:
    """Scheduler entrypoint. Owns its connection; never raises into APScheduler."""
    from db.client import get_conn
    try:
        with get_conn() as conn:
            return run_backup(conn)
    except Exception as exc:
        logger.exception("backup failed")
        try:
            with get_conn() as conn:
                log_event(conn, "backup.failed", error=f"{type(exc).__name__}: {exc}")
        except Exception:
            logger.exception("could not record the backup failure")
        return None
```
A `restore_verify_job()` (if scheduled rather than dashboard-triggered-only) should follow this
exact swallow-and-log shape.

---

### `ops/install_service.ps1` (second NSSM service, D-56)

**Analog:** `ops/install_service.ps1` itself.

**What to copy exactly:** the `Assert-Elevated` / `Resolve-Nssm` / `Invoke-Nssm` helper functions
(lines 130-154), the `LocalSystem` + machine-scoped-secrets rationale (lines 220-245, no password
prompt), the `AppExit Default Restart` + `AppThrottle 1500` crash-loop protection (lines 209-213),
and the `AppEnvironmentExtra` subagent-cap block (lines 215-216) **only if the dashboard process
ever invokes the Claude Agent SDK** — RESEARCH flags this as an open question (it reads/writes
Postgres and Telegram, not an agent caller, so the caps may not apply; decide explicitly rather than
silently copying or silently omitting).

**What NOT to do (Pitfall 3, RESEARCH, directly grounded in the script's own doc comment
`-VerifyOnly`'s canary/restore dance):** do not edit this script's `$ServiceName` default to point
at the dashboard. Either call it with an explicit `-ServiceName MediaSystemDashboard` at every call
site, or write a second, smaller script that omits the `-VerifyOnly` canary logic entirely (the
dashboard has no equivalent secret-context proof requirement unless D-57's decision changes).

**The command line the second service needs** (parallel to line 195, `Invoke-Nssm install
$ServiceName $VenvPython "-m" "orchestrator.main"`): `-m dashboard.main` instead, per RESEARCH's
recommended project structure.

---

### `dashboard/static/tokens.css` (design tokens)

**Analog:** `site/assets/style.css`.

**Confirmed accurate** (UI-SPEC.md's own claim, verified this session by reading the file): line 1
literally reads `/* Shared stylesheet. No external fonts, no CDNs, no third-party requests. */`, and
`:root` (lines 3-14) defines exactly the CSS-custom-property token pattern UI-SPEC's Color table
describes — `--accent: #1f4ed8` is the SAME literal value UI-SPEC names as reused ("Reused from
`site/assets/style.css`'s `--accent`"). `--ink: #14161a` in the site stylesheet is close but NOT
identical to UI-SPEC's dashboard Ink token `#1f2937` — the dashboard spec computes its own AAA
contrast ratio against a distinct value, so `tokens.css` should NOT literally copy `site/assets/
style.css`'s `:root` block verbatim; it shares the *convention* (role-based custom properties, no
external assets) and the *one* value UI-SPEC explicitly reuses (`--accent`), not the whole palette.
System font stack (`site/assets/style.css:24`) matches UI-SPEC's Typography section's font choice
exactly — copy that line verbatim.

---

## Shared Patterns

### Database access — the D-05 chokepoint (applies to every dashboard route and every ops
extension)
**Source:** `db/client.py::get_conn` (lines 240-250)
**Apply to:** every file in `dashboard/routes/`, `ops/graduation.py`, `ops/health.py` extensions,
`ops/backup.py` extensions.
```python
from db.client import get_conn
with get_conn() as conn:
    ...  # never psycopg.connect() directly; never a second pool
```
Batch reads — one query for a whole page's data, not a query per row/asset/channel (CLAUDE.md
constraint, reinforced by `ops/submit.py::production_adapters`'s own comment: "Supabase is across
the network and per-row chatter is the cost model this project was told to design around").

### Forensic event logging
**Source:** `db/client.py::log_event` (lines 270-287)
**Apply to:** every state-changing dashboard action (approve, reject, force-gate, verify-now) and
every graduation transition.
```python
log_event(conn, "graduation.promoted", channel_id=..., from_level=..., to_level=...)
```
This is the Repudiation-mitigation pattern this whole codebase uses — an automated OR
operator-triggered action that left no trace is unauditable.

### The idempotent publish chokepoint
**Source:** `publish/orchestrator.py::approve_and_begin` / `publish_item`
**Apply to:** `dashboard/routes/approvals.py` exclusively — this is the one pattern in the phase
that must NOT be reimplemented, only called.

### Health-check extensibility
**Source:** `ops/health.py`'s `CHECKS` tuple + `Finding` dataclass
**Apply to:** the three new checks (stale-token, block-rate, build-identity).

### NSSM service installation
**Source:** `ops/install_service.ps1`
**Apply to:** the dashboard's service registration, via explicit `-ServiceName`, never the default.

---

## No Analog Found

These are genuine gaps — no FastAPI/HTMX/Jinja2 code exists anywhere in this repository (confirmed
by RESEARCH's own grep and independently by this session's reading of the tree). Say so plainly;
the executor establishes the convention rather than copying a distant, wrong match.

| File | Role | Data Flow | Reason |
|---|---|---|---|
| `dashboard/app.py`, `dashboard/main.py` | config/bootstrap | request-response | No FastAPI app instance, no uvicorn entrypoint, anywhere in this codebase. First of its kind. |
| `dashboard/routes/*.py` (the HTTP layer itself — route decorators, request parsing, response fragments) | controller | request-response | No web framework precedent at all. The BUSINESS LOGIC each route calls has an analog (see Pattern Assignments above); the HTTP plumbing does not. |
| `dashboard/templates/*.html` (Jinja2 templates, HTMX partials) | view | server-rendered HTML | No Jinja2Templates usage anywhere; `site/assets/style.css` is a *stylesheet* for hand-written static HTML pages, not a template-rendering precedent. |
| `dashboard/static/htmx.min.js`, `icons.svg`, and the `StaticFiles` mount serving them | static asset | file serving | No `StaticFiles`-equivalent mount exists; the public site (`site/`) is served by Vercel as static files directly, not through this project's own Python code. |
| `dashboard/auth.py` (CSRF synchronizer token issuance + verification middleware) | middleware | request-response | No CSRF mechanism exists anywhere in this codebase — this is D-57's "primary threat," genuinely new. `tools/hooks/invariants_guard.py` supplies only the general shape ("canonicalize input, deny by default, return an explicit typed decision"), not an HTTP-specific pattern. |
| `tests/test_dashboard_approvals.py`, `test_dashboard_performance.py`, `test_dashboard_csrf.py` (FastAPI `TestClient` harness) | test | integration | No `fastapi.testclient.TestClient` usage anywhere in this repo (confirmed — `httpx` is pinned at 0.28.1 as a transitive need but never imported directly for a test client). The first dashboard test module is establishing this project's convention, not following one. |
| Build-identity cross-process version check (`ops/health.py` extension for D-56) | service | poll | No existing mechanism reads one process's build/version from another process in this codebase. Needs a new marker (git SHA file, `events` row written by the orchestrator at startup, or similar) — the planner should pick one and record it as an assumption. |

---

## Metadata

**Analog search scope:** `db/`, `ops/`, `publish/`, `tools/hooks/`, `site/assets/`, `tests/
conftest.py`, `learning/step_change.py` (grepped), `.claude/settings.json`, `generation/
higgsfield_cli.py` (targeted read), `db/migrations/002_full_schema.sql`.
**Files read in full this session:** `db/client.py`, `publish/orchestrator.py`, `ops/health.py`,
`ops/backup.py`, `ops/install_service.ps1`, `site/assets/style.css`, `tests/conftest.py`,
`ops/submit.py`, `tools/hooks/invariants_guard.py`.
**Files read partially (targeted grep + excerpt) this session:** `learning/step_change.py`
(rolling-window doctrine), `tests/test_invariants_guard.py` (hook-testing shape),
`db/migrations/002_full_schema.sql` (autonomy_level column, already quoted in RESEARCH and
re-verified here), `generation/higgsfield_cli.py::_snapshot` (already quoted in RESEARCH,
re-verified here).
**Pattern extraction date:** 2026-09-08
