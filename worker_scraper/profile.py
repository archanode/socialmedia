"""
Throwaway browser profiles. REQ-013's "dedicated browser profile, own cookie
jar, storage and fingerprint", plus T-04-12.

A persistent profile is the quiet failure: nothing breaks, the scraper keeps
working, and every run deposits a little more state -- cookies, local storage, a
stable client-hints fingerprint -- until the research identity is a coherent,
linkable actor that a platform can associate across weeks and, eventually, with
whatever else shares its egress. The mitigation is that no profile ever survives
its run.

Deletion happens in a `finally`, so a scrape that raises still cleans up. That
is the case that matters: a happy-path-only cleanup leaves a profile behind
exactly on the runs where something went wrong, which are the runs most likely
to repeat.

T-04-12's SECOND clause, which was documentation until now
-----------------------------------------------------------
The register's mitigation is "throwaway per-run profile with finally-block
deletion; POST-RUN CREDENTIAL SCAN". The deletion was built.
`research/identity.py::assert_profile_has_no_business_credential` was built. The
two were never connected, so the scan had no caller outside its own tests -- and
a control with no production caller is a paragraph, not a wire.

It runs here, in the exit path, BEFORE the deletion (there is nothing to scan
afterwards) and inside its own `try/finally` so a violation cannot cost the
deletion. That ordering is the point: the profile is destroyed either way, and
the finding still escapes.

Raising from a `finally` when the body already raised is normally the wrong
trade -- this module's own deletion path argues exactly that, and still does.
The scan is the deliberate exception: a scrape error is a data problem the next
run retries, while a business credential in the research profile is a live
REQ-013 breach whose whole danger is that nobody notices. Python keeps the
original on `__context__`, so the diagnosis is chained rather than lost.
"""

from __future__ import annotations

import contextlib
import logging
import os
import pathlib
import shutil
import stat
import tempfile
from collections.abc import Iterator, Sequence

from research.identity import assert_profile_has_no_business_credential

log = logging.getLogger(__name__)

PROFILE_PREFIX = "media-scraper-profile-"


def _force_writable(func, path, _exc) -> None:
    """
    Retry a failed removal after clearing the read-only bit.

    Windows reports a read-only file as a `PermissionError` from `unlink`, and a
    browser that exited badly leaves some of its profile that way.
    """
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        log.warning("research.profile_cleanup_failed path=%s", path)


@contextlib.contextmanager
def throwaway_profile(
    *, identifiers: Sequence[str], root: pathlib.Path | None = None
) -> Iterator[pathlib.Path]:
    """
    Yield a fresh profile directory; scan it, then delete it, on the way out.

    The directory is created under the worker's own temp root -- which the
    launcher sets by allowlist -- so a profile never lands next to the
    orchestrator's state.

    `identifiers` is REQUIRED and has no default, deliberately. The worker
    receives the publishing-identity surface in its job spec (it holds no config
    access of its own, so it cannot compute it), and a default of `()` here
    would let a call site skip clause 2 by omission -- the same silent-by-
    default failure `research/worker_launch.py` rejects a denylist for. An
    EXPLICIT empty sequence is still meaningful: the artefact-name half of the
    scan does not depend on the identifier list, so a `Login Data` or `key4.db`
    is caught regardless.

    A cleanup failure is LOGGED rather than raised. A leaked directory is a
    hygiene problem (the next run makes a new one and never reuses this), while
    raising from a `finally` would replace the scrape's real exception with a
    disk-tidying complaint -- losing the diagnosis to protect the symptom. A
    CREDENTIAL FINDING is the opposite case and does raise; see the module
    docstring.
    """
    path = pathlib.Path(
        tempfile.mkdtemp(prefix=PROFILE_PREFIX, dir=str(root) if root else None)
    )
    try:
        yield path
    finally:
        try:
            # REQ-013 clause 2, T-04-12's second clause. Before the delete,
            # because afterwards there is nothing left to look at, and inside
            # its own try/finally, because a finding must not buy the profile a
            # reprieve.
            result = assert_profile_has_no_business_credential(
                path, identifiers=identifiers
            )
            log.info(
                "research.profile_scan_clean files=%d bytes=%d",
                result.files_scanned,
                result.bytes_scanned,
            )
        finally:
            try:
                shutil.rmtree(path, onexc=_force_writable)
            except OSError:
                log.warning(
                    "research.profile_cleanup_failed path=%s "
                    "(a profile survived its run; it is never reused, but it is "
                    "state on disk that REQ-013 wants gone)",
                    path,
                )
