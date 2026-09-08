"""
Read-only reporting queries: spend, performance, and the last health run.

WHY THESE LIVE HERE AND NOT IN `dashboard/`. `dashboard/__init__.py` states the
rule and 07-02 made it a test: "This package is a CALLER of the business logic,
never a home for it. Anything that decides something belongs below both surfaces
-- in `ops/` or `publish/` -- so the scheduled pipeline and the dashboard reach
the same code, not two copies of it."
`tests/test_dashboard_graduation.py::test_the_route_never_writes_the_autonomy_
column_itself` walks the whole `dashboard/` package and fails on ANY `execute`
call, reads included. That looks strict for a SELECT and is not: the functions
below DECIDE things. Which publications count as matured is REQ-004. Which spend
counts toward the cap is REQ-009's window. What "the last health run" means is
the `health.checked` marker's semantics. A decision made inside a route is a
decision only the web surface obeys, and the next caller -- a CLI report, a
Telegram digest, a weekly summary agent -- would arrive at its own answer.

EVERYTHING HERE IS A PURE READ. No function in this module writes a row, and
none should. The dashboard's one state-changing path goes through
`ops.backup.verify_restore`; its other two go through `ops.submit` and
`ops.graduation`.

CONNECTIONS ARE PASSED IN, never opened. `db/client.py::get_conn` is the D-05
chokepoint and `tests/test_permission_discipline.py` enforces that nothing else
constructs one -- but the stronger reason here is composition: the dashboard's
home page renders five sections on ONE checkout, and a function that opened its
own would make that page cost five.
"""

from __future__ import annotations

import json
from decimal import Decimal

import psycopg

from learning.scoring import CENTRAL_METRIC_BY_PLATFORM
from metrics.collector import DEFAULT_MATURATION_DAYS, MATURATION_DAYS

__all__ = [
    "asset_spend_rows",
    "channel_performance_rows",
    "latest_health_run",
]


#: Every asset with its rolling spend. LEFT JOIN so an asset that has spent
#: nothing still appears -- an asset missing from this list would read as "not
#: configured" when it means "has not cost anything yet", and those are opposite
#: pieces of news.
#:
#: The window predicate is `recorded_at > now() - interval`, matching
#: `db.spend_guard.rolling_spend` EXACTLY. A `>=` here would report a spend the
#: breaker does not count, so the percentage on screen would stop being the
#: percentage the breaker sees.
_SPEND_SQL = """
SELECT a.id,
       a.slug,
       a.name,
       a.status,
       COALESCE(SUM(c.amount_usd), 0) AS spend
  FROM assets a
  LEFT JOIN cost_ledger c
    ON c.asset_id = a.id
   AND c.recorded_at > now() - make_interval(days => %s)
 GROUP BY a.id, a.slug, a.name, a.status
 ORDER BY a.name, a.id
"""

#: Every channel with its published / matured / scored counts, driven FROM
#: `channels` rather than from `publications`.
#:
#: That direction is load-bearing for the cold start. Driving from
#: `publications` would make a channel that has never published invisible, and
#: an invisible channel cannot appear in the empty-state copy naming which
#: platform's maturation window the operator is waiting on -- which is the
#: entire content of that copy.
#:
#: The maturation map and the central-metric map arrive as JSONB PARAMETERS
#: rather than being interpolated, so this stays one literal string with bound
#: parameters and adding a platform to either dict changes no SQL at all.
_PERFORMANCE_SQL = """
SELECT ch.asset_id,
       ch.id                                        AS channel_id,
       ch.platform,
       ch.handle,
       COALESCE((%s::jsonb ->> ch.platform)::int, %s) AS maturation_days,
       count(p.id)                                  AS published,
       count(p.id) FILTER (
           WHERE p.published_at IS NOT NULL
             AND p.published_at
                 <= now() - make_interval(
                        days => COALESCE((%s::jsonb ->> ch.platform)::int, %s))
       )                                            AS matured,
       count(ps.publication_id) FILTER (
           WHERE ps.matured_at IS NOT NULL
       )                                            AS scored,
       avg(ps.composite_score) FILTER (
           WHERE ps.matured_at IS NOT NULL
       )                                            AS avg_score,
       max(ps.percentile_rank) FILTER (
           WHERE ps.matured_at IS NOT NULL
       )                                            AS best_percentile,
       count(p.id) FILTER (WHERE ps.breakout)       AS breakouts,
       sum(reading.value)                           AS reach
  FROM channels ch
  LEFT JOIN publications p
    ON p.channel_id = ch.id
   AND p.status = 'published'
  LEFT JOIN post_scores ps
    ON ps.publication_id = p.id
  LEFT JOIN LATERAL (
      SELECT max(m.value) AS value
        FROM metrics_timeseries m
       WHERE m.publication_id = p.id
         AND m.metric_name = (%s::jsonb ->> ch.platform)
  ) reading ON true
 GROUP BY ch.asset_id, ch.id, ch.platform, ch.handle
 ORDER BY ch.platform, ch.handle, ch.id
"""

#: The last completed health check and every finding that belongs to it.
#:
#: "Belongs to it" is an id RANGE, not a timestamp window, and that is the only
#: correct reading. `ops.health.check_health` writes its findings FIRST and its
#: `health.checked` marker LAST, so a run's findings are exactly the
#: `health.finding` rows between the previous marker and the latest one.
#:
#: A `ts > now() - interval` window would be wrong twice: it would sweep in the
#: previous run's findings on a fast cadence, and it would return NOTHING for a
#: system whose last check was yesterday -- which a panel renders as all-clear,
#: the precise failure the health view exists to prevent.
#:
#: ZERO ROWS MEANS NEVER CHECKED. One row with a NULL finding means checked with
#: nothing wrong. Both states come back from the same statement, so a reader
#: cannot get one of them from a stale connection and disagree with itself.
_LATEST_HEALTH_SQL = """
WITH checks AS (
    SELECT id, ts, detail,
           lag(id) OVER (ORDER BY id) AS prev_id
      FROM events
     WHERE category = 'health.checked'
),
latest AS (
    SELECT * FROM checks ORDER BY id DESC LIMIT 1
)
SELECT latest.id       AS checked_id,
       latest.ts       AS checked_at,
       f.id            AS finding_id,
       f.detail        AS finding_detail
  FROM latest
  LEFT JOIN events f
    ON f.category = 'health.finding'
   AND f.id > COALESCE(latest.prev_id, 0)
   AND f.id < latest.id
 ORDER BY f.id
"""


def asset_spend_rows(conn: psycopg.Connection, window_days: int) -> list[dict]:
    """
    Rolling spend per asset over `window_days`. ONE statement, whole portfolio.

    `window_days` is REQUIRED with no default, on `db.spend_guard.check_spend_cap`'s
    precedent and for its reason: $300 per 7 days and $300 per 30 days are
    different circuit breakers wearing the same number, so a caller that knows
    only half the answer must be impossible to write.

    Decimal, not float. This column is summed and compared against the threshold
    that decides whether the system may keep spending money, and binary floating
    point accumulates error in exactly that operation.
    """
    rows = conn.execute(_SPEND_SQL, (window_days,)).fetchall()
    return [
        {
            "asset_id": int(asset_id),
            "slug": slug,
            "name": name,
            "status": status,
            "spend": Decimal(spend),
        }
        for asset_id, slug, name, status, spend in rows
    ]


def channel_performance_rows(conn: psycopg.Connection) -> list[dict]:
    """
    Per-channel publish and score counts. ONE statement, whole portfolio.

    `matured` is computed against `metrics.collector.MATURATION_DAYS` -- REQ-004's
    numbers, IMPORTED rather than restated. A second copy anywhere could drift
    from the one the collector obeys, and a reader would then be told a post was
    ready to judge before the collector agreed.

    `reach` is read through `learning.scoring.CENTRAL_METRIC_BY_PLATFORM`, the
    one documented place the cross-platform "views" mapping lives (D-44). This
    module does not decide that TikTok views and Instagram reach are the same
    thing; it asks the module that already owns the question.
    """
    maturation = json.dumps(MATURATION_DAYS)
    central_metric = json.dumps(CENTRAL_METRIC_BY_PLATFORM)
    rows = conn.execute(
        _PERFORMANCE_SQL,
        (
            maturation,
            DEFAULT_MATURATION_DAYS,
            maturation,
            DEFAULT_MATURATION_DAYS,
            central_metric,
        ),
    ).fetchall()
    return [
        {
            "asset_id": int(row[0]),
            "channel_id": int(row[1]),
            "platform": row[2],
            "handle": row[3],
            "maturation_days": int(row[4]),
            "published": int(row[5]),
            "matured": int(row[6]),
            "scored": int(row[7]),
            "avg_score": row[8],
            "best_percentile": row[9],
            "breakouts": int(row[10]),
            "reach": row[11],
        }
        for row in rows
    ]


def latest_health_run(conn: psycopg.Connection) -> dict:
    """
    The last completed health check, or the fact that none has run.

    Returns `{"checked": False, "checked_at": None, "findings": []}` when no
    `health.checked` marker exists at all, and `checked=True` with an empty
    `findings` list when a run completed and found nothing.

    THOSE TWO ARE NOT THE SAME STATE and this function's whole job is to keep
    them distinguishable. Both produce an absence of `health.finding` rows;
    conflating them lets a dashboard report green for a system nobody has ever
    looked at, which is worse than reporting nothing.

    Does NOT import `ops.health`, deliberately even though it sits beside it:
    the dashboard is forbidden from reaching that module (D-56, enforced by
    `tests/test_health.py`), so keeping this reader import-free of it means the
    dashboard can call this without the ban becoming a technicality about which
    file the import is written in. The severity is read from the event, where
    `check_health` recorded it.
    """
    rows = conn.execute(_LATEST_HEALTH_SQL).fetchall()
    if not rows:
        return {"checked": False, "checked_at": None, "findings": []}

    findings = []
    for _checked_id, _checked_at, finding_id, finding_detail in rows:
        if finding_id is None:
            # The LEFT JOIN's "checked, nothing wrong" row. Not a finding.
            continue
        detail = finding_detail
        if isinstance(detail, str):
            detail = json.loads(detail)
        findings.append({"event_id": int(finding_id), **(detail or {})})

    return {"checked": True, "checked_at": rows[0][1], "findings": findings}
