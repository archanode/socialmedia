"""
`generate_variant()`: brief -> model -> composite/assemble -> gates -> C2PA -> upload.

Two lanes, one sequence
------------------------
`kind="image"` generates one still and composites text onto it.
`kind="video"` generates one clip PER SHOT, assembles them into a 15-30s cut
with the hook first and captions burned in, and hands that cut to the same tail.

The lanes diverge for exactly one step -- `compositing.composite_image` versus
`assembly.assemble` -- and share everything before and after it: the REQ-025
brief gate, the REQ-009 ledger-before-the-call ordering, the ambiguous-failure
handling, the five gates, the C2PA embed, the upload and the row updates. That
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

  4. `embed_manifest` is the LAST write and `upload_asset` immediately follows.
     Nothing touches the file in between -- 03-TOOLING-PROBE.md §4 measured that
     a Pillow re-encode after signing leaves `ManifestNotFound`, so a reordering
     here silently publishes unprovenanced bytes while every function still
     returns success.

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
`port`, `classifier` and `upload` default to the real HiggsfieldCLI, the real
Haiku call and Phase 2's `publish.upload.upload_asset`. The parameters exist so
unit tests can drive the whole sequence without the CLI, the SDK or Supabase --
the same `run_submit` precedent Phase 2 established, and the reason the ordering
assertions above can be tested at all.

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
import pathlib
import subprocess
import tempfile
import time
from decimal import Decimal
from typing import Any, Callable, Sequence

import httpx

from config import settings
from db.spend_guard import check_spend_cap
from generation import assembly, c2pa_embed, compositing, qa_gates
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

#: Provider string written to `cost_ledger.provider` and `generation_jobs.provider`.
PROVIDER = "higgsfield"

#: CLAUDE.md's role assignment for generation work.
AGENT_ROLE = "video_producer"

POLL_INTERVAL_S = 6
POLL_TIMEOUT_S = 900


class GenerationFailed(RuntimeError):
    """The job reached a terminal state that was not success, or timed out."""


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


def _asset_id_for_item(conn: Any, content_item_id: int) -> int:
    row = conn.execute(
        "SELECT asset_id FROM content_items WHERE id = %s", (content_item_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"no content_items row with id {content_item_id}")
    return int(row[0])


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
    """
    try:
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
        conn.execute(
            "UPDATE generation_jobs SET status = 'running', request_json = "
            "request_json || %s WHERE id = %s",
            (_json({"submit_response": submitted.get("raw")}), generation_job_id),
        )

        record = _poll_until_done(
            port,
            job_id,
            timeout_s=poll_timeout_s,
            interval_s=poll_interval_s,
            on_record=on_poll_record,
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
    port: Any = None,
    upload: Callable[..., str] | None = None,
    work_dir: pathlib.Path | None = None,
    poll_timeout_s: int = POLL_TIMEOUT_S,
    poll_interval_s: int = POLL_INTERVAL_S,
    on_poll_record: Callable[[dict[str, Any]], None] | None = None,
    **params: Any,
) -> dict[str, Any]:
    """
    Take one brief -- or one shot list -- to a selected `content_variants` row.

    Returns `{"variant_id", "generation_job_id", "generation_job_ids", "job_id",
    "job_ids", "asset_url", "asset_path", "cover_path", "duration_s", "kind",
    "qa_json", "is_selected", "credits", "cost_usd"}`.

    `kind="video"` requires `clip_prompts`: one prompt per shot, each submitted
    and polled separately, then assembled. `hook_clip_index` names which of them
    opens the cut. `caption_lines` are burned in; with no voiceover their
    windows are distributed evenly across the assembled duration.

    `generation_job_id` is the FIRST job (the hook's) so the single-FK column on
    `content_variants` keeps meaning something on both lanes; the complete set
    is `generation_job_ids` and is queryable as
    `SELECT * FROM generation_jobs WHERE variant_id = ...`.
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

    briefs = [build_generation_brief(job_type, prompt, **params) for prompt in prompts]

    asset_id = _asset_id_for_item(conn, content_item_id)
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
    clip_credits = [
        _price(port, job_type, prompt, conn=conn, **params) for prompt in prompts
    ]
    credits = sum(clip_credits, Decimal("0"))
    rate = settings.get_higgsfield_credit_usd_rate()
    cap_usd, window_days = settings.get_spend_cap()
    # Raises SpendCapExceeded / SpendCapNotConfigured. Deliberately uncaught:
    # there is no "proceed anyway" branch, which is what fail-closed means.
    check_spend_cap(conn, asset_id, cap_usd, window_days)

    # cost_ledger.amount_usd is NUMERIC(10,4); quantize here rather than
    # letting the driver round, so the number in the row is the number this
    # code computed and the test can assert on it exactly.
    cost_usd = (credits * rate).quantize(Decimal("0.0001"))

    variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, qa_json, is_selected) "
        "VALUES (%s, %s, %s, false) RETURNING id",
        (content_item_id, label, "{}"),
    ).fetchone()[0]

    generation_job_ids: list[int] = []
    job_ids: list[str] = []
    downloaded: list[pathlib.Path] = []

    for index, (brief, brief_credits) in enumerate(zip(briefs, clip_credits)):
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

        generation_job_id = conn.execute(
            "INSERT INTO generation_jobs "
            "(variant_id, provider, model, request_json, status, started_at) "
            "VALUES (%s, %s, %s, %s, 'submitted', now()) RETURNING id",
            (
                variant_id,
                PROVIDER,
                job_type,
                _json({**brief, "cost": cost_block}),
            ),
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
        assembled = assembly.assemble(
            plan, work / f"cut-{job_id}.mp4", work_dir=work / "assembly"
        )
        rendered = assembled.video
        cover_path = assembled.cover
        duration_s = assembled.duration_s
    else:
        rendered = compositing.composite_image(
            downloaded[0],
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
    )
    selected = qa_gates.all_passed(verdicts)

    # -- 7. C2PA LAST, then upload, with nothing in between ------------------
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

    content_uuid = _content_uuid(conn, content_item_id, variant_id)
    do_upload = upload or _default_upload
    asset_url = do_upload(content_uuid, str(signed))

    # -- 7. Record -----------------------------------------------------------
    # `attribution_url` is stored as PUBLISHED, not recomputed on read (D-51).
    # If the base link is ever rotated or the parameter renamed, a recomputed
    # URL would silently stop matching the one a real human clicked, and the
    # rows it fails to match are historical installs that then attribute to
    # nothing.
    conn.execute(
        "UPDATE content_variants SET asset_path = %s, caption_text = %s, "
        "attribution_url = %s, qa_json = %s, is_selected = %s, "
        "generation_job_id = %s WHERE id = %s",
        (
            asset_url,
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
        "asset_url": asset_url,
        "asset_path": str(signed),
        "cover_path": str(cover_path) if cover_path else None,
        "duration_s": duration_s,
        "qa_json": verdicts,
        "is_selected": selected,
        "credits": credits,
        "cost_usd": cost_usd,
    }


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


def _content_uuid(conn: Any, content_item_id: int, variant_id: int) -> str:
    """
    The storage object key (D-35: the key IS the uuid, nothing in between).

    Per VARIANT, not per item: several variants of one item are several distinct
    objects, and keying on the item would have the second overwrite the first.
    """
    row = conn.execute(
        "SELECT uuid FROM content_items WHERE id = %s", (content_item_id,)
    ).fetchone()
    if row is None or not row[0]:
        raise LookupError(
            f"content_items {content_item_id} has no uuid. The column is NOT "
            f"NULL DEFAULT gen_random_uuid(), so this means the row is missing, "
            f"not that the uuid is optional."
        )
    return f"{row[0]}-v{variant_id}"


def _default_upload(content_uuid: str, file_path: str) -> str:
    from publish.upload import upload_asset

    return upload_asset(content_uuid, file_path)


def _json(value: Any) -> str:
    import json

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
