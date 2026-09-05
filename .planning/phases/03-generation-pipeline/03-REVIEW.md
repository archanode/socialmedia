---
phase: 03-generation-pipeline
reviewed: 2026-09-05T07:25:29Z
depth: deep
files_reviewed: 27
files_reviewed_list:
  - config/assets/ginrummysuper.yaml
  - config/invariants.yaml
  - config/settings.py
  - connectors/fakes/fake_higgsfield.py
  - db/migrations/005_attribution_url.sql
  - db/spend_guard.py
  - generation/__init__.py
  - generation/assembly.py
  - generation/attribution.py
  - generation/brand_kit.py
  - generation/briefs.py
  - generation/c2pa_embed.py
  - generation/compliance.py
  - generation/compositing.py
  - generation/copy.py
  - generation/higgsfield_cli.py
  - generation/pipeline.py
  - generation/qa_gates.py
  - generation/voices.py
  - ops/health.py
  - ops/install_ffmpeg.py
  - ops/submit.py
  - orchestrator/agent_stage.py
  - orchestrator/main.py
  - orchestrator/scheduler.py
  - orchestrator/stages/generation_stage.py
  - tests/test_no_text_render_bypass.py
findings:
  critical: 2
  warning: 13
  info: 5
  total: 20
status: remediated
# Was `issues_found` when written 2026-09-05. Both Criticals (CR-01 asset_path
# type mismatch, CR-02 the permanent generation wedge) and WR-01..WR-09, WR-11,
# WR-13 are fixed and committed (8a9a3be..5ca5773, plus the security pass
# c5c3f79..04294a8). Verified in code by 03-VERIFICATION, not off commit
# subjects. STILL OPEN by decision or dependency: WR-10 (temp dirs never swept
# — whoever fixes it must keep the signed artifact alive), WR-12/DV-1
# (health_check outside the credential watch — open by decision, since it
# could then block boot), T-03-24 (re-download verify, needs 03-06 Task 3),
# and IN-01/02/03/05.
---

# Phase 3: Code Review Report

**Reviewed:** 2026-09-05T07:25:29Z
**Depth:** deep (cross-file: generation → publish, generation → state machine, generation → settings)
**Files Reviewed:** 27
**Status:** issues_found

## Summary

The five incident-derived controls the phase claims all hold, and I checked each
against the code rather than the SUMMARY:

- **`call_with_credential_watch`'s `finally` is real** (`higgsfield_cli.py:305-352`).
  It catches `BaseException`, re-raises, takes the after-snapshot in `finally`,
  and chains with `raise torn from raised`. `_log` cannot convert an observation
  into an outage. The MISSING/TORN unification in `_usable` is correct. One call
  site bypasses the wrapper — WR-12, and it is `--version`, not a spending verb.
- **C2PA is the last write on BOTH lanes.** Image: `composite_image` → gates →
  `embed_manifest` → `upload_asset`, and `upload_asset` (`publish/upload.py:236`)
  does `source.read_bytes()` with no re-encode. Video: `assemble` finishes every
  ffmpeg pass, `extract_cover` reads the cut and writes a *separate* file, then
  the same embed. Nothing writes the signed path afterwards. `verify_manifest` is
  weaker than it reads, though — WR-08.
- **REQ-002.** Generation cannot produce a publishable item that evades
  disclosure: `publish/guard.py`'s Facebook caption gate is hardcoded and
  independent of the asset yaml, and `_publishable_variant` refuses an empty
  caption. `c2pa_embed` is explicit that a self-signed `Valid` is not platform
  disclosure and returns `platform_recognised_disclosure: None`. Nothing in the
  phase claims otherwise.
- **REQ-009's live-balance half.** `credit_balance` refuses on every failure path
  and never returns a default, cached value or `None`; `check_credit_floor`'s
  three refusals are all `SpendCapExceeded` subclasses. An unreadable balance
  refuses and is not recorded as a measured zero. Two defects sit *around* it —
  WR-01 and WR-02.
- **REQ-025's two controls are both wired.** The deny-list is word-boundary
  anchored and `test_no_text_render_bypass.py` is a genuine, non-vacuous AST
  tripwire with its own negative battery. It has one hole the tests explicitly
  whitelist — WR-03.

What the review found instead is a **broken seam** and a **stuck loop**, both in
the places the phase touches code it did not write.

`ops/submit.py` and `publish/orchestrator.py` read `content_variants.asset_path`
as a **local file path**; `generate_variant` writes a **public URL** into it. The
only test covering the join injects a recording `upload` stub, so the mismatch is
invisible (CR-01). And the resume loop in `generation_stage.py` handles exactly
one recoverable exception, `GenerationPending`; every other resume-time refusal —
including the `SubmitOutcomeUnknown` the pipeline goes to some trouble to raise —
crashes the stage, and because a failed run is not resumable the next tick builds
a fresh run and crashes at the same variant, forever (CR-02).

Both are the shape CLAUDE.md warns about: not a crash at the moment of the
mistake, but a plausible-looking success that fails later, unattended.

---

## Critical Issues

### CR-01: `content_variants.asset_path` holds a URL on the generation path and a file path on the publish path — every generated post fails to publish

**File:** `generation/pipeline.py:798-821`, `publish/orchestrator.py:886,898-901`, `publish/upload.py:227-229`, `ops/submit.py:822-830`

`generate_variant` uploads the signed bytes and then stores the **returned public
URL** in `asset_path`:

```python
asset_url = do_upload(content_uuid, str(signed))     # pipeline.py:800
...
"UPDATE content_variants SET asset_path = %s, ..."   # pipeline.py:808-811
(asset_url, ...)
```

`submit_variant` → `publish_item` reads that same column and hands it to the
upload seam as a *file* (`publish/orchestrator.py:886,900`):

```python
content_uuid, asset_path = _content_ref(conn, content_item_id)
...
uploaded["url"] = upload(content_uuid, asset_path)
```

and the production seam is `publish.upload.upload_asset`, which does
(`publish/upload.py:227-229`):

```python
source = pathlib.Path(str(file_path))
if not source.is_file():
    raise UploadRefused(f"no such asset file: {source}")
```

**Failure scenario.** The first real generated post: gates pass, the manifest is
embedded, the bytes are in the bucket under `{uuid}-v{variant_id}`. The operator
is paged and approves. `_publish_one_channel` clears the guard, writes an intent
marker, calls `public_url()`, and `upload_asset` raises
`UploadRefused: no such asset file: https:/xxxx.supabase.co/storage/...` — note
the mangled single slash, because `pathlib.Path` normalised it. The channel fails
with `upload failed:`, the marker is cleared, and the operator is told the upload
broke. Nothing about the message points at a URL-vs-path mismatch. Every
generated post fails identically; no hand-written `run_submit` post does, because
`run_submit` writes `file_path` into the same column (`ops/submit.py:596-602`).

**Why no test caught it.** `tests/test_submit_variant.py:54` sets
`ASSET_URL = "https://fake.supabase.invalid/..."` and asserts
`upload.calls == [(result.content_uuid, ASSET_URL)]` (line 191) against a
recording stub. The assertion pins the *stub's* contract, not `upload_asset`'s —
the WINDOWS #4 shape the fake in this very phase was written to avoid.

There is a second, quieter half: generation uploads to key `{uuid}-v{variant_id}`
(`pipeline.py:1005-1021`) and publish uploads to key `{uuid}`
(`publish/upload._object_key`). Even with the type fixed, the same bytes land as
two objects under two keys, and the one the platform fetches is not the one the
manifest was verified against in-process.

**Fix.** Keep `asset_path` a local path, which is the contract both readers other
than `generate_variant` assume, and stop double-uploading. Minimal version:

```python
# generation/pipeline.py — store the signed FILE, publish uploads it under the
# item's own key. Keep the generation-side URL only if something needs it, and
# not in the column publish/orchestrator.py reads as a path.
conn.execute(
    "UPDATE content_variants SET asset_path = %s, ... WHERE id = %s",
    (str(signed), caption, attribution_url, _json(verdicts), selected,
     generation_job_id, variant_id),
)
```

and delete the `do_upload` call from `generate_variant`, or keep it only as an
archival copy whose URL goes in a new column. Then add a test that drives
`submit_variant` with the **real** `upload_asset` against a temp file, so the
seam is exercised rather than stubbed. Whichever direction is chosen, one of the
two readers has to change — the column cannot mean both things.

---

### CR-02: one ambiguous submit wedges the generation stage permanently — every tick recreates the run, crashes at the same variant, and pages

**File:** `orchestrator/stages/generation_stage.py:223-260`, `generation/pipeline.py:411-438,604-618,955-983`, `orchestrator/state_machine.py:62,669-686`

The resume loop catches exactly two things: `LookupError` from `resume_context`
(handled gracefully — dead-lettered, `continue`) and `GenerationPending`.
Everything else propagates:

```python
try:
    result = generate(conn, resume_variant_id=variant_id, wait=False, ...)
except GenerationPending as exc:
    outcome["pending"].append(_pending_record(exc))
    continue
```

Now trace an ordinary `subprocess.TimeoutExpired` on `generate create`:

1. `_submit_and_poll` classifies it as `AMBIGUOUS_FAILURES` and writes
   `generation_jobs.status = 'submitted'` with an `error`, deliberately keeping
   it out of `'failed'` (`pipeline.py:423-428`). Correct.
2. `pending_variants` selects `g.status IN ('submitted','running')`
   (`pipeline.py:978`), so this variant is returned on every subsequent tick.
3. On resume, the row has no `provider_job_id` (the handle was never written),
   so `generate_variant` raises `SubmitOutcomeUnknown` — "this is a
   reconciliation task, not a retry ... do not resubmit" (`pipeline.py:610-618`).
   `SubmitOutcomeUnknown` is a `GenerationFailed`, **not** a `GenerationPending`.
4. It escapes the resume loop, escapes `run_generation_stage`, and
   `state_machine` calls `fail_stage` and pages (`state_machine.py:669-686`).
5. `'failed'` is not in `ACTIVE_RUN_STATUSES` (`state_machine.py:62-68`), so the
   next `trigger_generation_pipeline` tick does not resume the dead run — it
   creates a **new** one, claims a fresh `pending` stage, and dies at step 3
   again.

**Failure scenario.** 02:40, hf.exe hangs on one submit. From then on: a
`dead_letter` row and an operator page every 30 minutes, forever; zero new
generation for that asset, because the resume pass runs *before* the submit pass
and never reaches it; and the sibling variants that genuinely were in flight are
never polled, so bytes already paid for are never collected. Recovery requires
hand-editing `generation_jobs`. The same wedge is reachable from at least three
other resume-time refusals that are all `GenerationFailed`: `_stored_credits`
finding no recorded cost (`pipeline.py:915-919`), `len(existing) > len(prompts)`
(`pipeline.py:560-566`), and a clip that came back genuinely `failed`.

The graceful handling already exists three lines up — the `unresumable` branch
dead-letters the item, marks it, and continues. `SubmitOutcomeUnknown` is
*exactly* the same class of event ("a human must reconcile this one variant") and
gets the opposite treatment.

**Fix.** Treat a per-variant resume refusal as a per-item outcome, like a gate
failure, and take the variant out of the resume set so the loop cannot re-enter
it:

```python
from generation.pipeline import GenerationFailed, SubmitOutcomeUnknown

try:
    result = generate(conn, resume_variant_id=variant_id, wait=False, ...)
except GenerationPending as exc:
    outcome["pending"].append(_pending_record(exc))
    continue
except GenerationFailed as exc:
    # A variant that cannot be resumed is ONE item's problem, not the stage's.
    # It must also stop being returned by pending_variants, or the next tick
    # re-enters it: park the offending job rows.
    conn.execute(
        "UPDATE generation_jobs SET status = 'needs_reconciliation', "
        "error = COALESCE(error, %s) WHERE variant_id = %s "
        "AND status IN ('submitted','running')",
        (f"{type(exc).__name__}: {exc}"[:2000], variant_id),
    )
    outcome["unresumable"].append(
        {"variant_id": variant_id, "why": f"{type(exc).__name__}: {exc}"}
    )
    _dead_letter(conn, stage_id, {
        "error": "generation.unresumable_variant",
        "reason": "reconciliation_required" if isinstance(exc, SubmitOutcomeUnknown)
                  else "resume_failed",
        "variant_id": variant_id,
        "detail": str(exc),
    })
    continue
```

`'needs_reconciliation'` (or any status outside `('submitted','running')`) is
what makes the exclusion structural rather than a flag the next tick can ignore.
Add a test that runs two consecutive ticks over a variant left in the ambiguous
state and asserts the second tick **starts new work** — that is the property
being lost, and it is not asserted anywhere today.

---

## Warnings

### WR-01: `check_credit_floor` re-flattens the `CredentialsTorn` distinction `credit_balance` went out of its way to preserve

**File:** `db/spend_guard.py:245-266`, `generation/higgsfield_cli.py:536-545`

`credit_balance` catches and re-raises `CredentialsTorn` separately, with the
comment "T-03-01 is a page in its own right and must not be flattened into 'the
balance was unreadable' — the two need different responses." One layer up,
`check_credit_floor` does `except Exception` and converts it into
`CreditBalanceUnreadable`, whose message and `reason="credit_balance_unreadable"`
tell the operator to *fix the vendor connection*. The correct instruction for a
torn credential is the opposite: **do not retry**, re-run `higgsfield auth login`
interactively. The pager reads `reason`, so it gives the wrong instruction.

**Fix:** re-raise it before the generic handler, so it reaches the state
machine's `except Exception` path with its own type and message intact:

```python
from generation.higgsfield_cli import CredentialsTorn  # or inject the type

try:
    balance = balance_reader()
except CredentialsTorn:
    # A torn credential is not "the vendor was unreachable". Different page,
    # different instruction, and this module must not merge them.
    raise
except Exception as exc:
    ...
```

If the import direction is unacceptable behind the D-05 chokepoint, add a
`reraise_types: tuple[type[BaseException], ...] = ()` parameter and pass
`(CredentialsTorn,)` from the composition root.

### WR-02: the one production call that reads the credit balance passes no `conn`, so the rotation event it is most likely to trigger is never recorded

**File:** `orchestrator/stages/generation_stage.py:186-195`, `generation/higgsfield_cli.py:509,534-536`

```python
balance = check_credit_floor(
    conn,
    balance_reader=balance_reader if balance_reader is not None else credit_balance,
    ...
)
```

`balance_reader` is invoked as `balance_reader()` (`spend_guard.py:246`), so
`credit_balance` runs with `conn=None`, so
`call_with_credential_watch(..., conn=None)` cannot write
`higgsfield.credential_rotated`. The call it makes is `workspace list` — the
exact command 03-RESEARCH measured **silently rotating the token** `[V,
2026-09-03]`, and it now runs on every generation tick. The credential-watch
machinery is fully built and its most frequent production trigger is
forensically blind. (The `CredentialsTorn` *raise* still works; only the event
log is lost.)

**Fix:**

```python
from functools import partial
...
balance_reader=balance_reader if balance_reader is not None
               else partial(credit_balance, conn=conn),
```

### WR-03: REQ-025's deny-list never sees `**params`, which reach the model as CLI flags unchecked

**File:** `generation/briefs.py:128-153`, `generation/higgsfield_cli.py:596-603`

`build_generation_brief` runs `_refuse_text_render(scene_prompt)` and then does
`return {"job_type": job_type, "prompt": scene_prompt, **params}`. Every param
value is forwarded verbatim to argv by `_param_args`
(`{"aspect_ratio": "1:1"} -> ["--aspect-ratio", "1:1"]`). Nothing inspects them.

`params` is caller-supplied all the way from `ItemBrief.params`
(`generation_stage.py:128`), i.e. from Phase 5's calendar — which is itself
machine-generated. A brief carrying `params={"text": "GIN RUMMY SUPER"}` or a
future model's `--overlay-text` reaches the image model with the deny-list
untouched, and `test_no_text_render_bypass.py:605-614` explicitly asserts the
`**p` passthrough is *not* a violation, so the tripwire will stay green.

The AST tripwire is genuinely good and the vision gate's `garbled_text` is a real
second layer; this is a gap in the choke point that claims to be one.

**Fix:** run the same matcher over every string in `params` at the same choke
point:

```python
_refuse_text_render(scene_prompt)
for key, value in params.items():
    if isinstance(value, str):
        _refuse_text_render(value)
    # A param NAME that asks for text is the other spelling of the same request.
    if _MARKER_RE.search(str(key).replace("_", " ").casefold()):
        raise GenerationBriefRefused(
            f"generation parameter {key!r} asks the model to render text.",
            marker=key,
        )
```

and drop the `**p`-passthrough case from `test_the_dataflow_checker_does_not_cry_wolf`
or replace it with one that has no string params.

### WR-04: the stage discards `include_in_caption` and forces the attribution URL into every caption, including Instagram's

**File:** `orchestrator/stages/generation_stage.py:274-284`, `generation/copy.py:520-527`, `generation/attribution.py:211-231`

```python
attribution_url, _in_caption = attribution.attribution_for_post(
    asset_slug, item["uuid"], platform=brief.platform
)
...
copy_set = write_copy(conn, ..., attribution_url=attribution_url)
```

`_in_caption` is computed and thrown away. In `generate_copy`, an explicit
`attribution_url` **overrides** the per-channel policy — the `if caption_link is
None` branch that would have applied `in_caption` never runs — so
`assemble_caption` appends the link unconditionally.

`attribution.py` states the policy plainly: "Instagram captions do not linkify —
a dead URL there costs characters and reads as a mistake." The code does the
thing its own module says not to. Concretely, the first Instagram post to 1,885
followers carries a raw unclickable
`https://gin.sng.link/...?pcrid=<uuid>` glued on after the disclosure.

**Fix:**

```python
attribution_url, in_caption = attribution.attribution_for_post(...)
copy_set = write_copy(
    conn, ...,
    attribution_url=attribution_url if in_caption else None,
)
# generate_variant still gets the full URL for the column — the row records it
# for every channel; only the CAPTION is per-channel.
```

and pin it with a test asserting the Instagram caption contains no `http`.

### WR-05: `qa_gates` writes the model-call ledger row AFTER the call, contradicting the ordering the rest of the phase enforces

**File:** `generation/qa_gates.py:938-949`

```python
vision, aesthetic = _gate_vision_and_aesthetic(inspect_path, ...)
_record_llm_cost(conn, asset_id, agent_role, llm_cost_usd, "vision_qa")
...
safety = _gate_safety(inspect_path, ...)
_record_llm_cost(conn, asset_id, agent_role, llm_cost_usd, "safety")
```

`pipeline.py`'s docstring point 1, `copy.py:459-468` and `voices.py:264-278` all
write the ledger row **before** the call, for the stated reason that "a call that
crashed still consumed tokens, and a ledger written afterwards misses precisely
those." `run_gates` is the exception, and `_default_classifier` raising —
`StructuredCallFailed`, a budget overrun, a killed process — leaves the tokens
spent and no row. Ironically the docstring at `qa_gates.py:853-858` argues for
the *fixed* figure using exactly this failure mode, then orders the write so the
mode still bites.

**Fix:** move both `_record_llm_cost` calls above their gate calls. The `ref`
already distinguishes them, and a row for a call that produced nothing is the
honest record — that is the whole argument.

### WR-06: `hf.exe` and `ffmpeg` inherit the full parent environment; the project's own allowlist helper is not used

**File:** `generation/higgsfield_cli.py:194-197`, `generation/assembly.py:349-356`
(precedent: `research/worker_launch.py:130-165`, `research/identity.py:204-230`)

```python
def _hf_env() -> dict[str, str]:
    env = os.environ.copy()
    env["USERPROFILE"] = str(OPERATOR_PROFILE)
    return env
```

and `assembly._run` passes no `env=` at all, so ffmpeg gets `os.environ` whole.
The orchestrator process is the one that runs the Agent SDK, so on the production
machine its environment plausibly carries `ANTHROPIC_API_KEY` /
`CLAUDE_CODE_OAUTH_TOKEN`, plus whatever NSSM and the operator's profile
contribute. Both children are third-party binaries — one vendored inside an
`npm` tree that "an npm operation can restructure", by this module's own
docstring.

This is the 04-03 finding one package over, and the fix already exists in the
tree: `build_worker_env` builds from an allowlist ("Never a copy") and
`assert_no_publishing_token_in_env` refuses on credential markers.

**Fix:** construct both environments rather than copying, and assert:

```python
_HF_ENV_ALLOW = ("SystemRoot", "windir", "TEMP", "TMP", "PATHEXT", "COMSPEC")

def _hf_env() -> dict[str, str]:
    env = {k: v for k in _HF_ENV_ALLOW if (v := os.environ.get(k)) is not None}
    env["USERPROFILE"] = str(OPERATOR_PROFILE)   # required: the CLI's cred path
    env["PATH"] = _minimal_path()
    assert_no_publishing_token_in_env(env)
    return env
```

and pass an equivalent `env=` from `assembly._run`. Then extend
`test_no_text_render_bypass.py`'s subprocess scan with a check that no
`subprocess.run` in `generation/` is called without `env=`.

### WR-07: the compliance record is cached for the life of the process, so an operator edit to the binding yaml never takes effect on the unattended service

**File:** `generation/compliance.py:196-197,213-214,281-283`, contradicted by `generation/qa_gates.py:626-633`

`_cache` and `_record_cache` are module dicts, populated on first read and never
invalidated except by an explicit `refresh=True` that no production call site
passes. The Windows service runs indefinitely.

`build_safety_prompt`'s docstring says the opposite: "Editing the yaml changes
what the gate asks on the next call, with no code change and no redeploy." It
does not — it changes what the gate asks after the next service restart. For a
file described as "the compliance record ... the file a lawyer would be shown",
tightening a `never_say` term and having it not take effect is the wrong
direction to be silently wrong in.

**Fix:** key the cache on the file's `st_mtime_ns` and `st_size` so an edit
invalidates it, and correct the docstring:

```python
def load_asset_record(asset_slug: str, *, refresh: bool = False) -> dict:
    path = ASSETS_DIR / f"{asset_slug}.yaml"
    ...
    stat = path.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _record_cache.get(asset_slug)
    if not refresh and cached is not None and cached[0] == stamp:
        return cached[1]
    ...
    _record_cache[asset_slug] = (stamp, parsed)
```

`load_compliance_rules` and `attribution.load_attribution_config` both go through
this reader, so one change covers all three consumers.

### WR-08: `verify_manifest` proves a manifest is *present*, not that it is *valid* — and `embed_manifest` never reads the state it returns

**File:** `generation/c2pa_embed.py:356-361,364-412`

```python
c2pa.Builder(manifest).sign_file(str(source), str(dest), signer)
verify_manifest(dest)
return dest
```

`verify_manifest` raises `ManifestMissing` only when `c2pa.Reader` itself throws.
It reads `get_validation_state()`, puts the string in the returned dict, and
`embed_manifest` discards the return value. A manifest that reads back
`Invalid` — an expired leaf after `_VALID_DAYS`, a chain/key pair that drifted
apart because of IN-02, a partially-written signature — passes the read-back and
ships. The module docstring's whole `[V]` claim is "the signature verifies
against the certificate chain embedded alongside it", which is precisely the
thing not being asserted.

**Fix:**

```python
state = verify_manifest(dest)["validation_state"]
if "Valid" not in state:      # the binding returns e.g. "ValidationState.Valid"
    raise ManifestMissing(
        f"{dest} carries a manifest whose validation state is {state!r}, not "
        f"Valid. Embedded-but-unverifiable provenance is worse than none: it "
        f"asserts an origin nothing can check."
    )
return dest
```

Add a test that signs with a deliberately mismatched key/chain pair and asserts
the raise, so the check is non-vacuous.

### WR-09: `DEFAULT_KIT_ROOT` is the only relative path in production code, and it fails as a missing-brand-kit error

**File:** `generation/brand_kit.py:79`

```python
DEFAULT_KIT_ROOT = pathlib.Path("config/assets/brand")
```

Every other config path in the tree derives from `settings.REPO_ROOT`
(`config/settings.py:23-25`); a repo-wide grep finds no other relative
`config/...` literal outside `tests/`. This one resolves against the process CWD,
and the service runs as LocalSystem under NSSM.

**Failure scenario.** NSSM's `AppDirectory` is not the repo (or the service is
started from `C:\Windows\System32`). `load_brand_kit` finds nothing and raises
`BrandKitIncomplete(slug, directory, ['body_font','headline_font','logo','palette'])`
— the exact message 03-06-PROGRESS treats as the operator delivery request. The
operator is told their brand kit is missing when it is sitting in the repo, and
the message names a relative directory that does not tell them where the code
looked.

**Fix:**

```python
from config.settings import ASSETS_DIR
DEFAULT_KIT_ROOT = ASSETS_DIR / "brand"
```

and have `BrandKitIncomplete` print `directory.resolve()`.

### WR-10: five temp directories per generated variant, none ever removed

**File:** `generation/pipeline.py:534`, `generation/qa_gates.py:712,736`, `generation/voices.py:295`, `generation/assembly.py:850`

`tempfile.mkdtemp` with no cleanup in all five places. One image variant leaves
the raw download, the composite and the signed JPEG in `genvariant-*` plus a
`qa-inspect-*` directory. One video variant additionally leaves normalized clips,
the concat intermediate, the joined cut, the final cut, the cover and a
`qa-still-*` — comfortably 100–300MB per post. Under LocalSystem these land in
`C:\Windows\Temp`, which nothing on this machine sweeps.

At a daily cadence across several assets this fills the system volume in weeks,
and the first symptom is not "disk full" but an ffmpeg encode failing with a
write error inside a stage that has already spent the clip credits. It is also a
confidentiality wart: unsigned pre-composite renders and refused variants persist
indefinitely.

**Fix:** own the lifetime in `generate_variant`, which is the only function that
knows when the bytes stop being needed:

```python
with contextlib.ExitStack() as stack:
    work = pathlib.Path(work_dir) if work_dir else pathlib.Path(
        stack.enter_context(tempfile.TemporaryDirectory(prefix=f"genvariant-{content_item_id}-"))
    )
    ...
```

`inspection_copy` and `video_still` should take a `work_dir` parameter rather
than minting their own, and `assemble` already accepts one — pass it. Note the
ordering constraint: the signed file must still exist when `do_upload` reads it,
so the cleanup boundary is *after* the upload, not after the embed.

### WR-11: `_existing_jobs` matches `generation_jobs` rows to prompts positionally without filtering by job type, and voiceover rows share the variant

**File:** `generation/pipeline.py:877-902,555-573,601-618`, `generation/voices.py:235-263`

`_existing_jobs` returns *every* row for a variant, ordered by id, and the resume
path zips them against `prompts` by index. `generate_voiceover` inserts a
`generation_jobs` row with `model = 'text2speech_v2'` against the same
`variant_id`.

Today no caller can reach the collision, because `generate_variant` does not call
`generate_voiceover` (the stub 03-06-PROGRESS records). The moment that stub
closes — which is the documented next step — a resume either raises
`"{n} generation_jobs rows but the replayed context has only {m} prompts"` and
wedges the variant (CR-02's loop), or, if the counts happen to line up, silently
maps the TTS job's `provider_job_id` to a video clip and downloads an `.mp3` as
clip 1. The second is the "wrong-but-plausible" shape.

The same aliasing already affects `pending_variants` (`pipeline.py:970-982`): a
voiceover row left `'submitted'` by an ambiguous failure makes the variant look
resumable.

**Fix:** filter the clip lineage explicitly rather than relying on "these are all
the rows there are":

```python
rows = conn.execute(
    "SELECT id, status, request_json FROM generation_jobs "
    "WHERE variant_id = %s AND model = %s ORDER BY id",
    (variant_id, job_type),
).fetchall()
```

or, better, record a `role` key (`"clip"` / `"voiceover"`) in `request_json` at
insert time and filter on that — `model` is already documented as carrying the
job type, and a second video job type would reintroduce the bug.

### WR-12: `health_check` invokes `hf.exe` outside the credential watch

**File:** `generation/higgsfield_cli.py:377-406`

The module docstring's argument is explicit: "the CLI decides on its own when to
refresh ... so the adaptation is a before/after fingerprint of the file around
every invocation, not an intent around the ones we think are risky." `--version`
is the one invocation that does not get one, and it is the one that runs at
startup — the moment a torn credential is cheapest to detect and most useful to
know about.

`--version` is very probably local-only. That is exactly the reasoning the
design refuses everywhere else, and a `workspace list` was also "very probably
read-only" until it was measured rotating the token.

**Fix:**

```python
completed = call_with_credential_watch(
    lambda: subprocess.run([str(HF_EXE), "--version"], capture_output=True,
                           text=True, timeout=30, env=_hf_env(), shell=False),
    context="--version",
)
```

(no `conn` at startup is fine; the raise is the part that matters).

### WR-13: a definitively-failed clip strands its content item in `planned` forever, invisible to both passes

**File:** `generation/pipeline.py:955-983`, `orchestrator/stages/generation_stage.py:449-478`

When a clip comes back with a terminal non-success status, `_submit_and_poll`
writes `generation_jobs.status = 'failed'` and re-raises. The `content_variants`
row exists with `asset_path IS NULL`; `content_items.status` is still `planned`.

From then on the item is in neither pass:

- `pending_variants` requires a job in `('submitted','running')` — the only job
  is `'failed'`, so the variant is not resumed.
- `_claimable_items` has `NOT EXISTS (SELECT 1 FROM content_variants v WHERE
  v.content_item_id = i.id)` — a variant exists, so the item is not restarted.

There is a `dead_letter` row (via the stage crash), but nothing marks the item,
and `outcome["gate_failed"]` / `STATUS_GATE_FAILED` — the mechanism built for
exactly "this item is terminal, do not pick it up again" — is not applied. A
human reading `content_items` sees a post that has been "planned" for three
weeks.

**Fix:** fold this into CR-02's handler — set `content_items.status =
STATUS_GATE_FAILED` (or a distinct `generation_failed`) alongside the dead
letter, so the terminal state is written where the operator queries.

---

## Info

### IN-01: `model_copy` returns a `CopySet` whose caption can exceed its own declared bound

**File:** `generation/copy.py:566`

`caption: str = Field(min_length=10, max_length=1800)`, but `assemble_caption`
appends the disclosure sentence, the attribution URL and up to twelve hashtags,
and `model_copy(update=...)` does not re-validate. The returned object can carry
a ~2000-character caption while claiming a 1800 bound, and nothing downstream
re-checks. Not a live break (platform limits are higher), but the schema stops
being the contract it is documented as. Use
`CopySet.model_validate({**copy_set.model_dump(), "caption": caption})`, or raise
`max_length` and say why.

### IN-02: losing one of the two signing files silently mints a new signer identity

**File:** `generation/c2pa_embed.py:232-244`

`if key_path.is_file() and chain_path.is_file(): return ...` — otherwise both are
regenerated and the existing key is overwritten. Deleting `signer-chain.pem`
alone therefore breaks the "every asset this system signs traces to one signer
identity" property with no error. Refuse on a partial state instead of
regenerating over it.

### IN-03: `_download` streams an unbounded third-party response to disk with no size cap

**File:** `generation/pipeline.py:244-259`

`result_url` is vendor-controlled and `follow_redirects=True`. There is no
`max_bytes` guard, so a redirected or misbehaving CDN response writes until the
volume fills — compounding WR-10. A running byte count that raises past, say,
`MAX_IMAGE_BYTES * 4` costs three lines and turns a disk-fill into a failed
variant.

### IN-04: two small lint-level defects

**File:** `generation/compliance.py:380`, `generation/pipeline.py:538`

`raise ComplianceRulesUnloadable(f"empty blocked term in the asset record")` —
`f` with no placeholder; the message would be more useful naming the term's
source. And `if hasattr(port, "submit") and isinstance(port, HiggsfieldCLI)` —
the `hasattr` is subsumed by the `isinstance`.

### IN-05: `composite_layout` and the three named layouts are unreachable from the pipeline

**File:** `generation/compositing.py:426-460`

`generate_variant` calls only `composite_image`, so `LAYOUTS` (1:1 / 4:5 / 9:16
at exact pixel sizes) is exercised only by tests. The docstring argues these
matter because "a story is 1080x1920 or it is not a story" and because a platform
resample happens *after* the signature — a real argument that nothing acts on.
Either wire the layout choice into `ItemBrief` or record it as a deliberate stub
in the plan alongside the other three.

---

## Areas checked and found sound

Brief, so the report is not read as silence-equals-approval:

- **`db/spend_guard.py`** — the three-way refusal taxonomy, the `<=` boundary,
  `COALESCE` in SQL over a Python `or 0`, `Decimal` throughout, `spend.reconciled`
  carrying the live balance beside the ledger sum. The AST test forbidding numeric
  literals is a real control.
- **`ops/install_ffmpeg.py`** — checksum fetched before download and fail-closed
  if unreadable, hex-shape validated, extraction by explicit member to a constant
  destination (no zip-slip), hardening *before* the binaries land and fatal if it
  fails, post-extract `-version` verification. The publisher-compromise limit is
  stated rather than implied away.
- **`connectors/fakes/fake_higgsfield.py`** — grounded on captured envelopes,
  preserves the submit/poll asymmetry and the server-rewritten `params`, and
  declines to invent a failure body. `partial_write` returns rather than raises,
  and the adapter's stricter behaviour is pinned by a named test.
- **`ops/submit.py::_publishable_variant`** — the four structural refusals, with
  `all_passed` checked last as the single authority so the enumerations can go
  stale without opening a hole. D-50's lineage check is a real join, not a
  nullability test.
- **`generation/compliance.py`'s matcher** — word-boundary anchors with an
  enumerated inflection allowance and a separator class, and the DENY/REVIEW
  carve-out read from the record's own note rather than invented. REVIEW is
  fail-closed for unattended publishing and logs distinctly.
- **`orchestrator/agent_stage.py::run_structured_call`** — raises on every
  non-answer (`None` result, non-success subtype, empty `structured_output`,
  validation failure). No silent pass is reachable.
- **`generation/assembly.py`** — timeout on every subprocess including probes,
  `shell=False`, absolute paths, refusal on a too-short plan *before* encoding,
  and the cover extracted from the finished cut into a separate file so the signed
  bytes are untouched.

---

_Reviewed: 2026-09-05T07:25:29Z_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
