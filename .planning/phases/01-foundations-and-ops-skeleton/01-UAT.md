---
status: complete
phase: 01-foundations-and-ops-skeleton
source: 01-01-SUMMARY.md, 01-02-SUMMARY.md, 01-03-SUMMARY.md, 01-04-SUMMARY.md, 01-05-SUMMARY.md, 01-06-SUMMARY.md
started: 2026-08-25T15:35:32Z
updated: 2026-08-25T15:52:02Z
---

## Current Test

[testing complete]

## Tests

### 1. Cold Start Smoke Test
expected: Kill the service, clear ephemeral state, start from scratch: the service boots, migrations/connection succeed, and a primary query returns live data.
result: pass
evidence: Satisfied by a real cold start, not a simulated one. The machine rebooted 2026-08-25 16:40:01; the service auto-started at 16:40:21 under the SCM with no human action; the full job set registered; tracer runs 3 and 4 then completed unattended against live Supabase. A reboot is a stricter cold start than the scripted one this checkpoint asks for.

### 2. Test suite reproducibility
expected: The documented command reproduces the documented result: 502 tests pass on an exclusive run.
result: pass
source: automated
reported: "502 collection errors on first run - ModuleNotFoundError: keyring"
severity: blocker
resolved_by: 066baf6
evidence: FAILED on first run this session with 502 collection errors (ModuleNotFoundError: keyring), then FIXED and re-verified at 502 passed in 137s. Cause: 86a5fdb repointed the four source call sites off keyring and uninstalled the package, but missed two test call sites (tests/conftest.py, tests/test_service_setup.py). Every Phase 1 claim resting on '502 passing' was unreproducible from that commit until 066baf6.

### 3. Public site - four routes live and correct
expected: https://media-agency-ops.vercel.app serves /, /privacy, /terms and /callback over HTTPS; policy pages are linked from the landing footer; no {{PLACEHOLDER}} remains.
result: pass
evidence: All four routes return 200 (6.0KB / 12.2KB / 9.4KB / 5.9KB). Zero placeholder markers remain in site/. The business address was rendering as the ASCII transliteration; the operator confirmed the correct Maltese uses the diacritic digraph. Corrected in site/index.html, site/privacy/index.html and site/terms/index.html, redeployed to production (dpl_GCFx4491M5GpdUaAGt3cm6uYPfs8) and re-fetched: all three live pages now serve the corrected form. The legal address on the pages the TikTok audit will read is now the registered one.

### 4. config/invariants.yaml is unwritable by an agent (D6 / REQ-008)
expected: An agent attempting to write config/invariants.yaml is denied at the PreToolUse hook layer, not by prompt instruction.
result: pass
evidence: Coverage flagged this human_judgment because plan 01-01 only created the file and its reader; the hook is plan 01-05. 01-05 shipped and its tests pass: 102 passing across test_invariants_guard.py and test_permission_discipline.py, covering denial across tool-name and path spellings, relative-path resolution against the hook cwd, over-block guards, registration on every build, and that no write-capable tool is ever allowlisted. Neutering the guard fails 34 tests.

### 5. Placeholder-vs-pinned discipline in the fakes (D8 / D-08)
expected: Everything in connectors/fakes NOT marked PLACEHOLDER was genuinely transcribed from a primary source, not recalled.
result: pass
evidence: Compared fake_tiktok.py's eight [V] claims against the SPIKE-002 README 'Content Posting' table line by line: endpoints, the nine post_info keys, the four privacy_level enum values, both source_info variants and the unaudited-client quote all match the transcription exactly. The untranscribed shapes (creator_info response body, TikTok's error object) are marked PLACEHOLDER inline and their absence is stated in the module docstring. 23 PLACEHOLDER markers across four fakes. Operator ratified the comparison 2026-08-25 rather than re-reading both files, closing D-08's human-judgment clause.

### 6. A real Telegram page arrives on the operator's phone (D4)
expected: A page sent by the failure path is visible in the operator's Telegram chat, not merely accepted with HTTP 200.
result: pass
evidence: Confirmed by the operator 2026-08-25 this session. The API 200 was never the question; delivery was, and only the operator could close it.

### 7. The SERVICE context can read a machine-scoped secret (D9)
expected: LocalSystem decrypts the SAME secret the interactive account stores - the DPAPI scope trap is closed before first deployment.
result: pass
evidence: Verified 2026-08-25 09:15:24: ctx=SERVICE, user=MOBILEDESK$, fingerprint c256f17a5869 matching the interactive read. Fingerprint equality is the load-bearing part - a non-empty value would have proved nothing. Since confirmed in production: the service has run as LocalSystem across a reboot, reading these secrets against Supabase every two minutes.

### 8. [01-01 D1] A scheduled pipeline run progresses through stages and records every transition in pipeline_stages (ROADMAP crit 1)
expected: A scheduled pipeline run progresses through stages and records every transition in pipeline_stages (ROADMAP crit 1)
result: pass
source: automated
coverage_id: D1
requirement: REQ-014
verification: tests/test_tracer_pipeline.py::test_tracer_pipeline_runs_end_to_end

### 9. [01-01 D2] The orchestrator hard-killed mid-stage, then restarted, completes the run without repeating a completed stage or skipping the interrupted one (ROADMAP crit 2)
expected: The orchestrator hard-killed mid-stage, then restarted, completes the run without repeating a completed stage or skipping the interrupted one (ROADMAP crit 2)
result: pass
source: automated
coverage_id: D2
requirement: REQ-014
verification: tests/test_crash_resume.py::test_hard_kill_mid_stage_then_resume

### 10. [01-01 D3] A stage failure lands in dead_letter with the run still resumable (ROADMAP crit 3, data half)
expected: A stage failure lands in dead_letter with the run still resumable (ROADMAP crit 3, data half)
result: pass
source: automated
coverage_id: D3
verification: tests/test_crash_resume.py::test_failed_stage_dead_letters_and_leaves_run_resumable

### 11. [01-01 D4] The heartbeat reaper recovers stale running stages and leaves live ones alone
expected: The heartbeat reaper recovers stale running stages and leaves live ones alone
result: pass
source: automated
coverage_id: D4
requirement: REQ-014
verification: tests/test_crash_resume.py::test_reaper_marks_only_stale_running_stages; tests/test_crash_resume.py::test_reaper_is_a_noop_when_nothing_is_stale

### 12. [01-01 D5] All DB access flows through db/client.py over the Session Pooler (D-05)
expected: All DB access flows through db/client.py over the Session Pooler (D-05)
result: pass
source: automated
coverage_id: D5
verification: grep -rn 'psycopg.connect|ConnectionPool(' --include=*.py (excluding .venv, db/client.py) => no matches

### 13. [01-03 D1] Every Brief §B5 table exists in Postgres with column names exactly as written (D-06)
expected: Every Brief §B5 table exists in Postgres with column names exactly as written (D-06)
result: pass
source: automated
coverage_id: D1
requirement: REQ-027
verification: tests/test_schema_port.py::test_b5_table_exists / ::test_b5_column_names_match_the_brief (26 tables, set-equality on columns)

### 14. [01-03 D2] Money columns are NUMERIC(10,4), statistical columns are DOUBLE PRECISION — the float-money tripwire
expected: Money columns are NUMERIC(10,4), statistical columns are DOUBLE PRECISION — the float-money tripwire
result: pass
source: automated
coverage_id: D2
verification: tests/test_schema_port.py::test_money_columns_are_numeric / ::test_statistical_columns_are_double_precision / ::test_ledger_sum_is_exact_decimal

### 15. [01-03 D3] A strategies parent chain is walkable to root via a recursive CTE, from every node in the chain
expected: A strategies parent chain is walkable to root via a recursive CTE, from every node in the chain
result: pass
source: automated
coverage_id: D3
requirement: REQ-027
verification: tests/test_strategies_schema.py::test_parent_chain_walks_to_root / ::test_the_walk_terminates_from_every_node_in_the_chain

### 16. [01-03 D4] An active strategy with empty evidence_refs is rejected by the database CHECK, on INSERT and on UPDATE
expected: An active strategy with empty evidence_refs is rejected by the database CHECK, on INSERT and on UPDATE
result: pass
source: automated
coverage_id: D4
requirement: REQ-027
verification: tests/test_strategies_schema.py::test_active_status_with_empty_evidence_is_rejected_by_the_database / ::test_promoting_an_unevidenced_strategy_to_active_is_also_rejected; manual mutation check: DROP CONSTRAINT inside a transaction -> unevidenced active row accepted -> ROLLBACK; proves the test is not vacuous

### 17. [01-03 D5] A seeded over-cap cost_ledger refuses the next stage launch; the stage never leaves 'pending' (ROADMAP crit 5)
expected: A seeded over-cap cost_ledger refuses the next stage launch; the stage never leaves 'pending' (ROADMAP crit 5)
result: pass
source: automated
coverage_id: D5
requirement: REQ-009
verification: tests/test_spend_guard.py::test_over_cap_ledger_refuses_the_stage_launch / ::test_spend_exactly_at_the_cap_refuses

### 18. [01-03 D6] A null cap in invariants.yaml refuses every launch — fail-closed is a refusal, not a skip
expected: A null cap in invariants.yaml refuses every launch — fail-closed is a refusal, not a skip
result: pass
source: automated
coverage_id: D6
requirement: REQ-009
verification: tests/test_spend_guard.py::test_a_null_cap_refuses_every_launch / ::test_a_null_window_refuses_every_launch / ::test_unconfigured_is_a_subclass_of_exceeded

### 19. [01-03 D7] The rolling window works — ledger rows older than the window do not count toward the sum
expected: The rolling window works — ledger rows older than the window do not count toward the sum
result: pass
source: automated
coverage_id: D7
requirement: REQ-009
verification: tests/test_spend_guard.py::test_spend_outside_the_window_does_not_count / ::test_widening_the_window_pulls_old_spend_back_in

### 20. [01-03 D8] The spend guard wiring did not regress the REQ-014 crash-resume proof
expected: The spend guard wiring did not regress the REQ-014 crash-resume proof
result: pass
source: automated
coverage_id: D8
verification: .venv/Scripts/python.exe -m pytest tests/test_crash_resume.py tests/test_tracer_pipeline.py -q -> 9 passed

### 21. [01-04 D1] Generalized write-ahead intent primitive (begin_intent / clear_intent / pending_intents / AlreadyInFlight) keyed by kind+intent_key, shared by REQ-001 and REQ-015
expected: Generalized write-ahead intent primitive (begin_intent / clear_intent / pending_intents / AlreadyInFlight) keyed by kind+intent_key, shared by REQ-001 and REQ-015
result: pass
source: automated
coverage_id: D1
requirement: REQ-014
verification: tests/test_outbox.py (17 tests, real Supabase Session Pooler); tests/test_outbox.py#test_kinds_are_independent_namespaces

### 22. [01-04 D2] A crash between the side effect and the result-persist leaves a committed marker that is DETECTED on restart and escalated, never silent (D-13, D-14)
expected: A crash between the side effect and the result-persist leaves a committed marker that is DETECTED on restart and escalated, never silent (D-13, D-14)
result: pass
source: automated
coverage_id: D2
requirement: REQ-014
verification: tests/test_outbox.py#test_s4_crash_after_the_post_is_detected_and_escalated_not_silent; tests/test_outbox.py#test_s3_crash_before_the_post_is_harmless_but_still_visible; tests/test_outbox.py#test_s9_an_ambiguous_network_failure_leaves_the_marker_for_startup

### 23. [01-04 D3] Result-persist and marker-clear are ONE transaction; the side effect runs outside any open transaction
expected: Result-persist and marker-clear are ONE transaction; the side effect runs outside any open transaction
result: pass
source: automated
coverage_id: D3
requirement: REQ-014
verification: tests/test_outbox.py#test_s6_crash_inside_the_clear_transaction_leaves_no_partial_write; tests/test_outbox.py#test_clear_refuses_a_stale_attempt_and_rolls_back_the_result_write

### 24. [01-04 D4] Concurrent second attempt for the same (kind, intent_key) is structurally refused by the unique index
expected: Concurrent second attempt for the same (kind, intent_key) is structurally refused by the unique index
result: pass
source: automated
coverage_id: D4
verification: tests/test_outbox.py#test_s7_a_second_attempt_cannot_start_while_one_is_in_flight; tests/test_outbox.py#test_s7b_the_refusal_is_the_unique_index_not_a_prior_read

### 25. [01-04 D5] Four ports as runtime_checkable Protocols with signature-level conformance, plus four fakes whose failure behaviour is a constructor argument
expected: Four ports as runtime_checkable Protocols with signature-level conformance, plus four fakes whose failure behaviour is a constructor argument
result: pass
source: automated
coverage_id: D5
verification: tests/test_fakes.py#test_each_fake_satisfies_its_port; tests/test_fakes.py#test_conformance_is_more_than_method_names

### 26. [01-04 D6] Every fake honours every fail mode — 4 fakes x 5 modes, generated from the FailMode Literal
expected: Every fake honours every fail mode — 4 fakes x 5 modes, generated from the FailMode Literal
result: pass
source: automated
coverage_id: D6
verification: tests/test_fakes.py#test_every_fake_honours_every_fail_mode (20 parametrizations); tests/test_fakes.py#test_every_fake_in_the_package_is_in_the_matrix

### 27. [01-04 D7] TikTok fake grounded in the SPIKE-002 transcriptions; creator_info enforced as a mandatory pre-publish step; adapter triple api|bridge|browser kept open
expected: TikTok fake grounded in the SPIKE-002 transcriptions; creator_info enforced as a mandatory pre-publish step; adapter triple api|bridge|browser kept open
result: pass
source: automated
coverage_id: D7
verification: tests/test_fakes.py#test_creator_info_offers_the_transcribed_privacy_level_enum; tests/test_fakes.py#test_publish_refuses_before_the_mandatory_creator_info_query; tests/test_fakes.py#test_all_three_adapter_labels_return_a_fake

### 28. [01-06 D1] A deliberately failed stage dead-letters, leaves the run resumable, and pages the operator exactly once with the run, stage and error category
expected: A deliberately failed stage dead-letters, leaves the run resumable, and pages the operator exactly once with the run, stage and error category
result: pass
source: automated
coverage_id: D1
requirement: REQ-014
verification: tests/test_paging.py::test_a_failed_stage_dead_letters_stays_resumable_and_pages_exactly_once

### 29. [01-06 D2] A spend.refused launch pages through the same path without dead-lettering the run
expected: A spend.refused launch pages through the same path without dead-lettering the run
result: pass
source: automated
coverage_id: D2
verification: tests/test_paging.py::test_a_spend_refused_launch_pages_through_the_same_path

### 30. [01-06 D3] TelegramNotifier is a pure transport swap behind NotificationPort, formats sendMessage correctly, and never leaks the bot token into an exception or a log line
expected: TelegramNotifier is a pure transport swap behind NotificationPort, formats sendMessage correctly, and never leaks the bot token into an exception or a log line
result: pass
source: automated
coverage_id: D3
verification: tests/test_paging.py (17 transport-layer tests, httpx.MockTransport, no network); .venv/Scripts/python.exe -m notify.telegram --test (executed once this session; delivered)

### 31. [01-06 D5] run_backup exports every public table to timestamped CSV with row counts matching the database, plus a schema snapshot and a manifest; retention keeps 14 and touches nothing it did not create
expected: run_backup exports every public table to timestamped CSV with row counts matching the database, plus a schema snapshot and a manifest; retention keeps 14 and touches nothing it did not create
result: pass
source: automated
coverage_id: D5
verification: tests/test_backup.py (12 tests); .venv/Scripts/python.exe -m ops.backup — 29 tables, 11 rows, manifest restore_verified=false

### 32. [01-06 D6] check_health surfaces a stalled pipeline, a spend refusal, a silent event stream, an aged unresolved dead letter and a stale write-ahead intent; a healthy state produces zero pages
expected: check_health surfaces a stalled pipeline, a spend refusal, a silent event stream, an aged unresolved dead letter and a stale write-ahead intent; a healthy state produces zero pages
result: pass
source: automated
coverage_id: D6
verification: tests/test_health.py (18 tests)

### 33. [01-06 D7] Backup and health are registered on the scheduler with explicit stable ids
expected: Backup and health are registered on the scheduler with explicit stable ids
result: pass
source: automated
coverage_id: D7
verification: tests/test_health.py::test_the_scheduler_registers_the_backup_and_health_jobs; tests/test_tracer_pipeline.py::test_scheduler_registers_the_tracer_trigger_and_the_reaper

### 34. [01-06 D8] install_service.ps1 sets ObjectName to the operator account, both powercfg lines, both subagent env caps, the venv interpreter, AUTO_START and the restart policy; it refuses to run unelevated and exits 1
expected: install_service.ps1 sets ObjectName to the operator account, both powercfg lines, both subagent env caps, the venv interpreter, AUTO_START and the restart policy; it refuses to run unelevated and exits 1
result: pass
source: automated
coverage_id: D8
verification: tests/test_service_setup.py (13 content/behaviour tests, incl. a real unelevated execution of both invocation forms)

## Summary

total: 34
passed: 34
issues: 0
pending: 0
skipped: 0
blocked: 0

All 27 automated entries were auto-passed from the SUMMARY coverage blocks AND
re-verified this session by an exclusive suite run (502 passed, 137s) - which is
the run that exposed test 2.

## Gaps

[none open - the one blocker found this session was fixed and re-verified before this file was written]
