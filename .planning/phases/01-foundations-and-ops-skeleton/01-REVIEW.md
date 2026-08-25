---
phase: 01-foundations-and-ops-skeleton
status: resolved
depth: standard
files_reviewed: 76
reviewers: 4
findings:
  critical: 5
  warning: 12
  info: 5
  total: 22
false_findings_rejected: 1
resolved:
  critical: 5
  warning: 6
  deferred: 6
reviewed: 2026-08-25
fixed: 2026-08-25
suite_after_fixes: 508 passed
---

# Phase 1 — Code Review

76 files, reviewed by four parallel reviewers scoped by domain (core runtime + data,
security/governance/ops, connectors/site/packaging, tests). Depth: standard.

**All 5 Criticals are FIXED** (2026-08-25), each with a regression test that was
mutation-verified — confirmed to fail with its bug reintroduced, then pass without it.
Suite after fixes: **508 passed**. Per-finding outcomes are marked inline.

**Every Critical below was independently verified against the code before being recorded
here.** One finding submitted as Critical was checked, found wrong, and is recorded as
rejected rather than quietly dropped — see the end.

## Scope note — how three files nearly escaped review

The SUMMARY-derived scope was 62 files. Cross-checking it against the phase diff added 14,
including **`ops/secrets.py`, `ops/store_secret.py` and `tests/test_secrets_store.py`** —
hand-rolled ctypes over the Windows DPAPI, the most security-sensitive code in the phase.

They appear in no SUMMARY because they shipped in an out-of-band deviation commit
(`86a5fdb`) rather than a plan execution. Without the cross-check they would have been
reviewed by nobody, and **CR-02 below is in one of them.**

The lesson generalizes: a review scoped only from planning artifacts misses exactly the
work that bypassed planning, which is disproportionately the work that most needs review.

---

## Critical

### CR-01 — FIXED — A failed stage wedges its pipeline forever and the stall detector can never fire

**`orchestrator/state_machine.py:394`**

```python
if counts.get("pending") or counts.get("running"):
    status = "running"
...
elif counts.get("failed"):
    status = "failed"
```

`resume_run` **breaks** on a failed stage (`:565`) — deliberately, so later stages don't run
on the strength of a step that never happened. Every stage after the failure therefore stays
`pending`. But `sync_run_status` tests `pending` **before** `failed`, so a run of
`[failed, pending]` reports `running`.

The consequences compound, and all three were verified:

1. `find_active_run` (`:100-115`) matches `ACTIVE_RUN_STATUSES = ("running", "interrupted")`.
   The wedged run therefore looks active forever, so `create_or_resume_run` keeps returning
   it — **no new run for that `(asset_id, pipeline_type)` can ever be created again.**
2. Every scheduled trigger re-enters `resume_run`, hits the same failed stage, breaks. A
   silent no-progress loop, every 15 minutes, indefinitely.
3. `sync_run_status` sets `heartbeat_at = now()` on **every** call, including that no-op
   resume. `ops/health.py::_stalled_runs` pages only when a `running` run's heartbeat goes
   stale — so **the act of failing to make progress is what keeps the run looking alive.**
   The stall detector can never fire for the exact condition it exists to catch.

The only backstop is `_unresolved_dead_letters`, ~24h later. Until then: a pipeline that has
silently stopped producing, reporting itself healthy.

**Why no test caught it:** both regression tests place the failing stage **last**
(`["collect", "boom"]`), so a `pending` stage never coexists with the `failed` one and the
precedence is never exercised.

**Trigger:** `create_run(conn, None, "tracer", ["boom", "collect"])` — failing stage first —
then `resume_run`. Expect `"failed"`, get `"running"`.

**Fix:** test `failed` first. With sequential-blocking semantics a failed stage means the run
is failed regardless of what is queued behind it. Add a regression test with the failing
stage in a non-final position.

---

### CR-02 — FIXED — The secret store's loud refusal to leave itself unhardened becomes silent on retry

**`ops/secrets.py:191-197`**

```python
fresh = not STORE_DIR.exists()
STORE_DIR.mkdir(parents=True, exist_ok=True)
if fresh:
    _harden(STORE_DIR)
```

Under `CRYPTPROTECT_LOCAL_MACHINE`, any process that can *read* `secrets.dat` can decrypt
it. The directory ACL is the only thing between an unprivileged local process and every
secret. The file says so itself, and `_harden` raises rather than continue:
*"Refusing to leave an unhardened secret store in place."*

But `fresh` is computed from directory **existence**, not hardening **success** — and
`mkdir` has already run when `_harden` raises. So the refusal leaves the directory on disk
under ProgramData's default inherited ACL. The operator retries the command; this time
`fresh` is `False`, hardening is skipped entirely, and the secret is written into the
directory the previous call refused to write to. No error, no warning, CLI reports success.

Same outcome if the directory is ever pre-created by anything else — a manual `mkdir`, a
restore, an installer step.

**Current exposure: none.** The live store is correctly hardened — `icacls` shows exactly
three ACEs (operator, Administrators, SYSTEM) with no inherited `Users` entry. This is
latent, not active.

**Fix:** harden unconditionally. `icacls /inheritance:r /grant:r …` is idempotent and cheap,
and existence was never a sound proxy for hardened.

---

### CR-03 — FIXED & REDEPLOYED — The Privacy Policy makes a specific, checkable, false claim about credential storage

**`site/privacy/index.html:158-159` (§7), and §6 at `:139-141`** — **live and public.**

> "Platform tokens are stored in the operating system credential store, **not in files**, and
> are rotated when the platform issues a replacement."

That was true of the pre-Deviation-3 design. It is now false in the specific way it is
phrased: secrets live in `C:\ProgramData\media-system\secrets.dat`, a DPAPI-encrypted
**file**. The encryption is real and the ACL is correct — but "not in files" is precisely
wrong, and "operating system credential store" names a Windows API this system deliberately
stopped using.

This matters more than an ordinary stale comment: **it is a security claim in a legal
document that TikTok's app reviewers will read as part of the audit this site exists for.**
A reviewer who checks it finds the statement untrue.

**Fix:** describe what actually happens — encrypted at rest with the Windows DPAPI machine
key, in a file restricted to system administrators and the operator; never in source control
and never on this website. That is both true and stronger-sounding than the false version.

---

### CR-04 — FIXED & REDEPLOYED — The Terms contradict themselves about whether the governing jurisdiction is settled

**`site/terms/index.html:29-33` vs `:193-199`** — **live and public.**

The notice at the top uses governing jurisdiction as its own example of what must be left
blank:

> "Naming a governing jurisdiction or a registered entity we have not actually settled would
> be a false statement, which is worse than an obvious gap."

Sixteen lines later, §14 states unconditionally that the terms are governed by the laws of
Malta with exclusive jurisdiction of the Maltese courts.

One of the two is wrong. Given the operator confirmed the Maltese registered address today,
the jurisdiction is evidently settled and **the notice is stale** — confirmed structurally:
the `.placeholder` CSS class (`site/assets/style.css:130-137`) is used on **no** shipped
page, so nothing is "highlighted in yellow" any more. `site/index.html:39-43` and
`site/privacy/index.html:29-34` carry the same stale banner.

A document that disclaims its own contents is worse than one that simply states them.

**Fix:** remove the three stale banners. If any item genuinely remains unsettled (the
registered company number is never stated anywhere on the site), mark that one item with the
existing `.placeholder` class instead of disclaiming the whole document.

---

### CR-05 — FIXED — REQ-002's AI-disclosure flag can be silently switched off, and the port contract does not carry it at all

**`connectors/fakes/fake_tiktok.py:157-187` and `connectors/ports.py:113-115`**

`build_post_info()` ends with `post_info.update(overrides)`, which accepts any key —
including `is_aigc`. `build_post_info(title, is_aigc=False)` succeeds silently. The function
already rejects an override of `privacy_level`, so the guard pattern exists and simply was
not applied to the one field an invariant depends on.

Worse: `PublisherPort.publish(content_item_id, channel_id, asset_path)` has **no `post_info`
parameter**. The field REQ-002 makes mandatory on every published item is not part of the
Protocol that Phase 2's live adapter will be typed against. Nothing in the repo wires
`build_post_info()` into `publish()`.

REQ-002 is an invariant: *"Every published item sets the platform's AI-disclosure flag …
Never build logic that hides or minimizes AI use."* Non-disclosure is the only documented
distribution penalty in this space `[V]`. `is_aigc` is the transcribed field name `[V]`, and
SPIKE-002 recorded that REQ-002's TikTok half is a one-field assertion — which is exactly why
that one field must not be optional.

**This lands directly on D-29's open gate.** Phase 2 was already required to confirm the
bridge provider exposes the AI-disclosure flag. It should also carry the flag through the
port contract rather than leaving it to a helper a caller may bypass.

**Fix:** reject an `is_aigc` override the way `privacy_level` is rejected, and fold
`post_info` into `PublisherPort.publish()` before Phase 2 types an adapter against it.

---

## Warning

| # | Location | Finding |
|---|---|---|
| WR-01 | `requirements.txt:17-23` | **The comment is false and has already caused one wrong change.** It claims `claude-agent-sdk==0.2.144` "does not exist on PyPI (the index tops out at 0.2.143)". Verified false: `pip index versions` lists 0.2.144 as the latest, and it is the version installed. An executor previously believed this comment and downgraded the pin; a reviewer just filed it as a Critical for the same reason. Delete the comment — the pin is correct. |
| WR-02 | `orchestrator/agent_stage.py:123-231`, `state_machine.py:644` | `resume_run` holds one of five pooled connections for the entire duration of a stage body — including a multi-minute Claude Agent SDK call — while `_Heartbeater` needs a *separate* connection every 30s and swallows failure (`except Exception: pass`). Under Phase 2+ concurrency the pool can be consumed by stage bodies, heartbeats then silently fail to renew, and the reaper reaps a stage that is still running. Not triggerable in Phase 1 (no stage does I/O), but the wiring is in place. |
| WR-03 | `state_machine.py:294-321`, `:324-369` | `complete_stage`/`fail_stage` have no `AND status = 'running'` predicate, unlike `claim_stage` which is a real CAS. A double-transition silently overwrites `output_json`/`error` and inserts a second spurious `dead_letter` row instead of failing loudly. Correctness rests on unenforced caller discipline the module's own docstring warns about. |
| WR-04 | `ops/install_service.ps1:349` | `$account` is never assigned anywhere; PowerShell interpolates it to empty inside the here-string. The final install summary prints `Account:` followed by nothing — the single operational detail an operator checks first when debugging a LocalSystem/DPAPI problem, in the file whose whole purpose is to prevent that confusion. |
| WR-05 | `notify/telegram.py:158,235` | Still says "Windows Credential Manager" — the store D-22 stopped using. An operator troubleshooting a live paging failure is told to look in the Credential Manager GUI, where they will find nothing. (The same class of staleness in `db/client.py` and `tests/conftest.py` was fixed earlier today; this instance was missed.) |
| WR-06 | `ops/secrets.py:208-220` | `_load()` → mutate → `_save()` has no lock or CAS. Two concurrent writers both read the same base state and the last `_save()` silently discards the other's write — a stored secret vanishing with no error, from the store whose entire job is to be loud about that. |
| WR-07 | `tools/hooks/invariants_guard.py:50`, `agents/options.py:85,212` | The REQ-008 defenses are keyed to today's tool **names** (`Write\|Edit\|MultiEdit\|NotebookEdit`) and today's path **keys** (`file_path`/`notebook_path`/`path`). A future MCP write tool with a different name and a different path key is invisible to both the hook matcher *and* the allowlist validator simultaneously. Not a path-spelling bypass — a tool shape the guard was never wired to see. |
| WR-08 | `tools/hooks/invariants_guard.py:60-76` | `_canonical()` joins a relative path against the hook's `cwd` only when `cwd` is truthy. If the SDK ever omits it, a relative path silently resolves against the orchestrator's own `os.getcwd()`. The module's docstring identifies this exact hazard in both directions but only closes half of it; "no cwd + relative path" should deny rather than guess. |
| WR-09 | `tests/test_session_boundaries.py:39` | `SCANNED_TABLES` omits `agent_runs`, which already has a `session_id TEXT` column — while the file claims "no column in any ops table" and its docstring promises a future migration would be caught "without anyone remembering to update the test". Worse, that column's own schema comment (`002_full_schema.sql:599-604`) describes storing the **raw** session id for forensics, which contradicts `agent_stage.py:30-43`, which stores only `sha256(...)[:16]` precisely to avoid that. **Two artifacts disagree about REQ-031 and nothing enforces which wins.** No production code writes that table yet, so there is no live violation — but the first writer that follows the schema comment breaks the invariant into a table the tripwire never looks at, and every test keeps passing. |
| WR-10 | `tests/test_secrets_store.py:141-149`, `tests/test_service_setup.py:108-116` | Two tests assert that phrases appear in source prose (`"DevicePasswordLessBuildVersion"`, `"WHAT WOULD MAKE THIS WRONG"`, `"dpapi"`, `"localsystem"`). Exactly the anti-pattern `test_permission_discipline.py`'s own docstring argues against. They would pass with `CRYPTPROTECT_LOCAL_MACHINE` removed, and fail on a harmless copy-edit. Both files carry strong behavioural checks alongside, so this is additive noise — but it must not be counted as evidence the property holds. |
| WR-11 | `connectors/fakes/fake_tiktok.py:97-100` | **D-08 inverse violation.** The comment says SPIKE-002 "transcribed the OAuth error string style (`invalid_grant: …`)". It did not: the README contains no OAuth error string, and `invalid_grant` appears only in the spike's own invented `mock_tiktok.py`. The `invalid_params` claim cites `01-RESEARCH.md`, whose own line is an illustrative example, not a transcription — attributing it there moves the invention one hop away rather than grounding it. The payload is correctly marked `PLACEHOLDER`, so nothing downstream is corrupted; the *justification text* overstates its own provenance, which is the failure D-08 exists to prevent. |
| WR-12 | `.gitignore:1` | "secrets never land in the repo -- they live in Windows Credential Manager (D-22)" — pre-deviation. Low risk, wrong signpost. |

---

## Info

- **IN-01** `connectors/fakes/fake_tiktok.py:40-46` — docstring still says the adapter choice
  "is explicitly deferred… Phase 1 commits to none of them." Superseded by D-29 (`bridge`).
- **IN-02** `site/assets/style.css:130-137` — `.placeholder` is dead CSS, unused on every
  shipped page. Related to CR-04; the honest use is to mark the one genuinely unsettled item
  (registered company number, stated nowhere on the site).
- **IN-03** `connectors/fakes/fake_notification.py` — `page()` behaves identically under
  `fail_mode="none"` and `"partial_write"`. Deliberate and well-justified (no id-bearing body
  to corrupt), but it means one cell of the `FAIL_MODES × fakes` matrix is vacuous. Worth a
  note in `tests/test_fakes.py` so matrix coverage is not mistaken for behavioural coverage.
- **IN-04** `requirements.txt:29` — `supabase==2.31.0` is pinned but imported nowhere.
  Intentional forward-provisioning, disclosed in its own comment; tracked so it does not
  bit-rot before the phase that needs it.
- **IN-05** `ops/verify_service_secret.py` — `keyring_backend` field name is a known,
  previously accepted cosmetic leftover. Recorded, not re-litigated.

---

## Rejected finding — recorded rather than dropped

**"`requirements.txt` pins a non-existent version; `pip install -r requirements.txt` will
fail." — submitted as Critical, REJECTED.**

Checked directly: `pip index versions claude-agent-sdk` reports 0.2.144 as the latest
available version, and `pip show` confirms 0.2.144 is what is installed and running. The
install command works.

The reviewer trusted the in-file comment over the package index — which is precisely what the
comment is engineered to make a careful reader do. That is why the comment is still a real
finding (WR-01), just an inverted one: **the pin is right and the comment is wrong.** This is
the second time that comment has produced a wrong conclusion; the first cost a downgraded
pin that had to be restored.

Recorded here so the same Critical is not re-filed by the next reviewer.

---

## Verified sound — not padding, worth knowing

Substantial areas were checked hard and found genuinely clean:

- **The DPAPI ctypes marshalling itself** — `_Blob.of`, argtypes, `LocalFree` called exactly
  once per allocation in a `finally`, every Win32 return value checked, no double-free, no
  leak, no plaintext to disk or temp file. The bug (CR-02) is in *when hardening runs*, not
  in the crypto.
- **`db/outbox.py`** — matches its contract precisely; the unique index does double duty as
  durable marker and concurrency mutex, verified by walking the exception paths.
- **`db/spend_guard.py`** — genuinely fails closed; `SpendCapNotConfigured` subclasses
  `SpendCapExceeded` so no call site can treat "unconfigured" as "unlimited". All `Decimal`,
  no float leakage. Checked before the stage is claimed.
- **`claim_stage`** — a real single-statement compare-and-swap; two claimants cannot both win.
- **SQL** — no f-string or `.format()` SQL anywhere; every query parameterized.
- **`ops/backup.py`** — credential columns store only a `credential_ref` pointer, so a CSV
  backup cannot leak a secret; retention matches an exact timestamp pattern and requires
  `is_dir()`, so it cannot delete what it did not create.
- **`notify/telegram.py`'s token-leak filter** — installed at import before any call is
  possible, rewrites `record.msg` *and* clears `record.args`, regex matches the real token
  shape.
- **`site/callback/index.html`** — `textContent` throughout, no `fetch`/XHR/beacon/img-ping,
  nothing written to storage, and `connect-src 'none'` structurally blocks a future careless
  edit from exfiltrating.
- **The test suite** — genuine negative controls throughout (`test_the_scan_would_catch_a_leak`,
  `test_the_hardcoded_amount_check_would_actually_catch_one`, …), a real `TerminateProcess`
  kill in `test_crash_resume.py`, real DPAPI round trips in `test_secrets_store.py`,
  AST-based tripwires chosen over grep specifically so they cannot match their own comments.
  No assertion-free tests, no fixed-`sleep` flakiness, no cross-test state leakage.
- **The Maltese address** — byte-verified as `U+0127`, correct across all three pages, all
  declaring UTF-8.

---

## The pattern worth carrying into Phase 2

Four of the five Criticals are **documentation or contract drifting away from code that
changed underneath it**: a threat row, a privacy policy, a terms notice, a dependency comment
— each written accurately, each later falsified by a change nobody propagated. The fifth
(CR-01) is a precedence bug hidden by tests that only ever exercised the easy ordering.

None of it was sloppiness. It is what happens when a system is revised faster than its
descriptions, and it is the same failure that let the test suite sit broken for a day while
every document said 502 passing. **Where code and prose disagree, the code is the fact.**

---

## Outcomes — what was fixed, what was deferred, and why

### Fixed (11)

| Finding | Fix | Regression test |
|---|---|---|
| CR-01 | `sync_run_status` tests `failed` first; precedence reasoning written into the docstring | `test_a_failure_BEFORE_the_last_stage_still_reports_failed` — asserts `find_active_run` is None afterwards, i.e. the pipeline can still be scheduled. Mutation-verified. |
| CR-02 | Hardening is unconditional on every write | `test_a_pre_existing_directory_is_still_hardened_before_a_secret_lands`. Mutation-verified. |
| CR-03 | Policy describes OS-encryption-at-rest restricted to administrators; redeployed and re-fetched | `test_no_superseded_security_claims` — ties the policy's security prose to the implementation. Mutation-verified. |
| CR-04 | Three stale banners removed; `HEDGE_PHRASES` extended to cover them | The existing `test_no_leftover_hedging_beside_filled_values` now catches this class. |
| CR-05 | `is_aigc` override refused; `post_info` required on `PublisherPort.publish`; re-checked at the boundary | `test_the_ai_disclosure_flag_cannot_be_turned_off`, `test_publish_refuses_a_post_info_that_does_not_disclose`, `test_post_info_is_on_the_port_contract_not_just_the_fake`. Mutation-verified. |
| WR-01 | False SDK comment replaced with the verification command | — |
| WR-04 | `Account:` prints `LocalSystem` instead of blank | — |
| WR-05 | `notify/telegram.py` **and** `db/client.py` name the real store | — |
| WR-12 | `.gitignore` signpost corrected | — |
| IN-01 | `fake_tiktok` docstring records D-29 and why the alternatives lost | — |

### Deferred, deliberately (6)

| Finding | Why it is not fixed here |
|---|---|
| WR-02 pooled connection held across an SDK call | Not triggerable in Phase 1 — no stage does I/O. The right fix is a connection-lifetime change in `run_agent_stage`, which belongs with the phase that first makes agent calls. **Phase 5 must not add agent stages without it**, or the reaper can reap a live stage. |
| WR-03 `complete_stage`/`fail_stage` lack a CAS guard | A real hardening, but it changes state-machine semantics on paths every current caller uses correctly. Worth doing deliberately with its own test, not folded into a review-fix pass. |
| WR-06 secret-store read-modify-write race | Single-operator desktop, secrets stored by hand. Worth a lock, not worth destabilising the store today. |
| WR-07 guards keyed to today's tool names | Not exploitable now — Phase 1 ships no such tool. **This is a Phase 2 gate:** the first MCP or custom write-capable tool added must extend `_PATH_KEYS` and `FORBIDDEN_ALLOWLIST_TOOLS`, or REQ-008 silently stops covering it. |
| WR-08 `_canonical` cwd fallback | Reachability unproven from the file alone. Verify against the SDK's actual hook payload before changing behaviour — guessing here risks denying legitimate writes. |
| WR-09/WR-10 test findings | WR-09 needs the `agent_runs.session_id` contradiction **decided** (raw id for forensics, per the schema comment, vs fingerprint-only, per `agent_stage.py`) before a test can encode either. That is a REQ-031 scope question, not a test bug. WR-10's prose tests are additive noise beside strong behavioural checks; removing them is cosmetic. |

**The deferred items are not a backlog to forget.** WR-02 and WR-07 are both *gates on later
phases* — each is harmless today precisely because the thing that would trigger it does not
exist yet, and each becomes live the moment that phase adds it.
