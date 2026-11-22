"""
Re-score history from each post's OWN numbers. Operator decision, 2026-11-22.

WHY. From D-72 (2026-09-12) until 407e837 the metrics collector read Zernio's
per-ACCOUNT daily row for a post's publish date. On a day with more than one
post that row is the SUM, so every post of the day was credited the whole day
(GRS IG 2026-11-14: three posts recorded reach 57; their own reach was 15, 26
and 19). Measured on 2026-11-22: 338 of the 412 scored posts, and 30,096
readings, came from such shared days. Every belief folded from them inherits
the error, and `update_posterior` only ever adds, so folding clean scores on
top cannot fix it.

THREE STEPS, each dry by default, each re-runnable:

  --fetch       read every published FB/IG post's own numbers from Zernio's
                per-post endpoint (NO day-total fallback) and write them as a
                fresh reading, collected now. Never backdated. A post the
                endpoint cannot answer gets nothing -- no reading is invented.
  --quarantine  move every reading from a shared day (postCount > 1) into
                metrics_timeseries_quarantine (migration 040). Moved, not
                deleted (REQ-016); every reader stops seeing them at once.
  --rescore     ONE transaction: clear post_scores (Growth & Analytics, with
                the old rows logged), clear the fold ledger, reset every belief
                to its prior, re-score every matured post (REQ-004 unchanged:
                `score_publication` still refuses an immature one), refold in
                the ORIGINAL run groups (same pooling, same winsorization), audit
                portfolio == sum of brands, rewrite and re-judge every playbook
                entry. Any audit discrepancy rolls the whole thing back.

KNOWN BIAS, accepted and recorded: where a post's only clean reading is today's
fresh one, the scorer reads it at the post's current age, not at maturity
(`learning/scoring.py` "earliest reading after the cutoff"). FB/IG reach
plateaus within days, so older posts are favoured slightly, not inverted.

Usage:
  python -m ops.rescore_history --fetch [--apply]
  python -m ops.rescore_history --quarantine [--apply]
  python -m ops.rescore_history --rescore [--apply]
"""

from __future__ import annotations

import argparse
import datetime as dt
from collections import defaultdict
from typing import Any

import psycopg

from agents.roster import GROWTH_AGENT_ROLE
from db.client import get_conn, log_event

#: Readings this new and without a `postCount` sibling are already per-post
#: (the 2026-11-22 15:20 UTC collector cycle) -- fetching again adds nothing.
FRESH_PER_POST_HOURS = 12

QUARANTINE_REASON = (
    "shared-day total: Zernio daily-metrics row with postCount > 1, credited to "
    "every post of that day (D-72 per-day read, replaced by per-post 407e837)"
)


class RescorePreflightRefused(Exception):
    """A learning run is in flight; its fold would race the rescore."""


# --------------------------------------------------------------------- fetch


def _fetch_targets(conn: Any) -> list[tuple[int, str, str, str]]:
    """(publication_id, platform, platform_post_id, credential_ref) to read."""
    rows = conn.execute(
        """
        SELECT p.id, c.platform, p.platform_post_id, acc.credential_ref
          FROM publications p
          JOIN channels c ON c.id = p.channel_id
          JOIN accounts acc ON acc.channel_id = c.id AND acc.status = 'active'
         WHERE p.status = 'published'
           AND p.platform_post_id IS NOT NULL
           AND c.platform IN ('facebook', 'instagram')
           AND acc.credential_ref IS NOT NULL
           AND NOT EXISTS (
               SELECT 1 FROM metrics_timeseries m
                WHERE m.publication_id = p.id
                  AND m.collected_at > now() - make_interval(hours => %s)
                  AND NOT EXISTS (
                      SELECT 1 FROM metrics_timeseries pc
                       WHERE pc.publication_id = m.publication_id
                         AND pc.collected_at = m.collected_at
                         AND pc.metric_name LIKE '%%.postCount'))
         ORDER BY p.id
        """,
        (FRESH_PER_POST_HOURS,),
    ).fetchall()
    return [(int(r[0]), str(r[1]), str(r[2]), str(r[3]).strip()) for r in rows]


def fetch_per_post(conn: Any, *, apply: bool, client_factory: Any = None) -> dict[str, Any]:
    from connectors.zernio_client import RateLimited, ZernioPublisher
    from metrics.collector import _observations

    make = client_factory or (lambda account, platform: ZernioPublisher(account_id=account, platform=platform))
    clients: dict[tuple[str, str], Any] = {}
    now = dt.datetime.now(dt.timezone.utc)
    rows: list[tuple[int, str, float, dt.datetime]] = []
    answered: list[int] = []
    unanswered: list[int] = []
    stopped = None
    targets = _fetch_targets(conn)
    for publication_id, platform, post_id, account in targets:
        client = clients.setdefault((account, platform), make(account, platform))
        try:
            result = client._per_post_metrics(post_id)
        except RateLimited as exc:
            stopped = f"rate limited after {len(answered) + len(unanswered)} posts: {exc}"
            break
        if result is None:
            unanswered.append(publication_id)
            continue
        numeric, _skipped = _observations(result.payload)
        if not numeric:
            unanswered.append(publication_id)
            continue
        for name, value in numeric.items():
            rows.append((publication_id, f"{platform}.{name}", value, now))
        answered.append(publication_id)
    if apply and rows:
        conn.cursor().executemany(
            "INSERT INTO metrics_timeseries (publication_id, metric_name, value, collected_at) "
            "VALUES (%s, %s, %s, %s)",
            rows,
        )
        log_event(
            conn, "learning.rescore_fetch", answered=len(answered),
            unanswered=unanswered, rows=len(rows), stopped=stopped,
        )
    return {"targets": len(targets), "answered": len(answered),
            "unanswered": len(unanswered), "rows": len(rows), "stopped": stopped,
            "applied": bool(apply and rows)}


# ---------------------------------------------------------------- quarantine

def quarantine_shared_days(conn: Any, *, apply: bool) -> dict[str, Any]:
    with conn.transaction():
        moved = conn.execute(
            "WITH shared AS ("
            "  SELECT DISTINCT pc.publication_id, pc.collected_at FROM metrics_timeseries pc"
            "   WHERE pc.metric_name LIKE '%%.postCount' AND pc.value > 1), "
            "gone AS (DELETE FROM metrics_timeseries m USING shared s "
            "  WHERE m.publication_id = s.publication_id AND m.collected_at = s.collected_at "
            "  RETURNING m.id, m.publication_id, m.metric_name, m.value, m.collected_at) "
            "INSERT INTO metrics_timeseries_quarantine "
            "(id, publication_id, metric_name, value, collected_at, reason) "
            "SELECT id, publication_id, metric_name, value, collected_at, %s FROM gone "
            "RETURNING publication_id",
            (QUARANTINE_REASON,),
        ).fetchall()
        report = {"rows": len(moved), "publications": len({r[0] for r in moved}),
                  "applied": apply}
        if not apply:
            raise psycopg.Rollback()
        log_event(conn, "learning.rescore_quarantine", rows=report["rows"],
                  publications=report["publications"], reason=QUARANTINE_REASON)
    return report


# ------------------------------------------------------------------- rescore


def _preflight(conn: Any) -> None:
    running = conn.execute(
        "SELECT count(*) FROM pipeline_runs WHERE pipeline_type = 'learning' AND status = 'running'"
    ).fetchone()[0]
    if running:
        raise RescorePreflightRefused(f"{running} learning run(s) in flight; wait for them.")


def rescore(conn: Any, *, apply: bool, now: dt.datetime | None = None) -> dict[str, Any]:
    from learning.evidence import EvidencePrecisionNotSet, evidence_verdict, own_evidence
    from learning.playbook import (
        EVIDENCE_SOURCE_OWN,
        PlaybookJudgementRefused,
        judge_playbook_entry,
        write_playbook_entry,
    )
    from learning.posteriors import (
        audit_hierarchy,
        credible_interval,
        global_belief_keys,
        read_posterior,
        reset_posteriors_for_rescore,
    )
    from learning.scorecards import clear_post_scores_for_rescore
    from learning.scoring import (
        WINSORIZE_FRACTION,
        clear_fold_ledger_for_rescore,
        fold_scored_publications,
        score_newly_matured,
    )
    from config.settings import InvariantNotSet
    from orchestrator.stages.learning_stage import (
        TRACER_CREDIBLE_LEVEL,
        _belief_hypothesis,
        refresh_brand_playbook,
        resolve_promotion_governance,
    )

    _preflight(conn)
    moment = now or dt.datetime.now(dt.timezone.utc)
    report: dict[str, Any] = {"applied": False}
    with conn.transaction():
        old_ids = [int(r[0]) for r in conn.execute("SELECT publication_id FROM post_scores").fetchall()]
        old_scores = dict(conn.execute(
            "SELECT publication_id, composite_score FROM post_scores").fetchall())
        cleared = clear_post_scores_for_rescore(
            conn, scored_by=GROWTH_AGENT_ROLE, publication_ids=old_ids,
            reason="operator 2026-11-22: rescore from per-post numbers; shared-day totals quarantined (migration 040)",
        )
        ledger = clear_fold_ledger_for_rescore(conn)
        reset = reset_posteriors_for_rescore(conn)

        scoring = score_newly_matured(conn, now=moment)
        new_ids = [s.publication_id for s in scoring.scored]

        # Refold in the original run groups, oldest run first; posts scored for
        # the first time now (they had no clean reading before) fold last.
        groups: dict[Any, list[int]] = defaultdict(list)
        for pid in new_ids:
            groups[ledger.get(pid, "new")].append(pid)
        order = sorted((k for k in groups if k != "new"), key=lambda k: (k is None, k or 0))
        if "new" in groups:
            order.append("new")
        folded = 0
        for key in order:
            result = fold_scored_publications(
                conn, sorted(groups[key]), winsorize_fraction=WINSORIZE_FRACTION,
                run_id=key if isinstance(key, int) else None,
            )
            folded += len(groups[key]) - len(result.already_folded)

        discrepancies = audit_hierarchy(conn)
        precision, support = resolve_promotion_governance("composite_score")
        judged: dict[str, str] = {}
        refusals = 0
        if not discrepancies:
            for attribute, value in global_belief_keys(conn):
                record = read_posterior(conn, scope="global", attribute=attribute, value=value)
                if record is None:
                    continue
                low, high = credible_interval(record.alpha, record.beta, level=TRACER_CREDIBLE_LEVEL)
                text = _belief_hypothesis(attribute, value)
                write_playbook_entry(
                    conn, scope="global", hypothesis=text, posterior_prob=record.mean,
                    ci_low=low, ci_high=high, n_obs=record.n_obs,
                    evidence_source=EVIDENCE_SOURCE_OWN, status="hypothesis",
                )
                try:
                    verdict = evidence_verdict(own_evidence(record), kpi="composite_score", precision=precision)
                    judged[text] = judge_playbook_entry(
                        conn, scope="global", hypothesis=text, verdict=verdict,
                        support_threshold=support,
                    )
                except (EvidencePrecisionNotSet, InvariantNotSet, PlaybookJudgementRefused):
                    refusals += 1
            assets = [int(r[0]) for r in conn.execute(
                "SELECT id FROM assets WHERE status = 'active' ORDER BY id").fetchall()]
            brand = refresh_brand_playbook(conn, asset_ids=assets, precision=precision, support=support)
        else:
            brand = {}

        new_scores = dict(conn.execute(
            "SELECT publication_id, composite_score FROM post_scores").fetchall())
        moved = [abs((new_scores[p] or 0) - (old_scores[p] or 0))
                 for p in new_scores if p in old_scores
                 and new_scores[p] is not None and old_scores[p] is not None]
        report.update(
            cleared=cleared, ledger_rows=len(ledger), beliefs_reset=reset,
            rescored=len(new_ids), deferred=len(scoring.deferred),
            excluded=len(scoring.excluded), newly_scored=len(set(new_ids) - set(old_scores)),
            lost=sorted(set(old_scores) - set(new_ids)), folded=folded,
            fold_groups=len(order), discrepancies=len(discrepancies),
            global_judgements=sorted(set(judged.values())), judgement_refusals=refusals,
            brands=sorted(brand), mean_abs_score_change=(sum(moved) / len(moved)) if moved else None,
            big_moves=sum(1 for m in moved if m >= 0.25),
        )
        if discrepancies or not apply:
            raise psycopg.Rollback()
        log_event(conn, "learning.rescore_applied", **{k: v for k, v in report.items() if k != "applied"})
        report["applied"] = True
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.rescore_history", description=__doc__.split("\n\n")[0])
    step = parser.add_mutually_exclusive_group(required=True)
    step.add_argument("--fetch", action="store_true")
    step.add_argument("--quarantine", action="store_true")
    step.add_argument("--rescore", action="store_true")
    parser.add_argument("--apply", action="store_true", help="write; without it everything is dry")
    args = parser.parse_args(argv)
    with get_conn() as conn:
        if args.fetch:
            report = fetch_per_post(conn, apply=args.apply)
        elif args.quarantine:
            report = quarantine_shared_days(conn, apply=args.apply)
        else:
            report = rescore(conn, apply=args.apply)
    for key, value in report.items():
        print(f"{key}: {value}")
    if not report.get("applied"):
        print("DRY RUN -- nothing written. Re-run with --apply.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
