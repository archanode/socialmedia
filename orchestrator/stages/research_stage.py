"""
Stage 1: research, as four resumable sub-stages on the production state machine.

    ingest  -> scrape -> score -> digest

Six plans of modules become one unattended weekly behaviour here. Nothing in
this file computes anything: every body is a call into a module that already
owns its own refusals, its own ledger row and its own tests. What this file adds
is SEQUENCE, DURABILITY and HONESTY ABOUT WHAT DID NOT RUN.

A deterministic workflow, not deliberation
-------------------------------------------
CLAUDE.md is explicit that multi-agent deliberation belongs to stages 1-2 as
CADENCE (weekly/monthly), not as control flow. This body is a fixed list of
named calls. The two model calls reachable from here -- `research/tagging.py`'s
Haiku classifier and `research/selector_heal.py`'s repair -- are both
schema-caged, both ledgered before the call, and both bounded by
`max_budget_usd` at their own call sites (04-02, 04-04). No agent loop opens
anywhere in this module and none may be added: the weekly cost of this stage has
to be a function of the source count, not of how interesting a model finds the
data.

Why FOUR stages and not one
-----------------------------
`pipeline_stages.status` is the resume cursor, so a stage boundary is the only
place a crash can be resumed from. One 'research' stage would mean a reboot
during tagging re-ran every fetch, re-spent the Haiku budget, and re-paged the
operator. Four boundaries put the granularity where the expensive and the
externally-visible work actually is. The bodies are individually idempotent as
well (day-idempotent snapshots, `ON CONFLICT DO NOTHING` inserts, tagging that
only selects untagged rows), so re-entering an INTERRUPTED stage is safe -- the
stage boundary bounds the waste, the bodies bound the damage.

Degrading loudly is the whole design
--------------------------------------
Three of the four sources this stage reads are gated on something an operator
has not bought or created yet -- a residential proxy, a YouTube API key, and
(for outlier scoring) a governance number. The failure mode that matters is not
"the run dies"; it is "the run succeeds and the digest looks like a quiet week".
So every source that cannot run writes a `research.source_unavailable` or
`research.scrape_skipped` event AND appears in the stage's `output_json` AND is
rendered into the digest as an explicitly skipped source. A degraded run has to
LOOK degraded in the one artefact the operator actually reads.

The one refusal that is NOT degraded: `ScoringConfigNotSet`. An unset
`competitor_median_min_n` is an operator item, not a dead source -- there is
nothing to wait for and nothing to route around, so it propagates, fails the
stage, dead-letters and pages. Swallowing it would mean the outlier section is
empty every week forever with an explanation nobody ever reads.

REQ-017's weekly canary
-------------------------
`run_selector_canary` exercises EVERY selector in `selector_store` once per
scrape stage, whether or not a competitor queued that template, and routes a
canary failure into the SAME `heal_selector` call a production failure takes --
same function, same bound, same store. The canary persists nothing: it is a
check on the selector, not an ingest, and a canary that wrote rows would make
"is this selector still good?" and "did we scrape this week?" the same question.

REQ-003
--------
Nothing here likes, follows, comments or DMs. The scrape sub-stage launches a
worker that fetches public pages and returns bytes; the AST scan in
`tests/test_scrape_ingest.py` and 04-03's package-wide absence scan both still
hold over everything this stage can reach.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from typing import Any, Callable, Mapping, Sequence

from db.client import log_event
from strategy.directives import research_industry_id_for, research_terms_for
from notify import NotifierNotConfigured, NullNotifier, build_notifier
from orchestrator.state_machine import PIPELINES, STAGE_REGISTRY
from research.creative_center import CreativeCenterUnavailable, snapshot_trends
from research.digest import SCRAPE_SOURCE, SkippedSource, deliver_digest
from research.egress import probe_egress_ip, publisher_egress_ip
from research.identity import (
    IdentityIsolationUnverifiable,
    IdentityIsolationViolation,
    check_egress_isolation,
)
from research.scoring import compute_outlier_scores
from research.scrape_ingest import (
    ScrapeJob,
    build_worker_spec,
    ingest_competitor_posts,
    read_proxy_url,
)
from research.selector_heal import HealAttempts, HealRejected, heal_selector
from research.selectors import (
    TEMPLATES,
    OutcomeKind,
    extract,
    load_selector,
    seed_default_selectors,
)
from research.tagging import TAGGING_SOURCE, TaggingUnavailable, tag_posts
from research.worker_launch import launch_scrape_job
from research.instagram_graph import (
    InstagramGraphUnavailable,
    ingest_instagram_competitors,
)
from research.youtube import YouTubeUnavailable, ingest_youtube_competitors

logger = logging.getLogger(__name__)

#: The `pipeline_runs.pipeline_type` these stages belong to.
PIPELINE_TYPE = "research"

#: The stage names, PREFIXED.
#:
#: `STAGE_REGISTRY` is one flat namespace shared by every pipeline in the
#: system, and `ingest` / `score` / `digest` are exactly the words Phase 5's
#: strategy cascade and Phase 6's learning loop will want next. A collision
#: there would not raise -- the later module's registration would simply
#: overwrite this one at import time, and research runs would start executing a
#: strategy body with no error anywhere. Prefixing costs nothing and removes the
#: whole class.
STAGE_INGEST = "research_ingest"
STAGE_SCRAPE = "research_scrape"
STAGE_SCORE = "research_score"
STAGE_DIGEST = "research_digest"

#: In order. `create_run` writes one `pipeline_stages` row per name, and
#: `resume_run` walks them by id, so this list IS the pipeline.
STAGE_NAMES = [STAGE_INGEST, STAGE_SCRAPE, STAGE_SCORE, STAGE_DIGEST]

#: The weekly cadence, as a cron trigger rather than an interval.
#:
#: Cron for `job:backup`'s reason -- an interval counts from process start, so a
#: service restarting every few hours (NSSM's AppExit Restart during a bad
#: patch) would never reach a 7-day interval and would silently never run.
#:
#: Monday 07:00 LOCAL, and both halves are deliberate. Monday because a research
#: digest is an input to the week's decisions and is worth nothing delivered on
#: Friday evening. 07:00 because the last thing this stage does is page a phone,
#: and a pager that fires at 03:00 is a pager that gets muted -- the run is not
#: time-critical, so it is scheduled for when a human can read it.
RESEARCH_DAY_OF_WEEK = "mon"
RESEARCH_HOUR = 7
RESEARCH_MINUTE = 0

#: The exact reason the scrape sub-stage records when no residential proxy is
#: stored. Keyed off `research.identity.PROXY_URL_ENTRY` so this string, the
#: skip reason on 04-03's live egress test, and `ops/store_secret.py --list`
#: all name the same secret. A skip whose reason is not an instruction is a skip
#: nobody ever acts on.
SCRAPE_SKIP_REASON_CODE = "no_proxy_configured"


def _scrape_skip_detail() -> str:
    from research.identity import PROXY_URL_ENTRY

    return (
        f"Competitor scraping did NOT run: no residential proxy is stored under "
        f"the secrets entry {PROXY_URL_ENTRY!r}, and REQ-013 forbids opening a "
        f"browser session without one for ANY target. Store one with "
        f"`python -m ops.store_secret {PROXY_URL_ENTRY}` and this "
        f"sub-stage activates with no code change. Until then the competitor "
        f"sections rest on API-tier ingest only -- this is a missing purchase, "
        f"not a quiet week."
    )


def _egress_skip_detail(exc: Exception, proxy_url: str) -> str:
    """
    Why the scrape refused after a proxy WAS configured -- three outcomes, three
    operator responses, in the shape `db/spend_guard.py` established.
    """
    from research.egress import IP_ECHO_URL
    from research.identity import IdentityIsolationUnverifiable, proxy_host

    host = proxy_host(proxy_url)
    if isinstance(exc, IdentityIsolationUnverifiable):
        return (
            f"Competitor scraping did NOT run: REQ-013 clause 1 could not be "
            f"MEASURED ({getattr(exc, 'reason', 'unverifiable')}). A residential "
            f"proxy IS configured ({host}), so this is not a missing purchase -- "
            f"the egress comparison against {IP_ECHO_URL} did not complete, and "
            f"an unmeasured egress is refused rather than assumed isolated. "
            f"{exc}"
        )
    return (
        f"Competitor scraping did NOT run and this is a LIVE REQ-013 BREACH: the "
        f"scraper's egress through {host} and the publisher's are the SAME "
        f"address. Platforms cluster on IP and can quarantine everything behind "
        f"a flagged one, which on this system means the revenue account. Do not "
        f"re-enable the scrape by retrying; fix the pool. {exc}"
    )


#: The SENTINEL meaning "read this asset's own terms from its record".
#:
#: WHAT THIS REPLACED, 2026-09-16. This was a literal tuple -- `("gin rummy",
#: "card games", "rummy")` -- seeded on 2026-09-11 off
#: `config/assets/ginrummysuper.yaml` when gin rummy was the only asset there
#: was. It is a module constant, so the research tick applied it to EVERY
#: asset. Driving the tick across both assets printed the proof twice: word
#: match, a WORD game, corroborating its trends against "gin rummy".
#:
#: It was inert only because `research/trends.py`'s egress gate refuses without
#: a residential proxy, so the three terms degraded to honest skips. The moment
#: competitor research is switched on by any route, the wrong-product
#: corroboration becomes real findings in the wrong asset's CMO prompt.
#:
#: Terms now come from `strategy.directives.research_terms_for`, which reads
#: the asset's OWN `research_terms` block. An asset with none records a skip
#: naming itself rather than borrowing another asset's market -- see that
#: function for why the fallback is the defect rather than the safety net.
#:
#: This is still `research/trends.py`'s single sanctioned hook site (named in
#: `tests/test_trends.py::ALLOWED_IMPORTERS`).
TRENDS_TERMS_FROM_ASSET_RECORD = object()


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _run_asset_id(conn: Any, run_id: int) -> int | None:
    row = conn.execute(
        "SELECT asset_id FROM pipeline_runs WHERE id = %s", (run_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"no pipeline_runs row with id {run_id}")
    return row[0]


def _require_asset_id(conn: Any, run_id: int, asset_id: int | None) -> int:
    resolved = asset_id if asset_id is not None else _run_asset_id(conn, run_id)
    if resolved is None:
        raise LookupError(
            f"pipeline_runs {run_id} has no asset_id. Research is scored, "
            f"tagged and digested PER ASSET -- competitors, the spend ledger "
            f"and the digest's own-performance section are all keyed by it. An "
            f"unattributed research run has no roster to read and no operator "
            f"to deliver to."
        )
    return int(resolved)


def _record_unavailable(
    conn: Any,
    outcome: dict[str, Any],
    source: str,
    reason: str,
    detail: str,
) -> None:
    """
    A source that could not run. Loud in three places, on purpose.

    The event is what an operator queries in the morning; `output_json` is what
    the digest stage reads back after a crash and a resume; the digest is what
    reaches the phone. Any one of the three alone is a record that can be missed
    -- and the failure being defended against here is precisely a degraded run
    that nobody notices for a month.
    """
    outcome.setdefault("skipped_sources", []).append(
        {"source": source, "reason": reason, "detail": detail}
    )
    log_event(
        conn,
        "research.source_unavailable",
        source=source,
        reason=reason,
        detail=detail,
    )
    logger.warning("research source unavailable: %s (%s)", source, reason)


# ---------------------------------------------------------------------------
# 1. ingest -- the API tier: nothing bought, nothing opened
# ---------------------------------------------------------------------------


def run_ingest(
    run_id: int,
    stage_id: int,
    conn: Any,
    *,
    asset_id: int | None = None,
    snapshot: Callable[..., Any] | None = None,
    youtube: Callable[..., Any] | None = None,
    instagram: Callable[..., Any] | None = None,
    trends_terms: Sequence[str] | Any = TRENDS_TERMS_FROM_ASSET_RECORD,
    trends_snapshot: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """
    Creative Center, YouTube and (optionally) Google Trends into the database.

    A dead source DEGRADES the digest; it does not kill the stage. That is the
    opposite of the score stage's posture and the difference is whether waiting
    helps: a rate-limited Creative Center will answer next week, so failing the
    run over it would trade one missing section for four. Each refusal is
    recorded rather than swallowed -- `research.source_unavailable`, plus an
    entry the digest stage renders.

    Every seam is a parameter with a PRODUCTION default. There is no test-mode
    branch anywhere in this file: a branch is where the tested path and the real
    path begin to disagree.
    """
    asset_id = _require_asset_id(conn, run_id, asset_id)
    fetch_trends = snapshot if snapshot is not None else snapshot_trends
    fetch_youtube = youtube if youtube is not None else ingest_youtube_competitors
    fetch_instagram = (
        instagram if instagram is not None else ingest_instagram_competitors
    )

    outcome: dict[str, Any] = {"asset_id": asset_id, "sources": {}}

    # -- TikTok Creative Center: anonymous, free, needs nothing bought --------
    #
    # `industry_id` IS PASSED EXPLICITLY, ALWAYS. `snapshot_trends` still
    # defaults to GAMES_INDUSTRY_ID for direct and manual calls, and this
    # production path never relies on that default -- a module-level default
    # that is right for every asset that exists today is the exact shape of
    # the bug that put gin rummy tactics in a word game (6a9cf95) and gin
    # rummy search terms in its research (b21360f). A tripwire test asserts
    # this call site keeps naming the argument.
    industry_id = research_industry_id_for(conn, asset_id=asset_id)
    if industry_id is None:
        # Named, not silent, and NOT defaulted to Games -- `research_terms_for`
        # made this same call for the same reason. An unfiltered feed returns
        # the three most popular hashtags on all of TikTok, and a Games feed
        # for a non-game asset is the defect being closed here, not the safe
        # fallback.
        slug_row = conn.execute(
            "SELECT slug FROM assets WHERE id = %s", (asset_id,)
        ).fetchone()
        _record_unavailable(
            conn,
            outcome,
            source=f"creative_center:{slug_row[0] if slug_row else asset_id}",
            reason="NoResearchIndustryIdDeclared",
            detail=(
                "no `research_industry_id` in this asset's record, so there is "
                "no industry to narrow the trend feed to. Add one to "
                "config/assets/<slug>.yaml as an UNQUOTED int (games are "
                "25000000000, verified live 2026-09-16). Borrowing another "
                "asset's industry is what this refusal exists to prevent."
            ),
        )
        result = None
    else:
        try:
            result = fetch_trends(conn, industry_id=industry_id)
        except CreativeCenterUnavailable as exc:
            _record_unavailable(
                conn,
                outcome,
                "creative_center",
                type(exc).__name__,
                str(exc),
            )
        else:
            outcome["sources"]["creative_center"] = {
                "fetched": result.fetched,
                "written": len(result.written_ids),
                "skipped_existing": len(result.skipped_existing),
                "refused": len(result.refused),
                "empty": result.empty,
            }

    # -- YouTube Data API: needs a key the operator has not created ----------
    try:
        yt = fetch_youtube(conn, asset_id=asset_id)
    except YouTubeUnavailable as exc:
        # Covers the missing key (`get_api_key` refuses fail-closed), the quota
        # refusal, and every transport failure -- all of which are "no YouTube
        # rows this week" and none of which are "stop the research run".
        _record_unavailable(conn, outcome, "youtube", type(exc).__name__, str(exc))
    else:
        outcome["sources"]["youtube"] = {
            "channels_resolved": len(yt.channels_resolved),
            "unresolved": len(yt.unresolved),
            "written": len(yt.written_ids),
            "skipped_existing": len(yt.skipped_existing),
            "empty_channels": len(yt.empty_channels),
            "units_spent": yt.units_spent,
        }

    # -- Instagram Graph: SANCTIONED competitor reads, no proxy needed -------
    #
    # This is the source that ended the drought. `research_scrape` below has
    # refused every run since the system was built -- correctly, because
    # REQ-013 forbids a browser session without a residential proxy -- so
    # `competitor_posts` held zero rows and the outlier scoring downstream had
    # nothing to score. `business_discovery` is Meta's own authenticated read
    # of a business account's public media, so it needs no browser and no
    # proxy and violates no terms.
    try:
        ig = fetch_instagram(conn, asset_id)
    except InstagramGraphUnavailable as exc:
        # Covers the missing credential pair (`get_credentials` refuses
        # fail-closed), an expired page token, and app-level rate limits --
        # every one of which is "no Instagram rows this week" and none of which
        # is "stop the research run". A PER-COMPETITOR failure never reaches
        # here: the ingest records those against the competitor and continues.
        _record_unavailable(
            conn, outcome, "instagram_graph", type(exc).__name__, str(exc)
        )
    else:
        outcome["sources"]["instagram_graph"] = ig.as_output()

    # -- Google Trends: the optional corroborator, inert by default ----------
    if trends_terms is TRENDS_TERMS_FROM_ASSET_RECORD:
        trends_terms = research_terms_for(conn, asset_id=asset_id)
        if not trends_terms:
            # Named, not silent. A research run that corroborated against
            # another asset's terms would produce findings indistinguishable
            # from real ones; a skip that says which asset declared nothing is
            # the honest version of the same absence.
            slug_row = conn.execute(
                "SELECT slug FROM assets WHERE id = %s", (asset_id,)
            ).fetchone()
            _record_unavailable(
                conn,
                outcome,
                source=f"google_trends:{slug_row[0] if slug_row else asset_id}",
                reason="NoResearchTermsDeclared",
                detail=(
                    "no `research_terms` block in this asset's record, so "
                    "there is nothing to corroborate against. Add one to "
                    "config/assets/<slug>.yaml. Borrowing another asset's "
                    "terms is what this refusal exists to prevent."
                ),
            )
    if trends_terms:
        outcome["sources"]["google_trends"] = _run_trends(
            conn, terms=trends_terms, snapshot=trends_snapshot, outcome=outcome
        )

    log_event(
        conn,
        "research.ingest_completed",
        run_id=run_id,
        stage_id=stage_id,
        asset_id=asset_id,
        sources=outcome["sources"],
        skipped=[s["source"] for s in outcome.get("skipped_sources", [])],
    )
    return outcome


def _run_trends(
    conn: Any,
    *,
    terms: Sequence[str],
    snapshot: Callable[..., Any] | None,
    outcome: dict[str, Any],
) -> dict[str, Any]:
    """
    The single sanctioned Google Trends hook.

    Imported INSIDE the function, and that is not style. 04-05 shipped
    `research/trends.py` with a deliberately EMPTY, NAMED importer allowlist so
    that acquiring its first consumer would be a visible act in a diff rather
    than a drifting dependency. This is that act, kept as small as it can be: one
    call site, wrapped in its own degrade, reached only when the caller supplies
    terms. The module reads an endpoint Google has never documented and will
    break; nothing else in the research stage may depend on it.
    """
    from research.trends import TrendsUnavailable, snapshot_interest

    call = snapshot if snapshot is not None else snapshot_interest
    written: list[int] = []
    for term in terms:
        try:
            written += list(call(conn, term))
        except TrendsUnavailable as exc:
            _record_unavailable(
                conn,
                outcome,
                f"google_trends:{term}",
                type(exc).__name__,
                str(exc),
            )
    return {"terms": list(terms), "written": len(written)}


# ---------------------------------------------------------------------------
# 2. scrape -- the tier that needs a purchase, and says so when it has not one
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class CanaryOutcome:
    """One selector, checked against a live target once this run."""

    template_id: str
    status: str  # "ok" | "healed" | "dead_lettered" | "no_target"
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def scrape_jobs_for(conn: Any, asset_id: int) -> list[ScrapeJob]:
    """
    One profile/page job per competitor per handle-bearing platform:
    TikTok profiles and, since 2026-09-11, public Facebook Pages.

    THE FACEBOOK LANE IS THE ONE THAT MATTERS for the first asset, and it was
    the one that did not exist: `config/assets/ginrummysuper.yaml`'s own
    research concludes from two independent directions that Facebook is where
    this niche lives, its `tiktok_cohort` is explicitly EMPTY (zero of ~15
    competitors link a TikTok account), and yet this function queued TikTok
    jobs only -- so the competitor lane could not observe a single Gin Rummy
    Super competitor. A Facebook Page timeline is reachable logged-out from
    the page handle alone, the same shape as a TikTok profile, so it queues
    the same way.

    Handles come from `competitors.platform_handles` rows with
    `platform: "facebook"`, as BARE page names ("GinRummyPlus"), which
    `worker_scraper/facebook.py::page_url` expands; a full https URL on
    facebook.com also passes. TODO(operator/seeding -- not this module's
    file): the yaml records the verified pages (facebook.com/GinRummyPlus,
    facebook.com/rummyplus) but the seeded `competitors` rows must carry
    `{"platform": "facebook", "handle": "GinRummyPlus"}` entries before this
    lane queues anything -- until then it is loud-by-absence like every other
    unconfigured source.

    Instagram is still deliberately absent, and the absence is a FACT rather
    than an omission: `worker_scraper/instagram.py`'s reachable surface is the
    POST payload, and a post URL cannot be derived from a handle without
    parsing hrefs out of a fetched page -- which is exactly the derived-target
    pattern T-04-15 refuses to build. Instagram post targets are configuration
    this project does not have yet.

    That is precisely why the canary matters: without it the `instagram-post`
    selector would sit in the store for months, never executed, and its first
    execution would be during an incident.
    """
    from worker_scraper.facebook import JOB_NAME as FACEBOOK_JOB
    from worker_scraper.facebook import TEMPLATE_ID as FACEBOOK_TEMPLATE
    from worker_scraper.tiktok import JOB_NAME as TIKTOK_JOB
    from worker_scraper.tiktok import TEMPLATE_ID as TIKTOK_TEMPLATE

    lanes = (
        ("tiktok", TIKTOK_TEMPLATE, TIKTOK_JOB),
        ("facebook", FACEBOOK_TEMPLATE, FACEBOOK_JOB),
    )

    rows = conn.execute(
        "SELECT id, platform_handles FROM competitors WHERE asset_id = %s ORDER BY id",
        (asset_id,),
    ).fetchall()

    jobs: list[ScrapeJob] = []
    for competitor_id, handles in rows:
        for platform, template_id, job_name in lanes:
            targets = tuple(_handles_for(handles, platform))
            if not targets:
                continue
            jobs.append(
                ScrapeJob(
                    competitor_id=competitor_id,
                    template_id=template_id,
                    job=job_name,
                    targets=targets,
                )
            )
    return jobs


def _handles_for(platform_handles: Any, platform: str) -> list[str]:
    """
    The handles for one platform out of `competitors.platform_handles`.

    The column is a JSONB array of `{"platform", "handle"}` objects -- migration
    002's own comment, and the shape `research/youtube.py::youtube_handle_for`
    already reads. Anything else is not an error here and is not repaired
    either: a competitor with no entry for this platform simply is not a
    competitor on it.
    """
    if not isinstance(platform_handles, list):
        return []
    out: list[str] = []
    for entry in platform_handles:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("platform", "")).lower() != platform:
            continue
        handle = entry.get("handle")
        if isinstance(handle, str) and handle.strip():
            out.append(handle.strip())
    return out


def canary_target_for(
    template_id: str,
    *,
    jobs: Sequence[ScrapeJob],
    configured: Mapping[str, str] | None,
) -> str | None:
    """
    The one target this template's canary checks against, or None.

    Resolution order, and the last branch is the honest one:

      1. an explicitly configured canary target for this template;
      2. otherwise the first target any production job already queues for it,
         so a template covered by the roster needs no extra configuration;
      3. otherwise NONE -- reported as `no_target`, never invented.

    (3) is where it would have been easy to hardcode a public URL and call the
    canary complete. A hardcoded target rots: the account gets deleted or the
    post archived, the canary then fails every week for a reason that has
    nothing to do with our selectors, and a canary that cries wolf is a canary
    that gets muted. An honest `no_target` is a smaller lie than a green tick
    over a check that never ran.
    """
    if configured and configured.get(template_id):
        return configured[template_id]
    for job in jobs:
        if job.template_id == template_id and job.targets:
            return job.targets[0]
    return None


def run_selector_canary(
    conn: Any,
    *,
    asset_id: int,
    jobs: Sequence[ScrapeJob],
    attempts: HealAttempts,
    launch: Callable[..., dict[str, Any]],
    notifier: Any,
    proxy_url: str | None,
    browser: str | None = None,
    model_call: Callable[..., Any] | None = None,
    canary_targets: Mapping[str, str] | None = None,
) -> list[CanaryOutcome]:
    """
    REQ-017's weekly check: exercise EVERY stored selector, once, this run.

    Runs BEFORE the production sweep on purpose. A drifted selector then heals
    once, and the sweep that follows uses the repaired selector against every
    competitor instead of dead-lettering each of them in turn. The `attempts`
    bound is shared with that sweep, so a template healed here is not healed
    again there (T-04-16).

    Persists NOTHING. `validated_rows` and `persist_posts` are not reachable
    from this function, and that is deliberate: a canary that ingested would
    make "is the selector still good?" and "did we scrape this week?" the same
    question, and the answer to the second would start depending on which
    competitor happened to be first in the roster.
    """
    stored_templates = [
        row[0]
        for row in conn.execute(
            "SELECT template_id FROM selector_store ORDER BY template_id"
        ).fetchall()
    ]

    outcomes: list[CanaryOutcome] = []
    for template_id in stored_templates:
        template = TEMPLATES.get(template_id)
        if template is None:
            outcomes.append(
                CanaryOutcome(template_id, "no_target", "no_page_template_registered")
            )
            log_event(
                conn,
                "research.canary_no_target",
                template_id=template_id,
                reason="no_page_template_registered",
            )
            continue

        target = canary_target_for(
            template_id, jobs=jobs, configured=canary_targets
        )
        if target is None:
            outcomes.append(CanaryOutcome(template_id, "no_target", "no_canary_target"))
            log_event(
                conn,
                "research.canary_no_target",
                template_id=template_id,
                reason="no_canary_target",
                detail=(
                    "this selector was NOT exercised this run: no competitor "
                    "queues its template and no canary target is configured for "
                    "it. It will first execute during an incident unless a "
                    "target is supplied."
                ),
            )
            continue

        outcomes.append(
            _canary_one(
                conn,
                template_id=template_id,
                template=template,
                target=target,
                asset_id=asset_id,
                attempts=attempts,
                launch=launch,
                notifier=notifier,
                proxy_url=proxy_url,
                browser=browser,
                model_call=model_call,
            )
        )
    return outcomes


def _canary_one(
    conn: Any,
    *,
    template_id: str,
    template: Any,
    target: str,
    asset_id: int,
    attempts: HealAttempts,
    launch: Callable[..., dict[str, Any]],
    notifier: Any,
    proxy_url: str | None,
    browser: str | None,
    model_call: Callable[..., Any] | None,
) -> CanaryOutcome:
    """One template, one target, and the SAME heal path a production failure takes."""
    from worker_scraper import facebook as fb_handler
    from worker_scraper import instagram as ig_handler
    from worker_scraper import tiktok as tt_handler

    job_names = {
        tt_handler.TEMPLATE_ID: tt_handler.JOB_NAME,
        ig_handler.TEMPLATE_ID: ig_handler.JOB_NAME,
        fb_handler.TEMPLATE_ID: fb_handler.JOB_NAME,
    }
    job_name = job_names.get(template_id)
    if job_name is None:
        return CanaryOutcome(template_id, "no_target", "no_worker_job_for_template")

    # THE shared builder, not a second hand-rolled dict. The canary launches a
    # real worker against a real page, so it needs everything a production spec
    # carries -- including the `publishing_identifiers` its post-run profile
    # scan matches against (REQ-013 clause 2). A near-copy here is how that key
    # would have been added to the sweep and quietly missed on the canary.
    spec = build_worker_spec(
        job=job_name,
        targets=[target],
        template_id=template_id,
        proxy_url=proxy_url,
        browser=browser,
        canary=True,
    )

    try:
        envelope = launch(spec)
    except Exception as exc:  # the worker refused, timed out, or died
        log_event(
            conn,
            "research.canary_failed",
            template_id=template_id,
            target=target,
            reason="worker_failed",
            detail=f"{type(exc).__name__}: {exc}",
        )
        _page(
            notifier,
            "Selector canary could not fetch its target",
            f"{template_id}: {type(exc).__name__}: {exc}",
            template_id=template_id,
        )
        return CanaryOutcome(template_id, "dead_lettered", "worker_failed")

    pages = (envelope.get("results") or {}).get("pages") or []
    if not pages:
        log_event(
            conn,
            "research.canary_failed",
            template_id=template_id,
            target=target,
            reason="no_page_returned",
        )
        return CanaryOutcome(template_id, "dead_lettered", "no_page_returned")

    html = pages[0]["html"]
    stored = load_selector(conn, template_id)
    outcome = extract(html, stored.selector, stored.selector_kind, template=template)

    if outcome.kind is OutcomeKind.OK:
        log_event(
            conn,
            "research.canary_ok",
            template_id=template_id,
            target=target,
            selector=stored.selector,
            records=len(outcome.rows),
        )
        return CanaryOutcome(template_id, "ok")

    log_event(
        conn,
        "research.canary_failed",
        template_id=template_id,
        target=target,
        reason=str(outcome.reason),
        outcome=outcome.kind.value,
    )
    try:
        repaired = heal_selector(
            conn,
            template=template,
            page_html=html,
            outcome=outcome,
            asset_id=asset_id,
            attempts=attempts,
            model_call=model_call,
        )
    except HealRejected as exc:
        _page(
            notifier,
            "Selector canary failed and could not be healed",
            f"{template_id}: {exc.reason}: {exc}",
            template_id=template_id,
            reason=exc.reason,
        )
        return CanaryOutcome(template_id, "dead_lettered", exc.reason)

    log_event(
        conn,
        "research.canary_healed",
        template_id=template_id,
        target=target,
        selector=repaired.selector,
    )
    return CanaryOutcome(template_id, "healed", "healed_by_canary")


def _page(notifier: Any, title: str, body: str, **meta: Any) -> None:
    """Page, and never let paging become the failure (state_machine's rule)."""
    try:
        notifier.page(title, body, **meta)
    except Exception:
        logger.exception("failed to page the operator: %s", title)


def run_scrape(
    run_id: int,
    stage_id: int,
    conn: Any,
    *,
    asset_id: int | None = None,
    proxy_url: str | None = None,
    jobs: Sequence[ScrapeJob] | None = None,
    launch: Callable[..., dict[str, Any]] | None = None,
    model_call: Callable[..., Any] | None = None,
    notifier: Any = None,
    canary_targets: Mapping[str, str] | None = None,
    browser: str | None = None,
    attempts: HealAttempts | None = None,
    egress_probe: Callable[[str], str | None] | None = None,
    publisher_ip_reader: Callable[[], str | None] | None = None,
) -> dict[str, Any]:
    """
    Competitor pages plus REQ-017's canary -- or a loud, complete no-op.

    COMPLETES when no proxy is configured; it does not fail. A failed stage
    dead-letters, halts the run at that stage (`resume_run` breaks on 'failed')
    and the digest never gets built -- so a missing purchase would cost the
    operator the three sections that do not need it. The skip is recorded as an
    event, in `output_json`, and in the digest's own competitor-section header.

    REQ-013 CLAUSE 1 IS MEASURED HERE, behind the proxy branch
    ----------------------------------------------------------
    `research/identity.py::check_egress_isolation` was a correct, fail-closed
    harness with no production caller: what actually enforced clause 1 was
    `worker_scraper/proxy.py::browser_proxy_for`'s refusal, and that enforces
    "a proxy is configured", not "the egress diverges". The two come apart on
    the exact day the control is first needed -- the operator buys a proxy,
    `browser_proxy_for` starts returning a URL, sessions open, and nothing
    compares two addresses. So the purchase activates a MEASUREMENT.

    It runs BEFORE `seed_default_selectors`, before the canary and before the
    sweep, because the refusal is worthless after the first fetch has left.

    An unverifiable or breached result SKIPS rather than FAILS, and the choice
    is the same one this function already makes for the missing purchase, for
    the same reason: a failed stage costs the operator the trends, patterns and
    own-performance sections, which need no scraper at all. The security
    property is untouched either way -- no browser session opens -- and the
    skip is loud in three places: an event row, `output_json`, and the digest's
    own competitor-section header, which renders the reason code. A MEASURED
    breach also pages, because "the pool is routing through the publishing
    address" is not a wait-till-morning fact.

    `egress_probe` and `publisher_ip_reader` are injectable for tests, and are
    two parameters rather than one `publisher_ip` string on purpose: `None`
    would then mean both "measure it" and "it is unknown", which are the two
    outcomes this check exists to keep apart.
    """
    asset_id = _require_asset_id(conn, run_id, asset_id)
    notifier = notifier if notifier is not None else _resolve_notifier(None)
    launch = launch if launch is not None else launch_scrape_job
    attempts = attempts if attempts is not None else HealAttempts()

    if proxy_url is None:
        proxy_url = read_proxy_url()

    if not proxy_url:
        detail = _scrape_skip_detail()
        log_event(
            conn,
            "research.scrape_skipped",
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            reason=SCRAPE_SKIP_REASON_CODE,
            detail=detail,
        )
        logger.warning("research scrape skipped: %s", detail)
        return {
            "asset_id": asset_id,
            "skipped": True,
            "jobs": 0,
            "rows_written": 0,
            "canary": [],
            "skipped_sources": [
                {
                    "source": SCRAPE_SOURCE,
                    "reason": SCRAPE_SKIP_REASON_CODE,
                    "detail": detail,
                }
            ],
        }

    # REQ-013 clause 1, measured. Before ANY fetch: a refusal after the first
    # page has left the machine is a report, not a control.
    try:
        proof = check_egress_isolation(
            proxy_url=proxy_url,
            probe=egress_probe if egress_probe is not None else probe_egress_ip,
            publisher_ip=(
                publisher_ip_reader() if publisher_ip_reader is not None
                else publisher_egress_ip()
            ),
        )
    except IdentityIsolationViolation as exc:
        detail = _egress_skip_detail(exc, proxy_url)
        reason = getattr(exc, "reason", "egress_isolation_unverifiable")
        log_event(
            conn,
            "research.scrape_skipped",
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            reason=reason,
            detail=detail,
            # `None` where a leg was NOT MEASURED, never a placeholder. The
            # exception carries both legs precisely so a handler can tell
            # "measured and identical" from "never measured" without parsing
            # a message, and that distinction must survive into the event row.
            scraper_ip=getattr(exc, "scraper_ip", None),
            publisher_ip=getattr(exc, "publisher_ip", None),
        )
        if not isinstance(exc, IdentityIsolationUnverifiable):
            # MEASURED breach. Both addresses were read and they are the same.
            logger.error("research scrape refused: %s", detail)
            _page(
                notifier,
                "REQ-013 BREACH: scraper and publisher share an egress address",
                detail,
                reason=reason,
            )
        else:
            logger.warning("research scrape refused: %s", detail)
        return {
            "asset_id": asset_id,
            "skipped": True,
            "jobs": 0,
            "rows_written": 0,
            "canary": [],
            "skipped_sources": [
                {"source": SCRAPE_SOURCE, "reason": reason, "detail": detail}
            ],
        }

    log_event(
        conn,
        "research.egress_verified",
        run_id=run_id,
        stage_id=stage_id,
        asset_id=asset_id,
        # host:port only. The proxy URL carries the subscription credential and
        # this row is built to be read.
        proxy_host=proof.proxy_host,
        scraper_ip=proof.scraper_ip,
        publisher_ip=proof.publisher_ip,
        measured_at=proof.measured_at.isoformat(),
    )

    # The store has to exist before the canary reads it. Idempotent, and never a
    # revert -- `ingest_competitor_posts` calls it again at its own start.
    seed_default_selectors(conn)

    jobs = list(jobs) if jobs is not None else scrape_jobs_for(conn, asset_id)

    canary = run_selector_canary(
        conn,
        asset_id=asset_id,
        jobs=jobs,
        attempts=attempts,
        launch=launch,
        notifier=notifier,
        proxy_url=proxy_url,
        browser=browser,
        model_call=model_call,
        canary_targets=canary_targets,
    )

    report = ingest_competitor_posts(
        conn,
        asset_id=asset_id,
        jobs=jobs,
        notifier=notifier,
        launch=launch,
        model_call=model_call,
        attempts=attempts,
        proxy_url=proxy_url,
        browser=browser,
    )

    return {
        "asset_id": asset_id,
        "skipped": False,
        "jobs": len(jobs),
        "rows_written": report.rows_written,
        "dead_lettered": [
            o.template_id for o in report.outcomes if o.status == "dead_lettered"
        ],
        "canary": [o.as_dict() for o in canary],
    }


# ---------------------------------------------------------------------------
# 3. score -- the one stage that refuses rather than degrades
# ---------------------------------------------------------------------------


def run_score(
    run_id: int,
    stage_id: int,
    conn: Any,
    *,
    asset_id: int | None = None,
    classifier: Callable[..., Any] | None = None,
    min_n: Any = None,
    now: Any = None,
) -> dict[str, Any]:
    """
    Outlier scores, then five-layer tags. Both bounded, both already ledgered.

    `ScoringConfigNotSet` PROPAGATES. `competitor_median_min_n` ships null and
    refuses every partition, and that refusal is a governance decision waiting
    on the operator -- not a dead source. Catching it here would render an empty
    outlier section every week with a footnote nobody reads, which is exactly
    how a refusal stops being a refusal. Failing the stage dead-letters it and
    pages, which is what an operator item deserves.

    `min_n=None` reaches `compute_outlier_scores` as the invariant-backed
    default. Passing an explicit floor is the test seam, and passing an explicit
    `None` still refuses -- an explicit None is not more of a floor than an
    absent one (04-02).

    `TaggingUnavailable` does NOT propagate, and the asymmetry with
    `ScoringConfigNotSet` is the point rather than an inconsistency
    ------------------------------------------------------------------
    04-VERIFICATION ran the phase's live end-to-end test twice and lost the
    whole digest on one of them: a `ResultError: Reached maximum budget ($0.1)`
    out of the live Haiku call propagated from `tag_posts` through here, failed
    the stage, and `research_digest` never ran. Four sections of digest thrown
    away over one transient vendor error affecting one of them.

    The two refusals this stage can receive are genuinely different questions:

      * `ScoringConfigNotSet` asks the OPERATOR for a number. There is nothing
        to wait for and nothing to route around, and an empty outlier section
        with a footnote every week forever is how a refusal stops being one.
        It propagates, dead-letters and pages. Unchanged.

      * `TaggingUnavailable` says the vendor did not answer this week. Waiting
        helps -- it answered last week and will answer next week. So it
        degrades, exactly as `run_ingest` treats `CreativeCenterUnavailable`
        and `run_scrape` treats `WorkerFailed` since CR-04, through the same
        `_record_unavailable` helper, so the event, the `output_json` entry and
        the digest's SOURCE SKIPPED line all appear without a second mechanism.

    What still fails the stage: everything that is not a vendor error at the
    classifier call. `tag_posts` narrows the catch to the SDK's own exception
    family, so a bug in this system's code is not eligible to be reported as a
    bad week at Anthropic.
    """
    asset_id = _require_asset_id(conn, run_id, asset_id)

    outcome: dict[str, Any] = {"asset_id": asset_id}

    scoring_kwargs: dict[str, Any] = {}
    if min_n is not None:
        scoring_kwargs["min_n"] = min_n
    # The 90-day window's clock, as `run_digest` already takes one. A test seam:
    # fixed-date fixtures age out of the window otherwise (2026-11-18).
    if now is not None:
        scoring_kwargs["now"] = now
    scored = compute_outlier_scores(conn, asset_id, **scoring_kwargs)

    tagging_kwargs: dict[str, Any] = {}
    if classifier is not None:
        tagging_kwargs["classifier"] = classifier
    try:
        tagged = tag_posts(conn, asset_id, **tagging_kwargs)
    except TaggingUnavailable as exc:
        # The partial counts are real work that really committed. Reporting
        # zero tagged because the last batch failed would understate the run
        # and make a mostly-successful tagging pass look like a dead source.
        tagged = exc.partial
        _record_unavailable(
            conn,
            outcome,
            TAGGING_SOURCE,
            exc.reason,
            f"Five-layer tagging did NOT complete: {exc}. The digest's "
            f"RECURRING PATTERNS section rests only on posts tagged in "
            f"EARLIER runs, so a thin or empty section this week is a missing "
            f"classifier call, not a missing pattern. Nothing is lost: "
            f"untagged posts stay untagged and are re-sent by the next run, "
            f"because tagging selects on `tags_json` rather than marking "
            f"attempts.",
        )

    outcome |= {
        "partitions_scored": len(scored.scored),
        "partitions_refused": [
            {
                "competitor_id": r.competitor_id,
                "platform": r.platform,
                "reason": r.reason,
                "sample_n": r.sample_n,
            }
            for r in scored.refused
        ],
        "posts_scored": scored.scored_posts,
        "posts_tagged": tagged.tagged,
        "tags_rejected": tagged.rejected,
        "tagging_calls": tagged.calls,
    }
    log_event(
        conn,
        "research.score_completed",
        run_id=run_id,
        stage_id=stage_id,
        **outcome,
    )
    return outcome


# ---------------------------------------------------------------------------
# 4. digest -- the operator's window, and the only artefact they read
# ---------------------------------------------------------------------------


def _resolve_notifier(explicit: Any) -> Any:
    """
    The production notifier, or the null one WITH A WARNING.

    `build_notifier` fails closed by design so the orchestrator refuses to start
    blind. Here the trade-off is different and narrower: the digest is already
    persisted to `research_findings` before the page is attempted, so an
    undeliverable digest still exists and can be re-read. Failing the stage
    instead would throw away a completed research run over a Telegram
    misconfiguration. The warning is what keeps that from being silent.
    """
    if explicit is not None:
        return explicit
    try:
        return build_notifier()
    except NotifierNotConfigured as exc:
        logger.warning(
            "research digest: NO NOTIFIER CONFIGURED (%s). The digest will be "
            "persisted to research_findings and NOBODY WILL BE PAGED.",
            exc,
        )
        return NullNotifier()


def collected_skips(conn: Any, run_id: int) -> list[SkippedSource]:
    """
    Every source this run skipped, read back from the stages' own output.

    Read from `pipeline_stages.output_json` rather than passed down in memory,
    and that is the resume story: a process killed after `ingest` and restarted
    still knows YouTube was unavailable, because the fact was committed at the
    stage boundary rather than carried in a variable that died with the process.
    """
    rows = conn.execute(
        "SELECT output_json FROM pipeline_stages WHERE run_id = %s ORDER BY id",
        (run_id,),
    ).fetchall()

    skips: list[SkippedSource] = []
    seen: set[tuple[str, str]] = set()
    for (output,) in rows:
        if isinstance(output, str):
            try:
                output = json.loads(output)
            except json.JSONDecodeError:
                continue
        if not isinstance(output, dict):
            continue
        for entry in output.get("skipped_sources") or ():
            if not isinstance(entry, dict) or not entry.get("source"):
                continue
            key = (str(entry["source"]), str(entry.get("reason", "")))
            if key in seen:
                continue
            seen.add(key)
            skips.append(
                SkippedSource(
                    source=str(entry["source"]),
                    reason=str(entry.get("reason") or "unknown"),
                    detail=entry.get("detail"),
                )
            )
    return skips


def run_digest(
    run_id: int,
    stage_id: int,
    conn: Any,
    *,
    asset_id: int | None = None,
    notifier: Any = None,
    now: Any = None,
) -> dict[str, Any]:
    """Assemble, persist and page the week's digest, skipped sources included."""
    asset_id = _require_asset_id(conn, run_id, asset_id)
    notifier = _resolve_notifier(notifier)
    skipped = collected_skips(conn, run_id)

    finding_id, model = deliver_digest(
        conn,
        asset_id,
        notifier,
        now=now,
        skipped_sources=skipped,
    )
    return {
        "asset_id": asset_id,
        "finding_id": finding_id,
        "trends": len(model.trends),
        "outliers": len(model.competitor_outliers),
        "patterns": len(model.trusted_patterns),
        "matured": len(model.own_performance),
        "pending": len(model.pending_maturation),
        "skipped_sources": [s.model_dump() for s in model.skipped_sources],
    }


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

PIPELINES[PIPELINE_TYPE] = list(STAGE_NAMES)
STAGE_REGISTRY[STAGE_INGEST] = run_ingest
STAGE_REGISTRY[STAGE_SCRAPE] = run_scrape
STAGE_REGISTRY[STAGE_SCORE] = run_score
STAGE_REGISTRY[STAGE_DIGEST] = run_digest
