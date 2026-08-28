---
phase: 02-publish-path
reviewed: 2026-08-28T00:00:00Z
depth: deep
files_reviewed: 35
files_reviewed_list:
  - connectors/fakes/__init__.py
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
  - ops/record_probe.py
  - ops/store_secret.py
  - ops/submit.py
  - orchestrator/scheduler.py
  - publish/__init__.py
  - publish/guard.py
  - publish/orchestrator.py
  - publish/upload.py
  - .gitignore
  - tests/conftest.py
  - tests/test_disclosure_guard.py
  - tests/test_facebook_payload.py
  - tests/test_fake_zernio.py
  - tests/test_fakes.py
  - tests/test_metrics_collector.py
  - tests/test_paging.py
  - tests/test_permission_discipline.py
  - tests/test_pool_staleness.py
  - tests/test_production_wiring.py
  - tests/test_publish_idempotency.py
  - tests/test_tiktok_oauth.py
  - tests/test_tracer_pipeline.py
  - tests/test_upload_step.py
  - tests/test_visibility_probe.py
findings:
  critical: 3
  warning: 8
  info: 8
  total: 19
status: issues_found
blockers_resolved: 3
warnings_resolved: 8
blockers_resolved_at: 2026-08-28
---

# Phase 2: Code Review Report

**Reviewed:** 2026-08-28
**Depth:** deep
**Files Reviewed:** 35
**Status:** issues_found

## Summary

I traced the publish path end to end (`ops/submit.run_submit` → `approve_and_begin`
→ `publish_item` → `_publish_one_channel` → `adapter.publish`), the outbox
primitive underneath it, the probe-then-trust gates, the metrics collector, and
the AST tripwires.

**What holds up under attack.** REQ-002 is structurally enforced: `grep`ping the
whole tree, `adapter.publish(` has exactly one call site
(`publish/orchestrator.py:658`), and `enforce_publish_invariants` runs
unconditionally above it with no override parameter and no early-return path. The
`_preflight` `creator_info` call — the only other outbound call on the publish
path — also sits below the guard. The REQ-001 marker discriminator
(`fresh_attempt` vs `marker["attempt_id"]`) is correct: `begin_intent`'s UNIQUE
index makes it impossible for a crash-residue marker and a this-run attempt id to
coexist for the same key, so the "mistook residue for our own" failure mode the
brief asked about is closed. The `db/client.py` pool-staleness fix is real, and
`psycopg_pool.wait()` closes the pool itself on timeout, so there is no leak on
the failed-construction path (I checked the installed source rather than
assuming). D-ITEM-01's proposed `pg_advisory_lock` fix is **already implemented**
in `tests/conftest.py:157-186` — see IN-08 for what it does and does not cover.

**What does not.** Three things must be fixed before this ships:

1. The operator-approval loop — the thing D-39 makes REQ-001's transaction hinge
   on — gives the operator roughly **30 seconds**, not the `max_polls` the
   signature advertises. Verified by execution. Every test passes because the
   test fake queues the button-press before the first poll.
2. REQ-029's *only* enforcement point can be bypassed with one keyword argument.
   Verified by execution: a link media item reaches the built payload with
   `_validate_media_items` and `_reject_link_medium` both skipped.
3. `tests/conftest.py` `DELETE`s `capability_probes` — the table the project
   designates as holding irreplaceable human observations — from the operator's
   live Supabase project, holding the only copy in process memory.

Two further themes recur. **The REQ-003 tripwire is weaker than its docstring
claims** — I fed it eight outbound-engagement method names and it caught one.
And **the decaying-inclusion-list pattern has two more instances** beyond the one
already flagged (`ops/store_secret.KNOWN`, `tests/conftest.B5_TABLES`), neither
with the disk/schema assertion that `PRODUCTION_PACKAGES` now carries.

---

> **RESOLUTION 2026-08-28.** All three Criticals are fixed and committed:
> CR-01 `950994d`, CR-02 `b1300f5`, CR-03 `bc48772`. Each carries a regression
> test confirmed RED against the pre-fix code. CR-03's first test was found to
> pass against the unguarded version — it raised on the DELETE and never reached
> the guard — and was rewritten around the quiet-failure case before being
> trusted. Suite 797 → 806 passing. The 8 Warnings and 8 Infos below are NOT
> addressed. **UPDATE: all 8 Warnings are now resolved too** -- WR-01/WR-08
> `cd513f6`, WR-02 `8c45052`, WR-04/WR-05 `485df04`, WR-06 `5b0ebbd`,
> WR-03 `0d0206e`, WR-07 `6a64059`. Suite 797 -> 822 passing. The 8 Infos
> below remain open.
>
> Two Warning fixes were narrowed from what this report proposed, and the
> reasoning is at each site. WR-08's guard treats an ABSENT `draft` as
> False rather than refusing it, because TikTok's silence means publish
> while its silence on `privacy_level` means the platform chooses -- the
> strict reading refused 11 legitimate payloads and closed no hole. WR-07
> ships the operator verb but does NOT call `publish_item(..., attempts=None)`:
> with no production probe there is nothing for it to ask, so the command
> records the operator's own observation instead.

## Critical Issues

### CR-01: The operator-approval poll loop exits after ~30 seconds, not `max_polls`

**File:** `publish/orchestrator.py:175-202` (the `if not updates: break` at 177-178)

**Issue.** `_await_operator_decision` is documented as "Read `getUpdates` until the
operator answers" and is parameterised `max_polls: int = 10`. It is not. The
first `poll_updates` call that returns an empty list `break`s out of the loop.
`notify/telegram.py:349` long-polls with `timeout=POLL_SECONDS` where
`POLL_SECONDS = 30`, so Telegram returns `[]` after 30 seconds of nothing
happening. `max_polls=10` therefore collapses to `max_polls=1`.

Verified by execution against the real function with a notifier that returns `[]`
for two polls and then the operator's approval:

```
decision: (None, None)
polls actually made: 1 of max_polls=10
```

**Concrete failure scenario.** Operator runs
`python -m ops.submit --asset brand --file hero.mp4 --kind video --caption "..." --channels @brand_ig`.
Telegram delivers the Approve/Reject card. The operator is 45 seconds away from
their phone. At t+30s `poll_updates` returns `[]`, the loop breaks, `decision` is
`None`, and `approve_and_begin` raises `NotApproved`. Outcome:

* nothing is published;
* the `approvals` row is left with `decision = NULL, decided_at = NULL`
  (deliberate, per lines 258-259) — so `idx_approvals_pending` accumulates a
  permanently pending row nobody will ever decide;
* `content_items.status` stays `'draft'`;
* the operator then taps Approve and nothing happens, because no process is
  polling any more;
* a re-submit creates a **new** `content_item` with a new UUID and a new
  idempotency key, so the first item's row and asset are orphaned.

**Why no test catches it.** `ApprovalNotifier.request_approval`
(`tests/test_publish_idempotency.py:107-122`) appends the callback to `_pending`
*inside `request_approval`*, so the very first `poll_updates` always has
something to return. The fake is more responsive than any human, and the branch
is never taken. `test_a_spoofed_chat_approval_is_ignored` does reach the empty
poll — but it *expects* `NotApproved`, so it passes either way.

**Fix.**

```python
    for _ in range(max_polls):
        updates = notifier.poll_updates(offset)
        # An empty long-poll is Telegram saying "nothing yet", not "no answer
        # coming". Breaking here caps the operator's window at one POLL_SECONDS
        # window (30s) regardless of max_polls.
        for update in updates or ():
            ...
    return None, None
```

and add a regression test whose notifier returns `[]` for the first N polls
before answering, asserting the decision is still `"approve"`. Consider also
recording the effective window in the Telegram message text
(`max_polls * POLL_SECONDS`) so the operator knows how long they have.

---

### CR-02: `build_facebook_post_info` — a `mediaItems` override bypasses REQ-029 and all shape validation

**File:** `connectors/payload_builders.py:513-561` (specifically 513-520 and 561)

**Issue.** The builder pops `mediaItems` out of `**overrides` **only when
`media_items` is `None`**:

```python
if media_items is None and "mediaItems" in overrides:
    media_items = overrides.pop("mediaItems")
items = [] if media_items is None else _validate_media_items(media_items, platform="facebook")
_reject_link_medium(overrides, items)
...
post_info = {"mediaItems": items, "provenance_info": {...}}
post_info.update(overrides)          # <-- overrides["mediaItems"] wins here
```

When a caller passes **both** `media_items=[...]` and `mediaItems=[...]`, the
override survives in `overrides`, `_validate_media_items` and
`_reject_link_medium` both run against the *other* list, and the final
`post_info.update(overrides)` replaces the validated list with the unvalidated
one.

Verified by execution:

```
>>> build_facebook_post_info(media_items=[PHOTO], disclosure_confirmed=True,
...     mediaItems=[{'type':'link','url':'https://evil.example/article'}])
{'mediaItems': [{'type': 'link', 'url': 'https://evil.example/article'}],
 'provenance_info': {'is_gen_ai': True, 'provenance_type': 'C2PA'}}
```

A Facebook **link post** was built. `ops/submit.py:29-38` and
`tests/test_production_wiring.py:6-20` both state, at length, that this function
is REQ-029's *sole* enforcement point and that there is no guard-level duplicate.
`_reject_link_medium`'s own docstring says the media-item-typed-`link` shape is
refused "one level down"; it is not, on this path.

`build_instagram_post_info` (lines 435-439) handles exactly this case correctly —
it re-validates `overrides["mediaItems"]`. The Facebook builder is the asymmetric
one, and Facebook is the platform where the invariant lives.

**Reachability, stated honestly.** No current production caller passes both:
`ops.submit.post_info_for` calls `build_facebook_post_info(media_items=...,
disclosure_confirmed=..., caption=...)`. So this is a latent bypass, not a live
one. It matters anyway because (a) `**overrides` is the documented extension
seam that Phase 3's generator will use, (b) the shape validation
(`children` wrapper, missing `type`/`url`) is skipped on the same path, which
turns a caught-here error into a bridge 4xx on the far side of an upload, and
(c) `publish/guard.facebook_media_types` would derive `('link',)` and refuse for
lack of a `('facebook','ai_disclosure','link')` probe — *until* an operator
records the probe under `media_type='any'`, which is the ordinary thing to do,
at which point the guard passes too.

**Fix.** Merge the override before validating, and validate whatever wins:

```python
    if "mediaItems" in overrides:
        overrides = dict(overrides)
        supplied = overrides.pop("mediaItems")
        if media_items is not None and supplied is not media_items:
            raise _refuse(
                "pass media items EITHER as media_items= OR as mediaItems= in "
                "overrides, never both -- two lists means one of them is "
                "validated and the other is published."
            )
        media_items = supplied
```

Add a regression test mirroring
`tests/test_facebook_payload.py::test_rejects_a_media_item_whose_type_is_link`
but routing the link through `mediaItems=` while `media_items=` carries a valid
photo. Confirm it is red before the fix.

---

### CR-03: The test suite deletes the operator's irreplaceable `capability_probes` evidence from the live database

**File:** `tests/conftest.py:245-287`

**Issue.** `clean_capability_probes` runs, against the operator's real Supabase
project:

```python
saved = db_conn.execute("SELECT ... FROM capability_probes").fetchall()
db_conn.execute("DELETE FROM capability_probes")
try:
    yield db_conn
finally:
    db_conn.execute("DELETE FROM capability_probes")
    for row in saved:
        db_conn.execute("INSERT INTO capability_probes ...", row)
```

Between the `DELETE` and the `finally`, the *only* copy of every probe row lives
in a Python list inside the pytest process. `db/migrations/004_capability_probes.sql:53-59`
states what those rows are: an operator's description of something they watched
happen on the wire, recoverable only by publishing another live post and looking
at it again. The fixture's own docstring acknowledges this and then does the
delete anyway.

**Concrete failure scenario.** The operator has recorded
`('tiktok','public_visibility')` and `('facebook','ai_disclosure','photo')` after
two live posts. A wave runs `pytest tests/test_disclosure_guard.py`. Partway
through `test_a_mixed_facebook_carousel_needs_both_media_types_probed`, the run
is killed — Ctrl-Break on Windows (which `SIGBREAK`s the process rather than
raising `KeyboardInterrupt` in the main thread), an NSSM-triggered reboot, a
`pytest -x --timeout` hard kill, or an OOM. The `finally` never runs. Both probe
rows are gone. On the next scheduled run TikTok silently drops back to
`SELF_ONLY` and every Facebook publish is refused, and the only remedy is to
publish two more live posts and re-observe them.

A narrower variant needs no kill at all: the restore `INSERT`s run on `db_conn`,
a pooled connection. If that connection has gone stale (the exact production
failure `tests/test_pool_staleness.py` documents) the restore raises inside
`finally` and the rows are gone with a green-ish test run.

This is not hypothetical caution — the same file at lines 137-156 records that
concurrent runs already destroyed each other's rows once, and the fix chosen
there was a lock, not a snapshot-in-memory.

**Fix.** Do not delete rows you cannot recreate. Either:

```python
# Preferred: never touch the operator's rows. Scope the guard's read to a
# test-owned marker, or run the probe-gated tests against a dedicated schema.
```

or, if the table must be emptied, make the snapshot durable first and restore
idempotently:

```python
snapshot = tmp_path_factory.mktemp("probes") / "capability_probes.json"
snapshot.write_text(json.dumps([...saved...], default=str), encoding="utf-8")
print(f"[conftest] capability_probes snapshotted to {snapshot}")
...
finally:
    for row in saved:
        db_conn.execute(
            "INSERT INTO capability_probes (...) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT (platform, capability, media_type) DO NOTHING", row)
```

and add a session-scoped fixture that refuses to start the suite if
`capability_probes` is non-empty and `GSD_TEST_ALLOW_PROBE_WIPE` is unset — the
same fail-closed shape `build_notifier()` uses.

---

## Warnings

### WR-01: A `provenance_info` override drops Meta's `[V]`-required `provenance_type`

**File:** `connectors/payload_builders.py:530-537`

**Issue.** The override check only asserts `supplied.get("is_gen_ai") is True`.
`FACEBOOK_PROVENANCE_TYPES`'s own comment (lines 148-151) says "When
`provenance_info` is present, `is_gen_ai` and `provenance_type` are both REQUIRED
sub-fields `[V]`". The override then replaces the fully-formed object.

Verified: `build_facebook_post_info(media_items=[PHOTO], disclosure_confirmed=True,
provenance_info={'is_gen_ai': True})` yields `provenance_info == {'is_gen_ai': True}`.

**Concrete failure.** The payload passes `publish/guard._disclosed` (which only
resolves `provenance_info.is_gen_ai`), passes `fake_zernio._disclosed` for the
same reason, and reaches Meta missing a documented-required sub-field — either a
4xx nobody's tests predicted, or a silently ignored provenance block while
`publications.ai_disclosed` records `True`. The second outcome is a REQ-002
violation the forensic log reports as compliant.

`tests/test_disclosure_guard.py:135` parametrises over
`{"is_gen_ai": False, "provenance_type": "C2PA"}`, `{}`, `None`, `False`,
`"yes"` — every case *except* the one that passes.

**Fix.**

```python
    if "provenance_info" in overrides:
        supplied = overrides["provenance_info"]
        if (
            not isinstance(supplied, dict)
            or supplied.get("is_gen_ai") is not True
            or supplied.get("provenance_type") not in FACEBOOK_PROVENANCE_TYPES
        ):
            raise _refuse(
                "provenance_info must carry BOTH is_gen_ai=True and a "
                f"provenance_type from {FACEBOOK_PROVENANCE_TYPES} -- Meta "
                f"documents both as REQUIRED when provenance_info is present [V] "
                f"(got {supplied!r})."
            )
```

### WR-02: `ZernioNotConfigured` escapes `collect_metrics`'s per-publication handler and aborts the whole cycle

**File:** `metrics/collector.py:514` (the `except (PlatformError, MetricsAccountNotConfigured, ValueError)` clause), with `metrics/collector.py:578-585` and `connectors/zernio_client.py:234, 404-412`

**Issue.** `collect_metrics`'s docstring promises "Never raises for a single
publication's failure: one post whose sync failed must not stop the other twenty
from being collected". The `except` clause enumerates three types.
`ZernioNotConfigured` — what `ZernioPublisher._api_key()` raises when
`zernio_api_key` is absent or unreadable from the DPAPI store — is a plain
`RuntimeError`. Confirmed: `issubclass(ZernioNotConfigured, PlatformError)` is
`False`.

Because the `metrics_timeseries` `executemany` sits *after* the loop
(lines 578-585), an escape discards every row the cycle has already fetched, and
`log_event("metrics.collected", ...)` at line 589 never runs either.

**Concrete failure.** 04:15. Twenty live publications. Publications 1-15 are
collected and their rows accumulate in `rows`. On publication 16 the DPAPI read
fails transiently (the store lives in `C:\ProgramData\media-system`, ACLed; a
concurrent ACL/AV touch is enough). `ZernioNotConfigured` propagates out of
`collect_metrics`, `_run_cycle` catches it at line 872, logs, and calls
`check_metric_gaps`. Fifteen sets of fetched readings are thrown away, there is
no `metrics.collected` event at all (so "did not run" and "ran and lost
everything" are indistinguishable in the event log — the exact CR-01 distinction
this module was built to preserve), and the gap detector pages about twenty
publications instead of five.

Recoverable the next day, which is why this is a WARNING and not a blocker — but
the same escape near day 88 of the 90-day retention window is not recoverable.

**Fix.** Widen the clause to the configuration errors this path can genuinely
raise, and flush accumulated rows before letting anything escape:

```python
        except (PlatformError, MetricsAccountNotConfigured,
                ZernioNotConfigured, ValueError) as exc:
```

plus wrap the loop in `try/finally` so `if rows: executemany(...)` and the
`metrics.collected` event run on every exit path. A test: a `client_factory`
that raises `ZernioNotConfigured` on the second of three publications, asserting
the first publication's rows landed and `failed == 1`.

### WR-03: `NotificationPort` does not declare the three methods the publish path requires

**File:** `connectors/ports.py:253-266`, consumed at `publish/orchestrator.py:176, 191, 247`

**Issue.** `NotificationPort` declares `page` and `request_approval`.
`_await_operator_decision` calls `notifier.poll_updates(offset)`,
`notifier.from_operator(update)` and `notifier.answer_callback_query(...)` — none
of which are on the port. The shared fake `FakeNotificationPort` implements only
`page` and `request_approval` (grep confirms). The only implementation of all
five is `ApprovalNotifier`, a class local to `tests/test_publish_idempotency.py`.

`tests/test_paging.py::test_telegram_notifier_structurally_satisfies_the_notification_port`
and `test_the_live_adapter_and_the_fake_have_identical_port_signatures` both pass
against a notifier that would crash the publish path, because they only compare
`page` and `request_approval`.

**Concrete failure.** A Phase 5 tool wrapper, or an operator debugging with
`run_submit(..., notifier=FakeNotificationPort())`, gets past
`request_approval` and dies at
`AttributeError: 'FakeNotificationPort' object has no attribute 'poll_updates'`
— *after* the `approvals` row has been INSERTed, leaving another permanently
pending approval. `isinstance(notifier, NotificationPort)` was `True` the whole
time.

**Fix.** Put the approval-conversation methods on the port (or on a second
`ApprovalPort` Protocol that `publish/orchestrator` types against), implement
them on `FakeNotificationPort`, and extend
`test_the_live_adapter_and_the_fake_have_identical_port_signatures` to iterate
`NotificationPort.__protocol_attrs__` rather than a hand-written
`("page", "request_approval")` tuple — that tuple is itself an inclusion list of
the kind this phase keeps getting bitten by.

### WR-04: The REQ-003 engagement tripwire misses most outbound-engagement name shapes

**File:** `tests/test_permission_discipline.py:610-627, 654-676`

**Issue.** `ENGAGEMENT_CREATION_VERBS` is `send/create/leave/post/write/spray/blast/mass`
and the object list is `comment(s)/message(s)/reaction/emoji`. A name is flagged
only if its **leading** token is one of those eight verbs. I ran the real
`engagement_offenders` helper over eight plausible violation names:

```
def add_comment / add_reaction / submit_comment / make_comment
def push_message / drop_a_like_on / engage / auto_react
  ->  flagged: ['drop_a_like_on:7']
```

Seven of eight pass. `add_comment` and `add_reaction` — the most natural names
for exactly the feature REQ-003 forbids — are invisible to the scan. So is
anything that does not name its object at all (`engage`, `interact`, `boost`), and
so is an engagement call made inline inside an existing method rather than in a
function of its own.

The scan's *scope* is now genuinely robust (it walks all of `production_files()`,
and `test_the_production_package_list_covers_every_package_on_disk` asserts
`PRODUCTION_PACKAGES` against disk in both directions), so the "move a module out
of `connectors/`" evasion the prompt asked about is closed. The remaining hole is
purely the vocabulary.

**Fix.** Add the missing creation verbs — `add`, `put`, `submit`, `push`, `make`,
`drop`, `insert`, `auto` — and extend the negative control in
`test_the_engagement_scanner_would_catch_a_planted_violation` with
`add_comment`, `add_reaction`, `submit_comment`, `push_message`. Consider also
recording, in the module comment, that a name-based scan cannot see an inline
HTTP call, and pairing it with the positive-form assertion
`test_the_live_client_exposes_exactly_three_request_surfaces` already in
`tests/test_fake_zernio.py:633` — that one *would* catch `def engage`, and it
should be applied to every platform client class, not just `ZernioPublisher`.

### WR-05: `ops/store_secret.KNOWN` is an inclusion list with no drift check (3rd instance of the pattern)

**File:** `ops/store_secret.py:58-95`

**Issue.** `KNOWN` is a hand-maintained dict of the eight secret entries the
system expects. Eight `*_ENTRY = "..."` constants exist in production code
(`db/client.py:64`, `notify/telegram.py:77-78`, `publish/upload.py:88-89`,
`connectors/zernio_client.py:171`, `connectors/tiktok_oauth.py:195-196`). They
happen to match today. Nothing asserts that they do — `grep -rn "KNOWN" tests/`
returns only `test_site_content.py`'s unrelated `KNOWN_PLACEHOLDERS`.

This is the same shape as the `publish/` gap plan 02-01 hit and the `test_paging.py`
package tuple already flagged, and `test_permission_discipline.py:1030-1065` shows
exactly how to close it.

**Concrete failure.** Phase 3 adds `connectors/higgsfield.py` with
`API_KEY_ENTRY = "higgsfield_api_key"` and does not touch `KNOWN`. On a rebuild
after a Windows reinstall the operator runs
`python ops/store_secret.py --list`, reads **"8 of 8 set."**, and starts the
service believing setup is complete. The generation stage fails at its first
unattended run with a `NotConfigured` error, at 3am, from a setup tool that
reported the machine complete.

**Fix.** A test that walks `production_files()` for `ast.Assign` nodes whose
target name ends in `_ENTRY` and whose value is a string constant, and asserts
the set equals `set(KNOWN)` — with `CANARY_ENTRY` in `ops/verify_service_secret.py`
listed as a named alias rather than filtered silently.

### WR-06: `tests/conftest.py`'s `B5_TABLES`/`OPS_TABLES` are inclusion lists with no schema check (4th instance)

**File:** `tests/conftest.py:47-91`

**Issue.** Two hand-maintained table tuples, with `capability_probes` deliberately
excluded and documented. Nothing compares them against
`information_schema.tables`. Migration 005 adding a table that nobody adds here
means that table is silently never truncated between tests.

**Concrete failure.** Phase 3 adds `generation_artifacts`. Its rows survive
`clean_b5_tables`. A generation test seeds three rows; a later, unrelated test
asserts "exactly one artifact for this item" and passes or fails depending on
alphabetical test collection order — the same "a red run stops being evidence"
problem the advisory lock at lines 137-186 was added to solve, arriving from the
other direction.

**Fix.** Mirror `test_the_production_package_list_covers_every_package_on_disk`:

```python
def test_the_truncate_list_covers_every_table_in_the_schema(db_conn):
    on_disk = {r[0] for r in db_conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'")}
    # capability_probes holds operator evidence and is restored, not truncated;
    # schema_migrations is migration bookkeeping.
    deliberately_excluded = {"capability_probes", "schema_migrations"}
    assert on_disk - set(B5_TABLES) - deliberately_excluded == set()
    assert set(B5_TABLES) - on_disk == set()
```

### WR-07: A production pending `publish` marker is unresolvable — no probe, no caller, no command

**File:** `publish/orchestrator.py:476-494, 699-778`; `connectors/zernio_client.py:71-101`

**Issue.** Three facts compose into a dead end:

1. `ZernioPublisher` deliberately implements no `published_post_id` probe
   (asserted by `tests/test_fake_zernio.py:647`), so `_probe_published` always
   raises `NeedsOperator` in production.
2. `publish_item(..., attempts=None)` — the recovery-run entry point described in
   the docstring at lines 723-729 — has **no production caller**. `grep` shows
   `publish_item` is called from exactly one place, `ops/submit.py:531`, always
   with `attempts=approval.attempts`.
3. `_fail_channel` (lines 388-428) deliberately leaves the marker.

So the ordinary case — a channel that times out — leaves a `write_ahead_intents`
row that nothing will ever examine again. `ops/health._stale_intents` will report
`intent.stale` for it indefinitely, and the `NeedsOperator` message
(lines 487-493) tells the operator "an operator must resolve it" without naming a
command, unlike `ops/record_probe.py` and `connectors/tiktok_oauth.py`, both of
which print the exact invocation.

**Concrete failure.** Instagram times out at 03:00. The post may or may not
exist. The marker stays. At 03:10 and every subsequent health sweep,
`intent.stale` fires. The operator has no CLI verb to inspect the marker, no way
to ask the platform, and no way to clear it except hand-written SQL against
Supabase — which is exactly the "clearing it blind" the design forbids. Within a
week the operator learns to ignore `intent.stale`, which is the alert-fatigue
failure D-43 spends a paragraph guarding against elsewhere in this same phase.

**Fix.** Ship the operator verb this phase's own design implies — e.g.
`python -m ops.publish_recover --content-item N [--channel M] --resolve published:<post_id> | --resolve not-published`
— which either calls `publish_item(..., attempts=None)` (for adapters that grow a
probe) or records the operator's own observation and clears the marker through
`clear_intent` with the correct `attempt_id`. Name that command in the
`NeedsOperator` message and in the `publish.needs_operator` event detail.

### WR-08: `build_tiktok_post_info` refuses every invariant-bearing override except `draft`

**File:** `connectors/payload_builders.py:326-358`

**Issue.** The builder refuses overrides that unset `video_made_with_ai`,
`content_preview_confirmed` and `express_consent_given`. It does not refuse
`draft`, which `TIKTOK_FIELDS`'s own comment (line 126) documents as
"True sends to Creator Inbox instead of publishing". `post_info.update(overrides)`
at line 358 lets it through:

```
>>> build_tiktok_post_info(privacy_level='SELF_ONLY', draft=True)
{... 'draft': True, ...}
```

`connectors/zernio_client.publish` puts that dict under `"settings"` while also
sending a top-level `"draft": False`. Which one the bridge honours is unknown —
Zernio's request envelope is `[ASSUMED]` (`zernio_client.py:639-641`).

**Concrete failure.** If the bridge honours `settings.draft`, the post lands in
the Creator Inbox, the response still carries a post id, and
`publications` records `status='published'` with a `platform_post_id` for a post
nobody can see. `tests/test_fake_zernio.py:943-951` names this exact outcome —
"a publish that silently becomes a draft is a publication row describing a post
nobody can see" — and then only asserts the top-level key.

Not reachable from `post_info_for` today (it passes no `draft`), so this is a
WARNING rather than a blocker.

**Fix.** Add `draft` to the refused-override set with the same message shape the
legal fields use, and have `publish/guard._enforce_probe_gates` refuse a TikTok
`post_info` whose `draft` is not `False` — the guard already reads `post_info`
and needs no signature change.

---

## Info

### IN-01: `ops/store_secret.py --check` prints the last four characters of a secret

**File:** `ops/store_secret.py:128`

`print("OK: %s is stored (%d chars, ends ...%s)" % (name, len(value), value[-4:]))`.
For `supabase_db_url` this is harmless; for `zernio_api_key`,
`supabase_service_key` (BYPASSRLS) and `telegram_bot_token` it puts four
characters of the secret into the operator's terminal scrollback and shell
transcript. The length is already sufficient to confirm "the right one is
stored". Suggest a truncated SHA-256 fingerprint instead — the pattern
`connectors/tiktok_oauth._fingerprint` already establishes in this codebase.

### IN-02: The OAuth `state` nonce is written to the secret store and never read or deleted

**File:** `connectors/tiktok_oauth.py:209, 1056`

`cmd_authorize` does `set_secret(args.credential_ref + OAUTH_STATE_SUFFIX, state)`
and then verifies against the local `state` variable, never against the stored
one. `OAUTH_STATE_SUFFIX` has no other reader anywhere. Every `authorize` run
leaves another stale nonce in the machine-scoped store. Either delete the write
(the in-process comparison is correct for a single-process flow) or read the
stored value back so the check survives a two-invocation flow — but do not leave
a write-only secret that looks like a CSRF control.

### IN-03: `CREATOR_INFO_URL`, `INIT_URL` and `STATUS_URL` are defined, exported, and unused

**File:** `connectors/tiktok_oauth.py:148-150, 120-134`

Three publish-surface URLs in `__all__` with no reader. They are legitimate
transcription evidence, but as live module constants they advertise a direct
publish path in a module the module docstring says carries "ONLY the OAuth /
creator-info / publish-status surface". Move them into the docstring's cited
block, or add the comment that they exist as transcription and that any code
posting to `INIT_URL` must first pass `publish/guard.enforce_publish_invariants`.

### IN-04: Two divergent derivations of "where is the post id"

**File:** `publish/orchestrator.py:323-347` vs `connectors/zernio_client.py:208-213, 671-677`

The orchestrator searches `("postId","post_id","id","publish_id")` in `data` then
at the top level, using truthiness. The client searches
`(("data","postId"),("data","id"),("postId",),("id",))` using
`value is not None and value != ""`. `post_id` and `publish_id` are in one and
not the other; integer `0` is accepted by one and rejected by the other. Both
fail closed today (the client raises before the orchestrator sees the body), so
there is no live divergence — but Open Question 7 will be answered once, and it
should be answered in one place. Suggest the orchestrator import the client's
tuple, or drop `_platform_post_id`'s search entirely and let the adapter own the
extraction it already owns.

### IN-05: `skipped_non_numeric` always contains `postId` and `lastUpdated`

**File:** `metrics/collector.py:397-434, 599`

`_observations` correctly refuses to coerce non-numeric values, and correctly
reports the names it skipped. But `postId` and `lastUpdated` are non-numeric on
every successful response, so every `metrics.collected` event carries them. The
signal this field exists for — "the provider started returning numbers as
strings" — arrives as two extra entries in a list that already has two. Suggest
a `NON_METRIC_FIELDS` constant in the module (the test file already has one at
`tests/test_metrics_collector.py:57`) excluded from `skipped` before logging, so
a non-empty `skipped_non_numeric` means something.

### IN-06: `ops/record_probe.CAPABILITIES` duplicates `publish/guard.CAPABILITY_*` with no drift test

**File:** `ops/record_probe.py:66-76` vs `publish/guard.py:126-127`

The capability names are written twice as free-standing strings. `cmd_record`
warns on a name not in its own dict. If a third capability is added to the guard
and not here, the operator recording a legitimate probe is told
"A row under an unrecognised capability lifts nothing" — a false warning, which
is how a real warning stops being read. The project already pays for deliberate
duplication with drift tests (`test_the_fake_and_the_guard_name_the_same_disclosure_field`,
`test_the_guard_and_the_builder_agree_on_the_privacy_enum`); this one has none.

### IN-07: The TikTok photo disclosure gate depends on a caller-supplied `media_type`

**File:** `publish/guard.py:626-633`

`_enforce_probe_gates` decides whether Assumption A2's photo gate applies by
reading `post_info.get("media_type")`. A hand-assembled TikTok photo payload that
omits `media_type` (plausible if the bridge infers it from the media URL) sails
past the gate carrying `video_made_with_ai` on a photo post — the exact A2 hole.
Contrast the visibility gate, which refuses a payload that names *no*
`privacy_level` (`VisibilityNotSet`) precisely so absence cannot be an escape.
Low risk while `post_info_for` is the single construction site; worth the same
absence-is-refused treatment if `media_type` is ever the only signal.

### IN-08: D-ITEM-01 characterization — the advisory-lock fix is present; two residual gaps

**File:** `tests/conftest.py:94-97, 137-186`

For the record, since this was raised as an open defect: **the proposed fix is
implemented.** `TEST_SUITE_LOCK_KEY = 0x6D6564_69610002` (distinct from
`db/migrate.py`'s key), taken with `pg_try_advisory_lock` and then a blocking
`pg_advisory_lock` on a dedicated non-pooled connection held for the whole
session, released and closed in `finally`. Concurrent pytest processes now queue
rather than interleave, so the `LookupError: no pipeline_runs row with id 2` /
`DeadlockDetected` class of intermittent failure is closed.

Two residual gaps worth recording rather than fixing now:

* `GSD_TEST_NO_DB_LOCK=1` disables it, and nothing warns loudly in the run
  output when it is set — a stale env var in a shell would silently restore the
  original race, and the failures it produces are the ones that look like real
  defects.
* The lock protects against *concurrent* interference. It does not protect
  against the destructive-fixture problem in CR-03, which is a single-process
  hazard.

---

_Reviewed: 2026-08-28_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
