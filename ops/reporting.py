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

EVERY `execute` BELOW TAKES ONE PLAIN STRING LITERAL, and that is a rule rather
than a style (WINDOWS #51). This module names `post_scores` in prose, so
`tests/test_scorecard_writer.py`'s Rule D applies to every `execute` here: SQL
passed as a NAME cannot be read by the scanner at all, and "cannot be scanned"
lands in the same branch as "violates". The module-level SQL constants this file
shipped with in 07-06 were exactly that shape, and the scan was red on them from
`f6506c8` until this was fixed -- REQ-007's clause-1 scan failing project-wide
because a REPORT held its SELECTs in a variable. `learning/scorecards.py` and
`sandbox/calibration.py` already write their SQL this way for the same reason.
The explanatory prose the constants carried is kept, in the comments above each
literal; a scan whose only fix is "stop explaining the rule" would be a scan
that deletes the rule.

THE SCORE TABLE IS NOT READ HERE AT ALL. `channel_performance_rows` used to
`LEFT JOIN post_scores` and aggregate it in SQL; it now asks
`learning.scorecards.read_matured_post_scores` -- plan 08-02's single ACCESSOR,
the one legal route to that table from outside `learning/` -- and aggregates the
typed records it returns in Python. Inlining the literal alone would have turned
the scan green while leaving a second, independent reading of REQ-004's
maturation rule sitting in this file: the maturity filter now lives in exactly
one place, and this module cannot disagree with it because it no longer states
it.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import psycopg

from learning.scorecards import read_matured_post_scores
from learning.scoring import (
    AUDIENCE_COMMENTS_FIELD,
    CENTRAL_METRIC_BY_PLATFORM,
    ENGAGEMENT_BASIS_IMPRESSIONS,
    ENGAGEMENT_BASIS_REACH,
    ENGAGEMENT_NUMERATOR_FIELDS,
)
from metrics.collector import DEFAULT_MATURATION_DAYS, MATURATION_DAYS

__all__ = [
    "BOOST_CANDIDATE_MAX_AGE_HOURS",
    "BOOST_CANDIDATE_MIN_AGE_HOURS",
    "BOOST_CANDIDATE_MIN_ENGAGEMENT_RATE",
    "asset_spend_rows",
    "boost_candidate_rows",
    "channel_frequency_rows",
    "channel_performance_rows",
    "latest_health_run",
    "list_assets",
    "published_post_rows",
    "sandbox_advisory_rows",
    "strategy_cascade_rows",
]


def list_assets(conn: psycopg.Connection) -> list[dict]:
    """
    Every asset's id, slug and name -- for the project-selector nav control.

    ONE statement, whole portfolio, on the same "two queries, never a per-asset
    loop" discipline the rest of this module states and tests
    (`test_the_whole_portfolio_costs_two_queries_regardless_of_asset_count`).
    Callers scope what THIS returns via `dashboard.asset_scope.scope_by_asset`
    and `resolve_selected_asset` -- this function itself never filters, because
    the selector control needs every asset listed regardless of which one, if
    any, is currently selected.
    """
    rows = conn.execute(
        "SELECT id, slug, name FROM assets ORDER BY name, id"
    ).fetchall()
    return [
        {"asset_id": int(asset_id), "slug": slug, "name": name}
        for asset_id, slug, name in rows
    ]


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
    # LEFT JOIN so an asset that has spent nothing still appears -- an asset
    # missing from this list would read as "not configured" when it means "has
    # not cost anything yet", and those are opposite pieces of news.
    #
    # The window predicate is `recorded_at > now() - interval`, matching
    # `db.spend_guard.rolling_spend` EXACTLY. A `>=` here would report a spend
    # the breaker does not count, so the percentage on screen would stop being
    # the percentage the breaker sees.
    rows = conn.execute(
        """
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
        """,
        (window_days,),
    ).fetchall()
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
    Per-channel publish and score counts, for the whole portfolio.

    `matured` is computed against `metrics.collector.MATURATION_DAYS` -- REQ-004's
    numbers, IMPORTED rather than restated. A second copy anywhere could drift
    from the one the collector obeys, and a reader would then be told a post was
    ready to judge before the collector agreed.

    `central_metric_total` is read through
    `learning.scoring.CENTRAL_METRIC_BY_PLATFORM`, the one documented place the
    cross-platform "views" mapping lives (D-44). This module does not decide
    that TikTok views and Instagram reach are the same thing; it asks the
    module that already owns the question. The key was renamed FROM `reach`
    because on TikTok it sums VIEWS -- a key asserting a semantic the number
    does not have was a small copy of the D-44 laundering failure, on a panel.
    Per publication it takes the LATEST reading by `collected_at`, not
    `max(value)`: a platform-side correction that revises a number DOWN
    (Meta reconciles reach; fraud filters claw back views) was masked forever
    by the max, which is a report quietly refusing to believe corrections.

    `clicks_total` / `clicks_7d` are bot-excluded first-party link clicks
    (migration 020), joined `link_clicks.post_uuid -> content_items.uuid ->
    publications`, per channel. GRAIN CAVEAT, stated where the number is made:
    the uuid names the CONTENT ITEM, so an item published to several channels
    counts its clicks against each -- the redirector cannot know which caption
    was tapped.

    `followers` / `followers_recorded_at` are the channel's latest
    `follower_counts` observation (migration 025) -- operator-entered today,
    because the bridge exposes no profile read; None means no observation has
    ever been recorded, which is a different fact from zero followers.

    `avg_engagement_rate` averages the PERSISTED maturation-age engagement
    rates (migration 024) over matured scores, through the same accessor as
    the other score columns; None until something scored carries one.

    THE FOUR SCORE COLUMNS COME FROM THE ACCESSOR, NOT FROM SQL. `scored`,
    `avg_score`, `best_percentile` and `breakouts` are aggregated in Python over
    what `learning.scorecards.read_matured_post_scores` returns. That reader is
    scoped to ONE asset by construction (REQ-013: an unscoped read of every
    matured score in the system has no legitimate caller), so the cost of this
    report is ONE statement plus ONE call per asset THAT HAS PUBLISHED SOMETHING
    -- never one per channel, never one per publication, and never one for an
    asset whose channels hold no publications, because a publication that does
    not exist cannot have been scored. That is the batching CLAUDE.md's D-01
    demands: Supabase is across the network and this page is refreshed on a
    phone over Tailscale.

    TWO BEHAVIOURS CHANGED WITH THE ROUTE, both narrowly and both deliberately:

    * `breakouts` counts breakouts among MATURED scores only. The old SQL
      counted `FILTER (WHERE ps.breakout)` with no maturity predicate beside the
      three filters that had one -- so an unmatured breakout would have been
      counted on a panel whose every other score number excluded it. REQ-004
      forbids scoring before the window closes, so such a row is a violation
      rather than a case; counting it was the inconsistency, not this.
    * `learning.scorecards.PublicationAssetAmbiguous` propagates. It is raised
      when a publication's content item and channel name different assets, and
      it is not caught here on purpose: the panel attributes spend and
      performance PER BRAND, and a row belonging to no asset in particular is
      exactly what REQ-013 says must not be resolved quietly. No path in this
      system produces one today.
    """
    maturation = json.dumps(MATURATION_DAYS)
    central_metric = json.dumps(CENTRAL_METRIC_BY_PLATFORM)

    # Driven FROM `channels` rather than from `publications`, which is
    # load-bearing for the cold start: driving from `publications` would make a
    # channel that has never published invisible, and an invisible channel
    # cannot appear in the empty-state copy naming which platform's maturation
    # window the operator is waiting on -- the entire content of that copy.
    #
    # The maturation map and the central-metric map arrive as JSONB PARAMETERS
    # rather than being interpolated, so this stays one literal string with
    # bound parameters and adding a platform to either dict changes no SQL.
    #
    # `publication_ids` is what replaces the score join: the ids of this
    # channel's published posts, so the accessor's per-asset records can be
    # attributed back to a channel WITHOUT this query naming the score table.
    # It is aggregated in the same statement rather than fetched in a second
    # one, so the round-trip count did not change.
    rows = conn.execute(
        """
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
                                days => COALESCE(
                                    (%s::jsonb ->> ch.platform)::int, %s))
               )                                            AS matured,
               array_agg(p.id) FILTER (
                   WHERE p.id IS NOT NULL
               )                                            AS publication_ids,
               sum(reading.value)                           AS central_metric_total,
               (
                   SELECT count(*)
                     FROM link_clicks lc
                     JOIN content_items ci ON ci.uuid::text = lc.post_uuid
                     JOIN publications p2 ON p2.content_item_id = ci.id
                    WHERE p2.channel_id = ch.id
                      AND p2.status = 'published'
                      AND lc.user_agent_family IS DISTINCT FROM 'bot'
               )                                            AS clicks_total,
               (
                   SELECT count(*)
                     FROM link_clicks lc
                     JOIN content_items ci ON ci.uuid::text = lc.post_uuid
                     JOIN publications p2 ON p2.content_item_id = ci.id
                    WHERE p2.channel_id = ch.id
                      AND p2.status = 'published'
                      AND lc.user_agent_family IS DISTINCT FROM 'bot'
                      AND lc.clicked_at > now() - make_interval(days => 7)
               )                                            AS clicks_7d,
               (
                   SELECT fc.count
                     FROM follower_counts fc
                    WHERE fc.channel_id = ch.id
                    ORDER BY fc.collected_at DESC, fc.id DESC
                    LIMIT 1
               )                                            AS followers,
               (
                   SELECT fc.collected_at
                     FROM follower_counts fc
                    WHERE fc.channel_id = ch.id
                    ORDER BY fc.collected_at DESC, fc.id DESC
                    LIMIT 1
               )                                            AS followers_recorded_at
          FROM channels ch
          LEFT JOIN publications p
            ON p.channel_id = ch.id
           AND p.status = 'published'
          LEFT JOIN LATERAL (
              SELECT m.value
                FROM metrics_timeseries m
               WHERE m.publication_id = p.id
                 AND m.metric_name = (%s::jsonb ->> ch.platform)
               ORDER BY m.collected_at DESC, m.id DESC
               LIMIT 1
          ) reading ON true
         GROUP BY ch.asset_id, ch.id, ch.platform, ch.handle
         ORDER BY ch.platform, ch.handle, ch.id
        """,
        (
            maturation,
            DEFAULT_MATURATION_DAYS,
            maturation,
            DEFAULT_MATURATION_DAYS,
            central_metric,
        ),
    ).fetchall()

    #: One asset's matured scores, keyed by publication, fetched at most once
    #: however many channels that asset owns.
    by_asset: dict[int, dict[int, object]] = {}
    out: list[dict] = []

    for row in rows:
        asset_id = int(row[0])
        # NULL, not an empty array, when the FILTER matched nothing -- a channel
        # that has published nothing at all.
        publication_ids = [int(pid) for pid in (row[7] or ())]

        if publication_ids and asset_id not in by_asset:
            by_asset[asset_id] = {
                record.publication_id: record
                for record in read_matured_post_scores(conn, asset_id=asset_id)
            }
        scored_by_publication = by_asset.get(asset_id, {})

        # Only this channel's published posts. The old `LEFT JOIN post_scores`
        # hung off a `publications` join already narrowed to `status =
        # 'published'`, so a score on a publication in any other state was never
        # counted, and is not counted now either.
        scores = [
            scored_by_publication[pid]
            for pid in publication_ids
            if pid in scored_by_publication
        ]

        # `is not None`, never `or 0` and never truthiness. A composite of 0.0
        # is a post that was measured and scored zero; a composite of NULL is a
        # post nothing has scored. `avg()` in SQL skipped the NULLs and kept the
        # zeros, and so does this -- see `MaturedPostScore`'s docstring, where
        # collapsing the two is named as the defect these fields exist to
        # prevent.
        composites = [
            s.composite_score for s in scores if s.composite_score is not None
        ]
        percentiles = [
            s.percentile_rank for s in scores if s.percentile_rank is not None
        ]
        engagement_rates = [
            s.engagement_rate for s in scores if s.engagement_rate is not None
        ]

        out.append(
            {
                "asset_id": asset_id,
                "channel_id": int(row[1]),
                "platform": row[2],
                "handle": row[3],
                "maturation_days": int(row[4]),
                "published": int(row[5]),
                "matured": int(row[6]),
                "scored": len(scores),
                # None, not 0.0, when nothing measurable is in there. "Scored
                # zero" and "nothing scored" are opposite pieces of news and the
                # panel renders them differently.
                "avg_score": (
                    (sum(composites) / len(composites)) if composites else None
                ),
                "best_percentile": max(percentiles) if percentiles else None,
                "breakouts": sum(1 for s in scores if s.breakout),
                # Renamed from "reach": on TikTok this sums VIEWS, and the old
                # key asserted a semantic the number does not have. Latest
                # reading per publication, not max -- see the docstring.
                "central_metric_total": row[8],
                # Maturation-age engagement, averaged over what carries one
                # (migration 024). None until then -- never a fabricated zero.
                "avg_engagement_rate": (
                    (sum(engagement_rates) / len(engagement_rates))
                    if engagement_rates
                    else None
                ),
                # Bot-excluded first-party clicks (migration 020, D-70). An
                # int, and 0 is the honest cold-start reading: an absent row
                # means no human clicked, unlike an absent metric reading.
                "clicks_total": int(row[9]),
                "clicks_7d": int(row[10]),
                # None means "never recorded", which is different news from a
                # channel measured at zero followers.
                "followers": None if row[11] is None else int(row[11]),
                "followers_recorded_at": row[12],
            }
        )

    return out


def _public_media_url(content_uuid: str | None) -> str | None:
    """
    The public URL of one post's media, or None if it cannot be derived.

    Wrapped rather than called inline so a storage misconfiguration degrades to
    "no thumbnail" instead of taking down the whole Posts page. A dashboard that
    500s because an environment variable is missing is worse than one that shows
    the rows without pictures.
    """
    if not content_uuid:
        return None
    try:
        from publish.upload import public_url_for

        return public_url_for(str(content_uuid))
    except Exception:  # noqa: BLE001 -- a missing thumbnail is not an outage
        return None


def _engagement_summary(
    platform: Any, metrics: Any, clicks: Any, audience_comments: Any = None
) -> dict[str, Any]:
    """
    Read-time derivations over one publication's latest readings.

    The FIELD DEFINITIONS ARE IMPORTED, not restated: the numerator is
    `learning.scoring.ENGAGEMENT_NUMERATOR_FIELDS` and the denominator
    preference (reach, else impressions, basis labelled) is the same REQ-020
    rule `learning.scoring.engagement_rate` applies -- a second copy here
    would let the dashboard's engagement rate drift from the one the scorer
    persists. Metric names arrive platform-prefixed and verbatim (D-44).

    None everywhere a value cannot honestly be derived; `clicks` is the one
    exception (0 is the measurement -- an absent `link_clicks` row means no
    human clicked). Shares are tracked as one signal among several; the
    "sends/shares is the #1 IG signal" claim is [M], so no rank is encoded.
    """
    readings = dict(metrics) if isinstance(metrics, dict) else {}
    # AUDIENCE comments come from `own_post_comments`, never from the
    # provider's `comments` metric, which counts our own link comment
    # (engagement audit 2026-10-30) -- the scorer's rule. Before 2026-11-22
    # this report looked the field up among provider readings, where it never
    # exists, so the Posts page's engagement rate left comments out entirely.
    if audience_comments is not None:
        readings[f"{platform}.{AUDIENCE_COMMENTS_FIELD}"] = float(audience_comments)

    def latest(field: str) -> float | None:
        value = readings.get(f"{platform}.{field}")
        return None if value is None else float(value)

    numerator_parts = [
        value
        for field in ENGAGEMENT_NUMERATOR_FIELDS
        if (value := latest(field)) is not None
    ]
    denominator = latest(ENGAGEMENT_BASIS_REACH)
    basis = ENGAGEMENT_BASIS_REACH
    if denominator is None:
        denominator = latest(ENGAGEMENT_BASIS_IMPRESSIONS)
        basis = ENGAGEMENT_BASIS_IMPRESSIONS
    has_denominator = denominator is not None and denominator > 0

    reach = latest(ENGAGEMENT_BASIS_REACH)
    shares = latest("shares")
    saves = latest("saves")
    click_count = 0 if clicks is None else int(clicks)

    return {
        "reach": reach,
        "engagement_rate": (
            (sum(numerator_parts) / denominator) if has_denominator else None
        ),
        "engagement_basis": basis if has_denominator else None,
        "shares_rate": (
            (shares / denominator)
            if has_denominator and shares is not None
            else None
        ),
        "saves_rate": (
            (saves / denominator)
            if has_denominator and saves is not None
            else None
        ),
        "clicks": click_count,
        # CTR is clicks over REACH specifically -- never the impressions
        # fallback, which would be a different statistic under the same key.
        "ctr": (
            (click_count / reach) if reach is not None and reach > 0 else None
        ),
        "watch_time": latest("ig_reels_avg_watch_time"),
        # Per-post follow attribution (instagram.follows) -- the per-post
        # follower signal, collected daily and previously surfaced nowhere.
        "follows": latest("follows"),
    }


def published_post_rows(
    conn: psycopg.Connection, *, asset_id: int | None = None, limit: int = 100
) -> list[dict]:
    """
    Every post this system has PUT ON A PLATFORM, newest first. One statement.

    The operator asked for a surface showing "all the posts that the system is
    posting", and `publications` is the right spine for it rather than
    `content_items`: an item is something the calendar planned, and most of them
    are plans. A publication is a thing that exists in the world under the
    brand's name, which is what somebody opening this page wants to count.

    FAILED AND PENDING ROWS ARE INCLUDED, deliberately. `publications` carries a
    `status`, and a page listing only `published` rows would report a clean feed
    on a day when half the attempts failed -- the same class of lie
    `dashboard/routes/health.py` exists to prevent, where an absence of findings
    and an absence of checking render identically. The status travels with each
    row so the template can say which is which.

    LEFT JOIN on `content_variants`, because the caption and the image belong to
    the selected variant and a hand-written submit
    (`ops/submit.py::run_submit`) creates one while a recovered or failed
    publication may have none. An INNER JOIN would silently drop exactly the
    rows an operator is looking for when something has gone wrong.

    `asset_id=None` is the whole portfolio, matching every other reader here.
    One statement rather than a lookup per row: Supabase is across the network
    and per-row chatter is the cost model this project was told to design
    around (D-03).

    EACH ROW ALSO CARRIES WHAT WAS MEASURED, at read time, from rows that
    already exist: the latest reading of every metric (one jsonb per
    publication, so the statement count does not change), the bot-excluded
    first-party click count (migration 020 -- written by `site/api/g.js`,
    and before this read by NOTHING), and the Python-side derivations
    `_engagement_summary` documents: engagement rate with its basis label,
    shares-rate, saves-rate, CTR, Reels watch time, per-post follows.

    REQ-004, stated plainly because these numbers render before windows
    close: these are LATEST readings for a REPORTING surface. An early read
    may inform safety and reporting -- REQ-004 says so explicitly -- and
    nothing here is scored, ranked, or fed to the learner; the scoring path
    reads its own as-of values behind the maturation gate.
    """
    rows = conn.execute(
        """
        SELECT p.id,
               p.content_item_id,
               p.platform_post_id,
               p.status,
               p.ai_disclosed,
               p.published_at,
               p.error,
               p.metrics_state,
               c.platform,
               c.handle,
               a.slug,
               i.kind,
               i.uuid::text,
               v.caption_text,
               v.asset_path,
               at.format,
               at.topic_cluster,
               at.hook_type,
               i.is_exploration,
               mt.metrics,
               lk.clicks,
               oc.audience_comments
          FROM publications p
          JOIN channels c ON c.id = p.channel_id
          JOIN content_items i ON i.id = p.content_item_id
          JOIN assets a ON a.id = i.asset_id
          LEFT JOIN content_variants v
                 ON v.content_item_id = i.id AND v.is_selected
          LEFT JOIN content_attributes at ON at.content_item_id = i.id
          LEFT JOIN LATERAL (
              SELECT jsonb_object_agg(latest.metric_name, latest.value)
                     AS metrics
                FROM (
                    SELECT DISTINCT ON (m.metric_name) m.metric_name, m.value
                      FROM metrics_timeseries m
                     WHERE m.publication_id = p.id
                     ORDER BY m.metric_name, m.collected_at DESC, m.id DESC
                ) latest
          ) mt ON true
          LEFT JOIN LATERAL (
              SELECT count(*) AS clicks
                FROM link_clicks lc
               WHERE lc.post_uuid = i.uuid::text
                 AND lc.user_agent_family IS DISTINCT FROM 'bot'
          ) lk ON true
          LEFT JOIN LATERAL (
              SELECT count(*) AS audience_comments
                FROM own_post_comments opc
               WHERE opc.publication_id = p.id
          ) oc ON true
         WHERE (%s::bigint IS NULL OR i.asset_id = %s::bigint)
         ORDER BY p.published_at DESC NULLS LAST, p.id DESC
         LIMIT %s
        """,
        (asset_id, asset_id, limit),
    ).fetchall()
    return [
        {
            "id": int(r[0]),
            "content_item_id": int(r[1]),
            "platform_post_id": r[2],
            "status": r[3],
            "ai_disclosed": bool(r[4]),
            "published_at": r[5],
            "error": r[6],
            "metrics_state": r[7],
            "platform": r[8],
            "handle": r[9],
            "asset_slug": r[10],
            "kind": r[11],
            "content_uuid": r[12],
            "caption": r[13],
            "asset_path": r[14],
            "format": r[15],
            "topic_cluster": r[16],
            "hook_type": r[17],
            "is_exploration": bool(r[18]),
            # THE PUBLISHED BYTES, not the local file.
            #
            # `routes/posts.py` refuses to serve `asset_path`, and it is right
            # to: that is a path on this machine, and rendering arbitrary paths
            # off a column would be a file-read primitive reachable by anything
            # on the tailnet (D-57), keyed on a value the pipeline writes.
            #
            # This is the other thing entirely. `public_url_for` is a local
            # string construction over (project URL, bucket, key) with no
            # network call and no filesystem access, and the object it names is
            # the one the platform itself is serving -- D-35 makes the key the
            # content uuid with nothing in between. So the dashboard shows
            # exactly what was published, from the same public bucket the post
            # points at, and adds no read surface at all.
            #
            # It can 404 for a row whose upload never ran (a refused or
            # recovered publication). The template treats a broken image as
            # missing rather than as an error, because that row is precisely
            # the one an operator opened this page to look at.
            "media_url": _public_media_url(r[12]),
            # What was measured, latest-read, derived in one documented
            # place. REPORTING ONLY (REQ-004's permitted early read) -- the
            # scorer computes its own as-of values behind the maturation gate.
            **_engagement_summary(r[8], r[19], r[20], r[21]),
        }
        for r in rows
    ]


#: The operator's Facebook growth guide's boost rule, all three numbers in one
#: place and all three [M -- OPERATOR-SUPPLIED, no platform source]: a post
#: 24-72 hours old whose flat engagement rate (interactions / reach) clears 6%
#: is worth considering for a MANUAL boost in Meta Ads Manager. The 6% is the
#: operator's threshold from their own guide, not a measured constant of this
#: system and not platform documentation -- it is marked [M] and lives here so
#: changing it is one edit with this sentence attached.
BOOST_CANDIDATE_MIN_AGE_HOURS = 24
BOOST_CANDIDATE_MAX_AGE_HOURS = 72
BOOST_CANDIDATE_MIN_ENGAGEMENT_RATE = 0.06


def boost_candidate_rows(
    conn: psycopg.Connection, *, asset_id: int | None = None
) -> list[dict]:
    """
    Posts 24-72h old whose flat engagement rate clears the operator's bar --
    candidates for MANUAL boosting in Meta Ads Manager. Read-only.

    WHY AN EARLY READ IS ALLOWED HERE, in REQ-004's own words: "an earlier
    reading may trigger a safety pull, never a strategy change" -- and its
    verification contract extends the permitted uses to safety and REPORTING.
    This surface is reporting for a HUMAN decision about paid distribution:
    it scores nothing, writes nothing, changes no strategy, and feeds no
    learner. The 24-72h window exists precisely BECAUSE boosting is
    time-sensitive in a way maturation-gated scoring can never serve -- by
    window close the boost moment is gone.

    NO AUTOMATED SPEND, structurally: this module is a pure read (its own
    docstring's rule), there is no spend path to call from here, and the
    output is a list an operator looks at. The rate is the FLAT
    interactions-over-reach figure the operator's guide defines -- deliberately
    the same numerator vocabulary as `learning.scoring` (imported) so the
    number on this list and the number the scorer later persists cannot
    disagree about what an interaction is.

    Facebook and Instagram only: the threshold comes from a Facebook growth
    guide and Meta Ads Manager is where the manual action happens; applying
    it to TikTok would stretch an [M] number across a platform it was never
    written about.
    """
    rows = conn.execute(
        """
        SELECT p.id,
               p.published_at,
               c.platform,
               c.handle,
               a.slug,
               i.kind,
               v.caption_text,
               mt.metrics,
               oc.audience_comments
          FROM publications p
          JOIN channels c ON c.id = p.channel_id
          JOIN content_items i ON i.id = p.content_item_id
          JOIN assets a ON a.id = i.asset_id
          LEFT JOIN content_variants v
                 ON v.content_item_id = i.id AND v.is_selected
          LEFT JOIN LATERAL (
              SELECT jsonb_object_agg(latest.metric_name, latest.value)
                     AS metrics
                FROM (
                    SELECT DISTINCT ON (m.metric_name) m.metric_name, m.value
                      FROM metrics_timeseries m
                     WHERE m.publication_id = p.id
                     ORDER BY m.metric_name, m.collected_at DESC, m.id DESC
                ) latest
          ) mt ON true
          LEFT JOIN LATERAL (
              SELECT count(*) AS audience_comments
                FROM own_post_comments opc
               WHERE opc.publication_id = p.id
          ) oc ON true
         WHERE p.status = 'published'
           AND c.platform IN ('facebook', 'instagram')
           AND p.published_at IS NOT NULL
           AND p.published_at <= now() - make_interval(hours => %s)
           AND p.published_at >  now() - make_interval(hours => %s)
           AND (%s::bigint IS NULL OR i.asset_id = %s::bigint)
         ORDER BY p.published_at DESC, p.id DESC
        """,
        (
            BOOST_CANDIDATE_MIN_AGE_HOURS,
            BOOST_CANDIDATE_MAX_AGE_HOURS,
            asset_id,
            asset_id,
        ),
    ).fetchall()

    out: list[dict] = []
    for r in rows:
        summary = _engagement_summary(r[2], r[7], None, r[8])
        rate = summary["engagement_rate"]
        # A post with no denominator yet CANNOT clear the bar -- it is left
        # off the list rather than shown with an invented rate. The threshold
        # is >= on purpose: the guide says "clears 6%", and a candidate list
        # that silently excluded exactly-6% would be a different rule.
        if rate is None or rate < BOOST_CANDIDATE_MIN_ENGAGEMENT_RATE:
            continue
        out.append(
            {
                "publication_id": int(r[0]),
                "published_at": r[1],
                "platform": r[2],
                "handle": r[3],
                "asset_slug": r[4],
                "kind": r[5],
                "caption": r[6],
                "engagement_rate": rate,
                "engagement_basis": summary["engagement_basis"],
                "reach": summary["reach"],
                "threshold": BOOST_CANDIDATE_MIN_ENGAGEMENT_RATE,
            }
        )
    return out


def sandbox_advisory_rows(
    conn: psycopg.Connection, *, asset_id: int | None = None, limit: int = 25
) -> list[dict]:
    """
    What the synthetic audience said about each post, newest first.

    One row per VARIANT that was judged, carrying the panel's summary, whether
    it blocked the post (D-69), and every persona's own verdict and reason.

    DEDUPLICATED, and this is not a nicety. `run_sandbox` persists per persona
    as it goes, so a variant whose stage died mid-panel and was RESUMED gets a
    second set of rows -- variant 11 carries 26 for a fifteen-persona panel.
    Averaging over both sets would silently double-count whichever personas ran
    twice and would report a panel size that never existed. `DISTINCT ON
    (persona_ordinal)` newest-first keeps the judgement each persona actually
    finished with, and `attempts` reports how many sets were found so the page
    can say a variant was judged twice rather than pretending it was not.

    The persona's REASON is the point of the page -- "their feedback", in the
    operator's words -- so it travels with the verdict rather than being
    summarised away. It lives in `detail_json`, which also carries the persona's
    own attributes; both are returned as-is.

    Two queries, not one per post: the aggregate and the per-persona rows are
    different shapes and joining them would repeat every aggregate field fifteen
    times across the wire. Over a networked Postgres that is the cost model this
    project was told to design around (D-03).
    """
    variants = conn.execute(
        """
        SELECT v.id,
               v.content_item_id,
               v.caption_text,
               v.is_selected,
               v.qa_json -> 'sandbox_block' AS block,
               i.kind,
               i.status,
               at.format,
               at.topic_cluster,
               a.slug,
               sv.verdict,
               sv.rank_score,
               sv.persona_version,
               sv.predicted_at
          FROM sandbox_verdicts sv
          JOIN content_variants v ON v.id = sv.content_variant_id
          JOIN content_items i ON i.id = v.content_item_id
          JOIN assets a ON a.id = i.asset_id
          LEFT JOIN content_attributes at ON at.content_item_id = i.id
         WHERE sv.persona_ordinal IS NULL
           AND (%s::bigint IS NULL OR i.asset_id = %s::bigint)
         ORDER BY sv.predicted_at DESC, v.id DESC
         LIMIT %s
        """,
        (asset_id, asset_id, limit),
    ).fetchall()
    if not variants:
        return []

    variant_ids = [int(r[0]) for r in variants]

    # DISTINCT ON keeps one row per persona -- the newest, which is the verdict
    # that persona actually finished with on the run that completed.
    persona_rows = conn.execute(
        """
        SELECT DISTINCT ON (content_variant_id, persona_ordinal)
               content_variant_id, persona_ordinal, verdict, rank_score,
               detail_json
          FROM sandbox_verdicts
         WHERE persona_ordinal IS NOT NULL
           AND content_variant_id = ANY(%s)
         ORDER BY content_variant_id, persona_ordinal, predicted_at DESC, id DESC
        """,
        (variant_ids,),
    ).fetchall()

    # How many SETS of persona rows exist per variant. More than one means the
    # panel ran twice for that variant -- a resumed stage -- and the page says
    # so rather than leaving a reader to wonder why the numbers look odd.
    attempt_rows = conn.execute(
        """
        SELECT content_variant_id, max(seen) FROM (
            SELECT content_variant_id, persona_ordinal, count(*) AS seen
              FROM sandbox_verdicts
             WHERE persona_ordinal IS NOT NULL
               AND content_variant_id = ANY(%s)
             GROUP BY 1, 2
        ) counted GROUP BY 1
        """,
        (variant_ids,),
    ).fetchall()
    attempts = {int(r[0]): int(r[1]) for r in attempt_rows}

    by_variant: dict[int, list[dict]] = {vid: [] for vid in variant_ids}
    for row in persona_rows:
        detail = row[4] if isinstance(row[4], dict) else {}
        by_variant.setdefault(int(row[0]), []).append(
            {
                "ordinal": int(row[1]),
                "verdict": row[2],
                "rank_score": float(row[3]) if row[3] is not None else None,
                "reason": detail.get("reason"),
                "persona": detail.get("persona") or {},
            }
        )

    out: list[dict] = []
    for r in variants:
        vid = int(r[0])
        personas = by_variant.get(vid, [])
        block = r[4] if isinstance(r[4], dict) else None
        out.append(
            {
                "variant_id": vid,
                "content_item_id": int(r[1]),
                "caption": r[2],
                "is_selected": bool(r[3]),
                "blocked": bool(block),
                "block": block,
                "kind": r[5],
                "item_status": r[6],
                "format": r[7],
                "topic_cluster": r[8],
                "asset_slug": r[9],
                "verdict": r[10],
                "rank_score": float(r[11]) if r[11] is not None else None,
                "persona_version": r[12],
                "judged_at": r[13],
                "personas": personas,
                "n_reject": sum(1 for p in personas if p["verdict"] == "reject"),
                "n_personas": len(personas),
                "attempts": attempts.get(vid, 1),
            }
        )
    return out


def strategy_cascade_rows(
    conn: psycopg.Connection, *, asset_id: int | None = None, limit: int = 8
) -> list[dict]:
    """
    Each strategy cascade RUN: what was written at every level, and who blocked it.

    Grouped by `run_id` rather than listed flat, because a cascade is one
    decision taken at four levels -- portfolio, asset and one channel row per
    channel -- and reading those as four independent strategies is how somebody
    concludes the system has eight strategies when it has had two cascades.

    THE CRITIQUE IS THE POINT, and it lives somewhere non-obvious: the round's
    verdicts are in `pipeline_stages.output_json` for the run's
    `strategy_critique` stage, not in a column on `strategies`. Nothing rendered
    them, so the only way to read why a strategy never activated was to query
    JSON by hand. That is the gap this page closes -- `status` says `draft` and
    the reason sits one join away.

    Every level's `constraints_json` and `hypotheses_json` travel too.
    `hypotheses` first in the template for REQ-011's reason: it is the
    disconfirmable claim, the part that can turn out to be wrong.
    """
    runs = conn.execute(
        """
        SELECT DISTINCT s.run_id, max(s.created_at) AS at
          FROM strategies s
         WHERE s.run_id IS NOT NULL
           AND (%s::bigint IS NULL OR s.asset_id = %s::bigint)
         GROUP BY s.run_id
         ORDER BY at DESC
         LIMIT %s
        """,
        (asset_id, asset_id, limit),
    ).fetchall()
    if not runs:
        return []

    run_ids = [int(r[0]) for r in runs]

    levels = conn.execute(
        """
        SELECT s.run_id, s.id, s.level, s.channel_id, s.status,
               s.created_by_agent, s.created_at, s.constraints_json,
               s.hypotheses_json, s.evidence_refs, c.platform, c.handle
          FROM strategies s
          LEFT JOIN channels c ON c.id = s.channel_id
         WHERE s.run_id = ANY(%s)
         ORDER BY s.run_id DESC, s.id
        """,
        (run_ids,),
    ).fetchall()

    # The critique round hangs off the RUN, not off any one strategy row.
    critiques = conn.execute(
        """
        SELECT run_id, output_json
          FROM pipeline_stages
         WHERE stage_name = 'strategy_critique'
           AND run_id = ANY(%s)
         ORDER BY id
        """,
        (run_ids,),
    ).fetchall()
    verdicts_by_run: dict[int, list[dict]] = {}
    for run_id, output in critiques:
        payload = output if isinstance(output, dict) else {}
        verdicts_by_run[int(run_id)] = list(payload.get("verdicts") or [])

    by_run: dict[int, list[dict]] = {rid: [] for rid in run_ids}
    for row in levels:
        by_run.setdefault(int(row[0]), []).append(
            {
                "id": int(row[1]),
                "level": row[2],
                "channel_id": None if row[3] is None else int(row[3]),
                "status": row[4],
                "created_by_agent": row[5],
                "created_at": row[6],
                "constraints": _as_mapping(row[7]),
                "hypotheses": _as_sequence(row[8]),
                "evidence_refs": _as_sequence(row[9]),
                "platform": row[10],
                "handle": row[11],
            }
        )

    out: list[dict] = []
    for run_id, at in runs:
        run_id = int(run_id)
        verdicts = verdicts_by_run.get(run_id, [])
        blocking = [v for v in verdicts if v.get("approves") is False]
        out.append(
            {
                "run_id": run_id,
                "created_at": at,
                "levels": by_run.get(run_id, []),
                "verdicts": verdicts,
                "blocking": blocking,
                # `approved` is False when ANY critic blocked, and None when no
                # critique round has completed for this run. Those are different
                # facts: "the critics said no" and "nobody has reviewed it" both
                # leave every level in `draft`, and a page that showed them the
                # same way would report a reviewed rejection where none happened.
                "approved": (None if not verdicts else not blocking),
                "activated": any(
                    level["status"] == "active" for level in by_run.get(run_id, [])
                ),
            }
        )
    return out


def _as_mapping(value: Any) -> dict:
    """JSONB as a dict, whatever the adapter returned."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_sequence(value: Any) -> list:
    """JSONB as a list, whatever the adapter returned."""
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def channel_frequency_rows(
    conn: psycopg.Connection,
    *,
    asset_id: int | None = None,
    channel_id: int | None = None,
) -> list[dict]:
    """
    Each channel's CASCADE frequency and its override, as two separate numbers.

    D-63.2: never collapsed into one "posts per week". A single figure cannot
    distinguish "the strategy chose 3" from "the strategy chose 7 and an
    operator overrode it to 3", and that is exactly the question somebody
    looking at a short week is asking.

    The cascade value is read from the channel's most recent strategy row --
    `constraints_json -> 'posts_per_week'` -- because that is where the SMM put
    it and `plan_from_constraints` is the only other reader. `None` means no
    channel strategy exists yet, which is a real state for a channel added
    between cascades and is NOT the same as a strategy asking for zero.

    The override's AGE travels rather than a formatted string: Plan 09-05's
    `FrequencyOverride` deliberately stores no age because "an age computed at
    write time is wrong by the time anybody reads it", so it is computed here,
    at render time, from `created_at`.
    """
    rows = conn.execute(
        """
        SELECT c.id, c.platform, c.handle, c.autonomy_level, c.status,
               a.slug,
               (
                 SELECT (s.constraints_json ->> 'posts_per_week')::int
                   FROM strategies s
                  WHERE s.channel_id = c.id AND s.level = 'channel'
                  ORDER BY s.created_at DESC, s.id DESC
                  LIMIT 1
               ) AS cascade_posts_per_week,
               f.id, f.posts_per_week, f.reason, f.author, f.created_at,
               now() - f.created_at AS override_age
          FROM channels c
          JOIN assets a ON a.id = c.asset_id
          LEFT JOIN LATERAL (
                 SELECT o.id, o.posts_per_week, o.reason, o.author, o.created_at
                   FROM frequency_overrides o
                  WHERE o.channel_id = c.id
                  ORDER BY o.created_at DESC, o.id DESC
                  LIMIT 1
          ) f ON TRUE
         WHERE (%s::bigint IS NULL OR c.asset_id = %s::bigint)
           AND (%s::bigint IS NULL OR c.id = %s::bigint)
         ORDER BY c.id
        """,
        (asset_id, asset_id, channel_id, channel_id),
    ).fetchall()
    return [
        {
            "channel_id": int(r[0]),
            "platform": r[1],
            "handle": r[2],
            "autonomy_level": r[3],
            "status": r[4],
            "asset_slug": r[5],
            "cascade_posts_per_week": None if r[6] is None else int(r[6]),
            "override_id": None if r[7] is None else int(r[7]),
            "override_posts_per_week": None if r[8] is None else int(r[8]),
            "override_reason": r[9],
            "override_author": r[10],
            "override_created_at": r[11],
            "override_age": r[12],
            # What the calendar will actually build. The fallback lives here and
            # in `run_calendar`, and both read the same override row, so a page
            # cannot show one number while the calendar sizes to another.
            "effective_posts_per_week": (
                int(r[8]) if r[8] is not None
                else (None if r[6] is None else int(r[6]))
            ),
        }
        for r in rows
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
    # "Belongs to it" is an id RANGE, not a timestamp window, and that is the
    # only correct reading. `ops.health.check_health` writes its findings FIRST
    # and its `health.checked` marker LAST, so a run's findings are exactly the
    # `health.finding` rows between the previous marker and the latest one.
    #
    # A `ts > now() - interval` window would be wrong twice: it would sweep in
    # the previous run's findings on a fast cadence, and it would return NOTHING
    # for a system whose last check was yesterday -- which a panel renders as
    # all-clear, the precise failure the health view exists to prevent.
    #
    # ZERO ROWS MEANS NEVER CHECKED. One row with a NULL finding means checked
    # with nothing wrong. Both states come back from the same statement, so a
    # reader cannot get one of them from a stale connection and disagree with
    # itself.
    rows = conn.execute(
        """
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
    ).fetchall()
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
