"""
The platform format catalogue: what each channel can publish, and what it costs.

Operator, 2026-09-10: "the system should generate all kinds of social media
content, in different types relevant to the channel and not just regular posts,
but also stories, reels, carousels, videos -- i want the system to use the full
potential of each social channel."

What these tests are really guarding
--------------------------------------
* THE SMM IS TOLD, NOT TRUSTED. It used to invent its `format` vocabulary and
  returned THREE formats for Instagram and ONE for Facebook -- so the larger
  audience by an order of magnitude got stills only, because one model call did
  not think of anything else. Which formats exist is a fact about the platform,
  not a strategy decision.
* EVERY FORMAT DECLARES ITS LANE AND ITS PLACEMENT. Without the lane nothing
  knows what a format costs (~20x between them); without the placement the
  publish payload is wrong however well the media was generated.
* PLACEMENT ONLY FIRES FOR STORIES. Every post published so far went out with no
  `contentType`, so a change that started sending one for a feed post would be a
  silent change to live behaviour on the one path that touches a real account.
"""

from __future__ import annotations

import pytest

from agents.hypotheses import (
    PLATFORM_FORMATS,
    formats_for,
    is_plannable,
    plannable_formats_for,
    unplannable_format_names,
)
from ops.submit import _placement_kwargs
from orchestrator.stages.generation_stage import LANE_JOB_TYPES, LANE_PARAMS
from strategy.cascade import _platform_formats_block

#: The lanes the generator actually has. A format naming anything else is a
#: format nothing can make.
KNOWN_LANES = frozenset({"image", "video"})

#: The placements the publish path knows how to express.
KNOWN_PLACEMENTS = frozenset({"feed", "story", "reel"})


@pytest.mark.parametrize("platform", sorted(PLATFORM_FORMATS))
def test_every_format_declares_a_lane_a_placement_and_an_aspect(platform):
    """
    All three, for every entry. Each is something nothing downstream can infer.

    The lane is what the format COSTS and the two differ by roughly twenty
    times. The placement is what the payload has to say. The aspect is
    mechanical -- a Story is 9:16 or it is letterboxed.
    """
    for name, spec in PLATFORM_FORMATS[platform].items():
        assert spec["lane"] in KNOWN_LANES, (platform, name, spec)
        assert spec["placement"] in KNOWN_PLACEMENTS, (platform, name, spec)
        assert spec["aspect"], (platform, name, spec)


@pytest.mark.parametrize("platform", sorted(PLATFORM_FORMATS))
def test_every_lane_in_the_catalogue_has_a_decided_generator(platform):
    """
    A format nothing can generate is a format the SMM must not be offered.

    This is the check that would have caught the catalogue and
    `LANE_JOB_TYPES` drifting apart -- which they did for most of a day, when
    the video lane was deliberately undecided and `reel` was already in a live
    channel vocabulary. The result was an item the calendar planned and the
    generator refused by name, which was the CORRECT behaviour and still a
    week's worth of surprise.
    """
    for name, spec in PLATFORM_FORMATS[platform].items():
        assert spec["lane"] in LANE_JOB_TYPES, (
            f"{platform}.{name} is on the {spec['lane']!r} lane and no "
            f"generator is decided for it; offering it to the SMM plans work "
            f"nothing can make"
        )
        assert spec["lane"] in LANE_PARAMS


def test_the_catalogue_covers_more_than_stills_on_every_platform():
    """
    The operator's actual request, asserted rather than assumed.

    "Not just regular posts, but also stories, reels, carousels, videos." A
    catalogue that quietly held one format per platform would satisfy every
    structural test above and none of the intent.
    """
    for platform, catalogue in PLATFORM_FORMATS.items():
        lanes = {spec["lane"] for spec in catalogue.values()}
        assert len(catalogue) >= 2, platform
        assert lanes == KNOWN_LANES, (
            f"{platform} offers only the {lanes} lane; the point of the "
            f"catalogue is that a channel can use its whole surface"
        )

    # PLACEMENT diversity is asserted only where the platform HAS more than one
    # surface. Meta's do -- feed, story and reel are three different things you
    # can publish to. TikTok's is one feed carrying video and photo carousels,
    # and it is deliberately left that way: TikTok Stories exist, this bridge
    # has never been observed publishing one, and the channel is not connected
    # at all (D-51). Inventing an entry would offer the SMM a format nothing has
    # shown we can post -- which is the failure the catalogue exists to prevent,
    # committed in the other direction.
    for platform in ("instagram", "facebook"):
        placements = {
            spec["placement"] for spec in PLATFORM_FORMATS[platform].values()
        }
        assert len(placements) >= 2, (
            f"{platform} offers only {placements}; feed-only is the state this "
            f"replaced"
        )


def test_an_unknown_platform_degrades_rather_than_refusing():
    """
    A channel added faster than this catalogue falls back to the old
    behaviour -- the SMM choosing for itself -- rather than being told it has
    no formats at all, which would read as "this platform can publish nothing".
    """
    assert formats_for("mastodon") == {}
    assert _platform_formats_block("mastodon") == []


def test_the_prompt_block_names_every_format_and_its_cost_lane():
    block = "\n".join(_platform_formats_block("instagram"))
    for name, spec in plannable_formats_for("instagram").items():
        assert f"`{name}`" in block
        assert spec["placement"] in block
    # The cost framing is the part that makes a format mix a spending decision
    # rather than only a creative one.
    assert "COSTS" in block


# ---------------------------------------------------------------------------
# The carousel: routable on Instagram, never plannable (2026-10-06)
# ---------------------------------------------------------------------------


def test_carousel_is_an_instagram_image_feed_format_and_nowhere_else():
    """
    The publish contract the generator honours: one image-lane item, Instagram
    only. A Facebook entry would let `_targets_for` route a carousel there,
    where nobody has transcribed the multi-photo payload.
    """
    spec = PLATFORM_FORMATS["instagram"]["carousel"]
    assert (spec["lane"], spec["placement"], spec["aspect"]) == ("image", "feed", "4:5")
    assert "carousel" not in PLATFORM_FORMATS["facebook"]


def test_carousel_is_routable_but_not_plannable():
    """
    `formats_for` is the ROUTING view and keeps it; `plannable_formats_for` is
    what a strategy may choose from and drops it. The 2026-09-11 removal was
    about the second, and it still holds for every asset without a drawn lane.
    """
    assert "carousel" in formats_for("instagram")
    assert "carousel" not in plannable_formats_for("instagram")
    assert unplannable_format_names() == frozenset({"carousel"})


def test_every_other_format_is_still_plannable():
    """The new key is opt-out: an entry without it reads exactly as before."""
    for platform, catalogue in PLATFORM_FORMATS.items():
        for name, spec in catalogue.items():
            if name == "carousel":
                continue
            assert is_plannable(spec), (platform, name)
            assert name in plannable_formats_for(platform)


def test_the_smm_prompt_block_does_not_offer_carousel():
    block = "\n".join(_platform_formats_block("instagram"))
    assert "`carousel`" not in block
    # Non-vacuity: the block is the real one, carrying the plannable formats.
    assert "`single_image`" in block and "`story_video`" in block


def test_placement_is_sent_for_a_story_and_for_nothing_else():
    """
    The load-bearing non-regression.

    Every post this system has published went out with no `contentType`.
    Instagram omits it for feed and reels and sends it only for Stories, so a
    mapping that fired more widely would silently change what goes on the wire
    for the channels that are already live.
    """
    assert _placement_kwargs("instagram", "story_image") == {"content_type": "story"}
    assert _placement_kwargs("instagram", "story_video") == {"content_type": "story"}
    for feed_ish in ("single_image", "carousel", "reel"):
        assert _placement_kwargs("instagram", feed_ish) == {}, feed_ish


def test_an_unknown_or_absent_format_changes_no_payload():
    """
    A hand-written item has no calendar row and therefore no format. It must
    publish exactly as it did before placements existed.
    """
    for value in (None, "", "something_invented_later"):
        assert _placement_kwargs("instagram", value) == {}


def test_the_video_lane_targets_the_resolution_the_gate_demands():
    """
    9:16 and 1080p are MECHANICAL, and the numbers have to agree with the gate.

    `generation/assembly.py` composes every cut to exactly 1080x1920 and
    `qa_gates` requires that exact resolution, so a clip generated at another
    shape is scaled and padded and a 720p one is upscaled into the target. The
    720p option is 7.5 credits against 10 -- cheaper, and it would spend the
    saving on inventing pixels.
    """
    from generation.assembly import TARGET_HEIGHT, TARGET_WIDTH

    assert LANE_PARAMS["video"]["aspect_ratio"] == "9:16"
    assert LANE_PARAMS["video"]["resolution"] == "1080p"
    # 1080p vertical IS the assembly target; if that ever stops being true the
    # source and the destination have silently diverged.
    assert (TARGET_WIDTH, TARGET_HEIGHT) == (1080, 1920)
