"""
REQ-013's three mechanical checks, split by what a purchase gates.

The requirement
---------------
    The scraping identity (dedicated browser profile, own cookie jar, storage
    and fingerprint, routed exclusively through a residential proxy pool, never
    logged into any business account) and the publishing identity (official API,
    OAuth, server-to-server, no browser surface) must never share an egress IP
    or a session.

    Verification: test asserts the scraper worker's egress IP differs from the
    publisher's on a live check; asserts the scraper's browser profile directory
    contains no credential for any business account; asserts the scraper process
    holds no publishing token in its environment.

Two of those three clauses are fully provable today with no proxy and no proxy
substitute. The third is not, and this module says so out loud rather than
approximating it:

* `assert_no_publishing_token_in_env`  -- clause 3, provable now
* `assert_profile_has_no_business_credential` -- clause 2, provable now
* `check_egress_isolation` -- clause 1, a FAIL-CLOSED HARNESS. It refuses with
  `EgressIsolationUnverifiable` until both egress IPs have actually been
  measured. It becomes a live assertion the moment a residential proxy exists;
  until then REQ-013 is PARTIAL (2 of 3 clauses proven) and is recorded that way.

The refusal shape, and why it is copied rather than invented
------------------------------------------------------------
`db/spend_guard.py::check_credit_floor` established it in Phase 3 and it is the
right shape here for the same reason:

1. Three distinguishable outcomes -- permitted / measured-and-wrong / could-not-
   measure -- because they need three different operator responses, and a pager
   that cannot tell them apart gives the wrong instruction at 3am.
2. An unverifiable value REFUSES. "We could not measure isolation" must never
   come out the same door as "isolated".
3. The unmeasured number stays `None`, deliberately NOT zero or "" -- a zero
   reads as a measurement and this is the absence of one. That exact distinction
   was made in 03-06 (`CreditBalanceRefusal.balance`) and is easy to lose.
4. The dangerous class is a SUBCLASS of the obvious one, so every
   `except IdentityIsolationViolation: refuse` call site is already correct for
   the unverifiable case without knowing it exists.

Why the marker list is wider than "publishing tokens"
-----------------------------------------------------
04-RESEARCH's sketch scans for publishing credentials. This module scans for the
ORCHESTRATOR'S WHOLE SECRET SURFACE -- database URLs, the Supabase service key,
the model key, the generation vendor's key -- because the worker is entitled to
NONE of them, not merely to none of the publishing ones. A worker holding the
Supabase service key has not violated REQ-013's letter and has still made the
process boundary decorative.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import pathlib
from collections.abc import Callable, Iterable, Mapping, Sequence

import yaml

from config import settings

# ---------------------------------------------------------------------------
# The exception family
# ---------------------------------------------------------------------------


class IdentityIsolationError(Exception):
    """Parent of everything this module raises."""

    reason = "identity_isolation_error"
    scraper_ip: str | None = None
    publisher_ip: str | None = None


class IdentityIsolationViolation(IdentityIsolationError):
    """
    Isolation is MEASURABLY broken. The obvious thing to catch.

    A caller writes `except IdentityIsolationViolation: refuse` and, because of
    the subclassing below, is thereby also correct for every case where
    isolation could not be established at all.
    """

    reason = "identity_isolation_violation"

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        super().__init__(message)
        if reason is not None:
            self.reason = reason


class IdentityIsolationUnverifiable(IdentityIsolationViolation):
    """
    Isolation could not be MEASURED, so it is refused.

    Deliberately a SUBCLASS of the violation rather than a sibling, following
    `SpendCapNotConfigured` under `SpendCapExceeded`. Making it a sibling would
    let a caller handle the visible breach correctly and let the far more
    dangerous "we have no idea" case escape as a green path.
    """

    reason = "identity_isolation_unverifiable"


class EgressIsolationUnverifiable(IdentityIsolationUnverifiable):
    """
    REQ-013 clause 1 could not be checked.

    THE inversion this harness exists to prevent: an unbought proxy, an
    unreachable IP echo or an unknown publisher address must never become
    "different enough, carry on". Every leg that was not measured is `None` on
    this exception, never a placeholder value.
    """

    reason = "egress_isolation_unverifiable"

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        scraper_ip: str | None = None,
        publisher_ip: str | None = None,
    ) -> None:
        super().__init__(message, reason=reason)
        #: `None` means NOT MEASURED. Never 0, never "".
        self.scraper_ip = scraper_ip
        self.publisher_ip = publisher_ip


class ProfileScanUnreadable(IdentityIsolationUnverifiable):
    """
    The browser profile could not be fully read, so it is refused.

    A locked cookie database is the realistic case: the browser still holds it.
    Treating an unreadable profile as a clean one would make the loudest
    real-world failure the quietest.
    """

    reason = "profile_scan_unreadable"


# ---------------------------------------------------------------------------
# Clause 3 -- the process environment
# ---------------------------------------------------------------------------

#: Publishing-side credential families. REQ-013's own wording.
PUBLISHING_MARKER_PREFIXES = (
    "TIKTOK_",
    "META_",
    "FACEBOOK_",
    "INSTAGRAM_",
    "ZERNIO_",
    "AYRSHARE_",
    "TELEGRAM_",
)

#: Orchestrator-privilege families. Wider than REQ-013's letter, on purpose --
#: see the module docstring. The worker fetches and returns; persistence, model
#: calls and generation all happen on the other side of the process boundary,
#: so it needs none of these and holding one is a boundary that has stopped
#: meaning anything.
ORCHESTRATOR_MARKER_PREFIXES = (
    "SUPABASE_",
    "ANTHROPIC_",
    "CLAUDE_",
    "POSTGRES_",
    "PG",
    "HIGGSFIELD_",
    "GOOGLE_",
    "YOUTUBE_",
)

#: Exact names that belong to no family.
BARE_MARKERS = ("DATABASE_URL", "DB_URL", "DB_DSN", "DSN")

#: The generic net, for the credential nobody anticipated. Substring matches on
#: the KEY only -- values are never inspected and never logged.
GENERIC_MARKER_SUBSTRINGS = (
    "TOKEN",
    "SECRET",
    "API_KEY",
    "APIKEY",
    "PASSWORD",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "CONNECTION_STRING",
)


def _is_marker(key: str) -> bool:
    upper = key.upper()
    if upper in BARE_MARKERS:
        return True
    if upper.startswith(PUBLISHING_MARKER_PREFIXES + ORCHESTRATOR_MARKER_PREFIXES):
        return True
    return any(fragment in upper for fragment in GENERIC_MARKER_SUBSTRINGS)


#: The default `child`/`why` pair, so the two REQ-013 call sites keep their
#: exact wording while other children can supply their own.
_SCRAPER_CHILD = "the scraper worker"
_SCRAPER_WHY = (
    "The worker fetches and returns; persistence, model calls and publishing "
    "all happen orchestrator-side."
)


def assert_no_publishing_token_in_env(
    env: Mapping[str, str],
    *,
    child: str = _SCRAPER_CHILD,
    why: str = _SCRAPER_WHY,
) -> None:
    """
    REQ-013 clause 3. Raise `IdentityIsolationViolation` naming every leaked key.

    Called TWICE by design for the scraper: `research/worker_launch.py` builds
    the child's environment by allowlist, and `worker_scraper/__main__.py`
    re-checks what it actually received before doing anything else. Defence in
    depth, because the launcher and the worker can drift apart and the worker is
    the one holding the browser.

    `child` and `why` exist because the marker list is the reusable part and the
    prose is not (WR-06). `generation/higgsfield_cli.py` and
    `generation/assembly.py` launch third-party binaries from the same
    orchestrator process and need the same check; telling their operator that
    "the scraper worker" leaked a token would send them to the wrong package.
    The DEFAULTS are the scraper's, so neither existing call site changes.

    Every offending key is reported, not just the first: an operator told to fix
    one variable fixes it, reruns, and is told about the next one.

    VALUES ARE NEVER INCLUDED in the message. A check that leaks the secret it
    is protecting into an unattended log is worse than no check.
    """
    leaked = sorted(key for key in env if _is_marker(key))
    if leaked:
        raise IdentityIsolationViolation(
            f"{child}'s environment carries credential markers it must "
            f"never hold: {leaked}. {why} Build the child environment from an "
            "allowlist, never by copying os.environ. "
            "(values withheld deliberately)",
            reason="credential_marker_in_env",
        )


# ---------------------------------------------------------------------------
# Clause 2 -- the browser profile
# ---------------------------------------------------------------------------

#: Business-account surfaces. NOT a guess: each is a host that only a logged-in
#: business identity has any reason to appear in a cookie jar for.
#:
#: `ads.tiktok.com` is deliberately ABSENT. It is the ANONYMOUS Creative Center
#: surface plan 04-01 reads with no login at all, and listing it would make the
#: research spine's own legitimate traffic look like a credential leak -- a
#: false positive that trains everyone to ignore this check.
PUBLISHING_IDENTITY_DOMAINS = (
    "business.facebook.com",
    "business.instagram.com",
    "developers.facebook.com",
    "graph.facebook.com",
    "business-api.tiktok.com",
    "seller.tiktokglobalshop.com",
    "app.zernio.com",
    "app.ayrshare.com",
)

#: Credential ARTEFACTS caught by name rather than by content. Chrome's
#: `Login Data` and Firefox's `key4.db` / `logins.json` hold passwords encrypted
#: under DPAPI, so a content scan reads ciphertext, finds no handle, and reports
#: the profile clean while a full password store sits in it. Presence is the
#: signal. (Deviation Rule 2 against the plan text, which specified content
#: matching only: a scan whose sole mode is content matching has a hole exactly
#: the size of every encrypted credential store.)
CREDENTIAL_ARTEFACT_NAMES = (
    "login data",
    "login data for account",
    "logins.json",
    "key3.db",
    "key4.db",
    "signons.sqlite",
    "credentials.json",
    "web data",
)


@dataclasses.dataclass(frozen=True)
class ProfileScanResult:
    """
    Proof that the scan actually looked at something.

    A scan over an empty tree passes vacuously, so "clean" and "did not look"
    have to be distinguishable from the outside.
    """

    profile_dir: pathlib.Path
    files_scanned: int
    bytes_scanned: int


def publishing_identifiers(*, assets_dir: pathlib.Path | None = None) -> tuple[str, ...]:
    """
    The publishing-identity surface: known business hosts plus this system's own
    configured channel handles, read from `config/assets/` at scan time.

    Sourcing the handles from config rather than hardcoding them means a new
    brand is covered by adding its asset file, which is the only place a handle
    is allowed to be authoritative. Orchestrator-side by construction: the worker
    receives the resulting tuple in its job spec (it has no config access).
    """
    directory = assets_dir if assets_dir is not None else settings.ASSETS_DIR
    handles: set[str] = set()
    if directory.is_dir():
        for path in sorted(directory.glob("*.y*ml")):
            try:
                document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                # A malformed asset file must not silently shrink the identifier
                # list -- but it also must not stop the scan, which would turn a
                # config typo into an outage. The known-host floor still applies.
                continue
            for channel in _iter_channels(document):
                handle = channel.get("handle")
                if isinstance(handle, str) and handle.strip():
                    handles.add(handle.strip())
    return PUBLISHING_IDENTITY_DOMAINS + tuple(sorted(handles))


def _iter_channels(document: object) -> Iterable[Mapping[str, object]]:
    """Yield every channel-shaped mapping in an asset document."""
    if isinstance(document, Mapping):
        channels = document.get("channels")
        if isinstance(channels, Mapping):
            for value in channels.values():
                if isinstance(value, Mapping):
                    yield value
        elif isinstance(channels, list):
            for value in channels:
                if isinstance(value, Mapping):
                    yield value


def _needles(identifiers: Sequence[str]) -> list[tuple[str, bytes]]:
    """
    Each identifier as the byte sequences a profile might actually store it in.

    UTF-8 covers sqlite cookie jars and JSON; UTF-16LE covers Windows tooling
    that writes wide strings. Lowercased, and the haystack is lowercased too, so
    `@GinRummySuper` in a preferences file does not walk past.
    """
    needles: list[tuple[str, bytes]] = []
    for identifier in identifiers:
        lowered = identifier.strip().lower()
        if not lowered:
            continue
        needles.append((identifier, lowered.encode("utf-8")))
        needles.append((identifier, lowered.encode("utf-16-le")))
    return needles


def assert_profile_has_no_business_credential(
    profile_dir: pathlib.Path,
    *,
    identifiers: Sequence[str],
) -> ProfileScanResult:
    """
    REQ-013 clause 2. Raise unless the profile is provably free of business
    credentials.

    Three outcomes, matching the module's refusal contract:

    * clean            -> returns a `ProfileScanResult` naming what was examined
    * credential found -> `IdentityIsolationViolation` naming the FILE (never
                          the matched value, which may itself be a secret)
    * cannot read      -> `ProfileScanUnreadable`, which is still a
                          `IdentityIsolationViolation`, so a caller that only
                          knows about violations still refuses

    An absent directory is UNREADABLE, not clean. Nothing to scan and nothing
    scanned are the same amount of evidence, which is none.
    """
    if not profile_dir.is_dir():
        raise ProfileScanUnreadable(
            f"the browser profile directory does not exist: {profile_dir}. "
            "An unscannable profile is refused, not assumed clean.",
            reason="profile_missing",
        )

    needles = _needles(identifiers)
    files_scanned = 0
    bytes_scanned = 0

    for path in sorted(profile_dir.rglob("*")):
        if not path.is_file():
            continue
        files_scanned += 1

        if path.name.lower() in CREDENTIAL_ARTEFACT_NAMES:
            raise IdentityIsolationViolation(
                f"the scraper profile contains a saved-credential artefact: "
                f"{path.name} (at {path}). Its contents are encrypted, so this "
                "is caught by presence rather than by content -- the research "
                "identity must never be logged into anything.",
                reason="credential_artefact_present",
            )

        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ProfileScanUnreadable(
                f"could not read {path.name} in the scraper profile ({path}): "
                f"{type(exc).__name__}. Refusing rather than reporting a "
                "profile clean that was never fully examined.",
                reason="profile_file_unreadable",
            ) from exc

        bytes_scanned += len(raw)
        haystack = raw.lower()
        for identifier, needle in needles:
            if needle in haystack:
                raise IdentityIsolationViolation(
                    f"the scraper profile references the publishing identity "
                    f"{identifier!r} in {path.name} (at {path}). The research "
                    "identity must never be logged into a business account.",
                    reason="business_identity_in_profile",
                )

    return ProfileScanResult(
        profile_dir=profile_dir,
        files_scanned=files_scanned,
        bytes_scanned=bytes_scanned,
    )


# ---------------------------------------------------------------------------
# Clause 1 -- egress, as a fail-closed harness
# ---------------------------------------------------------------------------

#: The secrets-store entry the residential proxy URL will live in once one is
#: purchased. Named here rather than in a test so the skip reason, the harness
#: and `ops/store_secret.py --list` all point at one string. Until it is set,
#: `--list` reports the machine incomplete -- which is the honest signal, since
#: REQ-013 is genuinely not fully verified.
PROXY_URL_ENTRY = "research_proxy_url"

#: The exact reason the live divergence test emits while it is skipped. 04-06
#: and the eventual purchase both key off this string; "skipped for some reason"
#: is not an instruction anyone can act on.
NO_PROXY_SKIP_REASON = (
    "REQ-013 clause 1 (live egress divergence) is UNVERIFIED: no residential "
    f"proxy is stored under the secrets entry {PROXY_URL_ENTRY!r}. Store one "
    f"with `python -m ops.store_secret store {PROXY_URL_ENTRY}` and this check "
    "becomes a live assertion with no code change. Until then REQ-013 is "
    "PARTIAL: clauses 2 and 3 are proven, clause 1 refuses fail-closed."
)


@dataclasses.dataclass(frozen=True)
class EgressProof:
    """
    A measured, divergent egress pair.

    `proxy_host` is host:port ONLY. The proxy URL carries the subscription
    credential and this object is built to be logged.
    """

    scraper_ip: str
    publisher_ip: str
    proxy_host: str
    measured_at: dt.datetime


def _proxy_host(proxy_url: str) -> str:
    """host:port with any userinfo stripped, without importing a URL parser."""
    remainder = proxy_url.split("://", 1)[-1]
    authority = remainder.split("/", 1)[0]
    return authority.rsplit("@", 1)[-1]


#: The same function under a public name, because the orchestrator's egress
#: skip message needs host:port too and reaching across a module boundary for a
#: private name is how a private name stops being one -- and how the
#: userinfo-stripping that makes this safe to log gets reimplemented slightly
#: differently somewhere else.
proxy_host = _proxy_host


def check_egress_isolation(
    *,
    proxy_url: str | None,
    probe: Callable[[str], str | None],
    publisher_ip: str | None,
) -> EgressProof:
    """
    REQ-013 clause 1. Return an `EgressProof` only when divergence was MEASURED.

    Every other outcome raises, and the two raising outcomes are different
    things the operator must respond to differently:

    * `EgressIsolationUnverifiable` -- a leg was never measured. No proxy is
      configured, the publisher's address is unknown, or the probe could not
      read the scraper's address. The unmeasured legs stay `None` on the
      exception, deliberately not zero.
    * `IdentityIsolationViolation` with `reason="shared_egress_ip"` -- both
      addresses were read and they are the SAME. That is a live REQ-013 breach
      and the research identity must not touch a platform until it is fixed.

    `probe` is injected rather than imported for the same reason
    `check_credit_floor` injects `balance_reader`: this module must not grow a
    dependency on an HTTP client or a browser. Production passes an IP-echo
    fetch made through the proxy; tests inject.
    """
    if not proxy_url:
        raise EgressIsolationUnverifiable(
            "no residential proxy is configured, so the scraper's egress "
            "address cannot be compared with the publisher's. " + NO_PROXY_SKIP_REASON,
            reason="proxy_not_configured",
        )

    # NORMALISE BOTH LEGS, and normalise them the same way. The comparison at
    # the bottom of this function is the entire REQ-013 clause-1 control, and it
    # is a string equality: whitespace on either side turns a SHARED address
    # into a passing `EgressProof`. `scraper_ip` was already stripped because
    # raw probe output obviously needs it; `publisher_ip` was not, even though
    # it arrives from exactly the same kinds of source -- an echo service, a
    # file, a `subprocess` capture -- all of which routinely carry a trailing
    # newline. `"1.2.3.4" != "1.2.3.4\n"` read as divergence and the one
    # function in this phase whose whole purpose is refusing an unverifiable
    # result failed OPEN, on its most likely input defect (04 review WR-01).
    #
    # Stripped before the emptiness test, so a whitespace-only string is
    # `publisher_ip_unknown` rather than a value that compares unequal to
    # everything.
    publisher_ip = publisher_ip.strip() if publisher_ip else publisher_ip
    if not publisher_ip:
        raise EgressIsolationUnverifiable(
            "the publishing identity's egress address is unknown, so divergence "
            "cannot be established. Measure it from the orchestrator's own "
            "network before asking whether the scraper differs from it.",
            reason="publisher_ip_unknown",
            publisher_ip=None,
        )

    try:
        scraper_ip = probe(proxy_url)
    except Exception as exc:  # noqa: BLE001 - any probe failure is unmeasured
        raise EgressIsolationUnverifiable(
            "the scraper's egress address could not be read through the proxy "
            f"({_proxy_host(proxy_url)}): {type(exc).__name__}. An unreachable "
            "proxy is not evidence of isolation.",
            reason="scraper_ip_unreadable",
            publisher_ip=publisher_ip,
        ) from exc

    if not scraper_ip or not scraper_ip.strip():
        raise EgressIsolationUnverifiable(
            "the egress probe returned no address through the proxy "
            f"({_proxy_host(proxy_url)}), so nothing was measured.",
            reason="scraper_ip_unreadable",
            publisher_ip=publisher_ip,
        )

    scraper_ip = scraper_ip.strip()
    if scraper_ip == publisher_ip:
        violation = IdentityIsolationViolation(
            "the scraper and the publisher share an egress address "
            f"({scraper_ip}). Platforms build IP-clustering signals that assume "
            "same IP means same operator and can quarantine everything on a "
            "flagged address -- which on this system means the revenue account.",
            reason="shared_egress_ip",
        )
        # Both legs were MEASURED here, which is exactly what distinguishes this
        # from every refusal above. Recorded on the exception so a handler can
        # tell the two apart without parsing a message.
        violation.scraper_ip = scraper_ip
        violation.publisher_ip = publisher_ip
        raise violation

    return EgressProof(
        scraper_ip=scraper_ip,
        publisher_ip=publisher_ip,
        proxy_host=_proxy_host(proxy_url),
        measured_at=dt.datetime.now(dt.UTC),
    )
