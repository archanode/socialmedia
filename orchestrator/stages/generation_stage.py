"""
Stage 4: generation, as a real pipeline stage on the production state machine.

What this adds that `generate_variant` did not have
----------------------------------------------------
03-01 built the pipeline and left a bounded sleep loop in it, with a note that
turning it into a stage-tick resume was 03-06's work. This is that: the durable
handle is the `generation_jobs` row, a tick that finds an in-flight job POLLS it
rather than starting again, and a tick that finds it still running ENDS -- it
does not hold a `pipeline_stages` claim, a heartbeat thread and a connection
through a fifteen-minute render.

A deterministic workflow, not deliberation
-------------------------------------------
CLAUDE.md is explicit that stages 3-5 run several times a week per channel and
must be bounded function calls rather than open-ended agent deliberation, because
getting that wrong makes cost scale with post volume x 15. So this body is a
loop over two named calls -- `generate_copy`, then `generate_variant` -- with no
agent in the control flow. Every model call inside them is schema-bounded and
already priced.

Three refusals, in order, before any of that
---------------------------------------------
1. The USD spend cap, checked by `orchestrator/state_machine.py` immediately
   before this stage is claimed. Not repeated here.
2. The LIVE credit balance (`db.spend_guard.check_credit_floor`). The ledger the
   cap sums only ever sees calls this system makes, and the Higgsfield pool is
   shared with the operator's manual Studio use -- ~219 credits, about 19% of
   the monthly allowance, moved in one day 2026-09-03 without a single ledger
   row. A guard that never asks the vendor authorises a stage against a drained
   pool, and the run then dies mid-cycle on a hard vendor error instead of
   refusing gracefully. A balance that cannot be READ is also a refusal.
3. The brand kit. `load_brand_kit` refuses rather than defaulting to a system
   typeface, so an asset whose kit has not been delivered generates nothing
   instead of generating something off-brand that succeeds.

Where the creative direction comes from, and why there is no default
----------------------------------------------------------------------
`brief_for` has NO production default. What a post is about is Stage 3's output
(the calendar and tactics, Phase 5); this stage decides how it gets MADE. A
default here would be this stage inventing creative direction -- deriving a
scene prompt from a tactic's causal-mechanism text, say -- which is exactly the
kind of plausible-looking fabrication that is invisible once it is published.

So with no brief source wired, a tick RESUMES everything in flight (which needs
no brief: the replay record is persisted) and STARTS nothing. That is the
correct unattended behaviour, and it is the same fact the disabled-by-default
scheduler trigger states: there is no calendar yet.

REQ-012
--------
`is_exploration` is not read, written or filtered on anywhere in this module.
The exploration floor is Phase 5's, and a generation stage that quietly skipped
exploration items would starve the floor before the code enforcing it exists.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import logging
import os
import pathlib
import shutil
import tempfile
from decimal import Decimal
from typing import Any, Callable, Sequence

from config import settings
from config.story_types import NON_LEVELS, UNSPECIFIED
from db.client import log_event
from db.spend_guard import CreditBalanceExhausted, check_credit_floor
from generation import (
    art_direction,
    attribution,
    brand_kit as brand_kit_module,
    clickbid_motion,
    compliance,
    gameplay,
    grs_cut,
    grs_image_lane,
    pipeline,
    treatment,
    ugc,
)
from generation import text_overlays
from generation.qa_gates import (
    COMPLIANCE_KEY,
    GAMEPLAY_SCREEN_KEY,
    GATE_ORDER,
    TEXT_FIDELITY_KEY,
)
from sandbox.gates import SANDBOX_BLOCK_KEY
from ops.brief_gate import (
    GATED_LANES,
    REJECTED,
    brief_record,
    store_pending_brief,
)
from generation.copy import OccasionBriefRefused
from generation.briefs import GenerationBriefRefused
from generation.art_direction import DirectionInputMissing
from generation.copy import CopyGenerationFailed, CopyRefused, generate_copy
from generation.higgsfield_cli import CredentialsTorn, credit_balance
from generation.pipeline import (
    PROVIDER,
    GenerationFailed,
    GenerationPending,
    SubmitOutcomeUnknown,
)
from orchestrator.agent_stage import StructuredCallFailed
from orchestrator.state_machine import PIPELINES, STAGE_REGISTRY
from agents.hypotheses import formats_for
from strategy.cascade import CascadeFailed

logger = logging.getLogger(__name__)

#: The stage name in `pipeline_stages.stage_name` and `STAGE_REGISTRY`.
STAGE_NAME = "generate"

#: The `pipeline_runs.pipeline_type` this stage belongs to.
PIPELINE_TYPE = "generation"

#: `content_items.status` values this stage will pick up. Both spellings are
#: live: `ops/submit.py` writes 'draft' for a hand-made post and the video-lane
#: tests write 'planned'. Accepting both here rather than normalising one away
#: keeps this stage from being the place a vocabulary decision gets made
#: silently -- `content_items.status` deliberately has no CHECK constraint
#: because nobody has defined that vocabulary yet.
GENERATION_INPUT_STATUSES = ("planned", "draft")

#: Written when a variant came out selected.
STATUS_GENERATED = "generated"

#: Written when the five gates refused it. A DISTINCT status from 'refused',
#: which `ops/submit.py` uses for a channel-level payload refusal: an operator
#: reading this column needs to know whether the words were rejected or the
#: picture was. Both are terminal for this item either way -- the point of
#: writing anything here is that the next tick must not regenerate it, because
#: an item that is picked up forever is a credit loop wearing a retry's costume.
STATUS_GATE_FAILED = "gate_failed"

#: Written when a variant cannot be resumed and a human has to settle it.
#:
#: Written when a HUMAN JUDGEMENT rejected the creative that every gate passed.
#:
#: A fourth spelling, and it earns its own for this file's stated reason: "an
#: operator reading this column needs to know whether the words were rejected or
#: the picture was". `gate_failed` means an automated rule refused it. `refused`
#: means a channel would not take the payload. `declined` means the work was
#: publishable and somebody decided it was not good enough -- which is the only
#: one of the three that says nothing is broken.
#:
#: First used 2026-09-11 on the story video whose cards were invisible: six
#: gates green, thirteen of fifteen personas against, and the call made on the
#: creative rather than on a rule. Terminal like the others, so the next tick
#: cannot pick it up, and reachable again only through `ops/regenerate.py`.
STATUS_DECLINED = "declined"

#: A THIRD spelling, distinct from both 'gate_failed' and 'refused', because the
#: operator instruction is different from either: nothing is wrong with the
#: words or the picture, and there may be nothing wrong at all -- an ambiguous
#: submit may have queued and charged for a job whose handle never reached us.
#: The action is "list the provider's recent jobs and reconcile", never "retry".
#: Terminal for the automatic passes either way: it is not in
#: `GENERATION_INPUT_STATUSES`, and the variant's job rows are moved out of
#: `pending_variants`' reach in the same handler.
STATUS_NEEDS_RECONCILIATION = "needs_reconciliation"

#: Written when generation definitively failed for this item -- a clip that came
#: back terminally not-success, a resume whose recorded state does not add up.
#: Distinct from 'needs_reconciliation' because here the platform DID answer, so
#: there is nothing at the vendor to go looking for. Distinct from 'gate_failed'
#: because no gate ran: there is no artifact to judge.
STATUS_GENERATION_FAILED = "generation_failed"

#: Written when the brief source could not say what this item is ABOUT.
#:
#: A FOURTH spelling, and it earns one on the same test the other three are held
#: to: the operator instruction is different from all of them. No gate ran and
#: there is no artifact to judge ('gate_failed'), the vendor was never asked so
#: there is nothing to reconcile ('needs_reconciliation'), and generation did
#: not fail because it never started ('generation_failed'). What happened is
#: upstream of every one of those -- the item's lane has no decided model, its
#: `content_attributes` row is missing, or the direction call produced nothing
#: usable -- and the fix is upstream too.
#:
#: Terminal for the automatic passes, like the other three and for the same
#: reason: it is not in `GENERATION_INPUT_STATUSES`. That is load-bearing here
#: rather than incidental, because `MAX_ITEMS_PER_TICK` is 1 -- an item left at
#: 'planned' would be handed to the next tick, and the next, and the queue
#: behind it would never advance.
STATUS_UNDIRECTED = "undirected"

#: How many NEW items one tick may start. One, deliberately. A tick that starts
#: a batch spends the whole batch's credits before any of it has been seen, and
#: the resume pass means a queue drains at one item per tick anyway rather than
#: stalling. Raising this is a cadence decision that belongs with the calendar.
MAX_ITEMS_PER_TICK = 1

#: Lanes this stage will not START work on. Empty means every lane runs.
#:
#: EMPTY as of 2026-09-14. Built that morning when Higgsfield hit its credit
#: reserve floor mid-video and the operator said "move to image only posts for
#: now"; emptied hours later when they topped up 2,000 credits and re-enabled
#: video. Kept because the lever is the cheap answer to "this lane costs too
#: much this week" and rebuilding it under pressure is how it gets built wrong.
#: Pause a lane by naming it here; a five-clip video is 50 credits, a still 2.
#:
#: WHY THIS IS NOT `GATED_LANES`, which also pauses a lane. That set means "a
#: human must read the script first", so an item in it costs a full
#: art-direction call to produce the script that then waits -- roughly $1-2.50
#: of Opus per item, spent to park work nobody is going to approve while the
#: credits are out, and leaving a queue of pending scripts to dismiss later.
#: This set means "do not start this lane at all": the item stays `planned`,
#: untouched and unpaid for, and resumes the day the lane reopens.
#:
#: Excluded at SELECTION for `MAX_ITEMS_PER_TICK`'s reason -- an item skipped
#: inside the loop has still eaten the tick's only slot, which is exactly the
#: freeze an undecided brief caused on 2026-09-13.
#:
#: IN-FLIGHT WORK IS NOT ABANDONED. This gates STARTING an item; the resume
#: pass still finishes variants whose clips are already paid for -- items 37
#: and 38 held 2 and 1 rendered clips when this was written, and stranding
#: those would throw away credits already spent. Reopen by emptying the set.
#:
#: The LANE MIX is a different question and lives elsewhere: `lane_mix` in the
#: asset record shapes how much video gets PLANNED. This one stops a planned
#: lane from running at all.
#:
#: THIS DOES NOT STOP THE CALENDAR PLANNING VIDEO. The SMM still assigns video
#: formats, so paused items accumulate as `planned` rather than never existing.
#: Changing what gets PLANNED is a format-catalogue decision, not this one.
PAUSED_LANES: frozenset[str] = frozenset()

#: `PAUSED_LANES` for ONE asset, keyed by `assets.id`. Same semantics, narrower
#: reach: the global set would stop every asset's video to pause one.
#:
#: EMPTY as of 2026-10-04. Built 2026-10-02 to pause Gin Rummy Super (6) video
#: while the operator remade its recordings; reopened when the recordings and
#: the new video strategy (`generation.grs_cut`) arrived.
#: Word Match (1) was paused the same way on 2026-10-06 and reopened that day
#: when its `video_cut` block shipped.
PAUSED_ASSET_LANES: dict[int, frozenset[str]] = {}

#: The gates whose refusal is a COIN FLIP about one render, not a judgement
#: about the item: a re-render of the same brief can legitimately pass every
#: one of them. Spelled out here because the retry below keys on the
#: distinction, and the two lists must never blur:
#:
#:   stochastic -- spec (the vendor returned odd dimensions), phash (this
#:   particular render resembled a recent one), vision_qa (this render's
#:   artifacts), aesthetic (this render's craft), text_fidelity (this render's
#:   lettering). All five judge PIXELS that a fresh generation redraws.
#:
#:   deliberate, NEVER retried -- the compliance filter (the WORDS are
#:   refused, and the same words go out again on a retry), the safety gate
#:   (an 18+ refusal with no override path; looping against it terminates at
#:   the frame that finally slips past, which is `generate_copy`'s argument
#:   against retrying compliance, applied to pictures), and the D-69 sandbox
#:   block (a unanimous panel verdict about the creative, not about one
#:   render's noise -- the same script re-rendered draws the same objection).
STOCHASTIC_GATES: tuple[str, ...] = tuple(g for g in GATE_ORDER if g != "safety") + (
    TEXT_FIDELITY_KEY,
    # `gameplay_screen` -- the render carried no key-coloured phone screen, or
    # held the phone the wrong way up. Stochastic in the strict sense this list
    # means: it judges THIS render's pixels, and a fresh generation redraws
    # them. See `qa_gates.GAMEPLAY_SCREEN_KEY` for the measurement that settled
    # noise-vs-systematic before it was classified here.
    GAMEPLAY_SCREEN_KEY,
)

#: How many TOTAL render attempts a stochastically-refused item gets, BY LANE.
#: The bound is structural (counted off `content_variants` rows, not off a flag
#: a tick could forget): every attempt past it needs a human and a reason
#: through `ops/regenerate.py`. Buying back the calendar slots lost to one-off
#: gate noise -- the original behaviour forfeited a slot on EVERY stochastic
#: refusal -- without opening the credit loop the terminal statuses prevent.
#:
#: SPLIT BY LANE 2026-09-12, operator keeping D-68 and raising ONLY the image
#: budget. D-68 has the image MODEL draw the headline and CTA into the frame,
#: and it garbles or omits the exact sentence on a meaningful fraction of tries
#: -- which `text_fidelity` / `vision_qa` catch, so the item gate-fails. At one
#: retry (N=2) text-heavy stills ran out of tosses and forfeited the slot; a
#: still is ~2 credits, so more tosses buy the slot back cheaply (4 attempts is
#: ~94% success at a 50% per-try miss). Video stays at one retry: a Kling cut
#: is ~$1.65 of clips, and a coin-flip there is expensive enough to be worth a
#: human's `ops/regenerate.py` ceremony rather than three automatic re-renders.
MAX_STOCHASTIC_ATTEMPTS_BY_KIND: dict[str, int] = {"image": 4, "video": 2}

#: The bound for a lane not named above -- the conservative single retry.
DEFAULT_MAX_STOCHASTIC_ATTEMPTS = 2


def _max_stochastic_attempts(kind: str) -> int:
    """Total render attempts allowed for a stochastically-refused item of `kind`."""
    return MAX_STOCHASTIC_ATTEMPTS_BY_KIND.get(kind, DEFAULT_MAX_STOCHASTIC_ATTEMPTS)


@dataclasses.dataclass(frozen=True)
class ItemBrief:
    """
    What one content item is about, as supplied by whatever owns the calendar.

    `occasion_brief` goes to the copywriter; `scene_prompt` goes to the image
    model through `build_generation_brief`'s REQ-025 gate. They are separate
    fields because they are separate artifacts -- a caption brief read as a
    scene description is how copy ends up rendered as lettering in the picture.
    """

    occasion_brief: str
    scene_prompt: str
    platform: str
    job_type: str
    kind: str = "image"
    #: D-68. Ask the image model to draw the headline and CTA into the frame
    #: rather than compositing them afterwards. Still lane only; the logo is
    #: composited either way.
    text_in_image: bool = False
    #: The Art Director says this scene shows the game on a phone screen, so the
    #: screen was rendered as a flat key and a REAL capture goes into it.
    #: Operator ruling 2026-09-20; see `generation/gameplay.py`.
    shows_gameplay: bool = False
    #: The Designer's standing typographic direction for this channel, passed
    #: through to the model when `text_in_image`. `None` means no standing
    #: direction exists yet, not "no direction wanted".
    text_treatment: str | None = None
    clip_prompts: Sequence[str] | None = None
    hook_clip_index: int = 0
    #: VIDEO LANE: the on-screen lines `assembly` burns into the cut, one short
    #: line per shot, written by the Art Director alongside the shot list. Part
    #: of this dataclass rather than derived later because the brief IS what
    #: the operator approves through the script gate -- the words a sound-off
    #: viewer will read are part of the script, not a post-production garnish.
    #: `()` was the permanent state until 2026-09-11: nothing anywhere set it,
    #: so every video shipped wordless to the majority of viewers who scroll
    #: with sound off.
    caption_lines: Sequence[str] = ()
    #: The calendar's COPY attributes for this item, threaded through to the
    #: copywriter as explicit constraints. `strategy/allocator.py` assigns them
    #: under REQ-012's quota and Stage 6 credits them per post -- so a caption
    #: written without them leaves the learning loop scoring attributes the
    #: words never obeyed, which is attribute pollution at the source. `None`
    #: means the allocator left it unassigned (a hand-made item), and the
    #: copywriter prompt then simply says nothing about it.
    hook_type: str | None = None
    cta_type: str | None = None
    length_bucket: str | None = None
    #: `content_attributes.story_type` for an art-directed reel; the Art
    #: Director built the video in that shape and the caption is told it too.
    story_type: str | None = None
    params: dict[str, Any] = dataclasses.field(default_factory=dict)


def _other_target_platforms(
    conn: Any, asset_id: int, content_item_id: int, briefed_for: str
) -> tuple[str, ...]:
    """
    The OTHER platforms this item's format will publish to, besides its own.

    Deliberately the same rule `ops.publish_tick._targets_for` applies at
    publish time -- an active channel whose platform supports this item's
    format -- because a caption written for a destination list that disagrees
    with the real one is the bug this exists to prevent, one step removed.

    Returns () rather than raising if anything is missing. A caption is still
    publishable to the platform it was briefed for; being unable to name the
    others must not stop the post being written.
    """
    try:
        row = conn.execute(
            "SELECT format FROM content_attributes WHERE content_item_id = %s",
            (content_item_id,),
        ).fetchone()
        content_format = (row or [None])[0]
        rows = conn.execute(
            "SELECT DISTINCT platform FROM channels WHERE asset_id = %s "
            "AND status = 'active'",
            (asset_id,),
        ).fetchall()
    except Exception:  # noqa: BLE001
        return ()

    briefed = str(briefed_for or "").strip().lower()
    platforms = [str(r[0]).strip().lower() for r in rows]
    if not content_format:
        # No calendar row: the format cannot narrow anything, so every active
        # platform is a candidate. Over-disclosing costs one sentence.
        return tuple(p for p in platforms if p and p != briefed)

    from agents.hypotheses import PLATFORM_FORMATS

    return tuple(
        p
        for p in platforms
        if p and p != briefed and content_format in (PLATFORM_FORMATS.get(p) or {})
    )


def run_generation_stage(
    run_id: int,
    stage_id: int,
    conn: Any,
    *,
    asset_id: int | None = None,
    brief_for: Callable[[Any, dict[str, Any]], ItemBrief] | None = None,
    max_items: int = MAX_ITEMS_PER_TICK,
    brand_kit: Any = None,
    brand_kit_root: str | pathlib.Path = brand_kit_module.DEFAULT_KIT_ROOT,
    balance_reader: Callable[[], Decimal] | None = None,
    copywriter: Callable[..., Any] | None = None,
    generator: Callable[..., dict[str, Any]] | None = None,
    port: Any = None,
    classifier: Callable[..., Any] | None = None,
    # The sandbox's two seams (Plan 08-05), threaded for the same reason
    # `classifier` is: this is the composition root, and a seam that stops here
    # is a seam a caller cannot reach. `sandbox_personas=None` means D-62's real
    # 15-20 persona panel and `sandbox_classifier=None` means the live bounded
    # Haiku call -- the production defaults, unchanged from `generate_variant`'s
    # own. A caller that means "no panel" passes `()`, which is what the stage's
    # own tests do; without this seam they could not, and every stage test would
    # make fifteen live model calls per variant.
    sandbox_personas: Any = None,
    sandbox_classifier: Callable[..., Any] | None = None,
    work_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """
    One tick: reconcile spend, resume what is in flight, then start what it may.

    Returns the dict persisted to `pipeline_stages.output_json`.

    Every external seam is a parameter with a production default, `run_submit`
    style: the balance reader, the copywriter, the generator, the port and the
    classifier. There is no test-only branch anywhere in the flow, because a
    branch is where the tested path and the real path start to disagree.

    There is deliberately no `upload` seam. Generation writes a local signed
    file into `content_variants.asset_path`; the bytes reach Supabase from the
    PUBLISH path, after approval (CR-01, and `publish/upload.py`'s D-34/35/36
    argument that refused content must never acquire a public URL).

    Raises rather than swallowing when the stage cannot proceed at all -- a
    refused spend, an unreadable balance, an undelivered brand kit. The state
    machine turns that into a dead_letter row and a page, and the run stays
    resumable. A per-ITEM problem is different: a gate failure is a handled
    outcome, recorded and moved past, because a bad render is an expected
    result of generating and not a stage crash.

    A per-item refusal that CANNOT be retried is the third case, and it needs
    more than recording (CR-02). `GenerationFailed` out of `generate` -- most
    importantly `SubmitOutcomeUnknown`, the reconciliation task an ambiguous
    submit leaves behind -- is caught, dead-lettered, and the variant's job rows
    are moved out of `pending_variants`' reach so the next tick cannot re-enter
    it. Letting it escape was a permanent wedge rather than a single page: a
    failed run is not resumable, so the following tick built a fresh run and
    died at the same variant, forever, while the resume pass ran first and the
    asset never generated anything again.
    """
    asset_id = asset_id if asset_id is not None else _run_asset_id(conn, run_id)
    if asset_id is None:
        raise LookupError(
            f"pipeline_runs {run_id} has no asset_id. Generation spends an "
            f"asset's credits and writes to its ledger; an unattributed "
            f"generation run has nothing to charge and nothing to refuse."
        )
    asset_slug = _asset_slug(conn, asset_id)

    # -- 1. REQ-009, the half the ledger cannot answer ------------------------
    try:
        _cap_usd, window_days = settings.get_spend_cap()
    except settings.InvariantNotSet:
        # The state machine's `check_stage_launch` already refused this launch
        # if the cap is unset, so reaching here means only that the window is
        # unavailable for the reconciliation EVENT. The floor check itself does
        # not need it.
        window_days = None

    # AN EXHAUSTED BALANCE HOLDS ONLY THE LANES THAT SPEND IT (operator,
    # 2026-10-13: "in the mean time do 2", waiting on the monthly Higgsfield
    # top-up). Most posts no longer touch Higgsfield -- drawn puzzles and
    # templates, the cut lane, the motion lane, the treated lane -- and a zero
    # balance had stopped ALL of them for every brand since 2026-10-12 19:05.
    # So `CreditBalanceExhausted` is caught HERE and only here: the refusal is
    # still logged by `check_credit_floor` (the operator is still told), and
    # every item that would reach the art-directed lane -- the one place this
    # stage spends credits -- is held in the queue untouched below. An
    # UNREADABLE balance and torn credentials still refuse the whole stage:
    # those say nothing about what is affordable, so nothing is assumed.
    credits_exhausted: CreditBalanceExhausted | None = None
    try:
        balance = check_credit_floor(
            conn,
            # WR-02. `check_credit_floor` invokes the reader as `balance_reader()`,
            # so a bare `credit_balance` runs with `conn=None` -- and then
            # `call_with_credential_watch(..., conn=None)` cannot write
            # `higgsfield.credential_rotated`. The call it makes is `workspace
            # list`, the exact command 03-RESEARCH measured silently rotating the
            # token [V, 2026-09-03], and it now runs on EVERY generation tick. The
            # credential-watch machinery was fully built and its most frequent
            # production trigger was forensically blind; the raise still worked, so
            # nothing looked broken.
            balance_reader=(
                balance_reader
                if balance_reader is not None
                else functools.partial(credit_balance, conn=conn)
            ),
            # WR-01. This is the composition root, so it is the place that knows the
            # vendor's exception vocabulary. `CredentialsTorn` must arrive at the
            # state machine as itself: "re-authenticate, do not retry" is the
            # opposite instruction from `CreditBalanceUnreadable`'s "fix the vendor
            # connection", and the pager reads the type.
            reraise_types=(CredentialsTorn,),
            provider=PROVIDER,
            asset_id=asset_id,
            window_days=window_days,
            run_id=run_id,
            stage_id=stage_id,
            stage_name=STAGE_NAME,
        )
    except CreditBalanceExhausted as exc:
        credits_exhausted = exc
        balance = getattr(exc, "balance", None)
        logger.warning(
            "generation stage %s: credit balance exhausted (%s); building only "
            "the lanes that spend no credits", asset_slug, exc,
        )

    # -- 1b. NOTHING TO DO IS NOT A FAILURE ----------------------------------
    #
    # An asset with no work owes no brand kit, and demanding one anyway turned a
    # quiet no-op into a dead letter on every tick.
    #
    # OBSERVED IN PRODUCTION 2026-09-10, first hour after the generation trigger
    # was switched on. `uat-brand` -- the Phase 2 UAT fixture asset, which has
    # zero rows in any generation-input status and never will -- failed with
    # `BrandKitIncomplete: missing ['body_font', 'headline_font', 'logo',
    # 'palette']` and paged the operator. `ginrummysuper` completed in the same
    # tick. At a 15-minute cadence that is 96 identical pages a day about an
    # asset that had nothing to generate, and the one real alert would arrive in
    # the middle of them.
    #
    # THE KIT CHECK IS NOT WEAKENED, ONLY MOVED BEHIND "IS THERE WORK". Every
    # asset that actually generates still loads its kit before spending a
    # credit, and REQ-025's refusal-over-off-brand-render is untouched: this
    # returns before the kit is consulted only when the kit could not have been
    # used for anything. An asset with a missing kit AND queued work fails
    # exactly as loudly as before, which is the case the check exists for.
    #
    # `brief_for is None` is part of the test rather than a separate branch,
    # because claimable items are not startable work without a brief source --
    # step 4 refuses them regardless. Counting them as work here would mean
    # demanding a brand kit to then decline to use it.
    resumable = pipeline.pending_variants(conn, asset_id)
    startable = (
        _claimable_items(conn, asset_id, limit=max_items) if brief_for is not None else []
    )
    if not resumable and not startable:
        logger.info(
            "generation stage: asset %s has no work (nothing in flight, "
            "nothing startable); skipping the brand kit and this tick",
            asset_id,
        )
        return {
            "asset_id": asset_id,
            "balance_credits": str(balance),
            "resumed": [],
            "started": [],
            "pending": [],
            "gate_failed": [],
            "unresumable": [],
            "undirected": [],
            "skipped_because": (
                "no_work"
                if brief_for is not None
                else "no_work_and_no_brief_source"
            ),
        }

    # -- 2. The kit, which refuses rather than defaulting ---------------------
    kit = (
        brand_kit
        if brand_kit is not None
        else brand_kit_module.load_brand_kit(asset_slug, brand_kit_root)
    )

    generate = generator if generator is not None else pipeline.generate_variant
    write_copy = copywriter if copywriter is not None else generate_copy

    outcome: dict[str, Any] = {
        "asset_id": asset_id,
        "balance_credits": str(balance),
        "resumed": [],
        "started": [],
        "pending": [],
        "gate_failed": [],
        "unresumable": [],
        "undirected": [],
    }

    # -- 3. RESUME FIRST, then submit ----------------------------------------
    #
    # The order is the point. Submitting first and resuming afterwards would let
    # a tick start new work while an in-flight job it has not looked at yet is
    # sitting there -- and if the new submit trips the cap, the older job's
    # bytes are never collected even though they are paid for.
    for variant_id in pipeline.pending_variants(conn, asset_id):
        try:
            context = pipeline.resume_context(conn, variant_id)
        except LookupError as exc:
            # A variant with no replay record. Recorded, never regenerated:
            # inventing a replacement brief would publish words nobody wrote and
            # spend credits doing it.
            #
            # EXCEPT a LOCAL render (provider 'local': grs_video_builder,
            # clickbid_motion, grs_template ...). Those run synchronously in this
            # process with no vendor and no spend, so the only way one is left
            # 'running' is that the process died mid-render -- a service restart
            # or reboot. There is nothing to reconcile against, so
            # 'needs_reconciliation' (non-terminal) stranded it: ops.regenerate
            # refuses non-terminal items. 'generation_failed' says what happened
            # and lets the operator clone it. Five of these by 2026-11-22, one
            # from that day's restart.
            local_only = _variant_is_local_only(conn, variant_id)
            _park_unresumable_variant(
                conn,
                stage_id,
                variant_id,
                exc,
                outcome,
                reason=(
                    "local_render_interrupted" if local_only else "no_variant_context"
                ),
                item_status=(
                    STATUS_GENERATION_FAILED
                    if local_only
                    else STATUS_NEEDS_RECONCILIATION
                ),
            )
            continue

        try:
            result = generate(
                conn,
                resume_variant_id=variant_id,
                wait=False,
                brand_kit=kit,
                port=port,
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
                **context,
            )
        except GenerationPending as exc:
            outcome["pending"].append(_pending_record(exc))
            continue
        except StructuredCallFailed as exc:
            # A QA GATE'S MODEL CALL FAILED. Same wedge, different door.
            #
            # MEASURED 2026-09-11: `vision_qa` came back "success with empty
            # structured_output" -- `run_structured_call` refused it, correctly,
            # because a gate that returns nothing must never read as a pass. But
            # `StructuredCallFailed` is not a `GenerationFailed`, so it walked
            # straight past the handler below that exists for exactly this shape
            # of problem and killed the stage. The five clips of the first video
            # this system ever made were already rendered and paid for at that
            # moment.
            #
            # CR-02's argument applies unchanged: one item's flaky model call is
            # not the stage's problem, and a stage that dies leaves a run status
            # the next tick will not resume.
            #
            # PARKED rather than retried, and the cost is real enough to name: a
            # parked video discards five paid clips, ~$1.65. The alternative is
            # worse -- retrying on every tick spends the gate calls again and
            # again with no page, because a caught-and-continued failure writes
            # no dead letter, so a PERSISTENT flake would burn quietly forever.
            # Parking pages the operator, who can revive the item the same way
            # an undirected one is revived.
            _park_unresumable_variant(
                conn,
                stage_id,
                variant_id,
                exc,
                outcome,
                reason="gate_call_failed",
                item_status=STATUS_NEEDS_RECONCILIATION,
            )
            continue
        except GenerationFailed as exc:
            # CR-02. A variant that cannot be resumed is ONE item's problem, not
            # the stage's, and letting it escape here is a PERMANENT wedge, not a
            # one-off page:
            #
            #   hf.exe hangs on a submit -> `_submit_and_poll` correctly leaves
            #   the job 'submitted' with an error and no handle (an ambiguous
            #   outcome is not a definite one) -> `pending_variants` returns the
            #   variant on every tick -> resume raises `SubmitOutcomeUnknown`,
            #   which IS a `GenerationFailed` -> the stage dies -> 'failed' is
            #   not in `ACTIVE_RUN_STATUSES`, so the next tick builds a FRESH run
            #   and dies at the same variant. A dead letter and a page every 30
            #   minutes forever, zero new generation for the asset (the resume
            #   pass runs first and never reaches the submit pass), and the
            #   sibling clips that genuinely were in flight are never polled --
            #   bytes already paid for, never collected.
            #
            # The graceful handling for the `no_variant_context` case sits three
            # lines up and this is the same class of event: a human must
            # reconcile ONE variant. Same treatment.
            _park_unresumable_variant(
                conn,
                stage_id,
                variant_id,
                exc,
                outcome,
                reason=(
                    "reconciliation_required"
                    if isinstance(exc, SubmitOutcomeUnknown)
                    else "resume_failed"
                ),
                item_status=(
                    STATUS_NEEDS_RECONCILIATION
                    if isinstance(exc, SubmitOutcomeUnknown)
                    else STATUS_GENERATION_FAILED
                ),
            )
            continue

        outcome["resumed"].append(result["variant_id"])
        _record_variant_outcome(
            conn, stage_id, result, outcome, retry_may_follow=True
        )
        # One bounded re-render if ONLY stochastic gates refused it. The video
        # lane reaches its gate verdicts through this resume pass (the submit
        # tick ends at GenerationPending), so without this line here the retry
        # would exist for stills and silently never fire for the lane that
        # costs twenty times as much.
        _maybe_retry_stochastic(
            conn,
            stage_id,
            result,
            outcome,
            generate=generate,
            kit=kit,
            port=port,
            classifier=classifier,
            sandbox_personas=sandbox_personas,
            sandbox_classifier=sandbox_classifier,
            work_dir=work_dir,
        )

    # -- 4. Start new work, if anything is authorised to say what it is about --
    if brief_for is None:
        outcome["started_none_because"] = "no_brief_source"
        logger.info(
            "generation stage: resumed %d, no brief source wired so nothing "
            "new was started",
            len(outcome["resumed"]),
        )
        return outcome

    # Resolved ONCE per tick rather than per item: it is a file read, and the
    # answer cannot change while a tick runs.
    puzzle_formats = puzzle_formats_for(asset_slug)

    for item in _claimable_items(conn, asset_id, limit=max_items):
        # THE SCRIPT GATE (operator, 2026-09-11). For expensive lanes a human
        # reads the shot list before any credit is spent.
        #
        # Looked up BEFORE `brief_for` deliberately. A stored brief means the
        # art director has already run for this item; calling it again would
        # cost another Opus call every tick AND return a DIFFERENT script, so
        # the text the operator approved would describe a video nobody
        # rendered. The stored brief is what gets generated, or nothing is.
        #
        # A TREATED ITEM IS NOT GATED, and the gate's own sentence is why: "a
        # human reads the shot list before any CREDIT IS SPENT". A treated cut
        # spends none -- its hook was rendered once, approved, and cached, and
        # its body is an approved window of the operator's own recording. There
        # is no shot list, because nothing is being described to a model. A
        # stale pending brief from before this asset was treated would
        # otherwise hold the item forever waiting on a script that no longer
        # describes what the lane builds.
        # -- THE UGC GATE (operator, 2026-10-26; generation/ugc.py) ----------
        #
        # Decided FIRST, before every lane below, because every one of those
        # lanes would otherwise claim the item: the cut lane takes every video
        # of an asset with a `video_cut` block, the motion and treated lanes take
        # ClickBid's -- and none of them can put a person on screen. A UGC item
        # is built only by the art-directed lane, so it skips straight to it.
        #
        # `claim` returns True for an item already marked `ugc` (by hand, or by
        # an earlier tick) and for one the asset's `ugc_video` share selects
        # now, writing the mark before anything else runs so a crash resumes
        # the same choice. Every other item: False, nothing written, and the
        # routing below is exactly what it was.
        ugc_item = ugc.claim(conn, item, asset_slug)
        treated = not ugc_item and treatment.treats(asset_slug, item["kind"])
        stored = brief_record(conn, item["id"])
        if (
            not treated
            and stored is not None
            and stored["decision"] is None
            and item["kind"] in GATED_LANES
        ):
            # Belt and braces: `_claimable_items` already filters these out, so
            # reaching here means a caller passed a hand-built item list. Kept
            # so the gate is enforced at the point of spending, not only at the
            # point of selection.
            outcome.setdefault("awaiting_brief", []).append(item["id"])
            continue
        # -- THE DRAWN LANE, before any direction call ----------------------
        #
        # Checked here rather than after the brief because the whole saving is
        # the brief: directing a photograph for a card that is drawn costs an
        # Opus call ($0.72 on item 86) to produce a scene nobody renders.
        #
        # Stills only. The catalogue's video archetypes are real posts and this
        # is not one of them, so a `reel` whose format somehow appeared in the
        # list falls through to the vendor lane rather than being silently
        # turned into a still.
        if not ugc_item and item["kind"] == "image" and str(
            item.get("format") or ""
        ).strip().lower() in puzzle_formats:
            _draw_puzzle_item(
                conn,
                stage_id,
                item,
                outcome,
                asset_slug=asset_slug,
                kit=kit,
                write_copy=write_copy,
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
            )
            continue

        # -- THE CUT LANE, before any direction call ------------------------
        #
        # Gin Rummy Super's standing video strategy (operator, 2026-10-04): a
        # licensed stock hook, the operator's own gameplay and a QR end card,
        # built by the operator's renderer. Nothing is generated, so there is
        # nothing for the Art Director to describe -- the treated lane's
        # argument -- and the copywriter is still called, inside the helper.
        if not ugc_item and grs_cut.cuts(asset_slug, item["kind"]):
            _story_type_not_built(conn, item, lane="cut")
            _build_cut_item(
                conn,
                stage_id,
                item,
                outcome,
                asset_slug=asset_slug,
                asset_id=asset_id,
                kit=kit,
                stored=stored,
                write_copy=write_copy,
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
            )
            continue

        # -- THE TEMPLATE LANE (Gin Rummy Super images), before direction ----
        #
        # Operator 2026-10-06: alternate between distinct image templates
        # instead of one concept forever. The rotation picks; drawn templates
        # are built here. A vendor template (the capped phone-in-hand) returns
        # False and falls through to the art-directed lane below, unchanged.
        if not ugc_item and grs_image_lane.handles(asset_slug, item["kind"]) and _build_template_item(
            conn,
            stage_id,
            item,
            outcome,
            asset_slug=asset_slug,
            asset_id=asset_id,
            kit=kit,
            stored=stored,
            write_copy=write_copy,
            classifier=classifier,
            sandbox_personas=sandbox_personas,
            sandbox_classifier=sandbox_classifier,
            work_dir=work_dir,
        ):
            continue

        # -- THE MOTION LANE (ClickBid video), before the treated lane -------
        #
        # Operator 2026-10-06: the locally rendered motion explainer is "the
        # new format for clickbid video posts". Gated by the asset record's
        # `video_motion` block, so removing it (or `enabled: false`) returns
        # ClickBid video to the treated lane below with no code change. Images
        # never reach here (`handles` is video-only) and keep the treated lane.
        if not ugc_item and clickbid_motion.handles(asset_slug, item["kind"]):
            _story_type_not_built(conn, item, lane="motion")
            _build_motion_item(
                conn,
                stage_id,
                item,
                outcome,
                asset_slug=asset_slug,
                asset_id=asset_id,
                kit=kit,
                stored=stored,
                write_copy=write_copy,
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
            )
            continue

        # -- THE TREATED LANE, before any direction call --------------------
        #
        # The drawn lane's argument, on an asset where the operator settled the
        # question for BOTH kinds: "implement this strategy as the main
        # strategy for clickbid video as well as image posts". There is no
        # photograph to direct -- the picture is a real capture and the only
        # generated seconds are a cached hook -- so an Opus call describing a
        # scene would cost money to produce a script nobody renders.
        #
        # AFTER the drawn lane so a treated asset that also declares puzzle
        # formats keeps drawing its cards, and after the REJECTED check below
        # would be too late, so that check is repeated inside.
        if treated:
            _story_type_not_built(conn, item, lane="treated")
            _build_treated_item(
                conn,
                stage_id,
                item,
                outcome,
                asset_slug=asset_slug,
                kit=kit,
                stored=stored,
                write_copy=write_copy,
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
            )
            continue

        # -- HELD: the art-directed lane spends Higgsfield credits ------------
        # Everything above spends none. Below this line an item is directed and
        # rendered by the vendor, so with the balance exhausted it waits in the
        # queue, untouched, for the top-up (see the floor check above).
        if credits_exhausted is not None:
            outcome.setdefault("held_no_credits", []).append(item["id"])
            continue

        # An undecided brief on a lane that is NO LONGER gated proceeds on the
        # STORED script rather than a fresh art-direction call -- the operator
        # unpaused the lane, not the brief, and re-deriving it would render
        # something nobody wrote while costing another Opus call.
        if stored is not None and stored["decision"] == REJECTED:
            # Terminal, not retried. A loop against a human's "no" ends at
            # whatever wording finally tires them out -- `generate_copy` gives
            # the same reasoning for never retrying a compliance refusal. A
            # fresh attempt goes through `ops/regenerate.py`, where somebody has
            # to say what changed.
            conn.execute(
                "UPDATE content_items SET status = %s WHERE id = %s",
                (STATUS_DECLINED, item["id"]),
            )
            outcome.setdefault("brief_rejected", []).append(item["id"])
            continue

        try:
            brief = (
                ItemBrief(**stored["brief"])
                if stored is not None
                else brief_for(conn, item)
            )
        except (
            DirectionInputMissing,
            GenerationLaneUndecided,
            CascadeFailed,
            # A brief naming a blocked term. The guard is right to refuse it --
            # a brief outranks the copywriter's avoid-list -- but it is a
            # property of THIS item's wording, so aborting the tick would let
            # one unlucky word stop every other post in the queue. Recorded
            # undirected like the rest; the art director is now told the list
            # up front, so this should be rare rather than routine.
            OccasionBriefRefused,
            # The brief and copy calls can fail the same way a gate call can --
            # "success with empty structured_output", or a budget refusal. The
            # item is undirected either way, and the tick has to survive it.
            StructuredCallFailed,
        ) as exc:
            # PER ITEM, not per tick, and the distinction is the whole reason
            # this is caught here. All three of these are facts about ONE item:
            # its attributes row is missing, its lane has no decided model, or
            # its direction call produced nothing usable. Letting any of them
            # propagate would abort the tick, so one Instagram Reel with no
            # video model decided would stop the Facebook stills in the same
            # tick from ever being made. D-40's rule for channels, applied to
            # items: these are independent acts, not one transaction.
            #
            # A spend-cap refusal is deliberately NOT in this tuple. That one is
            # a fact about the ASSET and every remaining item would trip it too,
            # so it propagates and ends the tick, which is what a cap is for.
            conn.execute(
                "UPDATE content_items SET status = %s WHERE id = %s",
                (STATUS_UNDIRECTED, item["id"]),
            )
            outcome["undirected"].append(
                {
                    "content_item_id": item["id"],
                    "why": f"{type(exc).__name__}: {exc}",
                }
            )
            logger.warning(
                "generation stage: item %s could not be directed: %s",
                item["id"],
                exc,
            )
            continue

        # First time through for a gated lane: store the script, ask, spend
        # nothing. `stored is None` is what makes this fire exactly once -- on
        # the tick after approval the brief comes from the table and this is
        # skipped, so an item waiting on a human costs nothing per tick.
        #
        # Placed BEFORE the copy call as well as before generation: a caption
        # the operator may never approve is still an Opus call.
        if stored is None and item["kind"] in GATED_LANES:
            store_pending_brief(conn, item["id"], brief)
            conn.commit()
            outcome.setdefault("awaiting_brief", []).append(item["id"])
            logger.info(
                "generation stage: item %s is a %s -- script stored, awaiting "
                "operator approval before any clip is generated",
                item["id"],
                item["kind"],
            )
            continue

        attribution_url, link_in_caption = attribution.attribution_for_post(
            asset_slug, item["uuid"], platform=brief.platform
        )
        # WHAT THE SCREEN SHOWS, BEFORE THE WORDS ARE WRITTEN.
        #
        # Operator ruling 2026-09-20: "first understand the content of the image
        # so the post copy will be relevant to it". A caption written beside a
        # filename is written blind -- it would talk about earning money next to
        # a picture of a loyalty tier. The manifest's description is what the
        # copywriter is told, and the SAME creative is placed downstream, so the
        # words and the picture are about the same thing by construction.
        creative = (
            gameplay.creative_for(item["id"], asset_slug)
            if brief.shows_gameplay
            else None
        )
        occasion_brief = brief.occasion_brief
        # The UGC family's caption rules, appended for a `ugc` post only. Kept
        # free of every asset's blocked terms (tests/test_ugc_family.py),
        # because this string is scanned by `refuse_blocked_brief` too.
        if ugc.is_ugc(item.get("template_id")):
            occasion_brief = f"{occasion_brief}\n\n{ugc.COPY_NOTE}"
        if creative is not None and creative.description:
            # From `occasion_brief`, not `brief.occasion_brief`: the UGC note
            # above is already on it, and a UGC post shows the real screen.
            occasion_brief = (
                f"{occasion_brief}\n\n"
                f"ON THE SCREEN IN THIS POST: {creative.description}"
            )
            if creative.must_include:
                required = "; ".join(creative.must_include)
                occasion_brief += (
                    f"\n\nTHE CAPTION MUST CONTAIN, VERBATIM: {required}. "
                    f"It is printed in the picture, so a caption without it "
                    f"shows the reader something they can read and cannot click."
                )

        try:
            copy_set = write_copy(
                conn,
                asset_slug=asset_slug,
                platform=brief.platform,
                occasion_brief=occasion_brief,
                # WR-04. `attribution_for_post` returns two things and the
                # second is not decoration: an EXPLICIT `attribution_url`
                # OVERRIDES the per-channel policy in `generate_copy` -- the
                # `if caption_link is None` branch that would have applied
                # `in_caption` never runs -- so passing it unconditionally glued
                # the raw link onto every caption, Instagram's included.
                # `attribution.py` states the policy in its own docstring:
                # Instagram captions do not linkify, so a URL there is dead text
                # that costs characters and reads as a mistake. The first post
                # to 1,885 followers would have carried a naked
                # `https://gin.sng.link/...?pcrid=<uuid>` after the disclosure.
                #
                # The URL is still RECORDED for every channel -- `generate`
                # below gets the full value for the column, because Stage 6
                # needs the identifier however the link reaches a human. Only
                # the CAPTION is per-channel.
                attribution_url=attribution_url if link_in_caption else None,
                # WHERE ELSE THIS CAPTION IS GOING. One caption is written per
                # item, for the platform the brief names, and the item then
                # publishes to every channel its FORMAT allows -- a reel goes to
                # Instagram and Facebook both. Facebook's AI disclosure lives in
                # the words (D-49), so a caption briefed for Instagram arrived
                # there undisclosed and was refused by REQ-002 on 2026-09-11,
                # after the operator had approved it and Instagram had already
                # published it.
                #
                # Told here rather than fixed at publish time on purpose: the
                # operator approves this text in Telegram, and appending to it
                # afterwards would publish something they did not read.
                also_published_to=_other_target_platforms(
                    conn, asset_id, item["id"], brief.platform
                ),
                # The calendar's copy attributes, as explicit constraints in
                # the prompt's variable tail. Without them the caption was
                # written blind to its own `content_attributes` row, and
                # Stage 6 would credit hook/cta/length values the words never
                # obeyed -- the learning loop learning from labels, not posts.
                hook_type=brief.hook_type,
                cta_type=brief.cta_type,
                length_bucket=brief.length_bucket,
                story_type=brief.story_type,
                # AND THE LAYOUT IT WILL BE DRAWN INTO, for the same reason the
                # three above are threaded. `archetype_for` is deterministic on
                # the item id, so this item's layout is already decided here --
                # the copywriter simply was never told. Measured 2026-09-21:
                # the model-rendered lane ran at 3/45 because every hook
                # arrived too long to be spelled, and `may_model_render`
                # quietly chose the other lane after the words were paid for.
                # `None` for the composited archetypes, which adds nothing.
                hook_ceiling=text_overlays.hook_ceiling_for(item["id"]),
            )
        except (CopyGenerationFailed, CopyRefused, OccasionBriefRefused) as exc:
            # OccasionBriefRefused added 2026-11-22: the brief is re-scanned in
            # `generate_copy` AFTER the screen description and UGC note are
            # appended, and a hit there escaped this except, failed the whole
            # stage and dead-lettered it -- 6 Oliver ticks ('the house', 'slot')
            # through 2026-11-19, each taking every other item in the tick with
            # it. A refused brief is one item's wording, like the two below.
            #
            # Both are already dead-lettered by `generate_copy` (REQ-030 for the
            # first, the compliance record for the second) and NEITHER is
            # retried. A retry loop against a compliance filter terminates at
            # whatever wording finally slips past it.
            conn.execute(
                "UPDATE content_items SET status = %s WHERE id = %s",
                (STATUS_GATE_FAILED, item["id"]),
            )
            outcome["gate_failed"].append(
                {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
            )
            continue

        # ...AND THE CAPTION IS CHECKED AGAINST IT. Refused rather than
        # patched: appending the link afterwards would publish words the
        # operator never approved, which is `generate_copy`'s own argument about
        # the AI disclosure. One item's problem, so the tick survives it.
        if creative is not None:
            missing = creative.missing_from(copy_set.caption)
            if missing:
                conn.execute(
                    "UPDATE content_items SET status = %s WHERE id = %s",
                    (STATUS_GATE_FAILED, item["id"]),
                )
                outcome["gate_failed"].append(
                    {
                        "content_item_id": item["id"],
                        "why": (
                            f"the caption omits {list(missing)}, which "
                            f"{creative.shows!r} prints in the picture"
                        ),
                    }
                )
                continue

        # WHICH LANE THIS ITEM ACTUALLY TOOK, recorded before the call.
        #
        # The fallback from model-rendered to composited was SILENT, and that
        # silence is why "the rotation puts half the output on each lane"
        # survived as a belief for nine days while the real figure was 3 in 45.
        # Nothing wrote down which lane ran: `archetype_for` is recoverable
        # from the item id, but the fallback is not recoverable from anything.
        #
        # Logged rather than stored on the row because no consumer needs to
        # JOIN on it yet -- what was missing was the ability to answer "is the
        # lane running?" at all, which an event answers. If the layout A/B is
        # ever actually measured it needs a column and a vocabulary entry; that
        # is a REQ-006 decision about the posteriors' keyed vocabulary, not a
        # line here.
        _wanted_model_render = (
            text_overlays.archetype_for(item["id"]).id
            in text_overlays.MODEL_RENDERED_ARCHETYPES
        )
        _got_model_render = brief.text_in_image and text_overlays.may_model_render(
            copy_set.hook, copy_set.cta
        )
        if _wanted_model_render:
            log_event(
                conn,
                "generation.render_lane",
                content_item_id=item["id"],
                archetype=text_overlays.archetype_for(item["id"]).id,
                lane="model_rendered" if _got_model_render else "composited",
                fell_back=not _got_model_render,
                hook_chars=len(copy_set.hook or ""),
                hook_words=len((copy_set.hook or "").split()),
                cta_chars=len(copy_set.cta or ""),
            )

        try:
            result = generate(
                conn,
                content_item_id=item["id"],
                wait=False,
                job_type=brief.job_type,
                scene_prompt=brief.scene_prompt,
                kind=brief.kind,
                shows_gameplay=brief.shows_gameplay,
                # THE LENGTH GUARD, applied here because this is the first
                # point the actual strings exist. An archetype that wants
                # model-rendered lettering only gets it when the copy is short
                # and plain; otherwise this falls back to composited, which is
                # a quieter layout rather than a refusal. D-68 was reverted on
                # 2026-09-13 because the model "could not render the hook
                # sentence" -- so the guard is on sentences.
                # `_got_model_render` above IS this expression, computed a
                # few lines earlier so the event and the call cannot disagree
                # about which lane ran. Two evaluations of the same predicate
                # is how a log starts describing a decision that was not made.
                text_in_image=_got_model_render,
                text_treatment=brief.text_treatment,
                clip_prompts=brief.clip_prompts,
                hook_clip_index=brief.hook_clip_index,
                caption_lines=brief.caption_lines,
                headline=copy_set.hook,
                # NOT `copy_set.cta` unconditionally. The calendar assigns each
                # item a `cta_type`, and when that is `none` the post is meant
                # to carry NO call to action -- but the copywriter still returns
                # a `cta` field, because the schema requires one. Asked for a
                # CTA on a post that must not have one, a model writes a note
                # ABOUT the absence, and `compositing.py` renders whatever it is
                # handed.
                #
                # MEASURED, 2026-09-18. ClickBid item 71 (`cta_type: none`)
                # composited the sentence "No ask here. Just the expectation,
                # set plainly." onto the creative as a second text plate. That
                # is the copywriter talking to itself, printed on a live advert.
                # It appears nowhere in the caption, so nothing downstream --
                # the compliance filter, the approval preview, a human reading
                # the caption -- would ever have shown it.
                #
                # Only the aesthetic gate caught it, by scoring the frame 5, and
                # only because the rejected variant is now preserved somewhere a
                # human can open it could anyone see WHY.
                cta=_cta_for_composite(conn, item["id"], copy_set.cta),
                caption=copy_set.caption,
                platform=brief.platform,
                attribution_url=attribution_url,
                brand_kit=kit,
                port=port,
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
                **brief.params,
            )
        except GenerationPending as exc:
            outcome["pending"].append(_pending_record(exc))
            continue
        except GenerationBriefRefused as exc:
            # REQ-025's text-render guard, raised inside `generate_variant`
            # BEFORE any row or credit. The refusal stands -- this item is
            # terminal -- but the scene prompt is THIS item's wording, so it is
            # one item's problem, exactly like OccasionBriefRefused. Measured
            # 2026-11-22: Blitzmate's brief said "written text" and the whole
            # generate stage died, taking every other queued item with it.
            # The dead letter keeps the "GenerationBriefRefused:" prefix because
            # `art_direction.recent_brief_refusals` reads it back as a lesson.
            conn.execute(
                "UPDATE content_items SET status = %s WHERE id = %s",
                (STATUS_GATE_FAILED, item["id"]),
            )
            outcome["gate_failed"].append(
                {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
            )
            _dead_letter(
                conn,
                stage_id,
                {
                    "error": f"GenerationBriefRefused: {exc}",
                    "reason": "brief_refused_per_item",
                    "marker": getattr(exc, "marker", None),
                    "content_item_id": item["id"],
                },
            )
            continue
        except GenerationFailed as exc:
            # WR-13, and the same argument as the resume branch. A clip that
            # came back terminally not-success leaves a `content_variants` row
            # with `asset_path IS NULL` and the item at 'planned'. From then on
            # the item is in NEITHER pass -- `pending_variants` wants a job in
            # ('submitted','running') and the only job is 'failed';
            # `_claimable_items` excludes any item that already has a variant --
            # so it sits at 'planned' indefinitely with nothing in the table
            # saying why. Recording the terminal state where the operator
            # actually queries is the whole fix.
            variant_row = conn.execute(
                "SELECT id FROM content_variants WHERE content_item_id = %s "
                "ORDER BY id DESC LIMIT 1",
                (item["id"],),
            ).fetchone()
            if variant_row is None:
                # The refusal landed before any variant row existed (pricing,
                # the cap re-check between clips, a brief refused). There is
                # nothing to park; mark the item so it is not silently reclaimed
                # and let the operator see it.
                conn.execute(
                    "UPDATE content_items SET status = %s WHERE id = %s",
                    (STATUS_GENERATION_FAILED, item["id"]),
                )
                outcome["unresumable"].append(
                    {
                        "variant_id": None,
                        "content_item_id": item["id"],
                        "reason": "generation_failed_before_variant",
                        "status": STATUS_GENERATION_FAILED,
                        "why": f"{type(exc).__name__}: {exc}",
                    }
                )
                _dead_letter(
                    conn,
                    stage_id,
                    {
                        "error": "generation.unresumable_variant",
                        "reason": "generation_failed_before_variant",
                        "variant_id": None,
                        "content_item_id": item["id"],
                        "detail": f"{type(exc).__name__}: {exc}",
                    },
                )
                continue
            _park_unresumable_variant(
                conn,
                stage_id,
                int(variant_row[0]),
                exc,
                outcome,
                reason=(
                    "reconciliation_required"
                    if isinstance(exc, SubmitOutcomeUnknown)
                    else "generation_failed"
                ),
                item_status=(
                    STATUS_NEEDS_RECONCILIATION
                    if isinstance(exc, SubmitOutcomeUnknown)
                    else STATUS_GENERATION_FAILED
                ),
            )
            continue

        outcome["started"].append(result["variant_id"])
        _record_variant_outcome(
            conn, stage_id, result, outcome, retry_may_follow=True
        )
        # The image lane completes synchronously under a fast port, so its
        # stochastic refusals surface here rather than in the resume pass.
        _maybe_retry_stochastic(
            conn,
            stage_id,
            result,
            outcome,
            generate=generate,
            kit=kit,
            port=port,
            classifier=classifier,
            sandbox_personas=sandbox_personas,
            sandbox_classifier=sandbox_classifier,
            work_dir=work_dir,
        )

    return outcome


# ---------------------------------------------------------------------------
# Outcome recording
# ---------------------------------------------------------------------------


#: The asset-record key naming which `content_attributes.format` values are
#: drawn rather than generated.
#:
#: CONFIG RATHER THAN A CONSTANT, and the reason is that the model picks the
#: format. The SMM chooses each item's format from its channel vocabulary --
#: word-match's is `single_image | story_image | reel` -- so a hardcoded rule
#: here would either name a value the cascade never emits (dead) or silently
#: convert a format the operator wanted photographed (worse). The asset record
#: is where the operator already decides what their formats mean.
#:
#: ABSENT MEANS OFF. An asset that says nothing gets the vendor lane it has
#: always had, which is what keeps this from changing gin rummy and clickbid.
PUZZLE_FORMATS_KEY = "puzzle_card_formats"


def puzzle_formats_for(asset_slug: str) -> frozenset[str]:
    """
    The formats this asset draws as puzzle cards. Empty when it declares none.

    Read through `compliance.load_asset_record`, the single reader of that
    file -- a second `yaml.safe_load` here would be a second reader of one
    document, which is the drift `generation/attribution.py` avoids the same
    way.
    """
    try:
        record = compliance.load_asset_record(asset_slug)
    except Exception:  # noqa: BLE001 -- a missing record is "not configured"
        return frozenset()
    block = (record.get("generation") or {}) if isinstance(record, dict) else {}
    values = block.get(PUZZLE_FORMATS_KEY) if isinstance(block, dict) else None
    if not isinstance(values, (list, tuple)):
        return frozenset()
    return frozenset(str(v).strip().lower() for v in values if str(v).strip())


def _draw_puzzle_item(
    conn: Any,
    stage_id: int,
    item: dict[str, Any],
    outcome: dict[str, Any],
    *,
    asset_slug: str,
    kit: Any,
    write_copy: Callable[..., Any],
    classifier: Callable[..., Any] | None,
    sandbox_personas: Any,
    sandbox_classifier: Callable[..., Any] | None,
    work_dir: pathlib.Path | None,
) -> None:
    """
    Draw one item as a puzzle card. Records its own outcome; never raises.

    WHAT IS SKIPPED AND WHAT IS NOT. The Art Director call is skipped -- there
    is no scene to direct, and it cost $0.72 on item 86 to describe a photograph
    this lane does not take. `load_direction` is still called, because it is a
    single query that carries the platform and the calendar's copy attributes,
    and the copywriter needs both.

    THE ON-IMAGE TEXT IS NOT WRITTEN BY A MODEL. It comes from the playbook's
    copy blueprint filled with this card's measured numbers, because the hook
    states how many words are in the set and a model that has not solved the
    puzzle cannot know that. The CAPTION is still the copywriter's.
    """
    from generation import letter_sets, story_concepts

    try:
        direction = art_direction.load_direction(conn, item["id"])
        puzzle = letter_sets.letter_set_for(item["id"])
        headline, cta = letter_sets.blueprint_copy(puzzle)
        # A STORY MAY BE A CONCEPT RATHER THAN A CARD (operator 2026-09-27).
        #
        # Only for `story_image`, and only when the letters can carry one:
        # `plan_story` returns None for a set whose solutions are all one
        # length, and for any set whose words are not on the display list. The
        # fallback is this same card, which shows a COUNT and no words -- so a
        # missing list costs variety, never a bad post.
        story = (
            story_concepts.plan_story(item["id"], asset_slug)
            if str(item.get("format") or "").strip().lower() == "story_image"
            else None
        )
    except Exception as exc:  # noqa: BLE001 -- one item's problem, not the tick's
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_UNDIRECTED, item["id"]),
        )
        outcome["undirected"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        return

    attribution_url, link_in_caption = attribution.attribution_for_post(
        asset_slug, item["uuid"], platform=direction.platform
    )
    try:
        copy_set = write_copy(
            conn,
            asset_slug=asset_slug,
            platform=direction.platform,
            # The brief the copywriter gets is the PUZZLE, stated as fact. It
            # is not an art direction: there is nothing to describe, and the
            # caption's job is to be worth commenting under a card the reader
            # can already see.
            occasion_brief=(
                f"A daily word puzzle post. The image shows "
                f"{len(puzzle.letters)} letter tiles: "
                f"{' '.join(puzzle.letters)}. There are "
                f"{len(puzzle.solutions)} words findable in them, and one uses "
                f"every tile. Write the caption only -- the hook and the call "
                f"to action are already printed on the image. Do not state the "
                f"answer."
            ),
            attribution_url=attribution_url if link_in_caption else None,
            also_published_to=_other_target_platforms(
                conn, direction.asset_id, item["id"], direction.platform
            ),
            hook_type=direction.hook_type,
            cta_type=direction.cta_type,
            length_bucket=direction.length_bucket,
        )
    except (CopyGenerationFailed, CopyRefused, OccasionBriefRefused) as exc:  # per item (2026-11-22)
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GATE_FAILED, item["id"]),
        )
        outcome["gate_failed"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        return

    try:
        result = (
            pipeline.generate_story_variant(
                conn,
                content_item_id=item["id"],
                brand_kit=kit,
                story=story,
                caption=copy_set.caption,
                platform=direction.platform,
                attribution_url=attribution_url,
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
            )
            if story is not None
            else pipeline.generate_puzzle_variant(
                conn,
                content_item_id=item["id"],
                brand_kit=kit,
                letters=puzzle.letters,
                headline=headline,
                cta=cta,
                layout=_puzzle_layout(direction.platform, direction.format),
                caption=copy_set.caption,
                platform=direction.platform,
                attribution_url=attribution_url,
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
            )
        )
    except Exception as exc:  # noqa: BLE001 -- see `run_generation_stage`
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GENERATION_FAILED, item["id"]),
        )
        _close_abandoned_jobs(conn, item["id"], exc)
        outcome["unresumable"].append(
            {
                "variant_id": None,
                "content_item_id": item["id"],
                "reason": "puzzle_card_failed",
                "status": STATUS_GENERATION_FAILED,
                "why": f"{type(exc).__name__}: {exc}",
            }
        )
        _dead_letter(
            conn,
            stage_id,
            {
                "error": "generation.puzzle_card_failed",
                "reason": "puzzle_card_failed",
                "content_item_id": item["id"],
                "detail": f"{type(exc).__name__}: {exc}",
            },
        )
        return

    outcome.setdefault("drawn", []).append(result["variant_id"])
    # NO STOCHASTIC RETRY. There is no dice roll to re-roll: the same item id
    # produces the same letters and the same picture, so a second attempt would
    # spend the gate calls again to be refused for the identical reason.
    _record_variant_outcome(conn, stage_id, result, outcome)


def _story_type_not_built(conn: Any, item: dict[str, Any], *, lane: str) -> None:
    """
    Record that this lane does not build the calendar's story type.

    `story_type` (038) is honoured by the art-directed lane only: the Art
    Director is told the shape and has the craft for it (reels.md G). The cut,
    motion and treated lanes assemble fixed footage and never see it, so a type
    the calendar assigned would be scored as a shape nobody built -- an
    observation about nothing. Reset to `unspecified` (never scored) and log it,
    so the calendar's intent and what was built stay distinguishable.
    """
    # The self-join reads the row as it was before the UPDATE, so the event
    # can say which type the calendar had asked for.
    reset = conn.execute(
        "UPDATE content_attributes ca SET story_type = %s "
        "  FROM content_attributes was "
        " WHERE was.content_item_id = ca.content_item_id "
        "   AND ca.content_item_id = %s AND ca.story_type <> ALL(%s) "
        "RETURNING was.story_type",
        (UNSPECIFIED, item["id"], sorted(NON_LEVELS)),
    ).fetchone()
    if reset is not None:
        log_event(
            conn,
            "generation.story_type_not_built",
            content_item_id=item["id"],
            lane=lane,
            planned_story_type=str(reset[0]),
        )


def _build_treated_item(
    conn: Any,
    stage_id: int,
    item: dict[str, Any],
    outcome: dict[str, Any],
    *,
    asset_slug: str,
    kit: Any,
    stored: dict[str, Any] | None,
    write_copy: Callable[..., Any],
    classifier: Callable[..., Any] | None,
    sandbox_personas: Any,
    sandbox_classifier: Callable[..., Any] | None,
    work_dir: pathlib.Path | None,
    plan: Any = None,
) -> None:
    """
    Build one item from the asset's standing treatment. Never raises.

    OPERATOR, 2026-09-24: "start it now so the new posts after test campaign
    and rescheduled ones will be according to this strategy."

    WHAT THIS LANE GUARANTEES THAT A PROMPT COULD NOT. Every pixel of product
    surface in the result came out of a file the operator supplied and a
    reviewer opened. There is no step at which a model is asked for a ClickBid
    screen, so there is no step at which it can invent one -- which is the
    defect that shipped twice on 2026-09-22 and is what
    `must_never_imply`'s last clause forbids.

    THE ART DIRECTOR IS SKIPPED, the COPYWRITER IS NOT. Same split as the drawn
    lane: there is no scene to direct, but the caption still has to be written
    for this particular post, and it is written knowing what the post shows --
    `plan.describe()` is handed over as the occasion brief, so the words and
    the picture are about the same thing by construction rather than by luck.
    """
    if stored is not None and stored.get("decision") == REJECTED:
        # A human's "no" is terminal here for `run_generation_stage`'s reason,
        # even though this lane has no script. The rejection was about the
        # POST, and the post is still the one being asked for.
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_DECLINED, item["id"]),
        )
        outcome.setdefault("brief_rejected", []).append(item["id"])
        return

    try:
        direction = art_direction.load_direction(conn, item["id"])
        # `plan` is normally DRAWN from the item id, so the same item always
        # rebuilds as the post that was approved. It is passed in only when the
        # caller already knows which materials this item is supposed to carry --
        # `ops/rebuild_treated.py`, recovering a pairing a human signed off on
        # before this lane existed. A caller that guesses here would defeat the
        # determinism the draw exists for, so it is not a general escape hatch.
        if plan is None:
            plan = treatment.plan_for(item["id"], asset_slug, item["kind"])
    except Exception as exc:  # noqa: BLE001 -- one item's problem, not the tick's
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_UNDIRECTED, item["id"]),
        )
        outcome["undirected"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        return

    attribution_url, link_in_caption = attribution.attribution_for_post(
        asset_slug, item["uuid"], platform=direction.platform
    )
    try:
        copy_set = write_copy(
            conn,
            asset_slug=asset_slug,
            platform=direction.platform,
            # WHAT THE POST SHOWS, STATED AS FACT. Not an art direction -- the
            # picture already exists by the time anyone reads this -- and the
            # caption's job is to be worth stopping for beside it.
            occasion_brief=(
                f"{plan.describe()}\n\nWrite the caption only. The line on the "
                f"image is already set and is not yours to repeat verbatim; "
                f"write what goes underneath it. Do not state or imply an "
                f"amount anyone will earn."
            ),
            attribution_url=attribution_url if link_in_caption else None,
            also_published_to=_other_target_platforms(
                conn, direction.asset_id, item["id"], direction.platform
            ),
            hook_type=direction.hook_type,
            cta_type=direction.cta_type,
            length_bucket=direction.length_bucket,
        )
    except (CopyGenerationFailed, CopyRefused, OccasionBriefRefused) as exc:  # per item (2026-11-22)
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GATE_FAILED, item["id"]),
        )
        outcome["gate_failed"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        return

    try:
        if isinstance(plan, treatment.ComposedStill):
            result = pipeline.generate_still_variant(
                conn,
                content_item_id=item["id"],
                brand_kit=kit,
                shot=plan.shot,
                headline=plan.still.headline,
                kicker=plan.still.kicker,
                caption=copy_set.caption,
                platform=direction.platform,
                attribution_url=attribution_url,
                label=plan.key,
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
            )
        else:
            result = pipeline.generate_explainer_variant(
                conn,
                content_item_id=item["id"],
                brand_kit=kit,
                recording=plan.recording,
                window=plan.window,
                # Resolved from the cache, NEVER rendered here. A vendor call
                # inside a per-item lane is how a tick of twelve posts turns
                # into twelve renders of four ideas; `hook_clip` without a
                # renderer raises rather than spends, and the message says
                # which one-time command fills the gap.
                hook=treatment.hook_clip(asset_slug, plan.hook),
                hook_text=plan.hook.text,
                caption=copy_set.caption,
                platform=direction.platform,
                attribution_url=attribution_url,
                label=plan.key[:60],
                classifier=classifier,
                sandbox_personas=sandbox_personas,
                sandbox_classifier=sandbox_classifier,
                work_dir=work_dir,
            )
    except Exception as exc:  # noqa: BLE001 -- see `run_generation_stage`
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GENERATION_FAILED, item["id"]),
        )
        _close_abandoned_jobs(conn, item["id"], exc)
        outcome["unresumable"].append(
            {
                "variant_id": None,
                "content_item_id": item["id"],
                "reason": "treatment_failed",
                "status": STATUS_GENERATION_FAILED,
                "why": f"{type(exc).__name__}: {exc}",
            }
        )
        _dead_letter(
            conn,
            stage_id,
            {
                "error": "generation.treatment_failed",
                "reason": "treatment_failed",
                "content_item_id": item["id"],
                "detail": f"{type(exc).__name__}: {exc}",
            },
        )
        return

    outcome.setdefault("treated", []).append(result["variant_id"])
    # NO STOCHASTIC RETRY, for the drawn lane's reason: there is no dice roll to
    # re-roll. The same item id resolves to the same hook, the same window and
    # the same screenshot, so a second attempt would spend the gate calls again
    # to be refused for the identical reason.
    _record_variant_outcome(conn, stage_id, result, outcome)


def _close_abandoned_jobs(conn: Any, content_item_id: int, exc: BaseException) -> None:
    """
    Mark a failed item's still-open LOCAL generation jobs failed.

    The local lanes (puzzle card, treated, cut, motion, template) insert a
    variant and a `running` job, then render and gate in-process. When that
    raises, the item is marked failed and dead-lettered -- but the job stayed
    `running` with no `variant_context`, so the next tick's `pending_variants`
    re-entered it and filed a SECOND dead letter (`no_variant_context`) for the
    same failure. Measured 2026-10-06/07: every overnight cut failure did this,
    and the doubled count is what tripped the asset's dead-letter pause. There
    is nothing to resume -- the work ran here and stopped -- so the job is
    closed, with the reason, not parked. Remote provider jobs are untouched:
    their bytes may still arrive and reconciliation owns them.
    """
    conn.execute(
        "UPDATE generation_jobs g SET status = 'failed', completed_at = now(), "
        "error = %s FROM content_variants v "
        "WHERE g.variant_id = v.id AND v.content_item_id = %s "
        "AND v.asset_path IS NULL AND g.provider = %s "
        "AND g.status IN ('submitted', 'running')",
        (f"{type(exc).__name__}: {exc}"[:1000], content_item_id, pipeline.LOCAL_PROVIDER),
    )


def _build_cut_item(
    conn: Any,
    stage_id: int,
    item: dict[str, Any],
    outcome: dict[str, Any],
    *,
    asset_slug: str,
    asset_id: int,
    kit: Any,
    stored: dict[str, Any] | None,
    write_copy: Callable[..., Any],
    classifier: Callable[..., Any] | None,
    sandbox_personas: Any,
    sandbox_classifier: Callable[..., Any] | None,
    work_dir: pathlib.Path | None,
) -> None:
    """
    Build one Gin Rummy Super video from `generation.grs_cut`. Never raises.

    `_build_treated_item`'s shape with one difference that matters: it does NOT
    call `art_direction.load_direction`. That reader finds the platform through
    tactic -> strategy -> channel, and the operator's two-week schedule is
    inserted WITHOUT a tactic (a tactic-linked item would trip the weekly
    calendar's `_week_already_planned` count). The attributes row says
    everything this lane needs, and every format it builds -- `reel` and
    `story_video` -- includes Instagram, so the copy is briefed for Instagram
    and told where else it will run.
    """
    if stored is not None and stored.get("decision") == REJECTED:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_DECLINED, item["id"]),
        )
        outcome.setdefault("brief_rejected", []).append(item["id"])
        return

    try:
        row = conn.execute(
            "SELECT format, hook_type, cta_type, length_bucket, template_id "
            "FROM content_attributes WHERE content_item_id = %s",
            (item["id"],),
        ).fetchone()
        content_format, hook_type, cta_type, length_bucket, template_id = (
            row if row is not None else (item.get("format"), None, None, None, None)
        )
        if not template_id:
            # The calendar left the cut unplanned: pick one this asset has not
            # used, and record it so a retry builds the same cut.
            # The asset's cut history, MOST RECENT FIRST, so the planner can keep
            # recent hooks off screen (2026-11-22). A Story's stored template_id
            # has no `s`; it is added here so Stories and Reels -- different
            # windows of the footage -- are separate pair spaces (they used to be
            # merged, which spent the Reel pairs on Stories).
            rows = conn.execute(
                "SELECT key, ord FROM ("
                " SELECT CASE WHEN a.format = 'story_video' "
                "   THEN regexp_replace(a.template_id, '^(B[0-9]+):', '\\1s:') "
                "   ELSE a.template_id END AS key, i.id AS ord "
                "   FROM content_attributes a JOIN content_items i ON i.id = a.content_item_id "
                "  WHERE i.asset_id = %s AND a.template_id ~ '^B[0-9]+s?:' AND i.id <> %s "
                " UNION ALL SELECT v.label, i.id FROM content_variants v "
                "   JOIN content_items i ON i.id = v.content_item_id "
                "  WHERE i.asset_id = %s AND v.label ~ '^B[0-9]+s?:' AND i.id <> %s"
                ") h ORDER BY ord DESC",
                (asset_id, item["id"], asset_id, item["id"]),
            ).fetchall()
            used = list(dict.fromkeys(str(r[0]) for r in rows))
            template_id = grs_cut.fresh_template(asset_slug, item["id"], content_format, used)
            if template_id:
                conn.execute(
                    "UPDATE content_attributes SET template_id = %s WHERE content_item_id = %s",
                    (template_id, item["id"]),
                )
        plan = grs_cut.plan_for(item["id"], asset_slug, content_format, template_id)
    except Exception as exc:  # noqa: BLE001 -- one item's problem, not the tick's
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_UNDIRECTED, item["id"]),
        )
        outcome["undirected"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        return

    platform = "instagram"
    attribution_url, link_in_caption = attribution.attribution_for_post(
        asset_slug, item["uuid"], platform=platform
    )
    copy_rules = str((grs_cut._config(asset_slug) or {}).get("copy_rules") or "")
    try:
        copy_set = write_copy(
            conn,
            asset_slug=asset_slug,
            platform=platform,
            occasion_brief=(
                f"{plan.describe()}\n\nWrite the caption only; the on-screen text "
                f"is already set. Follow the operator's caption rules for "
                f"{getattr(plan, 'game', asset_slug)} video posts:\n{copy_rules}"
            ),
            attribution_url=attribution_url if link_in_caption else None,
            also_published_to=_other_target_platforms(
                conn, asset_id, item["id"], platform
            ),
            hook_type=hook_type,
            cta_type=cta_type,
            length_bucket=length_bucket,
        )
    # OccasionBriefRefused INCLUDED, measured 2026-10-06: uncaught, it escaped
    # the loop and failed the whole stage every 30 minutes for a day and a half,
    # with the same item at the head of the queue each time and every Gin Rummy
    # Super post behind it stalled. One post's words are one post's problem.
    except (CopyGenerationFailed, CopyRefused, OccasionBriefRefused) as exc:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GATE_FAILED, item["id"]),
        )
        outcome["gate_failed"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        return

    try:
        result = pipeline.generate_cut_variant(
            conn,
            content_item_id=item["id"],
            brand_kit=kit,
            plan=plan,
            asset_slug=asset_slug,
            caption=copy_set.caption,
            platform=platform,
            attribution_url=attribution_url,
            classifier=classifier,
            sandbox_personas=sandbox_personas,
            sandbox_classifier=sandbox_classifier,
            work_dir=work_dir,
        )
    except Exception as exc:  # noqa: BLE001 -- see `run_generation_stage`
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GENERATION_FAILED, item["id"]),
        )
        _close_abandoned_jobs(conn, item["id"], exc)
        outcome["unresumable"].append(
            {
                "variant_id": None,
                "content_item_id": item["id"],
                "reason": "cut_failed",
                "status": STATUS_GENERATION_FAILED,
                "why": f"{type(exc).__name__}: {exc}",
            }
        )
        _dead_letter(
            conn,
            stage_id,
            {
                "error": "generation.cut_failed",
                "reason": "cut_failed",
                "content_item_id": item["id"],
                "detail": f"{type(exc).__name__}: {exc}",
            },
        )
        return

    outcome.setdefault("cut", []).append(result["variant_id"])
    # No stochastic retry: the same item resolves to the same plan, so a second
    # attempt would be refused for the identical reason.
    _record_variant_outcome(conn, stage_id, result, outcome)


#: Which platform a motion item's caption is written for, by format. Every
#: video format except Facebook's `native_video` includes Instagram, so the
#: copy is briefed for Instagram and told where else it runs (the cut lane's
#: rule); `native_video` exists only on Facebook.
_MOTION_PLATFORM = {"native_video": "facebook"}


def _build_motion_item(
    conn: Any,
    stage_id: int,
    item: dict[str, Any],
    outcome: dict[str, Any],
    *,
    asset_slug: str,
    asset_id: int,
    kit: Any,
    stored: dict[str, Any] | None,
    write_copy: Callable[..., Any],
    classifier: Callable[..., Any] | None,
    sandbox_personas: Any,
    sandbox_classifier: Callable[..., Any] | None,
    work_dir: pathlib.Path | None,
) -> None:
    """
    Choose and build one ClickBid motion video. Never raises.

    `_build_cut_item`'s shape: no art direction (there is no scene to direct --
    every frame is drawn from the asset record), the copywriter briefed with
    what the variation shows plus the record's caption rules, and every
    failure landed on THIS item rather than the tick.

    THE CHOICE IS WRITTEN FIRST. `template_id = mv:<id>` lands on
    `content_attributes` before anything renders, so a crash between the write
    and the render rebuilds the SAME variation on the next tick rather than
    rotating to another. Stories (`story_video`) get the variation's 9-12s cut.
    """
    if stored is not None and stored.get("decision") == REJECTED:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_DECLINED, item["id"]),
        )
        outcome.setdefault("brief_rejected", []).append(item["id"])
        return

    try:
        row = conn.execute(
            "SELECT ci.planned_for, ca.format, ca.hook_type, ca.cta_type, "
            "ca.length_bucket, ca.template_id, ca.content_item_id FROM content_items ci "
            "LEFT JOIN content_attributes ca ON ca.content_item_id = ci.id "
            "WHERE ci.id = %s",
            (item["id"],),
        ).fetchone()
        planned_for, content_format, hook_type, cta_type, length_bucket, tid, has_attrs = row
        content_format = content_format or item.get("format") or "reel"
        vid = clickbid_motion.parse_template_id(tid)
        style = clickbid_motion.parse_style(tid)
        if vid is None:
            vid, style = clickbid_motion.choose(
                conn, asset_slug=asset_slug, asset_id=asset_id, item_id=item["id"],
                content_format=content_format, planned_for=planned_for,
            )
            chosen = clickbid_motion.template_id(vid, style)
            if has_attrs is None:
                conn.execute(
                    "INSERT INTO content_attributes (content_item_id, format, template_id) "
                    "VALUES (%s, %s, %s)",
                    (item["id"], content_format, chosen),
                )
            else:
                conn.execute(
                    "UPDATE content_attributes SET template_id = %s WHERE content_item_id = %s",
                    (chosen, item["id"]),
                )
        variation = clickbid_motion.with_style(clickbid_motion.variation(asset_slug, vid), style)
        story = str(content_format).lower() in clickbid_motion.STORY_FORMATS
        cfg = clickbid_motion.config(asset_slug) or {}
        problems = clickbid_motion.validate_variation(variation, cfg, asset_slug)
        if problems:
            raise clickbid_motion.MotionUnavailable("; ".join(problems))
        describe = clickbid_motion.describe(variation, cfg, story=story)
    except Exception as exc:  # noqa: BLE001 -- one item's problem, not the tick's
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_UNDIRECTED, item["id"]),
        )
        outcome["undirected"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        return

    platform = _MOTION_PLATFORM.get(str(content_format).lower(), "instagram")
    attribution_url, link_in_caption = attribution.attribution_for_post(
        asset_slug, item["uuid"], platform=platform
    )
    try:
        copy_set = write_copy(
            conn,
            asset_slug=asset_slug,
            platform=platform,
            occasion_brief=(
                f"{describe}\n\nWrite the caption only; the on-screen text is "
                f"already set. Follow the operator's caption rules for ClickBid "
                f"video posts:\n{cfg.get('copy_rules') or ''}"
            ),
            attribution_url=attribution_url if link_in_caption else None,
            also_published_to=_other_target_platforms(conn, asset_id, item["id"], platform),
            hook_type=hook_type,
            cta_type=cta_type,
            length_bucket=length_bucket,
        )
    # OccasionBriefRefused included for `_build_cut_item`'s measured reason: one
    # post's words are one post's problem, never the whole stage's.
    except (CopyGenerationFailed, CopyRefused, OccasionBriefRefused) as exc:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GATE_FAILED, item["id"]),
        )
        outcome["gate_failed"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        return

    try:
        result = pipeline.generate_motion_variant(
            conn,
            content_item_id=item["id"],
            brand_kit=kit,
            variation=variation,
            story=story,
            asset_slug=asset_slug,
            caption=copy_set.caption,
            platform=platform,
            attribution_url=attribution_url,
            classifier=classifier,
            sandbox_personas=sandbox_personas,
            sandbox_classifier=sandbox_classifier,
            work_dir=work_dir,
        )
    except Exception as exc:  # noqa: BLE001 -- see `run_generation_stage`
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GENERATION_FAILED, item["id"]),
        )
        _close_abandoned_jobs(conn, item["id"], exc)
        outcome["unresumable"].append(
            {
                "variant_id": None,
                "content_item_id": item["id"],
                "reason": "motion_failed",
                "status": STATUS_GENERATION_FAILED,
                "why": f"{type(exc).__name__}: {exc}",
            }
        )
        _dead_letter(
            conn,
            stage_id,
            {
                "error": "generation.motion_failed",
                "reason": "motion_failed",
                "content_item_id": item["id"],
                "detail": f"{type(exc).__name__}: {exc}",
            },
        )
        return

    outcome.setdefault("motion", []).append(result["variant_id"])
    # No stochastic retry: the same item rebuilds the same variation, so a
    # second attempt would be refused for the identical reason.
    _record_variant_outcome(conn, stage_id, result, outcome)


#: Caption rules common to every drawn Gin Rummy Super template, from the
#: playbook's voice and compliance sections (image.md sections 9 and 11).
TEMPLATE_COPY_RULES = (
    "Write like a woman in her fifties who plays every night and is good at it: "
    "plain, warm, a little dry. Sell her competence, never relaxation or luck. "
    "Never state a statistic about players that is not on the image. Never "
    "mention money, prizes, amounts or winning big. At most two or three emoji, "
    "only from: \U0001f0cf ♠ ♥ \U0001f3c6 ☕ \U0001f44f, at the end "
    "of a line. End with a real question she would want to answer in her own "
    "words -- the comments are the point. Never ask her to tag anyone, to "
    "comment a letter, number or emoji, to vote, react or share (Meta demotes "
    "those as engagement bait). "
    # Measured on the first live template post, 2026-10-06: the caption
    # claimed "you're one card from gin" for a hand four cards away, and wrote
    # "the answer isn't on the image". A caption may only state what the brief
    # states, and never talks about the picture as a picture.
    "State nothing about the cards, the hand, the score or the rules that the "
    "brief above does not state. Never refer to 'the image', 'the picture' or "
    "'this post'; talk to the reader about the game."
)


#: The rules every template caption follows, whatever the brand (2026-10-06):
#: no engagement bait, no invented claims, no talk about the picture.
TEMPLATE_COMMON_RULES = (
    "End with a real question the reader would want to answer in their own "
    "words -- never a request for a one-word reply, a reaction, a mention of "
    "another person or a share (Meta demotes those as engagement bait; the "
    "rule is stated without the phrases so no asset's brief gate refuses it). "
    "Never state a statistic about players or results that the brief does not "
    "state. Never refer to 'the image', 'the picture', 'this post' or how it "
    "was made; talk to the reader about the game."
)


def _template_copy_rules(asset_slug: str) -> str:
    """
    The brand's own caption voice plus the common rules; GRS keeps its rules.

    TEMPLATE_COPY_RULES was written for Gin Rummy Super (her persona, its card
    emoji). Word Match and ClickBid declare `image_templates.copy_rules` in
    their records (merged 2026-10-06), so they get their own voice.
    """
    own = grs_image_lane.copy_rules(asset_slug)
    return f"{own} {TEMPLATE_COMMON_RULES}" if own else TEMPLATE_COPY_RULES


def _build_template_item(
    conn: Any,
    stage_id: int,
    item: dict[str, Any],
    outcome: dict[str, Any],
    *,
    asset_slug: str,
    asset_id: int,
    kit: Any,
    stored: dict[str, Any] | None,
    write_copy: Callable[..., Any],
    classifier: Callable[..., Any] | None,
    sandbox_personas: Any,
    sandbox_classifier: Callable[..., Any] | None,
    work_dir: pathlib.Path | None,
) -> bool:
    """
    Choose and build one Gin Rummy Super image template. Never raises.

    Returns False ONLY when the rotation chose a vendor template
    (`phone_in_hand`): the choice is recorded and the item continues down the
    art-directed lane exactly as before. Every other outcome -- built, refused,
    failed -- is handled here and returns True.

    THE CHOICE IS WRITTEN FIRST. `template_id` lands on `content_attributes`
    before anything renders, so a crash between the write and the render
    rebuilds the SAME post on the next tick (the parsed id wins over a fresh
    choice) rather than drawing a different one.
    """
    if stored is not None and stored.get("decision") == REJECTED:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_DECLINED, item["id"]),
        )
        outcome.setdefault("brief_rejected", []).append(item["id"])
        return True

    try:
        row = conn.execute(
            "SELECT ci.planned_for, ca.format, ca.hook_type, ca.cta_type, "
            "ca.length_bucket, ca.template_id FROM content_items ci "
            "LEFT JOIN content_attributes ca ON ca.content_item_id = ci.id "
            "WHERE ci.id = %s",
            (item["id"],),
        ).fetchone()
        planned_for, content_format, hook_type, cta_type, length_bucket, tid = row
        content_format = content_format or item.get("format") or "single_image"
        parsed = grs_image_lane.parse_template_id(tid)
        if parsed is None:
            template, key = grs_image_lane.choose(
                conn, asset_slug=asset_slug, asset_id=asset_id, item_id=item["id"],
                content_format=content_format, planned_for=planned_for,
            )
            cfg = grs_image_lane.config(asset_slug) or {}
            if template in (cfg.get("carousels") or ()):
                content_format = "carousel"
            recorded = conn.execute(
                "UPDATE content_attributes SET template_id = %s, format = %s "
                "WHERE content_item_id = %s",
                (grs_image_lane.template_id(template, key), content_format, item["id"]),
            ).rowcount
            if recorded == 0:
                # No row to record the choice on, so `publish/guard` will refuse
                # this post (REQ-021) -- E4's go-live seed, 2026-10-16, rendered
                # ten of them. Refuse here instead; writing the row would choose
                # attributes after planning, which the guard exists to forbid.
                raise LookupError(
                    f"item {item['id']} has no content_attributes row; it was "
                    f"planned without attributes and cannot publish"
                )
        else:
            template, key = parsed
        cfg = grs_image_lane.config(asset_slug) or {}
        if template in (cfg.get("vendor_templates") or ()):
            return False
        built = grs_image_lane.build(
            kit, asset_slug=asset_slug, template=template, key=key,
            content_format=content_format,
            # Scratch only: the finished slides are copied to ProgramData by
            # `generate_template_variant`, refusals by `_preserve_refused_variant`.
            # Was `work_dir or "."`, which put 395 `tpl-<id>/` folders (266 MB,
            # 2026-10-06..11-22) in the service's working directory -- the repo.
            work=(
                pathlib.Path(work_dir) / f"tpl-{item['id']}"
                if work_dir
                else pathlib.Path(tempfile.mkdtemp(prefix=f"tpl-{item['id']}-"))
            ),
        )
    except Exception as exc:  # noqa: BLE001 -- one item's problem, not the tick's
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_UNDIRECTED, item["id"]),
        )
        outcome["undirected"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        from generation.safe_zone import UnsafeLayout

        if isinstance(exc, UnsafeLayout):
            # A drawn post that a feed crop would cut (operator 2026-12-01):
            # never published, and named so the bank entry can be shortened.
            log_event(
                conn, "generation.unsafe_layout", content_item_id=item["id"],
                asset_slug=asset_slug, error=str(exc)[:500],
            )
        return True

    platform = "instagram"
    attribution_url, link_in_caption = attribution.attribution_for_post(
        asset_slug, item["uuid"], platform=platform
    )
    promoted = built.extra.get("promoted_asset")
    if promoted:
        # A cross-promotion (operator 2026-10-21) links to the game it shows,
        # with THIS post's uuid as the per-post id; where the link goes on the
        # page (caption or first comment) stays the host channel's policy.
        attribution_url, _ = attribution.attribution_for_post(
            promoted, item["uuid"], platform=platform
        )
    try:
        copy_set = write_copy(
            conn,
            asset_slug=asset_slug,
            platform=platform,
            occasion_brief=(
                f"{built.describe}\n\nWrite the caption only; the words on the "
                f"image are already set. {_template_copy_rules(asset_slug)}"
            ),
            attribution_url=attribution_url if link_in_caption else None,
            also_published_to=_other_target_platforms(conn, asset_id, item["id"], platform),
            hook_type=hook_type,
            cta_type=cta_type,
            length_bucket=length_bucket,
        )
    except (CopyGenerationFailed, CopyRefused, OccasionBriefRefused) as exc:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GATE_FAILED, item["id"]),
        )
        outcome["gate_failed"].append(
            {"content_item_id": item["id"], "why": f"{type(exc).__name__}: {exc}"}
        )
        return True

    try:
        result = pipeline.generate_template_variant(
            conn,
            content_item_id=item["id"],
            brand_kit=kit,
            built=built,
            asset_slug=asset_slug,
            caption=copy_set.caption,
            platform=platform,
            attribution_url=attribution_url,
            classifier=classifier,
            sandbox_personas=sandbox_personas,
            sandbox_classifier=sandbox_classifier,
            work_dir=work_dir,
        )
    except Exception as exc:  # noqa: BLE001 -- see `run_generation_stage`
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GENERATION_FAILED, item["id"]),
        )
        _close_abandoned_jobs(conn, item["id"], exc)
        outcome["unresumable"].append(
            {
                "variant_id": None,
                "content_item_id": item["id"],
                "reason": "template_failed",
                "status": STATUS_GENERATION_FAILED,
                "why": f"{type(exc).__name__}: {exc}",
            }
        )
        _dead_letter(
            conn,
            stage_id,
            {
                "error": "generation.template_failed",
                "reason": "template_failed",
                "content_item_id": item["id"],
                "detail": f"{type(exc).__name__}: {exc}",
            },
        )
        return True

    outcome.setdefault("template", []).append(result["variant_id"])
    _record_variant_outcome(conn, stage_id, result, outcome)
    return True


def _puzzle_layout(platform: str, content_format: str | None) -> str:
    """
    The named output format for a drawn card.

    Reuses the same catalogue the vendor lane's aspect ratio comes from, so a
    story card is 9:16 here for the same reason a story render is 9:16 there --
    rather than a second table that agrees until somebody edits one of them.
    """
    aspect = _format_params(platform, content_format).get("aspect_ratio")
    if aspect == "9:16":
        return "story"
    if aspect == "1:1":
        return "square"
    return "feed"


def _record_variant_outcome(
    conn: Any,
    stage_id: int,
    result: dict[str, Any],
    outcome: dict[str, Any],
    *,
    retry_may_follow: bool = False,
) -> None:
    """
    A finished variant: selected, or dead-lettered with its verdicts.

    A gate failure is a handled OUTCOME, not a stage crash. The render happened,
    the gates did their job and the answer was no; raising here would mark the
    stage failed, take it out of the resumable set and page an operator about
    the safety gate working. What it must NOT do is leave the item eligible for
    another tick -- regenerating an item the gates refused is a spend loop.

    `retry_may_follow` -- THE DEAD LETTER WAITS FOR THE LAST ATTEMPT.
    ------------------------------------------------------------------
    A dead letter means A HUMAN MUST LOOK AT THIS: it is the row that says a run
    stopped and was never finished. That is false while `_maybe_retry_stochastic`
    is about to re-render the same brief on its own, and the cost of saying it
    anyway is not cosmetic. `orchestrator/main.py` benches an entire asset after
    three unresolved dead letters in six hours, and with
    `MAX_STOCHASTIC_ATTEMPTS_BY_KIND["image"] == 4` a SINGLE item working
    through its own retry ladder could write three.

    Measured 2026-09-19: word-match was skipped at 20:02 and 20:32 local with
    "3 unresolved dead letters in the last 6h" while gin rummy and clickbid kept
    ticking -- and two of the three had already been re-rolled automatically,
    one of them IN FLIGHT at the moment the backoff benched the asset that was
    going to collect it. The backoff is right and is untouched; a pipeline that
    keeps dying must not get a new run and a new spend every thirty minutes.
    What was wrong is the record it counts.

    ONLY THE CALL SITES THAT ACTUALLY RETRY AFTERWARDS pass it. The two stage
    passes call `_maybe_retry_stochastic` on the next line, so a deferral there
    is a promise something keeps. The retry's OWN outcome (the recursive call at
    the end of `_maybe_retry_stochastic`) does not: one tick performs one retry,
    so a retry that fails synchronously is the end of the road even with budget
    left on paper, and defaulting to False is what keeps that failure visible.
    The default is the safe direction -- a caller that says nothing gets the
    dead letter.
    """
    content_item_id = _content_item_of(conn, result["variant_id"])
    if result.get("is_selected"):
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (STATUS_GENERATED, content_item_id),
        )
        log_event(
            conn,
            "generation.variant_selected",
            content_item_id=content_item_id,
            variant_id=result["variant_id"],
            kind=result.get("kind"),
            credits=str(result.get("credits")),
        )
        return

    conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        (STATUS_GATE_FAILED, content_item_id),
    )
    outcome["gate_failed"].append(
        {"content_item_id": content_item_id, "variant_id": result["variant_id"]}
    )
    # The bytes, somewhere a human can open them. A gate verdict the operator
    # cannot check against the image it judged is a verdict they can only
    # accept -- which is how an over-triggering gate would quietly throttle an
    # asset forever.
    kept_at = _preserve_refused_variant(
        conn,
        variant_id=result["variant_id"],
        content_item_id=content_item_id,
        asset_path=result.get("asset_path"),
    )

    # THE BYTES ARE KEPT EITHER WAY, above; this decides only whether a human is
    # told. `_stochastic_retry_plan` is the same call `_maybe_retry_stochastic`
    # makes a moment from now, so the two cannot disagree about whether anything
    # will follow. The `gate_failed` status and the tick's own `gate_failed`
    # list are written regardless, so a deferred refusal is still visible on the
    # item and in the stage output -- it just does not page anyone.
    if retry_may_follow and _stochastic_retry_plan(conn, result) is not None:
        log_event(
            conn,
            "generation.refusal_retryable",
            content_item_id=content_item_id,
            variant_id=result["variant_id"],
            rejected_variant_path=kept_at,
            why=(
                "a stochastic gate refusal with attempts remaining -- the "
                "re-render is automatic, so nothing here needs a human yet"
            ),
        )
        return

    _dead_letter(
        conn,
        stage_id,
        {
            "error": "generation.gates_refused_the_variant",
            "reason": "qa_gates_failed",
            "content_item_id": content_item_id,
            "variant_id": result["variant_id"],
            # The verdicts themselves, so the dead letter answers WHICH gate
            # without a second query. They are also on `content_variants.qa_json`
            # -- this copy is for the operator reading a dead letter at 3am.
            "qa_json": result.get("qa_json"),
            # ...and WHERE THE IMAGE IS, for the same 3am reader, because the
            # verdict alone cannot be checked.
            "rejected_variant_path": kept_at,
        },
    )


#: Where a REFUSED variant's bytes are kept so a human can look at them.
#:
#: THE PROBLEM THIS SOLVES, found 2026-09-17. `generation/pipeline.py` renders
#: into `tempfile.mkdtemp(prefix="genvariant-...")`. Under the NSSM service that
#: resolves to `C:\WINDOWS\TEMP`, whose ACL does not grant the operator -- so
#: every image the gates refused was written somewhere no human could open,
#: and then cleaned up. Word-match's first fully-generated variant came back
#: `gambling_positioning_violation: true` on an image nobody could look at, on
#: an asset whose whole compliance record is about not looking like a casino.
#: There was no way to tell a true positive from an over-trigger.
#:
#: ProgramData, for `ops/secrets.py`'s reason, and reusing the directory that
#: deviation 3 already ACLs to SYSTEM, Administrators and the operator: the
#: service must be able to write it and the operator must be able to read it,
#: which is the same requirement the secret store had.
#:
#: ONLY REFUSALS ARE KEPT. An approved variant is uploaded and published, so it
#: has a durable home already; copying those too would fill a disk to duplicate
#: what the platform now hosts.
REJECTED_VARIANT_DIR = (
    pathlib.Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "media-system"
    / "rejected-variants"
)


def _preserve_refused_variant(
    conn: Any, *, variant_id: int, content_item_id: int, asset_path: Any
) -> str | None:
    """
    Copy a refused variant somewhere the operator can open it. Never raises.

    Best-effort by design: this runs while recording a failure, and a
    copy that fails must not replace the real error with a filesystem one. A
    miss is logged and the dead letter is written regardless.
    """
    if not asset_path:
        return None
    try:
        source = pathlib.Path(str(asset_path))
        if not source.is_file():
            return None
        REJECTED_VARIANT_DIR.mkdir(parents=True, exist_ok=True)
        # Item and variant in the name: the operator arrives here FROM a dead
        # letter that names both, and a directory of timestamps would make them
        # search for the one they already identified.
        target = REJECTED_VARIANT_DIR / (
            f"item{content_item_id}-variant{variant_id}{source.suffix}"
        )
        shutil.copy2(source, target)
        # A refused CAROUSEL is every slide, not the cover (migration 036):
        # the operator opening the dead letter must see the slide that failed.
        row = conn.execute(
            "SELECT media_paths FROM content_variants WHERE id = %s", (variant_id,)
        ).fetchone()
        for index, slide in enumerate((row[0] if row and row[0] else [])[1:], start=2):
            slide_path = pathlib.Path(str(slide))
            if slide_path.is_file():
                shutil.copy2(
                    slide_path,
                    REJECTED_VARIANT_DIR
                    / f"item{content_item_id}-variant{variant_id}-slide{index}{slide_path.suffix}",
                )
        return str(target)
    except Exception as exc:  # noqa: BLE001 - never mask the gate failure
        logger.warning(
            "could not preserve refused variant %s: %s", variant_id, type(exc).__name__
        )
        return None


def _cta_for_composite(conn: Any, content_item_id: int, cta: str | None) -> str | None:
    """
    The CTA to burn into the image, or None when this post must not carry one.

    `content_attributes.cta_type` is the calendar's decision and the copywriter
    does not get to overrule it by filling a required schema field. `none` --
    and any absence -- means no CTA is composited, whatever the model returned.

    Fails OPEN on a missing attribute row: an item with no recorded cta_type
    keeps the previous behaviour rather than silently losing a call to action
    that was meant to be there. The failure this guards against is a note
    rendered onto a creative, not a missing CTA, and inverting that trade would
    make a bookkeeping gap delete real copy.
    """
    if not cta:
        return None
    try:
        row = conn.execute(
            "SELECT cta_type FROM content_attributes WHERE content_item_id = %s",
            (content_item_id,),
        ).fetchone()
    except Exception:  # noqa: BLE001 - never fail a render over a lookup
        return cta
    if row is None:
        return cta
    declared = str(row[0] or "").strip().lower()
    if declared in ("", "none"):
        return None
    return cta


def _stochastic_only_failure(qa_json: dict[str, Any] | None) -> bool:
    """
    Did this variant fail ONLY gates a re-render can legitimately pass?

    True exactly when (a) at least one `STOCHASTIC_GATES` member actually RAN
    and refused -- a `skipped` verdict is a consequence of an earlier failure,
    not a failure of its own -- and (b) none of the deliberate refusals is
    present: the compliance filter, a safety gate that ran and said no, or the
    D-69 sandbox block. Absence of a qa_json at all is False: with no verdicts
    there is nothing to call stochastic, and "we cannot tell" must not read as
    "retry it".
    """
    if not qa_json:
        return False
    if qa_json.get(COMPLIANCE_KEY, {}).get("passed") is False:
        return False
    if SANDBOX_BLOCK_KEY in qa_json:
        return False
    safety = qa_json.get("safety") or {}
    if safety.get("passed") is False and not safety.get("skipped"):
        return False
    return any(
        (qa_json.get(gate) or {}).get("passed") is False
        and not (qa_json.get(gate) or {}).get("skipped")
        for gate in STOCHASTIC_GATES
    )


def _stochastic_retry_plan(
    conn: Any, result: dict[str, Any]
) -> dict[str, Any] | None:
    """
    The replay context an automatic re-render would use, or None if none will.

    THE SINGLE ANSWER TO "WILL THIS BE RETRIED", consulted by the two places
    that both used to decide it for themselves: `_record_variant_outcome`, which
    must not page a human about a failure the system is about to handle, and
    `_maybe_retry_stochastic`, which does the handling. Two copies of this
    decision that disagreed would either lose a failure silently or restore the
    defect this replaces.

    Returns the resume context rather than a bool, so the caller that acts on it
    does not load it twice and so "the replay record is missing" is decided in
    one place: without it a retry would have to reconstruct the brief, and
    reconstructed words are not the words the gates judged or the operator
    approved.
    """
    if result.get("is_selected"):
        return None
    if not _stochastic_only_failure(result.get("qa_json")):
        return None
    failed_variant_id = int(result["variant_id"])
    content_item_id = _content_item_of(conn, failed_variant_id)
    attempts = int(
        conn.execute(
            "SELECT count(*) FROM content_variants WHERE content_item_id = %s",
            (content_item_id,),
        ).fetchone()[0]
    )
    kind = conn.execute(
        "SELECT kind FROM content_items WHERE id = %s", (content_item_id,)
    ).fetchone()[0]
    max_attempts = _max_stochastic_attempts(kind)
    if attempts >= max_attempts:
        return None
    try:
        context = pipeline.resume_context(conn, failed_variant_id)
    except LookupError:
        # No replay record. A retry would have to reconstruct the brief, and
        # reconstructed words are not the words the operator approved --
        # the same refusal the resume pass makes for the same reason.
        return None
    return {
        "context": context,
        "content_item_id": content_item_id,
        "failed_variant_id": failed_variant_id,
        "attempts": attempts,
        "max_attempts": max_attempts,
    }


def _maybe_retry_stochastic(
    conn: Any,
    stage_id: int,
    result: dict[str, Any],
    outcome: dict[str, Any],
    *,
    generate: Callable[..., dict[str, Any]],
    kit: Any,
    port: Any,
    classifier: Callable[..., Any] | None,
    sandbox_personas: Any,
    sandbox_classifier: Callable[..., Any] | None,
    work_dir: pathlib.Path | None,
) -> None:
    """
    ONE bounded automatic re-render after a purely stochastic gate refusal.

    Before this existed, every gate refusal was terminal: a spec-gate oddity or
    a one-off pHash collision permanently forfeited a calendar slot, and only a
    human clicking through `ops/regenerate.py` -- a fresh item, a fresh Opus
    art-direction call, and for video a fresh script approval -- could get it
    back. That is the right ceremony for a DELIBERATE refusal and pure waste
    for a coin flip, so the coin flip gets exactly one more toss:

      * SAME BRIEF, replayed from the failed variant's own persisted
        `variant_context` -- never a fresh direction call. The words the gates
        judged, and (on the video lane) the script the operator APPROVED, are
        what gets re-rendered; regenerating the direction would render a video
        nobody approved, which the script gate exists to prevent.
      * BOUNDED STRUCTURALLY. Eligibility is `content_variants` rows for the
        item, a fact in the database, not a flag in a tick's memory: only the
        item may trigger a retry until its lane's `_max_stochastic_attempts`).
        The retry variant failing again is terminal, whatever it failed on.
      * LEDGERED AND CAPPED like any generation -- the retry goes through
        `generate_variant`, which prices every clip, writes the ledger before
        each platform call and re-checks the spend cap (REQ-009). There is no
        cheaper side door here to get a render past the breaker.
      * EVENT-LOGGED before the spend, so the forensic record shows the retry
        was the system's decision and what it was reacting to.
      * NEVER for a deliberate refusal. Compliance, safety and the D-69 block
        are judgements about the content; `_stochastic_only_failure` is the
        gatekeeper and its docstring carries the split.

    Failure handling mirrors the started-item pass: still-rendering is
    `pending` (the resume pass owns it from the next tick, and when it
    finishes `_record_variant_outcome` runs there -- where a second failure
    finds `attempts == 2` and stops), a definite failure parks the retry
    variant, and a refusal before any variant row leaves the item at the
    terminal status the first failure already wrote.
    """
    plan = _stochastic_retry_plan(conn, result)
    if plan is None:
        # Nothing to do, and nothing to record either: the outcome pass that
        # ran a moment ago consulted THE SAME plan, found it None, and wrote
        # the dead letter itself.
        return
    context = plan["context"]
    content_item_id = plan["content_item_id"]
    failed_variant_id = plan["failed_variant_id"]
    attempts = plan["attempts"]
    max_attempts = plan["max_attempts"]

    failed_gates = [
        gate
        for gate in STOCHASTIC_GATES
        if (result.get("qa_json", {}).get(gate) or {}).get("passed") is False
        and not (result.get("qa_json", {}).get(gate) or {}).get("skipped")
    ]
    log_event(
        conn,
        "generation.stochastic_retry",
        content_item_id=content_item_id,
        failed_variant_id=failed_variant_id,
        failed_gates=failed_gates,
        attempt=attempts + 1,
        max_attempts=max_attempts,
    )

    # A distinct label, so an operator reading `content_variants` can see at a
    # glance which row was the automatic second toss.
    context["label"] = "retry-1"
    try:
        retry = generate(
            conn,
            wait=False,
            brand_kit=kit,
            port=port,
            classifier=classifier,
            sandbox_personas=sandbox_personas,
            sandbox_classifier=sandbox_classifier,
            work_dir=work_dir,
            **context,
        )
    except GenerationPending as exc:
        outcome["pending"].append(_pending_record(exc))
        return
    except (GenerationFailed, StructuredCallFailed) as exc:
        variant_row = conn.execute(
            "SELECT id FROM content_variants WHERE content_item_id = %s "
            "ORDER BY id DESC LIMIT 1",
            (content_item_id,),
        ).fetchone()
        if variant_row is not None and int(variant_row[0]) != failed_variant_id:
            # The retry got as far as a variant row. Park it so
            # `pending_variants` cannot re-enter it forever.
            _park_unresumable_variant(
                conn,
                stage_id,
                int(variant_row[0]),
                exc,
                outcome,
                reason=(
                    "reconciliation_required"
                    if isinstance(exc, SubmitOutcomeUnknown)
                    else "stochastic_retry_failed"
                ),
                item_status=(
                    STATUS_NEEDS_RECONCILIATION
                    if isinstance(exc, SubmitOutcomeUnknown)
                    else STATUS_GENERATION_FAILED
                ),
            )
        else:
            # Refused before a variant existed (pricing, the cap). The item
            # keeps the terminal status the first failure wrote; the dead
            # letter records that the retry was attempted and why it stopped.
            _dead_letter(
                conn,
                stage_id,
                {
                    "error": "generation.stochastic_retry_failed",
                    "reason": "retry_failed_before_variant",
                    "content_item_id": content_item_id,
                    "failed_variant_id": failed_variant_id,
                    "detail": f"{type(exc).__name__}: {exc}",
                },
            )
        return

    outcome.setdefault("retried", []).append(retry["variant_id"])
    _record_variant_outcome(conn, stage_id, retry, outcome)


def _variant_is_local_only(conn: Any, variant_id: int) -> bool:
    """True when every generation job on the variant ran on the local provider."""
    row = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE provider = 'local') "
        "FROM generation_jobs WHERE variant_id = %s",
        (variant_id,),
    ).fetchone()
    total, local = (int(row[0]), int(row[1])) if row is not None else (0, 0)
    return total > 0 and total == local


def _park_unresumable_variant(
    conn: Any,
    stage_id: int,
    variant_id: int,
    exc: BaseException,
    outcome: dict[str, Any],
    *,
    reason: str,
    item_status: str,
) -> None:
    """
    Take one variant out of the resume set, permanently, and say why.

    Recording the failure is not enough and never was. `pending_variants`
    selects on `generation_jobs.status IN ('submitted','running')`, so a variant
    that was merely dead-lettered comes back on the NEXT tick and every tick
    after it -- the same refusal, the same dead letter, the same page, forever.
    The exclusion has to be STRUCTURAL: the job rows move to a status that query
    does not match, which is a fact in the database rather than a flag a later
    tick can forget to read.

    'needs_reconciliation' is deliberately not 'failed'. 'failed' is a CLAIM --
    "this did not happen" -- and the case this exists for is precisely the one
    where we do not know: an ambiguous submit may have queued and charged for a
    job whose handle never reached us. `_submit_and_poll` goes to some trouble
    not to make that claim and this must not make it on its behalf. `error` is
    preserved with COALESCE so the FIRST explanation survives; a later pass
    cannot overwrite the one that describes what actually happened.

    `content_items.status` is written too (WR-13). Without it the item sits at
    'planned' forever and is invisible to BOTH passes -- `pending_variants` no
    longer returns the variant, and `_claimable_items` excludes any item that
    has one -- so an operator querying the table sees a post that has been
    "planned" for three weeks with nothing anywhere saying why.
    """
    detail = f"{type(exc).__name__}: {exc}"
    conn.execute(
        "UPDATE generation_jobs SET status = 'needs_reconciliation', "
        "error = COALESCE(error, %s) WHERE variant_id = %s "
        "AND status IN ('submitted', 'running')",
        (detail[:2000], variant_id),
    )
    item_row = conn.execute(
        "SELECT content_item_id FROM content_variants WHERE id = %s", (variant_id,)
    ).fetchone()
    content_item_id = int(item_row[0]) if item_row is not None else None
    if content_item_id is not None:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            (item_status, content_item_id),
        )
    outcome["unresumable"].append(
        {
            "variant_id": variant_id,
            "content_item_id": content_item_id,
            "reason": reason,
            "status": item_status,
            "why": detail,
        }
    )
    _dead_letter(
        conn,
        stage_id,
        {
            "error": "generation.unresumable_variant",
            "reason": reason,
            "variant_id": variant_id,
            "content_item_id": content_item_id,
            "detail": detail,
        },
    )


def _pending_record(exc: GenerationPending) -> dict[str, Any]:
    return {
        "variant_id": exc.variant_id,
        "generation_job_id": exc.generation_job_id,
        "provider_job_id": exc.provider_job_id,
        "status": exc.status,
    }


def _dead_letter(conn: Any, stage_id: int, payload: dict[str, Any]) -> int:
    """
    A per-item dead letter against this stage, without failing the stage.

    `orchestrator.state_machine.fail_stage` writes both a dead_letter row AND a
    'failed' status; here only the row is wanted. Reusing that function would
    stop the run over a bad render, which is the outcome this stage exists to
    absorb.
    """
    row = conn.execute(
        "INSERT INTO dead_letter (stage_id, error_payload) VALUES (%s, %s) "
        "RETURNING id",
        (stage_id, json.dumps(payload, default=str)),
    ).fetchone()
    return row[0]


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def _run_asset_id(conn: Any, run_id: int) -> int | None:
    row = conn.execute(
        "SELECT asset_id FROM pipeline_runs WHERE id = %s", (run_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"no pipeline_runs row with id {run_id}")
    return row[0]


def _asset_slug(conn: Any, asset_id: int) -> str:
    row = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()
    if row is None or not row[0]:
        raise LookupError(
            f"assets {asset_id} has no slug. The compliance record, the brand "
            f"kit and the attribution config are all keyed by it."
        )
    return str(row[0])


def _content_item_of(conn: Any, variant_id: int) -> int:
    row = conn.execute(
        "SELECT content_item_id FROM content_variants WHERE id = %s", (variant_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"no content_variants row with id {variant_id}")
    return int(row[0])


def _claimable_items(
    conn: Any, asset_id: int, *, limit: int
) -> list[dict[str, Any]]:
    """
    Items this asset owes generation on, oldest planned first.

    `NOT EXISTS (a variant)` is what keeps a tick from starting an item that is
    already in flight -- the resume pass owns those, and picking one up here as
    well would generate it a second time at full price.

    `NOT EXISTS (an undecided brief on a STILL-GATED lane)` is the same
    exclusion for the other way an item can be un-startable, and it is here
    rather than in the loop for the reason `MAX_ITEMS_PER_TICK = 1` makes
    load-bearing: an item the loop `continue`s past has still consumed the
    tick's only slot, so one video waiting on a human freezes every still
    behind it. Measured, not hypothesised -- item 37's brief was stored
    2026-09-12 21:17 UTC and the queue had not advanced past it since.
    `STATUS_UNDIRECTED` is kept out of `GENERATION_INPUT_STATUSES` for exactly
    this reason; a pending brief needed the same treatment and did not have it.

    Scoped to `GATED_LANES` deliberately. Emptying that set is how the operator
    unpauses a lane, and a brief stored while it was gated must then stop
    blocking -- otherwise the unpause silently does not apply to the items
    already queued, which is what happened on 2026-09-12. With the set empty
    the subquery matches nothing and every item stays claimable.

    `PAUSED_LANES` is the third exclusion and the cheapest: a paused lane's
    items are never started at all, so they cost nothing while they wait. It
    is a separate set from `GATED_LANES` because "too expensive to run right
    now" and "a human must read this first" are different questions -- see
    that constant's own note.

    One query, not a per-item lookup loop: over a networked Postgres per-row
    chatter is the dominant cost (D-03).
    """
    rows = conn.execute(
        """
        SELECT i.id, i.uuid::text, i.kind, i.status, a.format, a.template_id, i.tactic_id
          FROM content_items i
          -- LEFT, not INNER. An item with no attributes row is refused later
          -- by name (`art_direction`'s `DirectionInputMissing`), and an inner
          -- join here would make it silently unclaimable instead -- the item
          -- sitting at 'planned' forever with nothing saying why, which is the
          -- exact shape WR-13 exists to stop.
          LEFT JOIN content_attributes a ON a.content_item_id = i.id
         WHERE i.asset_id = %s
           AND i.status = ANY(%s)
           AND NOT EXISTS (
                 SELECT 1 FROM content_variants v WHERE v.content_item_id = i.id
               )
           AND NOT EXISTS (
                 SELECT 1 FROM content_briefs b
                  WHERE b.content_item_id = i.id
                    AND b.decision IS NULL
                    AND i.kind = ANY(%s::text[])
               )
           AND NOT (i.kind = ANY(%s::text[]))
         ORDER BY COALESCE(i.planned_for, i.created_at), i.id
         LIMIT %s
        """,
        (
            asset_id,
            list(GENERATION_INPUT_STATUSES),
            sorted(GATED_LANES),
            sorted(PAUSED_LANES | PAUSED_ASSET_LANES.get(asset_id, frozenset())),
            limit,
        ),
    ).fetchall()
    return [
        {
            "id": r[0],
            "uuid": r[1],
            "kind": r[2],
            "status": r[3],
            # Carried so the stage can route on it without a second query per
            # item, which is what the docstring above is about.
            "format": r[4],
            # For the UGC gate (`ugc.claim`), on the same row for the same
            # reason: routing must not cost a second query per item.
            "template_id": r[5] if len(r) > 5 else None,
            # Also for the UGC gate: an item with no tactic cannot be art
            # directed (`load_direction` joins through it), so selection skips
            # it rather than routing it to a lane that will refuse it.
            "tactic_id": r[6] if len(r) > 6 else None,
        }
        for r in rows
    ]


# ---------------------------------------------------------------------------
# The production brief source
# ---------------------------------------------------------------------------

#: The Higgsfield job type each generation lane runs on.
#:
#: `content_items.kind` is the lane, written by `ChannelVocabulary.lane_for`
#: from the format the SMM assigned (22d14cb). This maps a lane to the model
#: that renders it, and the pair is the reason that fix mattered: the image
#: lane costs 2 credits a frame and the video lane between 7.5 and 10, so a
#: still routed to a video model is a 4x overpayment for the wrong artifact.
#:
#: `nano_banana_pro` is CLAUDE.md's stack decision ("Nano Banana Pro for
#: images"), and the JOB TYPE string is verified against the live model list --
#: `hf model list --image`, 2026-09-10 -- rather than recalled, because the same
#: listing shows `seedream_v4_5`, `seedream_v5_lite` and `seedream_v5_pro` all
#: present at once, which is precisely the version drift CLAUDE.md's deviation 5
#: warns not to pin from memory. Measured the same day with `hf generate cost`,
#: which is a dry run and spends nothing: 2 credits.
#:
#: The VIDEO lane is deliberately absent. Nothing has decided which video model
#: this system uses -- CLAUDE.md's stack line names the vendor and not the model
#: -- and CLAUDE.md puts per-model Higgsfield credit costs on the ask-first
#: list. `job_type_for` therefore refuses the video lane by name and quotes the
#: measured options, which is a smaller failure than a plausible default: a
#: guess here spends the operator's credits on a model nobody chose, and the
#: only evidence of the choice would be the invoice.
LANE_JOB_TYPES: dict[str, str] = {
    "image": "nano_banana_pro",
    # DECIDED by the operator 2026-09-10, after `hf generate cost` measured the
    # five candidates as a dry run: kling3_0_turbo 7.5 credits, veo3_1_lite 8,
    # kling3_0 8.75, kling2_6 10, seedance_2_0_mini 12.5 (5s, 9:16, 720p). The
    # cheapest of them, chosen on price with nothing yet measured about quality
    # -- which is a fact worth writing down rather than dressing up, because the
    # first video post is the measurement.
    "video": "kling3_0_turbo",
}

#: Vendor params sent with every job on a lane, beyond the per-post ones.
#:
#: `resolution: "2k"` is here because the FIRST live generated image failed our
#: own spec gate. `nano_banana_pro` returned 928x1152 for a 4:5 frame and
#: `qa_gates`' spec check requires a shortest edge of at least 1000px, so the
#: gate refused it and correctly short-circuited the four gates behind it. The
#: request recorded in `generation_jobs.request_json` carried only
#: `aspect_ratio`; no resolution was asked for.
#:
#: `hf model get nano_banana_pro` documents `resolution` as `1k,2k,4k` with a
#: DEFAULT OF 2k -- and we observed 928px without asking, so the vendor's actual
#: default is not the documented one. That is the whole argument for stating it:
#: an unspecified param is the vendor's choice to change without telling us, and
#: it changes whether our own gate passes. Measured with `hf generate cost`
#: (a dry run, spends nothing): 1k and 2k both cost 2 credits, 4k costs 4. So 2k
#: is free relative to what we were already paying and 4k buys nothing the gate
#: asks for.
#:
#: Per-lane rather than global: the video lane's params are a different set on a
#: model nobody has chosen yet, and a shared dict would invite sending an image
#: param to a video model.
LANE_PARAMS: dict[str, dict[str, str]] = {
    "image": {"resolution": "2k"},
    # 9:16 and 1080p are MECHANICAL, not art direction, which is why they live
    # here and override whatever aspect ratio the Art Director returns for a
    # video item. `generation/assembly.py` composes every cut to exactly
    # 1080x1920 (TARGET_WIDTH/TARGET_HEIGHT) and `qa_gates` requires that exact
    # resolution -- so a clip generated at any other shape is scaled and padded,
    # and a 720p one is UPSCALED into the gate's target. Asking Kling for
    # 1080p 9:16 makes the source match the destination and nothing is
    # invented on the way.
    #
    # It costs: `hf generate cost` measured 7.5 credits at 720p against 10 at
    # 1080p for the same 5 seconds. At four clips that is 40 credits, ~$1.32 a
    # video against ~$0.07 for a still -- so video is roughly twenty times the
    # price of an image post and the calendar's format mix is a spending
    # decision, not only a creative one.
    "video": {"aspect_ratio": "9:16", "resolution": "1080p", "duration": "5"},
}


class GenerationLaneUndecided(RuntimeError):
    """No model is decided for this item's lane, so nothing may be submitted."""


def job_type_for(kind: str) -> str:
    """
    The Higgsfield job type for one generation lane, or a refusal naming it.

    Refuses rather than falling back to the image model, which would be the
    tempting shape and is the worse one: a video item silently rendered as a
    still succeeds, costs credits, and produces an artifact the calendar did not
    ask for -- and it looks like a working system.
    """
    try:
        return LANE_JOB_TYPES[kind]
    except KeyError:
        raise GenerationLaneUndecided(
            f"no generation model is decided for the {kind!r} lane, so this "
            f"item cannot be submitted. Decided lanes: "
            f"{sorted(LANE_JOB_TYPES)}. For video, `hf generate cost` measured "
            f"(2026-09-10, dry run): kling3_0_turbo 7.5 credits, veo3_1_lite "
            f"8, kling3_0 8.75, kling2_6 10, seedance_2_0_mini 12.5. Pick one "
            f"and add it to LANE_JOB_TYPES; CLAUDE.md puts per-model credit "
            f"cost on the ask-first list, so this is an operator decision."
        ) from None


def _format_params(platform: str, content_format: str | None) -> dict[str, str]:
    """
    The vendor params a FORMAT fixes, from the catalogue. Empty when unknown.

    Only the aspect ratio today. It is here rather than in `LANE_PARAMS`
    because two formats on the same lane need different frames -- a
    `single_image` is 4:5 and a `story_image` is 9:16, and both are the image
    lane -- so a per-lane constant cannot express it.

    An unknown format contributes nothing and the Art Director's own choice
    stands, which is what happens for a hand-written item or a channel added
    faster than the catalogue.
    """
    spec = formats_for(platform).get(str(content_format or "").strip().lower())
    if not spec or not spec.get("aspect"):
        return {}
    return {"aspect_ratio": spec["aspect"]}


def _asset_has_captures(asset_slug: str | None) -> bool:
    """
    Does this asset have real captures to place on a screen?

    The refusal below applies only to assets that do. An asset with nothing to
    place has no key to direct, and refusing its briefs would stall it
    entirely -- so a missing slug, a missing record or an unreadable one all
    mean "not this asset's rule" rather than "refuse".

    `getattr` at the call site rather than a required field, matching
    `art_direction`'s own `getattr(direction, "asset_slug", None)`: the
    direction object is a stub in several tests that predate this check and are
    about something else.
    """
    if not asset_slug:
        return False
    try:
        return gameplay.gameplay_config(asset_slug) is not None
    except Exception:  # noqa: BLE001 - a config problem must not refuse a brief
        return False


def art_directed_brief(conn: Any, item: dict[str, Any]) -> ItemBrief:
    """
    The production `brief_for`: one bounded Art Director call per post.

    Registered below rather than defaulted onto `run_generation_stage`, and the
    difference is the point. The stage's parameter keeps its `None` default, so
    the documented refusal -- a stage with no brief source starts nothing --
    stays reachable and stays the thing every test and every other caller gets.
    What changes is that the COMPOSITION ROOT now names a source, which is where
    a decision about where creative direction comes from belongs.

    `aspect_ratio` is the one generation parameter the brief carries. It comes
    back from the model inside a closed `Literal`, not derived here from the
    format string: the strategy states the frame in prose ("reels published 9:16
    vertical", "never a vertical reels-style crop" for Facebook), and a mapping
    in this file that read that prose would be a second, unversioned copy of a
    channel constraint. The closed set is what stops it being free-form, and
    `build_generation_brief` refuses the param at construction either way.
    """
    # The lane is resolved FIRST, before the direction call, and the order is
    # the point: an item whose lane has no decided model cannot be submitted
    # however good its brief is, so directing it would spend money to produce
    # creative direction for a request that is about to be refused.
    job_type = job_type_for(item["kind"])
    direction = art_direction.load_direction(conn, item["id"])
    # Same ordering argument for the gameplay recording (2026-11-21): a game
    # asset's video with no approved phone-fill recording is refused inside
    # `generate_variant` -- AFTER this brief was paid for -- and the item stayed
    # `planned`, so every tick paid again (Blitzmate 872: 91 briefs, $60.78).
    # Refused here instead, before the call, as `DirectionInputMissing`, which
    # parks the item `undirected` rather than failing the whole stage.
    if item["kind"] == "video":
        from generation import gameplay_video

        if not gameplay_video.can_fill_screens(getattr(direction, "asset_slug", None)):
            raise DirectionInputMissing(
                f"item {item['id']} is an art-directed video for an asset that "
                f"declares gameplay but has no approved phone-fill recording "
                f"under its video/ folder; it could never be built. Refused "
                f"before the Art Director call, so no brief is paid for."
            )
    brief = art_direction.direct_one_post(conn, item["id"], direction=direction)
    if item["kind"] == "video" and not brief.clip_prompts:
        raise DirectionInputMissing(
            f"item {item['id']} is on the video lane and the Art Director "
            f"returned no shot list. `generate_variant` requires one prompt per "
            f"shot -- a single generated clip tops out around 5-10s and "
            f"engagement peaks at 15-30s [E], so a one-clip plan cannot reach a "
            f"publishable length."
        )
    if item["kind"] == "video" and not brief.caption_lines:
        # Same refusal shape as the missing shot list, and for the same reason
        # it is a refusal rather than a shrug: a video with no burned captions
        # ships WORDLESS to every sound-off viewer, and audio is silent by
        # default on this lane (REQ-026 -- no voiceover is wired yet). The
        # charter asks for one line per shot; a brief without them is a script
        # the operator cannot meaningfully approve, because the words a viewer
        # reads are part of what is being approved.
        raise DirectionInputMissing(
            f"item {item['id']} is on the video lane and the Art Director "
            f"returned no caption lines. The lane is silent by default, so the "
            f"burned captions are the only words a sound-off viewer gets -- a "
            f"script without them is a wordless video, not a leaner one."
        )
    # THE FLAG AND THE PROMPT MUST AGREE (2026-09-22).
    #
    # The charter asks the Art Director for two things at once -- "Set
    # `shows_gameplay: true` AND describe the phone's screen as A FLAT, EVENLY
    # LIT MAGENTA FIELD WITH NOTHING ON IT" -- and nothing but that sentence
    # held them together. The model wrote the key into four consecutive
    # ginrummysuper prompts and left the boolean false. `place_gameplay` runs on
    # the FLAG, so the key was never filled, and item 88 published to Instagram
    # and Facebook showing a blank magenta rectangle where the game should be.
    #
    # Every gate passed it. `vision_qa` reports `garbled_text`,
    # `visible_artifacts` and `warped_logo`; a flat magenta screen is none of
    # those, and the aesthetic score was 7.
    #
    # REPAIRED rather than refused, because the intent is unambiguous: a prompt
    # that describes the key was written to be filled, and filling it produces
    # the post the Art Director meant. Refusing would throw away a correct
    # creative brief over a missing boolean. The event is what stops the repair
    # being silent -- a defect this quiet is exactly what shipped today.
    # THE VIDEO LANE KEEPS ITS SCENE SOMEWHERE ELSE, and the first version of
    # this check missed it (found 2026-09-22, an hour after shipping). A still
    # carries one `scene_prompt`; a video carries `clip_prompts`, one per shot,
    # and `scene_prompt` is not what reaches the model. Item 89 had FOUR of six
    # clips describing the key with `shows_gameplay` false -- four shots of a
    # blank magenta phone in a published cut -- and a `scene_prompt`-only test
    # called it clean.
    #
    # Worse, the gates cannot catch this one at all: `qa_gates.video_still`
    # reduces the cut to ONE frame, and item 89's happened to be a physical
    # card table with no phone in it. Six green gates on a video whose middle
    # two thirds is an unfilled chroma key.
    _scene_texts = [brief.scene_prompt, *(brief.clip_prompts or ())]
    _directs_key = any(gameplay.prompt_directs_the_key(t) for t in _scene_texts)

    _wants_gameplay = bool(getattr(brief, "shows_gameplay", False))
    if not _wants_gameplay and _directs_key:
        _wants_gameplay = True
        log_event(
            conn,
            "generation.gameplay_flag_repaired",
            content_item_id=item["id"],
            reason="a scene or clip prompt describes the chroma key, shows_gameplay was false",
            keyed_clips=sum(
                1 for t in (brief.clip_prompts or ()) if gameplay.prompt_directs_the_key(t)
            ),
            clip_count=len(brief.clip_prompts or ()),
        )
    elif _wants_gameplay and not _directs_key:
        # The mirror image, and it fails differently: `place_gameplay` looks for
        # a key region that was never rendered. Logged rather than repaired --
        # there is no way to add a screen to a prompt after the fact, and the
        # placement itself reports what it found.
        log_event(
            conn,
            "generation.gameplay_key_undirected",
            content_item_id=item["id"],
            reason="shows_gameplay is true but the scene prompt describes no key",
        )
    elif (
        # `not _directs_key` IS LOAD-BEARING AND WAS MISSING (fixed 2026-09-24).
        #
        # Without it this branch asked only "is there a device in shot", which
        # is true of every correct brief too -- the elif chain reaches here
        # whenever branches 1 and 2 have both declined, and a brief with the
        # flag set AND the key described declines both. So the refusal fired on
        # PERFECT briefs: clickbid had all six of its planned items killed at
        # brief time and word-match seven, each parked `undirected` and never
        # re-claimed. ginrummysuper escaped only because nothing re-briefed it
        # between the deploy and the discovery.
        #
        # Found by re-running the art director for a parked item and reading
        # what it actually produced: `shows_gameplay=True`, `directs_key=True`,
        # every shot "a flat, evenly lit magenta field with nothing on it", and
        # one shot correctly declaring "No phone, tablet or screen anywhere in
        # this shot". The brief was right and the gate was wrong.
        not _directs_key
        and _asset_has_captures(getattr(direction, "asset_slug", None))
        and any(gameplay.prompt_shows_a_device(t) for t in _scene_texts)
    ):
        # THE THIRD CASE, and the one that actually reached feeds (2026-09-23).
        #
        # The two branches above reconcile a flag against a key. Neither asks
        # what happens when the brief describes A DEVICE AND NO KEY AT ALL --
        # there is nothing to reconcile, so it passed silently and whatever the
        # model drew on that screen was published.
        #
        # Operator, 2026-09-23: "clickbid posts keep coming with blank screen,
        # videos/reels/stories as well". Reading the queue found the same shape
        # on word-match: item 86 published to both channels with "a deep
        # charcoal game interface with one row of five large cream tiles" (an
        # invented UI), item 85 queued with tiles "spelling STORM", and item 82
        # queued with "an even flat pale field with nothing on it" -- a blank
        # phone, which is the complaint itself.
        #
        # REFUSED, NOT REPAIRED, because there is no repair: a screen cannot be
        # added to a prompt after the fact, and the render has not happened yet.
        # The economics are why this is the right place for it -- a brief is one
        # Opus call and a video is three to six Kling clips at ~$0.33 each, so
        # catching it here costs a re-brief and catching it later costs the
        # footage. `DirectionInputMissing` is handled PER ITEM: the item is
        # recorded undirected, the tick survives, and a later tick re-briefs it
        # with a fresh art-direction roll. No render credits are spent.
        #
        # Only for an asset that HAS captures. An asset with nothing to place
        # has no key to direct, and refusing its briefs would stall it entirely.
        raise DirectionInputMissing(
            f"item {item['id']} puts a device in shot and directs no chroma "
            f"key, so nothing can be placed on its screen and whatever the "
            f"model draws there would publish. This asset has real captures; "
            f"the brief must describe the screen as a flat magenta field. "
            f"Refused before rendering -- a re-brief costs one call, the "
            f"footage costs credits."
        )

    return ItemBrief(
        shows_gameplay=_wants_gameplay,
        occasion_brief=brief.occasion_brief,
        scene_prompt=brief.scene_prompt,
        platform=direction.platform,
        job_type=job_type,
        kind=item["kind"],
        clip_prompts=tuple(brief.clip_prompts) or None,
        # Burned by `assembly` over the cut, windowed evenly across its
        # duration (no voiceover exists to align to yet). Threaded from the
        # SAME PostBrief the script gate stores, so the words the operator
        # approves are the words that get burned.
        caption_lines=tuple(brief.caption_lines),
        # The calendar's copy attributes, for the copywriter's prompt. From
        # `direction` (the `content_attributes` row), never re-decided here.
        hook_type=direction.hook_type,
        cta_type=direction.cta_type,
        length_bucket=direction.length_bucket,
        story_type=direction.story_type,
        # D-68 REVERTED 2026-09-13, operator directed, on production evidence.
        # D-68 had the image model draw the headline/CTA into the frame (one A/B
        # sample preferred its look). In production that failed `text_fidelity`
        # about a dozen times running -- the model could not render the hook
        # sentence -- so no image reached the feed for days. Compositing lays the
        # text on with Pillow (100% legible, `text_fidelity` does not run), and
        # `generation/compositing.py::_scrim_behind` fixes the contrast defect
        # (white-on-near-white) that made the original A/B reject compositing.
        # So text is composited for every still now; the logo always was.
        # THE FOUR OVERLAY ARCHETYPES, rotating A/B/C/D per item, and the
        # guard that decides whether this one's lettering is drawn by the image
        # model or composited afterwards.
        #
        # A and C are composited: their direction shapes the SCENE (a built
        # negative-space zone, or an inset with a margin band) so the type has
        # somewhere to live, and `_scrim_behind` now measures that region and
        # skips its panel when the picture already carries the contrast.
        #
        # B and D need the model to draw the lettering, which is the flag D-68
        # reverted on 2026-09-13. `may_model_render` is why that is not simply
        # being undone: it attempts lettering only for short, plain strings --
        # the failure then was a SENTENCE -- and falls back to composited
        # otherwise. A fallback, never a refusal.
        # What the ARCHETYPE wants. The length guard cannot run here -- the
        # copy has not been written yet at brief-construction time -- so it is
        # applied at the `generate()` call below, where `copy_set` exists.
        text_in_image=(
            text_overlays.archetype_for(item["id"]).id
            in text_overlays.MODEL_RENDERED_ARCHETYPES
        ),
        text_treatment=text_overlays.treatment_for(
            item["id"], direction.layout_tactic
        ),
        # Mechanical values go LAST so they win over the Art Director's choice.
        #
        # A video cut has to be 9:16 to survive the spec gate. A STORY has to be
        # 9:16 too, and a feed still 4:5, and neither is art direction: it is
        # what the placement is. The Art Director happened to return 9:16 for
        # the first story generated -- it had `format: story_image` in its
        # prompt and inferred correctly -- and inferring correctly is not the
        # same as being constrained. `PLATFORM_FORMATS` already records the
        # aspect per format, so it is used rather than hoped for.
        params={
            "aspect_ratio": brief.aspect_ratio,
            **_format_params(direction.platform, direction.format),
            **LANE_PARAMS.get(item["kind"], {}),
        },
    )


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

PIPELINES[PIPELINE_TYPE] = [STAGE_NAME]
STAGE_REGISTRY[STAGE_NAME] = functools.partial(
    run_generation_stage, brief_for=art_directed_brief
)
