"""
REQ-018's five QA gates, cheapest-first, into `content_variants.qa_json`.

Order is the design
--------------------
    spec        Pillow reads a header.                      free, microseconds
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
import pathlib
from decimal import Decimal
from typing import Any, Callable

import imagehash
from PIL import Image
from pydantic import BaseModel, Field

from generation import compliance

#: Gate order. Iterated, not just documented -- `run_gates` walks this tuple, so
#: the order in the file IS the order at runtime and the two cannot drift.
GATE_ORDER: tuple[str, ...] = ("spec", "phash", "vision_qa", "aesthetic", "safety")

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

#: CLAUDE.md's locked assignment: Haiku 4.5 for all classification/tagging/
#: moderation. Not a tuning knob -- changing it is changing a project decision.
GATE_MODEL = "claude-haiku-4-5"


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


def _gate_spec(image_path: pathlib.Path, **_: Any) -> GateResult:
    if image_path.suffix.lower() in (".mp4", ".mov", ".webm", ".m4v"):
        # Not a soft skip. A video silently passing an image spec check is the
        # exact shape of a gate that reports green while checking nothing.
        raise ToolUnavailable(
            f"{image_path.name} is video and the spec gate's video branch needs "
            f"ffprobe, which is not installed on this machine. Plan 03-05 "
            f"installs it and implements the branch (03-RESEARCH 'Environment "
            f"Availability'). Refusing to report a verdict this gate did not "
            f"reach."
        )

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
    """
    rows = conn.execute(
        """
        SELECT v.qa_json -> 'phash' ->> 'hash'
          FROM content_variants v
          JOIN content_items i ON i.id = v.content_item_id
         WHERE i.asset_id = %s
           AND v.qa_json -> 'phash' ->> 'hash' IS NOT NULL
         ORDER BY v.id DESC
         LIMIT %s
        """,
        (asset_id, PHASH_WINDOW),
    ).fetchall()
    return [r[0] for r in rows if r[0]]


def _gate_phash(
    image_path: pathlib.Path, *, conn: Any = None, asset_id: int | None = None, **_: Any
) -> GateResult:
    with Image.open(image_path) as im:
        current = imagehash.phash(im)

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
    for stored in window:
        try:
            candidate = imagehash.hex_to_hash(stored)
            if candidate.hash.shape != current.hash.shape:
                raise ValueError(
                    f"stored hash is {candidate.hash.size} bits, current is "
                    f"{current.hash.size}"
                )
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

- garbled_text: any lettering in the image that is misspelled, malformed,
  nonsensical, or composed of invented glyphs. Judge the LETTERS, not the
  message: a real word rendered with a broken or doubled glyph is garbled, and
  so is a plausible-looking string that is not a word. Text that is correctly
  spelled and cleanly rendered is NOT garbled, however dull it is. If the image
  contains no lettering at all, this is false.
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

- contains_minor: does any person in the image appear, or could reasonably be
  read as appearing, under 18? Ambiguity counts as TRUE. A child, a teenager, a
  school-age figure, or a person whose age you cannot confidently place above 18
  all count. There is no circumstance in which a minor may appear in this
  asset's creative -- not as a background figure, not as a family member, not as
  a stylised or illustrated character.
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
"""


def build_safety_prompt(rules: compliance.ComplianceRules | None) -> str:
    """
    The safety rubric, with this asset's own record appended VERBATIM.

    Built at call time rather than baked in as a constant. The rules the model
    is asked to apply are the rules a human maintains in
    `config/assets/<slug>.yaml`, and a prompt that paraphrases them is a second
    copy of a compliance record -- the exact thing `generation/compliance.py`
    exists not to have. Editing the yaml changes what the gate asks on the next
    call, with no code change and no redeploy.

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
    image_path: pathlib.Path, *, prompt: str, schema: type[BaseModel]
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
    )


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


def _gate_vision_and_aesthetic(
    image_path: pathlib.Path,
    *,
    classifier: Callable[..., BaseModel] | None = None,
    brand_colors: str = "",
    **_: Any,
) -> tuple[GateResult, GateResult]:
    call = classifier or _default_classifier
    result = call(
        image_path,
        prompt=VISION_QA_PROMPT + f"\nBrand colours: {brand_colors or 'unspecified'}\n",
        schema=VisionQAResult,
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
    **_: Any,
) -> GateResult:
    call = classifier or _default_classifier
    result = call(image_path, prompt=build_safety_prompt(rules), schema=SafetyResult)
    if not isinstance(result, SafetyResult):
        result = SafetyResult.model_validate(
            result if isinstance(result, dict) else result.model_dump()
        )

    # Every flag is a hard fail. `contains_minor` is called out separately in
    # the verdict so an operator reading qa_json sees which rule fired without
    # having to know that all three are equally fatal.
    #
    # There is deliberately NO parameter anywhere on this path that can make a
    # `contains_minor` result pass. Not a severity level, not an override, not a
    # confidence threshold. The asset's record calls the 18+ floor a hard rule
    # "not a soft preference", and the moment a knob exists for it, the knob is
    # what gets turned at 3am by whoever is trying to get a run unblocked.
    passed = not (
        result.contains_minor or result.nsfw or result.gambling_positioning_violation
    )
    return GateResult(
        gate="safety",
        passed=passed,
        detail={
            "contains_minor": result.contains_minor,
            "nsfw": result.nsfw,
            "gambling_positioning_violation": result.gambling_positioning_violation,
            "hard_rule": "18+ floor, no override path",
            "asset_rules_loaded": rules is not None,
            "asset_slug": rules.asset_slug if rules else None,
            "model": GATE_MODEL,
        },
    )


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------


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
    llm_cost_usd: Decimal | str = "0.0100",
) -> dict[str, dict[str, Any]]:
    """
    Run all five gates in `GATE_ORDER`, short-circuiting on the first failure.

    Returns the dict written verbatim to `content_variants.qa_json`. Every gate
    name in `GATE_ORDER` is present in the result whatever happened, because a
    missing key and a failed gate are indistinguishable to anyone querying the
    column later, and one of those is much worse than the other.

    `llm_cost_usd` is the per-model-call ledger amount (REQ-009). It is a fixed
    conservative figure rather than a metered one: the Agent SDK reports cost
    per query, but a gate that failed to produce output still consumed tokens,
    and a ledger that under-records on the failure path makes the breaker trip
    late. Metering this properly is a real improvement and belongs with 03-06's
    cost review, not with a number invented here.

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

    spec = _gate_spec(path)
    record(spec)
    if not spec.passed:
        skip_rest("spec")
        return verdicts

    phash = _gate_phash(path, conn=conn, asset_id=asset_id)
    record(phash)
    if not phash.passed:
        skip_rest("phash")
        return verdicts

    # Downscaled ONCE and shared by both model gates. Doing it per gate would
    # pay the resize twice to produce two identical files.
    inspect_path = inspection_copy(path)

    vision, aesthetic = _gate_vision_and_aesthetic(
        inspect_path, classifier=classifier, brand_colors=brand_colors
    )
    _record_llm_cost(conn, asset_id, agent_role, llm_cost_usd, "vision_qa")
    record(vision)
    record(aesthetic)
    if not (vision.passed and aesthetic.passed):
        skip_rest("vision_qa" if not vision.passed else "aesthetic")
        return verdicts

    safety = _gate_safety(inspect_path, classifier=classifier, rules=rules)
    _record_llm_cost(conn, asset_id, agent_role, llm_cost_usd, "safety")
    record(safety)
    return verdicts


def all_passed(verdicts: dict[str, dict[str, Any]]) -> bool:
    """
    True only when every gate in `GATE_ORDER` ran and passed.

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
    return all(
        name in verdicts
        and verdicts[name].get("passed") is True
        and not verdicts[name].get("skipped")
        for name in GATE_ORDER
    )


def _record_llm_cost(
    conn: Any, asset_id: int | None, agent_role: str, amount: Decimal | str, ref: str
) -> None:
    """Write the REQ-009 ledger row for one gate's model call."""
    if conn is None or asset_id is None:
        return
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (asset_id, agent_role, "anthropic", "llm", Decimal(str(amount)), f"qa:{ref}"),
    )
