---
phase: 1
slug: foundations-and-ops-skeleton
status: secured
threats_total: 26
threats_closed: 24
threats_accepted: 2
threats_open: 0
asvs_level: 1
block_on: high
register_authored_at_plan_time: true
audited: 2026-08-25
---

# Phase 1 — Security Verification

> 26 threats, authored at plan time across all six plans, verified against **code**
> rather than against the plans that promised them. 24 mitigations confirmed with
> file-and-line evidence; 2 `accept` dispositions logged below with reasons.
>
> **`threats_open: 0`.** Nothing blocks ship.

---

## Closed — mitigation verified in code

| Threat | Category | Sev | Evidence |
|---|---|---|---|
| T-01-01 | Info Disclosure | high | `db/client.py:59,85-103` reads via `ops.secrets.get_secret`, never prints or logs the URL; `ops/store_secret.py:131` uses `getpass.getpass`, never argv. **The register says "keyring"; the shipped control is the machine-scoped DPAPI store** (`ops/secrets.py`) — a different implementation of the same disposition, and `keyring` is gone from `requirements.txt` entirely. |
| T-01-02 | Tampering (SQLi) | high | All `execute()` calls `%s`-bound. `grep` for f-string SQL and `.format(` across `db/*.py` → no matches. `db/spend_guard.py:139`, `db/outbox.py:139,205,253,259` all parameterized. |
| T-01-03 | Elevation of Privilege | high | `psycopg.connect` / `ConnectionPool(` appear only in `db/client.py` and `tests/conftest.py` (the test-only advisory lock, explicitly carved out by the plan). The D-05 chokepoint holds. |
| T-01-04 | DoS (idle-in-txn) | medium | `db/client.py:106-116` sets `idle_in_transaction_session_timeout=30000`; `POOL_MAX_SIZE=5` at `db/client.py:71`. |
| T-01-05 | Repudiation | low | `db/client.py:186-203` `log_event` writes category-tagged rows to `events`, called throughout the state machine, outbox and agent stage. |
| T-01-06 | Info Disclosure | medium | `site/callback/index.html:91-165` — no `fetch`, XHR or beacon anywhere in the script; CSP `connect-src 'none'` verified in the live response headers. |
| T-01-07 | Tampering (XSS) | medium | `site/callback/index.html:115-116,153,156` — `setText()` uses `.textContent` exclusively; no `innerHTML` present. |
| T-01-09 | DoS (denial of wallet) | high | `orchestrator/state_machine.py` calls `check_stage_launch` **before** `claim_stage`; `db/spend_guard.py` raises `SpendCapExceeded` / `SpendCapNotConfigured`, fail-closed on a `None` cap. |
| T-01-10 | Tampering (float drift) | medium | Migration 002: `cost_ledger.amount_usd numeric(10,4)`, confirmed against the live catalog. |
| T-01-11 | Repudiation | medium | `strategies_active_needs_evidence` CHECK plus `parent_version_id … ON DELETE RESTRICT`, confirmed against the live catalog. |
| T-01-12 | Tampering (SQLi) | high | `db/spend_guard.py:139` parameterized. |
| T-01-13 | Tampering (malformed responses) | high | `connectors/fakes/*` — the `partial_write` fail mode returns a 200-shaped body with a null/missing id, exercised by the parametrized matrix in `tests/test_fakes.py`. |
| T-01-14 | Repudiation | high | `db/outbox.py` write-ahead marker plus `log_event` categories `intent.begin` / `intent.clear` / `intent.pending_on_startup`. |
| T-01-15 | DoS (double-spend) | high | `db/migrations/003_write_ahead_intents.sql:84` `UNIQUE (kind, intent_key)`; `AlreadyInFlight` raised on violation. Structural, not advisory. |
| T-01-16 | Elevation of Privilege (fake leak) | medium | `connectors/__init__.py:1-32` re-exports ports only. `grep "connectors\."` across `orchestrator/*.py` → one port-type reference at `state_machine.py:512`, no fake import anywhere. |
| T-01-17 | Tampering (`invariants.yaml`) | **critical** | `tools/hooks/invariants_guard.py:94-119` denies on a canonicalized path (`realpath` + `normcase`), registered at `agents/options.py:210-216` as a `PreToolUse` hook — evaluated **before** allow rules. Denial is structural; no agent is in the loop. |
| T-01-18 | Elevation of Privilege (gated tools) | **critical** | `tools/hooks/gates.py:107-132` deny-by-default; `agents/options.py:58,208` pins `dontAsk` with no override parameter; `AllowlistViolation` raised for any gated or write-capable entry (`agents/options.py:92-150`). |
| T-01-19 | DoS (subagent fan-out) | high | `orchestrator/main.py:34-39` sets both caps at process start; `agents/options.py:177-187` makes `max_budget_usd` mandatory and raises on `<= 0`. |
| T-01-20 | Tampering (malformed output) | high | `orchestrator/agent_stage.py:180-231` routes every non-success, empty or schema-invalid outcome through `_route_failure` → `fail_stage`; `agents/schemas.py` sets `extra="forbid"` on the base. |
| T-01-21 | Info Disclosure (session id) | medium | `orchestrator/agent_stage.py:73-75,158-166` logs only `sha256(session_id)[:16]`; the raw id is never stored, confirmed by a DB-content negative-control test. |
| T-01-22 | Info Disclosure (Telegram) | high | See the near-miss below — verified in detail. |
| T-01-23 | Spoofing (Telegram callback) | medium | `notify/telegram.py:371-387` `from_operator()` exists as scaffolding; nothing in Phase 1 consumes a callback, confirmed by the absence of any caller in the orchestrator. Correctly unconsumed for this phase's scope. |
| T-01-25 | Info Disclosure (backups) | medium | `.gitignore:14` lists `backups/`; `ops/backup.py` writes business-table CSVs only, and no secret table exists in the schema. |
| T-01-26 | DoS (crash-loop) | low | `ops/install_service.ps1:254-255` `AppExit Default Restart` + `AppThrottle 1500`; `ops/health.py` carries the `events.silent` watchdog. |
| T-01-SC | Supply chain | high | All 9 packages exact-pinned (`==`) in `requirements.txt`; installs recorded as `--only-binary=:all:`, so nothing built from source. |

### T-01-22 — the near-miss worth reading

Telegram puts the bot token in the **URL path**, and httpx logs every request line at
INFO. Under NSSM that INFO record goes into `logs\service.log`. So the first
*successful* page would have written the bot token, in plaintext, to a file on disk.

Nothing in the module produced that log line and no amount of care in the module's own
logging would have prevented it. **It is a library default, not a coding mistake** —
which is the kind that recurs, and the reason it is written up rather than just fixed.

Verified as closed, specifically:

- `install_token_log_filter()` (`notify/telegram.py:140-154`) is called **unconditionally
  at module import**, so the guard is in place before any caller can make a request.
  It does not depend on an application remembering a setup call.
- `_RedactBotToken.filter()` (`:124-136`) rewrites `record.msg` **and clears
  `record.args`**. Rewriting the message alone would leave the token recoverable by any
  structured or JSON handler reading args.
- The filter *redacts* rather than silences, so request diagnostics survive — silencing
  would have lost the information that makes a paging failure debuggable, and would have
  silenced httpx for every future caller too.

---

## Accepted risks

### T-01-24 — the service runs as LocalSystem — ACCEPTED at medium, 2026-08-25

**This is a fresh acceptance, not an inherited one.** The original register row accepted
the risk of running as *the operator account*. Deviation 3 (commit `86a5fdb`) changed the
service to **LocalSystem**, a materially higher-privilege principal, after that row was
written. `ops/install_service.ps1:282` sets `ObjectName "LocalSystem"` explicitly.

The auditor declined to mark it closed on the old rationale, correctly: **what was
accepted is not what shipped**, and leaving the stale text standing would tell a future
reader that "operator account" had been reviewed and approved, when SYSTEM is what runs.

**Decision: accept, severity medium.** Operator decision, 2026-08-25. Reasons:

1. **The change removed a credential rather than adding one.** The user-scoped design
   required the service to run as the operator, which requires a service-usable password.
   This machine is Windows Hello-only (`DevicePasswordLessBuildVersion = 2`) and has none —
   the service logon failed twice before the cause was found. LocalSystem means **no
   credential appears in the service configuration at all**.
2. **The blast radius is ACL-narrowed, and the trade-off is stated rather than buried.**
   Machine-scoped DPAPI means any process that can read the ciphertext can decrypt it.
   `ops/secrets.py:160-166` hardens the store to SYSTEM, Administrators and the operator —
   so exposure is elevated processes, not all processes. Still encrypted at rest: the DPAPI
   machine key never leaves this OS install, so a stolen disk or copied backup yields
   nothing, which was always the primary threat.
3. **The boundary condition is single-operator and non-multi-tenant.** That is what makes
   the ACL sufficient here and is exactly what would stop making it sufficient elsewhere.

**Revisit trigger, already documented in `ops/secrets.py:43-48`:** if this system ever runs
somewhere multi-tenant, or on a machine with other people's elevated processes on it, read
that file before changing anything else. The rejected alternative — a dedicated local
service account — preserves user scope but puts a **second** Windows password into the SCM
and requires every secret to be stored as that account via `runas`, forever. It remains the
path if the privilege footprint becomes a real concern.

### T-01-08 — site content vs registered domain — ACCEPTED at low

Rationale unchanged and still accurate: the registered domain has genuinely not been
supplied yet, so the site runs on `media-agency-ops.vercel.app`. D-17's exact-match check
happens at domain attach, and is re-verified in the Phase 2 audit checklist.

Since D-29 chose the `bridge` adapter this is **less urgent than when the row was
written** — the provider's audited app carries first publish, so the domain no longer gates
posting. It still matters the day we file our own TikTok audit (REQ-032), because the
policy pages must sit on the exact registered domain.

---

## Unregistered threat flags

**None.** Five of six SUMMARYs report "None". `01-06-SUMMARY.md` reports that T-01-22 turned
out **wider** than registered — a library-default token leak through httpx's logger, not
merely interpolation into page text. That was absorbed into the existing T-01-22 mitigation
rather than given a new id, which is the right call: same asset, same disclosure, larger
surface than first described.

No new network endpoints, auth paths or trust boundaries appeared beyond what each plan's
`<threat_model>` declared.

---

## Security Audit 2026-08-25

| Metric | Count |
|---|---|
| Threats in register | 26 |
| Closed (mitigation verified in code) | 24 |
| Accepted (logged above with reasons) | 2 |
| **Open at or above `block_on: high`** | **0** |
| Unregistered flags found | 0 |

**Verdict: SECURED.** Phase advancement is not blocked.

One note for whoever audits Phase 2: the value of this pass came from the auditor refusing
to accept a register row whose premise had changed underneath it. A threat model is a
document about the system as it was planned; the system is what shipped. Where the two
disagree, the code wins and the row gets rewritten — it does not get inherited.
