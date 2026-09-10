"""
The DPAPI canary. Answers one question: can THIS security context read a secret?

    .venv\\Scripts\\python.exe -m ops.verify_service_secret            # run the canary here
    .venv\\Scripts\\python.exe -m ops.verify_service_secret --report   # what every context found
    .venv\\Scripts\\python.exe -m ops.verify_service_secret --report --service MediaSystemDashboard

The third form is the one the installer runs, and the `--service` argument is
not decoration: without it the report answers "has ANY service ever read the
secret", which is a different question from the one a per-service install gate
is asking. See `report()` and CR-01.

Why this exists
---------------
The store encrypts through DPAPI in MACHINE scope (amended D-22). It used to
encrypted blob to the Windows account that created it. NSSM's default service
account is `LocalSystem`, which is a different security principal with a
different master key. Under that default, every secret the operator stored
interactively is INVISIBLE to the service -- and not as an error. The write
succeeded; the read just returns nothing. The service starts cleanly, logs
nothing unusual, and then fails to authenticate at 3am with a message that
points at the database rather than at the account it is running as.

RESEARCH names this as the single biggest day-loss risk in the phase. D-25
closes it by construction: `ops/install_service.ps1` sets `ObjectName` to the
operator's own account. This module is the part that turns "should work" into
"verified working", which are different claims and only one of them survives a
password rotation.

The interactive run proves nothing on its own
----------------------------------------------
Running this from a terminal proves the INTERACTIVE context can read the secret,
which was never in doubt -- the operator stored it from that context. The
assertion that matters is the one made from the SERVICE context, and there is no
way to fake it: installing a Windows service requires elevation, so
`install_service.ps1 -VerifyOnly` is the only path that produces the real
answer. An automated test that ran only this half and reported success would be
worse than no test, because it would retire the question.

Why the result is also written to a FILE
-----------------------------------------
The secret being probed is the database URI. So in the failure case -- the one
this whole module exists for -- there is no database to write the finding to.
A canary that can only report success is not a canary. Every run therefore
writes `logs/service_secret_check.json` first, unconditionally, and writes the
`service.secret_check` event only if the connection is possible. Under NSSM,
stderr also lands in `logs\\service.log`.

What is recorded, and what is not
----------------------------------
Never the secret. `fingerprint` is the first 12 hex characters of the SHA-256 of
the value, which is what lets the report say something stronger than "both
contexts read something": it says both contexts read THE SAME something. Against
a high-entropy connection URI a 48-bit truncated digest is not a meaningful
disclosure, and without it a service reading a stale or different credential
would look identical to success.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import logging
import os
import pathlib
import sys

from ops.secrets import get_secret, store_location

from config import settings

logger = logging.getLogger(__name__)

__all__ = [
    "CANARY_ENTRY",
    "DEFAULT_MAX_AGE_MINUTES",
    "KEYRING_SERVICE",
    "RESULT_FILE",
    "SERVICE_CONTEXT_ENV",
    "SERVICE_NAME_ENV",
    "context_report",
    "report",
    "run_canary",
]

KEYRING_SERVICE = "media-system"

# The database URI specifically, not some easier secret: it is the credential
# whose invisibility actually takes the system down, so it is the one worth
# proving. See "Why the result is also written to a FILE" above.
CANARY_ENTRY = "supabase_db_url"

# Set by install_service.ps1 via `nssm set ... AppEnvironmentExtra`. The
# heuristics below work without it; this makes the answer unambiguous rather
# than inferred, which matters for the one measurement the whole exercise turns
# on.
SERVICE_CONTEXT_ENV = "MEDIA_SERVICE_CONTEXT"

#: WHICH service invoked this canary. Also set by install_service.ps1, on the
#: same `AppEnvironmentExtra` line as the flag above.
#:
#: CR-01 (2026-09-08 review). Until D-56 there was exactly one service, so
#: `ran_under_service` was a complete answer. With two, it is not: the event
#: recorded username, session id, pid and executable, and never which service --
#: so `--report` returned PASS for a brand-new MediaSystemDashboard on the
#: strength of the ORCHESTRATOR's canary run from August. That is a gate in the
#: operator's own instructions announcing that it verified something it is
#: structurally incapable of observing.
SERVICE_NAME_ENV = "MEDIA_SERVICE_NAME"

#: How recent a canary run has to be to count as evidence about the deployment
#: happening NOW. The installer starts the service, sleeps 12s and reports, so
#: 30 minutes is enormously generous for the intended flow while still refusing
#: last month's run.
#:
#: A window is required, not optional. Without one, "has this service EVER read
#: the secret" answers a different question from "can it read the secret after
#: the change I just made" -- and the second is the only one worth gating on,
#: because the first stays true after the ACL, the account or the store has
#: changed underneath it.
DEFAULT_MAX_AGE_MINUTES = 30

RESULT_FILE = settings.REPO_ROOT / "logs" / "service_secret_check.json"

FINGERPRINT_CHARS = 12


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:FINGERPRINT_CHARS]


def _session_id() -> int | None:
    """
    This process's Windows session id, or None if it cannot be determined.

    Session 0 is where Windows isolates services; nothing interactive runs there
    (Session 0 Isolation, since Vista). It is therefore the one AFFIRMATIVE
    signal for a service context that does not depend on an environment variable
    somebody may or may not have inherited.

    Returns None rather than guessing on non-Windows or if the call fails, and
    the caller treats None as "not established" -- which resolves to interactive,
    the safe direction.
    """
    try:
        import ctypes

        session = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.ProcessIdToSessionId(
            ctypes.windll.kernel32.GetCurrentProcessId(), ctypes.byref(session)
        )
        return int(session.value) if ok else None
    except Exception:  # noqa: BLE001 -- not Windows, or the API is unavailable
        return None


def context_report() -> dict:
    """
    Describe the security context this process is running in.

    `os.getlogin()` is deliberately not used: it reads the controlling terminal,
    and a process started by the Service Control Manager has none -- it raises
    OSError, in the exact context this module was written to measure.
    """
    username = os.environ.get("USERNAME") or ""
    session_name = os.environ.get("SESSIONNAME")
    service_flag = os.environ.get(SERVICE_CONTEXT_ENV) == "1"
    is_local_system = username.upper() in ("SYSTEM", f"{os.environ.get('COMPUTERNAME', '')}$".upper())
    session_id = _session_id()

    return {
        "username": username,
        "userdomain": os.environ.get("USERDOMAIN"),
        # WHICH service, or None from a terminal. `None` is the honest answer
        # for an interactive run and must stay one: `report()` requires an
        # EQUAL match against the name it was asked about, so a missing name
        # never satisfies a named request. That asymmetry is the finding -- an
        # event that cannot say which service it came from is not evidence
        # about any particular service.
        "service_name": os.environ.get(SERVICE_NAME_ENV) or None,
        # Reported because it is useful context, NOT because it decides anything.
        # See the note on `ran_under_service` below.
        "session_name": session_name,
        "service_env_flag": service_flag,
        "session_id": session_id,
        # The failure this file exists to catch, named explicitly: if the
        # service is running as LocalSystem, ObjectName was not applied.
        "is_local_system": is_local_system,
        # ESTABLISHED POSITIVELY, never inferred from an absence.
        #
        # This used to be `service_flag or session_name is None`, reasoning that
        # interactive logons get a SESSIONNAME and services do not. The second
        # half is true; the FIRST half is not. On 2026-08-31 an elevated
        # PowerShell with no SESSIONNAME made this report `ran_under_service:
        # true` from a terminal -- which is precisely the lie the test suite's
        # own comment says "would make the elevated check look already-done" and
        # "defeat the whole exercise". The operator would have read a canary
        # saying the SERVICE context could reach the secret, on the strength of a
        # run that never left their shell.
        #
        # The three signals below are affirmative. Session 0 is the definitive
        # one: Windows isolates services there and nothing interactive lives in
        # it. `service_flag` is set by the installer on the service's own
        # environment. LocalSystem identity is the third.
        #
        # When none of them holds, the answer is FALSE -- the safe direction. An
        # interactive run misreported as a service run hides an untested
        # deployment; a service run misreported as interactive merely asks
        # someone to check again.
        "ran_under_service": bool(service_flag or is_local_system or session_id == 0),
        "pid": os.getpid(),
        "executable": sys.executable,
        "cwd": os.getcwd(),
    }


def run_canary(entry: str = CANARY_ENTRY) -> dict:
    """
    Read the secret in this context, record the outcome, return it.

    Writes the local JSON result file unconditionally, then the DB event if the
    secret was readable. Never raises for a database problem -- a canary that
    dies on the way to reporting bad news has reported nothing.
    """
    value = get_secret(entry)
    backend = "machine-dpapi:%s" % store_location()

    result = {
        "checked_at": datetime.datetime.now(datetime.UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "secret_entry": entry,
        "readable": value is not None and value.strip() != "",
        "fingerprint": _fingerprint(value.strip()) if value else None,
        "keyring_backend": backend,
        **context_report(),
    }

    # File first, always. In the failure case there is no database to write to,
    # because the secret that is unreadable IS the database credential.
    try:
        RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
        RESULT_FILE.write_text(json.dumps(result, indent=2), encoding="utf-8")
    except Exception:
        logger.exception("could not write %s", RESULT_FILE)

    result["event_written"] = False
    if result["readable"]:
        try:
            from db.client import get_conn, log_event

            with get_conn() as conn:
                log_event(conn, "service.secret_check", **result)
            result["event_written"] = True
        except Exception as exc:
            # Readable secret, unreachable database. Worth distinguishing from
            # the DPAPI failure -- it means the credential is visible and
            # something else is wrong (network, pooler, rotated password).
            logger.error("secret readable but the database is not: %s", type(exc).__name__)
            result["db_error"] = type(exc).__name__

    return result


def report(
    service_name: str | None = None,
    max_age_minutes: int = DEFAULT_MAX_AGE_MINUTES,
) -> int:
    """
    Print the RECENT canary runs and say whether THIS service proved anything.

    CR-01. This used to select the last 20 `service.secret_check` events with no
    time bound and return PASS if ANY of them had `ran_under_service AND
    readable`. Two things were wrong with that and each is sufficient on its own:

      * the event carried no service name, so a `-VerifyOnly` run against the
        brand-new MediaSystemDashboard printed "PASS: a SERVICE-context run read
        the secret" on the strength of the ORCHESTRATOR's run from 2026-08-24;
      * there was no freshness bound, so a run from any point in history counted
        -- including one from before the ACL, the account or the store changed.

    The report is the script's exit code and the script is item 1 of
    07-OPERATOR-ACTIONS, so a green that means nothing is not merely useless
    here: it is the thing that tells the operator to proceed to the full install.

    Both bounds are ANDed with the existing `ran_under_service AND readable`,
    and the match on `service_name` is EQUALITY, never "or the event did not
    say". An event that does not record which service it came from is not
    evidence about the service being asked about -- the same asymmetry as
    `ran_under_service` itself, which was rewritten in August precisely because
    it inferred a service context from an absence.

    `service_name=None` keeps the old meaning ("any service context"), for the
    bare `--report` an operator runs to look around. The INSTALLER always passes
    a name.
    """
    from db.client import get_conn

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT ts, detail FROM events WHERE category = 'service.secret_check' "
            "  AND ts > now() - make_interval(mins => %s) "
            "ORDER BY id DESC LIMIT 20",
            (max_age_minutes,),
        ).fetchall()

    scope = f"service {service_name!r}" if service_name else "any service context"
    if not rows:
        print(
            f"No service.secret_check events in the last {max_age_minutes} minutes."
        )
        print("Run this module interactively, then run")
        print("  ops\\install_service.ps1 -VerifyOnly   (elevated)")
        print("to produce the SERVICE-context half, which is the one that matters.")
        print()
        print("An OLDER run does not count and is not shown. This gate answers")
        print("'can this service read the secret NOW', not 'did something once'.")
        return 1

    print(f"Looking for: a SERVICE-context run that read the secret, from {scope},")
    print(f"within the last {max_age_minutes} minutes.")
    print()
    print(f"{'when':20}  {'ctx':9}  {'service':22}  {'user':16}  {'read':5}  fingerprint")
    print("-" * 100)
    service_seen = False
    for ts, detail in rows:
        if isinstance(detail, str):
            detail = json.loads(detail)
        context = "SERVICE" if detail.get("ran_under_service") else "interactive"
        recorded_service = detail.get("service_name")
        service_seen = service_seen or bool(
            detail.get("ran_under_service")
            and detail.get("readable")
            # Equality, or nothing. `recorded_service` is None for every event
            # written before this field existed and for every interactive run,
            # and None must never satisfy a named request.
            and (service_name is None or recorded_service == service_name)
        )
        print(
            f"{str(ts)[:19]:20}  {context:9}  {str(recorded_service):22}  "
            f"{str(detail.get('username')):16}  "
            f"{str(detail.get('readable')):5}  {detail.get('fingerprint')}"
        )

    print()
    if service_seen:
        print(f"PASS: a SERVICE-context run from {scope} read the secret, within")
        print(f"      the last {max_age_minutes} minutes. The DPAPI/LocalSystem")
        print("      trap (D-19 x D-22) is closed, verified rather than assumed.")
        return 0

    print(f"NOT PROVEN: no recent service-context run from {scope} read the secret.")
    if service_name is not None and any(
        (json.loads(d) if isinstance(d, str) else d).get("ran_under_service")
        for _ts, d in rows
    ):
        # The specific confusion this finding is about, named rather than left
        # for the operator to work out from a table.
        print("      There IS a recent service-context run in the table above, but")
        print(f"      not from {service_name}. Another service proving it can read")
        print("      the secret says nothing about this one -- different service,")
        print("      possibly different account, definitely different install.")
    print("An interactive success says nothing about the service account --")
    print("that is the entire point of this check. Run, elevated:")
    print(f"      ops\\install_service.ps1 -ServiceName {service_name or '<name>'} "
          f"-EntryModule <module> -VerifyOnly")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.verify_service_secret")
    parser.add_argument(
        "--report", action="store_true", help="compare the recorded runs; sends no probe"
    )
    parser.add_argument("--entry", default=CANARY_ENTRY, help="which secret to probe")
    parser.add_argument(
        "--service",
        default=None,
        help=(
            "with --report: require the proving run to have come from THIS "
            "service. install_service.ps1 always passes it; without it the "
            "report answers about any service, which is not what a per-service "
            "install gate is asking (CR-01)"
        ),
    )
    parser.add_argument(
        "--max-age-minutes",
        type=int,
        default=DEFAULT_MAX_AGE_MINUTES,
        help="with --report: how recent the proving run must be",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.report:
        return report(
            service_name=args.service, max_age_minutes=args.max_age_minutes
        )

    result = run_canary(args.entry)
    context = "SERVICE" if result["ran_under_service"] else "interactive"
    print(
        f"context={context} service={result['service_name']!r} "
        f"user={result['userdomain']}\\{result['username']} "
        f"session={result['session_name']!r} backend={result['keyring_backend']}"
    )
    print(
        f"secret {result['secret_entry']!r}: readable={result['readable']} "
        f"fingerprint={result['fingerprint']} event_written={result['event_written']}"
    )
    print(f"written to {RESULT_FILE}")

    if not result["readable"]:
        print()
        print("FAIL: this context cannot read the secret.")
        if result["is_local_system"]:
            print("      The service is running as LocalSystem. ObjectName was not")
            print("      applied -- re-run ops\\install_service.ps1 elevated.")
        else:
            print("      Store it as THIS account, or run the service as the account")
            print("      that stored it (D-25).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
