"""
The first-party per-post redirector (D-70): `/g/<uuid>` -> the right app store.

Operator, 2026-09-11: "every post in whatever channel should always include a
tracked link ... please don't use a regular link but use a link shortener or
wrap it in text ... for the link wrapped text use Play Now."

WHY A REDIRECTOR RATHER THAN A SINGULAR SHORT LINK
----------------------------------------------------
Singular's Dynamic Short Links were the obvious answer and were rejected against
their own documentation on 2026-09-11: "once created, short links remain active
for 30 days". A social post is evergreen, so every post older than a month would
carry a dead call to action. The same endpoint documents `pcn`,
`referring_user_id` and `_p` and does NOT document `pcrid`, the parameter the
whole per-post design rests on.

Underneath that: the Singular bio link attributes nothing organic. Measured
2026-09-10 -- 3 tracker clicks in a 90-day window, zero attributed installs from
our link in 180 days. Appending a per-post parameter to it decorates a dead
sensor and Stage 6 would read an honest zero for every post forever.

WHAT THESE TESTS GUARD
------------------------
* THE OPEN REDIRECT. Nothing in the request may influence WHERE we send
  somebody. This domain also serves our OAuth callback, so an open redirect here
  is a phishing primitive pointed at our own users.
* THE JAVASCRIPT IS SCANNED AS TEXT, because there is no Node runtime in this
  suite. That is a weaker check than executing it and is stated as such: it
  proves the destination table is closed and that no request field reaches a
  redirect, not that the function is bug-free.
* CLICKS ARE NOT INSTALLS. The schema and its comment must keep saying so.
"""

from __future__ import annotations

import json
import pathlib
import re

import pytest

from config import settings
from generation.attribution import (
    attribution_for_post,
    build_attribution_url,
    load_attribution_config,
)

REDIRECTOR = settings.REPO_ROOT / "site" / "api" / "g.js"
VERCEL_JSON = settings.REPO_ROOT / "site" / "vercel.json"
MIGRATION = settings.REPO_ROOT / "db" / "migrations" / "020_link_clicks.sql"

ASSET = "ginrummysuper"
UUID = "83573c0a-1fc5-4b03-9db1-72f400583920"


def source() -> str:
    return REDIRECTOR.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. The link the captions actually carry
# ---------------------------------------------------------------------------


def test_the_post_uuid_is_a_path_segment_not_a_query_parameter():
    """
    A Vercel rewrite routes on the PATH. `?pcrid=<uuid>` against a static site
    reaches no function at all, so the shape is the mechanism rather than a
    formatting choice.
    """
    url = build_attribution_url("https://example.test/g/", UUID)
    assert url == f"https://example.test/g/{UUID}"
    assert "?" not in url


def test_the_singular_query_shape_still_works_for_a_base_without_a_slash():
    """
    The other shape is not deleted. `base_url` can be pointed back at a Singular
    link in one line, and the `pcrid` reasoning cited in `attribution.py` is
    still live code rather than history.
    """
    url = build_attribution_url("https://gin.sng.link/D2ghj/1517/2ixb", UUID, param="pcrid")
    assert f"pcrid={UUID}" in url


def test_every_channel_gets_the_link_in_its_caption():
    """
    D-70 reversed D-51 for Instagram: both channels carry the link in-caption.

    THE URL SHAPE IS NOT ASSERTED HERE ANY MORE, and that is the point of this
    note. This test used to end `assert url.endswith(f"/g/{UUID}")`, pinning
    D-70's first-party redirector -- and on 2026-09-13 the operator REVERTED the
    base to the per-post Singular link, knowingly accepting a 30-day short-link
    expiry and the loss of first-party `link_clicks` in exchange for Singular
    attribution. The asset record says so at length. So the test failed while
    describing a decision that had been superseded three days after it was
    written, and it would fail again on the next base_url the operator picks.

    Which SHAPE a link takes is the asset record's call, and
    `build_attribution_url` is where that choice is executed -- tested directly
    by the two cases above, on both the path and the query form. What belongs
    here is the per-channel CAPTION policy and the fact that the link carries
    this post's identity, both of which hold whatever base the operator chooses.
    """
    for platform in ("instagram", "facebook"):
        url, in_caption = attribution_for_post(ASSET, UUID, platform=platform)
        assert in_caption is True, platform
        # The post's own identity is in the link, so Stage 6 can read a click
        # back to a post -- the property every base_url has to preserve.
        assert UUID in url, platform
        # ...and it is the link the record's own configuration produces, not a
        # second opinion assembled here.
        config = load_attribution_config(ASSET)
        assert url == build_attribution_url(
            config.base_url, UUID, param=config.per_post_param
        ), platform


# ---------------------------------------------------------------------------
# 2. The open-redirect rule -- the only security property that matters here
# ---------------------------------------------------------------------------


def test_the_destinations_are_a_closed_table_of_literal_urls():
    """
    Every destination is an https literal in the file. A destination assembled
    from anything else is where an open redirect comes from.
    """
    text = source()
    destinations = re.findall(r'"(https://[^"]+)"', text)
    assert destinations, "no destination literals found; did the file move?"
    for url in destinations:
        assert url.startswith("https://play.google.com/") or url.startswith(
            "https://apps.apple.com/"
        ), f"unexpected redirect destination: {url}"


@pytest.mark.parametrize(
    "field",
    ["request.query.url", "request.query.to", "query.redirect", "headers.location"],
)
def test_no_request_field_is_used_as_a_destination(field):
    assert field not in source()


def test_the_redirect_target_comes_from_the_table_and_nothing_else():
    """
    Asserted on the redirect CALL itself: it must hand over a variable that was
    chosen from `STORE`/`FALLBACK`, never a request value.
    """
    text = source()
    calls = re.findall(r"response\.redirect\(\s*30[12]\s*,\s*([A-Za-z_][\w.]*)", text)
    assert calls, "no response.redirect(...) call found"
    for name in calls:
        assert name == "target", f"redirect target is {name!r}, not the chosen one"
    assert "const target =" in text or "let target =" in text
    assert "STORE[" in text and "FALLBACK" in text


def test_the_uuid_is_validated_before_anything_is_recorded():
    """
    A stranger can put any path segment in front of `/g/`. It must not become a
    row, and it must not stop them reaching the app either.
    """
    text = source()
    assert "UUID_RE" in text
    assert "[0-9a-f]{8}-" in text
    assert "UUID_RE.test(uuid)" in text


def test_a_302_not_a_301():
    """
    A permanent redirect is cached by the browser and by every intermediary, so
    the SECOND click from the same person would never reach the function and
    would never be counted. The whole point is counting.
    """
    text = source()
    assert "redirect(302" in text
    assert "redirect(301" not in text
    assert "no-store" in text


# ---------------------------------------------------------------------------
# 3. Wiring and honesty
# ---------------------------------------------------------------------------


def test_the_rewrite_points_g_at_the_function():
    config = json.loads(VERCEL_JSON.read_text(encoding="utf-8"))
    rewrites = config.get("rewrites") or []
    assert {"source": "/g/:uuid", "destination": "/api/g?uuid=:uuid"} in rewrites


def test_logging_failure_never_blocks_the_human():
    """
    Every failure path still redirects. Analytics must not stand between a click
    and the thing it was for -- and an unconfigured environment is NAMED in the
    log rather than producing a silent absence of rows, which would read as
    "nobody clicked".
    """
    text = source()
    assert "console.warn" in text
    # The insert is awaited: a serverless function can be frozen the instant it
    # responds, so an unawaited write is a click recorded only sometimes.
    assert "await recordClick(" in text
    assert "try {" in text and "catch" in text


def test_the_schema_says_a_click_is_not_an_install():
    """
    The one sentence that must survive every later edit of this table.

    Clicks are not installs; the relationship is an REQ-011 hypothesis the
    system has to TEST, never one it inherits. This is the table somebody will
    be tempted to report as installs.
    """
    sql = MIGRATION.read_text(encoding="utf-8").casefold()
    assert "not an install" in sql
    assert "req-011" in sql


def test_no_identifying_data_is_collected():
    """
    Coarse family only -- no IP, no full user agent, no cookie, no device id.
    Collecting less is the difference between a counter and a tracker.
    """
    # DDL ONLY: `--` comment lines are stripped first.
    #
    # The third time in one day that a scan matched a file's own prose. This
    # migration EXPLAINS that iOS without IDFA cannot be attributed, in order to
    # say the table does not collect it -- and a raw substring match read that
    # sentence as the violation. A file has to be able to name what it refuses
    # to store, or the only way to keep the test green is to stop explaining.
    ddl = "\n".join(
        line.split("--", 1)[0]
        for line in MIGRATION.read_text(encoding="utf-8").splitlines()
    ).casefold()
    assert "create table" in ddl, "the stripper ate the DDL"
    for column in ("ip_address", "device_id", "idfa", "advertising_id", "cookie"):
        assert column not in ddl, f"{column} has no business in a click counter"
