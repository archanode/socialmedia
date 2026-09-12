"""
The composed home page and the static asset set it depends on.

ROADMAP criterion 2 is not "the data exists". It is "approve from a phone,
without opening a terminal" -- so five subsystems behind five taps is not it.
This file asserts the one screen: five sections, in 07-UI-SPEC's stated order,
served with nothing fetched from outside this process.

The static-asset assertions here look like housekeeping and are not. A CDN
reference would make the dashboard's rendering depend on the public internet on
a machine whose ONLY remote access is Tailscale, and 07-RESEARCH says plainly
that this project has no fallback transport. An icon that fails to load is a
severity channel gone; a stylesheet that fails to load is the whole page.

Every scan below has a non-vacuity floor before its assertion. Three checks in
this phase passed while examining nothing, and a fourth was found and fixed in
`test_dashboard_performance.py` -- a loop over a mistyped glob is the same
defect wearing different clothes.
"""

from __future__ import annotations

import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from config import settings
from dashboard.app import app
from dashboard.routes import home

DASHBOARD = settings.REPO_ROOT / "dashboard"
STATIC = DASHBOARD / "static"
TEMPLATES = DASHBOARD / "templates"


#: Comment syntaxes, by extension. Used by `code_of` below.
#:
#: `(?s)` IS INLINE, PER PATTERN, and that is not a style choice. The first
#: version passed `flags=re.DOTALL` to every pattern at once, which made `.`
#: match newlines inside the LINE-comment pattern `^\s*//.*$` -- so the first
#: `//` in a file swallowed everything after it. `dashboard.js` stripped down to
#: a single space, and every JavaScript scan below would then have passed over
#: an empty string. Caught by the negative control immediately underneath, which
#: is the entire argument for having one.
_COMMENT_PATTERNS = {
    ".css": [r"(?s)/\*.*?\*/"],
    ".js": [r"(?s)/\*.*?\*/", r"(?m)^[ \t]*//.*$"],
    ".svg": [r"(?s)<!--.*?-->"],
    ".html": [r"(?s)\{#.*?#\}", r"(?s)<!--.*?-->"],
    ".py": [r'(?s)"""(?:.*?)"""', r"(?m)#.*$"],
}


def code_of(path: pathlib.Path) -> str:
    """
    A file's source with its COMMENTS REMOVED, for every scan in this module.

    THIS HELPER IS THE PHASE'S OWN LESSON, GENERALISED. Five scans in this file
    failed on their first run and all five failed the same way: they matched the
    forbidden string inside a comment EXPLAINING that the string is forbidden.
    `outline: none` appears in tokens.css only in the sentence "`outline: none`
    appears nowhere in this file"; `innerHTML` appears in dashboard.js only in
    "`textContent`, never innerHTML". 07-01's autoescape scan had already hit
    the identical bug with `| safe`, and 07-06 fixed it there too.

    The lesson generalises past this file: a check that cannot distinguish CODE
    from PROSE ABOUT CODE will eventually fail on a correct file, and the
    cheapest way to make it green again is to delete the sentence that explains
    the rule -- so the guard survives by eroding exactly the documentation that
    justifies it. Strip the comments instead.

    Deliberately crude (a regex, not a parser). It only has to be right about
    this tree's own files, and a real parser per language would be four
    dependencies to check a handful of strings.
    """
    source = path.read_text(encoding="utf-8", errors="replace")
    for pattern in _COMMENT_PATTERNS.get(path.suffix.lower(), []):
        source = re.sub(pattern, " ", source)
    return source


def test_the_comment_stripper_removes_prose_and_keeps_code():
    """
    Negative control for `code_of`, which every scan below depends on.

    Without it, a stripper that over-matched would silently blank the files and
    every scan in this module would pass over an empty string -- the exact
    failure mode this phase produced three times before anyone read a count.

    IT EARNED ITS KEEP ON ITS FIRST RUN. The original patterns were applied with
    a global `re.DOTALL`, which made `.` match newlines inside the LINE-comment
    pattern; the first `//` in `dashboard.js` then swallowed the rest of the
    file. Every JavaScript assertion below would have run against one space
    character and passed. This test failed instead.
    """
    def strip(text, suffix):
        for pattern in _COMMENT_PATTERNS[suffix]:
            text = re.sub(pattern, " ", text)
        return text

    css = strip("/* outline: none */\na{color:red}", ".css")
    assert "outline" not in css
    assert "color:red" in css

    # A LINE comment must remove its line and NOTHING after it.
    js = strip("// innerHTML\nvar x = 1;\n/* block */\nvar y = 2;", ".js")
    assert "innerHTML" not in js and "block" not in js
    assert "var x = 1;" in js
    assert "var y = 2;" in js

    # A `//` inside a string or a URL path is not a comment, and eating the
    # rest of the line would silently delete real code.
    kept = strip('var u = "a://b"; var z = 3;', ".js")
    assert "var z = 3;" in kept

    # And the real files survive stripping with their code intact.
    for name, must_keep in (
        ("tokens.css", ":focus-visible"),
        ("dashboard.js", "addEventListener"),
        ("icons.svg", "<symbol"),
    ):
        stripped = code_of(STATIC / name)
        assert len(stripped) > 400, (name, len(stripped))
        assert must_keep in stripped, name


@pytest.fixture()
def db(clean_b5_tables):
    return clean_b5_tables


@pytest.fixture()
def client(db, monkeypatch):
    import contextlib

    @contextlib.contextmanager
    def _conn():
        yield db

    monkeypatch.setattr(home, "get_conn", _conn)
    return TestClient(app)


# ---------------------------------------------------------------------------
# The page itself
# ---------------------------------------------------------------------------


SECTION_ORDER = ["approvals", "performance", "graduation", "health", "backups"]


def test_the_home_page_renders_all_five_sections_in_the_specs_order(client):
    """
    07-UI-SPEC fixes this order and it is not a layout preference.

    The Approval Queue is FIRST because it is the one section that blocks the
    pipeline when it has unreviewed content; the other four are diagnostic
    context. A page that buried the queue under four panels of numbers would
    still contain everything and would still be the wrong page.
    """
    html = client.get("/").text

    positions = []
    for section in SECTION_ORDER:
        marker = f'<section id="{section}"'
        index = html.find(marker)
        assert index != -1, f"the {section} section is missing from the home page"
        positions.append(index)

    # NON-VACUITY FLOOR: five distinct sections were actually found before their
    # order is judged. `sorted([]) == []` is true and would prove nothing.
    assert len(positions) == 5
    assert positions == sorted(positions), dict(zip(SECTION_ORDER, positions))


def test_the_queue_is_the_first_section_on_the_page(client):
    """
    Stated separately from the ordering test above because it is a different
    claim: not "the queue precedes the others" but "nothing precedes the queue".
    A section added later at the top would pass the order test and break this.
    """
    html = client.get("/")

    first = re.search(r'<section id="([a-z]+)"', html.text)
    assert first, "no section rendered at all"
    assert first.group(1) == "approvals"


def test_the_health_and_backups_sections_carry_the_portfolio_wide_label_here_too(
    client,
):
    """
    D-66/T-09-09. The label is required on EVERY surface a portfolio-wide
    section renders, not only its standalone page -- an unlabelled whole-system
    number sitting under the composed page's own project selector reads as
    that project's number, which is the leak the selector introduces even
    where the query is correct.
    """
    body = client.get("/").text
    # NON-VACUITY FLOOR: two sections legitimately carry this label; a
    # count-of-one here would mean only one of them actually renders it.
    assert body.count("Portfolio-wide") == 2, body


def test_each_section_still_has_its_own_page(client):
    """
    The composed page did not replace the individual surfaces; it composes them.

    Every section's standalone route renders the SAME partial, so a fix on one
    lands on both -- and the "Show all N" link on the home page's Health panel
    depends on `/health` existing and being uncapped.
    """
    for path in ("/approvals", "/performance", "/graduation", "/health", "/backups"):
        response = client.get(path)
        assert response.status_code == 200, path


def test_one_failing_section_does_not_blank_the_other_four(client, monkeypatch):
    """
    The queue is why the operator opened this page. A Backups reader that raised
    must not take it down.

    This is the opposite of the usual fail-fast instinct and it is right here
    for the same reason `ops.health.health_job` swallows: on an unattended box,
    a page showing four true things and one named error is strictly more useful
    than a 500 that shows nothing and explains nothing.
    """
    def _boom(*args, **kwargs):
        raise RuntimeError("the backups directory is on fire")

    monkeypatch.setattr(home.backups, "backups_context", _boom)

    response = client.get("/")
    html = response.text

    assert response.status_code == 200
    assert "The backups section could not be loaded (RuntimeError)" in html
    assert "Everything else on this page is current." in html
    # The four that did not fail are all still there.
    for section in ("approvals", "performance", "graduation", "health"):
        assert f'<section id="{section}"' in html
    assert "Nothing to review" in html


# ---------------------------------------------------------------------------
# No CDN, no webfont, no third-party request
# ---------------------------------------------------------------------------


def test_no_file_in_the_dashboard_tree_references_an_external_host():
    """
    The locked stack forbids a CDN, and the reason is availability rather than
    taste: this machine is reached only over Tailscale and 07-RESEARCH records
    that the project has NO fallback transport. A font or script CDN is an
    outage with nothing behind it.

    Scans EVERY file in the tree -- templates, static assets, and the vendored
    htmx bundle itself, which is the one file nobody would think to check and
    the only one that arrived from the internet.
    """
    files = [
        p
        for p in DASHBOARD.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    ]
    assert len(files) > 10, f"only {len(files)} files scanned -- the scan is broken"

    #: The ONE external URL in this tree that is not a request.
    #:
    #: `xmlns="http://www.w3.org/2000/svg"` is an XML namespace IDENTIFIER. No
    #: browser fetches it -- it is a string that names the SVG vocabulary, and
    #: the sprite does not render without it. Exempted by exact string rather
    #: than by allowing `w3.org`, so a real link to a w3.org page would still
    #: fail this test.
    namespace = 'xmlns="http://www.w3.org/2000/svg"'

    offenders = []
    for path in files:
        source = code_of(path).lower().replace(namespace, " ")
        for marker in ("http://", "https://", "//cdn.", "googleapis", "unpkg"):
            if marker in source:
                offenders.append(
                    f"{path.relative_to(DASHBOARD).as_posix()}: {marker!r}"
                )
    assert not offenders, (
        "an external host is referenced inside dashboard/: "
        + "; ".join(offenders)
        + ". No CDN, no webfont, no third-party request (locked stack)."
    )


def test_htmx_is_a_vendored_file_and_is_actually_served(client):
    """
    Vendored, present, plausible, and reachable at the path the page names.

    Asserting only that the <script> tag points at /static would pass with no
    file behind it, and the dashboard would silently degrade to full-page form
    posts -- which still work, which is exactly why nobody would notice.
    """
    vendored = STATIC / "htmx.min.js"
    assert vendored.is_file(), "htmx is not vendored"
    source = vendored.read_text(encoding="utf-8")
    assert len(source) > 20_000, f"htmx.min.js is only {len(source)} chars"
    assert "htmx" in source[:200]

    html = client.get("/").text
    assert '/static/htmx.min.js' in html

    served = client.get("/static/htmx.min.js")
    assert served.status_code == 200
    assert len(served.content) == vendored.stat().st_size


def test_the_icon_sprite_is_served_and_holds_every_symbol_the_spec_names(client):
    """
    All seven symbols 07-UI-SPEC lists, present in one file.

    And the three severity glyphs are checked to be DIFFERENT DRAWINGS, not one
    path re-tinted: shape is one of the three redundant channels, and a sprite
    that quietly used the same silhouette for Warning and Critical would still
    pass every "the icon is referenced" assertion while carrying no information
    at all.
    """
    sprite = STATIC / "icons.svg"
    assert sprite.is_file()
    source = sprite.read_text(encoding="utf-8")

    required = [
        "check-circle",
        "alert-triangle",
        "alert-octagon",
        "clock",
        "chevron-down",
        "chevron-up",
        "x",
    ]
    for name in required:
        assert f'id="{name}"' in source, f"the sprite has no {name} symbol"

    symbols = dict(
        re.findall(r'<symbol id="([^"]+)"(.*?)</symbol>', source, flags=re.DOTALL)
    )
    assert len(symbols) == len(required), sorted(symbols)

    tiers = ["check-circle", "alert-triangle", "alert-octagon"]
    drawings = [re.sub(r"\s+", "", symbols[name]) for name in tiers]
    assert len(set(drawings)) == 3, (
        "two severity glyphs are the same drawing -- shape is a severity "
        "channel, and re-tinting one path carries no information"
    )

    assert client.get("/static/icons.svg").status_code == 200


def test_every_icon_reference_on_the_page_names_a_symbol_that_exists(client):
    """
    A `<use>` pointing at a missing id renders NOTHING, silently.

    That is the failure mode worth a test: no console error the operator sees,
    no layout shift, just an absent glyph -- one of three severity channels gone
    with nothing to indicate it.
    """
    sprite = (STATIC / "icons.svg").read_text(encoding="utf-8")
    available = set(re.findall(r'<symbol id="([^"]+)"', sprite))
    assert available, "no symbols in the sprite"

    referenced = set()
    for path in ("/", "/health", "/backups", "/performance"):
        referenced |= set(
            re.findall(r'href="/static/icons\.svg#([^"]+)"', client.get(path).text)
        )
    assert referenced, "no icon is referenced anywhere -- this scan is vacuous"

    missing = referenced - available
    assert not missing, f"referenced but not in the sprite: {sorted(missing)}"


# ---------------------------------------------------------------------------
# Accessibility: the checker's open recommendation, closed
# ---------------------------------------------------------------------------


_TAG = re.compile(r"<(button|summary|a)\b([^>]*)>(.*?)</\1>", re.DOTALL | re.IGNORECASE)


def _controls_without_an_accessible_name(html: str) -> list[str]:
    """
    Every button / summary / link whose visible content is only a glyph and
    which carries no accessible name.

    "Visible content" means the text left after tags are stripped. An
    icon-only control is precisely one where that is empty, and it is invisible
    to a screen reader without `aria-label`, `aria-labelledby` or
    visually-hidden text -- announced as "button", with no indication of what it
    does.
    """
    offenders = []
    for match in _TAG.finditer(html):
        attributes, inner = match.group(2), match.group(3)
        text = re.sub(r"<[^>]+>", " ", inner)
        if text.strip():
            continue
        if any(
            token in attributes
            for token in ("aria-label=", "aria-labelledby=", "title=")
        ):
            continue
        offenders.append(match.group(0)[:120])
    return offenders


def test_every_icon_only_control_carries_an_accessible_name(client, db):
    """
    07-UI-SPEC's ONE open checker recommendation, closed here.

    "Not optional on a console operated at speed on a phone" -- an unlabelled
    `x` or chevron is announced as "button" and nothing else, and the operator
    using VoiceOver has no way to learn what it does short of pressing it. On a
    page whose buttons publish to live brand accounts, pressing to find out is
    not an acceptable discovery mechanism.
    """
    # Seed enough that the icon-bearing branches actually render, then assert.
    _seed_health_finding(db)

    for path in ("/", "/health", "/backups"):
        html = client.get(path).text
        # NON-VACUITY FLOOR: the page must contain controls at all, or a scan
        # that found no offenders found nothing whatsoever.
        assert _TAG.search(html), f"{path} rendered no button/summary/link"
        offenders = _controls_without_an_accessible_name(html)
        assert not offenders, f"{path}: icon-only controls with no name: {offenders}"


def test_the_accessible_name_scan_would_catch_an_unlabelled_control():
    """
    Negative control. Without it the scan above is a filter that may simply
    never match, which is indistinguishable from a page with no problems.
    """
    bad = '<button type="submit"><svg><use href="#x"></use></svg></button>'
    good = '<button type="submit" aria-label="Dismiss"><svg></svg></button>'
    also_good = "<button type='submit'>Approve</button>"

    assert _controls_without_an_accessible_name(bad)
    assert not _controls_without_an_accessible_name(good)
    assert not _controls_without_an_accessible_name(also_good)


def _seed_health_finding(conn):
    import json

    conn.execute(
        "INSERT INTO events (category, detail) VALUES (%s, %s)",
        (
            "health.finding",
            json.dumps(
                {
                    "kind": "pipeline.stalled",
                    "subject": "1",
                    "severity": "critical",
                    "title": "A finding with a chevron",
                    "body": "Detail behind a disclosure.",
                    "detail": {},
                }
            ),
        ),
    )
    conn.execute(
        "INSERT INTO events (category, detail) VALUES (%s, %s)",
        ("health.checked", json.dumps({"last_event_id": 0, "findings": 1})),
    )


# ---------------------------------------------------------------------------
# The token sheet, against 07-UI-SPEC's own tables
# ---------------------------------------------------------------------------


def _tokens() -> str:
    return code_of(STATIC / "tokens.css")


def _declared_font_sizes(css: str) -> set[int]:
    """
    Every font size the sheet can produce: literal `font-size: Npx` AND the
    `--text-*` custom properties those declarations resolve through.

    Both halves are needed and the first draft had only the first. After this
    sheet moved to tokens, EVERY `font-size` reads `var(--text-label)` and the
    literal-only scan found zero declarations -- it would have passed a sheet
    full of 11px had the non-vacuity floor not caught it first. That floor is
    the only reason this comment exists rather than a silently green test.
    """
    literal = {int(v) for v in re.findall(r"font-size:\s*(\d+)px", css)}
    tokens = {int(v) for v in re.findall(r"--text-[a-z]+:\s*(\d+)px", css)}
    return literal | tokens


def test_the_type_scale_has_no_size_below_fourteen_pixels():
    """
    07-UI-SPEC: "No 12px anywhere -- the phone-in-poor-light constraint rules it
    out even for fine print; the smallest text on the page is Label at 14px."

    07-01 and 07-02 both shipped 13px for the Label role, which is off the scale
    in the direction the constraint forbids. Caught here rather than by reading.
    """
    sizes = _declared_font_sizes(_tokens())
    assert sizes, "no font sizes found at all -- this scan is vacuous"
    assert min(sizes) >= 14, sorted(sizes)


def test_the_type_scale_uses_only_the_four_declared_sizes():
    """Exactly four sizes, exactly two weights -- the spec's own words."""
    css = _tokens()

    sizes = _declared_font_sizes(css)
    assert sizes == {14, 16, 20, 28}, sorted(sizes)

    weights = {int(v) for v in re.findall(r"font-weight:\s*(\d+)", css)}
    weights |= {int(v) for v in re.findall(r"--weight-[a-z]+:\s*(\d+)", css)}
    assert weights, "no font weights found at all -- this scan is vacuous"
    assert weights == {400, 600}, sorted(weights)


def test_every_colour_in_the_sheet_is_one_the_spec_names():
    """
    A fifth colour is how a semantic palette stops meaning anything.

    07-UI-SPEC reserves Critical-red to two uses and the accent to five; a new
    hex added for "just this one badge" is the first step in both of those
    reservations quietly ending.
    """
    declared = {
        "#ffffff",
        "#f4f5f7",
        "#1f2937",
        "#4a515c",
        "#1f4ed8",
        "#b91c1c",
        "#fff1f1",
        "#92400e",
        "#fff6dd",
        "#15803d",
        "#eafaf0",
        # Border grey. NOT in the spec's Color table -- it is a hairline, not a
        # role, and 07-01 introduced it. Named here so it is an acknowledged
        # addition rather than an unnoticed twelfth colour.
        "#dfe3e8",
        # Dark-mode surface-2 FALLBACK (`var(--surface-2, #11131a)`), added by
        # the Posts page (3fdd70b) and never declared here -- a pre-existing red
        # this session catches up to. It is a literal fallback for an already-
        # named token, not a new palette role, so it is acknowledged, not a leak.
        "#11131a",
    }
    found = {m.lower() for m in re.findall(r"#[0-9a-fA-F]{6}", _tokens())}
    assert found, "no colours found -- this scan is vacuous"
    assert found <= declared, sorted(found - declared)


def test_the_focus_ring_is_present_and_never_removed():
    """
    07-UI-SPEC: never `outline: none` without an equally visible replacement.

    This operator uses a phone at speed and a keyboard at a desk in the same
    week, and losing focus on either is a genuine usability failure here.
    """
    css = _tokens()
    assert ":focus-visible" in css
    assert "outline: 2px solid var(--accent)" in css
    assert "outline-offset: 2px" in css
    assert "outline: none" not in css
    assert "outline:none" not in css


def test_the_forty_four_pixel_touch_target_is_declared_once_and_applied():
    """
    The universal rule, and the reason it is a token rather than a number
    repeated per component: 07-UI-SPEC says the rule is universal with NO
    exception and that its own list of controls "documents examples found during
    this pass, not the boundary of the rule". A control added later has to
    inherit it, which only works if there is one thing to inherit.
    """
    css = _tokens()
    assert "--touch-target: 44px" in css

    uses = css.count("var(--touch-target)")
    assert uses >= 3, f"the touch-target token is used only {uses} time(s)"

    # And no control declares a smaller floor of its own.
    heights = [int(v) for v in re.findall(r"min-height:\s*(\d+)px", css)]
    assert all(h >= 44 for h in heights), heights


def test_the_two_health_empty_states_have_different_backgrounds():
    """
    The distinction that matters most in this phase, asserted in the stylesheet
    as well as in the markup.

    A refactor that merged these two rules would leave the copy intact and the
    COLOUR identical -- and an operator scanning at speed reads the colour
    first. Success-green for a check that ran and found nothing; Warning-amber
    for a check that never ran.
    """
    css = _tokens()
    assert ".empty-state-success" in css
    assert ".empty-state-warning" in css
    success = css.split(".empty-state-success")[1].split("}")[0]
    warning = css.split(".empty-state-warning")[1].split("}")[0]
    assert "var(--success-bg)" in success
    assert "var(--warning-bg)" in warning
    assert success != warning


def test_no_template_references_a_stylesheet_or_script_it_does_not_ship():
    """
    A <link> or <script> pointing at a missing file fails silently in exactly
    the way the CDN ban exists to prevent -- an unstyled page, no error anyone
    reads.
    """
    referenced = set()
    for template in sorted(TEMPLATES.rglob("*.html")):
        source = template.read_text(encoding="utf-8")
        referenced |= set(re.findall(r'(?:href|src)="/static/([^"#?]+)', source))
    assert referenced, "no static assets referenced -- this scan is vacuous"

    for name in sorted(referenced):
        assert (STATIC / name).is_file(), f"/static/{name} is referenced but absent"


def test_every_shipped_static_file_is_actually_referenced():
    """
    The mirror of the test above. An orphaned asset is dead weight the operator
    downloads on a metered phone connection, and a sprite nobody references is a
    sprite nobody notices has gone stale.
    """
    referenced = set()
    for template in sorted(TEMPLATES.rglob("*.html")):
        source = template.read_text(encoding="utf-8")
        referenced |= set(re.findall(r'(?:href|src)="/static/([^"#?]+)', source))

    shipped = {
        p.relative_to(STATIC).as_posix()
        for p in STATIC.rglob("*")
        if p.is_file()
    }
    assert shipped, "no static files at all"
    assert not (shipped - referenced), sorted(shipped - referenced)


def test_the_client_script_never_writes_a_server_message_as_markup():
    """
    `textContent`, never `innerHTML` -- the JavaScript-side sibling of the
    `| safe` ban.

    The banner renders a message this project chose, today. The moment it
    renders anything a route returned, `innerHTML` would be the same XSS the
    autoescaping in every template exists to prevent, one layer down and with no
    Jinja to catch it.
    """
    script = code_of(STATIC / "dashboard.js")
    assert "textContent" in script
    assert "innerHTML" not in script
    assert "document.write" not in script


def test_the_stale_token_403_gets_its_own_message(client):
    """
    The inherited defect from 07-01, closed.

    The CSRF token is per-PROCESS and never rotates -- correct under D-57, since
    a restart invalidating a page left open fails in the safe direction. But
    this is a page an operator leaves open on a phone for days, and after a
    service restart their next tap 403s with no swap and no explanation: a
    button that used to work, silently doing nothing. Reading as a broken
    dashboard rather than as a stale tab is the actual harm, and naming the
    reload is the whole fix.
    """
    script = code_of(STATIC / "dashboard.js")

    assert "htmx:responseError" in script
    assert "403" in script
    assert "Reload the page" in script
    # The generic message is still there for everything else -- 07-UI-SPEC's one
    # acceptable generic message, for the case where nothing specific came back.
    assert "The page state may be out of date" in script

    html = client.get("/").text
    assert 'id="page-banner"' in html
    assert "/static/dashboard.js" in html
