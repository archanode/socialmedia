"""
The brand kit loader: incompleteness is typed, enumerated, and never silent.

The failure this file exists to prevent
-----------------------------------------
Not "the loader crashes". The opposite: a loader that SUCCEEDS with a default
typeface when the brand font is missing. Every image renders, nothing errors,
and the output is off-brand in a way only a human holding a style guide would
catch -- by which point it is published. REQ-025's argument for compositing is
that text appears in the brand's own face; a silent fallback throws that away
while every function still returns success.

So the tests below are mostly about the SHAPE of the refusal. The exception has
to name what is absent, because that list is the delivery request the operator
works from, and a list generated from the code cannot drift from what the code
looks for.
"""

from __future__ import annotations

import pathlib

import pytest

from generation.brand_kit import (
    DEFAULT_KIT_ROOT,
    REQUIRED_ENTRIES,
    BrandKit,
    BrandKitIncomplete,
    BrandKitUnreadable,
    load_brand_kit,
    palette_from_asset_record,
)

FIXTURE_KIT = pathlib.Path(__file__).parent / "fixtures" / "generation" / "brandkit"


@pytest.fixture()
def kit_root(tmp_path) -> pathlib.Path:
    """A root containing one COMPLETE kit, copied from the committed fixture."""
    import shutil

    root = tmp_path / "brand"
    shutil.copytree(FIXTURE_KIT, root / "ginrummysuper")
    return root


# ---------------------------------------------------------------------------
# 1. A complete kit loads
# ---------------------------------------------------------------------------


def test_a_complete_kit_loads_every_entry(kit_root):
    kit = load_brand_kit("ginrummysuper", root=kit_root)

    assert kit.logo_path.name == "logo.png"
    assert kit.font_path.name == "headline.otf"
    assert kit.body_font_path.name == "body.otf"
    assert kit.palette["headline"] == "#FFFFFF"
    assert kit.palette["cta"] == "#7AE830"
    assert kit.loaded_from_disk is True


def test_the_loaded_fonts_are_real_and_openable(kit_root):
    """
    A path that exists is not a font. The delivered file could be a renamed PNG,
    a Git LFS pointer, or a zero-byte placeholder -- all of which pass an
    `is_file()` check and fail at render time, deep inside Pillow, on the first
    real generation.
    """
    from PIL import ImageFont

    kit = load_brand_kit("ginrummysuper", root=kit_root)
    for path in (kit.font_path, kit.body_font_path):
        font = ImageFont.truetype(str(path), size=32)
        assert font.getlength("Deal yourself in") > 0


def test_the_logo_carries_a_real_alpha_channel(kit_root):
    """
    A logo without transparency pastes as an opaque rectangle over the artwork.
    That is a visible defect, but it is visible only to someone looking at the
    output, so it is worth catching at load time.
    """
    from PIL import Image

    kit = load_brand_kit("ginrummysuper", root=kit_root)
    with Image.open(kit.logo_path) as logo:
        assert logo.mode == "RGBA"
        assert logo.getchannel("A").getextrema()[0] == 0, (
            "the alpha channel exists but is fully opaque -- no transparency"
        )


# ---------------------------------------------------------------------------
# 2. Incompleteness is typed and ENUMERATED
# ---------------------------------------------------------------------------


def test_a_missing_logo_raises_naming_exactly_that(kit_root):
    """The plan's named case: missing the logo reports exactly ['logo']."""
    (kit_root / "ginrummysuper" / "logo.png").unlink()

    with pytest.raises(BrandKitIncomplete) as excinfo:
        load_brand_kit("ginrummysuper", root=kit_root)

    assert excinfo.value.missing == ["logo"]
    assert "logo.png" in str(excinfo.value), (
        "the message must name the FILENAME the operator has to deliver, not "
        "only the abstract entry key"
    )


@pytest.mark.parametrize(
    "removed,expected",
    [
        ("fonts/headline.otf", ["headline_font"]),
        ("fonts/body.otf", ["body_font"]),
        ("brand.yaml", ["palette"]),
    ],
)
def test_each_entry_is_reported_by_its_own_name(kit_root, removed, expected):
    (kit_root / "ginrummysuper" / removed).unlink()
    with pytest.raises(BrandKitIncomplete) as excinfo:
        load_brand_kit("ginrummysuper", root=kit_root)
    assert excinfo.value.missing == expected


def test_several_missing_entries_are_all_reported_at_once(kit_root):
    """
    All of them, not the first one. A loader that reports the first missing file
    turns delivery into four round trips, and the fourth arrives a week later.
    """
    (kit_root / "ginrummysuper" / "logo.png").unlink()
    (kit_root / "ginrummysuper" / "fonts" / "body.otf").unlink()

    with pytest.raises(BrandKitIncomplete) as excinfo:
        load_brand_kit("ginrummysuper", root=kit_root)
    assert excinfo.value.missing == ["body_font", "logo"]


def test_an_absent_directory_reports_everything(kit_root):
    with pytest.raises(BrandKitIncomplete) as excinfo:
        load_brand_kit("no-such-asset", root=kit_root)
    assert excinfo.value.missing == sorted(REQUIRED_ENTRIES)


def test_the_production_directory_refuses_until_the_operator_delivers():
    """
    The OPERATOR-BLOCKED reality, handled by structure rather than by waiting.

    The loader and the layouts are fully built and fully tested against the
    committed synthetic kit. The production directory simply refuses until plan
    03-06 places the delivered files. If this test ever fails because the
    directory now exists and is complete, that is the good outcome -- delete the
    test and say so in the summary.
    """
    if (DEFAULT_KIT_ROOT / "ginrummysuper").is_dir():
        pytest.skip("the operator's kit has landed -- retire this test")
    with pytest.raises(BrandKitIncomplete) as caught:
        load_brand_kit("ginrummysuper")

    # WR-09. The default root is anchored on the repo, not on the process CWD,
    # and the refusal names the ABSOLUTE directory the code looked in.
    #
    # The relative `pathlib.Path("config/assets/brand")` this replaces was the
    # only relative path in production code. Under NSSM the service's CWD is
    # whatever `AppDirectory` says -- plausibly `C:\Windows\System32` -- so the
    # loader would find nothing and raise THIS exception, the one 03-06-PROGRESS
    # treats as the operator-delivery request. The operator would be told their
    # kit is missing while it sits in the repo, and told so against a relative
    # path that does not say where anything looked.
    assert DEFAULT_KIT_ROOT.is_absolute()
    assert str(DEFAULT_KIT_ROOT.resolve()) in str(caught.value)


# ---------------------------------------------------------------------------
# 3. Present-but-useless counts as missing
# ---------------------------------------------------------------------------


def test_a_brand_yaml_with_no_palette_is_incomplete(kit_root):
    """
    Not a partial success. An empty palette hands compositing a dict whose every
    `.color()` silently returns the hardcoded default -- which is the same
    off-brand-but-successful outcome the whole module exists to refuse, arrived
    at through a file that IS there.
    """
    (kit_root / "ginrummysuper" / "brand.yaml").write_text(
        "# delivered, but nobody filled it in\nnotes: tbd\n", encoding="utf-8"
    )
    with pytest.raises(BrandKitIncomplete) as excinfo:
        load_brand_kit("ginrummysuper", root=kit_root)
    assert excinfo.value.missing == ["palette"]


def test_an_unparseable_brand_yaml_is_incomplete_not_a_yaml_error(kit_root):
    """
    The asset record's own history is the argument: a syntax error once made the
    entire compliance file unloadable while it looked present. A YAMLError
    escaping from here would be caught by whatever generic handler is nearest
    and read as an unrelated fault.
    """
    (kit_root / "ginrummysuper" / "brand.yaml").write_text(
        'palette:\n  headline: "#FFF" / "#000"\n', encoding="utf-8"
    )
    with pytest.raises(BrandKitIncomplete):
        load_brand_kit("ginrummysuper", root=kit_root)


# ---------------------------------------------------------------------------
# 3b. Present-but-CORRUPT counts as missing too (T-03-16)
# ---------------------------------------------------------------------------
#
# The gap this section closes, and why it was worth a phase's attention:
# `load_brand_kit` checked `is_file()` and loaded only the PALETTE. So a font or
# logo that was present and broken sailed through, and the failure surfaced
# inside `compositing.composite_image` -- which runs AFTER `_submit_and_poll`
# has spent the generation credits and downloaded the bytes. The threat register
# claimed the kit check happened "before any generation spend"; for three of the
# four entries it did not. It cost real money per attempt, and it arrived at the
# state machine as a bare Pillow `OSError` rather than as a delivery request.


def _corrupt(path: pathlib.Path, payload: bytes) -> None:
    path.write_bytes(payload)


@pytest.mark.parametrize(
    "entry,relative_path",
    [
        ("headline_font", "fonts/headline.otf"),
        ("body_font", "fonts/body.otf"),
        ("logo", "logo.png"),
    ],
)
@pytest.mark.parametrize(
    "flavour,payload",
    [
        # Every one of these is a delivery accident somebody has actually had.
        ("empty", b""),
        ("lfs_pointer", b"version https://git-lfs.github.com/spec/v1\noid sha256:0\n"),
        ("wrong_format", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64),
    ],
)
def test_a_present_but_corrupt_entry_is_refused_at_LOAD_time(
    kit_root, entry, relative_path, flavour, payload
):
    """
    Nine cases, because the entry and the corruption are independent axes and a
    check written for one font tends to cover only that font.

    `BrandKitUnreadable` is asserted through its PARENT: the point of the
    subclass is that `generation_stage`'s third refusal -- which catches nothing
    and lets `BrandKitIncomplete` stop the stage -- covers this with no edit.
    """
    _corrupt(kit_root / "ginrummysuper" / relative_path, payload)

    with pytest.raises(BrandKitIncomplete) as caught:
        load_brand_kit("ginrummysuper", root=kit_root)

    assert isinstance(caught.value, BrandKitUnreadable)
    assert caught.value.missing == [entry], (
        "the entry key is the delivery request; a corrupt file is the same "
        "request as an absent one"
    )
    assert relative_path.rsplit("/", 1)[-1] in str(caught.value), (
        "the message must name the FILE the operator has to re-send"
    )
    # Not the "missing" wording: the file is right there, and sending someone to
    # look for it is the one unhelpful thing this message could do.
    assert "exists but could not be loaded" in str(caught.value)


def test_a_truncated_font_that_parses_and_renders_NOTHING_is_refused(kit_root):
    """
    The case a `truetype()`-only check passes, measured rather than imagined.

    On this machine 2026-09-05, `headline.otf` cut to half its bytes parses
    without an error, `getlength` returns a plausible 222.0, and the glyph mask
    comes back 222x0 -- the headline composites as nothing, and every function
    on the path returns success. That is the exact "off-brand render that
    succeeds" `brand_kit`'s docstring says is worse than a refusal, so a probe
    that only parsed would have been a control that passes on the failure it
    was written for.

    Mutation to check this test with: delete the `getmask` call from
    `_probe_font` and keep `truetype`. This must go red; the parametrised cases
    above must stay green.
    """
    font = kit_root / "ginrummysuper" / "fonts" / "headline.otf"
    intact = font.read_bytes()
    font.write_bytes(intact[: len(intact) // 2])

    # The premise, asserted rather than assumed -- if a Pillow upgrade starts
    # rejecting this outright, the test below is passing for a different reason
    # and somebody should know.
    from PIL import ImageFont

    parsed = ImageFont.truetype(str(font), size=32)
    assert parsed.getmask("Ag1").size[1] == 0, (
        "the premise no longer holds: this truncation now renders. Re-measure "
        "and pick a truncation that reproduces the silent-empty-glyph case."
    )

    with pytest.raises(BrandKitUnreadable) as caught:
        load_brand_kit("ginrummysuper", root=kit_root)
    assert caught.value.missing == ["headline_font"]
    assert "renders nothing" in str(caught.value)


def test_a_truncated_logo_is_refused(kit_root):
    """Truncation is the realistic corruption for a file that arrived over a
    flaky upload, and the header survives it."""
    logo = kit_root / "ginrummysuper" / "logo.png"
    intact = logo.read_bytes()
    logo.write_bytes(intact[: len(intact) // 2])

    with pytest.raises(BrandKitUnreadable) as caught:
        load_brand_kit("ginrummysuper", root=kit_root)
    assert caught.value.missing == ["logo"]


def test_the_refusal_is_catchable_as_the_type_the_stage_already_refuses_on():
    """
    Structural, not behavioural, and it is the reason for the subclass.

    `orchestrator/stages/generation_stage.py` documents `load_brand_kit` as its
    third refusal and deliberately does not catch it. A sibling exception class
    would have escaped every handler that knows about `BrandKitIncomplete` and
    reached the state machine as an unclassified fault -- which is what the
    bare `OSError` did before this fix, so shipping a NEW untyped escape while
    fixing the old one would be a lateral move.
    """
    assert issubclass(BrandKitUnreadable, BrandKitIncomplete)


def test_a_corrupt_entry_is_refused_BEFORE_the_palette_is_read(kit_root):
    """
    Ordering, because ordering is the finding.

    Position in the tick is what makes this fix worth anything: the whole
    complaint is that the font check landed after the spend. Within the loader
    the same principle applies one level down -- if the palette were parsed
    first, a kit with both a broken font and a broken palette would report the
    palette, and the operator would re-send the wrong file. Both are broken
    here; the font is what gets named.
    """
    kit = kit_root / "ginrummysuper"
    (kit / "fonts" / "headline.otf").write_bytes(b"")
    (kit / "brand.yaml").write_text("notes: tbd\n", encoding="utf-8")

    with pytest.raises(BrandKitIncomplete) as caught:
        load_brand_kit("ginrummysuper", root=kit_root)
    assert caught.value.missing == ["headline_font"]


def test_alternate_filename_spellings_are_accepted(kit_root):
    """
    `.ttf` where the fixture has `.otf`. A loader that rejects the operator's
    actual export because of an extension generates a support conversation
    instead of an image.
    """
    fonts = kit_root / "ginrummysuper" / "fonts"
    (fonts / "headline.otf").rename(fonts / "headline.ttf")
    kit = load_brand_kit("ginrummysuper", root=kit_root)
    assert kit.font_path.name == "headline.ttf"


# ---------------------------------------------------------------------------
# 4. The hand-assembled kit keeps its fallback, and says so
# ---------------------------------------------------------------------------


def test_a_hand_built_kit_still_falls_back_and_is_marked_as_not_loaded():
    """
    03-01's tracer behaviour, kept deliberately. The distinction that makes it
    safe is `loaded_from_disk`: a kit you ASSEMBLED chose its fallback, a kit you
    LOADED asked the disk and the disk answered.
    """
    kit = BrandKit(palette={"headline": "#FFFFFF"})
    assert kit.font_path is None
    assert kit.loaded_from_disk is False
    assert kit.color("headline", "#000000") == "#FFFFFF"
    assert kit.color("cta", "#F5C542") == "#F5C542"


def test_body_font_falls_back_to_the_headline_face():
    """
    A real degradation, but a legible one -- and unlike a missing headline face
    it does not change what the brand's most prominent words look like.
    """
    kit = BrandKit(font_path=pathlib.Path("headline.otf"))
    assert kit.body_font() == pathlib.Path("headline.otf")


# ---------------------------------------------------------------------------
# 5. The asset-record palette bridge is opt-in
# ---------------------------------------------------------------------------


def test_the_asset_record_fragment_is_not_wired_into_the_loader(kit_root):
    """
    The record's `still_needed` block says the fragment is not a palette. A
    loader that silently upgraded a documented placeholder into the brand
    palette would launder a known-incomplete value into a fact.
    """
    import inspect

    from generation import brand_kit as module

    assert "palette_from_asset_record" not in inspect.getsource(module.load_brand_kit)


def test_the_bridge_flattens_a_gradient_to_its_first_stop():
    """
    `cta_gradient: ["#7AE830", "#2EA313"]`. A flat fill cannot express a
    gradient, and picking the mean of two hexes invents a colour nobody chose.
    """
    palette = palette_from_asset_record(
        {
            "visual_identity": {
                "known_palette_fragment": {
                    "background": "#160B33",
                    "cta_gradient": ["#7AE830", "#2EA313"],
                }
            }
        }
    )
    assert palette == {"background": "#160B33", "cta_gradient": "#7AE830"}


def test_the_bridge_survives_a_record_with_no_visual_identity():
    assert palette_from_asset_record({}) == {}
    assert palette_from_asset_record({"visual_identity": {}}) == {}
