# Higgsfield CLI response envelopes — observed, not composed

Every JSON file in this directory is **verbatim `hf.exe ... --json` stdout**,
captured on 2026-09-03 against the live Studio account (workspace
`61dac200-…`, Ultra plan) while executing plan 03-01. Nothing here was written
from documentation, from a schema, or from memory.

That matters because plan 03-02 builds `connectors/fakes/fake_higgsfield.py`
against these files and carries a structural test that fails on any key absent
from them. WINDOWS #4 is the ledger entry for the last time this project shipped
a fake whose shape was invented — it cost a live incident. A fake grounded on an
invented envelope tests the invention, not the integration.

| File | Command | What it proves |
|---|---|---|
| `submit_text2image_soul_v2.json` | `generate create text2image_soul_v2 --prompt … --json` | **The submit envelope is a JSON ARRAY OF BARE JOB-ID STRINGS**, not an object |
| `poll_text2image_soul_v2_completed.json` | `generate get <id> --json` | Poll returns a single OBJECT; terminal record shape |
| `poll_text2image_soul_v2_queued.json` | `generate get <id> --json` | The first non-terminal record; `result_url` **null** |
| `poll_text2image_soul_v2_in_progress.json` | `generate get <id> --json` | The second non-terminal record: `result_url` is **null** while `status` is `in_progress` |
| `cost_text2image_soul_v2.json` | `generate cost text2image_soul_v2 --prompt … --json` | The dry-run envelope: one key, `credits` |
| `model_get_text2image_soul_v2.json` | `model get text2image_soul_v2 --json` | Accepted params and their enums |
| `workspace_list.json` | `workspace list --json` | Workspace-selection preamble source; also the live credit balance |

## The three shape facts that would otherwise have been guessed wrong

1. **Submit returns `["<uuid>"]`.** 03-RESEARCH's Pattern 1 example ends
   `return json.loads(result.stdout)  # contains the job id to persist`, which
   reads naturally as a dict you would then index by key. It is not. It is a
   list of strings — the CLI supports batch creation, so even a `batch_size: 1`
   job comes back as a one-element array. Code that did `payload["id"]` would
   raise `TypeError: list indices must be integers`, and code that did
   `payload.get("id")` would raise `AttributeError` on a `str`. Both were live
   possibilities before this was measured.

2. **`generate get` returns an object, not an array.** The two verbs are
   asymmetric. `generate list` returns an array of these same objects.

3. **The echoed `params` are not the submitted params, and the DIMENSIONS are
   not ours to choose.** The request asked for `--quality 1.5k`; the completed
   record reports `"quality": "720p"` alongside `width`/`height` of 1536. A
   later run at the default 2k tier reported `"quality": "1080p"` and
   **2048×2048**. Same job type, same `--aspect-ratio 1:1`, different pixel
   dimensions, and a `quality` string matching neither value sent. The server
   normalizes, substitutes and adds fields (`seed`, `style`, `batch_size`,
   `use_relax`, …).

   This is why `generation/qa_gates.py`'s spec gate checks **aspect ratio plus
   edge bounds** rather than an exact `(width, height)` whitelist. The
   whitelist was written first, exactly as planned, and it rejected the
   pipeline's own correct output on the first live run.

## Observed `status` vocabulary — and why it is deliberately incomplete

`queued`, `in_progress`, `completed`. **`queued` did not appear until the
SECOND live run**, which is the whole argument for the adapter's conservative
reading: anything not in a known-terminal set counts as still-running, and the
loop is bounded by a timeout rather than by faith in a status list. Treating an
unrecognised status as terminal would invent a failure the API never reported.

Failure and cancellation states have **not** been exercised. `failed`,
`canceled` and `cancelled` appear in `TERMINAL_STATUSES` as `[M]` — inferred
from the CLI's help text, never witnessed. Do not build a fake that claims to
know how a failure looks.

## On scrubbing

No credential material appears in these files — the access/refresh tokens live
in `~/.config/higgsfield/credentials.json` and are never printed by any of these
commands. The CloudFront `result_url` values embed a public account path segment
(`user_39uJ…`); they are left verbatim because the fake's URL-shape realism is
the point, and a public CDN URL is not a secret. The `workspace_list.json`
credit balance is a point-in-time reading, not a live value.
