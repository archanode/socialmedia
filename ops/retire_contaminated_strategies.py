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

Dry run by default. `--apply` is the only thing that writes.
"""

from __future__ import annotations

import argparse

from db.client import get_conn, log_event

#: The four `strategies` rows the 2026-09-14 cascade wrote for word-match:
#: portfolio, asset, and one channel row each for Instagram and Facebook.
#: Named explicitly rather than selected by a predicate -- a query like
#: "every draft for this asset" would also sweep up whatever the NEXT run
#: writes if this script is ever re-run by mistake.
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

REVERT = (
    "UPDATE strategies SET status = 'draft' WHERE id IN (35,36,37,38) "
    "AND status = 'rolled_back'"
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="actually write. Without it this prints what it would do.",
    )
    args = parser.parse_args()

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, asset_id, level, status FROM strategies "
            " WHERE id = ANY(%s) ORDER BY id",
            (list(CONTAMINATED_STRATEGY_IDS),),
        ).fetchall()

        if len(rows) != len(CONTAMINATED_STRATEGY_IDS):
            found = sorted(r[0] for r in rows)
            print(
                f"REFUSING: expected {list(CONTAMINATED_STRATEGY_IDS)}, found "
                f"{found}. These ids are specific to one incident on one "
                f"database; a partial match means this is not that database."
            )
            return 2

        print("Rows as they stand:")
        for row in rows:
            print(f"  strategy {row[0]}  asset={row[1]}  {row[2]:<9} {row[3]}")

        already = [r[0] for r in rows if r[3] == "rolled_back"]
        if already == list(CONTAMINATED_STRATEGY_IDS):
            print("\nAll four are already rolled_back. Nothing to do.")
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
            (list(CONTAMINATED_STRATEGY_IDS),),
        )
        log_event(
            conn,
            "strategy.contaminated_drafts_retired",
            asset_id=int(rows[0][1]),
            strategy_ids=list(CONTAMINATED_STRATEGY_IDS),
            orphaned_tactic_ids=list(ORPHANED_TACTIC_IDS),
            orphaned_content_items=list(ORPHANED_ITEM_IDS),
            reason=REASON,
            revert=REVERT,
        )
        conn.commit()

        after = conn.execute(
            "SELECT id, status FROM strategies WHERE id = ANY(%s) ORDER BY id",
            (list(CONTAMINATED_STRATEGY_IDS),),
        ).fetchall()
        print("\nWritten:")
        for row in after:
            print(f"  strategy {row[0]} -> {row[1]}")
        print(f"\nRevert with:\n  {REVERT}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
