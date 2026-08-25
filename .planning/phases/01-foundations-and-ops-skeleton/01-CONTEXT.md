# Phase 1: Foundations and ops skeleton - Context

**Gathered:** 2026-08-24
**Status:** Ready for planning

<domain>
## Phase Boundary

A scheduled pipeline that runs on time, survives a mid-run reboot by resuming from
`pipeline_stages`, and pages the operator on failure. Repo structure per Brief §B6, data model
per §B5, `config/invariants.yaml` with agent write access blocked.

Requirements in scope: REQ-008, REQ-009, REQ-010, REQ-014, REQ-027, REQ-030, REQ-031.

Fixed by ROADMAP.md. Discussion below clarifies implementation within that boundary, it does not
widen it.

</domain>

<decisions>
## Implementation Decisions

### Data layer — DEVIATION from Brief §B4, operator-approved 2026-08-24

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

### Connector boundary — ports and contract-grounded fakes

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
  `browser` — and Phase 1 commits to none. **Resolved by D-29.**
- **D-29 (2026-08-25, operator):** Phase 2 builds the **`bridge`** adapter. It is the only route
  that yields public posting without the 3–6 week audit wait *and* without putting the revenue
  account behind an automatable browser session, so **REQ-013 stands unamended** and REQ-032's
  audit track stops gating the first real publish. Cost is real (~$6/account Zernio, or $149/mo
  Ayrshare `[M]` — pricing needs live verification like any `[M]`) and it puts a third party in
  the publish path. `api` and `browser` are not deleted: D-10's port contract means switching
  later is a transport change, and our own audited app remains the endgame once REQ-032 clears.
  **Gate on this before Phase 2 wires anything:** REQ-002 requires the platform AI-disclosure flag
  to be set on *every* published item. If the chosen provider does not expose that flag through its
  API, `bridge` is disqualified — REQ-002 is an invariant, not a preference, and non-disclosure is
  the one documented distribution penalty in this space `[V]`. Verify against provider docs in
  `/gsd:discuss-phase 2`, before the adapter is planned.

### Shared outbox primitive — from SPIKE-002

- **D-12:** REQ-001 (idempotent publishing) and REQ-015 (token rotation) need the **same**
  write-ahead intent primitive. Build it **once** in Phase 1 as shared infrastructure, not twice
  in Phases 2 and 3.
- **D-13:** Its contract: durably record the intent before the side effect; complete the effect;
  persist the result and clear the intent in one transaction. A crash in the window must leave a
  marker that makes the state **detected on restart**, never silent.
- **D-14:** Detection is the requirement, survival is not always possible. Do not write code or
  tests that claim otherwise.

### Public site — REQ-032, escalated by SPIKE-002

- **D-15:** A **Vercel-hosted public site** ships in Phase 1: landing page, Privacy Policy, Terms
  of Service, and a `/callback` route that displays the OAuth `code` query parameter.
- **D-16:** It is a **blocking prerequisite, not audit paperwork.** TikTok rejects non-HTTPS
  redirect URIs, so OAuth cannot complete even once without it (verified in SPIKE-002).
- **D-17:** The registered domain must be the exact one linked from the policy pages — TikTok's
  audit checks this.
- **D-18:** Framing throughout the site is a **media agency system operating brand accounts**.
  TikTok's stated disqualifier is apps for private or personal use.

### Runtime and ops

- **D-19:** Native Windows + NSSM service wrapper, per Brief §B4. Unchanged by the Supabase
  decision — Docker and WSL2 stay rejected for the boot-reliability reasons in the brief.
- **D-20:** APScheduler for triggering; durability lives in `pipeline_runs`/`pipeline_stages`, not
  in the scheduler (REQ-014). Do not use Supabase `pg_cron` as the scheduler — it cannot run the
  long work, and splitting the trigger from the state machine reintroduces the durability problem
  the state machine exists to solve.
- **D-21:** Telegram bot for paging. The dashboard is Phase 7; Phase 1 needs the alert path only.
- **D-22 (AMENDED 2026-08-24):** Secrets live in a **machine-scoped DPAPI store** at
  `C:\ProgramData\media-system\secrets.dat`, ACLed to SYSTEM, Administrators and the operator.
  The service runs as **LocalSystem** with no credential in its configuration.

  > **Why this changed.** The original decision was `keyring` → Windows Credential Manager, which is
  > DPAPI in *user* scope: only the account that stored a secret can read it. That forced the service
  > to run as the operator's account (D-25), which requires that account to have a service-usable
  > password. **It does not have one** — this machine has `DevicePasswordLessBuildVersion = 2`
  > (Windows Hello-only sign-in), so the lock-screen credential is a PIN. The service logon failed
  > with "The user name or password is incorrect" (Event 7038) twice before the cause was found.
  >
  > A dedicated local service account was the alternative. Rejected: it puts a *second* Windows
  > password into the Service Control Manager and requires every secret to be stored as that account
  > via `runas`, forever. Machine scope removes a credential from the system instead of adding one.
  >
  > **The trade-off, stated plainly:** machine scope means any process on this box that can read the
  > ciphertext can decrypt it. Narrowed by the ACL to SYSTEM, Administrators and the operator, so the
  > practical exposure is elevated processes rather than all processes. Unchanged: the data is still
  > encrypted at rest, so a stolen disk or copied backup still yields nothing — the DPAPI machine key
  > never leaves this OS install, which was always the primary threat here.
  >
  > **What would make this wrong:** a multi-tenant host, or a box where untrusted admin-level code
  > runs. Single-operator desktop is the assumption. Full reasoning in `ops/secrets.py`.

  Unchanged: the Supabase service key must not land in `.planning/`, in git, or in any
  agent-readable path.
- **D-23:** `config/invariants.yaml` is enforced read-only at the **hook layer** (REQ-008). The
  test must drive an actual agent-context write attempt and assert denial — asserting that an agent
  politely declined is not a test.

### Operator answers, 2026-08-24 — these settle previously-open items

- **D-24:** Spend cap is **$300 per rolling 7-day window**. `config/invariants.yaml` must therefore
  carry BOTH the amount and the window explicitly — `spend_cap_usd: 300` plus
  `spend_cap_window_days: 7`. Do not write a bare amount and let the window be implied by whatever
  the guard happens to query; the two must be read from config together, because the number is
  meaningless without the period.

  > **Flagged, not blocking.** $300/week is ~$1,300/month against a brief envelope of $150–500/month
  > and a cost model of $146–336/month including its retry buffer — roughly 4× expected spend. A cap
  > is a circuit breaker, not a budget, so at this level a runaway subagent tree could burn ~$1,300
  > before tripping. The operator was shown this and confirmed the figure. Implement it as given.
  > If it is ever revised, it is a one-line config change and nothing in code should hardcode it.

- **D-25 (SUPERSEDED by the amended D-22):** ~~The NSSM service runs as the operator's own Windows
  account.~~ It runs as **LocalSystem**. Kept rather than deleted because the reasoning that produced
  it was sound for a user-scoped store — it was the store that changed, not the logic. The original:
  the NSSM service was to run as **the operator's own Windows account**, not a dedicated service
  account. This is the simpler path and it resolves the DPAPI collision cleanly: secrets stored
  interactively by the operator are readable by a service running as that same account.
  `ops/install_service.ps1` sets `ObjectName` to it. The service-context canary in 01-06 is still
  required — "should work" and "verified working" are different things, and this is the failure that
  surfaces at 3am.

- **D-26:** `ops/store_secret.py`, `.venv/` and `.gitignore` were **bootstrapped ahead of execution**
  because 01-01 runs migrations and tests against real Supabase, so the credential must exist before
  the plan that would have created the tool to store it. Treat `ops/store_secret.py` as existing.
  Extending it is fine; the stored secrets live in Windows Credential Manager and survive any rewrite
  of the file. The keyring backend is confirmed `WinVaultKeyring`.

- **D-27:** NSSM 2.24 is already downloaded and extracted to `C:\nssm\nssm-2.24`. The 64-bit binary
  is `C:\nssm\nssm-2.24\win64\nssm.exe`. **It is NOT on PATH.** Plan 01-06's user_setup says
  "place nssm.exe on PATH" — that step is satisfied differently: resolve the binary through a
  configurable constant defaulting to that absolute path, and fall back to `nssm` on PATH if the
  constant's target is missing. Do not fail a bare `where nssm` check and conclude NSSM is absent.

- **D-28:** Telegram **stays**, as originally planned (operator decision, 2026-08-24). Approvals
  will move to the dashboard in Phase 7, but the out-of-band failure alert remains, because the
  dashboard runs on the machine it monitors and reachable only over Tailscale — when the desktop
  locks up, Windows Update reboots mid-cycle, or the ISP drops, a dashboard-based alert dies with
  the thing it was supposed to report. Brief §B4 names that exact scenario. Phase 1's milestone is
  "runs on schedule, survives a reboot, **and pages you**"; this is the third clause.

### Claude's Discretion

Library-level choices inside the decided stack; migration tooling; test framework; the internal
shape of the ports beyond the contracts above; logging format; repo layout details within Brief
§B6; how the Vercel site is styled.

</decisions>

<specifics>
## Specific Ideas

- The proof for REQ-014 is behavioural, not structural: **actually kill the process mid-stage and
  show it resume.** ROADMAP Phase 1 success criterion 2 says so explicitly. A test that mocks a
  restart does not satisfy it.
- SPIKE-002's harness is the model for how Phase 1 demonstrates itself — a thing the operator can
  click that makes the failure mode visible, not a wall of passing assertions.
- The `generation` counter pattern from SPIKE-002's token store is worth generalising: a monotonic
  counter on mutable state lets a health check spot something that silently stopped advancing.

</specifics>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Source of truth
- `MEDIA_SYSTEM_BRIEF.md` §B4 — runtime architecture, and the rationale for every rejected
  alternative. Read this before proposing any infrastructure addition.
- `MEDIA_SYSTEM_BRIEF.md` §B5 — the data model being ported to Postgres.
- `MEDIA_SYSTEM_BRIEF.md` §B6 — repository structure.
- `MEDIA_SYSTEM_BRIEF.md` §B3 — the governance layers that `config/invariants.yaml` encodes.

### Requirements in scope
- `.planning/REQUIREMENTS.md` — REQ-008, REQ-009, REQ-010, REQ-014, REQ-027, REQ-030, REQ-031,
  each with its verification contract. REQ-001 and REQ-015 are *not* in this phase but D-12 builds
  their shared primitive here.

### Prior art in this repo
- `.planning/spikes/002-tiktok-round-trip/README.md` — the three findings, the approach comparison
  table, and the investigation trail.
- `.planning/spikes/002-tiktok-round-trip/token_store.py` — the write-ahead intent implementation
  D-12 generalises.
- `.planning/spikes/002-tiktok-round-trip/test_rotation.py` — the crash-injection test style to
  reuse for REQ-014.

### Evidence discipline
- `CLAUDE.md` § "Evidence discipline" — the `[V]`/`[E]`/`[M]`/`[F]` contract. Applies to any claim
  that reaches a code comment or an agent prompt.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `token_store.py` — the write-ahead intent pattern, proven under crash injection. D-12 promotes
  this to shared infrastructure; it should move out of the spike directory and into the real tree
  rather than being reimplemented.
- `mock_tiktok.py` — the configurable-failure fake, and the template for D-09. Its most important
  property is that failure behaviour is a constructor argument, not a hardcoded assumption.
- `test_rotation.py` — the reopen-from-disk restart harness. Reusable for REQ-014's resume proof.

### Established Patterns
- Pure stdlib where practical. Python 3.14.3 is new enough that wheel availability is a live risk;
  SPIKE-002 avoided it entirely. Supabase access needs a real client library, so this pattern bends
  here.

  **Wheel risk checked and cleared, 2026-08-24.** A clean 3.14.3 venv installed the following with
  native `cp314` wheels, no source builds:

  | Package | Version |
  |---|---|
  | `supabase` | 2.31.0 |
  | `psycopg[binary]` | 3.3.4 (`psycopg_binary-3.3.4-cp314-cp314-win_amd64.whl`) |
  | `apscheduler` | 3.11.3 |
  | `pydantic` | 2.13.4 |
  | `httpx` | 0.28.1 |

  Pin these. If a later package fails to build on 3.14, prefer a stdlib path over downgrading the
  interpreter.
- Forensic event log with category tags, written to the DB, exportable as structured rows.
- Crash injection as an explicit test-only parameter on the function under test.

### Integration Points
- Nothing exists yet outside `.planning/`. This phase creates the tree in Brief §B6.

</code_context>

<deferred>
## Deferred Ideas

- **Which TikTok publishing adapter to build** — `api` (audit required, 3–6 weeks), `bridge`
  (inherit a provider's approval, ~$6/account via Zernio or $149/mo via Ayrshare), or `browser`
  (operator's stated preference). **Unresolved.**

  > **Checked and settled 2026-08-24, do not re-assume:** a TikTok **Business account does not grant
  > API publishing access**. The restriction is on the developer *client*, not the account tier —
  > *"All content posted by unaudited **clients** will be restricted to private viewing mode"* `[V]`.
  > No account type bypasses the app audit. A Business account does unlock the ads platform and the
  > full Creative Center Top Ads database, which is useful for research but not for publishing. The
  > only route that yields working public posting without an audit wait is `bridge`, where the
  > provider's app is already audited. The operator asked for browser automation; the
  concern raised against it is that it collapses the Brief §A2 identity isolation that REQ-013
  protects, by putting the revenue account behind an automatable browser session, and that TikTok's
  guidelines name automation scripts directly `[V]`. D-11 keeps all three adapters possible so
  Phase 1 does not block. **Decided 2026-08-25: `bridge`. See D-29.** REQ-013 needs no rewrite.
- Live credentials for anything. Phase 1 ships fakes only.
- The dashboard (Phase 7). Phase 1 builds the Telegram alert path only.
- Backup and restore verification — ROADMAP puts restore-and-verify in Phase 7; a basic backup job
  belongs here, proving the restore does not.
- Per-asset budget allocation — blocked on the asset roster.
- Whether Postgres full-text is sufficient for the `playbook` index, or whether `pgvector` earns
  its place. Not a Phase 1 question; revisit in Phase 6.

</deferred>

---

*Phase: 01-foundations-and-ops-skeleton*
*Context gathered: 2026-08-24*
