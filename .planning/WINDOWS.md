---
schema_version: 1
open_count: 42
waived_count: 0
fixed_count: 21
total_count: 63
last_updated: 2026-09-11T09:40:00.000Z
---

# Broken Windows Ledger

> Cross-phase defect register. With `workflow.windows_enforce` enabled, `/gsd-ship` blocks while `open_count > 0`.
> Waive with `gsd-tools windows waive <id> "<reason>"` (reason required).
> Mark fixed with `gsd-tools windows fixed <id>`.

| id | phase | kind | file | line | description | status | reason | recorded_at | resolved_at |
|----|-------|------|------|------|-------------|--------|--------|-------------|-------------|
| 1 | 01 | stub | notify/telegram.py |  | Approval scaffolding (request_approval/poll_updates/answer_callback_query/from_operator) is unconsumed until Phase 7 | fixed |  | 2026-08-24T19:47:43.869Z | 2026-09-08T13:41:43.953Z |
| 2 | 01 | stub | ops/backup.py |  | Backups are written but never restore-tested; manifest records restore_verified: false. Phase 7 owns restore-and-verify. | open |  | 2026-08-24T19:47:44.255Z |  |
| 3 | 02 | stub | ops/submit.py |  | production_defaults() raises ProductionWiringIncomplete instead of returning the real (adapter_for, upload) pair -- intentional per plan 02-01; plan 02-08 wires both, plan 02-04 supplies the adapter | fixed | RESOLVED — STALE, closed 2026-09-02. The entry describes code that no longer exists: grep finds no `production_defaults` and no `ProductionWiringIncomplete` anywhere in the tree. Plan 02-08 replaced them with `production_adapters` exactly as this entry predicted it would. Nothing to fix; the window simply outlived its subject and was never closed. Recorded rather than deleted so the ledger shows it was checked, not forgotten. | 2026-08-27T16:12:12.720Z | 2026-09-02T00:00:00.000Z |
| 4 | 02 | stub | connectors/fakes/fake_zernio.py |  | PLACEHOLDER response/error envelopes and error_status=None -- Zernio's envelopes were not in the docs fetched 2026-08-27 (RESEARCH Open Question 7); plan 02-03 grounds the full contract | fixed | RESOLVED 2026-09-02. The fake now returns the REAL PostCreateResponse — {post: {_id, userId, content, mediaItems, platforms, status, createdAt}, message} — verified against the live 201 on 2026-08-31, replacing the invented {data: {postId}} wrapper. THIS WAS NOT COSMETIC: that placeholder is why the 2026-08-31 defect survived 838 green tests. Every test using the fake exercised data.postId while production returned post._id, so the orchestrator's extractor could not read the real shape and recorded a SUCCESSFUL publish as failed. The fake was not wrong about a detail, it was proving the wrong thing — the exact failure connectors/ports.py names in its own docstring: 'a fake that invents its own shape proves nothing'. partial_write now nulls the REAL `_id` rather than an invented key, so T-01-13's fake failure looks like production's. The publish envelope was removed from both PLACEHOLDER-announcement parametrize lists, because claiming PLACEHOLDER on a transcribed envelope is the inverse lie. Two new tests pin the shape AND the absence of the marker; mutation-verified — reverting the fake reddens six tests. Suite 891 passing (893 minus 4 retired placeholder cases plus 2 new). STILL PLACEHOLDER and correctly so: the creator-info wrapper and the analytics envelope, both still untranscribed. | 2026-08-27T16:12:13.191Z | 2026-09-02T00:00:00.000Z |
| 5 | 02 | todo | tests/test_invariants_guard.py |  | reset_gated_tools() in a finally block drops Phase 2's publish_content_item registration for the rest of the pytest session; in-process gate assertions elsewhere would be quietly false rather than red | fixed | RESOLVED 2026-09-02, and the entry's own claim was NARROWED in the process. Added tools/hooks/gates.temporarily_gated(), a context manager that registers names for a block and removes EXACTLY what it added, so a test can no longer disarm the gate for everything that runs after it. tests/test_invariants_guard.py now uses it instead of register_gated_tool + reset_gated_tools() in a finally. reset_gated_tools() is kept for the genuinely-empty-registry case with its hazard documented at the definition. THE NARROWING, found by mutation and worth more than the fix: reset_gated_tools() never did disarm publish_content_item. is_gated() falls back to _GATE_RE, which matches the 'publish' token, so the production name stays gated with a completely EMPTY registry — verified directly. What a session-wide clear actually drops is any REGISTERED name the pattern does NOT match, e.g. a concrete Phase 5 tool called share_item or post_to_channel, registered precisely because the pattern cannot guess it. Those live only in _registered. The first draft of the regression test asserted the production name survived and PASSED against a deliberate _registered.clear() — a vacuous test that mutation caught. Rewritten against a sentinel name the pattern does not cover; it now reddens under that mutation. Suite 892 passing. | 2026-08-27T16:12:13.620Z | 2026-09-02T00:00:00.000Z |
| 6 | 02 | stub | connectors/zernio_client.py | 153 | [ASSUMED] API_BASE — Zernio's API base URL was not in the docs fetched 2026-08-27; resolves on plan 02-07's first live call | fixed | CORRECTED 2026-08-31. API_BASE was [ASSUMED] https://api.zernio.com; the spec's servers[0].url is https://zernio.com/api. Worth remembering rather than just deleting: the wrong host ANSWERED, with a genuine Zernio JSON error envelope, so a smoke test checking only 'did we reach something Zernio-shaped' would have passed. Reading the spec caught it, not calling the API. | 2026-08-27T17:51:32.031Z | 2026-08-31T00:00:00.000Z |
| 7 | 02 | stub | connectors/zernio_client.py | 162 | [ASSUMED] PUBLISH_PATH — the publish endpoint path was not transcribed; resolves on plan 02-07's first live call | fixed | CORRECTED 2026-08-31. PUBLISH_PATH was /posts; the real path is POST /v1/posts. The collection shape was guessed correctly and the /v1 prefix was missing, which alone would have 404'd every publish. Confirmed by a live publish that reached Instagram. | 2026-08-27T17:51:32.457Z | 2026-08-31T00:00:00.000Z |
| 8 | 02 | stub | connectors/zernio_client.py | 416 | [ASSUMED] Authorization: Bearer auth header (02-RESEARCH Assumption A4); fails loudly as a 401 on call one | fixed | VERIFIED 2026-08-31, and the assumption was RIGHT. components.securitySchemes declares bearerAuth ('use your Zernio API key as a Bearer token'), and a live read-only GET /v1/posts returns 200 with Authorization: Bearer while X-API-Key and no-auth both return 401 -- the control cases matter, because a 200 alone would not have proved the endpoint was authenticated at all. | 2026-08-27T17:51:32.881Z | 2026-08-31T00:00:00.000Z |
| 9 | 02 | stub | connectors/zernio_client.py | 196 | [ASSUMED] PUBLISH_POST_ID_PATHS and the 200-error-envelope markers — Zernio's response/error envelopes were not found (Open Question 7) | fixed | RESOLVED 2026-08-31. The error envelope is {error, type, code, docUrl, details} (observed on a 404). PostCreateResponse is {post: {_id, ...}, message, warnings}, confirmed against the live 201 by creating a draft with no platforms and deleting it. PUBLISH_POST_ID_PATHS now leads with ('post','_id'). NOTE the sting in the tail: knowing the shape was not sufficient -- publish/orchestrator had a SECOND extractor with a different vocabulary, and it recorded a successful publish as failed. See WINDOWS #21. | 2026-08-27T17:51:33.281Z | 2026-08-31T00:00:00.000Z |
| 10 | 02 | stub | connectors/fakes/fake_zernio.py | 242 | PLACEHOLDER creator-info postingLimits/commercialContentTypes values and the PLACEHOLDER analytics values — key sets are CITED, values are not observed | open |  | 2026-08-27T17:51:33.714Z |  |
| 11 | 02 | todo | tests/test_paging.py | 528 | The D-10 telegram-import ban walks its own hand-maintained package list, a second copy of the PRODUCTION_PACKAGES inclusion list that plan 02-04's new drift guard does not cover; a package added and listed in test_permission_discipline.py but not here silently stops being scanned for the import ban | fixed | RESOLVED 2026-09-02. tests/test_paging.py's D-10 import-ban scan now DERIVES its package list from PRODUCTION_PACKAGES in test_permission_discipline.py instead of keeping a second hand-maintained copy, excluding only `notify` (the transport is allowed to import its own module). That places the scan under the existing test_the_production_package_list_covers_every_package_on_disk drift guard, so one list and one guard now cover both. The exclusion is asserted present in the canonical list rather than assumed: a silent no-op exclusion would make the scan flag the transport's own files. HONEST CHARACTERISATION: this is PREVENTATIVE, not corrective. The two lists were verified identical today -- same nine packages, nothing added or lost -- so behaviour is unchanged. The defect was never that they had drifted; it was that nothing kept them from drifting, and the next package added to the canonical list would silently have stopped being scanned here. Worth naming because the guard against a stale list was itself keyed to a stale list, one level up from the failure its own docstring warns about. Suite 892 passing. | 2026-08-27T18:49:28.038Z | 2026-09-02T00:00:00.000Z |
| 12 | 02 | deviation | ops/submit.py |  | Facebook is unpublishable through the ops/submit.py CLI: build_facebook_post_info requires non-empty mediaItems and the CLI exposes no way to supply them (the asset URL only exists after the upload, which runs after the guard). Refused loudly at build time; Phase 3's generator resolves it. | fixed | RESOLVED 2026-08-31. publish/upload.py gains public_url_for(), which derives the URL the later upload will return without uploading: the object key IS the content UUID (D-35), the UUID exists before any payload is built, and get_public_url is a local string construction. ops/submit.py's Facebook branch uses it to supply mediaItems. No reordering -- a refused channel still reaches storage never. Derived ONLY in the Facebook branch: build_instagram_post_info appends mediaItems whenever given any, and Instagram's payload is built without them, so deriving in run_submit would have changed the live payload of the one channel about to make a real post. tests/test_facebook_submit_payload.py, 8 tests, mutation-verified on all four load-bearing claims (Instagram unchanged, the REQ-002 gate still refuses, the video media type is not hardcoded to photo, an explicit media_items list is not overridden). Facebook remains refused-closed by its DISCLOSURE gate, which is untouched -- that is REQ-002 and needs an observed ai_disclosure probe row, not a code change. | 2026-08-27T19:45:25.099Z | 2026-08-31T00:00:00.000Z |
| 13 | 02 | unmet-truth | metrics/collector.py | 136 | MATURATION_DAYS['facebook']=3 is [ASSUMED]: mirrors Instagram because REQ-029 makes Facebook a redistribution channel. No primary source publishes a Facebook maturation window. | open |  | 2026-08-27T20:20:49.904Z |  |
| 14 | 02 | unmet-truth | metrics/collector.py | 400 | The {'data': {...}} analytics envelope is [ASSUMED] (02-RESEARCH Open Question 7): no live Zernio response has been observed. _observations accepts both the wrapped and flat shapes so a wrong guess loses nothing, but the shape is unconfirmed until plan 02-07's live call. | open |  | 2026-08-27T20:21:02.843Z |  |
| 15 | 02 | unmet-truth | metrics/collector.py | 1 | Zernio's analytics field names are [CITED] from docs.zernio.com, never observed live. metric_name values written to metrics_timeseries under D-44 inherit that provenance; if the live field names differ, historical rows carry doc-derived names. Confirm at the first live call (02-07). | open |  | 2026-08-27T20:21:03.256Z |  |
| 16 | 02 | unmet-truth | .planning/phases/02-publish-path/COVERAGE.md |  | The recorded absence behind the missing published_post_id() recovery probe (COVERAGE note [3]) claims Zernio documents NO read surface keyed on a caller-supplied external reference. That is an API-wide claim resting on six doc pages fetched 2026-08-27 (/analytics/get-analytics, /guides/authentication, /guides/rate-limits, /platforms/{tiktok,instagram,facebook}); no API index or endpoint reference was ever fetched, and a post-list/history endpoint would live on a page nobody looked at. Such an endpoint would make a REAL probe possible -- enumerate the account's recent posts, match on caption or an embedded idempotency token -- an alternative the note never considers. At 02-07, with an account and a live API reference, look specifically for a post-list or post-history endpoint BEFORE this hardens into permanent design. Narrowed 2026-08-28 at UAT test 5. | fixed | ANSWERED 2026-08-31, and the recorded absence WAS an overclaim. The Zernio API index (reached via the 404 envelope's details.openapi link) documents GET /v1/posts with accountId, platform, status, dateFrom, dateTo, search and limit parameters, plus GET /v1/posts/{postId} and GET /v1/accounts/{accountId}/posts. A real D-14 recovery probe is therefore BUILDABLE -- enumerate the account's recent posts and match -- which is exactly the alternative COVERAGE note [3] never considered. It was used in anger the same day: GET /v1/posts is how the first live publish was confirmed to have actually published after the system recorded it as failed. IMPLEMENTING the probe remains open; see WINDOWS #20, which it would also settle. | 2026-08-28T15:45:00.000Z | 2026-08-31T00:00:00.000Z |
| 17 | 02 | unmet-truth | connectors/payload_builders.py |  | Open Question 2 resolved NEGATIVE 2026-08-31: Zernio exposes NO AI-disclosure field for Facebook. docs.zernio.com/platforms/facebook documents none (schema: content, mediaItems, platforms, publishNow, facebookSettings + platformSpecificData contentType/title/firstComment/pageId/facebookSettings/geoRestriction); the Zernio dashboard shows no toggle (operator-observed on a real post); and a CONTROL fetch of the Instagram page does find isAiGenerated plus an 'AI-Generated Media Label' section, so this is not a doc-reading artifact. Meta's provenance_info on the Page /photos edge is [V] -- the bridge is what cannot set it. build_facebook_post_info's 'wired as if Zernio forwards it' is therefore an [M] assumption now contradicted. CONSEQUENCE: under REQ-002 Facebook is unpublishable via the Zernio bridge -- not 'refused until observed' but 'refused because the provider cannot disclose', since the ai_disclosure probe can never legitimately pass. No behaviour changed: Facebook was already refused-closed. What would change it: (a) Zernio support confirming an undocumented passthrough (the deferred D-47 question, now decisive), still requiring on-the-wire verification before any probe row; (b) Zernio shipping the field; (c) a different publishing path for Facebook. Caveat per WINDOWS #16: no Zernio API index has ever been fetched. CONFIRMED ON THE WIRE 2026-08-31, upgrading this from a documentation reading to an observation: the operator published an AI-generated image to the Ginrummysuper Facebook page through the Zernio dashboard. No AI-disclosure toggle was offered, and the resulting Facebook post carries NO AI label. Zernio therefore sends no disclosure for Facebook in practice, not merely in its docs. SECOND FINDING, which matters for PHASE 3: Meta did not AUTO-label it either. Brief SS-A1 [E] says Meta auto-applies labels via C2PA metadata detection, and that is the mechanism REQ-002's second half (Phase 03 C2PA embed) relies on for Facebook. Three candidate explanations, not yet distinguished: (a) the source image carried no C2PA/IPTC manifest -- likeliest, generator-dependent, leaves the path untested rather than broken; (b) Zernio strips metadata on upload or re-encode -- if so, Phase 3's Facebook disclosure plan does not work either and must be redesigned before it is built; (c) Meta detected and declined to label. Distinguishing (a) from (b) needs only a read of the ORIGINAL image file's metadata versus the published one; do that before Phase 3 commits to the C2PA path for Facebook. EVIDENCE REFERENCE (recorded 2026-08-31 before deletion): the observed post was facebook.com/photo?fbid=1760327562765552&set=a.510254707772850 on the Ginrummysuper page. The operator deleted it immediately after this was logged -- an undisclosed AI image should not stay on a brand page -- so the link now 404s and the fbid is kept here as the only durable handle on the observation. Deleting the post does NOT weaken the finding: what was observed is that Zernio offered no disclosure control and Meta applied no automatic label, both witnessed live before removal. DIAGNOSTIC RESOLVED 2026-08-31, and it resolves to (a): the source image carried NO C2PA manifest. Read the original file's PNG chunks directly (Downloads/grs_fb_2160.png, 3,197,833 bytes) -- it contains only IHDR, IDAT and IEND. No tEXt/iTXt/zTXt, no XMP, no caBX, no digitalSourceType, no provenance markers of any kind. A bare PNG. Meta's auto-labelling therefore had nothing to detect, so its silence says nothing about Meta and nothing about whether Zernio strips metadata -- there was nothing to strip. CONSEQUENCE FOR PHASE 3, which is the useful half: the C2PA path for Facebook is UNTESTED, not broken, and remains viable as REQ-002's second mechanism. But the generator in use emits bare PNGs, so Phase 3 must EMBED C2PA itself rather than assume generation provides it -- and the Pillow compositing step would strip it even if it did, which is precisely why REQ-002's verification demands a test that C2PA/IPTC metadata SURVIVES compositing and encoding. Whether Zernio preserves an embedded manifest end-to-end is still unknown and is the next thing to test, with an image that actually has one. | fixed | RESOLVED 2026-09-01 by D-49 (operator). The absence finding stands and is unchanged: Zernio exposes NO AI-disclosure field for Facebook, in its docs, dashboard or full OpenAPI spec. What changed is the conclusion drawn from it. Refusing every Facebook publish was correct on 2026-08-27 and left the asset's LARGEST audience unreachable -- 35K followers against Instagram's 1.9K, on the platform the brand brief independently names as primary for this 45+ US cohort -- waiting on a provider capability that does not exist and was never going to. The disclosure now lives in the CAPTION, enforced at BOTH REQ-002 enforcement points: publish/guard.py refuses a Facebook publish whose caption lacks 'made with ai' (case-insensitive), and connectors/payload_builders.py refuses to BUILD one. That is STRICTER than the probe it replaces -- a probe row is recorded once and trusted forever, a caption is checked on every publish against the bytes about to go out. provenance_info is still sent, so Facebook now discloses twice and the half we can guarantee is the half a human reads. The rejected alternative was publishing undisclosed and relying on Meta's automatic labelling, which detects embedded provenance we do not yet emit (REQ-002's C2PA half is Phase 3) -- an assumption about someone else's system in place of a fact about ours. 13 tests, mutation-verified; suite 891 passing. | 2026-08-31T00:00:00.000Z | 2026-09-01T00:00:00.000Z |
| 18 | 02 | unmet-truth | connectors/zernio_client.py |  | ROOT CAUSE, found 2026-08-31 by plan 02-07's read-only pre-flight: the Zernio publish request envelope was wrong in almost every key, and 838 green tests never caught it. The reason is NOT that the fake was wrong -- connectors/fakes/fake_zernio.py models the PORT (content_item_id, channel_id, asset_path, post_info) and deliberately never constructs an HTTP body, which is correct for a port-level fake. The gap is that the WIRE FORMAT was pinned by nothing except tests asserting the same guess the client made (test_fake_zernio.py's handler assertions on body['draft'], body['accountId'], body['mediaUrl']). A test written against the same assumption as the code confirms only that the two agree, and no contract existed to check either against until the OpenAPI spec was fetched. WE SENT {accountId, platform, mediaUrl, settings{...}, draft}. POST /v1/posts ACTUALLY TAKES {content, mediaItems[{type,url}], platforms[{platform, accountId, platformSpecificData}], publishNow, isDraft}. MOST SERIOUS CONSEQUENCE: isAiGenerated belongs in platforms[].platformSpecificData (components.schemas.InstagramPlatformData: 'When true, the post is labeled by Instagram as containing AI-generated media'). We nested it under `settings`, a key the API does not read, so it would have been SILENTLY DROPPED -- the Instagram post published UNLABELLED while publications.ai_disclosed recorded True. A REQ-002 violation the forensic log calls compliant, which is exactly what payload_builders.py's own WR-01 note calls worse than a loud one. Also wrong: API_BASE (spec server is https://zernio.com/api, not https://api.zernio.com -- the wrong host answered with a real Zernio error envelope, which is why it looked right), every path missing its /v1 prefix, ANALYTICS_PATH (/analytics/get-analytics 404s despite being tagged [CITED] -- a doc-derived value the live API does not have), and MediaItem.type whose enum is image\|video\|gif\|document, never 'photo'. Fixed in this commit series. THE LESSON WORTH KEEPING: every [ASSUMED] tag here did its job -- they were all wrong and all found in one read-only call -- but the [CITED] analytics path was wrong too, so transcription from docs is not verification either. Only the live API settled it. | fixed | Fixed against the live OpenAPI spec (zernio.com/openapi.json, v1.0.4) on 2026-08-31. | 2026-08-31T00:00:00.000Z | 2026-08-31T00:00:00.000Z |
| 19 | 02 | todo | ops/health.py |  | The D-34 asset bucket 'content-assets' did not exist and nothing detected it until the first live publish FAILED at upload -- after the operator had already been paged and had tapped Approve on their phone (2026-08-31, content_item 3). ops/health.py reported 'Healthy: no findings' the same morning. A missing bucket is a static, cheaply checkable configuration gap: the secret store, the DB schema and the service are all pre-flighted, and storage is not. The cost is paid at the worst moment -- an operator approves a post, then it fails for a reason that had nothing to do with the post. Health should assert the bucket exists and is public, alongside its existing checks. Bucket created 2026-08-31 and the whole path verified live: upload_asset returns the same URL public_url_for derives, and an anonymous GET of it returns 200 image/png, which is what Zernio requires to fetch media. | fixed | ops/health.py gained _asset_bucket (exists + public + network-error-as-finding + constant subject); 6 tests, mutation-verified. | 2026-08-31T00:00:00.000Z | 2026-08-31T00:00:00.000Z |
| 20 | 02 | todo | publish/orchestrator.py | 397 | publish/orchestrator.py:397 _fail_channel leaves the write-ahead marker on EVERY failure, reasoning that 'a timeout is a request that may well have landed'. Correct for a failure at or after the platform call; wrong for one BEFORE it. The 2026-08-31 upload failure (bucket missing) never called Zernio at all, so whether a post exists is not ambiguous -- it does not -- yet the marker for key '3:4' was left pending and now needs manual ops/publish_recover resolution. The blanket rule treats 'we never called the platform' the same as 'we called it and cannot tell', and only the second is genuinely uncertain. Cost is operator busywork on a case the code could settle itself, and it compounds because ZernioPublisher implements no published_post_id probe (COVERAGE note [3]) so every such marker is resolved by hand. NOTE the interaction with WINDOWS #16: GET /v1/posts is now confirmed to exist, so a real recovery probe is buildable and would make this moot for the ambiguous cases too. Fix candidates, cheapest first: clear the marker when the failure is raised before adapter.publish is entered (the upload step is the only such site today), or implement the probe. | fixed | RESOLVED 2026-09-02. _fail_channel gains an opt-in `clear_attempt` parameter; the ONLY site that passes it is the upload failure, which is the only failure provably upstream of adapter.publish. There the platform was never handed a URL, so 'no post exists' is a fact rather than a guess, and the marker is cleared instead of becoming operator busywork. Every other site still leaves the marker: a timeout is a request that may well have landed, and that ambiguity is what the marker exists to preserve. Opt-in rather than inferred on purpose -- a future call site added between the upload and the platform call would otherwise inherit 'clear' by default, and the safe direction is leaving a marker that was not needed, never clearing one that was. The failed row and the marker deletion run in ONE transaction via clear_intent (D-13), so there is no window where they disagree. Two regression tests, both directions, mutation-verified: forcing clear_attempt=None reddens the upload test. Note the precision in the test -- the mandatory creator_info pre-flight DOES run before the upload, so the assertion is on adapter.publish specifically, not on 'the adapter was never touched', which would be false. Suite 893 passing. WINDOWS #16's confirmed GET /v1/posts would still make a real recovery probe buildable and would settle the genuinely ambiguous cases too; that remains open and is now the only part of this entry not addressed. | 2026-08-31T00:00:00.000Z | 2026-09-02T00:00:00.000Z |
| 21 | 02 | todo | publish/orchestrator.py | 332 | TWO post-id extractors read the same publish response with different vocabularies. ZernioPublisher._extract_post_id walks PUBLISH_POST_ID_PATHS; publish/orchestrator._platform_post_id has its own list. On 2026-08-31 they disagreed on the first live publish: the client found the id, the orchestrator did not, and the system recorded a SUCCESSFUL publish as failed and left an intent marker for a post that exists on Instagram. Both now understand the real PostCreateResponse wrapper, and tests/test_post_id_extractors_agree.py asserts they answer identically over every shape either has seen -- including agreeing that there is none. That is a GUARD, not the fix. The fix is one derivation, which means the port contract carrying a normalised post id rather than the orchestrator re-parsing the provider's payload; it is deferred because PublisherPort.publish's return shape is load-bearing for the fakes and every crash test, and because the orchestrator must stay adapter-agnostic (D-10) rather than importing a Zernio module. Do it when the port is next touched. Until then the divergence is loud instead of silent. | fixed | RESOLVED 2026-08-31 (code review WR-09). Collapsed to ONE derivation: connectors.ports.extract_post_id plus POST_ID_PATHS. Both call sites delegate to it -- ZernioPublisher._extract_post_id and publish/orchestrator._platform_post_id -- and zernio_client.PUBLISH_POST_ID_PATHS is an alias for the shared tuple, not a copy. No port contract change was needed after all: putting the derivation in connectors/ports (the contract module publish/orchestrator ALREADY imports) keeps D-10 adapter-agnosticism without PublisherPort.publish's return shape changing, so the fakes and the crash tests are untouched. The deferral reasoning above was therefore wrong about the cost, not about the goal. Two things the agreement test had not caught: the lists were not symmetric, and they disagreed on absence -- one accepted a value on `is not None and != ""`, the other on plain truthiness, so an id of integer 0 was accepted by one and rejected by the other, reproducing the same success-recorded-as-failed outcome. The shared list is the UNION, not the client's narrower one: fakes/fake_tiktok returns data.publish_id, a shape only the orchestrator's side handled, so narrowing would have broken TikTok. tests/test_post_id_extractors_agree.py is kept and now proves the collapse preserved every shape and pins the falsy-id case; both guarantees were mutation-verified. | 2026-08-31T00:00:00.000Z | 2026-08-31T00:00:00.000Z |
| 22 | 3 | stub | generation/qa_gates.py |  | Spec gate video branch raises ToolUnavailable until 03-05 installs ffprobe (deliberate raise, not a silent pass) | open |  | 2026-09-03T11:28:28.134Z |  |
| 23 | 3 | stub | generation/qa_gates.py |  | run_gates bills a fixed llm_cost_usd per model call rather than metering the SDK's reported cost; 03-06 meters it | open |  | 2026-09-03T11:28:37.875Z |  |
| 24 | 3 | stub | generation/compositing.py |  | Single hardcoded composite layout; the layout system is plan 03-04 | open |  | 2026-09-03T11:28:38.281Z |  |
| 25 | 3 | stub | generation/pipeline.py |  | Bounded sleep poll loop rather than stage-tick resume; job id is durable in generation_jobs so nothing is lost, 03-06 converts it | open |  | 2026-09-03T11:28:38.671Z |  |
| 26 | 3 | unmet-truth | .planning/phases/03-generation-pipeline/03-01-SUMMARY.md |  | REQ-018 not fully met: deliberately-failing artifacts exist for the spec and safety gates only, not for garbled_text, the aesthetic floor, or a real phash near-duplicate | fixed | RESOLVED 2026-09-03 by plan 03-03. All three named gaps are closed and each artifact is driven individually: garbled_text by a Pillow-composited garbled headline judged LIVE by Haiku 4.5, with a correctly-spelled twin as the control (a one-directional live assertion would pass against a classifier hardwired to True); the aesthetic floor by a live test asserting a flat text card scores BELOW AESTHETIC_MIN_SCORE, so the floor is shown to discriminate rather than merely exist; and phash by a real near-duplicate -- one composition re-encoded at JPEG q95 vs q40, different bytes, caught inside the distance threshold, which is the case a digest would miss and the reason this is a perceptual hash. NARROWER THAN IT LOOKS, and deliberately so: this closes the IMAGE half only. REQ-018's own text also names ffprobe video spec validation, and that branch still raises ToolUnavailable -- tracked separately as WINDOWS #22, which stays OPEN until 03-05 installs ffprobe. REQ-018 therefore remains Partial in REQUIREMENTS.md. Closing this entry is not closing the requirement, and the two were kept apart on purpose. | 2026-09-03T11:28:39.068Z | 2026-09-03T12:59:19.151Z |
| 27 | 3 | stub | generation/pipeline.py |  | generate_variant does not pass caption/platform/asset_slug to run_gates, so the caption compliance filter is wired and fully tested at the run_gates seam but never runs in the live pipeline. Nothing upstream produces a caption yet (the Copywriter is Phase 5) and passing asset_slug needs a slug lookup from content_items.asset_id. publish/guard.py still enforces D-49 independently, so this is unwired coverage, not an open hole. Plan 03-04 is the first to have a real caption to route. | open |  | 2026-09-03T13:00:23.516Z |  |
| 28 | 03 | stub | generation/qa_gates.py |  | Video gates 2-5 judge ONE frame at VIDEO_STILL_TS; a defect appearing at 0:12 passes, incl. the safety gate's hard 18+ floor. Keeps REQ-018 Partial | open |  | 2026-09-03T17:37:05.030Z |  |
| 29 | 03 | stub | generation/assembly.py |  | No default transcriber for caption timing: faster-whisper segfaults on Python 3.14.3 / ctranslate2 4.8.2. Windows fall back to the even split until a working backend exists | open |  | 2026-09-03T17:37:12.390Z |  |
| 30 | 03 | stub | generation/pipeline.py |  | generate_variant accepts audio_source/audio_path but does not call generate_voiceover itself; wiring the TTS call inside the video lane is 03-06 | open |  | 2026-09-03T17:37:15.361Z |  |
| 31 | 04 | unmet-truth | research/creative_center.py |  | trend_signals.uses_48h is ALWAYS NULL for Creative Center rows. 04-01's must-have asked for rows carrying 'uses counts'; only uses_30d is populated. Not an oversight: publishCnt is a TRAILING-WINDOW total, so differencing two daily snapshots yields (arrivals - expiries) rather than a 48h count, and the popularityCurve is a normalised index, not a count. There is no honest 48h COUNT on this surface. velocity_ratio is derived from the curve instead (valid because the ratio is scale-invariant). Closing this needs a source that reports a DAILY count, not a differenced cumulative one. | open |  | 2026-09-04T18:20:00.000Z |  |
| 32 | 04 | unmet-truth | tests/fixtures/research/creative_center/README.md |  | TikTok Creative Center's rate limit is still UNKNOWN (04-RESEARCH Assumption A7). No rate-limit header appeared on any of six captured responses and none is documented. The client honours Retry-After reactively and paces at a once-daily cadence; no requests-per-hour figure was invented and none should be until one is observed. Recorded so a later plan does not read the silence as 'no limit'. | open |  | 2026-09-04T18:20:00.000Z |  |
| 33 | 04 | unmet-truth | db/migrate.py |  | NOTHING BUT THE TEST SUITE APPLIES MIGRATIONS. Confirmed by direct query 2026-09-05: production's schema_migrations holds only 001-004, while db/migrations/ holds 008. Missing there: 005_attribution_url (Phase 3's per-post Singular column), 006_competitor_median_grain, 007_selector_store, 008_competitor_post_identity. grep for the runner finds db/migrate.py itself plus tests/conftest.py and two test modules -- no caller in orchestrator/, ops/, or any service startup path. The suite migrates its OWN database (the one Phase 2 gave it), so 2,041 tests pass green against a fully-migrated schema while production sits four behind and nothing reports the drift until a runtime error. This is why 04-VERIFICATION found the research pipeline cannot execute in production at all, and why Phase 3's attribution would fail the first time it ran. The operator was offered a startup gate (refuse / auto-apply / warn) and chose to run the migration by hand for now, so the STRUCTURAL half stays open: the same drift will recur the next time a phase adds a migration. Whoever closes it should note that auto-applying DDL from an unattended LocalSystem service is the riskier of the two obvious fixes -- a migration that succeeds but is wrong is far harder to notice than one that refused to start. | open |  | 2026-09-05T00:00:00.000Z |  |
| 34 | 02 | unmet-truth | connectors/zernio_client.py |  | UNVERIFIED: what Zernio returns for an analytics read whose postId names a post that no longer exists. Nobody has observed it -- not in the docs fetched 2026-08-27, not in zernio.com/openapi.json v1.0.4, not in plan 02-07's live session, which created and deleted a DRAFT but never asked about a deleted post. The 2026-09-06 fix therefore does NOT claim to recognise a deletion: `_raise_for_404` types the residue as `PostUnreadable`, whose docstring and message both say the cause is unverified, and `publications.metrics_state` records 'unreadable' rather than 'deleted' -- a column called `deleted` would be an [M] laundered into a fact in the most durable place there is. What IS grounded is the ROUTING 404 envelope, {"error": "No such API endpoint: <M> <path>", "details": {"openapi": ...}}, observed live 2026-08-31 (WINDOWS #18) and typed as `AnalyticsEndpointGone`. Because the deletion signal is unknown, the rule is the narrowest defensible one: a 404 whose body is NOT JSON (an HTML page from a CDN or edge appliance) is deliberately left TRANSIENT and retried, since typing it terminal would silently stop collecting a live post and REQ-016 makes an un-taken reading permanent loss. TO CLOSE IT: publish through the bridge, delete the post from the platform, call get_analytics on its id, transcribe the body. Then connectors/fakes/fake_zernio.POST_UNREADABLE_PAYLOAD_PLACEHOLDER -- which announces its own invention in its value -- becomes a transcription and the rule narrows from 'any JSON 404' to the observed signal. Until then a JSON 404 stops collection for ONE publication and pages ONCE, with the resume UPDATE quoted in the page body. | open |  | 2026-09-06T00:00:00.000Z |  |
| 35 | 02 | todo | metrics/collector.py |  | TWO more terminal-vs-transient collapses, found while fixing the 404 one on 2026-09-06 and recorded rather than fixed. (a) connectors/zernio_client.py still raises a generic PlatformError for 401/403, so a REVOKED API key is indistinguishable from a momentarily rejected one -- every publication in the fleet gets the identical answer, the collector records it per publication, retries daily to day 90 and pages on the way, and the alert's shape says 'N posts lost their metrics' when the truth is 'one credential is dead'. Not fixed because nobody has revoked a key and looked: plan 02-07 observed only that X-API-Key and no-auth both answer 401, which were controls proving the 200 meant authentication, not a survey of what a revoked key returns. Keying on the status alone is exactly the reasoning `_raise_for_404` refuses. (b) metrics/collector.MetricsAccountNotConfigured lands in the generic per-publication handler, so a publication with no credential_ref is recorded as one more metrics.fetch_failed and the operator learns of it from a gap alert days later -- which CONTRADICTS that exception's own docstring: 'the operator needs the cause recorded at the moment it is knowable, not inferred later from an alert about the consequence'. Not fixed because the remedy needs a SECOND metrics_state value: the post is alive and the fault is operator configuration, so 'unreadable' would be the wrong word on the wrong row, and migration 012's CHECK deliberately closes the vocabulary at one value so a second one has to be an explicit decision rather than a new string in an UPDATE. Pattern to copy for both: `_stop_collecting` and `_endpoint_gone_finding`. These are the third and fourth instances of 'each control is correct at the one seam it was built for and absent at its sibling'. | open |  | 2026-09-06T00:00:00.000Z |  |
| 36 | 02 | unmet-truth | metrics/collector.py |  | UNVERIFIED: how long a LEGITIMATE Zernio analytics sync may take. HTTP 202 'accepted, still syncing' carries no SLA in the docs [CITED] and no live measurement of a successful sync's latency exists. The only 202 duration this project has ever observed is the failing one, so any 'stop polling after N days' bound would be invented. The 2026-09-07 fix therefore does NOT stop polling: `sync_stalled` is deliberately absent from `COLLECTION_ENDING_STATES`, the D-42 cadence runs unchanged to RETENTION_DAYS, and only the repeated PAGE is bounded -- at `readings == 0 and age_days >= maturation_days`, which is D-43's own already-declared terminal condition and not a new number. That asymmetry is what removes the 'too tight' error direction (abandoning a genuinely slow sync, which REQ-016 makes permanent loss rather than a delayed read) instead of trading it against 'too loose'. A premature mark costs exactly one page and `_clear_sync_stalled` reverses it when a reading lands. SECOND, RELATED UNMET TRUTH, and it sharpens WINDOWS #34: Zernio answers 202 for posts the operator DELETED -- observed daily 2026-09-01 to 2026-09-06 on publications 1 and 2. So a 202 does not establish that a post is alive. It does not establish that one is dead either, which is why the state is called `sync_stalled` rather than `deleted` and why the reason written to the row says UNVERIFIED. TO CLOSE IT: measure a real sync's latency across several live posts, and separately transcribe what a read for a deleted post returns (WINDOWS #34's own close condition). With a measured distribution a polling bound becomes possible; without one it would be folklore. | open |  | 2026-09-07T00:00:00.000Z |  |
| 37 | 02 | todo | tests/conftest.py |  | AN APPLIED MIGRATION IS NOT UNDER TEST. Found by mutation 2026-09-07 and recorded verbatim: 'M12-migration-keeps-vocabulary-at-one -- revert migration 013's CHECK to metrics_state IN (unreadable). 44 passed, 0 failed. SURVIVOR.' Cause: tests/conftest.py::_migrated_database calls db.migrate.apply_pending, which applies only UNAPPLIED files, and the suite's database PERSISTS between sessions. Once a migration has run, its FILE can be edited to say anything at all and every assertion about the resulting schema still passes -- because those assertions are about the DATABASE, and the database no longer has any connection to the text that produced it. The file is not under test; the residue of an old run is. This is WINDOWS #33 wearing a different hat: the same migrations-vs-schema drift, found between db/migrations/ and the SUITE's database rather than production's, and it means a wrong or reverted migration ships green. CLOSED FOR MIGRATION 013 ONLY, by tests/test_metrics_collector.py::test_the_migration_file_the_live_check_and_the_constants_all_agree -- a three-way assertion over the vocabulary the FILE declares, the vocabulary the LIVE CHECK enforces, and the CONSTANTS the collector writes, plus the constraint NAME so that '013 never ran' is red too. It kills M12, M15 (rename the constraint in the file) and M16 (drift the collector constant). NOT closed generally: every other file in db/migrations/ has the identical hole and nothing scans for it. TO CLOSE IT STRUCTURALLY, two options and the second is better: give the suite a from-scratch database per session (slow, and the persistent database was a deliberate Phase 2 choice), or add a checksum column to schema_migrations and refuse when an applied file's hash no longer matches -- which also detects the PRODUCTION case WINDOWS #33 records, from the same one mechanism. | open |  | 2026-09-07T00:00:00.000Z |  |
| 38 | 06 | unmet-truth | learning/evidence.py |  | UNVERIFIED: that the credible-interval half-width stopping rule is the right formulation for REQ-005's threshold. MEDIA_SYSTEM_BRIEF.md:433 states the PROPERTY ('calibrated from that attribute's own observed variance rather than a fixed constant') and gives no method, no citation and no worked example; 06-RESEARCH labels its own recommendation [ASSUMED] (Assumption A1) in the same sentence it makes it. The rule as built is standard statistics and it demonstrably has the property the brief asks for -- a zero-variance constructed series crosses at n=8 and a coin-flip series at n=28 under the same precision target -- but no requirement, brief section or measurement in this project chose it. The numbers that parameterize it are also unset: evidence_thresholds is {} on disk and get_evidence_precision raises EvidencePrecisionNotSet, so the production path REFUSES rather than answering. TO CLOSE IT: the operator confirms the stopping-rule formulation (or names another), and writes per-KPI (credible_level, target_halfwidth) into config/invariants.yaml. Until then nothing in production can consult the gate, which is the safe direction and is not the requirement met. | open |  | 2026-09-07T10:32:26.889Z |  |
| 39 | 06 | unmet-truth | learning/scoring.py |  | REQ-019's negative signals HAVE NO SOURCE, and the veto that depends on them has therefore never had anything to veto with. The requirement names four -- unfollows, 'see less often', negative-sentiment ratio, reports -- and gives them veto power over reinforcing an otherwise high-engagement post. Zernio's documented analytics carry none of them (impressions, reach, likes, comments, shares, saves, clicks, views, engagementRate, lastUpdated, plus Instagram's follows, reposts, reels_skip_rate, ig_reels_avg_watch_time, ig_reels_video_view_total_time), checked against the contract-grounded captured field list. 06-02 shipped the veto MECHANISM real, total and mutation-proven (a 0.5 down-weight turns two tests red on the posterior deltas) and the SIGNAL as a typed absence: negative_signal_unmeasurable=true on every scored row, surfaced in the stage output, NO PROXY substituted. 06-RESEARCH A6 raises a Haiku-classified comment-sentiment ratio as a substitute; that is an operator decision, because a proxy adopted without evidence that it correlates with real negative sentiment would encode an unvalidated [M] straight into the reward function that decides what the whole system optimizes toward. A regression test now fails if a negative-signal field ever appears in the provider's field list, so the gap cannot close silently. TO CLOSE IT: land a real source (the operator has separately scoped reading negative feedback from Meta's Graph API as a second route alongside Zernio) and wire it to negative_signal_flag, or decide the proxy explicitly with the correlation evidence that would justify it. | open |  | 2026-09-07T10:32:39.457Z |  |
| 40 | 06 | unmet-truth | tests/test_learning_noise_negative.py |  | Criterion 2's negative result (pure noise promotes nothing) holds only under the i.i.d. lognormal draws the fixture uses. 06-VERIFICATION re-ran the same builder, volume and governance values with effect=0.0 under three noise models: i.i.d. 0/6 promoted, AR(1) phi=0.85 0/6, zero-drift RANDOM WALK 2/6. Real platform metrics are autocorrelated. The standing regression proves the system does not learn from nothing ONLY for the one noise shape it happens to draw. | open |  | 2026-09-08T07:37:19.815Z |  |
| 41 | 06 | unmet-truth | orchestrator/stages/learning_stage.py |  | T-06-15's UPSTREAM half: the Phase-5 cascade does not emit constraints.content_attributes, so _attribute_predicate refuses EVERY challenger in production. The gate side is closed (predicate required, holdout filtered by it, refusal named), and promotion is therefore unreachable by design until Phase 6.1 lands the schema change and the cascade populates it. Intended state, not a regression -- recorded so it is not mistaken for a working promotion path. | open |  | 2026-09-08T07:37:28.079Z |  |
| 42 | 06 | skipped-test | tests/test_strategy_promotion.py |  | test_rollback_rate_reads_rollbacks_over_promotions FAILS ON MAIN, deterministically, and is NOT caused by the 2026-09-08 T-06-15/NF-1 work -- reproduced from the unmodified shared checkout at merged HEAD. rollback_rate returns promotions=2, rollbacks=0: the two EVENT_PROMOTED rows land inside the window and the EVENT_ROLLED_BACK row does not, though all three go through the same log_event on the same connection microseconds apart. Rules out clock skew (the promotions counted), a category-constant mismatch (all three literals verified), and migrations 014-016 (they mention events only in comments). rollback_strategy's log_event sits inside 'with conn.transaction()' after two _swap calls, and T-06-19 makes rowcount!=1 raise BEFORE the log, so a silently-failed swap should have propagated an exception rather than an assertion failure. IT PASSED in the 2026-09-07 verification (chunk r-z, 1057 passed), so it appeared between then and now. REQ-023's rollback health metric is what is under test. [CORRECTED ON CLOSE 2026-09-08 -- TWO CLAIMS IN THIS DESCRIPTION ARE WRONG; read the reason column before trusting any of it. Text preserved verbatim as the historical record of what was believed at 08:03.] | fixed | RESOLVED -- FIXED 2026-09-08. Full evidence trail: .planning/debug/resolved/rollback-rate-reads-zero.md. THIS ENTRY'S DESCRIPTION IS MATERIALLY WRONG IN TWO WAYS, and the corrections are worth more than the close itself. (a) It frames the symptom as 'the EVENT_ROLLED_BACK row falls outside the window'. That was an INTERPRETATION, never an observation, and it names an ARTIFACT rather than a cause -- a row landing outside the window is what one-sided truncation DOES, not why it happened. Reframe as: the rollback was never COUNTED. (b) It 'rules out clock skew (the promotions counted)' on INVERTED logic. Skew at the UPPER bound is EXPECTED to spare the early rows and cut only the newest, so 'the two promotions counted correctly' is a PREDICTION of upper-bound skew, not a refutation of it. That inversion is what sent the investigation into an 8-commit bisect with no answer in it. ACTUAL ROOT CAUSE, AND-gated -- both conditions required, neither sufficient alone: (1) LATENT CODE DEFECT [VERIFIED] -- rollback_rate's DEFAULT upper bound was taken from the CLIENT wall clock ('until = until or dt.datetime.now(dt.timezone.utc)') while events.ts is stamped by the SERVER ('TIMESTAMPTZ NOT NULL DEFAULT now()'); present since the function was written. (2) ENVIRONMENT CHANGE [VERIFIED, measured] -- the operator's machine clock drifted ~0.39s BEHIND the Supabase server (+0.386831 / +0.387752 / +0.388119 s across three samples, against an RTT of only 0.066 s), so every event written within ~0.39s of the call was stamped ABOVE the client-sourced bound and dropped out of 'ts < until'. The truncation is ONE-SIDED: it removes the NEWEST rows and leaves older ones, so the result stays plausible. In the failing test the rollback was the last of three writes, so it alone was cut. NO COMMIT IN THE 8-COMMIT SUSPECT RANGE IS IMPLICATED. strategy/promotion.py was NOT TOUCHED by any of them, and neither was tests/test_strategy_promotion.py or db/client.py (verified by 'git log --stat 012e35f^..HEAD'). The 'which commit broke it' framing had no answer because the code never changed -- the environment did. FIX: rollback_rate takes its default 'until' from 'SELECT clock_timestamp()' on the connection already in hand, guarded by 'if until is None'; caller-supplied bounds untouched. clock_timestamp() rather than now() because now() is transaction-START time, which would re-introduce the same truncation for any caller wrapping the read in conn.transaction(). This makes the function do what its only production caller, learning_stage._rollback_health, ALREADY documents it as doing and already reports to output_json as true. NOT a skipped test and never was -- the 'skipped-test' kind above is also inaccurate. The test encoded correct behaviour throughout and its original assertion is intact (63 insertions, 0 deletions). RECURRENCE GUARD: tests/test_strategy_promotion.py::test_the_default_window_closes_on_the_database_clock -- stops the client clock dead and asserts 'window_end > max(events.ts)'. Drift-INDEPENDENT, which the original test was not: the original was an ambient detector and was GREEN on 2026-09-07 with the defect fully present. VERIFIED: 40 passed in test_strategy_promotion.py; 113 passed with test_learning_cycle.py (the production caller) included; revert-check turns BOTH tests red with the fix removed. STILL OPEN, EXPLICITLY NOT CLOSED BY THIS ENTRY: (i) the ~0.39s machine clock drift itself [VERIFIED, measured] is unaddressed and is a system-wide hazard on an unattended box -- 'w32tm /resync' -- an OPERATOR RECOMMENDATION, an operations item rather than a code one; (ii) learning_stage._now() and learning.step_change._utcnow() feed client-clock values into comparisons against server-stamped columns -- recorded as INFERENCE ONLY, UNMEASURED, NOT a claimed defect, harmless at REQ-004's day-scale windows, swept separately. | 2026-09-08T08:03:44.954Z | 2026-09-08T09:41:28.713Z |
| 43 | 07 | stub | worker_scraper/browser.py |  | CHALLENGE_MARKERS is [ASSUMED], never measured: no live block page has ever been captured (no residential proxy, REQ-013). A false negative is SILENT -- if the real interstitial says something not in the list, the block-rate counter reads zero and health reports green while the scraper is fully blocked. The 403/429 half is unaffected on the camoufox path and absent on nodriver, which surfaces no HTTP status at all. | open |  | 2026-09-08T14:27:32.973Z |  |
| 44 | 07 | unmet-truth | tests/test_permission_discipline.py |  | The dashboard package is not in PRODUCTION_PACKAGES, so the REQ-003 engagement scan, the REQ-010 permission-mode scan and the SQL-composition scan do not reach dashboard/ at all. Introduced by 07-01 (79fd088); found by 07-05 while regression-testing, NOT caused by it. Second, related failure on the same branch: publish/orchestrator.py now contains a forbidden 'auto' permission-mode literal, introduced by 07-02 (ca2cdfe). | fixed | RESOLVED 2026-09-08 by 07-06; both halves closed. (a) 'dashboard' added to PRODUCTION_PACKAGES, so the REQ-003 engagement scan, the REQ-010 permission-mode scan and the SQL-composition scan now reach the one package in this tree that takes NETWORK INPUT and drives it into `publications`. Adding the string was NOT treated as sufficient: the five dashboard modules are named individually in test_the_production_scan_covers_the_modules_it_claims_to, so the fix proves rglob REACHED them rather than proving a string is in a tuple. (b) publish/orchestrator.py's DECIDED_VIA 'auto' is exempted through the file's own designed NON_PERMISSION_LITERALS mechanism -- not by narrowing the scan, and not by string-concatenating the literal in production code to dodge it. TWO independent grounds, both read from disk: the pre-existing test_an_exempted_file_has_no_permission_machinery_at_all proves there is no permission machinery in the file for the literal to reach, and a NEW test_the_decided_via_exemption_matches_the_schema parses the `decided_via` CHECK out of db/migrations/002_full_schema.sql and asserts DECIDED_VIA equals that vocabulary, behind a non-vacuity floor (len >= 3) so a regex matching an empty group could not make the comparison pass against nothing. The second ground exists because the first alone would keep standing the day somebody adds an unrelated 'auto' to a file that still happens to have no permission machinery -- an exemption that has quietly widened from one literal's MEANING to one file's NAME. VERIFIED: tests/test_permission_discipline.py 56 passed, up from 53 passed / 2 failed (+1 new test, +2 fixed), collection count read rather than assumed. SIDE EFFECT WORTH NAMING: adding `dashboard` to the scan turned nothing else red, which is a weaker result than it looks -- the package was three commits old. The value is prospective. | 2026-09-08T14:27:41.903Z | 2026-09-08T15:24:30.983Z |
| 45 | 07 | unmet-truth | ops/submit.py |  | An 'unattended' channel never publishes: _approval_states filters it out of the queue and nothing auto-finalizes it. Fail-closed (nothing publishes without asking) but REQ-028's promotion has no functional effect yet. 07-02's must_haves names gated_and_auto_channels for this; no 07-02 task specifies it. 07-06 owns the composed page. | open |  | 2026-09-08T14:35:26.457Z |  |
| 46 | 07 | deviation | ops/graduation.py |  | review_channel (promote-if-earned) has no scheduled caller. Harmless today because all three autonomy_graduation thresholds ship null, so a sweep would only refuse on a cadence -- but nothing automatically promotes a channel that has earned it. Wiring is a one-line trigger registration the day an operator sets the bar. | open |  | 2026-09-08T14:35:42.976Z |  |
| 47 | 07 | deviation | dashboard/routes/health.py |  | 07-UI-SPEC's Health-overflow rule is UNRESOLVED in the spec and 07-06 picked a default rather than inventing evidence: FINDING_DISPLAY_LIMIT = 10, the spec's own suggested number, with the standalone /health page rendering all findings uncapped so the composed page's 'Show all N' link tells the truth. ASSUMPTION, not measurement -- this phase has never run with more than a handful of concurrent findings, so there is no volume to design against. Defensible only because Critical sorts first, which makes the collapsed tail the LEAST severe findings by construction; if that sort is ever removed the cap starts hiding Criticals behind a link. The first real incident producing >10 concurrent findings is the observation that settles the number. | open |  | 2026-09-08T15:25:27.992Z |  |
| 48 | 07 | stub | dashboard/static/icons.svg |  | Icons are referenced as EXTERNAL sprite fragments per 07-UI-SPEC's literal instruction. KNOWN CAVEAT, unmeasured on the operator's actual device: currentColor inside an externally-referenced sprite does not inherit the referencing document's colour in every browser, so severity glyphs may render monochrome -- most plausibly on iOS Safari, the operator's primary surface. Degrades SAFELY because colour is the redundant channel and never the carrying one: the tier's word is printed beside every glyph and Critical sorts to the top, so no information is lost. Inlining the sprite would fix it and was REJECTED: injecting raw SVG into base.html needs a safe filter, which the autoescape scan forbids on the page that renders model-written captions. A monochrome icon is a far smaller cost than an escaping bypass. Settles the moment anyone opens the dashboard on the phone. | open |  | 2026-09-08T15:25:46.273Z |  |
| 49 | 07 | unmet-truth | dashboard/routes/backups.py |  | POST /backups/verify runs a FULL restore synchronously inside the request. It is correct, guarded and non-destructive (07-04's scratch-target refusal runs before any SQL and the schema is dropped in a finally on every path), but it blocks a uvicorn worker for minutes and there is no cancel. Acceptable today: the dashboard is single-operator over Tailscale and the button's own copy says it takes a few minutes. Becomes a real problem the first time the operator taps it twice, or taps it and then loads another page. A background job with a polled status fragment is the fix; not built here because it needs a job table and a lifecycle nothing else in this phase has. | open |  | 2026-09-08T15:25:55.831Z |  |
| 50 | 07 | unmet-truth | tests/conftest.py |  | The full pytest suite does NOT run in the 14 minutes the executor briefing claims. Measured 2026-09-08 by 07-06: ~9 percent complete after 70 minutes on this machine, projecting to roughly thirteen hours. Every test green up to that point (all dots, no failures) so this is a SPEED finding, not a correctness one. Plausible causes, none isolated: nearly every test round-trips to Supabase over the network, the suite serialises on a shared advisory DB lock, and the orchestrator service is running concurrently on the same box. The consequence is what matters -- any plan that budgets 14 minutes for a full regression will either block or quietly skip it, and 'the full suite was green' becomes a claim nobody can afford to make. Needs either a measurement to correct the briefing or a fast lane that excludes the network-bound tests. | open |  | 2026-09-08T15:33:26.873Z |  |
| 51 | 08 | unmet-truth | ops/reporting.py | 173 | PRE-EXISTING, not introduced by 08-02: tests/test_scorecard_writer.py::test_only_one_production_module_writes_the_guarded_tables is RED on ops/reporting.py. Its module-level _SPEND_SQL constant contains 'LEFT JOIN post_scores ps' (line 110) and three conn.execute(NAME, ...) call sites (173, 202, 251) pass a Name rather than a literal, which is exactly Rule D -- composed SQL in a module that mentions a guarded table. Landed with 07-06 (f6506c8) when ops/ gained the spend report; ops/ is unmodified at HEAD (git diff HEAD -- ops/ is empty), so the red predates this plan and 08-02 changed nothing in it. REQ-007's clause-1 scan is therefore currently failing project-wide and cannot be cited as green by any phase until ops/reporting.py either inlines those literals or is given a deliberate, argued exemption. | open |  | 2026-09-08T17:46:01.813Z |  |
| 52 | 08 | stub | generation/pipeline.py |  | 08-01: generate_variant's sandbox panel defaults to EMPTY, so the wired sandbox call writes NO verdict for any real production run today. The wiring, migration, verdict row and both containment scans are proven; what is missing is the panel itself, which is Plan 08-03's deliverable (D-62's 15-20 personas from aggregate fixture data). Until 08-03 lands, criterion 3's calibration record accumulates nothing in production. Deliberate and documented at the call site -- the alternative (a real default panel with no injected classifier) would have made a live SDK call inside the test suite, and routing the shared QA classifier in would have turned five existing pipeline test modules red. | fixed |  | 2026-09-08T17:53:34.579Z | 2026-09-08T19:34:26.480Z |
| 53 | 08 | stub | sandbox/gates.py |  | 08-05: default_panel() builds production's 15-persona panel from sandbox.personas.fixture_cohort() -- a CONSTRUCTED cohort from no data. The panel is real in SHAPE (D-62's 15-20, floor-gated, deterministic) and synthetic in ORIGIN. Every verdict it produces is stamped provenance='sandbox' and predictive validity remains UNKNOWN (criterion 5), so nothing is mislabelled -- but no claim about any real audience may be read off it. Real aggregate evidence must arrive through the identity-isolated research/ worker per REQ-013; 08-CONTEXT forbids a live scrape in this phase. Intentional and named at the function. | open |  | 2026-09-08T19:34:36.037Z |  |
| 54 | 08 | unrun-verify | tests/test_sandbox_cost_ledger.py |  | 08-05: the live per-post cost measurement SKIPPED, so 08-RESEARCH.md Assumption A1 keeps its [ASSUMED] tag ($0.0020/call x 15 = $0.030/post, an extrapolation). Two measured reasons: no ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN in this environment, and a credential-less run_structured_call was observed HANGING (not failing) twice in this session until killed -- hence the test is opt-in via SANDBOX_COST_MEASUREMENT and marked slow rather than credential-detected. The reconciliation MECHANISM is built and proven (reserve-then-reconcile from ResultMessage.total_cost_usd); what is outstanding is one operator run. Retirement procedure in 08-MEASURED-COSTS.md. | open |  | 2026-09-08T19:34:40.914Z |  |
| 55 | 08 | deviation | generation/pipeline.py |  | 08-05: sandbox_personas and sandbox_classifier were in NEITHER pipeline.UNPERSISTED_PARAMS nor the real _variant_context(...) call at pipeline.py:673, and test_the_replay_record_covers_every_content_parameter_of_generate_variant could not see it -- _variant_context echoes whatever keys it is handed, so recorded == content_params holds by construction and the test never touches the real call site. Both names are now in UNPERSISTED_PARAMS (correct: they are injection seams, and a Callable cannot be serialised), but the COVERAGE TEST ITSELF remains structurally vacuous for any parameter dropped at the real call site. Not fixed here: tests/test_generation_stage.py is outside this plan's scope and the fix is a redesign of that check, not an edit. | open |  | 2026-09-08T19:34:49.667Z |  |
| 56 | 08 | fixme | tests/fixtures/generation/poll_text2image_soul_v2_queued.json |  | The generation tests REWRITE their own Higgsfield poll fixtures when run. Observed 2026-09-08: after Phase 8's suite runs, poll_text2image_soul_v2_queued.json and _in_progress.json came back dirty with a fresh created_at (2026-09-08T17:38:33), a fresh job id and a fresh seed -- a re-record, not an edit, and claimed by no plan's SUMMARY. Reverted by the orchestrator rather than committed. WHY IT MATTERS: a test that mutates its own fixture can silently change what it asserts. Commit the regenerated file once and the test is thereafter pinned to a different id/seed than the one it was written against, with no diff review because nobody expected the fixture to move. This is the same family as the seven checks this project closed that passed while examining nothing -- the assertion still runs, it just stops testing what it was built to test. NOT investigated: which test writes them, and whether the write is a deliberate record-mode or an accident. Neither is known. | open |  | 2026-09-08T19:43:52.683Z |  |
| 57 | 08 | unmet-truth | tests/test_scorecard_writer.py |  | REQ-007's containment scan stops SQL, not a Python call -- and Phases 5, 6, 7 and 8 have each claimed more than it delivers. Found 2026-09-08 by Phase 8's code review as CR-01 against the COPY, then confirmed by direct reading against the ORIGINAL. The scan recognises raw SQL string literals plus one named function (activate_strategy). It has NO rule for a plain Python call to a guarded table's own legitimate writer: write_post_score, write_scorecard, write_playbook_entry, update_posterior, seed_prior. None of those identifiers contains the plural table name as a substring, so even Rule D's coarse any(table in source) trigger stays silent. CONSEQUENCE: 'from learning.scorecards import write_post_score' in any module outside the chokepoint passes the scan. Nothing exploits it today -- no such import exists anywhere -- so this is a narrowed GUARANTEE, not a live breach. But every phase citing REQ-007 containment as proven has claimed more than the evidence supports. Phase 8's own copy was FIXED in dc98d65 with name-based rules plus a planted-probe floor observed RED; the ORIGINAL is deliberately untouched because it spans four phases and needs its own decision rather than a drive-by change during a Phase 8 repair. THE GENERAL LESSON, which is why this entry is worth reading later: copying a proven control faithfully copies its blind spots faithfully too. This project spent an entire phase verifying that its scans assert over non-empty collections, and the floors were real and checked twice. Nobody checked what the scan was looking FOR. A floor proves a check can fail; it says nothing about whether the check is looking in the right place. | open |  | 2026-09-08T20:22:00.747Z |  |
| 58 | 09 | unmet-truth | tests/fixtures/generation/poll_text2image_soul_v2_queued.json |  | CAPTURED-LIVE FIXTURES WERE REWRITTEN WITH SYNTHETIC VALUES BY A TEST RUN, WRITER NOT IDENTIFIED. Observed 2026-09-10 during a full-suite run (pytest tests/ -q) that was killed at 74 minutes. Four committed files came back modified: tests/fixtures/generation/poll_text2image_soul_v2_{queued,in_progress}.json and tests/fixtures/research/creative_center/hashtag_list_{30d,90d}_us.json. The generation diffs replaced created_at 2026-09-03T11:31:34Z with 2026-09-10T08:22:32Z, the job id a9cfc923-... with a fresh UUID, and seed 673551 with 159298 -- fresh synthetic values, not a reformat. WHY THIS MATTERS MORE THAN A DIRTY TREE: tests/fixtures/generation/README.md states that every file in that directory is verbatim hf.exe --json stdout captured on 2026-09-03 against the live Studio account, and that NOTHING there was written from documentation, from a schema, or from memory. It cites WINDOWS #4 -- the last time this project shipped a fake whose shape was invented, which cost a live incident -- as the reason. connectors/fakes/fake_higgsfield.py is copied field-for-field from these files and plan 03-02 carries a structural test that fails on any key absent from them. A run that overwrites them silently converts OBSERVED evidence into FABRICATED evidence while every document above it still claims the files are captures. If it happens immediately before a commit that sweeps the tree, the README's central claim becomes false and nothing reports it. REVERTED with git checkout on 2026-09-10; no fabricated envelope was committed. NOT REPRODUCED and the writer is NOT identified: no Python in the tree writes into tests/fixtures/ (grep for write_text/json.dump/open() against any fixtures path finds nothing), and targeted re-runs of tests/test_higgsfield_cli.py (22 passed) and of test_strategy_cycle/test_generation_tracer/test_generation_cost_ledger/test_trend_velocity left the fixtures clean -- though that second run itself timed out at 10 minutes and may not have reached the writer. WHAT TO DO NEXT, and it is cheap: make the claim enforceable rather than documentary -- a test that asserts these files are byte-identical to their committed blobs (git hash-object against ls-tree) would name the offender the moment it runs, instead of leaving the evidence to be noticed in a git status by whoever happens to look. | open |  | 2026-09-10T09:46:41.583Z |  |
| 59 | 03 | unmet-truth | config/assets/ginrummysuper.yaml |  | NORTH-STAR METRIC HAS NO DATA PATH: the Singular bio link has attributed ZERO installs in 180 days. Measured 2026-09-10 against the live account via the Singular MCP connector, in two reports. (1) 90d by source x creative_id: Organic = 7,565 installs with Creative ID = N/A; every populated creative_id belongs to a paid network (JOYWE, 4 creatives, 351/306/29/7); total tracker clicks in the window = 3. (2) 180d, every distinct source with tracker source/campaign/creative: EVERY attributed row is paid Facebook (FB_US_Purchase_IOS_ROAS, FB_CANADA_VOLUME_AND_45+Women only_CPA, etc.) carrying Meta ad IDs 120...473 in tracker_creative_id; 2,363 tracker installs, 1,424 tracker clicks, and NOT ONE ROW corresponding to gin.sng.link/D2ghj/1517/2ixb. THE HALF THAT IS CONFIRMED: creative_id and tracker_creative_id ARE supported groupable dimensions on this account, so the mechanism attribution.per_post_param was built against is real -- that part of the [M] upgrades to [V]. THE HALF THAT IS REFUTED, and it is the load-bearing half: creative_id is populated by ad NETWORKS pushing creative metadata, not by a pcrid on a link, and Singular's Organic bucket is the UNATTRIBUTED bucket -- people who reached the store with no touchpoint Singular saw -- NOT our social traffic. A working bio link would appear as its own tracker source; none exists in 180 days. CONSEQUENCE: north_star_metric.status SOURCE_IDENTIFIED_NOT_YET_WIRED was optimistic. The source was identified but the link it rests on has never measured an install, so appending a per-post pcrid would decorate a link that attributes nothing and yield an honest zero for every post forever. DANGER IF UNADDRESSED: a metric that always returns zero is indistinguishable from content that never works, and REQ-005/REQ-006 would faithfully accumulate evidence that nothing helps -- the learning loop optimising against a dead sensor. Stage 6 must not score against this until a row is observed. FIVE-MINUTE OPERATOR TEST THAT SETTLES IT: click the bio link on a phone without the app, install, open, then re-run a tracker-source report the next day. Row appears -> the link works and the remaining question is whether the free tier permits per-post parameters. No row -> the link is decorative and the north-star needs a different mechanism first; Play Console utm_campaign and App Store Connect ct are the free store-native candidates, both UNVERIFIED here, both measuring installs rather than clicks. USEFUL ASYMMETRY THIS EXPOSED: paid Facebook attributes at CREATIVE level today, cleanly, with 2,363 installs behind it -- the infrastructure works. What has never been wired is the ORGANIC social path, which is exactly the path this system publishes on. | open |  | 2026-09-10T10:50:15.601Z |  |
| 60 | 05 | unmet-truth | tests/test_strategy_cycle.py |  | SIX TESTS HAVE BEEN RED ON MAIN SINCE 2026-09-08, AND THEY GO RED WHEN THE SYSTEM IS USED CORRECTLY. Confirmed 2026-09-10 to PREDATE that day's lane work: with all lane changes stashed, the same six still fail from the unmodified checkout. They are test_the_calendar_stage_refuses_while_the_exploration_floor_is_null, test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk, test_each_null_keys_getter_refuses_and_names_the_key[competitor_median_min_n \| exploration_floor \| higgsfield_credit_reserve_floor], and test_a_criterion_gated_on_a_null_key_names_it_and_the_key_is_still_null[1\|3]. ROOT CAUSE: every one asserts a DEPLOYMENT STATE -- that a given governance key is still null in config/invariants.yaml -- rather than a code property. exploration_floor (0.15) and higgsfield_credit_reserve_floor (300) were set by the operator on 2026-09-08 and competitor_median_min_n (10) on 2026-09-10, each a deliberate, documented governance decision of exactly the kind invariants.yaml's null-is-fail-closed design exists to invite. The tests therefore fail BECAUSE the operator did the right thing. THIS IS THE THIRD INSTANCE OF ONE PATTERN found on 2026-09-10, the other two fixed the same day: test_the_generation_trigger_is_off_by_default (asserted the live flag was False; the operator turned generation on) and test_the_calendar_stage_refuses_while_the_exploration_floor_is_unset in test_strategy_cascade.py (same key, different file). Both were rewritten to FORCE the state under test rather than inherit it from the live config, keeping the property under test forever and keeping it tested on the occasion that matters -- a fresh install where nobody has decided yet. WHY IT WENT UNNOTICED FOR TWO DAYS, which is the more useful half: the full suite takes 75+ minutes because it is network-bound against Supabase, AND pyproject declares a 'slow' marker with no addopts excluding it, so test_live_one_strategy_cycle_end_to_end and the generation live tracer RUN BY DEFAULT and spend real money on every full-suite run. Nobody runs it. This project's own habit of running the suite in chunks is a direct consequence. THE FIX IS NOT SIMPLY DELETING THE ASSERTIONS: test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk and test_every_cycle_proof_in_this_repository_patches_the_production_refusal encode a genuinely valuable inventory -- which production symbol each null key disables -- and that inventory should survive, re-expressed against a FORCED null rather than an observed one. A test that reddens when an operator sets a governance number trains people to ignore a red suite, and the next real failure arrives inside that noise. | open |  | 2026-09-10T13:45:24.585Z |  |
| 61 | 08 | unmet-truth | generation/pipeline.py |  | THE SANDBOX PANEL WAS BLIND TO EVERY VIDEO AND ITS REJECTIONS WERE READ AS JUDGEMENTS. Measured 2026-09-11. `run_sandbox` was handed the assembled mp4; `_panel_inspection_path` passes an undecodable path through by design, so all fifteen personas rejected a file they could not open -- "I cannot view MP4 video files, so I have no idea what this post is about". The 15/15 reject at rank 0.11 was reported to the operator as the panel catching a defect the five QA gates had missed, and D-65 (a unanimous reject blocks a video) was built on that reading -- which would have blocked EVERY video forever. FIXED the same day: the panel now judges `qa_gates.video_still(rendered)`, the same reduction four of the five gates already use, and inherits its stated cost of judging one frame of a 15-30s cut. CONSEQUENCE THAT OUTLIVES THE FIX: every sandbox verdict recorded for a video before 2026-09-11 is an artifact rather than a judgement and must not be used as calibration data for REQ-033 criterion 3. | fixed |  | 2026-09-11T09:40:00.000Z | 2026-09-11T09:40:00.000Z |
| 62 | 03 | unmet-truth | generation/pipeline.py |  | NO PUBLISHABLE VIDEO EXISTS. Three live attempts on 2026-09-11, ~$3 of clips, none published. (1) Every card garbled -- a hand of 'K 2 4 1 6 R' plus a mirrored queen passed all five gates because `garbled_text` read "lettering" as captions and logos rather than text printed on objects. (2) Correct cards, refused by the safety gate for `gambling_positioning_violation`: hands dealing on green baize, which the asset record forbids as implying GRS is a casino. Both causes are FIXED upstream -- the vision prompt now names card ranks and signage, and the Art Director is handed the asset's own `must_never_imply` / `may_lean_on` -- but neither fix has been proven by a passing video. DELIBERATELY PAUSED by the operator: stills publish reliably (5 live posts), video does not, and a fourth attempt would spend to confirm rather than to learn. Video stays unproven until stills are running smoothly. | open |  | 2026-09-11T09:40:00.000Z |  |
| 63 | 08 | unmet-truth | sandbox/gates.py |  | A RESUMED STAGE WRITES A SECOND FULL SET OF PERSONA ROWS AND NOTHING PREVENTS IT. Measured 2026-09-11: `content_variant_id` 11 carries 26 `sandbox_verdicts` rows for a fifteen-persona panel, because the stage died mid-panel and the resume re-ran it. `run_sandbox` persists per persona as it goes -- deliberately, so a panel that dies on the eighteenth call does not lose seventeen paid judgements -- and there is no natural key stopping a second set. MITIGATED, NOT FIXED: `ops.reporting.sandbox_advisory_rows` keeps the newest row per (variant, ordinal) and the Advisory page reports `attempts` so the duplication is visible. Any OTHER reader -- including Phase 6's calibration record -- will double-count. The real fix is a unique index on (content_variant_id, persona_ordinal) with an upsert, which is a migration nobody has written. | open |  | 2026-09-11T09:40:00.000Z |  |

````json
[
  {
    "id": 1,
    "kind": "stub",
    "phase": "01",
    "file": "notify/telegram.py",
    "line": null,
    "description": "Approval scaffolding (request_approval/poll_updates/answer_callback_query/from_operator) is unconsumed until Phase 7",
    "status": "fixed",
    "reason": "",
    "recorded_at": "2026-08-24T19:47:43.869Z",
    "resolved_at": "2026-09-08T13:41:43.953Z"
  },
  {
    "id": 2,
    "kind": "stub",
    "phase": "01",
    "file": "ops/backup.py",
    "line": null,
    "description": "Backups are written but never restore-tested; manifest records restore_verified: false. Phase 7 owns restore-and-verify.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-24T19:47:44.255Z",
    "resolved_at": null
  },
  {
    "id": 3,
    "kind": "stub",
    "phase": "02",
    "file": "ops/submit.py",
    "line": null,
    "description": "production_defaults() raises ProductionWiringIncomplete instead of returning the real (adapter_for, upload) pair -- intentional per plan 02-01; plan 02-08 wires both, plan 02-04 supplies the adapter",
    "status": "fixed",
    "reason": "RESOLVED \u2014 STALE, closed 2026-09-02. The entry describes code that no longer exists: grep finds no `production_defaults` and no `ProductionWiringIncomplete` anywhere in the tree. Plan 02-08 replaced them with `production_adapters` exactly as this entry predicted it would. Nothing to fix; the window simply outlived its subject and was never closed. Recorded rather than deleted so the ledger shows it was checked, not forgotten.",
    "recorded_at": "2026-08-27T16:12:12.720Z",
    "resolved_at": "2026-09-02T00:00:00.000Z"
  },
  {
    "id": 4,
    "kind": "stub",
    "phase": "02",
    "file": "connectors/fakes/fake_zernio.py",
    "line": null,
    "description": "PLACEHOLDER response/error envelopes and error_status=None -- Zernio's envelopes were not in the docs fetched 2026-08-27 (RESEARCH Open Question 7); plan 02-03 grounds the full contract",
    "status": "fixed",
    "reason": "RESOLVED 2026-09-02. The fake now returns the REAL PostCreateResponse \u2014 {post: {_id, userId, content, mediaItems, platforms, status, createdAt}, message} \u2014 verified against the live 201 on 2026-08-31, replacing the invented {data: {postId}} wrapper. THIS WAS NOT COSMETIC: that placeholder is why the 2026-08-31 defect survived 838 green tests. Every test using the fake exercised data.postId while production returned post._id, so the orchestrator's extractor could not read the real shape and recorded a SUCCESSFUL publish as failed. The fake was not wrong about a detail, it was proving the wrong thing \u2014 the exact failure connectors/ports.py names in its own docstring: 'a fake that invents its own shape proves nothing'. partial_write now nulls the REAL `_id` rather than an invented key, so T-01-13's fake failure looks like production's. The publish envelope was removed from both PLACEHOLDER-announcement parametrize lists, because claiming PLACEHOLDER on a transcribed envelope is the inverse lie. Two new tests pin the shape AND the absence of the marker; mutation-verified \u2014 reverting the fake reddens six tests. Suite 891 passing (893 minus 4 retired placeholder cases plus 2 new). STILL PLACEHOLDER and correctly so: the creator-info wrapper and the analytics envelope, both still untranscribed.",
    "recorded_at": "2026-08-27T16:12:13.191Z",
    "resolved_at": "2026-09-02T00:00:00.000Z"
  },
  {
    "id": 5,
    "kind": "todo",
    "phase": "02",
    "file": "tests/test_invariants_guard.py",
    "line": null,
    "description": "reset_gated_tools() in a finally block drops Phase 2's publish_content_item registration for the rest of the pytest session; in-process gate assertions elsewhere would be quietly false rather than red",
    "status": "fixed",
    "reason": "RESOLVED 2026-09-02, and the entry's own claim was NARROWED in the process. Added tools/hooks/gates.temporarily_gated(), a context manager that registers names for a block and removes EXACTLY what it added, so a test can no longer disarm the gate for everything that runs after it. tests/test_invariants_guard.py now uses it instead of register_gated_tool + reset_gated_tools() in a finally. reset_gated_tools() is kept for the genuinely-empty-registry case with its hazard documented at the definition. THE NARROWING, found by mutation and worth more than the fix: reset_gated_tools() never did disarm publish_content_item. is_gated() falls back to _GATE_RE, which matches the 'publish' token, so the production name stays gated with a completely EMPTY registry \u2014 verified directly. What a session-wide clear actually drops is any REGISTERED name the pattern does NOT match, e.g. a concrete Phase 5 tool called share_item or post_to_channel, registered precisely because the pattern cannot guess it. Those live only in _registered. The first draft of the regression test asserted the production name survived and PASSED against a deliberate _registered.clear() \u2014 a vacuous test that mutation caught. Rewritten against a sentinel name the pattern does not cover; it now reddens under that mutation. Suite 892 passing.",
    "recorded_at": "2026-08-27T16:12:13.620Z",
    "resolved_at": "2026-09-02T00:00:00.000Z"
  },
  {
    "id": 6,
    "kind": "stub",
    "phase": "02",
    "file": "connectors/zernio_client.py",
    "line": 153,
    "description": "[ASSUMED] API_BASE \u2014 Zernio's API base URL was not in the docs fetched 2026-08-27; resolves on plan 02-07's first live call",
    "status": "fixed",
    "reason": "CORRECTED 2026-08-31. API_BASE was [ASSUMED] https://api.zernio.com; the spec's servers[0].url is https://zernio.com/api. Worth remembering rather than just deleting: the wrong host ANSWERED, with a genuine Zernio JSON error envelope, so a smoke test checking only 'did we reach something Zernio-shaped' would have passed. Reading the spec caught it, not calling the API.",
    "recorded_at": "2026-08-27T17:51:32.031Z",
    "resolved_at": "2026-08-31T00:00:00.000Z"
  },
  {
    "id": 7,
    "kind": "stub",
    "phase": "02",
    "file": "connectors/zernio_client.py",
    "line": 162,
    "description": "[ASSUMED] PUBLISH_PATH \u2014 the publish endpoint path was not transcribed; resolves on plan 02-07's first live call",
    "status": "fixed",
    "reason": "CORRECTED 2026-08-31. PUBLISH_PATH was /posts; the real path is POST /v1/posts. The collection shape was guessed correctly and the /v1 prefix was missing, which alone would have 404'd every publish. Confirmed by a live publish that reached Instagram.",
    "recorded_at": "2026-08-27T17:51:32.457Z",
    "resolved_at": "2026-08-31T00:00:00.000Z"
  },
  {
    "id": 8,
    "kind": "stub",
    "phase": "02",
    "file": "connectors/zernio_client.py",
    "line": 416,
    "description": "[ASSUMED] Authorization: Bearer auth header (02-RESEARCH Assumption A4); fails loudly as a 401 on call one",
    "status": "fixed",
    "reason": "VERIFIED 2026-08-31, and the assumption was RIGHT. components.securitySchemes declares bearerAuth ('use your Zernio API key as a Bearer token'), and a live read-only GET /v1/posts returns 200 with Authorization: Bearer while X-API-Key and no-auth both return 401 -- the control cases matter, because a 200 alone would not have proved the endpoint was authenticated at all.",
    "recorded_at": "2026-08-27T17:51:32.881Z",
    "resolved_at": "2026-08-31T00:00:00.000Z"
  },
  {
    "id": 9,
    "kind": "stub",
    "phase": "02",
    "file": "connectors/zernio_client.py",
    "line": 196,
    "description": "[ASSUMED] PUBLISH_POST_ID_PATHS and the 200-error-envelope markers \u2014 Zernio's response/error envelopes were not found (Open Question 7)",
    "status": "fixed",
    "reason": "RESOLVED 2026-08-31. The error envelope is {error, type, code, docUrl, details} (observed on a 404). PostCreateResponse is {post: {_id, ...}, message, warnings}, confirmed against the live 201 by creating a draft with no platforms and deleting it. PUBLISH_POST_ID_PATHS now leads with ('post','_id'). NOTE the sting in the tail: knowing the shape was not sufficient -- publish/orchestrator had a SECOND extractor with a different vocabulary, and it recorded a successful publish as failed. See WINDOWS #21.",
    "recorded_at": "2026-08-27T17:51:33.281Z",
    "resolved_at": "2026-08-31T00:00:00.000Z"
  },
  {
    "id": 10,
    "kind": "stub",
    "phase": "02",
    "file": "connectors/fakes/fake_zernio.py",
    "line": 242,
    "description": "PLACEHOLDER creator-info postingLimits/commercialContentTypes values and the PLACEHOLDER analytics values \u2014 key sets are CITED, values are not observed",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-27T17:51:33.714Z",
    "resolved_at": null
  },
  {
    "id": 11,
    "kind": "todo",
    "phase": "02",
    "file": "tests/test_paging.py",
    "line": 528,
    "description": "The D-10 telegram-import ban walks its own hand-maintained package list, a second copy of the PRODUCTION_PACKAGES inclusion list that plan 02-04's new drift guard does not cover; a package added and listed in test_permission_discipline.py but not here silently stops being scanned for the import ban",
    "status": "fixed",
    "reason": "RESOLVED 2026-09-02. tests/test_paging.py's D-10 import-ban scan now DERIVES its package list from PRODUCTION_PACKAGES in test_permission_discipline.py instead of keeping a second hand-maintained copy, excluding only `notify` (the transport is allowed to import its own module). That places the scan under the existing test_the_production_package_list_covers_every_package_on_disk drift guard, so one list and one guard now cover both. The exclusion is asserted present in the canonical list rather than assumed: a silent no-op exclusion would make the scan flag the transport's own files. HONEST CHARACTERISATION: this is PREVENTATIVE, not corrective. The two lists were verified identical today -- same nine packages, nothing added or lost -- so behaviour is unchanged. The defect was never that they had drifted; it was that nothing kept them from drifting, and the next package added to the canonical list would silently have stopped being scanned here. Worth naming because the guard against a stale list was itself keyed to a stale list, one level up from the failure its own docstring warns about. Suite 892 passing.",
    "recorded_at": "2026-08-27T18:49:28.038Z",
    "resolved_at": "2026-09-02T00:00:00.000Z"
  },
  {
    "id": 12,
    "kind": "deviation",
    "phase": "02",
    "file": "ops/submit.py",
    "line": null,
    "description": "Facebook is unpublishable through the ops/submit.py CLI: build_facebook_post_info requires non-empty mediaItems and the CLI exposes no way to supply them (the asset URL only exists after the upload, which runs after the guard). Refused loudly at build time; Phase 3's generator resolves it.",
    "status": "fixed",
    "reason": "RESOLVED 2026-08-31. publish/upload.py gains public_url_for(), which derives the URL the later upload will return without uploading: the object key IS the content UUID (D-35), the UUID exists before any payload is built, and get_public_url is a local string construction. ops/submit.py's Facebook branch uses it to supply mediaItems. No reordering -- a refused channel still reaches storage never. Derived ONLY in the Facebook branch: build_instagram_post_info appends mediaItems whenever given any, and Instagram's payload is built without them, so deriving in run_submit would have changed the live payload of the one channel about to make a real post. tests/test_facebook_submit_payload.py, 8 tests, mutation-verified on all four load-bearing claims (Instagram unchanged, the REQ-002 gate still refuses, the video media type is not hardcoded to photo, an explicit media_items list is not overridden). Facebook remains refused-closed by its DISCLOSURE gate, which is untouched -- that is REQ-002 and needs an observed ai_disclosure probe row, not a code change.",
    "recorded_at": "2026-08-27T19:45:25.099Z",
    "resolved_at": "2026-08-31T00:00:00.000Z"
  },
  {
    "id": 13,
    "kind": "unmet-truth",
    "phase": "02",
    "file": "metrics/collector.py",
    "line": 136,
    "description": "MATURATION_DAYS['facebook']=3 is [ASSUMED]: mirrors Instagram because REQ-029 makes Facebook a redistribution channel. No primary source publishes a Facebook maturation window.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-27T20:20:49.904Z",
    "resolved_at": null
  },
  {
    "id": 14,
    "kind": "unmet-truth",
    "phase": "02",
    "file": "metrics/collector.py",
    "line": 400,
    "description": "The {'data': {...}} analytics envelope is [ASSUMED] (02-RESEARCH Open Question 7): no live Zernio response has been observed. _observations accepts both the wrapped and flat shapes so a wrong guess loses nothing, but the shape is unconfirmed until plan 02-07's live call.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-27T20:21:02.843Z",
    "resolved_at": null
  },
  {
    "id": 15,
    "kind": "unmet-truth",
    "phase": "02",
    "file": "metrics/collector.py",
    "line": 1,
    "description": "Zernio's analytics field names are [CITED] from docs.zernio.com, never observed live. metric_name values written to metrics_timeseries under D-44 inherit that provenance; if the live field names differ, historical rows carry doc-derived names. Confirm at the first live call (02-07).",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-27T20:21:03.256Z",
    "resolved_at": null
  },
  {
    "id": 16,
    "kind": "unmet-truth",
    "phase": "02",
    "file": ".planning/phases/02-publish-path/COVERAGE.md",
    "line": null,
    "description": "The recorded absence behind the missing published_post_id() recovery probe (COVERAGE note [3]) claims Zernio documents NO read surface keyed on a caller-supplied external reference. That is an API-wide claim resting on six doc pages fetched 2026-08-27 (/analytics/get-analytics, /guides/authentication, /guides/rate-limits, /platforms/{tiktok,instagram,facebook}); no API index or endpoint reference was ever fetched, and a post-list/history endpoint would live on a page nobody looked at. Such an endpoint would make a REAL probe possible -- enumerate the account's recent posts, match on caption or an embedded idempotency token -- an alternative the note never considers. At 02-07, with an account and a live API reference, look specifically for a post-list or post-history endpoint BEFORE this hardens into permanent design. Narrowed 2026-08-28 at UAT test 5.",
    "status": "fixed",
    "reason": "ANSWERED 2026-08-31, and the recorded absence WAS an overclaim. The Zernio API index (reached via the 404 envelope's details.openapi link) documents GET /v1/posts with accountId, platform, status, dateFrom, dateTo, search and limit parameters, plus GET /v1/posts/{postId} and GET /v1/accounts/{accountId}/posts. A real D-14 recovery probe is therefore BUILDABLE -- enumerate the account's recent posts and match -- which is exactly the alternative COVERAGE note [3] never considered. It was used in anger the same day: GET /v1/posts is how the first live publish was confirmed to have actually published after the system recorded it as failed. IMPLEMENTING the probe remains open; see WINDOWS #20, which it would also settle.",
    "recorded_at": "2026-08-28T15:45:00.000Z",
    "resolved_at": "2026-08-31T00:00:00.000Z"
  },
  {
    "id": 17,
    "kind": "unmet-truth",
    "phase": "02",
    "file": "connectors/payload_builders.py",
    "line": null,
    "description": "Open Question 2 resolved NEGATIVE 2026-08-31: Zernio exposes NO AI-disclosure field for Facebook. docs.zernio.com/platforms/facebook documents none (schema: content, mediaItems, platforms, publishNow, facebookSettings + platformSpecificData contentType/title/firstComment/pageId/facebookSettings/geoRestriction); the Zernio dashboard shows no toggle (operator-observed on a real post); and a CONTROL fetch of the Instagram page does find isAiGenerated plus an 'AI-Generated Media Label' section, so this is not a doc-reading artifact. Meta's provenance_info on the Page /photos edge is [V] -- the bridge is what cannot set it. build_facebook_post_info's 'wired as if Zernio forwards it' is therefore an [M] assumption now contradicted. CONSEQUENCE: under REQ-002 Facebook is unpublishable via the Zernio bridge -- not 'refused until observed' but 'refused because the provider cannot disclose', since the ai_disclosure probe can never legitimately pass. No behaviour changed: Facebook was already refused-closed. What would change it: (a) Zernio support confirming an undocumented passthrough (the deferred D-47 question, now decisive), still requiring on-the-wire verification before any probe row; (b) Zernio shipping the field; (c) a different publishing path for Facebook. Caveat per WINDOWS #16: no Zernio API index has ever been fetched. CONFIRMED ON THE WIRE 2026-08-31, upgrading this from a documentation reading to an observation: the operator published an AI-generated image to the Ginrummysuper Facebook page through the Zernio dashboard. No AI-disclosure toggle was offered, and the resulting Facebook post carries NO AI label. Zernio therefore sends no disclosure for Facebook in practice, not merely in its docs. SECOND FINDING, which matters for PHASE 3: Meta did not AUTO-label it either. Brief SS-A1 [E] says Meta auto-applies labels via C2PA metadata detection, and that is the mechanism REQ-002's second half (Phase 03 C2PA embed) relies on for Facebook. Three candidate explanations, not yet distinguished: (a) the source image carried no C2PA/IPTC manifest -- likeliest, generator-dependent, leaves the path untested rather than broken; (b) Zernio strips metadata on upload or re-encode -- if so, Phase 3's Facebook disclosure plan does not work either and must be redesigned before it is built; (c) Meta detected and declined to label. Distinguishing (a) from (b) needs only a read of the ORIGINAL image file's metadata versus the published one; do that before Phase 3 commits to the C2PA path for Facebook. EVIDENCE REFERENCE (recorded 2026-08-31 before deletion): the observed post was facebook.com/photo?fbid=1760327562765552&set=a.510254707772850 on the Ginrummysuper page. The operator deleted it immediately after this was logged -- an undisclosed AI image should not stay on a brand page -- so the link now 404s and the fbid is kept here as the only durable handle on the observation. Deleting the post does NOT weaken the finding: what was observed is that Zernio offered no disclosure control and Meta applied no automatic label, both witnessed live before removal. DIAGNOSTIC RESOLVED 2026-08-31, and it resolves to (a): the source image carried NO C2PA manifest. Read the original file's PNG chunks directly (Downloads/grs_fb_2160.png, 3,197,833 bytes) -- it contains only IHDR, IDAT and IEND. No tEXt/iTXt/zTXt, no XMP, no caBX, no digitalSourceType, no provenance markers of any kind. A bare PNG. Meta's auto-labelling therefore had nothing to detect, so its silence says nothing about Meta and nothing about whether Zernio strips metadata -- there was nothing to strip. CONSEQUENCE FOR PHASE 3, which is the useful half: the C2PA path for Facebook is UNTESTED, not broken, and remains viable as REQ-002's second mechanism. But the generator in use emits bare PNGs, so Phase 3 must EMBED C2PA itself rather than assume generation provides it -- and the Pillow compositing step would strip it even if it did, which is precisely why REQ-002's verification demands a test that C2PA/IPTC metadata SURVIVES compositing and encoding. Whether Zernio preserves an embedded manifest end-to-end is still unknown and is the next thing to test, with an image that actually has one.",
    "status": "fixed",
    "reason": "RESOLVED 2026-09-01 by D-49 (operator). The absence finding stands and is unchanged: Zernio exposes NO AI-disclosure field for Facebook, in its docs, dashboard or full OpenAPI spec. What changed is the conclusion drawn from it. Refusing every Facebook publish was correct on 2026-08-27 and left the asset's LARGEST audience unreachable -- 35K followers against Instagram's 1.9K, on the platform the brand brief independently names as primary for this 45+ US cohort -- waiting on a provider capability that does not exist and was never going to. The disclosure now lives in the CAPTION, enforced at BOTH REQ-002 enforcement points: publish/guard.py refuses a Facebook publish whose caption lacks 'made with ai' (case-insensitive), and connectors/payload_builders.py refuses to BUILD one. That is STRICTER than the probe it replaces -- a probe row is recorded once and trusted forever, a caption is checked on every publish against the bytes about to go out. provenance_info is still sent, so Facebook now discloses twice and the half we can guarantee is the half a human reads. The rejected alternative was publishing undisclosed and relying on Meta's automatic labelling, which detects embedded provenance we do not yet emit (REQ-002's C2PA half is Phase 3) -- an assumption about someone else's system in place of a fact about ours. 13 tests, mutation-verified; suite 891 passing.",
    "recorded_at": "2026-08-31T00:00:00.000Z",
    "resolved_at": "2026-09-01T00:00:00.000Z"
  },
  {
    "id": 18,
    "kind": "unmet-truth",
    "phase": "02",
    "file": "connectors/zernio_client.py",
    "line": null,
    "description": "ROOT CAUSE, found 2026-08-31 by plan 02-07's read-only pre-flight: the Zernio publish request envelope was wrong in almost every key, and 838 green tests never caught it. The reason is NOT that the fake was wrong -- connectors/fakes/fake_zernio.py models the PORT (content_item_id, channel_id, asset_path, post_info) and deliberately never constructs an HTTP body, which is correct for a port-level fake. The gap is that the WIRE FORMAT was pinned by nothing except tests asserting the same guess the client made (test_fake_zernio.py's handler assertions on body['draft'], body['accountId'], body['mediaUrl']). A test written against the same assumption as the code confirms only that the two agree, and no contract existed to check either against until the OpenAPI spec was fetched. WE SENT {accountId, platform, mediaUrl, settings{...}, draft}. POST /v1/posts ACTUALLY TAKES {content, mediaItems[{type,url}], platforms[{platform, accountId, platformSpecificData}], publishNow, isDraft}. MOST SERIOUS CONSEQUENCE: isAiGenerated belongs in platforms[].platformSpecificData (components.schemas.InstagramPlatformData: 'When true, the post is labeled by Instagram as containing AI-generated media'). We nested it under `settings`, a key the API does not read, so it would have been SILENTLY DROPPED -- the Instagram post published UNLABELLED while publications.ai_disclosed recorded True. A REQ-002 violation the forensic log calls compliant, which is exactly what payload_builders.py's own WR-01 note calls worse than a loud one. Also wrong: API_BASE (spec server is https://zernio.com/api, not https://api.zernio.com -- the wrong host answered with a real Zernio error envelope, which is why it looked right), every path missing its /v1 prefix, ANALYTICS_PATH (/analytics/get-analytics 404s despite being tagged [CITED] -- a doc-derived value the live API does not have), and MediaItem.type whose enum is image|video|gif|document, never 'photo'. Fixed in this commit series. THE LESSON WORTH KEEPING: every [ASSUMED] tag here did its job -- they were all wrong and all found in one read-only call -- but the [CITED] analytics path was wrong too, so transcription from docs is not verification either. Only the live API settled it.",
    "status": "fixed",
    "reason": "Fixed against the live OpenAPI spec (zernio.com/openapi.json, v1.0.4) on 2026-08-31.",
    "recorded_at": "2026-08-31T00:00:00.000Z",
    "resolved_at": "2026-08-31T00:00:00.000Z"
  },
  {
    "id": 19,
    "kind": "todo",
    "phase": "02",
    "file": "ops/health.py",
    "line": null,
    "description": "The D-34 asset bucket 'content-assets' did not exist and nothing detected it until the first live publish FAILED at upload -- after the operator had already been paged and had tapped Approve on their phone (2026-08-31, content_item 3). ops/health.py reported 'Healthy: no findings' the same morning. A missing bucket is a static, cheaply checkable configuration gap: the secret store, the DB schema and the service are all pre-flighted, and storage is not. The cost is paid at the worst moment -- an operator approves a post, then it fails for a reason that had nothing to do with the post. Health should assert the bucket exists and is public, alongside its existing checks. Bucket created 2026-08-31 and the whole path verified live: upload_asset returns the same URL public_url_for derives, and an anonymous GET of it returns 200 image/png, which is what Zernio requires to fetch media.",
    "status": "fixed",
    "reason": "ops/health.py gained _asset_bucket (exists + public + network-error-as-finding + constant subject); 6 tests, mutation-verified.",
    "recorded_at": "2026-08-31T00:00:00.000Z",
    "resolved_at": "2026-08-31T00:00:00.000Z"
  },
  {
    "id": 20,
    "kind": "todo",
    "phase": "02",
    "file": "publish/orchestrator.py",
    "line": 397,
    "description": "publish/orchestrator.py:397 _fail_channel leaves the write-ahead marker on EVERY failure, reasoning that 'a timeout is a request that may well have landed'. Correct for a failure at or after the platform call; wrong for one BEFORE it. The 2026-08-31 upload failure (bucket missing) never called Zernio at all, so whether a post exists is not ambiguous -- it does not -- yet the marker for key '3:4' was left pending and now needs manual ops/publish_recover resolution. The blanket rule treats 'we never called the platform' the same as 'we called it and cannot tell', and only the second is genuinely uncertain. Cost is operator busywork on a case the code could settle itself, and it compounds because ZernioPublisher implements no published_post_id probe (COVERAGE note [3]) so every such marker is resolved by hand. NOTE the interaction with WINDOWS #16: GET /v1/posts is now confirmed to exist, so a real recovery probe is buildable and would make this moot for the ambiguous cases too. Fix candidates, cheapest first: clear the marker when the failure is raised before adapter.publish is entered (the upload step is the only such site today), or implement the probe.",
    "status": "fixed",
    "reason": "RESOLVED 2026-09-02. _fail_channel gains an opt-in `clear_attempt` parameter; the ONLY site that passes it is the upload failure, which is the only failure provably upstream of adapter.publish. There the platform was never handed a URL, so 'no post exists' is a fact rather than a guess, and the marker is cleared instead of becoming operator busywork. Every other site still leaves the marker: a timeout is a request that may well have landed, and that ambiguity is what the marker exists to preserve. Opt-in rather than inferred on purpose -- a future call site added between the upload and the platform call would otherwise inherit 'clear' by default, and the safe direction is leaving a marker that was not needed, never clearing one that was. The failed row and the marker deletion run in ONE transaction via clear_intent (D-13), so there is no window where they disagree. Two regression tests, both directions, mutation-verified: forcing clear_attempt=None reddens the upload test. Note the precision in the test -- the mandatory creator_info pre-flight DOES run before the upload, so the assertion is on adapter.publish specifically, not on 'the adapter was never touched', which would be false. Suite 893 passing. WINDOWS #16's confirmed GET /v1/posts would still make a real recovery probe buildable and would settle the genuinely ambiguous cases too; that remains open and is now the only part of this entry not addressed.",
    "recorded_at": "2026-08-31T00:00:00.000Z",
    "resolved_at": "2026-09-02T00:00:00.000Z"
  },
  {
    "id": 21,
    "kind": "todo",
    "phase": "02",
    "file": "publish/orchestrator.py",
    "line": 332,
    "description": "TWO post-id extractors read the same publish response with different vocabularies. ZernioPublisher._extract_post_id walks PUBLISH_POST_ID_PATHS; publish/orchestrator._platform_post_id has its own list. On 2026-08-31 they disagreed on the first live publish: the client found the id, the orchestrator did not, and the system recorded a SUCCESSFUL publish as failed and left an intent marker for a post that exists on Instagram. Both now understand the real PostCreateResponse wrapper, and tests/test_post_id_extractors_agree.py asserts they answer identically over every shape either has seen -- including agreeing that there is none. That is a GUARD, not the fix. The fix is one derivation, which means the port contract carrying a normalised post id rather than the orchestrator re-parsing the provider's payload; it is deferred because PublisherPort.publish's return shape is load-bearing for the fakes and every crash test, and because the orchestrator must stay adapter-agnostic (D-10) rather than importing a Zernio module. Do it when the port is next touched. Until then the divergence is loud instead of silent.",
    "status": "fixed",
    "reason": "RESOLVED 2026-08-31 (code review WR-09). Collapsed to ONE derivation: connectors.ports.extract_post_id plus POST_ID_PATHS. Both call sites delegate to it -- ZernioPublisher._extract_post_id and publish/orchestrator._platform_post_id -- and zernio_client.PUBLISH_POST_ID_PATHS is an alias for the shared tuple, not a copy. No port contract change was needed after all: putting the derivation in connectors/ports (the contract module publish/orchestrator ALREADY imports) keeps D-10 adapter-agnosticism without PublisherPort.publish's return shape changing, so the fakes and the crash tests are untouched. The deferral reasoning above was therefore wrong about the cost, not about the goal. Two things the agreement test had not caught: the lists were not symmetric, and they disagreed on absence -- one accepted a value on `is not None and != \"\"`, the other on plain truthiness, so an id of integer 0 was accepted by one and rejected by the other, reproducing the same success-recorded-as-failed outcome. The shared list is the UNION, not the client's narrower one: fakes/fake_tiktok returns data.publish_id, a shape only the orchestrator's side handled, so narrowing would have broken TikTok. tests/test_post_id_extractors_agree.py is kept and now proves the collapse preserved every shape and pins the falsy-id case; both guarantees were mutation-verified.",
    "recorded_at": "2026-08-31T00:00:00.000Z",
    "resolved_at": "2026-08-31T00:00:00.000Z"
  },
  {
    "id": 22,
    "kind": "stub",
    "phase": "3",
    "file": "generation/qa_gates.py",
    "line": null,
    "description": "Spec gate video branch raises ToolUnavailable until 03-05 installs ffprobe (deliberate raise, not a silent pass)",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-03T11:28:28.134Z",
    "resolved_at": null
  },
  {
    "id": 23,
    "kind": "stub",
    "phase": "3",
    "file": "generation/qa_gates.py",
    "line": null,
    "description": "run_gates bills a fixed llm_cost_usd per model call rather than metering the SDK's reported cost; 03-06 meters it",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-03T11:28:37.875Z",
    "resolved_at": null
  },
  {
    "id": 24,
    "kind": "stub",
    "phase": "3",
    "file": "generation/compositing.py",
    "line": null,
    "description": "Single hardcoded composite layout; the layout system is plan 03-04",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-03T11:28:38.281Z",
    "resolved_at": null
  },
  {
    "id": 25,
    "kind": "stub",
    "phase": "3",
    "file": "generation/pipeline.py",
    "line": null,
    "description": "Bounded sleep poll loop rather than stage-tick resume; job id is durable in generation_jobs so nothing is lost, 03-06 converts it",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-03T11:28:38.671Z",
    "resolved_at": null
  },
  {
    "id": 26,
    "kind": "unmet-truth",
    "phase": "3",
    "file": ".planning/phases/03-generation-pipeline/03-01-SUMMARY.md",
    "line": null,
    "description": "REQ-018 not fully met: deliberately-failing artifacts exist for the spec and safety gates only, not for garbled_text, the aesthetic floor, or a real phash near-duplicate",
    "status": "fixed",
    "reason": "RESOLVED 2026-09-03 by plan 03-03. All three named gaps are closed and each artifact is driven individually: garbled_text by a Pillow-composited garbled headline judged LIVE by Haiku 4.5, with a correctly-spelled twin as the control (a one-directional live assertion would pass against a classifier hardwired to True); the aesthetic floor by a live test asserting a flat text card scores BELOW AESTHETIC_MIN_SCORE, so the floor is shown to discriminate rather than merely exist; and phash by a real near-duplicate -- one composition re-encoded at JPEG q95 vs q40, different bytes, caught inside the distance threshold, which is the case a digest would miss and the reason this is a perceptual hash. NARROWER THAN IT LOOKS, and deliberately so: this closes the IMAGE half only. REQ-018's own text also names ffprobe video spec validation, and that branch still raises ToolUnavailable -- tracked separately as WINDOWS #22, which stays OPEN until 03-05 installs ffprobe. REQ-018 therefore remains Partial in REQUIREMENTS.md. Closing this entry is not closing the requirement, and the two were kept apart on purpose.",
    "recorded_at": "2026-09-03T11:28:39.068Z",
    "resolved_at": "2026-09-03T12:59:19.151Z"
  },
  {
    "id": 27,
    "kind": "stub",
    "phase": "3",
    "file": "generation/pipeline.py",
    "line": null,
    "description": "generate_variant does not pass caption/platform/asset_slug to run_gates, so the caption compliance filter is wired and fully tested at the run_gates seam but never runs in the live pipeline. Nothing upstream produces a caption yet (the Copywriter is Phase 5) and passing asset_slug needs a slug lookup from content_items.asset_id. publish/guard.py still enforces D-49 independently, so this is unwired coverage, not an open hole. Plan 03-04 is the first to have a real caption to route.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-03T13:00:23.516Z",
    "resolved_at": null
  },
  {
    "id": 28,
    "kind": "stub",
    "phase": "03",
    "file": "generation/qa_gates.py",
    "line": null,
    "description": "Video gates 2-5 judge ONE frame at VIDEO_STILL_TS; a defect appearing at 0:12 passes, incl. the safety gate's hard 18+ floor. Keeps REQ-018 Partial",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-03T17:37:05.030Z",
    "resolved_at": null
  },
  {
    "id": 29,
    "kind": "stub",
    "phase": "03",
    "file": "generation/assembly.py",
    "line": null,
    "description": "No default transcriber for caption timing: faster-whisper segfaults on Python 3.14.3 / ctranslate2 4.8.2. Windows fall back to the even split until a working backend exists",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-03T17:37:12.390Z",
    "resolved_at": null
  },
  {
    "id": 30,
    "kind": "stub",
    "phase": "03",
    "file": "generation/pipeline.py",
    "line": null,
    "description": "generate_variant accepts audio_source/audio_path but does not call generate_voiceover itself; wiring the TTS call inside the video lane is 03-06",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-03T17:37:15.361Z",
    "resolved_at": null
  },
  {
    "id": 31,
    "kind": "unmet-truth",
    "phase": "04",
    "file": "research/creative_center.py",
    "line": null,
    "description": "trend_signals.uses_48h is ALWAYS NULL for Creative Center rows. 04-01's must-have asked for rows carrying 'uses counts'; only uses_30d is populated. Not an oversight: publishCnt is a TRAILING-WINDOW total, so differencing two daily snapshots yields (arrivals - expiries) rather than a 48h count, and the popularityCurve is a normalised index, not a count. There is no honest 48h COUNT on this surface. velocity_ratio is derived from the curve instead (valid because the ratio is scale-invariant). Closing this needs a source that reports a DAILY count, not a differenced cumulative one.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-04T18:20:00.000Z",
    "resolved_at": null
  },
  {
    "id": 32,
    "kind": "unmet-truth",
    "phase": "04",
    "file": "tests/fixtures/research/creative_center/README.md",
    "line": null,
    "description": "TikTok Creative Center's rate limit is still UNKNOWN (04-RESEARCH Assumption A7). No rate-limit header appeared on any of six captured responses and none is documented. The client honours Retry-After reactively and paces at a once-daily cadence; no requests-per-hour figure was invented and none should be until one is observed. Recorded so a later plan does not read the silence as 'no limit'.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-04T18:20:00.000Z",
    "resolved_at": null
  },
  {
    "id": 33,
    "kind": "unmet-truth",
    "phase": "04",
    "file": "db/migrate.py",
    "line": null,
    "description": "NOTHING BUT THE TEST SUITE APPLIES MIGRATIONS. Confirmed by direct query 2026-09-05: production's schema_migrations holds only 001-004, while db/migrations/ holds 008. Missing there: 005_attribution_url (Phase 3's per-post Singular column), 006_competitor_median_grain, 007_selector_store, 008_competitor_post_identity. grep for the runner finds db/migrate.py itself plus tests/conftest.py and two test modules -- no caller in orchestrator/, ops/, or any service startup path. The suite migrates its OWN database (the one Phase 2 gave it), so 2,041 tests pass green against a fully-migrated schema while production sits four behind and nothing reports the drift until a runtime error. This is why 04-VERIFICATION found the research pipeline cannot execute in production at all, and why Phase 3's attribution would fail the first time it ran. The operator was offered a startup gate (refuse / auto-apply / warn) and chose to run the migration by hand for now, so the STRUCTURAL half stays open: the same drift will recur the next time a phase adds a migration. Whoever closes it should note that auto-applying DDL from an unattended LocalSystem service is the riskier of the two obvious fixes -- a migration that succeeds but is wrong is far harder to notice than one that refused to start.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-05T00:00:00.000Z",
    "resolved_at": null
  },
  {
    "id": 34,
    "kind": "unmet-truth",
    "phase": "02",
    "file": "connectors/zernio_client.py",
    "line": null,
    "description": "UNVERIFIED: what Zernio returns for an analytics read whose postId names a post that no longer exists. Nobody has observed it -- not in the docs fetched 2026-08-27, not in zernio.com/openapi.json v1.0.4, not in plan 02-07's live session, which created and deleted a DRAFT but never asked about a deleted post. The 2026-09-06 fix therefore does NOT claim to recognise a deletion: `_raise_for_404` types the residue as `PostUnreadable`, whose docstring and message both say the cause is unverified, and `publications.metrics_state` records 'unreadable' rather than 'deleted' -- a column called `deleted` would be an [M] laundered into a fact in the most durable place there is. What IS grounded is the ROUTING 404 envelope, {\"error\": \"No such API endpoint: <M> <path>\", \"details\": {\"openapi\": ...}}, observed live 2026-08-31 (WINDOWS #18) and typed as `AnalyticsEndpointGone`. Because the deletion signal is unknown, the rule is the narrowest defensible one: a 404 whose body is NOT JSON (an HTML page from a CDN or edge appliance) is deliberately left TRANSIENT and retried, since typing it terminal would silently stop collecting a live post and REQ-016 makes an un-taken reading permanent loss. TO CLOSE IT: publish through the bridge, delete the post from the platform, call get_analytics on its id, transcribe the body. Then connectors/fakes/fake_zernio.POST_UNREADABLE_PAYLOAD_PLACEHOLDER -- which announces its own invention in its value -- becomes a transcription and the rule narrows from 'any JSON 404' to the observed signal. Until then a JSON 404 stops collection for ONE publication and pages ONCE, with the resume UPDATE quoted in the page body.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-06T00:00:00.000Z",
    "resolved_at": null
  },
  {
    "id": 35,
    "kind": "todo",
    "phase": "02",
    "file": "metrics/collector.py",
    "line": null,
    "description": "TWO more terminal-vs-transient collapses, found while fixing the 404 one on 2026-09-06 and recorded rather than fixed. (a) connectors/zernio_client.py still raises a generic PlatformError for 401/403, so a REVOKED API key is indistinguishable from a momentarily rejected one -- every publication in the fleet gets the identical answer, the collector records it per publication, retries daily to day 90 and pages on the way, and the alert's shape says 'N posts lost their metrics' when the truth is 'one credential is dead'. Not fixed because nobody has revoked a key and looked: plan 02-07 observed only that X-API-Key and no-auth both answer 401, which were controls proving the 200 meant authentication, not a survey of what a revoked key returns. Keying on the status alone is exactly the reasoning `_raise_for_404` refuses. (b) metrics/collector.MetricsAccountNotConfigured lands in the generic per-publication handler, so a publication with no credential_ref is recorded as one more metrics.fetch_failed and the operator learns of it from a gap alert days later -- which CONTRADICTS that exception's own docstring: 'the operator needs the cause recorded at the moment it is knowable, not inferred later from an alert about the consequence'. Not fixed because the remedy needs a SECOND metrics_state value: the post is alive and the fault is operator configuration, so 'unreadable' would be the wrong word on the wrong row, and migration 012's CHECK deliberately closes the vocabulary at one value so a second one has to be an explicit decision rather than a new string in an UPDATE. Pattern to copy for both: `_stop_collecting` and `_endpoint_gone_finding`. These are the third and fourth instances of 'each control is correct at the one seam it was built for and absent at its sibling'.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-06T00:00:00.000Z",
    "resolved_at": null
  },
  {
    "id": 36,
    "kind": "unmet-truth",
    "phase": "02",
    "file": "metrics/collector.py",
    "line": null,
    "description": "UNVERIFIED: how long a LEGITIMATE Zernio analytics sync may take. HTTP 202 'accepted, still syncing' carries no SLA in the docs [CITED] and no live measurement of a successful sync's latency exists. The only 202 duration this project has ever observed is the failing one, so any 'stop polling after N days' bound would be invented. The 2026-09-07 fix therefore does NOT stop polling: `sync_stalled` is deliberately absent from `COLLECTION_ENDING_STATES`, the D-42 cadence runs unchanged to RETENTION_DAYS, and only the repeated PAGE is bounded -- at `readings == 0 and age_days >= maturation_days`, which is D-43's own already-declared terminal condition and not a new number. That asymmetry is what removes the 'too tight' error direction (abandoning a genuinely slow sync, which REQ-016 makes permanent loss rather than a delayed read) instead of trading it against 'too loose'. A premature mark costs exactly one page and `_clear_sync_stalled` reverses it when a reading lands. SECOND, RELATED UNMET TRUTH, and it sharpens WINDOWS #34: Zernio answers 202 for posts the operator DELETED -- observed daily 2026-09-01 to 2026-09-06 on publications 1 and 2. So a 202 does not establish that a post is alive. It does not establish that one is dead either, which is why the state is called `sync_stalled` rather than `deleted` and why the reason written to the row says UNVERIFIED. TO CLOSE IT: measure a real sync's latency across several live posts, and separately transcribe what a read for a deleted post returns (WINDOWS #34's own close condition). With a measured distribution a polling bound becomes possible; without one it would be folklore.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-07T00:00:00.000Z",
    "resolved_at": null
  },
  {
    "id": 37,
    "kind": "todo",
    "phase": "02",
    "file": "tests/conftest.py",
    "line": null,
    "description": "AN APPLIED MIGRATION IS NOT UNDER TEST. Found by mutation 2026-09-07 and recorded verbatim: 'M12-migration-keeps-vocabulary-at-one -- revert migration 013's CHECK to metrics_state IN (unreadable). 44 passed, 0 failed. SURVIVOR.' Cause: tests/conftest.py::_migrated_database calls db.migrate.apply_pending, which applies only UNAPPLIED files, and the suite's database PERSISTS between sessions. Once a migration has run, its FILE can be edited to say anything at all and every assertion about the resulting schema still passes -- because those assertions are about the DATABASE, and the database no longer has any connection to the text that produced it. The file is not under test; the residue of an old run is. This is WINDOWS #33 wearing a different hat: the same migrations-vs-schema drift, found between db/migrations/ and the SUITE's database rather than production's, and it means a wrong or reverted migration ships green. CLOSED FOR MIGRATION 013 ONLY, by tests/test_metrics_collector.py::test_the_migration_file_the_live_check_and_the_constants_all_agree -- a three-way assertion over the vocabulary the FILE declares, the vocabulary the LIVE CHECK enforces, and the CONSTANTS the collector writes, plus the constraint NAME so that '013 never ran' is red too. It kills M12, M15 (rename the constraint in the file) and M16 (drift the collector constant). NOT closed generally: every other file in db/migrations/ has the identical hole and nothing scans for it. TO CLOSE IT STRUCTURALLY, two options and the second is better: give the suite a from-scratch database per session (slow, and the persistent database was a deliberate Phase 2 choice), or add a checksum column to schema_migrations and refuse when an applied file's hash no longer matches -- which also detects the PRODUCTION case WINDOWS #33 records, from the same one mechanism.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-07T00:00:00.000Z",
    "resolved_at": null
  },
  {
    "id": 38,
    "kind": "unmet-truth",
    "phase": "06",
    "file": "learning/evidence.py",
    "line": null,
    "description": "UNVERIFIED: that the credible-interval half-width stopping rule is the right formulation for REQ-005's threshold. MEDIA_SYSTEM_BRIEF.md:433 states the PROPERTY ('calibrated from that attribute's own observed variance rather than a fixed constant') and gives no method, no citation and no worked example; 06-RESEARCH labels its own recommendation [ASSUMED] (Assumption A1) in the same sentence it makes it. The rule as built is standard statistics and it demonstrably has the property the brief asks for -- a zero-variance constructed series crosses at n=8 and a coin-flip series at n=28 under the same precision target -- but no requirement, brief section or measurement in this project chose it. The numbers that parameterize it are also unset: evidence_thresholds is {} on disk and get_evidence_precision raises EvidencePrecisionNotSet, so the production path REFUSES rather than answering. TO CLOSE IT: the operator confirms the stopping-rule formulation (or names another), and writes per-KPI (credible_level, target_halfwidth) into config/invariants.yaml. Until then nothing in production can consult the gate, which is the safe direction and is not the requirement met.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-07T10:32:26.889Z",
    "resolved_at": null
  },
  {
    "id": 39,
    "kind": "unmet-truth",
    "phase": "06",
    "file": "learning/scoring.py",
    "line": null,
    "description": "REQ-019's negative signals HAVE NO SOURCE, and the veto that depends on them has therefore never had anything to veto with. The requirement names four -- unfollows, 'see less often', negative-sentiment ratio, reports -- and gives them veto power over reinforcing an otherwise high-engagement post. Zernio's documented analytics carry none of them (impressions, reach, likes, comments, shares, saves, clicks, views, engagementRate, lastUpdated, plus Instagram's follows, reposts, reels_skip_rate, ig_reels_avg_watch_time, ig_reels_video_view_total_time), checked against the contract-grounded captured field list. 06-02 shipped the veto MECHANISM real, total and mutation-proven (a 0.5 down-weight turns two tests red on the posterior deltas) and the SIGNAL as a typed absence: negative_signal_unmeasurable=true on every scored row, surfaced in the stage output, NO PROXY substituted. 06-RESEARCH A6 raises a Haiku-classified comment-sentiment ratio as a substitute; that is an operator decision, because a proxy adopted without evidence that it correlates with real negative sentiment would encode an unvalidated [M] straight into the reward function that decides what the whole system optimizes toward. A regression test now fails if a negative-signal field ever appears in the provider's field list, so the gap cannot close silently. TO CLOSE IT: land a real source (the operator has separately scoped reading negative feedback from Meta's Graph API as a second route alongside Zernio) and wire it to negative_signal_flag, or decide the proxy explicitly with the correlation evidence that would justify it.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-07T10:32:39.457Z",
    "resolved_at": null
  },
  {
    "id": 40,
    "kind": "unmet-truth",
    "phase": "06",
    "file": "tests/test_learning_noise_negative.py",
    "line": null,
    "description": "Criterion 2's negative result (pure noise promotes nothing) holds only under the i.i.d. lognormal draws the fixture uses. 06-VERIFICATION re-ran the same builder, volume and governance values with effect=0.0 under three noise models: i.i.d. 0/6 promoted, AR(1) phi=0.85 0/6, zero-drift RANDOM WALK 2/6. Real platform metrics are autocorrelated. The standing regression proves the system does not learn from nothing ONLY for the one noise shape it happens to draw.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T07:37:19.815Z",
    "resolved_at": null
  },
  {
    "id": 41,
    "kind": "unmet-truth",
    "phase": "06",
    "file": "orchestrator/stages/learning_stage.py",
    "line": null,
    "description": "T-06-15's UPSTREAM half: the Phase-5 cascade does not emit constraints.content_attributes, so _attribute_predicate refuses EVERY challenger in production. The gate side is closed (predicate required, holdout filtered by it, refusal named), and promotion is therefore unreachable by design until Phase 6.1 lands the schema change and the cascade populates it. Intended state, not a regression -- recorded so it is not mistaken for a working promotion path.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T07:37:28.079Z",
    "resolved_at": null
  },
  {
    "id": 42,
    "kind": "skipped-test",
    "phase": "06",
    "file": "tests/test_strategy_promotion.py",
    "line": null,
    "description": "test_rollback_rate_reads_rollbacks_over_promotions FAILS ON MAIN, deterministically, and is NOT caused by the 2026-09-08 T-06-15/NF-1 work -- reproduced from the unmodified shared checkout at merged HEAD. rollback_rate returns promotions=2, rollbacks=0: the two EVENT_PROMOTED rows land inside the window and the EVENT_ROLLED_BACK row does not, though all three go through the same log_event on the same connection microseconds apart. Rules out clock skew (the promotions counted), a category-constant mismatch (all three literals verified), and migrations 014-016 (they mention events only in comments). rollback_strategy's log_event sits inside 'with conn.transaction()' after two _swap calls, and T-06-19 makes rowcount!=1 raise BEFORE the log, so a silently-failed swap should have propagated an exception rather than an assertion failure. IT PASSED in the 2026-09-07 verification (chunk r-z, 1057 passed), so it appeared between then and now. REQ-023's rollback health metric is what is under test. [CORRECTED ON CLOSE 2026-09-08 -- TWO CLAIMS IN THIS DESCRIPTION ARE WRONG; read the reason column before trusting any of it. Text preserved verbatim as the historical record of what was believed at 08:03.]",
    "status": "fixed",
    "reason": "RESOLVED -- FIXED 2026-09-08. Full evidence trail: .planning/debug/resolved/rollback-rate-reads-zero.md. THIS ENTRY'S DESCRIPTION IS MATERIALLY WRONG IN TWO WAYS, and the corrections are worth more than the close itself. (a) It frames the symptom as 'the EVENT_ROLLED_BACK row falls outside the window'. That was an INTERPRETATION, never an observation, and it names an ARTIFACT rather than a cause -- a row landing outside the window is what one-sided truncation DOES, not why it happened. Reframe as: the rollback was never COUNTED. (b) It 'rules out clock skew (the promotions counted)' on INVERTED logic. Skew at the UPPER bound is EXPECTED to spare the early rows and cut only the newest, so 'the two promotions counted correctly' is a PREDICTION of upper-bound skew, not a refutation of it. That inversion is what sent the investigation into an 8-commit bisect with no answer in it. ACTUAL ROOT CAUSE, AND-gated -- both conditions required, neither sufficient alone: (1) LATENT CODE DEFECT [VERIFIED] -- rollback_rate's DEFAULT upper bound was taken from the CLIENT wall clock ('until = until or dt.datetime.now(dt.timezone.utc)') while events.ts is stamped by the SERVER ('TIMESTAMPTZ NOT NULL DEFAULT now()'); present since the function was written. (2) ENVIRONMENT CHANGE [VERIFIED, measured] -- the operator's machine clock drifted ~0.39s BEHIND the Supabase server (+0.386831 / +0.387752 / +0.388119 s across three samples, against an RTT of only 0.066 s), so every event written within ~0.39s of the call was stamped ABOVE the client-sourced bound and dropped out of 'ts < until'. The truncation is ONE-SIDED: it removes the NEWEST rows and leaves older ones, so the result stays plausible. In the failing test the rollback was the last of three writes, so it alone was cut. NO COMMIT IN THE 8-COMMIT SUSPECT RANGE IS IMPLICATED. strategy/promotion.py was NOT TOUCHED by any of them, and neither was tests/test_strategy_promotion.py or db/client.py (verified by 'git log --stat 012e35f^..HEAD'). The 'which commit broke it' framing had no answer because the code never changed -- the environment did. FIX: rollback_rate takes its default 'until' from 'SELECT clock_timestamp()' on the connection already in hand, guarded by 'if until is None'; caller-supplied bounds untouched. clock_timestamp() rather than now() because now() is transaction-START time, which would re-introduce the same truncation for any caller wrapping the read in conn.transaction(). This makes the function do what its only production caller, learning_stage._rollback_health, ALREADY documents it as doing and already reports to output_json as true. NOT a skipped test and never was -- the 'skipped-test' kind above is also inaccurate. The test encoded correct behaviour throughout and its original assertion is intact (63 insertions, 0 deletions). RECURRENCE GUARD: tests/test_strategy_promotion.py::test_the_default_window_closes_on_the_database_clock -- stops the client clock dead and asserts 'window_end > max(events.ts)'. Drift-INDEPENDENT, which the original test was not: the original was an ambient detector and was GREEN on 2026-09-07 with the defect fully present. VERIFIED: 40 passed in test_strategy_promotion.py; 113 passed with test_learning_cycle.py (the production caller) included; revert-check turns BOTH tests red with the fix removed. STILL OPEN, EXPLICITLY NOT CLOSED BY THIS ENTRY: (i) the ~0.39s machine clock drift itself [VERIFIED, measured] is unaddressed and is a system-wide hazard on an unattended box -- 'w32tm /resync' -- an OPERATOR RECOMMENDATION, an operations item rather than a code one; (ii) learning_stage._now() and learning.step_change._utcnow() feed client-clock values into comparisons against server-stamped columns -- recorded as INFERENCE ONLY, UNMEASURED, NOT a claimed defect, harmless at REQ-004's day-scale windows, swept separately.",
    "recorded_at": "2026-09-08T08:03:44.954Z",
    "resolved_at": "2026-09-08T09:41:28.713Z"
  },
  {
    "id": 43,
    "kind": "stub",
    "phase": "07",
    "file": "worker_scraper/browser.py",
    "line": null,
    "description": "CHALLENGE_MARKERS is [ASSUMED], never measured: no live block page has ever been captured (no residential proxy, REQ-013). A false negative is SILENT -- if the real interstitial says something not in the list, the block-rate counter reads zero and health reports green while the scraper is fully blocked. The 403/429 half is unaffected on the camoufox path and absent on nodriver, which surfaces no HTTP status at all.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T14:27:32.973Z",
    "resolved_at": null
  },
  {
    "id": 44,
    "kind": "unmet-truth",
    "phase": "07",
    "file": "tests/test_permission_discipline.py",
    "line": null,
    "description": "The dashboard package is not in PRODUCTION_PACKAGES, so the REQ-003 engagement scan, the REQ-010 permission-mode scan and the SQL-composition scan do not reach dashboard/ at all. Introduced by 07-01 (79fd088); found by 07-05 while regression-testing, NOT caused by it. Second, related failure on the same branch: publish/orchestrator.py now contains a forbidden 'auto' permission-mode literal, introduced by 07-02 (ca2cdfe).",
    "status": "fixed",
    "reason": "RESOLVED 2026-09-08 by 07-06; both halves closed. (a) 'dashboard' added to PRODUCTION_PACKAGES, so the REQ-003 engagement scan, the REQ-010 permission-mode scan and the SQL-composition scan now reach the one package in this tree that takes NETWORK INPUT and drives it into `publications`. Adding the string was NOT treated as sufficient: the five dashboard modules are named individually in test_the_production_scan_covers_the_modules_it_claims_to, so the fix proves rglob REACHED them rather than proving a string is in a tuple. (b) publish/orchestrator.py's DECIDED_VIA 'auto' is exempted through the file's own designed NON_PERMISSION_LITERALS mechanism -- not by narrowing the scan, and not by string-concatenating the literal in production code to dodge it. TWO independent grounds, both read from disk: the pre-existing test_an_exempted_file_has_no_permission_machinery_at_all proves there is no permission machinery in the file for the literal to reach, and a NEW test_the_decided_via_exemption_matches_the_schema parses the `decided_via` CHECK out of db/migrations/002_full_schema.sql and asserts DECIDED_VIA equals that vocabulary, behind a non-vacuity floor (len >= 3) so a regex matching an empty group could not make the comparison pass against nothing. The second ground exists because the first alone would keep standing the day somebody adds an unrelated 'auto' to a file that still happens to have no permission machinery -- an exemption that has quietly widened from one literal's MEANING to one file's NAME. VERIFIED: tests/test_permission_discipline.py 56 passed, up from 53 passed / 2 failed (+1 new test, +2 fixed), collection count read rather than assumed. SIDE EFFECT WORTH NAMING: adding `dashboard` to the scan turned nothing else red, which is a weaker result than it looks -- the package was three commits old. The value is prospective.",
    "recorded_at": "2026-09-08T14:27:41.903Z",
    "resolved_at": "2026-09-08T15:24:30.983Z"
  },
  {
    "id": 45,
    "kind": "unmet-truth",
    "phase": "07",
    "file": "ops/submit.py",
    "line": null,
    "description": "An 'unattended' channel never publishes: _approval_states filters it out of the queue and nothing auto-finalizes it. Fail-closed (nothing publishes without asking) but REQ-028's promotion has no functional effect yet. 07-02's must_haves names gated_and_auto_channels for this; no 07-02 task specifies it. 07-06 owns the composed page.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T14:35:26.457Z",
    "resolved_at": null
  },
  {
    "id": 46,
    "kind": "deviation",
    "phase": "07",
    "file": "ops/graduation.py",
    "line": null,
    "description": "review_channel (promote-if-earned) has no scheduled caller. Harmless today because all three autonomy_graduation thresholds ship null, so a sweep would only refuse on a cadence -- but nothing automatically promotes a channel that has earned it. Wiring is a one-line trigger registration the day an operator sets the bar.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T14:35:42.976Z",
    "resolved_at": null
  },
  {
    "id": 47,
    "kind": "deviation",
    "phase": "07",
    "file": "dashboard/routes/health.py",
    "line": null,
    "description": "07-UI-SPEC's Health-overflow rule is UNRESOLVED in the spec and 07-06 picked a default rather than inventing evidence: FINDING_DISPLAY_LIMIT = 10, the spec's own suggested number, with the standalone /health page rendering all findings uncapped so the composed page's 'Show all N' link tells the truth. ASSUMPTION, not measurement -- this phase has never run with more than a handful of concurrent findings, so there is no volume to design against. Defensible only because Critical sorts first, which makes the collapsed tail the LEAST severe findings by construction; if that sort is ever removed the cap starts hiding Criticals behind a link. The first real incident producing >10 concurrent findings is the observation that settles the number.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T15:25:27.992Z",
    "resolved_at": null
  },
  {
    "id": 48,
    "kind": "stub",
    "phase": "07",
    "file": "dashboard/static/icons.svg",
    "line": null,
    "description": "Icons are referenced as EXTERNAL sprite fragments per 07-UI-SPEC's literal instruction. KNOWN CAVEAT, unmeasured on the operator's actual device: currentColor inside an externally-referenced sprite does not inherit the referencing document's colour in every browser, so severity glyphs may render monochrome -- most plausibly on iOS Safari, the operator's primary surface. Degrades SAFELY because colour is the redundant channel and never the carrying one: the tier's word is printed beside every glyph and Critical sorts to the top, so no information is lost. Inlining the sprite would fix it and was REJECTED: injecting raw SVG into base.html needs a safe filter, which the autoescape scan forbids on the page that renders model-written captions. A monochrome icon is a far smaller cost than an escaping bypass. Settles the moment anyone opens the dashboard on the phone.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T15:25:46.273Z",
    "resolved_at": null
  },
  {
    "id": 49,
    "kind": "unmet-truth",
    "phase": "07",
    "file": "dashboard/routes/backups.py",
    "line": null,
    "description": "POST /backups/verify runs a FULL restore synchronously inside the request. It is correct, guarded and non-destructive (07-04's scratch-target refusal runs before any SQL and the schema is dropped in a finally on every path), but it blocks a uvicorn worker for minutes and there is no cancel. Acceptable today: the dashboard is single-operator over Tailscale and the button's own copy says it takes a few minutes. Becomes a real problem the first time the operator taps it twice, or taps it and then loads another page. A background job with a polled status fragment is the fix; not built here because it needs a job table and a lifecycle nothing else in this phase has.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T15:25:55.831Z",
    "resolved_at": null
  },
  {
    "id": 50,
    "kind": "unmet-truth",
    "phase": "07",
    "file": "tests/conftest.py",
    "line": null,
    "description": "The full pytest suite does NOT run in the 14 minutes the executor briefing claims. Measured 2026-09-08 by 07-06: ~9 percent complete after 70 minutes on this machine, projecting to roughly thirteen hours. Every test green up to that point (all dots, no failures) so this is a SPEED finding, not a correctness one. Plausible causes, none isolated: nearly every test round-trips to Supabase over the network, the suite serialises on a shared advisory DB lock, and the orchestrator service is running concurrently on the same box. The consequence is what matters -- any plan that budgets 14 minutes for a full regression will either block or quietly skip it, and 'the full suite was green' becomes a claim nobody can afford to make. Needs either a measurement to correct the briefing or a fast lane that excludes the network-bound tests.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T15:33:26.873Z",
    "resolved_at": null
  },
  {
    "id": 51,
    "kind": "unmet-truth",
    "phase": "08",
    "file": "ops/reporting.py",
    "line": 173,
    "description": "PRE-EXISTING, not introduced by 08-02: tests/test_scorecard_writer.py::test_only_one_production_module_writes_the_guarded_tables is RED on ops/reporting.py. Its module-level _SPEND_SQL constant contains 'LEFT JOIN post_scores ps' (line 110) and three conn.execute(NAME, ...) call sites (173, 202, 251) pass a Name rather than a literal, which is exactly Rule D -- composed SQL in a module that mentions a guarded table. Landed with 07-06 (f6506c8) when ops/ gained the spend report; ops/ is unmodified at HEAD (git diff HEAD -- ops/ is empty), so the red predates this plan and 08-02 changed nothing in it. REQ-007's clause-1 scan is therefore currently failing project-wide and cannot be cited as green by any phase until ops/reporting.py either inlines those literals or is given a deliberate, argued exemption.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T17:46:01.813Z",
    "resolved_at": null
  },
  {
    "id": 52,
    "kind": "stub",
    "phase": "08",
    "file": "generation/pipeline.py",
    "line": null,
    "description": "08-01: generate_variant's sandbox panel defaults to EMPTY, so the wired sandbox call writes NO verdict for any real production run today. The wiring, migration, verdict row and both containment scans are proven; what is missing is the panel itself, which is Plan 08-03's deliverable (D-62's 15-20 personas from aggregate fixture data). Until 08-03 lands, criterion 3's calibration record accumulates nothing in production. Deliberate and documented at the call site -- the alternative (a real default panel with no injected classifier) would have made a live SDK call inside the test suite, and routing the shared QA classifier in would have turned five existing pipeline test modules red.",
    "status": "fixed",
    "reason": "",
    "recorded_at": "2026-09-08T17:53:34.579Z",
    "resolved_at": "2026-09-08T19:34:26.480Z"
  },
  {
    "id": 53,
    "kind": "stub",
    "phase": "08",
    "file": "sandbox/gates.py",
    "line": null,
    "description": "08-05: default_panel() builds production's 15-persona panel from sandbox.personas.fixture_cohort() -- a CONSTRUCTED cohort from no data. The panel is real in SHAPE (D-62's 15-20, floor-gated, deterministic) and synthetic in ORIGIN. Every verdict it produces is stamped provenance='sandbox' and predictive validity remains UNKNOWN (criterion 5), so nothing is mislabelled -- but no claim about any real audience may be read off it. Real aggregate evidence must arrive through the identity-isolated research/ worker per REQ-013; 08-CONTEXT forbids a live scrape in this phase. Intentional and named at the function.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T19:34:36.037Z",
    "resolved_at": null
  },
  {
    "id": 54,
    "kind": "unrun-verify",
    "phase": "08",
    "file": "tests/test_sandbox_cost_ledger.py",
    "line": null,
    "description": "08-05: the live per-post cost measurement SKIPPED, so 08-RESEARCH.md Assumption A1 keeps its [ASSUMED] tag ($0.0020/call x 15 = $0.030/post, an extrapolation). Two measured reasons: no ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN in this environment, and a credential-less run_structured_call was observed HANGING (not failing) twice in this session until killed -- hence the test is opt-in via SANDBOX_COST_MEASUREMENT and marked slow rather than credential-detected. The reconciliation MECHANISM is built and proven (reserve-then-reconcile from ResultMessage.total_cost_usd); what is outstanding is one operator run. Retirement procedure in 08-MEASURED-COSTS.md.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T19:34:40.914Z",
    "resolved_at": null
  },
  {
    "id": 55,
    "kind": "deviation",
    "phase": "08",
    "file": "generation/pipeline.py",
    "line": null,
    "description": "08-05: sandbox_personas and sandbox_classifier were in NEITHER pipeline.UNPERSISTED_PARAMS nor the real _variant_context(...) call at pipeline.py:673, and test_the_replay_record_covers_every_content_parameter_of_generate_variant could not see it -- _variant_context echoes whatever keys it is handed, so recorded == content_params holds by construction and the test never touches the real call site. Both names are now in UNPERSISTED_PARAMS (correct: they are injection seams, and a Callable cannot be serialised), but the COVERAGE TEST ITSELF remains structurally vacuous for any parameter dropped at the real call site. Not fixed here: tests/test_generation_stage.py is outside this plan's scope and the fix is a redesign of that check, not an edit.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T19:34:49.667Z",
    "resolved_at": null
  },
  {
    "id": 56,
    "kind": "fixme",
    "phase": "08",
    "file": "tests/fixtures/generation/poll_text2image_soul_v2_queued.json",
    "line": null,
    "description": "The generation tests REWRITE their own Higgsfield poll fixtures when run. Observed 2026-09-08: after Phase 8's suite runs, poll_text2image_soul_v2_queued.json and _in_progress.json came back dirty with a fresh created_at (2026-09-08T17:38:33), a fresh job id and a fresh seed -- a re-record, not an edit, and claimed by no plan's SUMMARY. Reverted by the orchestrator rather than committed. WHY IT MATTERS: a test that mutates its own fixture can silently change what it asserts. Commit the regenerated file once and the test is thereafter pinned to a different id/seed than the one it was written against, with no diff review because nobody expected the fixture to move. This is the same family as the seven checks this project closed that passed while examining nothing -- the assertion still runs, it just stops testing what it was built to test. NOT investigated: which test writes them, and whether the write is a deliberate record-mode or an accident. Neither is known.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T19:43:52.683Z",
    "resolved_at": null
  },
  {
    "id": 57,
    "kind": "unmet-truth",
    "phase": "08",
    "file": "tests/test_scorecard_writer.py",
    "line": null,
    "description": "REQ-007's containment scan stops SQL, not a Python call -- and Phases 5, 6, 7 and 8 have each claimed more than it delivers. Found 2026-09-08 by Phase 8's code review as CR-01 against the COPY, then confirmed by direct reading against the ORIGINAL. The scan recognises raw SQL string literals plus one named function (activate_strategy). It has NO rule for a plain Python call to a guarded table's own legitimate writer: write_post_score, write_scorecard, write_playbook_entry, update_posterior, seed_prior. None of those identifiers contains the plural table name as a substring, so even Rule D's coarse any(table in source) trigger stays silent. CONSEQUENCE: 'from learning.scorecards import write_post_score' in any module outside the chokepoint passes the scan. Nothing exploits it today -- no such import exists anywhere -- so this is a narrowed GUARANTEE, not a live breach. But every phase citing REQ-007 containment as proven has claimed more than the evidence supports. Phase 8's own copy was FIXED in dc98d65 with name-based rules plus a planted-probe floor observed RED; the ORIGINAL is deliberately untouched because it spans four phases and needs its own decision rather than a drive-by change during a Phase 8 repair. THE GENERAL LESSON, which is why this entry is worth reading later: copying a proven control faithfully copies its blind spots faithfully too. This project spent an entire phase verifying that its scans assert over non-empty collections, and the floors were real and checked twice. Nobody checked what the scan was looking FOR. A floor proves a check can fail; it says nothing about whether the check is looking in the right place.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-08T20:22:00.747Z",
    "resolved_at": null
  },
  {
    "id": 58,
    "kind": "unmet-truth",
    "phase": "09",
    "file": "tests/fixtures/generation/poll_text2image_soul_v2_queued.json",
    "line": null,
    "description": "CAPTURED-LIVE FIXTURES WERE REWRITTEN WITH SYNTHETIC VALUES BY A TEST RUN, WRITER NOT IDENTIFIED. Observed 2026-09-10 during a full-suite run (pytest tests/ -q) that was killed at 74 minutes. Four committed files came back modified: tests/fixtures/generation/poll_text2image_soul_v2_{queued,in_progress}.json and tests/fixtures/research/creative_center/hashtag_list_{30d,90d}_us.json. The generation diffs replaced created_at 2026-09-03T11:31:34Z with 2026-09-10T08:22:32Z, the job id a9cfc923-... with a fresh UUID, and seed 673551 with 159298 -- fresh synthetic values, not a reformat. WHY THIS MATTERS MORE THAN A DIRTY TREE: tests/fixtures/generation/README.md states that every file in that directory is verbatim hf.exe --json stdout captured on 2026-09-03 against the live Studio account, and that NOTHING there was written from documentation, from a schema, or from memory. It cites WINDOWS #4 -- the last time this project shipped a fake whose shape was invented, which cost a live incident -- as the reason. connectors/fakes/fake_higgsfield.py is copied field-for-field from these files and plan 03-02 carries a structural test that fails on any key absent from them. A run that overwrites them silently converts OBSERVED evidence into FABRICATED evidence while every document above it still claims the files are captures. If it happens immediately before a commit that sweeps the tree, the README's central claim becomes false and nothing reports it. REVERTED with git checkout on 2026-09-10; no fabricated envelope was committed. NOT REPRODUCED and the writer is NOT identified: no Python in the tree writes into tests/fixtures/ (grep for write_text/json.dump/open() against any fixtures path finds nothing), and targeted re-runs of tests/test_higgsfield_cli.py (22 passed) and of test_strategy_cycle/test_generation_tracer/test_generation_cost_ledger/test_trend_velocity left the fixtures clean -- though that second run itself timed out at 10 minutes and may not have reached the writer. WHAT TO DO NEXT, and it is cheap: make the claim enforceable rather than documentary -- a test that asserts these files are byte-identical to their committed blobs (git hash-object against ls-tree) would name the offender the moment it runs, instead of leaving the evidence to be noticed in a git status by whoever happens to look.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-10T09:46:41.583Z",
    "resolved_at": null
  },
  {
    "id": 59,
    "kind": "unmet-truth",
    "phase": "03",
    "file": "config/assets/ginrummysuper.yaml",
    "line": null,
    "description": "NORTH-STAR METRIC HAS NO DATA PATH: the Singular bio link has attributed ZERO installs in 180 days. Measured 2026-09-10 against the live account via the Singular MCP connector, in two reports. (1) 90d by source x creative_id: Organic = 7,565 installs with Creative ID = N/A; every populated creative_id belongs to a paid network (JOYWE, 4 creatives, 351/306/29/7); total tracker clicks in the window = 3. (2) 180d, every distinct source with tracker source/campaign/creative: EVERY attributed row is paid Facebook (FB_US_Purchase_IOS_ROAS, FB_CANADA_VOLUME_AND_45+Women only_CPA, etc.) carrying Meta ad IDs 120...473 in tracker_creative_id; 2,363 tracker installs, 1,424 tracker clicks, and NOT ONE ROW corresponding to gin.sng.link/D2ghj/1517/2ixb. THE HALF THAT IS CONFIRMED: creative_id and tracker_creative_id ARE supported groupable dimensions on this account, so the mechanism attribution.per_post_param was built against is real -- that part of the [M] upgrades to [V]. THE HALF THAT IS REFUTED, and it is the load-bearing half: creative_id is populated by ad NETWORKS pushing creative metadata, not by a pcrid on a link, and Singular's Organic bucket is the UNATTRIBUTED bucket -- people who reached the store with no touchpoint Singular saw -- NOT our social traffic. A working bio link would appear as its own tracker source; none exists in 180 days. CONSEQUENCE: north_star_metric.status SOURCE_IDENTIFIED_NOT_YET_WIRED was optimistic. The source was identified but the link it rests on has never measured an install, so appending a per-post pcrid would decorate a link that attributes nothing and yield an honest zero for every post forever. DANGER IF UNADDRESSED: a metric that always returns zero is indistinguishable from content that never works, and REQ-005/REQ-006 would faithfully accumulate evidence that nothing helps -- the learning loop optimising against a dead sensor. Stage 6 must not score against this until a row is observed. FIVE-MINUTE OPERATOR TEST THAT SETTLES IT: click the bio link on a phone without the app, install, open, then re-run a tracker-source report the next day. Row appears -> the link works and the remaining question is whether the free tier permits per-post parameters. No row -> the link is decorative and the north-star needs a different mechanism first; Play Console utm_campaign and App Store Connect ct are the free store-native candidates, both UNVERIFIED here, both measuring installs rather than clicks. USEFUL ASYMMETRY THIS EXPOSED: paid Facebook attributes at CREATIVE level today, cleanly, with 2,363 installs behind it -- the infrastructure works. What has never been wired is the ORGANIC social path, which is exactly the path this system publishes on.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-10T10:50:15.601Z",
    "resolved_at": null
  },
  {
    "id": 60,
    "kind": "unmet-truth",
    "phase": "05",
    "file": "tests/test_strategy_cycle.py",
    "line": null,
    "description": "SIX TESTS HAVE BEEN RED ON MAIN SINCE 2026-09-08, AND THEY GO RED WHEN THE SYSTEM IS USED CORRECTLY. Confirmed 2026-09-10 to PREDATE that day's lane work: with all lane changes stashed, the same six still fail from the unmodified checkout. They are test_the_calendar_stage_refuses_while_the_exploration_floor_is_null, test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk, test_each_null_keys_getter_refuses_and_names_the_key[competitor_median_min_n | exploration_floor | higgsfield_credit_reserve_floor], and test_a_criterion_gated_on_a_null_key_names_it_and_the_key_is_still_null[1|3]. ROOT CAUSE: every one asserts a DEPLOYMENT STATE -- that a given governance key is still null in config/invariants.yaml -- rather than a code property. exploration_floor (0.15) and higgsfield_credit_reserve_floor (300) were set by the operator on 2026-09-08 and competitor_median_min_n (10) on 2026-09-10, each a deliberate, documented governance decision of exactly the kind invariants.yaml's null-is-fail-closed design exists to invite. The tests therefore fail BECAUSE the operator did the right thing. THIS IS THE THIRD INSTANCE OF ONE PATTERN found on 2026-09-10, the other two fixed the same day: test_the_generation_trigger_is_off_by_default (asserted the live flag was False; the operator turned generation on) and test_the_calendar_stage_refuses_while_the_exploration_floor_is_unset in test_strategy_cascade.py (same key, different file). Both were rewritten to FORCE the state under test rather than inherit it from the live config, keeping the property under test forever and keeping it tested on the occasion that matters -- a fresh install where nobody has decided yet. WHY IT WENT UNNOTICED FOR TWO DAYS, which is the more useful half: the full suite takes 75+ minutes because it is network-bound against Supabase, AND pyproject declares a 'slow' marker with no addopts excluding it, so test_live_one_strategy_cycle_end_to_end and the generation live tracer RUN BY DEFAULT and spend real money on every full-suite run. Nobody runs it. This project's own habit of running the suite in chunks is a direct consequence. THE FIX IS NOT SIMPLY DELETING THE ASSERTIONS: test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk and test_every_cycle_proof_in_this_repository_patches_the_production_refusal encode a genuinely valuable inventory -- which production symbol each null key disables -- and that inventory should survive, re-expressed against a FORCED null rather than an observed one. A test that reddens when an operator sets a governance number trains people to ignore a red suite, and the next real failure arrives inside that noise.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-09-10T13:45:24.585Z",
    "resolved_at": null
  },
  {
    "id": 61,
    "phase": "08",
    "kind": "unmet-truth",
    "file": "generation/pipeline.py",
    "line": null,
    "description": "THE SANDBOX PANEL WAS BLIND TO EVERY VIDEO AND ITS REJECTIONS WERE READ AS JUDGEMENTS. Measured 2026-09-11. `run_sandbox` was handed the assembled mp4; `_panel_inspection_path` passes an undecodable path through by design, so all fifteen personas rejected a file they could not open -- \"I cannot view MP4 video files, so I have no idea what this post is about\". The 15/15 reject at rank 0.11 was reported to the operator as the panel catching a defect the five QA gates had missed, and D-65 (a unanimous reject blocks a video) was built on that reading -- which would have blocked EVERY video forever. FIXED the same day: the panel now judges `qa_gates.video_still(rendered)`, the same reduction four of the five gates already use, and inherits its stated cost of judging one frame of a 15-30s cut. CONSEQUENCE THAT OUTLIVES THE FIX: every sandbox verdict recorded for a video before 2026-09-11 is an artifact rather than a judgement and must not be used as calibration data for REQ-033 criterion 3.",
    "status": "fixed",
    "reason": null,
    "recorded_at": "2026-09-11T09:40:00.000Z",
    "resolved_at": "2026-09-11T09:40:00.000Z"
  },
  {
    "id": 62,
    "phase": "03",
    "kind": "unmet-truth",
    "file": "generation/pipeline.py",
    "line": null,
    "description": "NO PUBLISHABLE VIDEO EXISTS. Three live attempts on 2026-09-11, ~$3 of clips, none published. (1) Every card garbled -- a hand of 'K 2 4 1 6 R' plus a mirrored queen passed all five gates because `garbled_text` read \"lettering\" as captions and logos rather than text printed on objects. (2) Correct cards, refused by the safety gate for `gambling_positioning_violation`: hands dealing on green baize, which the asset record forbids as implying GRS is a casino. Both causes are FIXED upstream -- the vision prompt now names card ranks and signage, and the Art Director is handed the asset's own `must_never_imply` / `may_lean_on` -- but neither fix has been proven by a passing video. DELIBERATELY PAUSED by the operator: stills publish reliably (5 live posts), video does not, and a fourth attempt would spend to confirm rather than to learn. Video stays unproven until stills are running smoothly.",
    "status": "open",
    "reason": null,
    "recorded_at": "2026-09-11T09:40:00.000Z",
    "resolved_at": null
  },
  {
    "id": 63,
    "phase": "08",
    "kind": "unmet-truth",
    "file": "sandbox/gates.py",
    "line": null,
    "description": "A RESUMED STAGE WRITES A SECOND FULL SET OF PERSONA ROWS AND NOTHING PREVENTS IT. Measured 2026-09-11: `content_variant_id` 11 carries 26 `sandbox_verdicts` rows for a fifteen-persona panel, because the stage died mid-panel and the resume re-ran it. `run_sandbox` persists per persona as it goes -- deliberately, so a panel that dies on the eighteenth call does not lose seventeen paid judgements -- and there is no natural key stopping a second set. MITIGATED, NOT FIXED: `ops.reporting.sandbox_advisory_rows` keeps the newest row per (variant, ordinal) and the Advisory page reports `attempts` so the duplication is visible. Any OTHER reader -- including Phase 6's calibration record -- will double-count. The real fix is a unique index on (content_variant_id, persona_ordinal) with an upsert, which is a migration nobody has written.",
    "status": "open",
    "reason": null,
    "recorded_at": "2026-09-11T09:40:00.000Z",
    "resolved_at": null
  }
]
````
