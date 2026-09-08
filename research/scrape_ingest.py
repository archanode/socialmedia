"""
Scrape to rows. The worker fetches; everything decided about those bytes is
decided here.

The pipeline, and why each step is a NAMED function
-----------------------------------------------------
    launch_scrape_job   a subprocess with an allowlist environment (04-03)
    extract             the stored selector over the returned html
    heal_selector       only when extract did not return OK
    validated_rows      the last gate before the database
    persist_posts       ON CONFLICT DO NOTHING against a unique index

Each is a module-level name a test can wrap, and the tests wrap them to assert
the ORDER. That is not ceremony: the load-bearing claims in this file are
sequence claims. "A failing extraction routes to heal BEFORE any persistence
decision" cannot be checked by counting rows afterwards -- an implementation
that wrote the malformed rows and then healed produces the same row count in
the happy case and only diverges when it matters, at 3am, silently.

`validated_rows` exists for the same reason. Extraction already validates, so
the function looks redundant -- and what it actually is, is the single
chokepoint every row passes through on its way to `competitor_posts`, refusing
anything whose outcome is not OK. A property enforced at a named gate is
checkable; the same property spread across three `if` statements is a habit.

GDPR (RESEARCH V12, Brief SA2)
--------------------------------
`captured_json` is the extraction schema's own `model_dump` and nothing else --
not the page, not the account. There is no code path here by which a follower
count, a bio, or any other creator-level field reaches storage, because the only
thing written is the model the schema defines. "Aggregate and discard
identifiable data" is a policy; storing exactly four named post fields is a
structure.

What is deliberately NOT here
-------------------------------
No follow-up fetch derived from a scraped value (T-04-15). The job's targets
come from configuration and go to the worker; nothing that comes BACK from the
worker ever becomes a URL this system opens. `competitor_posts.url` is stored as
an identifier and a link for the operator's digest, and it is never fetched.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
from collections.abc import Callable, Sequence
from typing import Any, Literal

from db.client import log_event
from research.identity import publishing_identifiers
from research.selector_heal import (
    HealAttempts,
    HealRejected,
    heal_selector,
)
from research.selectors import (
    TEMPLATES,
    ExtractionOutcome,
    OutcomeKind,
    PageTemplate,
    extract,
    load_selector,
    seed_default_selectors,
)
from research.worker_launch import WorkerFailed, launch_scrape_job

__all__ = [
    "IngestReport",
    "NotIngestible",
    "ScrapeJob",
    "TemplateOutcome",
    "build_worker_spec",
    "ingest_competitor_posts",
    "persist_posts",
    "read_proxy_url",
    "validated_rows",
]

log = logging.getLogger(__name__)


class NotIngestible(RuntimeError):
    """
    An outcome reached the last gate before the database and was refused.

    Should be unreachable in a correct flow -- `ingest_competitor_posts` routes
    every non-OK outcome to heal first. It exists so that "only validated rows
    are persisted" is enforced at the chokepoint rather than depending on the
    caller's control flow being right, which is the difference between a
    property and a habit.
    """


@dataclasses.dataclass(frozen=True)
class ScrapeJob:
    """
    One competitor, one page template, one worker job.

    `targets` are CONFIGURATION. They are never derived from a fetched page --
    see the module docstring and `worker_scraper/targets.py`.
    """

    competitor_id: int
    template_id: str
    job: str
    targets: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class TemplateOutcome:
    template_id: str
    competitor_id: int
    status: Literal["ingested", "dead_lettered"]
    rows_written: int
    healed: bool
    reason: str | None = None


@dataclasses.dataclass(frozen=True)
class IngestReport:
    outcomes: tuple[TemplateOutcome, ...]
    rows_written: int


def validated_rows(
    outcome: ExtractionOutcome, *, template_id: str
) -> tuple[Any, ...]:
    """
    The last gate. Hand back rows only if the outcome is OK; otherwise refuse.

    There is no partial mode. An outcome carrying two good rows and one bad one
    is `malformed` and yields nothing, because a partial week is invisible
    downstream -- a short list of competitor posts looks exactly like a quiet
    account, and the median computed over it is wrong with no error anywhere.
    """
    if outcome.kind is not OutcomeKind.OK:
        raise NotIngestible(
            f"refusing to ingest a {outcome.kind.value}/{outcome.reason} "
            f"extraction for template {template_id!r}: {outcome.error}"
        )
    return outcome.rows


def persist_posts(
    conn: Any,
    *,
    competitor_id: int,
    platform: str,
    rows: Sequence[Any],
) -> int:
    """
    Write validated rows. Idempotent by INDEX, not by a check-then-insert.

    `ON CONFLICT (competitor_id, url) DO NOTHING` against migration 008's unique
    index. A weekly re-read returns the same posts every time, so duplicate
    INSERTs are the normal case here and not a rare race -- and a duplicated row
    shifts 04-02's outlier-score denominator with nothing reporting an error.

    Returns the number of rows actually inserted, which is the number an
    operator wants ("14 new posts"), not the number offered.
    """
    written = 0
    for row in rows:
        payload = row.model_dump(mode="json")
        result = conn.execute(
            "INSERT INTO competitor_posts "
            "(competitor_id, platform, url, captured_json, posted_at) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (competitor_id, url) DO NOTHING",
            (
                competitor_id,
                platform,
                row.url,
                json.dumps(payload),
                dt.datetime.fromisoformat(row.posted_at_iso),
            ),
        )
        written += result.rowcount or 0
    return written


def build_worker_spec(
    *,
    job: str,
    targets: Sequence[str],
    template_id: str,
    proxy_url: str | None,
    browser: str | None,
    **extra: Any,
) -> dict[str, Any]:
    """
    THE job spec every worker launch goes through. One builder, on purpose.

    The proxy is read ORCHESTRATOR-side and passed in the spec, because the
    worker holds no orchestrator privilege and cannot read the machine secret
    store (04-03). It travels on stdin, never argv -- the URL carries the
    subscription credential and argv is visible to every process on the machine.

    `publishing_identifiers` travels the same way and for the same reason: it is
    read from `config/assets/` and the worker has no config access. It is what
    the worker's post-run profile scan (REQ-013 clause 2, T-04-12) matches
    against, and it is why this function exists as ONE builder rather than two.

    The key is not new prose. `research/identity.publishing_identifiers`'s own
    docstring has always said "the worker receives the resulting tuple in its
    job spec", and the two spec builders -- this one and the REQ-017 canary's --
    between them set `job`, `targets`, `template_id`, `canary`, `proxy_url` and
    `browser`, and nothing else. The docstring described a wire that did not
    exist. This is the wire; the audit's instruction was to make the sentence
    true rather than to delete the claim.

    Two builders would have meant adding the key to one of them and leaving the
    canary -- which launches a real worker against a real page -- scanning its
    profile against an empty identifier list. That is the drift this collapses.
    """
    spec: dict[str, Any] = {
        "job": job,
        "targets": list(targets),
        "template_id": template_id,
        "publishing_identifiers": list(publishing_identifiers()),
        **extra,
    }
    if proxy_url:
        spec["proxy_url"] = proxy_url
    if browser:
        spec["browser"] = browser
    return spec


def _build_spec(
    job: ScrapeJob, *, proxy_url: str | None, browser: str | None
) -> dict[str, Any]:
    """The production sweep's spec. See `build_worker_spec`."""
    return build_worker_spec(
        job=job.job,
        targets=job.targets,
        template_id=job.template_id,
        proxy_url=proxy_url,
        browser=browser,
    )


def read_proxy_url() -> str | None:
    """
    The residential proxy, from the machine-scoped store. `None` when unset.

    `None` is not permission to scrape unproxied: `worker_scraper/proxy.py`
    refuses to open a browser session for ANY target without one. This function
    returning None means the worker will refuse, loudly, in the child process --
    which is the correct place for that refusal, since it is the process that
    would have done the fetching.
    """
    from ops.secrets import get_secret
    from research.identity import PROXY_URL_ENTRY

    return get_secret(PROXY_URL_ENTRY) or None


def _template_for(job: ScrapeJob) -> PageTemplate:
    template = TEMPLATES.get(job.template_id)
    if template is None:
        raise KeyError(
            f"no page template registered for {job.template_id!r}; known "
            f"templates are {sorted(TEMPLATES)}"
        )
    return template


def ingest_competitor_posts(
    conn: Any,
    *,
    asset_id: int,
    jobs: Sequence[ScrapeJob],
    notifier: Any,
    launch: Callable[..., dict[str, Any]] | None = None,
    model_call: Callable[..., Any] | None = None,
    attempts: HealAttempts | None = None,
    proxy_url: str | None = None,
    browser: str | None = None,
) -> IngestReport:
    """
    Run every scrape job, heal what fails, persist what validates.

    ONE dead letter per broken template, and the run CONTINUES. A template that
    cannot be healed is a page that changed structurally, and that is a fact
    about one platform surface -- letting it abort the run would mean one
    platform's redesign silently costs a week of every other platform's data
    too, which is a much larger outage than the one that caused it.

    `attempts` is a single `HealAttempts` for the whole run, so a template that
    appears under several competitors still gets exactly one heal (T-04-16).
    Defaulted here rather than required, because the natural mistake -- one per
    job -- silently removes the bound.
    """
    launch = launch or launch_scrape_job
    attempts = attempts if attempts is not None else HealAttempts()
    if proxy_url is None:
        proxy_url = read_proxy_url()

    # Idempotent, and never a revert: a healed selector already in the store
    # survives this untouched.
    seed_default_selectors(conn)

    outcomes: list[TemplateOutcome] = []
    total_written = 0

    for job in jobs:
        template = _template_for(job)
        try:
            written, healed = _run_one_job(
                conn,
                job=job,
                template=template,
                asset_id=asset_id,
                attempts=attempts,
                launch=launch,
                model_call=model_call,
                proxy_url=proxy_url,
                browser=browser,
            )
        # BOTH failure families, and `WorkerFailed` is the one the 04 review
        # caught missing (CR-04). It is a bare `RuntimeError`, so it is not a
        # `HealRejected`, and `launch()` raises it for a timeout, a nonzero
        # exit, unparseable stdout, a malformed envelope, or a job-level error.
        # Uncaught it escaped this loop, escaped `run_scrape`, and made
        # `resume_run` fail the stage and `break` -- so `research_score` and
        # `research_digest` never ran and the operator lost the whole weekly
        # digest, including the trends and own-performance sections that need
        # no scraper at all. That is exactly what this function's docstring
        # says must not happen. The trigger is routine, not exotic:
        # `DEFAULT_TIMEOUT_S` is 900s and `browser.pace()` sleeps a jittered
        # 20-55s between every page.
        #
        # Nothing is lost by dead-lettering here rather than propagating: a
        # `WorkerFailed` means the launcher returned no envelope, so this job
        # persisted nothing, and the dead letter's `rows_written=0` is the
        # truth rather than a rounding of it.
        except (HealRejected, WorkerFailed) as exc:
            outcomes.append(
                _dead_letter(
                    conn,
                    job=job,
                    notifier=notifier,
                    reason=f"{getattr(exc, 'reason', 'worker_failed')}: {exc}",
                )
            )
            continue

        total_written += written
        outcomes.append(
            TemplateOutcome(
                template_id=job.template_id,
                competitor_id=job.competitor_id,
                status="ingested",
                rows_written=written,
                healed=healed,
            )
        )
        log_event(
            conn,
            "research.scrape_ingested",
            template_id=job.template_id,
            competitor_id=job.competitor_id,
            rows_written=written,
            healed=healed,
        )

    return IngestReport(outcomes=tuple(outcomes), rows_written=total_written)


def _run_one_job(
    conn: Any,
    *,
    job: ScrapeJob,
    template: PageTemplate,
    asset_id: int,
    attempts: HealAttempts,
    launch: Callable[..., dict[str, Any]],
    model_call: Callable[..., Any] | None,
    proxy_url: str | None,
    browser: str | None,
) -> tuple[int, bool]:
    """One job: launch, then extract-or-heal-then-extract, validate, persist."""
    envelope = launch(_build_spec(job, proxy_url=proxy_url, browser=browser))
    results = envelope.get("results") or {}
    pages = results.get("pages") or []

    # D-59's block counter, written HERE because this is the first process in
    # the chain that holds a database connection. The worker classified these
    # at the fetch boundary (`worker_scraper/browser.classify_block`) and
    # cannot persist them: `worker_scraper/__init__.py` forbids it and
    # `tests/test_worker_launch.py` enforces it structurally.
    #
    # Written BEFORE extraction, unconditionally. A blocked fetch is very
    # likely to fail extraction moments later and dead-letter the job, and the
    # block-rate signal must survive that -- a counter that only records when
    # the rest of the stage succeeded would go quietest exactly when the
    # scraper is most blocked.
    for signal in results.get("blocked") or []:
        log_event(
            conn,
            "scrape.blocked",
            competitor_id=job.competitor_id,
            template_id=job.template_id,
            **{k: v for k, v in signal.items() if k != "competitor_id"},
        )

    written = 0
    healed_any = False

    for page in pages:
        html = page["html"]
        stored = load_selector(conn, job.template_id)
        outcome = extract(
            html, stored.selector, stored.selector_kind, template=template
        )

        if outcome.kind is not OutcomeKind.OK:
            log_event(
                conn,
                "research.extraction_failed",
                template_id=job.template_id,
                competitor_id=job.competitor_id,
                url=page.get("url"),
                outcome=outcome.kind.value,
                reason=str(outcome.reason),
            )
            # Raises HealRejected on any failure, which the caller turns into a
            # dead letter. Nothing has been persisted at this point and nothing
            # can be: the only rows that exist are in `outcome`, and the only
            # path from there to the database runs through `validated_rows`.
            repaired = heal_selector(
                conn,
                template=template,
                page_html=html,
                outcome=outcome,
                asset_id=asset_id,
                attempts=attempts,
                model_call=model_call,
            )
            healed_any = True
            outcome = extract(
                html,
                repaired.selector,
                repaired.selector_kind,
                template=template,
            )

        rows = validated_rows(outcome, template_id=job.template_id)
        written += persist_posts(
            conn,
            competitor_id=job.competitor_id,
            platform=template.platform,
            rows=rows,
        )

    return written, healed_any


def _dead_letter(
    conn: Any, *, job: ScrapeJob, notifier: Any, reason: str
) -> TemplateOutcome:
    """
    Record and page. BOTH, deliberately.

    The event row is what an operator queries in the morning; the page is what
    reaches them tonight. A page can be muted, missed, or lost to a Telegram
    outage, and a system whose only record of a failure is a notification it
    may not have delivered has no record of it.
    """
    log_event(
        conn,
        "research.template_dead_lettered",
        template_id=job.template_id,
        competitor_id=job.competitor_id,
        reason=reason,
    )
    notifier.page(
        f"Scrape template dead-lettered: {job.template_id}",
        (
            f"The selector for {job.template_id} failed and the self-heal did "
            f"not produce a working replacement.\n\n{reason}\n\n"
            f"No rows were written for competitor {job.competitor_id}. The rest "
            f"of the run continued. The stored selector is unchanged."
        ),
        template_id=job.template_id,
        competitor_id=job.competitor_id,
    )
    log.warning(
        "research.template_dead_lettered template=%s reason=%s",
        job.template_id,
        reason,
    )
    return TemplateOutcome(
        template_id=job.template_id,
        competitor_id=job.competitor_id,
        status="dead_lettered",
        rows_written=0,
        healed=False,
        reason=reason,
    )
