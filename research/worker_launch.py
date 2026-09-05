"""
The orchestrator side of the scraper process boundary. REQ-013 clause 3,
T-04-10.

The decision this module implements (RESEARCH Open Question 1)
---------------------------------------------------------------
The scraper is an ORCHESTRATOR-LAUNCHED SUBPROCESS per job batch. Not a second
NSSM service, not a long-poll daemon. Three reasons, in the order they mattered:

1. It satisfies Brief §B6's "separate worker process" with ZERO new operational
   surface on a single-desktop deployment -- no second service to install,
   monitor, restart after a Windows Update, or forget to reinstall on a rebuild.
2. Durability stays where REQ-014 already put it: `pipeline_runs` /
   `pipeline_stages` on the orchestrator side. Scrape jobs are idempotent reads,
   so a run interrupted by a reboot is simply relaunched. A daemon would need
   its own crash-resume story for no gain.
3. **An allowlist env at spawn time is a stronger isolation mechanism than
   scrubbing a long-lived daemon's inherited environment.** Building the child's
   environment means the default is empty and every name present was chosen.
   Scrubbing means the default is everything and every name absent was
   remembered -- and the failure mode of "remembered" is silent.

It also answers who supervises the worker: the same state machine that
supervises every other stage.

The one line that matters most
------------------------------
`subprocess.run(..., env=build_worker_env(spec))`. `env=None` INHERITS the
parent's entire environment, and `env=None` is what you get by omitting one
keyword argument. `tests/test_worker_launch.py` pollutes the pytest process with
every credential family and asks the child what it can see, because that is the
only way to test the seam rather than the builder.

The job spec goes in on STDIN, never on argv: it carries the residential proxy
URL including its subscription credential, and an argv is visible to every
process on the machine through the process list.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
from collections.abc import Mapping
from urllib.parse import unquote

from config import settings
from research.identity import (
    IdentityIsolationViolation,
    assert_no_publishing_token_in_env,
)

REPO_ROOT = settings.REPO_ROOT

DEFAULT_TIMEOUT_S = 900

#: Everything the child is allowed to see, by name.
#:
#: An ALLOWLIST rather than a denylist, and the direction is the whole point:
#: a name nobody thought of is absent here and present in a denylist, so this
#: list fails towards isolation and the other fails towards leakage. The cost is
#: that a genuinely needed variable has to be added deliberately -- which is a
#: visible, reviewable diff rather than an invisible inheritance.
#:
#: The Windows entries are not optional decoration: `SystemRoot` missing breaks
#: socket initialisation in the CRT, and `COMSPEC`/`PATHEXT`/`SystemDrive` are
#: what a spawned browser expects to exist. `TEMP`/`TMP` give the throwaway
#: profile somewhere to live. `PATH` is CONSTRUCTED below rather than inherited.
ALLOWED_ENV = (
    # Inherited from the parent when present.
    "SystemRoot",
    "SystemDrive",
    "windir",
    "COMSPEC",
    "PATHEXT",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "TEMP",
    "TMP",
    "LOCALAPPDATA",
    # Constructed, never inherited.
    "PATH",
    "PYTHONPATH",
    "PYTHONIOENCODING",
    "PYTHONUNBUFFERED",
)

#: Names the spec may add on top, for scraper configuration that is genuinely
#: per-job. Anything matching a credential marker is refused by
#: `assert_no_publishing_token_in_env` before the child is spawned.
SPEC_ENV_PREFIX = "SCRAPER_"

#: Every key a well-formed result envelope must carry. Checked on the launcher
#: side so a half-written envelope raises instead of being half-parsed.
ENVELOPE_KEYS = ("job", "status", "fetched_at")


class WorkerFailed(RuntimeError):
    """
    The worker did not return a usable result.

    Covers every non-success path -- timeout, nonzero exit, unparseable stdout,
    malformed envelope, job error -- because from the orchestrator's point of
    view they are one thing: no data came back, and the stage cannot proceed on
    a guess. The message always names WHICH, so the operator does not have to.
    """


def minimal_path() -> str:
    """
    A constructed PATH, not the operator's.

    Inheriting PATH would hand the child every tool the operator has installed,
    and CLAUDE.md's LocalSystem note cuts the other way too: the service account
    does not have the operator's PATH anyway, so inheriting it makes the child's
    behaviour differ between an interactive run and the 3am scheduled one. A
    fixed, minimal PATH behaves the same in both.
    """
    if sys.platform == "win32":
        system_root = pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows"))
        return ";".join(
            [
                str(system_root / "System32"),
                str(system_root),
                str(system_root / "System32" / "Wbem"),
            ]
        )
    return "/usr/bin:/bin"


#: Kept as the private spelling this module used before  needed it
#: too (WR-06). One constructed PATH, so the scraper worker and hf.exe cannot
#: disagree about what a minimal PATH is.
_minimal_path = minimal_path


def build_worker_env(
    spec: Mapping[str, object],
    *,
    parent_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """
    Construct the child's environment from the allowlist. Never a copy.

    Raises `IdentityIsolationViolation` if the result carries a credential
    marker -- which can only happen through `spec["env"]`, since nothing else
    comes from outside this function. Refusing here rather than at the child
    means the orchestrator, which knows what it was trying to do, produces the
    error instead of a subprocess exit code.
    """
    source = parent_env if parent_env is not None else os.environ

    env: dict[str, str] = {}
    for name in ALLOWED_ENV:
        value = source.get(name)
        if value is not None:
            env[name] = value

    # Constructed, so these overwrite anything inherited above.
    env["PATH"] = minimal_path()
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    # A worker killed at its timeout must not lose its stderr to a stdio buffer;
    # the tail of that stderr is the only diagnosis the launcher can offer.
    env["PYTHONUNBUFFERED"] = "1"

    extra = spec.get("env")
    if isinstance(extra, Mapping):
        for name, value in extra.items():
            key = str(name)
            # ENFORCE the prefix. It was declared, documented and never checked
            # (04 review WR-06), which made it a dead constant rather than a
            # control: `spec["env"]` could set or override `PATH`, `PYTHONPATH`,
            # `COMSPEC` or `SystemRoot` -- every value the allowlist above
            # deliberately constructs -- subject only to
            # `assert_no_publishing_token_in_env`, which matches credential-ish
            # NAMES and would not blink at `PATH`.
            #
            # A hijacked `PATH` is the whole isolation argument undone: the
            # worker resolves its own interpreter and its browser binaries
            # through it. This module's claim is "the default is empty and every
            # name present was chosen"; an unenforced prefix gave the last word
            # to whoever builds the spec instead.
            #
            # Latent rather than live -- `_build_spec` never sets `env` -- which
            # is why this is a refusal added now rather than an incident.
            if not key.startswith(SPEC_ENV_PREFIX):
                raise IdentityIsolationViolation(
                    f"spec['env'] may only set {SPEC_ENV_PREFIX}* names; got "
                    f"{key!r}. Everything else in the child's environment is "
                    "constructed by the allowlist, and a spec that can override "
                    "PATH or PYTHONPATH can choose what the worker executes.",
                    reason="spec_env_outside_prefix",
                )
            env[key] = str(value)

    assert_no_publishing_token_in_env(env)
    return env


def worker_command() -> list[str]:
    """
    The argv for the worker, with an ABSOLUTE interpreter path.

    CLAUDE.md, "vendored binaries by absolute path": LocalSystem does not
    inherit the operator's user PATH, so a bare `python` resolves to nothing
    under the service account and the failure arrives unattended. `sys.executable`
    is the running interpreter, which for the service is the venv python.
    """
    return [str(pathlib.Path(sys.executable).resolve()), "-m", "worker_scraper"]


REDACTED = "<redacted>"

#: Below this length a blind `str.replace` is more destructive than useful: a
#: one-character username would replace every occurrence of that letter and
#: shred the traceback the scrub exists to preserve. It is NOT a licence to
#: print a short credential -- `_redact_fragment` falls back to a
#: token-anchored match below the floor, so every fragment is still removed.
#:
#: The old code used this number as a floor on REDACTING AT ALL, which meant a
#: three-character credential came out in the clear. That is the wrong
#: direction for a function whose entire job is not leaking one.
_BLIND_REPLACE_MIN_LEN = 4

#: What may sit against a short credential without it being that credential.
#: Percent signs and hyphens are included because they are the characters a
#: userinfo fragment is escaped WITH, so `%2D` must not read as a boundary.
_CREDENTIAL_ADJACENT = r"\w%\-"


def _redact_fragment(text: str, fragment: str) -> str:
    """Remove one credential fragment, without shredding the surrounding text."""
    if not fragment:
        return text
    if len(fragment) >= _BLIND_REPLACE_MIN_LEN:
        return text.replace(fragment, REDACTED)
    # Short: anchor it, so `u` matches `user:u@host` and `password='u'` but not
    # the `u` in every other word.
    pattern = (
        f"(?<![{_CREDENTIAL_ADJACENT}])"
        f"{re.escape(fragment)}"
        f"(?![{_CREDENTIAL_ADJACENT}])"
    )
    return re.sub(pattern, REDACTED, text)


def _scrub(text: str, spec: Mapping[str, object]) -> str:
    """
    Remove the proxy subscription credential from anything that will be logged.

    A worker traceback can echo its own job spec, and the launcher raises an
    exception somebody logs -- via `_dead_letter(reason=...)` into `log_event`,
    into `notifier.page` (Telegram), and into `log.warning`. The HOST is kept:
    it is the debugging information and it is not the secret.

    BOTH ENCODINGS, and that is the fix the 04 audit found missing.
    `worker_scraper/proxy.py::split_proxy_credential` percent-DECODES the
    userinfo (a residential-pool password routinely contains characters that
    must be escaped to survive being written inside a URL) and hands the decoded
    form to Playwright and to CDP `continue_with_auth`. So the string that
    actually appears in a driver traceback is the DECODED one, while this
    function was splitting the spec's still-ENCODED URL. Measured against this
    project's own test credential: `s3cr3t%2Dpw` in the spec, `s3cr3t-pw` in the
    traceback, and the scrub passed it through untouched.

    That is the CR-03 argv lesson arriving in the log path instead: a leak in
    the other encoding is still a leak. Every fragment is therefore redacted in
    both the form the spec carries and the form the drivers use.
    """
    proxy_url = spec.get("proxy_url")
    if not isinstance(proxy_url, str) or "@" not in proxy_url:
        return text
    scheme, _, remainder = proxy_url.partition("://")
    userinfo, _, host = remainder.rpartition("@")
    if not userinfo:
        return text

    # The whole URL first, in both encodings, so the replacement keeps the host
    # visible instead of leaving `<redacted>:<redacted>@host` behind.
    whole = f"{scheme}://{REDACTED}@{host}" if scheme else host
    for form in (proxy_url, unquote(proxy_url)):
        text = text.replace(form, whole)

    # Then the credential appearing on its own, which is how a traceback that
    # unpacked the URL prints it -- and `split_proxy_credential` unpacks it
    # decoded. Longest first: redacting `pw` before `s3cr3t-pw` would leave the
    # rest of the longer secret in the clear.
    fragments = set()
    for fragment in userinfo.split(":"):
        fragments.add(fragment)
        fragments.add(unquote(fragment))
    for fragment in sorted(fragments, key=lambda f: (-len(f), f)):
        text = _redact_fragment(text, fragment)
    return text


def launch_scrape_job(
    spec: Mapping[str, object],
    *,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    command: list[str] | None = None,
) -> dict[str, object]:
    """
    Run one scrape job in an isolated subprocess and return its result envelope.

    `command` is injectable for tests only -- production always uses
    `worker_command()`. Every other knob is deliberately absent: there is no way
    to ask for an inherited environment, and no way to put the spec on argv.
    """
    argv = command if command is not None else worker_command()
    env = build_worker_env(spec)
    payload = json.dumps(spec)

    try:
        completed = subprocess.run(  # noqa: S603 - absolute path, shell=False, fixed argv
            argv,
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(REPO_ROOT),
            env=env,
            shell=False,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        raise WorkerFailed(
            f"the scraper worker exceeded its timeout of {timeout_s}s and was "
            f"killed (job {spec.get('job')!r}). Nothing was returned; the stage "
            "must not proceed on a partial result."
        ) from exc

    if completed.returncode != 0:
        tail = _scrub((completed.stderr or "").strip(), spec)[-1200:]
        raise WorkerFailed(
            f"the scraper worker exited {completed.returncode} for job "
            f"{spec.get('job')!r}: {tail}"
        )

    raw = (completed.stdout or "").strip()
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WorkerFailed(
            "the scraper worker's stdout was not a JSON envelope for job "
            f"{spec.get('job')!r}: {_scrub(raw, spec)[:600]!r}. Refusing rather "
            "than half-parsing it -- stdout is the whole result contract."
        ) from exc

    if not isinstance(envelope, dict):
        raise WorkerFailed(
            f"the scraper worker returned a {type(envelope).__name__} on stdout, "
            "not a result envelope"
        )

    missing = [key for key in ENVELOPE_KEYS if key not in envelope]
    if missing:
        raise WorkerFailed(
            f"the scraper worker's envelope is missing required key(s) {missing} "
            f"for job {spec.get('job')!r}; got {sorted(envelope)}"
        )

    if envelope.get("status") != "ok":
        raise WorkerFailed(
            f"the scraper worker reported an error for job {spec.get('job')!r}: "
            f"{_scrub(json.dumps(envelope.get('error')), spec)[:800]}"
        )

    return envelope


def utcnow_iso() -> str:
    """One timestamp format, shared with the worker's envelope."""
    return dt.datetime.now(dt.UTC).isoformat()
