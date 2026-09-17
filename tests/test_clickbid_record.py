"""
ClickBid's record, checked against the loaders that will refuse it at spend time.

WHY THIS FILE EXISTS, 2026-09-17. The ClickBid launch checklist names the trap
plainly: "Nothing validates an asset before it spends money." There is no
`validate_asset` command, preflight explicitly declines to check the brand kit,
and none of the health checks verifies that an active asset has a record, a kit
or an attribution block. Every gate is fail-closed at SPEND TIME, so the first
thing that tells you something is missing is a failed generation run -- after
the image is paid for.

These tests are that missing check for the one asset being brought up. They are
deliberately about THIS record rather than about the loaders: the loaders have
their own tests, and what is unproven here is whether one particular YAML file,
written by hand from a source document, satisfies them.

THE ONE THAT IS NOT BOOKKEEPING is
`test_no_approved_framing_trips_the_asset_own_term_filter`. ClickBid's
`may_lean_on` lines are drawn from its own live site, and its `never_say` list
is drawn from the same document -- so the record contains both "Pocket money,
not an income" and a ban on income claims. A bare-word ban on `income` would
deny the single sentence the source document calls the asset's strongest
compliance asset, and nothing would have surfaced that until a caption was
generated, filtered and discarded. That conflict is real, was found by running
this check, and is why `income` and `salary` are banned only in phrases.
"""

from __future__ import annotations

import yaml

import pytest

from config.settings import ASSETS_DIR
from generation import compliance
from generation.brand_kit import load_brand_kit

SLUG = "clickbid"


@pytest.fixture(scope="module")
def record() -> dict:
    return yaml.safe_load((ASSETS_DIR / f"{SLUG}.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def rules() -> compliance.ComplianceRules:
    return compliance.load_compliance_rules(SLUG, refresh=True)


# ---------------------------------------------------------------------------
# The loaders that refuse at spend time
# ---------------------------------------------------------------------------


def test_the_compliance_record_loads_at_all(rules):
    """
    `load_compliance_rules` has deliberately no permissive path -- a partial
    record refuses everything rather than building a filter that reports clean.
    So this asserts the record is complete, not merely parseable.
    """
    assert rules.asset_slug == SLUG
    assert rules.deny_terms, "a compliance filter with no terms reports clean"
    assert rules.may_lean_on, "prohibitions with no permissions makes a model invent the positive half"
    assert rules.must_never_imply


def test_the_brand_kit_has_all_four_entries(monkeypatch):
    """
    REQ-025: there is no fallback typeface and no placeholder logo. A missing
    or truncated entry makes the system refuse to render rather than produce
    something off-brand -- and that refusal lands AFTER the calendar has work,
    which is when it is most expensive to discover.
    """
    kit = load_brand_kit(SLUG)
    assert kit.loaded_from_disk
    assert kit.logo_path.is_file()
    assert kit.font_path.is_file()
    assert kit.body_font_path.is_file()
    assert kit.palette, "a brand.yaml without a non-empty palette counts as no file at all"


def test_the_channel_block_exists_and_matches_a_reachable_publisher(record):
    """
    Without a `channels:` block `generate_copy` raises for ANY platform and the
    asset cannot produce a single caption. Instagram is deliberately absent
    until the Zernio account exists -- listing a channel the publisher cannot
    reach fills a queue that can never drain.
    """
    channels = record["channels"]
    assert [c["platform"] for c in channels] == ["facebook"]
    assert channels[0]["zernio_account_id"] == "6aa508e1726ebfe037de5cee"
    assert channels[0]["handle"] == "@clickbidio"


def test_the_two_facebook_page_ids_are_recorded_as_one_page(record):
    """
    THE CHECK THAT LOOKED LIKE A CONFLICT AND WAS NOT.

    The operator supplied `profile.php?id=61593021874558`; Zernio reports the
    connected account against `1276245222239681`. Two numbers for one
    destination is the shape of the 2026-08-31 wrong-platform publish, so it
    was resolved by following Facebook's own redirect rather than by reasoning:
    the legacy id redirects to `/people/ClickBidio/61593021874558/`.

    Both are kept. Recording only the winner would leave the next person to
    re-derive the same worry from the same two sources.
    """
    fb = record["channels"][0]
    assert fb["page_id"] == "61593021874558"
    assert fb["page_id_legacy"] == "1276245222239681"
    assert "redirect" in fb["page_verified_by"].lower()


def test_instagram_is_verified_but_kept_out_of_the_publishable_channels(record):
    """
    META BUSINESS VISIBILITY IS NOT ZERNIO CONNECTION, and conflating them is
    how an item lands in a queue that can never drain.

    The operator added @clickbidio to Meta Business on 2026-09-17, which grants
    the Graph API reads `research/instagram_graph.py` uses. Publishing goes
    through Zernio, whose account list returned no ClickBid Instagram on the
    same day. So the identity is recorded and the channel is not.
    """
    assert "instagram" not in [c["platform"] for c in record["channels"]]
    pending = record["instagram_pending_zernio"]
    assert pending["handle"] == "@clickbidio"
    assert pending["ig_business_account_id"] == "17841442729476042"
    assert "not independently verified" in pending["id_provenance"].lower(), (
        "the id is operator-supplied and could not be checked with the stored "
        "credential; the record must not imply otherwise"
    )


def test_all_three_offer_networks_are_recorded_with_their_consequence(record):
    """
    Three networks, not one, and the compliance consequence is the point.

    Red line 8 makes ClickBid inherit its offer networks' advertiser brand
    rules. Three live networks means three sets bind at once and the binding
    constraint is their union -- which is written down nowhere, so the record
    has to at least say that it is not.
    """
    names = {n["name"] for n in record["offer_networks"]}
    assert names == {"AdGate Media", "BitLabs", "RevU"}

    consequences = record["offer_network_consequences"]
    assert "permission" in consequences["creative_rule"].lower()
    # The reverse binding is the one most likely to be forgotten: this
    # portfolio contains an asset that may advertise ANOTHER asset in it.
    assert "grs" in consequences["reverse_binding"].lower()


def test_ai_disclosure_is_required_on_every_declared_channel(rules):
    """
    REQ-002. A missing `disclosure_via: caption` skips the disclosure check at
    GENERATION time -- the publish guard still catches it, but later, after the
    image has been paid for.
    """
    assert rules.caption_disclosure_platforms == rules.known_platforms


def test_attribution_is_an_absolute_https_url(record):
    """A scheme-less host parses as a PATH and is refused."""
    assert record["attribution"]["base_url"].startswith("https://")


def test_the_tracking_link_is_not_a_404(record):
    """
    THE TRAILING SLASH IS A MODE SWITCH, and it fails silently.

    `build_attribution_url` branches on it: a base_url ending in "/" appends
    the content uuid as a PATH SEGMENT, which is what ginrummysuper's
    first-party redirector routes on (`/g/<uuid>`). clickbid.io has no such
    route, so the first draft of this record -- written with a trailing slash,
    which is correct general web practice -- produced
    `https://clickbid.io/<uuid>` for every post.

    Nothing in the pipeline checks that a tracking URL resolves. It is written
    to the variant row and pasted into a caption, so the failure would have
    been a dead link on every published post and a permanently empty click log,
    with no error anywhere.
    """
    from generation import attribution

    uuid = "11111111-2222-3333-4444-555555555555"
    url, _ = attribution.attribution_for_post("clickbid", uuid, platform="facebook")

    assert not record["attribution"]["base_url"].endswith("/"), (
        "a trailing slash switches this asset into path-segment mode"
    )
    assert f"/{uuid}" not in url, f"uuid appended as a path segment: {url}"
    assert uuid in url, "the per-post identifier has to survive somewhere"
    assert url.startswith("https://clickbid.io?"), url


def test_the_age_floor_is_eighteen_and_the_creative_rule_says_why(rules):
    assert rules.min_target_age == 18
    assert "minors" in rules.creative_rule.lower()


# ---------------------------------------------------------------------------
# The conflict this file was written to find
# ---------------------------------------------------------------------------


def test_no_approved_framing_trips_the_asset_own_term_filter(rules, record):
    """
    THE RECORD MUST NOT DENY ITS OWN BEST SENTENCE.

    `may_lean_on` and `never_say` are drawn from the same source document, and
    they overlap in vocabulary by construction: the asset's anchor line is
    "Pocket money, not an income" and its category's whole risk is income
    claims. Banning the bare word `income` would have made the copywriter's
    permitted vocabulary unusable and produced a silent, permanent supply of
    discarded captions.

    Checked against `hits` rather than `status`, because a bare framing has no
    AI disclosure and would correctly come back `deny` for that reason alone --
    which is REQ-002 working, not a term conflict.
    """
    lines = list(rules.may_lean_on) + [
        record["mandatory_creative_footer"],
        record["anchor_line"],
        record["tagline"],
    ]
    flagged = {
        line: tuple(h.term for h in verdict.hits)
        for line in lines
        if (verdict := compliance.check_caption(line, platform="facebook", rules=rules)).hits
    }
    assert not flagged, f"the record denies its own approved copy: {flagged}"


@pytest.mark.parametrize(
    "caption, expected_term",
    [
        ("Make money fast from your couch", "make money fast"),
        ("Spin to win a prize today", "win"),
        ("Are you broke? This helps", "are you broke"),
        ("Guaranteed payout, every time", "guaranteed payout"),
        ("Get paid instantly, withdraw anytime", "paid instantly"),
        ("The loophole nobody tells you about", "loophole"),
        ("Official Apple partner", "official apple partner"),
        ("Enter to win a giveaway", "enter to win"),
    ],
)
def test_the_filter_still_bites_on_the_category_own_violations(
    rules, caption, expected_term
):
    """
    The other half of the test above. A filter narrowed until it stops denying
    approved copy is worth nothing if it also stopped denying violations.
    """
    verdict = compliance.check_caption(caption, platform="facebook", rules=rules)
    assert expected_term in {h.term for h in verdict.hits}, caption


def test_the_top_risk_is_carried_by_prose_not_by_the_term_list(rules):
    """
    STATED AS A MEASUREMENT, because it is the weaker of the two controls and
    the record should not imply otherwise.

    An earnings figure tied to a time unit is the highest-exposure claim class
    for this asset -- it is what FTC enforcement in this category is about. It
    is a PATTERN, not a phrase, so the deterministic term filter cannot catch
    it. It is carried by a prose rule, which reaches the model-based safety
    gate (`qa_gates` renders `prose_rules` and `must_never_imply` verbatim).

    This test pins both halves: that the term filter genuinely does not catch
    it, so nobody later mistakes the regex for the control, and that the prose
    rule which does carry it is actually present in the loaded record.
    """
    verdict = compliance.check_caption(
        "Earn $50 a day playing games", platform="facebook", rules=rules
    )
    assert not verdict.hits, (
        "if the term filter now catches this, the prose rule is no longer the "
        "only control and this test's premise should be revisited"
    )

    joined = " ".join(rules.prose_rules).lower()
    assert "earnings figure tied to a time unit" in joined


# ---------------------------------------------------------------------------
# The one-asset bug, for the asset that would have hit it
# ---------------------------------------------------------------------------


def test_clickbid_declares_no_games_industry_id(record):
    """
    ClickBid is NOT a game. Until 2026-09-17 `research_stage` applied
    `GAMES_INDUSTRY_ID` to every asset unconditionally, so this asset would
    have drawn the Games hashtag feed and fed another market's findings to its
    own CMO prompt.

    The key is deliberately ABSENT rather than set: the reader refuses by name
    on absence, which produces a visible recorded skip. What must never happen
    is that it silently carries the games' value -- so this asserts the absence
    is real, and that if someone fills it in they did not paste 25000000000.
    """
    assert record.get("research_industry_id") != 25_000_000_000
    if "research_industry_id" in record:
        value = record["research_industry_id"]
        assert isinstance(value, int) and not isinstance(value, bool), (
            "must be an UNQUOTED int -- a string returns HTTP 400 and takes "
            "the one working research source dark"
        )


def test_clickbid_declares_its_own_research_terms(record):
    """
    Same class of bug, third instance (b21360f). Terms must be about rewards,
    not about the card game that was the only asset when the constant was born.
    """
    terms = record["research_terms"]
    assert terms
    joined = " ".join(terms).lower()
    for foreign in ("gin rummy", "rummy", "card game", "word game"):
        assert foreign not in joined, f"{foreign!r} belongs to another asset"


def test_the_competitor_block_is_empty_rather_than_approximate(record):
    """
    `ops/seed_competitors.py` refuses to invent a handle from a company's name,
    and the source document supplies DOMAINS, not publisher-verified social
    handles. An empty list is the honest state; the candidates are parked in
    `competitors_unverified` where nothing will seed them by accident.
    """
    assert record["competitors"] == []
    assert record["competitors_unverified"], "the research should not be lost"
    for candidate in record["competitors_unverified"]:
        assert "handles_needed" in candidate


def test_the_asset_stays_draft_until_the_open_questions_are_closed(record):
    """
    All five pipelines select `WHERE status = 'active'`. Flipping this early
    enrols ClickBid in every tick against a record that still carries a
    placeholder handle, which raises on each one.
    """
    assert record["status"] == "draft"
    assert record["autonomy_level"] is None, "NULL resolves to gated, which is the right default"
    open_ids = {q["id"] for q in record["open_questions"]}
    # Resolved 2026-09-17 and REMOVED rather than marked done -- an open list
    # that accumulates closed items stops being read.
    assert "facebook_handle" not in open_ids
    assert "offer_network" not in open_ids
    # Still genuinely open.
    assert {"research_industry_id", "instagram_zernio"} <= open_ids
