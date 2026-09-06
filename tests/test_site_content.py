"""Content tests for the public Vercel site (plan 01-02).

The site is a blocking prerequisite for TikTok OAuth, not decoration: TikTok rejects
non-HTTPS redirect URIs, so `/callback` has to exist on a real HTTPS origin before OAuth
can complete even once (D-16, verified in SPIKE-002).

These tests assert the properties that are load-bearing for that job and for the audit:

* all four routes exist as static files (D-15);
* the policy pages are visibly linked from the landing page (D-17 -- the audit checks this);
* every page frames the operation as a media agency operating brand accounts (D-18);
* `/callback` reads the `code` query parameter client-side and renders it with `textContent`
  (threat model T-01-07) and never stores or transmits it (T-01-06);
* no page loads anything third-party, so nothing on this site can exfiltrate an OAuth code;
* every `{{PLACEHOLDER}}` left in the content is a known, deliberate blank -- an unfilled
  business detail is allowed, an invented one is not.

Stdlib only apart from pytest.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SITE = REPO_ROOT / "site"

LANDING = SITE / "index.html"
PRIVACY = SITE / "privacy" / "index.html"
TERMS = SITE / "terms" / "index.html"
CALLBACK = SITE / "callback" / "index.html"
STYLESHEET = SITE / "assets" / "style.css"
VERCEL_JSON = SITE / "vercel.json"

PAGES = {
    "landing": LANDING,
    "privacy": PRIVACY,
    "terms": TERMS,
    "callback": CALLBACK,
}

# Business details that are genuinely unknown. Anything outside this set is either a typo
# or a value someone should have filled in -- both are failures.
KNOWN_PLACEHOLDERS = {
    "{{AGENCY_NAME}}",
    "{{BUSINESS_ADDRESS}}",
    "{{REGISTERED_DOMAIN}}",
    "{{RETENTION_PERIOD}}",
    "{{GOVERNING_LAW}}",
    "{{CONTACT_EMAIL}}",
}

PLACEHOLDER_RE = re.compile(r"\{\{[^}]*\}\}")


class _Collector(HTMLParser):
    """Collects links, resource references and visible text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []  # (href, text)
        self.resources: list[str] = []  # src/href of script, link, img, iframe
        self.script_count = 0
        self.text_chunks: list[str] = []
        self._href_stack: list[str] = []
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {k: (v or "") for k, v in attrs}
        if tag == "a":
            self._href_stack.append(attr.get("href", ""))
            self._link_text.append("")
        elif tag == "script":
            self.script_count += 1
            if attr.get("src"):
                self.resources.append(attr["src"])
        elif tag in {"link", "img", "iframe", "embed", "object", "source"}:
            ref = attr.get("src") or attr.get("href") or attr.get("data")
            if ref:
                self.resources.append(ref)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href_stack:
            href = self._href_stack.pop()
            text = self._link_text.pop().strip()
            self.links.append((href, text))

    def handle_data(self, data: str) -> None:
        self.text_chunks.append(data)
        if self._link_text:
            self._link_text[-1] += data


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def parse(path: Path) -> _Collector:
    collector = _Collector()
    collector.feed(read(path))
    collector.close()
    return collector


# --------------------------------------------------------------------------- existence


@pytest.mark.parametrize(
    "path",
    [LANDING, PRIVACY, TERMS, CALLBACK, STYLESHEET, VERCEL_JSON],
    ids=lambda p: str(p.relative_to(REPO_ROOT)).replace("\\", "/"),
)
def test_file_exists_and_is_not_empty(path: Path) -> None:
    assert path.is_file(), f"{path} is missing"
    assert path.stat().st_size > 0, f"{path} is empty"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_page_is_a_complete_html_document(name: str) -> None:
    content = read(PAGES[name])
    assert content.lstrip().lower().startswith("<!doctype html>")
    assert "</html>" in content
    assert '<html lang="en">' in content


# ------------------------------------------------------------------- deploy configuration


def test_vercel_json_parses_and_enables_clean_urls() -> None:
    config = json.loads(read(VERCEL_JSON))
    # cleanUrls is what makes /privacy, /terms and /callback resolve without .html --
    # the TikTok redirect URI must be a static, fragment-free absolute URL.
    assert config["cleanUrls"] is True


def test_callback_is_served_with_a_csp_that_blocks_outbound_requests() -> None:
    """T-01-06: even if the page's script were changed, the browser must refuse to send
    the authorisation code anywhere."""
    config = json.loads(read(VERCEL_JSON))
    csp_by_source = {
        entry["source"]: header["value"]
        for entry in config.get("headers", [])
        for header in entry.get("headers", [])
        if header["key"] == "Content-Security-Policy"
    }
    assert "/callback" in csp_by_source, "no CSP header configured for /callback"
    callback_csp = csp_by_source["/callback"]
    assert "connect-src 'none'" in callback_csp
    assert "default-src 'none'" in callback_csp
    assert "form-action 'none'" in callback_csp


# ------------------------------------------------------------------------ audit framing


@pytest.mark.parametrize("name", ["landing", "privacy", "terms"])
def test_page_frames_the_operation_as_a_media_agency(name: str) -> None:
    """D-18: TikTok's stated audit disqualifier is apps for private or personal use."""
    text = " ".join(parse(PAGES[name]).text_chunks).lower()
    assert "media agency" in text
    assert "brand" in text


def test_landing_page_visibly_links_the_policy_pages() -> None:
    """D-17: the audit checks the policy pages are linked from the registered domain."""
    links = parse(LANDING).links
    by_href = {href: text for href, text in links}
    assert "/privacy" in by_href, f"landing page has no /privacy link (links: {links})"
    assert "/terms" in by_href, f"landing page has no /terms link (links: {links})"
    assert "privacy" in by_href["/privacy"].lower(), "the /privacy link has no visible label"
    assert "terms" in by_href["/terms"].lower(), "the /terms link has no visible label"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_every_page_links_back_to_both_policy_pages(name: str) -> None:
    hrefs = {href for href, _ in parse(PAGES[name]).links}
    assert {"/privacy", "/terms"} <= hrefs


@pytest.mark.parametrize("name", sorted(PAGES))
def test_internal_links_are_root_relative(name: str) -> None:
    """Absolute self-referencing URLs would all have to be rewritten when the custom domain
    is attached (D-17). Only mailto: and in-page anchors are allowed alongside them."""
    for href, _ in parse(PAGES[name]).links:
        assert not href.lower().startswith(("http://", "https://", "//")), (
            f"{name} has an absolute link: {href}"
        )
        assert href.startswith(("/", "#", "mailto:")), f"{name} has an odd link: {href}"


# --------------------------------------------------------------------------- /callback


def test_callback_reads_the_code_query_parameter() -> None:
    """D-15 / SPIKE-002: a static route reading the query param client-side satisfies
    TikTok's absolute + https + static + fragment-free redirect URI rules."""
    content = read(CALLBACK)
    assert "URLSearchParams" in content
    assert 'params.get("code")' in content


def test_callback_renders_values_with_text_content_not_inner_html() -> None:
    """T-01-07: query parameters are attacker-controlled input."""
    content = read(CALLBACK)
    assert "textContent" in content
    assert "innerHTML" not in content
    assert "outerHTML" not in content
    assert "document.write" not in content
    assert "insertAdjacentHTML" not in content
    assert "eval(" not in content


def test_callback_has_a_no_code_fallback_state() -> None:
    content = read(CALLBACK)
    assert 'id="empty-state"' in content
    assert "No code parameter present" in content
    assert 'show("empty-state")' in content


def test_callback_surfaces_platform_errors() -> None:
    """TikTok returns error / error_description when the user denies the request."""
    content = read(CALLBACK)
    assert 'params.get("error")' in content
    assert 'params.get("error_description")' in content
    assert 'id="error-state"' in content


def test_callback_never_stores_the_code() -> None:
    """T-01-06: the code is a credential in transit."""
    content = read(CALLBACK)
    for forbidden in ("localStorage", "sessionStorage", "document.cookie", "indexedDB"):
        assert forbidden not in content, f"/callback references {forbidden}"


# ------------------------------------------------------------- no third-party surface


NETWORK_CALLS = (
    "fetch(",
    "XMLHttpRequest",
    "sendBeacon",
    "WebSocket",
    "EventSource",
    "new Image(",
    "importScripts",
    "navigator.sendBeacon",
)

ANALYTICS_MARKERS = (
    "gtag",
    "googletagmanager",
    "google-analytics",
    "plausible.io",  # the analytics vendor, not the English word
    "hotjar",
    "segment.com",
    "mixpanel",
    "facebook.net",
    "fbq(",
    "_vercel/insights",
    "vercel/speed-insights",
)


@pytest.mark.parametrize("name", sorted(PAGES))
def test_page_makes_no_network_calls(name: str) -> None:
    content = read(PAGES[name])
    for marker in NETWORK_CALLS:
        assert marker not in content, f"{name} contains a network call: {marker}"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_page_has_no_analytics_or_tracking(name: str) -> None:
    content = read(PAGES[name]).lower()
    for marker in ANALYTICS_MARKERS:
        assert marker.lower() not in content, f"{name} contains a tracker: {marker}"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_page_loads_only_first_party_resources(name: str) -> None:
    for ref in parse(PAGES[name]).resources:
        assert ref.startswith("/"), f"{name} loads a non-first-party resource: {ref}"


@pytest.mark.parametrize("name", sorted(PAGES))
def test_only_the_callback_page_runs_any_script(name: str) -> None:
    script_count = parse(PAGES[name]).script_count
    if name == "callback":
        assert script_count == 1
    else:
        assert script_count == 0, f"{name} unexpectedly contains a script"


# ------------------------------------------------------------------------ placeholders


@pytest.mark.parametrize("name", sorted(PAGES))
def test_placeholders_are_all_known_and_deliberate(name: str) -> None:
    """Unfilled business details are acceptable and visible. Invented ones are not
    acceptable, and an unrecognised token means someone introduced a blank nobody tracked."""
    found = set(PLACEHOLDER_RE.findall(read(PAGES[name])))
    unknown = found - KNOWN_PLACEHOLDERS
    assert not unknown, f"{name} has untracked placeholders: {sorted(unknown)}"


def test_placeholders_are_visually_marked_for_the_operator() -> None:
    """A blank the operator cannot see is a blank that ships.

    Every business detail has now been supplied, so the live pages carry no blanks at
    all -- which is the stronger state, not a regression. The invariant that still has
    force is conditional: IF a page contains a {{TOKEN}}, it must be wrapped in a
    visible marker. The styling stays in the sheet so a future blank is visible the
    moment it is introduced.
    """
    assert ".placeholder" in read(STYLESHEET)
    for name in sorted(PAGES):
        content = read(PAGES[name])
        for token in PLACEHOLDER_RE.findall(content):
            assert f'<span class="placeholder">{token}</span>' in content, (
                f"{name} has an unwrapped placeholder {token} -- it would ship invisibly"
            )


def test_no_unfilled_business_details_remain() -> None:
    """The pages are live and public. An unfilled blank on a published legal page is
    worse than one on a draft: it is a policy that does not say what it must."""
    for name in sorted(PAGES):
        found = PLACEHOLDER_RE.findall(read(PAGES[name]))
        assert not found, f"{name} still has unfilled blanks: {sorted(set(found))}"


def test_policy_pages_do_not_claim_unverified_legal_facts() -> None:
    """Guard against the specific failure mode: plausible-sounding fabrication.
    If any of these become true, state them with the real value and update this test."""
    forbidden = (
        "registered in england",
        "company number",
        "vat number",
        "data protection officer",
        "iso 27001",
        "soc 2",
        "gdpr certified",
        "hipaa",
    )
    for path in (PRIVACY, TERMS):
        text = " ".join(parse(path).text_chunks).lower()
        for claim in forbidden:
            assert claim not in text, f"{path.name} makes an unverified claim: {claim}"

HEDGE_PHRASES = (
    "have not settled",
    "have not fixed",
    "have not decided",
    "have not chosen",
    "we are not stating",
    "we are not naming",
    "not yet settled",
    # Added after the phase-1 code review (CR-04). The banner phrases below were
    # NOT in this tuple, so the very check written to catch a hedge standing
    # beside a filled value missed the largest one on the site: a "Setup in
    # progress" notice naming governing jurisdiction as its own example of what
    # must stay blank, sixteen lines above a section naming Malta outright. A
    # document that disclaims its own contents is worse than one that just
    # states them, and this is a document a platform reviewer reads.
    "setup in progress",
    "highlighted in yellow",
    "not finalised yet",
    "visible blanks",
)


# Claims about how the system works that were true of an earlier design and are
# now false. A privacy policy is read by platform reviewers as a factual
# statement about the system, so a stale one is not a stale comment -- it is an
# untrue claim on a legal page. See CLAUDE.md Deviation 3.
SUPERSEDED_SECURITY_CLAIMS = (
    # D-22 as amended: secrets are a DPAPI-encrypted FILE under ProgramData,
    # not the Windows Credential Manager API, and "not in files" is precisely
    # backwards. The encryption is real; the mechanism described was not.
    "credential store",
    "not in files",
)


def test_no_superseded_security_claims() -> None:
    """A false security claim in a legal document is worse than a vague one.

    The policy said platform tokens live in "the operating system credential
    store, not in files". Deviation 3 moved them to a DPAPI-encrypted file at
    C:\\ProgramData -- so the sentence became specifically, checkably wrong in a
    document written to be checked. Nothing failed, because nothing tied the
    prose to the implementation it describes. This does."""
    for path in (PRIVACY, TERMS):
        text = " ".join(parse(path).text_chunks).lower()
        for claim in SUPERSEDED_SECURITY_CLAIMS:
            assert claim not in text, (
                f"{path.name} describes credential storage as {claim!r}, which "
                f"Deviation 3 superseded -- secrets are an OS-encrypted file "
                f"restricted to administrators, not the Credential Manager API"
            )


def test_no_leftover_hedging_beside_filled_values() -> None:
    """The specific failure this catches actually happened: filling {{GOVERNING_LAW}}
    with 'Malta' left the sentence 'We have not settled this yet' directly after it, so
    the paragraph both named a jurisdiction and disclaimed naming one.

    Hedging copy is correct while a value is genuinely unknown and becomes a
    self-contradiction the moment it is supplied. Since no blanks remain (see
    test_no_unfilled_business_details_remain), no hedge should either."""
    for name in sorted(PAGES):
        content = read(PAGES[name]).lower()
        present = [h for h in HEDGE_PHRASES if h in content]
        assert not present, (
            f"{name} still hedges about a value that is now filled in: {present}"
        )
