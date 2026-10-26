"""
Count folded history at the brand level, once. Migration 037's backfill.

WHY THIS EXISTS. Before 037 every belief was a portfolio belief: the fold wrote
`posteriors` rows with `scope='global'` only, so Word Match rendered Gin Rummy
Super's hook names and chess would have learned from card games at full weight.
037 gave `posteriors` a brand key and the fold now writes both levels. This
script writes the brand rows for the history the portfolio rows already hold,
so that from the first per-brand fold on, every brand row is its own posts and
the portfolio row is their sum.

HOW, and why it can be trusted.

  * The history is re-counted the way it was FIRST counted
    (`learning.scoring.plan_asset_backfill`): grouped by the run that folded it,
    pooled whole, with the same veto and the same winsorization, and only then
    split by brand. So the success flags are the ones the portfolio rows
    already contain.
  * Whether that worked is MEASURED, never assumed. The brand rows are written
    inside one transaction, `learning.posteriors.audit_hierarchy` compares every
    portfolio row with the sum of its brands, and ANY discrepancy rolls the
    whole thing back. A dry run is the same transaction, always rolled back --
    it shows exactly what would be written and whether it would audit clean.
  * On a clean audit, `--apply` also marks the ledger rows as counted at the
    brand level (`posterior_folds.asset_folded_at`) and writes each brand's
    first playbook entries through `refresh_brand_playbook` -- the path every
    later learning run uses -- all in the same transaction.
  * A one-way door. `backfill_asset_level` refuses once any brand row exists,
    and the fold refuses (`AssetBackfillPending`) until this has run, so the two
    cannot interleave.

This file holds no SQL on `posteriors` or `playbook` (Rules W/R/D in
`tests/test_playbook_writer.py`): every read and write of a belief goes through
`learning/posteriors.py` and `learning/playbook.py`.

WHEN TO RUN IT. In the operator window that ships 037: learning trigger OFF
(`learning_trigger_enabled: false`), `ops/backup.py`, `python -m db.migrate`,
this with no flag, read it, then `--apply`, then the trigger back on. `--apply`
refuses while the trigger is on or a learning run is in flight.

Dry run by default. `--apply` is the only thing that writes.
"""

from __future__ import annotations

import argparse
import dataclasses
from typing import Any

import psycopg

from config import settings
from db.client import get_conn, log_event
from learning.posteriors import (
    HierarchyDiscrepancy,
    audit_hierarchy,
    backfill_asset_level,
)
from learning.scoring import (
    AssetBackfillPlan,
    asset_backfill_pending,
    mark_asset_folded,
    plan_asset_backfill,
)
from orchestrator.stages.learning_stage import (
    refresh_brand_playbook,
    resolve_promotion_governance,
)


class BackfillPreflightRefused(Exception):
    """A pre-flight check failed; nothing was read into a transaction."""


@dataclasses.dataclass(frozen=True)
class BackfillReport:
    applied: bool
    plan: AssetBackfillPlan
    rows_written: int
    discrepancies: tuple[HierarchyDiscrepancy, ...]
    ledger_rows_marked: int
    brand_playbook: dict[str, Any]


def _preflight(conn: Any, *, apply: bool, trigger_enabled: bool | None) -> None:
    running = conn.execute(
        "SELECT count(*) FROM pipeline_runs "
        " WHERE pipeline_type = 'learning' AND status = 'running'"
    ).fetchone()[0]
    if running:
        raise BackfillPreflightRefused(
            f"{running} learning run(s) are in flight. Their fold would race "
            f"this transaction; wait for them or let the reaper finish them."
        )
    if apply:
        enabled = (
            settings.learning_trigger_enabled()
            if trigger_enabled is None
            else trigger_enabled
        )
        if enabled:
            raise BackfillPreflightRefused(
                "learning_trigger_enabled is true. Turn it off for the window "
                "(config/invariants.yaml), restart the service, then apply."
            )


def run_backfill(
    conn: Any, *, apply: bool, trigger_enabled: bool | None = None
) -> BackfillReport:
    """
    Plan, write, audit, then commit (apply, clean audit) or roll back.

    `trigger_enabled` overrides the invariants.yaml read, for tests only.
    """
    _preflight(conn, apply=apply, trigger_enabled=trigger_enabled)
    plan = plan_asset_backfill(conn)
    precision, support = resolve_promotion_governance("composite_score")

    written = 0
    marked = 0
    discrepancies: tuple[HierarchyDiscrepancy, ...] = ()
    brand_playbook: dict[str, Any] = {}
    committed = False
    with conn.transaction():
        written = backfill_asset_level(conn, plan.tallies)
        discrepancies = audit_hierarchy(conn)
        if not discrepancies:
            marked = mark_asset_folded(conn, plan.publication_ids)
            brand_playbook = refresh_brand_playbook(
                conn,
                asset_ids=sorted({asset_id for asset_id, _, _ in plan.tallies}),
                precision=precision,
                support=support,
            )
        if discrepancies or not apply:
            raise psycopg.Rollback()
        committed = True

    if committed:
        log_event(
            conn,
            "learning.asset_backfill_applied",
            rows_written=written,
            ledger_rows_marked=marked,
            folds_replayed=plan.folds_replayed,
            observations=plan.observations,
            brands=sorted({asset_id for asset_id, _, _ in plan.tallies}),
        )
    return BackfillReport(
        applied=committed,
        plan=plan,
        rows_written=written,
        discrepancies=discrepancies,
        ledger_rows_marked=marked,
        brand_playbook=brand_playbook,
    )


def _print_report(report: BackfillReport) -> None:
    plan = report.plan
    print(
        f"Ledger rows to count at brand level: {len(plan.publication_ids)} "
        f"(from {plan.folds_replayed} historic folds)"
    )
    print(
        f"Observations re-counted: {plan.observations}; vetoed "
        f"{len(plan.vetoed)}; missing attributes {len(plan.missing_attributes)}"
    )
    for asset_id in sorted({asset_id for asset_id, _, _ in plan.tallies}):
        rows = [
            (attribute, value, s, f)
            for (a, attribute, value), (s, f) in sorted(plan.tallies.items())
            if a == asset_id
        ]
        # Every post has exactly one `format`, so those rows sum to its posts.
        posts = sum(s + f for attribute, _, s, f in rows if attribute == "format")
        print(f"\n  asset {asset_id}: {posts} posts, {len(rows)} beliefs")
        for attribute, value, s, f in rows:
            print(f"    {attribute}={value}: {s} successes / {f} failures")
    print(f"\nBrand rows written in the transaction: {report.rows_written}")
    if report.discrepancies:
        print(
            f"\nAUDIT FAILED -- {len(report.discrepancies)} beliefs where the "
            f"brands do not add up to the portfolio. ROLLED BACK; nothing was "
            f"written."
        )
        for d in report.discrepancies:
            print(
                f"  {d.attribute}={d.value}: portfolio "
                f"{d.global_successes:g}/{d.global_failures:g}, brands "
                f"{d.asset_successes:g}/{d.asset_failures:g}"
            )
        return
    print("Audit: every portfolio belief equals the sum of its brands.")
    for asset_id, summary in sorted(report.brand_playbook.items()):
        if "refused" in summary:
            print(f"  asset {asset_id} playbook: REFUSED {summary['refused']}")
            continue
        print(
            f"  asset {asset_id} playbook: {summary['entries_written']} entries, "
            f"judgements {sorted(set(summary['judgements'].values()))}, "
            f"{len(summary['judgement_refusals'])} refused"
        )
    if report.applied:
        print(
            f"\nAPPLIED. {report.ledger_rows_marked} ledger rows marked; the "
            f"per-brand fold is now unblocked."
        )
    else:
        print("\nDRY RUN -- rolled back. Re-run with --apply to write.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Count folded history at the brand level, once (migration 037)."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="commit when the audit is clean. Without it, everything is rolled back.",
    )
    args = parser.parse_args()

    with get_conn() as conn:
        if not asset_backfill_pending(conn):
            print("Nothing pending: every folded publication is already counted per brand.")
            return 0
        try:
            report = run_backfill(conn, apply=args.apply)
        except BackfillPreflightRefused as refusal:
            print(f"REFUSING: {refusal}")
            return 2
        _print_report(report)
        if report.discrepancies:
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
