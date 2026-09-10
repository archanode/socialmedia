---
phase: 07-dashboard-graduation-and-hardening
reviewed: 2026-09-08T00:00:00Z
depth: deep
files_reviewed: 31
files_reviewed_list:
  - dashboard/__init__.py
  - dashboard/app.py
  - dashboard/auth.py
  - dashboard/main.py
  - dashboard/routes/approvals.py
  - dashboard/routes/backups.py
  - dashboard/routes/graduation.py
  - dashboard/routes/health.py
  - dashboard/routes/home.py
  - dashboard/routes/performance.py
  - dashboard/static/dashboard.js
  - dashboard/static/htmx.min.js
  - dashboard/templates/base.html
  - dashboard/templates/index.html
  - dashboard/templates/approvals_row.html
  - dashboard/templates/graduation_section.html
  - dashboard/templates/health_section.html
  - dashboard/templates/performance_section.html
  - ops/graduation.py
  - ops/reporting.py
  - ops/health.py
  - ops/backup.py
  - ops/submit.py
  - ops/install_service.ps1
  - ops/verify_service_secret.py
  - publish/orchestrator.py
  - db/client.py
  - db/migrations/017_autonomy_level.sql
  - tests/test_dashboard_csrf.py
  - tests/test_dashboard_approvals.py
  - tests/test_dashboard_graduation.py
findings:
  critical: 4
  warning: 13
  info: 4
  total: 21
status: issues_found
fixed:
  at: 2026-09-08
  scope: "the four Criticals, plus WR-10 which shares CR-02's root cause"
  criticals_fixed: 4
  warnings_fixed: 1
  commits:
    - "CR-02 -> e79ffe2 (also closes WR-10)"
    - "CR-03 -> 8644be7"
    - "CR-04 -> eb5ecb4"
    - "CR-01 -> fd74eaf"
  verification: >
    Blast radius (07-VALIDATION.md's 18 modules plus tests/test_service_setup.py):
    607 passed, 0 failed, 8:18. Every new assertion was run against the pre-fix
    source first and observed RED -- see each finding's Disposition below.
    Gates were run in this session's existing worktree checkout
    (.claude/worktrees/g-02-2-capsys-token-tests), i.e. the tree these commits
    are on, not a separate throwaway one, so the numbers are reproducible from
    the tree a reader is looking at.
---

# Phase 7: Code Review Report

**Reviewed:** 2026-09-08
**Depth:** deep (cross-file: approval path traced dashboard → `ops.submit` → `publish.orchestrator` → `db.outbox`; scanner tests read as source)
**Files Reviewed:** 31
**Status:** issues_found

## Summary

The phase's headline claims hold up under trace: `_finalize_decision` really is one
transaction reached by both approval origins; the payload fingerprint really does take the
same branch on absence and mismatch (`ops/submit.py:1413`); `verify_restore` really does
refuse a vacuous restore; the dashboard really is inside `PRODUCTION_PACKAGES` now, named
file-by-file rather than by rglob alone. Those were the four places most likely to be
theatre and none of them is.

The defects are one layer out from those, and three of the four Criticals share a shape
this phase should recognise: **a control that reads correct and does not enforce the
property it names.**

- **A seventh vacuous check (CR-01).** `-VerifyOnly` — the gate that must pass before the
  D-56 dashboard service is installed — prints `PASS` on the strength of the
  *orchestrator's* canary event from August. It scans the last 20 `service.secret_check`
  events with no service name and no freshness bound, and the nssm `start` that was
  supposed to produce a fresh one is unchecked. Installing a brand-new service and running
  its safety gate examines nothing about that service.
- **A rejected approval can still be published from the dashboard (CR-02).**
  `resolve_pending_approval` deliberately omits the `decided_at IS NULL` guard and
  justifies it by pointing at `AlreadyPublished`. That reasoning covers a replay of an
  approval that already *published*. It does not cover one that was **rejected** — nothing
  was published, so nothing refuses, and `_finalize_decision` unconditionally rewrites
  `decision = 'approved'`.
- **`needs_operator` is rendered as "Publish failed" with a Retry button (CR-03)** — the
  one publish outcome whose entire meaning is "we do not know", presented as a definite
  negative alongside the action that duplicates a post on a live brand page.
- **The wildcard denylist is incomplete (CR-04).** `DASHBOARD_HOST=::0` resolves to `::`
  and is not in `_WILDCARDS`, so D-57's "the only authentication" can be removed through
  the override the docstring says cannot remove it. The test enumerates exactly the three
  spellings the implementation already lists.

Evidence discipline for this report: every finding below is **VERIFIED** — read in the
cited source, and where behaviour depends on another module (`begin_intent`,
`publish_item`, `submit_variant`, the `post_scores` PK, socket resolution of `::0`) that
module was opened and read too, or measured. No test suite was executed, per the phase
constraint. Where a claim is reasoned rather than read, it is marked **INFERRED** inline.

---

## Critical Issues

### CR-01: The `-VerifyOnly` service canary passes without the service ever running — the seventh vacuous check

**File:** `ops/verify_service_secret.py:227-266`, `ops/install_service.ps1:405-473`

**Issue:** VERIFIED. `report()` selects the last 20 `service.secret_check` events and
returns `PASS` if **any** of them has `ran_under_service AND readable`:

```python
"SELECT ts, detail FROM events WHERE category = 'service.secret_check' "
"ORDER BY id DESC LIMIT 20"
...
service_seen = service_seen or (
    detail.get("ran_under_service") and detail.get("readable")
)
```

There is no service name in the event (`run_canary` → `context_report()` records username,
session id, pid, executable — never which service invoked it) and no time bound. So when
the operator follows 07-OPERATOR-ACTIONS item 1 and runs

```
.\ops\install_service.ps1 -ServiceName MediaSystemDashboard -EntryModule dashboard.main -VerifyOnly
```

the gate prints "PASS: a SERVICE-context run read the secret" on the strength of the
**orchestrator's** canary run from 2026-08-24. It is structurally incapable of saying
anything about `MediaSystemDashboard`.

Two things make this worse rather than theoretical:

1. `ops/install_service.ps1:410` starts the canary with a bare call whose exit code is
   never checked — `& $script:Nssm start $ServiceName | Out-Null`. Every other nssm call in
   the script goes through `Invoke-Nssm`, which fails on non-zero. If the new service does
   not start at all, the script sleeps 12s, stops nothing, and goes straight to the report.
2. The report is the script's exit code (`exit $verdict`, line 473), so a wrapper or an
   operator reading "PASS" gets a green gate for an unverified deployment — the exact
   D-19 × D-22 failure the module's own docstring says it exists to prevent, now reachable
   because D-56 introduced a second service that the gate cannot distinguish.

This is the same shape as the six vacuous checks the phase already found: a green command
that asserts nothing about the thing under test, and does not announce itself.

**Fix:** Scope the canary to the run that just happened. Two changes, both small:

```python
# ops/verify_service_secret.py -- record WHICH service, and WHEN
result = {
    ...
    "service_name": os.environ.get("MEDIA_SERVICE_NAME"),   # set by the installer
    **context_report(),
}

def report(service_name: str | None = None, max_age_minutes: int = 30) -> int:
    rows = conn.execute(
        "SELECT ts, detail FROM events WHERE category = 'service.secret_check' "
        "  AND ts > now() - make_interval(mins => %s) "
        "ORDER BY id DESC LIMIT 20",
        (max_age_minutes,),
    ).fetchall()
    ...
    service_seen = service_seen or (
        detail.get("ran_under_service")
        and detail.get("readable")
        and (service_name is None or detail.get("service_name") == service_name)
    )
```

```powershell
# ops/install_service.ps1 -- the canary must actually start, and must identify itself
Invoke-Nssm set $ServiceName AppEnvironmentExtra `
    "$SubagentDepthVar=$SubagentDepth" "$SubagentConcurrentVar=$SubagentConcurrent" `
    "MEDIA_SERVICE_CONTEXT=1" "MEDIA_SERVICE_NAME=$ServiceName"
...
Invoke-Nssm start $ServiceName        # not a bare call: a canary that never started is a FAIL
...
& $VenvPython -m ops.verify_service_secret --report --service $ServiceName
```

**Disposition: FIXED** — commit `fd74eaf`.

`context_report()` records `service_name` from a new `MEDIA_SERVICE_NAME`, set by
the installer beside `MEDIA_SERVICE_CONTEXT`. `report(service_name, max_age_minutes)`
requires an EQUAL match plus a 30-minute window, and the match is equality **or
nothing** — every event written before this has no `service_name`, so an
accommodating `recorded is None or recorded == asked` would make the whole
historical table count as proof about whatever service is asked next. Same
absence-is-not-evidence asymmetry `ran_under_service` was rewritten for in
August. The failure message now distinguishes "no recent service run at all"
from "a recent service run, but from a DIFFERENT service".

`install_service.ps1:410`'s bare start is routed through `Invoke-Nssm`. `Fail`
exits and PowerShell unwinds an exit through `finally`, so the restore still
runs on that path.

**RED confirmed** against the pre-fix source, behaviourally rather than by a
missing symbol: with a single 15-day-old MediaSystemOrchestrator event as the
only row in `events`, the old `report()` printed *"PASS: a SERVICE-context run
read the secret"* and exited **0** for a MediaSystemDashboard install. Post-fix
the same table exits 1. The PowerShell half went RED on
`assert 'Invoke-Nssm start $ServiceName' in code`.

Tests: `tests/test_service_setup.py::test_the_canary_must_actually_start_and_must_name_itself`,
`::test_the_report_does_not_pass_one_service_on_another_services_canary`,
`::test_the_report_does_not_pass_on_a_canary_that_names_no_service`,
`::test_the_report_does_not_pass_on_a_stale_canary`,
`::test_a_fresh_matching_unreadable_canary_is_still_not_a_pass` (the negative
control: right service, right age, unreadable secret — still not a pass), and
`::test_the_canary_records_which_service_it_ran_as`, which pins the field the
report filters on against the code that writes it so the two halves cannot
drift into a gate that never passes.

---

### CR-02: A rejected approval can be published from the dashboard, and its audit row is rewritten to say it was approved

**File:** `ops/submit.py:1362-1414`, `publish/orchestrator.py:410-438`, `publish/orchestrator.py:520-536`

**Issue:** VERIFIED by reading all three sites end to end.

`resolve_pending_approval` looks the row up with `pending_only=False` and **never inspects
`approvals.decision`**:

```python
states = _approval_states(conn, approval_id=approval_id, pending_only=False)   # :1398
if not states: raise LookupError(...)
state = states[0]
...
actual = _fingerprint(state)                                                   # :1412
if not expected_fingerprint or expected_fingerprint != actual: ...             # :1413
```

Its docstring justifies the missing guard explicitly:

> The approval row is looked up WITHOUT requiring `decided_at IS NULL`, which looks like a
> missing guard and is the opposite. […] letting a replayed click travel the real path
> means `publish.guard`'s `AlreadyPublished` refuses it

That argument is sound for an approval that **already published** — there is a
`publications` row and the guard refuses. It does not hold for one that was **rejected**.
`approve_and_begin` writes `decision = 'rejected'` (`publish/orchestrator.py:522-526`) and
raises `NotApproved`; nothing is published, no `publications` row exists, no intent marker
exists, and `submit_variant` does not update `content_items.status` on that path
(`ops/submit.py:813` — `approve_and_begin` is called bare and `NotApproved` propagates out).
`_publishable_variant` reads only the variant and its gates, never the item's status.

So the second click travels the whole path unrefused and reaches
`_finalize_decision`, which does not check what it is overwriting:

```python
conn.execute(
    "UPDATE approvals SET decision = %s, decided_at = now(), "
    "decided_via = %s WHERE id = %s",
    ("approved", decided_via, approval_id),
)                                                     # publish/orchestrator.py:415-419
```

The realistic sequence, all on the operator's own devices:

1. Operator opens `/` on their phone. The queue row renders with a fingerprint in a hidden
   field (`approvals_row.html:47`).
2. Telegram pages them for the same item. They tap **Reject**. `decision='rejected'`, and
   `demote()` runs for every target channel.
3. The stale dashboard tab is still open. They tap **Approve** on it.
4. The fingerprint still matches. `_fingerprint` (`ops/submit.py:1246-1258`) hashes the
   item, variant, caption, asset path and `[channel_id, platform, autonomy_level]` — **not
   the decision**. After migration 017 every channel stores `'gated'` by default, so the
   rejection's demotion is a no-op on the value and the hash is byte-identical.
5. The rejected post publishes to the live brand channel, and the `approvals` row now reads
   `decision='approved', decided_via='dashboard'` — the human's "no" is gone from the record.

"Approve what was shown" guards the payload and not the decision, and the decision is the
half a human actually made. No test covers this: `tests/test_dashboard_approvals.py:324`
(`test_a_replayed_approval_is_refused_by_the_existing_guard`) exercises only the
already-published replay, and the string `rejected` does not appear anywhere in that module.

**Fix:** Refuse a decided approval at the chokepoint — not in the route, where it would be
the reimplementation the docstring correctly rejects, but inside
`resolve_pending_approval` where every origin reaches it, and make `_finalize_decision`
refuse to overwrite a decision:

```python
# ops/submit.py, immediately after `state = states[0]`
decision = conn.execute(
    "SELECT decision FROM approvals WHERE id = %s", (approval_id,)
).fetchone()[0]
if decision == "rejected":
    log_event(conn, "publish.refused", reason="already_rejected",
              approval_id=approval_id, content_item_id=content_item_id)
    raise VariantNotPublishable(
        f"approval {approval_id} was REJECTED. Nothing was published. A rejection "
        f"is a decision, not a stale row -- resubmit the item if it should go out."
    )
```

```python
# publish/orchestrator.py::_finalize_decision -- never rewrite an existing decision
updated = conn.execute(
    "UPDATE approvals SET decision = %s, decided_at = now(), decided_via = %s "
    "WHERE id = %s AND decision IS NULL",
    ("approved", decided_via, approval_id),
).rowcount
```

and let the already-published replay path read the existing decision rather than
overwriting `decided_at`/`decided_via` (see WR-10).

**Disposition: FIXED** — commit `e79ffe2`, which also closes **WR-10**.

Both halves, as suggested, with one deliberate strengthening. The guard in
`resolve_pending_approval` is an **allowlist**, not `if decision == "rejected"`:
`decision IS NULL` is the only value that proceeds, and rejected, approved, an
unrecognised vocabulary (`approvals.decision` is plain TEXT with no CHECK) and a
decision that could not be READ at all all raise the same named
`ApprovalAlreadyDecided`. A denylist of bad decisions is the permissive default
T-06-15 already cost this project, one field along. `_finalize_decision`'s UPDATE
grows `AND decision IS NULL` and refuses on `rowcount == 0`, inside the
transaction so no marker survives — that is WR-10.

`decision` is read in the SAME query as the rest of the payload state rather
than in a second round trip, per the project's no-per-row-chatter constraint,
and is deliberately **not** added to `_fingerprint`: the fingerprint asks "is
this still the post they read?", the decision asks "did they say yes?", and
conflating them would render a rejection as a payload change.

**The fingerprint claim was measured, not assumed.** The report says the hash is
byte-identical across the rejection; the new test asserts it, and it is true —
but only after fixing the fixture. `_seed_channel` seeded `autonomy_level=NULL`,
which no production row has held since migration 017's `DEFAULT 'gated'` plus
backfill. Seeded NULL, the rejection's demotion looks like a payload change and
`PayloadChanged` hides the real hole. That fixture lie is why the suite could
not see this.

**RED confirmed** against pre-fix source: `AssertionError: a REJECTED approval
published`, with the fingerprint assertion passing first (byte-identical, as
claimed).

Tests: `tests/test_dashboard_approvals.py::test_a_rejected_approval_cannot_be_published_from_a_stale_dashboard_tab`
(rejects, asserts the hash is unchanged, approves, asserts `publications` empty,
zero platform calls, no intent marker, the rejection row untouched, and that the
rendered copy carries no Retry), `::test_the_decision_refusal_is_typed_and_names_itself`,
`::test_every_decision_that_is_not_pending_takes_the_same_refusal` (parametrized
over `rejected`, `approved`, `deferred`, `REJECTED` — the last two are the
spellings a denylist would let through), and
`::test_an_unreadable_decision_refuses_exactly_as_a_rejection_does`.
`test_a_replayed_approval_is_refused_by_the_existing_guard` was renamed to
`::test_a_replayed_approval_is_refused_and_does_not_rewrite_the_audit_row` and
gained WR-10's assertion; its docstring now says plainly that the refusal is met
one layer earlier than it used to be, and why that changes nothing it protects.

---

### CR-03: `needs_operator` — the "we do not know if it published" state — is rendered as "Publish failed", with a Retry button

**File:** `dashboard/routes/approvals.py:174-194`, `dashboard/templates/approvals_row.html:64-78`, `:93-98`

**Issue:** VERIFIED. The route splits results on one predicate:

```python
published = [r for r in result.results if r.status == "published"]
failed    = [r for r in result.results if r.status != "published"]   # :175
```

`ChannelResult.status` has four values (`publish/orchestrator.py:220-239`), and one of them
is not a failure:

> `needs_operator` -- known-uncertain. The marker is still set and nothing automatic will
> touch this channel again.

Collapsing it into `failed` produces two false operator-facing statements:

- All-uncertain: `if failed and not published` (line 185) renders
  `error=f"Publish failed: {reason}"`, which lands in the `{% elif error %}` branch of
  `approvals_row.html` — a red line plus **a Retry button** (`:75`).
- Mixed: the success branch prints `{{ failed | length }} channel(s) did not publish — see
  Health before retrying` (`:94-97`) — "did not publish" asserted about a channel where the
  post may well be live.

Reachability is not hypothetical. `publish_item` returns `needs_operator` when a marker
from a previous attempt exists and the adapter has no `published_post_id` probe — and
`publish/orchestrator.py:944-948` records that the **live `ZernioPublisher` deliberately
has no probe**. So: tap Approve → the request dies or the service restarts with the marker
set → tap Retry → probe raises `NeedsOperator` → the dashboard says "Publish failed" and
offers Retry again. The operator's next move is to post it by hand. That is a duplicate
post on a live brand page, arrived at by following the UI's own instruction — the failure
REQ-001 exists to make structurally impossible, re-entered through the copy.

**Fix:** Treat `needs_operator` as its own outcome, never as a failure, and withdraw the
retry affordance for it:

```python
published = [r for r in result.results if r.status == "published"]
uncertain = [r for r in result.results if r.status == "needs_operator"]
failed    = [r for r in result.results
             if r.status not in ("published", "needs_operator")]
```

and render it with its own copy and no Retry — 07-UI-SPEC's rule that an action which
cannot safely be taken is removed rather than disabled:

```jinja
{% if uncertain %}
<p class="error-line" role="alert">
  {{ uncertain | length }} channel(s) are in an UNKNOWN state — the post may or may
  not be live. Do not repost by hand. Resolve with
  <code>python -m ops.publish_recover --list</code>.
</p>
{% endif %}
```

**Disposition: FIXED** — commit `8644be7`. **With a correction to the finding's
reachability claim, recorded rather than quietly dropped.**

The three-way split is as suggested, with Warning-amber rather than Critical-red
(the UI-SPEC's own colour for an unknown state; red *is* the misreading). The
Retry affordance is now gated on an explicit `retry` flag and offered only where
the approval is still PENDING — after CR-02, a second POST on a decided approval
is refused, so an ungated Retry was about to be dead as well as dangerous.
Uncertainty outranks failure, so the MIXED case (channel A unknown, channel B
failed) also gets no Retry: a retry for B is a retry on a row where A may be live.

**The finding says "Reachability is not hypothetical". Traced, it is not
reachable through this route today.** `needs_operator` requires a STALE intent
marker, and `_finalize_decision` calls `begin_intent` for every channel before
`publish_item` runs — so a stale marker raises `AlreadyInFlight` out of the
approval transaction first and the route never reaches the classification. The
operator's real experience in the described sequence is **WR-09's uncaught 500**
("Something went wrong"), not "Publish failed" + Retry. The route code is still
wrong — it mishandles a documented status of the production adapter's own
outcome (`ZernioPublisher` implements no probe by design) — and becomes
operator-visible the moment WR-09 is caught. **WR-09 is therefore the finding to
fix next; it was left per this pass's scope, and it does not share CR-03's root
cause (uncaught exception type vs. collapsed status vocabulary).** The trace is
written into the test helper's docstring, not left in this file only.

**RED confirmed** against the pre-fix route+template, which for a
`needs_operator` result rendered literally
`<p class="error-line" role="alert">Publish failed: no probe available</p>`
followed by `<button type="submit" class="secondary">Retry</button>`.

Tests: `tests/test_dashboard_approvals.py::test_an_unknown_publish_state_is_not_reported_as_a_failure`,
`::test_a_mixed_outcome_offers_no_retry_while_any_channel_is_unknown`, and
`::test_a_genuine_all_channel_failure_still_says_so_and_offers_no_dead_button`
— the last being the control that stops the split from softening a real failure.

---

### CR-04: `DASHBOARD_HOST=::0` binds every IPv6 interface — the wildcard refusal is a denylist with holes

**File:** `dashboard/main.py:51-63`, `:112-121`

**Issue:** VERIFIED, and measured rather than reasoned. `_WILDCARDS` enumerates five
spellings and the docstring claims the IPv6 doors are covered:

```python
_WILDCARDS = frozenset({
    "0.0.0.0", "::", "0:0:0:0:0:0:0:0",
    "0000:0000:0000:0000:0000:0000:0000:0000", "*", "",
})
```

> IPv6's `::` and its fully-expanded form are here because refusing only the IPv4 spelling
> would be a check that reads correctly and stops one of three doors.

Measured on this machine's interpreter:

```
'::0'             -> ('::', 8420, 0, 0)          # the IPv6 wildcard
'::ffff:0.0.0.0'  -> ('::ffff:0:0', 8420, 0, 0)  # the mapped IPv4 wildcard
```

Neither is in the set, so `resolve_host()` returns them and uvicorn binds every interface.
`0::0`, `0::` and `::0000` are the same hole. Under D-57 that does not expose "a little
more" — it removes the dashboard's **only** authentication, and the docstring at
`:107-111` says explicitly that this override must not be an escape hatch from D-57.

The test does not catch it because it mirrors the implementation instead of the property:
`tests/test_dashboard_approvals.py:587` parametrizes over exactly
`["0.0.0.0", "::", "0000:0000:0000:0000:0000:0000:0000:0000"]` — three of the five strings
the code already lists.

**Fix:** Stop denying spellings and start validating the address. `ipaddress` normalises
every spelling to one object, so there is nothing left to enumerate:

```python
import ipaddress

def _is_wildcard(candidate: str) -> bool:
    if not candidate or candidate == "*":
        return True
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        return False          # a hostname; resolved by the stack, not a literal wildcard
    return addr.is_unspecified or (
        addr.version == 6 and addr.ipv4_mapped is not None
        and addr.ipv4_mapped.is_unspecified
    )
```

and re-point the test at the property (`assert _is_wildcard(spelling)` over `::0`,
`0::0`, `::ffff:0.0.0.0`, `0000::0`, plus the existing three) rather than at the constant.

**Disposition: FIXED** — commit `eb5ecb4`.

`_WILDCARDS` is gone. `is_wildcard()` (public, so the property is directly
testable) parses with `ipaddress` and asks whether the address is unspecified,
with the IPv4-mapped case checked explicitly rather than relying on CPython
3.13+'s delegation of mapped properties. Only `""` and `"*"` remain enumerated,
because neither parses as an address. A hostname is deliberately NOT a wildcard;
the short forms that might have snuck through as names (`0`, `0.0`, `0.0.0`,
`00.0.0.0`) were measured on this machine and do not resolve at all.
`_tailscale_ip()`'s result goes through the same predicate — it had no test of
its own, and it is the path that runs on the unattended box.

**The test is rewritten, not extended, and it enumerates nothing the
implementation knows.** It GENERATES candidates from the IPv6 text grammar
(`::` compresses any run of zero groups; each written group pads to 1–4 hex
digits) and keeps the ones `ipaddress` — an oracle that does not import the code
under test — calls unspecified. 114 spellings, with a non-vacuity floor
asserting the generator did not silently produce nothing (`> 50`, plus the four
measured holes by name), and a negative control over five real addresses so the
whole property cannot be satisfied by `return True`.

**RED confirmed** against the pre-fix denylist, behaviourally through the real
`resolve_host`: `DID NOT RAISE WildcardBindRefused` for `::0`, `0::0`, `::0000`
and `::ffff:0.0.0.0`, and `DID NOT RAISE TailscaleUnavailable` for a wildcard
returned by `tailscale ip -4`.

---

## Warnings

### WR-01: The origin check compares against the request's own `Host` header, so DNS rebinding defeats it

**File:** `dashboard/auth.py:116-125`

**Issue:** VERIFIED (mechanism read; exploitability INFERRED from browser behaviour, not
demonstrated here). `own_host` is taken from the request:

```python
own_host = (request.headers.get("host") or "").lower()
for header in ("origin", "referer"):
    ...
    if raw.lower() == "null" or _host_of(raw) != own_host:
```

An attacker who controls DNS for a name they rebind to the dashboard's tailnet address gets
`Origin: http://evil.example` **and** `Host: evil.example` — the two match, the check
passes, and because the page is then same-origin with the dashboard it can `GET /`, read
the token out of `<body hx-headers=...>`, and POST an approval. The app registers no
`TrustedHostMiddleware` and no Host allowlist. D-57 makes this the whole security model,
and 100.64.0.0/10 is not in the address space browsers treat as private for Private Network
Access, so the usual mitigation does not apply here.

**Fix:** Compare against the address this process actually bound, which is already known:

```python
from dashboard.main import resolve_host   # cached at startup, not per request
ALLOWED_HOSTS = {resolve_host(), f"{resolve_host()}:{resolve_port()}"}
...
if _host_of(raw) not in ALLOWED_HOSTS: raise HTTPException(403, "csrf_origin_mismatch")
```

and add `TrustedHostMiddleware(allowed_hosts=[...])` in `dashboard/app.py` so a request
whose `Host` is not ours is refused before any handler.

### WR-02: "The whole dashboard works with scripting off" is false — every action 403s

**File:** `dashboard/templates/base.html:11-14`, `dashboard/auth.py:104-113`

**Issue:** VERIFIED by trace. base.html claims:

> Every form below is also a real `<form>` with a real action, so the whole dashboard works
> with scripting off; htmx upgrades it to partial swaps rather than being what makes it
> function.

The CSRF token is carried **only** by `hx-headers` on `<body>` (`:26`), which is htmx —
i.e. script. With scripting off the plain form POST carries no `X-CSRF-Token`,
`require_csrf` refuses on absence, and the operator gets a bare `403 csrf_token_invalid`
page. The explanatory banner is also unreachable, because it is drawn by `dashboard.js`.
So the no-script path is not a degraded path, it is a dead one — and the comment asserting
otherwise is the kind of claim that gets trusted during an incident.

**Fix:** Either add the token as a hidden field in every state-changing `<form>` and accept
it from either source in `require_csrf`, or delete the progressive-enhancement claim and
say plainly that htmx is required. The first is four lines and keeps the property:

```jinja
<input type="hidden" name="csrf_token" value="{{ csrf_token }}" />
```
```python
supplied = request.headers.get(CSRF_HEADER)
if supplied is None and request.method == "POST":
    form = await request.form()          # requires an async dependency
    supplied = form.get("csrf_token")
```

### WR-03: An approval whose channels are all `unattended` becomes permanently invisible and unresolvable

**File:** `ops/submit.py:1326-1332`, `:1336-1350`

**Issue:** VERIFIED. `_approval_states` strips unattended channels from every row, and
`pending_approval_rows` then drops any row left with none:

```python
"channels": [c for c in channels if c.get("autonomy_level") != UNATTENDED],
...
if not state["channels"]:
    continue
```

But nothing publishes such an item either: `submit_variant` routes **every** channel
through `approve_and_begin` (`ops/submit.py:813`), so an item whose Telegram poll window
expired leaves an `approvals` row with `decision IS NULL` forever. Promote a channel and
every pending approval on its asset silently leaves the queue, is never published, and is
never surfaced anywhere — fail-closed, but silently stuck work with no operator-visible
trace.

**Fix:** Render the row rather than dropping it, with its own state (`No gated channel
remains — this item cannot be approved here`), or add a `health` check for approvals
pending beyond a window. Dropping the row is the one option that leaves nobody informed.

### WR-04: Two source sites and one operator-facing error assert that unattended channels publish at submit time — they do not

**File:** `ops/submit.py:1327-1331` (comment), `ops/submit.py:1449-1454` (message)

**Issue:** VERIFIED against the code path. Both say:

> An `unattended` channel published at submit time without asking, so re-offering it here
> would invite the operator to approve something already live

> `approval {id} has no gated channel left to publish to. Every active channel on this
> asset is 'unattended', so the post was published at submit time without asking.`

`submit_variant` (`ops/submit.py:813`) and `run_submit` (`:1043`) both call
`approve_and_begin` unconditionally for the whole publishable set. No code path publishes
an unattended channel without asking — which is exactly what
`dashboard/templates/graduation_section.html:39-46`, `.planning/WINDOWS.md` #45 and the
07-VERIFICATION gap all say. Two artifacts in the same phase state opposite facts about
the publish path, and the one an operator sees during an incident is the false one: it
claims a post is **live** when nothing was published. That is the CLAUDE.md
evidence-discipline failure (an unverified claim promoted to a fact in a comment, then
into a user-visible string) landing on the single most consequential question this system
answers.

**Fix:** Correct both to the real behaviour and reference WINDOWS #45:

```python
f"approval {approval_id} has no gated channel left to publish to. Every active "
f"channel on this asset is `unattended`, and unattended publishing is NOT WIRED "
f"(WINDOWS #45) -- nothing was published, here or at submit time. Force-gate a "
f"channel from the Autonomy panel to make this item approvable."
```

### WR-05: The production-DSN guard fails OPEN when the production secret cannot be read

**File:** `db/client.py:224-240`

**Issue:** VERIFIED.

```python
production = _ops_secrets.get_secret(KEYRING_DB_URL_ENTRY)
if not production:
    _logging.getLogger(__name__).warning(... "proceeding because there is no production "
                                             "connection string here to collide with" ...)
    return
```

This is the only thing standing between `restore_backup` — whose first act against its
target is `DROP SCHEMA ... CASCADE` — and production. `get_secret` returning falsy is
evidence about the *read*, not about the *store*: an ACL change, a corrupted DPAPI blob, a
renamed entry or a process running as an unexpected principal all produce `None`, and on
this machine the scratch entry and the production entry live in the same store, so a read
failure for one is a strong reason to distrust the comparison, not to skip it. The comment
is honest that the check is being skipped; the behaviour is still the permissive direction
in a guard whose stated job is data loss.

**Fix:** Refuse instead of proceeding, and let an operator who genuinely has no production
entry pass an explicit override:

```python
if not production:
    raise IsolatedTargetUnsafe(
        f"REFUSING: {KEYRING_DB_URL_ENTRY!r} could not be read, so {entry!r} cannot be "
        f"compared against production. An unreadable production entry is not evidence "
        f"that there is no production database -- it is evidence the store is not "
        f"answering. Set MEDIA_ALLOW_UNCOMPARED_RESTORE=1 to override deliberately."
    )
```

### WR-06: `/backups/verify` has no concurrency guard — two runs share one scratch schema and drop each other's

**File:** `dashboard/routes/backups.py:118-196`, `ops/backup.py:795-825`, `:1136-1141`

**Issue:** VERIFIED by reading both. `verify_now` passes no schema, so every invocation
uses the module constant `SCRATCH_SCHEMA = "restore_scratch"`. `restore_backup` opens with
`DROP SCHEMA IF EXISTS restore_scratch CASCADE` and `verify_restore` ends with
`drop_scratch_schema()` in a `finally`. Nothing serialises them — FastAPI runs sync
handlers in a threadpool, and the operator is looking at a button whose own copy says it is
slow, which is precisely the situation that produces a second tap.

Two concurrent verifies interleave: run B's `DROP` removes the schema run A is loading
into, or run B's `finally` removes the schema run A is about to count. The visible outcomes
range from a confusing error to A's counts being taken over B's data — and the artifact
this writes on success is `restore_verified: true` on a manifest, the one flag an operator
relies on during a recovery.

**Fix:** Take the same Postgres advisory lock the suite already uses, or derive the schema
name per run:

```python
with connect_scratch(schema=schema) as conn:
    if not conn.execute("SELECT pg_try_advisory_lock(%s)", (RESTORE_LOCK_ID,)).fetchone()[0]:
        raise RestoreError("another restore verification is already running")
```

### WR-07: The snapshot manifest is rewritten in place, non-atomically, by an HTTP-triggerable path

**File:** `ops/backup.py:1113`

**Issue:** VERIFIED. `manifest_path.write_text(json.dumps(manifest, indent=2))` truncates
and rewrites the manifest of an existing, previously-good snapshot. An interruption there
(process kill, disk full, Windows Update reboot) leaves a truncated file, and
`_load_manifest` / `backups_context` then classify that snapshot as broken — permanently,
because the JSON is the only index of what the CSVs contain. Before this phase the manifest
was only ever written once, at creation; 07-06 made it rewritable from a button on a phone.
The project already has the write-ahead pattern for exactly this (`connectors/tiktok_oauth.py`).

**Fix:**

```python
tmp = manifest_path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
os.replace(tmp, manifest_path)      # atomic on NTFS
```

### WR-08: Two dashboard tripwires have no non-vacuity floor, and one exempts a whole file on a docstring match

**File:** `tests/test_dashboard_approvals.py:472-500`, `tests/test_dashboard_graduation.py:397-437`

**Issue:** VERIFIED. Both walk `(REPO_ROOT / "dashboard").rglob("*.py")` with **no
assertion that the walk found anything** — unlike their sibling
`tests/test_dashboard_performance.py:587` (`assert paths, "the dashboard package scan found
no files"`) and the template scan at `tests/test_dashboard_csrf.py:431`. A renamed package
or a moved repo root makes both report a clean dashboard.

The first has a second, live hole. Its prose exemption is per-FILE, not per-occurrence:

```python
in_prose = any(needle in doc for doc in docstrings)
if needle in source and not in_prose:
    offenders.append(...)
```

Any docstring anywhere in a module that mentions `begin_intent` makes a **real
`begin_intent(...)` call in that same module invisible** to the scan. The natural way this
tripwire gets violated is by a route that documents what it is doing — i.e. the exemption
fires hardest on the case worth catching. VERIFIED that nothing is exempted *today* (no
`dashboard/**.py` contains any of the three needles), so this is a latent hole rather than
a live bypass.

**Fix:** Add the floor to both, and strip docstrings from the source instead of exempting
files — the pattern `tests/test_dashboard_home.py::code_of` already established:

```python
paths = sorted((REPO_ROOT / "dashboard").rglob("*.py"))
assert paths, "the dashboard package scan found no files -- the scan is broken"
...
body = strip_docstrings_and_comments(source)   # not: exempt the file
if needle in body:
    offenders.append(f"{path.name}: {needle}")
```

and pair each with a negative control that plants a violation in `tmp_path` and asserts the
scan flags it, as `test_the_route_walker_would_catch_an_unprotected_post` does.

### WR-09: A concurrent double-tap on Approve raises `AlreadyInFlight` out of the route as a 500

**File:** `dashboard/routes/approvals.py:127-172`, `db/outbox.py:112-165`

**Issue:** VERIFIED. `begin_intent` deliberately does not swallow the unique-index
collision — it raises `AlreadyInFlight`. Two concurrent approvals of the same row (two
pooled connections; nothing locks the `approvals` row, and `_finalize_decision` takes no
`FOR UPDATE`) both pass the fingerprint check and both call it; the loser's exception is
not in the route's `except` tuple (`PayloadChanged, VariantNotPublishable, LookupError`),
so it escapes as a 500. The operator sees the generic "Something went wrong" banner — and
under fragment-not-status that is the one message the design says should never be the
answer to an operator action. Nothing double-publishes (the marker is the guard), so this
fails closed; the reporting is wrong, not the outcome.

**Fix:** Catch it and say what happened:

```python
except AlreadyInFlight:
    return _render(request, "approvals_row.html", row=_row_for(conn, approval_id),
                   error="This post is already being published — wait, then reload. "
                         "Nothing was published twice.", gone=False)
```

**Disposition: NOT FIXED (out of this pass's scope) — but PROMOTED. Fix this
next.** It does not share a root cause with any Critical (an uncaught exception
type, versus a collapsed status vocabulary), so it was left per scope. It is
nonetheless the highest-value remaining item, because tracing CR-03 showed that
`AlreadyInFlight` — not "Publish failed" — is what the operator ACTUALLY sees
after a crash leaves a marker set: `_finalize_decision` calls `begin_intent`
before `publish_item` runs, so a stale marker aborts the approval transaction
before the publish path is ever reached. WR-09 is therefore not merely a
cosmetic 500 on a concurrent double-tap; it is the reporting for the entire
crash-recovery scenario CR-03 describes, and CR-03's corrected rendering stays
unreachable until it is caught. Note also that with CR-02 in place, a genuine
concurrency loser now hits `ApprovalAlreadyDecided` in some orderings — so the
handler wants both types in its `except`.

### WR-10: A replayed approve rewrites `decided_at` and `decided_via` on an already-decided approval

**File:** `publish/orchestrator.py:415-419`

**Issue:** VERIFIED. `_finalize_decision`'s `UPDATE` has no `WHERE decision IS NULL`. On the
already-published replay path that `test_a_replayed_approval_is_refused_by_the_existing_guard`
exercises, the platform is correctly called once — but the approval row's `decided_at`
moves to `now()` and `decided_via` is overwritten. A dashboard replay of a Telegram
approval rewrites the record to say the dashboard did it, at the wrong time. The
`approve_and_begin_now` docstring names "who approved this, and how" as the property worth
protecting; this is the write that loses it. (Root cause shared with CR-02; listed
separately because the fix is the same `WHERE` clause but the harm is forensic rather than
a publish.)

**Fix:** As in CR-02 — `... WHERE id = %s AND decision IS NULL`, and treat `rowcount == 0`
as "already decided" rather than as success.

**Disposition: FIXED** — commit `e79ffe2`, in the same change as CR-02, because
it is the same `WHERE` clause. Fixed under this pass's "unless a Warning shares
a root cause with a Critical you are already fixing" allowance. `rowcount != 1`
now raises `ApprovalAlreadyDecided` from inside the transaction, so the markers
roll back with it. Proved by the new tail of
`test_a_replayed_approval_is_refused_and_does_not_rewrite_the_audit_row`:
`decision`, `decided_via` and `decided_at` are captured after the first click
and asserted identical after the second, to the microsecond.

### WR-11: A failed performance read renders "No assets yet" and a "None-day cap"

**File:** `dashboard/routes/home.py:61-67`, `dashboard/templates/performance_section.html:30-42`

**Issue:** VERIFIED. `_FALLBACKS["performance"]` is `{"assets": [], "cap_usd": None,
"window_days": None}`. With `cap_unset` undefined and `assets` empty, the section takes the
`{% elif not assets %}` branch and prints:

> **No assets yet** — Spend and performance are tracked per asset. Once the asset roster is
> loaded, every asset appears here with its own spend against the **None**-day cap.

A read that *failed* is rendered as a positive factual claim about the portfolio ("there are
no assets"), plus a `None` where a number belongs. The error line above it says a section
failed, but the section itself contradicts it — and 07-UI-SPEC's whole cold-start argument
is that "no data" and "could not read" must never look the same.

**Fix:** Give the fallback its own flag and branch on it first:

```python
"performance": {"assets": [], "cap_usd": None, "window_days": None,
                "portfolio_spend": Decimal("0"), "portfolio_pct": 0.0,
                "section_failed": True},
```
```jinja
{% if section_failed %}
<p class="error-line" role="alert">Spend and performance could not be read. This panel is
  showing nothing rather than showing a number it is not sure about.</p>
{% elif cap_unset %} ...
```

### WR-12: A malformed graduation threshold raises `ValueError`, which `review_channel` does not catch

**File:** `config/settings.py:805-822`, `ops/graduation.py:578-585`

**Issue:** VERIFIED. `get_autonomy_graduation_thresholds` converts before it validates:

```python
cycles = int(block["min_cycles"])          # ValueError/TypeError on "ten", None-in-a-list, {}
...
rate = float(block[key])                   # same
```

Every *semantic* problem raises `AutonomyGraduationThresholdsNotSet` and every *type*
problem raises `ValueError`. `review_channel` catches only the former, so an operator who
types `min_cycles: "20"` — or `20 posts` — gets an exception out of a scheduled sweep
rather than the documented fail-closed `False`. Secondary: `int(20.9)` silently truncates
to 20, so a fractional cycle count lowers the bar without saying so.

**Fix:** Convert inside the module's own exception type, and reject non-integers rather
than truncating:

```python
try:
    cycles = int(block["min_cycles"])
    rates = {k: float(block[k]) for k in ("pass_rate_threshold", "approval_rate_threshold")}
except (TypeError, ValueError) as exc:
    raise AutonomyGraduationThresholdsNotSet(
        f"autonomy_graduation holds a non-numeric value: {exc}. A threshold that cannot "
        f"be read is not a threshold of zero."
    ) from exc
if cycles != float(block["min_cycles"]):
    raise AutonomyGraduationThresholdsNotSet("min_cycles must be a whole number of cycles")
```

### WR-13: "All systems healthy" is shown for a health run of any age

**File:** `ops/reporting.py:231-265`, `dashboard/routes/health.py:104-113`, `dashboard/templates/health_section.html:35-46`

**Issue:** VERIFIED. `latest_health_run` returns `checked: True` if a `health.checked`
marker exists **at any point in history**, and the panel then renders success-green with
"No open findings as of {{ checked_at }}". The module's own argument for the id-range
window is that a time window "would return NOTHING for a system whose last check was
yesterday — which a panel renders as all-clear, the precise failure the health view exists
to prevent" — but the panel it feeds has the same failure one level up: an orchestrator
that died three weeks ago leaves its last green marker in place, and the operator scanning
at speed reads the colour, not the timestamp. The phase built the machinery to tell
evidence from absence and then let *stale* evidence wear the same green as fresh evidence.

**Fix:** Age the marker in the reader and give the template a third state:

```python
stale = run["checked_at"] < datetime.now(UTC) - timedelta(hours=STALE_HEALTH_HOURS)
return {..., "checked": True, "stale": stale}
```
```jinja
{% elif stale %}
<div class="empty-state empty-state-warning" role="status">
  <h3>Health has not been checked recently</h3>
  <p>The last run was {{ checked_at }}. Nothing here is current — check that the
     orchestrator is running.</p>
</div>
```

---

## Info

### IN-01: The CSRF route-walker floor is below the true route count

**File:** `tests/test_dashboard_csrf.py:335`

`assert len(state_changing) >= 2` while the app serves three state-changing routes
(`/approvals/{id}/approve`, `/graduation/{id}/gate`, `/backups/verify`). A floor set below
the real count cannot detect one router silently dropping out of `include_router`.
**Fix:** assert the exact set of paths, which is also self-documenting:
`assert {r.path for r in state_changing} == {"/approvals/{approval_id}/approve",
"/graduation/{channel_id}/gate", "/backups/verify"}`.

### IN-02: The JS comment stripper only removes comments that start a line

**File:** `tests/test_dashboard_home.py:47-52`

`(?m)^[ \t]*//.*$` leaves a trailing `var x = 1; // innerHTML` intact, so the
prose-versus-code confusion the helper exists to end can still bite a scan on a trailing
comment. The `.py` `#` pattern has the mirror problem — it eats `#` inside string literals
(a colour token, a URL fragment). Both are acceptable for this tree today; worth a note in
`code_of`'s docstring so the next scan author knows the boundary.

### IN-03: Vendored htmx has no recorded provenance or integrity hash

**File:** `dashboard/static/htmx.min.js` (htmx 2.0.10, 51,238 bytes)

The only assertions are `len(source) > 20_000` and `"htmx" in source[:200]`
(`tests/test_dashboard_home.py:283-296`). Nothing records where the file came from or pins
its bytes, so a future re-vendor cannot be checked against anything. **Fix:** record the
release URL and a SHA-256 in a sibling `htmx.min.js.sha256`, and assert the digest in that
test — one line, and it turns "plausible" into "the file we chose".

### IN-04: `test_dashboard_graduation.py` re-parses the AST once per needle

**File:** `tests/test_dashboard_approvals.py:484-497`

`ast.parse(source)` sits inside the `for needle in forbidden` loop, so every dashboard
module is parsed three times. Harmless, but it reads as an accident and will be copied.

---

---

## Fix pass — 2026-09-08

**Scope: the four Criticals.** All four FIXED, plus WR-10 under the shared-root-cause
allowance. The 12 remaining Warnings and 4 Info are untouched; **WR-09 is promoted to
fix-next** for the reason recorded under CR-03 and WR-09.

| Finding | Disposition | Commit |
|---|---|---|
| CR-01 | Fixed | `fd74eaf` |
| CR-02 | Fixed | `e79ffe2` |
| CR-03 | Fixed (reachability claim corrected) | `8644be7` |
| CR-04 | Fixed | `eb5ecb4` |
| WR-10 | Fixed (shares CR-02's root cause) | `e79ffe2` |
| WR-01…09, 11…13, IN-01…04 | Not fixed — out of scope | — |

**Every new assertion was run against the pre-fix source and observed RED before
the fix landed.** The two that matter most were proved behaviourally rather than
by a missing symbol: CR-02 failed with `a REJECTED approval published`, and
CR-01's pre-fix `report()` printed `PASS: a SERVICE-context run read the secret`
and exited **0** for a MediaSystemDashboard install whose only evidence was a
15-day-old orchestrator event. Per-finding detail is under each Disposition above.

**Two things the suite believed that were not true**, both found while making
the tests fail:

1. `tests/test_dashboard_approvals.py::_seed_channel` seeded
   `autonomy_level=NULL`. No production row has held NULL since migration 017's
   `DEFAULT 'gated'` + backfill. Seeded NULL, a rejection's demotion looks like a
   payload change, `PayloadChanged` fires, and CR-02 is invisible. Corrected to
   `'gated'`.
2. CR-03's stated reachability does not hold — `AlreadyInFlight` intervenes
   first. Written into the code, not only into this file.

**Verification:** blast radius (07-VALIDATION.md's 18 modules plus
`tests/test_service_setup.py`) — **607 passed, 0 failed, 8:18**. Run in this
session's existing worktree checkout, the same tree these four commits are on,
so the numbers are reproducible from what a reader is looking at. The full suite
(3,513 tests, ~13h) was not run, per the phase constraint.

_Fixed: 2026-09-08_
_Fixer: Claude (gsd-code-fixer)_

---

_Reviewed: 2026-09-08_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
