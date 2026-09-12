"""
The external dead-man's switch: pages when the WHOLE service is the casualty.

    .venv\\Scripts\\python.exe -m ops.watchdog            # check, page if warranted
    .venv\\Scripts\\python.exe -m ops.watchdog --dry-run  # check, page nobody

WHY THIS PROCESS EXISTS, AND WHY IT MUST NOT SHARE THE ORCHESTRATOR'S FATE
---------------------------------------------------------------------------
Every alert path inside the orchestrator -- the health job, page dedupe, dead
letters, the reaper -- runs IN the orchestrator's process and THROUGH the
database. A crashed service pages nobody, because the pager died with it. A
dead database pages nobody durable, because the dedupe bookkeeping lives in
the thing that is gone. `ops/health._page_db_unreachable` covers the second
case from inside a still-running process; this module covers the first, from
a process the failure cannot reach: Windows Task Scheduler runs it on its own
clock, it reads two facts, and it speaks to Telegram directly from the stored
secrets with no import of the notifier stack a bad deploy might have broken.

INSTALLATION -- Task Scheduler, NEVER the NSSM service
-------------------------------------------------------
Deliberately NOT registered in the NSSM service or the APScheduler roster: a
watchdog that runs inside the process it watches is decoration. Install it
once, elevated, as a SYSTEM task every 30 minutes:

    schtasks /Create /TN "MediaSystemWatchdog" /RU SYSTEM /SC MINUTE /MO 30 ^
      /TR "cmd /c cd /d C:\\Users\\dangh\\Projects\\media && .venv\\Scripts\\python.exe -m ops.watchdog"

(Verify with `schtasks /Query /TN MediaSystemWatchdog`; remove with
`schtasks /Delete /TN MediaSystemWatchdog /F`.) SYSTEM, because the machine
secret store is ACLed to SYSTEM/Administrators/operator (CLAUDE.md deviation
3) and the task must run with nobody logged in.

WHAT IT CHECKS -- exactly two facts, both cheap
------------------------------------------------
1. Is the NSSM service RUNNING? Asked of `sc.exe query` by absolute
   System32 path: `nssm.exe` lives wherever the operator unpacked it and is
   not on SYSTEM's PATH, while sc.exe is on every Windows install, and the
   service state it reports is the same one nssm would.
2. Is the newest `health.checked` event fresh? A direct database read,
   through `db.client.get_conn` -- D-05 makes that module the only legal
   place a connection is constructed, and a watchdog is not an exemption. A
   database that cannot be reached is itself the second alarm condition.

Both quiet means the orchestrator is alive AND its own watchdog (the health
job) is running AND the database answers -- which is the whole chain this
module exists to prove.

PAGING -- direct, scrubbed, rate-limited by a FILE
---------------------------------------------------
The Telegram call is raw stdlib urllib against the Bot API, secrets read from
the machine store at call time. The bot token is a URL path segment, so every
failure message below is scrubbed before it can reach a log (the same T-01-22
threat `notify/telegram.py` documents; the defence is re-implemented here
because NOT importing that module is this file's design). The rate limit is a
timestamp FILE next to the secrets -- the database cannot hold it, being one
of the two things whose absence triggers the page -- and an unreadable state
file FAILS OPEN: a duplicate page is a much smaller failure than a swallowed
one, in the one process whose whole job is the page of last resort.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import pathlib
import re
import subprocess
import sys
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

__all__ = [
    "HEALTH_CHECKED_STALE_MINUTES",
    "PAGE_COOLDOWN_HOURS",
    "SERVICE_NAME",
    "STATE_FILE",
    "check_health_marker_age",
    "check_service_running",
    "main",
    "run_watchdog",
    "send_page",
]

#: The NSSM service this watches. One spelling, matching the restart command
#: every health-page body already quotes.
SERVICE_NAME = "MediaSystemOrchestrator"

#: How stale the newest `health.checked` event may be. The health job runs
#: every 10 minutes; sixty minutes is six consecutive misses -- far past any
#: single slow sweep, still fast enough that a 3am death is paged by dawn's
#: first coffee rather than discovered at the keyboard.
HEALTH_CHECKED_STALE_MINUTES = 60

#: At most one watchdog page per this many hours, tracked in STATE_FILE.
#: Matches the in-orchestrator PAGE_COOLDOWN by value: a dead service
#: re-announces itself a few times a day instead of every 30-minute task run.
PAGE_COOLDOWN_HOURS = 6

#: Where the last-page timestamp lives. Next to the secrets in the
#: machine-scoped directory (CLAUDE.md deviation 3): it exists on every
#: machine this can run on, is ACLed to exactly the identities that run this,
#: and -- the disqualifying test for every other candidate -- is NOT the
#: database, whose absence is one of the two conditions being paged about.
STATE_FILE = pathlib.Path(r"C:\ProgramData\media-system") / "watchdog_state.json"

#: sc.exe by absolute path: SYSTEM's PATH is not the operator's, and a
#: watchdog that cannot find its own tools reports the wrong outage.
SC_EXE = pathlib.Path(r"C:\Windows\System32\sc.exe")

#: Telegram secret entry names. Restated from `notify/telegram.py` rather
#: than imported, because not importing the notifier stack is this module's
#: point -- a deploy that broke `notify` must not break the page about it.
#: `tests/test_watchdog.py` asserts the spellings agree, so the duplication
#: is drift-checked rather than trusted.
TOKEN_ENTRY = "telegram_bot_token"
CHAT_ID_ENTRY = "telegram_chat_id"

#: Anything shaped like a bot token, for scrubbing exception text. Telegram
#: puts the token in the URL path, so urllib error strings can carry it.
_TOKEN_SHAPE = re.compile(r"bot\d+:[\w-]+")


def _scrub(text: str) -> str:
    """Remove token-shaped substrings before any text reaches a log."""
    return _TOKEN_SHAPE.sub("bot<REDACTED>", text)


def check_service_running() -> str | None:
    """
    Return a problem description if the service is not RUNNING, else None.

    `sc query` output carries a `STATE : 4  RUNNING` line for a healthy
    service; anything else -- STOPPED, START_PENDING that never resolves, or
    the service not existing at all -- is the watchdog's first alarm. sc.exe
    being unusable is reported as its own problem rather than swallowed: a
    watchdog whose checks silently stop checking is the failure mode this
    whole module exists to end.
    """
    try:
        # Constructed env, not inherited: REQ-013's credential-isolation rule,
        # the same one `test_no_text_render_bypass` enforces. `os_utility_env`
        # names `sc` in its own docstring as an intended reuse -- sc.exe reads a
        # service name from argv and needs no credential and no network.
        from ops.child_env import os_utility_env

        completed = subprocess.run(
            [str(SC_EXE), "query", SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=os_utility_env(),
        )
    except Exception as exc:  # noqa: BLE001 - report, never crash the watchdog
        return f"sc.exe could not be run to query the service: {type(exc).__name__}: {exc}"

    output = f"{completed.stdout}\n{completed.stderr}"
    if completed.returncode != 0:
        return (
            f"`sc query {SERVICE_NAME}` exited {completed.returncode} -- the "
            f"service may not be installed. Output: {output.strip()[:400]}"
        )
    if "RUNNING" in output:
        return None
    state = next(
        (line.strip() for line in output.splitlines() if "STATE" in line),
        "no STATE line in sc output",
    )
    return f"service {SERVICE_NAME} is not running ({state})"


def check_health_marker_age() -> str | None:
    """
    Return a problem description if `health.checked` is stale or unreadable.

    A DIRECT database read through the D-05 chokepoint. Three outcomes:

      * fresh marker -> None. The orchestrator's own health job ran recently,
        which transitively proves the scheduler, the process and the database.
      * stale or absent marker -> the service process may be up (check 1 can
        pass -- NSSM restarts a crashing child fast enough to look RUNNING)
        while the scheduler inside it is wedged. This is the case only an
        external reader can see.
      * the read itself failing -> the database is unreachable, which is the
        other half of the outage class nothing in-process can durably report.
    """
    try:
        from db.client import get_conn

        with get_conn() as conn:
            row = conn.execute(
                "SELECT EXTRACT(EPOCH FROM (now() - max(ts))) / 60 "
                "FROM events WHERE category = 'health.checked'"
            ).fetchone()
    except Exception as exc:  # noqa: BLE001 - an unreachable DB is the finding
        return (
            f"the database could not be read: {type(exc).__name__}: "
            f"{_scrub(str(exc))}"
        )

    minutes = row[0] if row else None
    if minutes is None:
        # No marker EVER: on a live machine that means the health job has
        # never run, which is a real problem -- but on a fresh install it is
        # the day-zero state, indistinguishable from it. The service-state
        # check still covers day zero, so this stays quiet rather than paging
        # every new deployment.
        return None
    if float(minutes) < HEALTH_CHECKED_STALE_MINUTES:
        return None
    return (
        f"the newest health.checked event is {int(float(minutes))} minutes "
        f"old (threshold {HEALTH_CHECKED_STALE_MINUTES}) -- the orchestrator's "
        f"health job has stopped running even if the service looks alive"
    )


def _cooldown_active(now: dt.datetime) -> bool:
    """
    True if a page went out within PAGE_COOLDOWN_HOURS. FAILS OPEN.

    Any unreadable, unparsable or absent state file reads as "no cooldown":
    for the pager of last resort, a duplicate page is the cheap failure and a
    swallowed one is the expensive one.
    """
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        last = dt.datetime.fromisoformat(raw["last_paged_at"])
    except Exception:  # noqa: BLE001 - fail open by design
        return False
    return (now - last) < dt.timedelta(hours=PAGE_COOLDOWN_HOURS)


def _record_page(now: dt.datetime) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(
            json.dumps({"last_paged_at": now.isoformat()}), encoding="utf-8"
        )
    except Exception:  # noqa: BLE001 - a failed write only costs extra pages
        logger.warning("could not record the watchdog page timestamp", exc_info=True)


def send_page(text: str) -> bool:
    """
    One Telegram sendMessage, straight from the machine secrets. True on 200.

    stdlib urllib on purpose -- the fewer imports between this module and the
    wire, the fewer ways the deploy that killed the service can also kill the
    page about it. Every failure path scrubs token-shaped text before logging
    (T-01-22: Telegram puts the bot token in the URL, so urllib's own error
    strings carry it).
    """
    try:
        from ops.secrets import get_secret

        token = get_secret(TOKEN_ENTRY)
        chat_id = get_secret(CHAT_ID_ENTRY)
    except Exception as exc:  # noqa: BLE001
        logger.error("could not read Telegram secrets: %s", _scrub(str(exc)))
        return False
    if not token or not chat_id:
        logger.error("Telegram secrets are missing from the machine store")
        return False

    payload = urllib.parse.urlencode(
        {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    ).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return 200 <= response.status < 300
    except Exception as exc:  # noqa: BLE001
        logger.error("Telegram send failed: %s", _scrub(str(exc)))
        return False


def run_watchdog(*, dry_run: bool = False) -> list[str]:
    """
    Run both checks; page (once per cooldown) if either fails. Returns problems.
    """
    problems = []
    for check in (check_service_running, check_health_marker_age):
        problem = check()
        if problem is not None:
            problems.append(problem)

    if not problems:
        logger.info("watchdog: service running, health marker fresh")
        return []

    body = (
        f"WATCHDOG (external, Task Scheduler -- the orchestrator itself may "
        f"be unable to speak):\n\n" + "\n\n".join(f"* {p}" for p in problems) + (
            f"\n\nStart with: nssm restart {SERVICE_NAME}\n"
            f"At most one of these pages per {PAGE_COOLDOWN_HOURS}h."
        )
    )
    logger.error("watchdog found problems: %s", problems)

    if dry_run:
        return problems

    now = dt.datetime.now(dt.UTC)
    if _cooldown_active(now):
        logger.info("watchdog page suppressed by cooldown")
        return problems
    _record_page(now)
    if not send_page(body):
        logger.error("the watchdog page could not be delivered")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.watchdog")
    parser.add_argument(
        "--dry-run", action="store_true", help="report problems, page nobody"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    problems = run_watchdog(dry_run=args.dry_run)
    for problem in problems:
        print(f"PROBLEM: {problem}")
    if not problems:
        print("Watchdog: healthy.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
