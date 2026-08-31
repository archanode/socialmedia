---
status: complete
phase: 02-publish-path
source: [02-01-SUMMARY.md, 02-02-SUMMARY.md, 02-03-SUMMARY.md, 02-04-SUMMARY.md, 02-05-SUMMARY.md, 02-08-SUMMARY.md]
started: 2026-08-28T14:21:03Z
updated: 2026-08-31T00:00:00Z
---

## Current Test

none -- all 61 tests answered. 61 passed, 0 pending, 0 blocked, 0 open gaps.

## Tests

### 1. Cold Start Smoke Test
expected: Stop MediaSystemOrchestrator, start it from scratch. The scheduler boots with no errors, migrations are intact, and a primary query (pipeline_runs / events) returns live data. Catches startup races and silent seed failures that pass against warm state.
result: pass
evidence: |
  Operator performed the stop/start. Verified from the log rather than from the
  report: a NEW `Scheduler started` at 2026-08-28 16:38:34, later than the
  pre-test marker of 2026-08-27 23:32:10, with all five jobs registered
  (trigger:tracer, job:reaper, job:backup, job:health, job:metrics) and reap_job
  executing successfully at 16:40:35. `python -m db.migrate` -> "no pending
  migrations". `python -m ops.health --dry-run` -> "Healthy: no findings."
  Two ERRORs at 15:47 and 16:16 predate the restart and are logged as G-02-1;
  they are not cold-start defects.

### 2. [02-01 D12] The submit CLI is the real entry point: both `python ops/submit.py` and `python -m ops.sub
expected: Running `python ops/submit.py --help` and `python -m ops.submit --help` both work, and a real submit now goes through the WIRED production path (plan 02-08 landed) rather than exiting with the 'not wired yet' message. Without a Zernio account it should fail at the credential/adapter step, NOT at argument parsing.
rationale: The exit path was exercised by hand this session and behaved as designed, but no automated test drives the CLI's argv surface. A human should re-run it after plan 02-08 flips production_defaults() from raising to returning, because that is the moment this command starts making real posts.
result: pass
evidence: |
  Run against the LIVE Supabase project on 2026-08-28, operator driving the
  console. Part A -- the argv surface: `-m ops.submit` prints
  `--asset --file --kind {image,video} --caption --channels` plus
  `--privacy-level` with all four TikTok values, and NOT the pre-02-08 "not
  wired yet" exit.

  Part B -- a real submit. `assets`/`channels` were empty (the suite truncates
  both; see G-02-1), so one asset `uat-brand` and one Instagram channel
  `@uat_brand_ig` were seeded with NO active `accounts` row -- which IS the
  "no Zernio account" condition this test names. Instagram deliberately:
  `build_instagram_post_info` needs no disclosure probe, so the run clears
  refusal pass 1 and the refusal observed is the ADAPTER one.

  The submit reached refusal pass 2 and refused channel 1 with
  `account_not_configured`, printing the remediation (the UPDATE naming
  channel_id 1 and the Zernio dashboard). Confirmed in the database rather than
  from the console line:
    content_items id=1 status='refused' uuid=feb792f4-a6ab-4678-afc4-4044cca0652e
    content_variants  -> the 'hand-written' row exists, asset_path + caption set
    publications 0, approvals 0, write_ahead_intents 0
    events id=34 category='publish.refused' reason='account_not_configured'
  Zero approvals and zero intent markers is the load-bearing half: refusal pass
  2 runs BEFORE approval by design, so an unconfigured channel leaves nothing to
  reconcile later. It failed at the credential/adapter step, not at argument
  parsing -- which is exactly what the test asks.

  Two operator-console notes, neither a code defect. `--channels @uat_brand_ig`
  unquoted made PowerShell read `@` as the splatting operator and expand an
  undefined variable, so argparse correctly reported a missing argument; quoting
  fixes it. And the first verification query used `events.kind`, which does not
  exist -- the table is (id, ts, category, detail).

### 3. [02-02 D12] The CLI exposes authorize / rotate / status / verify-persisted against the LIVE endpoint, 
expected: `python -m connectors.tiktok_oauth --help` lists authorize / rotate / status / verify-persisted, and no verb prints a token value anywhere. The live verbs cannot run: there is no TikTok developer app yet (plan 02-06).
rationale: Only `--help` and the module import are exercisable without credentials. Every live verb is blocked on a TikTok developer app that does not exist yet; plan 02-06 is where a human drives authorize/rotate/verify-persisted against the real endpoint, and that is the first moment the CLI's argv surface, the consent round trip and the state check actually run.
result: pass
evidence: |
  Operator ran both exercisable commands on 2026-08-28.

  `--help` lists all four verbs -- authorize, rotate, status,
  verify-persisted -- plus `--credential-ref`, and states in its own
  description: "Separate from the Zernio publish path, which never holds a
  TikTok token. No verb ever prints a token value."

  `status` runs read-only and refuses correctly:
    "no accounts row with credential_ref='tiktok_direct_oauth'"
  which is the right state -- there is no TikTok developer app yet, and that
  absence is precisely what plan 02-06 is blocked on. authorize and rotate were
  deliberately NOT run; driving them live is 02-06's job, not this test's.

  What the commands proved vs. what was read: `--help` proves the verb surface.
  It cannot prove the token claim, so the module's 34 print/log sites were
  audited directly. Every site touching a token wraps it in `_fingerprint()`
  (SHA-256 truncated to 16 hex chars, line 260); `rotate` prints only the
  boolean `before != after` (line 1124); the authorize error path prints
  "no code found in what you pasted" (line 1069) rather than echoing the paste.
  The claim holds TODAY, by code discipline.

  It is not GUARDED, and that is logged as G-02-2 below.

### 4. [02-03 D11] The operator CLI records, lists and revokes probes, refusing empty evidence and reporting 
expected: `python -m ops.record_probe --list` runs; recording with empty --evidence is refused; recording a duplicate reports it rather than silently overwriting an earlier observation.
rationale: The importable insert path (record_probe/delete_probe) is covered by tests, but no automated test drives this CLI's argv surface. A human should exercise it directly at plan 02-07, because that is the moment its output is the basis for lifting the D-32 cap on a live account — and the wording of the flag-state print is what the operator will be reading when they decide.
result: pass
evidence: |
  Operator drove all four sub-steps on 2026-08-28. Run under
  `--platform uat-sandbox`, NOT `tiktok`, on purpose: `--platform` is free text
  (lowercased, no allowlist) while `capability_probe_passed` looks up an exact
  platform string, so a sandbox row is inert. A real tiktok/public_visibility
  row would have armed REQ-032's live gate on throwaway UAT evidence -- and
  `capability_probes` is in conftest's NOT_TRUNCATED set, so unlike every other
  table here it would have survived the next pytest run and still been there
  tomorrow.

  `--list` on an empty table is the best output in this CLI. It does not report
  emptiness, it reports what the emptiness CAUSES -- TikTok pinned to
  SELF_ONLY (D-32), Facebook refused (REQ-002/OQ2), TikTok photo refused
  (REQ-002/A2) -- and then states that this is the correct default, not an
  error. That is the wording an operator reads at 02-07 while deciding whether
  a cap comes off, and it answers the question they actually have.

  Empty `--evidence` refused. Duplicate REPORTED, not applied: "ALREADY
  RECORDED -- nothing changed", echoing back the FIRST observation's evidence
  and verified_at (15:05:57) and naming --revoke as the way to supersede. The
  later, weaker claim did not displace the observation a human actually made.

  Confirmed in the database rather than from the console:
    capability_probes -> [] after revoke; no residue in a NOT_TRUNCATED table
    events id=35 'capability.probe_recorded' carrying the evidence text
    events id=36 'capability.probe_revoked'
  The duplicate attempt emitted NO event, which is right on a "nothing changed"
  reading. Noted as an observation and not a gap: `publish.refused` DOES log a
  refusal that changed nothing, so the two paths differ in convention. If an
  audit ever needs "who tried to supersede an observation and when", this is
  where that answer is missing.

### 5. [02-04 D5] The 02-01 forward obligation on the D-14 recovery probe, resolved as a recorded absence ra
expected: You accept that NOT implementing the D-14 recovery probe is correct: Zernio documents no read surface keyed on a caller-supplied reference, so any probe would answer a different question. A test can prove the absence; only a human can judge the absence is RIGHT.
rationale: The test proves published_post_id is absent; it cannot prove the ABSENCE is correct. That claim rests on a reading of Zernio's documented read surfaces made from docs fetched 2026-08-27, and plan 02-07's live session is the first chance to see whether an undocumented lookup exists. A human should confirm the reasoning in COVERAGE.md's recorded-absence row before it hardens into an unexamined assumption.
result: pass
evidence: |
  Operator accepted the REASONING and, on the recommendation below, narrowed the
  CLAIM. Passed on the first, not the second.

  The reasoning is sound and was verified against code, not just quoted from
  COVERAGE.md. A probe on `get-analytics` needs a post id that only a successful
  publish RESPONSE carries -- precisely what is lost in the crash the probe
  exists for -- so it cannot be asked the question at all. Verified:
  `ZernioPublisher` implements no `published_post_id`; publish/orchestrator.py
  :494 `getattr` misses; :496 `_probe_published` raises NeedsOperator; the
  write-ahead marker is left in place, nothing retried, and the log carries the
  literal recovery command. Halting beats a probe that answers "how did that
  post do" in place of "does a post exist" -- that substitution converts a
  known-uncertain state into a confidently wrong one, which is the double-post
  REQ-001 forbids.

  What was NOT accepted as written: the note claimed Zernio documents no read
  surface keyed on a caller-supplied reference -- an API-WIDE claim. Its whole
  evidentiary base is six doc pages fetched 2026-08-27 (analytics,
  authentication, rate-limits, and the three platform pages). No API index or
  endpoint reference was ever fetched, so a post-list or post-history endpoint
  would sit on a page nobody opened. And such an endpoint would permit a REAL
  probe -- enumerate recent posts, match on caption or an embedded idempotency
  token -- an alternative design considered nowhere in the phase. The note ruled
  out the analytics endpoint and stopped, as though it were the only candidate.

  Three actions taken rather than passing the overclaim through:
    - COVERAGE.md note [3] narrowed to "on the six documented pages fetched
      2026-08-27", naming them, and saying outright this is what was CHECKED and
      not a survey of the API.
    - The post-list alternative written into note [3] as a forward obligation.
    - WINDOWS.md #16 (unmet-truth) carries it to the ship gate: at 02-07, with an
      account and a live API reference, look for a post-list/history endpoint
      BEFORE the absence hardens into permanent design.

  The cost of being wrong is not abstract and lands on the operator: every crash
  between the platform call and the local record halts that channel until a human
  runs ops.publish_recover. Acceptable at Phase 2's one post; Phase 3 publishes
  at volume, and that is when this decision is really tested.

### 6. [02-04 D6] Zernio's [M] audited-client claim and the [ASSUMED] transport values (base URL, publish pa
expected: You accept that Zernio's audited-client claim and the four [ASSUMED] transport values (base URL, publish path, auth header, response envelope) remain UNSETTLED and are carried to the ship gate in .planning/WINDOWS.md -- plan 02-07's first live call is the only thing that can resolve them.
result: pass
evidence: |
  Operator accepted that these stay UNSETTLED. Verified the carrying is real
  rather than asserted, since that is the whole substance of this test.

  Each [ASSUMED] value is tagged inline at the line where it is hard-coded, and
  each has a ledger entry pointing at that line:
    connectors/zernio_client.py:153  API_BASE            -> WINDOWS #6
    connectors/zernio_client.py:162  PUBLISH_PATH        -> WINDOWS #7
    connectors/zernio_client.py:416  Authorization: Bearer -> WINDOWS #8
    connectors/zernio_client.py:196  PUBLISH_POST_ID_PATHS / 200-error markers -> WINDOWS #9
  All four open. The module's own header (lines 29-44) separates what is CITED
  from what is ASSUMED before any code appears, and names 02-07 as the resolver.

  The audited-client claim is tagged [M] in 02-RESEARCH with an explicit
  instruction not to let planning language harden it, which is CLAUDE.md's
  evidence discipline applied to the vendor claim the entire D-29 bridge
  decision rests on.

  Why this is a pass and not a deferral in disguise: the auth header is designed
  to fail LOUDLY as a 401 on call one rather than degrade quietly, and the
  response-envelope reader accepts both wrapped and flat shapes so a wrong guess
  loses nothing. The assumptions are placed where being wrong is immediately
  visible, not where it is survivable-but-silent. A passing test cannot
  substitute for an observation, and nothing here pretends otherwise.

### 7. [02-05 D8] REQUIREMENTS.md records the D-45 REQ-016 amendment and REQ-015's broad pre-flight reading,
expected: You agree the D-45 amendment to REQ-016 is HONEST -- that honoring what the bridge exposes really does preserve REQ-016's intent, given Meta's rate-limit headers go to Zernio and never to us. A command can prove the text is present; only you can judge it is not a rationalization.
rationale: The command proves the amendment text is present; it cannot prove the amendment is HONEST -- that the substituted mechanism really does preserve REQ-016's intent on the bridge path, and that no other clause was weakened in passing. That is a reading a human has to make, and it is the exact judgment D-45 exists to force into the open. Read the REQ-016 blockquote against 02-CONTEXT.md D-45 before this hardens into an unexamined amendment.
result: pass
evidence: |
  Operator judged the amendment HONEST, and had one delegation written into it
  that the amendment left unsaid.

  The load-bearing claim was checked in code, not accepted from the blockquote.
  The amendment rests on the PROACTIVE half carrying REQ-016's intent, and that
  half is really implemented: metrics/collector.py:438 `_rate_limit_exhausted`
  stops the cycle BEFORE a 429 when X-RateLimit-Remaining <= RATE_LIMIT_RESERVE
  (1), logs `metrics.deferred` with the remaining budget, and breaks.
  connectors/zernio_client.py:315 reads whatever X-RateLimit-* / Retry-After a
  response carries.

  Two details that distinguish this from a weakened clause dressed up. An absent
  header yields None and is explicitly NOT exhaustion -- "not observed, never
  zero" -- so it neither fabricates a stop nor invents a budget. And an
  unparseable header returns None rather than 0, because "returning 0 would
  claim we are out of budget". The code refuses to manufacture the observation
  the requirement asks for, which is the opposite of what a rationalization
  does.

  What the amendment did NOT say, now added to REQ-016: backing off against
  Zernio's budget is not backing off against Meta's. On the bridge path,
  compliance with META's limits is DELEGATED to Zernio and unverifiable from our
  side -- we never see the header, so we cannot confirm the provider honors it.
  Defensible, because Zernio's budget is the only one our own calls can
  exhaust; but REQ-016's original clause was about Meta's limits specifically,
  and a later session could read the amendment as "we handle Meta's rate
  limits" when what we handle is Zernio's. The added clause says so plainly and
  points at REQ-032: if the adapter ever moves to `api`, the header becomes ours
  again and the original clause applies unamended.

### 8. [02-08 D10] The wired publish path works against the LIVE Zernio API and a real Supabase bucket
expected: The wired publish path works against the LIVE Zernio API and a real Supabase bucket. This cannot be tested without a Zernio account (plan 02-07).
rationale: Every proof here runs against contract-grounded fakes and a stub storage client. The Zernio base URL, publish path, auth header shape and response envelope are all [ASSUMED] (02-RESEARCH A4 / Open Question 7), and no live authenticated call has been made — that is plan 02-07's job, and it is the only thing that can confirm this wiring reaches a real platform.
result: pass
evidence: |
  UNBLOCKED and PASSED 2026-08-31. One hand-written item published to Instagram
  live, through the real path: submit -> Telegram approval on the operator's
  phone -> guard -> upload -> Zernio -> publications row. Confirmed on the
  account by the operator, and independently via
  GET /v1/posts?accountId=6a95338e77555aae0134988b, which returns the post with
  platforms[0].status='published' and platformSpecificData.isAiGenerated=true --
  so REQ-002's disclosure flag is verified ON A REAL POST, not in a fake.
  publications id=2: platform_post_id=6a958f886436ee94a86e110b, ai_disclosed=true,
  status='published'. That is ROADMAP criterion 1 as amended by D-46.

  It did NOT pass on the first attempt, and the failures are the substance of
  this test rather than noise around it. In order:

  1. The read-only pre-flight (run BEFORE the one-way door, on the recommendation
     that this test's own rationale implies) found the publish envelope wrong in
     almost every key, and `isAiGenerated` nested under a `settings` key the API
     does not read. Had we published first, the post would have gone out
     UNLABELLED while publications.ai_disclosed recorded True -- REQ-002 violated
     in a way the forensic log calls compliant. WINDOWS #18.
  2. `--channels "@ginrummysuper"` resolved to the FACEBOOK channel, because
     `_resolve_channels` keyed a dict on handle alone and the brand uses one
     @name on both platforms. Caught only because Facebook is refused-closed by
     REQ-002. With that probe recorded it would have published to the wrong
     platform and reported success. Now refused with both candidates named.
  3. The D-34 asset bucket did not exist. Health said "Healthy: no findings"
     that morning; the failure surfaced at upload, AFTER the operator had
     approved on their phone. WINDOWS #19, now checked by health.
  4. The publish then SUCCEEDED and was recorded as FAILED: two post-id
     extractors with different vocabularies, one of which found the id and one
     of which did not. The record and the world disagreed -- the direction
     REQ-001 exists to prevent. Reconciled with evidence via ops/publish_recover;
     both extractors now agree and a test asserts they always will. WINDOWS #21.

  Four defects, three of them REQ-violating in production and none catchable by
  the 838 tests that were green at the time. Every one was found in the last
  hundred metres, by looking rather than by asserting -- which is the argument
  for this test existing as a live human-driven step at all.

  Resolved by this test's own run: WINDOWS #6 (base URL, corrected), #7 (publish
  path, corrected), #8 (auth header -- VERIFIED, and the assumption was right),
  #9 (both envelopes, transcribed live), #16 (GET /v1/posts exists, so the D-14
  recovery probe is buildable and the recorded absence WAS an overclaim).

### 9. [02-01 D1] One hand-written item publishes end to end to one Instagram channel through the real CLI-backed path (submit -> Telegram approval -> guard -> upload -
expected: One hand-written item publishes end to end to one Instagram channel through the real CLI-backed path (submit -> Telegram approval -> guard -> upload -> adapter -> publications row) against the fake transport
result: pass
source: automated
coverage_id: D1
covered_by: tests/test_publish_idempotency.py#test_single_channel_publish_end_to_end

### 10. [02-01 D2] The approval decision row and every per-channel begin_intent marker land in ONE committed transaction (D-39, REQ-001 same-transaction wording)
expected: The approval decision row and every per-channel begin_intent marker land in ONE committed transaction (D-39, REQ-001 same-transaction wording)
result: pass
source: automated
coverage_id: D2
covered_by: tests/test_publish_idempotency.py#test_the_approval_decision_and_every_intent_share_one_transaction

### 11. [02-01 D3] A crash between the platform call and the local record replays to exactly one platform post per channel (ROADMAP success criterion 2)
expected: A crash between the platform call and the local record replays to exactly one platform post per channel (ROADMAP success criterion 2)
result: pass
source: automated
coverage_id: D3
covered_by: tests/test_publish_idempotency.py#test_crash_between_platform_call_and_record_replays_to_exactly_one_post, tests/test_publish_idempotency.py#test_crash_after_marker_before_platform_call_retries_cleanly, tests/test_publish_idempotency.py#test_a_timeout_that_actually_landed_is_not_double_posted

### 12. [02-01 D4] A published (content_item_id, channel_id) pair is refused before any platform call; a failed row permits exactly one retry of that channel only (D-40)
expected: A published (content_item_id, channel_id) pair is refused before any platform call; a failed row permits exactly one retry of that channel only (D-40)
result: pass
source: automated
coverage_id: D4
covered_by: tests/test_publish_idempotency.py#test_published_row_refuses_republish_but_failed_row_permits_retry, tests/test_publish_idempotency.py#test_crash_mid_fanout_retries_only_failed_channels

### 13. [02-01 D5] idempotency_key is the byte-identical deterministic derivation f'{content_item_id}:{channel_id}', and a duplicate raises on the UNIQUE constraint
expected: idempotency_key is the byte-identical deterministic derivation f'{content_item_id}:{channel_id}', and a duplicate raises on the UNIQUE constraint
result: pass
source: automated
coverage_id: D5
covered_by: tests/test_publish_idempotency.py#test_idempotency_key_is_deterministic, tests/test_publish_idempotency.py#test_duplicate_idempotency_key_raises, tests/test_publish_idempotency.py#test_second_begin_intent_for_same_channel_raises_already_in_flight

### 14. [02-01 D6] Disclosure refusal is unconditional and side-effect free: absent and present-but-false refuse identically, an empty post_info refuses, and a refusal p
expected: Disclosure refusal is unconditional and side-effect free: absent and present-but-false refuse identically, an empty post_info refuses, and a refusal produces no upload, no platform call, no marker and no publications row (REQ-002)
result: pass
source: automated
coverage_id: D6
covered_by: tests/test_publish_idempotency.py#test_rejects_missing_and_false_disclosure_identically, tests/test_publish_idempotency.py#test_empty_post_info_refused, tests/test_publish_idempotency.py#test_refusal_produces_zero_side_effects

### 15. [02-01 D7] creator_info() pre-flight runs per channel under the platform-conditional contract: AccountStatusUnavailable is a logged graceful skip that lets the p
expected: creator_info() pre-flight runs per channel under the platform-conditional contract: AccountStatusUnavailable is a logged graceful skip that lets the publish proceed; any other creator_info error fails that channel closed
result: pass
source: automated
coverage_id: D7
covered_by: tests/test_publish_idempotency.py#test_account_status_unavailable_is_logged_graceful_skip, tests/test_publish_idempotency.py#test_creator_info_other_error_fails_closed

### 16. [02-01 D8] Telegram approval callbacks from any chat other than the operator's are ignored and logged; the item stays unpublished (T-01-23 / T-02-08)
expected: Telegram approval callbacks from any chat other than the operator's are ignored and logged; the item stays unpublished (T-01-23 / T-02-08)
result: pass
source: automated
coverage_id: D8
covered_by: tests/test_publish_idempotency.py#test_a_spoofed_chat_approval_is_ignored

### 17. [02-01 D9] publish/guard.py registers the concrete tool name publish_content_item with the REQ-010 gate at import (D-41, WR-07)
expected: publish/guard.py registers the concrete tool name publish_content_item with the REQ-010 gate at import (D-41, WR-07)
result: pass
source: automated
coverage_id: D9
covered_by: tests/test_publish_idempotency.py#test_the_publish_tool_name_is_registered_with_the_gate_at_import

### 18. [02-01 D10] FakeZernioPublisher is exported from connectors.fakes and passes the full fake x fail-mode matrix, including partial_write and placeholder-announcemen
expected: FakeZernioPublisher is exported from connectors.fakes and passes the full fake x fail-mode matrix, including partial_write and placeholder-announcement discipline
result: pass
source: automated
coverage_id: D10
covered_by: tests/test_fakes.py#test_every_fake_in_the_package_is_in_the_matrix, tests/test_fakes.py#test_every_fake_honours_every_fail_mode

### 19. [02-01 D11] All five Phase-2 secret names are registered in ops/store_secret.py KNOWN with descriptions in the existing style (D-22)
expected: All five Phase-2 secret names are registered in ops/store_secret.py KNOWN with descriptions in the existing style (D-22)
result: pass
source: automated
coverage_id: D11
covered_by: python -c \"from ops.store_secret import KNOWN; assert not {'supabase_url','supabase_service_key','zernio_api_key','tiktok_client_key','tiktok_client_secret'} - set(KNOWN)\"

### 20. [02-02 D1] Refresh rotation exercised twice against the mock transport leaves the persisted refresh token equal to the LAST one the transport issued (ROADMAP suc
expected: Refresh rotation exercised twice against the mock transport leaves the persisted refresh token equal to the LAST one the transport issued (ROADMAP success criterion 4, mock half)
result: pass
source: automated
coverage_id: D1
covered_by: tests/test_tiktok_oauth.py#test_two_rotations_persist_last_issued_token

### 21. [02-02 D2] A crash injected between 'refresh succeeded' and 'token persisted' leaves a DETECTED state on restart that escalates — durable event, operator page, m
expected: A crash injected between 'refresh succeeded' and 'token persisted' leaves a DETECTED state on restart that escalates — durable event, operator page, marker retained — never a silent one
result: pass
source: automated
coverage_id: D2
covered_by: tests/test_tiktok_oauth.py#test_crash_between_refresh_and_persist_is_detected_and_escalates

### 22. [02-02 D3] preflight() refreshes when now + 300s skew >= expiry: a token expiring exactly at the boundary refreshes, one second outside it does not
expected: preflight() refreshes when now + 300s skew >= expiry: a token expiring exactly at the boundary refreshes, one second outside it does not
result: pass
source: automated
coverage_id: D3
covered_by: tests/test_tiktok_oauth.py#test_preflight_skew_boundary[300-True], tests/test_tiktok_oauth.py#test_preflight_skew_boundary[301-False]

### 23. [02-02 D4] A refresh response returning the SAME refresh token as the one spent persists cleanly through the identical code path (the optimistic self-heal case)
expected: A refresh response returning the SAME refresh token as the one spent persists cleanly through the identical code path (the optimistic self-heal case)
result: pass
source: automated
coverage_id: D4
covered_by: tests/test_tiktok_oauth.py#test_same_token_response_self_heals_through_identical_path

### 24. [02-02 D5] A refresh response missing access_token or refresh_token is treated as failure: the marker stays and nothing partial is persisted
expected: A refresh response missing access_token or refresh_token is treated as failure: the marker stays and nothing partial is persisted
result: pass
source: automated
coverage_id: D5
covered_by: tests/test_tiktok_oauth.py#test_missing_fields_in_response_leaves_marker[access_token], tests/test_tiktok_oauth.py#test_missing_fields_in_response_leaves_marker[refresh_token]

### 25. [02-02 D6] New credentials are written BEFORE clear_intent; no code path can clear the marker with unpersisted tokens
expected: New credentials are written BEFORE clear_intent; no code path can clear the marker with unpersisted tokens
result: pass
source: automated
coverage_id: D6
covered_by: tests/test_tiktok_oauth.py#test_credentials_are_written_before_clear_intent, tests/test_tiktok_oauth.py#test_crash_inside_the_clear_transaction_self_heals

### 26. [02-02 D7] Expiry is computed once at persist time from expires_in into an absolute TIMESTAMPTZ in accounts.token_expires_at — no repeated now() drift
expected: Expiry is computed once at persist time from expires_in into an absolute TIMESTAMPTZ in accounts.token_expires_at — no repeated now() drift
result: pass
source: automated
coverage_id: D7
covered_by: tests/test_tiktok_oauth.py#test_expiry_computed_once_absolute

### 27. [02-02 D8] recover() run twice on the same marker resolves once and is a no-op the second time
expected: recover() run twice on the same marker resolves once and is a no-op the second time
result: pass
source: automated
coverage_id: D8
covered_by: tests/test_tiktok_oauth.py#test_recover_twice_is_noop_second_time

### 28. [02-02 D9] A second refresh attempt while a token_refresh marker is pending raises AlreadyInFlight — the same refresh token is never spent twice concurrently
expected: A second refresh attempt while a token_refresh marker is pending raises AlreadyInFlight — the same refresh token is never spent twice concurrently
result: pass
source: automated
coverage_id: D9
covered_by: tests/test_tiktok_oauth.py#test_concurrent_refresh_raises_already_in_flight

### 29. [02-02 D10] A TokenLifecycle built with no store argument reads and writes through ops.secrets (the D-22 production default), and a pre-flight that cannot obtain 
expected: A TokenLifecycle built with no store argument reads and writes through ops.secrets (the D-22 production default), and a pre-flight that cannot obtain a fresh token aborts and pages before any platform call
result: pass
source: automated
coverage_id: D10
covered_by: tests/test_tiktok_oauth.py#test_default_store_is_machine_scoped_secrets, tests/test_tiktok_oauth.py#test_preflight_failure_pages_before_platform_call

### 30. [02-02 D11] live_transport treats a 200 carrying a non-empty `error` as a failure, names the documented TikTok error code, and leaks no secret into the message; a
expected: live_transport treats a 200 carrying a non-empty `error` as a failure, names the documented TikTok error code, and leaks no secret into the message; a good body passes through untouched
result: pass
source: automated
coverage_id: D11
covered_by: tests/test_tiktok_oauth.py#test_a_200_carrying_an_error_field_is_a_failure, tests/test_tiktok_oauth.py#test_a_successful_live_transport_returns_the_parsed_payload

### 31. [02-03 D1] Every outbound payload for every platform carries that platform's disclosure field true (isAiGenerated / video_made_with_ai / provenance_info.is_gen_a
expected: Every outbound payload for every platform carries that platform's disclosure field true (isAiGenerated / video_made_with_ai / provenance_info.is_gen_ai) or the build and the guard both refuse
result: pass
source: automated
coverage_id: D1
covered_by: tests/test_disclosure_guard.py#test_the_disclosure_flag_cannot_be_unset_or_falsified, tests/test_disclosure_guard.py#test_rejects_missing_disclosure, tests/test_disclosure_guard.py#test_a_flat_provenance_key_does_not_count_as_disclosure

### 32. [02-03 D2] The TikTok payload builder pins privacy_level to SELF_ONLY until the D-32 capability probe row exists; passing flips a stored flag, not a code path
expected: The TikTok payload builder pins privacy_level to SELF_ONLY until the D-32 capability probe row exists; passing flips a stored flag, not a code path
result: pass
source: automated
coverage_id: D2
covered_by: tests/test_visibility_probe.py#test_recording_the_probe_flips_the_outcome_with_no_restart, tests/test_visibility_probe.py#test_builder_refuses_non_self_only_until_the_probe_boolean_is_true

### 33. [02-03 D3] Each of the three non-SELF_ONLY privacy enum values is refused while the probe flag is unset; SELF_ONLY passes [edge REQ-032/adjacency]
expected: Each of the three non-SELF_ONLY privacy enum values is refused while the probe flag is unset; SELF_ONLY passes [edge REQ-032/adjacency]
result: pass
source: automated
coverage_id: D3
covered_by: tests/test_visibility_probe.py#test_guard_refuses_every_non_self_only_level_while_unprobed, tests/test_visibility_probe.py#test_guard_permits_self_only_while_unprobed

### 34. [02-03 D4] A TikTok post_info with privacy_level absent is refused, never defaulted [edge REQ-032/empty]
expected: A TikTok post_info with privacy_level absent is refused, never defaulted [edge REQ-032/empty]
result: pass
source: automated
coverage_id: D4
covered_by: tests/test_visibility_probe.py#test_builder_refuses_an_absent_privacy_level, tests/test_visibility_probe.py#test_guard_refuses_a_payload_that_names_no_valid_privacy_level

### 35. [02-03 D5] The probe-flag check reads capability_probes at publish time, not import time — flipping or revoking the flag needs no process restart [edge REQ-032/o
expected: The probe-flag check reads capability_probes at publish time, not import time — flipping or revoking the flag needs no process restart [edge REQ-032/ordering]
result: pass
source: automated
coverage_id: D5
covered_by: tests/test_visibility_probe.py#test_recording_the_probe_flips_the_outcome_with_no_restart

### 36. [02-03 D6] A Facebook payload whose post medium is a link is refused at build time; a URL inside caption text is permitted [edge REQ-029/adjacency]
expected: A Facebook payload whose post medium is a link is refused at build time; a URL inside caption text is permitted [edge REQ-029/adjacency]
result: pass
source: automated
coverage_id: D6
covered_by: tests/test_facebook_payload.py#test_rejects_link_post, tests/test_facebook_payload.py#test_rejects_a_media_item_whose_type_is_link, tests/test_facebook_payload.py#test_caption_url_permitted

### 37. [02-03 D7] A Facebook payload with no mediaItems is refused — text-only and link-only posts cannot be built [edge REQ-029/empty]
expected: A Facebook payload with no mediaItems is refused — text-only and link-only posts cannot be built [edge REQ-029/empty]
result: pass
source: automated
coverage_id: D7
covered_by: tests/test_facebook_payload.py#test_rejects_empty_media_items

### 38. [02-03 D8] Link-post rejection fires at payload-build time, before the guard and before any Zernio call [edge REQ-029/ordering]
expected: Link-post rejection fires at payload-build time, before the guard and before any Zernio call [edge REQ-029/ordering]
result: pass
source: automated
coverage_id: D8
covered_by: tests/test_facebook_payload.py#test_rejection_happens_at_build_time

### 39. [02-03 D9] A Facebook publish is refused by the guard until an ai_disclosure probe row is observed working for that media type; a TikTok photo publish is refused
expected: A Facebook publish is refused by the guard until an ai_disclosure probe row is observed working for that media type; a TikTok photo publish is refused likewise until video_made_with_ai is confirmed to apply to photo posts (Assumption A2)
result: pass
source: automated
coverage_id: D9
covered_by: tests/test_disclosure_guard.py#test_facebook_disclosure_path, tests/test_disclosure_guard.py#test_tiktok_photo_refused_until_probed, tests/test_disclosure_guard.py#test_a_facebook_photo_probe_does_not_lift_facebook_video

### 40. [02-03 D10] capability_probes exists with the exact column set and UNIQUE constraint, migrates idempotently, and rows require non-empty evidence
expected: capability_probes exists with the exact column set and UNIQUE constraint, migrates idempotently, and rows require non-empty evidence
result: pass
source: automated
coverage_id: D10
covered_by: .venv/Scripts/python.exe -m db.migrate (twice: applied 004, then 'no pending migrations'); information_schema column + pg_constraint check, tests/test_visibility_probe.py#test_a_probe_row_cannot_be_recorded_without_evidence

### 41. [02-03 D12] 02-01's REQ-001 crash battery and the FAKES matrix still pass unchanged — the D-41 guard signature is unbroken by the extension
expected: 02-01's REQ-001 crash battery and the FAKES matrix still pass unchanged — the D-41 guard signature is unbroken by the extension
result: pass
source: automated
coverage_id: D12
covered_by: .venv/Scripts/python.exe -m pytest tests/test_publish_idempotency.py tests/test_fakes.py -q (203 passed with the new files), tests/test_disclosure_guard.py#test_the_fake_and_the_guard_still_name_the_same_disclosure_field

### 42. [02-04 D1] Hand-written narrow Zernio httpx client with exactly three request surfaces (creator_info, publish, get_analytics) and no vendor SDK
expected: Hand-written narrow Zernio httpx client with exactly three request surfaces (creator_info, publish, get_analytics) and no vendor SDK
result: pass
source: automated
coverage_id: D1
covered_by: tests/test_fake_zernio.py#test_the_live_client_exposes_exactly_three_request_surfaces, tests/test_fake_zernio.py#test_the_live_client_satisfies_the_port_structurally, tests/test_permission_discipline.py#test_no_production_module_imports_the_vendor_publishing_sdk

### 43. [02-04 D2] REQ-003 enforced as a machine-checked structural absence over every production module, with negative controls proving the scanner has teeth
expected: REQ-003 enforced as a machine-checked structural absence over every production module, with negative controls proving the scanner has teeth
result: pass
source: automated
coverage_id: D2
covered_by: tests/test_permission_discipline.py#test_no_platform_client_exposes_engagement_methods, tests/test_permission_discipline.py#test_the_engagement_scanner_would_catch_a_planted_violation, tests/test_permission_discipline.py#test_the_engagement_scan_actually_reaches_the_platform_clients

### 44. [02-04 D3] The client's transport invariants: call-time secret fetch, key never in a URL, 429/202/424 as distinct typed outcomes, post-id-present check on publis
expected: The client's transport invariants: call-time secret fetch, key never in a URL, 429/202/424 as distinct typed outcomes, post-id-present check on publish
result: pass
source: automated
coverage_id: D3
covered_by: tests/test_fake_zernio.py#test_the_key_is_fetched_per_call_and_never_cached_on_the_instance, tests/test_fake_zernio.py#test_the_api_key_never_reaches_a_url, tests/test_fake_zernio.py#test_202_is_pending_and_424_is_all_platforms_failed

### 45. [02-04 D4] Full contract-grounded Zernio fake: per-platform field vocabularies, TikTok creator-info-before-publish ordering, AccountStatusUnavailable on instagra
expected: Full contract-grounded Zernio fake: per-platform field vocabularies, TikTok creator-info-before-publish ordering, AccountStatusUnavailable on instagram/facebook, REQ-002 refusal at the boundary
result: pass
source: automated
coverage_id: D4
covered_by: tests/test_fake_zernio.py — 115 Zernio-specific contract tests incl. test_tiktok_publish_before_creator_info_is_refused, test_publish_refuses_an_undisclosed_payload_on_every_platform, test_creator_info_raises_the_typed_recorded_absence, tests/test_fakes.py — the FAKES matrix across all four FailModes

### 46. [02-05 D1] A scheduled daily collector writes metrics_timeseries rows for every live publication on its D-42 cadence
expected: A scheduled daily collector writes metrics_timeseries rows for every live publication on its D-42 cadence
result: pass
source: automated
coverage_id: D1
covered_by: tests/test_metrics_collector.py#test_collector_writes_rows_for_every_live_publication, tests/test_metrics_collector.py#test_the_taper_phase_does_not_collect_daily

### 47. [02-05 D2] Gap detection asks whether rows appeared (max(collected_at) per publication), never whether the collector ran (CR-01)
expected: Gap detection asks whether rows appeared (max(collected_at) per publication), never whether the collector ran (CR-01)
result: pass
source: automated
coverage_id: D2
covered_by: tests/test_metrics_collector.py#test_gap_detector_reads_rows_not_collector_ran

### 48. [02-05 D3] A publication past maturation close with zero readings is alert tier; a still-backfillable missed day is warning tier; rows through today are unflagge
expected: A publication past maturation close with zero readings is alert tier; a still-backfillable missed day is warning tier; rows through today are unflagged
result: pass
source: automated
coverage_id: D3
covered_by: tests/test_metrics_collector.py#test_gap_detection_tiers, tests/test_metrics_collector.py#test_gap_finding_suppressed_within_cooldown

### 49. [02-05 D4] A collector cycle with zero live publications writes zero rows and raises zero findings -- not an error
expected: A collector cycle with zero live publications writes zero rows and raises zero findings -- not an error
result: pass
source: automated
coverage_id: D4
covered_by: tests/test_metrics_collector.py#test_zero_live_publications_is_clean

### 50. [02-05 D5] Metric values stored DOUBLE PRECISION verbatim, metric_name is the provider's field name platform-prefixed (D-44)
expected: Metric values stored DOUBLE PRECISION verbatim, metric_name is the provider's field name platform-prefixed (D-44)
result: pass
source: automated
coverage_id: D5
covered_by: tests/test_metrics_collector.py#test_metric_names_platform_prefixed_verbatim, tests/test_metrics_collector.py#test_a_stringified_number_is_recorded_as_skipped_not_coerced

### 51. [02-05 D6] Zernio rate-limit signalling is parsed and honored proactively -- never discovered by hitting a 429 blind (D-45)
expected: Zernio rate-limit signalling is parsed and honored proactively -- never discovered by hitting a 429 blind (D-45)
result: pass
source: automated
coverage_id: D6
covered_by: tests/test_metrics_collector.py#test_rate_limit_deferral_recorded

### 52. [02-05 D7] The registered job:metrics callable's production-default client_factory constructs one real ZernioPublisher per (account, platform) from accounts.cred
expected: The registered job:metrics callable's production-default client_factory constructs one real ZernioPublisher per (account, platform) from accounts.credential_ref, and sources its connection through db.client.get_conn
result: pass
source: automated
coverage_id: D7
covered_by: tests/test_metrics_collector.py#test_job_metrics_default_client_factory_constructs_zernio, tests/test_metrics_collector.py#test_the_scheduler_registers_job_metrics_on_cron

### 53. [02-08 D1] The production submit path constructs every post_info through connectors/payload_builders, and nowhere else
expected: The production submit path constructs every post_info through connectors/payload_builders, and nowhere else
result: pass
source: automated
coverage_id: D1
covered_by: tests/test_production_wiring.py#test_submit_path_calls_builder_per_platform, tests/test_production_wiring.py#test_ops_submit_builds_no_post_info_dict_of_its_own

### 54. [02-08 D2] A Facebook link post driven through the real run_submit path is refused at build time with zero side effects (REQ-029 production enforcement)
expected: A Facebook link post driven through the real run_submit path is refused at build time with zero side effects (REQ-029 production enforcement)
result: pass
source: automated
coverage_id: D2
covered_by: tests/test_production_wiring.py#test_facebook_link_post_refused_on_production_path

### 55. [02-08 D3] Builder probe booleans come from capability_probe_passed, flipping in both directions from the DB with no restart
expected: Builder probe booleans come from capability_probe_passed, flipping in both directions from the DB with no restart
result: pass
source: automated
coverage_id: D3
covered_by: tests/test_production_wiring.py#test_probe_booleans_flow_from_db

### 56. [02-08 D4] upload_asset uploads to the content UUID key with content-type and upsert, and a retry to the same key succeeds
expected: upload_asset uploads to the content UUID key with content-type and upsert, and a retry to the same key succeeds
result: pass
source: automated
coverage_id: D4
covered_by: tests/test_upload_step.py#test_the_object_key_is_the_content_uuid_verbatim, tests/test_upload_step.py#test_a_retried_upload_to_the_same_key_succeeds, tests/test_upload_step.py#test_both_mandatory_file_options_are_passed

### 57. [02-08 D5] upload_asset is ops/submit.py's production default upload step; the 02-01 injectable seam still overrides it
expected: upload_asset is ops/submit.py's production default upload step; the 02-01 injectable seam still overrides it
result: pass
source: automated
coverage_id: D5
covered_by: tests/test_production_wiring.py#test_production_default_upload_is_upload_asset, tests/test_production_wiring.py#test_an_injected_upload_still_overrides_the_default

### 58. [02-08 D6] run_submit's default adapters are ZernioPublisher instances built per (account, platform) by production_adapters
expected: run_submit's default adapters are ZernioPublisher instances built per (account, platform) by production_adapters
result: pass
source: automated
coverage_id: D6
covered_by: tests/test_production_wiring.py#test_production_path_constructs_zernio_per_account, tests/test_production_wiring.py#test_production_adapters_builds_real_instances_without_any_secret

### 59. [02-08 D7] A channel whose account has no credential_ref fails closed with a typed error naming the remediation; siblings unaffected
expected: A channel whose account has no credential_ref fails closed with a typed error naming the remediation; siblings unaffected
result: pass
source: automated
coverage_id: D7
covered_by: tests/test_production_wiring.py#test_a_channel_with_no_credential_ref_fails_closed_without_its_siblings, tests/test_production_wiring.py#test_an_unconfigured_account_refuses_every_port_method

### 60. [02-08 D8] A first publish through an adapter with no published_post_id probe (i.e. the live ZernioPublisher) succeeds instead of returning needs_operator
expected: A first publish through an adapter with no published_post_id probe (i.e. the live ZernioPublisher) succeeds instead of returning needs_operator
result: pass
source: automated
coverage_id: D8
covered_by: tests/test_production_wiring.py#test_first_publish_succeeds_without_a_published_post_id_probe

### 61. [02-08 D9] publish/upload.py ships no deletion function (D-37/REQ-010)
expected: publish/upload.py ships no deletion function (D-37/REQ-010)
result: pass
source: automated
coverage_id: D9
covered_by: tests/test_upload_step.py#test_the_module_ships_no_deletion_function

## Summary

total: 61
passed: 61
issues: 0
pending: 0
blocked: 0
skipped: 0

## Gaps

- gap_id: G-02-2
  truth: "No tiktok_oauth verb prints a token value"
  status: resolved
  reason: |
    Surfaced while judging Test 3, not by a failing command. The claim is TRUE
    at HEAD -- every print/log site touching a token routes through
    `_fingerprint()` -- but nothing keeps it true. tests/test_tiktok_oauth.py
    contains no assertion over what the verbs emit; its closest tests
    (test_two_rotations_persist_last_issued_token,
    test_same_token_response_self_heals_through_identical_path) are about
    rotation persistence, not output.

    So an edit that added `print(access_token)` would leave the suite green
    while `--help` went on promising the opposite -- a false claim made by the
    program about itself, in the exact place an operator would look to check.
    Cheap to close: capsys over each verb, asserting no raw token substring
    reaches stdout or stderr.
  severity: minor
  test: 3
  artifacts:
    - path: "tests/test_tiktok_oauth.py"
      issue: "no test asserts the CLI's own 'no verb ever prints a token value' claim"
  missing:
    - "A capsys test per verb asserting no raw access_token or refresh_token substring is emitted"
  resolution: |
    RESOLVED 2026-08-30. `tests/test_tiktok_oauth_cli_output.py` -- 8 tests
    covering all four verbs plus the marker-recovery branch, the
    verify-persisted failure path (stderr) and the authorize refusal path.

    Written as a PROPERTY, not an inventory: sentinel token values are planted
    in every source a verb can draw one from (the secret store, the transport
    response, the lifecycle's held token) and the assertion is that no sentinel
    reaches stdout or stderr. A print site added tomorrow is covered without
    anyone remembering to extend a list. A ninth test reads the parser itself
    and fails if a verb is added without an output test -- the drift guard for
    the guard, since drift is how this gap arose.

    Every test also pins a POSITIVE marker (the fingerprint, the status block,
    "Seeded open_id="). An absence-only assertion passes against a verb that
    prints nothing or crashed early, which is the exact shape CR-03's first
    regression test had.

    MUTATION-VERIFIED, five leaks injected one at a time, each killed by the
    test that claims to guard it: cmd_status printing held_refresh; cmd_rotate
    printing the token it holds; cmd_verify_persisted printing to stdout;
    cmd_authorize printing the granted access_token; and a token appended to
    verify-persisted's `reasons` (the stderr path). Source restored and verified
    byte-identical afterwards.

    A separate file from test_tiktok_oauth.py on purpose: that module needs a
    live database, this one needs none, so these stay runnable while G-02-1
    makes the DB half unsafe to run.

    ONE THING FOUND, not a defect but worth carrying: `cmd_verify_persisted`
    prints each reason string VERBATIM to stderr, so on that path the no-token
    promise is upheld by the PRODUCER, not the verb. It holds today --
    `verify_persisted` builds every reason from fingerprints and a marker
    attempt id (tiktok_oauth.py:882-893, read directly) -- but the verb
    sanitizes nothing. A future reason string interpolating a raw token would
    leak through, and no test of the VERB would catch it. Documented in the
    test's own docstring so the next person to add a reason string knows they
    are inside the contract.

    Also learned, and recorded in the test: `parse_callback` treats ANY non-http
    string as the code (tiktok_oauth.py:480-481), so a token pasted bare becomes
    the `code` and is sent to the token endpoint. Not an output leak, so not
    this gap's business, but it is why the refusal test uses a consent-denied
    redirect URL rather than a bare paste to reach the "no code found" branch.

- gap_id: G-02-1
  truth: "Running the test suite must not damage the live orchestrator's state"
  status: resolved
  reason: |
    Surfaced during Test 1, not reported by the operator. The suite and the
    RUNNING production service share one Supabase project. tests/conftest.py
    TRUNCATEs pipeline_stages (in OPS_TABLES); the live tracer pipeline was
    mid-stage in the same rows. Log, 2026-08-28 15:47:12:
      LookupError: no pipeline_stages row with id 2
        orchestrator/state_machine.py:313 complete_stage
    and at 16:16:49 the reaper failed with
      PoolTimeout: couldn't get a connection after 30.00 sec
        db/client.py:227 get_conn
    D-ITEM-01's pg_advisory_lock (conftest.py:157-186) coordinates pytest
    sessions with EACH OTHER. The orchestrator never takes that lock, so the
    coordination has a hole exactly where it matters most: the unattended
    process this system exists to run.
    Also revises an earlier call in this session -- a one-off failure of
    test_crash_after_marker_before_platform_call_retries_cleanly was recorded as
    a "transient Supabase connection drop". These two ERRORs make contention
    with the live service the better explanation. It was not a network blip.
  severity: major
  test: 1
  artifacts:
    - path: "tests/conftest.py"
      issue: "TRUNCATE of shared ops tables is not coordinated with the running service"
    - path: "orchestrator/reaper.py"
      issue: "pool exhaustion when the suite competes for the same Supabase connection budget"
  missing:
    - "The orchestrator takes the same advisory lock, or the suite refuses to run while the service is Running, or the suite gets its own Supabase project/schema"
  resolution: |
    RESOLVED 2026-08-31 by the third option -- the suite gets its own Supabase
    project. That was chosen over the advisory lock deliberately: a lock
    coordinates two processes that still share one database, so it narrows the
    window without removing the failure. Separate databases remove the class.

    By the time this was fixed it had stopped being a tidiness issue. The
    cleanup fixtures TRUNCATE `publications` -- REQ-001's anti-double-post
    ledger -- and by 2026-08-31 that table held a REAL published post. A pytest
    run would have erased the only record saying the post already went out,
    after which a resubmit had nothing telling it to refuse. Not inconvenience:
    a live double-post to a brand account, waiting for someone to run the suite.

    HOW: `db/client.py` resolves WHICH secret entry holds the DSN from
    `MEDIA_DB_SECRET_ENTRY` (the entry NAME, never the URL -- the connection
    string carries the database password and the environment is the wrong place
    for it). Production sets nothing and gets the default, so this is
    configuration rather than a test-only branch in the flow. `conftest.py`
    defaults it to `supabase_db_url_test` BEFORE any pool can open -- the pool is
    cached, so one earlier `get_conn()` would pin production for the session and
    leave the guard checking a variable nobody reads.

    THE GUARD, which is the part that actually protects: the suite compares the
    RESOLVED DSNs and refuses to start if the test entry points at the same
    database as production. Entry names are not compared -- two entries can hold
    one connection string, and it is the string that decides what gets
    truncated. Without this, a missing env var silently restores the old
    behaviour, which is the failure mode being removed.

    PROVEN, not asserted. Production row counts were captured, the full suite
    ran (868 tests, 866 passed), and the counts were re-read: assets 2,
    channels 3, accounts 2, publications 2, content_items 4 -- every one
    identical, and the published post id 6a958f886436ee94a86e110b still there.
    Only `events` moved, 1550 -> 1557, which is the live orchestrator's own
    tracer and health activity. The two failures are worktree artifacts: both
    spawn `.venv/Scripts/python.exe` resolved from the repo root, and a git
    worktree has no venv.

    The reaper's PoolTimeout half of this gap goes with it -- the suite no
    longer competes for production's connection budget because it is not
    connected to production at all.

