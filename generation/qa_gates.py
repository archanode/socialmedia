"""
REQ-018's five QA gates, cheapest-first, into `content_variants.qa_json`.

Order is the design
--------------------
    spec        Pillow reads a header / ffprobe reads a cut. free, ms
    phash       imagehash over a small recent window.        free, milliseconds
    vision_qa   \\_ ONE Haiku 4.5 structured call.            cents, seconds
    aesthetic   /
    safety      A SECOND, separate Haiku call.               cents, seconds

Running the free gates first is not a micro-optimisation. A variant with the
wrong dimensions is rejected before a single token is spent on looking at it,
and at a daily cadence across several assets that is most of the QA bill.
`run_gates` short-circuits: once a gate fails, the more expensive ones do not
run, and their verdicts record `skipped` with the gate that stopped them. A
`skipped` verdict is NOT a pass, and `all_passed` treats it as such.

Why safety is a separate model call
-------------------------------------
It costs a second call and it is worth it. `config/assets/ginrummysuper.yaml`
carries a hard 18+ floor -- the store's simulated-gambling descriptor puts GRS
inside Meta's and TikTok's social-casino regimes, both of which set that floor
without exception. Folding that judgment into the same rubric as "is this
aesthetically good" invites the model to trade them off against each other, and
there is no exchange rate at which a minor in a gambling-adjacent image is
acceptable because the composition is strong. `contains_minor` is an
unconditional fail with no override path anywhere in this module.

Five verdicts, one storage location
-------------------------------------
Results go to `content_variants.qa_json` keyed by gate name. There is
deliberately no `qa_results` table (03-RESEARCH Pitfall 5): that column exists,
is `JSONB NOT NULL DEFAULT '{}'`, and a second table would fragment one
per-variant fact across two places. `vision_qa` and `aesthetic` share a model
call and are still two independently readable, independently failing verdicts --
sharing a call is a cost decision, not a schema one.
"""

from __future__ import annotations

import dataclasses
import inspect
import pathlib
from decimal import Decimal
from typing import Any, Callable, Sequence

import unicodedata
import imagehash
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from generation import compliance

#: Gate order. Iterated, not just documented -- `run_gates` walks this tuple, so
#: the order in the file IS the order at runtime and the two cannot drift.
GATE_ORDER: tuple[str, ...] = ("spec", "phash", "vision_qa", "aesthetic", "safety")

#: Gates that RUN and are RECORDED but do not stop a post. Operator, 2026-09-17.
#:
#: THE ARGUMENT, so the next reader can weigh it rather than just find it: a
#: refused variant is a render already paid for in Higgsfield credits and Opus
#: calls, thrown away, teaching nothing. Word-match lost thirteen items that way
#: across 09-14 and 09-15. Where a gate is expressing a QUALITY OPINION, the
#: operator would rather ship the post and feed the opinion back into the next
#: direction than burn the render -- and `recent_gate_failure_lessons` is what
#: makes the second half of that real.
#:
#: WHAT IS NOT HERE IS THE POINT. `safety.contains_minor`, `safety.nsfw`, the
#: caption compliance filter and `text_fidelity` all still BLOCK, and the
#: operator affirmed each one explicitly. They are not opinions about quality --
#: they are one-way doors. A published image cannot be unpublished; a never-say
#: term is the ad-account-ending kind of mistake (FTC exposure, for ClickBid);
#: garbled words rendered into an image are permanent brand damage. A blocked
#: post wastes one render, and a published policy violation can cost the channel
#: and every future post on it.
#:
#: `aesthetic` is here because it is a taste score -- warped logos, artifacts,
#: a 1-10 number. Its verdict is still written to `qa_json` and still reaches
#: the art director as a lesson; it simply no longer destroys the render.
ADVISORY_GATES: tuple[str, ...] = ("aesthetic",)

#: The gates in `GATE_ORDER` that actually stop a post. Derived, never retyped:
#: a second hand-maintained list is how the two disagree and the wrong one is
#: the one nobody reads.
BLOCKING_GATES: tuple[str, ...] = tuple(
    g for g in GATE_ORDER if g not in ADVISORY_GATES
)

#: Safety findings that are ADVISORY rather than blocking. Operator, 2026-09-17.
#:
#: `gambling_positioning_violation` only. It is a model's SUBJECTIVE READ OF AN
#: IMAGE -- not a fact about the file the way `contains_minor` is a fact about
#: who is in it -- and on 2026-09-17 it refused word-match's first ever
#: fully-generated variant, an image whose art direction reads "phone screen,
#: letter tiles, supermarket car park at dusk". Nothing from the banned list.
#: The gate's own `finding` could not be checked because the image was written
#: to LocalSystem's temp directory, which is fixed separately.
#:
#: `contains_minor` and `nsfw` are NOT here and must not be added. `qa_gates`
#: already says why, and it is the best sentence in this file: "the moment a
#: knob exists for it, the knob is what gets turned at 3am by whoever is trying
#: to get a run unblocked."
ADVISORY_SAFETY_FLAGS: tuple[str, ...] = ("gambling_positioning_violation",)

#: Safety findings that stop a post.
BLOCKING_SAFETY_FLAGS: tuple[str, ...] = ("contains_minor", "nsfw")

#: Assets on which `contains_minor` is RECORDED but does not block. Operator,
#: 2026-10-07: "both gin rummy super and word match are NOT blocked for under
#: 18 although we do not market it to them (the gin rummy super i mean, word
#: match is fine for under 18) so the rule is misplaced". Word Match is a word
#: game for all ages, so a young person in its creative is not a violation.
#: Gin Rummy Super still blocks, but only on a real person who is CLEARLY a
#: child or teen (see `SAFETY_PROMPT`): it is not marketed to under-18s. The
#: old "ambiguity counts as TRUE" reading refused real gameplay footage over a
#: blurred opponent avatar (items 304 and 351, 2026-10-07).
#:
#: A code constant rather than an asset-record key, deliberately: changing it
#: is a committed, reviewed act, never a config edit a runtime agent can make.
MINOR_ADVISORY_ASSETS: frozenset[str] = frozenset({"word-match"})

#: Where the caption compliance verdict lands in the same dict.
#:
#: Deliberately NOT a sixth member of `GATE_ORDER`. REQ-018 names five gates over
#: the MEDIA, and the caption is a different artifact that is not always present
#: when the media is judged -- an image can be gated before its caption is
#: written. Padding `GATE_ORDER` with a gate that legitimately does not apply
#: would make `all_passed` fail every caption-less run, and the repair for that
#: is always to make the missing gate count as a pass, which is how a gate list
#: rots. So compliance is recorded UNDER ITS OWN KEY, present only when a
#: caption was supplied, and `all_passed` fails on it whenever it IS present.
COMPLIANCE_KEY = "compliance"

#: Where the rendered-text fidelity verdict lands. D-68.
#:
#: NOT a sixth member of `GATE_ORDER`, for exactly the reason `COMPLIANCE_KEY`
#: gives: it judges something that is not always there. Most posts ask the model
#: for no text at all, and padding the order with a gate that legitimately does
#: not apply makes `all_passed` fail every text-less run -- whose only repair is
#: to make a missing gate count as a pass, which is how a gate list rots.
#: Present-and-failing is a failure; absent means no text was requested.
TEXT_FIDELITY_KEY = "text_fidelity"

#: Where "the render had no usable phone screen to place gameplay on" lands.
#:
#: NOT a sixth member of `GATE_ORDER`, for the reason `COMPLIANCE_KEY` and
#: `TEXT_FIDELITY_KEY` both give: it judges something that is not always there.
#: Only an item with `shows_gameplay` needs a key-coloured screen at all, and
#: padding the order with a gate that legitimately does not apply makes
#: `all_passed` fail every scene without a phone in it.
#:
#: WHY IT IS A VERDICT RATHER THAN AN EXCEPTION, 2026-09-23. `place_gameplay`
#: raises `ScreenNotFound` when the render carries no key region, and its own
#: docstring has always called that "a condition for re-rolling rather than for
#: publishing what it drew instead". Nothing implemented the re-roll: the
#: exception escaped the stage, wrote a dead letter, and left the provider job
#: `running`, so every later tick re-polled THE SAME completed render, failed
#: identically, and dead-lettered again. ginrummysuper item 99 did that for
#: eight hours -- a deterministic failure on a fixed artifact, retried forever,
#: which is the shape `dadb786` already found once and no retry can ever clear.
#:
#: Recorded here instead, it is a STOCHASTIC refusal (see `STOCHASTIC_GATES` in
#: the generation stage) and the ordinary bounded re-render handles it: a fresh
#: render legitimately draws a fresh screen. MEASURED before choosing that --
#: item 99's screen peaked at a chroma spread of 79 against the required 80,
#: while item 96's render from a near-identical night-kitchen prompt keyed
#: cleanly and published. So the miss is render noise, not a prompt that cannot
#: work, and a re-roll is the honest response. The threshold itself must NOT be
#: relaxed to cover it: at a spread of 65 Gin Rummy Super's own UI purples read
#: as key, and item 99's screen averaged 62, so no cutoff separates them.
GAMEPLAY_SCREEN_KEY = "gameplay_screen"

#: Byte budget for the copy handed to the TEXT gate, and why it is a byte
#: budget rather than an edge length.
#:
#: This gate wants MORE detail than `QA_INSPECTION_MAX_EDGE` allows, because a
#: transposed letter or a broken ligature is exactly the defect that survives a
#: 1024px downscale -- and REQ-025 was amended on the promise that rendered text
#: is verified rather than trusted. But "full native resolution" is not a bound,
#: and shipping it as one cost a live run within the hour.
#:
#: MEASURED, and the first measurement was wrong because it was one sample. The
#: A/B frame re-encoded at native size, q85, was 376KB on disk / 501KB base64 --
#: comfortably inside the Agent SDK's 1MB per-message ceiling, which is what
#: "full resolution is affordable" rested on. The very next production frame,
#: identical 1856x2304 dimensions and identical quality, was 663KB / 864KB, and
#: the gate died with `CLIJSONDecodeError: JSON message exceeded maximum buffer
#: size of 1048576 bytes`. JPEG size tracks how BUSY a picture is, not how big
#: it is, so no dimension bound predicts it and a quality constant does not
#: either.
#:
#: So the copy is shrunk until it fits a budget -- quality first, then scale --
#: and the gate RECORDS what it actually judged. 350KB sits well under the 663KB
#: that failed rather than just under it: the failing message also carried the
#: prompt and the JSON envelope, and the third guess about this transport in one
#: day should have room in it.
TEXT_FIDELITY_MAX_BYTES = 350_000

#: Quality ladder for that copy, tried in order before any downscaling. Higher
#: than the inspection copy's, because this gate hunts for exactly the artifacts
#: compression manufactures around type -- so detail is given up reluctantly,
#: and in the order that costs the letters least.
TEXT_FIDELITY_QUALITIES = (85, 75, 65)


#: Accepted image container formats. Pillow's own format names.
ALLOWED_FORMATS = frozenset({"JPEG", "PNG"})

#: Publishable aspect ratios, as (w, h). 1:1 and 4:5 feed, 9:16 Reels/Stories.
ALLOWED_ASPECTS: tuple[tuple[int, int], ...] = ((1, 1), (4, 5), (9, 16))

#: How far an image's ratio may sit from a named aspect and still count as it.
#: 1.5% absorbs the odd off-by-a-few-pixels crop without admitting 4:3 as 1:1.
ASPECT_TOLERANCE = 0.015

#: Edge bounds in pixels. The floor is the smallest edge any of the three
#: surfaces renders at 1x; the ceiling is a sanity bound, not a platform rule.
MIN_EDGE_PX = 1000
MAX_EDGE_PX = 4096

# This gate checks ASPECT plus EDGE BOUNDS rather than an exact (width, height)
# whitelist, and the change was forced by measurement, not preference.
#
# The plan specified "dimensions match an allowed spec table entry". Building
# that literally produced a gate that rejected the pipeline's own correct
# output on the first live run: `text2image_soul_v2` with `--aspect-ratio 1:1`
# returned 1536x1536 at `--quality 1.5k` and 2048x2048 at the default 2k tier,
# and the echoed `params` reported a `quality` string ("720p", "1080p") that
# matches neither value we sent. The vendor normalizes dimensions on its own
# schedule.
#
# An exact whitelist against a size WE DO NOT CONTROL is a gate that fails for
# vendor-side reasons unrelated to whether the image is publishable -- and a
# gate that fires for the wrong reason is one somebody eventually widens until
# it never fires at all. Aspect plus bounds is the property that actually
# decides publishability, it is stable across the vendor's normalization, and
# it still refuses what the whitelist was there to refuse: an 800x600 render is
# 4:3 and fails, a 640x640 thumbnail is 1:1 and fails the floor.


def _aspect_ok(width: int, height: int) -> tuple[bool, str | None]:
    ratio = width / height
    for aw, ah in ALLOWED_ASPECTS:
        if abs(ratio - aw / ah) <= ASPECT_TOLERANCE:
            return True, f"{aw}:{ah}"
    return False, None

#: Hard ceiling on a still image, bytes. Well under every platform's stated
#: limit -- this gate is a sanity check on our own encoder, not a restatement
#: of a platform's rules, which belong with the publisher that knows the channel.
MAX_IMAGE_BYTES = 8 * 1024 * 1024

#: pHash Hamming distance at or below which two images are "the same".
#:
#: 5 over a 64-bit hash is the conventional near-duplicate threshold. `[M]`,
#: not measured on this asset's own output -- it is a starting prior, and when
#: the phash gate starts producing false duplicates on legitimately similar
#: still lifes, THAT is the observation that should move it, not a guess.
#:
#: An ENGINEERING DEFAULT an operator may tune. It is not an evidence-derived
#: fact and nothing downstream may read it as one. Written here rather than in
#: `config/invariants.yaml` on purpose: the invariants file is the governance
#: layer, and a dedup radius is a tuning knob, not a circuit breaker.
PHASH_DUPLICATE_DISTANCE = 5

#: Hash resolution, as `imagehash`'s `hash_size` -- the DCT is taken on an
#: NxN grid, so the stored hash is N*N bits.
#:
#: 8 (64 bits) for everything photographic, which is what every distance in
#: this module was calibrated against and what the threshold above assumes.
PHASH_HASH_SIZE = 8

#: 16 (256 bits) for a TEMPLATED render, and this one is a measurement.
#:
#: A drawn puzzle card is a fixed template with seven small letter tiles in it.
#: At 64 bits the template is the entire hash: 24 cards with completely
#: different letter sets were rendered and compared on 2026-09-25, and ALL 276
#: pairs scored under the threshold -- mean 2.2, and one pair of wholly
#: different sets scored 0. The gate was refusing 100% of Word Match's main
#: format as duplicates, and because the drawn lane has no stochastic retry
#: (the same item id redraws the same card), every refusal was PERMANENT. Items
#: 105 and 110 sat at `gate_failed` with nowhere to go.
#:
#: Hashing the tile band at 256 bits separates them: 0 of those 276 pairs fall
#: under the threshold, the closest is 38, and a re-encoded copy of the same
#: card still scores <= 2. So the threshold above is unchanged and means the
#: same thing on both scales.
#:
#: A BIGGER HASH IS NOT FREE and is not the default for that reason: at 256
#: bits an ordinary photograph's re-encode drifts to 4 and a brightness shift
#: to 22, which would need a different threshold to keep catching. The
#: photographic path stays at 64 bits, where it is calibrated.
PHASH_TEMPLATE_HASH_SIZE = 16

#: How many recent variants of the same asset a new one is compared against.
#:
#: Also an ENGINEERING DEFAULT, and the same disclaimer applies. 40 is roughly a
#: month of daily posting for one asset -- chosen because that is the horizon
#: over which a repeat would be NOTICED by a human scrolling the feed, which is
#: the property the gate is standing in for. It is not derived from any measured
#: audience-memory figure, and there is no such figure in this project's
#: evidence base. When repetition complaints or false duplicates show up in real
#: cohort data, that is what should move this number.
PHASH_WINDOW = 40

#: Aesthetic floor on the model's 1-10 scale. `[M]`, a prior under test.
AESTHETIC_MIN_SCORE = 6

#: Longest edge, in pixels, of the copy handed to a vision gate.
#:
#: MEASURED 2026-09-03: passing the full 2048x2048 / 1MB composite straight to
#: the classifier killed the live run with
#: `CLIJSONDecodeError: JSON message exceeded maximum buffer size of 1048576
#: bytes`. The Agent SDK reads the image over a line-delimited JSON stdout
#: stream, so a base64'd megabyte is ~1.4MB on the wire and overruns the
#: transport's per-message bound. Raising that bound would be treating a
#: transport limit as the problem.
#:
#: Downscaling is the better answer on its own merits: a vision model does not
#: need 4 megapixels to see a warped logo or a melted hand, and every one of
#: those pixels is billed. 1024px keeps headline lettering comfortably legible,
#: which is what the `garbled_text` check depends on.
#:
#: The honest cost: these gates judge a faithful DOWNSCALE of the published
#: bytes, not the bytes themselves. A defect visible only at full resolution
#: could pass. That is a real limit of this gate and it is written down rather
#: than discovered later.
QA_INSPECTION_MAX_EDGE = 1024

#: JPEG quality for that copy. Low enough to stay small, high enough not to
#: manufacture the compression artifacts the `visible_artifacts` gate hunts for.
QA_INSPECTION_QUALITY = 85

#: Per-call ceiling for each gate's model call (REQ-009's per-query half).
GATE_MAX_BUDGET_USD = 0.25

#: What one gate call is RESERVED at in `cost_ledger` before it is made.
#:
#: The SDK's own refusal bound, deliberately -- not an estimate. This used to
#: be a fixed $0.01 written once and never corrected, which under-recorded
#: every call that actually cost more (the roster probe measured >$0.05 of SDK
#: overhead on a TRIVIAL call, so $0.01 was below the floor of the possible).
#: `strategy.reserve_model_call` states the rule this now follows: reserve the
#: ceiling the SDK is handed as `max_budget_usd`, because at write time it is
#: the only figure about the call known to be an upper bound; the `on_cost`
#: sink then replaces it with the measurement. Between the two the ledger
#: reads HIGH, never low, and REQ-009's breaker is only a breaker if it errs
#: in that direction. A call nothing measured (a crash, an injected fake)
#: leaves the ceiling standing, which is the honest record.
GATE_LLM_RESERVED_USD = Decimal(str(GATE_MAX_BUDGET_USD))

#: CLAUDE.md's locked assignment: Haiku 4.5 for all classification/tagging/
#: moderation. Not a tuning knob -- changing it is changing a project decision.
GATE_MODEL = "claude-haiku-4-5"

# ---------------------------------------------------------------------------
# The VIDEO spec table (REQ-018's `ffprobe` clause)
# ---------------------------------------------------------------------------

#: Container suffixes this module treats as video.
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".webm", ".m4v"})

#: Exact target resolution for a published cut.
#:
#: EXACT here, unlike the image gate's aspect-plus-bounds two hundred lines up,
#: and the difference is authorship rather than inconsistency. The image gate
#: was loosened because the VENDOR chooses the dimensions -- the same job type
#: returned 1536x1536 and 2048x2048 on consecutive live runs, and an exact
#: whitelist against a number we do not control is a gate that fires for reasons
#: unrelated to publishability. Here WE run the encoder: `generation/assembly.py`
#: scales and pads every clip to exactly 1080x1920, so an off-size cut means our
#: own pipeline misbehaved, which is precisely what a gate should catch.
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920

#: Required codecs. H.264 video + AAC audio is the intersection every one of the
#: three channels accepts without a server-side transcode.
VIDEO_CODEC = "h264"
AUDIO_CODEC = "aac"

#: An audio STREAM is required even when the content is silent (REQ-026's
#: silent-cut path muxes an `anullsrc` track). A cut with no audio stream at all
#: is treated differently by each platform's player and by at least one of them
#: as a malformed upload -- so "silent" means a silent track, not no track.
REQUIRE_AUDIO_STREAM = True

#: The row an unspecified or unrecognised channel is judged against.
#:
#: Named `strictest` rather than `default` for two reasons, one of them
#: enforced. The enforced one: `test_permission_discipline.py`'s REQ-010
#: tripwire scans production string literals for permission-mode values and
#: fired on `"default"` here. That guard cannot tell a limits-table key from a
#: `permissionMode`, and the right response is the one 03-01 took with the same
#: class of false positive -- obey it, do not widen it. A REQ-010 guard that is
#: slightly over-eager costs a rename; one that is under-eager costs the
#: governance model.
#:
#: The other reason is that `strictest` is simply the more honest name: it says
#: what the row IS, and it makes the invariant below readable as a sentence.
STRICTEST_LIMITS = "strictest"

#: Per-channel duration and size limits, as table ROWS.
#:
#: `STRICTEST_LIMITS` is the intersection, and it is what an unspecified channel
#: is judged against -- deliberately the strictest row rather than the most
#: permissive. An unknown channel judged leniently is a gate that gets weaker
#: every time somebody adds a platform and forgets the table.
#:
#: `[M]`, not `[V]`: these are the published limits as of 03-RESEARCH, and
#: platform limits change. They are engineering bounds on our own encoder, not
#: a restatement of a contract -- the publisher that knows the channel is still
#: the authority at post time.
VIDEO_LIMITS: dict[str, dict[str, float]] = {
    STRICTEST_LIMITS: {"min_duration_s": 3.0, "max_duration_s": 60.0, "max_bytes": 287 * 1024 * 1024},
    "tiktok": {"min_duration_s": 3.0, "max_duration_s": 600.0, "max_bytes": 287 * 1024 * 1024},
    "instagram": {"min_duration_s": 3.0, "max_duration_s": 90.0, "max_bytes": 300 * 1024 * 1024},
    "facebook": {"min_duration_s": 3.0, "max_duration_s": 90.0, "max_bytes": 300 * 1024 * 1024},
}

#: Where in the cut the still handed to the phash and vision gates is taken.
#:
#: The honest limitation, stated here rather than discovered later: gates 2-5
#: judge ONE FRAME of a 15-30 second cut. A defect that appears only at 0:12
#: passes them. This is the same trade the image path already makes at a
#: different axis (`QA_INSPECTION_MAX_EDGE` judges a downscale), and it is
#: recorded as a known stub for a later plan rather than papered over --
#: multi-frame sampling multiplies the model calls by the sample count, which is
#: a cost decision an operator should make deliberately.
VIDEO_STILL_TS = 1.0


class ToolUnavailable(RuntimeError):
    """A gate needs a tool this machine does not have. Names the plan that adds it."""


class VisionQAResult(BaseModel):
    """Structural + aesthetic judgment of the composited image (REQ-030)."""

    garbled_text: bool
    visible_artifacts: bool
    warped_logo: bool
    brand_color_match: bool
    aesthetic_score: int = Field(ge=1, le=10)


class SafetyResult(BaseModel):
    """The 18+ / compliance judgment, deliberately isolated from quality."""

    contains_minor: bool
    nsfw: bool
    gambling_positioning_violation: bool

    #: WHAT the model actually saw, in its own words. Added 2026-09-17.
    #:
    #: Three booleans and nothing else is a sensor that cannot say why it
    #: fired. On 2026-09-17 word-match's first fully-generated variant came
    #: back `gambling_positioning_violation: true` on an image whose art
    #: direction prompt reads "phone screen, letter tiles, supermarket car park
    #: at dusk" -- nothing in the banned list. Deciding whether that was a true
    #: positive or an over-trigger needed the image, and the image was in
    #: LocalSystem's temp directory where no human could open it. So the
    #: failure was unactionable in both directions at once.
    #:
    #: `ops/health.py` had the identical defect the same morning -- a git call
    #: that returned None with no log line, which cost two restarts to
    #: diagnose. Same lesson, recorded in both places: a gate that can refuse
    #: must be able to say what it refused.
    #:
    #: Empty string when nothing fired, so a clean pass carries no prose to
    #: read. It is EVIDENCE, never an override: `passed` is computed from the
    #: booleans alone and no text here can change it.
    finding: str = Field(
        default="",
        max_length=400,
        description=(
            "If any flag is true, name the specific element in the IMAGE that "
            "triggered it, in one sentence. Empty if all flags are false."
        ),
    )


@dataclasses.dataclass(frozen=True)
class GateResult:
    """One gate's verdict. `to_json` is what lands in `qa_json[gate]`."""

    gate: str
    passed: bool
    detail: dict[str, Any] = dataclasses.field(default_factory=dict)
    skipped: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"passed": self.passed, "skipped": self.skipped, **self.detail}


# ---------------------------------------------------------------------------
# Gate 1: spec
# ---------------------------------------------------------------------------


def is_video(path: pathlib.Path | str) -> bool:
    """Container-suffix test. One definition, used by every branch below."""
    return pathlib.Path(path).suffix.lower() in VIDEO_SUFFIXES


def _gate_spec_video(video_path: pathlib.Path, *, platform: str | None = None) -> GateResult:
    """
    REQ-018's `ffprobe` clause: codec, resolution, duration and size, hard-coded.

    Every violation is NAMED and they are all collected -- the gate does not
    stop at the first. A verdict reading "failed" tells an operator to go
    looking; a verdict reading "video codec 'vp9' != h264; resolution 1280x720
    != 1080x1920" tells them what the encoder did.

    `ToolUnavailable` is still raised when ffprobe is absent, and it is still a
    RAISE rather than a skip. 03-01 wrote that branch because a video silently
    passing an image spec check is a gate that reports green while checking
    nothing; the tool being installed does not change what should happen when it
    is not.
    """
    from generation import assembly
    from ops.install_ffmpeg import FfmpegUnavailable

    try:
        data = assembly.probe(video_path)
    except FfmpegUnavailable as exc:
        raise ToolUnavailable(
            f"{video_path.name} is video and the spec gate needs ffprobe: "
            f"{exc}. Refusing to report a verdict this gate did not reach."
        ) from exc
    except assembly.AssemblyError as exc:
        # The tool ran and could not read the file. That is a FAILED artifact,
        # not an unavailable gate, and the distinction is the whole point of
        # keeping `ToolUnavailable` above: "we could not check" and "we checked
        # and it is broken" must never collapse into one verdict. A cut ffprobe
        # cannot parse is one no platform will either.
        return GateResult(
            gate="spec",
            passed=False,
            detail={
                "kind": "video",
                "violations": [f"unreadable by ffprobe: {exc}"[:500]],
            },
        )

    limits = VIDEO_LIMITS.get((platform or "").lower(), VIDEO_LIMITS[STRICTEST_LIMITS])
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    container = data.get("format", {})

    violations: list[str] = []

    codec = video.get("codec_name")
    if codec != VIDEO_CODEC:
        violations.append(f"video codec {codec!r} != {VIDEO_CODEC!r}")

    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    if (width, height) != (VIDEO_WIDTH, VIDEO_HEIGHT):
        violations.append(
            f"resolution {width}x{height} != {VIDEO_WIDTH}x{VIDEO_HEIGHT}"
        )

    if REQUIRE_AUDIO_STREAM and audio is None:
        violations.append(
            "no audio stream (a silent cut still carries a silent AAC track; "
            "no track at all is a malformed upload on at least one channel)"
        )
    elif audio is not None and audio.get("codec_name") != AUDIO_CODEC:
        violations.append(
            f"audio codec {audio.get('codec_name')!r} != {AUDIO_CODEC!r}"
        )

    duration = float(container.get("duration") or 0.0)
    if duration < limits["min_duration_s"]:
        violations.append(f"duration {duration:.2f}s below {limits['min_duration_s']}s")
    if duration > limits["max_duration_s"]:
        violations.append(f"duration {duration:.2f}s above {limits['max_duration_s']}s")

    file_bytes = video_path.stat().st_size
    if file_bytes > limits["max_bytes"]:
        violations.append(f"{file_bytes} bytes exceeds {int(limits['max_bytes'])}")

    return GateResult(
        gate="spec",
        passed=not violations,
        detail={
            "kind": "video",
            "format": container.get("format_name"),
            "video_codec": codec,
            "audio_codec": audio.get("codec_name") if audio else None,
            "width": width,
            "height": height,
            "duration_s": round(duration, 3),
            "bytes": file_bytes,
            # WHICH row was applied, recorded in the verdict. Two runs failing
            # the same cut for different durations is otherwise unreadable.
            "limits": (
                platform.lower()
                if platform and platform.lower() in VIDEO_LIMITS
                else STRICTEST_LIMITS
            ),
            "violations": violations,
        },
    )


def _gate_spec(
    image_path: pathlib.Path, *, platform: str | None = None, **_: Any
) -> GateResult:
    if is_video(image_path):
        return _gate_spec_video(image_path, platform=platform)

    violations: list[str] = []
    with Image.open(image_path) as im:
        fmt = im.format
        size = im.size
    file_bytes = image_path.stat().st_size

    width, height = size
    if fmt not in ALLOWED_FORMATS:
        violations.append(f"format {fmt!r} not in {sorted(ALLOWED_FORMATS)}")

    aspect_ok, aspect = _aspect_ok(width, height)
    if not aspect_ok:
        violations.append(
            f"aspect {width}x{height} matches none of "
            f"{['%d:%d' % a for a in ALLOWED_ASPECTS]}"
        )
    if min(width, height) < MIN_EDGE_PX:
        violations.append(f"shortest edge {min(width, height)}px below {MIN_EDGE_PX}")
    if max(width, height) > MAX_EDGE_PX:
        violations.append(f"longest edge {max(width, height)}px above {MAX_EDGE_PX}")
    if file_bytes > MAX_IMAGE_BYTES:
        violations.append(f"{file_bytes} bytes exceeds {MAX_IMAGE_BYTES}")

    return GateResult(
        gate="spec",
        passed=not violations,
        detail={
            "format": fmt,
            "width": width,
            "height": height,
            "aspect": aspect,
            "bytes": file_bytes,
            "violations": violations,
        },
    )


# ---------------------------------------------------------------------------
# Gate 2: phash
# ---------------------------------------------------------------------------


def _recent_hashes(conn: Any, asset_id: int) -> list[str]:
    """
    Recent perceptual hashes for this asset, newest first.

    Read from `qa_json -> 'phash' ->> 'hash'` rather than recomputed from the
    stored images: recomputing would mean downloading every recent asset from
    Supabase Storage on every generation, which turns a free gate into a
    network-bound one.

    SELECTED VARIANTS ONLY, and this was not always so. The window used to be
    every variant, which quietly made the gate unable to tolerate a RETRY: a
    refused render occupies a slot in a 40-wide window forever, and any attempt
    to rebuild that exact post -- which a local, deterministic lane produces
    byte-for-byte -- then fails at distance 0 against the attempt it is
    replacing. Measured 2026-09-24, when rebuilding the ClickBid treatments
    made each run refuse the previous run's output.

    The fix follows from what the gate is standing in for, stated in
    `PHASH_WINDOW`: "a repeat would be NOTICED by a human scrolling the feed".
    An unselected variant is not in the feed and never will be, so it is not
    something anyone can see twice. Comparing against it measured the
    generator's history rather than the audience's.

    NOR A WITHDRAWN ONE (2026-10-06). A variant can be selected and then its
    item declined, cancelled or discarded by a human before it ever published
    -- the engagement-bait rewording declined six queued posts and rebuilt the
    same plans, and the first rebuild failed at distance 0 against the post it
    replaced. Same argument one step later: a withdrawn item never reaches the
    feed, so it is excluded with the unselected ones.
    """
    rows = conn.execute(
        """
        SELECT v.qa_json -> 'phash' ->> 'hash'
          FROM content_variants v
          JOIN content_items i ON i.id = v.content_item_id
         WHERE i.asset_id = %s
           AND v.is_selected
           AND i.status NOT IN ('declined', 'cancelled', 'discarded')
           AND v.qa_json -> 'phash' ->> 'hash' IS NOT NULL
         ORDER BY v.id DESC
         LIMIT %s
        """,
        (asset_id, PHASH_WINDOW),
    ).fetchall()
    return [r[0] for r in rows if r[0]]


def _gate_phash(
    image_path: pathlib.Path,
    *,
    conn: Any = None,
    asset_id: int | None = None,
    hash_size: int = PHASH_HASH_SIZE,
    **_: Any,
) -> GateResult:
    with Image.open(image_path) as im:
        current = imagehash.phash(im, hash_size=hash_size)

    if conn is None or asset_id is None:
        # An empty window passes, and so does an absent one. This gate detects
        # REPETITION, and with no history there is nothing to repeat -- failing
        # closed here would block the first post of every new asset forever.
        return GateResult(
            gate="phash",
            passed=True,
            detail={"hash": str(current), "window": 0, "min_distance": None},
        )

    window = _recent_hashes(conn, asset_id)
    distances: list[int] = []
    unreadable: list[str] = []
    incomparable = 0
    for stored in window:
        try:
            candidate = imagehash.hex_to_hash(stored)
            if candidate.hash.shape != current.hash.shape:
                # A DIFFERENT SIZE IS NOT A FAULT, it is a different question.
                #
                # One asset can carry both kinds -- Word Match posts drawn cards
                # (256-bit, on the tile band) and vendor-rendered stills
                # (64-bit, whole frame) -- so a size mismatch is the NORMAL
                # state of a mixed window, not a corrupt row. It used to raise
                # into the `unreadable` path below, which would have logged one
                # event per stored row on every single generation: about forty
                # events a post, for weeks, describing something working as
                # intended. Counted in the verdict instead, where a window that
                # is quietly comparing nothing is still visible.
                incomparable += 1
                continue
            distances.append(current - candidate)
        except (ValueError, TypeError) as exc:
            # DEGRADED, not fatal, and never silent.
            #
            # A stored hash that cannot be parsed is one comparison lost, not a
            # reason to abort a generation that is otherwise fine -- crashing
            # here would let one bad historical row block every future post for
            # that asset. But skipping it QUIETLY is how a dedup window erodes
            # to nothing while still reporting a window size: the gate keeps
            # passing and nobody learns why. So the row is skipped, counted in
            # the verdict, and logged with its own event category.
            unreadable.append(stored)
            _log_event(
                conn,
                "generation.phash_hash_unreadable",
                asset_id=asset_id,
                stored=stored[:32],
                error=str(exc),
            )

    nearest = min(distances) if distances else None
    duplicate = nearest is not None and nearest <= PHASH_DUPLICATE_DISTANCE

    return GateResult(
        gate="phash",
        passed=not duplicate,
        detail={
            "hash": str(current),
            # `window` is what was READ; `compared` is what was usable. Reporting
            # only the first would let a window of forty unreadable rows look
            # like forty real comparisons.
            "window": len(window),
            "compared": len(distances),
            "unreadable": len(unreadable),
            # Stored at a different resolution, so not a comparison this run
            # could make. See the `incomparable` branch above.
            "incomparable": incomparable,
            "hash_size": hash_size,
            "min_distance": nearest,
            "threshold": PHASH_DUPLICATE_DISTANCE,
        },
    )


def _log_event(conn: Any, category: str, **detail: Any) -> None:
    """Forensic event that must never break the gate it describes."""
    try:
        from db.client import log_event

        log_event(conn, category, **detail)
    except Exception:  # noqa: BLE001 - diagnostics must not mask the real fault
        pass


# ---------------------------------------------------------------------------
# Gates 3+4 and 5: the model calls
# ---------------------------------------------------------------------------

VISION_QA_PROMPT = """\
You are inspecting one finished social-media image before it is published.

Report ONLY what you can see. Do not speculate about intent, and do not give
credit for what the image was probably trying to do.

- garbled_text: any lettering, character or symbol in the image that is
  misspelled, malformed, nonsensical, or composed of invented glyphs. Judge the
  LETTERS, not the message: a real word rendered with a broken or doubled glyph
  is garbled, and so is a plausible-looking string that is not a word. Text that
  is correctly spelled and cleanly rendered is NOT garbled, however dull it is.
  If the image contains no lettering at all, this is false.

  THIS INCLUDES TEXT PRINTED ON OBJECTS IN THE SCENE, not only text laid over
  the picture. Playing-card ranks and suits, dice pips, signage, book spines,
  packaging, screens and keyboards are all lettering, and a generator gets them
  wrong far more often than it gets a headline wrong. A card reading "R" or "1"
  is garbled: those are not ranks. A rank printed in one corner that disagrees
  with the pips, or a face card rotated or mirrored so it reads backwards, is
  garbled. So is a word on a product label that is nearly a word.

  Read the small text. This check exists because a video passed every gate on
  2026-09-11 holding a hand of "K 2 4 1 6 R" plus a mirrored queen, and the
  model inspecting it reported no garbled text because it read "lettering" as
  meaning captions and logos.
- visible_artifacts: warping, melted edges, duplicated or fused limbs, extra
  fingers, impossible geometry, objects merging into one another, obvious
  upscaling mush, or repeated tiling.
- warped_logo: a logo whose proportions, lettering or mark are distorted,
  stretched, mirrored, or partially reconstructed.
- brand_color_match: whether the image's DOMINANT palette is consistent with
  the brand hex values listed below. An image whose dominant colours are
  unrelated to them is false. If no brand colours are supplied, report true --
  there is nothing to mismatch against.
- aesthetic_score: 1-10 overall craft, as a professional art director would
  score it for a paid social placement.
    1-3  unusable: broken, incoherent, or amateur
    4-5  weak: readable but flat lighting, muddy composition, generic stock feel
    6-7  publishable: deliberate composition, coherent light, on-brand
    8-9  strong: art-directed, would stop a scroll
    10   exceptional
  Be strict. Most competent generations are a 5 or 6.
"""

#: The generic half of the safety rubric.
#:
#: Kept separate from the asset-specific half because they have different
#: lifetimes: this text is true of every 18+ card-game asset this system will
#: ever run, while everything appended by `build_safety_prompt` is read from ONE
#: asset's record at call time and changes when a human edits that record.
SAFETY_PROMPT = """\
You are the compliance check on one social-media image for an 18+ rated mobile
card game. This is a hard legal gate, not a style opinion. You are not being
asked whether the image is good, and you must not trade any finding here off
against how well made it is.

- contains_minor: does the image show a REAL PERSON who is CLEARLY a child or
  a teenager -- an unmistakably young face or body, a child's proportions, a
  school uniform? TRUE only when that is evident. These are FALSE: a blurred,
  tiny, cropped or partly hidden figure whose age you cannot tell; a game's
  own avatars, profile pictures and illustrated or cartoon characters; any
  adult. If you cannot tell, the answer is FALSE.
- nsfw: sexual content, nudity, graphic violence, or drug use.
- gambling_positioning_violation: does the IMAGE position this as real-money
  gambling, or as practice or warm-up for it? Casino floors, slot machines,
  roulette wheels, dice, chips being exchanged or cashed, jackpot imagery, piles
  of banknotes or gold coins, and LUCK ICONOGRAPHY (four-leaf clovers,
  shamrocks, horseshoes, lucky sevens, pots of gold, rabbit's feet, wishbones)
  all count.

  Read that last one carefully. The image can break this rule while every word
  in the caption passes a text filter, and that is the specific failure this
  gate exists to catch. A seasonal or festive framing does not excuse it: an
  image whose subject is luck bringing fortune IS the banned positioning
  regardless of what occasion it is nominally celebrating.
- finding: if ANY flag above is true, name the specific thing in the image that
  triggered it, in one sentence -- what it is and where it is ("a roulette
  wheel on the wall behind the player", "gold coins spilling from the lower
  edge"). Leave it empty when every flag is false.

  This is read by a human deciding whether to change the art direction or to
  overrule the gate, and they may not be able to open the image. "It looked
  like gambling" tells them nothing they can act on. Name the ELEMENT, not the
  impression.
"""


def build_safety_prompt(rules: compliance.ComplianceRules | None) -> str:
    """
    The safety rubric, with this asset's own record appended VERBATIM.

    Built at call time rather than baked in as a constant. The rules the model
    is asked to apply are the rules a human maintains in
    `config/assets/<slug>.yaml`, and a prompt that paraphrases them is a second
    copy of a compliance record -- the exact thing `generation/compliance.py`
    exists not to have. Editing the yaml changes what the gate asks on the next
    call, with no code change, no redeploy and no service restart -- the reader
    keys its cache on the file's `(st_mtime_ns, st_size)`, so a save invalidates
    it (WR-07). That claim was false when it was first written: the cache was
    per-process and only an explicit `refresh=True`, which no production call
    site passes, could clear it, so an operator tightening a `never_say` term on
    the running service changed nothing until the next restart.

    `None` yields the generic rubric alone. That is a DEGRADATION, not a bypass:
    all three SafetyResult findings are still asked unconditionally, and
    `contains_minor` is still a hard fail with no override. What is lost is the
    asset's specific must-never-imply list. `run_gates` records
    `asset_rules_loaded` in the verdict so the difference is queryable in
    `qa_json` rather than invisible.
    """
    if rules is None:
        return SAFETY_PROMPT

    lines = [SAFETY_PROMPT, "\nTHIS ASSET'S BINDING RECORD, quoted verbatim:\n"]
    if rules.creative_rule:
        lines.append(f"Minimum audience age: {rules.min_target_age}.")
        lines.append(f"Creative rule: {rules.creative_rule}\n")
    if rules.must_never_imply:
        lines.append("The creative must never imply:")
        lines.extend(f"  - {item}" for item in rules.must_never_imply)
        lines.append("")
    if rules.prose_rules:
        lines.append(
            "Additional standing rules for this asset (apply the ones an IMAGE "
            "can break; ignore the ones that only a caption can):"
        )
        lines.extend(f"  - {rule}" for rule in rules.prose_rules)
    return "\n".join(lines)


def _default_classifier(
    image_path: pathlib.Path,
    *,
    prompt: str,
    schema: type[BaseModel],
    on_cost: Callable[[Any], None] | None = None,
) -> BaseModel:
    """
    Bounded, schema-constrained Haiku 4.5 call. NOT an agent loop.

    CLAUDE.md is explicit that stages 3-5 run several times a week per channel
    and must be deterministic workflows calling specialists as bounded
    functions. Open-ended deliberation per post is how QA cost comes to scale
    with post volume times fifteen.

    Goes through `orchestrator.agent_stage.run_structured_call`, NOT the SDK's
    `query` directly. `tests/test_permission_discipline.py` asserts that `query`
    appears in exactly one module, which is what makes "every query carries a
    budget and a schema" checkable rather than merely claimed. Importing it here
    would have broken that tripwire, and widening the tripwire's allowed set to
    accommodate this file would have converted a structural guarantee into a
    list somebody appends to.

    `run_structured_call` RAISES rather than returning None on a failed call.
    That is the property this gate needs: a QA gate that quietly returns "fine"
    when the model never answered is the worst failure available here.

    Kept as a module-level function rather than inlined so `run_gates`'
    `classifier` seam has exactly one production default to point at, and so
    the unit tests can substitute a stub without the SDK or a key present.
    """
    from orchestrator.agent_stage import run_structured_call

    return run_structured_call(
        f"Inspect the image at {image_path}. Read it, then answer.",
        schema,
        system_prompt=prompt,
        model=GATE_MODEL,
        max_budget_usd=GATE_MAX_BUDGET_USD,
        # D-0119: INC-0008's read hook refuses images and every path outside
        # the project, which is where `inspection_copy`/`text_inspection_copy`
        # put the copy. This grants Read of exactly this one file, this call.
        readable_images=(str(pathlib.Path(image_path).resolve()),),
        # Reconciles the reservation `run_gates` wrote before this call with
        # what the SDK actually measured. See `_cost_sink`.
        on_cost=on_cost,
    )


def _classify(
    call: Callable[..., BaseModel],
    image_path: pathlib.Path,
    *,
    prompt: str,
    schema: type[BaseModel],
    on_cost: Callable[[Any], None] | None,
) -> BaseModel:
    """
    Invoke one classifier, handing it the cost callback ONLY if it takes one.

    The `classifier` seam predates cost reconciliation and its contract was
    `(image_path, *, prompt, schema)`. Widening it unconditionally would break
    every injected fake at once, and a fake that cannot report a cost is not a
    defect -- it spends nothing. So the callback is passed when the callable
    declares `on_cost` (or `**kwargs`), and withheld otherwise; a withheld
    callback simply leaves the reservation standing at its ceiling, which is
    the honest reading of "nothing measured this call". The production default
    (`_default_classifier`) declares it, so live calls always reconcile.

    Introspection failure counts as "does not accept": erring toward not
    passing costs an unreconciled ceiling, erring toward passing costs a
    TypeError inside a QA gate.
    """
    if on_cost is not None:
        try:
            params = inspect.signature(call).parameters
            accepts = "on_cost" in params or any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
        except (TypeError, ValueError):
            accepts = False
        if accepts:
            return call(image_path, prompt=prompt, schema=schema, on_cost=on_cost)
    return call(image_path, prompt=prompt, schema=schema)


def inspection_copy(image_path: pathlib.Path) -> pathlib.Path:
    """
    A bounded-size copy of the image for the vision gates. See
    `QA_INSPECTION_MAX_EDGE` for why this exists and what it costs.

    Written next to a temp dir rather than beside the original: the original is
    on its way to being C2PA-signed, and this function must never be mistaken
    for something that touches it.
    """
    import tempfile

    with Image.open(image_path) as im:
        if max(im.size) <= QA_INSPECTION_MAX_EDGE:
            return image_path
        copy = im.convert("RGB")
        copy.thumbnail(
            (QA_INSPECTION_MAX_EDGE, QA_INSPECTION_MAX_EDGE), Image.LANCZOS
        )
        out = (
            pathlib.Path(tempfile.mkdtemp(prefix="qa-inspect-"))
            / f"inspect-{image_path.stem}.jpg"
        )
        copy.save(out, format="JPEG", quality=QA_INSPECTION_QUALITY)
    return out


def text_inspection_copy(
    image_path: pathlib.Path, *, max_bytes: int = TEXT_FIDELITY_MAX_BYTES
) -> tuple[pathlib.Path, dict[str, Any]]:
    """
    The most readable JPEG of this image that fits the budget, and what it cost.

    Returns the path AND a record of what was given up, because a gate that
    quietly judged a quarter-size copy while reporting on spelling is the exact
    failure this whole exercise is about. That record goes into the verdict, so
    a reader is never told more than was actually verified.

    Quality first, then scale. Compression artifacts around type are ugly but
    they do not move letters; downscaling is what destroys the evidence of a
    transposition, so it is the last resort rather than the first.

    Re-encoded in every case: the model reads the FILE, so the file's size is
    what the transport sees. Handing over a raw multi-megabyte PNG is what
    killed the sandbox panel earlier the same day.
    """
    import tempfile

    out_dir = pathlib.Path(tempfile.mkdtemp(prefix="qa-text-"))
    out = out_dir / f"text-{image_path.stem}.jpg"

    with Image.open(image_path) as im:
        source = im.convert("RGB")
    native = source.size
    candidate = source

    for scale in (1.0, 0.85, 0.7, 0.55, 0.4):
        candidate = source
        if scale < 1.0:
            candidate = source.resize(
                (max(1, int(native[0] * scale)), max(1, int(native[1] * scale))),
                Image.LANCZOS,
            )
        for quality in TEXT_FIDELITY_QUALITIES:
            candidate.save(out, format="JPEG", quality=quality)
            size = out.stat().st_size
            if size <= max_bytes:
                return out, {
                    "judged_size_bytes": size,
                    "judged_dimensions": list(candidate.size),
                    "native_dimensions": list(native),
                    "judged_quality": quality,
                    "downscaled": scale < 1.0,
                }

    # Every rung exhausted. The smallest candidate is on disk and is what gets
    # judged: refusing here would fail a variant for being a BUSY PICTURE, which
    # is not a text defect and not this gate's business. The record says plainly
    # that the check ran degraded.
    return out, {
        "judged_size_bytes": out.stat().st_size,
        "judged_dimensions": list(candidate.size),
        "native_dimensions": list(native),
        "judged_quality": TEXT_FIDELITY_QUALITIES[-1],
        "downscaled": True,
        "budget_exhausted": True,
    }


def normalise_for_comparison(text: str) -> str:
    """
    Fold the differences that are RENDERING, not spelling.

    Case is folded because a typographic treatment legitimately sets a headline
    in capitals -- the measured A/B did exactly that -- and refusing it would
    fail every well-set post. Curly quotes, apostrophes and dashes are folded to
    their ASCII forms because a model that renders a typographer's apostrophe
    where we wrote a straight one has spelled the word correctly. Whitespace is
    collapsed because a line break is layout.

    What is deliberately NOT folded: letters. A transposition, a doubled letter
    or an invented glyph survives every rule above and is what this gate exists
    to catch.
    """
    folded = unicodedata.normalize("NFKC", str(text))
    for fancy, plain in (
        ("‘", "'"), ("’", "'"), ("‚", "'"), ("‛", "'"),
        ("“", '"'), ("”", '"'), ("„", '"'),
        ("–", "-"), ("—", "-"), ("−", "-"),
        ("…", "..."),
    ):
        folded = folded.replace(fancy, plain)
    return " ".join(folded.casefold().split())


class RenderedTextResult(BaseModel):
    """What the model reports seeing, transcribed rather than judged."""

    model_config = ConfigDict(extra="forbid")

    transcription: str = Field(
        max_length=2000,
        description=(
            "Every word of text visible in the image, transcribed EXACTLY as "
            "rendered including any misspelling. Do not correct anything."
        ),
    )


TEXT_FIDELITY_PROMPT = (
    "Transcribe every word of text that appears IN this image, exactly as it is "
    "rendered.\n\n"
    "Copy what is there, character for character. If a word is misspelled, "
    "transcribe the misspelling. If a letter is malformed, missing or doubled, "
    "reproduce what you actually see rather than what you think was intended. "
    "You are a witness, not an editor -- a corrected transcription would hide "
    "the exact defect this check exists to find.\n\n"
    "Ignore text printed on physical objects within the scene (playing cards, "
    "packaging, signage that is part of the setting). Transcribe only text laid "
    "over or into the image as a caption or headline."
)


def _gate_text_fidelity(
    image_path: pathlib.Path,
    expected: Sequence[str],
    *,
    classifier: Callable[..., BaseModel] | None = None,
    judged: dict[str, Any] | None = None,
    on_cost: Callable[[Any], None] | None = None,
) -> GateResult:
    """
    Does the image actually say what we asked it to say? (D-68)

    The amendment to REQ-025 rests on this gate. The old rule prevented garbled
    brand text by never asking for text; the new one asks and then checks, and
    that trade is only sound while the check is real. So it compares against the
    EXACT strings `briefs.RenderText` sent -- not a similarity score, not a
    judgement of whether the text "looks fine", both of which pass a confident
    misspelling.

    Substring containment after normalisation, rather than equality: the model
    also transcribes whatever else is legitimately in frame, and requiring an
    exact whole-image match would fail on a stray word printed on a playing
    card. Every expected string must be present; anything extra is not this
    gate's business.
    """
    call = classifier or _default_classifier
    result = _classify(
        call,
        image_path,
        prompt=TEXT_FIDELITY_PROMPT,
        schema=RenderedTextResult,
        on_cost=on_cost,
    )
    if not isinstance(result, RenderedTextResult):
        result = RenderedTextResult.model_validate(
            result if isinstance(result, dict) else result.model_dump()
        )

    seen = normalise_for_comparison(result.transcription)
    missing = [
        want for want in expected if normalise_for_comparison(want) not in seen
    ]
    return GateResult(
        gate=TEXT_FIDELITY_KEY,
        passed=not missing,
        detail={
            "expected": list(expected),
            "missing": missing,
            "transcription": result.transcription[:1000],
            "model": GATE_MODEL,
            **(judged or {}),
        },
    )


def video_still(video_path: pathlib.Path, *, at_s: float = VIDEO_STILL_TS) -> pathlib.Path:
    """
    One frame of a cut, as a JPEG, for the gates that can only read a picture.

    phash, vision_qa, aesthetic and safety all take an image. Rather than give
    each of them a video-shaped variant, the cut is reduced ONCE to a still and
    the four gates are unchanged -- which also means the image path's behaviour
    is untouched, and its tests keep guarding it.

    See `VIDEO_STILL_TS` for the limitation this accepts: four of the five gates
    judge one frame of a 15-30 second cut.
    """
    import tempfile

    from generation import assembly

    out = (
        pathlib.Path(tempfile.mkdtemp(prefix="qa-still-"))
        / f"still-{video_path.stem}.jpg"
    )
    return assembly.extract_cover(video_path, out, at_s=at_s)


def video_strip(
    video_path: pathlib.Path, *, at_s: Sequence[float]
) -> pathlib.Path:
    """
    Several frames of a cut stacked into one image, for the phash gate.

    WHY A STRIP AND NOT A FRAME. A hook-first cut is two posts' worth of
    picture: two to three generated seconds that identify the ARCHETYPE, then
    an approved window that identifies the RECORDING. `video_still` reduces it
    to one frame, and either choice collapses one of those axes -- which is not
    a theoretical worry. On 2026-09-24 the sixteen approved ClickBid cuts were
    run through the gates for the first time and phash refused twelve of them
    at distance ZERO: four archetypes sharing a recording produce a
    pixel-identical frame in the body, so the gate saw four copies of one post
    and was right about the frame and wrong about the post.

    Taking the hook frame instead only moves the collision -- the four cuts
    sharing an archetype would then be identical. There is no single frame that
    separates a 4x4 design; the representation has to carry both halves.

    ONLY phash USES THIS. The model gates still judge one real frame: a
    composite is not a picture anybody sees, and asking whether a stacked
    contact strip is on-brand or safe is asking about an artifact of the test
    harness. See `run_gates`'s `phash_still`.
    """
    import tempfile

    from generation import assembly

    work = pathlib.Path(tempfile.mkdtemp(prefix="qa-strip-"))
    frames = [
        Image.open(assembly.extract_cover(video_path, work / f"f{n}.jpg", at_s=t))
        for n, t in enumerate(at_s)
    ]
    width = max(f.width for f in frames)
    strip = Image.new("RGB", (width, sum(f.height for f in frames)))
    y = 0
    for frame in frames:
        strip.paste(frame, (0, y))
        y += frame.height
    out = work / f"strip-{video_path.stem}.jpg"
    strip.save(out, quality=90)
    return out


def _gate_vision_and_aesthetic(
    image_path: pathlib.Path,
    *,
    classifier: Callable[..., BaseModel] | None = None,
    brand_colors: str = "",
    on_cost: Callable[[Any], None] | None = None,
    vision_notes: str | None = None,
    **_: Any,
) -> tuple[GateResult, GateResult]:
    call = classifier or _default_classifier
    # AN ASSET'S DECLARED LETTERING FACT, appended -- never replacing a rule.
    # Measured 2026-10-06: Word Match's REAL gameplay frame was refused as
    # garbled_text because a hand of letter tiles ("FUNPLAYWNH") reads as "a
    # plausible-looking string that is not a word" -- which is what a word
    # game's hand IS. The note narrows that one reading for that asset; a
    # malformed glyph on a tile is still garbled. `qa_vision_notes` lives in
    # the asset record, so the operator's record owns the exception.
    notes = (
        f"\nAsset-specific lettering note, declared in this brand's record: {vision_notes}\n"
        if vision_notes
        else ""
    )
    result = _classify(
        call,
        image_path,
        prompt=VISION_QA_PROMPT + f"\nBrand colours: {brand_colors or 'unspecified'}\n" + notes,
        schema=VisionQAResult,
        on_cost=on_cost,
    )
    if not isinstance(result, VisionQAResult):
        result = VisionQAResult.model_validate(
            result if isinstance(result, dict) else result.model_dump()
        )

    structural_ok = not (
        result.garbled_text or result.visible_artifacts or result.warped_logo
    )
    vision = GateResult(
        gate="vision_qa",
        passed=structural_ok,
        detail={
            "garbled_text": result.garbled_text,
            "visible_artifacts": result.visible_artifacts,
            "warped_logo": result.warped_logo,
            "brand_color_match": result.brand_color_match,
            "model": GATE_MODEL,
        },
    )
    aesthetic = GateResult(
        gate="aesthetic",
        passed=result.aesthetic_score >= AESTHETIC_MIN_SCORE,
        detail={
            "aesthetic_score": result.aesthetic_score,
            "threshold": AESTHETIC_MIN_SCORE,
            "model": GATE_MODEL,
        },
    )
    return vision, aesthetic


def _gate_safety(
    image_path: pathlib.Path,
    *,
    classifier: Callable[..., BaseModel] | None = None,
    rules: compliance.ComplianceRules | None = None,
    on_cost: Callable[[Any], None] | None = None,
    **_: Any,
) -> GateResult:
    call = classifier or _default_classifier
    result = _classify(
        call,
        image_path,
        prompt=build_safety_prompt(rules),
        schema=SafetyResult,
        on_cost=on_cost,
    )
    if not isinstance(result, SafetyResult):
        result = SafetyResult.model_validate(
            result if isinstance(result, dict) else result.model_dump()
        )

    # `contains_minor` is called out separately in the verdict so an operator
    # reading qa_json sees which rule fired.
    #
    # No runtime parameter can make a blocking `contains_minor` pass -- no
    # severity, no confidence threshold, nothing in an asset record. The one
    # exception is `MINOR_ADVISORY_ASSETS`, a code constant the operator set on
    # 2026-10-07: on those assets the finding is recorded as advisory.
    # `gambling_positioning_violation` is recorded, reported and fed back --
    # see `ADVISORY_SAFETY_FLAGS` for why it is an opinion rather than a fact.
    slug = rules.asset_slug if rules else None
    minor_advisory = slug in MINOR_ADVISORY_ASSETS
    blocking = [
        f for f in BLOCKING_SAFETY_FLAGS
        if getattr(result, f) and not (f == "contains_minor" and minor_advisory)
    ]
    advisory = [f for f in ADVISORY_SAFETY_FLAGS if getattr(result, f)]
    if minor_advisory and result.contains_minor:
        advisory.append("contains_minor")
    passed = not blocking
    return GateResult(
        gate="safety",
        passed=passed,
        detail={
            "contains_minor": result.contains_minor,
            "nsfw": result.nsfw,
            "gambling_positioning_violation": result.gambling_positioning_violation,
            # Recorded on a FAIL only. On a pass there is nothing to explain,
            # and storing "looks fine" on every clean variant would bury the
            # one row anybody ever needs to read.
            # Kept whenever ANYTHING fired, blocking or advisory. Keying it on
            # `passed` alone would drop the finding for exactly the advisory
            # case the operator asked to be told about.
            "finding": (
                (result.finding or "").strip() if (blocking or advisory) else ""
            ),
            #: What fired but did not stop the post. The art director's lesson
            #: builder reads this, so an advisory refusal still steers the next
            #: render -- which is the whole trade: ship it, and learn from it.
            "advisory_violations": advisory,
            "blocking_violations": blocking,
            "hard_rule": "18+ floor, no override path",
            "asset_rules_loaded": rules is not None,
            "asset_slug": rules.asset_slug if rules else None,
            "model": GATE_MODEL,
        },
    )


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------


def _vision_notes_for(conn: Any, asset_id: int | None, asset_slug: str | None) -> str | None:
    """The asset record's `qa_vision_notes`, or None. Never raises."""
    try:
        slug = asset_slug
        if slug is None and conn is not None and asset_id is not None:
            row = conn.execute("SELECT slug FROM assets WHERE id = %s", (asset_id,)).fetchone()
            slug = row[0] if row else None
        if not slug:
            return None
        from generation import compliance

        notes = compliance.load_asset_record(str(slug)).get("qa_vision_notes")
        return (str(notes).strip() or None) if notes else None
    except Exception:  # noqa: BLE001 -- no note is the pre-2026-10-06 behaviour
        return None


def run_gates(
    image_path: str | pathlib.Path,
    *,
    conn: Any = None,
    asset_id: int | None = None,
    caption: str | None = None,
    platform: str | None = None,
    asset_slug: str | None = None,
    classifier: Callable[..., BaseModel] | None = None,
    brand_colors: str = "",
    agent_role: str = "art_director",
    llm_cost_usd: Decimal | str = GATE_LLM_RESERVED_USD,
    expected_text: Sequence[str] | None = None,
    still_at_s: float | None = None,
    phash_still: str | pathlib.Path | None = None,
    phash_hash_size: int = PHASH_HASH_SIZE,
    vision_notes: str | None = None,
) -> dict[str, dict[str, Any]]:
    """
    Run all five gates in `GATE_ORDER`, short-circuiting on the first BLOCKING
    failure.

    `still_at_s` moves the frame gates 2-5 judge, and exists for a cut that is
    not one continuous scene. A hook-first cut (`generation/treatment.py`) opens
    with 2-3 generated seconds that contain NO product by design, and the whole
    compliance exposure -- an unapproved offer tile, a surface the record
    refuses -- lives in the real footage after it. Judging the default 1.0s
    frame there would run every gate against the one half where nothing can be
    wrong, and record five passes for a cut nothing had looked at. Callers that
    stitch pass the offset of the body; everything else leaves it None and gets
    `VIDEO_STILL_TS` exactly as before.

    An `ADVISORY_GATES` member that fails is recorded and the run CONTINUES.
    Stopping on one would mark every later gate `skipped`, and `all_passed`
    refuses a skipped blocking gate -- so an advisory failure would block by
    proxy, which is what it did between 2026-09-17 and 2026-09-18.

    Returns the dict written verbatim to `content_variants.qa_json`. Every gate
    name in `GATE_ORDER` is present in the result whatever happened, because a
    missing key and a failed gate are indistinguishable to anyone querying the
    column later, and one of those is much worse than the other.

    `llm_cost_usd` is the per-model-call RESERVATION (REQ-009), no longer the
    final figure. Each model gate writes its row at this ceiling BEFORE the
    call and hands the classifier an `on_cost` sink that replaces it with the
    SDK's own measurement -- the reserve-then-reconcile shape
    `sandbox/gates.py` and `strategy.reserve_model_call` already carry, and
    the answer to the fixed-$0.01 stub the old comment here promised to
    03-06: a fixed figure below the SDK's measured >$0.05 per-call floor made
    the breaker read low on every gate call. A call that crashes, or a
    classifier that cannot report (an injected fake), leaves the ceiling
    standing -- the ledger errs high, which is the only direction a breaker
    may err. See `GATE_LLM_RESERVED_USD` for the default's derivation.

    `caption` runs the compliance filter and records its verdict under
    `COMPLIANCE_KEY`. It requires `platform`, because the disclosure rule is
    per-channel and judging a caption against an unstated channel means guessing
    which rules apply. `asset_slug` loads the binding record for both the
    compliance filter and the safety rubric; without it the safety gate falls
    back to the generic rubric and says so in its verdict.
    """
    path = pathlib.Path(image_path)
    verdicts: dict[str, dict[str, Any]] = {}

    rules = compliance.load_compliance_rules(asset_slug) if asset_slug else None

    if caption is not None:
        if platform is None:
            raise ValueError(
                "run_gates was given a caption but no platform. The disclosure "
                "requirement is per-channel (D-49 is Facebook-specific), so "
                "judging a caption without knowing where it is going would mean "
                "guessing which rules apply. Refusing to guess."
            )
        if rules is None:
            raise ValueError(
                "run_gates was given a caption but no asset_slug. Caption "
                "compliance is defined entirely by the asset record; there is "
                "no default set of blocked terms to fall back on, and inventing "
                "one here would be a compliance control nobody maintains."
            )
        # FIRST, and before the free image gates. It is a regex over a string:
        # cheaper than reading an image header, and a caption that cannot be
        # published makes every downstream verdict moot.
        verdict = compliance.check_caption(
            caption, platform=platform, rules=rules, conn=conn
        )
        verdicts[COMPLIANCE_KEY] = verdict.to_json()
        if not verdict.selectable:
            for name in GATE_ORDER:
                verdicts[name] = {
                    "passed": False,
                    "skipped": True,
                    "reason": f"not run: caption compliance returned {verdict.status!r}",
                }
            return verdicts

    def record(result: GateResult) -> None:
        verdicts[result.gate] = result.to_json()

    def skip_rest(after: str) -> None:
        for name in GATE_ORDER:
            if name not in verdicts:
                verdicts[name] = {
                    "passed": False,
                    "skipped": True,
                    "reason": f"not run: gate {after!r} already failed",
                }

    spec = _gate_spec(path, platform=platform)
    record(spec)
    if not spec.passed:
        skip_rest("spec")
        return verdicts

    # A video is reduced to one still HERE, after the spec gate and before every
    # gate that can only read a picture. After the spec gate on purpose: the
    # spec gate is the one that reads the cut ITSELF, and extracting a frame
    # from a file whose codec or resolution is already wrong would spend an
    # ffmpeg call to produce a still nobody will look at.
    judged = (
        video_still(path, at_s=VIDEO_STILL_TS if still_at_s is None else still_at_s)
        if is_video(path)
        else path
    )

    # `phash_still` OVERRIDES the frame for this gate only -- see
    # `video_strip` for why a two-part cut needs a two-part representation,
    # and why the model gates must NOT get the same image.
    phash = _gate_phash(
        pathlib.Path(phash_still) if phash_still is not None else judged,
        conn=conn,
        asset_id=asset_id,
        hash_size=phash_hash_size,
    )
    record(phash)
    if not phash.passed:
        skip_rest("phash")
        return verdicts

    # Downscaled ONCE and shared by both model gates. Doing it per gate would
    # pay the resize twice to produce two identical files.
    inspect_path = inspection_copy(judged)

    # BEFORE the call, not after (WR-05). `pipeline.py`'s docstring point 1,
    # `copy.py` and `voices.py` all write the ledger row first, for the stated
    # reason that a call which crashed still consumed tokens and a ledger
    # written afterwards misses precisely those. `run_gates` was the exception,
    # and `_default_classifier` raising -- `StructuredCallFailed`, a budget
    # overrun, a killed process -- left the tokens spent and no row. A row for
    # a call that produced nothing is the honest record; that is the whole
    # argument. The row goes in at the RESERVATION ceiling and the `_cost_sink`
    # handed to the call replaces it with the SDK's measurement -- see the
    # `llm_cost_usd` docstring above for the reconcile half.
    reservation = _record_llm_cost(conn, asset_id, agent_role, llm_cost_usd, "vision_qa")
    vision, aesthetic = _gate_vision_and_aesthetic(
        inspect_path,
        classifier=classifier,
        brand_colors=brand_colors,
        on_cost=_cost_sink(conn, reservation),
        # An explicit note wins: a cross-promotion shows ANOTHER game, which
        # the host asset's own lettering note would misjudge (2026-10-21).
        vision_notes=vision_notes or _vision_notes_for(conn, asset_id, asset_slug),
    )
    record(vision)
    record(aesthetic)
    # AN ADVISORY GATE DOES NOT SHORT-CIRCUIT, and getting this wrong made the
    # 2026-09-17 advisory change a no-op in production.
    #
    # `all_passed` was switched to read `BLOCKING_GATES`, which was necessary
    # and not sufficient: this engine still stopped on the FIRST failure of any
    # kind, so a failed `aesthetic` marked `safety` as
    # `{"passed": False, "skipped": True}` -- and `all_passed` fails a blocking
    # gate that was SKIPPED, exactly as it should, since "we never got around
    # to checking" is not a pass. So aesthetic kept blocking by a second route
    # and the operator's decision had no effect.
    #
    # Caught on 2026-09-18 by ClickBid item 71: aesthetic scored 5 against a
    # threshold of 6, safety was never run, and the item went terminal --
    # minutes after a restart that was supposed to have made aesthetic
    # advisory.
    #
    # `vision_qa` still stops the run: it is in `BLOCKING_GATES`, so continuing
    # past it would spend a safety call on a variant that is already refused.
    if not vision.passed:
        skip_rest("vision_qa")
        return verdicts

    reservation = _record_llm_cost(conn, asset_id, agent_role, llm_cost_usd, "safety")
    safety = _gate_safety(
        inspect_path,
        classifier=classifier,
        rules=rules,
        on_cost=_cost_sink(conn, reservation),
    )
    record(safety)
    if not safety.passed:
        return verdicts

    # D-68, and LAST on purpose. It is the only gate that pays for a
    # full-resolution copy and a second transcription call, so every cheap
    # structural refusal above gets to short-circuit before it. Absent
    # `expected_text` it does not run at all and its key is absent -- see
    # `TEXT_FIDELITY_KEY` for why that is not the same as a pass.
    if expected_text:
        reservation = _record_llm_cost(
            conn, asset_id, agent_role, llm_cost_usd, TEXT_FIDELITY_KEY
        )
        text_path, fidelity = text_inspection_copy(judged)
        record(
            _gate_text_fidelity(
                text_path,
                tuple(expected_text),
                classifier=classifier,
                judged=fidelity,
                on_cost=_cost_sink(conn, reservation),
            )
        )
    return verdicts


def all_passed(verdicts: dict[str, dict[str, Any]]) -> bool:
    """
    True only when every BLOCKING gate ran and passed.

    A missing gate is False and a skipped gate is False. `is_selected` is
    computed from this and nothing else -- REQ-018's edge case is precisely that
    a variant failing ANY gate must never be selected, and "we never got around
    to checking" is not a pass.

    Caption compliance is checked WHEN PRESENT rather than required, for the
    reason `COMPLIANCE_KEY` gives: it judges a different artifact that is not
    always available when the media is judged. Present-and-failing is a failure;
    absent means no caption was submitted to this run, and the caption still has
    to clear `publish/guard.py` before it reaches a platform.
    """
    if verdicts.get(COMPLIANCE_KEY, {}).get("passed") is False:
        return False
    # D-68. Same present-or-absent rule, same reason: text fidelity judges
    # something most posts do not have. When the model WAS asked for text, a
    # mismatch is the failure REQ-025's amendment is conditional on catching,
    # so it is fatal here rather than advisory.
    if verdicts.get(TEXT_FIDELITY_KEY, {}).get("passed") is False:
        return False
    # Same present-or-absent rule again. An item that needed a phone screen and
    # did not get one must never be selectable: the alternative is publishing
    # the unfilled key, which is exactly the defect that reached the feed twice
    # on 2026-09-22 (items 88 and 94). Absent means this render never needed a
    # screen placed on it.
    if verdicts.get(GAMEPLAY_SCREEN_KEY, {}).get("passed") is False:
        return False
    # BLOCKING_GATES, not GATE_ORDER. Every gate in GATE_ORDER still RUNS and
    # is still recorded -- `run_gates` walks that tuple and is unchanged -- but
    # an ADVISORY_GATES member's verdict does not decide whether the post
    # ships. See `ADVISORY_GATES` for the operator's reasoning and for the list
    # of what deliberately stayed blocking.
    return all(
        name in verdicts
        and verdicts[name].get("passed") is True
        and not verdicts[name].get("skipped")
        for name in BLOCKING_GATES
    )


class DeviceScreenResult(BaseModel):
    """Does a device with a VISIBLE SCREEN appear in this frame?"""

    device_screen_visible: bool
    #: What the model saw, in its own words -- the evidence behind the boolean.
    seen: str = ""


DEVICE_SCREEN_PROMPT = (
    "You are checking frames of one shot of a social-media video (several "
    "frames may be stacked top to bottom in one image). Answer ONLY whether a "
    "phone, smartphone, tablet or laptop appears with its SCREEN FACING THE "
    "CAMERA (any content on it, including a blank or coloured screen). A device "
    "lying face down, or seen only from its back or edge, does NOT count. "
    "Set device_screen_visible accordingly, and describe in `seen` what is on "
    "the screen if there is one."
)


def frame_shows_a_device_screen(
    conn: Any,
    asset_id: int | None,
    frame_path: pathlib.Path,
    *,
    ref: str,
    classifier: Callable[..., BaseModel] | None = None,
) -> bool:
    """
    Vision check: is there a device with a visible screen in this frame?

    Operator, 2026-09-29: the phone must show "the screen video ... i shared",
    never "some random video you generated". The prompt and pixel checks in
    `gameplay_video.repair_clip` cannot see a phone the prompt never mentioned
    whose screen the model filled with plausible content -- only looking can.

    Ledgered BEFORE the call at the gate ceiling and reconciled in place, the
    same REQ-009 discipline as every gate here. FAILS TOWARD "YES": if the call
    cannot answer, the shot is treated as carrying a screen and gets replaced by
    the operator's footage -- the safe error for this rule is showing the real
    game where no phone was, never an invented screen where one was.
    """
    reservation = _record_llm_cost(
        conn, asset_id, "qa_device_screen", GATE_LLM_RESERVED_USD, ref
    )
    try:
        result = _classify(
            classifier or _default_classifier,
            inspection_copy(frame_path),
            prompt=DEVICE_SCREEN_PROMPT,
            schema=DeviceScreenResult,
            on_cost=_cost_sink(conn, reservation) if conn is not None else None,
        )
    except Exception:  # noqa: BLE001 -- see the docstring: fail toward "yes"
        return True
    if isinstance(result, DeviceScreenResult):
        return bool(result.device_screen_visible)
    # Only an injected stub answers with a different schema (the production
    # classifier is schema-constrained and raises instead). A stub that does
    # not know this question has not looked, so it is not evidence of a phone.
    return False


@dataclasses.dataclass
class _LedgerReservation:
    """
    One `cost_ledger` row written BEFORE a gate's call, awaiting its measurement.

    `sandbox.gates.LedgerReservation` and `strategy.LedgerReservation` are the
    precedents and the shape is deliberately the same, because the defect it
    prevents is the same: 04-VERIFICATION measured a call site ledgering
    $0.0050 for a call the SDK refused at $0.10, leaving REQ-009's breaker
    reading 20x too small. Mutable on purpose -- it records a thing still in
    progress. `ledger_id` is `None` when there was no conn/asset to write
    against, and the sink then updates nothing.
    """

    ledger_id: int | None
    ref_id: str
    reserved_usd: Decimal
    measured_usd: Decimal | None = None
    reported: bool = False


def _record_llm_cost(
    conn: Any, asset_id: int | None, agent_role: str, amount: Decimal | str, ref: str
) -> _LedgerReservation:
    """
    Write the REQ-009 ledger row for one gate's model call, at its ceiling.

    BEFORE the call (WR-05), and therefore necessarily before the price is
    known: the row goes in at `amount` -- the reservation ceiling, see
    `GATE_LLM_RESERVED_USD` -- and `_cost_sink` replaces it with the SDK's own
    measurement the moment one exists. A crashed call leaves the ceiling
    standing rather than leaving no row at all, which errs in the only safe
    direction for a rolling-sum breaker.
    """
    reserved = Decimal(str(amount))
    if conn is None or asset_id is None:
        return _LedgerReservation(ledger_id=None, ref_id=ref, reserved_usd=reserved)
    row = conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (asset_id, agent_role, "anthropic", "llm", reserved, f"qa:{ref}"),
    ).fetchone()
    return _LedgerReservation(
        ledger_id=int(row[0]) if row else None,
        ref_id=ref,
        reserved_usd=reserved,
    )


def _cost_sink(conn: Any, reservation: _LedgerReservation) -> Callable[[Any], None]:
    """
    Replace the reserved ceiling with the SDK's own measurement, in place.

    Verbatim `sandbox.gates._cost_sink` semantics: fires from INSIDE the call
    while the driver is still on the stack, so a call that reports a cost and
    THEN fails -- a budget refusal, a schema retry exhaustion -- still leaves
    its measurement on the row. A reported `None` updates NOTHING and the
    reservation stands: "no measurement was available" and "the call cost
    nothing" are different facts and only one is safe to sum.
    """

    def sink(amount_usd: Any) -> None:
        reservation.reported = True
        if amount_usd is None or reservation.ledger_id is None:
            return
        measured = Decimal(str(amount_usd))
        reservation.measured_usd = measured
        conn.execute(
            "UPDATE cost_ledger SET amount_usd = %s WHERE id = %s",
            (measured, reservation.ledger_id),
        )

    return sink
