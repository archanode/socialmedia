"""
Projecting an asset record's competitor set into the table research reads.

`research_stage` carried the gap in plain sight -- "TODO(operator/seeding --
not this module's file): ... the seeded `competitors` rows must carry
`{"platform": "facebook", "handle": "GinRummyPlus"}` entries before this lane
queues anything". Until this module nothing did, so every `competitors:` block
was documentation the system could not act on.

CLAUDE.md calls the competitor set the highest-leverage input in the system, and
a wrong handle does not merely degrade research -- it points a scraper at a
stranger's account. Most of what follows tests refusals.
"""

from __future__ import annotations

import pytest

from ops.seed_competitors import (
    HandleUnusable,
    entries_for,
    normalise_handle,
)


# --------------------------------------------------------------- normalising


@pytest.mark.parametrize(
    "platform,raw,expected",
    [
        ("facebook", "GinRummyPlus", "GinRummyPlus"),
        ("facebook", "@GinRummyPlus", "GinRummyPlus"),
        ("facebook", "https://www.facebook.com/WordDomination/", "WordDomination"),
        # Scheme-LESS, and this is the case the first version got wrong.
        # `ginrummysuper.yaml` records its verified pages this way, so a regex
        # demanding https:// refused the two handles most likely to be seeded
        # first. Same mistake `generation/attribution.py` documents on itself.
        ("facebook", "facebook.com/GinRummyPlus", "GinRummyPlus"),
        ("instagram", "wordscapes", "@wordscapes"),
        ("instagram", "@ginrummystars", "@ginrummystars"),
        ("instagram", "https://instagram.com/wordscapes", "@wordscapes"),
        ("tiktok", "https://www.tiktok.com/@zynga", "@zynga"),
    ],
)
def test_handles_normalise_to_what_the_scrapers_expect(platform, raw, expected):
    """
    Facebook BARE (`page_url` expands it), everything else `@name` -- matching
    the rows already in production. The shape is not cosmetic: the scraper
    builds a URL from it.
    """
    assert normalise_handle(platform, raw) == expected


def test_a_handle_on_the_wrong_host_is_refused():
    """
    The refusal that matters most. A facebook entry holding an instagram URL is
    a paste error, and expanding it would request somebody else's page.
    """
    with pytest.raises(HandleUnusable, match="sits on"):
        normalise_handle("facebook", "https://instagram.com/oops")


@pytest.mark.parametrize("raw", ["", "   ", "two words", "a/b/c"])
def test_unusable_handles_are_refused_rather_than_repaired(raw):
    with pytest.raises(HandleUnusable):
        normalise_handle("instagram", raw)


# ------------------------------------------------------------ the list shape


def test_a_competitor_with_no_handles_is_reported_never_invented():
    """
    The whole discipline. A researcher who could not establish a handle leaves
    it null, and the seeder must not close that gap by constructing one from
    the app's name -- which is exactly what would look most helpful.
    """
    record = {
        "competitors": [
            {"name": "Word Domination", "publisher": "MAG", "platform_handles": None},
        ]
    }
    seedable, gaps = entries_for(record)
    assert seedable == []
    assert any("Word Domination" in g and "no platform_handles" in g for g in gaps)


def test_the_publisher_is_carried_into_the_row_name():
    """
    Several competitors share a game name across publishers, and the table has
    only `name` to tell them apart.
    """
    record = {
        "competitors": [
            {
                "name": "Word Blitz",
                "publisher": "LOTUM one GmbH",
                "platform_handles": [{"platform": "facebook", "handle": "wordblitz"}],
            }
        ]
    }
    seedable, _ = entries_for(record)
    assert seedable[0]["name"] == "Word Blitz (LOTUM one GmbH)"
    assert seedable[0]["platform_handles"] == [
        {"platform": "facebook", "handle": "wordblitz"}
    ]


def test_one_bad_handle_does_not_discard_the_good_one_beside_it():
    record = {
        "competitors": [
            {
                "name": "Mixed",
                "platform_handles": [
                    {"platform": "facebook", "handle": "https://instagram.com/nope"},
                    {"platform": "instagram", "handle": "good_one"},
                ],
            }
        ]
    }
    seedable, gaps = entries_for(record)
    assert seedable[0]["platform_handles"] == [
        {"platform": "instagram", "handle": "@good_one"}
    ]
    assert any("sits on" in g for g in gaps)


# ---------------------------------------------------------- the legacy shape


LEGACY = {
    "competitors": {
        "instagram_confirmed": [
            {"product": "Gin Rummy Stars (BBUM Games)", "handle": "@ginrummystars"},
        ],
        "no_instagram_presence": [
            {
                "product": "Gin Rummy Plus (Zynga)",
                "instagram": None,
                "facebook": "facebook.com/GinRummyPlus",
            },
            {
                "product": "Gin Rummy Classic (MobilityWare)",
                "instagram": None,
                "company_instagram": "@mobilityware",
                "note": "Portfolio feed, not a single-title account.",
            },
        ],
        "research_extension": ".planning/research/competitors-ginrummysuper.md",
    }
}


def test_the_legacy_dict_shape_is_read_as_well_as_the_list():
    """
    `ginrummysuper.yaml` uses a dict keyed by whether a competitor was found to
    have an Instagram presence. Supported so the tool works on the record that
    is actually on disk -- converting it by hand would mean retyping
    handle-verified findings, which is how a verified handle becomes a typo.
    """
    seedable, _ = entries_for(LEGACY)
    names = {e["name"] for e in seedable}
    assert "Gin Rummy Stars (BBUM Games)" in names
    assert "Gin Rummy Plus (Zynga)" in names


def test_a_company_feed_is_NOT_seeded_as_the_games_own_account():
    """
    The record's own note is the reason: "Portfolio feed, not a single-title
    account. Context only -- never score against it like-for-like." Seeding it
    would make a studio's whole-portfolio numbers look like one game's, which is
    a comparison the scoring layer has no way to un-make.
    """
    seedable, gaps = entries_for(LEGACY)
    assert "Gin Rummy Classic (MobilityWare)" not in {e["name"] for e in seedable}
    assert any("portfolio feed" in g for g in gaps)


def test_prose_keys_in_the_legacy_block_are_ignored_not_parsed():
    """`research_extension` is a path, not a competitor."""
    seedable, _ = entries_for(LEGACY)
    assert all("research_extension" not in e["name"] for e in seedable)
