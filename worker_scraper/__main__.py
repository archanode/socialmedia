"""
The scraper worker's entrypoint. `python -m worker_scraper`.

Startup order is load-bearing and is asserted two ways in
`tests/test_worker_launch.py` -- structurally (the calls appear in this order in
`_dispatch`'s source) and behaviourally (a smuggled credential kills the process
before it parses its own job spec):

    1. assert_no_publishing_token_in_env(os.environ)   establish entitlement
    2. ensure_nodriver_importable()                     repair the import landmine
    3. _read_spec(stdin)                                take the job
    4. throwaway_profile()                              a profile that dies with the run
    5. dispatch                                         do the work
    6. profile credential scan, then cleanup            in a finally, via the context manager
    7. envelope -> stdout                               the only bytes on stdout

Steps 1 and 2 come before step 3 on purpose. Step 1 is the fail-closed startup
assertion: a worker that holds a credential it should not have must not read a
job, open a browser, or touch the network -- it must die where the fact is
still obvious. Step 2 comes before anything can import a browser driver, which
is why nothing in this package imports one at module scope.

STDOUT DISCIPLINE: exactly one line, the result envelope, as JSON. Every log
line, warning and traceback goes to stderr. The launcher parses stdout and
refuses a malformed envelope rather than half-parsing it, so a stray `print`
here is an outage there.

REQ-003: this worker reads public pages. There is no like, no follow, no
comment and no DM -- not disabled, not permission-gated: absent. A test asserts
the absence by name.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import pathlib
import platform
import sys
from typing import Any

from research.identity import (
    IdentityIsolationViolation,
    assert_no_publishing_token_in_env,
)
from worker_scraper.nodriver_patch import (
    NodriverPatchFailed,
    ensure_nodriver_importable,
)
from worker_scraper.profile import throwaway_profile
from worker_scraper.proxy import resolve_proxy

log = logging.getLogger("worker_scraper")

# Distinct exit codes, because "nonzero" tells the operator nothing at 3am and
# these three need three different responses: fix the launcher's environment,
# fix the venv, or look at the job.
EXIT_OK = 0
EXIT_IDENTITY_VIOLATION = 3
EXIT_PATCH_FAILED = 4
EXIT_BAD_SPEC = 5
EXIT_JOB_FAILED = 6


class BadSpec(ValueError):
    """The job spec on stdin was not a usable job."""


def _utcnow_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat()


def _read_spec(stream: Any) -> dict[str, Any]:
    """Parse the job spec from stdin. Never from argv -- see the package docstring."""
    raw = stream.read()
    if not raw or not raw.strip():
        raise BadSpec("no job spec arrived on stdin")
    try:
        spec = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BadSpec(f"the job spec on stdin was not JSON: {exc}") from exc
    if not isinstance(spec, dict):
        raise BadSpec(f"the job spec is a {type(spec).__name__}, not an object")
    if not isinstance(spec.get("job"), str):
        raise BadSpec("the job spec has no 'job' string")
    return spec


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------
#
# Two diagnostic jobs ship here. Real scrape jobs arrive in 04-04; this plan's
# deliverable is the BOUNDARY, and a boundary with nothing to run through it is
# untested. Neither job opens a browser or touches the network.


def _job_probe(spec: dict[str, Any], *, profile: pathlib.Path) -> dict[str, Any]:
    """
    Report what this worker can actually do, having opened nothing.

    `nodriver_importable` is True by construction: `_dispatch` already ran the
    repair and would have exited 4 if it had failed. It is reported anyway so a
    caller has the fact rather than an inference.
    """
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "nodriver_importable": True,
        "profile_dir_exists": profile.is_dir(),
        "proxy_configured": resolve_proxy(spec) is not None,
    }


def _job_env_echo(spec: dict[str, Any], *, profile: pathlib.Path) -> dict[str, Any]:
    """
    Report the worker's environment KEYS. Never values.

    This exists so `tests/test_worker_launch.py` can prove the boundary from the
    child's side rather than by inspecting the launcher's intentions. Echoing
    VALUES would make it a credential exfiltration path into the launcher's
    stdout and from there into whatever logs it -- so it does not.
    """
    del spec, profile
    return {"env_keys": sorted(os.environ)}


def _job_scrape_tiktok_profile(
    spec: dict[str, Any], *, profile: pathlib.Path
) -> dict[str, Any]:
    """
    Fetch TikTok profile pages. Imported at CALL time, not file scope.

    `worker_scraper.tiktok` reaches a browser driver through
    `worker_scraper.browser`, and 04-03's AST tripwire forbids a browser import
    at file scope anywhere in this package -- a module-level import would run
    before `_dispatch` could call `ensure_nodriver_importable()`, crashing the
    worker at import time in exactly the situation the repair exists to survive.
    Importing the HANDLER at file scope would drag the same chain in a step
    later, which is the same bug wearing a different hat.
    """
    from worker_scraper.tiktok import scrape_profile

    return scrape_profile(spec, profile=profile)


def _job_scrape_instagram_post(
    spec: dict[str, Any], *, profile: pathlib.Path
) -> dict[str, Any]:
    """Fetch Instagram post pages. Call-time import, same reason as above."""
    from worker_scraper.instagram import scrape_posts

    return scrape_posts(spec, profile=profile)


def _job_scrape_facebook_page(
    spec: dict[str, Any], *, profile: pathlib.Path
) -> dict[str, Any]:
    """Fetch public Facebook Page timelines. Call-time import, same reason."""
    from worker_scraper.facebook import scrape_pages

    return scrape_pages(spec, profile=profile)


JOBS = {
    "probe": _job_probe,
    "env-echo": _job_env_echo,
    # The real work. 04-03 shipped the boundary with two diagnostic jobs and
    # said real scrape jobs arrive here alongside the browser code that needs
    # them; this is that. The dispatch table is EXTENDED, not restructured.
    "scrape-tiktok-profile": _job_scrape_tiktok_profile,
    "scrape-instagram-post": _job_scrape_instagram_post,
    # The Facebook competitor lane (2026-09-11): the asset's own research says
    # Facebook is where this niche lives, and until this entry the worker had
    # no surface there at all. Same contract as its two siblings.
    "scrape-facebook-page": _job_scrape_facebook_page,
}


# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------


#: The job-spec key carrying the publishing-identity surface the post-run
#: profile scan matches against. One name, so `research/scrape_ingest.py`'s
#: `_build_spec` and this worker cannot drift apart on it -- the drift is
#: exactly what T-04-12 was: a docstring claiming the tuple travelled in the
#: spec, and a `_build_spec` that never put it there.
SPEC_IDENTIFIERS_KEY = "publishing_identifiers"


def _spec_identifiers(spec: dict[str, Any]) -> tuple[str, ...]:
    """
    The publishing identifiers from the spec. Orchestrator-side by construction.

    Empty when the key is absent, which is the diagnostic-job case (`probe`,
    `env-echo`) and nothing else in production. Empty is NOT "scan skipped": the
    artefact-name half of `assert_profile_has_no_business_credential` does not
    read this list, so a `Login Data` or `key4.db` in the profile is still a
    refusal. It only means the handle/host match has nothing to match.

    Non-strings are dropped rather than coerced: `str(None)` would put the
    needle `"none"` into a byte-substring scan over a whole browser profile,
    which matches somewhere in almost any binary and would turn clause 2 into a
    guaranteed false positive.
    """
    raw = spec.get(SPEC_IDENTIFIERS_KEY)
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(value for value in raw if isinstance(value, str) and value.strip())


def _dispatch(stream: Any) -> dict[str, Any]:
    """
    The ordered startup path. Do not reorder -- a test reads this function's
    source and asserts the sequence.
    """
    assert_no_publishing_token_in_env(os.environ)
    ensure_nodriver_importable()
    spec = _read_spec(stream)

    job = spec["job"]
    handler = JOBS.get(job)
    if handler is None:
        raise BadSpec(f"unknown job type {job!r}; known jobs are {sorted(JOBS)}")

    with throwaway_profile(identifiers=_spec_identifiers(spec)) as profile:
        results = handler(spec, profile=profile)

    return {
        "job": job,
        "status": "ok",
        "results": results,
        "fetched_at": _utcnow_iso(),
    }


def main(argv: list[str] | None = None) -> int:
    del argv
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(levelname)s %(name)s %(message)s",
    )
    try:
        envelope = _dispatch(sys.stdin)
    except IdentityIsolationViolation as exc:
        # NOTHING on stdout. A refusing worker that also wrote a result envelope
        # would hand a consumer something to parse.
        print(f"IdentityIsolationViolation: {exc}", file=sys.stderr)
        return EXIT_IDENTITY_VIOLATION
    except NodriverPatchFailed as exc:
        print(f"NodriverPatchFailed: {exc}", file=sys.stderr)
        return EXIT_PATCH_FAILED
    except BadSpec as exc:
        # Also stderr-only. The contract is one-directional and worth stating
        # plainly: a NONZERO EXIT MEANS STDOUT IS EMPTY. Writing an error
        # envelope here would give a future consumer two ways to learn the same
        # failure, and the two would eventually disagree.
        print(f"BadSpec: {exc}", file=sys.stderr)
        return EXIT_BAD_SPEC
    except Exception as exc:  # noqa: BLE001 - the worker's last line before exit
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_JOB_FAILED

    sys.stdout.write(json.dumps(envelope))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
