"""
`generate_variant()`: brief -> model -> composite/assemble -> gates -> C2PA -> record.

Two lanes, one sequence
------------------------
`kind="image"` generates one still and composites text onto it.
`kind="video"` generates one clip PER SHOT, assembles them into a 15-30s cut
with the hook first and captions burned in, and hands that cut to the same tail.

The lanes diverge for exactly one step -- `compositing.composite_image` versus
`assembly.assemble` -- and share everything before and after it: the REQ-025
brief gate, the REQ-009 ledger-before-the-call ordering, the ambiguous-failure
handling, the five gates, the C2PA embed and the row updates. That
is deliberate. A second pipeline for video would be a second place for the
ordering rules below to be got wrong, and the rules are the product.

This function is mostly ORDER, and the order is the product. Each step is small
and lives in its own module; what cannot live anywhere else is the sequence, and
three points in it are contractual rather than stylistic:

  1. The ledger row is written BEFORE the platform call, not after (REQ-009).
     After-the-fact accounting misses precisely the calls that crashed, and a
     crashed call still spent the credits. `tests/test_generation_cost_ledger.py`
     asserts the ORDERING, not just the row's existence.

  2. `check_spend_cap` runs before any subprocess. Fail-closed: an unconfigured
     cap refuses, an over-cap ledger refuses, and neither refusal is catchable
     into a "well, proceed anyway" branch here.

  3. An AMBIGUOUS submit failure is never recorded as a definite one. A timed
     out or reset call may have created the job and spent the credits, and
     `partial_write` -- an accepted-looking response with no id in it -- means
     the platform may hold a job whose handle never reached us. Those leave
     `generation_jobs` at 'submitted' WITH an error, which reads as "we told
     them, we do not know what happened"; only a failure the platform actually
     answered gets 'failed'. Recording an unknown outcome as a known one is the
     same defect REQ-001's outbox exists to prevent, one boundary over.

  4. `embed_manifest` is the LAST write to the bytes, and the path it produces
     is what goes into `content_variants.asset_path`. Nothing touches the file
     after it -- 03-TOOLING-PROBE.md §4 measured that a Pillow re-encode after
     signing leaves `ManifestNotFound`, so a reordering here silently publishes
     unprovenanced bytes while every function still returns success.

     The video lane inherits this rule UNCHANGED, and it had to be re-measured
     before that could be said: sign an assembled mp4, re-encode it with ffmpeg,
     read it back -> `ManifestNotFound: no JUMBF data found` (2026-09-03, this
     machine, `test_qa_gates_spec.py::test_sign_then_reencode_destroys_the_manifest`).
     So `assembly.assemble` -- which runs several ffmpeg encodes -- must finish
     entirely before `embed_manifest`, and nothing may re-encode afterwards. The
     temptation is more real on this lane than on the image one: a "quick"
     faststart remux or a bitrate trim after signing looks harmless and
     silently strips the manifest.

Injectable seams, production defaults
--------------------------------------
`port` and `classifier` default to the real HiggsfieldCLI and the real Haiku
call. The parameters exist so unit tests can drive the whole sequence without
the CLI or the SDK -- the same `run_submit` precedent Phase 2 established, and
the reason the ordering assertions above can be tested at all.

There is deliberately NO upload seam (CR-01). This function produces a signed
file and records its LOCAL PATH in `content_variants.asset_path`; the bytes
reach Supabase from the publish path, after approval, under the item's own
object key. Two reasons, and neither is tidiness: `publish.upload.upload_asset`
refuses anything that is not a file on this machine, so a URL in that column
fails every generated publish; and `publish/upload.public_url_for`'s licence for
D-35's public, permanent URLs is that "refused content never gets one", which an
upload running before the gates' verdict is read cannot honour.

Polling
--------
A bounded sleep loop, deliberately temporary. `generation_jobs` already holds
the job id from the moment of submit, so a crash mid-poll loses the wait and not
the job -- the REQ-014 property is in the ROW, not in this loop. Turning that
into a stage-tick resume is 03-06's work; what matters here is that nothing
calls `generate create --wait`, which would leave nothing to resume from at all.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import pathlib
import shutil
import subprocess
import tempfile
import time
from decimal import Decimal
from typing import Any, Callable, Sequence

import httpx

from config import settings
from db.spend_guard import check_spend_cap
from generation import assembly, c2pa_embed, compositing, gameplay, qa_gates
from generation import gameplay_video
from generation import briefs as briefs_module
from generation.briefs import build_generation_brief
from generation.compositing import BrandKit
from generation.higgsfield_cli import (
    SUCCESS_STATUS,
    TERMINAL_STATUSES,
    HiggsfieldCLI,
    call_with_credential_watch,
    ensure_workspace,
    cost_dry_run,
)
from sandbox.gates import (
    SANDBOX_BLOCK_KEY,
    SANDBOX_KEY,
    blocks_publication,
    default_panel,
    qa_json_entry,
    run_sandbox,
)
from sandbox.personas import PersonaRecord

#: Provider string written to `cost_ledger.provider` and `generation_jobs.provider`.
PROVIDER = "higgsfield"

#: CLAUDE.md's role assignment for generation work.
AGENT_ROLE = "video_producer"

POLL_INTERVAL_S = 6
POLL_TIMEOUT_S = 900


class GenerationFailed(RuntimeError):
    """The job reached a terminal state that was not success, or timed out."""


class UnsupportedFormatRefused(GenerationFailed):
    """
    The item's calendar-assigned format needs an artifact this pipeline cannot
    make yet, so nothing is generated and nothing is spent.

    Today that is `carousel`, exactly. The calendar's vocabulary can assign it
    (a real week did, 2026-09-10), but this function produces ONE still or ONE
    assembled cut per variant -- so a carousel item would come out as a single
    image, publish as a single image, and then be CREDITED as a carousel by
    the learning loop, which reads `content_attributes.format`. That is
    attribute pollution: every posterior touching `format` learns from a post
    that never was what its row says. A loud refusal costs one parked item; a
    silent single-image "carousel" poisons the evidence base the whole system
    optimises against.

    A `GenerationFailed` subclass on purpose: the generation stage's existing
    handler dead-letters it and marks the item terminal, so it surfaces to an
    operator instead of being retried forever. The forward fix is real
    multi-still carousel generation (N stills, one variant, a publish payload
    that carries them all); until that exists, the assignable vocabulary
    should not contain 'carousel' at all.
    """


class SubmitOutcomeUnknown(GenerationFailed):
    """
    `submit` returned without a usable job id -- the port's `partial_write`.

    Its own type because the RECOVERY differs from every other failure here:
    the platform may well have queued and charged for a job whose id we never
    received, so this is a reconciliation task, not a retry. Retrying blindly
    is how one paid-for orphan becomes two.
    """


#: Failures that leave the PLATFORM's state unknown to us.
#:
#: A timed-out or reset submit may have landed. `subprocess.TimeoutExpired` is
#: listed explicitly and is the one that matters in production: it does NOT
#: subclass `TimeoutError` (it inherits `SubprocessError`), so a guard written
#: against `TimeoutError` alone would work against every fake and miss the only
#: timeout hf.exe can actually raise.
AMBIGUOUS_FAILURES = (
    TimeoutError,
    ConnectionResetError,
    subprocess.TimeoutExpired,
    SubmitOutcomeUnknown,
)


class GenerationPending(Exception):
    """
    The job is submitted and still running. NOT a failure, and not a subclass
    of `GenerationFailed` for exactly that reason.

    Raised only under `wait=False` -- the stage-tick mode. A pipeline stage that
    blocked for the full 15 minutes a Kling render can take would hold its
    `pipeline_stages` claim, its heartbeat thread and its connection for the
    whole time, and a process killed anywhere in there would have to redo the
    wait. So the tick returns, and the NEXT tick picks the job up from its
    `generation_jobs` row.

    That row is the durable handle, which is why `provider_job_id` is persisted
    into it in the same statement that records the submit response. Everything
    needed to resume is committed; nothing is remembered in the process.
    """

    def __init__(
        self,
        *,
        variant_id: int,
        generation_job_id: int,
        provider_job_id: str,
        status: Any,
    ) -> None:
        super().__init__(
            f"generation job {provider_job_id} (generation_jobs {generation_job_id}, "
            f"variant {variant_id}) is {status!r}; a later tick resumes it from "
            f"the persisted row. Nothing is lost and nothing is resubmitted."
        )
        self.variant_id = variant_id
        self.generation_job_id = generation_job_id
        self.provider_job_id = provider_job_id
        self.status = status


#: Where the platform's job handle lives inside `generation_jobs.request_json`.
#:
#: A JSONB key rather than a new column, deliberately: `request_json` already
#: carries the `cost` block for the same reason (03-01, so the unratified USD
#: rate stays recomputable), and the resume lookup is by `variant_id`, which is
#: already indexed. What matters is that the handle is COMMITTED before the poll
#: rather than held in a local variable.
PROVIDER_JOB_ID_KEY = "provider_job_id"

#: Where the arguments a later tick must replay live, on the FIRST job row of a
#: variant. Resuming needs more than the job handle -- it needs the headline,
#: the caption, the shot list and the layout the tick that submitted was going
#: to composite with. None of that is in any column, and reconstructing it from
#: a fresh copywriter call would publish different words than the ones the gates
#: judged.
VARIANT_CONTEXT_KEY = "variant_context"

#: `generate_variant` parameters that are SEAMS or infrastructure rather than
#: content: supplied fresh by the caller on every tick, never persisted.
#: `tests/test_generation_stage.py` derives its coverage check from this set, so
#: a new content parameter that nobody persists turns something red instead of
#: silently changing on resume.
UNPERSISTED_PARAMS = frozenset(
    {
        "conn",
        "brand_kit",
        "classifier",
        # The sandbox's two seams, classified with `classifier` for the same
        # reason: they are INJECTION POINTS, not content. Replaying a variant
        # must re-judge it with whatever panel production runs today, never with
        # a panel serialised into a job request months ago -- and a `Callable`
        # cannot be serialised at all. They were in neither list until Plan
        # 08-05; the coverage test could not see the omission because
        # `_variant_context` echoes whatever keys it is handed.
        "sandbox_personas",
        "sandbox_classifier",
        "port",
        "upload",
        "work_dir",
        "poll_timeout_s",
        "poll_interval_s",
        "on_poll_record",
        "resume_variant_id",
        "wait",
        "params",
    }
)


#: Calendar formats `generate_variant` cannot honestly produce. See
#: `UnsupportedFormatRefused` for why refusing beats approximating.
UNSUPPORTED_FORMATS = frozenset({"carousel"})


def _asset_id_for_item(conn: Any, content_item_id: int) -> int:
    row = conn.execute(
        "SELECT asset_id FROM content_items WHERE id = %s", (content_item_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"no content_items row with id {content_item_id}")
    return int(row[0])


def _refuse_unsupported_format(conn: Any, content_item_id: int) -> None:
    """
    Fail loudly, before any spend, on a format this pipeline cannot make.

    Checked HERE, at the choke point, rather than only in the stage that
    usually calls it: `ops/regenerate.py` clones attribute rows verbatim and a
    hand-driven `generate_variant` call skips the stage entirely, so a check
    that lived upstream would guard one door of three. An item with no
    attributes row passes through untouched -- absence is `art_direction`'s
    refusal to make, not this one's.
    """
    row = conn.execute(
        "SELECT format FROM content_attributes WHERE content_item_id = %s",
        (content_item_id,),
    ).fetchone()
    content_format = str(row[0]).strip().lower() if row and row[0] else None
    if content_format in UNSUPPORTED_FORMATS:
        raise UnsupportedFormatRefused(
            f"content item {content_item_id} is formatted {content_format!r}, "
            f"which this pipeline cannot produce: generation makes exactly one "
            f"still (or one assembled cut) per variant, and publishing a "
            f"single image under a {content_format!r} attribute row would "
            f"teach the learning loop about a post that never existed. "
            f"Refusing before any credit is spent. The forward fix is real "
            f"multi-still carousel generation; until then the calendar "
            f"vocabulary should not assign it."
        )


def _refuse_video_without_recording(
    conn: Any, asset_id: int, content_item_id: int
) -> None:
    """
    Fail before any spend when a game asset's video could not show the game.

    An asset with a `gameplay:` block puts phones in its videos, and step 5b
    fills or replaces every phone shot from the approved recording. If the
    recording or its approved window is missing, that repair has nothing to
    work with -- and the alternative is the magenta or invented screen the
    operator ruled out. Refusing now costs nothing; refusing after the render
    would throw away paid credits (operator, 2026-09-29). An asset with no
    gameplay block has no phone rule and passes.
    """
    slug = _asset_slug_for_id(conn, asset_id)
    config = gameplay.gameplay_config(slug)
    if config is None:
        return
    recording = gameplay_video.recording_for(content_item_id, slug)
    if recording is None or config.window_for(recording) is None:
        raise gameplay.GameplayUnavailable(
            f"{slug} declares gameplay but has no readable, approved screen "
            f"recording (gameplay.video with usable_from/usable_to, file present "
            f"under {config.directory / 'video'}). Refusing video item "
            f"{content_item_id} before any credit is spent."
        )


def _asset_slug_for_id(conn: Any, asset_id: int) -> str:
    """
    The slug `qa_gates` needs to load the binding compliance record.

    A lookup rather than a parameter. The caller already passed
    `content_item_id`, from which the asset is derivable, and asking for the
    slug as well would create two sources for one fact -- with the failure mode
    that a caller passes the WRONG slug and the caption gets judged against
    another asset's blocked-term list, which is a compliance control silently
    pointed at the wrong record.
    """
    row = conn.execute("SELECT slug FROM assets WHERE id = %s", (asset_id,)).fetchone()
    if row is None or not row[0]:
        raise LookupError(
            f"assets {asset_id} has no slug. Caption compliance is defined "
            f"entirely by the asset record; there is nothing to fall back on."
        )
    return str(row[0])


def _download(url: str, dest: pathlib.Path) -> pathlib.Path:
    """
    Fetch the generated bytes. `url` is untrusted third-party content.

    Streamed to disk and never `eval`'d, parsed or executed -- it is passed to
    Pillow, which is the one component here with a real decoder attack surface,
    and that is a risk this project accepts by using Pillow at all rather than
    one this function introduces.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", url, timeout=120, follow_redirects=True) as response:
        response.raise_for_status()
        with dest.open("wb") as fh:
            for chunk in response.iter_bytes():
                fh.write(chunk)
    return dest


def _poll_until_done(
    port: Any,
    job_id: str,
    *,
    timeout_s: int = POLL_TIMEOUT_S,
    interval_s: int = POLL_INTERVAL_S,
    on_record: Callable[[dict[str, Any]], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """
    Poll until the record reaches a terminal status. Returns that record.

    Anything NOT in `TERMINAL_STATUSES` counts as still running. That is the
    conservative reading and it is chosen because the failure vocabulary is
    `[M]` -- only `in_progress` and `completed` have ever been observed from
    this CLI. Treating an unrecognised status as terminal would mean inventing
    a failure the API never reported; treating it as running means the worst
    case is a timeout, which is honest about what we know.
    """
    deadline = time.monotonic() + timeout_s
    record: dict[str, Any] = {}
    while time.monotonic() < deadline:
        record = port.poll(job_id)
        if on_record is not None:
            on_record(record)
        if record.get("status") in TERMINAL_STATUSES:
            return record
        sleep(interval_s)
    raise GenerationFailed(
        f"job {job_id} did not reach a terminal status within {timeout_s}s "
        f"(last seen {record.get('status')!r}). The job id is persisted in "
        f"generation_jobs -- it can be polled again, nothing is lost."
    )


def _submit_and_poll(
    conn: Any,
    port: Any,
    brief: dict[str, Any],
    *,
    generation_job_id: int,
    poll_timeout_s: int,
    poll_interval_s: int,
    on_poll_record: Callable[[dict[str, Any]], None] | None,
    job_ids: list[str],
    provider_job_id: str | None = None,
    variant_id: int | None = None,
    wait: bool = True,
) -> str:
    """
    One clip: submit, record the handle, poll to terminal, return the result URL.

    Extracted from `generate_variant` when the video lane arrived, because the
    video lane needs to do this N times and a copy of the ambiguous-failure
    handling would be a second place to get it subtly wrong. The extraction is
    exact -- the image lane runs this with N=1 and reaches the same statements
    in the same order it always did.

    Appends the platform job id to `job_ids` as soon as it is trustworthy, so a
    caller can report which clips were submitted even when a later one fails.

    `provider_job_id` is the RESUME handle: given one, this does not call
    `submit` at all. That is the single line standing between crash-resume and
    double-generation -- a resume that re-submits produces a second paid job
    and a second set of bytes, and every row afterwards looks correct.

    `wait=False` polls ONCE and raises `GenerationPending` if the job has not
    reached a terminal status, so a pipeline stage can end its tick instead of
    holding a claim through a fifteen-minute render.
    """
    try:
        if provider_job_id:
            # No submit. The credits for this job are already spent and its
            # ledger row is already written.
            job_id = str(provider_job_id)
            job_ids.append(job_id)
        else:
            submitted = port.submit(brief)
            # BEFORE anything trusts the id. `str(None)` is the truthy string
            # "None", so the obvious `job_id = str(submitted["job_id"])` marks the
            # job 'running', polls a handle that names nothing, and surfaces the
            # real cause several steps later as an unrelated poll error. That is
            # threat T-01-13 at the generation boundary: `partial_write` raises no
            # exception at all, so "did not throw" is not "succeeded".
            raw_job_id = submitted.get("job_id")
            if not raw_job_id:
                raise SubmitOutcomeUnknown(
                    f"`submit` returned no job id ({submitted!r}). The platform may "
                    f"have accepted and CHARGED for a job whose handle never "
                    f"reached us, so this is a reconciliation task, not a retry -- "
                    f"list the provider's recent jobs before submitting again."
                )
            job_id = str(raw_job_id)
            job_ids.append(job_id)
            # The handle is COMMITTED here, in the same statement as the submit
            # response. Everything after this point is replayable from the row.
            conn.execute(
                "UPDATE generation_jobs SET status = 'running', request_json = "
                "request_json || %s WHERE id = %s",
                (
                    _json(
                        {
                            "submit_response": submitted.get("raw"),
                            PROVIDER_JOB_ID_KEY: job_id,
                        }
                    ),
                    generation_job_id,
                ),
            )

        if wait:
            record = _poll_until_done(
                port,
                job_id,
                timeout_s=poll_timeout_s,
                interval_s=poll_interval_s,
                on_record=on_poll_record,
            )
        else:
            record = port.poll(job_id)
            if on_poll_record is not None:
                on_poll_record(record)
            if record.get("status") not in TERMINAL_STATUSES:
                # Same conservative reading as `_poll_until_done`: anything not
                # in the KNOWN-terminal set is still running. The difference is
                # only who waits -- there, this loop; here, the next tick.
                raise GenerationPending(
                    variant_id=variant_id if variant_id is not None else -1,
                    generation_job_id=generation_job_id,
                    provider_job_id=job_id,
                    status=record.get("status"),
                )
        if record.get("status") != SUCCESS_STATUS:
            raise GenerationFailed(
                f"job {job_id} finished with status {record.get('status')!r}"
            )
        result_url = record.get("result_url")
        if not result_url:
            raise GenerationFailed(
                f"job {job_id} reported {SUCCESS_STATUS!r} with no result_url"
            )
        return str(result_url)
    except GenerationPending:
        # NOT an outcome. The row must stay exactly as the submit left it --
        # 'running', with its handle, claimable by the next tick. Writing
        # `failed` here would be the state machine reporting a crash every time
        # a render took longer than one tick, and writing `error` would put a
        # non-error in the column an operator triages by.
        raise
    except Exception as exc:
        # `failed` is a CLAIM: "this did not happen." For an ambiguous failure
        # we do not know that, and asserting it strands a job nobody will
        # reconcile while the credits are already gone. So an ambiguous outcome
        # stays 'submitted' -- "we told them, we do not know what happened" --
        # and carries `error`, which is what distinguishes it from a row that
        # has not been attempted yet. Same reasoning as REQ-001's outbox: an
        # ambiguous outcome recorded as a definite one IS the bug.
        #
        # `completed_at` is set only for definite failures. A row still awaiting
        # reconciliation is not complete, and stamping it would hide it from
        # exactly the sweep that should pick it up.
        if isinstance(exc, AMBIGUOUS_FAILURES):
            conn.execute(
                "UPDATE generation_jobs SET status = 'submitted', error = %s "
                "WHERE id = %s",
                (f"{type(exc).__name__}: {exc}"[:2000], generation_job_id),
            )
        else:
            conn.execute(
                "UPDATE generation_jobs SET status = 'failed', completed_at = now(), "
                "error = %s WHERE id = %s",
                (f"{type(exc).__name__}: {exc}"[:2000], generation_job_id),
            )
        # The cost_ledger row STAYS. The credits were spent whether or not the
        # bytes arrived, and a ledger that forgets failed attempts is a ledger
        # that lets a retry loop burn a subscription invisibly.
        raise


def generate_variant(
    conn: Any,
    *,
    content_item_id: int,
    job_type: str,
    scene_prompt: str,
    brand_kit: BrandKit,
    headline: str,
    cta: str,
    text_in_image: bool = False,
    text_treatment: str | None = None,
    kind: str = "image",
    clip_prompts: Sequence[str] | None = None,
    hook_clip_index: int = 0,
    caption_lines: Sequence[str] = (),
    audio_source: str = assembly.SILENT,
    audio_path: pathlib.Path | None = None,
    cover_ts: float = 1.0,
    caption: str | None = None,
    platform: str | None = None,
    attribution_url: str | None = None,
    label: str = "v1",
    classifier: Callable[..., Any] | None = None,
    # `None` means THE REAL PANEL (D-62's 15-20 personas), resolved at the call
    # site below. `()` still means "no panel, deliberately" and is what the
    # pipeline tests that are not about the sandbox pass, explicitly.
    #
    # The sentinel exists because the two states have to be distinguishable. A
    # bare `()` default -- what Plans 08-01 and 08-03 shipped -- makes "nobody
    # asked for a panel" and "somebody asked for no panel" the same value, and
    # under that default PRODUCTION WROTE NO VERDICT AT ALL while every test
    # passed.
    sandbox_personas: Sequence[PersonaRecord] | None = None,
    sandbox_classifier: Callable[..., Any] | None = None,
    port: Any = None,
    work_dir: pathlib.Path | None = None,
    poll_timeout_s: int = POLL_TIMEOUT_S,
    poll_interval_s: int = POLL_INTERVAL_S,
    on_poll_record: Callable[[dict[str, Any]], None] | None = None,
    resume_variant_id: int | None = None,
    #: The Art Director says the game is visible on a phone in this scene, so
    #: the screen was rendered as a flat key and a REAL capture goes into it.
    #: Operator ruling 2026-09-20; see `generation/gameplay.py`.
    shows_gameplay: bool = False,
    wait: bool = True,
    **params: Any,
) -> dict[str, Any]:
    """
    Take one brief -- or one shot list -- to a selected `content_variants` row.

    Returns `{"variant_id", "generation_job_id", "generation_job_ids", "job_id",
    "job_ids", "asset_path", "cover_path", "duration_s", "kind",
    "qa_json", "is_selected", "credits", "cost_usd"}`.

    `asset_path` -- the value written to `content_variants.asset_path` -- is a
    LOCAL FILE PATH to the signed artifact, never a URL. This function does not
    upload: the upload step belongs to the publish path (D-34/35/36), which is
    also what keeps refused content from ever acquiring a public URL. See the
    comment at the record step for the full argument and the lifetime
    obligation it creates.

    `kind="video"` requires `clip_prompts`: one prompt per shot, each submitted
    and polled separately, then assembled. `hook_clip_index` names which of them
    opens the cut. `caption_lines` are burned in; with no voiceover their
    windows are distributed evenly across the assembled duration.

    `generation_job_id` is the FIRST job (the hook's) so the single-FK column on
    `content_variants` keeps meaning something on both lanes; the complete set
    is `generation_job_ids` and is queryable as
    `SELECT * FROM generation_jobs WHERE variant_id = ...`.

    Resuming (`resume_variant_id` + `wait=False`)
    ---------------------------------------------
    `resume_variant_id` re-enters an existing variant instead of creating one.
    Every clip that already has a `generation_jobs` row is NOT re-priced, NOT
    re-ledgered and NOT re-submitted -- its handle is read from the row and only
    polled. That is the whole REQ-014 property at this layer: the credits are
    already spent, and a resume that submits again spends them twice while
    every row afterwards still looks correct.

    A resumed row with no persisted handle is a RECONCILIATION task, not a
    retry, and raises `SubmitOutcomeUnknown`. The two ways to reach that state
    -- crashed before the submit, crashed after it with the handle unwritten --
    are indistinguishable from the database, and only one of them is free to
    retry. Asking the vendor is the only thing that can tell them apart, so this
    refuses to guess.

    `wait=False` makes the poll a single non-blocking read: still-running raises
    `GenerationPending` and the caller ends its tick.
    """
    if kind not in ("image", "video"):
        raise ValueError(f"kind must be 'image' or 'video', not {kind!r}")

    # -- 1. REQ-025 on EVERY prompt, before anything else and before any spend
    #
    # One brief per clip, each through the same builder. A shot list is N
    # chances to smuggle a text-render instruction, not one, and building the
    # first through the gate and the rest around it is exactly the bypass
    # `test_no_text_render_bypass.py` exists to make impossible.
    if kind == "video":
        if not clip_prompts:
            raise ValueError(
                "kind='video' requires clip_prompts -- one prompt per shot. A "
                "single generated clip tops out around 5-10s and engagement "
                "peaks at 15-30s [E], so a one-clip video plan cannot reach a "
                "publishable length."
            )
        prompts = list(clip_prompts)
    else:
        prompts = [scene_prompt]

    # D-68. `render_text` reaches the model on the STILL lane only, and only
    # for the first prompt. A video is a sequence of clips whose text belongs to
    # the assembly step's caption windows, not burned into every shot -- and
    # `assembly.py` already owns that.
    render_text = (
        briefs_module.RenderText(
            headline=headline, cta=cta or None, treatment=text_treatment
        )
        if text_in_image and kind != "video"
        else None
    )
    briefs = [
        build_generation_brief(job_type, prompt, render_text=render_text, **params)
        for prompt in prompts
    ]

    asset_id = _asset_id_for_item(conn, content_item_id)
    # Before the workspace, before pricing, before any row: a format this
    # pipeline cannot make is refused while refusing is still free.
    _refuse_unsupported_format(conn, content_item_id)
    if kind == "video":
        # Same reason, same place: a video for a game asset whose recording
        # cannot be read would reach step 5b with nothing to put on its phones.
        # Refused HERE, before a credit is spent, rather than after the render.
        _refuse_video_without_recording(conn, asset_id, content_item_id)
    port = port if port is not None else HiggsfieldCLI(conn=conn)
    work = pathlib.Path(
        work_dir or tempfile.mkdtemp(prefix=f"genvariant-{content_item_id}-")
    )

    # -- 2. Workspace preamble (Pitfall 3): idempotent, no workspace no job --
    if hasattr(port, "submit") and isinstance(port, HiggsfieldCLI):
        ensure_workspace(conn=conn)

    # -- 3. Price it LIVE, then check the breaker, then write the ledger -----
    #
    # ALL clips are priced before ANY row is written. Two reasons, both learned
    # from the image path rather than invented here: the cap must be judged
    # against what the whole variant will cost rather than against its first
    # shot, and a refusal must leave no orphaned `content_variants` row behind.
    # Dry runs create nothing and spend nothing, so pricing N of them up front
    # is free.
    #
    # On a RESUME, the clips that already have a `generation_jobs` row are not
    # priced again: their credits are spent, their ledger rows are written, and
    # the stored figure is the one those rows were computed from. Re-pricing
    # would also be a second subprocess launch per clip for a number already on
    # disk.
    # `model=job_type` is load-bearing, not tidiness (T-03-23). These rows get
    # zipped against `prompts` positionally, and a variant can hold rows this
    # loop did not write -- a `text2speech_v2` voiceover row against the same
    # variant_id. See `_existing_jobs` for the two ways that goes wrong.
    existing = (
        _existing_jobs(conn, resume_variant_id, model=job_type)
        if resume_variant_id is not None
        else []
    )
    if len(existing) > len(prompts):
        raise GenerationFailed(
            f"variant {resume_variant_id} has {len(existing)} generation_jobs "
            f"rows but the replayed context has only {len(prompts)} prompts. "
            f"Resuming would drop a paid-for job; this needs reconciliation, "
            f"not a guess."
        )

    # Priced from `brief["prompt"]` -- the SUBMITTED string -- not from the bare
    # scene prompt. On the D-68 text-in-image path the builder appends the
    # render-text instruction (headline, CTA, treatment) to the scene, and that
    # suffix is part of what the vendor is asked to do. Pricing the shorter
    # string would under-quote exactly the requests that carry the most text,
    # and the ledger row is computed from this figure.
    clip_credits = [
        _stored_credits(existing[index], resume_variant_id)
        if index < len(existing)
        else _price(port, job_type, brief["prompt"], conn=conn, **params)
        for index, brief in enumerate(briefs)
    ]
    credits = sum(clip_credits, Decimal("0"))
    rate = settings.get_higgsfield_credit_usd_rate()
    cap_usd, window_days = settings.get_spend_cap()
    # Raises SpendCapExceeded / SpendCapNotConfigured. Deliberately uncaught:
    # there is no "proceed anyway" branch, which is what fail-closed means.
    # Still checked on a resume: the tail of this function calls the gate models,
    # which spend, so "no new generation" is not "no new spend".
    check_spend_cap(conn, asset_id, cap_usd, window_days)

    # cost_ledger.amount_usd is NUMERIC(10,4); quantize here rather than
    # letting the driver round, so the number in the row is the number this
    # code computed and the test can assert on it exactly.
    cost_usd = (credits * rate).quantize(Decimal("0.0001"))

    if resume_variant_id is not None:
        variant_id = resume_variant_id
    else:
        variant_id = conn.execute(
            "INSERT INTO content_variants (content_item_id, label, qa_json, is_selected) "
            "VALUES (%s, %s, %s, false) RETURNING id",
            (content_item_id, label, "{}"),
        ).fetchone()[0]

    generation_job_ids: list[int] = []
    job_ids: list[str] = []
    downloaded: list[pathlib.Path] = []

    for index, (brief, brief_credits) in enumerate(zip(briefs, clip_credits)):
        row = existing[index] if index < len(existing) else None

        if row is not None:
            # -- resumed clip: no price, no row, no ledger, no submit ---------
            generation_job_id = row["id"]
            generation_job_ids.append(generation_job_id)
            provider_job_id = row[PROVIDER_JOB_ID_KEY]
            if not provider_job_id:
                raise SubmitOutcomeUnknown(
                    f"generation_jobs {generation_job_id} (variant {variant_id}) "
                    f"has status {row['status']!r} and no persisted "
                    f"{PROVIDER_JOB_ID_KEY}. The process died either just before "
                    f"the submit or just after it with the handle unwritten, and "
                    f"the database cannot tell those apart -- only one of them is "
                    f"free to retry. List the provider's recent jobs and "
                    f"reconcile; do not resubmit."
                )
        else:
            provider_job_id = None
            clip_cost = (brief_credits * rate).quantize(Decimal("0.0001"))
            cost_block = {
                "credits": str(brief_credits),
                "rate_used": str(rate),
                "amount_usd": str(clip_cost),
                # The open question, carried in the data rather than only in a
                # comment: whoever ratifies the pricing model in 03-06 can recompute
                # every historical row from `credits` without re-running a
                # generation.
                "rate_ratified": False,
            }
            if kind == "video":
                cost_block["clip_index"] = index

            request = {**brief, "cost": cost_block}
            if index == 0:
                # The replay record, on the first job row of the variant. A
                # later tick needs the headline, caption, shot list and layout
                # this tick was going to composite with -- none of which is in
                # any column, and regenerating it from a fresh copywriter call
                # would publish different words than the ones the gates judged.
                request[VARIANT_CONTEXT_KEY] = _variant_context(
                    content_item_id=content_item_id,
                    job_type=job_type,
                    scene_prompt=scene_prompt,
                    headline=headline,
                    cta=cta,
                    text_in_image=text_in_image,
                    text_treatment=text_treatment,
                    kind=kind,
                    # PERSISTED, and its absence is why seven posts shipped with
                    # a blank phone screen (2026-09-22). Generation is async --
                    # submit, then poll on a later tick -- so EVERY still goes
                    # through resume, and the resume path rebuilds the call from
                    # this record. `shows_gameplay` was not in it, so it
                    # defaulted to False on resume, `place_gameplay` was skipped
                    # and the chroma key shipped unfilled. The tick that
                    # submitted would have composited gameplay and the tick that
                    # finished composited a magenta rectangle, which is exactly
                    # the failure this record's own docstring describes.
                    shows_gameplay=shows_gameplay,
                    clip_prompts=clip_prompts,
                    hook_clip_index=hook_clip_index,
                    caption_lines=caption_lines,
                    audio_source=audio_source,
                    audio_path=audio_path,
                    cover_ts=cover_ts,
                    caption=caption,
                    platform=platform,
                    attribution_url=attribution_url,
                    label=label,
                    params=params,
                )

            generation_job_id = conn.execute(
                "INSERT INTO generation_jobs "
                "(variant_id, provider, model, request_json, status, started_at) "
                "VALUES (%s, %s, %s, %s, 'submitted', now()) RETURNING id",
                (variant_id, PROVIDER, job_type, _json(request)),
            ).fetchone()[0]
            generation_job_ids.append(generation_job_id)

            # BEFORE the platform call. See the module docstring, point 1.
            conn.execute(
                "INSERT INTO cost_ledger "
                "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
                "VALUES (%s, %s, %s, 'generation', %s, %s)",
                (
                    asset_id,
                    AGENT_ROLE,
                    PROVIDER,
                    clip_cost,
                    f"generation_job:{generation_job_id}",
                ),
            )

            if index > 0:
                # Re-checked between clips, not once for the batch. A hard cap that
                # can be overshot by the clip count because the whole shot list was
                # waved through on one check is not a hard cap. The cost of tripping
                # mid-run is a partly-generated variant whose clips are all in
                # `generation_jobs` and all in `cost_ledger` -- recorded, paid for,
                # and reconcilable, which is the honest state.
                check_spend_cap(conn, asset_id, cap_usd, window_days)

        result_url = _submit_and_poll(
            conn,
            port,
            brief,
            generation_job_id=generation_job_id,
            poll_timeout_s=poll_timeout_s,
            poll_interval_s=poll_interval_s,
            on_poll_record=on_poll_record,
            job_ids=job_ids,
            provider_job_id=provider_job_id,
            variant_id=variant_id,
            wait=wait,
        )
        downloaded.append(
            _download(
                str(result_url),
                work / f"raw-{job_ids[-1]}-{index:02d}{_suffix(result_url)}",
            )
        )

    generation_job_id = generation_job_ids[0]
    job_id = job_ids[0]

    # -- 5. Bytes -> composite/assemble --------------------------------------
    cover_path: pathlib.Path | None = None
    duration_s: float | None = None

    # -- 5b. THE REAL GAME ON THE SCREEN, before anything is composited ------
    #
    # Operator ruling, 2026-09-20: a phone in shot shows the actual game, never
    # a screen the model invented. The Art Director declares `shows_gameplay`
    # and renders the screen as a flat magenta key; this is where the real
    # capture is warped into it. See `generation/gameplay.py`.
    #
    # BEFORE the composite, deliberately. The headline, CTA and logo go on TOP
    # of the finished picture, and a screen replaced afterwards would paint over
    # them.
    #
    # VIDEO TOO, since 2026-09-20, when the operator supplied screen
    # recordings. Every frame of a generated clip carries the key, so every
    # frame is solved independently by the same code that solves a still -- the
    # phone moving is not an obstacle, it is re-measured 24 times a second. See
    # `generation/gameplay_video.py`.
    #
    # A clip is placed BEFORE assembly rather than after: the cut burns captions
    # over the finished video, and replacing a screen afterwards would paint
    # over them.
    gameplay_source = downloaded[0] if downloaded else None

    # THE PIXELS DECIDE, NOT ONLY THE FLAG (2026-09-22).
    #
    # `shows_gameplay` and the scene description were coupled only in a sentence
    # of the art-direction charter -- "Set `shows_gameplay: true` AND describe
    # the phone's screen as A FLAT, EVENLY LIT MAGENTA FIELD WITH NOTHING ON
    # IT". The Art Director did the second and not the first across seven
    # consecutive ginrummysuper items. Placement ran on the FLAG, so the key was
    # never filled: item 88 published to Instagram and Facebook as a blank
    # magenta rectangle, and item 91 was a six-shot video in which every shot
    # was one. All of them passed all six gates -- `vision_qa` reports garbled
    # text, artifacts and warped logos, and a flat magenta screen is none of
    # those.
    #
    # `f78441c`/`29b18e0` reconcile the flag against the prompt TEXT and close
    # the observed cases. This closes the CLASS: a paraphrase those phrase lists
    # do not carry still leaves a key in the render, and this looks at the
    # render. It is the same test `place_gameplay` already makes one step later,
    # asked before the lane is chosen instead of after.
    #
    # AND IT REPAIRS RATHER THAN REFUSES, which is the operator's call and the
    # right one: the fix for an unfilled screen is to fill it. The capture, the
    # manifest and the placement are all local -- no model call, no credits --
    # so the repair costs nothing but the seconds it was always supposed to
    # take. A refusal here would throw away a paid render to punish a boolean.
    _keyed_clips = (
        [c for c in downloaded if gameplay_video.clip_has_key_screen(c)]
        if (kind == "video" and not shows_gameplay and downloaded)
        else []
    )
    if not shows_gameplay and downloaded and (
        _keyed_clips
        if kind == "video"
        else gameplay.has_key_screen(downloaded[0])
    ):
        shows_gameplay = True
        _log_event(
            conn,
            "generation.key_screen_detected",
            content_item_id=content_item_id,
            kind=kind,
            keyed_clips=len(_keyed_clips) if kind == "video" else None,
            clip_count=len(downloaded) if kind == "video" else None,
            detail=(
                "the render carries a key-coloured screen but shows_gameplay "
                "was false; placing real gameplay rather than publishing the key"
            ),
        )

    # A PLACEMENT THAT CANNOT HAPPEN IS A REFUSAL, NOT A CRASH (2026-09-23).
    #
    # `place_gameplay` and `place_gameplay_clip` both raise when the render
    # carries no key-coloured screen, or holds the phone the wrong way up, and
    # `place_gameplay`'s docstring has always called those "conditions for
    # re-rolling rather than for publishing what it drew instead". Nothing
    # implemented the re-roll. The exception escaped this function, failed the
    # stage, and wrote a dead letter -- while the provider job stayed `running`,
    # so the NEXT tick resumed the same job, re-downloaded the same completed
    # render, and failed on the same pixels. ginrummysuper item 99 did exactly
    # that every 30 minutes for eight hours: a deterministic failure against a
    # fixed artifact, retried forever, which no retry can ever clear.
    #
    # Recorded as a verdict instead, it becomes an ordinary stochastic refusal
    # and the bounded re-render already built for gate noise handles it -- four
    # attempts on the image lane, two on video, then a terminal `gate_failed`
    # that asks a human. The render is NEVER published unplaced: that is the
    # blank-magenta defect that reached the feed twice on 2026-09-22.
    #
    # The video lane is wrapped too, although it pre-checks each clip with
    # `clip_has_key_screen`. That check samples frames and says nothing about
    # ORIENTATION, so `place_gameplay_clip` can still raise on a clip the
    # pre-check passed -- the same infinite loop, one lane over.
    try:
        if kind == "video" and downloaded:
            # EVERY SHOT OF EVERY GAME VIDEO, REPAIRED RATHER THAN DISCARDED
            # (operator, 2026-09-29). No longer gated on `shows_gameplay`: the
            # flag was never what put a phone in a shot, and item 103 published
            # with purple screens and an invented one while the old block asked
            # it. `repair_clip` decides per shot from the prompt AND the pixels:
            # a keyed screen gets the recording placed on it, and a shot that
            # cannot show the real game on its phone -- invented screen, blank
            # or purple frames left after placement, phone held the wrong way --
            # is swapped for the approved recording itself. Local encode time
            # only; the paid render is kept and no re-roll is spent.
            slug = _asset_slug_for_id(conn, asset_id)
            config = gameplay.gameplay_config(slug)
            if config is not None:
                recording = gameplay_video.recording_for(content_item_id, slug)
                window = (
                    config.window_for(recording) if recording is not None else None
                )
                if window is None:
                    # Unreachable after `_refuse_video_without_recording`, kept
                    # because silently skipping here is how magenta shipped.
                    raise gameplay.GameplayUnavailable(
                        f"{slug} has no approved screen-recording window; a video "
                        f"cannot put the real game on its phones."
                    )
                repaired: list[pathlib.Path] = []
                pool = gameplay_video.approved_segments(slug)
                for index, clip in enumerate(downloaded):
                    result = gameplay_video.repair_clip(
                        clip,
                        recording,
                        work,
                        window=window,
                        prompt=prompts[index] if index < len(prompts) else None,
                        require_orientation=config.required_orientation("phone"),
                        fit=config.fit,
                        tag=f"{job_id}-{index:02d}",
                        # A shot that looks phone-free is LOOKED AT before it
                        # ships: one Haiku call, ledgered. See
                        # `qa_gates.frame_shows_a_device_screen`.
                        device_check=lambda strip, _i=index: qa_gates.frame_shows_a_device_screen(
                            conn,
                            asset_id,
                            strip,
                            ref=f"device_screen:{content_item_id}:{_i}",
                            classifier=classifier,
                        ),
                        substitute_pool=pool,
                    )
                    if result.action != "untouched":
                        _log_event(
                            conn,
                            "generation.clip_repaired",
                            content_item_id=content_item_id,
                            clip_index=index,
                            action=result.action,
                            reason=result.reason,
                        )
                    repaired.append(result.path)
                downloaded = repaired
        elif shows_gameplay:
            slug = _asset_slug_for_id(conn, asset_id)
            config = gameplay.gameplay_config(slug)
            # A manifest entry wins over a bare screenshot pick: it is the same file
            # list, chosen by the same seed, but it also carries what the picture
            # SHOWS -- and the copywriter was briefed from that description, so the
            # words and the picture have to be about the same creative.
            chosen = gameplay.creative_for(content_item_id, slug)
            gameplay_source = gameplay.place_gameplay(
                downloaded[0],
                chosen.path if chosen else gameplay.screenshot_for(content_item_id, slug),
                work / f"gameplay-{job_id}.jpg",
                require_orientation=(
                    config.required_orientation(
                        chosen.suits_surface if chosen else "phone"
                    )
                    if config
                    else None
                ),
                fit=(config.fit if config else "fill"),
            )
    except (
        gameplay.ScreenNotFound,
        gameplay.ScreenWrongOrientation,
        gameplay_video.NoScreenInClip,
    ) as exc:
        return _refuse_unplaceable_screen(
            conn,
            exc,
            content_item_id=content_item_id,
            variant_id=variant_id,
            generation_job_id=generation_job_id,
            generation_job_ids=generation_job_ids,
            clip_credits=clip_credits,
            rate=rate,
            job_id=job_id,
            job_ids=job_ids,
            kind=kind,
            credits=credits,
            cost_usd=cost_usd,
            # The render that could not be placed, so the operator can OPEN the
            # thing that was refused instead of reading a verdict about it.
            render_path=downloaded[0] if downloaded else None,
        )

    # The cut's shot lengths, in the order they play, for `_with_sfx`: the
    # beat effects fire on the cut's own boundaries. Empty for a still.
    shot_durations: list[float] = []
    if kind == "video":
        plan = assembly.AssemblyPlan(
            clips=tuple(downloaded),
            hook_index=hook_clip_index,
            audio_source=audio_source,
            audio_path=audio_path,
            captions=(),
            cover_ts=cover_ts,
            font_path=brand_kit.font_path,
        )
        if caption_lines:
            # The windows need a duration, and the only honest source of the
            # assembled duration before the encode is the source clips.
            total = sum(assembly.duration_of(clip) for clip in plan.ordered_clips())
            if audio_path is not None:
                # A voiceover exists, so the captions can say WHEN each line was
                # actually spoken instead of guessing. Falls back to the even
                # split by itself if the transcript cannot be produced.
                windows = assembly.caption_windows_from_audio(
                    audio_path, caption_lines, total_duration_s=total
                )
            else:
                # Silent cut: there are no spoken words for an even split to
                # drift from, so the fallback is not a compromise here.
                windows = assembly.even_caption_windows(caption_lines, total)
            plan = dataclasses.replace(plan, captions=windows)
        shot_durations = [assembly.duration_of(clip) for clip in plan.ordered_clips()]
        assembled = assembly.assemble(
            plan, work / f"cut-{job_id}.mp4", work_dir=work / "assembly"
        )
        rendered = assembled.video
        cover_path = assembled.cover
        duration_s = assembled.duration_s
    elif text_in_image:
        # The model drew the copy block; compositing it again would print it
        # twice. The LOGO is still ours -- REQ-025's amendment covers the
        # caption-side text and explicitly not the mark (D-68).
        rendered = compositing.composite_logo_only(
            gameplay_source,
            work / f"composite-{job_id}.jpg",
            brand_kit=brand_kit,
        )
    else:
        rendered = compositing.composite_image(
            gameplay_source,
            work / f"composite-{job_id}.jpg",
            brand_kit=brand_kit,
            headline=headline,
            cta=cta,
        )

    # -- 6. Gates ------------------------------------------------------------
    # The caption seam. 03-03 built and tested caption compliance at the
    # `run_gates` boundary and left it unfed, because nothing upstream produced
    # a caption until the copywriter existed. It does now, so this is where the
    # words meet the picture: ONE `qa_json` carrying a verdict on both.
    #
    # `asset_slug` is looked up only when there IS a caption. Loading a
    # compliance record for a caption-less run would make every image variant
    # depend on an asset yaml existing, which would turn a missing config file
    # into a generation outage for work that never needed the record.
    if kind == "video":
        rendered = _with_soundtrack(conn, rendered, asset_id=asset_id, seed=str(variant_id))
        # AFTER the soundtrack, never before: `music_only` brands drop a
        # video's own audio, so effects mixed first would be thrown away.
        rendered = _with_sfx(
            conn,
            rendered,
            asset_id=asset_id,
            content_item_id=content_item_id,
            seed=str(variant_id),
            shot_durations=shot_durations,
        )

    verdicts = qa_gates.run_gates(
        rendered,
        conn=conn,
        asset_id=asset_id,
        caption=caption,
        platform=platform,
        asset_slug=(
            _asset_slug_for_id(conn, asset_id) if caption is not None else None
        ),
        classifier=classifier,
        brand_colors=", ".join(f"{k}={v}" for k, v in brand_kit.palette.items()),
        # D-68. The exact strings the model was ASKED for, so the gate compares
        # pixels against the request rather than judging whether the text "looks
        # fine" -- which is the judgement a confident misspelling passes. Empty
        # when the copy was composited, and the gate then does not run at all.
        expected_text=render_text.expected_strings() if render_text else None,
    )
    selected = qa_gates.all_passed(verdicts)

    # -- 6b. The sandbox: a PARALLEL judgement, deliberately after `selected` --
    #
    # Placed HERE, between the gates and the write below, and the position is
    # the guarantee rather than a preference. REQ-033/criterion 3 require the
    # synthetic verdict to exist BEFORE the variant can become selectable --
    # "a prediction written after the fact is worthless" -- and the only write
    # that makes a variant selectable is the `UPDATE content_variants ...
    # is_selected` below. So the ordering is structural: the variant cannot
    # become selectable until this call has returned.
    # `test_the_sandbox_call_sits_between_the_gates_and_the_selectable_write`
    # asserts it by LINE POSITION, so a refactor that moves it cannot leave a
    # green test behind.
    #
    # AFTER `selected` is computed, on purpose. D-61: the sandbox is ADVISORY.
    # It produces a rejecting verdict that persists and surfaces on the approval
    # queue, and it NEVER stops a post. Computing `selected` first makes that
    # visible in the code's own order -- there is nothing left for a sandbox
    # verdict to influence. REQ-018 names a CLOSED five-gate set and this is not
    # a sixth member of it: the verdict lives in its own table, `qa_json` never
    # sees it, and `qa_gates.GATE_ORDER` is untouched.
    #
    # The panel is D-62's REAL 15-20 personas by default (Plan 08-05). Plans
    # 08-01 and 08-03 defaulted it to `()`, which wrote nothing: 08-01 because
    # no real panel existed yet, 08-03 because building one and wiring it were
    # separate plans. Both said so at the time. The consequence while it lasted
    # is worth keeping written down, because it is the failure this project
    # keeps finding: every test was green and production judged NOTHING.
    #
    # `()` remains meaningful and is passed explicitly by the pipeline tests
    # that are not about the sandbox -- they state "no panel" rather than
    # inheriting it.
    #
    # This call is NOT wrapped in a `try`. A failed model call raises and aborts
    # the variant, which is a real cost for an advisory stage and is the lesser
    # of the two errors available: a swallowed failure produces zero verdicts,
    # which is indistinguishable from an empty panel, and criterion 3's whole
    # value is a calibration record that accumulates. A sandbox that is quietly
    # writing nothing is the exact shape of control this project has repeatedly
    # found passing while examining nothing. Loud beats silent here; a
    # resilience policy, if one is wanted, is a decision for Plan 08-05 to make
    # explicitly rather than one this line makes by accident.
    # A VIDEO IS JUDGED FROM ITS COVER STILL, not from the mp4.
    #
    # MEASURED 2026-09-11, and it invalidated a conclusion drawn from it hours
    # earlier. The first video was rejected by all fifteen personas at mean rank
    # 0.11, which looked like the panel catching a defect the gates missed. The
    # Advisory page built the same day showed what they actually said: "I cannot
    # view MP4 video files, so I have no idea what this post is about" and
    # "cannot evaluate without seeing post content -- video file inaccessible".
    #
    # The panel was BLIND, not critical. It had been handed a path to an mp4,
    # and `_panel_inspection_path` passes an undecodable path through by design,
    # so every persona rejected a file it could not open. Two consequences, and
    # the second is why this is a one-line fix at the top of a long comment:
    # every sandbox verdict ever recorded for a video is an artifact rather than
    # a judgement, and D-69 -- which blocks a video on a unanimous reject --
    # would have blocked EVERY video forever, because the panel would always
    # fail the same way.
    #
    # `qa_gates.video_still` already exists for precisely this reason: four of
    # the five gates can only read a picture, so the cut is reduced ONCE to a
    # frame. The sandbox is the fifth consumer of that same need and should have
    # been using it from the start. It inherits the limitation stated there --
    # the panel judges one frame of a 15-30 second cut -- which is a real cost
    # and a far smaller one than judging nothing.
    judged_by_panel = (
        qa_gates.video_still(rendered) if kind == "video" else rendered
    )
    sandbox_run = run_sandbox(
        variant_id,
        judged_by_panel,
        default_panel() if sandbox_personas is None else sandbox_personas,
        conn=conn,
        asset_id=asset_id,
        classifier=sandbox_classifier,
        # The panel judges the POST, not the picture: the caption the compliance
        # gate already cleared travels with the frame, because that pair is what
        # a viewer actually sees and what the calibration record must predict.
        caption=caption,
        kind=kind,
    )
    if sandbox_run.aggregate is not None:
        # The companion verdict, recorded UNDER ITS OWN KEY beside the five
        # REQ-018 gates -- `generation/qa_gates.py`'s `COMPLIANCE_KEY` shape,
        # and only its shape (see `sandbox.gates.SANDBOX_KEY`).
        #
        # Written AFTER `selected` was computed, thirty lines above, and that
        # ordering is the guarantee rather than a tidy accident: by the time
        # this key exists, the only thing that reads `verdicts` for a decision
        # has already run and returned. D-61 cannot be broken here by an
        # oversight; it would take moving `selected`.
        #
        # `all_passed` never sees the key at all -- `generation/qa_gates.py`
        # does not contain the word `sandbox`, which
        # `tests/test_sandbox_gates.py` asserts against the file. The entry
        # itself also carries no `passed` flag, so a future refactor that
        # generalised the `COMPLIANCE_KEY` read across the whole dict would
        # find nothing here to act on.
        verdicts[SANDBOX_KEY] = qa_json_entry(sandbox_run.aggregate)

    # D-69. A UNANIMOUS panel reject stops a VIDEO, and nothing else stops
    # anything. See `sandbox.gates.BLOCKING_LANES` for the measured case and for
    # why unanimity rather than the majority verdict.
    #
    # Applied HERE rather than inside `all_passed`, and the separation is the
    # whole point of doing it this way: REQ-018 names a CLOSED five-gate set,
    # `qa_gates.py` still does not contain the word "sandbox" (asserted against
    # the file), and the `qa_json` entry still carries no `passed` key for a
    # future generalising refactor to find. This is a second, explicitly named
    # blocking condition owned by the pipeline -- not a sixth gate.
    #
    # `selected` is still computed from `all_passed` thirty lines above, before
    # the panel runs, because REQ-033 requires the synthetic verdict to exist
    # before the variant can become selectable. What changed is that the panel
    # can now take selection AWAY on one lane; it still cannot grant it.
    if blocks_publication(sandbox_run.aggregate, kind=kind):
        selected = False
        verdicts[SANDBOX_BLOCK_KEY] = {
            "blocked": True,
            "lane": kind,
            "n_reject": sandbox_run.aggregate.n_reject,
            "n_personas": sandbox_run.aggregate.n_personas,
            "rank_score": sandbox_run.aggregate.rank_score,
            "rule": "unanimous panel reject on a blocking lane (D-69)",
        }
        # GUARDED, like `qa_gates._log_event` and `compliance._log`, and the
        # guard was earned the hard way: this line originally called a bare
        # `log_event(...)` that WAS NEVER IMPORTED into this module, so the
        # first unanimous video reject in production would have died on a
        # NameError HERE -- after the clips were paid for, after the gates ran,
        # and one line before the variant write that makes the refusal durable.
        # The variant would have stayed `asset_path IS NULL` with its job rows
        # 'running', so `pending_variants` re-entered it on every tick and
        # re-ran the gate models plus the fifteen-persona panel each time: a
        # spend loop wearing the block's costume, forever, with a page every
        # thirty minutes. Diagnostics must never change the outcome -- the
        # block itself is already recorded in `qa_json` one statement up, and
        # the write below is the control; this event is forensics.
        _log_event(
            conn,
            "sandbox.blocked_publication",
            content_item_id=content_item_id,
            variant_id=variant_id,
            kind=kind,
            n_reject=sandbox_run.aggregate.n_reject,
            n_personas=sandbox_run.aggregate.n_personas,
            rank_score=str(sandbox_run.aggregate.rank_score),
        )

    # -- 7. C2PA LAST, and it is the LAST write to these bytes ----------------
    #
    # Same step, same position, both lanes. The only difference is the suffix,
    # and it has to be the RIGHT suffix: `c2pa` selects its container binding
    # from the file extension, so signing an mp4 into a `.jpg` asks it to write
    # a JPEG manifest over BMFF bytes.
    signed = c2pa_embed.embed_manifest(
        rendered,
        work / f"final-{job_id}{rendered.suffix}",
        model=job_type,
        prompt_digest=c2pa_embed.digest_prompt(scene_prompt),
    )

    # -- 7. Record -----------------------------------------------------------
    #
    # `asset_path` is a LOCAL FILE PATH. It is not a URL, and this is the one
    # place in the system that could plausibly make it one, so the reasoning
    # lives here (CR-01, 03-REVIEW):
    #
    #   * `publish/orchestrator._content_ref` reads this column and hands it
    #     straight to `publish.upload.upload_asset`, which does
    #     `pathlib.Path(...).is_file()` and REFUSES anything that is not a file
    #     on this machine. `ops/submit.run_submit` writes a real file path into
    #     the same column for a hand-made post. Two readers already agree on
    #     "local path"; a URL written here fails every generated publish with
    #     `no such asset file: https:/...` -- a mangled single slash, because
    #     pathlib normalised it -- and nothing in that message points at the
    #     real cause.
    #   * Generation must not upload. D-34/35/36 put the upload step in the
    #     PUBLISH path, and `publish/upload.public_url_for`'s stated licence for
    #     public, permanent, unguessable-in-practice URLs is that "refused
    #     content never gets one". An upload here runs BEFORE approval and
    #     regardless of `selected`, so every gate-refused render would get a
    #     permanent public URL. That is the property, not a tidiness argument.
    #
    # The lifetime obligation this creates is real and is stated so it cannot be
    # broken by accident: these bytes must still be on disk when the operator
    # approves, which may be hours later and in a different process. Anything
    # that sweeps `work` (see WR-10) must exclude the signed artifact or move it
    # somewhere durable first and store THAT path here.
    #
    # `attribution_url` is stored as PUBLISHED, not recomputed on read (D-51).
    # If the base link is ever rotated or the parameter renamed, a recomputed
    # URL would silently stop matching the one a real human clicked, and the
    # rows it fails to match are historical installs that then attribute to
    # nothing.
    #
    # `cover_path` is persisted for the same reason and under the same terms
    # (migration 009). Before it, `extract_cover` cut a real frame at the
    # plan's timestamp and `generate_variant` returned the path in a dict that
    # nothing durable ever read -- so the file died with the work directory and
    # ROADMAP criterion 5's "a SELECTED cover frame" had nothing to select.
    # It is a local path, not a URL, and it is a sibling of the signed
    # artifact, so it inherits the lifetime obligation stated above verbatim.
    # It is also UNSIGNED: the frame is cut from the assembled video before
    # C2PA embedding, which
    # `test_the_cover_frame_is_not_signed_and_does_not_pretend_to_be` asserts
    # on purpose. A consumer of this column must not present it as signed.
    # OUT OF THE WORK DIR BEFORE THE PATH IS RECORDED. The obligation stated
    # at length above is discharged here rather than asserted: what goes in the
    # column is the durable copy, so the row can never name a file Windows is
    # entitled to delete. See `DURABLE_VARIANT_DIR`.
    signed = _persist_durable(
        conn, signed, content_item_id=content_item_id,
        variant_id=variant_id, what="asset",
    )
    cover_path = _persist_durable(
        conn, cover_path, content_item_id=content_item_id,
        variant_id=variant_id, what="cover",
    )
    conn.execute(
        "UPDATE content_variants SET asset_path = %s, cover_path = %s, "
        "caption_text = %s, attribution_url = %s, qa_json = %s, "
        "is_selected = %s, generation_job_id = %s WHERE id = %s",
        (
            str(signed),
            str(cover_path) if cover_path else None,
            caption,
            attribution_url,
            _json(verdicts),
            selected,
            generation_job_id,
            variant_id,
        ),
    )
    # Every clip's own row is completed with ITS OWN cost, not the variant
    # total. Stamping the total on each of three rows would triple the apparent
    # spend to anyone summing `generation_jobs.cost_usd`, and that column is
    # exactly what 03-06's pricing review will sum.
    for clip_job_id, clip_credit in zip(generation_job_ids, clip_credits):
        conn.execute(
            "UPDATE generation_jobs SET status = 'completed', completed_at = now(), "
            "cost_usd = %s WHERE id = %s",
            ((clip_credit * rate).quantize(Decimal("0.0001")), clip_job_id),
        )

    return {
        "variant_id": variant_id,
        "generation_job_id": generation_job_id,
        "generation_job_ids": generation_job_ids,
        "job_id": job_id,
        "job_ids": job_ids,
        "kind": kind,
        "asset_path": str(signed),
        "cover_path": str(cover_path) if cover_path else None,
        "duration_s": duration_s,
        "qa_json": verdicts,
        "is_selected": selected,
        "credits": credits,
        "cost_usd": cost_usd,
    }


def _refuse_unplaceable_screen(
    conn: Any,
    exc: Exception,
    *,
    content_item_id: int,
    variant_id: int,
    generation_job_id: int,
    generation_job_ids: list[int],
    clip_credits: list[Decimal],
    rate: Decimal,
    job_id: str | None,
    job_ids: list[str],
    kind: str,
    credits: Decimal,
    cost_usd: Decimal,
    render_path: Any = None,
) -> dict[str, Any]:
    """
    Record "this render had no screen to place gameplay on" as a refused variant.

    Returns the same shape `generate_variant` returns, with `is_selected` False
    and a `qa_gates.GAMEPLAY_SCREEN_KEY` verdict, so the caller's existing bounded
    re-render treats it like any other stochastic gate refusal.

    THE PROVIDER JOBS ARE CLOSED HERE, and that is the half that breaks the
    loop rather than merely reporting it. The render is finished and paid for;
    leaving the rows `running` is what made `pending_variants` resume the same
    job on the next tick and fail on the identical pixels, forever. They are
    completed with their REAL cost, because the credits were genuinely spent --
    writing zero would understate the burn in the column 03-06's pricing review
    sums, and this refusal is exactly the kind of waste that review needs to be
    able to see.

    THE PATH IS WRITTEN, AND THE FIRST VERSION OF THIS FUNCTION GOT THAT WRONG.

    It left `asset_path` NULL, reasoning that a render with no path cannot be
    published. That reasoning was backwards. `is_selected = FALSE` is what stops
    publication; `asset_path IS NULL` is `pending_variants`' test for work still
    IN FLIGHT. So every refused variant stayed pending, was re-judged on the
    next tick, failed on the same pixels and dead-lettered again -- four dead
    letters for item 99's four attempts, which tripped a backoff gate calibrated
    for three DISTINCT faults and benched the asset. Exactly the "spend loop
    wearing the costume of a retry" that `pending_variants` warns about in its
    own docstring, reintroduced by the fix for a different loop.

    A refused variant is FINISHED: it has bytes, a verdict and a deliberate
    `is_selected = false`, which is the same shape every gate-refused variant
    has always had. The render is persisted out of the volatile work dir so the
    operator can open the thing that was refused -- the durability that made
    the 2026-09-22 blank-screen defect findable at all.
    """
    verdicts = {
        qa_gates.GAMEPLAY_SCREEN_KEY: {
            "passed": False,
            "skipped": False,
            "reason": f"{type(exc).__name__}: {exc}"[:2000],
        }
    }
    for clip_job_id, clip_credit in zip(generation_job_ids, clip_credits):
        conn.execute(
            "UPDATE generation_jobs SET status = 'completed', completed_at = now(), "
            "cost_usd = %s WHERE id = %s",
            ((clip_credit * rate).quantize(Decimal("0.0001")), clip_job_id),
        )
    kept = (
        _persist_durable(
            conn, render_path, content_item_id=content_item_id,
            variant_id=variant_id, what="refused",
        )
        if render_path
        else None
    )
    conn.execute(
        "UPDATE content_variants SET asset_path = %s, qa_json = %s, "
        "is_selected = FALSE, generation_job_id = %s WHERE id = %s",
        (str(kept) if kept else None, _json(verdicts), generation_job_id, variant_id),
    )
    _log_event(
        conn,
        "generation.screen_unplaceable",
        content_item_id=content_item_id,
        variant_id=variant_id,
        kind=kind,
        error=f"{type(exc).__name__}: {exc}"[:2000],
        detail=(
            "the render carried no key-coloured screen to place gameplay on; "
            "refused as a stochastic verdict so the bounded re-render can "
            "re-roll it, rather than publishing the unfilled key"
        ),
    )
    return {
        "variant_id": variant_id,
        "generation_job_id": generation_job_id,
        "generation_job_ids": generation_job_ids,
        "job_id": job_id,
        "job_ids": job_ids,
        "kind": kind,
        "asset_path": str(kept) if kept else None,
        "cover_path": None,
        "duration_s": None,
        "qa_json": verdicts,
        "is_selected": False,
        "credits": credits,
        "cost_usd": cost_usd,
    }


#: `generation_jobs.provider` for a card this machine drew.
#:
#: NOT "higgsfield", and the distinction is the forensic record rather than
#: bookkeeping: D-50 publishes only media with a `generation_jobs` row, and a
#: row claiming a vendor produced bytes the vendor never saw would make that
#: lineage a lie in exactly the column an audit reads.
LOCAL_PROVIDER = "local"

#: `generation_jobs.model` for the same. Names the renderer, so a row says what
#: drew it rather than only that a machine did.
PUZZLE_JOB_TYPE = "puzzle_card"


def generate_puzzle_variant(
    conn: Any,
    *,
    content_item_id: int,
    brand_kit: BrandKit,
    letters: str,
    headline: str,
    cta: str | None = None,
    answer_slots: int | None = None,
    layout: str = "feed",
    caption: str | None = None,
    platform: str | None = None,
    attribution_url: str | None = None,
    label: str = "v1",
    classifier: Callable[..., Any] | None = None,
    sandbox_personas: Sequence[PersonaRecord] | None = None,
    sandbox_classifier: Callable[..., Any] | None = None,
    work_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """
    One puzzle card, DRAWN, taken to a selected `content_variants` row.

    The same destination as `generate_variant` and the same return shape, by a
    path with no vendor in it: no brief, no pricing, no submit, no poll, no
    download. `generation/puzzle_card.py` carries why this format is drawn
    rather than generated -- in short, the image model garbled Word Match's
    letters 41% of the time and the operator's own playbook asks for a template.

    WHY THIS IS A SIBLING AND NOT A BRANCH IN `generate_variant`. That function
    is where every live post in this system is made, and its first 230 lines are
    REQ-025's brief gate, REQ-009's per-clip cap re-check and REQ-014's
    resume-never-resubmits rule -- the three controls that stop an agent
    smuggling text to a model, a shot list overshooting the cap, and a crash
    paying twice. A local render needs none of them and satisfies all three
    vacuously, so wrapping that span in a conditional would put a bypass through
    the middle of the safety machinery to serve a path that has nothing to
    bypass.

    WHAT IS DUPLICATED, AND IT IS DELIBERATE: the gates, the sandbox, the D-69
    block, the C2PA signature and the record write are the same sequence in the
    same order as the vendor lane's tail. That is real duplication with a real
    cost -- a change to gate ordering has to be made twice -- and it is the
    lesser of the two risks available today, because the alternative is
    extracting a tail that `test_the_sandbox_call_sits_between_the_gates_and_
    the_selectable_write` guards BY LINE POSITION, in a session that cannot
    afford to be wrong about it. If a third lane ever appears, extract then.

    THE CAP IS STILL CHECKED even though the render is free, and that is not
    ceremony: the gates below make model calls and the sandbox panel makes
    fifteen. "No generation spend" is not "no spend".
    """
    from generation.puzzle_card import render_puzzle_card

    # The request, recorded before the work, in the shape the vendor lane uses.
    # It IS the whole specification of the picture -- there is no prompt whose
    # interpretation could differ from the result, which is the property that
    # makes this lane worth having.
    return _local_image_variant(
        conn,
        content_item_id=content_item_id,
        job_type=PUZZLE_JOB_TYPE,
        work_prefix="puzzle",
        request={
            "job_type": PUZZLE_JOB_TYPE,
            "letters": letters,
            "headline": headline,
            "cta": cta,
            "answer_slots": answer_slots,
            "layout": layout,
            "cost": {"credits": "0", "amount_usd": "0", "why": "drawn locally"},
        },
        render=lambda work, variant_id: render_puzzle_card(
            work / f"puzzle-{variant_id}.jpg",
            layout=layout,
            brand_kit=brand_kit,
            letters=letters,
            headline=headline,
            cta=cta,
            answer_slots=answer_slots,
        ),
        # `prompt_digest` is taken over the CARD SPEC rather than a scene
        # prompt, because that is the thing this picture was made from. A
        # digest of a prompt nobody used would be provenance pointing at the
        # wrong artifact.
        digest=(
            f"{PUZZLE_JOB_TYPE}:{layout}:{letters}:{headline}:{cta or ''}"
            f":{answer_slots or 0}"
        ),
        brand_kit=brand_kit,
        caption=caption,
        platform=platform,
        attribution_url=attribution_url,
        label=label,
        classifier=classifier,
        sandbox_personas=sandbox_personas,
        sandbox_classifier=sandbox_classifier,
        work_dir=work_dir,
        # THE TILES, NOT THE CARD. Measured 2026-09-25: hashing the whole card
        # put all 276 pairs of 24 DIFFERENT letter sets under the duplicate
        # threshold, so the gate refused every card after the first -- and the
        # drawn lane has no retry, so each refusal was permanent.
        phash_prepare=_puzzle_tile_band,
        phash_hash_size=qa_gates.PHASH_TEMPLATE_HASH_SIZE,
    )


def _puzzle_tile_band(rendered: pathlib.Path, work: pathlib.Path) -> pathlib.Path:
    """The card's tile strip, written next to it, for the phash gate alone."""
    from PIL import Image

    from generation.puzzle_card import tile_band

    out = work / f"phash-{rendered.stem}.jpg"
    with Image.open(rendered) as card:
        tile_band(card).save(out, quality=95)
    return out


#: `generation_jobs.model` for a Word Match story concept.
STORY_JOB_TYPE = "story_card"


def generate_story_variant(
    conn: Any,
    *,
    content_item_id: int,
    brand_kit: BrandKit,
    story: Any,
    caption: str | None = None,
    platform: str | None = None,
    attribution_url: str | None = None,
    label: str = "v1",
    classifier: Callable[..., Any] | None = None,
    sandbox_personas: Sequence[PersonaRecord] | None = None,
    sandbox_classifier: Callable[..., Any] | None = None,
    work_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """
    One Word Match STORY CONCEPT, drawn, taken to a selected variant row.

    `story` is a `DuelStory` or a `LadderStory` from
    `generation.story_concepts`. The words on it are chosen there and verified
    again by the renderer -- `render_duel_story` refuses a word the shared set
    cannot spell, which is the drawn lane's whole claim restated at the last
    possible moment.

    A THIRD THIN CALLER of `_local_image_variant`, which is what that extraction
    was for. No vendor, no dice roll, no credits.
    """
    from generation.puzzle_card import (
        render_duel_story,
        render_ladder_story,
        story_style_for,
    )
    from generation.story_concepts import DuelStory, look_index, look_seed

    # A LOOK PER ITEM (operator, 2026-10-01: "redesign them to actually
    # differ"). Deterministic on the item, so a regenerated card is the card
    # that was approved; varied across items, so the phash gate stops reading
    # every story card as a copy of the last. See `puzzle_card.StoryStyle`.
    seed = look_seed(content_item_id)
    style = story_style_for(look_index(content_item_id))

    if isinstance(story, DuelStory):
        request = {
            "job_type": STORY_JOB_TYPE,
            "concept": story.concept,
            "letters": story.letters,
            "yours": story.yours,
            "theirs": story.theirs,
            "headline": story.headline,
            "cost": {"credits": "0", "amount_usd": "0", "why": "drawn locally"},
        }
        render = lambda work, variant_id: render_duel_story(  # noqa: E731
            work / f"duel-{variant_id}.jpg",
            brand_kit=brand_kit,
            letters=story.letters,
            yours=story.yours,
            theirs=story.theirs,
            headline=story.headline,
            cta=story.cta,
            style=style,
            seed=seed,
        )
        digest = (
            f"{STORY_JOB_TYPE}:duel:{story.letters}:{story.yours}:{story.theirs}"
        )
    else:
        request = {
            "job_type": STORY_JOB_TYPE,
            "concept": story.concept,
            "letters": story.letters,
            "rungs": list(story.rungs),
            "withheld": story.withheld,
            "headline": story.headline,
            "cost": {"credits": "0", "amount_usd": "0", "why": "drawn locally"},
        }
        render = lambda work, variant_id: render_ladder_story(  # noqa: E731
            work / f"ladder-{variant_id}.jpg",
            brand_kit=brand_kit,
            rungs=list(story.rungs),
            withheld=story.withheld,
            headline=story.headline,
            cta=story.cta,
            style=style,
            seed=seed,
            letters=story.letters,
        )
        digest = (
            f"{STORY_JOB_TYPE}:ladder:{story.letters}:"
            f"{'-'.join(story.rungs)}:{story.withheld}"
        )

    return _local_image_variant(
        conn,
        content_item_id=content_item_id,
        job_type=STORY_JOB_TYPE,
        work_prefix="story",
        request=request,
        render=render,
        digest=digest,
        brand_kit=brand_kit,
        caption=caption,
        platform=platform,
        attribution_url=attribution_url,
        label=label,
        classifier=classifier,
        sandbox_personas=sandbox_personas,
        sandbox_classifier=sandbox_classifier,
        work_dir=work_dir,
    )


#: `generation_jobs.model` for a still composed from a real product screenshot.
STILL_JOB_TYPE = "screenshot_still"


def generate_still_variant(
    conn: Any,
    *,
    content_item_id: int,
    brand_kit: BrandKit,
    shot: pathlib.Path,
    headline: str,
    kicker: str,
    caption: str | None = None,
    platform: str | None = None,
    attribution_url: str | None = None,
    label: str = "v1",
    classifier: Callable[..., Any] | None = None,
    sandbox_personas: Sequence[PersonaRecord] | None = None,
    sandbox_classifier: Callable[..., Any] | None = None,
    work_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """
    An image post that IS a real product screenshot, under an approved line.

    OPERATOR, 2026-09-24: "instead of a hook put a strong make money kind of
    copy on the image, and the image being screecapture from clickbid" -- then,
    after opening all eight: "all treatments work! i approve all of them".

    THE ARGUMENT IS THE PUZZLE CARD'S, on the half of the picture that matters
    most here. For a product nobody has heard of the screen is the only place a
    viewer learns what the thing is, so a generated one teaches them something
    false about the product it advertises. What differs from the
    gameplay-composite lane is that there is no scene to put it in: the capture
    IS the picture, and the ground and the line are set around it locally.

    NEITHER THE SCREENSHOT NOR THE LINE IS CHOSEN HERE. `generation/treatment.py`
    draws both from catalogues reviewed against `must_never_imply` and
    `casino_word_policy` before any of them rendered -- this function composes
    what it is handed and takes it through the gates.
    """
    from ops.still_compose import compose_still

    # REFUSED RATHER THAN DEFAULTED. `compose_still` sets the headline in a
    # real face and Pillow's fallback is a generic sans -- which is how a
    # typewriter caption ended up over a product whose own site is a heavy
    # geometric sans. A still is mostly type, so the wrong face is not a
    # cosmetic miss here, it is the post.
    if brand_kit.font_path is None:
        raise GenerationFailed(
            "the still lane needs the asset's headline face and this brand kit "
            "has none. Pillow's default would publish the brand in a font it "
            "does not own -- fix `visual_identity` rather than let it through."
        )

    return _local_image_variant(
        conn,
        content_item_id=content_item_id,
        job_type=STILL_JOB_TYPE,
        work_prefix="still",
        request={
            "job_type": STILL_JOB_TYPE,
            "shot": shot.name,
            "headline": headline,
            "kicker": kicker,
            "cost": {
                "credits": "0",
                "amount_usd": "0",
                "why": "real screenshot, composed locally",
            },
        },
        render=lambda work, variant_id: compose_still(
            shot,
            work / f"still-{variant_id}.jpg",
            headline=headline,
            kicker=kicker,
            font_path=brand_kit.font_path,
            body_font_path=brand_kit.body_font(),
        ),
        # The FILE and the words over it. That is the whole of what this
        # picture is; there is no prompt, and a digest of one would point at
        # nothing.
        digest=f"{STILL_JOB_TYPE}:{shot.name}:{headline}:{kicker}",
        brand_kit=brand_kit,
        caption=caption,
        platform=platform,
        attribution_url=attribution_url,
        label=label,
        classifier=classifier,
        sandbox_personas=sandbox_personas,
        sandbox_classifier=sandbox_classifier,
        work_dir=work_dir,
    )


def _local_image_variant(
    conn: Any,
    *,
    content_item_id: int,
    job_type: str,
    work_prefix: str,
    request: dict[str, Any],
    render: Callable[[pathlib.Path, int], pathlib.Path],
    digest: str,
    brand_kit: BrandKit,
    caption: str | None,
    platform: str | None,
    attribution_url: str | None,
    label: str,
    classifier: Callable[..., Any] | None,
    sandbox_personas: Sequence[PersonaRecord] | None,
    sandbox_classifier: Callable[..., Any] | None,
    work_dir: pathlib.Path | None,
    phash_prepare: Callable[[pathlib.Path, pathlib.Path], pathlib.Path] | None = None,
    phash_hash_size: int = qa_gates.PHASH_HASH_SIZE,
) -> dict[str, Any]:
    """
    One LOCALLY DRAWN still, taken to a selected `content_variants` row.

    EXTRACTED 2026-09-24, on the terms `generate_puzzle_variant` set for it:
    "If a third lane ever appears, extract then." The screenshot still is that
    third lane, and `render` is the only thing the callers differ by.

    WHAT IS STILL NOT SHARED, and deliberately: `generate_variant`'s tail. That
    function's first 230 lines are REQ-025's brief gate, REQ-009's per-clip cap
    re-check and REQ-014's resume-never-resubmits rule, and
    `test_the_sandbox_call_sits_between_the_gates_and_the_selectable_write`
    guards its ordering BY LINE POSITION. A local render satisfies all three
    vacuously, so folding it in would put a bypass through the middle of the
    safety machinery to serve a path with nothing to bypass.

    THE CAP IS STILL CHECKED even though the render is free, and that is not
    ceremony: the gates below make model calls and the sandbox panel makes
    fifteen. "No generation spend" is not "no spend".
    """
    asset_id = _asset_id_for_item(conn, content_item_id)
    _refuse_unsupported_format(conn, content_item_id)

    cap_usd, window_days = settings.get_spend_cap()
    check_spend_cap(conn, asset_id, cap_usd, window_days)

    work = pathlib.Path(
        work_dir or tempfile.mkdtemp(prefix=f"{work_prefix}-{content_item_id}-")
    )
    work.mkdir(parents=True, exist_ok=True)

    variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, qa_json, is_selected) "
        "VALUES (%s, %s, %s, false) RETURNING id",
        (content_item_id, label, "{}"),
    ).fetchone()[0]

    generation_job_id = conn.execute(
        "INSERT INTO generation_jobs "
        "(variant_id, provider, model, request_json, status, started_at) "
        "VALUES (%s, %s, %s, %s, 'running', now()) RETURNING id",
        (variant_id, LOCAL_PROVIDER, job_type, _json(request)),
    ).fetchone()[0]

    # A ZERO ROW, not an absent one. The ledger is how spend is read back, and
    # a lane that wrote nothing would be indistinguishable from a lane that
    # never ran -- so the saving this format makes would be invisible in the
    # one place somebody would look for it.
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, 'generation', %s, %s)",
        (
            asset_id,
            AGENT_ROLE,
            LOCAL_PROVIDER,
            Decimal("0"),
            f"generation_job:{generation_job_id}",
        ),
    )

    rendered = pathlib.Path(render(work, variant_id))

    # WHAT THE DUPLICATE GATE LOOKS AT, when the whole picture is the wrong
    # thing to hash. A templated render is mostly template, so hashing it
    # compares the template -- see `qa_gates.PHASH_TEMPLATE_HASH_SIZE`.
    phash_still = (
        phash_prepare(rendered, work) if phash_prepare is not None else None
    )

    # -- Gates, unchanged in kind and in order --------------------------------
    #
    # RUN IN FULL, on a picture whose text cannot be wrong. That is not wasted:
    # `spec` still checks the bytes are the format the platform will accept,
    # `phash` still catches a picture identical to one already published (a real
    # hazard here -- a template plus a repeated source file is a duplicate
    # post), and `compliance` still reads the CAPTION, which a model wrote.
    #
    # `expected_text` is None: D-68's comparison exists to catch a model
    # misspelling what it was asked to render, and nothing here asked a model
    # for anything. The words are drawn by code from a reviewed string.
    verdicts = qa_gates.run_gates(
        rendered,
        conn=conn,
        asset_id=asset_id,
        caption=caption,
        platform=platform,
        asset_slug=(
            _asset_slug_for_id(conn, asset_id) if caption is not None else None
        ),
        classifier=classifier,
        brand_colors=", ".join(f"{k}={v}" for k, v in brand_kit.palette.items()),
        expected_text=None,
        phash_still=phash_still,
        phash_hash_size=phash_hash_size,
    )
    selected = qa_gates.all_passed(verdicts)

    sandbox_run = run_sandbox(
        variant_id,
        rendered,
        default_panel() if sandbox_personas is None else sandbox_personas,
        conn=conn,
        asset_id=asset_id,
        classifier=sandbox_classifier,
        caption=caption,
        kind="image",
    )
    if sandbox_run.aggregate is not None:
        verdicts[SANDBOX_KEY] = qa_json_entry(sandbox_run.aggregate)

    # D-69 blocks a unanimous panel reject on a blocking LANE. These are
    # stills, and `BLOCKING_LANES` does not include stills, so this cannot fire
    # today -- it is called anyway so the lanes cannot drift on the one
    # question where drifting would publish something a panel unanimously
    # rejected.
    if blocks_publication(sandbox_run.aggregate, kind="image"):
        selected = False
        verdicts[SANDBOX_BLOCK_KEY] = {
            "blocked": True,
            "lane": "image",
            "n_reject": sandbox_run.aggregate.n_reject,
            "n_personas": sandbox_run.aggregate.n_personas,
            "rank_score": sandbox_run.aggregate.rank_score,
            "rule": "unanimous panel reject on a blocking lane (D-69)",
        }

    # -- C2PA, last write to these bytes --------------------------------------
    #
    # SIGNED LIKE ANY OTHER RENDER, and the disclosure posture is deliberately
    # unchanged. The picture is not model-generated, but the post still is in
    # part -- the caption was written by a model -- and REQ-002's rule is that
    # the flag is always set. Over-disclosing carries no documented penalty
    # anywhere; under-disclosing is the only one that does.
    signed = c2pa_embed.embed_manifest(
        rendered,
        work / f"final-{variant_id}{rendered.suffix}",
        model=job_type,
        prompt_digest=c2pa_embed.digest_prompt(digest),
    )

    # Durable before recorded -- see `DURABLE_VARIANT_DIR`.
    signed = _persist_durable(
        conn, signed, content_item_id=content_item_id,
        variant_id=variant_id, what="asset",
    )
    conn.execute(
        "UPDATE content_variants SET asset_path = %s, caption_text = %s, "
        "attribution_url = %s, qa_json = %s, is_selected = %s, "
        "generation_job_id = %s WHERE id = %s",
        (
            str(signed),
            caption,
            attribution_url,
            _json(verdicts),
            selected,
            generation_job_id,
            variant_id,
        ),
    )
    conn.execute(
        "UPDATE generation_jobs SET status = 'completed', completed_at = now(), "
        "cost_usd = %s WHERE id = %s",
        (Decimal("0"), generation_job_id),
    )

    return {
        "variant_id": variant_id,
        "generation_job_id": generation_job_id,
        "generation_job_ids": [generation_job_id],
        "job_id": None,
        "job_ids": [],
        "kind": "image",
        "asset_path": str(signed),
        "cover_path": None,
        "duration_s": None,
        "qa_json": verdicts,
        "is_selected": selected,
        "credits": Decimal("0"),
        "cost_usd": Decimal("0"),
    }


#: `generation_jobs.model` for a cut made from a real screen recording.
EXPLAINER_JOB_TYPE = "explainer_cut"

#: The BODY floor for a hook-first cut, and the one place in this system where
#: an `[E]` rule is deliberately not applied. It needs the whole argument.
#:
#: `assembly.MIN_DURATION_S` is 15.0 and carries an `[E]` tag: "engagement peaks
#: at 15-30s". That is a claim about PERFORMANCE, not about correctness, and it
#: was written for assembled multi-clip cuts where the length is a choice.
#:
#: Here it is not a choice. Two of ClickBid's four approved recordings have
#: 9-second windows, and on 2026-09-24 the seconds on either side were opened
#: frame by frame to see whether the review could be widened. They cannot:
#: 0-10s of `...12.45.23` and 0-8s of `...12.45.28` show the live offer grid
#: carrying a tile named "Mega Casino Fortune Slot" and an AvaTrade offer
#: reading "earn up to $91.00 - make your first trade of at least $100", and
#: 20-22s is a third-party App Store listing. The first is refused by this
#: asset's `casino_word_policy`, the second is a financial claim on the asset
#: whose documented failure mode is income claims, and the third contradicts
#: "there is no app".
#:
#: So the binding constraint is COMPLIANCE and the floor it collides with is a
#: PREFERENCE. Holding 15.0 would refuse half the approved video inventory in
#: order to honour an engagement heuristic -- and the eight 12-second cuts the
#: operator reviewed and scheduled on 2026-09-24 are already in the calendar.
#:
#: 10.0, not 3.0: the platform minimum is 3 seconds, and dropping to it would
#: replace a considered floor with no floor at all. 10.0 admits every approved
#: window (9s + a 3s hook = 12s) and still refuses anything genuinely thin.
#:
#: THE `[E]` CLAIM IS NOT WEAKENED BY THIS and must not be restated as though it
#: were. 15-30s remains what the evidence says; this lane is an exception with a
#: named cause, and the right fix is a recording whose safe stretch is longer.
HOOKED_MIN_DURATION_S = 10.0


def generate_explainer_variant(
    conn: Any,
    *,
    content_item_id: int,
    brand_kit: BrandKit,
    recording: pathlib.Path,
    window: tuple[float, float],
    hook: pathlib.Path | None = None,
    hook_text: str | None = None,
    headline: str | None = None,
    cta: str | None = None,
    caption_lines: Sequence[str] = (),
    caption: str | None = None,
    platform: str | None = None,
    attribution_url: str | None = None,
    label: str = "v1",
    classifier: Callable[..., Any] | None = None,
    sandbox_personas: Sequence[PersonaRecord] | None = None,
    sandbox_classifier: Callable[..., Any] | None = None,
    work_dir: pathlib.Path | None = None,
    max_seconds: float = assembly.MAX_DURATION_S,
) -> dict[str, Any]:
    """
    A video post whose content IS the operator's screen recording.

    OPERATOR, 2026-09-20: "you can use these videos not just inside a phone but
    as a standalone video for explainer videos."

    The puzzle card's argument, on the video lane: the most convincing thing
    this system can show is the product actually working, and it does not need a
    generated scene wrapped around it. A rules tutorial -- melds, deadwood,
    forming words from a letter set -- explains the game better than any
    photograph of somebody holding a phone, and costs no generation credits.

    WHAT IS REUSED RATHER THAN REBUILT. `assembly.assemble` already scales and
    PADS any source into 1080x1920 (`force_original_aspect_ratio=decrease`, then
    pad), so a 2.21:1 landscape recording letterboxes into a 9:16 frame with no
    new video code -- and it already burns captions, cuts the cover frame and
    enforces the duration bounds. The cut is one clip instead of several; every
    other step is the one the vendor lane takes.

    THE WINDOW IS REQUIRED, for `gameplay_video.RecordingNotReviewed`'s reason:
    two of the nine supplied recordings are paid prize wheels, and a lane that
    took a whole file would publish one. The trim happens BEFORE anything else
    touches the bytes, so no unapproved second ever reaches the encoder.

    WITH A `hook`, THIS IS THE STANDING CLICKBID TREATMENT (operator, 2026-09-24
    -- see `generation/treatment.py`). A cached 2-3 second clip is stitched in
    front of the approved window and the cut ships as those two halves and
    nothing else: no reframe, no brand ground, no assembly pass. That is not a
    shortcut, it is the approved artifact -- twenty-four posts in exactly this
    shape were built, opened and approved, and re-encoding the result through
    `assembly` would ship something nobody looked at. The hook branch is
    therefore deliberately SHORTER than the explainer branch rather than
    sharing more of it.

    Both branches end in the same tail, and the two differences that the hook
    forces are both recorded where they happen: the frame the gates judge moves
    past the hook, and the archetype joins the C2PA digest.
    """
    asset_id = _asset_id_for_item(conn, content_item_id)
    _refuse_unsupported_format(conn, content_item_id)

    cap_usd, window_days = settings.get_spend_cap()
    check_spend_cap(conn, asset_id, cap_usd, window_days)

    start, end = window
    if not end > start:
        raise GenerationFailed(
            f"the approved window for {recording.name} is ({start}, {end}), "
            f"which is not a window"
        )
    # BOUNDED BY THE APPROVAL FIRST and the format second. A cut may be shorter
    # than the approved range but never longer, so the clamp is on the window's
    # own length -- taking `max_seconds` from the start of a 9-second approval
    # would run 21 seconds past it.
    seconds = min(end - start, max_seconds)

    # MEASURED ON THE CUT THAT SHIPS, not on the window. With a hook the post
    # is the window PLUS two to three seconds, and checking the window alone
    # refused a 12-second cut for being 9 -- which is the shape of every
    # off-by-a-component bug: the number checked was not the number published.
    if hook is not None:
        from ops.hook_stitch import HOOK_MAX_SECONDS
        from ops.hook_stitch import probe as _probe

        cut_seconds = seconds + min(
            float(_probe(hook)["duration"]), HOOK_MAX_SECONDS
        )
        floor, measured = HOOKED_MIN_DURATION_S, cut_seconds
    else:
        floor, measured = assembly.MIN_DURATION_S, seconds
    if measured < floor:
        raise GenerationFailed(
            f"{recording.name}'s cut would be {measured:.1f}s and the lane's "
            f"floor is {floor:.0f}s. Widen the review or use a different "
            f"recording -- padding it to length would repeat footage to "
            f"satisfy a number."
        )

    work = pathlib.Path(
        work_dir or tempfile.mkdtemp(prefix=f"explainer-{content_item_id}-")
    )
    work.mkdir(parents=True, exist_ok=True)

    variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, qa_json, is_selected) "
        "VALUES (%s, %s, %s, false) RETURNING id",
        (content_item_id, label, "{}"),
    ).fetchone()[0]

    request = {
        "job_type": EXPLAINER_JOB_TYPE,
        "recording": recording.name,
        "window": [start, end],
        "seconds": seconds,
        "hook": hook.name if hook is not None else None,
        "hook_text": hook_text,
        "cost": {"credits": "0", "amount_usd": "0", "why": "operator footage"},
    }
    generation_job_id = conn.execute(
        "INSERT INTO generation_jobs "
        "(variant_id, provider, model, request_json, status, started_at) "
        "VALUES (%s, %s, %s, %s, 'running', now()) RETURNING id",
        (variant_id, LOCAL_PROVIDER, EXPLAINER_JOB_TYPE, _json(request)),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, 'generation', %s, %s)",
        (
            asset_id,
            AGENT_ROLE,
            LOCAL_PROVIDER,
            Decimal("0"),
            f"generation_job:{generation_job_id}",
        ),
    )

    if hook is not None:
        from ops.hook_stitch import probe as _probe
        from ops.hook_stitch import stitch_hook_before

        rendered = stitch_hook_before(
            hook,
            recording,
            work / f"hooked-{variant_id}.mp4",
            # THE APPROVED WINDOW, CLAMPED THE SAME WAY the explainer branch
            # clamps it. `seconds` is already `min(end - start, max_seconds)`,
            # so `start + seconds` can never run past the review even when the
            # format's ceiling is the shorter of the two.
            body_from=start,
            body_to=start + seconds,
            hook_text=hook_text,
            font_path=brand_kit.font_path,
        )
        duration_s = float(_probe(rendered)["duration"])
        # PAST THE HOOK. The stitch caps the hook at 3.0s, so a frame one
        # second into the body is inside the real footage whatever length the
        # vendor returned -- see `qa_gates.run_gates`'s `still_at_s` for why
        # judging the hook frame would be judging the wrong half.
        gate_still_at = min(4.0, max(0.0, duration_s - 0.5))
        cover = qa_gates.video_still(rendered, at_s=gate_still_at)
        # BOTH HALVES, for the duplicate detector only. Four archetypes over
        # one recording share every frame of the body, so a body frame makes
        # them indistinguishable to phash -- measured, at distance 0, on the
        # first run of the approved sixteen. See `qa_gates.video_strip`.
        phash_still = qa_gates.video_strip(
            rendered, at_s=(min(1.0, duration_s / 4), gate_still_at)
        )
    else:
        rendered, cover, duration_s, gate_still_at = _explainer_cut(
            recording,
            work,
            variant_id=variant_id,
            start=start,
            seconds=seconds,
            brand_kit=brand_kit,
            headline=headline,
            cta=cta,
            caption_lines=caption_lines,
        )
        phash_still = None

    rendered = _with_soundtrack(conn, rendered, asset_id=asset_id, seed=str(variant_id))
    # One continuous scene, or a stitched hook then body: effects mark the
    # opening and the closing stretch where the CTA sits.
    rendered = _with_sfx(
        conn, rendered, asset_id=asset_id, content_item_id=content_item_id,
        seed=str(variant_id), shot_durations=_open_and_close(duration_s),
    )

    verdicts = qa_gates.run_gates(
        rendered,
        conn=conn,
        asset_id=asset_id,
        caption=caption,
        platform=platform,
        asset_slug=(
            _asset_slug_for_id(conn, asset_id) if caption is not None else None
        ),
        classifier=classifier,
        brand_colors=", ".join(f"{k}={v}" for k, v in brand_kit.palette.items()),
        # Nothing asked a model to render text, so there is no request for D-68
        # to compare pixels against. The words on screen are the GAME's own.
        expected_text=None,
        still_at_s=gate_still_at,
        phash_still=phash_still,
    )
    selected = qa_gates.all_passed(verdicts)

    # The panel judges a video from its COVER STILL -- it cannot open an mp4,
    # and every sandbox verdict recorded for a video before that was understood
    # was an artifact of handing it one.
    sandbox_run = run_sandbox(
        variant_id,
        cover,
        default_panel() if sandbox_personas is None else sandbox_personas,
        conn=conn,
        asset_id=asset_id,
        classifier=sandbox_classifier,
        caption=caption,
        kind="video",
    )
    if sandbox_run.aggregate is not None:
        verdicts[SANDBOX_KEY] = qa_json_entry(sandbox_run.aggregate)

    # D-69 DOES fire here. Video is a blocking lane, and this lane produces
    # video -- a unanimous panel reject stops it exactly as it stops a generated
    # cut. The footage being real does not make it the right post.
    if blocks_publication(sandbox_run.aggregate, kind="video"):
        selected = False
        verdicts[SANDBOX_BLOCK_KEY] = {
            "blocked": True,
            "lane": "video",
            "n_reject": sandbox_run.aggregate.n_reject,
            "n_personas": sandbox_run.aggregate.n_personas,
            "rank_score": sandbox_run.aggregate.rank_score,
            "rule": "unanimous panel reject on a blocking lane (D-69)",
        }

    signed = c2pa_embed.embed_manifest(
        rendered,
        work / f"final-{variant_id}{rendered.suffix}",
        model=EXPLAINER_JOB_TYPE,
        # The provenance of this cut is the FILE and the seconds taken from it,
        # which is the whole of what it is. A prompt digest would point at a
        # prompt nobody wrote. With a hook, the archetype is part of what the
        # cut IS -- two posts differing only in their opener would otherwise
        # carry identical provenance.
        prompt_digest=c2pa_embed.digest_prompt(
            f"{EXPLAINER_JOB_TYPE}:{recording.name}:{start}:{end}:{seconds}"
            + (f":hook={hook.stem}:{hook_text or ''}" if hook is not None else "")
        ),
    )

    # Durable before recorded -- see `DURABLE_VARIANT_DIR`.
    signed = _persist_durable(
        conn, signed, content_item_id=content_item_id,
        variant_id=variant_id, what="asset",
    )
    _durable_cover = _persist_durable(
        conn, cover, content_item_id=content_item_id,
        variant_id=variant_id, what="cover",
    )
    conn.execute(
        "UPDATE content_variants SET asset_path = %s, cover_path = %s, "
        "caption_text = %s, attribution_url = %s, qa_json = %s, is_selected = %s, "
        "generation_job_id = %s WHERE id = %s",
        (
            str(signed),
            str(_durable_cover) if _durable_cover else None,
            caption,
            attribution_url,
            _json(verdicts),
            selected,
            generation_job_id,
            variant_id,
        ),
    )
    conn.execute(
        "UPDATE generation_jobs SET status = 'completed', completed_at = now(), "
        "cost_usd = %s WHERE id = %s",
        (Decimal("0"), generation_job_id),
    )

    return {
        "variant_id": variant_id,
        "generation_job_id": generation_job_id,
        "generation_job_ids": [generation_job_id],
        "job_id": None,
        "job_ids": [],
        "kind": "video",
        "asset_path": str(signed),
        "cover_path": str(cover) if cover else None,
        "duration_s": duration_s,
        "qa_json": verdicts,
        "is_selected": selected,
        "credits": Decimal("0"),
        "cost_usd": Decimal("0"),
    }


def _with_soundtrack(conn: Any, rendered: pathlib.Path, *, asset_id: int, seed: str) -> pathlib.Path:
    """
    The rendered video with its soundtrack (`generation.soundtrack`), or the
    video unchanged when the brand has none or the mix fails. Operator
    2026-10-08: every video post, every brand, every channel gets music.

    Mixed BEFORE the gates, so the spec gate judges the file that ships and
    C2PA signs it. Recorded as an event; never a reason to lose the post.
    """
    from generation import soundtrack

    row = conn.execute("SELECT slug FROM assets WHERE id = %s", (asset_id,)).fetchone()
    if row is None:
        return rendered
    out = rendered.with_name(f"{rendered.stem}-music{rendered.suffix}")
    info = soundtrack.add(rendered, out, asset_slug=str(row[0]), seed=seed)
    if info is None:
        return rendered
    _log_event(conn, "generation.soundtrack", asset_id=asset_id, variant_seed=seed, **info)
    return out


def _open_and_close(duration_s: float, tail_s: float = 2.5) -> list[float]:
    """Two segments for a one-scene video: the body, then the closing CTA stretch."""
    total = max(0.0, float(duration_s))
    tail = min(tail_s, total / 2)
    return [total - tail, tail] if total > 0 else []


def _cut_segments(result: dict[str, Any], plan: Any) -> list[float]:
    """
    The cut lane's segments for `sfx.cues`: hook, gameplay, late gameplay, end
    card. The body is split three-quarters in so the payoff cue lands late in
    the play rather than on the first gameplay frame.
    """
    hook_s = float(result.get("hook_s") or plan.hook_dur)
    body_s = float(result.get("body_s") or plan.body_dur)
    end_s = float(result.get("end_s") or 3.0)
    return [hook_s, body_s * 0.75, body_s * 0.25, end_s]


def _with_sfx(
    conn: Any,
    rendered: pathlib.Path,
    *,
    asset_id: int,
    content_item_id: int,
    seed: str,
    shot_durations: Sequence[float],
) -> pathlib.Path:
    """
    The video with its beat sound effects (`generation.sfx`), or unchanged.

    Operator 2026-10-26: hook, transition, payoff and CTA samples on UGC posts;
    2026-10-28: on every video lane (`families: ["*"]` in
    `config/assets/sfx.yaml`). Each lane passes its own segment lengths. One
    query for the family and the slug together. Recorded as an event; never a
    reason to lose the post.
    """
    if not shot_durations:
        return rendered
    from generation import sfx

    row = conn.execute(
        "SELECT a.slug, ca.template_id FROM content_items i "
        "JOIN assets a ON a.id = i.asset_id "
        "LEFT JOIN content_attributes ca ON ca.content_item_id = i.id "
        "WHERE i.id = %s",
        (content_item_id,),
    ).fetchone()
    if row is None or not sfx.applies_to(row[1]):
        return rendered
    out = rendered.with_name(f"{rendered.stem}-sfx{rendered.suffix}")
    info = sfx.add(rendered, out, asset_slug=str(row[0]), seed=seed, shot_durations=shot_durations)
    if info is None:
        return rendered
    _log_event(conn, "generation.sfx", asset_id=asset_id, variant_seed=seed, **info)
    return out


def generate_cut_variant(
    conn: Any,
    *,
    content_item_id: int,
    brand_kit: BrandKit,
    plan: Any,
    asset_slug: str,
    caption: str,
    platform: str,
    attribution_url: str,
    classifier: Callable[..., Any] | None = None,
    sandbox_personas: Sequence[PersonaRecord] | None = None,
    sandbox_classifier: Callable[..., Any] | None = None,
    work_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """
    A Gin Rummy Super video built by the operator's renderer (`generation.grs_cut`).

    OPERATOR, 2026-10-04: the hook -> gameplay -> QR end card strategy in
    `GRS_VIDEO_SYSTEM_PROMPT.md` is the asset's default for every video post.

    The explainer's hook branch with the operator's renderer in place of
    `stitch_hook_before`, and the same tail: gates on a frame PAST the hook,
    phash on a strip of BOTH halves (one body under several hooks is otherwise
    one post to phash -- measured on the ClickBid set), the sandbox on the
    cover, C2PA as the last write, durable before recorded. Zero cost: the hook
    is licensed stock and the body is the operator's recording.

    The QR is DECODED inside `grs_cut.render` and must equal `attribution_url`;
    a mismatch raises, because a post whose code scans to the wrong link (or to
    nothing) is wrong in a way no picture gate can see.
    """
    from generation import grs_cut

    asset_id = _asset_id_for_item(conn, content_item_id)
    _refuse_unsupported_format(conn, content_item_id)

    cap_usd, window_days = settings.get_spend_cap()
    check_spend_cap(conn, asset_id, cap_usd, window_days)

    work = pathlib.Path(work_dir or tempfile.mkdtemp(prefix=f"cut-{content_item_id}-"))
    work.mkdir(parents=True, exist_ok=True)

    variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, qa_json, is_selected) "
        "VALUES (%s, %s, %s, false) RETURNING id",
        (content_item_id, plan.key[:60], "{}"),
    ).fetchone()[0]

    request = {
        "job_type": grs_cut.CUT_JOB_TYPE,
        "plan": plan.key,
        "recording": plan.recording.name,
        "window": [plan.body_start, plan.body_start + plan.body_dur],
        "hook": plan.hook.path.name,
        "hook_id": plan.hook.hook_id,
        "hook_text": plan.hook.text,
        "headline": plan.headline,
        "story": plan.story,
        "cost": {"credits": "0", "amount_usd": "0", "why": "stock hook + operator footage"},
    }
    generation_job_id = conn.execute(
        "INSERT INTO generation_jobs "
        "(variant_id, provider, model, request_json, status, started_at) "
        "VALUES (%s, %s, %s, %s, 'running', now()) RETURNING id",
        (variant_id, LOCAL_PROVIDER, grs_cut.CUT_JOB_TYPE, _json(request)),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, 'generation', %s, %s)",
        (
            asset_id,
            AGENT_ROLE,
            LOCAL_PROVIDER,
            Decimal("0"),
            f"generation_job:{generation_job_id}",
        ),
    )

    rendered = work / f"cut-{variant_id}.mp4"
    result = grs_cut.render(
        plan, asset_slug=asset_slug, link=attribution_url, out=rendered
    )
    duration_s = float(result["seconds"])
    hook_s = float(result.get("hook_s") or plan.hook_dur)
    # PAST THE HOOK, a second into the real footage: the gates judge the game,
    # not a stock clip -- `generate_explainer_variant`'s reasoning.
    gate_still_at = min(hook_s + 1.0, max(0.0, duration_s - 0.5))
    cover = qa_gates.video_still(rendered, at_s=gate_still_at)
    phash_still = qa_gates.video_strip(
        rendered, at_s=(min(hook_s / 2, 1.0), gate_still_at)
    )

    rendered = _with_soundtrack(conn, rendered, asset_id=asset_id, seed=str(variant_id))
    # Hook, gameplay, late gameplay, end card: the payoff effect lands late in
    # the play, where the QR badge and the last beat caption sit, and the CTA
    # effect on the end card.
    rendered = _with_sfx(
        conn, rendered, asset_id=asset_id, content_item_id=content_item_id,
        seed=str(variant_id), shot_durations=_cut_segments(result, plan),
    )

    verdicts = qa_gates.run_gates(
        rendered,
        conn=conn,
        asset_id=asset_id,
        caption=caption,
        platform=platform,
        asset_slug=asset_slug,
        classifier=classifier,
        brand_colors=", ".join(f"{k}={v}" for k, v in brand_kit.palette.items()),
        # The words on screen were set by the asset record, not asked of a
        # model, so D-68 has no request to compare against.
        expected_text=None,
        still_at_s=gate_still_at,
        phash_still=phash_still,
    )
    verdicts["qr_scan"] = {"passed": True, "link": attribution_url}
    selected = qa_gates.all_passed(verdicts)

    sandbox_run = run_sandbox(
        variant_id,
        cover,
        default_panel() if sandbox_personas is None else sandbox_personas,
        conn=conn,
        asset_id=asset_id,
        classifier=sandbox_classifier,
        caption=caption,
        kind="video",
    )
    if sandbox_run.aggregate is not None:
        verdicts[SANDBOX_KEY] = qa_json_entry(sandbox_run.aggregate)
    if blocks_publication(sandbox_run.aggregate, kind="video"):
        selected = False
        verdicts[SANDBOX_BLOCK_KEY] = {
            "blocked": True,
            "lane": "video",
            "n_reject": sandbox_run.aggregate.n_reject,
            "n_personas": sandbox_run.aggregate.n_personas,
            "rank_score": sandbox_run.aggregate.rank_score,
            "rule": "unanimous panel reject on a blocking lane (D-69)",
        }

    signed = c2pa_embed.embed_manifest(
        rendered,
        work / f"final-{variant_id}{rendered.suffix}",
        model=grs_cut.CUT_JOB_TYPE,
        prompt_digest=c2pa_embed.digest_prompt(
            f"{grs_cut.CUT_JOB_TYPE}:{plan.key}:{plan.recording.name}:"
            f"{plan.body_start}:{plan.body_dur}:hook={plan.hook.path.name}:"
            f"{plan.hook.text}:{plan.headline}"
        ),
    )

    signed = _persist_durable(
        conn, signed, content_item_id=content_item_id,
        variant_id=variant_id, what="asset",
    )
    _durable_cover = _persist_durable(
        conn, cover, content_item_id=content_item_id,
        variant_id=variant_id, what="cover",
    )
    conn.execute(
        "UPDATE content_variants SET asset_path = %s, cover_path = %s, "
        "caption_text = %s, attribution_url = %s, qa_json = %s, is_selected = %s, "
        "generation_job_id = %s WHERE id = %s",
        (
            str(signed),
            str(_durable_cover) if _durable_cover else None,
            caption,
            attribution_url,
            _json(verdicts),
            selected,
            generation_job_id,
            variant_id,
        ),
    )
    conn.execute(
        "UPDATE generation_jobs SET status = 'completed', completed_at = now(), "
        "cost_usd = %s WHERE id = %s",
        (Decimal("0"), generation_job_id),
    )

    return {
        "variant_id": variant_id,
        "generation_job_id": generation_job_id,
        "generation_job_ids": [generation_job_id],
        "job_id": None,
        "job_ids": [],
        "kind": "video",
        "asset_path": str(signed),
        "cover_path": str(cover) if cover else None,
        "duration_s": duration_s,
        "qa_json": verdicts,
        "is_selected": selected,
        "credits": Decimal("0"),
        "cost_usd": Decimal("0"),
    }


def generate_motion_variant(
    conn: Any,
    *,
    content_item_id: int,
    brand_kit: BrandKit,
    variation: dict[str, Any],
    story: bool,
    asset_slug: str,
    caption: str,
    platform: str,
    attribution_url: str,
    classifier: Callable[..., Any] | None = None,
    sandbox_personas: Sequence[PersonaRecord] | None = None,
    sandbox_classifier: Callable[..., Any] | None = None,
    work_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """
    A ClickBid video rendered by the motion engine (`generation.clickbid_motion`).

    OPERATOR, 2026-10-06: the motion explainer is "the new format for clickbid
    video posts". `generate_cut_variant`'s shape: spend cap first, a variant
    and a LOCAL generation job, a zero-cost ledger row (nothing is bought -- the
    frames are drawn here and any opening clip is licensed stock), the render,
    then the gates on a frame PAST the hook, phash on a STRIP (the fifteen
    variations share layouts; one frame per cut would collapse them), the
    sandbox on the cover, C2PA as the last write, durable before recorded.

    The variation is validated again inside `render` -- compliance terms on
    every on-screen word, figures <= $10, the disclaimer whenever a "$" shows
    -- so a YAML edit made after the item was planned cannot slip past.
    """
    from generation import clickbid_motion as motion

    asset_id = _asset_id_for_item(conn, content_item_id)
    _refuse_unsupported_format(conn, content_item_id)

    cap_usd, window_days = settings.get_spend_cap()
    check_spend_cap(conn, asset_id, cap_usd, window_days)

    cfg = motion.config(asset_slug)
    if not cfg:
        raise motion.MotionUnavailable(f"{asset_slug} has no video_motion block")

    work = pathlib.Path(work_dir or tempfile.mkdtemp(prefix=f"motion-{content_item_id}-"))
    work.mkdir(parents=True, exist_ok=True)
    key = f"{motion.template_id(variation['id'])}:{variation.get('style')}{':story' if story else ''}"

    variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, qa_json, is_selected) "
        "VALUES (%s, %s, %s, false) RETURNING id",
        (content_item_id, key[:60], "{}"),
    ).fetchone()[0]

    request = {
        "job_type": motion.JOB_TYPE,
        "variation": variation["id"],
        "slug": variation.get("slug"),
        "style": variation.get("style"),
        "story": story,
        "hook": variation.get("hook"),
        "cost": {"credits": "0", "amount_usd": "0", "why": "local render + licensed stock hook"},
    }
    generation_job_id = conn.execute(
        "INSERT INTO generation_jobs "
        "(variant_id, provider, model, request_json, status, started_at) "
        "VALUES (%s, %s, %s, %s, 'running', now()) RETURNING id",
        (variant_id, LOCAL_PROVIDER, motion.JOB_TYPE, _json(request)),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, 'generation', %s, %s)",
        (
            asset_id,
            AGENT_ROLE,
            LOCAL_PROVIDER,
            Decimal("0"),
            f"generation_job:{generation_job_id}",
        ),
    )

    rendered = work / f"motion-{variant_id}.mp4"
    result = motion.render(variation, cfg, rendered, story=story)
    duration_s = float(result["seconds"])
    gate_still_at, strip_at = motion.gate_times(variation, cfg, story=story)
    cover = qa_gates.video_still(rendered, at_s=gate_still_at)
    phash_still = qa_gates.video_strip(rendered, at_s=strip_at)

    rendered = _with_soundtrack(conn, rendered, asset_id=asset_id, seed=str(variant_id))
    # The motion cut's own scenes, in the order they play.
    rendered = _with_sfx(
        conn, rendered, asset_id=asset_id, content_item_id=content_item_id,
        seed=str(variant_id),
        shot_durations=[s.dur for s in motion.timeline(variation, cfg, story=story)],
    )

    verdicts = qa_gates.run_gates(
        rendered,
        conn=conn,
        asset_id=asset_id,
        caption=caption,
        platform=platform,
        asset_slug=asset_slug,
        classifier=classifier,
        brand_colors=", ".join(f"{k}={v}" for k, v in brand_kit.palette.items()),
        # Every on-screen word comes from the asset record and was checked by
        # `validate_variation`; there is no model request to compare against.
        expected_text=None,
        still_at_s=gate_still_at,
        phash_still=phash_still,
        # 256 bits: these are TEMPLATED renders, `PHASH_TEMPLATE_HASH_SIZE`'s
        # case. Separation of all fifteen measured in tests/test_clickbid_motion.
        phash_hash_size=qa_gates.PHASH_TEMPLATE_HASH_SIZE,
    )
    verdicts["motion"] = {
        "passed": True,
        "variation": variation["id"],
        "story": story,
        "shows_money": result["shows_money"],
        "disclaimer_s": round(motion.disclaimer_seconds(variation, cfg, story=story), 2),
        "stock_hooks": [h["hook_id"] for h in result["stock_hooks"]],
    }
    selected = qa_gates.all_passed(verdicts)

    sandbox_run = run_sandbox(
        variant_id,
        cover,
        default_panel() if sandbox_personas is None else sandbox_personas,
        conn=conn,
        asset_id=asset_id,
        classifier=sandbox_classifier,
        caption=caption,
        kind="video",
    )
    if sandbox_run.aggregate is not None:
        verdicts[SANDBOX_KEY] = qa_json_entry(sandbox_run.aggregate)
    if blocks_publication(sandbox_run.aggregate, kind="video"):
        selected = False
        verdicts[SANDBOX_BLOCK_KEY] = {
            "blocked": True,
            "lane": "video",
            "n_reject": sandbox_run.aggregate.n_reject,
            "n_personas": sandbox_run.aggregate.n_personas,
            "rank_score": sandbox_run.aggregate.rank_score,
            "rule": "unanimous panel reject on a blocking lane (D-69)",
        }

    signed = c2pa_embed.embed_manifest(
        rendered,
        work / f"final-{variant_id}{rendered.suffix}",
        model=motion.JOB_TYPE,
        prompt_digest=c2pa_embed.digest_prompt(
            f"{motion.JOB_TYPE}:{key}:"
            + json.dumps(variation, sort_keys=True, default=str)
        ),
    )

    signed = _persist_durable(
        conn, signed, content_item_id=content_item_id,
        variant_id=variant_id, what="asset",
    )
    _durable_cover = _persist_durable(
        conn, cover, content_item_id=content_item_id,
        variant_id=variant_id, what="cover",
    )
    conn.execute(
        "UPDATE content_variants SET asset_path = %s, cover_path = %s, "
        "caption_text = %s, attribution_url = %s, qa_json = %s, is_selected = %s, "
        "generation_job_id = %s WHERE id = %s",
        (
            str(signed),
            str(_durable_cover) if _durable_cover else None,
            caption,
            attribution_url,
            _json(verdicts),
            selected,
            generation_job_id,
            variant_id,
        ),
    )
    conn.execute(
        "UPDATE generation_jobs SET status = 'completed', completed_at = now(), "
        "cost_usd = %s WHERE id = %s",
        (Decimal("0"), generation_job_id),
    )

    return {
        "variant_id": variant_id,
        "generation_job_id": generation_job_id,
        "generation_job_ids": [generation_job_id],
        "job_id": None,
        "job_ids": [],
        "kind": "video",
        "asset_path": str(signed),
        "cover_path": str(cover) if cover else None,
        "duration_s": duration_s,
        "qa_json": verdicts,
        "is_selected": selected,
        "credits": Decimal("0"),
        "cost_usd": Decimal("0"),
    }


TEMPLATE_JOB_TYPE = "grs_template"


def generate_template_variant(
    conn: Any,
    *,
    content_item_id: int,
    brand_kit: BrandKit,
    built: Any,
    asset_slug: str,
    caption: str,
    platform: str,
    attribution_url: str | None,
    classifier: Callable[..., Any] | None = None,
    sandbox_personas: Sequence[PersonaRecord] | None = None,
    sandbox_classifier: Callable[..., Any] | None = None,
    work_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """
    A Gin Rummy Super drawn template post: one still, or a 2-10 slide carousel.

    OPERATOR, 2026-10-06 -- see `generation.grs_image_lane`. Drawn from the
    brand kit, so zero cost and no model render; every number on a card was
    computed (`generation.gin_rules`), never generated.

    EVERY SLIDE IS GATED AND SIGNED. A carousel publishes every slide, so each
    one passes spec / phash / vision_qa / safety on its own and carries its own
    C2PA manifest (REQ-002 -- the publish path verifies each before uploading
    any). phash hashes each slide's CHANGING region at the template hash size;
    a drawn layout hashed whole is the layout, not the post (`PHASH_REGION`).
    The sandbox panel judges the cover, which is what the feed shows first.

    `asset_path` is slide 1. A carousel also writes `media_paths` -- every slide
    in order, slide 1 first (migration 036); single stills leave it NULL so
    every single-media reader behaves exactly as before.
    """
    asset_id = _asset_id_for_item(conn, content_item_id)
    cap_usd, window_days = settings.get_spend_cap()
    check_spend_cap(conn, asset_id, cap_usd, window_days)

    work = pathlib.Path(work_dir or tempfile.mkdtemp(prefix=f"tpl-{content_item_id}-"))
    work.mkdir(parents=True, exist_ok=True)
    label = f"{built.template}:{built.key}"[:60]
    variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, qa_json, is_selected) "
        "VALUES (%s, %s, %s, false) RETURNING id",
        (content_item_id, label, "{}"),
    ).fetchone()[0]
    request = {
        "job_type": TEMPLATE_JOB_TYPE,
        "template": built.template,
        "key": built.key,
        "slides": len(built.slides),
        "cost": {"credits": "0", "amount_usd": "0", "why": "drawn from the brand kit"},
    }
    generation_job_id = conn.execute(
        "INSERT INTO generation_jobs "
        "(variant_id, provider, model, request_json, status, started_at) "
        "VALUES (%s, %s, %s, %s, 'running', now()) RETURNING id",
        (variant_id, LOCAL_PROVIDER, TEMPLATE_JOB_TYPE, _json(request)),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, 'generation', %s, %s)",
        (asset_id, AGENT_ROLE, LOCAL_PROVIDER, Decimal("0"), f"generation_job:{generation_job_id}"),
    )

    brand_colors = ", ".join(f"{k}={v}" for k, v in brand_kit.palette.items())
    slide_verdicts: list[dict[str, Any]] = []
    for index, (slide, still) in enumerate(zip(built.slides, built.phash_stills)):
        slide_verdicts.append(
            qa_gates.run_gates(
                slide,
                conn=conn,
                asset_id=asset_id,
                # The caption judges once, with the cover; it is one caption.
                caption=caption if index == 0 else None,
                platform=platform,
                asset_slug=asset_slug if index == 0 else None,
                classifier=classifier,
                brand_colors=brand_colors,
                expected_text=None,
                phash_still=still,
                phash_hash_size=qa_gates.PHASH_TEMPLATE_HASH_SIZE,
                vision_notes=built.extra.get("vision_notes"),
            )
        )
    verdicts = dict(slide_verdicts[0])
    if built.carousel:
        verdicts["slides"] = slide_verdicts
    if built.extra:
        verdicts["template_extra"] = built.extra
    selected = all(qa_gates.all_passed(v) for v in slide_verdicts)

    cover = built.slides[0]
    sandbox_run = run_sandbox(
        variant_id,
        cover,
        default_panel() if sandbox_personas is None else sandbox_personas,
        conn=conn,
        asset_id=asset_id,
        classifier=sandbox_classifier,
        caption=caption,
        kind="image",
    )
    if sandbox_run.aggregate is not None:
        verdicts[SANDBOX_KEY] = qa_json_entry(sandbox_run.aggregate)
    if blocks_publication(sandbox_run.aggregate, kind="image"):
        selected = False
        verdicts[SANDBOX_BLOCK_KEY] = {
            "blocked": True,
            "lane": "image",
            "n_reject": sandbox_run.aggregate.n_reject,
            "n_personas": sandbox_run.aggregate.n_personas,
            "rank_score": sandbox_run.aggregate.rank_score,
            "rule": "unanimous panel reject on a blocking lane (D-69)",
        }

    durable: list[pathlib.Path] = []
    for index, slide in enumerate(built.slides):
        signed = c2pa_embed.embed_manifest(
            slide,
            work / f"final-{variant_id}-{index + 1}{slide.suffix}",
            model=TEMPLATE_JOB_TYPE,
            prompt_digest=c2pa_embed.digest_prompt(
                f"{TEMPLATE_JOB_TYPE}:{built.template}:{built.key}:slide{index + 1}"
            ),
        )
        durable.append(
            _persist_durable(
                conn, signed, content_item_id=content_item_id, variant_id=variant_id,
                what="asset" if index == 0 else f"slide{index + 1}",
            )
        )
    conn.execute(
        "UPDATE content_variants SET asset_path = %s, cover_path = NULL, caption_text = %s, "
        "attribution_url = %s, qa_json = %s, is_selected = %s, generation_job_id = %s "
        "WHERE id = %s",
        (str(durable[0]), caption, attribution_url, _json(verdicts), selected,
         generation_job_id, variant_id),
    )
    if built.carousel:
        conn.execute(
            "UPDATE content_variants SET media_paths = %s WHERE id = %s",
            (_json([str(p) for p in durable]), variant_id),
        )
    conn.execute(
        "UPDATE generation_jobs SET status = 'completed', completed_at = now(), "
        "cost_usd = %s WHERE id = %s",
        (Decimal("0"), generation_job_id),
    )
    return {
        "variant_id": variant_id,
        "generation_job_id": generation_job_id,
        "generation_job_ids": [generation_job_id],
        "job_id": None,
        "job_ids": [],
        "kind": "image",
        "asset_path": str(durable[0]),
        "media_paths": [str(p) for p in durable] if built.carousel else None,
        "cover_path": None,
        "qa_json": verdicts,
        "is_selected": selected,
        "credits": Decimal("0"),
        "cost_usd": Decimal("0"),
    }


def _explainer_cut(
    recording: pathlib.Path,
    work: pathlib.Path,
    *,
    variant_id: int,
    start: float,
    seconds: float,
    brand_kit: BrandKit,
    headline: str | None,
    cta: str | None,
    caption_lines: Sequence[str],
) -> tuple[pathlib.Path, pathlib.Path | None, float | None, float | None]:
    """
    The un-hooked branch: trim, reframe onto brand ground, assemble.

    Lifted out of `generate_explainer_variant` when the hook branch was added,
    so the two ways of making the bytes sit side by side and the ONE tail --
    gates, sandbox, C2PA, durable, write -- is written once. Nothing in it
    changed in the move.
    """
    trimmed = gameplay_video.trim(
        recording, work / f"cut-{variant_id}.mp4", start=start, seconds=seconds
    )

    # REFRAMED before assembly, not after. A 2.21:1 recording scaled into 9:16
    # leaves about 60% of the canvas empty; `assembly` would pad that with
    # black, which publishes correctly and reads as a clip somebody forgot to
    # crop. Here the space gets a job -- brand ground, the hook above the
    # footage, the call to action below -- and assembly then passes a frame that
    # is already the target size straight through.
    framed = gameplay_video.reframe(
        trimmed,
        work / f"framed-{variant_id}.mp4",
        width=assembly.TARGET_WIDTH,
        height=assembly.TARGET_HEIGHT,
        ground=brand_kit.role_color("ground_dark", "#101014"),
        hook=headline,
        cta=cta,
        font_path=brand_kit.font_path,
    )

    plan = assembly.AssemblyPlan(
        clips=(framed,),
        hook_index=0,
        audio_source=assembly.SILENT,
        captions=(),
        cover_ts=min(1.0, seconds / 2),
        font_path=brand_kit.font_path,
    )
    if caption_lines:
        plan = dataclasses.replace(
            plan,
            captions=assembly.even_caption_windows(list(caption_lines), seconds),
        )
    assembled = assembly.assemble(
        plan, work / f"explainer-{variant_id}.mp4", work_dir=work / "assembly"
    )
    # COVER FROM `assembly`, not from a frame grab: it cuts the cover at
    # `cover_ts` as part of the same pass, so the still and the cut cannot
    # disagree about what the post opens on.
    #
    # `None` for the gate frame means `VIDEO_STILL_TS` -- this branch produces
    # one continuous scene, so there is no wrong half to avoid.
    return assembled.video, assembled.cover, assembled.duration_s, None


# ---------------------------------------------------------------------------
# Resume: reading a variant's work back off the durable rows
# ---------------------------------------------------------------------------


def _variant_context(**fields: Any) -> dict[str, Any]:
    """
    The JSON-safe replay record for one variant's generation.

    Built from `generate_variant`'s OWN parameter values by keyword, so it
    cannot describe arguments the function does not take. `params` (the vendor
    passthrough: aspect_ratio, quality, ...) is nested rather than flattened, so
    replaying is an unambiguous `**context.pop("params")` rather than a guess
    about which top-level keys were extras.
    """
    context = dict(fields)
    audio_path = context.get("audio_path")
    context["audio_path"] = str(audio_path) if audio_path is not None else None
    context["clip_prompts"] = (
        list(context["clip_prompts"]) if context.get("clip_prompts") else None
    )
    context["caption_lines"] = list(context.get("caption_lines") or ())
    context["params"] = dict(context.get("params") or {})
    return context


def _existing_jobs(
    conn: Any, variant_id: int, *, model: str | None = None
) -> list[dict[str, Any]]:
    """
    A variant's `generation_jobs` rows, oldest first, with their handles.

    Ordered by id, which is the submit order -- clip 0 is the hook. That
    ordering is what lets a resume line rows up against prompts positionally,
    and it holds because the ids are IDENTITY values assigned in the loop.

    `model` NARROWS the match, and passing it is mandatory anywhere the result
    is zipped against prompts (WR-11 / T-03-23). Positional matching is only
    sound over rows that are all the same KIND of job, and a variant's rows are
    not: `generation/voices.generate_voiceover` writes a `text2speech_v2` row
    against the same `variant_id`. Unfiltered, a variant with a voiceover lines
    clip prompts up against a TTS row and gets one of two outcomes, both wrong.
    Either the fail-closed `len(existing) > len(prompts)` refusal trips on a
    variant that is perfectly resumable, or -- with a shot list long enough to
    absorb the extra row -- an unsubmitted clip is treated as already done and
    the TTS job's audio URL is downloaded as a video clip.

    Latent when it was found: nothing in production calls `generate_voiceover`
    yet. It arms the moment Phase 5 wires the stub, which is why it is fixed
    now rather than filed.

    `model=None` means every row, and exactly one caller wants that:
    `resume_context`, which is looking for a replay record rather than lining
    anything up.
    """
    if model is None:
        rows = conn.execute(
            "SELECT id, status, request_json FROM generation_jobs "
            "WHERE variant_id = %s ORDER BY id",
            (variant_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, status, request_json FROM generation_jobs "
            "WHERE variant_id = %s AND model = %s ORDER BY id",
            (variant_id, model),
        ).fetchall()
    jobs: list[dict[str, Any]] = []
    for job_id, status, request in rows:
        if not isinstance(request, dict):
            request = json.loads(request or "{}")
        jobs.append(
            {
                "id": job_id,
                "status": status,
                "request": request,
                PROVIDER_JOB_ID_KEY: request.get(PROVIDER_JOB_ID_KEY),
            }
        )
    return jobs


def _stored_credits(job: dict[str, Any], variant_id: int | None) -> Decimal:
    """
    The credits this job was priced at, read back verbatim.

    Refuses rather than defaulting to zero. A resumed clip whose cost reads as
    nothing would shrink the variant's total under the cap on every subsequent
    tick -- a breaker that gets weaker the more times a run crashes, which is
    precisely backwards.
    """
    credits = (job["request"].get("cost") or {}).get("credits")
    if credits is None:
        raise GenerationFailed(
            f"generation_jobs {job['id']} (variant {variant_id}) has no recorded "
            f"credit cost, so a resume cannot account for what it already spent."
        )
    return Decimal(str(credits))


def resume_context(conn: Any, variant_id: int) -> dict[str, Any]:
    """
    The `generate_variant` keyword arguments a later tick must replay.

    Splat it straight back in alongside the seams the caller owns:

        generate_variant(conn, resume_variant_id=vid, wait=False,
                         brand_kit=kit, port=port, upload=upload,
                         **resume_context(conn, vid))
    """
    jobs = _existing_jobs(conn, variant_id)
    if not jobs:
        raise LookupError(
            f"variant {variant_id} has no generation_jobs rows, so there is "
            f"nothing to resume."
        )
    # The FIRST ROW CARRYING ONE, not `jobs[0]` (T-03-23). This is the one
    # caller that wants every row -- it is recovering `job_type`, so it cannot
    # filter on it -- and `jobs[0]` assumed the oldest row is a clip row.
    # `generate_voiceover` can write a `text2speech_v2` row for the same variant
    # and, if it ran first, would own the lowest id. The replay record is
    # written by `generate_variant` on its own index-0 row and by nothing else,
    # so looking for the key is both narrower and more honest than trusting
    # position. The refusal below is unchanged in force: no row carrying one is
    # still a hard LookupError, never a reconstructed guess.
    context = next(
        (
            job["request"][VARIANT_CONTEXT_KEY]
            for job in jobs
            if job["request"].get(VARIANT_CONTEXT_KEY)
        ),
        None,
    )
    if not context:
        raise LookupError(
            f"none of variant {variant_id}'s {len(jobs)} generation_jobs rows "
            f"carries a {VARIANT_CONTEXT_KEY!r}. It predates stage-tick resume, "
            f"or it was created by a caller that bypassed generate_variant."
        )
    context = dict(context)
    extra = dict(context.pop("params", None) or {})
    if context.get("audio_path"):
        context["audio_path"] = pathlib.Path(context["audio_path"])
    else:
        context["audio_path"] = None
    return {**context, **extra}


def pending_variants(conn: Any, asset_id: int) -> list[int]:
    """
    Variants of this asset with generation work still in flight, oldest first.

    `asset_path IS NULL` is the completion test rather than `is_selected`,
    because a variant that failed its gates is FINISHED -- it has bytes, a
    qa_json and a deliberate `is_selected = false`. Resuming those would re-run
    the gate models forever on an artifact already judged unpublishable, which
    is a spend loop wearing the costume of a retry.

    `is_exploration` is deliberately absent from this query and from every other
    query in this module. REQ-012's exploration floor is Phase 5's, and a
    generation stage that quietly skipped exploration items would starve the
    floor before the code that enforces it is written.
    """
    rows = conn.execute(
        """
        SELECT DISTINCT v.id
          FROM content_variants v
          JOIN content_items i  ON i.id = v.content_item_id
          JOIN generation_jobs g ON g.variant_id = v.id
         WHERE i.asset_id = %s
           AND v.asset_path IS NULL
           -- 'completed' belongs here, and its absence stranded real work.
           -- A job row says the PROVIDER finished; `asset_path IS NULL` says
           -- WE have not. Between those two facts sits the download-and-
           -- composite step, which is unfinished work by any reading -- so a
           -- variant whose clips all rendered but which crashed before
           -- compositing was invisible to this query and to `_claimable_items`
           -- (which skips items that have a variant) at the same time. Stranded
           -- forever, with the credits already spent. Hit on 2026-09-11 after a
           -- gate call failed mid-flight and reconciliation set five completed
           -- jobs to their true status.
           --
           -- It cannot loop on finished work: `asset_path IS NULL` is still the
           -- completion test, so a composited variant -- including one that
           -- failed its gates and has a deliberate is_selected = false -- drops
           -- out of this query the moment it has bytes.
           AND g.status IN ('submitted', 'running', 'completed')
         ORDER BY v.id
        """,
        (asset_id,),
    ).fetchall()
    return [row[0] for row in rows]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _price(port: Any, job_type: str, scene_prompt: str, *, conn: Any, **params: Any) -> Decimal:
    """
    Ask the port what this costs; fall back to the module-level dry run.

    A fake port supplies its own `cost` so unit tests price without a
    subprocess. There is no static table in either branch -- the prohibition is
    absolute, and a "sensible default" here would be exactly the stale-pricing
    under-count T-03-04 describes.
    """
    if hasattr(port, "cost"):
        return Decimal(str(port.cost(job_type, scene_prompt, **params)))
    return cost_dry_run(job_type, scene_prompt, conn=conn, **params)


# There is deliberately no `_content_uuid` / `_default_upload` here any more.
# They existed to give generation its own storage object key
# (`{item_uuid}-v{variant_id}`) and its own upload step, which put the same
# bytes in the bucket under a DIFFERENT key from the one the publish path uses
# (`{item_uuid}`, `publish/upload._object_key`) and wrote the resulting URL into
# the column both other readers treat as a file path. Both halves are CR-01.
# Generation produces bytes; publish uploads them, once, under the item's own
# key, after approval.


logger = logging.getLogger(__name__)


#: Where a SIGNED, ACCEPTED artifact lives until it is published.
#:
#: THE BUG THIS CLOSES (live, 2026-09-14 to 2026-09-22). Section 7 above already
#: stated the obligation: "these bytes must still be on disk when the operator
#: approves ... Anything that sweeps `work` must exclude the signed artifact or
#: move it somewhere durable first and store THAT path here." Nothing did. The
#: sweeper it anticipated was internal; the one that actually ran is WINDOWS,
#: which cleans `C:\WINDOWS\TEMP` -- the service runs as LocalSystem, so that
#: is where `tempfile.mkdtemp` puts every work dir.
#:
#: Item 30's art was rendered 09-14 for a 09-22 slot. Eight days in temp; the
#: file was gone when the publisher went to upload it, AFTER the operator had
#: approved the post. Publications 50 and 51 failed with `no such asset file`,
#: and REQ-001 correctly forbids an automatic retry, so each needed a human.
#: Every other queued item had the same single copy in the same directory,
#: aging between 1 and 14 days.
#:
#: `generation_stage.REJECTED_VARIANT_DIR` is the sibling of this, and its
#: docstring carries the premise that made the gap invisible: "ONLY REFUSALS
#: ARE KEPT. An approved variant is uploaded and published, so it has a durable
#: home already". It has one AFTER publication. Between generation and publish
#: -- which the calendar plans up to two weeks apart -- it had none, and the
#: one artifact the system intended to keep was the only one it did not copy.
#:
#: ProgramData rather than Supabase storage, deliberately: D-34/35/36 put the
#: upload in the PUBLISH path so that "refused content never gets a public
#: URL", and an upload here would run before approval. This is a local move to
#: a durable disk, which changes no publish semantics at all -- the column
#: still holds a LOCAL PATH, which is what `publish.upload.upload_asset` and
#: `ops.submit.run_submit` both already require.
DURABLE_VARIANT_DIR = (
    pathlib.Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "media-system"
    / "variants"
)


def _persist_durable(
    conn: Any,
    path: Any,
    *,
    content_item_id: int,
    variant_id: int,
    what: str,
) -> Any:
    """
    Copy one artifact out of the volatile work dir. Returns the path to STORE.

    Copies rather than moves: the caller is still mid-function and the gates
    have already read `path`; a move would invalidate anything that looks at it
    again before the transaction closes. The work dir is temporary either way.

    `shutil.copy2` is a BYTE copy, so a C2PA signature survives it intact --
    and `publish.orchestrator._require_provenance` re-verifies the manifest on
    these exact bytes immediately before upload, so a corrupted copy is refused
    at publish rather than posted. That check was written for a different
    threat and happens to cover this one too.

    FALLS BACK rather than raising, and the choice is deliberate. If the copy
    fails, the credits for this render are already spent and the temp path may
    still publish fine if the slot is soon; raising would turn a full disk into
    a destroyed render. But it is NOT silent -- the event is the thing whose
    absence let this run for eight days -- so a failure is greppable and the
    variant is knowingly left where it was.
    """
    if not path:
        return path
    source = pathlib.Path(str(path))
    try:
        if not source.is_file():
            return path
        DURABLE_VARIANT_DIR.mkdir(parents=True, exist_ok=True)
        # Item and variant in the name, for `REJECTED_VARIANT_DIR`'s reason: a
        # human arrives here already knowing both, and a directory of random
        # temp stems would make them search for what they can already name.
        target = DURABLE_VARIANT_DIR / (
            f"item{content_item_id}-variant{variant_id}-{what}{source.suffix}"
        )
        shutil.copy2(source, target)
        return target
    except Exception as exc:  # noqa: BLE001 - a paid render must not be lost
        logger.warning(
            "could not persist %s for variant %s: %s", what, variant_id, exc
        )
        _log_event(
            conn,
            "generation.durable_copy_failed",
            content_item_id=content_item_id,
            variant_id=variant_id,
            what=what,
            source=str(source),
            error=f"{type(exc).__name__}: {exc}",
        )
        return path


def _log_event(conn: Any, category: str, **detail: Any) -> None:
    """
    Forensic event that must never abort the variant it describes.

    Same contract as `qa_gates._log_event` and `compliance._log`: the guarded
    import and the blanket except are both load-bearing. This module's one
    event fires on the D-69 block path, AFTER the credits are spent and BEFORE
    the `content_variants` write that makes the refusal durable -- so a logging
    failure that escaped here would strand a fully-paid variant with 'running'
    job rows, and `pending_variants` would then re-judge it (gates plus the
    whole persona panel) on every tick until a human noticed the spend.
    """
    try:
        from db.client import log_event

        log_event(conn, category, **detail)
    except Exception:  # noqa: BLE001 - diagnostics must not mask the real outcome
        pass


def _json(value: Any) -> str:
    return json.dumps(value, default=str)


def _suffix(url: str) -> str:
    """
    The download's extension, from an allow-list rather than from the URL.

    A result URL is third-party input and its path component is not something to
    hand to the filesystem uncritically. Video suffixes joined the list when the
    video lane landed; an unrecognised one still falls back to `.png`, which is
    wrong for a clip -- but a clip whose URL advertises no known container is
    already a case for the spec gate to refuse, not for this function to guess
    at.
    """
    suffix = pathlib.Path(str(url).split("?", 1)[0]).suffix
    known = (".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".webm", ".m4v")
    return suffix if suffix in known else ".png"


def call_under_credential_watch(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """
    Re-export so a caller outside `higgsfield_cli` cannot be tempted to
    reimplement the watch. Every hf.exe invocation in this package already goes
    through it inside the adapter -- this exists for future callers, not for
    this module.
    """
    return call_with_credential_watch(fn, *args, **kwargs)
