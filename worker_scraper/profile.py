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
"""

from __future__ import annotations

import contextlib
import logging
import os
import pathlib
import shutil
import stat
import tempfile
from collections.abc import Iterator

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
def throwaway_profile(*, root: pathlib.Path | None = None) -> Iterator[pathlib.Path]:
    """
    Yield a fresh, uniquely-named profile directory and delete it afterwards.

    The directory is created under the worker's own temp root -- which the
    launcher sets by allowlist -- so a profile never lands next to the
    orchestrator's state.

    A cleanup failure is LOGGED rather than raised. A leaked directory is a
    hygiene problem (the next run makes a new one and never reuses this), while
    raising from a `finally` would replace the scrape's real exception with a
    disk-tidying complaint -- losing the diagnosis to protect the symptom.
    """
    path = pathlib.Path(
        tempfile.mkdtemp(prefix=PROFILE_PREFIX, dir=str(root) if root else None)
    )
    try:
        yield path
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
