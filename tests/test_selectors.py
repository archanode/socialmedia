"""
REQ-017's first half: deterministic extraction, and a failure taxonomy that is
SCHEMA-DEFINED rather than heuristic.

The distinction this file exists to hold
-----------------------------------------
Criterion 2 of Phase 4 requires that "a malformed-but-non-empty response also
triggers heal rather than being ingested". That sentence is only checkable if
"malformed" has a definition a machine can apply. Here it has exactly one: the
extracted records failed `CompetitorPostExtract`. Not "looks about right", not a
heuristic on field counts -- the same Pydantic model that guards the database
write is the model that decides, so the two can never disagree.

Three malformed reasons, all non-empty, all routing to heal:

    schema_violation   records were produced and at least one failed the schema
    unshapeable        the selector matched non-empty content the template's
                       accessor could not read records out of at all
    in_band_refusal    the content is a platform refusal carried inside a 200

The third is the one a status-code check misses, and 04-01 MEASURED it on
TikTok: `{"code":40101,"msg":"no permission"}` with an HTTP 200. A scraper that
treats that as "no posts this week" ingests an empty week forever and the
operator reads the digest as fact.
"""

from __future__ import annotations

import datetime as dt
import pathlib

import pytest
from pydantic import ValidationError

from research import selectors
from research.selectors import (
    CompetitorPostExtract,
    MalformedReason,
    OutcomeKind,
    SelectorNotStored,
    extract,
    load_selector,
    normalize_count,
    persist_selector,
    seed_default_selectors,
)

PAGES = pathlib.Path(__file__).resolve().parent / "fixtures" / "research" / "pages"

TIKTOK = "tiktok-profile"
INSTAGRAM = "instagram-post"


def page(name: str) -> str:
    return (PAGES / name).read_text(encoding="utf-8")


def seeded(template_id: str) -> tuple[str, str]:
    """The selector the store ships with, so tests never hardcode a copy of it."""
    default = selectors.DEFAULT_SELECTORS[template_id]
    return default.selector, default.selector_kind


# ---------------------------------------------------------------------------
# The happy path
# ---------------------------------------------------------------------------


def test_the_seeded_tiktok_selector_extracts_rows_that_validate():
    selector, kind = seeded(TIKTOK)
    outcome = extract(
        page("tiktok_profile_ok.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[TIKTOK],
    )

    assert outcome.kind is OutcomeKind.OK
    assert outcome.needs_heal is False
    assert len(outcome.rows) == 3

    first = outcome.rows[0]
    assert isinstance(first, CompetitorPostExtract)
    assert first.views == 48211
    assert first.caption.startswith("three lighting setups")
    assert first.url == (
        "https://www.tiktok.com/@brightfoldstudio/video/7412000000000000101"
    )
    # posted_at_iso is not merely a string that was present -- it parses.
    assert dt.datetime.fromisoformat(first.posted_at_iso).year == 2026


def test_the_seeded_instagram_selector_extracts_a_row_through_its_normalizer():
    selector, kind = seeded(INSTAGRAM)
    outcome = extract(
        page("instagram_post_ok.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[INSTAGRAM],
    )

    assert outcome.kind is OutcomeKind.OK
    assert len(outcome.rows) == 1
    # "1.2M" in the page; the template's normalizer is what makes it an int.
    assert outcome.rows[0].views == 1_200_000
    assert outcome.rows[0].url.endswith("/p/Cx7bR2LqAAA/")


# ---------------------------------------------------------------------------
# empty: distinguishable from success AND from an exception
# ---------------------------------------------------------------------------


def test_a_selector_matching_zero_nodes_is_empty_not_an_exception():
    selector, kind = seeded(TIKTOK)
    outcome = extract(
        page("tiktok_profile_selector_drift.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[TIKTOK],
    )

    assert outcome.kind is OutcomeKind.EMPTY
    assert outcome.reason == "no_nodes"
    assert outcome.matched_nodes == 0
    assert outcome.rows == ()
    assert outcome.needs_heal is True


def test_a_container_that_matched_but_holds_no_items_is_empty_with_its_own_reason():
    """
    A matched container carrying an empty item list is EMPTY, and it is a
    different empty from "the selector matched nothing". Both route to heal;
    the operator reading the event needs to know which happened, because one is
    a selector problem and the other may be an account that posted nothing.
    """
    selector, kind = seeded(TIKTOK)
    outcome = extract(
        page("tiktok_profile_no_posts.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[TIKTOK],
    )

    assert outcome.kind is OutcomeKind.EMPTY
    assert outcome.reason == "no_records"
    assert outcome.matched_nodes == 1


# ---------------------------------------------------------------------------
# malformed: non-empty, schema-defined, and carrying what heal needs
# ---------------------------------------------------------------------------


def test_non_empty_records_that_fail_the_schema_are_malformed_not_empty():
    """Criterion 2's literal case. Nothing raised; nothing was empty; the
    schema is the only thing that noticed."""
    selector, kind = seeded(TIKTOK)
    outcome = extract(
        page("tiktok_profile_malformed.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[TIKTOK],
    )

    assert outcome.kind is OutcomeKind.MALFORMED
    assert outcome.reason == MalformedReason.SCHEMA_VIOLATION
    assert outcome.rows == ()

    # The raw output travels with the outcome, because it is what the heal
    # prompt has to describe. A malformed outcome that discarded the evidence
    # would force the heal call to re-fetch the page.
    assert outcome.raw, "the malformed raw output must survive for the heal prompt"
    assert outcome.raw[0]["views"] == "1.2M"

    # And the validation error, in the schema's own words.
    assert outcome.error
    assert "views" in outcome.error


def test_a_selector_that_drifted_onto_the_breadcrumb_block_is_malformed():
    """
    The wrong-nodes case, with the realistic drift target: TikTok profile pages
    carry a `ld+json` BreadcrumbList alongside the rehydration container. A
    selector that widened onto it matches real nodes holding a real list of real
    dicts -- and the template's field map reads None out of every one of them.

    This is what "plausible garbage" looks like in practice, and the schema is
    what makes it a failure instead of three rows of nulls.
    """
    outcome = extract(
        page("tiktok_profile_ok.html"),
        'script[type="application/ld+json"]',
        "css",
        template=selectors.TEMPLATES[TIKTOK],
    )

    assert outcome.kind is OutcomeKind.MALFORMED
    assert outcome.reason == MalformedReason.SCHEMA_VIOLATION
    assert outcome.matched_nodes == 1
    assert outcome.raw


def test_a_selector_matching_non_json_text_is_malformed_unshapeable():
    """A selector landing on nav-menu anchors. Non-empty, and the accessor
    cannot make records of it -- which is malformed, never empty."""
    outcome = extract(
        page("tiktok_profile_ok.html"),
        "nav a",
        "css",
        template=selectors.TEMPLATES[TIKTOK],
    )

    assert outcome.kind is OutcomeKind.MALFORMED
    assert outcome.reason == MalformedReason.UNSHAPEABLE
    assert outcome.matched_nodes == 3
    assert any("Home" in str(item) for item in outcome.raw)


def test_an_http_200_carrying_a_refusal_body_is_malformed_and_never_empty():
    """
    04-01 measured this envelope on TikTok: HTTP 200, body
    {"code":40101,"msg":"no permission"}. The status line is not the signal.

    It must not read as "empty" -- an empty result is a quiet day and this is a
    broken contract. It routes to heal like every other malformed outcome, and
    heal is expected to FAIL on it, which is how a permanently-refusing target
    becomes a page instead of an empty week.
    """
    selector, kind = seeded(TIKTOK)
    outcome = extract(
        page("tiktok_profile_inband_refusal.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[TIKTOK],
    )

    assert outcome.kind is OutcomeKind.MALFORMED
    assert outcome.reason == MalformedReason.IN_BAND_REFUSAL
    assert outcome.needs_heal is True
    assert "40101" in (outcome.error or "")


@pytest.mark.parametrize(
    "payload, expected",
    [
        ({"code": 40101, "msg": "no permission"}, True),
        ({"code": 0, "msg": "ok", "data": {}}, False),
        ({"status": "fail", "message": "Please wait a few minutes"}, True),
        ({"errors": [{"message": "rate limited"}]}, True),
        ({"data": {"xdt_shortcode_media": {}}}, False),
        ({"errors": []}, False),
    ],
)
def test_the_in_band_refusal_detector_at_its_edges(payload, expected):
    """`code: 0` is success, and an EMPTY errors list is not an error. Both are
    the edges where a naive `if "code" in payload` check inverts the meaning."""
    assert (selectors.in_band_refusal(payload) is not None) is expected


# ---------------------------------------------------------------------------
# The schema itself, at its edges
# ---------------------------------------------------------------------------


def test_the_schema_is_strict_so_a_display_string_cannot_coerce_into_a_count():
    """
    Without strict mode Pydantic coerces "1200000" to 1200000, and the entire
    malformed taxonomy collapses -- a drifted selector's string output would
    validate and be ingested.
    """
    base = {
        "url": "https://www.tiktok.com/@a/video/1",
        "views": 5,
        "caption": "ok",
        "posted_at_iso": "2026-09-04T00:00:00+00:00",
    }
    assert CompetitorPostExtract.model_validate(base).views == 5

    with pytest.raises(ValidationError):
        CompetitorPostExtract.model_validate({**base, "views": "1200000"})


@pytest.mark.parametrize(
    "field, value",
    [
        ("views", 0),
        ("views", -3),
        ("views", None),
        ("caption", ""),
        ("posted_at_iso", "not-a-date"),
        ("posted_at_iso", ""),
        ("url", ""),
    ],
)
def test_the_schema_rejects_each_way_a_drifted_selector_fails(field, value):
    base = {
        "url": "https://www.tiktok.com/@a/video/1",
        "views": 5,
        "caption": "ok",
        "posted_at_iso": "2026-09-04T00:00:00+00:00",
    }
    with pytest.raises(ValidationError):
        CompetitorPostExtract.model_validate({**base, field: value})


def test_an_unexpected_extra_field_is_rejected():
    """extra='forbid'. A page whose shape grew a field is a shape change, and a
    shape change is exactly the thing heal exists to notice."""
    with pytest.raises(ValidationError):
        CompetitorPostExtract.model_validate(
            {
                "url": "https://www.tiktok.com/@a/video/1",
                "views": 5,
                "caption": "ok",
                "posted_at_iso": "2026-09-04T00:00:00+00:00",
                "playCount_v2": 5,
            }
        )


# ---------------------------------------------------------------------------
# The count normalizer, at its edges -- specify edge behaviour, not the match
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1.2M", 1_200_000),
        ("48.2K", 48_200),
        ("2B", 2_000_000_000),
        ("999", 999),
        ("1,234", 1_234),
        ("1 234", 1_234),
        (" 12k ", 12_000),
        (7, 7),
    ],
)
def test_normalize_count_parses_the_display_formats_it_claims_to(raw, expected):
    assert normalize_count(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["—", "", "abc", "1.2X", "M", "-5", "1.2.3M", None, "1e6", []],
)
def test_normalize_count_passes_through_anything_it_cannot_parse(raw):
    """
    It never invents a number. An unparseable value comes back UNCHANGED so the
    schema rejects the record -- rather than becoming a 0 that reads as a
    measurement and lands in a median denominator.
    """
    assert normalize_count(raw) is raw


def test_the_tiktok_template_has_no_normalizer_so_a_display_string_is_malformed():
    """
    The normalizer is per template and TikTok's rehydration container carries
    integers. Giving every template a normalizer "just in case" would launder a
    genuine shape change into a plausible number.
    """
    assert selectors.TEMPLATES[TIKTOK].count_normalizer is None
    assert selectors.TEMPLATES[INSTAGRAM].count_normalizer is not None


def test_the_instagram_normalizer_refuses_the_hidden_count_page():
    selector, kind = seeded(INSTAGRAM)
    outcome = extract(
        page("instagram_post_malformed.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[INSTAGRAM],
    )
    assert outcome.kind is OutcomeKind.MALFORMED
    assert outcome.reason == MalformedReason.SCHEMA_VIOLATION
    assert outcome.raw[0]["views"] == "—"


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------


def test_load_selector_refuses_rather_than_returning_a_default(clean_b5_tables):
    """
    A wiped store is not "use the built-in selector". `seed_default_selectors`
    is an explicit, idempotent call; a silent fallback inside `load_selector`
    would mean a heal that persisted a working selector could be silently
    reverted by anything that cleared the row.
    """
    with pytest.raises(SelectorNotStored):
        load_selector(clean_b5_tables, TIKTOK)


def test_seeding_is_idempotent_and_never_clobbers_a_heal(clean_b5_tables):
    conn = clean_b5_tables
    seed_default_selectors(conn)
    seed_default_selectors(conn)

    stored = load_selector(conn, TIKTOK)
    assert stored.selector == selectors.DEFAULT_SELECTORS[TIKTOK].selector
    assert stored.heal_count == 0
    assert stored.last_healed_at is None

    persist_selector(
        conn,
        TIKTOK,
        selector="script#__UNIVERSAL_DATA_V2__",
        selector_kind="css",
        schema_name="CompetitorPostExtract",
        healed=True,
    )
    # A re-seed after a heal must not put the stale selector back. In production
    # `seed_default_selectors` runs at the start of every ingest run.
    seed_default_selectors(conn)
    assert load_selector(conn, TIKTOK).selector == "script#__UNIVERSAL_DATA_V2__"


def test_persist_bumps_heal_metadata_only_when_it_was_a_heal(clean_b5_tables):
    conn = clean_b5_tables
    seed_default_selectors(conn)

    persist_selector(
        conn,
        TIKTOK,
        selector="script#a",
        selector_kind="css",
        schema_name="CompetitorPostExtract",
        healed=False,
    )
    after_plain = load_selector(conn, TIKTOK)
    assert after_plain.selector == "script#a"
    assert after_plain.heal_count == 0
    assert after_plain.last_healed_at is None

    persist_selector(
        conn,
        TIKTOK,
        selector="script#b",
        selector_kind="css",
        schema_name="CompetitorPostExtract",
        healed=True,
    )
    after_heal = load_selector(conn, TIKTOK)
    assert after_heal.selector == "script#b"
    assert after_heal.heal_count == 1
    assert after_heal.last_healed_at is not None

    persist_selector(
        conn,
        TIKTOK,
        selector="script#c",
        selector_kind="css",
        schema_name="CompetitorPostExtract",
        healed=True,
    )
    assert load_selector(conn, TIKTOK).heal_count == 2


def test_the_store_refuses_a_selector_kind_it_cannot_run(clean_b5_tables):
    """T-04-17's neighbour: the CHECK constraint is what stops a third 'kind'
    from being persisted by a future caller and then silently never executed."""
    import psycopg

    conn = clean_b5_tables
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO selector_store "
            "(template_id, selector, selector_kind, schema_name) "
            "VALUES (%s, %s, %s, %s)",
            ("x", "div", "regex", "CompetitorPostExtract"),
        )


def test_every_seeded_default_actually_works_against_its_fixture_page():
    """
    The seed is not decoration. If a default selector does not extract from the
    fixture that documents its page shape, the store ships broken and the first
    real run pays a heal for a defect that was checkable here.
    """
    for template_id, default in selectors.DEFAULT_SELECTORS.items():
        template = selectors.TEMPLATES[template_id]
        outcome = extract(
            page(template.happy_fixture),
            default.selector,
            default.selector_kind,
            template=template,
        )
        assert outcome.kind is OutcomeKind.OK, (
            f"seeded selector for {template_id} does not work: "
            f"{outcome.kind} {outcome.reason} {outcome.error}"
        )
        assert default.schema_name == template.schema.__name__


# ---------------------------------------------------------------------------
# The boundary 04-03 built and this plan must not erode
# ---------------------------------------------------------------------------


def test_selectors_module_holds_no_database_or_browser_import_at_file_scope():
    """
    `research/selectors.py` is imported by the WORKER only for its schemas in
    principle -- but the worker holds no DB connection, so this module must not
    drag psycopg or a browser driver in at import time. The DB helpers take a
    connection as an argument and import nothing at module scope.
    """
    import ast

    source = (
        pathlib.Path(selectors.__file__).read_text(encoding="utf-8")
    )
    tree = ast.parse(source)
    banned = {"nodriver", "camoufox", "psycopg"}
    at_file_scope: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            at_file_scope += [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            at_file_scope.append(node.module.split(".")[0])

    assert not (banned & set(at_file_scope)), (
        f"research/selectors.py imports {sorted(banned & set(at_file_scope))} at "
        "file scope; extraction runs on both sides of the process boundary"
    )


# ---------------------------------------------------------------------------
# The facebook-page template (2026-09-11): the lane the first asset needs
# ---------------------------------------------------------------------------

FACEBOOK = "facebook-page"


def test_the_seeded_facebook_selector_extracts_rows_that_validate():
    selector, kind = seeded(FACEBOOK)
    outcome = extract(
        page("facebook_page_ok.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[FACEBOOK],
    )
    assert outcome.kind is OutcomeKind.OK
    urls = [row.url for row in outcome.rows]
    assert urls == [
        "https://www.facebook.com/brightfoldcards/posts/1122334455",
        "https://www.facebook.com/brightfoldcards/videos/2233445566",
    ]


def test_facebook_views_are_a_play_count_or_honestly_absent():
    """
    The unit discipline `research/scoring.py::VIEW_KEY` demands: a photo post
    shows reactions publicly, reactions are not views, and writing them into
    the views column would launder a wrong unit into a median denominator.
    So the text post carries `views=None` and the video post carries its
    genuine play_count -- and `read_views` will skip the None honestly.
    """
    from research.scoring import read_views

    selector, kind = seeded(FACEBOOK)
    outcome = extract(
        page("facebook_page_ok.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[FACEBOOK],
    )
    by_url = {row.url: row for row in outcome.rows}
    text_post = by_url["https://www.facebook.com/brightfoldcards/posts/1122334455"]
    video_post = by_url["https://www.facebook.com/brightfoldcards/videos/2233445566"]
    assert text_post.views is None
    assert video_post.views == 48211

    views, reason = read_views(text_post.model_dump(mode="json"))
    assert views is None and reason is not None
    views, reason = read_views(video_post.model_dump(mode="json"))
    assert views == 48211.0 and reason is None


def test_a_captionless_facebook_story_is_skipped_not_refused():
    """
    A caption-less photo post is a ROUTINE Facebook shape, not drift. The
    fixture carries one (post 3344556677) and it must be absent from the rows
    rather than turning the whole page into a schema_violation dead letter.
    """
    selector, kind = seeded(FACEBOOK)
    outcome = extract(
        page("facebook_page_ok.html"),
        selector,
        kind,
        template=selectors.TEMPLATES[FACEBOOK],
    )
    assert outcome.kind is OutcomeKind.OK
    assert not any("3344556677" in row.url for row in outcome.rows)


def test_a_facebook_page_with_only_config_blobs_is_empty_not_malformed():
    """
    The seeded selector matches every data-sjs script and most are config
    blobs. A page whose blobs carry no stories at all is a selector that
    stopped reaching the payload -- EMPTY/no_records, routed to heal, never
    ingested and never mistaken for a broken accessor.
    """
    html = (
        '<html><body>'
        '<script type="application/json" data-sjs>{"cfg": {"tier": 2}}</script>'
        '</body></html>'
    )
    selector, kind = seeded(FACEBOOK)
    outcome = extract(html, selector, kind, template=selectors.TEMPLATES[FACEBOOK])
    assert outcome.kind is OutcomeKind.EMPTY
    assert outcome.reason == "no_records"


def test_a_facebook_in_band_refusal_is_malformed_not_ingested():
    html = (
        '<html><body>'
        '<script type="application/json" data-sjs>'
        '{"errors": [{"message": "login required"}]}'
        '</script></body></html>'
    )
    selector, kind = seeded(FACEBOOK)
    outcome = extract(html, selector, kind, template=selectors.TEMPLATES[FACEBOOK])
    assert outcome.kind is OutcomeKind.MALFORMED
    assert outcome.reason == MalformedReason.IN_BAND_REFUSAL
