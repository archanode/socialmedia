"""
The Backups panel: when the last snapshot was taken, and whether it restores.

`restore_verified: false` is the DEFAULT on every manifest this system has ever
written (D-60), and the panel says so in the Warning role rather than hiding it.
That is the honest render: a backup nobody has restored is a backup nobody knows
about, and the whole point of 07-04's work is that "the command exited 0" is not
verification.

WHAT THIS MODULE MUST NOT DO -- the same rule `routes/approvals.py` states for
the publish chokepoint and `routes/graduation.py` states for the governance one,
pointed at the restore path. The POST below calls `ops.backup.verify_restore`
and nothing lower. It does not open a scratch connection, does not choose a
schema name, and does not decide what "verified" means. Those live in one place
because that is where the guard lives:

  * `_assert_scratch_target_is_safe` refuses before any SQL if the target could
    be production or a catalog schema -- the FIRST thing a restore does to its
    target is DROP it, so the schema name is exactly as dangerous as the DSN.
  * The three conditions that earn the flag (row counts, referential integrity,
    and at least one check that ran over rows that exist) are 07-04's, unchanged
    and uninvoked from anywhere else.

A dashboard-side copy of any of that would be a second restore path with a
weaker guard, reachable over HTTP. `tests/test_dashboard_health.py` walks this
module's AST to keep it a caller.

Fragment-not-status, inherited from `routes/approvals.py`: the POST returns
HTTP 200 with the panel's own markup and encodes success or failure in the
CONTENT. The CSRF refusal is the one real 4xx, and it is meant to be -- it says
the request was not the operator's at all.
"""

from __future__ import annotations

import json
import logging
import pathlib

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from dashboard.auth import csrf_token, require_csrf
from db.client import get_conn, log_event
from ops import backup

__all__ = ["backups_context", "backups_view", "router", "verify_now"]

logger = logging.getLogger(__name__)

router = APIRouter()


def backups_context(root: pathlib.Path | str | None = None) -> dict:
    """
    The newest snapshot's manifest, or the designed empty state.

    Reads the FILESYSTEM, not the event stream, and deliberately: the manifest
    is what an operator will actually be looking at during a recovery, and it is
    the thing that outlives this process. A panel sourced from
    `backup.completed` events would report a backup that has since been swept by
    retention, or deleted, as though it were still there -- which is the one
    lie a backups panel must never tell.
    """
    directory = backup.latest_snapshot(root)
    if directory is None:
        return {"snapshot": None}

    manifest_path = directory / backup.MANIFEST_NAME
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        # A directory that matches the naming pattern but holds no readable
        # manifest is a BROKEN backup, not an absent one. Reported as such --
        # falling back to "No backup on record" would describe a corrupted
        # snapshot as an empty shelf, and the operator would go looking for a
        # scheduling problem that does not exist.
        logger.warning("unreadable manifest in %s: %s", directory, exc)
        return {
            "snapshot": {
                "name": directory.name,
                "unreadable": f"{type(exc).__name__}: {exc}",
            }
        }

    return {
        "snapshot": {
            "name": directory.name,
            "unreadable": None,
            "taken_at": manifest.get("taken_at"),
            "tables": manifest.get("tables"),
            "total_rows": manifest.get("total_rows"),
            # The ACTUAL boolean, never a truthy read of a missing key: an old
            # manifest with no `restore_verified` at all is unverified, and
            # `.get(...)` defaulting to False is the correct direction to fail.
            "restore_verified": bool(manifest.get("restore_verified", False)),
            "restore_verified_at": manifest.get("restore_verified_at"),
        }
    }


def _render(request: Request, name: str, **context) -> HTMLResponse:
    from dashboard.app import templates

    return templates.TemplateResponse(
        request=request,
        name=name,
        context={"csrf_token": csrf_token(), **context},
    )


@router.get("/backups", response_class=HTMLResponse)
def backups_view(request: Request) -> HTMLResponse:
    """The panel on its own page. Composed into `/` by `templates/index.html`."""
    return _render(request, "backups.html", nav="backups", **backups_context())


@router.post(
    "/backups/verify",
    response_class=HTMLResponse,
    dependencies=[Depends(require_csrf)],
)
def verify_now(request: Request) -> HTMLResponse:
    """
    Restore the newest snapshot into the scratch schema and check the result.

    Non-destructive by construction, not by care: `verify_restore` refuses any
    target that could be production before it opens a connection, and drops the
    scratch schema in a `finally` on every path including failure (T-07-13).
    This route passes no schema at all, so it cannot even name a wrong one.

    SLOW ON PURPOSE, and the operator is told so in the button's copy. A full
    restore is not a page-load-shaped operation; hiding that behind a spinner
    that finishes in 200ms would be the dishonest version. The `hx-indicator`
    label says `Verifying…` and stays there for as long as it really takes.

    Every outcome returns HTTP 200 with the panel's markup. The `except
    Exception` is broad DELIBERATELY: this is the outermost boundary of an
    operator-initiated action, and an unhandled exception here would surface as
    the generic 5xx banner -- discarding the one thing worth reading, which is
    WHY the restore did not verify.
    """
    directory = backup.latest_snapshot()
    if directory is None:
        return _render(
            request,
            "backups_section.html",
            **backups_context(),
            backup_error=(
                "There is no snapshot to verify yet. A backup has to run before "
                "its restore can be checked."
            ),
        )

    try:
        result = backup.verify_restore(directory)
    except Exception as exc:
        # The failure is in the VERIFICATION step, and the copy says exactly
        # that. 07-UI-SPEC is explicit: never imply the backup itself is
        # compromised unless that is what was found -- an operator who reads
        # "your backup is broken" during an incident makes different and worse
        # decisions than one who reads "we could not check it".
        logger.exception("dashboard restore verification failed")
        try:
            with get_conn() as conn:
                log_event(
                    conn,
                    "dashboard.restore_verify_failed",
                    directory=directory.name,
                    error=f"{type(exc).__name__}: {exc}",
                )
        except Exception:
            logger.exception("could not record the restore-verification failure")
        return _render(
            request,
            "backups_section.html",
            **backups_context(),
            backup_error=(
                f"Restore verification failed: {exc}. The last known-good "
                f"backup is still {directory.name}."
            ),
        )

    with get_conn() as conn:
        log_event(
            conn,
            "dashboard.restore_verified",
            directory=directory.name,
            tables=len(result["rows"]),
            referential_rows_checked=result["checked_rows"],
        )

    # Re-read the manifest rather than describing `result` in memory: the flag
    # the operator is shown must be the flag that is on disk, or a reload after
    # a successful verify could disagree with the swap that just reported it.
    return _render(request, "backups_section.html", **backups_context(), verified=True)
