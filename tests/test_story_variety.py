"""
Word Match story cards must actually differ (operator, 2026-10-01).

At two posts a day every story card shared one layout on one flat ground, and
the phash duplicate gate refused nearly every new one (distances 0-4 against a
threshold of 5). These tests pin the redesign: looks are stepped so neighbours
differ, every colour pair is one the brand approved, and a realistic sequence
of rendered cards mostly clears the gate.
"""

from __future__ import annotations

import itertools
import math
import random

import imagehash
import pytest
from PIL import Image

from generation import puzzle_card, story_concepts
from generation.brand_kit import load_brand_kit
from generation.puzzle_card import STORY_LOOKS, story_style_for
from generation.story_concepts import DuelStory, look_index, look_seed, plan_story


def test_the_stride_visits_every_look_before_repeating():
    assert math.gcd(story_concepts._LOOK_STRIDE, STORY_LOOKS) == 1
    looks = {story_style_for(look_index(i)) for i in range(1000, 1000 + STORY_LOOKS)}
    assert len(looks) == len({story_style_for(i) for i in range(STORY_LOOKS)})


def test_consecutive_items_never_share_a_look():
    for i in range(500, 700):
        assert story_style_for(look_index(i)) != story_style_for(look_index(i + 1))


def test_no_look_uses_a_pair_the_brand_forbids():
    kit = load_brand_kit("word-match")
    for i in range(STORY_LOOKS):
        style = story_style_for(i)
        # Raises PuzzleCardRefused on a forbidden pair.
        palette, _second = puzzle_card._story_palette(kit, style)
        assert palette.tile_face != palette.ground


def test_the_original_flat_card_is_never_picked():
    assert all(story_style_for(i).backdrop != "flat" for i in range(STORY_LOOKS))


@pytest.mark.skipif(
    story_concepts.load_display_words() is None, reason="display wordlist not installed"
)
def test_a_realistic_sequence_mostly_clears_the_duplicate_gate(tmp_path):
    """Measured 2026-10-01: 1-2 of 59 refused (was nearly all). Bound at 10%."""
    kit = load_brand_kit("word-match")
    random.seed(7)
    ids, i = [], 900
    while len(ids) < 40:
        i += random.randint(1, 8)
        ids.append(i)
    hashes, order = {}, []
    for item in ids:
        story = plan_story(item)
        if story is None:
            continue
        style, seed = story_style_for(look_index(item)), look_seed(item)
        path = tmp_path / f"s{item}.jpg"
        if isinstance(story, DuelStory):
            puzzle_card.render_duel_story(
                path, brand_kit=kit, letters=story.letters, yours=story.yours,
                theirs=story.theirs, headline=story.headline, cta=story.cta,
                style=style, seed=seed,
            )
        else:
            puzzle_card.render_ladder_story(
                path, brand_kit=kit, rungs=list(story.rungs), withheld=story.withheld,
                headline=story.headline, cta=story.cta, style=style, seed=seed,
                letters=story.letters,
            )
        hashes[item] = imagehash.phash(Image.open(path), hash_size=8)
        order.append(item)
    refused = sum(
        1
        for k, item in enumerate(order)
        if order[max(0, k - 22):k]
        and min(hashes[item] - hashes[w] for w in order[max(0, k - 22):k]) < 5
    )
    assert refused <= max(1, len(order) // 10), (refused, len(order))


def test_hooks_and_ctas_carry_no_value_language():
    banned = ("win ", "prize", "cash", "money", "reward", "earn")
    for text in (*story_concepts.DUEL_HOOKS, *story_concepts.DUEL_CTAS,
                 *story_concepts.LADDER_HOOKS, *story_concepts.LADDER_CTAS):
        low = text.lower() + " "
        assert not any(word in low for word in banned), text
