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

from dashboard.auth import csrf_token, require_csrf
from db.client import get_conn, log_event
from ops.submit import (
    ApprovalAlreadyDecided,
    PayloadChanged,
    VariantNotPublishable,
    pending_approval_rows,
    resolve_pending_approval,
)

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


def queue_context(conn) -> dict:
    """
    Everything awaiting a human, in ONE query, on a caller-supplied connection.

    `pending_approval_rows` is one statement for the whole queue, never a query
    per row: Supabase is across the network and per-row chatter is the cost
    model this project was told to design around.

    Takes a connection rather than opening one so `routes/home.py` can render
    all five sections on a single checkout. A function that opened its own would
    make the composed page cost five.
    """
    return {"queue_rows": pending_approval_rows(conn)}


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
    """
    with get_conn() as conn:
        context = queue_context(conn)
    return _render(request, "approvals_queue.html", nav="approvals", **context)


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
            )

        published = [r for r in result.results if r.status == "published"]
        failed = [r for r in result.results if r.status != "published"]
        log_event(
            conn,
            "dashboard.approved",
            approval_id=approval_id,
            content_item_id=result.content_item_id,
            published=len(published),
            failed=len(failed),
        )

    if failed and not published:
        reason = failed[0].error or failed[0].reason or "the channel refused it"
        return _render(
            request,
            "approvals_row.html",
            row=None,
            approval_id=approval_id,
            error=f"Publish failed: {reason}",
            gone=False,
        )

    return _render(
        request,
        "approvals_row.html",
        row=None,
        approval_id=approval_id,
        published=published,
        failed=failed,
    )


def _row_for(conn, approval_id: int):
    """The current queue row for one approval, or None if it is no longer queued."""
    for row in pending_approval_rows(conn):
        if int(row["approval_id"]) == int(approval_id):
            return row
    return None
