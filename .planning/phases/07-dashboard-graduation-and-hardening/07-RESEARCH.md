# Phase 7: Dashboard, graduation and hardening - Research

**Researched:** 2026-09-08
**Domain:** FastAPI/HTMX/Jinja2 operator dashboard; per-asset autonomy graduation state machine; Windows/NSSM service topology; backup restore-and-verify
**Confidence:** MEDIUM — the four debt items this phase closes (Telegram, backup, `autonomy_level`, service topology) are all directly read from code with high confidence; the dashboard's own shape (auth model, HTMX patterns, exact FastAPI version pin) is genuinely undecided and is called out as such throughout.

## Summary

Phase 7 is less "build a dashboard from nothing" than it looks from the ROADMAP goal sentence.
Three of its five success criteria are substantially pre-built and this research's main job is to
report that precisely, because two of the phase's own artifacts (`notify/telegram.py`'s docstring,
`WINDOWS.md` entry 1) are now **stale** — they describe a state that a later phase silently
superseded and nobody went back to correct.

**Criterion 1's Telegram half is already live, not scaffolding.** `notify/telegram.py`'s docstring
(written 2026-08-24/25, commit `5635a3b`) says "Nothing in Phase 1 consumes a callback... Phase 7
inherits a proven request shape." That was true when written. It stopped being true on 2026-08-27
(commit `7ada896`), when `publish/orchestrator.py::approve_and_begin` wired `request_approval`,
`poll_updates`, `from_operator` and `answer_callback_query` into the real submit path — and it has
published a real post since 2026-08-31. `WINDOWS.md` entry 1 ("Approval scaffolding ... is
unconsumed until Phase 7", opened 2026-08-24, still `open`) never got closed against that fact. Read
`## Runtime State Inventory` below for what this means concretely for planning: criterion 1's phone
approval loop does not need to be built, only the **dashboard's bulk-review half**, and the
**autonomy gate that decides whether to ask at all**.

**Criterion 3's schema half is already staged, not absent.** `channels.autonomy_level TEXT` exists
today (migration 002), unpopulated, with a comment naming this exact phase as the owner of its
vocabulary, its CHECK constraint and the code that drives transitions. Nothing reads or writes it
anywhere in the tree. This is a real build — the state machine, the graduation/demotion triggers, the
approval-gate consultation — but it is not starting from a bare column.

**Criterion 4 (backup restore-and-verify) is exactly the gap `ops/backup.py` says it is.** The
module's own docstring names this phase as the place `restore_verified: false` gets tested, and every
manifest already carries that field as a literal so a restore-and-verify job has something to flip.
COPY-based CSV export (not `pg_dump`) means restore has no FK ordering or sequence-position
information for free — the restore path must derive both.

**Criterion 5 (health monitoring) is a partial build.** `ops/health.py` already has a 7-check
extensible framework with cooldown-based paging; a stalled pipeline is already covered
(`pipeline.stalled`). A stale token has a real, currently-unused data source
(`generation/higgsfield_cli.py::_snapshot()`'s `expires_at` field, and `accounts.token_expires_at`
for the dormant TikTok direct-OAuth track) but no health check reads either today. A scraper
block-rate spike has **no dedicated signal at all** — the closest proxies are `research.heal_rejected`
/ `research.canary_failed` events, which measure selector drift, not platform blocking, and conflating
the two is a real design risk flagged below.

**No FastAPI/HTMX/Jinja2 code exists anywhere in this repository.** None of the three packages are in
`requirements.txt`; a grep of the whole tree for `fastapi`/`jinja2`/`htmx` returns only planning docs
(ROADMAP, CLAUDE.md, brief). `uvicorn` and `python-multipart` happen to be present in the venv today,
but only as **transitive dependencies of `mcp`** (Required-by: mcp) — not pinned by this project, not
to be relied on. Wave 0 of this phase is genuinely greenfield for the web layer.

**Only one NSSM service exists** (`MediaSystemOrchestrator`, running `python -m orchestrator.main`,
which is the APScheduler process). There is no existing web server process to extend. The phase's own
scope note ("the orchestrator must keep running") argues for a **second, independent NSSM service**
for the dashboard rather than embedding uvicorn inside the orchestrator's event loop — this is a real
architectural decision for the planner, detailed in Architecture Patterns below, not pre-made by this
research.

**Primary recommendation:** treat this phase as four separate, mostly-independent builds — (1) the
autonomy-graduation state machine consuming the existing `channels.autonomy_level` column and gating
the existing Telegram approval call, (2) a new, separately-serviced FastAPI/HTMX/Jinja2 dashboard for
bulk review and cost/performance display, (3) a restore-and-verify job completing `ops/backup.py`'s
already-stated contract, (4) two new health checks (stale token, scraper block-rate) added to the
existing `ops/health.py` framework — and correct the two stale artifacts (`WINDOWS.md` entry 1,
`notify/telegram.py`'s docstring) as part of the work, since a planner who trusts either as written
will plan to build something that already runs in production.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Moment-to-moment approve/reject (phone) | API / Backend (`publish/orchestrator.py`) | — | Already implemented; Telegram Bot API is a backend-to-backend call, no browser involved |
| Bulk review UI | Frontend Server (SSR, FastAPI+Jinja2) | API / Backend (same process/DB) | HTMX partial-page pattern per the locked stack; no separate API boundary needed (D-in-CLAUDE.md: "React adds an API boundary an approve/reject queue does not need") |
| Cost/performance display | Frontend Server (SSR) | Database (`cost_ledger`, `metrics_timeseries`, `post_scores`) | Read-only aggregation queries rendered server-side; no client-side state needed |
| Autonomy graduation state machine | API / Backend (new `ops`/`orchestrator` module) | Database (`channels.autonomy_level`) | Must be reachable by the scheduled pipeline (to demote on safety-gate failure) as well as by any manual dashboard trigger — it is business logic, not a view concern |
| Approval-gate consultation of autonomy level | API / Backend (`publish/orchestrator.py` or `ops/submit.py`) | — | The decision of "ask or auto-publish" happens at the same seam that already calls `approve_and_begin`; must not become a dashboard-only concern or the scheduled/generated path (Phase 3/5's `submit_variant`) would silently bypass it |
| Backup restore-and-verify | Ops / Backend (`ops/backup.py` extension) | Database / Storage (scratch schema) | Pure batch job, no UI; must run against a **scratch** location per criterion 4, never against the live Supabase project |
| Health checks (stale token, block-rate) | Ops / Backend (`ops/health.py` extension) | Database (`events`, `accounts`, credential files) | Extends the existing `CHECKS` tuple; no new tier |
| Dashboard auth / access control | Frontend Server (SSR) | OS / Network (Tailscale) | Tailscale bounds *who can reach the port*; the app still needs to answer *who is allowed to approve*, since Tailscale-adjacent devices are not automatically the operator (see Security Domain) |

## Standard Stack

### Core
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| fastapi | 0.141.1 `[VERIFIED: PyPI, pip index versions fastapi]` | Routing, request/response handling, dependency injection | Locked by CLAUDE.md/ROADMAP; the standard ASGI framework pairing with Jinja2 for server-rendered HTML |
| uvicorn | 0.52.4 `[VERIFIED: PyPI, pip index versions uvicorn — already installed in this venv as a transitive dep of `mcp`]` | ASGI server to run the FastAPI app | Reference ASGI server for FastAPI; needs to be added to `requirements.txt` explicitly rather than relied on as an incidental transitive dependency |
| jinja2 | 3.1.6 `[VERIFIED: PyPI, pip index versions jinja2]` | Server-side HTML templating | Locked by CLAUDE.md; FastAPI's `Jinja2Templates` wraps this directly |
| htmx | latest 2.x, vendored as a static file (no PyPI package — it is a client-side JS library) `[ASSUMED]` | Partial-page updates for approve/reject without a full page reload or a JSON API | Locked by CLAUDE.md. htmx ships as a single JS file; the standard pattern is to vendor `htmx.min.js` into a `static/` directory served by FastAPI's `StaticFiles`, not to pull it from a CDN — this machine is reached only over Tailscale and a CDN dependency would make the dashboard fail offline from the public internet in a way nothing else in this stack does |

### Supporting
| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| python-multipart | 0.0.32 `[VERIFIED: PyPI — already installed in this venv as a transitive dep of `mcp`]` | Parses `multipart/form-data` | Needed the moment any HTMX form POST (e.g., a reject-with-reason field) is submitted; FastAPI raises at import time if this is missing and a form-based route is declared |
| itsdangerous | 2.2.0 `[VERIFIED: PyPI]` | Signs session cookies | Needed only if the dashboard auth decision (see Security Domain) lands on Starlette's built-in `SessionMiddleware`, which requires it |

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| FastAPI + Jinja2 + HTMX | Streamlit | **Rejected by CLAUDE.md explicitly** — "Streamlit's rerun model is wrong for transactional approvals" |
| FastAPI + Jinja2 + HTMX | React + a JSON API | **Rejected by CLAUDE.md explicitly** — "React adds an API boundary an approve/reject queue does not need" |
| Vendored htmx | htmx via CDN (`unpkg`/`jsdelivr`) | CDN is simpler to wire but adds an external-network dependency to a page whose entire point is to be reachable with nothing but Tailscale; vendoring is one file and removes that dependency |
| Session-cookie auth (`itsdangerous`) | HTTP Basic Auth over the Tailscale-only listener | Simpler (no session store, no login form) but sends credentials on every request; both options are presented undecided in Security Domain below |

**Installation:**
```bash
.venv\Scripts\python.exe -m pip install fastapi==0.141.1 uvicorn==0.52.4 jinja2==3.1.6 python-multipart==0.0.32
```
Then add each to `requirements.txt` with the same rationale-comment convention the file already
uses (see the Phase 3/Phase 4 blocks in `requirements.txt` for the house style). `itsdangerous` is
conditional on the auth decision.

**Version verification:** All four PyPI versions above were confirmed live via
`.venv\Scripts\python.exe -m pip index versions <package>` against this machine's configured index
on 2026-09-08 (the venv at `C:\Users\dangh\Projects\media\.venv`, per the working-directory
instructions). `uvicorn` and `python-multipart` are already resolved and installed in that venv
(`pip show` reports `Location: ...\.venv\Lib\site-packages`), but **only as dependencies of `mcp`**,
which is unrelated to this project's own runtime — they are not in `requirements.txt` and a clean
`pip install -r requirements.txt` on a machine without `mcp` installed would not have them. Do not
treat their presence as a signal they are already "handled."

## Package Legitimacy Audit

| Package | Registry | Age | Downloads | Source Repo | Verdict | Disposition |
|---------|----------|-----|-----------|-------------|---------|-------------|
| fastapi | PyPI | 6+ years, 140+ releases | Extremely high (tens of millions/week; not independently re-measured this session) | github.com/fastapi/fastapi | `[ASSUMED OK]` — not run through `gsd-tools package-legitimacy check` (seam unavailable in this environment, same tooling-absence noted in Phase 3/4 research) | Approved pending the standard blocking-human checkpoint this project always inserts before an install (see prior phases' pattern) |
| uvicorn | PyPI | 6+ years, 150+ releases | Very high | github.com/encode/uvicorn | `[ASSUMED OK]` | Approved pending checkpoint |
| jinja2 | PyPI | Long-established (Pallets project), 3.1.x current | Very high | github.com/pallets/jinja | `[ASSUMED OK]` | Approved pending checkpoint |
| python-multipart | PyPI | Established (Kludex/python-multipart, formerly andrew-d) | High (FastAPI's own documented form-parsing dependency) | github.com/Kludex/python-multipart | `[ASSUMED OK]` | Approved pending checkpoint |
| itsdangerous | PyPI | Long-established (Pallets project) | Very high | github.com/pallets/itsdangerous | `[ASSUMED OK]` | Approved pending checkpoint, and only if the session-cookie auth path is chosen |

**Packages removed due to `[SLOP]` verdict:** none.
**Packages flagged as suspicious `[SUS]`:** none — all five are long-established, widely-used
packages backed by named maintainer organizations (Pallets, Encode, tiangolo/fastapi). The
`gsd-tools package-legitimacy check` seam was not available in this research session (same absence
recorded in `03-RESEARCH.md` and `04-RESEARCH.md` for this project); every verdict above is
therefore `[ASSUMED]` rather than tool-verified, and this project's own established pattern (Phase
3's `03-01` Task 1, Phase 4's `04-01` Task 1) is to gate such installs behind a
`checkpoint:human-verify` task even when the packages look self-evidently legitimate, because that
checkpoint is what caught nothing wrong three times running rather than nothing at all.

*The planner must add a `checkpoint:human-verify` task before the `pip install` step, per this
project's established Package Legitimacy Gate discipline (CLAUDE.md evidence rules; prior phases'
precedent).*

## Runtime State Inventory

**Trigger for this section:** this phase both completes deferred scaffolding (Telegram, backup) and
introduces a new persistent concept (`autonomy_level`) into existing rows. It is not a rename/refactor
phase in the narrow sense, but the "what already has state that this phase must reconcile" question
applies directly, so it is answered here rather than skipped.

| Category | Items Found | Action Required |
|----------|-------------|------------------|
| Stored data | `channels.autonomy_level` exists (migration 002) and is `NULL` on every row today (no code writes it). `accounts.token_expires_at` exists and IS populated for TikTok direct-OAuth accounts via `connectors/tiktok_oauth.py` (last write path, not the Zernio bridge). `publications`/`approvals`/`content_items` already carry a full history of the one live post (id=2, 2026-08-31) and the Phase 1 tracer runs. | Code edit only for `autonomy_level` (no migration needed to add the column — it exists; a migration IS needed to add its CHECK constraint per migration 002's own comment: "its CHECK lands there, with the code that drives it"). No data migration needed for `token_expires_at` — it is already correctly maintained by the one writer that exists. |
| Live service config | Telegram bot token + chat id live in the machine-scoped secret store (`ops/secrets.py`), not in git — already correct for a dashboard to reuse. Zernio's API key is likewise machine-scoped. Higgsfield's credential is a **file**, `~/.config/higgsfield/credentials.json`, rewritten in place by the CLI — not in the secret store, not in git, and outside this project's normal secret-lifecycle discipline. | No migration; a new health check must read the Higgsfield credential file directly (see `generation/higgsfield_cli.py::_snapshot()`), which is a different access pattern from every other health check in `ops/health.py` (all of which read Postgres). |
| OS-registered state | One NSSM service, `MediaSystemOrchestrator`, running `python -m orchestrator.main` as LocalSystem (`ops/install_service.ps1`). No dashboard service registered anywhere. | A NEW NSSM service registration is required for the dashboard process (see Architecture Patterns — decision flagged for the planner, not pre-made here). |
| Secrets/env vars | Nothing dashboard-specific exists yet. `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH`/`CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS` are set in the orchestrator service's `AppEnvironmentExtra`; a second service would need the same two env vars set again if it is ever going to invoke the Claude Agent SDK (unclear that the dashboard process needs to — it is read/write against Postgres and Telegram, not an agent caller) — flagged as an open question below. | Code edit: if a second service is registered, its NSSM definition needs its own `AppEnvironmentExtra` block mirroring the orchestrator's, OR an explicit decision that the dashboard process never invokes the SDK and therefore does not need the caps. |
| Build artifacts | None relevant — no compiled/installed artifacts reference "dashboard" or similar names anywhere in the tree today. | None. |

**Nothing found in category:** build artifacts, as stated above — verified by grep across the
working tree for `dashboard`, `fastapi`, `autonomy` (code hits already enumerated above) with no
stale installed-package or binary artifacts found.

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REQ-028 | Autonomy graduation criteria live in code, not prompts. Per-asset (per-channel, per the schema) graduating approval gate: every post queued at launch; auto-graduates to unattended once rolling quality-gate pass rate and human-approval rate both hold above threshold for N cycles; any safety-gate failure or manual rejection demotes immediately. Verification: test drives an asset through the threshold and asserts advancement; injects a safety-gate failure and asserts immediate demotion; asserts criteria are read from code/config and unreachable by any agent. | `channels.autonomy_level TEXT` already exists (migration 002) with its vocabulary and CHECK explicitly deferred to this phase. The consultation point is `publish/orchestrator.py::approve_and_begin` / `ops/submit.py::run_submit` and `submit_variant` — both currently call `approve_and_begin` unconditionally; the graduation gate must intercept there, or in a wrapper both call through, to decide "ask" vs "auto-publish". "Unreachable by any agent" implies the same two-layer enforcement pattern already used for `config/invariants.yaml` (REQ-008: `PreToolUse` hook + `_validate_extra` allowlist scan) — the thresholds and the transition rule belong in code/config the agents' own tool permissions cannot write, not in a prompt. Demotion-on-safety-gate-failure has a natural hook: `generation/qa_gates.py`'s existing gate verdicts (already read by `_publishable_variant` in `ops/submit.py`) are the same signal REQ-018 already computes; wiring a demotion call from that verdict is additive, not a new detector. |

</phase_requirements>

## Architecture Patterns

### System Architecture Diagram

```
   Operator's phone                         Operator's laptop/phone (Tailscale)
        |                                              |
        | Telegram Bot API                             | HTTPS over Tailscale
        | (inline Approve/Reject buttons)               | (dashboard listener)
        v                                              v
+-------------------+                     +-----------------------------+
| Telegram servers   |                     |  FastAPI + Jinja2 + HTMX    |
+-------------------+                     |  dashboard process           |
        ^                                  |  (NEW NSSM service)          |
        | poll_updates / answer_callback   |  - bulk review queue         |
        |                                  |  - cost/performance views    |
+-----------------------------------------+  - graduation status view    |
| publish/orchestrator.py                  |  - manual approve/reject     |
|   approve_and_begin()  <-----------------|    (POST -> same DB write   |
|     [NEW] autonomy-gate check            |     path as Telegram)        |
|       reads channels.autonomy_level      +-----------------------------+
|       auto-publish OR request_approval               |
+-------------------|----------------------------------+
                     | shared Postgres (Supabase Session Pooler)
                     v
        +--------------------------------------------+
        | pipeline_runs / pipeline_stages / events /   |
        | approvals / publications / cost_ledger /     |
        | metrics_timeseries / post_scores / channels   |
        | (autonomy_level) / accounts (token_expires_at)|
        +--------------------------------------------+
                     ^
                     | reads/writes on its own schedule (unchanged)
        +--------------------------------------------+
        | orchestrator/main.py (EXISTING NSSM service) |
        |   APScheduler: tracer/generation/research/    |
        |   strategy/learning triggers, reaper,          |
        |   ops.backup, ops.health                       |
        +--------------------------------------------+
                     |
                     | [NEW] scheduled or dashboard-triggered
                     v
        +--------------------------------------------+
        | ops/backup.py restore-and-verify job         |
        |   restore CSV snapshot -> SCRATCH schema/DB   |
        |   verify row counts, FK integrity, re-flip    |
        |   manifest.restore_verified = true             |
        +--------------------------------------------+

        +--------------------------------------------+
        | ops/health.py (EXTENDED, same process as    |
        | orchestrator, existing 7-check framework)     |
        |   [NEW] stale-token check                     |
        |     reads generation/higgsfield_cli._snapshot |
        |     reads accounts.token_expires_at            |
        |   [NEW] scraper block-rate check               |
        |     reads research.heal_rejected / canary      |
        |     events as a PROXY (see Common Pitfalls)     |
        +--------------------------------------------+
```

A reader tracing "operator approves a post from their phone" follows the top path: Telegram ->
`approve_and_begin` -> the new autonomy-gate check (already exists as an unconditional call today,
minus the gate) -> `publish_item` -> `publications`. Tracing "operator reviews on the dashboard"
follows the right path into the same Postgres tables the orchestrator already writes — the dashboard
is a second reader/writer of the existing schema, not a parallel state store.

### Recommended Project Structure
```
dashboard/                      # NEW top-level package, sibling to ops/, publish/, orchestrator/
├── __init__.py
├── app.py                      # FastAPI() instance, route registration, startup/shutdown
├── main.py                     # uvicorn entrypoint: `python -m dashboard.main`
├── auth.py                     # whatever the Security Domain decision lands on
├── routes/
│   ├── __init__.py
│   ├── approvals.py            # bulk review queue, approve/reject POST handlers
│   ├── performance.py          # per-asset cost/performance views
│   └── graduation.py           # autonomy-level status view (read-only; the state
│                                #   machine itself lives in ops/ or orchestrator/,
│                                #   not here — see Architectural Responsibility Map)
├── templates/                  # Jinja2Templates root
│   ├── base.html
│   ├── approvals_queue.html
│   ├── approvals_row.html      # HTMX partial, swapped in on approve/reject
│   ├── performance.html
│   └── graduation.html
└── static/
    └── htmx.min.js              # vendored, not CDN-loaded (see Standard Stack)

ops/
└── graduation.py                # NEW: the autonomy state machine itself.
                                  #   Lives in ops/ (a peer of secrets.py, health.py,
                                  #   backup.py) rather than dashboard/, because
                                  #   publish/orchestrator.py must import it too and
                                  #   dashboard/ must not become a dependency of the
                                  #   publish path (D-10's transport-swap argument
                                  #   applies here by the same logic it applies to
                                  #   notify/telegram.py).

ops/backup.py                    # EXTENDED, not replaced: add restore_backup() and
                                  #   verify_restore() functions alongside the
                                  #   existing run_backup()/sweep_retention().

ops/health.py                    # EXTENDED: two new entries in the CHECKS tuple.
```

### Pattern 1: Autonomy gate as a chokepoint the publish path already has a slot for
**What:** `approve_and_begin` in `publish/orchestrator.py` is the ONE function both `run_submit` and
`submit_variant` call before publishing. It currently always sends a Telegram request and blocks on
`_await_operator_decision`. REQ-028's "every post is queued at launch" language, plus "auto-graduates
... once ... thresholds hold", means the gate is a decision made BEFORE this call, not a replacement
of it.
**When to use:** Insert a single check — `ops.graduation.autonomy_level_for(conn, channel_id)` or
similar — as the first statement inside (or immediately before) `approve_and_begin`. If the channel
is at the unattended level, skip straight to `begin_intent` for each channel (the same intent-marker
logic `approve_and_begin` already writes after approval) instead of calling
`notifier.request_approval`.
**Example (illustrative shape, not verified against a written implementation — none exists yet):**
```python
# publish/orchestrator.py (illustrative — this function does not exist yet)
def approve_and_begin(conn, content_item_id, channels, notifier, *, text=None, max_polls=10):
    # NEW: consult the graduation gate per channel BEFORE requesting approval.
    # A channel gated UNATTENDED skips the Telegram round trip entirely; a
    # channel still GATED (or unrecognised — REQ-028's "unrecognised value
    # must read as the GATED state") goes through the existing flow unchanged.
    ...
```
**Why this shape and not a dashboard-side gate:** the generated path (Phase 3/5's `submit_variant`,
which runs unattended on a schedule) must obey the same gate as the hand-written path (`run_submit`).
A gate implemented only in the dashboard would never see scheduled publishes at all — REQ-028 would
be enforced for phone approvals and silently absent for the pipeline's own generated posts, which is
exactly the majority case this system is built to run unattended eventually.

### Pattern 2: HTMX partial-swap for the bulk approve/reject queue
**What:** Each queued item renders as a row with `hx-post="/approvals/{id}/approve"` (or `/reject`)
and `hx-target="closest tr"` / `hx-swap="outerHTML"`, so an approve/reject POST returns just that
row's replacement HTML (a "Published" or "Rejected" badge) rather than a full page reload or a JSON
payload the browser has to reconcile client-side. This is the specific mechanism CLAUDE.md's
"React adds an API boundary an approve/reject queue does not need" refers to — HTMX-over-Jinja2
gets a transactional-feeling UI without a client-rendered state tree.
**When to use:** Every approve/reject action in the bulk review view.
**Example:**
```html
<!-- templates/approvals_row.html, rendered both on initial load and as the swap target -->
<tr id="approval-{{ item.content_item_id }}">
  <td>{{ item.caption[:80] }}</td>
  <td>{{ item.channel_handle }}</td>
  <td>
    <button hx-post="/approvals/{{ item.content_item_id }}/approve"
            hx-target="closest tr" hx-swap="outerHTML"
            hx-headers='{"X-CSRF-Token": "{{ csrf_token }}"}'>
      Approve
    </button>
    <button hx-post="/approvals/{{ item.content_item_id }}/reject"
            hx-target="closest tr" hx-swap="outerHTML"
            hx-headers='{"X-CSRF-Token": "{{ csrf_token }}"}'>
      Reject
    </button>
  </td>
</tr>
```
`[ASSUMED]` — this is a standard HTMX idiom (documented in htmx's own hx-swap/hx-target reference)
applied to this project's schema; it has not been built or tested in this codebase, and no
`csrf_token` mechanism exists yet (see Common Pitfalls, CSRF).

### Pattern 3: Reuse `notify.build_notifier()`, never import `notify.telegram` directly
**What:** `tests/test_paging.py::test_no_module_outside_the_notify_package_imports_the_telegram_transport`
is an AST tripwire (D-10) that fails if any module outside `notify/` imports the Telegram transport
directly — the entire tree must go through `notify.build_notifier()`'s composition-root factory.
**When to use:** If the dashboard ever needs to read approval state that originated from a Telegram
button press, it must query the DB rows `approve_and_begin` already writes (`approvals`, `events`),
not reach into `notify.telegram` to re-derive it. This is already the correct shape — the dashboard
reads Postgres, same as everything else — but it is worth stating explicitly so nobody "simplifies"
by importing the transport for a status check.

### Anti-Patterns to Avoid
- **Embedding uvicorn inside `orchestrator/main.py`'s process:** the phase scope explicitly says "the
  orchestrator must keep running" and warns against coupling dashboard restarts to pipeline restarts.
  Running both in one process means an unhandled exception in a dashboard route, or a routine
  `nssm restart` of the dashboard for a template change, takes the scheduler down with it. See
  Architecture Patterns' service-topology discussion below for the two options a planner has.
- **Deciding autonomy-level transitions inside a dashboard route handler:** the state machine must be
  callable from the unattended pipeline (to demote on a scheduled safety-gate failure) as well as
  from a human dashboard action; putting the transition logic inside `dashboard/routes/graduation.py`
  makes it unreachable from `orchestrator/stages/`.
- **Treating `research.heal_rejected` as a block-rate metric without saying so:** it measures selector
  drift (a DOM structure changed), not platform blocking (a request was refused/CAPTCHA'd/rate
  limited). The two can correlate but are not the same signal — see Common Pitfalls.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| CSRF protection on state-changing HTMX POSTs | A bespoke token-in-header scheme invented for this phase | Starlette's `SessionMiddleware` (from `itsdangerous`) plus a standard double-submit or synchronizer token, OR — if the auth decision lands on Tailscale-only + no cookies — an explicit, documented decision that CSRF is out of scope because the origin is trusted (see Security Domain; this is a decision, not a default) | A hand-rolled CSRF check is exactly the kind of "prose standing in for enforcement" this project's own review history (02-REVIEW's CR-01/CR-02, 06-REVIEW's findings) keeps catching — a control that looks present and is not load-bearing |
| Postgres row-level restore ordering | A hand-written topological sort of FK dependencies re-derived from `information_schema` at restore time | Either (a) restore in the fixed order `export_schema`'s own column ordering already implies (tables were created in Brief §B5 order, which is dependency-safe per migration 002's own comment about "three FKs point backwards... attached in one clearly marked section"), with FK constraints temporarily deferred/dropped and reapplied, or (b) restore into a scratch schema with FKs disabled/deferred for the duration of the load, then re-enabled and validated | `ops/backup.py`'s own docstring already names this exact gap ("CSV carries no constraints, no indexes, no sequence positions, and no foreign-key ordering... that is a Phase 7 problem") — re-deriving ordering from scratch reinvents the ordering migration 002 already worked out once |
| Session/auth cookie signing | A custom HMAC-over-cookie scheme | `itsdangerous` (already the dependency FastAPI/Starlette's own `SessionMiddleware` uses) | Cookie signing has well-known failure modes (timing attacks on comparison, algorithm confusion) that a maintained library already closes |
| Autonomy threshold arithmetic (rolling pass-rate, N cycles) | A bespoke rolling-window SQL query written fresh for this phase | The same trailing-window pattern already used by `learning/step_change.py` (30-day rolling median) and `metrics/collector.py` (`RETENTION_DAYS`-scoped trailing history) | This project has already built, tested and mutation-verified trailing-window statistics twice; a third hand-rolled version is a third place for an off-by-one or window-boundary bug to hide |

**Key insight:** every "don't hand-roll" item above already has a load-bearing precedent somewhere
else in this codebase (FK ordering in migration 002, rolling windows in `learning/step_change.py`
and `metrics/collector.py`, the outbox/intent pattern this whole publish path is built on). The
consistent failure mode this project's own review/security artifacts keep finding is a second,
slightly different copy of a pattern that already exists correctly once — the plan should point at
the existing implementation, not describe the algorithm fresh.

## Common Pitfalls

### Pitfall 1: Trusting `notify/telegram.py`'s docstring or `WINDOWS.md` entry 1 as current
**What goes wrong:** A planner reads "Approvals are SCAFFOLDING here... Nothing in Phase 1 consumes a
callback" and plans to build the phone-approval consumption loop from scratch, duplicating
`publish/orchestrator.py::approve_and_begin`, which has been live in production since 2026-08-27 and
has published a real post since 2026-08-31.
**Why it happens:** The docstring and the WINDOWS entry were both written on 2026-08-24, before
Phase 2 (commit `7ada896`, 2026-08-27) wired the consumption. Neither was updated when Phase 2 landed,
because neither file was in that plan's edit scope.
**How to avoid:** Treat `publish/orchestrator.py::approve_and_begin` and `_await_operator_decision`
as the authoritative, current state of the Telegram approval loop. This phase's job on that front is
narrower: (a) gate the call on autonomy level, (b) close `WINDOWS.md` entry 1 and correct
`notify/telegram.py`'s docstring as part of the phase's own work, since leaving them wrong is exactly
the kind of stale-artifact drift this project's HANDOFF.md repeatedly flags as costly elsewhere
(the `higgsfield-client` SDK confusion, the "single-use rotating" over-claim caught twice).
**Warning signs:** A plan task titled anything like "implement Telegram inline-button consumption" or
"wire poll_updates into the publish flow" — that work is done.

### Pitfall 2: Conflating selector-heal failure with scraper blocking
**What goes wrong:** Health check criterion 5 asks for "a scraper block-rate spike." The only
existing signals in `research/selector_heal.py` and `orchestrator/stages/research_stage.py` are
`research.heal_attempted`/`heal_succeeded`/`heal_rejected` and `research.canary_failed`/`canary_ok`,
all of which fire on **selector drift** (the DOM structure changed) or **malformed/refused payload
shape** (`in_band_refusal`, e.g. TikTok Creative Center's `{"code":40101,"msg":"no permission"}`
observed live in Phase 4). None of these distinguish "the page structure changed" from "the platform
is actively blocking this egress IP/browser fingerprint" — a genuinely different failure mode that
REQ-013's still-unverified egress-isolation clause (Phase 4, blocked on an unpurchased residential
proxy) is the actual place this system would observe.
**Why it happens:** No connector in this codebase currently classifies an HTTP 403/429/CAPTCHA
response as a distinct event category; `worker_scraper/browser.py` blocks *media* requests
(ad/tracker patterns) by design (`set_blocked_ur_ls`) — an unrelated meaning of "blocked" that a
careless grep collides with.
**How to avoid:** Either (a) build a real block-detection signal in `worker_scraper/browser.py` (e.g.,
classify HTTP status/CAPTCHA-page detection on each fetch and log a new `scrape.blocked` event), which
is real new work, or (b) explicitly use `research.heal_rejected`/`canary_failed` rate as a **named
proxy** with the caveat stated inline in the health check's own finding text ("selector-refusal rate,
not a direct block measurement"), so an operator reading a page knows what they are actually being
told. Presenting the proxy as the real thing without the caveat is the kind of laundered-confidence
failure CLAUDE.md's evidence discipline exists to prevent.
**Warning signs:** A health check or dashboard panel labelled "block rate" with no code comment
explaining which underlying event category it is actually counting.

### Pitfall 3: Coupling the dashboard's NSSM service definition to the orchestrator's
**What goes wrong:** `ops/install_service.ps1` is parameterized by `-ServiceName` but is written,
tested and documented against exactly one service. A dashboard added by editing this script's
defaults, rather than adding a second invocation/definition, risks the dashboard silently replacing
the orchestrator's service configuration (same `$ServiceName` default) the next time someone runs it
without the right flag.
**Why it happens:** The script's `-VerifyOnly` canary/restore dance (WR-10's fix) is specific to
proving ONE service's secret access; naively parameterizing it for a second service without re-reading
that logic risks reintroducing the exact "restore incomplete, service left on demand-start" failure
mode WR-10 closed for the first one.
**How to avoid:** Either extend `install_service.ps1` with an explicit `-ServiceName` argument at
every call site used for the dashboard (never relying on the default), or write a second, smaller
script for the dashboard service that does not carry the orchestrator-specific `-VerifyOnly` canary
logic at all (the dashboard has no equivalent secret-context proof requirement unless its auth
decision needs one — see Security Domain).
**Warning signs:** Any script invocation for the dashboard service that omits `-ServiceName`.

### Pitfall 4: Restore-and-verify targeting the live Supabase project
**What goes wrong:** `HANDOFF.md`'s own G-02-1 incident (test suite TRUNCATEing `publications` against
the live-shared project) is exactly the failure mode criterion 4 could reintroduce if "restore into a
scratch location" is interpreted loosely — e.g., restoring into the SAME Supabase project under a
differently-named schema, still sharing the connection pool, credentials and possibly RLS/role
context with production.
**Why it happens:** Supabase Session Pooler connection strings are per-project, not per-schema; the
path of least resistance is reusing the existing `supabase_url`/`supabase_db_url` secret rather than
provisioning a second project or a genuinely isolated scratch target.
**How to avoid:** This project already has precedent for a second, isolated database:
`supabase_db_url_test` (the suite's own separate Supabase project, provisioned specifically because
of G-02-1). The restore-and-verify job should use the same pattern — a separate project or, at
minimum, a separate schema on a separate connection with its own credential entry — never the
production `supabase_db_url`.
**Warning signs:** A restore-and-verify implementation that reuses `get_conn()`'s default connection
resolution without an explicit override.

## Code Examples

### Reading the existing autonomy-level column (schema, not yet consumed anywhere)
```sql
-- migration 002, verified by Read this session (db/migrations/002_full_schema.sql:86-100)
-- channels(id, asset_id, platform, handle, follower_tier, autonomy_level, status)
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
`[VERIFIED: db/migrations/002_full_schema.sql:86-100]` — quoted verbatim above; read this session.
Note the comment's own instruction: an unrecognised (including `NULL`, today's value on every row)
`autonomy_level` must read as GATED, not as unattended. Any code this phase writes that consults this
column must default to "ask the operator" on every value it does not explicitly recognize.

### Reading the Higgsfield credential snapshot for a stale-token health check
```python
# generation/higgsfield_cli.py:302-322, verified by Read this session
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
`[VERIFIED: generation/higgsfield_cli.py:302-322]` — quoted verbatim; read this session. This
function is **private** (leading underscore, absent from any `__all__` this session checked) and
lives in the `generation` package, not `ops`. A stale-token health check needs either (a) a new
public wrapper exported from `generation/higgsfield_cli.py`, or (b) an equivalent read implemented
directly in `ops/health.py` against the same `CRED_PATH`/`CONFIG_DIR` constants
(`generation/higgsfield_cli.py:94-96`, also verified this session: `CONFIG_DIR = OPERATOR_PROFILE /
".config" / "higgsfield"`, `CRED_PATH = CONFIG_DIR / "credentials.json"`). Reaching into a
leading-underscore name from another package is the kind of private-API dependency this project's own
conventions avoid elsewhere (e.g. `connectors/ports.py` being the shared derivation point for
post-id extraction rather than reaching into `zernio_client`'s internals) — treat this as a signal
to add a small public function, not to import the private one.

### The existing health-check framework's shape (extend, do not replace)
```python
# ops/health.py:523-531, verified by Read this session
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
`[VERIFIED: ops/health.py:523-531]` — quoted verbatim; read this session. Every existing check
follows the signature `(conn) -> list[Finding]` (or `(conn, since_id)` for the one stateful
exception, `_spend_refusals`, special-cased in `check_health`). A new stale-token check and a new
block-rate check should follow the same `Finding`-returning shape and be appended to this tuple —
`check_health`'s cooldown/suppression logic (keyed on `Finding.key = f"{kind}:{subject}"`) applies to
any new entry automatically, with no changes needed elsewhere in the file.

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|---------------|--------|
| `notify/telegram.py` docstring describing approval as "Phase 7 scaffolding" | `publish/orchestrator.py::approve_and_begin` consuming it in production | 2026-08-27 (commit `7ada896`), first live use 2026-08-31 | The docstring and `WINDOWS.md` entry 1 are stale; this phase should correct both as part of its own work rather than leaving a permanently wrong artifact in the tree |
| `ops/backup.py` writing but never restore-testing | (unchanged — still the current state as of this research) | N/A | This phase closes exactly the gap the module's docstring names; no external state-of-the-art shift is relevant here, this is purely an internal debt-closing task |

**Deprecated/outdated:** the framing of Telegram approval consumption as future work (`notify/telegram.py`'s own docstring) — superseded, should be corrected in this phase.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | htmx has no PyPI package and should be vendored as a static JS file rather than loaded from a CDN | Standard Stack | Low — this is htmx's documented distribution model (a single JS file), not a claim about behaviour; if wrong, the fallback (CDN reference) is a one-line template change |
| A2 | The dashboard should run as a second, independent NSSM service rather than inside `orchestrator/main.py`'s process | Architecture Patterns | Medium — this is the single largest architectural call in this research and is presented as a strong recommendation grounded in the phase's own stated constraint ("orchestrator must keep running"), but it is not something this research can verify against code that does not exist yet; the planner/discuss-phase should confirm this explicitly rather than inherit it silently |
| A3 | `research.heal_rejected`/`canary_failed` event rate is an acceptable proxy for "scraper block-rate spike" if labelled as such, rather than requiring a new block-detection signal in `worker_scraper/browser.py` | Common Pitfalls (Pitfall 2) | Medium — if the operator actually wants a true block-rate measurement (distinct from selector drift), this proxy will under- or over-report and could mask a real block behind "just another heal" or cry wolf on ordinary DOM drift; this needs an explicit operator decision, not a research default |
| A4 | The five new/updated Python packages (fastapi, uvicorn, jinja2, python-multipart, itsdangerous) are legitimate and safe to install, based on package age/maintainer reputation rather than a tool-verified check | Package Legitimacy Audit | Low for these specific packages (extremely well-established, widely audited elsewhere) but the verification method itself is weak — `gsd-tools package-legitimacy check` was unavailable this session, same as in Phase 3/4's research, so this is reasoning rather than measurement |
| A5 | Session-cookie auth (`itsdangerous`) and HTTP Basic Auth are the two live options for dashboard access control, with no decision made between them | Security Domain | High if unresolved — this is a genuine security-relevant design gap flagged explicitly below, not silently defaulted |

## Open Questions

1. **Should the dashboard process run in the same NSSM service as the orchestrator, or a separate one?**
   - What we know: only one service exists today (`MediaSystemOrchestrator`); the phase's own scope
     note says the orchestrator must keep running and warns against coupling restarts.
   - What's unclear: whether the operator wants a single `nssm start`/`stop` surface for the whole
     system, or is fine managing two services.
   - Recommendation: separate service (`MediaSystemDashboard` or similar), per A2 above. This should
     be confirmed at discuss-phase / plan-phase rather than assumed silently, since it drives the
     entire Wave 0 shape (a new `install_service.ps1`-style script, or a parameterized extension of
     the existing one).

2. **What authenticates the operator to the dashboard?**
   - What we know: Tailscale bounds *reachability* (only tailnet devices can hit the port at all);
     it does not by itself answer *who on the tailnet* is the operator versus, say, a future second
     device or a guest added to the tailnet.
   - What's unclear: whether the project wants a password (stored via `ops/secrets.py`, the existing
     machine-scoped pattern), a Telegram-issued one-time link, or to treat Tailscale ACLs as
     sufficient and skip application-level auth entirely.
   - Recommendation: this is a genuine security decision for the threat model, not a default. Framed
     fully in Security Domain below.

3. **Does the graduation threshold apply per-channel or per-asset?**
   - What we know: REQ-028's text says "per-asset and graduating"; the schema column
     (`channels.autonomy_level`) is on `channels`, not `assets` — i.e., the schema already
     disagrees with the requirement's own wording, the same way ROADMAP criterion 3's "per-asset
     cost and performance" sits beside a schema where cost is asset-scoped (`cost_ledger.asset_id`)
     but performance is channel-scoped (`publications.channel_id` -> `metrics_timeseries`).
   - What's unclear: whether "per-asset" in REQ-028's prose is loose language for "per-channel" (the
     schema's actual grain, and the grain every other publish-path check in this codebase uses), or
     whether a NEW asset-level rollup is wanted.
   - Recommendation: treat the schema (`channels.autonomy_level`) as authoritative — it already
     exists, is already scoped to channel, and is the grain the approval gate and every other
     publish-path check (capability_probes, accounts) already operates at. Flag the wording mismatch
     for the discuss-phase step rather than silently picking one reading.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| fastapi | Dashboard web layer | ✗ (not in requirements.txt or venv) | — | None — must install; not optional to the phase |
| uvicorn | ASGI server for the dashboard | Present in venv, but only as a transitive dep of `mcp` — not to be relied on | 0.52.4 | Must be added explicitly to `requirements.txt` |
| jinja2 | Server-side templates | ✗ | — | None — must install |
| python-multipart | Form POST parsing | Present in venv, transitive dep of `mcp` | 0.0.32 | Must be added explicitly to `requirements.txt` |
| A second Supabase project (or isolated schema) for restore-and-verify | Criterion 4 | Unknown — `supabase_db_url_test` exists for the test suite; whether it, or a third project, is appropriate for restore-and-verify is undetermined | — | Provision or reuse `supabase_db_url_test`-style isolation; do not restore into production |
| Tailscale | Reaching the dashboard off-LAN | Assumed present — already load-bearing for the whole project's design (CLAUDE.md, Phase 1 setup) | — | None named; this project has no fallback transport for remote access and none is proposed here |
| NSSM | Registering a second service | Present at `C:\nssm\nssm-2.24` per `ops/install_service.ps1`'s default path (not re-verified this session; verified as present in Phase 1 per that script's own comments) | 2.24 | None needed — already the project's chosen service manager |

**Missing dependencies with no fallback:** fastapi, jinja2 — must be installed; there is no
alternative within the locked stack (Streamlit and React are explicitly rejected).

**Missing dependencies with fallback:** none in the blocking sense — uvicorn and python-multipart
are technically present but must be formally adopted (added to `requirements.txt`) rather than
relied upon as incidental.

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | pytest 9.1.1 (`requirements-dev.txt`), pytest-asyncio 1.4.0, `asyncio_mode = "auto"` |
| Config file | `pyproject.toml` (`[tool.pytest.ini_options]`) — `pythonpath = ["."]`, `testpaths = ["tests"]`, `markers = ["slow: ..."]` |
| Quick run command | `.venv\Scripts\python.exe -m pytest tests/test_<new_module>.py -q` (module-scoped, per this project's existing per-plan convention) |
| Full suite command | `.venv\Scripts\python.exe -m pytest tests/ -q -m "slow or not slow"` — **note:** this project's own `conftest.py` takes an advisory lock so concurrent runs queue rather than corrupt each other; per HANDOFF.md, do not run two suites at once, and each run can take many minutes against the shared Supabase test project |

FastAPI has its own standard test client (`fastapi.testclient.TestClient`, built on `httpx`, which
this project already pins at `0.28.1`) — `[ASSUMED]`, not verified against a written test in this
codebase since no FastAPI code exists yet, but this is FastAPI's own documented, standard testing
pattern and requires no additional dependency beyond what `requirements.txt` already carries.

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| REQ-028 | Asset/channel driven through graduation threshold advances autonomy level | unit | `pytest tests/test_graduation.py::test_threshold_crossing_advances_level -x` | ❌ Wave 0 |
| REQ-028 | Injected safety-gate failure demotes immediately | unit | `pytest tests/test_graduation.py::test_safety_gate_failure_demotes_immediately -x` | ❌ Wave 0 |
| REQ-028 | Criteria are read from code/config, unreachable by any agent | static (AST) | `pytest tests/test_graduation.py::test_thresholds_not_agent_writable -x` | ❌ Wave 0 |
| ROADMAP criterion 1 (approval reaches publish queue) | Telegram approve -> `begin_intent` written (ALREADY COVERED) | integration | `pytest tests/test_outbox.py -k approve -x` and `tests/test_publish_idempotency.py` | ✅ existing |
| ROADMAP criterion 1 (dashboard bulk approve) | HTMX POST -> same `begin_intent` write path | integration | `pytest tests/test_dashboard_approvals.py -x` | ❌ Wave 0 |
| ROADMAP criterion 2 (cost/performance visible) | Dashboard renders `cost_ledger`/`metrics_timeseries` aggregates | integration | `pytest tests/test_dashboard_performance.py -x` | ❌ Wave 0 |
| ROADMAP criterion 4 (backup restore-and-verify) | Real backup restored into scratch location, verified, `restore_verified` flips to true | integration (real subprocess/DB, likely `slow`) | `pytest tests/test_backup_restore.py -x -m slow` | ❌ Wave 0 |
| ROADMAP criterion 5 (stalled pipeline) | ALREADY COVERED — `pipeline.stalled` finding | unit | `pytest tests/test_health.py -k stalled -x` | ✅ existing |
| ROADMAP criterion 5 (stale token) | New health check fires on an expired/near-expiry credential | unit | `pytest tests/test_health.py -k stale_token -x` | ❌ Wave 0 |
| ROADMAP criterion 5 (scraper block-rate spike) | New health check fires on an elevated heal-rejection/canary-failure rate | unit | `pytest tests/test_health.py -k block_rate -x` | ❌ Wave 0 |

### Sampling Rate
- **Per task commit:** the relevant new test module in isolation (`pytest tests/test_<module>.py -q`)
- **Per wave merge:** the non-slow full suite (`pytest tests/ -q -m "not slow"`) plus any newly-added
  `slow`-marked tests explicitly
- **Phase gate:** full suite green (`-m "slow or not slow"`) before `/gsd:verify-work` — noting the
  standing red test on `main` recorded in HANDOFF.md 2026-09-08
  (`tests/test_strategy_promotion.py::test_rollback_rate_reads_rollbacks_over_promotions`), which
  predates this phase and is not this phase's to fix, but which will make "full suite green" false
  regardless of this phase's own work until it is resolved elsewhere.

### Wave 0 Gaps
- [ ] `tests/test_graduation.py` — covers REQ-028's three verification clauses
- [ ] `tests/test_dashboard_approvals.py` — covers ROADMAP criterion 1's dashboard half
- [ ] `tests/test_dashboard_performance.py` — covers ROADMAP criterion 2
- [ ] `tests/test_backup_restore.py` — covers ROADMAP criterion 4 (restore-and-verify, injected as a
  real subprocess/DB test against a scratch target — see Pitfall 4)
- [ ] `tests/test_health.py` extensions — covers the two new checks in ROADMAP criterion 5
- [ ] Framework install: `pip install fastapi==0.141.1 uvicorn==0.52.4 jinja2==3.1.6
  python-multipart==0.0.32` (behind the package-legitimacy checkpoint) plus adding them to
  `requirements.txt`
- [ ] A FastAPI `TestClient`-based test harness convention for this project (no prior art in this
  codebase) — the first dashboard test module should establish the pattern subsequent ones follow

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | **Undecided — see Open Question 2** | Either a password stored via `ops/secrets.py` (this project's existing machine-scoped pattern) checked via HTTP Basic or a session cookie, or an explicit documented decision to rely on Tailscale ACLs alone |
| V3 Session Management | Yes, if cookie-based auth is chosen | `itsdangerous`-backed `SessionMiddleware` (Starlette's built-in), signed and (at minimum) `httponly` cookies; `secure` flag needs a decision since the listener may be plain HTTP over Tailscale rather than TLS-terminated (Tailscale itself encrypts the tunnel, so app-level TLS may be judged redundant — another explicit decision, not a default) |
| V4 Access Control | Yes | The graduation gate (REQ-028) and the approval action itself are the access-control-relevant actions; "criteria are read from code/config and are not reachable by any agent" (REQ-028's own verification text) is this project's existing REQ-008 pattern (two-layer enforcement: hook + allowlist scan) applied to a new governed surface |
| V5 Input Validation | Yes | Pydantic (already pinned at 2.13.4) for any FastAPI request body; FastAPI's own path/query validation for everything else |
| V6 Cryptography | Marginal | No new cryptographic primitive is introduced by this phase beyond `itsdangerous`'s cookie signing (if chosen) and the existing DPAPI machine-scoped secret store (`ops/secrets.py`), which this phase should reuse, never reimplement |

### Known Threat Patterns for FastAPI + HTMX + Jinja2 dashboards

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| CSRF on approve/reject POST | Tampering | Synchronizer token (session-bound) checked on every state-changing route, OR an explicit documented decision that the Tailscale-only network boundary is the accepted mitigation (see Don't Hand-Roll — this needs to be a real decision, not silence) |
| XSS via unescaped caption/error text in Jinja2 templates | Tampering / Elevation of Privilege | Jinja2's autoescaping is ON by default for `.html` templates loaded via `Jinja2Templates` — verify this is not disabled anywhere; this project already has direct experience with this exact class of bug (`notify/telegram.py::format_page` explicitly HTML-escapes caller-supplied title/body/meta for the identical reason: "a Python error string routinely contains `<class 'RuntimeError'>`, which is not valid HTML") |
| An unauthenticated or under-authenticated dashboard reachable to any tailnet device | Elevation of Privilege | Resolve Open Question 2 explicitly before shipping; Tailscale bounds the network, not the application-level identity of whoever is on it |
| The autonomy-gate thresholds being writable by an agent (mirrors REQ-008's exact concern) | Tampering | Same two-layer pattern as `config/invariants.yaml`: a `PreToolUse` hook denial plus an allowlist-scan test, applied to wherever the graduation thresholds live (whether that is a new `invariants.yaml` block or a new table/column) |
| Backup restore-and-verify accidentally targeting production (G-02-1's exact shape, recurring) | Tampering / DoS | Use an isolated scratch project/schema with its own credential entry, per Pitfall 4; never the production `supabase_db_url` |

## Sources

### Primary (HIGH confidence)
- Direct `Read` of `notify/telegram.py`, `publish/orchestrator.py`, `ops/submit.py`, `ops/backup.py`,
  `ops/health.py`, `ops/secrets.py`, `ops/install_service.ps1`, `orchestrator/main.py`,
  `db/migrations/002_full_schema.sql`, `generation/higgsfield_cli.py`, `requirements.txt`,
  `requirements-dev.txt`, `pyproject.toml`, `config/invariants.yaml`, `.planning/REQUIREMENTS.md`,
  `.planning/ROADMAP.md`, `.planning/HANDOFF.md`, `.planning/WINDOWS.md` — all read this session,
  citations with line ranges given inline where a code shape or literal value is quoted.
- `git log` on `notify/telegram.py` and `publish/orchestrator.py` — commit dates used to establish
  the staleness finding in Pitfall 1.

### Secondary (MEDIUM confidence)
- `.venv\Scripts\python.exe -m pip index versions <package>` run this session for fastapi, uvicorn,
  jinja2, python-multipart, itsdangerous — confirms current PyPI versions and (for uvicorn/
  python-multipart) that they are already installed as transitive dependencies of `mcp`.

### Tertiary (LOW confidence)
- The HTMX code example (Pattern 2) is `[ASSUMED]` — a standard idiom from htmx's own documentation
  applied to this project's schema, not verified against any code in this repository (none exists).
- Package Legitimacy Audit verdicts are `[ASSUMED]` per-package reasoning, not tool-verified — the
  `gsd-tools package-legitimacy check` seam was unavailable in this session, consistent with the
  same absence recorded in `03-RESEARCH.md` and `04-RESEARCH.md`.

## Metadata

**Confidence breakdown:**
- Standard stack: MEDIUM — package identities and versions are `[VERIFIED: PyPI]`; the overall
  five-package set is the locked stack's obvious implication (FastAPI needs uvicorn to run and
  python-multipart for forms; Jinja2 is explicit) but has not been assembled or run in this repo.
- Architecture (service topology, autonomy-gate insertion point): MEDIUM-HIGH for the insertion point
  (directly read from `publish/orchestrator.py`), LOW-MEDIUM for the service-topology recommendation
  (a reasoned argument from the phase's own stated constraint, not something verifiable against
  existing code, since no second service exists).
- Pitfalls: HIGH for the Telegram-staleness and backup-scratch-target findings (both directly
  verified against code/commit history/HANDOFF.md's own G-02-1 record); MEDIUM for the block-rate
  proxy pitfall (verified that no dedicated signal exists, but the recommended proxy is reasoned,
  not tested).

**Research date:** 2026-09-08
**Valid until:** 2026-10-08 (30 days) for the stack/version claims; the "what already exists" claims
(Telegram, backup, schema column, health framework) are tied to this session's exact commit and
should be re-verified if significant time passes before planning starts, since this project's own
HANDOFF.md shows state moving fast (multiple phases landing per week).
