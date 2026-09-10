"""
The approval queue: read pending rows, approve one, show what happened.

THE ONE THING NOT TO PARALLEL (07-PATTERNS.md's own heading). This module is the
single most important mapping in the phase, and what makes it correct is what it
does NOT contain.

It must not open the outbox primitive, and it must not write the `publications`
table. Doing either would reimplement REQ-001's idempotency guard and REQ-010's
hook gate in the layer least able to get them right -- outside the one place
both are proven, against SPIKE-002's ten crash scenarios and
`tests/test_outbox.py`. So the write path here is exactly one call, to
`ops.submit.resolve_pending_approval`, and nothing lower. The dashboard is a
second CALLER of the chokepoint, never a second implementation of it.

`tests/test_dashboard_approvals.py::test_the_dashboard_layer_never_writes_
publications_itself` walks this whole package to keep it that way, so a later
plan's new route inherits the rule without anyone re-reading this file.

Fragment-not-status
-------------------
State-changing routes here always return **HTTP 200** with an HTML fragment;
success and failure are both encoded in the fragment's CONTENT, never in the
status line (07-UI-SPEC's Interaction Contract). HTMX swaps on 2xx by default,
so a 4xx/5xx outcome would leave the operator's row showing stale state with no
explanation. The row that issued the request is always the swap target.

The one exception is the CSRF refusal, which is a genuine 403 and is meant to
be: it is not an outcome of the operator's action, it is a statement that the
request was not the operator's at all.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from dashboard.asset_scope import resolve_selected_asset, scope_by_asset
from dashboard.auth import csrf_token, require_csrf
from db.client import get_conn, log_event
from ops.reporting import list_assets
from ops.submit import (
    ApprovalAlreadyDecided,
    PayloadChanged,
    VariantNotPublishable,
    pending_approval_rows,
    resolve_pending_approval,
)
from sandbox.gates import read_aggregate_verdicts

__all__ = ["router"]

router = APIRouter()


def _templates():
    """
    Imported lazily to break the app <-> router import cycle.

    `dashboard.app` imports this module to register the router, so this module
    cannot import `dashboard.app` at module scope.
    """
    from dashboard.app import templates

    return templates


def _render(request: Request, name: str, **context) -> HTMLResponse:
    return _templates().TemplateResponse(
        request=request,
        name=name,
        context={"csrf_token": csrf_token(), **context},
    )


def _with_sandbox(conn, rows: list[dict]) -> list[dict]:
    """
    Attach each row's advisory panel verdict, for the whole queue in ONE query.

    ADVISORY, AND THE ROUTE IS WHERE THAT COULD BE BROKEN (D-61). The sandbox
    scores, ranks and surfaces a concern; it NEVER stops a post. So this
    function adds a key to a row and does nothing else -- it does not filter the
    queue, does not reorder it, and nothing downstream of it may disable,
    withdraw or reword the approve action on the strength of a `reject`. The
    ROADMAP is explicit that LLM-simulated audience response is `[M]` at best as
    a predictor and that predictive validity stays UNKNOWN until real KPIs
    exist; a signal nobody has validated must not get a veto over content,
    because you would never see the posts it killed and the error would be
    invisible.

    Read through `sandbox.gates`' typed accessor rather than a `SELECT` composed
    here. The dashboard is a second CALLER of that module, never a second
    implementation -- the same rule this file already follows for the publish
    chokepoint, applied to the phase's new table.

    Attached AFTER `pending_approval_rows` has fingerprinted each row, so the
    verdict is deliberately not part of the payload identity: a re-judged
    variant must not read to the operator as "this post changed".
    """
    variant_ids = [r["variant_id"] for r in rows if r.get("variant_id") is not None]
    verdicts = read_aggregate_verdicts(conn, variant_ids)
    return [{**row, "sandbox": verdicts.get(row.get("variant_id"))} for row in rows]


def queue_context(conn, *, asset_id: int | None = None) -> dict:
    """
    Everything awaiting a human, in ONE query, on a caller-supplied connection.

    `pending_approval_rows` is one statement for the whole queue, never a query
    per row: Supabase is across the network and per-row chatter is the cost
    model this project was told to design around. The sandbox verdicts are a
    SECOND single statement for the whole queue, for the same reason -- two
    round trips for any queue length, not two per row.

    Takes a connection rather than opening one so `routes/home.py` can render
    all five sections on a single checkout. A function that opened its own would
    make the composed page cost five.

    `asset_id`, keyword-only, defaults to `None` -- the whole-portfolio render
    `routes/home.py`'s existing unscoped `queue_context(conn)` call keeps
    getting with zero edits to that module. `pending_approval_rows` already
    carries `asset_id` per row (D-66's leakage audit: "UNSCOPED, filterable in
    Python", no SQL change needed), so `dashboard.asset_scope.scope_by_asset`
    filters it BEFORE `_with_sandbox` wraps it -- cheaper (the sandbox-verdict
    lookup only runs against the scoped subset) and correct either way, since
    `_with_sandbox` keys off `variant_id`, never `asset_id`.
    """
    return {
        "queue_rows": _with_sandbox(
            conn, scope_by_asset(pending_approval_rows(conn), asset_id)
        )
    }


@router.get("/approvals", response_class=HTMLResponse)
def queue(request: Request) -> HTMLResponse:
    """
    The queue on its own page. Also the first section of the composed home page.

    MOVED FROM `/` BY 07-06, which put the composed five-section page there
    instead. The queue is still the FIRST thing on that page and still the
    primary visual anchor (07-UI-SPEC) -- what changed is that it no longer has
    the root path to itself, not its priority.

    The empty state is the DEFAULT here, not an edge case (D-54). This system
    has published one real post; for most of this phase's life the honest render
    IS the empty one, and a bare table with no rows would be indistinguishable
    from a page that failed to load.

    `asset_id` is resolved from `?asset_id=` via `dashboard.asset_scope`, on
    `routes/performance.py::performance_view`'s exact pattern -- any stale,
    non-numeric or unknown value degrades to `None`, the whole-portfolio render
    this page has always produced. `assets` and `selected_asset` are passed
    alongside the queue's own context so `base.html`'s nav can render the
    selector and `approvals_queue.html`'s heading can name what is currently
    scoped.
    """
    with get_conn() as conn:
        assets = list_assets(conn)
        selected_asset = resolve_selected_asset(request, assets)
        context = queue_context(
            conn, asset_id=selected_asset["asset_id"] if selected_asset else None
        )
    return _render(
        request,
        "approvals_queue.html",
        nav="approvals",
        assets=assets,
        selected_asset=selected_asset,
        **context,
    )


@router.post(
    "/approvals/{approval_id}/approve",
    response_class=HTMLResponse,
    dependencies=[Depends(require_csrf)],
)
def approve(
    request: Request,
    approval_id: int,
    fingerprint: str = Form(default=""),
) -> HTMLResponse:
    """
    Approve one queued post and publish it, through the existing chokepoint.

    `fingerprint` is the payload identity the operator was SHOWN. It is passed
    straight through and compared below the HTTP layer; an empty default here is
    not a permissive one -- `resolve_pending_approval` treats absent and
    mismatched identically, and an empty string is what an omitted form field
    looks like. Defaulting it lets that omission reach the refusal rather than
    become a 422 the operator cannot act on.
    """
    with get_conn() as conn:
        try:
            result = resolve_pending_approval(
                conn,
                approval_id,
                decided_via="dashboard",
                expected_fingerprint=fingerprint,
            )
        except PayloadChanged:
            # APPROVE WHAT WAS SHOWN. The operator authorised a payload that is
            # no longer the one that would publish. Re-render the row with the
            # CURRENT content so the correct action is one more click rather
            # than an investigation.
            log_event(
                conn,
                "dashboard.approve_refused",
                approval_id=approval_id,
                reason="payload_changed",
            )
            current = _row_for(conn, approval_id)
            return _render(
                request,
                "approvals_row.html",
                row=current,
                error=(
                    "This post changed after you opened this page, so it was "
                    "not published. The row below shows what would publish "
                    "now -- approve it again if it still looks right."
                ),
                gone=current is None,
            )
        except ApprovalAlreadyDecided as exc:
            # CR-02. A decision already exists on this row, so nothing was
            # published and nothing failed -- both of which the "Publish failed"
            # branch below would say wrongly. The rejected case is the one that
            # matters: the operator tapped Reject on Telegram and is now looking
            # at a stale tab, and the worst possible answer is a red error with
            # a Retry button under it.
            #
            # `gone=True` is what withdraws that button. The row is genuinely no
            # longer awaiting review, and 07-UI-SPEC's rule is that an action
            # which cannot safely be taken is REMOVED rather than disabled.
            log_event(
                conn,
                "dashboard.approve_refused",
                approval_id=approval_id,
                reason="already_decided",
                decision=str(exc.decision),
            )
            return _render(
                request,
                "approvals_row.html",
                row=None,
                approval_id=approval_id,
                error=(
                    f"Nothing was published. This post was already decided "
                    f"({exc.decision}) — that decision stands and this page "
                    f"was showing a stale copy of the queue."
                ),
                gone=True,
            )
        except (VariantNotPublishable, LookupError) as exc:
            log_event(
                conn,
                "dashboard.approve_refused",
                approval_id=approval_id,
                reason=type(exc).__name__,
                error=str(exc),
            )
            return _render(
                request,
                "approvals_row.html",
                row=_row_for(conn, approval_id),
                error=f"Publish failed: {exc}",
                gone=False,
                # Nothing was decided and nothing was published on this path, so
                # the approval is still pending and a retry after fixing the
                # cause is a real action rather than a dead button.
                retry=True,
            )

        # `ChannelResult.status` has FOUR values and exactly one of them is not
        # an answer: `needs_operator` means "the marker is set, the adapter has
        # no probe, and we do not know whether the post is live". CR-02's
        # sibling finding (CR-03) was that this line read
        # `r.status != "published"`, which collapsed that one status into
        # `failed` and told the operator a definite negative about a channel the
        # post may well be on -- next to a Retry button. `publish/orchestrator
        # .py:944-948` records that the live `ZernioPublisher` deliberately
        # implements no probe, so this is the production adapter's own outcome,
        # not an exotic one.
        #
        # Split out BY NAME rather than by exclusion, and `failed` is then
        # defined by exclusion of BOTH: a fifth status added later lands in
        # `failed`, which is the direction that over-reports rather than the one
        # that silently promotes an unknown into a success.
        published = [r for r in result.results if r.status == "published"]
        uncertain = [r for r in result.results if r.status == "needs_operator"]
        failed = [
            r
            for r in result.results
            if r.status not in ("published", "needs_operator")
        ]
        log_event(
            conn,
            "dashboard.approved",
            approval_id=approval_id,
            content_item_id=result.content_item_id,
            published=len(published),
            uncertain=len(uncertain),
            failed=len(failed),
        )

    # ONE outcome render, and no Retry affordance on any of its branches.
    #
    # There used to be two: an all-failed render that took the `{% elif error %}`
    # branch (red line + Retry button) and a success render. That split is what
    # put a Retry under an UNCERTAIN outcome, and it cannot be fixed by adding a
    # third branch beside it, because the dangerous case is the MIXED one --
    # channel A unknown, channel B genuinely failed. A retry offered for B is a
    # retry offered on a row where A may already be live.
    #
    # By this point the approval is also decided, so a Retry would be refused by
    # `ApprovalAlreadyDecided` anyway (CR-02): the button would be dead as well
    # as dangerous. The operator's real next step is named in the copy instead --
    # `ops.publish_recover` for the unknown channels, Health for the failed ones.
    failure_reason = None
    if failed:
        failure_reason = failed[0].error or failed[0].reason or "the channel refused it"

    return _render(
        request,
        "approvals_row.html",
        row=None,
        approval_id=approval_id,
        published=published,
        uncertain=uncertain,
        failed=failed,
        failure_reason=failure_reason,
    )


def _row_for(conn, approval_id: int):
    """
    The current queue row for one approval, or None if it is no longer queued.

    Routed through `_with_sandbox` as well, so the row an operator sees after a
    refused approve carries the same advisory verdict the first paint did. A
    re-render that silently dropped it would look like the panel had changed its
    mind on the one screen where the operator is deciding.
    """
    for row in _with_sandbox(conn, pending_approval_rows(conn)):
        if int(row["approval_id"]) == int(approval_id):
            return row
    return None
