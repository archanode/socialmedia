"""
Creative intel: the learning loop's beliefs, as a short playbook a person reads.

OPERATOR, 2026-10-06 (docs/SKILL_ROUTING.md, Part B, organic only): "reads real
creative performance, finds which patterns win, and writes a playbook that
every hook/script/design skill must read before generating."

THIS IS NOT A SECOND SCORER. The learning loop already does the statistically
honest part -- maturation gate (REQ-004), percentile scoring, Beta posteriors
with credible intervals and the variance-derived evidence rule (REQ-005/006),
shrinkage, the exploration floor (REQ-012) -- and runs Sundays 11:15. A second
scorer beside it would be two systems disagreeing about what works. This module
READS what the loop concluded and renders it:

  * `refresh` writes `playbook.md` for an asset, plus a JSON snapshot.
  * `report` shows what changed since the previous snapshot.

The generators read the same beliefs per post through
`learning.playbook.attribute_beliefs_region` (only the lines about that post's
own attributes). `playbook.md` is for people and interactive sessions.

What the loop does not fold is `template_id` -- an identifier, not a category
(`learning.scoring`). Template families are summarised here DESCRIPTIVELY:
mean percentile with shrinkage toward the account mean (k from the invariants'
`pooling_shrinkage_k`), always with n. A family is never called a winner from
this table; that word belongs to a validated playbook entry.

NEVER INVENTS A METRIC. A section with no data says so in words. Read-only on
every table it touches and on every external account.

    .venv\\Scripts\\python.exe -m learning.creative_intel refresh --asset ginrummysuper
    .venv\\Scripts\\python.exe -m learning.creative_intel report  --asset ginrummysuper
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import statistics
import sys
from typing import Any

OUT_ROOT = pathlib.Path(r"C:\ProgramData\media-system\creative_intel")
UNDER_TESTED_N = 10
TOP_HOOKS = 10


def _entries(conn: Any, asset_id: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    (the brand's own beliefs, the portfolio's it may borrow), never mixed.

    Through `learning.playbook.brand_beliefs`, the one place that decides what
    a brand believes, so this page and the generation prompts agree. Before
    the per-brand rollout this listed the brand's entries AND the portfolio's
    as one list, so every brand's page carried the other brands' hooks.
    """
    from learning.playbook import brand_beliefs

    def row(e: Any) -> dict[str, Any]:
        return {
            "hypothesis": e.hypothesis, "status": e.status,
            "posterior": round(float(e.posterior_prob), 3),
            "ci": [round(float(e.ci_low), 3), round(float(e.ci_high), 3)],
            "n": int(e.n_obs), "source": e.evidence_source,
            "borrowed_obs": round(float(e.prior_pseudo_obs), 1),
        }

    view = brand_beliefs(conn, asset_id=asset_id)
    return [row(e) for e in view.own], [row(e) for e in view.borrowed]


def _fmt(e: dict[str, Any]) -> str:
    label = "VALIDATED" if e["status"] == "validated" else (
        "HYPOTHESIS UNDER TEST" if e["status"] == "hypothesis" else e["status"].upper())
    # n is this brand's own posts; what it borrowed from the other brands is
    # said beside it, or a thin brand's number would look like its own.
    borrowed = (f"; plus a prior worth {e['borrowed_obs']:.0f} posts from other brands"
                if e.get("borrowed_obs") else "")
    return (f"- [{label}] {e['hypothesis']} -- posterior {e['posterior']:.2f}, "
            f"credible interval [{e['ci'][0]:.2f}, {e['ci'][1]:.2f}], n={e['n']}{borrowed}")


def _scored_posts(conn: Any, asset_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT ci.id, ca.template_id, ca.format, ci.is_exploration, s.percentile_rank,
               s.composite_score, p.published_at, v.caption_text
          FROM post_scores s
          JOIN publications p ON p.id = s.publication_id
          JOIN content_items ci ON ci.id = p.content_item_id
          LEFT JOIN content_attributes ca ON ca.content_item_id = ci.id
          LEFT JOIN content_variants v ON v.content_item_id = ci.id AND v.is_selected
         WHERE ci.asset_id = %s AND s.percentile_rank IS NOT NULL
        """,
        (asset_id,),
    ).fetchall()
    return [dict(zip(("item", "template_id", "format", "explore", "pct", "score", "at", "caption"), r))
            for r in rows]


def _family(template_id: str | None) -> str:
    t = str(template_id or "")
    # The UGC format family (generation/ugc.py): one family of its own, so its
    # posts are compared as a group rather than lost among the untemplated.
    if t.strip().lower() == "ugc":
        return "video:ugc"
    if t.startswith("tpl:"):
        return "image:" + t.split(":")[1]
    if t[:1] == "B" and ":" in t:
        return "video:" + t.split(":")[0]
    return "untemplated (before 2026-10-04)"


def _families(posts: list[dict[str, Any]], k: float) -> list[dict[str, Any]]:
    if not posts:
        return []
    grand = statistics.fmean(float(p["pct"]) for p in posts)
    groups: dict[str, list[float]] = {}
    for p in posts:
        groups.setdefault(_family(p["template_id"]), []).append(float(p["pct"]))
    out = []
    for fam, vals in groups.items():
        n = len(vals)
        mean = statistics.fmean(vals)
        out.append({"family": fam, "n": n, "mean_pct": round(mean, 3),
                    "shrunk_pct": round((n * mean + k * grand) / (n + k), 3)})
    return sorted(out, key=lambda f: -f["shrunk_pct"])


def build(conn: Any, asset_slug: str) -> tuple[str, dict[str, Any]]:
    from config import settings

    asset_id = conn.execute("SELECT id FROM assets WHERE slug = %s", (asset_slug,)).fetchone()
    if asset_id is None:
        raise SystemExit(f"no asset {asset_slug!r}")
    asset_id = int(asset_id[0])
    threshold = settings.get_playbook_rule_threshold()
    floor = settings.get_exploration_floor()
    k = settings.get_pooling_shrinkage_k()
    entries, borrowed = _entries(conn, asset_id)
    posts = _scored_posts(conn, asset_id)
    # PUBLICATIONS on both sides: one item posts to Instagram AND Facebook, and
    # each publication matures and is scored on its own.
    published = conn.execute(
        "SELECT count(*) FROM publications p JOIN content_items ci "
        "ON ci.id = p.content_item_id WHERE ci.asset_id = %s AND p.status = 'published'",
        (asset_id,),
    ).fetchone()[0]
    recent = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE is_exploration) FROM content_items "
        "WHERE asset_id = %s AND planned_for > now() - interval '28 days' "
        "AND status NOT IN ('cancelled','declined','discarded')",
        (asset_id,),
    ).fetchone()
    last_run = conn.execute(
        "SELECT max(completed_at) FROM pipeline_runs "
        "WHERE pipeline_type = 'learning' AND status = 'completed'"
    ).fetchone()[0]

    validated = [e for e in entries if e["status"] == "validated"]
    hyps = [e for e in entries if e["status"] == "hypothesis"]
    leading = sorted([e for e in hyps if e["n"] >= UNDER_TESTED_N],
                     key=lambda e: (-e["posterior"], -e["n"]))[:5]
    lagging = sorted([e for e in hyps if e["n"] >= UNDER_TESTED_N and e["ci"][1] < 0.5],
                     key=lambda e: e["posterior"])[:3]
    thin = sorted([e for e in hyps if e["n"] < UNDER_TESTED_N], key=lambda e: e["n"])
    families = _families(posts, k)
    top = sorted((p for p in posts if p["caption"]), key=lambda p: -float(p["score"] or 0))[:TOP_HOOKS]

    now = dt.datetime.now(dt.timezone.utc)
    md = [
        f"# Creative playbook: {asset_slug}",
        f"_Generated {now:%Y-%m-%d %H:%M} UTC from the learning loop "
        f"(last completed learning run: {last_run or 'unknown'}). Regenerate with "
        f"`python -m learning.creative_intel refresh --asset {asset_slug}`._",
        "",
        "## Data coverage",
        f"- Publications (one per post per platform): {published}. Matured and scored: {len(posts)} "
        f"({(len(posts) / published * 100 if published else 0):.0f}%). Scoring waits for each "
        f"platform's maturation window (REQ-004).",
        f"- Beliefs held: {len(entries)} ({len(validated)} validated at posterior >= "
        f"{threshold:.2f}; {len(hyps)} hypotheses under test).",
        "- Organic only. No paid/UA data is read (no ad-account pipeline yet).",
        "",
        "## Proven winners",
    ]
    md += [_fmt(e) for e in validated] or [
        f"- None yet. No belief has reached the {threshold:.2f} posterior a rule needs "
        "(REQ-006). Treat everything below as hypotheses, not rules."]
    md += ["", "## Leading hypotheses (n >= %d, highest posterior first)" % UNDER_TESTED_N]
    md += [_fmt(e) for e in leading] or ["- None with enough observations yet."]
    md += ["", "## Lagging (credible interval entirely below the median)"]
    md += [_fmt(e) for e in lagging] or ["- None: no value is clearly below the median at its current n."]
    md += ["", "## Fatiguing",
           "- Not measured yet: decay over time needs repeated use of the same pattern across "
           "several maturation windows. The loop's step-change check watches for account-level "
           "shifts and freezes strategy changes when one is detected."]
    if borrowed:
        md += ["", "## Other brands' data (this brand has no scored posts yet)",
               "- The portfolio's beliefs about delivery only (format, length, time of day, "
               "call to action). They describe OTHER brands' audiences: hints to test, never "
               "this brand's results. Hooks and topics are never borrowed."]
        md += [_fmt(e) for e in borrowed]
    md += ["", f"## Under-tested (n < {UNDER_TESTED_N}): candidates for exploration slots"]
    md += [f"- {e['hypothesis'].split(' ', 1)[0]} (n={e['n']})" for e in thin[:12]] or ["- None."]
    md += ["", "## Template families (descriptive, shrunk toward the account mean; never a verdict)"]
    md += [f"- {f['family']}: mean percentile {f['mean_pct']:.2f}, shrunk {f['shrunk_pct']:.2f}, "
           f"n={f['n']}" for f in families] or ["- No scored posts yet."]
    md += ["", f"## Example hooks from the highest-scoring posts (style references, not to copy)"]
    md += [f"- \"{_first_sentence(p['caption'])}\" "
           f"(percentile {float(p['pct']):.2f})" for p in top] or ["- No scored posts with captions yet."]
    explore_share = (recent[1] / recent[0]) if recent and recent[0] else 0.0
    md += ["", "## Generation rule",
           f"- Exploit what the calendar's bandit ranks highest, vary around it, and keep at least "
           f"{floor:.0%} of each week's slots as explicit exploration (REQ-012, a calendar quota). "
           f"Last 28 days: {recent[1]} of {recent[0]} items were exploration ({explore_share:.0%}).",
           "- Never state a hypothesis as fact in a post, and never quote these numbers in copy."]
    snapshot = {"generated_at": now.isoformat(), "asset": asset_slug, "entries": entries,
                "borrowed_entries": borrowed,
                "families": families, "published": published, "scored": len(posts)}
    return "\n".join(md) + "\n", snapshot


def _first_sentence(caption: str | None) -> str:
    text = (caption or "").strip()
    line = text.splitlines()[0] if text else ""
    for stop in (". ", "? ", "! "):
        if stop in line:
            line = line[: line.index(stop) + 1]
            break
    return line[:200]


def _has_column(conn: Any, table: str, column: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
        (table, column),
    ).fetchone() is not None


def _dir(asset_slug: str) -> pathlib.Path:
    d = OUT_ROOT / asset_slug
    (d / "snapshots").mkdir(parents=True, exist_ok=True)
    return d


def refresh(conn: Any, asset_slug: str) -> pathlib.Path:
    md, snap = build(conn, asset_slug)
    d = _dir(asset_slug)
    (d / "playbook.md").write_text(md, encoding="utf-8")
    stamp = snap["generated_at"].replace(":", "").replace("-", "")[:15]
    (d / "snapshots" / f"{stamp}.json").write_text(json.dumps(snap, indent=1), encoding="utf-8")
    return d / "playbook.md"


def report(asset_slug: str) -> str:
    snaps = sorted((_dir(asset_slug) / "snapshots").glob("*.json"))
    if len(snaps) < 2:
        return "Need two refreshes to compare; run `refresh` again after the next learning run."
    old, new = (json.loads(p.read_text(encoding="utf-8")) for p in snaps[-2:])
    if "borrowed_entries" not in old:
        # Written before the per-brand rollout: its entries were the brand's
        # AND the portfolio's mixed together, so every n would read as a drop.
        return ("The previous snapshot predates per-brand beliefs (it mixed in other brands'); "
                "nothing to compare yet. Run `refresh` again after the next learning run.")
    before ={e["hypothesis"]: e for e in old["entries"]}
    lines = [f"Changes since {old['generated_at'][:16]} (now {new['generated_at'][:16]}):",
             f"- scored posts {old['scored']} -> {new['scored']}"]
    for e in new["entries"]:
        b = before.get(e["hypothesis"])
        if b is None:
            lines.append(f"- NEW {_fmt(e)[2:]}")
        elif b["status"] != e["status"]:
            lines.append(f"- STATUS {b['status']} -> {e['status']}: {e['hypothesis']}")
        elif abs(b["posterior"] - e["posterior"]) >= 0.05 or e["n"] != b["n"]:
            lines.append(f"- {e['hypothesis'].split(' ', 1)[0]}: posterior {b['posterior']:.2f} -> "
                         f"{e['posterior']:.2f}, n {b['n']} -> {e['n']}")
    return "\n".join(lines) if len(lines) > 2 else "\n".join(lines + ["- no belief moved by 0.05 or gained data"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="learning.creative_intel")
    ap.add_argument("command", choices=("refresh", "report"))
    ap.add_argument("--asset", required=True)
    a = ap.parse_args(argv)
    if a.command == "report":
        print(report(a.asset))
        return 0
    from db.client import get_conn

    with get_conn() as conn:
        path = refresh(conn, a.asset)
    print(path.read_text(encoding="utf-8"))
    print(f"\nwritten: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
