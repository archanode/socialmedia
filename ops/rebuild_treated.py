"""
Rebuild the approved ClickBid posts THROUGH the pipeline, keeping their pairings.

    .venv\\Scripts\\python.exe -m ops.rebuild_treated [--apply] [--limit N]

WHY THESE POSTS HAVE TO BE REBUILT AT ALL. The twenty-four treatments the
operator approved on 2026-09-24 were written straight into `content_variants`
by a batch script, because the lane that builds them did not exist yet. Every
one of them therefore has:

  * `generation_job_id IS NULL` -- and D-50 (`ops/submit.py`) REFUSES to publish
    a variant with no `generation_jobs` lineage, since that row is the only
    evidence the bytes came out of this pipeline. All twenty-four would have
    failed at the publish tick, one by one, starting 2026-09-28.
  * `qa_json = '{}'` -- no gate ever read them. That is how a 1080x798 still
    got approved by eye: the spec gate would have refused it for matching no
    accepted aspect, and was never asked.
  * a `caption_text` that is an ENGINEERING LABEL, not a caption. The script
    wrote `[Desire-based] "Turn play into pay" | hook 0-3.0s + WhatsApp Video
    ... | shows: ...`. Published as-is, that string is the post.
  * `tactic_id IS NULL`, because `create_test_item` takes no tactic. An item
    reaches its PLATFORM through item -> tactic -> strategy -> channel, so a
    null tactic means no platform -- and `load_direction` refuses, which is how
    this was found. Publishing itself resolves channels from the ASSET and so
    was never blocked by it, which is exactly why it stayed invisible: the post
    would have gone out, to both channels, with a caption written for neither.

THE PAIRINGS ARE PRESERVED, NOT REDRAWN. The sixteen cuts are a balanced design
-- each of four archetypes against each of four recordings, exactly once -- and
that balance is what makes a winner attributable to the archetype or the
recording rather than to an accident of sampling. The lane's own draw would
scatter them: some pairs twice, others never. So each item's approved pairing is
recovered from its variant LABEL (`desire-rec1`, `still-cash_out`) and forced.

WHAT THIS COSTS. One copywriter call per item -- the captions have to be real --
and no generation spend at all: the hooks are cached and the bodies and
screenshots are files. `check_spend_cap` still runs per item, as it must.

THE OLD VARIANT IS DESELECTED, NEVER DELETED. It carries the label the operator
reviewed against, and a row nobody can find is worse than a row nobody uses.

DRY RUN BY DEFAULT. Pass --apply to write.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

from config.story_types import default_for_kind
from db.client import get_conn, log_event
from generation import brand_kit as brand_kit_module
from generation import treatment
from generation.copy import generate_copy
from orchestrator import state_machine
from orchestrator.stages import generation_stage

ASSET_SLUG = "clickbid"


def _plan_from_label(label: str, asset_slug: str):
    """
    The materials a label names, or None when it names none that still exist.

    LABELS, because they are what the operator's review was recorded against.
    `still-cash_out` and `desire-rec1` are not decoration -- they are the only
    surviving statement of which treatment a human said yes to.
    """
    catalogue = treatment.catalogue_for(asset_slug)
    if catalogue is None:
        return None

    if label.startswith("still-"):
        key = label[len("still-"):]
        for still in catalogue.stills:
            if still.key == key:
                shot = catalogue.shots_dir / still.shot
                if not shot.is_file():
                    return None
                return treatment.ComposedStill(still=still, shot=shot)
        return None

    # `<hook_key>-rec<N>`, N being 1-based into the asset record's own ordered
    # `gameplay.video` list -- the order the batch script iterated.
    if "-rec" not in label:
        return None
    hook_key, _, index = label.rpartition("-rec")
    hook = next((h for h in catalogue.hooks if h.key == hook_key), None)
    if hook is None or not index.isdigit():
        return None

    from generation import gameplay

    config = gameplay.gameplay_config(asset_slug)
    segments = tuple(config.video_segments) if config else ()
    position = int(index) - 1
    if not 0 <= position < len(segments):
        return None
    segment = segments[position]
    recording = config.directory / "video" / segment.file
    if not recording.is_file():
        return None
    return treatment.HookedCut(hook=hook, segment=segment, recording=recording)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--draw",
        action="store_true",
        help=(
            "for an item whose label names no treatment, DRAW one from the "
            "item id instead of skipping it. For posts the old "
            "phone-composite lane left `gate_failed` before this asset was "
            "treated: they hold a slot and have no publishable variant, and "
            "there is no approved pairing to preserve because nobody ever "
            "approved one."
        ),
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--items",
        help=(
            "comma-separated content_item ids to rebuild regardless of "
            "whether their selected variant already has lineage. For a "
            "rebuild that produced a variant the gates then refused -- the "
            "item has a job row now, so the default query would skip it."
        ),
    )
    args = parser.parse_args(argv)
    forced = [
        int(v) for v in (args.items or "").replace(",", " ").split() if v
    ]

    with get_conn() as conn:
        asset_id = conn.execute(
            "SELECT id FROM assets WHERE slug = %s", (ASSET_SLUG,)
        ).fetchone()[0]
        rows = conn.execute(
            """
            SELECT i.id, i.uuid, i.kind, v.id, v.label, i.planned_for::date,
                   i.tactic_id
              FROM content_items i
              -- LEFT, because an item with NO selected variant is the clearest
              -- case there is of one that needs rebuilding: it holds a calendar
              -- slot and has nothing to publish in it. An inner join skipped
              -- exactly the items most in need.
              LEFT JOIN content_variants v
                ON v.content_item_id = i.id AND v.is_selected
             WHERE i.asset_id = %s
               AND i.planned_for >= now()
               AND (v.id IS NULL
                    OR v.generation_job_id IS NULL
                    OR i.id = ANY(%s))
             ORDER BY i.planned_for, i.id
            """,
            (asset_id, forced),
        ).fetchall()

        # -- The missing tactic --------------------------------------------
        #
        # ALTERNATED ACROSS THE CHANNELS, which is what the scheduling script
        # did when it laid these out (`channel = channels[index % len]`) and
        # then failed to persist, because `content_items` has no channel column
        # -- the tactic IS the record of it. Alternating in the same
        # (planned_for, id) order reproduces the schedule that was approved
        # rather than inventing a new distribution.
        #
        # The COPYWRITER tactic specifically: `_calendar_tactic_id` files every
        # content item against the channel's copywriter tactic and refuses to
        # fall back, because filing a post against a specialist who never wrote
        # a line of it is the thing that rule exists to prevent.
        tactics = {
            channel_id: tactic_id
            for tactic_id, channel_id in conn.execute(
                """
                SELECT DISTINCT ON (s.channel_id) t.id, s.channel_id
                  FROM tactics t JOIN strategies s ON s.id = t.strategy_id
                 WHERE s.asset_id = %s AND t.owner_agent = 'copywriter'
                   AND s.channel_id IS NOT NULL
                 ORDER BY s.channel_id, t.id DESC
                """,
                (asset_id,),
            )
        }
        channels = sorted(tactics)
        untactic = [r for r in rows if r[6] is None]
        if untactic and channels:
            print(
                f"{len(untactic)} item(s) have no tactic, so no channel and no "
                f"platform. Assigning the copywriter tactic, alternating across "
                f"{len(channels)} channel(s): {tactics}\n"
            )
            if args.apply:
                for position, row in enumerate(untactic):
                    conn.execute(
                        "UPDATE content_items SET tactic_id = %s WHERE id = %s",
                        (tactics[channels[position % len(channels)]], row[0]),
                    )
                conn.commit()
                rows = conn.execute(
                    """
                    SELECT i.id, i.uuid, i.kind, v.id, v.label,
                           i.planned_for::date, i.tactic_id
                      FROM content_items i
                      LEFT JOIN content_variants v
                        ON v.content_item_id = i.id AND v.is_selected
                     WHERE i.asset_id = %s
                       AND i.planned_for >= now()
                       AND (v.id IS NULL
                            OR v.generation_job_id IS NULL
                            OR i.id = ANY(%s))
                     ORDER BY i.planned_for, i.id
                    """,
                    (asset_id, forced),
                ).fetchall()

        print(f"{len(rows)} scheduled post(s) with no pipeline lineage\n")
        work = []
        for item_id, uuid, kind, variant_id, label, when, _tactic in rows:
            plan = _plan_from_label(label or "", ASSET_SLUG)
            if plan is None and args.draw:
                # THE DETERMINISTIC DRAW, which is what a NEW post gets. Safe
                # here for the same reason it is safe there: the same item id
                # always resolves to the same materials, so this is repeatable
                # rather than a fresh roll each run.
                try:
                    plan = treatment.plan_for(item_id, ASSET_SLUG, kind)
                except treatment.NoTreatmentMaterial:
                    plan = None
            mark = "OK " if plan is not None else "NO MATERIAL"
            print(f"  {mark:12} item {item_id:>4} {kind:5} {when}  {label}")
            if plan is not None:
                work.append((item_id, uuid, kind, variant_id, label, plan))

        orphans = len(rows) - len(work)
        if orphans:
            print(
                f"\n{orphans} item(s) name a treatment whose material is gone. "
                f"They are LEFT ALONE rather than rebuilt with a substitute -- "
                f"a post the operator approved is a specific post, and quietly "
                f"swapping its picture is not a rebuild."
            )
        if args.limit:
            work = work[: args.limit]
        if not args.apply:
            print(f"\nDRY RUN -- would rebuild {len(work)}. Re-run with --apply.")
            return 0

        # A STAGE TO HANG DEAD LETTERS OFF, not a pipeline run to compete with.
        # The orchestrator service is usually up, and `create_run` refuses a
        # second active run for an asset -- correctly, since two ticks claiming
        # the same items is the race the state machine exists to prevent. This
        # writes into the live run's generation stage when there is one, which
        # is also where an operator would look for what happened.
        try:
            run_id = state_machine.create_run(
                conn,
                asset_id,
                generation_stage.PIPELINE_TYPE,
                [generation_stage.STAGE_NAME],
            )
            stage_id = state_machine.load_stages(conn, run_id)[0]["id"]
        except state_machine.ActiveRunExists:
            conn.rollback()
            stage_id = conn.execute(
                """
                SELECT ps.id FROM pipeline_stages ps
                  JOIN pipeline_runs pr ON pr.id = ps.run_id
                 WHERE pr.asset_id = %s AND ps.stage_name = %s
                 ORDER BY ps.id DESC LIMIT 1
                """,
                (asset_id, generation_stage.STAGE_NAME),
            ).fetchone()[0]
            print(f"an orchestrator run is active; using stage {stage_id}\n")
        kit = brand_kit_module.load_brand_kit(ASSET_SLUG)
        conn.commit()

        rebuilt, failed = [], []
        for item_id, uuid, kind, variant_id, label, plan in work:
            # -- The missing attributes -------------------------------------
            #
            # REQ-021's row, derived from the TREATMENT rather than invented
            # per item -- see `generation/treatment.py`. `load_direction`
            # refuses an item without one ("refusing to invent what it is
            # about") and it is right to: these columns are what the learning
            # loop later reads to answer which hook type worked, so a guess
            # here becomes a measurement later.
            conn.execute(
                "INSERT INTO content_attributes (content_item_id, format, "
                " topic_cluster, hook_type, cta_type, length_bucket, time_block, "
                " story_type) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (content_item_id) DO NOTHING",
                (
                    item_id,
                    *[
                        plan.attributes()[k]
                        for k in (
                            "format",
                            "topic_cluster",
                            "hook_type",
                            "cta_type",
                            "length_bucket",
                        )
                    ],
                    # EVENING, because that is when these are scheduled: every
                    # one of the twenty-four sits at 17:00 UTC. Reading it off
                    # the slot rather than picking one keeps the attribute
                    # describing the post that actually goes out.
                    "weekday_evening",
                    # The treatment names no story type, so it is not recorded.
                    default_for_kind(kind),
                ),
            )
            conn.commit()

            outcome = {"undirected": [], "gate_failed": [], "unresumable": []}
            generation_stage._build_treated_item(
                conn,
                stage_id,
                {"id": item_id, "uuid": uuid, "kind": kind},
                outcome,
                asset_slug=ASSET_SLUG,
                kit=kit,
                stored=None,
                write_copy=generate_copy,
                classifier=None,
                sandbox_personas=(),
                sandbox_classifier=None,
                work_dir=None,
                plan=plan,
            )
            made = outcome.get("treated") or []
            selected = bool(made) and bool(
                conn.execute(
                    "SELECT is_selected FROM content_variants WHERE id = %s",
                    (made[0],),
                ).fetchone()[0]
            )
            if selected:
                # DESELECTED ONLY AFTER a replacement exists AND THE GATES
                # SELECTED IT. The first version keyed on "a variant was made",
                # which is not the same thing: item 155's rebuild produced a
                # variant the spec gate then refused, and deselecting the old
                # one left the item with NO selected variant at all -- worse
                # than where it started, since downstream that reads as
                # "generation never finished" rather than "this needs a fix".
                if variant_id is not None:
                    conn.execute(
                        "UPDATE content_variants SET is_selected = FALSE "
                        "WHERE id = %s",
                        (variant_id,),
                    )
                conn.commit()
                rebuilt.append((item_id, made[0]))
                print(f"  item {item_id}: variant {made[0]} ({label})")
            else:
                # COMMITTED, NOT ROLLED BACK, when a variant exists: the row
                # and its qa_json are the evidence of WHY it failed, and
                # throwing them away would leave the next person re-running the
                # build to find out. Rolled back only when nothing was made.
                why = (
                    outcome["undirected"]
                    or outcome["gate_failed"]
                    or outcome["unresumable"]
                    or [{"content_item_id": item_id, "why": "gates refused it"}]
                )
                if made:
                    conn.commit()
                else:
                    conn.rollback()
                failed.append((item_id, label, why))
                print(f"  item {item_id}: FAILED ({label}) -- {why}")

        if rebuilt:
            log_event(
                conn,
                "treatment.rebuilt_through_pipeline",
                asset_id=asset_id,
                items=[i for i, _ in rebuilt],
                author="maintainer",
                why=(
                    "the approved test-campaign posts were written by a script "
                    "and had no generation_jobs lineage, so D-50 would have "
                    "refused all of them at publish"
                ),
            )
            conn.commit()

        print(f"\nrebuilt {len(rebuilt)}, failed {len(failed)}")
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
