"""
The health job: what pages when nothing has crashed loudly.

    .venv\\Scripts\\python.exe -m ops.health            # run the checks now, page if warranted
    .venv\\Scripts\\python.exe -m ops.health --dry-run  # report findings, page nobody

A crash already pages: the stage body raises, `resume_run` dead-letters it and
calls the notifier (plan 01-06 task 1). What this module catches is the system
going QUIET, which is the failure mode an unattended desktop actually produces:

  1. `pipeline.stalled`      a run still 'running' with a heartbeat older than
                             THREE reaper thresholds -- meaning the reaper
                             itself is not running. Nothing else notices this;
                             the reaper is what recovers stale runs, so a dead
                             reaper is invisible to every other check.
  2. `spend.refused`         the spend circuit breaker tripped. From the
                             outside a tripped breaker is indistinguishable
                             from a system that quietly stopped working, and
                             the two need opposite responses -- wait for the
                             window to roll, versus go raise the cap.
  3. `events.silent`         the forensic event stream stopped advancing.
  4. `dead_letter.unresolved` a failure was recorded, paged once, and then sat
                             there. The original page can be missed; a dead
                             letter that is still unresolved a day later is the
                             durable second chance.
  5. `intent.stale`          a write-ahead marker that never cleared -- D-13's
                             "detected on restart" clause, with something
                             actually doing the detecting.

Check 3 is the CONTEXT "Specific Ideas" generalization
------------------------------------------------------
SPIKE-002 put a monotonic `generation` counter on mutable state so a health
check could spot state that silently stopped advancing. The event stream is that
counter for the system as a whole: every meaningful transition appends a row, so
a stream that stops advancing IS the alarm, without anything having to know what
was supposed to happen.

The trap in that check, and why the query excludes `health.*`
--------------------------------------------------------------
This module writes its own events. If the silent-stream query counted them, the
health job would refresh the very timestamp it is watching just by running --
the check could never fire, and the exact failure it exists to catch
("everything except the health job has stopped") would be the one failure it is
structurally blind to. The suite would stay green throughout.
`tests/test_health.py::test_the_health_jobs_own_events_cannot_mask_a_silent_stream`
is what stops that from being reintroduced.

Why findings are always returned but pages are rate-limited
------------------------------------------------------------
This runs every ten minutes. A stall that persists for a day would send 144
identical pages, and the rational operator response to that is to mute the
channel -- which disables the alert path for everything, including the next real
failure. So the finding is reported and logged on every run, and the PAGE is
suppressed for an hour per distinct finding. Alert fatigue is not a cosmetic
problem: it is the mechanism by which a working pager becomes a broken one.
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import os
import pathlib
import shutil
import subprocess
import sys
from typing import Any

import psycopg

from db.client import log_event
from ops.child_env import ffmpeg_env
from orchestrator.reaper import DEFAULT_STALE_AFTER_MINUTES

logger = logging.getLogger(__name__)

__all__ = [
    "ACCOUNT_TOKEN_LAPSED_GRACE_HOURS",
    "APPROVAL_UNANSWERED_HOURS",
    "BACKUP_STALE_HOURS",
    "BLOCK_EVENT_CATEGORY",
    "BLOCK_RATE_THRESHOLD",
    "BLOCK_RATE_WINDOW_HOURS",
    "CADENCE_EXPECTATIONS",
    "COOLDOWN_MINUTES",
    "DB_UNREACHABLE_PAGE_COOLDOWN_HOURS",
    "DEAD_LETTER_AGE_HOURS",
    "Finding",
    "HIGGSFIELD_SUBJECT",
    "INTENT_STALE_HOURS",
    "LINK_CLICK_WINDOW_HOURS",
    "METRICS_SILENT_HOURS",
    "ORCHESTRATOR_STARTED_CATEGORY",
    "PUBLISH_STUCK_HOURS",
    "SEVERITY_BY_KIND",
    "SILENT_STOP_HOURS",
    "STALL_MULTIPLIER",
    "check_health",
    "health_job",
    "severity_for",
]

# Three reaper thresholds, not one. At one threshold a stale run is NORMAL --
# the reaper sweeps every two minutes and is expected to recover it, so paging
# there would page on healthy behaviour. Still stale at three means the reaper
# is not running, which is the condition worth waking someone for.
STALL_MULTIPLIER = 3
STALL_THRESHOLD_MINUTES = STALL_MULTIPLIER * DEFAULT_STALE_AFTER_MINUTES

# The tracer fires hourly, so a full day of silence is roughly 24 missed
# triggers. Generous on purpose: this check's value is catching a permanent
# stop, and a tight threshold would trade that for false alarms during
# ordinary maintenance.
SILENT_STOP_HOURS = 24

# An intent open this long is not in flight. The longest legitimate side effect
# in this system is a generation job poll, which is minutes.
INTENT_STALE_HOURS = 6

# A dead letter is paged at the moment it happens. This is the second chance,
# for the page that was missed -- so it waits long enough that an operator who
# saw the first one has had a working day to deal with it.
DEAD_LETTER_AGE_HOURS = 24

# Per-finding page suppression window.
COOLDOWN_MINUTES = 60

# D-59's block counter. The category is spelled in
# `worker_scraper/browser.BLOCK_EVENT_CATEGORY` too -- deliberately, since this
# module must not import the scraper worker package -- and
# `tests/test_health.py::test_block_rate_the_ingest_seam_...` asserts the two
# spellings and the ingest seam's spelling are one string.
BLOCK_EVENT_CATEGORY = "scrape.blocked"

# The trailing window and the count that crosses from "the internet" into "we
# are being blocked".
#
# NOT CALIBRATED against any measured block rate, and labelled rather than
# quietly chosen: no live block has ever been observed by this project, so
# there is no distribution to set a threshold against. SPIKE-003's "90%" is a
# SUCCESS RATE across 31 heterogeneous targets and is not a block-rate
# projection for TikTok or Instagram -- `worker_scraper/browser.py` already
# refuses to carry that number forward and neither does this.
#
# What the numbers ARE: the scrape lane runs weekly against a handful of
# competitor targets, so five refusals inside six hours cannot be ordinary
# noise at that volume. Both are module constants precisely so the first real
# observation can move them without re-instrumenting anything.
BLOCK_RATE_WINDOW_HOURS = 6
BLOCK_RATE_THRESHOLD = 5

# How long an ACTIVE account's access token may sit lapsed before the lapse
# stops meaning "between posts" and starts meaning "nothing is renewing this".
#
# This is deliberately NOT a short lookahead window, and the reason is measured
# rather than assumed. A TikTok access token lives 24h
# (`connectors/tiktok_oauth.ACCESS_TTL_SECONDS`) and `TokenLifecycle.preflight`
# renews it LAZILY -- at publish time, with a 5-minute skew -- so between two
# posts a perfectly healthy account's token is expired by design. A check that
# fired on "expires_at is in the past" would fire on the ordinary resting state
# of a working system, every sweep, forever. One publishing cadence is the
# shortest window in which a lapse is evidence of anything.
ACCOUNT_TOKEN_LAPSED_GRACE_HOURS = 7 * 24


@dataclasses.dataclass(frozen=True)
class Finding:
    """
    One unhealthy thing. `kind` is the class of problem, `subject` the instance.

    The pair is the suppression key: two different stalled runs are two
    different alerts and both should page, while the SAME stalled run seen on
    six consecutive sweeps is one alert seen six times.
    """

    kind: str
    subject: str
    title: str
    body: str
    detail: dict[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.subject}"


# ---------------------------------------------------------------------------
# The individual checks. Each returns findings and touches nothing.
# ---------------------------------------------------------------------------


def _restart_hint() -> str:
    """
    The restart command for THIS machine, resolved rather than assumed.

    Wrapped so a finding never fails to render: `resolve_nssm` returns None
    instead of raising, but an import error here would take the whole check
    down, and a check that crashes while describing a problem is worse than one
    that prescribes a slightly wrong command.
    """
    try:
        from ops.service_control import restart_command

        return restart_command()
    except Exception:  # noqa: BLE001 -- a hint must never break its alert
        return "Restart-Service MediaSystemOrchestrator -Force"


def _stalled_runs(conn: psycopg.Connection) -> list[Finding]:
    rows = conn.execute(
        """
        SELECT id, pipeline_type, heartbeat_at,
               EXTRACT(EPOCH FROM (now() - heartbeat_at)) / 60
          FROM pipeline_runs
         WHERE status = 'running'
           AND heartbeat_at < now() - make_interval(mins => %s)
         ORDER BY id
        """,
        (STALL_THRESHOLD_MINUTES,),
    ).fetchall()
    findings = []
    for run_id, pipeline_type, heartbeat_at, minutes in rows:
        findings.append(
            Finding(
                kind="pipeline.stalled",
                subject=str(run_id),
                title=f"Pipeline run {run_id} is stalled",
                body=(
                    f"Run {run_id} ({pipeline_type}) has been 'running' with no "
                    f"heartbeat for {int(minutes)} minutes -- more than "
                    f"{STALL_MULTIPLIER}x the reaper's {DEFAULT_STALE_AFTER_MINUTES}"
                    f"-minute threshold. The reaper should have recovered it by "
                    f"now, so the reaper itself is probably not running."
                ),
                detail={
                    "run_id": run_id,
                    "pipeline_type": pipeline_type,
                    "heartbeat_at": heartbeat_at,
                    "stale_minutes": int(minutes),
                },
            )
        )
    return findings


def _last_checked_event_id(conn: psycopg.Connection) -> int:
    """
    The durable cursor for the spend-refusal check.

    Stored in the event stream rather than on the instance because this runs
    under a service that restarts. An in-memory cursor would re-page every
    historical refusal after every reboot -- and a pager that repeats itself
    after a restart trains the operator to ignore it right when a restart is
    the most likely time for something to be wrong.
    """
    row = conn.execute(
        "SELECT max((detail->>'last_event_id')::bigint) FROM events "
        "WHERE category = 'health.checked'"
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _spend_refusals(conn: psycopg.Connection, since_id: int) -> list[Finding]:
    rows = conn.execute(
        "SELECT id, ts, detail FROM events "
        "WHERE category = 'spend.refused' AND id > %s ORDER BY id",
        (since_id,),
    ).fetchall()
    if not rows:
        return []

    reasons = sorted({(r[2] or {}).get("reason", "unknown") for r in rows})
    newest = rows[-1][2] or {}
    return [
        Finding(
            kind="spend.refused",
            subject=",".join(reasons),
            title="Spend guard refused a stage launch",
            body=(
                f"{len(rows)} refusal(s) since the last health check. "
                f"Reason(s): {', '.join(reasons)}. Most recent: spent "
                f"{newest.get('spent')} of {newest.get('cap_usd')} over "
                f"{newest.get('window_days')} days. Nothing will launch until "
                f"the window rolls or the cap in config/invariants.yaml changes."
            ),
            detail={"count": len(rows), "reasons": reasons, "latest": newest},
        )
    ]


def _silent_event_stream(conn: psycopg.Connection) -> list[Finding]:
    """
    Has anything other than this job written an event in the last day?

    `category NOT LIKE 'health.%'` is the load-bearing clause -- see the module
    docstring. Without it this check watches a timestamp it refreshes itself.
    """
    row = conn.execute(
        """
        SELECT max(ts), EXTRACT(EPOCH FROM (now() - max(ts))) / 3600
          FROM events
         WHERE category NOT LIKE 'health.%%'
        """
    ).fetchone()
    latest, hours = (row[0], row[1]) if row else (None, None)

    # No non-health events at all: nothing has stopped advancing, because
    # nothing has started. Firing here would page on every fresh install and on
    # every truncated test database, which is how an alert earns its mute.
    if latest is None or hours is None:
        return []
    if float(hours) < SILENT_STOP_HOURS:
        return []

    return [
        Finding(
            kind="events.silent",
            subject="events",
            title="The event stream stopped advancing",
            body=(
                f"No pipeline or ops event has been written for {int(hours)} "
                f"hours (last was {latest}). The scheduler is supposed to be "
                f"live -- a monotonic stream that stops advancing is itself the "
                f"alarm, whatever the cause."
            ),
            detail={"last_event_at": latest, "silent_hours": int(hours)},
        )
    ]


def _unresolved_dead_letters(conn: psycopg.Connection) -> list[Finding]:
    row = conn.execute(
        "SELECT count(*), min(surfaced_at) FROM dead_letter "
        "WHERE resolved_at IS NULL "
        "AND surfaced_at < now() - make_interval(hours => %s)",
        (DEAD_LETTER_AGE_HOURS,),
    ).fetchone()
    count, oldest = row
    if not count:
        return []
    return [
        Finding(
            kind="dead_letter.unresolved",
            subject="dead_letter",
            title=f"{count} unresolved dead letter(s)",
            body=(
                f"{count} failure(s) have been sitting in dead_letter for more "
                f"than {DEAD_LETTER_AGE_HOURS}h; the oldest surfaced at "
                f"{oldest}. Each one is a run that stopped and is waiting on a "
                f"human."
            ),
            detail={"count": count, "oldest": oldest},
        )
    ]


def _stale_intents(conn: psycopg.Connection) -> list[Finding]:
    """
    Write-ahead markers that never cleared.

    D-13's contract is that a crash inside a side-effect window leaves a marker
    that is DETECTED on restart, never silent -- and detection is only real if
    something is looking. This is that something.

    It is also the Phase 1 shape of the stale-credential check REQ-015 will need:
    D-12 says token rotation and idempotent publishing share this one primitive,
    so an abandoned rotation surfaces here without a second mechanism.
    """
    rows = conn.execute(
        """
        SELECT kind, count(*), min(started_at)
          FROM write_ahead_intents
         WHERE started_at < now() - make_interval(hours => %s)
         GROUP BY kind
         ORDER BY kind
        """,
        (INTENT_STALE_HOURS,),
    ).fetchall()
    findings = []
    for kind, count, oldest in rows:
        findings.append(
            Finding(
                kind="intent.stale",
                subject=str(kind),
                title=f"{count} stale write-ahead intent(s): {kind}",
                body=(
                    f"{count} {kind!r} intent(s) have been open for more than "
                    f"{INTENT_STALE_HOURS}h; the oldest started at {oldest}. An "
                    f"intent this old is not in flight -- it is the marker a "
                    f"crash left behind, and the side effect it covers is in an "
                    f"unknown state until someone reconciles it."
                    + (
                        # WR-07. A page that names no action is a page the
                        # operator learns to scroll past, and this one fires on
                        # every sweep forever until somebody acts. The verb
                        # exists now; say so.
                        "\n\nResolve with: python -m ops.publish_recover --list"
                        if kind == "publish"
                        else ""
                    )
                ),
                detail={"kind": kind, "count": count, "oldest": oldest},
            )
        )
    return findings


def _asset_bucket(conn: psycopg.Connection) -> list[Finding]:
    """
    Does the D-34 asset bucket exist, and is it public?

    WINDOWS #19. On 2026-08-31 the bucket did not exist, nothing noticed, and the
    first live publish failed at upload with `Bucket not found` -- AFTER the
    operator had been paged and had approved the post on their phone. Health had
    reported "Healthy: no findings" that morning.

    Every other precondition is pre-flighted: the secret store, the schema, the
    service. Storage was not, and it is the one whose absence is paid for at the
    worst possible moment -- an approval spent on a post that then fails for a
    reason unrelated to the post.

    PUBLIC is checked as well as present, because a private bucket fails LATER
    and more confusingly than a missing one: our upload succeeds, we hand Zernio
    a URL, and the provider's fetch 400s with nothing on our side looking wrong.

    Takes `conn` it does not use, to match the CHECKS signature. Network errors
    are reported as findings rather than raised: a health check that crashes
    takes down the sweep that would have reported the other four.
    """
    del conn  # signature-compatible with the other checks

    try:
        from publish.upload import BUCKET, _client
    except Exception as exc:  # noqa: BLE001
        return [
            Finding(
                kind="asset_bucket",
                subject=BUCKET_SUBJECT,
                title="Asset storage is unimportable",
                body=f"publish.upload could not be imported: {exc!s}",
            )
        ]

    try:
        buckets = _client().storage.list_buckets()
    except Exception as exc:  # noqa: BLE001
        return [
            Finding(
                kind="asset_bucket",
                subject=BUCKET_SUBJECT,
                title="Cannot reach Supabase Storage",
                body=(
                    f"Listing buckets failed: {exc!s}. Publishing uploads every "
                    f"asset here, so this fails the next publish after the "
                    f"operator has already approved it."
                ),
            )
        ]

    found = None
    for bucket in buckets:
        name = getattr(bucket, "name", None) or (
            bucket.get("name") if isinstance(bucket, dict) else None
        )
        if name == BUCKET:
            found = bucket
            break

    if found is None:
        return [
            Finding(
                kind="asset_bucket",
                subject=BUCKET_SUBJECT,
                title=f"Asset bucket {BUCKET!r} does not exist",
                body=(
                    f"D-34's public asset bucket is missing, so every publish "
                    f"will fail at upload -- after the operator has approved it. "
                    f"Create it as PUBLIC (D-35 accepts the world-readable "
                    f"trade-off; the key is a v4 UUID)."
                ),
            )
        ]

    is_public = getattr(found, "public", None)
    if is_public is None and isinstance(found, dict):
        is_public = found.get("public")
    if is_public is False:
        return [
            Finding(
                kind="asset_bucket",
                subject=BUCKET_SUBJECT,
                title=f"Asset bucket {BUCKET!r} is not public",
                body=(
                    f"Uploads will succeed and the PROVIDER's fetch will fail, "
                    f"which is harder to diagnose than a missing bucket. Zernio "
                    f"requires media URLs be reachable with no authentication."
                ),
            )
        ]
    return []


#: Constant subject: there is one bucket, so every sweep that finds it missing is
#: the SAME alert. Without this the suppression key would vary and the operator
#: would be paged on every sweep instead of once.
#:
#: A DELIBERATE second spelling of `publish.upload.BUCKET`, not an oversight
#: (IN-10). The obvious tidy-up -- `BUCKET_SUBJECT = publish.upload.BUCKET` --
#: would make this module import `publish.upload` at module level, and
#: `_asset_bucket` imports it inside a `try` precisely because it may NOT be
#: importable: the first finding it can emit is "Asset storage is unimportable",
#: which needs this subject to report itself. Binding them would turn that
#: finding into an ImportError that takes down the whole sweep, losing the other
#: four checks along with it.
#:
#: So the duplication stays and the DRIFT is what gets caught:
#: `tests/test_health_asset_bucket.py::test_the_subject_does_not_drift_from_the_real_bucket_name`
#: asserts the two spellings are equal. Renaming the bucket in `publish/upload.py`
#: turns that test red instead of silently leaving the suppression key on the old
#: name while the finding titles name the new one.
BUCKET_SUBJECT = "content-assets"

#: Constant subject, for the same suppression reason as `BUCKET_SUBJECT`: there
#: is one toolchain, so every sweep that finds it missing is the SAME alert.
FFMPEG_SUBJECT = "ffmpeg-toolchain"


def _ffmpeg_toolchain(conn: psycopg.Connection) -> list[Finding]:
    """
    Are ffmpeg AND ffprobe usable at the machine-scoped path?

    WINDOWS #19 again, one dependency over. The asset bucket taught that a
    precondition which is approved but never pre-flighted gets paid for at the
    worst possible moment. This is the same shape: the operator signed off the
    media toolchain, and without a check the first symptom would be a video
    generation dying at the spec gate -- after the credits for the clips were
    already spent.

    ffprobe is checked SEPARATELY from ffmpeg rather than as one "is it
    installed" boolean, because the realistic partial state is exactly that one:
    every convenience wrapper (`imageio-ffmpeg`, most portable bundles) ships
    ffmpeg and omits ffprobe, and ffprobe is the one REQ-018 gate 5 needs. A
    check that passes on ffmpeg alone would report green on the machine state
    most likely to break the gate.

    Takes `conn` it does not use, to match the CHECKS signature. Never raises:
    a health check that crashes takes down the sweep that would have reported
    the other findings.
    """
    del conn  # signature-compatible with the other checks

    try:
        from ops.install_ffmpeg import MANUAL_FALLBACK, toolchain_status

        status = toolchain_status()
    except Exception as exc:  # noqa: BLE001
        return [
            Finding(
                kind="ffmpeg_toolchain",
                subject=FFMPEG_SUBJECT,
                title="The ffmpeg toolchain check could not run",
                body=f"ops.install_ffmpeg was unusable: {exc!s}",
            )
        ]

    if status["present"]:
        return []

    missing = [
        name
        for name, key in (("ffmpeg", "ffmpeg"), ("ffprobe", "ffprobe"))
        if not status[key]
    ]
    return [
        Finding(
            kind="ffmpeg_toolchain",
            subject=FFMPEG_SUBJECT,
            title=f"{' and '.join(missing)} missing from the machine-scoped path",
            body=(
                f"Shot assembly and REQ-018's spec gate both shell these by "
                f"absolute path, so a video run would fail AFTER the clip "
                f"credits are spent. Install once with "
                f"`.venv\\Scripts\\python.exe -m ops.install_ffmpeg`. "
                f"{MANUAL_FALLBACK}"
            ),
            detail={
                "ffmpeg": status["ffmpeg"],
                "ffprobe": status["ffprobe"],
                "bin_dir": str(pathlib.Path(status["ffmpeg_path"]).parent),
            },
        )
    ]


#: Constant subject for the file-based Higgsfield credential: there is one
#: credential file, so every sweep that finds it broken is the SAME alert.
HIGGSFIELD_SUBJECT = "higgsfield"


def _higgsfield_credential() -> list[Finding]:
    """
    Is the Higgsfield credential file in a state a human has to fix?

    WHAT IS REPORTED, and what deliberately is not
    -----------------------------------------------
    Reported: the file is absent, or unreadable, or has no refresh token behind
    the access token. Every one of those is unrecoverable by any code path in
    this system -- the only fix is `higgsfield auth login` in a browser.

    NOT reported: an access token whose `expires_at` has passed while a refresh
    token is still there. CLAUDE.md deviation 5 records the measurement: that
    token lives 24 HOURS and the CLI rotates it on use, silently, on a
    read-only call (`[V, 2026-09-03]`). Paging on a lapsed access token would
    page every single day on a healthy machine, and this module's whole
    docstring is an argument that an alert firing on healthy behaviour is how a
    working pager becomes a muted one.

    The state that actually costs the account is the one CLAUDE.md flags as
    still open: a crash inside the CLI's in-place rewrite losing the refresh
    token. That is the third clause here.

    Never raises, and never touches a token value: everything below reads the
    fingerprinted snapshot, never the file.
    """
    try:
        from generation.higgsfield_cli import CRED_PATH, credential_snapshot

        snapshot = credential_snapshot()
        cred_path = str(CRED_PATH)
    except Exception as exc:  # noqa: BLE001
        return [
            Finding(
                kind="credential.stale",
                subject=HIGGSFIELD_SUBJECT,
                title="The Higgsfield credential check could not run",
                body=f"generation.higgsfield_cli was unusable: {exc!s}",
            )
        ]

    reauth = (
        "Re-authenticate with `higgsfield auth login` as the operator account. "
        "Generation is blocked until the file is back."
    )

    if not snapshot.get("present"):
        return [
            Finding(
                kind="credential.stale",
                subject=HIGGSFIELD_SUBJECT,
                title="There is no Higgsfield credential",
                body=(
                    f"No credential file at {cred_path}. Every image and video "
                    f"generation call goes through the CLI and the CLI cannot "
                    f"authenticate without it. {reauth}"
                ),
                detail={"present": False, "path": cred_path},
            )
        ]

    if snapshot.get("unreadable"):
        return [
            Finding(
                kind="credential.stale",
                subject=HIGGSFIELD_SUBJECT,
                title="The Higgsfield credential file is unreadable",
                body=(
                    f"{cred_path} exists but does not parse. The CLI rewrites "
                    f"this file IN PLACE with no transactional guarantee, so an "
                    f"unparseable read is the signature of a crash inside a "
                    f"token rotation (T-03-01), not a formatting quirk. Do not "
                    f"retry against it. {reauth}"
                ),
                detail={"present": True, "unreadable": True, "path": cred_path},
            )
        ]

    if snapshot.get("refresh_fp") is None:
        return [
            Finding(
                kind="credential.stale",
                subject=HIGGSFIELD_SUBJECT,
                title="The Higgsfield credential has no refresh token",
                body=(
                    f"{cred_path} holds an access token with nothing behind it. "
                    f"That token lives 24 hours and there is now no way to renew "
                    f"it, so generation stops working within the day and stays "
                    f"broken. {reauth}"
                ),
                detail={
                    "present": True,
                    "has_refresh": False,
                    "expires_at": snapshot.get("expires_at"),
                    "path": cred_path,
                },
            )
        ]

    return []


def _account_tokens(conn: psycopg.Connection) -> list[Finding]:
    """
    The SECOND credential source: `accounts.token_expires_at` (REQ-015).

    One batched query, not one per account -- CLAUDE.md's Supabase-latency
    constraint, and there is no reason to chatter for a table this small.

    Scoped to `status = 'active'` on purpose. The only writer of
    `token_expires_at` is `connectors/tiktok_oauth.py`'s refresh, which sets
    `status = 'active'` in the same statement; a `pending` row is an OAuth flow
    nobody has completed, which is a setup step rather than a credential that
    went stale, and it would page forever without anything having broken.
    """
    rows = conn.execute(
        """
        SELECT a.id, a.credential_ref, a.token_expires_at, c.platform, c.handle,
               EXTRACT(EPOCH FROM (now() - a.token_expires_at)) / 3600
          FROM accounts a
          JOIN channels c ON c.id = a.channel_id
         WHERE a.status = 'active'
           AND a.token_expires_at IS NOT NULL
           AND a.token_expires_at < now() - make_interval(hours => %s)
         ORDER BY a.id
        """,
        (ACCOUNT_TOKEN_LAPSED_GRACE_HOURS,),
    ).fetchall()

    findings = []
    for account_id, credential_ref, expires_at, platform, handle, hours in rows:
        findings.append(
            Finding(
                kind="credential.stale",
                # Disjoint from HIGGSFIELD_SUBJECT by construction, so the two
                # sources page independently instead of one suppressing the
                # other for an hour on a shared key.
                subject=f"account:{account_id}",
                title=f"{platform} account {handle} has a stale token",
                body=(
                    f"Account {account_id} ({credential_ref}) has had an expired "
                    f"access token for {int(hours)} hours -- past the "
                    f"{ACCOUNT_TOKEN_LAPSED_GRACE_HOURS}h grace, which is longer "
                    f"than one publishing cadence. Renewal happens lazily at "
                    f"publish pre-flight (REQ-015), so a lapse this long means "
                    f"either nothing has tried to publish or the refresh is "
                    f"failing. The next scheduled post will abort before the "
                    f"platform call rather than half-publish."
                ),
                detail={
                    "account_id": account_id,
                    "credential_ref": credential_ref,
                    "platform": platform,
                    "token_expires_at": expires_at,
                    "lapsed_hours": int(hours),
                },
            )
        )
    return findings


def _stale_credentials(conn: psycopg.Connection) -> list[Finding]:
    """
    ROADMAP criterion 5's "a stale token", across BOTH credential stores.

    Two sources, one `kind`, disjoint `subject`s. They are checked together
    because "can this system still authenticate to the things it needs" is one
    question, and split into two kinds it would be two dashboard rows saying
    half of it each.
    """
    return _higgsfield_credential() + _account_tokens(conn)


def _block_rate(conn: psycopg.Connection) -> list[Finding]:
    """
    Is a platform refusing our scraper? ROADMAP criterion 5's third signal.

    WHAT THIS COUNTS, AND WHAT IT REFUSES TO COUNT
    -----------------------------------------------
    It counts `scrape.blocked` only: HTTP 403/429 and challenge interstitials,
    classified at the fetch boundary in `worker_scraper/browser.py` and written
    by `research/scrape_ingest.py`.

    It does NOT count `research.heal_rejected` or `research.canary_failed`.
    Those measure selector drift -- a page that LOADED FINE and parsed wrong --
    and D-59 rejected shipping them as a block-rate proxy. The two failures
    look similar on a dashboard and want opposite responses: drift wants a
    selector repair, blocking wants a slower cadence or a different browser.
    Conflating them would send an operator to fix the wrong one at 3am, and
    presenting a drift number AS a blocking number is the [M]-into-fact
    laundering CLAUDE.md's evidence discipline exists to prevent.

    Per-platform subject: TikTok blocking us and Instagram blocking us are two
    incidents. A shared subject would suppress the second behind the first for
    an hour.
    """
    rows = conn.execute(
        """
        SELECT COALESCE(detail->>'platform', 'unknown') AS platform,
               count(*),
               count(*) FILTER (WHERE detail->>'reason' = 'http_status'),
               count(*) FILTER (WHERE detail->>'reason' = 'challenge_page'),
               max(ts)
          FROM events
         WHERE category = %s
           AND ts > now() - make_interval(hours => %s)
         GROUP BY 1
        HAVING count(*) >= %s
         ORDER BY 1
        """,
        (BLOCK_EVENT_CATEGORY, BLOCK_RATE_WINDOW_HOURS, BLOCK_RATE_THRESHOLD),
    ).fetchall()

    findings = []
    for platform, total, by_status, by_challenge, latest in rows:
        findings.append(
            Finding(
                kind="scrape.block_rate",
                subject=platform,
                title=f"{platform} is blocking the scraper",
                body=(
                    f"{total} blocked fetch(es) on {platform} in the last "
                    f"{BLOCK_RATE_WINDOW_HOURS}h -- {by_status} refused by HTTP "
                    f"status (403/429) and {by_challenge} served a challenge or "
                    f"captcha page. Most recent {latest}.\n\n"
                    f"This is a BLOCK RATE, counted from refusals at the fetch "
                    f"boundary. It is NOT the selector-drift signal: "
                    f"research.heal_rejected and research.canary_failed measure "
                    f"pages that loaded fine and parsed wrong, and they are not "
                    f"counted here. A drift repair will not fix this one -- the "
                    f"levers are pacing, the proxy, and the browser spec field."
                ),
                detail={
                    "platform": platform,
                    "blocked": total,
                    "http_status": by_status,
                    "challenge_page": by_challenge,
                    "window_hours": BLOCK_RATE_WINDOW_HOURS,
                    "threshold": BLOCK_RATE_THRESHOLD,
                    "latest": latest,
                },
            )
        )
    return findings


#: Constant subject: there is one orchestrator, so every sweep that finds it on
#: an old build is the SAME alert.
ORCHESTRATOR_SUBJECT = "orchestrator"

#: The startup marker the orchestrator writes. Spelled here and in
#: `orchestrator/main.py`; `tests/test_health.py` asserts the round trip.
ORCHESTRATOR_STARTED_CATEGORY = "orchestrator.started"

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


#: Operator override for an install this module cannot guess.
GIT_PATH_ENV = "MEDIA_SYSTEM_GIT_PATH"

#: Machine-wide install locations for `git.exe`, in preference order.
#:
#: WHY THESE ARE SPELLED OUT, measured 2026-09-17. `_current_git_sha` invoked
#: `["git", "rev-parse", "HEAD"]` by BARE NAME with `os_utility_env()`, whose
#: PATH is `C:\WINDOWS\System32;C:\WINDOWS;C:\WINDOWS\System32\Wbem` -- and git
#: is on none of those. It worked from an interactive shell anyway, because
#: Windows resolves a bare executable name against the CALLING process's PATH
#: rather than the one handed to the child, and the operator's PATH has git.
#: Under LocalSystem it does not, so the call failed, `_current_git_sha`
#: returned None, and every `orchestrator.started` event has carried
#: `git_sha: null` for its entire life.
#:
#: THE CONSEQUENCE IS THAT `check_build_identity` HAS NEVER BEEN ABLE TO FIRE.
#: It returns [] on a null sha, so the one control designed to catch "the
#: orchestrator is running older code than the checkout" has been inert since
#: it shipped. That is not hypothetical: on 2026-09-15 six word-match copy
#: calls failed against a classifier on a process started 2026-09-14 23:31,
#: eleven hours before the commit that fixed the cause, and three sessions
#: treated the failures as unexplained.
#:
#: DEVIATION 3b's SHAPE, NOT DEVIATION 3's -- the same distinction `cli_path`
#: draws. git lives under `C:\Program Files`, is machine-wide, and SYSTEM can
#: read and execute it. It is unreachable by NAME, not by permission, so
#: handing over a path is the whole fix. Discovery rather than configuration,
#: for that module's reason: a service that must be re-edited when an
#: installer moves a file breaks silently at 3am.
_GIT_PATHS = (
    r"C:\Program Files\Git\cmd\git.exe",
    r"C:\Program Files\Git\bin\git.exe",
    r"C:\Program Files (x86)\Git\cmd\git.exe",
)


#: Why the last git call failed, or None. A module-level slot rather than a
#: return value because `_current_git_sha`'s contract -- "the SHA or None" --
#: is relied on by five tests and by the health check, and widening it to a
#: tuple to carry a diagnostic would change every call site to fix a log line.
_GIT_FAILURE: dict[str, str | None] = {"reason": None}


def _resolve_git() -> str | None:
    """The git executable as an ABSOLUTE path, or None if it is not installed."""
    override = os.environ.get(GIT_PATH_ENV)
    if override and pathlib.Path(override).is_file():
        return override
    for candidate in _GIT_PATHS:
        if pathlib.Path(candidate).is_file():
            return candidate
    # PATH last, not first: it answers for the operator and not for the
    # service, so a hit here is the weakest of the three and must not mask a
    # machine-wide install.
    return shutil.which("git")


def _current_git_sha() -> str | None:
    """
    The SHA on disk RIGHT NOW. `None` when git cannot answer.

    None is the safe answer and is treated as "no evidence" by the caller, not
    as a mismatch. `git` may be absent from the machine PATH under LocalSystem,
    the deployment may not be a checkout at all, and neither is evidence that
    the orchestrator is running stale code -- it is evidence about this
    function's environment. A check that pages about its own environment is the
    kind that gets muted.

    Separated from `_build_identity` so tests can control it: the alternative
    is a test that only passes on a machine whose git history happens to
    cooperate, which is a test that measures the checkout.
    """
    try:
        # Constructed env, not inherited (REQ-013): this runs inside the
        # orchestrator, which holds the Agent SDK credentials, so a `git` child
        # given `os.environ` would inherit them. `os_utility_env` supplies the
        # minimal PATH git needs and nothing else, credential-scanned.
        from ops.child_env import os_utility_env

        git = _resolve_git()
        if git is None:
            _GIT_FAILURE["reason"] = "git-not-found"
            logger.warning("git is not installed where this can find it")
            return None
        completed = subprocess.run(
            # `-c safe.directory=<repo>` PRE-EMPTS THE OWNERSHIP REFUSAL, and
            # it is the reason this function still returned None after being
            # handed an absolute path on 2026-09-17. The repo is owned by
            # MOBILEDESK\dangh; the service runs as LocalSystem; git refuses a
            # repo owned by another user with "detected dubious ownership" and
            # exit code 128. That refusal is CORRECT in general -- it stops a
            # privileged process running hooks from a repo it does not own --
            # and this call runs no hooks: `rev-parse HEAD` reads a ref.
            #
            # Scoped to this one path, passed on the command line. NOT
            # `safe.directory=*`, and NOT written into anyone's global config:
            # a config edit would silently widen the exemption for every git
            # command the machine ever runs, to fix one read.
            [git, "-c", f"safe.directory={REPO_ROOT}", "rev-parse", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=10,
            env=os_utility_env(),
            check=False,
        )
    except Exception as exc:  # noqa: BLE001 - git being unusable is not this job's problem
        _GIT_FAILURE["reason"] = f"{type(exc).__name__}"
        logger.warning("git rev-parse was unusable: %s", type(exc).__name__)
        return None
    if completed.returncode != 0:
        # LOUD, and this is the whole lesson of 2026-09-17. The previous
        # version returned None here with NO log line at all, so a restart
        # produced `git_sha: null` and not one word about why -- which is how
        # a check stayed inert for its entire life while every test passed.
        # A sensor that cannot say why it failed is a sensor that gets fixed
        # by guessing.
        detail = (completed.stderr or completed.stdout or "").strip()
        _GIT_FAILURE["reason"] = f"exit {completed.returncode}: {detail[:200]}"
        logger.warning(
            "git rev-parse failed (exit %s): %s", completed.returncode, detail[:400]
        )
        return None
    _GIT_FAILURE["reason"] = None
    sha = completed.stdout.strip()
    return sha or None


def last_git_failure() -> str | None:
    """
    Why the most recent `_current_git_sha()` returned None, or None if it did
    not. Read by `record_build_identity` so the startup marker carries the
    REASON alongside the absent sha rather than an unexplained null.
    """
    return _GIT_FAILURE["reason"]


def _build_identity(conn: psycopg.Connection) -> list[Finding]:
    """
    Is the running orchestrator on the code that is currently checked out?

    D-56 SPLIT THE DASHBOARD INTO ITS OWN SERVICE, WHICH IS WHY THIS EXISTS.
    On 2026-09-08 the orchestrator ran an 80-minute-old build while everything
    looked green, and two services on one machine makes that confusion easier
    rather than harder. A health panel that reported ITS OWN version would have
    shown green throughout.

    This check cannot make that mistake, and the reason is worth being precise
    about: it compares a SHA the ORCHESTRATOR wrote at its own startup against
    a fresh read of the checkout on disk. The identity of whatever process is
    running the check never enters the comparison, so the answer is the same
    whoever asks. Do not "improve" this by falling back to the calling
    process's own SHA when there is no marker -- that one line is exactly the
    2026-09-08 failure, wearing the clothes of a robustness fix.

    Silent in two cases, both deliberate:
      * no startup marker -- the orchestrator has not run since this shipped,
        or is not running at all. The second is `events.silent`'s job and it
        does it better; double-paging one condition under two names is how a
        pager loses its meaning.
      * git cannot answer -- see `_current_git_sha`.
    """
    row = conn.execute(
        "SELECT detail->>'git_sha', ts FROM events WHERE category = %s "
        # The LATEST, never the first. Reading the earliest marker would leave
        # this firing forever after an operator restarted onto the new build --
        # i.e. after they did exactly what the page asked.
        "ORDER BY id DESC LIMIT 1",
        (ORCHESTRATOR_STARTED_CATEGORY,),
    ).fetchone()
    if row is None or not row[0]:
        return []
    running_sha, started_at = row[0], row[1]

    checkout_sha = _current_git_sha()
    if checkout_sha is None or checkout_sha == running_sha:
        return []

    return [
        Finding(
            kind="orchestrator.stale_build",
            subject=ORCHESTRATOR_SUBJECT,
            title="The orchestrator is running older code than the checkout",
            body=(
                f"The orchestrator started at {started_at} on {running_sha[:12]}; "
                f"the working tree is now at {checkout_sha[:12]}. Every change "
                f"committed since is on disk and NOT running, which is the "
                f"2026-09-08 failure: an 80-minute-old build behind panels that "
                f"all showed green.\n\n"
                f"Restart the service to pick it up:\n"
                f"    {_restart_hint()}\n"
                f"Restarting the dashboard does not help -- since D-56 they are "
                f"two services and this finding is about the other one."
            ),
            detail={
                "running_sha": running_sha,
                "checkout_sha": checkout_sha,
                "started_at": started_at,
            },
        )
    ]


# ---------------------------------------------------------------------------
# The 2026-09-11 additions: the failure modes the measurement review found
# this roster blind to. Same discipline as everything above -- each check
# reads ROWS (publications, approvals, link_clicks, metrics_timeseries),
# never a job's own bookkeeping, and returns [] on an empty database so a
# fresh install and the test suite stay quiet.
# ---------------------------------------------------------------------------

#: Constant subjects, for the same suppression reason as `BUCKET_SUBJECT`:
#: one backup pipeline, one metrics stream, one approvals queue -- every
#: sweep that finds each broken is the SAME alert.
BACKUPS_SUBJECT = "backups"
METRICS_STREAM_SUBJECT = "metrics-stream"
APPROVALS_SUBJECT = "approvals"
LINK_CLICKS_SUBJECT = "link-clicks"
BRIEFS_SUBJECT = "content-briefs"

#: Two daily backup cadences plus nothing. One missed 03:30 backup is a blip
#: -- the machine was off overnight, Windows Update owned the window. Two in
#: a row is a stopped job, and every day it stays stopped widens the data-loss
#: window the backups exist to bound.
BACKUP_STALE_HOURS = 48

#: One metrics-collector cadence (daily, 04:15) plus half. The collector has
#: its own gap detector, but that detector runs INSIDE `metrics_job` -- a
#: collector that stops being scheduled at all pages nothing. This is the
#: outside view: readings themselves, by `max(collected_at)`, with no event
#: consulted (the D-43/CR-01 rows-not-bookkeeping rule).
METRICS_SILENT_HOURS = 36

#: How long an APPROVED item may sit with no published publication before the
#: gap is a finding. The publish tick runs every ten minutes, so six hours is
#: ~36 chances it declined or failed to take -- far past any transient.
PUBLISH_STUCK_HOURS = 6

#: How long an approval may sit undecided before the silence stops meaning
#: "the operator is busy" and starts meaning "the Telegram ask was missed or
#: lost". Half a day: the operator sleeps eight hours, and a question that
#: outlives a night AND a morning has fallen off the phone's screen.
APPROVAL_UNANSWERED_HOURS = 12

#: The link-click observation window. 72 hours covers the burst window in
#: which a social post earns nearly all the clicks it will ever get; posts
#: older than that legitimately go quiet and are not evidence of anything.
LINK_CLICK_WINDOW_HOURS = 72


def _backup_recency(conn: psycopg.Connection) -> list[Finding]:
    """
    Are backups still happening, and did the last attempt succeed?

    `backup_job` deliberately swallows failures (a raise into APScheduler
    kills every later run of the job), which made a broken backup pipeline
    INVISIBLE: `backup.failed` was written to the event stream and nothing
    ever read it. This reads it.

    Silent when NO backup event has ever been written -- a fresh install (and
    every truncated test database) has not failed at anything yet, and firing
    there is how an alert earns its mute. The first completed backup starts
    the clock.
    """
    row = conn.execute(
        """
        SELECT max(ts) FILTER (WHERE category = 'backup.completed'),
               EXTRACT(EPOCH FROM (
                   now() - max(ts) FILTER (WHERE category = 'backup.completed')
               )) / 3600,
               max(ts) FILTER (WHERE category = 'backup.failed')
          FROM events
         WHERE category IN ('backup.completed', 'backup.failed')
        """
    ).fetchone()
    completed_at, hours_since, failed_at = row if row else (None, None, None)

    if completed_at is None and failed_at is None:
        return []

    if completed_at is None:
        return [
            Finding(
                kind="backup.stale",
                subject=BACKUPS_SUBJECT,
                title="Backups are failing and none has ever completed",
                body=(
                    f"backup.failed was recorded at {failed_at} and no "
                    f"backup.completed exists at all. There is NOTHING to "
                    f"restore from. Run `.venv\\Scripts\\python.exe -m "
                    f"ops.backup` by hand and read the traceback."
                ),
                detail={"last_failed_at": failed_at},
            )
        ]

    if failed_at is not None and failed_at > completed_at:
        return [
            Finding(
                kind="backup.stale",
                subject=BACKUPS_SUBJECT,
                title="The most recent backup attempt failed",
                body=(
                    f"backup.failed at {failed_at} is newer than the last "
                    f"backup.completed at {completed_at}. Until a backup "
                    f"completes again, the newest restorable snapshot ages by "
                    f"a day per day."
                ),
                detail={
                    "last_completed_at": completed_at,
                    "last_failed_at": failed_at,
                },
            )
        ]

    if float(hours_since) >= BACKUP_STALE_HOURS:
        return [
            Finding(
                kind="backup.stale",
                subject=BACKUPS_SUBJECT,
                title=f"No completed backup for {int(hours_since)} hours",
                body=(
                    f"The last backup.completed was {completed_at} -- past "
                    f"{BACKUP_STALE_HOURS}h, which is two missed daily "
                    f"cadences. One miss is a machine that was off overnight; "
                    f"two is a job that has stopped, silently, and every "
                    f"further day widens the data-loss window."
                ),
                detail={
                    "last_completed_at": completed_at,
                    "stale_hours": int(hours_since),
                },
            )
        ]
    return []


def _metrics_stream(conn: psycopg.Connection) -> list[Finding]:
    """
    Is the metrics WAREHOUSE still receiving readings for posts that expect them?

    Rows, not bookkeeping (D-43/CR-01): the question is answered from
    `metrics_timeseries.collected_at` against live `publications` rows, never
    from `metrics.collected` events -- a detector that reads the collector's
    own diary reports a healthy cycle for exactly the failure it exists to
    catch. Publications stop expecting collection when the operator marks
    them `metrics_state = 'unreadable'` (migration 012) or when they age past
    the platform retention horizon, so a database of only-old posts goes
    quiet here without a finding.
    """
    try:
        from metrics.collector import RETENTION_DAYS
    except Exception as exc:  # noqa: BLE001 - a sweep must survive a broken import
        return [
            Finding(
                kind="metrics.stream_silent",
                subject=METRICS_STREAM_SUBJECT,
                title="The metrics-stream check could not run",
                body=f"metrics.collector was unimportable: {exc!s}",
            )
        ]

    row = conn.execute(
        """
        SELECT count(*),
               (SELECT max(collected_at) FROM metrics_timeseries),
               EXTRACT(EPOCH FROM (
                   now() - (SELECT max(collected_at) FROM metrics_timeseries)
               )) / 3600
          FROM publications p
         WHERE p.status = 'published'
           AND p.metrics_state IS NULL
           AND p.published_at > now() - make_interval(days => %s)
           AND p.published_at < now() - make_interval(hours => %s)
        """,
        (RETENTION_DAYS, METRICS_SILENT_HOURS),
    ).fetchone()
    expecting, latest, silent_hours = row

    if not expecting:
        return []
    if latest is not None and float(silent_hours) < METRICS_SILENT_HOURS:
        return []

    return [
        Finding(
            kind="metrics.stream_silent",
            subject=METRICS_STREAM_SUBJECT,
            title="Metrics collection has gone silent",
            body=(
                f"{expecting} live publication(s) expect collection and the "
                f"newest reading in metrics_timeseries is "
                f"{'absent entirely' if latest is None else f'{int(float(silent_hours))}h old ({latest})'} "
                f"-- past the {METRICS_SILENT_HOURS}h threshold (one daily "
                f"collector cadence plus half). Instagram deletes Insights at "
                f"90 days [V], so a silent stream is not a delayed reading, "
                f"it is a permanently narrowing one."
            ),
            detail={
                "expecting_publications": expecting,
                "last_collected_at": latest,
                "silent_hours": None if latest is None else int(float(silent_hours)),
            },
        )
    ]


def _publish_stuck(conn: psycopg.Connection) -> list[Finding]:
    """
    Publications that failed, and approvals whose post never went out.

    Two subjects under one kind, because they are the two halves of the same
    promise: a human said yes (or the wire was tried) and the post is not up.
    The failed-publications half has NO age threshold -- a 'failed' row is
    already a terminal verdict about a real platform attempt, and it does not
    become less broken by being recent. The approved-but-unpublished half
    waits `PUBLISH_STUCK_HOURS`, because the publish tick legitimately takes
    minutes between the tap and the wire.
    """
    findings: list[Finding] = []

    # A 'failed' row needs a human verdict -- but once it HAS one it must stop
    # re-alerting. `ops.publish_recover._apply_not_published` records the verdict
    # by writing `error` = "resolved by operator as not published: ..." while
    # deliberately keeping `status='failed'` (the platform attempt did fail);
    # a resolve-as-published instead flips the row to 'published'. So a failed
    # row whose `error` carries that operator marker has already been judged and
    # is excluded here -- otherwise every resolved-not-published post pages the
    # operator forever, which is exactly what happened to publication 1.
    row = conn.execute(
        "SELECT count(*), max(published_at), array_agg(id ORDER BY id) "
        "FROM publications WHERE status = 'failed' "
        "AND (error IS NULL OR error NOT LIKE %s)",
        ("resolved by operator%",),
    ).fetchone()
    failed_count, _, failed_ids = row
    if failed_count:
        findings.append(
            Finding(
                kind="publish.stuck",
                subject="failed_publications",
                title=f"{failed_count} publication(s) in status 'failed'",
                body=(
                    f"publications {failed_ids} are 'failed': a platform call "
                    f"was attempted and did not land, AFTER the operator "
                    f"approved the post. Each row's `error` column says what "
                    f"the platform answered. Nothing retries these "
                    f"automatically -- REQ-001 forbids a retry loop that "
                    f"could double-post -- so each needs a human verdict."
                ),
                detail={"count": failed_count, "publication_ids": failed_ids},
            )
        )

    row = conn.execute(
        """
        SELECT count(*), min(a.decided_at), array_agg(a.content_item_id ORDER BY a.id)
          FROM approvals a
         WHERE a.decision = 'approved'
           AND a.decided_at < now() - make_interval(hours => %s)
           AND NOT EXISTS (
               SELECT 1 FROM publications p
                WHERE p.content_item_id = a.content_item_id
                  AND p.status = 'published'
           )
           -- The twin of the failed-publications exclusion above: an approved
           -- item whose publication ATTEMPT was operator-resolved as
           -- not-published (the same "resolved by operator" error marker,
           -- status kept 'failed' by publish_recover._apply_not_published) has
           -- already had its human verdict. Without this, item 3 -- approved
           -- 8/31, its one upload failed 'Bucket not found', then
           -- resolved-not-published -- re-pages every tick forever, which is
           -- exactly what fired here.
           AND NOT EXISTS (
               SELECT 1 FROM publications p
                WHERE p.content_item_id = a.content_item_id
                  AND p.error LIKE %s
           )
           -- An item DECLINED after its approval (ops.regenerate.decline_item /
           -- operator.declined) has a later human verdict that supersedes the
           -- yes. E4's five go-live seeds (522-525, 533) were auto-approved,
           -- refused by the guard (attributes_not_set), declined + replanned on
           -- 2026-10-19 -- and still paged approved_unpublished a month later.
           AND NOT EXISTS (
               SELECT 1 FROM content_items ci
                WHERE ci.id = a.content_item_id
                  AND ci.status = 'declined'
           )
        """,
        (PUBLISH_STUCK_HOURS, "resolved by operator%"),
    ).fetchone()
    stuck_count, oldest_decided, stuck_items = row
    if stuck_count:
        findings.append(
            Finding(
                kind="publish.stuck",
                subject="approved_unpublished",
                title=(
                    f"{stuck_count} approved item(s) still unpublished after "
                    f"{PUBLISH_STUCK_HOURS}h"
                ),
                body=(
                    f"Content item(s) {stuck_items} were approved (oldest "
                    f"decision {oldest_decided}) and no 'published' "
                    f"publication exists for them. The operator said yes and "
                    f"the system did not follow through -- at a 10-minute "
                    f"tick cadence, {PUBLISH_STUCK_HOURS}h is dozens of "
                    f"chances it declined or died taking."
                ),
                detail={
                    "count": stuck_count,
                    "content_item_ids": stuck_items,
                    "oldest_decided_at": oldest_decided,
                },
            )
        )
    return findings


def _stale_approvals(conn: psycopg.Connection) -> list[Finding]:
    """
    Approval asks the operator never answered.

    The Telegram ask is one message on one phone; it can be missed, and the
    publish tick deliberately does NOT re-ask (silence is not a rejection,
    and a nag loop trains the operator to tap without reading). So a pending
    approval older than half a day gets exactly one durable second chance:
    this finding.
    """
    row = conn.execute(
        """
        SELECT count(*), min(requested_at), array_agg(content_item_id ORDER BY id)
          FROM approvals
         WHERE decided_at IS NULL
           AND requested_at < now() - make_interval(hours => %s)
        """,
        (APPROVAL_UNANSWERED_HOURS,),
    ).fetchone()
    count, oldest, item_ids = row
    if not count:
        return []
    return [
        Finding(
            kind="approval.unanswered",
            subject=APPROVALS_SUBJECT,
            title=f"{count} approval(s) awaiting a decision for over "
            f"{APPROVAL_UNANSWERED_HOURS}h",
            body=(
                f"Content item(s) {item_ids} have pending approvals (oldest "
                f"asked {oldest}) and no decision. The original Telegram ask "
                f"was probably missed or lost -- decide them from the "
                f"dashboard's approvals page, or wait for the next publish "
                f"tick's offer if the ask window re-opens."
            ),
            detail={
                "count": count,
                "content_item_ids": item_ids,
                "oldest_requested_at": oldest,
            },
        )
    ]


#: How long a stored script may wait on a human before it is a fault rather
#: than a queue. Longer than `APPROVAL_UNANSWERED_HOURS` on purpose: a script
#: is read once, at leisure, before anything is spent, where a publish approval
#: is holding a finished post. A full day still catches it before the item's
#: own `planned_for` slot has usually passed.
BRIEF_UNDECIDED_HOURS = 24


def _undecided_briefs(conn: psycopg.Connection) -> list[Finding]:
    """
    Scripts stored for a human read that nobody ever read.

    WHY THIS EXISTS, measured 2026-09-14. Item 37's brief was stored
    2026-09-12 21:17 UTC and left undecided. Nothing anywhere told anybody:
    `store_pending_brief` logs one event and the Telegram ask for a brief is
    not the publish-approval ask `_stale_approvals` watches, so the only trace
    was `awaiting_brief: [37]` inside a stage's `output_json`. Meanwhile the
    generation queue sat behind it for ~35 hours and this check's own module
    printed "Healthy: no findings" throughout.

    The FREEZE is fixed upstream -- `_claimable_items` no longer lets a pending
    brief consume the tick's only slot -- so this is no longer a stall. It is
    still a post that will never be made until somebody answers, and that
    deserves to be said out loud rather than inferred from a queue that has
    quietly stopped producing videos.
    """
    # Imported here, not at module scope: `metrics.collector` imports THIS
    # module, and `generation_stage` imports `metrics.collector` by way of
    # art direction, so a top-level import is a cycle.
    from ops.brief_gate import GATED_LANES
    from orchestrator.stages.generation_stage import GENERATION_INPUT_STATUSES

    # Scoped to GATED_LANES for the same reason `_claimable_items` is, and the
    # first live run of this check is what proved the scoping is needed: with
    # video ungated, item 37's undecided brief is no longer blocking anything
    # -- the stage claims it and renders it from the stored script -- yet this
    # check paged about "a post that will not be generated". An undecided brief
    # on an ungated lane is a stale row, not a question anybody owes an answer
    # to, and a monitor that pages about work already in flight is how a real
    # page stops being read.
    row = conn.execute(
        """
        SELECT count(*), min(b.requested_at),
               array_agg(b.content_item_id ORDER BY b.id)
          FROM content_briefs b
          JOIN content_items i ON i.id = b.content_item_id
         WHERE b.decision IS NULL
           AND i.status = ANY(%s)
           AND i.kind = ANY(%s::text[])
           AND b.requested_at < now() - make_interval(hours => %s)
        """,
        (
            list(GENERATION_INPUT_STATUSES),
            sorted(GATED_LANES),
            BRIEF_UNDECIDED_HOURS,
        ),
    ).fetchone()
    count, oldest, item_ids = row
    if not count:
        return []
    return [
        Finding(
            kind="brief.undecided",
            subject=BRIEFS_SUBJECT,
            title=f"{count} script(s) awaiting a read for over "
            f"{BRIEF_UNDECIDED_HOURS}h",
            body=(
                f"Content item(s) {item_ids} have a stored shot list with no "
                f"decision (oldest asked {oldest}). Each one is a post that "
                f"will not be generated until it is approved or rejected -- "
                f"nothing retries and nothing expires. Decide them from the "
                f"dashboard, or unpause the lane by emptying GATED_LANES."
            ),
            detail={
                "count": count,
                "content_item_ids": item_ids,
                "oldest_requested_at": oldest,
            },
        )
    ]


def _link_click_stream(conn: psycopg.Connection) -> list[Finding]:
    """
    Is the one sensor the north-star metric has actually sensing?

    D-70's `link_clicks` table is written by a Vercel function from public
    requests -- a WHOLLY separate deployment from this orchestrator, so no
    other check here would notice it breaking. Two very different findings:

      * ZERO clicks for tracked posts published in the window is INFO, never
        a page: new posts legitimately get none, and content that earns no
        clicks is a performance fact for Stage 6, not an ops fault. The
        finding exists so the dashboard shows the sensor's reading, not so a
        phone buzzes about organic reach.
      * The QUERY failing is a warning: the table is unreadable, and every
        Stage 6 read of the north-star sensor will fail the same way.
    """
    try:
        row = conn.execute(
            """
            SELECT count(*),
                   COALESCE(sum(c.clicks), 0)
              FROM publications p
              JOIN content_items i ON i.id = p.content_item_id
              LEFT JOIN LATERAL (
                  SELECT count(*) AS clicks
                    FROM link_clicks lc
                   WHERE lc.post_uuid = i.uuid::text
              ) c ON true
             WHERE p.status = 'published'
               AND p.published_at > now() - make_interval(hours => %s)
               AND EXISTS (
                   SELECT 1 FROM content_variants v
                    WHERE v.content_item_id = i.id
                      AND v.attribution_url IS NOT NULL
               )
            """,
            (LINK_CLICK_WINDOW_HOURS,),
        ).fetchone()
    except Exception as exc:  # noqa: BLE001 - a broken sensor table must not kill the sweep
        return [
            Finding(
                kind="link_clicks.unreadable",
                subject=LINK_CLICKS_SUBJECT,
                title="The link-click sensor could not be read",
                body=(
                    f"The link_clicks recency query failed: {exc!s}. This is "
                    f"the north-star metric's only sensor (D-70), and Stage 6 "
                    f"reads it the same way this check just tried to."
                ),
            )
        ]

    tracked_posts, clicks = int(row[0]), int(row[1])
    if tracked_posts == 0 or clicks > 0:
        return []
    return [
        Finding(
            kind="link_clicks.quiet",
            subject=LINK_CLICKS_SUBJECT,
            title=(
                f"{tracked_posts} tracked post(s) in {LINK_CLICK_WINDOW_HOURS}h, "
                f"zero recorded clicks"
            ),
            body=(
                f"{tracked_posts} post(s) published with a tracked /g/ link "
                f"in the last {LINK_CLICK_WINDOW_HOURS}h have no link_clicks "
                f"rows. Informational only: new posts legitimately earn zero "
                f"clicks, and this is the sensor's honest reading rather than "
                f"a fault. If it stays zero across many posts, check the "
                f"Vercel redirector before concluding the content is at fault."
            ),
            detail={
                "tracked_posts": tracked_posts,
                "clicks": clicks,
                "window_hours": LINK_CLICK_WINDOW_HOURS,
            },
        )
    ]


#: (pipeline_type, cadence-flag reader name, maximum expected gap in hours,
#:  evidence event categories). The gaps are deliberately GENEROUS multiples
#: of each cadence -- generation ticks every 30 minutes, so 24h of nothing is
#: ~48 missed ticks; the weekly and monthly crons get a day-plus past their
#: period, clearing the scheduler's own misfire grace and the startup
#: catch-up so this only fires when both of those have already lost.
CADENCE_EXPECTATIONS: tuple[tuple[str, str, int, tuple[str, ...]], ...] = (
    ("generation", "generation_trigger_enabled", 24, ()),
    ("publish", "publish_trigger_enabled", 24, ("publish.tick",)),
    ("research", "research_trigger_enabled", 8 * 24, ()),
    ("strategy", "strategy_trigger_enabled", 33 * 24, ()),
    ("learning", "learning_trigger_enabled", 33 * 24, ()),
)


def _cadence_gaps(conn: psycopg.Connection) -> list[Finding]:
    """
    Has every ENABLED pipeline's trigger fired within its cadence period?

    The gap this closes: APScheduler holds its schedule in memory, so a job
    that silently stops being scheduled -- a registration bug, a crashed
    executor thread, a flag/build mismatch -- leaves no error anywhere. The
    database remembers every run and every deliberate skip, so the question
    is answerable from rows.

    Evidence of a trigger firing is a `pipeline_runs` row OR a deliberate
    skip event (`*.tick_skipped_preflight` / `*.tick_skipped_backoff` -- a
    trigger that ran and correctly declined is not a dead cadence). The
    publish trigger opens no runs by design, so its evidence is the
    `publish.tick` event alone.

    Silent for a pipeline with NO history at all: a freshly enabled cadence
    has not missed anything yet (the same no-history rule the startup
    catch-up applies), and a fresh install would otherwise page about five
    pipelines at once.
    """
    from config import settings

    findings: list[Finding] = []
    for pipeline_type, flag_name, max_gap_hours, extra_categories in (
        CADENCE_EXPECTATIONS
    ):
        try:
            if not getattr(settings, flag_name)():
                continue
        except Exception:  # noqa: BLE001 - a broken flag reader is not a cadence gap
            logger.exception("could not read %s; skipping its cadence check", flag_name)
            continue

        categories = list(extra_categories) + [
            f"{pipeline_type}.tick_skipped_preflight",
            f"{pipeline_type}.tick_skipped_backoff",
        ]
        row = conn.execute(
            """
            SELECT GREATEST(
                       (SELECT max(started_at) FROM pipeline_runs
                         WHERE pipeline_type = %s),
                       (SELECT max(ts) FROM events WHERE category = ANY(%s))
                   ) AS last_evidence,
                   EXTRACT(EPOCH FROM (now() - GREATEST(
                       (SELECT max(started_at) FROM pipeline_runs
                         WHERE pipeline_type = %s),
                       (SELECT max(ts) FROM events WHERE category = ANY(%s))
                   ))) / 3600
            """,
            (pipeline_type, categories, pipeline_type, categories),
        ).fetchone()
        last_evidence, gap_hours = row
        if last_evidence is None:
            continue
        if float(gap_hours) < max_gap_hours:
            continue
        findings.append(
            Finding(
                kind="pipeline.cadence_gap",
                subject=pipeline_type,
                title=f"The {pipeline_type} cadence has gone quiet",
                body=(
                    f"{flag_name} is true, but the {pipeline_type} trigger "
                    f"last left evidence (a run, or a deliberate skip) "
                    f"{int(float(gap_hours))}h ago ({last_evidence}) -- past "
                    f"its {max_gap_hours}h expectation. The scheduler thinks "
                    f"it is running this; the database says it is not. "
                    f"Restart the service and watch for "
                    f"`scheduler.catchup_fired`:\n"
                    f"    {_restart_hint()}"
                ),
                detail={
                    "pipeline_type": pipeline_type,
                    "last_evidence": last_evidence,
                    "gap_hours": int(float(gap_hours)),
                    "max_gap_hours": max_gap_hours,
                },
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Severity
# ---------------------------------------------------------------------------

#: What 07-06's health view reads to render the Critical / Warning tiering.
#:
#: `warning` is reserved for the two findings that describe a MISSING
#: PRECONDITION rather than a system that has stopped: nothing is failing yet
#: and nothing has been lost, but the next run of the affected lane will fail.
#: Everything else is a system that is already not doing its job.
#: `info` (added 2026-09-11) is a third tier below `warning`, for the one
#: finding class that is a READING rather than a problem: the link-click
#: sensor honestly reporting zero. Info findings are recorded as
#: `health.finding` events for the dashboard and NEVER paged -- paging a
#: phone about a new post's legitimate zero clicks, hourly, is how a pager
#: gets muted.
SEVERITY_BY_KIND: dict[str, str] = {
    "pipeline.stalled": "critical",
    "spend.refused": "critical",
    "events.silent": "critical",
    "dead_letter.unresolved": "critical",
    "intent.stale": "critical",
    "asset_bucket": "warning",
    "ffmpeg_toolchain": "warning",
    "credential.stale": "critical",
    "scrape.block_rate": "warning",
    "orchestrator.stale_build": "critical",
    # The 2026-09-11 additions. `backup.stale`, `metrics.stream_silent` and
    # `publish.stuck` are systems already not doing their job -- the
    # docstring's own rule puts them at critical. `approval.unanswered` is a
    # nudge about a human's inbox, nothing failing yet: warning.
    # `link_clicks.unreadable` is a broken read of a sensor whose zero is
    # informational: warning. `pipeline.cadence_gap` is scheduled work not
    # happening at all: critical.
    "backup.stale": "critical",
    "metrics.stream_silent": "critical",
    "publish.stuck": "critical",
    "approval.unanswered": "warning",
    "link_clicks.quiet": "info",
    "link_clicks.unreadable": "warning",
    "pipeline.cadence_gap": "critical",
    # 2026-11-22. A disconnected account rejects every post: critical. A token
    # inside the warn window has not failed yet: warning. A next week with no plan
    # by Friday is a whole dark week ahead (2026-11-16..22 was one): critical.
    "bridge.account_disconnected": "critical",
    "bridge.token_expiring": "warning",
    "calendar.next_week_unplanned": "critical",
    # 2026-11-25 family pooling. A hook/topic label with no family pools on its
    # exact label only -- today's behaviour, nothing failing: info.
    "learning.unmapped_labels": "info",
}


def severity_for(kind: str) -> str:
    """
    The severity of a finding kind. Unmapped kinds are `critical`.

    Loud by default, never silently downgraded. A check added later without an
    entry here should shout rather than whisper -- if the fallback were
    `warning`, forgetting the map entry would quietly demote a real alert and
    nothing would notice.
    """
    return SEVERITY_BY_KIND.get(kind, "critical")


#: How long an asset may be blocked from generating before it is a finding.
#:
#: THE BLIND SPOT THIS CLOSES, measured 2026-09-23. `_cadence_gaps` treats a
#: deliberate skip as evidence the cadence is alive -- correctly, for its own
#: question -- and a backoff skip is a deliberate skip. So when ginrummysuper's
#: generation entered failure backoff at 00:06 UTC and skipped every tick for
#: EIGHT HOURS, the trigger kept firing, the skips kept being recorded, and
#: `ops.health` printed "Healthy: no findings" throughout. An asset that is
#: scheduled, has work, and is producing nothing is the exact failure an
#: unattended system is supposed to notice.
#:
#: Four hours is eight generation ticks. Shorter would page on a single bad
#: patch that the bounded re-render is already handling; longer and a whole
#: working day is lost before anyone hears.
ASSET_BLOCKED_HOURS = 4

#: How far back to look for artifacts whose screen was never filled.
OUTPUT_AUDIT_HOURS = 36

#: Most artifacts to open in one sweep. The health job runs every ten minutes
#: and decoding images is the only thing here that touches the disk, so this is
#: a budget rather than a limit -- a backlog is drained over several sweeps.
OUTPUT_AUDIT_LIMIT = 12


def _asset_generation_blocked(conn: psycopg.Connection) -> list[Finding]:
    """
    An asset that is scheduled, has work waiting, and has produced nothing.

    THE CHECK THAT WAS MISSING ON 2026-09-23. Generation for ginrummysuper
    stopped at 00:06 UTC and was still stopped at 08:33 -- a `ScreenNotFound`
    that escaped as an exception, dead-lettered, and tripped the failure
    backoff. Every tick after that fired and skipped. `_cadence_gaps` counts a
    skip as a living cadence, `_unresolved_dead_letters` waits 24h, and nothing
    else looks at an ASSET. The operator found it by asking why there were no
    new posts.

    Deliberately asks the question from the OUTPUT end -- "has this asset
    produced a variant lately" -- rather than from the error end. A backoff, a
    crash loop, an empty model roster and a mis-set flag all look different in
    the logs and identical here, which is the point: the operator's question is
    "why is nothing coming out", not "which subsystem is unhappy".

    `undirected` COUNTS AS WAITING, and finding out why is the reason this
    sentence exists. 3d09c11's refusal -- a brief that puts a device in shot
    and directs no chroma key -- fired in production for the first time at
    21:02 on item 103 and worked exactly as intended, refusing before ~$1.65 of
    clips were rendered. Its commit message then claimed "a later tick
    re-briefs it". That was asserted, not verified, and it is FALSE:
    `STATUS_UNDIRECTED` is deliberately kept out of
    `GENERATION_INPUT_STATUSES`, so a refused item PARKS. Nothing re-briefs it,
    no health check named `undirected`, and the only tool that mentions the
    status is `ops/discard_items.py`. A refusal that silently parks work
    forever converts a bad post into a missing one, which is quieter and
    therefore worse. Counting it here is what makes the park visible.
    """
    # THE CLOCK STARTS WHEN THE WORK ARRIVES, not at the last job. The first
    # version of this check measured "time since this asset last generated
    # anything" and immediately reported word-match as blocked for 95.5h -- on
    # two items created ten minutes earlier. The intervening days were an asset
    # with NOTHING TO DO, which is not a fault, and a check that cannot tell
    # those apart pages about healthy idleness. The question is how long work
    # has been WAITING, and whether anything has been produced since it landed.
    rows = conn.execute(
        """
        SELECT a.id, a.slug, count(ci.id) AS waiting, min(ci.created_at) AS since
          FROM assets a
          JOIN content_items ci ON ci.asset_id = a.id
                               AND ci.status IN ('planned', 'undirected')
         WHERE a.status = 'active'
         GROUP BY a.id, a.slug
        HAVING min(ci.created_at) < now() - make_interval(hours => %s)
         ORDER BY a.id
        """,
        (ASSET_BLOCKED_HOURS,),
    ).fetchall()

    findings: list[Finding] = []
    for asset_id, slug, waiting, since in rows:
        started = conn.execute(
            """
            SELECT count(*)
              FROM generation_jobs gj
              JOIN content_variants cv ON cv.id = gj.variant_id
              JOIN content_items ci ON ci.id = cv.content_item_id
             WHERE ci.asset_id = %s AND gj.started_at > %s
            """,
            (asset_id, since),
        ).fetchone()[0]
        if started:
            # Work arrived and the asset HAS produced since. Whatever else is
            # true, it is not blocked.
            continue
        age_h = float(
            conn.execute(
                "SELECT extract(epoch FROM (now() - %s)) / 3600.0", (since,)
            ).fetchone()[0]
        )
        findings.append(
            Finding(
                kind="asset.generation_blocked",
                subject=str(slug),
                title=f"{slug} has {waiting} item(s) waiting and is generating nothing",
                body=(
                    f"{slug} has {waiting} planned item(s), the oldest waiting "
                    f"{age_h:.1f}h (threshold {ASSET_BLOCKED_HOURS}h), and has "
                    f"started NO generation job since that work arrived.\n\n"
                    f"The scheduler may still be ticking: a failure backoff "
                    f"SKIPS, and a skip is not a gap, so `cadence.gap` stays "
                    f"quiet while an asset produces nothing for hours.\n\n"
                    f"Start here:\n"
                    f"  python -m ops.cadence_status\n"
                    f"  python -m ops.health --dry-run\n"
                    f"and check for unresolved dead letters on this asset -- "
                    f"three in six hours benches it."
                ),
                detail={"asset": slug, "planned_waiting": int(waiting)},
            )
        )
    return findings


#: Where in a cut to look for an unfilled screen.
#:
#: SEVERAL, because a cut is a sequence of shots and a perfectly ordinary one
#: mixes phone shots with shots that have no phone in them -- item 89 was four
#: keyed clips and two of a physical card table. One frame answers for one shot.
_UNFILLED_SAMPLE_TIMES = (1.0, 4.0, 8.0, 12.0)


def _unfilled_fraction(gameplay: Any, path: str, kind: str) -> float:
    """
    The worst unfilled-screen fraction in this artifact, image or video.

    Returns 0.0 for anything unreadable, for `has_key_screen`'s reason: a
    detector that aborts the run it is auditing is a worse failure than the one
    it looks for.
    """
    from PIL import Image

    if kind != "video":
        try:
            with Image.open(path) as still:
                return gameplay.unfilled_screen_fraction(still)
        except Exception:  # noqa: BLE001 -- an unreadable file is not a finding
            return 0.0

    # ACROSS THE WHOLE CUT, not at fixed seconds (2026-09-29). Sampling at
    # `_UNFILLED_SAMPLE_TIMES` missed Gin Rummy Super items 95 and 97, both
    # published with pink phone screens: a shot that falls between the fixed
    # marks, or after the last one, is never looked at. Twelve frames spread
    # evenly over the cut see every shot of a 5-6 shot reel at least twice.
    from generation import gameplay_video

    worst = 0.0
    try:
        stream = gameplay_video._probe(pathlib.Path(path))
        for frame in gameplay_video._frames(
            pathlib.Path(path),
            stream,
            fps=gameplay_video._sample_fps(stream, 12),
            count=12,
        ):
            worst = max(worst, gameplay.unfilled_screen_fraction(frame))
    except Exception:  # noqa: BLE001 -- see the docstring
        return worst
    return worst


def _artifact_paths(asset_path: str, media_paths: Any) -> list[str]:
    """
    Every file a selected variant would publish, in slide order.

    `content_variants.media_paths` (migration 036) holds a carousel's slides,
    with media_paths[0] == asset_path; NULL for single media, which is then
    just `[asset_path]` -- exactly what the audits read before carousels.
    """
    if isinstance(media_paths, list) and media_paths:
        return [str(p) for p in media_paths if p]
    return [str(asset_path)]


def _unfilled_key_in_artifact(conn: psycopg.Connection) -> list[Finding]:
    """
    A selected artifact whose product screen was never filled.

    THE DEFECT THAT REACHED THE FEED TWICE. Items 88 and 94 published to
    Instagram and Facebook showing a flat magenta rectangle where the game
    should be, and all six gates passed them: `vision_qa` reports garbled text,
    visible artifacts and warped logos, and an unfilled chroma key is none of
    those. Item 91 scored 7 for aesthetics with every one of its six shots
    blank.

    This is the only check in this module that looks at PIXELS rather than
    rows, and it exists because that is where the evidence was. The whole class
    was found on 2026-09-22 by opening the artifact and looking at it; this
    does the looking on a schedule.

    VIDEO IS INCLUDED SINCE 2026-09-26, and it was excluded before on an
    assumption that turned out to be false. The note here read "the video lane
    is covered at RENDER time by the per-clip placement instead" -- but
    `gameplay_video.clip_has_key_screen` uses the strict placement mask, so a
    screen whose key arrives desaturated reads to it as "a shot with no phone in
    it" and is skipped silently. Nothing covered the video lane at all. A reel
    published with a flat pink screen on 2026-09-25 and the operator reported it
    for the second time.

    Two things were wrong at once, which is why it was invisible: this query
    said `kind = 'image'`, and `gameplay.has_key_screen` opens its argument with
    Pillow -- handed an `.mp4` it raises, returns False, and reports nothing. So
    even a video that reached here would have passed.

    FRAMES, NOT THE COVER, and the old note was right about why: the cover frame
    is what fooled `qa_gates` on item 89. `_UNFILLED_SAMPLE_TIMES` samples across
    the cut instead, because a cut is a sequence of shots and only some of them
    have a phone in them.
    """
    rows = conn.execute(
        """
        SELECT cv.id, cv.content_item_id, cv.asset_path, ci.kind, cv.media_paths
          FROM content_variants cv
          JOIN content_items ci ON ci.id = cv.content_item_id
         WHERE cv.is_selected
           AND cv.asset_path IS NOT NULL
           AND ci.kind IN ('image', 'video')
           -- ALREADY DEALT WITH IS NOT A FINDING. Items 90 and 92 were
           -- declined on 2026-09-22 at 14:07 for exactly this defect, and the
           -- first version of this check paged about them on 2026-09-23 at
           -- 19:39 -- 29 hours later -- because it read `is_selected` on the
           -- VARIANT and never looked at the ITEM. The operator was asked to
           -- decline two posts that could not be declined, which is
           -- `ops/deadletter.py`'s own warning arriving from a new direction:
           -- "an alert nobody can clear is an alert people learn to ignore".
           AND ci.status NOT IN (
               'declined', 'discarded', 'cancelled', 'gate_failed',
               'refused', 'generation_failed', 'undirected'
           )
           -- THE CURSOR ONLY EVER MOVES FORWARD, and that has a consequence
           -- worth knowing before you extend this check. Widening its coverage
           -- -- a new artifact kind, a new detector -- does NOT apply to
           -- anything already audited: those variant ids are below the cursor
           -- and are never looked at again. When video was added on
           -- 2026-09-26 the cursor already sat at the newest variant, so the
           -- existing queue had to be swept by hand (it came back clean).
           --
           -- The cursor is still right for the steady state: this opens files
           -- and decodes frames, and re-reading every artifact every ten
           -- minutes would cost real time to re-learn what it already knows.
           -- But an extension needs a one-off backfill, and forgetting that is
           -- how a widened check quietly protects only the future.
           AND cv.id > coalesce(
                 (SELECT max((detail->>'variant_id')::int) FROM events
                   WHERE category = 'health.output_audited'), 0)
         ORDER BY cv.id
         LIMIT %s
        """,
        (OUTPUT_AUDIT_LIMIT,),
    ).fetchall()
    if not rows:
        return []

    # Imported here rather than at module scope: this pulls numpy and Pillow in,
    # and the health job runs every ten minutes whether or not there is an
    # artifact to open.
    from generation import gameplay

    findings: list[Finding] = []
    highest = 0
    for variant_id, item_id, asset_path, kind, media_paths in rows:
        highest = max(highest, int(variant_id))
        path = None
        # EVERY SLIDE of a carousel (2026-10-06), not just the cover in
        # `asset_path`: slide 4 publishes exactly as visibly as slide 1, and a
        # cursor-based audit that only read the cover would mark the whole
        # variant audited with nine artifacts never opened. The first flagged
        # slide is reported; single media is the one-element case.
        for candidate in _artifact_paths(asset_path, media_paths):
            try:
                # `unfilled_screen_fraction`, NOT `has_key_screen`. The second
                # asks the PLACEMENT question -- "is there a screen here to
                # paste onto" -- with the strict mask that must stay strict so
                # gameplay is never pasted onto a purple cushion. This asks
                # whether a FINISHED artifact shipped with a hole in it, which
                # tolerates a relaxed colour test because it pays for it with a
                # flatness test, and because being wrong costs a review rather
                # than a ruined post.
                if _unfilled_fraction(gameplay, candidate, kind):
                    path = candidate
                    break
            except Exception:  # noqa: BLE001 - an unreadable file is not a finding
                # Under the service this runs as SYSTEM and the durable
                # directory is readable; a file that has aged out of a work dir
                # is gone, not broken, and must not page.
                continue
        if path is None:
            continue
        findings.append(
            Finding(
                kind="output.unfilled_key",
                subject=f"variant:{variant_id}",
                title=f"item {item_id} was selected with an unfilled product screen",
                body=(
                    f"Variant {variant_id} (content item {item_id}) is SELECTED "
                    f"and its image still carries a key-coloured region big "
                    f"enough to be a screen. The real capture was never placed, "
                    f"so what would publish is the raw chroma key -- a flat "
                    f"magenta rectangle where the product should be.\n\n"
                    f"This is what items 88 and 94 put on Instagram and "
                    f"Facebook on 2026-09-22. No QA gate catches it: a flat "
                    f"magenta screen is not garbled text, an artifact or a "
                    f"warped logo.\n\n"
                    f"Look at it: {path}\n"
                    f"Then decline it: ops.regenerate.decline_item"
                ),
                detail={"variant_id": int(variant_id), "content_item_id": int(item_id)},
            )
        )

    if highest:
        # A HIGH-WATER MARK RATHER THAN A RE-SCAN. Decoding every selected image
        # on every sweep would grow without bound and re-page about artifacts
        # already judged. The marker is an event so it survives restarts and is
        # greppable, and it advances even when nothing was wrong -- otherwise a
        # single clean sweep would re-open everything behind it.
        log_event(
            conn,
            "health.output_audited",
            variant_id=highest,
            audited=len(rows),
            flagged=len(findings),
        )
    return findings


def _unplayable_artifact(conn: psycopg.Connection) -> list[Finding]:
    """
    A selected artifact that is corrupt, truncated, or has no picture in it.

    Operator, 2026-09-23: "if video screenshot is distorted or the
    videoscreenshot not running corretly or is corrupt in some way, as well for
    image posts if the image is distorted in any way".

    WHAT THIS MEASURES, and the boundary is deliberate. Everything here is a
    FACT ABOUT THE FILE that a decoder answers yes or no: ffprobe cannot
    describe it, it carries no video stream, it has zero duration or zero
    frames, Pillow cannot decode it, its dimensions are degenerate. Those are
    measurements, which is the only reason `maintenance/remediate.py` is
    allowed to act on them without asking.

    WHAT THIS DOES NOT MEASURE, said plainly so nobody later assumes it does:
    "the picture looks wrong". Warped hands, melted lettering, an implausible
    scene -- those are JUDGEMENTS, they already have a home in `vision_qa`'s
    `warped_logo` / `visible_artifacts` verdicts, and a pixel heuristic
    pretending to cover them would be the worst of both: confident, wrong, and
    acting unattended. A distorted-but-decodable render is out of scope here
    and in scope for the gate that already looks at it.

    The one distortion that IS a fact -- a render whose dimensions or aspect do
    not match what was requested -- is already refused at generation time by
    `qa_gates`' `spec` verdict, before anything is selected. Re-checking it
    here would duplicate a gate rather than close a gap.
    """
    rows = conn.execute(
        """
        SELECT cv.id, cv.content_item_id, cv.asset_path, ci.kind, cv.media_paths
          FROM content_variants cv
          JOIN content_items ci ON ci.id = cv.content_item_id
         WHERE cv.is_selected
           AND cv.asset_path IS NOT NULL
           AND ci.status NOT IN (
               'declined', 'discarded', 'cancelled', 'gate_failed',
               'refused', 'generation_failed', 'undirected'
           )
           AND cv.id > coalesce(
                 (SELECT max((detail->>'variant_id')::int) FROM events
                   WHERE category = 'health.media_audited'), 0)
         ORDER BY cv.id
         LIMIT %s
        """,
        (OUTPUT_AUDIT_LIMIT,),
    ).fetchall()
    if not rows:
        return []

    findings: list[Finding] = []
    highest = 0
    for variant_id, item_id, asset_path, kind, media_paths in rows:
        highest = max(highest, int(variant_id))
        # Every slide of a carousel (2026-10-06), for `_artifact_paths`'
        # reason; the first undecodable one is the finding.
        problem = None
        path = asset_path
        for candidate in _artifact_paths(asset_path, media_paths):
            problem = _media_problem(candidate, str(kind))
            if problem is not None:
                path = candidate
                break
        if problem is None:
            continue
        findings.append(
            Finding(
                kind="output.unplayable",
                subject=f"variant:{variant_id}",
                title=f"item {item_id} was selected with an unusable {kind}",
                body=(
                    f"Variant {variant_id} (content item {item_id}) is SELECTED "
                    f"and its {kind} cannot be decoded: {problem}\n\n"
                    f"This is a fact about the FILE, not an opinion about the "
                    f"picture -- a decoder refused it. Publishing it would put "
                    f"a broken asset on a real account.\n\n"
                    f"The file: {path}"
                ),
                detail={
                    "variant_id": int(variant_id),
                    "content_item_id": int(item_id),
                    "problem": problem,
                },
            )
        )

    if highest:
        log_event(
            conn,
            "health.media_audited",
            variant_id=highest,
            audited=len(rows),
            flagged=len(findings),
        )
    return findings


def _media_problem(path: str, kind: str) -> str | None:
    """
    Why this file is unusable, or None if a decoder accepts it.

    A MISSING FILE IS NOT A PROBLEM HERE. An artifact that has aged out of a
    work directory is gone, not corrupt, and paging about it would turn a
    cleanup into an incident on every sweep -- the same rule
    `_unfilled_key_in_artifact` already follows.
    """
    import pathlib

    target = pathlib.Path(path)
    try:
        if not target.is_file() or target.stat().st_size == 0:
            return None if not target.is_file() else "the file is zero bytes"
    except OSError:
        return None

    if kind == "video":
        import json as _json
        import subprocess

        from ops.install_ffmpeg import FFPROBE

        try:
            result = subprocess.run(
                [
                    str(FFPROBE), "-v", "error", "-print_format", "json",
                    "-show_streams", "-show_format", str(target),
                ],
                capture_output=True, text=True, timeout=120,
                env=ffmpeg_env(),
            )
        except Exception as exc:  # noqa: BLE001 - a probe that cannot run is not a verdict
            logger.warning("ffprobe unavailable for %s: %s", target.name, type(exc).__name__)
            return None
        if result.returncode != 0:
            return f"ffprobe refused it: {result.stderr.strip()[:200]}"
        try:
            described = _json.loads(result.stdout or "{}")
        except ValueError:
            return "ffprobe returned output that is not JSON"
        streams = [s for s in described.get("streams", []) if s.get("codec_type") == "video"]
        if not streams:
            return "it carries no video stream"
        try:
            duration = float(described.get("format", {}).get("duration", 0.0))
        except (TypeError, ValueError):
            duration = 0.0
        if duration <= 0.0:
            return "its duration is zero, so there is nothing to play"
        return None

    try:
        from PIL import Image

        with Image.open(target) as image:
            image.load()
            width, height = image.size
    except Exception as exc:  # noqa: BLE001 - a decoder refusing IS the finding
        return f"the image could not be decoded ({type(exc).__name__})"
    if width <= 1 or height <= 1:
        return f"its dimensions are degenerate ({width}x{height})"
    return None



#: How far ahead an active brand should have something on its calendar.
DARK_ASSET_LOOKAHEAD_DAYS = 7
#: ...and how recently it should have published, before it counts as dark.
DARK_ASSET_QUIET_HOURS = 72


def _dark_assets(conn: psycopg.Connection) -> list[Finding]:
    """
    An ACTIVE brand with nothing planned and nothing published lately.

    Found 2026-10-30: Blitzmate had not posted since 10-18 and E4 since 10-23,
    and nothing paged. Neither had ever completed a strategy run, so the weekly
    calendar tick skipped their channels (`channels_skipped: 4` in its event)
    once their hand-seeded launch content ran out. Every other check was green
    because nothing FAILED -- the calendar simply had no tactic to plan from.
    """
    rows = conn.execute(
        """
        SELECT a.slug
          FROM assets a
         WHERE a.status = 'active'
           AND EXISTS (SELECT 1 FROM channels ch WHERE ch.asset_id = a.id)
           AND NOT EXISTS (
               SELECT 1 FROM content_items ci
                WHERE ci.asset_id = a.id
                  AND ci.planned_for BETWEEN now()
                      AND now() + make_interval(days => %s))
           AND NOT EXISTS (
               SELECT 1 FROM publications p
                 JOIN channels ch ON ch.id = p.channel_id
                WHERE ch.asset_id = a.id AND p.status = 'published'
                  AND p.published_at > now() - make_interval(hours => %s))
         ORDER BY a.slug
        """,
        (DARK_ASSET_LOOKAHEAD_DAYS, DARK_ASSET_QUIET_HOURS),
    ).fetchall()
    return [
        Finding(
            kind="asset.dark",
            subject=slug,
            title=f"{slug} has nothing planned and has not posted in {DARK_ASSET_QUIET_HOURS}h",
            body=(
                f"Active brand {slug} has no content planned for the next "
                f"{DARK_ASSET_LOOKAHEAD_DAYS} days and no publication in the last "
                f"{DARK_ASSET_QUIET_HOURS}h. The usual cause is no completed "
                f"strategy run, so the weekly calendar skips its channels. Check "
                f"its latest pipeline_runs of type 'strategy'."
            ),
            detail={"asset": slug},
        )
        for (slug,) in rows
    ]


def _missing_first_comments(conn: psycopg.Connection) -> list[Finding]:
    """
    Posts whose link comment did not stay up even after it was posted again.

    `community.first_comment_check` re-posts a missing first comment once; a
    post that is still without it on the next look had its comment REMOVED by
    the platform (spam filtering is the usual reason), which no retry fixes.
    """
    rows = conn.execute(
        """
        SELECT ch.platform, a.slug, count(*)
          FROM events e
          JOIN publications p ON p.id = (e.detail->>'publication_id')::bigint
          JOIN channels ch ON ch.id = p.channel_id
          JOIN assets a ON a.id = ch.asset_id
         WHERE e.category = 'community.first_comment_checked'
           AND e.detail->>'outcome' = 'still_missing'
           AND e.ts > now() - interval '72 hours'
         GROUP BY 1, 2 ORDER BY 2, 1
        """
    ).fetchall()
    return [
        Finding(
            kind="first_comment.missing",
            subject=f"{slug}/{platform}",
            title=f"{slug} {platform}: {n} post(s) lost their link comment",
            body=(
                f"{n} {slug} {platform} post(s) in the last 72h have no link "
                f"comment, even after the system posted it again. The platform "
                f"is likely removing it: open one post and check the comments "
                f"and the page's moderation / spam settings."
            ),
            detail={"asset": slug, "platform": platform, "posts": n},
        )
        for platform, slug, n in rows
    ]


#: A channel whose recent, already-mature posts have NO metrics at all. Posts
#: must be older than this before their silence counts (FB/IG maturation is
#: 3 days, REQ-004; one day of provider lag on top)...
DARK_METRICS_MIN_AGE_DAYS = 4
#: ...published inside this window...
DARK_METRICS_WINDOW_DAYS = 14
#: ...and at least this many of them, so one slow post is not a channel outage.
DARK_METRICS_MIN_POSTS = 3


def _metrics_dark_channels(conn: psycopg.Connection) -> list[Finding]:
    """
    A whole CHANNEL whose mature posts produce zero readings.

    Found 2026-11-21: Zernio stopped syncing Facebook analytics on 2026-10-13
    for every page at once, and the new Blitzmate/E4 Instagram accounts never
    produced a reading. 315 posts went unmeasured for five weeks; the learning
    loop silently fell back to Instagram-only for three brands and learned
    nothing at all for three others. Each post was marked `sync_stalled` on its
    own and nothing said "a platform stopped" -- that sentence is this check.
    """
    rows = conn.execute(
        """
        SELECT a.slug, ch.platform, count(*) AS posts, min(p.published_at)
          FROM publications p
          JOIN channels ch ON ch.id = p.channel_id
          JOIN assets a ON a.id = ch.asset_id
         WHERE p.status = 'published'
           AND p.published_at < now() - make_interval(days => %s)
           AND p.published_at > now() - make_interval(days => %s)
         GROUP BY a.slug, ch.platform, ch.id
        HAVING count(*) >= %s
           AND NOT EXISTS (
               SELECT 1 FROM metrics_timeseries m
                 JOIN publications p2 ON p2.id = m.publication_id
                WHERE p2.channel_id = ch.id
                  AND p2.published_at < now() - make_interval(days => %s)
                  AND p2.published_at > now() - make_interval(days => %s))
         ORDER BY a.slug, ch.platform
        """,
        (
            DARK_METRICS_MIN_AGE_DAYS,
            DARK_METRICS_WINDOW_DAYS,
            DARK_METRICS_MIN_POSTS,
            DARK_METRICS_MIN_AGE_DAYS,
            DARK_METRICS_WINDOW_DAYS,
        ),
    ).fetchall()
    return [
        Finding(
            kind="metrics.channel_dark",
            subject=f"{slug}/{platform}",
            title=f"{slug} {platform}: {n} mature post(s), zero metrics",
            body=(
                f"None of {slug}'s last {n} {platform} post(s) older than "
                f"{DARK_METRICS_MIN_AGE_DAYS} days has a single metrics reading. "
                f"This is a channel-level outage, not slow posts: the learning "
                f"loop is blind on this channel. Check the provider's analytics "
                f"for the account (Zernio daily-metrics / the account's "
                f"isActive flag) and reconnect it if needed."
            ),
            detail={"asset": slug, "platform": platform, "posts": n},
        )
        for slug, platform, n, _oldest in rows
    ]


#: A token Zernio has not refreshed this close to expiry is a real risk. Zernio
#: refreshes on its own (`lastTokenRefreshAt`), so a wider window would page about
#: tokens it was about to renew anyway.
BRIDGE_TOKEN_WARN_DAYS = 3

#: The bridge's account list is read at most this often. The health sweep runs every
#: ten minutes; a disconnection is a days-scale problem (E4 IG sat rejected 4 weeks).
BRIDGE_ACCOUNTS_TTL_SECONDS = 3600

_BRIDGE_CACHE: dict[str, Any] = {"at": 0.0, "accounts": None}

_ZERNIO_ID = __import__("re").compile(r"^[0-9a-f]{24}$")


def _fetch_bridge_accounts() -> list[dict[str, Any]]:
    import time

    if _BRIDGE_CACHE["accounts"] is None or time.monotonic() - _BRIDGE_CACHE["at"] > BRIDGE_ACCOUNTS_TTL_SECONDS:
        from metrics.collector import _bridge_accounts

        _BRIDGE_CACHE["accounts"] = _bridge_accounts()
        _BRIDGE_CACHE["at"] = time.monotonic()
    return _BRIDGE_CACHE["accounts"]


def _bridge_account_health(
    conn: psycopg.Connection, fetch: Any = None
) -> list[Finding]:
    """
    A publishing account the bridge has disconnected, or whose token is about to lapse.

    Found 2026-11-21: E4's Instagram went `isActive: false` / `needsReconnection:
    true` in Zernio on 2026-10-23 and every post to it was rejected (403) for four
    weeks without a single page -- each failure was recorded per post and nothing
    said "the account is gone". Only channels this system publishes to are checked
    (matched by `accounts.credential_ref`); an unreadable bridge is not a finding
    here (`metrics.stream_silent` and the publish path own that).
    """
    refs = {
        str(ref).strip(): (slug, platform)
        for ref, slug, platform in conn.execute(
            "SELECT acc.credential_ref, a.slug, ch.platform FROM accounts acc "
            "JOIN channels ch ON ch.id = acc.channel_id JOIN assets a ON a.id = ch.asset_id "
            # Paused channels excluded: E4 IG was paused 2026-11-22 while its
            # Meta appeal is pending -- a known, deliberate state, not a page.
            "WHERE acc.status = 'active' AND acc.credential_ref IS NOT NULL "
            "AND ch.status = 'active'"
        ).fetchall()
        if ref and _ZERNIO_ID.match(str(ref).strip())
    }
    if not refs:
        return []
    try:
        accounts = (fetch or _fetch_bridge_accounts)()
    except Exception:  # noqa: BLE001 -- see docstring: not this check's failure
        return []
    import datetime as _dt

    now = _dt.datetime.now(_dt.timezone.utc)
    findings: list[Finding] = []
    for account in accounts:
        ref = str(account.get("_id") or "")
        if ref not in refs:
            continue
        slug, platform = refs[ref]
        subject = f"{slug}/{platform}"
        if account.get("isActive") is False or account.get("needsReconnection") is True:
            findings.append(Finding(
                kind="bridge.account_disconnected",
                subject=subject,
                title=f"{slug} {platform} is disconnected in Zernio",
                body=(
                    f"Zernio reports {slug}'s {platform} account "
                    f"(@{account.get('username')}) as isActive={account.get('isActive')}, "
                    f"needsReconnection={account.get('needsReconnection')}. Every publish to it "
                    f"will be rejected until it is reconnected in the Zernio dashboard "
                    f"(Accounts -> Reconnect). Stale publish intents for this channel need a "
                    f"verdict (python -m ops.publish_recover) BEFORE reconnecting, so weeks-old "
                    f"posts do not go out."
                ),
                detail={"asset": slug, "platform": platform, "account": ref},
            ))
            continue
        expires = account.get("tokenExpiresAt")
        if isinstance(expires, str):
            try:
                at = _dt.datetime.fromisoformat(expires.replace("Z", "+00:00"))
            except ValueError:
                continue
            days = (at - now).total_seconds() / 86400
            if days < BRIDGE_TOKEN_WARN_DAYS:
                findings.append(Finding(
                    kind="bridge.token_expiring",
                    subject=subject,
                    title=f"{slug} {platform} token {'expired' if days < 0 else 'expires'} {at:%Y-%m-%d %H:%M} UTC",
                    body=(
                        f"Zernio has not refreshed {slug}'s {platform} token and it "
                        f"{'lapsed' if days < 0 else f'lapses in {days:.1f} days'}. If it lapses, "
                        f"publishing to this channel stops. Reconnect the account in the Zernio "
                        f"dashboard to issue a fresh token."
                    ),
                    detail={"asset": slug, "platform": platform, "account": ref, "expires": expires},
                ))
    return findings


#: From this local weekday on (0=Mon), next week must already be planned. The weekly
#: calendar tick fires Thursday 04:45 UTC; Friday leaves a day for the hourly
#: catch-up before this pages.
PLAN_DEADLINE_WEEKDAY = 4


def _unmapped_family_labels(conn: psycopg.Connection) -> list[Finding]:
    """
    Hook/topic labels with no family (`attribute_families`), operator 2026-11-25.

    They still learn -- on their exact label, as before family pooling -- so this
    is a reading, not a fault. It exists so the family map does not rot
    silently: a label the SMM coined without declaring a family, or one the
    seed missed, shows up here. Fix: map it in `config/learning_families.yaml`
    and re-run `python -m ops.seed_attribute_families`.
    """
    from learning.families import unmapped_labels

    try:
        # A savepoint: before migration 041 the table is absent, and a failed
        # query must not abort the transaction the later checks run in.
        with conn.transaction():
            labels = unmapped_labels(conn)
    except Exception:  # noqa: BLE001 -- report-only
        return []
    if not labels:
        return []
    return [
        Finding(
            kind="learning.unmapped_labels",
            subject="attribute_families",
            title=f"{len(labels)} hook/topic label(s) have no family",
            body=(
                "These labels pool on their exact name only, so they learn "
                "nothing from similar labels on other brands. Map them in "
                "config/learning_families.yaml, then run "
                "`python -m ops.seed_attribute_families`."
            ),
            detail={"labels": [list(x) for x in labels[:50]], "count": len(labels)},
        )
    ]


def _plan_missing(conn: psycopg.Connection, now: Any = None) -> list[Finding]:
    """
    A live channel with no planned items for the current week, or for next week by Friday.

    Found 2026-11-21: the PC slept through Thursday's calendar tick, the catch-up
    only ran at startup, and 2026-11-16..22 went out with nothing planned on nine of
    eleven channels. Nothing paged, because nothing FAILED -- a week that was never
    planned produces no error. The hourly catch-up (666f221) is the fix; this is the
    alarm behind it. "Live" = the channel's publishing account is active.
    """
    import datetime as _dt

    from strategy.allocator import AUDIENCE_TZ

    local = (now or _dt.datetime.now(_dt.timezone.utc)).astimezone(AUDIENCE_TZ)
    monday = _dt.datetime.combine(
        local.date() - _dt.timedelta(days=local.weekday()), _dt.time(), AUDIENCE_TZ
    )
    # Tue..Thu for the current week: by the weekend a dark week is history, and the
    # next-week check is the one that can still change something.
    weeks = [("this week", monday)] if 1 <= local.weekday() < PLAN_DEADLINE_WEEKDAY else []
    if local.weekday() >= PLAN_DEADLINE_WEEKDAY:
        weeks.append(("next week", monday + _dt.timedelta(days=7)))
    findings: list[Finding] = []
    for label, start in weeks:
        rows = conn.execute(
            """
            SELECT a.slug, ch.platform
              FROM channels ch
              JOIN assets a ON a.id = ch.asset_id
              JOIN accounts acc ON acc.channel_id = ch.id AND acc.status = 'active'
             -- A channel the operator PAUSED plans nothing on purpose (E4
             -- Instagram, 2026-11-22, Meta appeal). Without this it raised a
             -- critical finding every sweep -- 655 in the week to 2026-11-30.
             WHERE ch.status = 'active'
               AND NOT EXISTS (
                   SELECT 1 FROM content_items ci
                     JOIN tactics t ON t.id = ci.tactic_id
                     JOIN strategies s ON s.id = t.strategy_id
                    WHERE s.channel_id = ch.id
                      AND ci.planned_for >= %s AND ci.planned_for < %s)
             ORDER BY a.slug, ch.platform
            """,
            (start, start + _dt.timedelta(days=7)),
        ).fetchall()
        if rows:
            names = ", ".join(f"{s}/{p}" for s, p in rows)
            findings.append(Finding(
                kind="calendar.next_week_unplanned",
                subject=f"{start.date()}",
                title=f"{len(rows)} channel(s) have nothing planned {label} ({start.date()})",
                body=(
                    f"No content items are planned for the week of {start.date()} on: {names}. "
                    f"Those channels will publish nothing that week. Run the weekly calendar "
                    f"tick (orchestrator.main.trigger_weekly_calendar_tick) or check why the "
                    f"Thursday tick and its hourly catch-up did not fire (machine asleep, "
                    f"strategy_trigger_enabled off, no strategy in force)."
                ),
                detail={"week_start": str(start.date()), "channels": [f"{s}/{p}" for s, p in rows]},
            ))
    return findings


CHECKS = (
    _stalled_runs,
    _spend_refusals,
    _silent_event_stream,
    _unresolved_dead_letters,
    _stale_intents,
    _asset_bucket,
    _ffmpeg_toolchain,
    _stale_credentials,
    _block_rate,
    _build_identity,
    _backup_recency,
    _metrics_stream,
    _publish_stuck,
    _stale_approvals,
    _undecided_briefs,
    _link_click_stream,
    _cadence_gaps,
    _asset_generation_blocked,
    _unfilled_key_in_artifact,
    _unplayable_artifact,
    _dark_assets,
    _missing_first_comments,
    _metrics_dark_channels,
    _bridge_account_health,
    _plan_missing,
    _unmapped_family_labels,
)


# ---------------------------------------------------------------------------
# Paging, with a cooldown
# ---------------------------------------------------------------------------


def _suppressed_keys(conn: psycopg.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT detail->>'key' FROM events "
        "WHERE category = 'health.paged' "
        "AND ts > now() - make_interval(mins => %s)",
        (COOLDOWN_MINUTES,),
    ).fetchall()
    return {r[0] for r in rows if r[0]}


def check_health(
    conn: psycopg.Connection, notifier: Any | None = None
) -> list[Finding]:
    """
    Run every check, page about anything new, and return ALL findings.

    Returns findings even when the page was suppressed by the cooldown, because
    the caller (and the test suite) is asking "what is wrong", not "what did we
    just shout about". Never raises for a notifier failure: a pager that is down
    must not stop the remaining checks from running, or one unreachable channel
    silently turns a five-signal health check into a one-signal one.
    """
    # Captured BEFORE anything is written, so this run's own events can never
    # fall inside its own cursor window.
    high_water = conn.execute("SELECT COALESCE(max(id), 0) FROM events").fetchone()[0]
    since_id = _last_checked_event_id(conn)

    findings: list[Finding] = []
    for check in CHECKS:
        if check is _spend_refusals:
            findings.extend(check(conn, since_id))
        else:
            findings.extend(check(conn))

    suppressed = _suppressed_keys(conn)

    for finding in findings:
        # `detail` is NESTED, not splatted into the kwargs. A finding's own
        # detail legitimately contains a `kind` field (the intent check's
        # intent kind), and splatting collides with this event's own `kind`
        # with a TypeError from inside the failure-reporting path -- i.e. the
        # health check would crash on precisely the condition it was reporting.
        #
        # `severity`, `title` and `body` are recorded HERE, by the process that
        # ran the check, and that is a D-56 requirement rather than a
        # convenience. The dashboard is a separate service and
        # `tests/test_health.py::test_build_identity_is_not_reachable_from_the_
        # dashboard_process` forbids it from importing this module at all -- so
        # a health panel that wanted to tier findings would otherwise have to
        # keep its own copy of `SEVERITY_BY_KIND`, which is a second severity
        # policy that can disagree with this one about how loud a real problem
        # is. Writing the severity into the event means the operator reads the
        # tier the CHECK assigned, not one a reader re-derived later.
        #
        # `severity_for`, not a `.get`: an unmapped kind must come out
        # `critical`, and going through the function is what keeps that
        # loud-by-default rule in one place.
        log_event(
            conn,
            "health.finding",
            kind=finding.kind,
            subject=finding.subject,
            severity=severity_for(finding.kind),
            title=finding.title,
            body=finding.body,
            detail=finding.detail,
        )
        if severity_for(finding.kind) == "info":
            # Recorded above, never paged. Info is the tier for readings, not
            # problems -- see the note on SEVERITY_BY_KIND. The dashboard
            # renders the event; the phone stays quiet.
            continue
        if finding.key in suppressed:
            logger.info("finding %s suppressed by cooldown", finding.key)
            continue
        if notifier is None:
            continue
        try:
            notifier.page(
                finding.title,
                finding.body,
                kind=finding.kind,
                subject=finding.subject,
            )
        except Exception as exc:
            logger.exception("failed to page about %s", finding.key)
            log_event(
                conn,
                "page.failed",
                title=finding.title,
                page_error=f"{type(exc).__name__}: {exc}",
                kind=finding.kind,
            )
        else:
            log_event(conn, "health.paged", key=finding.key, kind=finding.kind)

    # Written LAST and with the pre-run high water mark: the cursor advances
    # only past events that existed when the checks ran.
    log_event(
        conn,
        "health.checked",
        last_event_id=high_water,
        findings=len(findings),
        kinds=sorted({f.kind for f in findings}),
    )
    return findings


#: How long the DIRECT database-unreachable page stays quiet after one is
#: sent. Six hours, matching `orchestrator.state_machine.PAGE_COOLDOWN` by
#: value rather than import (that dedupe lives in the database, which is
#: exactly what is unreachable when this fires): a dead database re-announces
#: itself a few times a day without burying the phone under 144 sweeps'
#: worth of identical pages. In-process state, so a service restart re-arms
#: it -- the correct direction, since a restart is when the operator most
#: needs to hear the database is still gone.
DB_UNREACHABLE_PAGE_COOLDOWN_HOURS = 6

_last_db_unreachable_page_monotonic: float | None = None


def _page_db_unreachable(notifier: Any, error: str) -> None:
    """
    Page WITHOUT the database, at most once per cooldown per process.

    Every other alert path in this system -- page dedupe, dead letters, the
    health findings themselves -- needs a working database before it reaches
    Telegram, so "the database is gone" was the one failure the whole
    alerting stack was structurally unable to report. This is the exception:
    straight to the notifier, deduped by an in-process timestamp because the
    durable dedupe table is on the far side of the outage.
    """
    global _last_db_unreachable_page_monotonic
    import time

    if notifier is None:
        return
    now = time.monotonic()
    if (
        _last_db_unreachable_page_monotonic is not None
        and now - _last_db_unreachable_page_monotonic
        < DB_UNREACHABLE_PAGE_COOLDOWN_HOURS * 3600
    ):
        logger.info("database-unreachable page suppressed by in-process cooldown")
        return
    # Stamped BEFORE the send attempt: a notifier that is also failing must
    # not be hammered once per ten-minute sweep.
    _last_db_unreachable_page_monotonic = now
    try:
        notifier.page(
            "The health job cannot reach the database",
            (
                f"Every health check, every dead letter and every deduped "
                f"page depends on the database, so while it is unreachable "
                f"this page is the ONLY alarm there is. The sweep failed "
                f"with: {error}\n\n"
                f"At most one of these per "
                f"{DB_UNREACHABLE_PAGE_COOLDOWN_HOURS}h per process; the "
                f"external watchdog (ops/watchdog.py, Task Scheduler) is the "
                f"backstop if this process dies entirely."
            ),
            kind="health.db_unreachable",
        )
    except Exception:
        logger.exception("could not deliver the database-unreachable page")


def health_job() -> list[Finding]:
    """
    Scheduler entrypoint. Owns its connection; never raises into APScheduler.

    A health check that kills its own job removes the thing watching for silent
    failure -- which is itself a silent failure, and the most ironic possible
    one.

    When `get_conn()` itself fails -- or the sweep dies partway, which over a
    networked pooler almost always means the same dead connection -- the
    operator is paged DIRECTLY, skipping every DB-dependent dedupe, because a
    health job that goes quiet precisely when the database disappears is a
    watchdog that dies with the thing it watches. Bounded by an in-process
    cooldown; see `_page_db_unreachable`.
    """
    from db.client import get_conn
    from notify import build_notifier

    try:
        notifier = build_notifier()
    except Exception:
        logger.exception("no notifier available; running checks without paging")
        notifier = None

    try:
        with get_conn() as conn:
            return check_health(conn, notifier)
    except Exception as exc:
        logger.exception("health check failed")
        _page_db_unreachable(notifier, f"{type(exc).__name__}: {exc}")
        return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.health")
    parser.add_argument(
        "--dry-run", action="store_true", help="report findings, page nobody"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from db.client import get_conn

    notifier = None
    if not args.dry_run:
        from notify import build_notifier

        notifier = build_notifier()

    with get_conn() as conn:
        findings = check_health(conn, notifier)

    if not findings:
        print("Healthy: no findings.")
        return 0
    for finding in findings:
        print(f"[{finding.kind}] {finding.title}\n    {finding.body}\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
