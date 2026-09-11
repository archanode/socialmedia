r"""
REQ-026: audio whose rights we can actually defend. Generated, or silent.

Why there is no third option
------------------------------
Platform-native music libraries are structurally unusable in this architecture,
and the reason is not caution. TikTok's Commercial Music Library is cleared for
TikTok ONLY, and that clearance is lost the moment the audio is cross-posted or
downloaded for external editing; the full consumer library is personal-use only
for Business accounts, with real copyright-strike exposure `[V]`. This system
cross-posts one creative to three channels by design. So a track that is
perfectly legal on the platform it came from becomes an infringement on the
second channel, which is exactly the kind of exposure that lands after
publication -- when it is no longer removable.

"Trending audio" is worse, not better: the reason it trends is that it is a
commercial recording.

Two shapes, and the type system enforces it
---------------------------------------------
`generation/assembly.py` accepts audio ONLY as `SILENT` or as
`generation_job:<id>`, and refuses anything else at construction. This module is
the sole producer of the second shape -- `generate_voiceover` returns the
`audio_source` string alongside the file, so the rights trace is not a
convention a caller has to remember. It is the only way to obtain a value that
`AssemblyPlan` will accept.

Silence is not a degraded mode
--------------------------------
A silent cut with burned captions is a legitimate publishable variant. Most
feed video is watched muted; captions are the content. Treating silence as a
fallback of last resort is what pushes people toward a music library, so it is
written here as a first-class option and it is the DEFAULT everywhere.

The vendor surface, measured 2026-09-03
-----------------------------------------
`higgsfield voices` is a LISTING verb -- `list` and `get`, nothing that
synthesizes. TTS runs through `generate create` like every other job:

    job_type   text2speech_v2       (`model list --audio`)
    params     prompt, variant, voice_id, voice_type   (all four required)
    variant    elevenlabs | minimax | seed_speech | vibe_voice | cozy_voice
    voice_type preset | element     (`voices list` reports it per voice)

`generate cost text2speech_v2 --prompt "Deal, meld, knock." --variant
elevenlabs --voice-id <preset> --voice-type preset` returned `{"credits": 0.15}`
on this account, so TTS IS available on this tier. The plan anticipated it might
not be; it is, and that is recorded rather than assumed either way.

The ordering rules are `generation/pipeline.py`'s, unchanged
--------------------------------------------------------------
Ledger row BEFORE the platform call, cap checked before any subprocess,
ambiguous submit failures never recorded as definite ones. This module reuses
`pipeline._submit_and_poll` rather than restating them -- a second copy of that
error handling is a second place to get REQ-009 and the reconciliation semantics
subtly wrong, and the reach across for a private name is the same trade
`c2pa_embed._harden` already documents.
"""

from __future__ import annotations

import dataclasses
import pathlib
import tempfile
from decimal import Decimal
from typing import Any

from config import settings
from db.spend_guard import check_spend_cap
from generation.assembly import GENERATION_JOB_PREFIX, SILENT

#: The audio job type. `model list --audio`, 2026-09-03.
TTS_JOB_TYPE = "text2speech_v2"

#: Engine behind `text2speech_v2`. An ENGINEERING DEFAULT, not an evidence
#: claim: no comparison of these five has been run on this asset's copy, and
#: nothing downstream may read the choice as a quality finding.
DEFAULT_TTS_VARIANT = "elevenlabs"

#: `voices list` reports `preset` for built-in voices and `element` for cloned
#: ones. Presets are the rights-simple case: nothing was cloned from anybody.
PRESET_VOICE_TYPE = "preset"

PROVIDER = "higgsfield"

#: CLAUDE.md's role assignment. Audio for a cut is Video Producer's work.
AGENT_ROLE = "video_producer"

__all__ = [
    "SILENT",
    "TTS_JOB_TYPE",
    "Voiceover",
    "VoicesUnavailable",
    "generate_voiceover",
    "silent_track",
]


class VoicesUnavailable(RuntimeError):
    """
    TTS could not be priced or produced on this account.

    Its own type because the correct response is to fall back to `SILENT` and
    publish anyway, NOT to look for audio elsewhere. That is the whole failure
    mode REQ-026 exists to prevent: a voiceover step that errors, and somebody
    reaching for a music library to unblock the post.
    """


@dataclasses.dataclass(frozen=True)
class Voiceover:
    """
    A generated track and its rights trace, together.

    `audio_source` and `audio_path` are returned as a PAIR because
    `AssemblyPlan` needs both and refuses one without the other. Handing back a
    bare path would leave the caller to compose the `generation_job:<id>`
    string, which is precisely the step somebody would skip.
    """

    audio_path: pathlib.Path
    audio_source: str
    generation_job_id: int
    job_id: str
    credits: Decimal
    cost_usd: Decimal
    voice_id: str
    script: str


def silent_track() -> tuple[str, None]:
    """
    The honest fallback, as the pair `AssemblyPlan` wants.

    A function rather than a bare constant so a caller reaching for silence
    writes the same shape as a caller reaching for a voiceover, and so the
    choice is visible in a diff.
    """
    return SILENT, None


def _asset_id_for_variant(conn: Any, variant_id: int) -> int:
    row = conn.execute(
        "SELECT i.asset_id FROM content_variants v "
        "JOIN content_items i ON i.id = v.content_item_id WHERE v.id = %s",
        (variant_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no content_variants row with id {variant_id}")
    return int(row[0])


def _price(port: Any, *, script: str, conn: Any, **params: Any) -> Decimal:
    """
    The live dry-run price in credits. No static table, for T-03-04's reason.

    A failure here is `VoicesUnavailable` rather than a propagated CLI error:
    an account without TTS and an account with a network problem are the same
    thing to the caller, which is "use silence for this cut".
    """
    from generation.higgsfield_cli import HiggsfieldCLIError, cost_dry_run

    try:
        if hasattr(port, "cost"):
            return Decimal(str(port.cost(TTS_JOB_TYPE, script, **params)))
        return cost_dry_run(TTS_JOB_TYPE, script, conn=conn, **params)
    except HiggsfieldCLIError as exc:
        raise VoicesUnavailable(
            f"`generate cost {TTS_JOB_TYPE}` failed: {exc}. Fall back to "
            f"silence (REQ-026) -- a silent cut with burned captions is "
            f"publishable and a borrowed track is not."
        ) from exc


def generate_voiceover(
    conn: Any,
    *,
    variant_id: int,
    script: str,
    voice: str,
    voice_type: str = PRESET_VOICE_TYPE,
    tts_variant: str = DEFAULT_TTS_VARIANT,
    port: Any = None,
    dest: pathlib.Path | None = None,
    poll_timeout_s: int = 600,
    poll_interval_s: int = 6,
) -> Voiceover:
    """
    Synthesize one voiceover and record the row that makes its rights provable.

    Returns a `Voiceover` whose `audio_source`/`audio_path` go straight into an
    `AssemblyPlan`. Raises `VoicesUnavailable` when TTS cannot be priced or
    produced -- the caller's correct response to which is `silent_track()`.

    STILL UNWIRED IN PRODUCTION (2026-09-11): nothing in the generation stage
    calls this yet, so every published cut is the REQ-026 silent track. The
    sound-off half of that gap is now closed upstream -- the Art Director
    writes per-shot `caption_lines` that `assembly` burns in -- but the
    sound-ON half remains: wiring this in means deciding the script source
    (the caption lines are the obvious candidate), the voice per asset, and
    aligning caption windows to the transcript (`caption_windows_from_audio`
    exists and is tested; its default transcriber does not, see the
    faster-whisper segfault note in `assembly.py`).

    The `generation_jobs` row IS the rights trace. Not a log line and not a
    comment: a row an auditor can join from `content_variants` to see that this
    audio was generated, by which provider, from which script, for which voice,
    at what cost. `generation/assembly.py` will not accept an audio source that
    does not name such a row.
    """
    from generation import pipeline
    from generation.briefs import build_generation_brief
    from generation.higgsfield_cli import HiggsfieldCLI

    if not script or not script.strip():
        raise ValueError("a voiceover needs a script")
    if not voice or not voice.strip():
        raise ValueError(
            "a voiceover needs a voice id. `higgsfield voices list --json` "
            "reports id and voice_type for every available voice."
        )

    port = port if port is not None else HiggsfieldCLI(conn=conn)
    asset_id = _asset_id_for_variant(conn, variant_id)

    params = {
        "variant": tts_variant,
        "voice_id": voice,
        "voice_type": voice_type,
    }

    # REQ-025's builder, on the SCRIPT. The deny-list is aimed at image prompts
    # and most of it cannot fire on speech -- but routing through the one
    # constructor is the structural property `test_no_text_render_bypass.py`
    # enforces, and carving out an exception for "this job type is different"
    # is how a single choke point becomes two.
    brief = build_generation_brief(TTS_JOB_TYPE, script, **params)

    credits = _price(port, script=script, conn=conn, **params)
    rate = settings.get_higgsfield_credit_usd_rate()
    cap_usd, window_days = settings.get_spend_cap()
    check_spend_cap(conn, asset_id, cap_usd, window_days)
    cost_usd = (credits * rate).quantize(Decimal("0.0001"))

    generation_job_id = conn.execute(
        "INSERT INTO generation_jobs "
        "(variant_id, provider, model, request_json, status, started_at) "
        "VALUES (%s, %s, %s, %s, 'submitted', now()) RETURNING id",
        (
            variant_id,
            PROVIDER,
            # The JOB TYPE, not the voice slug. The plan said voice slug; this
            # column holds a job type in every other row, and 03-06's pricing
            # review groups by it -- mixing two vocabularies into one column
            # breaks that grouping for the sake of a fact that is one key away
            # in `request_json`, where `voice_id` and `voice_type` are recorded
            # verbatim as part of the brief.
            TTS_JOB_TYPE,
            pipeline._json(
                {
                    **brief,
                    "cost": {
                        "credits": str(credits),
                        "rate_used": str(rate),
                        "amount_usd": str(cost_usd),
                        "rate_ratified": False,
                    },
                    # Named explicitly so the rights question is answerable by
                    # reading ONE key rather than by knowing that this job type
                    # implies generated audio.
                    "audio_rights": "generated",
                }
            ),
        ),
    ).fetchone()[0]

    # BEFORE the platform call. `generation/pipeline.py` docstring, point 1.
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, 'generation', %s, %s)",
        (
            asset_id,
            AGENT_ROLE,
            PROVIDER,
            cost_usd,
            f"generation_job:{generation_job_id}",
        ),
    )

    job_ids: list[str] = []
    result_url = pipeline._submit_and_poll(
        conn,
        port,
        brief,
        generation_job_id=generation_job_id,
        poll_timeout_s=poll_timeout_s,
        poll_interval_s=poll_interval_s,
        on_poll_record=None,
        job_ids=job_ids,
    )

    target = pathlib.Path(
        dest
        or pathlib.Path(tempfile.mkdtemp(prefix=f"voiceover-{variant_id}-"))
        / f"voiceover-{job_ids[0]}{_audio_suffix(result_url)}"
    )
    pipeline._download(str(result_url), target)

    conn.execute(
        "UPDATE generation_jobs SET status = 'completed', completed_at = now(), "
        "cost_usd = %s WHERE id = %s",
        (cost_usd, generation_job_id),
    )

    return Voiceover(
        audio_path=target,
        audio_source=f"{GENERATION_JOB_PREFIX}{generation_job_id}",
        generation_job_id=generation_job_id,
        job_id=job_ids[0],
        credits=credits,
        cost_usd=cost_usd,
        voice_id=voice,
        script=script,
    )


def _audio_suffix(url: str) -> str:
    """Container extension from an allow-list, never straight from the URL."""
    suffix = pathlib.Path(str(url).split("?", 1)[0]).suffix.lower()
    return suffix if suffix in (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac") else ".mp3"
