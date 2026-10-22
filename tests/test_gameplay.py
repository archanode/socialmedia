"""
Real gameplay on the phone screen: placement, orientation, and not being flipped.

THE OPERATOR'S TWO RULES, 2026-09-20, are what this file checks:

  * the phone is held HORIZONTALLY, because both games are landscape games;
  * what is on the screen is a real gameplay capture, "and make sure the image
    is aligned correctly, not flipped".

The second half of that sentence is the sharpest test in the file. A mirrored
screenshot is worse than the invented screen it replaces, because an invented
screen looks like a game nobody made, while a mirrored one looks like THIS game
and is wrong -- and nobody reviewing a thumbnail would catch it.
"""

from __future__ import annotations

import pathlib

import numpy as np
import pytest
from PIL import Image, ImageDraw

from generation.gameplay import (
    GAMEPLAY_KEY,
    GameplayUnavailable,
    ScreenNotFound,
    ScreenWrongOrientation,
    _key_mask,
    gameplay_config,
    place_gameplay,
    screenshot_for,
    screenshots_for,
)

#: A pattern whose four corners are four different colours, so a placement that
#: is rotated or mirrored is visible as a colour in the wrong corner rather than
#: as "it looks a bit odd".
CORNERS = {
    "top_left": (255, 0, 0),
    "top_right": (0, 200, 0),
    "bottom_right": (0, 0, 255),
    "bottom_left": (255, 220, 0),
}


def corner_pattern(tmp_path, width=2048, height=945) -> pathlib.Path:
    image = Image.new("RGB", (width, height), (30, 30, 30))
    draw = ImageDraw.Draw(image)
    bw, bh = width // 4, height // 4
    draw.rectangle((0, 0, bw, bh), fill=CORNERS["top_left"])
    draw.rectangle((width - bw, 0, width, bh), fill=CORNERS["top_right"])
    draw.rectangle((width - bw, height - bh, width, height), fill=CORNERS["bottom_right"])
    draw.rectangle((0, height - bh, bw, height), fill=CORNERS["bottom_left"])
    path = tmp_path / "pattern.jpg"
    image.save(path)
    return path


def scene_with_screen(tmp_path, quad, *, name="scene.jpg", glare=None) -> pathlib.Path:
    image = Image.new("RGB", (1080, 1350), (90, 80, 70))
    draw = ImageDraw.Draw(image)
    draw.polygon(quad, fill=GAMEPLAY_KEY)
    if glare is not None:
        draw.polygon(glare, fill=(255, 150, 255))
    path = tmp_path / name
    image.save(path)
    return path


def sample_near(image, quad, corner_index, inset=0.22):
    """The colour just inside one corner of the quad, toward its centre."""
    cx = sum(p[0] for p in quad) / 4.0
    cy = sum(p[1] for p in quad) / 4.0
    x, y = quad[corner_index]
    return image[
        int(y + (cy - y) * inset), int(x + (cx - x) * inset)
    ]


# ---------------------------------------------------------------------------
# 1. Alignment -- the rule the operator stated twice
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "quad,label",
    [
        ([(150, 500), (930, 500), (930, 860), (150, 860)], "square-on"),
        ([(180, 520), (900, 430), (940, 760), (215, 850)], "tilted right"),
        ([(210, 430), (930, 530), (900, 860), (170, 770)], "tilted left"),
        ([(150, 500), (930, 470), (900, 880), (190, 840)], "keystoned"),
    ],
)
def test_the_screenshot_lands_unflipped_at_any_tilt(tmp_path, quad, label):
    """
    "make sure the image is aligned correctly, not flipped."

    Checked at four tilts, because the failure is specifically a TILT failure.
    The corner labels come from extremes of x+y and x-y, which are only reliable
    near axis-aligned -- a phone tilted far enough puts the visually top-right
    corner at the minimum of x+y, and the naive labelling then returns a
    rotated or reflected ordering. Re-sorting by angle around the centroid is
    what fixes it, and this is what proves the fix.
    """
    scene = scene_with_screen(tmp_path, quad, name=f"{label}.jpg")
    out = place_gameplay(scene, corner_pattern(tmp_path), tmp_path / "out.jpg")
    placed = np.asarray(Image.open(out).convert("RGB")).astype(int)

    for index, name in enumerate(
        ("top_left", "top_right", "bottom_right", "bottom_left")
    ):
        got = sample_near(placed, quad, index)
        want = CORNERS[name]
        # Generous per-channel tolerance: the warp resamples and the shading
        # multiplier scales, so the exact value moves. What cannot move is
        # WHICH corner colour is here.
        assert max(abs(int(g) - w) for g, w in zip(got, want)) < 70, (
            f"{label}: {name} of the screen shows {tuple(int(c) for c in got)}, "
            f"expected {want} -- the placement is rotated or mirrored"
        )


# ---------------------------------------------------------------------------
# 2. Orientation -- both games are landscape games
# ---------------------------------------------------------------------------


def test_a_portrait_screen_is_refused_rather_than_filled(tmp_path):
    """
    A vertical phone is wrong about the product, however good the photograph is.

    Refused rather than squashed: a 2.17:1 capture forced into a portrait screen
    would distort real gameplay into something no player has ever seen, which is
    the same lie as an invented screen with extra steps.
    """
    portrait = [(400, 350), (700, 350), (700, 1000), (400, 1000)]
    scene = scene_with_screen(tmp_path, portrait, name="portrait.jpg")
    with pytest.raises(ScreenWrongOrientation) as refusal:
        place_gameplay(scene, corner_pattern(tmp_path), tmp_path / "out.jpg")
    message = str(refusal.value)
    # The refusal names BOTH what it found and what the product needs -- an
    # operator reading it should not have to look up which way round this
    # asset goes.
    assert "portrait" in message and "landscape" in message


def test_a_tilted_landscape_screen_still_reads_as_landscape(tmp_path):
    """
    Measured along the quad's OWN edges, not its bounding box.

    A landscape phone tilted 30 degrees has a nearly square bounding box and
    would read as portrait from it -- so the check would fire on exactly the
    natural, hand-held angles the charter asks for.
    """
    tilted = [(180, 520), (900, 430), (940, 760), (215, 850)]
    scene = scene_with_screen(tmp_path, tilted, name="tilted.jpg")
    assert place_gameplay(
        scene, corner_pattern(tmp_path), tmp_path / "out.jpg"
    ).is_file()


# ---------------------------------------------------------------------------
# 3. Finding the screen at all
# ---------------------------------------------------------------------------


def test_no_key_screen_refuses_rather_than_passing_the_render_through(tmp_path):
    """
    A render with no key region means the model drew its OWN screen.

    That is the exact thing being removed, so it cannot be a silent pass-through
    -- the invented screen would publish. Stochastic, so it is worth re-rolling.
    """
    plain = tmp_path / "plain.jpg"
    Image.new("RGB", (1080, 1350), (90, 80, 70)).save(plain)
    with pytest.raises(ScreenNotFound):
        place_gameplay(plain, corner_pattern(tmp_path), tmp_path / "out.jpg")


def test_glare_on_the_key_becomes_glare_on_the_gameplay(tmp_path):
    """
    A blown highlight must not survive as raw magenta, and it did in the first
    draft: a euclidean ball around the key missed (255, 150, 255) entirely, so
    the finished image carried real gameplay on two thirds of the phone and a
    magenta blob on the rest. The chroma test catches every lighting state of
    magenta; hole-filling catches the near-white core of a specular highlight.
    """
    quad = [(150, 500), (930, 500), (930, 860), (150, 860)]
    glare = [(200, 505), (430, 500), (330, 855), (170, 855)]
    scene = scene_with_screen(tmp_path, quad, name="glared.jpg", glare=glare)
    out = place_gameplay(scene, corner_pattern(tmp_path), tmp_path / "out.jpg")

    placed = np.asarray(Image.open(out).convert("RGB"))
    # Inside the screen, nothing may still be key-coloured.
    inside = np.zeros(placed.shape[:2], dtype=bool)
    inside[520:840, 170:910] = True
    assert not (_key_mask(placed) & inside).any(), (
        "key colour survived inside the screen -- the glare was not treated as "
        "screen and will publish as a magenta blob"
    )


def test_a_small_magenta_object_is_not_mistaken_for_a_screen(tmp_path):
    """
    The largest-region rule, and the size floor under it.

    A colour fringe or a magenta object in shot is not a phone, and treating one
    as the screen would stretch the warp across the frame -- a subtler failure
    than finding nothing, because the screenshot would land slightly wrong and
    look like a mistake nobody made on purpose.
    """
    speck = [(500, 600), (540, 600), (540, 630), (500, 630)]
    scene = scene_with_screen(tmp_path, speck, name="speck.jpg")
    with pytest.raises(ScreenNotFound):
        place_gameplay(scene, corner_pattern(tmp_path), tmp_path / "out.jpg")


@pytest.mark.parametrize(
    "colour,why",
    [
        ((116, 2, 167), "ginrummysuper purple"),
        ((62, 0, 127), "ginrummysuper purple_deep"),
        ((172, 0, 0), "word-match red"),
        ((22, 214, 192), "word-match teal"),
        ((150, 85, 175), "the game's own UI purple"),
    ],
)
def test_no_brand_or_game_colour_reads_as_the_key(colour, why):
    """
    THE KEY MUST NOT COLLIDE WITH THE BRANDS IT SERVES, and the last row is the
    one that set the threshold: Gin Rummy Super's interface is full of mid
    purples around (150, 85, 175), which passed a looser test. A purple surface
    in a scene competing with the screen for the largest-region vote is how a
    warp lands on a cushion.

    Green -- the film default -- would have been worse still: this game's table
    felt IS green.
    """
    pixel = np.array([[list(colour)]], dtype=np.uint8)
    assert not _key_mask(pixel)[0, 0], f"{why} reads as the chroma key"


# ---------------------------------------------------------------------------
# 4. The screenshot library
# ---------------------------------------------------------------------------


def test_gin_rummys_screenshots_are_present_and_landscape():
    """
    The operator's own captures, checked as the evidence they are.

    All eight are 2048x945 -- 2.17:1 -- which is what a modern phone held
    HORIZONTALLY produces, and is the measurement behind the landscape rule
    rather than a restatement of it.
    """
    shots = screenshots_for("ginrummysuper")
    assert len(shots) >= 1
    for path in shots:
        with Image.open(path) as image:
            assert image.width > image.height, f"{path.name} is not landscape"


def test_the_same_item_always_shows_the_same_moment():
    """
    Seeded through SHA-256, so a regenerated post shows the frame that was
    approved rather than a different one.
    """
    first = screenshot_for(4242, "ginrummysuper")
    assert first == screenshot_for(4242, "ginrummysuper")


def test_an_asset_with_no_block_is_not_configured_rather_than_broken():
    """
    "This asset shows no screen" and "this asset shows a screen and has nothing
    to put on it" are different states with different fixes, and only the second
    is a gap.

    Checked against an asset that HAS no record, because all three live assets
    now declare a block -- clickbid gained one on 2026-09-20 when the operator
    supplied creatives for it, which is the whole point of the block being
    config rather than code.
    """
    assert gameplay_config("no-such-asset") is None
    with pytest.raises(GameplayUnavailable):
        screenshots_for("no-such-asset")


@pytest.mark.parametrize("slug", ["ginrummysuper", "word-match"])
def test_both_games_have_landscape_captures(slug):
    """
    The operator's own captures, checked as the evidence they are.

    Every one is 2048x945 -- 2.17:1 -- which is what a modern phone held
    HORIZONTALLY produces. That measurement is the reason for the landscape
    rule rather than a restatement of it, and it holds for both games.

    Word Match's arrived on 2026-09-20 while this module was being built; until
    they did, the asset refused by name rather than falling back to inventing a
    screen, which is the behaviour a future empty folder still gets.
    """
    shots = screenshots_for(slug)
    assert len(shots) >= 8, f"{slug} has only {len(shots)} captures"
    for path in shots:
        with Image.open(path) as image:
            assert image.width > image.height, f"{path.name} is not landscape"
            assert image.width / image.height > 2.0, (
                f"{path.name} is {image.width}x{image.height}; a phone held "
                f"horizontally gives about 2.17:1"
            )


# ---------------------------------------------------------------------------
# 5. ClickBid: creatives with MEANING, and a link the caption must repeat
# ---------------------------------------------------------------------------


def test_every_clickbid_creative_carries_a_description_written_from_the_image():
    """
    "first understand the content of the image so the post copy will be
    relevant to it."

    A folder of PNGs tells a copywriter nothing. A caption written beside
    "Screenshot 2026-09-20 111243.png" is written blind and would talk about
    earning money next to a picture of a loyalty tier -- so every entry carries
    a description, and every described file exists.
    """
    from generation.gameplay import manifest_for

    entries = manifest_for("clickbid")
    assert len(entries) >= 14, entries
    for creative in entries:
        assert creative.path.is_file(), f"{creative.path} is described but absent"
        assert len(creative.description) > 40, (
            f"{creative.shows} has no real description; the copywriter would be "
            f"writing blind"
        )
        assert creative.shows, creative.path.name


def test_the_refer_a_friend_creative_requires_its_own_link_in_the_caption():
    """
    THE OPERATOR'S EXPLICIT INSTRUCTION, 2026-09-20: "if you are using the refer
    a friend image there, you have to include in the text the actual referral
    link that shows in the image."

    The link is PRINTED IN THE PICTURE, so a post carrying the image without it
    shows somebody a link they can read and cannot click. Enforced before the
    render is composited, and the required string is the one really in the
    image -- read off it, not invented.
    """
    from generation.gameplay import manifest_for

    referral = next(
        c for c in manifest_for("clickbid") if c.shows == "refer_a_friend"
    )
    assert referral.must_include == ("https://clickbid.io/r/CB-16798BFE",)
    assert referral.missing_from("Refer a friend and get $1.") == (
        "https://clickbid.io/r/CB-16798BFE",
    )
    assert referral.missing_from(
        "Share it: https://clickbid.io/r/CB-16798BFE and you both win."
    ) == ()
    assert referral.missing_from(None) == referral.must_include


def test_clickbid_is_held_to_the_opposite_rule_not_to_no_rule():
    """
    An earlier reading of this had ClickBid unconstrained. The operator
    corrected it on 2026-09-20 -- "click bid always uses the phone in vertical"
    -- and the recording corroborates it at 384x848 against the games' 848x384.

    So it is not "no rule", it is the OPPOSITE rule, enforced just as hard.
    """
    from generation.gameplay import gameplay_config

    assert gameplay_config("clickbid").phone_orientation == "portrait"
    assert gameplay_config("ginrummysuper").phone_orientation == "landscape"
    assert gameplay_config("word-match").phone_orientation == "landscape"


def test_a_wide_page_section_asks_for_a_wide_surface():
    """
    MEASURED FROM THE CREATIVES THEMSELVES. ClickBid's page sections run 1.15:1
    to 5.75:1 -- strips cut from a desktop layout. Contained on a portrait phone
    a 4.94:1 strip is an unreadable sliver between two black bands, which is a
    worse advertisement than no screen at all. The offer tiles are 0.80-0.99 and
    belong in a hand.
    """
    from generation.gameplay import manifest_for

    by_name = {c.shows: c for c in manifest_for("clickbid")}
    assert by_name["refer_a_friend"].suits_surface == "desktop"
    assert by_name["popular_offers_live_feed"].suits_surface == "desktop"
    assert by_name["offer_beast_go"].suits_surface == "phone"
    # An explicit declaration always wins over the ratio: this creative says
    # "You're on a computer" in its own copy, which no aspect ratio knows.
    assert by_name["add_the_pass_steps"].surface == "desktop"


def test_a_fragment_is_contained_rather_than_stretched(tmp_path):
    """
    Warping a 4.94:1 strip across a 16:10 screen would show a ClickBid nobody
    has ever seen -- the same failure as inventing one. Contained, the fragment
    keeps its proportions and the padding is its own background colour, so it
    reads as more of the page.
    """
    from generation.gameplay import manifest_for

    referral = next(
        c for c in manifest_for("clickbid") if c.shows == "refer_a_friend"
    )
    with Image.open(referral.path) as source:
        source_aspect = source.width / source.height

    quad = [(120, 450), (960, 450), (960, 980), (120, 980)]
    scene = scene_with_screen(tmp_path, quad, name="laptop.jpg")
    out = place_gameplay(
        scene, referral.path, tmp_path / "out.jpg", require_orientation=None, fit="contain"
    )
    placed = np.asarray(Image.open(out).convert("RGB"))

    # The strip keeps its shape: its own background pads above and below it, so
    # the screen's vertical middle carries content and its top band does not.
    assert source_aspect > 4, "this test is about a WIDE fragment"
    middle = placed[700:740, 200:900].astype(int)
    top_band = placed[470:500, 200:900].astype(int)
    assert middle.std() > top_band.std(), (
        "the fragment appears stretched to fill -- the padded bands should be "
        "flatter than the content"
    )


def test_no_key_colour_survives_around_the_edge_of_a_placed_screen(tmp_path):
    """
    The key's outer rim is antialiased against the bezel, so those pixels are
    half magenta, fail the chroma test, and `np.where` leaves them -- drawing a
    magenta HAIRLINE around the finished screen. Growing the mask covers it.
    """
    quad = [(150, 500), (930, 500), (930, 860), (150, 860)]
    scene = scene_with_screen(tmp_path, quad, name="rim.jpg")
    out = place_gameplay(scene, corner_pattern(tmp_path), tmp_path / "out.jpg")
    assert not _key_mask(np.asarray(Image.open(out).convert("RGB"))).any(), (
        "key colour survived in the output -- a magenta hairline will publish"
    )


# ---------------------------------------------------------------------------
# 6. Orientation is a THREE-WAY rule, and it points both ways
# ---------------------------------------------------------------------------


def test_each_product_enforces_the_way_it_is_actually_held():
    """
    Operator, 2026-09-20: "unlike gin rummy super and word match which use the
    phone horizontally ... click bid always uses the phone in vertical."

    Both directions are refusals. A single "landscape or nothing" flag could
    express the games' rule and not ClickBid's, so the rule is three-way --
    landscape, portrait, or none stated.

    The last column is why it is resolved per SURFACE rather than per asset:
    ClickBid's page sections are 5.75:1 strips from a desktop layout, and a
    laptop screen is landscape whatever the phone rule says.
    """
    from generation.gameplay import gameplay_config

    assert gameplay_config("ginrummysuper").required_orientation("phone") == "landscape"
    assert gameplay_config("word-match").required_orientation("phone") == "landscape"
    assert gameplay_config("clickbid").required_orientation("phone") == "portrait"
    assert gameplay_config("clickbid").required_orientation("desktop") == "landscape"


def test_a_landscape_phone_is_refused_for_a_portrait_product(tmp_path):
    """The check really does point the other way, not just report it."""
    landscape = [(150, 500), (930, 500), (930, 860), (150, 860)]
    scene = scene_with_screen(tmp_path, landscape, name="wrongway.jpg")
    with pytest.raises(ScreenWrongOrientation) as refusal:
        place_gameplay(
            scene,
            corner_pattern(tmp_path),
            tmp_path / "out.jpg",
            require_orientation="portrait",
        )
    assert "portrait" in str(refusal.value)


# ---------------------------------------------------------------------------
# 7. The recordings, and the seconds of them nobody may publish
# ---------------------------------------------------------------------------


def test_every_asset_has_a_screen_recording():
    """The operator supplied one per project on 2026-09-20."""
    from generation.gameplay_video import recording_for

    for slug in ("ginrummysuper", "word-match", "clickbid"):
        assert recording_for(1, slug) is not None, slug


def test_the_unapproved_recordings_can_never_be_selected():
    """
    THE MOST IMPORTANT TEST IN THIS FILE.

    The operator dropped four more recordings into the folders on 2026-09-20.
    Two of them are PAID PRIZE WHEELS -- "SPIN TO WIN", a "FREE SPIN" badge,
    spins priced $0.99 to $99.99, wheels labelled WIN UP TO 600,000. Word
    Match's `never_say` bans the literal phrase "free spin" and "One more spin";
    Gin Rummy Super must never imply "wagering, betting, staking" or that it is
    a casino.

    Nothing about a FILENAME says what is inside it, so selection reads the
    REVIEW rather than the folder. Before this, adding a file made it publishable
    the same minute.
    """
    from generation.gameplay import gameplay_config
    from generation.gameplay_video import recording_for

    banned = {
        # Re-reviewed 2026-10-04 after the operator replaced every recording:
        # gin6 is a video poker table with a paytable and TOTAL BET.
        "ginrummysuper": {"gin6.mp4"},
        # "spin the wheel.mp4" was deleted by the operator 2026-10-07; the
        # emote file is the refused recording still on disk.
        "word-match": {"emotes library how to use.mp4"},
    }
    for slug, forbidden in banned.items():
        config = gameplay_config(slug)
        folder = config.directory / "video"
        present = {p.name for p in folder.iterdir() if p.suffix.lower() == ".mp4"}
        assert forbidden <= present, (
            f"{slug}: this test names files that are no longer there; re-review "
            f"rather than deleting the assertion"
        )
        # Reviewed-and-rejected files carry no window...
        approved_files = {segment.file for segment in config.video_segments}
        for name in forbidden:
            assert name not in approved_files, name
        # ...and are therefore never chosen, over a wide spread of items.
        chosen = {
            recording_for(item, slug).name
            for item in range(1, 200)
            if recording_for(item, slug) is not None
        }
        assert not (chosen & forbidden), f"{slug} can still pick {chosen & forbidden}"


def test_a_window_must_have_both_ends_or_it_is_not_a_window():
    """
    A half-written range read as "from there to the end of the file" would
    publish the part nobody had got to -- which is the material a window exists
    to exclude. Dropped instead, which leaves the file unreviewed, which
    refuses.
    """
    from generation.gameplay import _segments

    one = _segments([{"file": "a.mp4", "usable_from": 1, "usable_to": 5}])
    assert [(s.file, s.start, s.end) for s in one] == [("a.mp4", 1.0, 5.0)]
    assert _segments([{"file": "a.mp4", "usable_from": 1}]) == ()
    assert _segments([{"file": "a.mp4", "usable_to": 5}]) == ()
    # An entry with no window at all is how a REJECTED file is recorded, with
    # its reason beside it in the yaml.
    assert _segments([{"file": "a.mp4", "rejected": "paid prize wheel"}]) == ()

    # SPLIT form: one file, several approved stretches -- which is what turns
    # an 88-second tutorial into four reels.
    split = _segments([{
        "file": "t.mp4",
        "segments": [
            {"usable_from": 2, "usable_to": 22, "shows": "the rules card"},
            {"usable_from": 22, "usable_to": 44},
        ],
    }])
    assert [(s.start, s.end) for s in split] == [(2.0, 22.0), (22.0, 44.0)]
    assert split[0].shows == "the rules card"


def test_gin_rummy_has_no_approved_window_and_therefore_refuses(tmp_path):
    """
    THE FINDING THIS ENCODES, and it is a compliance one rather than a technical
    one. Gin Rummy Super's recording carries a VIDEO POKER paytable -- Royal
    Flush down to Jacks or Better -- with "TOTAL BET 500" on screen, and later a
    store of flash sales.

    That asset's own `gambling_positioning.must_never_imply` reads "wagering,
    betting, staking, or 'the house'" and "that GRS is a casino". Publishing
    those seconds as the content of its own advert would breach the brand's
    rules from inside the product, on the one asset with a
    `gambling_positioning_violation` gate.

    So a recording with no reviewed window REFUSES. Defaulting to "use the whole
    thing" would have shipped the paytable, and that default is what this test
    exists to prevent from ever being added.

    DELETE THIS TEST when the operator names a window -- and read the paytable
    note in `config/assets/ginrummysuper.yaml` before doing so.
    """
    from generation.gameplay import gameplay_config
    from generation.gameplay_video import RecordingNotReviewed, place_gameplay_clip

    config = gameplay_config("ginrummysuper")
    rejected = config.directory / "video" / "gin6.mp4"  # video poker
    assert config.window_for(rejected) is None
    with pytest.raises(RecordingNotReviewed):
        place_gameplay_clip(
            tmp_path / "any.mp4", rejected, tmp_path / "out.mp4", window=None
        )


def test_every_reviewed_window_sits_inside_its_own_recording():
    """
    A window running past the end of its file would loop back into the material
    it was drawn to exclude -- for `intro of the game.mp4` that is the staked
    entry lobby the window exists to skip, and the loop is deliberate (a clip
    longer than the window would otherwise end on a frozen frame).

    Checked against every approved window on every asset, by probing the real
    file, so a typo in a number is caught here rather than in a post.
    """
    import json
    import subprocess

    from ops.install_ffmpeg import FFPROBE

    from generation.gameplay import gameplay_config

    checked = 0
    for slug in ("ginrummysuper", "word-match", "clickbid"):
        config = gameplay_config(slug)
        assert config.video_segments, f"{slug} should have a reviewed segment"
        for segment in config.video_segments:
            name, start, end = segment.file, segment.start, segment.end
            path = config.directory / "video" / name
            assert path.is_file(), f"{slug} approves {name}, which is not there"
            probe = subprocess.run(
                [
                    str(FFPROBE), "-v", "error", "-show_entries",
                    "format=duration", "-of", "json", str(path),
                ],
                capture_output=True, text=True, timeout=120,
            )
            duration = float(json.loads(probe.stdout)["format"]["duration"])
            assert 0 <= start < end <= duration + 0.5, (
                f"{slug}/{name}: window ({start}, {end}) is not inside a "
                f"{duration:.1f}s recording"
            )
            checked += 1
    assert checked >= 5, f"only {checked} windows checked; expected every asset's"


# ---------------------------------------------------------------------------
# 8. Editing the footage: more posts from the same recordings
# ---------------------------------------------------------------------------


def test_one_tutorial_becomes_several_distinct_posts():
    """
    Operator, 2026-09-20: "you can edit, split and clip these video to create
    more videos from short clips of them."

    An 88-second tutorial is not one post -- it is the rules card, then melds,
    then deadwood, then the finish -- and keying the review by FILE allowed only
    one of them. Selection now spreads across segments, so four approved
    recordings carry ten distinct posts instead of four.
    """
    from generation.gameplay import gameplay_config
    from generation.gameplay_video import segment_for

    config = gameplay_config("ginrummysuper")
    # The 2026-09-20 tutorial was replaced on 2026-10-04 by gin1..gin6; the two
    # long table recordings are each split into two reviewed windows.
    tutorial = config.segments_for(pathlib.Path("gin1.mp4")) + config.segments_for(
        pathlib.Path("gin2.mp4")
    )
    assert len(tutorial) >= 4, "the long recordings should be split"
    # Every segment says what it shows, because the copywriter is briefed from
    # it -- a caption written beside "segment 3" is written blind.
    for segment in tutorial:
        assert len(segment.shows) > 20, segment.key

    picked = {segment_for(item, "ginrummysuper").key for item in range(1, 60)}
    assert len(picked) >= 4, f"selection is not spreading across segments: {picked}"


def test_segments_of_one_file_do_not_overlap():
    """
    Overlapping segments would publish the same seconds twice under different
    descriptions -- two posts claiming to teach different things while showing
    the same footage, which `phash` would then refuse as a duplicate.
    """
    from collections import defaultdict

    from generation.gameplay import gameplay_config

    for slug in ("ginrummysuper", "word-match", "clickbid"):
        by_file = defaultdict(list)
        for segment in gameplay_config(slug).video_segments:
            by_file[segment.file].append((segment.start, segment.end))
        for name, spans in by_file.items():
            spans.sort()
            for (_, first_end), (second_start, _) in zip(spans, spans[1:]):
                assert second_start >= first_end, (
                    f"{slug}/{name}: segments overlap at {first_end}/{second_start}"
                )


def test_a_hook_too_wide_for_the_frame_is_wrapped_not_clipped():
    """
    `drawtext` neither wraps nor clips: a line wider than the frame runs off
    both edges, and the first reel this system cut lost the first and last words
    of its hook exactly that way.

    Measured with the REAL font at the REAL size, because a display face's
    advance widths are its own business -- a characters-per-line guess is wrong
    for the face that actually ships.
    """
    from generation.brand_kit import load_brand_kit
    from generation.gameplay_video import _wrap_to_width

    kit = load_brand_kit("ginrummysuper")
    long_hook = "Knock with deadwood under 10 and you win the hand outright"
    wrapped = _wrap_to_width(
        long_hook, font_path=kit.font_path, size=80, max_width=950
    )
    assert "\n" in wrapped, "a hook this long must wrap"
    assert wrapped.replace("\n", " ") == long_hook, "wrapping must not lose words"

    # A short one is left alone rather than broken for the sake of it.
    assert "\n" not in _wrap_to_width(
        "Knock under 10.", font_path=kit.font_path, size=80, max_width=950
    )


# ---------------------------------------------------------------------------
# Refused stills (2026-09-22)
# ---------------------------------------------------------------------------
#
# `ac65b4c` reviewed the VIDEO recordings per file on 2026-09-20 and refused
# ginrummysuper's `spin the wheel how to use.mp4` ("the most casino-like
# surface in the product, on the one asset whose whole regulatory position is
# that it is not a casino") and `game intro.mp4` ("the video poker paytable").
#
# The STILL lane never got that review. Measured over 400 items before this
# fix, all eight of ginrummysuper's screenshots were selectable at roughly
# equal odds -- including a screenshot of that same prize wheel (~13%) and a
# video poker table with a "TOTAL BET" stepper (~12%). The refusal existed for
# the moving picture and not for the frame.


REFUSED_STILLS = {
    "ginrummysuper": [
        "REFUSED_minigame_spin_to_win_prize_wheels.jpeg",        # spin-to-win wheels
        "REFUSED_minigame_video_poker_total_bet.jpeg",    # video poker, TOTAL BET
        "REFUSED_lobby_rooms_coin_entry_tiers.jpeg",    # staked lobby tiers
        "REFUSED_daily_gift_streak_bonus_modal.jpeg",    # daily gift streak
        "REFUSED_daily_gift_seven_day_ladder.jpeg",    # daily gift ladder
        # Reviewed 2026-10-07: eight monetisation / casino screens the operator added.
        "REFUSED_offer_vip_club_special_gift.png",
        "REFUSED_offer_pick_a_card_win_big.png",
        "REFUSED_offer_royal_fortune_jqk_cards.png",
        "REFUSED_offer_royal_treasure_chest_coins.png",
        "REFUSED_minigames_scratch_and_win_casino_tiles.png",
        "REFUSED_challenges_lobby_vip_casino_city.png",
        "REFUSED_missions_daily_weekly_coin_rewards.png",
        "REFUSED_store_bundles_frenzy_sale_prices.png",
    ],
    "word-match": [
        "WhatsApp Image 2026-09-20 at 10.52.566.jpeg",       # staked lobby tiers
        "WhatsApp Image 2026-09-20 at 10.52.574.jpeg",       # lone coin frame
    ],
}


@pytest.mark.parametrize("slug", sorted(REFUSED_STILLS))
def test_a_refused_still_is_never_selected_by_the_manifest(slug):
    """
    200 items, and not one of them may land on a refused file. The manifest
    LISTS them -- so the refusal is a decision with a reason rather than a gap
    -- which is exactly why the loader has to skip them.
    """
    from generation import gameplay

    refused = set(REFUSED_STILLS[slug])
    for item_id in range(200):
        chosen = gameplay.creative_for(item_id, slug)
        assert chosen is not None, f"{slug} lost its manifest"
        assert chosen.path.name not in refused, (
            f"item {item_id} selected refused still {chosen.path.name!r}"
        )


@pytest.mark.parametrize("slug", sorted(REFUSED_STILLS))
def test_the_folder_fallback_honours_the_same_refusals(slug):
    """
    THE HOLE THIS CLOSES. `creative_for` reads the manifest and
    `screenshot_for` reads the FOLDER, and the folder is the operator's drop
    box. `pipeline` prefers the manifest, so this branch should not run -- but
    "should not run" is a property of today's call graph, and the failure it
    would produce is a casino surface on a card game's feed.
    """
    from generation import gameplay

    refused = set(REFUSED_STILLS[slug])
    for item_id in range(200):
        assert gameplay.screenshot_for(item_id, slug).name not in refused


@pytest.mark.parametrize("slug", sorted(REFUSED_STILLS))
def test_every_refusal_carries_a_reason(slug):
    """
    A bare `rejected: true` would exclude the file and teach the next reader
    nothing, and they would be right to wonder whether it was a mistake. Every
    refusal is prose, and long enough to be an argument.
    """
    import yaml

    from generation.gameplay import MANIFEST_DIR

    parsed = yaml.safe_load(
        (MANIFEST_DIR / f"{slug}.yaml").read_text(encoding="utf-8")
    )
    rejected = [e for e in parsed["creatives"] if e.get("rejected")]
    assert {e["file"] for e in rejected} == set(REFUSED_STILLS[slug])
    for entry in rejected:
        assert len(str(entry["rejected"]).split()) >= 20, (
            f"{entry['file']}: a refusal with no argument behind it"
        )


@pytest.mark.parametrize("slug", ["ginrummysuper", "word-match", "clickbid"])
def test_every_approved_still_describes_what_it_shows(slug):
    """
    `description` is the load-bearing field: it is what reaches the copywriter,
    and it is the whole reason clickbid's copy knows what is on the screen
    while the other two assets' copy was written blind until today.
    """
    from generation import gameplay

    entries = gameplay.manifest_for(slug)
    assert entries, f"{slug} has no manifest"
    for creative in entries:
        assert creative.shows, f"{slug}: a creative with no `shows` key"
        assert len(creative.description.split()) >= 15, (
            f"{slug}/{creative.shows}: description too thin to brief a caption"
        )


# ---------------------------------------------------------------------------
# The key and the flag must agree (2026-09-22)
# ---------------------------------------------------------------------------
#
# The art-direction charter asks for two things in one sentence -- "Set
# `shows_gameplay: true` and describe the phone's screen as A FLAT, EVENLY LIT
# MAGENTA FIELD WITH NOTHING ON IT" -- and nothing but that sentence held them
# together. The model wrote the key into four consecutive ginrummysuper prompts
# and left the boolean false. `place_gameplay` runs on the FLAG, so the key was
# never filled, and item 88 published to Instagram and Facebook showing a blank
# magenta rectangle where the game should be.


@pytest.mark.parametrize(
    "prompt",
    [
        # The exact phrasings the charter asks for, and the ones that shipped.
        "The phone screen is a flat, evenly lit magenta field with nothing on it.",
        "the screen is a flat, evenly lit magenta field with nothing on it, faint glare",
        "Both hands hold a phone horizontally; the screen is a flat magenta field.",
        "a magenta screen with a soft band of lamp glare across it",
    ],
)
def test_a_keyed_prompt_is_recognised(prompt):
    from generation import gameplay

    assert gameplay.prompt_directs_the_key(prompt) is True


@pytest.mark.parametrize(
    "prompt",
    [
        # Magenta is a legitimate colour for things that are not screens. A bare
        # "magenta" test would turn each of these into a gameplay scene and send
        # `place_gameplay` looking for a key that is not there.
        "a woman in a magenta sweater deals a hand at a kitchen table",
        "a magenta neon sign glows above the bar",
        "magenta bougainvillea spills over the wall behind the table",
        "a worn oak table, warm lamp light, a fanned deck of cards",
        "",
        None,
    ],
)
def test_an_unkeyed_prompt_is_not_mistaken_for_one(prompt):
    from generation import gameplay

    assert gameplay.prompt_directs_the_key(prompt) is False


def test_the_shipped_prompt_that_caused_the_incident_is_caught():
    """
    Item 90's real prompt, verbatim from `generation_jobs.request_json`. It
    described the key, carried `shows_gameplay` false, and rendered a blank
    magenta phone that passed every gate.
    """
    from generation import gameplay

    shipped = (
        "in worn gold wedding band, short unpainted nails, a cardigan sleeve "
        "pushed back. The phone screen is a flat, evenly lit magenta field with "
        "nothing on it, a soft band of lamp glare across it. Below: a scuffed "
        "wooden kitchen table at night in warm lamp light"
    )
    assert gameplay.prompt_directs_the_key(shipped) is True


def test_the_video_lane_keeps_its_scene_in_clip_prompts():
    """
    THE GAP IN THE FIRST FIX, found an hour after shipping it.

    A still carries one `scene_prompt`; a video carries `clip_prompts`, one per
    shot, and `scene_prompt` is not what reaches the model. Item 89 had FOUR of
    six clips describing the key with `shows_gameplay` false -- four shots of a
    blank magenta phone -- and a `scene_prompt`-only test called it clean.

    The gates cannot cover this: `qa_gates.video_still` reduces the cut to ONE
    frame, and item 89's was a physical card table with no phone in it.
    """
    from generation import gameplay

    scene = "a worn oak table at night, warm lamp light, a fanned deck of cards"
    clips = [
        scene,
        "hands hold a phone horizontally; the screen is a flat, evenly lit "
        "magenta field with nothing on it",
        "a thumb slides across the magenta screen, glare tracking with it",
        "the deck is squared on the table",
    ]

    # The scene alone looks innocent -- which is precisely how this was missed.
    assert gameplay.prompt_directs_the_key(scene) is False
    # Any clip describing the key means the cut has one in it.
    assert any(gameplay.prompt_directs_the_key(c) for c in clips) is True
    assert sum(gameplay.prompt_directs_the_key(c) for c in clips) == 2


# ---------------------------------------------------------------------------
# The pixels decide, and the answer is a repair (2026-09-22, operator-directed)
# ---------------------------------------------------------------------------
#
# The operator's framing: "instead of just blocking wrong posts, I want it to
# send it for fixing accordingly." The fix for an unfilled screen is to fill it,
# and everything the filling needs -- the capture, the manifest, the placement
# -- is local. No model call, no credits.


def _keyed_scene(path, *, fraction=0.25, size=(400, 300)):
    """A render with a key-coloured rectangle covering `fraction` of the frame."""
    from PIL import Image

    from generation.gameplay import GAMEPLAY_KEY_HEX

    img = Image.new("RGB", size, (30, 40, 30))
    w, h = size
    box_w = int((w * h * fraction) ** 0.5 * (w / h) ** 0.5)
    box_h = int((w * h * fraction) / max(box_w, 1))
    key = Image.new("RGB", (box_w, box_h), GAMEPLAY_KEY_HEX)
    img.paste(key, ((w - box_w) // 2, (h - box_h) // 2))
    img.save(path)
    return path


def test_a_render_with_a_key_screen_is_detected(tmp_path):
    """
    THE ASSERTION THAT WOULD HAVE STOPPED ITEM 88 REACHING INSTAGRAM. The flag
    said no gameplay; the pixels say otherwise, and the pixels are the render.
    """
    from generation import gameplay

    scene = _keyed_scene(tmp_path / "keyed.png")
    assert gameplay.has_key_screen(scene) is True


def test_a_render_with_no_key_screen_is_left_alone(tmp_path):
    """
    The false-positive direction, which matters as much: a scene with no keyed
    screen must not be sent down the gameplay lane, where `place_gameplay`
    would raise `ScreenNotFound` and cost a paid render.
    """
    from PIL import Image

    from generation import gameplay

    plain = tmp_path / "plain.png"
    Image.new("RGB", (400, 300), (120, 90, 60)).save(plain)
    assert gameplay.has_key_screen(plain) is False


def test_a_speck_of_magenta_is_not_a_screen(tmp_path):
    """
    `MIN_SCREEN_FRACTION` is the same floor `place_gameplay` uses, so a scene
    this detector accepts is one the placement accepts. A magenta detail -- a
    neon sign, a flower -- must not become a phone.
    """
    from generation import gameplay

    speck = _keyed_scene(tmp_path / "speck.png", fraction=0.0005)
    assert gameplay.has_key_screen(speck) is False


def test_an_unreadable_file_never_aborts_the_variant(tmp_path):
    """
    A detector that raises inside the pipeline it guards is a worse failure
    than the one it detects. It falls back to the flag, which is where the
    caller already was.
    """
    from generation import gameplay

    broken = tmp_path / "not-an-image.mp4"
    broken.write_bytes(b"\x00\x01\x02 definitely not a PNG")
    assert gameplay.has_key_screen(broken) is False
    assert gameplay.has_key_screen(tmp_path / "does-not-exist.png") is False


# ---------------------------------------------------------------------------
# 11. A PARTIALLY keyed screen -- the Oliver VIP defects of 2026-10-19..22
# ---------------------------------------------------------------------------
#
# Items 517 and 518 published to Oliver's page, and 620-622 were queued, with
# real gameplay covering only PART of the phone and a purple or lavender field
# left beside or above it. The model rendered the key unevenly -- one half pure
# magenta, the other a lighter lavender, or a glare band across the middle --
# and the strict mask found only one piece. The corners were fitted to that
# piece, so the capture was also squeezed into it: the "distorted image" the
# operator reported is the same defect as the purple.

#: A lighter, lavender rendering of the key: the hue is intact, the spread
#: (min(r,b) - g = 60) is below the strict floor of 80.
LAVENDER = (200, 140, 230)


def _relaxed_key_left(out, quad) -> float:
    """Fraction of the screen quad still showing a relaxed key colour."""
    from generation.gameplay import _relaxed_key_mask

    pixels = np.asarray(Image.open(out).convert("RGB"))
    area = Image.new("L", (pixels.shape[1], pixels.shape[0]), 0)
    ImageDraw.Draw(area).polygon(quad, fill=255)
    inside = np.asarray(area) > 0
    return float((_relaxed_key_mask(pixels) & inside).sum()) / float(inside.sum())


def test_a_two_tone_key_is_filled_across_the_whole_screen(tmp_path):
    """Item 517: left half magenta, right half lavender. Both halves are screen."""
    quad = [(150, 500), (930, 500), (930, 860), (150, 860)]
    image = Image.new("RGB", (1080, 1350), (90, 80, 70))
    draw = ImageDraw.Draw(image)
    draw.polygon(quad, fill=GAMEPLAY_KEY)
    draw.rectangle((540, 500, 930, 860), fill=LAVENDER)
    scene = tmp_path / "two-tone.jpg"
    image.save(scene)

    out = place_gameplay(scene, corner_pattern(tmp_path), tmp_path / "out.jpg")
    placed = np.asarray(Image.open(out).convert("RGB")).astype(int)

    assert _relaxed_key_left(out, quad) < 0.01, "a lavender half of the screen shipped"
    # The capture spans the WHOLE screen, not the magenta half: its top-right
    # corner colour must be at the screen's top-right.
    got = sample_near(placed, quad, 1)
    assert max(abs(int(g) - w) for g, w in zip(got, CORNERS["top_right"])) < 70, (
        f"top-right of the screen shows {tuple(int(c) for c in got)} -- the capture "
        f"was squeezed into the magenta half"
    )


def test_a_lighter_patch_touching_the_key_is_screen_too(tmp_path):
    """Item 620: a pink shape left on an otherwise placed screen."""
    quad = [(150, 500), (930, 500), (930, 860), (150, 860)]
    image = Image.new("RGB", (1080, 1350), (90, 80, 70))
    draw = ImageDraw.Draw(image)
    draw.polygon(quad, fill=GAMEPLAY_KEY)
    draw.ellipse((400, 700, 520, 860), fill=(215, 130, 205))
    scene = tmp_path / "patch.jpg"
    image.save(scene)

    out = place_gameplay(scene, corner_pattern(tmp_path), tmp_path / "out.jpg")
    assert _relaxed_key_left(out, quad) < 0.01, "a pink patch survived on the screen"


def test_a_screen_split_by_a_band_is_refused_not_half_filled(tmp_path):
    """
    Item 518: a warm glare band right across the screen splits the key in two.
    Filling one piece squeezes the capture into it and leaves the other purple;
    there is no correct single placement, so the render is refused and re-rolled.
    """
    from generation.gameplay import ScreenPartiallyKeyed

    image = Image.new("RGB", (1080, 1350), (90, 80, 70))
    draw = ImageDraw.Draw(image)
    draw.polygon([(150, 500), (930, 500), (930, 860), (150, 860)], fill=GAMEPLAY_KEY)
    draw.rectangle((150, 640, 930, 700), fill=(230, 180, 140))
    scene = tmp_path / "split.jpg"
    image.save(scene)

    with pytest.raises(ScreenPartiallyKeyed):
        place_gameplay(scene, corner_pattern(tmp_path), tmp_path / "out.jpg")


def test_a_partial_screen_is_still_a_screen_not_found_to_the_pipeline():
    """
    The refusal must ride the pipeline's EXISTING re-roll path, which catches
    `ScreenNotFound` -- a new exception type the pipeline does not catch would
    kill the stage instead of re-rolling the render.
    """
    from generation.gameplay import ScreenPartiallyKeyed

    assert issubclass(ScreenPartiallyKeyed, ScreenNotFound)


def test_a_thumb_over_the_screen_is_not_a_partial_key(tmp_path):
    """A hand covering a corner of a fully keyed screen must still place."""
    quad = [(150, 500), (930, 500), (930, 860), (150, 860)]
    image = Image.new("RGB", (1080, 1350), (90, 80, 70))
    draw = ImageDraw.Draw(image)
    draw.polygon(quad, fill=GAMEPLAY_KEY)
    draw.ellipse((820, 760, 1000, 920), fill=(205, 160, 135))  # skin
    scene = tmp_path / "thumb.jpg"
    image.save(scene)

    out = place_gameplay(scene, corner_pattern(tmp_path), tmp_path / "out.jpg")
    assert _relaxed_key_left(out, quad) < 0.01
