# Phase 1: Foundations and ops skeleton - Research

**Researched:** 2026-08-24
**Domain:** Postgres/Supabase persistence layer, crash-durable state machine, Windows service ops,
Claude Agent SDK permission enforcement
**Confidence:** HIGH

## Decisions already locked — do not re-open

D-01…D-23 in `01-CONTEXT.md` are settled. In one line each, so this document doesn't accidentally
argue against them: Supabase Postgres is the system of record, storage only, one DB module (D-01–06).
Connectors sit behind ports with contract-grounded, failure-injectable fakes; no live credentials
this phase (D-07–11). REQ-001 and REQ-015 share one write-ahead intent primitive, built once, here
(D-12–14). A Vercel public site ships this phase as an OAuth prerequisite, not audit paperwork
(D-15–18). Native Windows + NSSM, APScheduler for triggers with durability in
`pipeline_runs`/`pipeline_stages`, Telegram for paging, `keyring` for secrets, hook-layer enforcement
for `config/invariants.yaml` (D-19–23). Everything below is about **how**, not **whether**.

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions

**Data layer — DEVIATION from Brief §B4, operator-approved 2026-08-24**
- **D-01:** The system of record is **Supabase Postgres**, not SQLite WAL. Brief §B4 considered
  and rejected Postgres; the operator overrode this deliberately.
- **D-02:** Rationale accepted: it answers the desktop-vs-VPS question Brief §B4 itself left open.
  The DB survives Windows Update reboots, is readable from anywhere without Tailscale, and removes
  "no remote power-cycle if the desktop locks up" as a data-availability risk.
- **D-03:** Costs accepted and to be designed around: network latency on every query (so batch
  reads, do not chatter per-row), Postgres full-text search instead of FTS5 (affects the
  `playbook` index, REQ-006), and the loss of the single-writer simplification — concurrency must
  now be handled explicitly rather than assumed away.
- **D-04:** Supabase is **storage, not a runtime.** The orchestrator process, the scheduler and the
  scraping worker still run locally. Do not move pipeline execution into Edge Functions.
- **D-05:** All DB access goes through one module. No ad-hoc client construction scattered across
  stages — the spend guard, the invariants guard and the outbox all need a single chokepoint.
- **D-06:** The schema from Brief §B5 is ported to Postgres faithfully. Table and column names stay
  as written so the brief remains readable as documentation. `strategies.parent_version_id` keeps
  its self-referencing FK (REQ-027).

**Connector boundary — ports and contract-grounded fakes**
- **D-07:** Every external system sits behind a **port** (an interface): publishing, generation,
  research, notification. Phase 1 defines the ports and ships **fake adapters only**.
- **D-08:** Fakes are **contract-grounded** — request and response shapes are copied from the real
  API docs, not invented. TikTok's shapes are already transcribed in
  `.planning/spikes/002-tiktok-round-trip/`. A fake that invents its own shape proves nothing.
- **D-09:** Fakes must be able to **fail on demand** — timeouts, 4xx, partial writes, ambiguous
  network resets. A fake that only does the happy path makes the invariant tests decorative.
  Precedent: SPIKE-002's mock, where making failure modes configurable is what exposed that the
  first token-store draft was wrong.
- **D-10:** Swapping a fake for a live adapter must be a **transport change and nothing else**,
  exactly as `live_tiktok.py` swaps the transport into the same `TokenStore` proven against the
  mock.
- **D-11:** The TikTok publisher port takes **three** possible adapters — `api`, `bridge`,
  `browser` — and Phase 1 commits to none. See the open item in Deferred.

**Shared outbox primitive — from SPIKE-002**
- **D-12:** REQ-001 (idempotent publishing) and REQ-015 (token rotation) need the **same**
  write-ahead intent primitive. Build it **once** in Phase 1 as shared infrastructure, not twice
  in Phases 2 and 3.
- **D-13:** Its contract: durably record the intent before the side effect; complete the effect;
  persist the result and clear the intent in one transaction. A crash in the window must leave a
  marker that makes the state **detected on restart**, never silent.
- **D-14:** Detection is the requirement, survival is not always possible. Do not write code or
  tests that claim otherwise.

**Public site — REQ-032, escalated by SPIKE-002**
- **D-15:** A **Vercel-hosted public site** ships in Phase 1: landing page, Privacy Policy, Terms
  of Service, and a `/callback` route that displays the OAuth `code` query parameter.
- **D-16:** It is a **blocking prerequisite, not audit paperwork.** TikTok rejects non-HTTPS
  redirect URIs, so OAuth cannot complete even once without it (verified in SPIKE-002).
- **D-17:** The registered domain must be the exact one linked from the policy pages — TikTok's
  audit checks this.
- **D-18:** Framing throughout the site is a **media agency system operating brand accounts**.
  TikTok's stated disqualifier is apps for private or personal use.

**Runtime and ops**
- **D-19:** Native Windows + NSSM service wrapper, per Brief §B4. Unchanged by the Supabase
  decision — Docker and WSL2 stay rejected for the boot-reliability reasons in the brief.
- **D-20:** APScheduler for triggering; durability lives in `pipeline_runs`/`pipeline_stages`, not
  in the scheduler (REQ-014). Do not use Supabase `pg_cron` as the scheduler — it cannot run the
  long work, and splitting the trigger from the state machine reintroduces the durability problem
  the state machine exists to solve.
- **D-21:** Telegram bot for paging. The dashboard is Phase 7; Phase 1 needs the alert path only.
- **D-22:** Secrets via `keyring` → Windows Credential Manager. The Supabase service key is a
  secret and must not land in `.planning/`, in git, or in any agent-readable path.
- **D-23:** `config/invariants.yaml` is enforced read-only at the **hook layer** (REQ-008). The
  test must drive an actual agent-context write attempt and assert denial — asserting that an agent
  politely declined is not a test.

### Claude's Discretion

Library-level choices inside the decided stack; migration tooling; test framework; the internal
shape of the ports beyond the contracts above; logging format; repo layout details within Brief
§B6; how the Vercel site is styled.

### Deferred Ideas (OUT OF SCOPE)

- **Which TikTok publishing adapter to build** — `api` (audit required, 3–6 weeks), `bridge`
  (inherit a provider's approval, ~$6/account via Zernio or $149/mo via Ayrshare), or `browser`
  (operator's stated preference). **Unresolved.** The operator asked for browser automation; the
  concern raised against it is that it collapses the Brief §A2 identity isolation that REQ-013
  protects, by putting the revenue account behind an automatable browser session, and that TikTok's
  guidelines name automation scripts directly `[V]`. D-11 keeps all three adapters possible so
  Phase 1 does not block. **Decide before Phase 2 wires a real adapter, and if `browser` is chosen,
  REQ-013 must be rewritten rather than left contradicted.**
- Live credentials for anything. Phase 1 ships fakes only.
- The dashboard (Phase 7). Phase 1 builds the Telegram alert path only.
- Backup and restore verification — ROADMAP puts restore-and-verify in Phase 7; a basic backup job
  belongs here, proving the restore does not.
- Per-asset budget allocation — blocked on the asset roster.
- Whether Postgres full-text is sufficient for the `playbook` index, or whether `pgvector` earns
  its place. Not a Phase 1 question; revisit in Phase 6.
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REQ-008 | `config/invariants.yaml` read-only to agents, enforced in tool permissions, denial at hook layer | §6 — exact `PreToolUse` hook code that blocks a `Write`/`Edit` targeting the invariants path; test pattern that calls the hook function directly with a real `PreToolUseHookInput` shape |
| REQ-009 | Spend capped in code via `cost_ledger`; guard refuses stage launch past cap; `max_budget_usd` per query; subagent depth/concurrency env caps | §4 (guard function wired into stage-launch) + §1 (`cost_ledger` schema, `NUMERIC` not `DOUBLE PRECISION`) + §6 (`max_budget_usd` field, env var defaults) |
| REQ-010 | `dontAsk` permission mode with explicit allowlists; publish/spend/delete hook-gated, not allowlisted | §6 — verified `dontAsk` semantics from primary docs (denies without calling `canUseTool`); the allowlist-vs-hook distinction that makes the requirement's own wording correct |
| REQ-014 | Crash-resume state machine; reaper recovers stale runs by heartbeat | §4 (APScheduler wiring, jobstore choice, reaper design) + §9 (real subprocess-kill test) |
| REQ-027 | `strategies` versioned with parent chain and evidence references, self-referencing FK | §1 — exact Postgres DDL for the self-referencing FK plus the recursive CTE that proves the chain is walkable to root |
| REQ-030 | Structured output everywhere via Pydantic; `error_max_structured_output_retries` routed to `dead_letter`, not a crash | §1 (`dead_letter` schema) — SDK's `output_format`/`structured_output` API confirmed from primary docs, with the exact `ResultMessage.subtype` to branch on |
| REQ-031 | One SDK session per pipeline stage; `resume` never crosses a pipeline-run boundary | Confirmed API: `session_id` arrives on the init `SystemMessage`; `resume`/`continue_conversation`/`fork_session` fields on `ClaudeAgentOptions`. Design rule: never persist a `session_id` outside the stage's own execution scope — see §4's stage-execution model. |
</phase_requirements>

## Summary

Phase 1 has one genuinely hard problem — a crash-durable state machine over a *networked* Postgres
database, from a single Windows desktop process, using a write-ahead intent primitive that must be
built once and shared by two future phases — and eight supporting problems that are mostly about
picking the boring, well-documented option and citing it correctly. The single biggest risk this
research found is not in any of the nine questions as originally framed: it's the interaction
between three *already-locked* decisions. `keyring` → Windows Credential Manager (D-22) uses DPAPI,
which is scoped to the Windows user account that encrypted the secret. NSSM (D-19) runs services as
`LocalSystem` **by default**. Under that default, secrets stored while testing interactively as the
operator's own account are invisible to the service. This is a same-day-discoverable, full-day-loseable
bug if not planned for up front — the fix is one `nssm set … ObjectName` call, but only if someone
knows to make it before, not after, debugging a mysterious `keyring.errors.PasswordDeleteError`.

The second-biggest risk is narrower but still load-bearing: this machine's actual network path has
**no working outbound IPv6** (verified this session — see §3), which rules out Supabase's direct
connection (IPv6-only on the free tier) as silently as it sounds. The Session Pooler (port 5432,
IPv4-guaranteed on every tier) is the only connection mode that is simultaneously IPv4-reachable
*and* supports the prepared statements, advisory locks, and multi-statement transactions the outbox
primitive and the reaper need — so it should be the only connection string this phase uses.

The write-ahead intent primitive itself (D-12/13) generalizes cleanly from `token_store.py`: the
`UNIQUE` constraint that was `refresh_inflight.open_id`'s `PRIMARY KEY` is *simultaneously* the
durability marker and the concurrency mutex, and that dual role is the whole trick — a session or
transaction advisory lock cannot substitute for it, because advisory locks vanish on disconnect,
which is exactly the failure this primitive exists to survive. A single generalized
`write_ahead_intents` table, keyed by `(kind, intent_key)`, implements REQ-001's publish outbox and
REQ-015's token rotation with the same four functions, and the SQLite `BEGIN IMMEDIATE` pattern
translates to Postgres with *zero* isolation-level ceremony — Postgres never had the deferred-lock-
upgrade hazard `BEGIN IMMEDIATE` exists to prevent in SQLite, so a plain `with conn.transaction():`
block is the complete translation.

**Primary recommendation:** raw `psycopg[binary]` 3.3.4 + `psycopg_pool` against Supabase's **Session
Pooler** URL, a generalized `write_ahead_intents` table shared by REQ-001/REQ-015, `MemoryJobStore`
APScheduler with all durability in `pipeline_runs`/`pipeline_stages`, a `PreToolUse` hook (not an
allowlist) gating `config/invariants.yaml` and every publish/spend/delete tool, and an NSSM service
running **as the operator's own Windows account**, not `LocalSystem`.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Pipeline state machine / stage orchestration | Local orchestrator process | Database (durability) | D-04: orchestrator/scheduler run locally; D-20: durability lives in DB, not the scheduler |
| Scheduling triggers | Local orchestrator process (APScheduler, in-process) | — | D-20 explicitly rejects `pg_cron` — it can't run the long work and would split trigger from state |
| Data persistence / schema | Database (Supabase Postgres) | — | D-01: system of record |
| Invariants enforcement (REQ-008) | Local orchestrator process (`PreToolUse` hook) | — | Hooks run in-process before any DB call; RLS is bypassed by the service-role key, so the DB cannot enforce this |
| Spend cap enforcement (REQ-009) | Local orchestrator process (guard function) | Database (`cost_ledger` as source of truth) | Guard reads aggregated DB state but the refuse-to-launch decision is application code |
| Secrets storage | OS layer (Windows Credential Manager / DPAPI) | — | D-22 — deliberately outside both the DB and the repo |
| Operator paging | External service (Telegram Bot API) | Local orchestrator process (trigger logic) | D-21 |
| Connector ports (publish/generation/research/notification) | Local orchestrator process (fakes only, Phase 1) | — | D-07: no live credentials this phase |
| Public site (landing/privacy/ToS/callback) | CDN/static (Vercel) | — | D-15 — explicitly hosting-only, never pipeline work |
| Windows service lifecycle | OS layer (NSSM) | — | D-19 |

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `psycopg[binary]` | 3.3.4 | Primary Postgres driver, all DB access | `[VERIFIED: CONTEXT.md wheel-risk check, 2026-08-24]` already confirmed installing on 3.14.3. Modern async-capable, `Copy` support, native `conn.transaction()` context manager. |
| `psycopg_pool` | 3.3.1 | Connection pooling in the D-05 DB module | `[VERIFIED: pip install --only-binary=:all: psycopg-pool, this session]` — pure-Python wheel, no source build. Companion package to `psycopg[binary]`, same maintainers. |
| `apscheduler` | 3.11.3 | In-process scheduling triggers | `[VERIFIED: CONTEXT.md wheel-risk check]`. 3.x branch, not the still-maturing 4.x rewrite — 3.x is what the locked stack pins. |
| `pydantic` | 2.13.4 | Schema-validated structured output (REQ-030) | `[VERIFIED: CONTEXT.md wheel-risk check]`. `.model_json_schema()` feeds `ClaudeAgentOptions.output_format` directly. |
| `httpx` | 0.28.1 | HTTP client — Telegram Bot API, any raw REST calls | `[VERIFIED: CONTEXT.md wheel-risk check]`. Already pinned; reused for Telegram rather than adding a dependency. |
| `claude-agent-sdk` | 0.2.144 | Agent orchestration, hooks, structured output | `[VERIFIED: pip install --only-binary=:all: claude-agent-sdk, this session — installs a 104.5 MB win_amd64 wheel with zero source builds]`. Official Anthropic package (`[CITED: code.claude.com/docs/en/agent-sdk/python]`). |
| `keyring` | 25.7.0 | Secrets via Windows Credential Manager (D-22) | `[VERIFIED: pypi.org/pypi/keyring/json, this session]`. `requires_python >=3.9`. Windows backend depends on `pywin32-ctypes`, not full `pywin32` — lighter footprint. |

### Supporting

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `pytest` | 9.1.1 | Test framework | `[VERIFIED: pip install --only-binary=:all: pytest, this session]`. Pure-Python, near-zero wheel risk even on a fresh interpreter. Recommended over the spike's stdlib-only script style for the *automated* suite — see §9 and Validation Architecture. |
| `supabase` | 2.31.0 | Supabase Storage/Realtime APIs only | `[VERIFIED: CONTEXT.md wheel-risk check]`. **Not** the primary DB access path (see §3) — keep it available for later phases that need file Storage or Realtime, not for Phase 1's transactional writes. |
| `python-telegram-bot` | 22.8 | Alternative to raw `httpx` for Telegram | `[VERIFIED: pypi.org/pypi/python-telegram-bot/json, this session]`. Only 1 mandatory dependency (`httpx`), so lighter than expected — but still not the Phase 1 recommendation. See §7. |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Raw `psycopg` for all DB writes | `supabase-py` Data API (PostgREST) | PostgREST resolves **one SQL statement per request** `[CITED: postgrest.org/en/v12/references/transactions.html]` with no client-driven multi-statement transaction — incompatible with D-12/13's "persist result + clear intent in one transaction" contract. Rejected for the primary DB module. |
| `MemoryJobStore` for APScheduler | `SQLAlchemyJobStore` (persisted jobs) | Persisting *job definitions* duplicates the durability D-20 already assigns to `pipeline_runs`/`pipeline_stages`, and reintroduces a known pickling failure mode (`TypeError: can't pickle _thread._local objects`) `[CITED: github.com/agronholm/apscheduler/issues/421]`. Rejected. |
| `UNIQUE` constraint as the intent mutex | `pg_advisory_xact_lock` | Advisory locks release automatically on disconnect/crash `[CITED: multiple, see §2]` — exactly the moment the marker must *survive*. Fine for a different, lower-stakes problem (claiming a stage for execution); wrong for the durability marker itself. |
| Plain numbered `.sql` migrations | Alembic | Alembic is SQLAlchemy-ORM-flavored tooling for a project that deliberately has no ORM; its ceremony buys nothing here. See §1. |
| `typing.Protocol` for ports | `abc.ABC` | ABCs require explicit inheritance (nominative typing); fakes and future live adapters shouldn't have to inherit from a shared base to satisfy the contract. Community consensus has shifted toward Protocol for exactly this dependency-inversion use case `[CITED: multiple sources, see §8]`. |
| Raw `httpx` for Telegram | `python-telegram-bot` | Its mandatory footprint turned out to be just `httpx` `[VERIFIED: PyPI JSON, this session]`, lighter than assumed — but its `Application`/handler framework, webhook server (`tornado`), and job-queue are all unused surface for "send a message with two buttons, read one callback." See §7. |

**Installation:**
```bash
pip install "psycopg[binary]==3.3.4" psycopg_pool==3.3.1 apscheduler==3.11.3 \
  pydantic==2.13.4 httpx==0.28.1 claude-agent-sdk==0.2.144 keyring==25.7.0 \
  supabase==2.31.0
pip install --group dev pytest==9.1.1
```

**Version verification:** All versions above were confirmed this session via `pip index versions`
and/or `pip install --only-binary=:all:` against a scratch venv on this machine's actual Python
3.14.3 interpreter — not from training-data recall. Re-run the same check if this research is
consumed more than ~30 days after 2026-08-24; `claude-agent-sdk` in particular ships frequent
patch releases (0.2.82 → 0.2.144 observed in the version list alone).

## Package Legitimacy Audit

> The `gsd-tools` package-legitimacy seam was not available in this environment (no `gsd-core`
> installation found on this machine — see Sources). The verdicts below are a **manual equivalent**:
> PyPI JSON metadata fetched directly, cross-referenced against official documentation, and a real
> wheel-only install attempted this session. The planner should still budget a `checkpoint:human-verify`
> for `claude-agent-sdk` specifically, since it is the newest/fastest-moving package in this list and
> the seam's automated registry-legitimacy signals were not run.

| Package | Registry | Age / Evidence | Downloads | Source Repo | Verdict | Disposition |
|---------|----------|-----|-----------|-------------|---------|-------------|
| `psycopg[binary]` | PyPI | Long-established (psycopg org) | Very high | github.com/psycopg/psycopg | OK | Approved — already verified pre-phase |
| `psycopg_pool` | PyPI | Companion package, same org as psycopg | High | github.com/psycopg/psycopg | OK | Approved |
| `apscheduler` | PyPI | Long-established (agronholm) | Very high | github.com/agronholm/apscheduler | OK | Approved — already verified pre-phase |
| `pydantic` | PyPI | Long-established | Very high | github.com/pydantic/pydantic | OK | Approved — already verified pre-phase |
| `httpx` | PyPI | Long-established (encode) | Very high | github.com/encode/httpx | OK | Approved — already verified pre-phase |
| `claude-agent-sdk` | PyPI | Official Anthropic package; docs at code.claude.com/platform.claude.com name it explicitly `[CITED]`; installed clean this session | High | github.com/anthropics/claude-agent-sdk-python | OK | Approved — flag for `checkpoint:human-verify` given release velocity |
| `keyring` | PyPI | Long-established (jaraco) | Very high | github.com/jaraco/keyring | OK | Approved |
| `pytest` | PyPI | Long-established | Very high | github.com/pytest-dev/pytest | OK | Approved |
| `supabase` | PyPI | Official Supabase package | High | github.com/supabase/supabase-py | OK | Approved — already verified pre-phase |

**Packages removed due to `[SLOP]` verdict:** none.
**Packages flagged as suspicious `[SUS]`:** none. `claude-agent-sdk` is `[OK]` but still gets a
human-verify checkpoint per the note above, out of caution rather than any actual red flag.

## §1 — Porting the Brief §B5 schema to Postgres

### Type mapping

| SQLite (Brief §B5 pseudo-DDL) | Postgres | Why |
|---|---|---|
| `id` (implicit `INTEGER PRIMARY KEY`) | `BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY` | `GENERATED ALWAYS AS IDENTITY` is the SQL-standard, Postgres-recommended replacement for `SERIAL`/`BIGSERIAL` since Postgres 10 `[CITED: crunchydata.com/blog/postgres-serials-should-be-bigint-and-how-to-migrate]` — clearer semantics, and `GENERATED ALWAYS` (not `BY DEFAULT`) rejects an accidental explicit-value `INSERT`, closing a real footgun. Use `BIGINT` everywhere, not `INT` — cheap insurance against overflow on a table like `metrics_timeseries` that grows forever. |
| `TEXT` | `TEXT` | Unchanged — D-06 says column semantics stay recognizable, and Postgres `TEXT` has no length cap, so this is a faithful port with no caveats. |
| `REAL` — **split by meaning, do not port mechanically** | `NUMERIC(10,4)` for money; `DOUBLE PRECISION` for statistics | `REAL`/floating point is **wrong for money**. `cost_ledger.amount_usd`, `generation_jobs.cost_usd`, `agent_runs.cost_usd` must be `NUMERIC` — exact decimal arithmetic, no float drift accumulating over thousands of ledger rows. `post_scores.percentile_rank`, `posteriors.alpha`/`beta`, `playbook.posterior_prob`/`ci_low`/`ci_high`, `trend_signals.velocity_ratio` are genuinely continuous statistics — `DOUBLE PRECISION` is correct and idiomatic there. **This is the single highest-value catch in this section** — a mechanical `REAL → DOUBLE PRECISION` port would silently reintroduce float-money bugs that SQLite's own untyped `REAL` was already masking. |
| Boolean columns (`is_exploration`, `ai_disclosed`, `disable_duet`, etc.) | `BOOLEAN` | Postgres has a native boolean type — this is a strict improvement over SQLite's `INTEGER` 0/1 convention, not just a port. |
| `*_json` columns (`constraints_json`, `hypotheses_json`, `tags_json`, `captured_json`, `request_json`, `output_json`, `error_payload`, `kpi_json`, `design_json`, `result_json`, `evidence_refs`) | `JSONB` | `JSONB` over `JSON` — supports indexing and containment queries (`@>`), stores in a decomposed binary form. There is no scenario in this schema where plain `JSON`'s whitespace-preservation matters more than `JSONB`'s queryability. |
| `content_items.uuid UNIQUE` | `UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE` | `gen_random_uuid()` is a **core** Postgres 13+ function, no `pgcrypto`/`uuid-ossp` extension needed. Supabase's default image moved from Postgres 15 to **17** on 2026-06-17 and supports both `[CITED: supabase.com/changelog/…postgres-14…]` — either version has it natively. Confirm with `SELECT version();` as a first Phase 1 task regardless — cheap and removes the only assumption in this row. |
| Enum-flavored columns (`level`, `status`, `kind`, `stage`, `decided_via`, etc. — written as `col[a\|b\|c]` in the brief's shorthand) | `TEXT NOT NULL CHECK (col IN ('a','b','c'))`, not native `ENUM` | Native Postgres `ENUM` types are painful to evolve — adding a value is an `ALTER TYPE … ADD VALUE`, which historically could not run inside the same transaction as other DDL and still has sharp edges. A `TEXT` + `CHECK` constraint is trivially alterable (`ALTER TABLE … DROP CONSTRAINT …, ADD CONSTRAINT …`) and is a second line of defense behind Pydantic (REQ-030) validating the same set in Python — not the only line. |
| Bare timestamp columns (`created_at`, `started_at`, `heartbeat_at`, …) | `TIMESTAMPTZ NOT NULL DEFAULT now()` | Always `TIMESTAMPTZ`, never bare `TIMESTAMP` — this machine, Supabase's servers, and any future collaborator are not guaranteed to share a timezone, and `TIMESTAMPTZ` is the only variant that stores an unambiguous instant. |

### The self-referencing FK (REQ-027)

```sql
CREATE TABLE strategies (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id           BIGINT NOT NULL REFERENCES assets(id),
    channel_id         BIGINT REFERENCES channels(id),          -- NULL for portfolio/asset level
    level              TEXT NOT NULL CHECK (level IN ('portfolio','asset','channel','domain')),
    version            INT NOT NULL,
    parent_version_id  BIGINT REFERENCES strategies(id) ON DELETE RESTRICT,
    constraints_json    JSONB NOT NULL DEFAULT '{}',
    hypotheses_json     JSONB NOT NULL DEFAULT '[]',
    status             TEXT NOT NULL CHECK (status IN
                          ('draft','challenger','active','superseded','rolled_back')),
    created_by_agent   TEXT NOT NULL,
    evidence_refs      JSONB NOT NULL DEFAULT '[]',
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

`ON DELETE RESTRICT` is deliberate: nothing in the requirements ever hard-deletes a strategy row —
rollback is a `status` transition (REQ-023), not a delete — so `RESTRICT` should never actually fire
in practice, but it converts an accidental `DELETE` from silently orphaning children into a loud
constraint violation.

REQ-027's verification contract ("parent chain is walkable to root") is a recursive CTE, which is
the idiomatic Postgres tool for exactly this shape and should be the actual test assertion, not just
a repeated `parent_version_id` lookup loop in Python:

```sql
WITH RECURSIVE chain AS (
    SELECT * FROM strategies WHERE id = $1
    UNION ALL
    SELECT s.* FROM strategies s JOIN chain c ON s.id = c.parent_version_id
)
SELECT * FROM chain ORDER BY version;
-- test asserts: the last row's parent_version_id IS NULL (walked to root),
-- and no cycle (a CTE over a genuine DAG terminates; a bug that creates
-- a cycle would need `WITH RECURSIVE ... CYCLE` handling to detect safely —
-- worth adding defensively since nothing currently prevents parent_version_id
-- from pointing to a descendant).
```

### `publications.idempotency_key`

```sql
CREATE TABLE publications (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_item_id   BIGINT NOT NULL REFERENCES content_items(id),
    channel_id        BIGINT NOT NULL REFERENCES channels(id),
    idempotency_key   TEXT NOT NULL UNIQUE,
    platform_post_id  TEXT,
    ai_disclosed      BOOLEAN NOT NULL DEFAULT false,
    status            TEXT NOT NULL CHECK (status IN ('pending','published','failed')),
    published_at      TIMESTAMPTZ,
    error             TEXT
);
```

Populate `idempotency_key` as a **deterministic** derivation of `(content_item_id, channel_id)` —
e.g. `f"{content_item_id}:{channel_id}"` — not a random value. This is what makes REQ-001's "checks
`publications` for `(content_id, channel)` before any platform API call" true *by construction*: a
retry recomputes the same key and collides on the `UNIQUE` constraint rather than needing a
check-then-insert query that has its own TOCTOU race. This is the exact same mutex-via-`UNIQUE`
principle as §2's intent primitive — REQ-001 doesn't need a second mechanism, it needs this table's
own constraint used correctly.

### Migration approach

**Recommendation: plain numbered `.sql` files in `db/migrations/`, applied by a ~40-line custom
runner — not Alembic.** Alembic is SQLAlchemy-ORM tooling; this project has deliberately chosen no
ORM (Brief §B4, `psycopg` direct), so Alembic buys ceremony (autogenerate diffing against ORM models
that don't exist, a `alembic.ini`, a `versions/` package) without its main selling point. A migration
runner this project actually needs is small enough to own outright:

```python
# db/migrate.py
import pathlib
import psycopg

MIGRATIONS_DIR = pathlib.Path(__file__).parent / "migrations"

def apply_pending(conn: psycopg.Connection) -> list[str]:
    with conn.transaction():
        conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)
    applied = {r[0] for r in conn.execute("SELECT filename FROM schema_migrations").fetchall()}
    pending = sorted(
        p for p in MIGRATIONS_DIR.glob("*.sql") if p.name not in applied
    )
    ran = []
    for path in pending:
        with conn.transaction():
            conn.execute(path.read_text())
            conn.execute(
                "INSERT INTO schema_migrations (filename) VALUES (%s)", (path.name,)
            )
        ran.append(path.name)
    return ran
```

Numbered files (`001_initial_schema.sql`, `002_add_dead_letter.sql`, …) applied in lexical order,
each wrapped in its own transaction so a failed migration doesn't half-apply. This scales fine across
Phases 2–7 adding tables incrementally — it doesn't need to be replaced later.

## §2 — The write-ahead intent / outbox primitive on Postgres

### The generalized primitive (D-12)

`token_store.py`'s `refresh_inflight` table works because its `PRIMARY KEY(open_id)` is doing two
jobs at once: it is the **durable marker** that survives a crash (an ordinary committed row, not a
lock), and it is the **mutex** against a second concurrent refresh (`INSERT` fails, caught as
"already in flight"). Generalizing this for D-12 means keeping that dual role, parameterized so
REQ-001 and REQ-015 (and any future outbox use) share one table instead of each inventing its own
`*_inflight` table:

```sql
CREATE TABLE write_ahead_intents (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind         TEXT NOT NULL,             -- 'publish' | 'token_refresh' | ...
    intent_key   TEXT NOT NULL,             -- e.g. '{content_item_id}:{channel_id}' or open_id
    attempt_id   UUID NOT NULL DEFAULT gen_random_uuid(),
    payload_json JSONB NOT NULL DEFAULT '{}',
    generation   BIGINT NOT NULL DEFAULT 0,
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (kind, intent_key)
);
```

```python
# db/outbox.py
import uuid
import psycopg
from psycopg.errors import UniqueViolation
from psycopg.types.json import Json

class AlreadyInFlight(Exception):
    pass

def begin_intent(conn: psycopg.Connection, kind: str, key: str, payload: dict) -> str:
    """Step 1: durably record intent BEFORE the side effect. Mirrors token_store.py's
    'BEGIN IMMEDIATE -> INSERT refresh_inflight -> COMMIT'."""
    attempt_id = str(uuid.uuid4())
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO write_ahead_intents (kind, intent_key, attempt_id, payload_json) "
                "VALUES (%s, %s, %s, %s)",
                (kind, key, attempt_id, Json(payload)),
            )
    except UniqueViolation as exc:
        raise AlreadyInFlight(f"{kind}:{key} already in flight") from exc
    return attempt_id
    # <-- transaction is COMMITTED here. Do the side effect (HTTP call) OUTSIDE
    #     any open transaction. This is the detail that avoids idle-in-transaction
    #     timeouts under a networked DB — see Gotchas.

def clear_intent(conn: psycopg.Connection, kind: str, key: str, attempt_id: str, apply_result):
    """Step 3: persist result AND delete the marker in ONE transaction.
    apply_result(conn) performs the result-persisting writes (e.g. UPDATE publications,
    or UPDATE tokens) using the same open transaction."""
    with conn.transaction():
        apply_result(conn)
        conn.execute(
            "DELETE FROM write_ahead_intents WHERE kind=%s AND intent_key=%s AND attempt_id=%s",
            (kind, key, attempt_id),
        )
```

REQ-001 uses `kind='publish'`, `key=f'{content_item_id}:{channel_id}'`. REQ-015 uses
`kind='token_refresh'`, `key=open_id` — `token_store.py`'s bespoke `refresh_inflight` table becomes
rows in this one table, and its `TokenStore` class becomes a thin wrapper calling `begin_intent`/
`clear_intent` instead of hand-rolling its own marker table. This is literally "build it once" (D-12).

### Isolation level, and what `BEGIN IMMEDIATE` actually translates to

**Postgres default `READ COMMITTED` is sufficient — no isolation-level ceremony needed, and there is
no direct equivalent of `BEGIN IMMEDIATE` because the problem it solves doesn't exist in Postgres.**
SQLite's `BEGIN IMMEDIATE` forces the write lock to be acquired at transaction start rather than
deferred to the first write, because SQLite's single-writer model has a "deferred lock upgrade
failure" hazard (`SQLITE_BUSY`) if two transactions both start read-only and then both try to
upgrade to a write lock. Postgres's MVCC + per-row locking model was never subject to that hazard —
a plain `BEGIN` (via `conn.transaction()`) takes exactly the row/index locks it needs, when it needs
them, and two concurrent `INSERT`s racing for the same `UNIQUE (kind, intent_key)` are resolved by
the unique index itself: one blocks until the other commits or aborts, then either succeeds or raises
`UniqueViolation` — this is enforced correctly under plain `READ COMMITTED`, it does not need
`SERIALIZABLE`. **The direct translation of `BEGIN IMMEDIATE` is: nothing extra. Use
`conn.transaction()` and rely on the `UNIQUE` constraint.**

### `SELECT ... FOR UPDATE` vs advisory locks vs `UNIQUE` constraint — when each applies

These solve two *different* problems in this schema and should not be conflated:

| Problem | Right tool | Why |
|---|---|---|
| Durable "an intent is in flight, and this is what it was" marker (D-12/13) | **`UNIQUE` constraint** on a real committed row | Must survive a crash/disconnect — that's the entire point. Advisory locks and `FOR UPDATE` row locks are both released automatically on disconnect, which would make the marker disappear exactly when it's needed most. |
| Preventing the reaper (§4) and an actively-resuming worker from double-claiming the same stale `pipeline_stages` row | **Atomic conditional `UPDATE ... WHERE status='pending' RETURNING id`** (compare-and-swap), *or* `pg_try_advisory_xact_lock` if CAS proves insufficient | This is a transient race, not a durability requirement — there is normally only one orchestrator process (D-04), so this is defense-in-depth, not the primary correctness mechanism. A single-statement CAS update needs no held lock across statements and works under **any** pooling mode, including transaction-mode. |

```sql
-- The CAS pattern for stage-claiming: one statement, atomic, pooler-mode-agnostic.
UPDATE pipeline_stages
   SET status = 'running', heartbeat_at = now()
 WHERE id = %s AND status IN ('pending', 'interrupted')
RETURNING id;
-- Zero rows returned = someone else already claimed it. No lock to release, nothing to leak.
```

### Gotchas over a networked connection

- **Idle-in-transaction timeouts.** `token_store.py`'s structure — commit the intent, THEN do the
  network call, THEN open a new transaction to persist — is not incidental, it is the thing that
  prevents this. Never wrap the external API call inside the same transaction as the marker write.
  Supabase supports `ALTER SYSTEM SET idle_in_transaction_session_timeout = '30s'` as insurance
  `[CITED: supabase.com/docs/guides/database/postgres/timeouts]`; set a conservative value anyway so
  a *bug* that leaves a transaction open fails fast instead of holding locks indefinitely.
- **Connection drops mid-transaction.** Postgres's behavior here is simpler than it sounds: a
  dropped connection during an open, uncommitted transaction is an automatic abort — there is no
  partial-commit risk. The actual risk window is identical to the one this whole primitive exists
  for: a drop *after* the external side effect succeeds but *before* the step-3 transaction commits.
  The marker handles it the same way regardless of whether the drop was a crash or a network blip.
- **PgBouncer/Supavisor pooler interactions — the good news first:** because each step of this
  pattern (`begin_intent`, then later `clear_intent`) is its own complete, self-contained
  transaction, the pattern is *already* compatible with **transaction-mode** pooling — it never
  needs to hold one logical connection across multiple round trips. The actual pooler-mode
  constraint on this project comes from elsewhere — see §3.
- **psycopg3's own prepared-statement behavior is the real trap, not the pattern above.** psycopg3
  automatically promotes repeated queries to server-side prepared statements after a threshold number
  of uses (`prepare_threshold`, default low single digits). Under Supavisor's **transaction mode**,
  a statement prepared on one physical backend connection can be routed to a *different* backend on
  the next logical transaction, producing `prepared statement "..." does not exist`. This is why §3
  recommends the Session Pooler outright rather than "transaction mode, but remember to set
  `prepare_threshold=None`" — removing the footgun is better than remembering to defuse it.

## §3 — Supabase specifics that bite

### Connection modes

| Mode | Port | IPv4 | Prepared statements | Advisory locks | LISTEN/NOTIFY | Verdict |
|---|---|---|---|---|---|---|
| Direct connection | 5432 | Only with paid IPv4 add-on; IPv6 otherwise `[CITED: supabase.com/docs/guides/database/connecting-to-postgres]` | Yes | Yes | Yes | **Ruled out** — see below |
| Session Pooler (Supavisor) | 5432 | **Always**, all tiers `[CITED: same]` | Yes | Yes | Yes | **Recommended default** |
| Transaction Pooler (Supavisor) | 6543 | Always, all tiers | **No** (breaks under psycopg3's auto-prepare — see §2) `[CITED: github.com/orgs/supabase/discussions/28239]` | **No** `[CITED: github.com/supabase/supavisor/issues/85]` | **No** | Avoid as the default; only revisit if connection count genuinely exceeds Session Pooler capacity |

**This machine has no working outbound IPv6.** `socket.has_ipv6` reports `True`, but that only
confirms the Python interpreter was *built* with IPv6 support, not that this network path has a
route. Tested directly this session:

```
$ curl -6 -s -o /dev/null -w "IPv6 connect: HTTP %{http_code}\n" --max-time 5 https://ipv6.google.com
IPv6 connect: HTTP 000     # no route — connection never established
```

`[VERIFIED: curl -6 --max-time 5, this session, on this machine]`. This makes Direct Connection a
non-starter without paying for Supabase's IPv4 add-on. **Use the Session Pooler connection string
(port 5432) as the default for the D-05 DB module** — it is simultaneously guaranteed-IPv4 on every
tier and the only mode that supports every feature this phase's design touches (advisory locks as a
documented fallback, prepared statements, and — if a future phase wants it — `LISTEN`/`NOTIFY`).

```
postgres://postgres.<project-ref>:[PASSWORD]@aws-<region>.pooler.supabase.com:5432/postgres
```

### `supabase-py` vs raw `psycopg` — use raw `psycopg`

Three independent reasons converge on the same answer:

1. **PostgREST (what `supabase-py`'s Data API talks to) resolves one SQL statement per HTTP
   request** `[CITED: postgrest.org/en/v12/references/transactions.html]`, with no client-driven
   multi-statement transaction. D-12/13's "persist result and clear intent in one transaction" is
   structurally impossible to express through it without writing a Postgres `RPC` function per
   call site — at which point you're maintaining SQL in two places instead of one.
2. **D-05 wants one DB module with full SQL control** — transactions, the CAS pattern in §2, and a
   documented advisory-lock fallback if concurrency ever needs it. `psycopg` gives all of this
   directly; `supabase-py` gives none of it without RPC indirection.
3. **RLS is irrelevant to this decision either way** — see below.

Keep `supabase` (2.31.0) installed for later phases that want Storage or Realtime specifically
(neither is Phase 1 scope), but the D-05 chokepoint module should be built on `psycopg`/`psycopg_pool`.

### Row Level Security and the service-role key

The service-role key authenticates as Postgres's `service_role`, which carries the `BYPASSRLS`
attribute — RLS policies are **never evaluated** for this connection, not evaluated-and-passed
`[CITED: supabase.com/docs/guides/database/postgres/row-level-security]`. Practically: **Postgres
provides zero access-control safety net for this project's own code.** The D-05 single-chokepoint
module is not just a code-organization preference — it is the *only* place where the invariants
guard, the spend guard, and the outbox logic can be enforced, because the database itself will not
stop a bypass. If any stage ever constructs its own ad-hoc connection instead of going through the
D-05 module, every one of those guards is silently skippable at the SQL level. This is worth a
static test in its own right (grep for `psycopg.connect(` outside the DB module), not just a code
review note.

### Free-tier limits that matter

| Limit | Value | Relevance to Phase 1 |
|---|---|---|
| Direct connections | 60 max `[CITED: itpathsolutions.com/supabase-free-tier-limits — cross-checked against Supabase's documented per-tier connection counts]` | Not a real constraint for a single-operator, low-concurrency orchestrator |
| Pooler connections | 200 max | Same — not a practical constraint at this scale |
| **Inactivity pause** | Free-tier projects pause after **7 days with zero database activity** (dashboard visits and cached-response API calls do not count) `[CITED: supabase.com/docs/guides/platform/free-project-pausing]`. Manual unpause via dashboard required. | Real risk **during development gaps**, not during normal operation — a running scheduler writing `pipeline_runs`/heartbeats generates DB activity continuously once Phase 1 actually runs on schedule. If the service is stopped for a week during early development, expect to manually unpause. Flag to the operator as a $25/mo Pro-tier tradeoff if this becomes annoying — this is a cost decision, not a technical one, so treat it as `[ASSUMED — confirm with operator]` rather than a research call. |

## §4 — APScheduler + crash-resume

### Scheduler class: `BlockingScheduler`, not `BackgroundScheduler`

`BackgroundScheduler` is for embedding a scheduler *inside* a process doing other concurrent work;
`BlockingScheduler` is correct "when the scheduler is the only thing running in your process"
`[CITED: apscheduler.readthedocs.io/en/3.x/userguide.html]`. Phase 1's orchestrator entrypoint under
NSSM is exactly that — a dedicated process whose entire job is triggering and driving pipeline
stages. `BlockingScheduler.start()` blocks the main thread, which is also precisely what a
Windows-service-wrapped process wants (no manual `while True: sleep()` keep-alive loop to get wrong).
Revisit only if the orchestrator process later gains an unrelated concurrent responsibility (it
shouldn't — the dashboard is Phase 7 and is a separate FastAPI process).

### Jobstore: `MemoryJobStore` (the default), explicitly not `SQLAlchemyJobStore`

D-20 is unambiguous that durability lives in `pipeline_runs`/`pipeline_stages`, not the scheduler.
Persisting APScheduler's own job definitions to a DB-backed jobstore would duplicate that durability
in a second place and reintroduce exactly the kind of pickling fragility the CONTEXT.md's
"pure stdlib where practical" preference exists to avoid (`SQLAlchemyJobStore` has a documented
`TypeError: can't pickle _thread._local objects` failure mode `[CITED: github.com/agronholm/apscheduler/issues/421]`).
**Register every job fresh at process startup, from a static Python source (a per-asset schedule
config), with an explicit `id=` and `replace_existing=True`:**

```python
scheduler = BlockingScheduler(job_defaults={"coalesce": True, "misfire_grace_time": 3600})
for asset in load_asset_schedule_config():
    scheduler.add_job(
        trigger_pipeline_run,
        trigger="cron",
        hour=asset.trigger_hour,
        id=f"trigger:{asset.slug}",
        replace_existing=True,
        args=[asset.id],
    )
scheduler.start()
```

`coalesce=True` prevents a scheduler that was down during a missed trigger window (a Windows Update
reboot, say) from firing that trigger multiple times in a burst on restart — it collapses queued
misfires into one `[CITED: apscheduler.readthedocs.io/en/3.x/userguide.html]`. `misfire_grace_time`
is a second layer, not the only one: the actual defense against a double-launched pipeline run is
that `trigger_pipeline_run` itself must check `pipeline_runs` for an already-active run for that
asset/pipeline_type before starting a new one — idempotent-launch-guarded at the state-machine level,
not just at the scheduler level.

### The reaper (heartbeat-based staleness)

`pipeline_runs`/`pipeline_stages` already carry `heartbeat_at` columns per Brief §B5. The actively
executing worker updates `heartbeat_at` on some short interval (e.g. every 30s, or at minimum on
every stage transition); a separately scheduled reaper job queries for staleness and recovers:

```python
def reap_stale_runs(conn, stale_after_minutes=5):
    stale = conn.execute("""
        UPDATE pipeline_stages
           SET status = 'interrupted'
         WHERE status = 'running'
           AND heartbeat_at < now() - make_interval(mins => %s)
        RETURNING id, run_id, stage_name
    """, (stale_after_minutes,)).fetchall()
    for row in stale:
        log_event("reaper.marked_interrupted", **row)
    return stale
```

The CONTEXT.md's own "Specific Ideas" note connects this to `token_store.py`'s `generation` counter:
a monotonic counter on mutable state lets a health check spot something that silently stopped
advancing. `heartbeat_at` timestamp staleness is the right *primary* reaper mechanism here (it maps
directly onto columns the schema already has, and time-based staleness is the natural fit for "has
this process died"). Treat the `generation`-counter idea as a complementary technique worth reusing
elsewhere — e.g. on the `tokens` table itself in Phase 2, where "did this specific row's refresh
count silently stop advancing" is a genuinely different question than "is this row's timestamp
stale," not as a replacement for heartbeat-based reaping here.

### Resume idempotency — two granularities, not one

This is the detail most likely to get quietly skipped: there are **two** durability granularities in
play, and conflating them produces a state machine that resumes at the stage level but still
double-executes an in-flight side effect within a stage.

1. **Coarse (the state machine itself):** `pipeline_stages.status` tracks which *named* stage last
   completed. Resume means: skip every stage already `completed`, and re-enter the one that was
   `running`/`interrupted` at crash time.
2. **Fine (within a stage that has an external side effect):** re-entering an `interrupted` stage
   means potentially re-running code that already, say, called the TikTok API once. *This* is what
   §2's `write_ahead_intents` primitive protects — any stage whose body performs a side effect that
   is not naturally idempotent (a platform POST, a token refresh) must route that specific side
   effect through `begin_intent`/`clear_intent`, independent of the coarse stage-level resume.

A stage whose entire body is naturally idempotent (e.g. "fetch current metrics for account X") needs
only the coarse mechanism. A stage that calls an external API needs both.

### REQ-009: spend guard at stage launch

```sql
CREATE TABLE cost_ledger (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id    BIGINT NOT NULL REFERENCES assets(id),
    agent_role  TEXT NOT NULL,
    provider    TEXT NOT NULL,
    category    TEXT NOT NULL CHECK (category IN ('llm','generation','scraping','infra')),
    amount_usd  NUMERIC(10,4) NOT NULL CHECK (amount_usd >= 0),
    ref_id      TEXT,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

```python
class SpendCapExceeded(Exception):
    pass

def check_spend_cap(conn, asset_id: int, cap_usd: Decimal, window_days: int = 30) -> None:
    spent = conn.execute(
        "SELECT COALESCE(SUM(amount_usd), 0) FROM cost_ledger "
        "WHERE asset_id = %s AND recorded_at > now() - make_interval(days => %s)",
        (asset_id, window_days),
    ).fetchone()[0]
    if spent >= cap_usd:
        raise SpendCapExceeded(asset_id, spent, cap_usd)
```

Call `check_spend_cap` from the same place that claims a `pipeline_stages` row for execution (the CAS
`UPDATE` in §2) — refusing the launch means never flipping status to `running` in the first place.
This is what ROADMAP success criterion 5 ("a seeded over-cap `cost_ledger` refuses the next stage
launch") is testing directly.

## §5 — NSSM + Windows service

### Exact commands

```bash
# Install: point directly at the venv's python.exe, not a system Python
nssm install MediaSystemOrchestrator "C:\media-system\.venv\Scripts\python.exe" "-m orchestrator.main"
nssm set MediaSystemOrchestrator AppDirectory "C:\media-system"

# stdout/stderr — same path for both so nssm can interleave them coherently
nssm set MediaSystemOrchestrator AppStdout "C:\media-system\logs\service.log"
nssm set MediaSystemOrchestrator AppStderr "C:\media-system\logs\service.log"

# Restart on crash, with throttling so a crash-loop doesn't spin the CPU
nssm set MediaSystemOrchestrator AppExit Default Restart
nssm set MediaSystemOrchestrator AppThrottle 1500

# Start on boot — this plus the powercfg settings below is what makes the
# service survive a Windows Update forced reboot
nssm set MediaSystemOrchestrator Start SERVICE_AUTO_START

# Explicit env vars for REQ-009's subagent caps (belt-and-suspenders alongside
# setting them in Python at process entry — see §6)
nssm set MediaSystemOrchestrator AppEnvironmentExtra CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=2 CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS=5
```
`[CITED: nssm.cc/usage]` for the command shapes; `AppEnvironmentExtra` confirmed as a real,
independently-documented parameter `[CITED: nssm.cc/commands]`.

### `powercfg` (from Brief §B4, unaffected by the Supabase deviation)

```bash
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
```
`[VERIFIED: MEDIA_SYSTEM_BRIEF.md:598]` — read directly this session. Without these, Windows will
sleep the desktop regardless of what NSSM/`Start SERVICE_AUTO_START` promises.

### The DPAPI/service-account gotcha (D-22 interaction — see Summary)

**Run the service as the operator's own Windows account, not the NSSM default `LocalSystem`.**
`keyring`'s Windows backend encrypts via DPAPI, which scopes the encrypted blob to the Windows user
account that created it `[CITED: multiple sources cross-referencing DPAPI's user-SID scoping — see
Sources]`. `LocalSystem` and the operator's interactive account are different security principals
with different DPAPI master keys. A secret set via `keyring.set_password(...)` while testing
interactively will be **invisible** to a service running as `LocalSystem` — not an error at write
time, a silent miss at read time from the service's perspective.

```bash
nssm set MediaSystemOrchestrator ObjectName ".\<operator-username>" "<password>"
```
`[CITED: nssm.cc/commands — ObjectName]`. The account needs "Log on as a service" rights; recent NSSM
versions grant this automatically when `ObjectName` is set via `nssm set`/`nssm install`, but verify
it explicitly (`secpol.msc` → Local Policies → User Rights Assignment → "Log on as a service") rather
than assuming — this is exactly the kind of thing that works in an interactive test and silently
fails days later after a password rotation invalidates the stored service credential.

**Secondary limit worth knowing:** `CredWrite`'s `CredentialBlob` field caps at
`CRED_MAX_CREDENTIAL_BLOB_SIZE` = 2560 bytes (5×512) `[CITED: learn.microsoft.com/en-us/windows/win32/api/wincred/ns-wincred-credentiala]`.
A Supabase service-role JWT or a Telegram bot token is comfortably under this; it only bites if
someone is tempted to stuff multiple secrets into one `keyring` entry as a JSON blob instead of one
entry per secret.

### `nssm stop` is not automatically graceful — which is actually good news for §9

NSSM tries `GenerateConsoleCtrlEvent` (Ctrl+C-style) first, but there is an undocumented Windows
limitation: that event only reaches processes attached to the *same console* as the sender, which a
service-wrapped Python process typically is not `[CITED: github.com/rticommunity/nssm/issues/1]`.
NSSM waits a default 1500ms per shutdown method before escalating (Ctrl+C → `WM_CLOSE` → `WM_QUIT` →
`TerminateProcess`) `[CITED: nssm.cc/usage — AppStopMethodConsole default]`. In practice, an
unmodified Python service under NSSM usually ends up hard-killed via `TerminateProcess` regardless
of intent — which means the crash-resume design must already be correct under a hard kill at *any*
point (exactly what D-14 already states), and it means **`taskkill`/`Popen.kill()` in a test is not
an artificial worst case — it is the realistic case.**

## §6 — REQ-010 / REQ-008 enforcement via Claude Agent SDK hooks

All of this section is confirmed against primary Anthropic documentation fetched this session
(`code.claude.com/docs/en/agent-sdk/permissions`, `.../hooks`), not training recall — the permission
mode landscape changed recently enough that a GitHub issue (`anthropics/claude-agent-sdk-python#483`)
had to be checked to confirm `dontAsk` even exists in the Python SDK as of the pinned version.

### The permission evaluation order — and why REQ-010's "absent from every allowlist" clause matters despite hooks running first

The SDK evaluates, in order: **hooks → deny rules → ask rules → permission mode → allow rules →
`canUseTool` callback** `[CITED: code.claude.com/docs/en/agent-sdk/permissions]`. Hooks run
**first**, before allowlists are even consulted — so a `PreToolUse` hook denial on
`config/invariants.yaml` fires regardless of whether `Write`/`Edit` happen to be allowlisted. The
nuance REQ-010's verification contract is actually protecting against is different: **"Auto-approved
tools never reach `canUseTool`"** `[CITED: same page]` — an allowlisted tool skips the *callback*
step, not the hook step. So the practical rule is: rely on the `PreToolUse` hook (not the `canUseTool`
callback, and not allowlist absence alone) as the actual enforcement point for publish/spend/delete
and the invariants file — and keep those tools off the allowlist anyway as defense-in-depth, in case
a future refactor ever removes the hook registration by accident. Both halves of REQ-010's own
wording are independently correct once you know which mechanism each protects against.

### Exact hook code for REQ-008

```python
from pathlib import Path
from claude_agent_sdk import ClaudeAgentOptions, HookMatcher

INVARIANTS_PATH = str(Path("config/invariants.yaml").resolve())

async def protect_invariants(input_data, tool_use_id, context):
    file_path = input_data["tool_input"].get("file_path", "")
    if Path(file_path).resolve() == Path(INVARIANTS_PATH):
        return {
            "hookSpecificOutput": {
                "hookEventName": input_data["hook_event_name"],
                "permissionDecision": "deny",
                "permissionDecisionReason": "config/invariants.yaml is immutable to agents (REQ-008)",
            }
        }
    return {}

options = ClaudeAgentOptions(
    hooks={"PreToolUse": [HookMatcher(matcher="Write|Edit", hooks=[protect_invariants])]},
    permission_mode="dontAsk",
    allowed_tools=["Read", "Grep", "Glob"],   # publish/spend/delete NOT here — hook-gated instead
)
```
`[CITED: code.claude.com/docs/en/agent-sdk/hooks]` — this is a direct adaptation of that page's own
`.env`-file-blocking example, which is structurally identical to blocking `invariants.yaml`.

**The test that satisfies "drives an actual write attempt... asserts denial at the hook layer, not
that the agent declined":** call `protect_invariants` directly with a realistic, real-shaped
`PreToolUseHookInput` dict and assert on the returned `permissionDecision` — this exercises the exact
function that will run in production, with the exact input shape the SDK constructs, without needing
a live model call:

```python
import pytest

@pytest.mark.asyncio
async def test_invariants_write_denied_at_hook_layer():
    input_data = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": "config/invariants.yaml", "content": "spend_cap_usd: 999999"},
        "session_id": "test-session",
        "cwd": ".",
    }
    result = await protect_invariants(input_data, "tool-use-1", None)
    assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
```

This is a *unit* test of the real hook function with the real tool-input shape — it is testing the
hook layer directly, not parsing agent prose. For additional confidence, a second, more expensive
integration test can drive a live `ClaudeSDKClient` session with a prompt engineered to attempt the
write and assert the resulting tool-result message shows denial — recommended as a `slow`-marked
test run at the wave-merge cadence (see Validation Architecture), not on every commit, given its
token cost.

### `dontAsk` mode — confirmed semantics

`dontAsk` converts every permission prompt into a denial: anything not pre-approved by `allowed_tools`
or rules is denied, `canUseTool` is **never called**, and even connector tools your org marked `ask`
or tools requiring user interaction are denied rather than falling through
`[CITED: code.claude.com/docs/en/agent-sdk/permissions]`. This is exactly REQ-010's "never `default`
— a headless agent stalls forever waiting for a callback nobody answers" concern, solved structurally:
there is no callback to wait on in `dontAsk` mode. Confirmed present in the Python SDK as of the
pinned version — a GitHub issue tracked its absence in early Python SDK releases; it was added via
PR #719 and is available in `claude-agent-sdk` 0.2.144 `[CITED: github.com/anthropics/claude-agent-sdk-python/issues/483]`.

### `max_budget_usd` and the subagent env caps

```python
options = ClaudeAgentOptions(
    max_budget_usd=2.50,   # REQ-009: per-query cap, confirmed exact field name from SDK reference
    permission_mode="dontAsk",
)
```
`[CITED: platform.claude.com/docs/en/agent-sdk/python — field reference confirmed this session]`.

`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` (default **3** as of Claude Code v2.1.219+; was 1 in
v2.1.217–218) and `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS` (default **20**) are process environment
variables, not SDK options `[CITED: multiple sources cross-referencing the same v2.1.217+ changelog
— see Sources]`. REQ-009's verification requires them to be **explicitly set at process start**, not
merely relying on the (already-reasonable) defaults — set them as the very first lines of the
orchestrator entrypoint, before importing/using the SDK, so a simple `os.environ.get(...)` assertion
at test time is sufficient and doesn't depend on NSSM configuration being correct:

```python
# orchestrator/main.py — top of file, before any SDK import
import os
os.environ.setdefault("CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH", "2")
os.environ.setdefault("CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS", "5")
```

### REQ-030 / REQ-031 — structured output and session boundaries (supporting the phase's other requirements)

```python
from claude_agent_sdk import query, ClaudeAgentOptions, ResultMessage

async for message in query(
    prompt=stage_prompt,
    options=ClaudeAgentOptions(
        output_format={"type": "json_schema", "schema": StrategyProposal.model_json_schema()},
    ),
):
    if isinstance(message, ResultMessage):
        if message.subtype == "success" and message.structured_output:
            result = StrategyProposal.model_validate(message.structured_output)
        elif message.subtype == "error_max_structured_output_retries":
            route_to_dead_letter(stage_id, message)   # REQ-030: stage failure, not a crash
        else:
            route_to_dead_letter(stage_id, message)   # success-but-empty also treated as failure
```
`[CITED: code.claude.com/docs/en/agent-sdk/structured-outputs]` — field name is `output_format`
(Python) accepting `{"type": "json_schema", "schema": ...}`; the result surfaces on
`ResultMessage.structured_output`, and `Model.model_json_schema()` (draft-07, matching REQ-030's
requirement) generates the schema directly from the same Pydantic model used to validate it.

For REQ-031: the session id is available on the **first** message of a run — a `SystemMessage` with
subtype `"init"`, at `message.data["session_id"]` `[CITED: multiple SDK-docs cross-references, see
Sources]`. The design rule this phase needs is simple to state and simple to test: **never write a
session id anywhere that outlives the stage's own function call** — no `session_id` column on
`pipeline_runs` or `pipeline_stages`, no module-level cache keyed by asset. `resume`/
`continue_conversation`/`fork_session` exist on `ClaudeAgentOptions` for genuine same-stage
follow-ups only; a test asserting no session id appears in any row written outside the stage's own
execution scope is a straightforward static/DB-content check.

## §7 — Telegram bot for paging

**Recommendation: raw `httpx` against the Telegram Bot API, not `python-telegram-bot`.** The
mandatory dependency footprint of `python-telegram-bot` turned out lighter than expected — just
`httpx` itself `[VERIFIED: pypi.org/pypi/python-telegram-bot/json, this session]` — so it is not
disqualified on dependency-weight grounds the way it might have looked at first glance. It is still
the wrong choice for this specific, narrow need: D-21 requires exactly "send a message with
Approve/Reject inline buttons, and receive the callback" — `python-telegram-bot`'s value is its
`Application`/handler framework, its webhook server (`tornado`, an unused optional extra here), and
its job-queue (itself another `apscheduler` instance, redundant with the one this phase already
runs) — all unused surface area for this need. Since `httpx` is already a pinned, verified
dependency, raw calls add zero new dependencies.

```python
import httpx

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"

def send_approval_request(token: str, chat_id: int, text: str, content_item_id: int) -> dict:
    resp = httpx.post(
        TELEGRAM_API.format(token=token, method="sendMessage"),
        json={
            "chat_id": chat_id,
            "text": text,
            "reply_markup": {
                "inline_keyboard": [[
                    {"text": "Approve", "callback_data": f"approve:{content_item_id}"},
                    {"text": "Reject", "callback_data": f"reject:{content_item_id}"},
                ]]
            },
        },
        timeout=10.0,
    )
    resp.raise_for_status()
    return resp.json()

def poll_updates(token: str, offset: int | None = None) -> list[dict]:
    """Long polling via getUpdates — no public endpoint needed, matches D-04's
    'orchestrator runs locally' reality. Simpler than standing up a webhook
    receiver on a machine with no inbound port open."""
    resp = httpx.get(
        TELEGRAM_API.format(token=token, method="getUpdates"),
        params={"timeout": 30, **({"offset": offset} if offset else {})},
        timeout=35.0,
    )
    resp.raise_for_status()
    return resp.json()["result"]
```

Long-polling `getUpdates` over a webhook is the right call specifically because this project has no
public endpoint that should be receiving pipeline-control callbacks — the Vercel site (D-15) is
explicitly hosting-only, not pipeline work, and standing up a second public surface just to receive
Telegram callbacks would be new attack surface for no benefit at this scale. Run the poll loop as a
background thread or a periodic APScheduler job in the same orchestrator process; each received
`callback_query` must be acknowledged via `answerCallbackQuery` (Telegram shows a loading spinner
on the button until this is called) — a one-line follow-up `httpx.post` call, easy to forget.

## §8 — Ports and contract-grounded fakes

**Recommendation: `typing.Protocol` (with `@runtime_checkable` where isinstance checks are useful),
not `abc.ABC`.** ABCs require nominative subtyping — a fake or a live adapter must explicitly
inherit from the shared base to count as implementing it. Protocols are structural — anything with
the right methods satisfies the type, which is a better fit here because the live adapter
(`live_tiktok.py`-style) and the fake (`mock_tiktok.py`-style) are conceptually siblings, not a
class hierarchy, and D-10 explicitly wants the swap between them to be "a transport change and
nothing else." `[CITED: multiple sources converging on the same recommendation for exactly this
dependency-inversion use case — see Sources]`.

```python
from typing import Protocol, Literal

FailMode = Literal["none", "timeout", "4xx", "partial_write", "network_reset"]

class PublisherPort(Protocol):
    def publish(self, content_item_id: int, channel_id: int, asset_path: str) -> dict:
        """Returns the platform's response payload, or raises."""
        ...

class FakeTikTokPublisher:
    """Contract-grounded per D-08: request/response shapes copied from
    .planning/spikes/002-tiktok-round-trip/ (creator_info, video/init, status/fetch),
    not invented."""
    def __init__(self, fail_mode: FailMode = "none"):
        self.fail_mode = fail_mode          # D-09: failure behavior is a constructor arg,
        self.calls: list[dict] = []         # generalizing mock_tiktok.py's rotate/invalidate_old pattern

    def publish(self, content_item_id: int, channel_id: int, asset_path: str) -> dict:
        self.calls.append({"content_item_id": content_item_id, "channel_id": channel_id})
        if self.fail_mode == "timeout":
            raise TimeoutError("simulated platform timeout")
        if self.fail_mode == "4xx":
            raise RuntimeError("invalid_params: simulated 4xx")
        if self.fail_mode == "network_reset":
            raise ConnectionResetError("simulated ambiguous network reset")
        # "partial_write": returns a response that looks like success but with a
        # missing/malformed publish_id, to test that the caller validates the shape
        # rather than trusting any 200-shaped response.
        if self.fail_mode == "partial_write":
            return {"data": {"publish_id": None}}
        return {"data": {"publish_id": f"fake-{content_item_id}-{channel_id}"}}
```

D-10's "transport change and nothing else" is demonstrated exactly the way `live_tiktok.py` proves
it against `token_store.py`: a `LiveTikTokPublisher` implementing the same `PublisherPort` Protocol,
constructed with real credentials instead of a `fail_mode`, is a drop-in replacement everywhere a
`PublisherPort` is type-hinted — no calling code changes, only which concrete class gets
instantiated at the composition root.

## §9 — Testing strategy for a crash-resume proof

ROADMAP success criterion 2 is explicit: **actually kill the process mid-stage and show it resume —
not a mocked restart.** `test_rotation.py`'s `reopen()` helper (close the SQLite handle, reopen the
same file — a genuine restart at the file-handle level) generalizes to the **process** level here,
since the state now lives in Supabase rather than a local file: kill a real OS process, spawn a
fresh one, and let it discover the interrupted state by querying the DB, exactly as `recover()` does
in the spike.

### Why this can't avoid hitting the real database

The stack rejects Docker (D-19) and there is no local Postgres anywhere in this architecture — the
*only* Postgres is Supabase (D-01/04). A crash-resume test's entire premise is that state survives
process death, which means it must be genuinely **committed**, not held inside a test-only
transaction that gets rolled back — so this specific test cannot use the common "wrap the test in a
transaction and roll it back" isolation trick. **Recommendation: a dedicated test schema (or a
second, free-tier Supabase project used only for tests) with a fixture that truncates the relevant
tables before each test run**, accepting that this integration test genuinely talks to the network.

### Getting a deterministic kill point

A real risk in this kind of test is racing the kill against the child process — if the kill fires
too early or too late, the test proves nothing. Give the child process an explicit, test-only pause
point, directly analogous to the spike's `crash_at` parameter but adapted across a process boundary
(you can't raise an exception into a different process, so the child must pause itself and let the
test process kill it from outside):

```python
# In the stage function itself, gated by an env var so production code has zero overhead:
import os

def run_generation_stage(run_id, stage_id, conn):
    claim_stage(conn, stage_id)  # CAS UPDATE -> status='running' (§4)
    if os.environ.get("PIPELINE_TEST_PAUSE_AT_STAGE") == "generation":
        # Signal the test driver that we've reached the pause point, then block.
        (pathlib.Path(os.environ["PIPELINE_TEST_PAUSE_MARKER"])).write_text("paused")
        time.sleep(3600)   # the test kills us long before this would ever elapse
    do_generation_work(...)
    complete_stage(conn, stage_id)
```

```python
# tests/test_crash_resume.py
import subprocess, sys, time, pathlib

def test_kill_mid_stage_then_resume(tmp_path, db_conn):
    marker = tmp_path / "paused.marker"
    env = {
        **os.environ,
        "PIPELINE_TEST_PAUSE_AT_STAGE": "generation",
        "PIPELINE_TEST_PAUSE_MARKER": str(marker),
    }
    proc = subprocess.Popen([sys.executable, "-m", "orchestrator.main", "--run-once"], env=env)

    for _ in range(100):                 # poll for the pause marker, not a fixed sleep
        if marker.exists():
            break
        time.sleep(0.1)
    else:
        pytest.fail("child never reached the pause point")

    proc.kill()                          # On Windows, kill() and terminate() are BOTH
    proc.wait(timeout=10)                # TerminateProcess -- a genuine hard kill, no
    assert proc.returncode is not None   # cleanup handlers run. This is the realistic
                                          # case per §5, not an artificial worst case.

    stage = db_conn.execute(
        "SELECT status FROM pipeline_stages WHERE stage_name='generation' AND run_id=%s",
        (run_id,),
    ).fetchone()
    assert stage[0] in ("running", "interrupted")  # reaper or resume will pick this up

    resumed = subprocess.run(
        [sys.executable, "-m", "orchestrator.main", "--run-once"],
        env={**os.environ, "PIPELINE_TEST_PAUSE_AT_STAGE": ""},
        timeout=60,
    )
    assert resumed.returncode == 0
    completed_stages = db_conn.execute(
        "SELECT stage_name, status FROM pipeline_stages WHERE run_id=%s ORDER BY id", (run_id,)
    ).fetchall()
    # assert every earlier stage still shows exactly one completion (not repeated),
    # and 'generation' now shows completed (not skipped).
```

`[VERIFIED: subprocess Popen.kill()/terminate() both call Win32 TerminateProcess on Windows —
docs.python.org/3/library/subprocess.html, cross-referenced against
discuss.python.org/t/terminateprocess-via-os-kill-on-windows/30882, this session]`.

### The orphaned-child-process gotcha specific to this project

`claude-agent-sdk` spawns the bundled Claude Code CLI as a **child subprocess** and talks to it over
stdio `[CITED: multiple SDK-architecture sources cross-referenced this session — see Sources]` — this
also explains why the wheel installed this session was 104.5 MB (it bundles a compiled per-platform
CLI binary, not just Python code). Windows does **not** automatically kill descendant processes when
a parent is `TerminateProcess`'d, unless the parent was launched inside a Job Object with
`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. If the crash-resume test's pause point ever lands *during* an
active Agent SDK `query()` call, killing the orchestrator process could leave an orphaned `claude`
CLI child process running. Two ways to avoid this cleanly: (1) choose pause points for the
crash-resume test in pure-DB/Python sections of a stage, not mid-agent-call, which is realistic
anyway since the write-ahead-intent primitive (§2) is what's actually supposed to protect the
agent-call sections; or (2) if a test genuinely needs to kill mid-agent-call, enumerate and kill
child PIDs too (`pywin32` is already a transitive dependency of `claude-agent-sdk`'s install, so a
Job-Object-based launch wrapper is available without adding a new dependency).

## Gotchas

The five things most likely to waste a day, ranked by how late they'd typically be discovered:

1. **NSSM's default `LocalSystem` service account silently breaks `keyring`.** Secrets stored while
   testing interactively as the operator's account are invisible to a service running as
   `LocalSystem` — DPAPI is scoped per-user, and NSSM does not default to the operator's account.
   Fix: `nssm set ... ObjectName ".\<user>" "<password>"` before the first real deployment, not
   after debugging a confusing `keyring` read failure that only reproduces under the service, never
   interactively. See §5.
2. **This machine has no outbound IPv6**, ruling out Supabase's Direct Connection silently (it just
   times out, no clear error pointing at "you need IPv4"). Use the Session Pooler URL (port 5432)
   from day one. See §3.
3. **psycopg3's automatic server-side prepared statements break under Supavisor transaction-mode
   pooling**, but work fine to a point before that — meaning a dev environment on the Session Pooler
   can pass every test, and the same code can start failing intermittently if anyone later "optimizes"
   the connection string to the Transaction Pooler for more headroom. Document the Session Pooler
   choice as load-bearing, not incidental, in the DB module itself. See §2/§3.
4. **`nssm stop` usually devolves into a hard kill anyway**, because `GenerateConsoleCtrlEvent`
   frequently can't reach a service-wrapped process. This is good news for the crash-resume design
   (it must already tolerate hard kills) but bad news if anyone assumes graceful shutdown handlers
   will reliably run — they won't, reliably. See §5.
5. **Mechanically porting SQLite `REAL` to Postgres `DOUBLE PRECISION` reintroduces float-money bugs**
   for `cost_ledger.amount_usd` and the other `*_cost_usd` columns. These need `NUMERIC`; the genuine
   statistics columns (`percentile_rank`, `posterior_prob`, etc.) are correctly `DOUBLE PRECISION`.
   A blanket find-and-replace gets this wrong. See §1.

Two smaller ones worth a sentence each: the `claude-agent-sdk` wheel is ~100 MB per platform because
it bundles a compiled CLI binary, not just Python — budget install time/disk accordingly, and don't
be alarmed by the ~30 transitive packages it pulls in (`starlette`, `uvicorn`, `cryptography`,
`opentelemetry-api`, `pywin32`, …) even though this project otherwise minimizes dependencies; that's
the `mcp` package's own server-capable footprint riding along, not a Phase 1 design choice, and
there is no smaller way to get the hooks/permissions API. And: the Vercel public site (D-15–18) is
in this phase's scope per CONTEXT.md but wasn't one of this document's nine research questions — it
is simple enough (four static-ish pages: landing, Privacy Policy, ToS, a `/callback` route that
displays a query parameter) not to need dedicated research depth; plain static HTML/CSS or a Next.js
static export both work, and the only decision that actually matters is D-17 — the registered domain
must exactly match what's linked from the policy pages, because TikTok's audit checks this.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Supabase's default free-tier connection counts (60 direct / 200 pooler) are current as of this project's actual signup, not just as of the search snippet's publication date | §3 | Low — this project's concurrency is nowhere near either limit regardless of the exact number |
| A2 | Whether to accept manual weekly unpausing during development gaps vs. upgrading to Supabase Pro ($25/mo) to remove the free-tier pause entirely | §3 | Low/cost-only — purely an operator cost preference, not a technical risk either way; flagged explicitly for confirmation rather than silently picking one |
| A3 | NSSM's automatic granting of "Log on as a service" rights when `ObjectName` is set applies to the NSSM build the operator actually downloads | §5 | Medium — if not granted automatically, the service fails to start with a logon-rights error until granted manually via `secpol.msc`; easy to diagnose but wastes time if unexpected |
| A4 | `gen_random_uuid()` is available without `CREATE EXTENSION pgcrypto` on the operator's actual Supabase project (depends on exact provisioned Postgres version, confirmed as 15 or 17 by Supabase's current default, not independently confirmed for this specific project) | §1 | Low — trivial to confirm with `SELECT version();` as literally the first Phase 1 DB task, and the extension fallback (`CREATE EXTENSION IF NOT EXISTS pgcrypto`) is a one-line fix if needed |
| A5 | The Claude Agent SDK's child-CLI-subprocess architecture (confirmed for the current SDK generation) remains true for whatever exact 0.2.x patch version is pinned at execution time | §9 | Low — the SDK's dependency graph and wheel size (both directly observed this session) are strong corroborating evidence independent of the architecture description itself |

## Open Questions

1. **Which Windows account will actually run the NSSM service?**
   - What we know: it must be the same account whose DPAPI context holds the `keyring` secrets — the
     operator's own interactive account, not `LocalSystem`.
   - What's unclear: whether the operator wants a dedicated service account (more isolation, more
     setup) or their own daily-use account (simpler, but the service then runs with the operator's
     full interactive-account privileges).
   - Recommendation: default to the operator's own account for Phase 1 (matches D-19's "boring,
     already-decided" spirit); revisit only if this system's privilege footprint becomes a stated
     concern later.

2. **Exact spend-cap dollar values and window (REQ-009's `cap_usd`/`window_days`).**
   - What we know: the guard function and schema are fully specified in §4.
   - What's unclear: the actual numbers — this is explicitly `config/invariants.yaml` content (the
     immutable layer, human-set only per Brief §B3), not a research question.
   - Recommendation: the planner should treat the specific cap value as a placeholder/config-driven
     input, not something this research invents.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python 3.14.3 | Everything | Yes `[VERIFIED, this session]` | 3.14.3 | — |
| Outbound IPv4 to Supabase (`supabase.com`) | DB connectivity | Yes `[VERIFIED: curl 200, this session]` | — | — |
| Outbound IPv6 | Supabase Direct Connection only | **No** `[VERIFIED: curl -6 timeout, this session]` | — | Use Session Pooler (IPv4-guaranteed) — see §3; not a blocker given the fallback |
| Outbound HTTPS to `api.telegram.org` | Telegram paging (D-21) | Yes `[VERIFIED: curl 302, this session]` | — | — |
| Outbound HTTPS to `api.anthropic.com` | Agent SDK | Yes `[VERIFIED: curl 404 (reachable), this session]` | — | — |
| NSSM binary | Windows service wrapper (D-19) | **No** `[VERIFIED: where nssm — not found, this session]` | — | Manual one-time download from nssm.cc; not a blocker, just an undone setup step |
| git repository | GSD workflow, `commit_docs: true` | Yes `[VERIFIED: git status — clean, on branch main, this session]` | — | — |
| `claude-agent-sdk` wheel availability on 3.14 | Agent SDK, hooks | Yes `[VERIFIED: pip install --only-binary=:all:, this session]` | 0.2.144 (0.2.143 wheel observed) | — |

**Missing dependencies with no fallback:** none.

**Missing dependencies with fallback:** NSSM itself is not yet installed on this machine — a
straightforward manual download, not a design risk. IPv6 absence is fully absorbed by the Session
Pooler recommendation in §3 and needs no further mitigation.

## Validation Architecture

### Test Framework

| Property | Value |
|----------|-------|
| Framework | pytest 9.1.1 `[VERIFIED: wheel install, this session]` |
| Config file | none yet — see Wave 0 Gaps |
| Quick run command | `pytest tests/ -x -q -m "not slow"` |
| Full suite command | `pytest tests/ -v` |

The spike's own test style (`test_rotation.py` — a plain script with a `scenario` decorator, zero
dependencies) was a deliberate choice to avoid wheel risk on a then-unverified Python 3.14. That risk
is now cleared for the whole pinned stack (see Standard Stack), and pytest itself is a pure-Python,
near-zero-risk wheel `[VERIFIED, this session]`. Recommendation: **use pytest for the automated
suite**, and keep a `harness.py`-style manually-runnable script *specifically* for the human-facing
crash-resume demonstration (ROADMAP success criterion 2 rewards something "the operator can click
through," per CONTEXT.md's Specific Ideas) — both serve genuinely different purposes and both are
worth keeping, not a replacement of one by the other.

### Phase Requirements → Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| REQ-008 | `invariants.yaml` write denied at hook layer | unit (direct hook call) | `pytest tests/test_invariants_guard.py -x` | ❌ Wave 0 |
| REQ-009 | over-cap `cost_ledger` refuses stage launch; env caps set at process start | unit | `pytest tests/test_spend_guard.py -x` | ❌ Wave 0 |
| REQ-010 | no query uses `default`/`bypassPermissions`; publish/spend/delete hook-gated and allowlist-absent | static/unit | `pytest tests/test_permission_discipline.py -x` | ❌ Wave 0 |
| REQ-014 | kill mid-stage, restart, resume without repeat/skip | integration, real subprocess | `pytest tests/test_crash_resume.py -x -m slow` | ❌ Wave 0 |
| REQ-027 | parent chain walkable to root; `evidence_refs` non-empty for `active` | unit (DB) | `pytest tests/test_strategies_schema.py -x` | ❌ Wave 0 |
| REQ-030 | every agent call site passes a schema; forced failure → `dead_letter`, pipeline still resumable | unit + integration | `pytest tests/test_structured_output.py -x` | ❌ Wave 0 |
| REQ-031 | fresh session per stage; no session id persisted across a run boundary | unit (DB content check) | `pytest tests/test_session_boundaries.py -x` | ❌ Wave 0 |

### Sampling Rate

- **Per task commit:** `pytest tests/ -x -q -m "not slow"` — excludes the real-subprocess crash test
  and any live-`ClaudeSDKClient` integration test, both of which are slow/costly by nature.
- **Per wave merge:** full suite, including `-m slow` — real subprocess kill, live hook-driven SDK
  session if implemented.
- **Phase gate:** full suite green before `/gsd:verify-work`.

### Wave 0 Gaps

Nothing exists yet outside `.planning/` (confirmed — this phase creates the tree per Brief §B6), so
Wave 0 is the entire test foundation, not incremental gaps:

- [ ] `pyproject.toml` or `pytest.ini` — pytest config, `markers = slow: ...` registration
- [ ] `tests/conftest.py` — a Supabase test-schema fixture (connect via Session Pooler, truncate
      relevant tables before each test, **not** a rollback-wrapped transaction for the crash-resume
      test specifically, since that test needs genuinely committed state — see §9)
- [ ] `db/migrations/001_initial_schema.sql` — the ported Brief §B5 schema (§1), needed before any
      DB-touching test can run at all
- [ ] `db/migrate.py` — the migration runner (§1)
- [ ] Framework install: `pip install pytest==9.1.1`

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | Partial | No end-user auth in Phase 1; service-to-service secrets (Supabase service-role key, Telegram bot token) via `keyring`/DPAPI, never in code or `.planning/` |
| V3 Session Management | N/A (adapted) | No web sessions; Agent SDK "sessions" governed by REQ-031 — fresh per stage, never resumed across a run boundary |
| V4 Access Control | Yes | `PreToolUse` hook denial (not allowlist-only) for `config/invariants.yaml` and publish/spend/delete tools (§6); RLS is bypassed by the service-role key, so the D-05 single DB module is the *only* access-control boundary that actually exists (§3) |
| V5 Input Validation | Yes | Pydantic + JSON Schema draft-07 structured output (REQ-030, §6); Postgres `CHECK` constraints as defense-in-depth behind the Python validation, not instead of it (§1) |
| V6 Cryptography | Yes | Never hand-rolled — DPAPI (OS-native, via `keyring`) for secrets at rest; TLS for both the Postgres connection (Supabase enforces it) and the Telegram Bot API (HTTPS-only) |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| SQL injection via string-formatted queries | Tampering | Parameterized queries only (`%s` placeholders via psycopg) — never f-string/`.format()` SQL, anywhere in the D-05 module |
| Secrets committed to git or printed to logs | Information Disclosure | `keyring`/DPAPI only; `.gitignore` covers any local secret files; log statements never interpolate token/key values |
| Agent talks itself into an unauthorized tool call | Elevation of Privilege | `PreToolUse` hook denial for publish/spend/delete/invariants-write — not allowlist absence alone (§6) |
| `config/invariants.yaml` tampering | Tampering | Hook-layer denial (REQ-008); path absent from every agent's allowlist as defense-in-depth |
| Confused-deputy via the service-role DB connection (any ad-hoc `psycopg.connect()` outside the D-05 module bypasses every guard, since RLS is bypassed) | Elevation of Privilege | Single chokepoint module (D-05) as the *only* legal construction site for a DB connection; a static grep-based test enforcing this is cheap insurance (§3) |
| Runaway subagent fan-out / cost ("denial of wallet") | Denial of Service | `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH`/`CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS` set explicitly at process start, `max_budget_usd` per query, `cost_ledger` guard before every stage launch (§4/§6) |
| Repudiation of an automated action (which agent/run did this?) | Repudiation | `agent_runs`, `cost_ledger`, and the outbox `events`-style log all tag `agent_role`/`session_id`/`run_id` |
| Connection/lock exhaustion under a networked pooler (idle-in-transaction, long-held locks) | Denial of Service | Narrow transactions (§2's pattern — never hold a transaction open across an external HTTP call), explicit `idle_in_transaction_session_timeout` |

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|---------------|--------|
| `SERIAL`/`BIGSERIAL` primary keys | `GENERATED ALWAYS AS IDENTITY` | Available since Postgres 10 (2017), now the documented default recommendation | Cleaner semantics, rejects accidental explicit-value inserts; directly relevant to porting Brief §B5 (§1) |
| PgBouncer | Supavisor | Supabase's own pooler, PgBouncer path now deprecated on the platform | Affects which docs/blog posts about "Supabase + PgBouncer" are still accurate — several are stale |
| `sqlite-vec` (brief's original v2 note) | `pgvector`, if ever needed | Superseded the moment D-01 moved the system of record to Postgres | Not a Phase 1 concern (deferred to Phase 6 per CONTEXT.md), but the brief's own v2 note about `sqlite-vec` is now stale and should not be followed literally |
| Pure-stdlib script-style tests (the spike's own style) | pytest for the automated suite | Once wheel risk cleared for the pinned stack (this session) | The spike's style remains the right choice for a manually-runnable demo harness, not for the CI-style automated suite — see Validation Architecture |

**Deprecated/outdated:** `pytrends` (unrelated to this phase, but noted in REQUIREMENTS.md as
archived April 2025 — relevant context for Phase 4, not Phase 1). PgBouncer as a standalone
recommendation for Supabase specifically — Supavisor is now the documented path.

## Sources

### Primary (HIGH confidence)
- `code.claude.com/docs/en/agent-sdk/permissions` — permission evaluation order, `dontAsk` semantics, allowlist-vs-hook distinction (fetched this session)
- `code.claude.com/docs/en/agent-sdk/hooks` — exact `PreToolUse` hook code shape, `HookMatcher`, `hookSpecificOutput` fields, timeout/escalation behavior (fetched this session)
- `code.claude.com/docs/en/agent-sdk/structured-outputs` — `output_format`, `structured_output`, `error_max_structured_output_retries` (fetched this session)
- `platform.claude.com/docs/en/agent-sdk/python` — `ClaudeAgentOptions` field reference including `max_budget_usd`, `permission_mode`, `hooks` (fetched this session)
- `github.com/anthropics/claude-agent-sdk-python/issues/483` — confirms `dontAsk` added to the Python SDK via PR #719 (fetched this session)
- `supabase.com/docs/guides/database/connecting-to-postgres` — direct/session/transaction connection strings, ports, IPv4/IPv6 (fetched this session)
- `supabase.com/docs/guides/database/postgres/row-level-security` — service-role `BYPASSRLS` behavior
- `supabase.com/docs/guides/platform/free-project-pausing` — 7-day inactivity pause behavior
- `supabase.com/docs/guides/database/postgres/timeouts` — `idle_in_transaction_session_timeout`
- `nssm.cc/usage`, `nssm.cc/commands` — exact command syntax (`AppStdout`, `AppExit`, `ObjectName`, `AppEnvironmentExtra`, `AppThrottle`)
- `MEDIA_SYSTEM_BRIEF.md` §§B3–B6 — read directly this session (line-cited throughout)
- `.planning/spikes/002-tiktok-round-trip/{token_store.py,test_rotation.py,mock_tiktok.py,live_tiktok.py,README.md}` — read directly this session; the pattern §2 and §8 generalize
- `.planning/REQUIREMENTS.md`, `.planning/ROADMAP.md`, `01-CONTEXT.md`, `CLAUDE.md` — read directly this session
- `pypi.org/pypi/{claude-agent-sdk,python-telegram-bot,keyring,psycopg-pool}/json` — package metadata fetched directly this session
- Real tool calls this session: `pip install --only-binary=:all:` for `claude-agent-sdk`, `pytest`, `psycopg-pool` against a scratch venv on this machine's actual Python 3.14.3; `curl -6` IPv6 connectivity test; `where nssm`; `git status`

### Secondary (MEDIUM confidence)
- `github.com/orgs/supabase/discussions/28239`, `github.com/supabase/supavisor/issues/85` — transaction-mode pooler limitations (prepared statements, advisory locks)
- `postgrest.org/en/v12/references/transactions.html` — PostgREST single-statement-per-request behavior
- `apscheduler.readthedocs.io/en/3.x/userguide.html` — BackgroundScheduler vs BlockingScheduler, jobstore behavior, `coalesce`/`misfire_grace_time`
- `github.com/agronholm/apscheduler/issues/421` — `SQLAlchemyJobStore` pickling failure mode
- `github.com/rticommunity/nssm/issues/1` — `GenerateConsoleCtrlEvent` limitation under Windows services
- `learn.microsoft.com/en-us/windows/win32/api/wincred/ns-wincred-credentiala` — `CRED_MAX_CREDENTIAL_BLOB_SIZE`
- `crunchydata.com/blog/postgres-serials-should-be-bigint-and-how-to-migrate` — `IDENTITY` vs `SERIAL`
- `docs.python.org/3/library/subprocess.html`, `discuss.python.org/t/terminateprocess-via-os-kill-on-windows/30882` — `Popen.kill()`/`terminate()` Windows equivalence

### Tertiary (LOW confidence — flagged for validation if load-bearing decisions ever hinge on them)
- Exact current Supabase free-tier connection-count figures (60/200) — sourced from a secondary aggregator, not fetched directly from Supabase's own pricing page this session; low risk given this project's actual concurrency is far below either number
- `keyring`/DPAPI service-account scoping — well-established Windows behavior corroborated by multiple independent secondary sources, but no single primary Microsoft document was fetched confirming it in these exact terms this session

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — every version number was verified this session via `pip index versions`, PyPI JSON metadata, or an actual wheel-only install against this machine's real Python 3.14.3, not training recall.
- Architecture (schema porting, outbox primitive, APScheduler wiring): HIGH — grounded directly in the brief (read this session), the spike code (read this session), and Postgres/Supabase official docs (fetched this session).
- Agent SDK hooks/permissions: HIGH — every claim in §6 traces to a primary docs fetch this session, including resolving a specific version-currency question (`dontAsk` support) via the actual GitHub issue and PR.
- NSSM/Windows service ops: MEDIUM-HIGH — command syntax confirmed from official docs; the DPAPI/service-account interaction is well-corroborated but not confirmed against a single primary Microsoft source in this session.
- Pitfalls/Gotchas: HIGH — three of the five top gotchas were discovered or confirmed via real tool calls this session (IPv6 test, wheel installs, NSSM absence), not inferred.

**Research date:** 2026-08-24
**Valid until:** ~30 days for the Postgres/Supabase/NSSM material (stable domains); ~14 days for the
`claude-agent-sdk`-specific claims in §6 given its observed release velocity (60+ patch releases in
the version list alone) — re-verify `dontAsk` support and the `output_format`/hooks API shape if this
research is consumed materially later than that.

> **CORRECTION (verified in-env 2026-08-24, during 01-05 execution).** Every `draft-07` reference in this section is **wrong**. Pydantic 2.13.4 emits JSON Schema **2020-12** — `schema_dialect` was checked in this project's own venv. draft-07 was Pydantic v1 behaviour. `json_schema()` bridges the difference. Left in place rather than silently edited so the error stays visible, but do not carry draft-07 into REQ-030 work or into any Phase 5 agent schema.
