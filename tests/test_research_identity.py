"""
REQ-013: identity isolation between the research and publishing identities.

The requirement names three verification clauses, and they are NOT equally
buildable today. Splitting them honestly is most of what this file is:

    clause 1  the scraper's egress IP differs from the publisher's, on a LIVE
              check                                     -- needs a residential
                                                           proxy nobody has
                                                           bought yet
    clause 2  the scraper's browser profile contains no credential for any
              business account                          -- fully provable now
    clause 3  the scraper process holds no publishing token in its environment
                                                        -- fully provable now

So clauses 2 and 3 are proven here outright. Clause 1 ships as a FAIL-CLOSED
HARNESS: `check_egress_isolation` refuses with `EgressIsolationUnverifiable`
until both egress IPs have actually been measured, and the live divergence test
at the bottom SKIPS with an explicit reason while no proxy secret exists. It
does not pass. A skipped test and a passing test say different things, and the
difference is the entire point.

The refusal shape is `db/spend_guard.py::check_credit_floor`, which Phase 3
proved: three distinguishable outcomes, an unverifiable value REFUSES rather
than passing, and the unmeasured number stays `None` -- deliberately not zero,
because a zero reads as a measurement and this is the absence of one.
"""

from __future__ import annotations

import os
import pathlib

import pytest

from research.identity import (
    NO_PROXY_SKIP_REASON,
    PROXY_URL_ENTRY,
    EgressIsolationUnverifiable,
    EgressProof,
    IdentityIsolationUnverifiable,
    IdentityIsolationViolation,
    ProfileScanUnreadable,
    assert_no_publishing_token_in_env,
    assert_profile_has_no_business_credential,
    check_egress_isolation,
    publishing_identifiers,
)
from worker_scraper.profile import throwaway_profile
from worker_scraper.proxy import browser_proxy_for, is_platform_target

CLEAN_ENV = {
    "SystemRoot": r"C:\Windows",
    "TEMP": r"C:\Temp",
    "TMP": r"C:\Temp",
    "PATH": r"C:\Windows\System32",
    "PYTHONIOENCODING": "utf-8",
    "PYTHONPATH": r"C:\repo",
    "PYTHONUNBUFFERED": "1",
    "COMSPEC": r"C:\Windows\System32\cmd.exe",
    "NUMBER_OF_PROCESSORS": "16",
}


# ---------------------------------------------------------------------------
# Clause 3 -- the process environment
# ---------------------------------------------------------------------------


def test_a_clean_allowlist_environment_passes():
    """
    The negative control that keeps the marker scan honest: a scan that flagged
    everything would pass every violation test below while making the worker
    unlaunchable.
    """
    assert_no_publishing_token_in_env(CLEAN_ENV)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("ZERNIO_API_KEY", "zk_live_x"),
        ("AYRSHARE_API_KEY", "ay_x"),
        ("TIKTOK_CLIENT_SECRET", "x"),
        ("TIKTOK_ACCESS_TOKEN", "x"),
        ("META_PAGE_TOKEN", "x"),
        ("FACEBOOK_APP_SECRET", "x"),
        ("INSTAGRAM_BUSINESS_ID", "x"),
        ("SUPABASE_SERVICE_KEY", "x"),
        ("SUPABASE_DB_URL", "postgresql://..."),
        ("ANTHROPIC_API_KEY", "sk-ant-x"),
        ("CLAUDE_CODE_OAUTH_TOKEN", "x"),
        ("DATABASE_URL", "postgresql://..."),
        ("DB_DSN", "postgresql://..."),
        ("PGPASSWORD", "x"),
        ("POSTGRES_PASSWORD", "x"),
        ("HIGGSFIELD_API_KEY", "x"),
        ("TELEGRAM_BOT_TOKEN", "x"),
        # The generic net, for a name no family prefix anticipated.
        ("SOME_VENDOR_SECRET", "x"),
        ("PARTNER_ACCESS_TOKEN", "x"),
        ("BILLING_CREDENTIAL", "x"),
    ],
)
def test_every_marker_family_is_caught_and_named(key: str, value: str):
    env = dict(CLEAN_ENV)
    env[key] = value
    with pytest.raises(IdentityIsolationViolation) as excinfo:
        assert_no_publishing_token_in_env(env)
    message = str(excinfo.value)
    assert key in message, f"the violation did not name the leaked key: {message}"
    assert value not in message, (
        "the violation printed the SECRET VALUE -- an isolation check that "
        "leaks the thing it is protecting into a log is worse than no check"
    )


def test_several_leaks_are_all_named_not_just_the_first():
    """
    A scan that stops at the first hit tells the operator to fix one variable,
    they fix it, and the worker refuses again on the next one. The whole list
    or it is a guessing game.
    """
    env = dict(CLEAN_ENV)
    env["ZERNIO_API_KEY"] = "a"
    env["SUPABASE_DB_URL"] = "b"
    env["ANTHROPIC_API_KEY"] = "c"
    with pytest.raises(IdentityIsolationViolation) as excinfo:
        assert_no_publishing_token_in_env(env)
    for key in ("ZERNIO_API_KEY", "SUPABASE_DB_URL", "ANTHROPIC_API_KEY"):
        assert key in str(excinfo.value)


def test_the_marker_scan_is_case_insensitive():
    env = dict(CLEAN_ENV)
    env["zernio_api_key"] = "x"
    with pytest.raises(IdentityIsolationViolation):
        assert_no_publishing_token_in_env(env)


def test_the_creative_center_host_is_not_treated_as_a_business_surface():
    """
    `ads.tiktok.com` is the ANONYMOUS Creative Center surface plan 04-01 reads
    with no login at all. Listing it as a business-identity marker would make
    the research spine's own legitimate traffic look like a credential leak --
    a false positive that trains everyone to ignore this check.
    """
    assert not any(
        "ads.tiktok.com" == identifier for identifier in publishing_identifiers()
    )


# ---------------------------------------------------------------------------
# Clause 2 -- the browser profile
# ---------------------------------------------------------------------------


def test_an_empty_throwaway_profile_passes(tmp_path):
    profile = tmp_path / "profile"
    profile.mkdir()
    result = assert_profile_has_no_business_credential(profile, identifiers=("@brand",))
    assert result.files_scanned == 0


@pytest.mark.parametrize(
    ("filename", "payload"),
    [
        # A cookie store carrying a session for a business surface.
        ("Cookies", b"SQLite format 3\x00...business.facebook.com\x00sess=abc"),
        # A plain JSON credential artefact naming the asset's own handle.
        ("prefs.json", b'{"last_user": "@ginrummysuper"}'),
        # UTF-16LE, which is how Windows tooling often writes text.
        ("state.txt", "@ginrummysuper".encode("utf-16-le")),
    ],
)
def test_a_planted_business_credential_is_caught(tmp_path, filename, payload):
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / filename).write_bytes(payload)

    with pytest.raises(IdentityIsolationViolation) as excinfo:
        assert_profile_has_no_business_credential(
            profile, identifiers=("business.facebook.com", "@ginrummysuper")
        )
    assert filename in str(excinfo.value)


def test_a_saved_password_store_is_caught_by_its_name_not_its_content(tmp_path):
    """
    Chrome's `Login Data` and Firefox's `key4.db` hold credentials ENCRYPTED
    under DPAPI. A content scan is structurally blind to them -- it would read
    ciphertext and find no handle, and report the profile clean while a full
    password store sat in it. So the artefact's PRESENCE is the signal.

    Beyond the plan's wording, and deliberately (deviation Rule 2): a scan whose
    only mode is content matching has a hole exactly the size of every encrypted
    credential store, which is the interesting case.
    """
    profile = tmp_path / "profile" / "Default"
    profile.mkdir(parents=True)
    (profile / "Login Data").write_bytes(b"\x01\x00\x00\x00\xd0\x8c\x9d\xdf ciphertext")

    with pytest.raises(IdentityIsolationViolation) as excinfo:
        assert_profile_has_no_business_credential(
            profile.parent, identifiers=("@ginrummysuper",)
        )
    assert "Login Data" in str(excinfo.value)


def test_a_missing_profile_directory_refuses_rather_than_passing(tmp_path):
    with pytest.raises(ProfileScanUnreadable):
        assert_profile_has_no_business_credential(
            tmp_path / "gone", identifiers=("@brand",)
        )


@pytest.mark.skipif(
    os.name != "nt" and os.geteuid() == 0,  # type: ignore[attr-defined]
    reason="root reads unreadable files, so the refusal cannot be provoked",
)
def test_an_unreadable_profile_file_refuses_rather_than_passing(
    tmp_path, monkeypatch
):
    """
    A locked cookie database is the realistic case: the browser still holds it.
    "I could not read it" must never come out the same door as "it was clean".
    """
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "Cookies").write_bytes(b"data")

    original = pathlib.Path.read_bytes

    def explode(self: pathlib.Path, *args, **kwargs):
        if self.name == "Cookies":
            raise PermissionError(13, "locked by another process")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "read_bytes", explode)

    with pytest.raises(ProfileScanUnreadable) as excinfo:
        assert_profile_has_no_business_credential(profile, identifiers=("@brand",))
    assert "Cookies" in str(excinfo.value)


def test_an_unverifiable_profile_scan_refuses_through_a_violation_handler(tmp_path):
    """
    spend_guard's structural rule: the dangerous case is a SUBCLASS of the
    obvious one, so every `except IdentityIsolationViolation: refuse` call site
    is already correct for it without knowing it exists.
    """
    with pytest.raises(IdentityIsolationViolation):
        assert_profile_has_no_business_credential(
            tmp_path / "gone", identifiers=("@brand",)
        )


def test_the_profile_scan_would_actually_catch_something(tmp_path):
    """
    Negative control. A scan over an empty directory passes vacuously, so the
    reported file count is asserted too -- "clean" and "did not look" are
    different answers.
    """
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "harmless.txt").write_bytes(b"nothing interesting here")
    result = assert_profile_has_no_business_credential(
        profile, identifiers=("@ginrummysuper",)
    )
    assert result.files_scanned == 1
    assert result.bytes_scanned > 0


def test_the_configured_publishing_identifiers_include_the_assets_own_handles():
    """
    The identifier list is not a hardcoded guess: the asset's handles come from
    `config/assets/`, so a new brand is covered without editing this module.
    """
    identifiers = publishing_identifiers()
    assert "@ginrummysuper" in identifiers
    assert any("business.facebook.com" == item for item in identifiers)


# ---------------------------------------------------------------------------
# Clause 1 -- egress, and its fail-closed harness
# ---------------------------------------------------------------------------


def _never_probed(_proxy_url: str) -> str:
    raise AssertionError("the probe must not be called when the check refuses first")


def test_no_proxy_configured_refuses_and_leaves_both_ips_unmeasured():
    with pytest.raises(EgressIsolationUnverifiable) as excinfo:
        check_egress_isolation(
            proxy_url=None, probe=_never_probed, publisher_ip="203.0.113.9"
        )
    exc = excinfo.value
    assert exc.reason == "proxy_not_configured"
    assert exc.scraper_ip is None, (
        "the unmeasured egress IP must stay None. A zero or an empty string "
        "reads as a measurement, and this is the absence of one"
    )


def test_an_unknown_publisher_ip_refuses_too():
    with pytest.raises(EgressIsolationUnverifiable) as excinfo:
        check_egress_isolation(
            proxy_url="http://proxy.example:8000",
            probe=lambda _url: "198.51.100.7",
            publisher_ip=None,
        )
    assert excinfo.value.reason == "publisher_ip_unknown"
    assert excinfo.value.publisher_ip is None


def test_a_probe_that_cannot_read_the_scraper_ip_refuses():
    def broken(_url: str) -> str:
        raise OSError("proxy unreachable")

    with pytest.raises(EgressIsolationUnverifiable) as excinfo:
        check_egress_isolation(
            proxy_url="http://proxy.example:8000",
            probe=broken,
            publisher_ip="203.0.113.9",
        )
    assert excinfo.value.reason == "scraper_ip_unreadable"
    assert excinfo.value.scraper_ip is None


def test_two_measured_and_IDENTICAL_ips_are_a_violation_not_an_unverifiable():
    """
    The distinction the whole exception family exists for. "We measured, and
    they are the same" is a REQ-013 breach the operator must fix. "We could not
    measure" is a different instruction entirely, and a check that collapses
    them gives the wrong one at 3am.
    """
    with pytest.raises(IdentityIsolationViolation) as excinfo:
        check_egress_isolation(
            proxy_url="http://proxy.example:8000",
            probe=lambda _url: "203.0.113.9",
            publisher_ip="203.0.113.9",
        )
    exc = excinfo.value
    assert not isinstance(exc, IdentityIsolationUnverifiable), (
        "a MEASURED collision was reported as unmeasurable"
    )
    assert exc.reason == "shared_egress_ip"
    assert exc.scraper_ip == "203.0.113.9"
    assert exc.publisher_ip == "203.0.113.9"


@pytest.mark.parametrize(
    ("publisher_ip", "scraper_ip"),
    [
        ("203.0.113.7\n", "203.0.113.7"),
        ("203.0.113.7", "203.0.113.7\n"),
        (" 203.0.113.7 ", "203.0.113.7\r\n"),
    ],
)
def test_whitespace_cannot_turn_a_shared_egress_ip_into_a_passing_proof(
    publisher_ip, scraper_ip
):
    """
    04 review WR-01. The check FAILED OPEN on its most likely input defect.

    The REQ-013 clause-1 control is a string equality, and `publisher_ip` was
    used exactly as supplied while `scraper_ip` was stripped. An IP read from an
    echo service, a file or a `subprocess` capture routinely carries a trailing
    newline, so `"1.2.3.4" != "1.2.3.4\\n"` read as DIVERGENCE and the function
    returned an `EgressProof` asserting isolation for two identities sitting on
    the same address. This is the one function in the phase whose entire purpose
    is refusing an unverifiable result.

    Both directions are parametrised because normalising only the leg that
    happened to be reported would leave the mirror-image bug in place.
    """
    with pytest.raises(IdentityIsolationViolation) as excinfo:
        check_egress_isolation(
            proxy_url="http://proxy.example:8000",
            probe=lambda _url: scraper_ip,
            publisher_ip=publisher_ip,
        )
    exc = excinfo.value
    assert not isinstance(exc, IdentityIsolationUnverifiable)
    assert exc.reason == "shared_egress_ip"
    assert exc.scraper_ip == "203.0.113.7"
    assert exc.publisher_ip == "203.0.113.7"


def test_a_whitespace_only_publisher_ip_is_unknown_rather_than_a_value():
    """
    Stripping has to happen BEFORE the emptiness test, not after it.

    A `"\\n"` publisher IP is the absence of a measurement. Compared raw it is a
    value that differs from every real address, which is the fail-open case
    again wearing different clothes -- so it must reach `publisher_ip_unknown`.
    """
    with pytest.raises(EgressIsolationUnverifiable) as excinfo:
        check_egress_isolation(
            proxy_url="http://proxy.example:8000",
            probe=_never_probed,
            publisher_ip="   \n",
        )
    assert excinfo.value.reason == "publisher_ip_unknown"
    assert excinfo.value.publisher_ip is None


def test_a_proof_records_the_normalised_addresses_not_the_raw_ones():
    """
    The proof is a logged artefact, so what it records is what an operator
    later reads as the measurement. Trailing whitespace in that record would
    make two identical proofs compare unequal.
    """
    proof = check_egress_isolation(
        proxy_url="http://proxy.example:8000",
        probe=lambda _url: " 198.51.100.7\n",
        publisher_ip="203.0.113.9\n",
    )
    assert proof.scraper_ip == "198.51.100.7"
    assert proof.publisher_ip == "203.0.113.9"


def test_measured_divergence_returns_a_proof_carrying_both_ips():
    proof = check_egress_isolation(
        proxy_url="http://user:pw@proxy.example:8000",
        probe=lambda _url: "198.51.100.7",
        publisher_ip="203.0.113.9",
    )
    assert isinstance(proof, EgressProof)
    assert proof.scraper_ip == "198.51.100.7"
    assert proof.publisher_ip == "203.0.113.9"
    assert proof.proxy_host == "proxy.example:8000"
    assert "pw" not in repr(proof) and "user" not in repr(proof), (
        "the proof object carries the proxy CREDENTIAL -- it goes into logs"
    )


def test_every_egress_refusal_reaches_a_plain_violation_handler():
    """Same spend_guard subclassing rule, stated as its own assertion."""
    assert issubclass(EgressIsolationUnverifiable, IdentityIsolationUnverifiable)
    assert issubclass(IdentityIsolationUnverifiable, IdentityIsolationViolation)


# ---------------------------------------------------------------------------
# No proxy => no browser session. Structurally, not by discipline.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.tiktok.com/@someone",
        "https://www.instagram.com/someone/",
        "https://m.facebook.com/someone",
        "https://www.youtube.com/@someone",
    ],
)
def test_a_platform_target_is_recognised_as_one(url: str):
    assert is_platform_target(url)


def test_an_unproxied_platform_session_is_refused_before_any_browser_starts():
    with pytest.raises(EgressIsolationUnverifiable) as excinfo:
        browser_proxy_for("https://www.tiktok.com/@someone", spec={})
    assert excinfo.value.reason == "no_proxy_for_platform_target"


def test_an_unproxied_NON_platform_session_is_also_refused():
    """
    Stricter than the plan's wording, and on purpose. REQ-013 says the research
    identity is "routed exclusively through a residential proxy pool" with no
    carve-out, and a carve-out for "not a platform host" is exactly where a
    platform CDN or a shortlink redirect slips through. The host list buys a
    precise refusal REASON, never permission to skip the proxy.
    """
    with pytest.raises(EgressIsolationUnverifiable) as excinfo:
        browser_proxy_for("https://example.com/blog", spec={})
    assert excinfo.value.reason == "no_proxy_configured"


def test_a_configured_proxy_is_returned_for_a_platform_target():
    spec = {"proxy_url": "http://user:pw@proxy.example:8000"}
    assert browser_proxy_for("https://www.tiktok.com/@x", spec=spec) == (
        "http://user:pw@proxy.example:8000"
    )


# ---------------------------------------------------------------------------
# Throwaway profiles
# ---------------------------------------------------------------------------


def test_a_throwaway_profile_is_unique_and_deleted_on_the_happy_path():
    seen = []
    for _ in range(2):
        with throwaway_profile(identifiers=("@ginrummysuper",)) as profile:
            assert profile.is_dir()
            (profile / "Cookies").write_bytes(b"x")
            seen.append(profile)
        assert not profile.exists()
    assert seen[0] != seen[1], "two runs shared a profile directory"


def test_a_throwaway_profile_is_deleted_even_when_the_job_raises():
    captured: list[pathlib.Path] = []
    with pytest.raises(RuntimeError):
        with throwaway_profile(identifiers=("@ginrummysuper",)) as profile:
            captured.append(profile)
            (profile / "Cookies").write_bytes(b"x")
            raise RuntimeError("scrape blew up")
    assert not captured[0].exists(), (
        "a failed run left its profile on disk -- accumulated state across runs "
        "is the linkable fingerprint REQ-013 exists to prevent"
    )


# ---------------------------------------------------------------------------
# T-04-12's SECOND clause: the post-run credential scan, wired
#
# The register's mitigation is "throwaway per-run profile with finally-block
# deletion; post-run credential scan". The deletion was built, the scanner was
# built, and nothing connected them --
# `assert_profile_has_no_business_credential` had no caller outside these
# tests. A control with no production caller is a paragraph.
# ---------------------------------------------------------------------------


def test_the_exit_path_scans_the_profile_before_deleting_it():
    """
    Mutation-verified: removing the `assert_profile_has_no_business_credential`
    call from `throwaway_profile`'s exit path turns this red -- the block
    completes with no exception at all.
    """
    captured: list[pathlib.Path] = []
    with pytest.raises(IdentityIsolationViolation) as excinfo:
        with throwaway_profile(identifiers=("@ginrummysuper",)) as profile:
            captured.append(profile)
            (profile / "prefs.json").write_bytes(b'{"last_user": "@ginrummysuper"}')

    assert excinfo.value.reason == "business_identity_in_profile"
    assert not captured[0].exists(), (
        "the finding must not buy the profile a reprieve -- the deletion is in "
        "its own finally, inside the scan's"
    )


def test_a_credential_artefact_is_caught_even_with_no_identifiers():
    """
    An explicitly empty identifier list is not "scan skipped".

    The artefact-name half does not read the identifier list at all, which is
    the half that catches a DPAPI-encrypted store -- a content scan reads
    ciphertext and reports the profile clean while a full password store sits
    in it.
    """
    with pytest.raises(IdentityIsolationViolation) as excinfo:
        with throwaway_profile(identifiers=()) as profile:
            (profile / "Login Data").write_bytes(b"SQLite format 3\x00")
    assert excinfo.value.reason == "credential_artefact_present"


def test_a_credential_finding_does_not_swallow_the_scrapes_own_failure():
    """
    Raising from a `finally` replaces the in-flight exception. That is the right
    trade here -- a scrape error is a data problem the next run retries, a
    business credential in the research profile is a live REQ-013 breach whose
    danger is that nobody notices -- but the diagnosis must still be reachable,
    and Python chains it onto `__context__`.
    """
    with pytest.raises(IdentityIsolationViolation) as excinfo:
        with throwaway_profile(identifiers=("@ginrummysuper",)) as profile:
            (profile / "prefs.json").write_bytes(b'{"last_user": "@ginrummysuper"}')
            raise RuntimeError("the page never loaded")

    context = excinfo.value.__context__
    assert isinstance(context, RuntimeError)
    assert "the page never loaded" in str(context)


def test_identifiers_has_no_default_so_a_call_site_cannot_skip_clause_2():
    """
    A default of `()` would let a new call site omit the identifier match by
    saying nothing -- silent by default, which is what
    `research/worker_launch.py` rejects a denylist for. Omission is a TypeError.
    """
    with pytest.raises(TypeError):
        with throwaway_profile():
            pass


# ---------------------------------------------------------------------------
# The live half -- SKIPPED, not passed, until a proxy is purchased
# ---------------------------------------------------------------------------


def _stored_proxy_url() -> str | None:
    from ops.secrets import get_secret

    return get_secret(PROXY_URL_ENTRY)


@pytest.mark.slow
def test_live_egress_divergence_through_the_configured_proxy():
    """
    REQ-013 clause 1, for real. Runs only when a residential proxy secret is
    stored; skips with `NO_PROXY_SKIP_REASON` otherwise.

    It SKIPS rather than passing, and it must stay that way. A clause nobody can
    check yet reported as green is exactly the laundering CLAUDE.md's evidence
    discipline forbids.

    It exercises the PRODUCTION probes from `research/egress.py`, not a pair
    hand-rolled here. It used to hand-roll them, and that was harmless only
    while nothing in production had any -- now that `run_scrape` injects these
    two functions, a live test measuring with its own client would be capable
    of passing against probes production never runs.
    """
    proxy_url = _stored_proxy_url()
    if not proxy_url:
        pytest.skip(NO_PROXY_SKIP_REASON)

    from research.egress import probe_egress_ip, publisher_egress_ip

    proof = check_egress_isolation(
        proxy_url=proxy_url,
        probe=probe_egress_ip,
        publisher_ip=publisher_egress_ip(),
    )
    assert proof.scraper_ip != proof.publisher_ip


# ---------------------------------------------------------------------------
# The probes themselves -- offline
# ---------------------------------------------------------------------------


class _StubResponse:
    def __init__(self, text: str) -> None:
        self.text = text

    def raise_for_status(self) -> None:
        return None


class _StubClient:
    """Enough of `httpx.Client` for `_read_echo`, recording its kwargs."""

    last_kwargs: dict = {}

    def __init__(self, text: str = "", boom: Exception | None = None):
        self._text = text
        self._boom = boom

    def __call__(self, **kwargs):
        type(self).last_kwargs = kwargs
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def get(self, _url):
        if self._boom is not None:
            raise self._boom
        return _StubResponse(self._text)


def _patch_httpx(monkeypatch, stub: _StubClient) -> None:
    import httpx

    monkeypatch.setattr(httpx, "Client", stub)


def test_the_probe_strips_the_trailing_newline_the_echo_actually_sends(monkeypatch):
    """
    `[V]` measured 2026-09-05: `https://checkip.amazonaws.com` answers with a
    bare IPv4 and a TRAILING NEWLINE.

    That is precisely the input defect 04 review WR-01 fixed
    `check_egress_isolation` for -- `"1.2.3.4" != "1.2.3.4\\n"` read as
    divergence and the function whose whole purpose is refusing an unverifiable
    result failed OPEN. The production probe would have delivered it on the
    first live run, so it is stripped here too, before the value reaches an
    event row or an `EgressProof` an operator reads.
    """
    from research import egress

    _patch_httpx(monkeypatch, _StubClient(text="203.0.113.7\n"))
    assert egress.probe_egress_ip("http://u:p@proxy.example:8000") == "203.0.113.7"
    assert egress.publisher_egress_ip() == "203.0.113.7"


def test_the_probe_sends_the_proxy_only_on_the_scraper_leg(monkeypatch):
    """
    The publisher leg is this orchestrator's own path. Routing it through the
    proxy too would compare the pool with itself and pass forever.
    """
    from research import egress

    stub = _StubClient(text="203.0.113.7")
    _patch_httpx(monkeypatch, stub)

    egress.probe_egress_ip("http://u:p@proxy.example:8000")
    assert _StubClient.last_kwargs["proxy"] == "http://u:p@proxy.example:8000"

    egress.publisher_egress_ip()
    assert "proxy" not in _StubClient.last_kwargs


def test_a_body_that_is_not_an_address_is_not_measured(monkeypatch):
    """
    An echo endpoint answering with an HTML error page must read as NOT
    MEASURED, not as an address. A page of third-party text compared against
    an IP would diverge from everything and pass forever, and it would land
    in an event row on the way.
    """
    from research import egress

    _patch_httpx(monkeypatch, _StubClient(text="<html>" + "x" * 4000))
    assert egress.probe_egress_ip("http://proxy.example:8000") is None
    _patch_httpx(monkeypatch, _StubClient(text="   \n  "))
    assert egress.publisher_egress_ip() is None


def test_the_publisher_leg_returns_none_rather_than_raising(monkeypatch):
    """
    `None` means NOT MEASURED and `check_egress_isolation` turns it into
    `publisher_ip_unknown` -- a refusal. Never a cached last-known value: a
    stale address compared against a fresh one is two moments dressed as one
    measurement.

    The SCRAPER leg is the opposite and deliberately so: it lets the exception
    escape, because the harness catches any probe failure and owns that
    decision in one place.
    """
    from research import egress

    _patch_httpx(monkeypatch, _StubClient(boom=OSError("no route to host")))
    assert egress.publisher_egress_ip() is None
    with pytest.raises(OSError):
        egress.probe_egress_ip("http://proxy.example:8000")


def test_both_legs_read_the_same_endpoint():
    """
    Two endpoints can disagree about representation -- one answering IPv4 and
    the other IPv6 -- and turn a formatting difference into a passing
    divergence nobody measured.
    """
    import ast
    import inspect

    from research import egress

    source = inspect.getsource(egress)
    urls = {
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("http")
    }
    assert urls == {egress.IP_ECHO_URL}, (
        f"more than one echo endpoint is reachable from this module: {urls}"
    )


def test_the_skip_reason_names_the_secret_that_would_activate_the_live_check():
    """
    The skip reason is a contract: 04-06 and the eventual purchase both key off
    it, and "skipped for some reason" is not an instruction anyone can act on.
    """
    assert PROXY_URL_ENTRY in NO_PROXY_SKIP_REASON
    assert "REQ-013" in NO_PROXY_SKIP_REASON
