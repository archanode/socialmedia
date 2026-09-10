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
import pathlib
import subprocess
import sys
from typing import Any

import psycopg

from db.client import log_event
from orchestrator.reaper import DEFAULT_STALE_AFTER_MINUTES

logger = logging.getLogger(__name__)

__all__ = [
    "ACCOUNT_TOKEN_LAPSED_GRACE_HOURS",
    "BLOCK_EVENT_CATEGORY",
    "BLOCK_RATE_THRESHOLD",
    "BLOCK_RATE_WINDOW_HOURS",
    "COOLDOWN_MINUTES",
    "DEAD_LETTER_AGE_HOURS",
    "Finding",
    "HIGGSFIELD_SUBJECT",
    "INTENT_STALE_HOURS",
    "ORCHESTRATOR_STARTED_CATEGORY",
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

# The tracer fires every 15 minutes, so a full day of silence is roughly 96
# missed triggers. Generous on purpose: this check's value is catching a
# permanent stop, and a tight threshold would trade that for false alarms during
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
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception:  # noqa: BLE001 - git being unusable is not this job's problem
        logger.info("git rev-parse was unusable; skipping the build-identity check")
        return None
    if completed.returncode != 0:
        return None
    sha = completed.stdout.strip()
    return sha or None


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
                f"    nssm restart MediaSystemOrchestrator\n"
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
# Severity
# ---------------------------------------------------------------------------

#: What 07-06's health view reads to render the Critical / Warning tiering.
#:
#: `warning` is reserved for the two findings that describe a MISSING
#: PRECONDITION rather than a system that has stopped: nothing is failing yet
#: and nothing has been lost, but the next run of the affected lane will fail.
#: Everything else is a system that is already not doing its job.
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


def health_job() -> list[Finding]:
    """
    Scheduler entrypoint. Owns its connection; never raises into APScheduler.

    A health check that kills its own job removes the thing watching for silent
    failure -- which is itself a silent failure, and the most ironic possible
    one.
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
    except Exception:
        logger.exception("health check failed")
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
