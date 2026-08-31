---
phase: 02-publish-path
reviewed: 2026-08-31T00:00:00Z
depth: deep
files_reviewed: 49
files_reviewed_list:
  - connectors/fakes/__init__.py
  - connectors/fakes/fake_notification.py
  - connectors/fakes/fake_tiktok.py
  - connectors/fakes/fake_zernio.py
  - connectors/payload_builders.py
  - connectors/ports.py
  - connectors/tiktok_oauth.py
  - connectors/zernio_client.py
  - db/client.py
  - db/migrations/004_capability_probes.sql
  - metrics/__init__.py
  - metrics/collector.py
  - notify/__init__.py
  - ops/health.py
  - ops/install_service.ps1
  - ops/publish_recover.py
  - ops/record_probe.py
  - ops/seed_channels.py
  - ops/store_secret.py
  - ops/submit.py
  - ops/verify_service_secret.py
  - orchestrator/scheduler.py
  - publish/__init__.py
  - publish/guard.py
  - publish/orchestrator.py
  - publish/upload.py
  - tests/conftest.py
  - tests/test_channel_resolution.py
  - tests/test_disclosure_guard.py
  - tests/test_facebook_payload.py
  - tests/test_facebook_submit_payload.py
  - tests/test_fake_zernio.py
  - tests/test_fakes.py
  - tests/test_health_asset_bucket.py
  - tests/test_metrics_collector.py
  - tests/test_paging.py
  - tests/test_permission_discipline.py
  - tests/test_pool_staleness.py
  - tests/test_post_id_extractors_agree.py
  - tests/test_production_wiring.py
  - tests/test_publish_idempotency.py
  - tests/test_publish_recover.py
  - tests/test_service_setup.py
  - tests/test_tiktok_oauth.py
  - tests/test_tiktok_oauth_cli_output.py
  - tests/test_tracer_pipeline.py
  - tests/test_upload_step.py
  - tests/test_visibility_probe.py
  - .gitignore
findings:
  critical: 0
  warning: 5
  info: 2
  total: 7
resolved:
  WR-09: fixed
  WR-10: fixed
  WR-11: fixed
  WR-12: fixed
  WR-13: fixed
  IN-09: fixed        # falls out of WR-12 -- the function is gone
  IN-10: fixed
status: fixed
---

> **Every finding fixed 2026-08-31**, suite 887 passing (was 871; 16 tests
> added). Each fix is recorded under its finding below. What changed, in one
> line each:
>
> - **WR-09** -- the two post-id extractors are now ONE derivation
>   (`connectors.ports.extract_post_id`), not two lists held in step by a parity
>   test. WINDOWS #21 can be closed.
> - **WR-10** -- the `-VerifyOnly` canary runs in `try`/`finally`, so a
>   mid-sequence nssm failure still restores the service.
> - **WR-11** -- `_migrated_database` now refuses to run if the pool was already
>   constructed, making the isolation guard's precondition enforced rather than
>   conventional.
> - **WR-12 / IN-09** -- `Test-ServiceLogonRight` deleted.
> - **WR-13** -- the write-only OAuth `state` nonce is gone.
> - **IN-10** -- `BUCKET_SUBJECT` vs `publish.upload.BUCKET` drift is now pinned
>   by a test, and the duplication is documented as deliberate.
>
> A second correction, this one to IN-10's remedy. Its first option -- "import
> and reference `publish.upload.BUCKET` directly" -- would have **broken the
> check it was tidying.** `_asset_bucket` imports `publish.upload` inside a `try`
> precisely because it may be unimportable, and the first finding it can emit,
> "Asset storage is unimportable", reports itself under `BUCKET_SUBJECT`. Binding
> the subject to that import makes `ops.health` itself unimportable in exactly
> that case, turning a reported finding into an ImportError that takes the whole
> sweep down and loses the other four checks with it. The literal therefore
> stays, the reason is now written at its definition, and the finding's second
> option -- the equality assertion -- is what shipped. A test for the
> unimportable path was added alongside it, so the justification for keeping the
> duplication is itself checked rather than merely asserted in a comment.
>
> One correction to WR-09's own reasoning, found while fixing it: the
> orchestrator's extra candidates were **not** dead code. They are unreachable on
> the Zernio path (the client raises first, as the finding says) but load-bearing
> everywhere else -- `fakes/fake_tiktok` returns `data.publish_id`, a shape only
> the orchestrator's list handled. The collapse therefore uses the UNION of the
> two lists; narrowing to the client's, as the finding's "align the two lists"
> remedy suggested, would have broken TikTok publishing.

# Phase 2: Code Review Report

**Reviewed:** 2026-08-31
**Depth:** deep
**Files Reviewed:** 49
**Status:** issues_found

## Summary

This is the second deep review of phase 2. I read the prior report
(`02-REVIEW-2026-08-28.md`) first and treated its three Criticals and eight
Warnings as claims to verify, not facts to restate. All eleven are genuinely
fixed and each fix is backed by a regression test that plausibly would have
been red against the prior code (I traced the logic by hand for each rather
than trusting the SUMMARY's claim):

- CR-01 (30-second approval window) -- `_await_operator_decision` now loops
  the full `max_polls` range with no early `break` on an empty batch.
- CR-02 (`mediaItems` override bypass) -- `build_facebook_post_info` now pops
  and merges `overrides["mediaItems"]` before validating, and refuses the
  ambiguous both-supplied case outright.
- CR-03 (capability_probes destroyed on kill) -- `tests/conftest.py` now
  writes a durable JSON snapshot to `backups/capability_probes/` *before* the
  DELETE, and restores idempotently with `ON CONFLICT DO NOTHING`.
- WR-01 through WR-08 -- verified individually; all read as fixed at the
  lines the SUMMARY cites (provenance_info sub-fields, `ZernioNotConfigured`
  widened + flush-on-abort in the metrics collector, `NotificationPort`'s
  three approval methods, the engagement-verb vocabulary, `draft` added to
  the TikTok refused-override set, etc).

I then reviewed the six 2026-08-31 defects named in the task brief plus the
two specifically-flagged fragile claims. All eight are fixed:

1. **Envelope keys** -- `connectors/zernio_client._publish_body` now splits
   `post_info` into `content`/`mediaItems` (top-level) vs
   `platformSpecificData` (everything else, including `isAiGenerated`), so
   the disclosure flag rides where the (verified) OpenAPI spec puts it.
2. **Ambiguous handle -> wrong platform** -- `ops/submit._resolve_channels`
   now groups by handle into a list, refuses with `AmbiguousChannel` when
   more than one candidate remains after platform-qualification, and names
   both candidates in the message. `tests/test_channel_resolution.py` covers
   the exact `@ginrummysuper` scenario plus the qualifier and colon-in-handle
   edge cases.
3. **D-34 bucket silently missing** -- `ops/health._asset_bucket` now checks
   existence and public-ness against Supabase Storage's `list_buckets()`,
   handles both attribute- and dict-shaped bucket records, and reports a
   network failure as a `Finding` rather than raising (so it can't take the
   other five checks down with it). `tests/test_health_asset_bucket.py`
   covers missing, private, dict-shaped and unreachable.
4. **Two post-id extractors disagreeing** -- see WR-09 below: fixed for the
   real envelope and guarded by an equality test, but the guard has two
   residual gaps worth recording rather than shipping silently past.
5. **`test_service_setup.py` stopping the production service** -- the
   destructive test is now gated by `skipif(_is_elevated(), ...)`, which is
   the only correct fix available (there is no way to safely exercise the
   elevated path from an automated suite).
6. **`-VerifyOnly` breaking reboot survival** -- `install_service.ps1` now
   restores `SERVICE_AUTO_START` explicitly inside the `-VerifyOnly` block,
   and `test_verify_only_installs_the_canary_and_then_restores_the_orchestrator`
   asserts it against the bounded slice (not a whole-file search that would
   pass on the full-install occurrence). See WR-10 below for a partial-failure
   gap in the same block that the fix didn't close.
7. **`context_report` misreporting an elevated terminal as a service** --
   `ran_under_service` is now established positively (session 0, the
   installer's env flag, or LocalSystem identity) rather than inferred from
   `SESSIONNAME`'s absence, with a regression test for the exact
   no-SESSIONNAME-but-interactive case.
8. **TikTok OAuth CLI token-leak claim** -- `tests/test_tiktok_oauth_cli_output.py`
   plants sentinel tokens at every source a verb could read one from and
   asserts absence from both stdout and stderr, for every verb the parser
   exposes (verified via `test_every_verb_is_covered_by_a_no_token_test`,
   which reads the parser's own subparser choices rather than trusting a
   hand-kept list). I traced each of the four verbs by hand against the
   sentinel fixture and found no gap.
9. **G-02-1 (suite truncating production `publications`)** -- the fail-closed
   guard resolves and *compares the DSN strings*, not the secret-entry names,
   so pointing the test entry directly at the production entry, or at a
   second entry that happens to resolve to the same URL, both trip the exit.
   I did not find a path around it. The one residual risk is architectural
   rather than a hole in the check itself -- see WR-11.

**What is not fully closed.** Five Warnings and two Infos, below. None is a
live double-post, undisclosed-publish, or data-loss path today; each is a
gap in the *robustness* of a fix that is otherwise correct, or a previously
known Info-level item that remains open. I have deliberately not
re-classified any of them as Critical -- I traced each one for a concrete
production trigger and none has one under the current call graph.

## Warnings

### WR-09: The post-id "agreement" fix is a parity test over two independently maintained candidate lists, and the two lists are not actually symmetric

**File:** `publish/orchestrator.py:333-379` (`_platform_post_id`) vs
`connectors/zernio_client.py:241-253, 789-795` (`PUBLISH_POST_ID_PATHS` /
`_extract_post_id`); guarded by `tests/test_post_id_extractors_agree.py`.

**Issue.** The fix for the 2026-08-31 "successful publish recorded as
failed" defect adds a fourth candidate group to the orchestrator's
extractor and a `("post","_id")` path to the client's, and pins agreement
with a test. Two things about the guard are weaker than they look:

1. **The candidate sets are not symmetric, and the asymmetric half is dead
   code.** The client's `PUBLISH_POST_ID_PATHS` has no top-level
   `("post_id",)`, `("publish_id",)` or `("_id",)` entry -- only
   `("postId",)` and `("id",)` at the top level, plus the nested `post`/`data`
   wrappers. The orchestrator's `_platform_post_id` searches
   `("postId","post_id","id","publish_id","_id")` at every level including
   top level. Because `ZernioPublisher.publish()` raises
   `PublishResponseUnrecognised` (from its own, narrower search) *before*
   the orchestrator ever sees the response, the orchestrator's extra
   top-level candidates (`post_id`, `publish_id`, `_id`) can never fire in
   production -- any response shaped to need them fails one layer earlier.
   The "agreement" the test proves is therefore trivially satisfied on the
   client's failure path and only genuinely exercised on the shapes the
   client already accepts. This reproduces exactly the class of gap that
   caused the original defect (two derivations, only one of which is
   actually reachable) one level down.

2. **The two extractors use different truthiness rules, and no test case
   exercises the difference.** The client's `_dig` accepts a value when
   `value is not None and value != ""`; the orchestrator's loop accepts a
   value with a plain `if value:`. An id of integer `0` would be accepted by
   the client (permitting the publish to complete without raising) and
   rejected by every candidate in the orchestrator's search (falling through
   to `_fail_channel` with "platform returned no post id (partial write,
   T-01-13)") -- reproducing the exact "success recorded as failed" failure
   this fix exists to close, on a value neither `test_the_two_extractors_never_disagree`
   nor `test_neither_invents_an_id_when_the_body_has_none` includes. In
   practice Zernio's ids are MongoDB ObjectId strings and can never be `0`
   or empty, which is why this is a Warning and not a Critical -- but the
   test suite currently has no case that would catch this class of
   divergence if a future response shape (or a different provider, post
   D-29) ever returned a falsy-but-valid identifier.

**Fix.** The code's own comments already name the durable fix (WINDOWS #21:
collapse to one derivation, with the orchestrator reading the id the
adapter already extracted rather than re-deriving it from the raw
response). Short of that: align the two candidate lists exactly (add
`post_id`/`publish_id`/`_id` to the client's top-level search, or delete
them from the orchestrator's), and add a `0`/falsy-id parametrization to
`test_the_two_extractors_never_disagree` so the truthiness divergence is
pinned rather than merely unlikely.

### WR-10: `install_service.ps1 -VerifyOnly` has no restore-on-failure between setting demand-start and restoring auto-start

**File:** `ops/install_service.ps1:293-331`

**Issue.** The fix for the 2026-08-31 reboot-survival regression adds an
explicit `Invoke-Nssm set $ServiceName Start SERVICE_AUTO_START` at the end
of the `-VerifyOnly` block (line 330), and it is correctly asserted by
`test_verify_only_installs_the_canary_and_then_restores_the_orchestrator`
against the bounded slice. But every `Invoke-Nssm` call in between --
`AppParameters "-m ops.verify_service_secret"`, `AppExit Default Exit`,
`Start SERVICE_DEMAND_START`, `AppEnvironmentExtra ...`, the restore's
`AppParameters "-m orchestrator.main"`, `AppExit Default Restart`,
`AppEnvironmentExtra ...` -- calls `Fail` (which does `exit 1`, per the
script's own documented reasoning about why `throw` is wrong here) on a
non-zero nssm exit code. `Start SERVICE_DEMAND_START` (line 300) runs
*before* the restore line. If any `Invoke-Nssm` call after it and before
line 330 fails -- a transient nssm hiccup, a locked service database, a
concurrent `nssm` invocation -- the script exits 1 with the service still
on `SERVICE_DEMAND_START`, which is exactly the state the 2026-08-31
regression left it in: present, startable by hand, silently unable to
survive a reboot. The fix closes the *happy-path* recurrence but not a
mid-sequence failure of the same block it's patching.

**Concrete failure scenario.** An operator runs `-VerifyOnly` while another
process (a stuck `sc.exe`, a previous `nssm` invocation that hasn't
released its handle, antivirus scanning `nssm.exe`) holds a lock nssm needs.
`Invoke-Nssm set $ServiceName AppEnvironmentExtra ... "MEDIA_SERVICE_CONTEXT=1"`
(line 301-303) fails after `SERVICE_DEMAND_START` has already been applied
(line 300). The script exits 1. The operator sees a red error, assumes
nothing happened, and moves on -- but the orchestrator service is now
demand-start, and the next Windows Update reboot does not bring it back.
No test exercises this path; `test_verify_only_installs_the_canary_and_then_restores_the_orchestrator`
only reads script text and cannot observe a mid-run failure.

**Fix.** Wrap the block from `Start SERVICE_DEMAND_START` through the
canary run in `try { ... } finally { Invoke-Nssm set $ServiceName Start SERVICE_AUTO_START }`,
or reorder so the demand-start / auto-start pair brackets only the
`nssm start`/`stop` calls that are the actual point of the canary (which
already run un-checked via bare `&` rather than `Invoke-Nssm`, so they
already tolerate failure without exiting) rather than the surrounding
`Invoke-Nssm set` calls that can `Fail()` out of the whole function.

### WR-11: The G-02-1 database-isolation guard trusts that nothing constructs `db.client`'s pool before it runs, and nothing tests that this stays true

**File:** `tests/conftest.py:149-248` vs `db/client.py:224-237` (`get_pool`)

**Issue.** `_migrated_database` correctly sets `MEDIA_DB_SECRET_ENTRY` to the
test entry (via `setdefault`, before opening any connection) and compares
the *resolved DSN strings* of the test entry and the production entry,
exiting if they match. That check is sound and I could not find a way
around it as written. Its safety, however, depends entirely on nothing else
in the process having already called `db.client.get_conn()` /
`get_pool()` before this autouse session fixture executes -- `get_pool()`
caches its `ConnectionPool` in a module-level global (`_pool`) the first
time it is called, using whatever `MEDIA_DB_SECRET_ENTRY` resolves to *at
that moment*. If any test module, plugin, or future conftest fixture has a
module-level (import-time) call into `db.client`, it would run during
pytest's collection phase -- which precedes all fixture execution,
including session-scoped autouse ones -- and would pin `_pool` to whatever
the *default* entry resolves to (production, since `db_secret_entry()`
defaults to `KEYRING_DB_URL_ENTRY` when the env var is unset) before the
guard has a chance to redirect it. The guard's own equality check would
then pass (it compares secret-entry resolutions, not what `_pool` is
already connected to), and every subsequent `TRUNCATE ... CASCADE` in
`clean_b5_tables` would run against production silently.

Today this is not exploitable: every module in the tree was deliberately
written to defer `get_conn()`/`get_pool()` to call time rather than import
time (the docstrings in `db/client.py` and `connectors/zernio_client.py`
both call this out explicitly as intentional), and I did not find a
counter-example. But the property that makes the isolation guard
trustworthy -- "nothing touches the pool before this fixture runs" -- is
enforced by convention across the whole codebase and by nobody's code, not
by anything in `tests/conftest.py` itself.

**Fix.** Add a cheap assertion at the top of `_migrated_database`, before
the `setdefault`, that `db.client._pool is None` -- failing loudly with a
message naming the risk if some future import has already constructed it.
That converts "nothing does this today" into "nothing can do this
silently", which is the same standard this file already applies to
`OPS_TABLES`/`B5_TABLES` drift (WR-06 in the prior review) and to the
package-list inclusion tests in `test_permission_discipline.py`.

### WR-12: `install_service.ps1`'s "log on as a service" evidence stops matching the moment `Test-ServiceLogonRight` is called against `LocalSystem`

**File:** `ops/install_service.ps1:164-200`

**Issue.** `Test-ServiceLogonRight` is defined and its docstring/comment
block describes a real incident (nssm granting the right while this
function reported it not granted). It is not called anywhere in the
current script body -- `grep`-confirmed: the only two identifiers matching
`Test-ServiceLogonRight` are its definition and nothing else. This function
is now dead code left over from the pre-amendment (`ObjectName ".\<operator>"`)
design, where verifying `SeServiceLogonRight` for a *user* account was
meaningful. Under the current `ObjectName LocalSystem` design, LocalSystem
does not need `SeServiceLogonRight` at all (it is a builtin service
identity, not a logon-right-gated account), so the function is not merely
unused -- it would report a misleading "NOT granted" if reintroduced
against `LocalSystem` without adaptation. This is Info-severity on its own
(dead code), but it is the kind of leftover the project's own inclusion-list
lesson (CLAUDE.md's "decaying inclusion list" pattern, called out three
times already in the 2026-08-28 review) says gets rediscovered mid-incident
rather than during a quiet cleanup.

**Fix.** Delete `Test-ServiceLogonRight` (and the `secedit`-based dance it
performs) now that `ObjectName` is a fixed builtin identity with no logon
right to verify, or repoint it at whatever LocalSystem-specific check is
actually meaningful and call it from the script body so `test_service_setup.py`
has something to pin.

### WR-13: `tiktok_oauth`'s OAuth `state` nonce is still written to the secret store and never read back (carried forward as open, prior IN-02)

**File:** `connectors/tiktok_oauth.py:1056`

**Issue.** Unchanged since the 2026-08-28 review's IN-02: `cmd_authorize`
calls `set_secret(args.credential_ref + OAUTH_STATE_SUFFIX, state)` and then
verifies the returned `state` against the *local Python variable*, never
against the value it just wrote. `OAUTH_STATE_SUFFIX` has no other reader
anywhere in the tree (confirmed by grep against this revision). Every
`authorize` invocation leaves one more stale nonce entry in the
machine-scoped store, and the write itself provides no security property
beyond what the in-process variable already provides -- it looks like a
persisted CSRF control and is not one.

I'm re-flagging this at Warning rather than Info this pass, because the
prior review's own note ("do not leave a write-only secret that looks like
a CSRF control") is still true two review cycles later and the phase is now
closer to shipping the direct-OAuth track for real credential rotation --
this is exactly the kind of thing that reads as "already handled" from the
outside once REQ-015's other work is done.

**Fix.** Either delete the write (the in-process comparison is correct and
sufficient for the single-process CLI flow as implemented) or make the
stored value the one actually checked, so a two-invocation flow (paste the
code in a later process) is genuinely protected rather than looking like it
is.

## Info

### IN-09: `Test-ServiceLogonRight`'s own docstring is more current than the code around it

Covered under WR-12; recorded separately only because the fix (delete or
adapt) is independent of whether the operator agrees the check itself is
worth keeping in any form.

### IN-10: `ops/health._asset_bucket` and `publish/upload.py` both hardcode the bucket name `"content-assets"` with no drift test

**File:** `ops/health.py:433` (`BUCKET_SUBJECT`) vs `publish/upload.py:86`
(`BUCKET`)

**Issue.** `ops/health.py` does not import `publish.upload.BUCKET` for its
suppression-key subject; it restates the literal string
`"content-assets"` as `BUCKET_SUBJECT`. `test_the_subject_is_constant_so_repeat_sweeps_are_one_alert`
correctly asserts `BUCKET_SUBJECT` is stable across calls, but nothing
asserts `BUCKET_SUBJECT == upload.BUCKET`. If the bucket is ever renamed in
`publish/upload.py`, `_asset_bucket`'s own `title=f"Asset bucket {BUCKET!r} does not exist"`
(which *does* read the real `BUCKET` via the dynamic import) would name the
new bucket while the suppression key stays on the old name -- functionally
harmless (a health check has a stable-but-now-misleading subject string
rather than a broken one), but it's the same "two spellings of one fact"
shape the project already tracks WR-05/WR-06-style drift tests for
elsewhere in this phase.

**Fix.** `BUCKET_SUBJECT = "content-assets"` -> import and reference
`publish.upload.BUCKET` directly, or add a one-line equality assertion
alongside the existing suppression-key test.

---

_Reviewed: 2026-08-31_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
