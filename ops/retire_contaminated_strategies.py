"""
Retire strategy drafts written before the cascade knew what the asset was.

WHY THIS EXISTS. On 2026-09-14 the strategy cascade produced a full set of
strategies and tactics for `word-match`, a WORD game, describing gin rummy.
Channel tactics instructed captions to "name the exact cards shown in the
image, using rank plus a bare suit symbol"; the designer's tactic cited
`config/assets/brand/ginrummysuper/brand.yaml` as the source of its palette and
contrast ratios. The cause was that `strategy/` read only two OPTIONAL operator
blocks from the asset record and nothing that said what the product IS, so a
model handed no subject wrote about the only product this system had ever had.
Fixed in 6a9cf95 (the identity region) and 2af2a21 (the read bound).

WHAT THIS DOES, and what it deliberately does not.

  * It sets the named `strategies` rows to `rolled_back`. That is the real
    gate: `strategy.cascade.activate_strategy` refuses any row whose status is
    not `draft`, so a rolled-back strategy is structurally unable to become
    active. REQ-023 -- retirement is a status transition, never a delete, and
    `ON DELETE RESTRICT` on this table exists to make an accidental delete
    loud rather than silent.

  * It does NOT touch the `tactics` rows. `tactics.status` has only ever held
    `'draft'` in this system and no retirement value exists for it; inventing
    one would be a migration, and it would guard nothing that the strategy
    status does not already guard -- a tactic is only reachable by generation
    through a calendar, and a calendar is only built from an ACTIVE strategy.

  * It does NOT touch the `content_items` those tactics already produced.
    Items 54-59 are all terminal `gate_failed` (they died on the separate
    voice-notes prompt defect fixed in 1de4d48) and have zero publications, so
    nothing contaminated has reached or can reach a platform. Deleting them
    would also mean deleting the `strategy.calendar_built` events that record
    designing that week, and a forensic record edited to make a re-run tidier
    is worth less than the week it buys back.

    The consequence, stated rather than hidden: `_week_already_planned` counts
    items regardless of status, so the week of 2026-09-21 reads as intact and
    will be REUSED rather than rebuilt. Word Match publishes nothing that week.
    It was already publishing nothing that week. Weeks from 2026-09-28 are
    unplanned and build fresh from the corrected cascade.

A SECOND BATCH, 2026-09-15, and why the ids are now an argument. Retiring
35-38 was not enough: `_incumbent_channel_vocabulary` read "the newest channel
row of ANY status", so the corrected re-run took the RETIRED rows as the
vocabulary it was told to carry forward verbatim, and `hand_puzzle` came
straight back into a word game through the continuity guard. The reader now
excludes `rolled_back`; strategies 41-42 (and their tactics 66-75), written by
that re-run, are retired the same way so the next run bootstraps clean.

Dry run by default. `--apply` is the only thing that writes.
"""

from __future__ import annotations

import argparse

from db.client import get_conn, log_event

#: The default batch: the four `strategies` rows the 2026-09-14 cascade wrote
#: for word-match -- portfolio, asset, and one channel row each for Instagram
#: and Facebook.
#:
#: Ids are named EXPLICITLY, never selected by a predicate. "Every draft for
#: this asset" would sweep up whatever the next run writes the moment anyone
#: re-runs this by mistake, and the whole point of the script is that the
#: operator can see exactly which rows it touches before it touches them.
CONTAMINATED_STRATEGY_IDS = (35, 36, 37, 38)

#: Carried into the event for the record, not acted on. See the module
#: docstring for why the tactics themselves are left alone.
ORPHANED_TACTIC_IDS = tuple(range(56, 66))
ORPHANED_ITEM_IDS = (54, 55, 56, 57, 58, 59)

REASON = (
    "Written 2026-09-14 by a cascade whose prompts carried no subject: "
    "strategy/ read only facebook_growth_directives and lane_mix from the "
    "asset record, so the CMO and the SMM were never told what Word Match is "
    "and produced gin rummy strategy for a word game. Fixed in 6a9cf95 and "
    "2af2a21; these rows predate the fix and must never activate."
)

def revert_sql(ids) -> str:
    """The exact statement that undoes this, printed and recorded in the event.

    Built from the ids actually written rather than hardcoded: a revert line
    naming a different batch than the one that ran is worse than none, because
    it will be trusted.
    """
    listed = ",".join(str(i) for i in sorted(ids))
    return (
        f"UPDATE strategies SET status = 'draft' WHERE id IN ({listed}) "
        f"AND status = 'rolled_back'"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="actually write. Without it this prints what it would do.",
    )
    parser.add_argument(
        "ids",
        nargs="*",
        type=int,
        help=(
            "strategy ids to retire. Defaults to the 2026-09-14 batch "
            f"{list(CONTAMINATED_STRATEGY_IDS)}."
        ),
    )
    args = parser.parse_args()
    target_ids = tuple(args.ids) if args.ids else CONTAMINATED_STRATEGY_IDS

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, asset_id, level, status FROM strategies "
            " WHERE id = ANY(%s) ORDER BY id",
            (list(target_ids),),
        ).fetchall()

        if len(rows) != len(target_ids):
            found = sorted(r[0] for r in rows)
            print(
                f"REFUSING: expected {list(target_ids)}, found "
                f"{found}. These ids are specific to one incident on one "
                f"database; a partial match means this is not that database."
            )
            return 2

        print("Rows as they stand:")
        for row in rows:
            print(f"  strategy {row[0]}  asset={row[1]}  {row[2]:<9} {row[3]}")

        already = [r[0] for r in rows if r[3] == "rolled_back"]
        if already == sorted(target_ids):
            print("\nAll of them are already rolled_back. Nothing to do.")
            return 0

        unexpected = [r for r in rows if r[3] not in ("draft", "rolled_back")]
        if unexpected:
            # An `active` row here would mean the contaminated strategy was
            # promoted at some point, which is a bigger problem than this
            # script solves and needs a human before anything is written.
            print(
                f"\nREFUSING: {[(r[0], r[3]) for r in unexpected]} are neither "
                f"draft nor already retired. A contaminated strategy that "
                f"reached another status has a history this script does not "
                f"know about."
            )
            return 2

        if not args.apply:
            print("\nDRY RUN. Re-run with --apply to write.")
            return 0

        conn.execute(
            "UPDATE strategies SET status = 'rolled_back' "
            " WHERE id = ANY(%s) AND status = 'draft'",
            (list(target_ids),),
        )
        log_event(
            conn,
            "strategy.contaminated_drafts_retired",
            asset_id=int(rows[0][1]),
            strategy_ids=list(target_ids),
            orphaned_tactic_ids=(
                list(ORPHANED_TACTIC_IDS)
                if tuple(sorted(target_ids)) == CONTAMINATED_STRATEGY_IDS
                else []
            ),
            orphaned_content_items=(
                list(ORPHANED_ITEM_IDS)
                if tuple(sorted(target_ids)) == CONTAMINATED_STRATEGY_IDS
                else []
            ),
            reason=REASON,
            revert=revert_sql(target_ids),
        )
        conn.commit()

        after = conn.execute(
            "SELECT id, status FROM strategies WHERE id = ANY(%s) ORDER BY id",
            (list(target_ids),),
        ).fetchall()
        print("\nWritten:")
        for row in after:
            print(f"  strategy {row[0]} -> {row[1]}")
        print(f"\nRevert with:\n  {revert_sql(target_ids)}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
