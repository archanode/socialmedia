# Phase 7 — CONTEXT

**Captured 2026-09-08.** Operator decisions taken against `07-RESEARCH.md`'s findings, not cold.
Three were put to the operator; two are defaulted by the planning session and marked as such so
they can be overruled cheaply.

---

## D-56 — The dashboard is its own NSSM service

**Operator, 2026-09-08.** FastAPI runs as a **second Windows service**, separate from
`MediaSystemOrchestrator` and its APScheduler loop.

**Why.** The phase's own constraint is that the orchestrator must keep running. Sharing a process
means every dashboard restart — shipping a UI fix, say — restarts the pipeline, and an unhandled
exception in a web handler can take the scheduler down with it. On an unattended box that is the
failure mode you least want, and it is the one this system has already paid for once (the
2026-09-01 note in HANDOFF: *do not assume a restart happened because a document said it was
scheduled to*).

**Consequences to design for:**

- Two services to install, monitor and keep on the right build. `ops/install_service.ps1` currently
  installs one; it grows a second path or a sibling.
- **The health panel must report the ORCHESTRATOR's build, not its own.** A dashboard reporting its
  own version would have shown green on 2026-09-08 while the orchestrator ran an 80-minute-old
  build. That is precisely the defect this split introduces, so it must be closed by design.
- No shared in-memory state. Everything the dashboard shows comes from Postgres, which is correct
  anyway — Supabase is the system of record.

## D-57 — Tailscale is the only authentication. There is no app login.

**Operator, 2026-09-08.** The tailnet boundary IS the auth. No password, no session, nothing in
`ops/secrets.py` for this.

**Why.** It matches how the machine is already reached, adds no credential to manage, and
deviation 3 deliberately *reduced* the number of secrets in play rather than adding to them.

**Accepted explicitly, not by omission:** any device ever added to the tailnet gets full control,
including approve-and-publish to a live brand page.

**⚠ THE NON-OBVIOUS CONSEQUENCE, AND IT INVERTS THE USUAL ADVICE.** With no session cookie, CSRF
protection becomes MORE important, not less. There is no cookie for `SameSite` to protect, and the
server trusts the network rather than the request — so any web page the operator visits in a
browser on a tailnet device can issue a cross-origin POST to the dashboard's address and trigger a
state change. A publish. The threat model must treat this as a **primary** threat, not a checkbox:

- Bind the listener to the **Tailscale interface only**, never `0.0.0.0`.
- Every state-changing route verifies `Origin`/`Referer`, or carries a synchronizer token. Do not
  hand-roll a scheme; pick one and apply it uniformly.
- **Publish stays hook-gated (REQ-010), never allowlisted.** The dashboard is a caller like any
  other and gets no privileged path to `publications`. REQ-001's idempotency check runs regardless
  of who asked.

## D-58 — Autonomy graduation is PER-CHANNEL, and REQ-028's wording is amended to match

**Operator, 2026-09-08.** `channels.autonomy_level TEXT` already exists at
`db/migrations/002_full_schema.sql:97`, unpopulated, with a comment naming this phase as owner of
its vocabulary, CHECK constraint and transition code.

**Why per-channel and not per-asset.** Facebook holds 35,000 followers against Instagram's 1,885
for the same brand. They will earn trust at very different rates. A single asset-level level is
dragged by the weakest channel — or worse, promotes a weak channel on a strong one's record, which
is the more dangerous direction.

**Action:** REQ-028 says "per-asset" and the schema says per-channel. **REQ-028 is amended**, since
the schema's grain is the correct one. Amend it explicitly in `REQUIREMENTS.md`; do not leave the
requirement and the code disagreeing, which is how the Phase-5 grain bug happened.

**Criterion 3 also demands the demotion direction:** an injected safety-gate failure demotes
immediately. Graduation code that only promotes does not meet this criterion. Criteria are read
from code and unreachable by any agent (REQ-008's shape).

---

## Defaulted by the planning session — overrule cheaply if wrong

### D-59 [DEFAULTED] — Scraper block-rate gets a REAL signal, not a proxy

`07-RESEARCH.md` found that the nearest existing events — `research.heal_rejected`,
`research.canary_failed` — measure **selector drift and in-band refusals, not platform blocking**.

Shipping those as a block-rate proxy would be cheaper. It is rejected because criterion 5 says the
monitor surfaces *a scraper block-rate spike*, and a proxy labelled as a proxy does not meet that
criterion while an unlabelled one is exactly the conflation CLAUDE.md's evidence discipline
forbids. Reading a selector-drift number as a blocking number is an `[M]`-into-fact laundering with
a graph attached.

**So:** add a minimal real counter in the scraper worker — challenge pages, `403`/`429`, and
captcha interstitials — recorded per platform. Small addition; it makes the criterion honest.

### D-60 [DEFAULTED] — Backup restore verifies into a scratch database, and derives what CSV cannot carry

`ops/backup.py` already states its own gap: every manifest carries `restore_verified: false` as a
literal field, and its docstring names Phase 7 as where restore-and-verify lands.

Criterion 4 is *restored into a scratch location and verified*, not merely written. The export is
CSV/COPY, which carries **no FK ordering and no sequence positions** — so the restore path must
derive both. A restore that loads rows in arbitrary order will fail on foreign keys, and one that
ignores sequences leaves every `id` generator pointing at 1.

**Verification must assert on content, not exit status.** Row counts per table against the source,
and at least one referential spot-check. "The command returned 0" is what `restore_verified: false`
already effectively means.

---

## Carried in from research — not decisions, but binding facts

- **Telegram phone-approval is ALREADY LIVE**, not scaffolding. `publish/orchestrator.py::approve_and_begin`
  wired `request_approval` / `poll_updates` / `from_operator` / `answer_callback_query` into the
  real submit path on 2026-08-27 and it published a real post on 2026-08-31. `WINDOWS.md` entry 1
  and `notify/telegram.py`'s docstring both still describe it as unconsumed — **both are stale and
  this phase corrects them.** Criterion 1's remaining work is the dashboard's *bulk-review* half
  plus gating the existing call on autonomy level.
- **No FastAPI / HTMX / Jinja2 anywhere**, and none in `requirements.txt`. `uvicorn` and
  `python-multipart` exist in the venv only as transitive deps of `mcp` and must not be relied on.
  Adding them is a real task.
- **Stale-token health data exists but is private:** `generation/higgsfield_cli.py::_snapshot()`
  reads `expires_at` but is underscore-prefixed and unexported. A health check needs a public
  wrapper, not a reach into a private function.
- **Stalled-pipeline data exists** in the `pipeline_runs` / `pipeline_stages` state machine.

## Out of scope for this phase

- Anything requiring the brand spec or Singular per-post links — both are operator deliverables due
  after Phases 7 and 8 (see STATE.md Pending Todos).
- Historical post ingest. **D-54: learning starts cold.** The dashboard shows what the system
  produces, and shows an empty state honestly until it produces something.
