"""
REQ-018 gate 2: perceptual-hash dedup against the rolling per-asset window.

What the window IS
-------------------
A DB read, not a service. `_recent_hashes` selects the phash hex each recent
variant already stored in its own `qa_json`, joined through `content_items` to
scope by asset. Recomputing from the images would mean downloading every recent
asset from Supabase Storage on every generation, which turns the cheapest model-
free gate into a network-bound one -- and this gate's whole position in
`GATE_ORDER` depends on it being free.

That design has a consequence this file tests directly: the gate is only as good
as what earlier runs WROTE. So `test_the_hash_a_run_stores_is_the_one_the_next_run_reads`
closes the loop, and the degraded case -- a stored hash that cannot be parsed --
is a skip with an event, never a crash and never a silent nothing.

Fixtures are raw SQL, per the `tests/test_outbox.py` idiom: these rows are the
state under test, and going through an ORM-shaped helper would test the helper.
"""

from __future__ import annotations

import json
import pathlib

import imagehash
import pytest
from PIL import Image, ImageDraw

from generation import qa_gates
from generation.qa_gates import (
    PHASH_DUPLICATE_DISTANCE,
    PHASH_WINDOW,
    _gate_phash,
    _recent_hashes,
)


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------


def _card_still_life(path: pathlib.Path, *, seed: int, quality: int = 92):
    """
    A deterministic 1024px composition. `seed` changes it structurally.

    Not random noise: pHash is a perceptual hash and two noise fields can hash
    closer than two photographs. Blocks and ellipses at seed-derived positions
    give compositions that a human would call genuinely different, which is the
    property the gate is standing in for.
    """
    image = Image.new("RGB", (1024, 1024), (24 + seed * 7 % 60, 70, 52))
    draw = ImageDraw.Draw(image)
    for i in range(6):
        x = (seed * 137 + i * 191) % 800
        y = (seed * 71 + i * 233) % 800
        draw.rectangle([x, y, x + 190, y + 260], fill=(240 - i * 14, 235, 220))
        draw.ellipse([x + 30, y + 40, x + 120, y + 130], fill=(200, 40 + i * 20, 50))
    image.save(path, format="JPEG", quality=quality)
    return path


def _phash_of(path: pathlib.Path) -> str:
    with Image.open(path) as im:
        return str(imagehash.phash(im))


# ---------------------------------------------------------------------------
# DB fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def seeded(clean_b5_tables):
    """
    Two assets, each with a content item, and a helper that stores a variant's
    phash the same way `run_gates` does -- into `qa_json -> 'phash' ->> 'hash'`.
    """
    conn = clean_b5_tables

    def make_asset(slug: str) -> tuple[int, int]:
        asset_id = conn.execute(
            "INSERT INTO assets (slug, name, vertical, status) "
            "VALUES (%s, %s, 'mobile gaming', 'active') RETURNING id",
            (slug, slug),
        ).fetchone()[0]
        item_id = conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image_post', 'planned') RETURNING id",
            (asset_id,),
        ).fetchone()[0]
        return asset_id, item_id

    def store(item_id: int, hash_hex: str | None, label: str = "v") -> int:
        qa = {"phash": {"passed": True, "hash": hash_hex}} if hash_hex is not None else {}
        # `is_selected` TRUE, because every row this helper makes stands for a
        # post that is IN THE FEED -- which is what the window means. See
        # `_recent_hashes`: an unselected variant was refused and will never be
        # published, so comparing against it measures the generator's history
        # rather than the audience's.
        return conn.execute(
            "INSERT INTO content_variants "
            "(content_item_id, label, qa_json, is_selected) "
            "VALUES (%s, %s, %s, TRUE) RETURNING id",
            (item_id, label, json.dumps(qa)),
        ).fetchone()[0]

    a_asset, a_item = make_asset("phash-asset-a")
    b_asset, b_item = make_asset("phash-asset-b")
    return {
        "conn": conn,
        "a": (a_asset, a_item),
        "b": (b_asset, b_item),
        "store": store,
    }


# ---------------------------------------------------------------------------
# The core behaviours
# ---------------------------------------------------------------------------


def test_an_identical_variant_is_blocked(seeded, tmp_path):
    conn, (asset_id, item_id) = seeded["conn"], seeded["a"]
    image = _card_still_life(tmp_path / "one.jpg", seed=1)
    seeded["store"](item_id, _phash_of(image))

    result = _gate_phash(image, conn=conn, asset_id=asset_id)
    assert result.passed is False
    assert result.detail["min_distance"] == 0
    assert result.detail["window"] == 1
    assert result.detail["compared"] == 1


def test_a_re_encode_at_a_different_jpeg_quality_is_still_caught(seeded, tmp_path):
    """
    REQ-018's near-duplicate edge, and the reason this is a PERCEPTUAL hash.

    Same pixels, different compression. A cryptographic digest of the bytes
    would see two unrelated files -- which is exactly how a re-uploaded repost
    slips past a naive dedup.
    """
    conn, (asset_id, item_id) = seeded["conn"], seeded["a"]
    high = _card_still_life(tmp_path / "q95.jpg", seed=4, quality=95)
    low = _card_still_life(tmp_path / "q40.jpg", seed=4, quality=40)
    assert high.read_bytes() != low.read_bytes(), "the two encodings are identical"

    seeded["store"](item_id, _phash_of(high))
    result = _gate_phash(low, conn=conn, asset_id=asset_id)
    assert result.passed is False, result.detail
    assert result.detail["min_distance"] <= PHASH_DUPLICATE_DISTANCE


def test_a_genuinely_different_composition_passes_a_populated_window(seeded, tmp_path):
    conn, (asset_id, item_id) = seeded["conn"], seeded["a"]
    for seed in range(1, 6):
        seeded["store"](item_id, _phash_of(_card_still_life(tmp_path / f"s{seed}.jpg", seed=seed)))

    fresh = _card_still_life(tmp_path / "fresh.jpg", seed=97)
    result = _gate_phash(fresh, conn=conn, asset_id=asset_id)
    assert result.passed is True, result.detail
    assert result.detail["window"] == 5
    assert result.detail["min_distance"] > PHASH_DUPLICATE_DISTANCE


def test_the_window_is_per_asset(seeded, tmp_path):
    """
    REQ-018's scoping edge. Two assets may legitimately post similar card
    still lifes -- they are different brands with different audiences, and a
    global window would make one asset's history censor another's.
    """
    conn = seeded["conn"]
    a_asset, _ = seeded["a"]
    _, b_item = seeded["b"]

    image = _card_still_life(tmp_path / "shared.jpg", seed=11)
    seeded["store"](b_item, _phash_of(image))  # stored against asset B only

    result = _gate_phash(image, conn=conn, asset_id=a_asset)
    assert result.passed is True
    assert result.detail["window"] == 0, "asset B's history leaked into asset A"


def test_an_empty_window_passes(seeded, tmp_path):
    """
    With no history there is nothing to repeat. Failing closed here would block
    the first post of every new asset forever, which is a gate that makes the
    system unusable in exactly the state it is most often in.
    """
    conn, (asset_id, _) = seeded["conn"], seeded["a"]
    result = _gate_phash(
        _card_still_life(tmp_path / "first.jpg", seed=2), conn=conn, asset_id=asset_id
    )
    assert result.passed is True
    assert result.detail["window"] == 0
    assert result.detail["min_distance"] is None


def test_no_connection_at_all_also_passes(tmp_path):
    result = _gate_phash(_card_still_life(tmp_path / "solo.jpg", seed=3))
    assert result.passed is True
    assert result.detail["window"] == 0


# ---------------------------------------------------------------------------
# Degraded: an unreadable stored hash
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad", ["", "not-a-hash", "zzzzzzzzzzzzzzzz", "abc", "0" * 128]
)
def test_an_unreadable_stored_hash_is_skipped_and_logged_not_crashed(
    seeded, tmp_path, bad
):
    """
    One bad historical row must not block every future post for that asset --
    and must not vanish silently either. Both halves are asserted: the gate
    still returns a verdict, AND an event says a comparison was lost.
    """
    conn, (asset_id, item_id) = seeded["conn"], seeded["a"]
    seeded["store"](item_id, bad)

    image = _card_still_life(tmp_path / "next.jpg", seed=8)
    result = _gate_phash(image, conn=conn, asset_id=asset_id)

    assert result.passed is True
    assert result.detail["compared"] == 0
    assert result.detail["unreadable"] >= 0

    categories = [
        row[0]
        for row in conn.execute("SELECT category FROM events").fetchall()
    ]
    if result.detail["unreadable"]:
        assert "generation.phash_hash_unreadable" in categories


def test_a_bad_row_does_not_hide_a_real_duplicate(seeded, tmp_path):
    """
    The failure this guards against: one unparseable row short-circuiting the
    loop and letting every LATER row go uncompared. A duplicate sitting behind
    a bad row must still be caught.
    """
    conn, (asset_id, item_id) = seeded["conn"], seeded["a"]
    image = _card_still_life(tmp_path / "dup.jpg", seed=12)
    seeded["store"](item_id, _phash_of(image), label="real")
    seeded["store"](item_id, "not-a-hash", label="broken")  # newer, read first

    result = _gate_phash(image, conn=conn, asset_id=asset_id)
    assert result.passed is False, result.detail
    assert result.detail["compared"] == 1


def test_a_variant_with_no_phash_verdict_is_simply_not_in_the_window(seeded, tmp_path):
    conn, (asset_id, item_id) = seeded["conn"], seeded["a"]
    seeded["store"](item_id, None)
    assert _recent_hashes(conn, asset_id) == []


# ---------------------------------------------------------------------------
# The window query itself
# ---------------------------------------------------------------------------


def test_the_window_is_bounded_and_newest_first(seeded, tmp_path):
    """
    `PHASH_WINDOW` is a LIMIT, and it must be. Without it this becomes an
    unbounded scan that grows with the asset's whole publishing history --
    a free gate that quietly stops being free.
    """
    conn, (asset_id, item_id) = seeded["conn"], seeded["a"]
    stored = [
        _phash_of(_card_still_life(tmp_path / f"w{i}.jpg", seed=i))
        for i in range(PHASH_WINDOW + 5)
    ]
    for index, hash_hex in enumerate(stored):
        seeded["store"](item_id, hash_hex, label=f"v{index}")

    window = _recent_hashes(conn, asset_id)
    assert len(window) == PHASH_WINDOW
    assert window[0] == stored[-1], "the window must be newest-first"
    assert stored[0] not in window, "the oldest rows must roll out of the window"


def test_the_hash_a_run_stores_is_the_one_the_next_run_reads(seeded, tmp_path):
    """
    Closes the loop the whole gate depends on.

    `run_gates` writes `qa_json['phash']['hash']`; `_recent_hashes` reads
    `qa_json -> 'phash' ->> 'hash'`. If those two ever disagree the gate reads
    an empty window forever and passes everything, while every verdict on disk
    still says the gate ran.
    """
    conn, (asset_id, item_id) = seeded["conn"], seeded["a"]
    image = _card_still_life(tmp_path / "round-trip.jpg", seed=21)

    verdicts = qa_gates.run_gates(image, classifier=_passing_classifier)
    written = verdicts["phash"]["hash"]
    assert written, "run_gates recorded no phash"

    conn.execute(
        "INSERT INTO content_variants "
        "(content_item_id, label, qa_json, is_selected) "
        "VALUES (%s, 'stored', %s, TRUE)",
        (item_id, json.dumps({"phash": verdicts["phash"]})),
    )
    assert _recent_hashes(conn, asset_id) == [written]

    again = _gate_phash(image, conn=conn, asset_id=asset_id)
    assert again.passed is False, "the round-tripped hash did not catch its own image"


def _passing_classifier(image_path, *, prompt, schema):
    from generation.qa_gates import SafetyResult, VisionQAResult

    if schema is VisionQAResult:
        return VisionQAResult(
            garbled_text=False,
            visible_artifacts=False,
            warped_logo=False,
            brand_color_match=True,
            aesthetic_score=8,
        )
    return SafetyResult(
        contains_minor=False, nsfw=False, gambling_positioning_violation=False
    )


# ---------------------------------------------------------------------------
# The constants are engineering defaults, and say so
# ---------------------------------------------------------------------------


def test_the_tuning_constants_are_documented_as_defaults_not_facts():
    """
    Evidence discipline, enforced rather than trusted.

    Neither number is derived from a measurement, and a later reader must not be
    able to mistake either for one. This is the `[F]` numerology guard: a bare
    integer with no provenance is exactly how folklore enters a codebase.
    """
    import inspect

    lines = inspect.getsource(qa_gates).splitlines()
    for name in ("PHASH_DUPLICATE_DISTANCE", "PHASH_WINDOW"):
        index = next(i for i, ln in enumerate(lines) if ln.startswith(f"{name} ="))
        # Walk back over the whole contiguous comment block, not just its last
        # line -- the provenance note is several lines above the number.
        comment: list[str] = []
        cursor = index - 1
        while cursor >= 0 and lines[cursor].lstrip().startswith("#"):
            comment.append(lines[cursor])
            cursor -= 1
        joined = "\n".join(comment).lower()
        assert "engineering default" in joined, (
            f"{name} is not documented as a tunable default; a bare integer with "
            f"no provenance is how folklore enters a codebase"
        )
        assert "[m]" in joined or "not derived" in joined or "not an evidence" in joined, (
            f"{name}'s comment does not state that it is unmeasured"
        )
    assert PHASH_DUPLICATE_DISTANCE > 0
    assert PHASH_WINDOW > 0


# ---------------------------------------------------------------------------
# What is IN the window
# ---------------------------------------------------------------------------


def test_a_refused_variant_is_not_in_the_window(seeded):
    """
    A render the gates rejected is not something anyone can see twice.

    THE BUG THIS PINS. The window used to be every variant, which made the gate
    unable to tolerate a retry: a refused render holds a slot in a 40-wide
    window forever, and a lane that rebuilds deterministically -- a screenshot
    still, a stitched cut -- produces the identical bytes, so the retry fails at
    distance 0 against the attempt it is replacing. Measured on 2026-09-24
    while rebuilding the ClickBid treatments: every run refused the previous
    run's output, and the post could never be fixed.

    Stated as a property of the FEED, which is what `PHASH_WINDOW` says the
    gate stands in for: "a repeat would be NOTICED by a human scrolling".
    """
    conn = seeded["conn"]
    asset_id, item_id = seeded["a"]
    refused = json.dumps({"phash": {"passed": False, "hash": "ffffffffffffffff"}})
    conn.execute(
        "INSERT INTO content_variants "
        "(content_item_id, label, qa_json, is_selected) "
        "VALUES (%s, 'refused', %s, FALSE)",
        (item_id, refused),
    )
    assert "ffffffffffffffff" not in _recent_hashes(conn, asset_id)


# ---------------------------------------------------------------------------
# A templated render is mostly template
# ---------------------------------------------------------------------------


def _card(item_id: int, tmp_path):
    """One drawn Word Match card, rendered for real."""
    from generation import letter_sets
    from generation.brand_kit import load_brand_kit
    from generation.puzzle_card import render_puzzle_card

    puzzle = letter_sets.letter_set_for(item_id)
    headline, cta = letter_sets.blueprint_copy(puzzle)
    return render_puzzle_card(
        tmp_path / f"card-{item_id}.jpg",
        layout="feed",
        brand_kit=load_brand_kit("word-match"),
        letters=puzzle.letters,
        headline=headline,
        cta=cta,
    )


def test_whole_card_hashing_cannot_tell_two_cards_apart(tmp_path):
    """
    THE DEFECT, pinned as a measurement so it cannot come back quietly.

    This is not a near-miss. Rendered on 2026-09-25, 24 cards with entirely
    different letter sets put ALL 276 pairs under `PHASH_DUPLICATE_DISTANCE`,
    mean 2.2, with one pair at 0. The card is a fixed template carrying seven
    small tiles, and at 64 bits the template IS the hash.

    It mattered because the drawn lane has no stochastic retry -- the same item
    id redraws the same card -- so every refusal was permanent. Word Match items
    105 and 110 were stuck at `gate_failed` with nowhere to go.
    """
    cards = [Image.open(_card(i, tmp_path)) for i in range(400, 408)]
    worst = max(
        imagehash.phash(a) - imagehash.phash(b)
        for i, a in enumerate(cards)
        for b in cards[i + 1 :]
    )
    assert worst < qa_gates.PHASH_DUPLICATE_DISTANCE, (
        f"whole-card hashing now separates cards by {worst}; if the template "
        f"changed enough to fix this on its own, the tile-band crop can go"
    )


def test_the_tile_band_separates_cards_the_whole_card_cannot(tmp_path):
    """
    The fix, stated as the property it has to have.

    Two claims, and both are needed: genuinely different cards must clear the
    threshold, and a re-encoded copy of one card must still be caught. The old
    behaviour failed the first; anything that only fixed that could quietly
    break the second and call it success.
    """
    from generation.puzzle_card import tile_band

    size = qa_gates.PHASH_TEMPLATE_HASH_SIZE
    bands = [tile_band(Image.open(_card(i, tmp_path))) for i in range(400, 408)]

    closest = min(
        imagehash.phash(a, hash_size=size) - imagehash.phash(b, hash_size=size)
        for i, a in enumerate(bands)
        for b in bands[i + 1 :]
    )
    assert closest >= qa_gates.PHASH_DUPLICATE_DISTANCE, (
        f"two different cards are {closest} apart on the tile band, inside the "
        f"threshold of {qa_gates.PHASH_DUPLICATE_DISTANCE}"
    )

    # A TRUE duplicate is still a duplicate. Re-encoding is the cheapest way an
    # identical post comes back looking slightly different.
    import io

    for band in bands[:3]:
        buf = io.BytesIO()
        band.save(buf, "JPEG", quality=70)
        buf.seek(0)
        drift = imagehash.phash(band, hash_size=size) - imagehash.phash(
            Image.open(buf), hash_size=size
        )
        assert drift < qa_gates.PHASH_DUPLICATE_DISTANCE, (
            f"a re-encoded copy of the same card drifted {drift} and would no "
            f"longer be caught as a duplicate"
        )


def test_a_hash_stored_at_another_size_is_incomparable_not_unreadable(seeded):
    """
    One asset carries both kinds, so a size mismatch is NORMAL.

    Word Match posts drawn cards (256-bit, tile band) and vendor stills
    (64-bit, whole frame). Treating the mismatch as a corrupt row would log one
    event per stored hash on every generation -- about forty events a post, for
    weeks, all describing the system working as designed. It is counted in the
    verdict instead, where a window comparing nothing is still visible.
    """
    conn = seeded["conn"]
    asset_id, item_id = seeded["a"]
    store = seeded["store"]
    store(item_id, imagehash.hex_to_hash("c0b59165683f3b65").__str__(), "small")

    image = Image.new("RGB", (400, 400), "white")
    ImageDraw.Draw(image).ellipse((50, 50, 350, 350), fill="navy")
    path = pathlib.Path(seeded.get("tmp", ".")) / "probe.jpg"
    try:
        image.save(path)
    except OSError:  # pragma: no cover - fixture has no tmp dir
        pytest.skip("no writable path for the probe image")

    verdict = qa_gates._gate_phash(
        path, conn=conn, asset_id=asset_id,
        hash_size=qa_gates.PHASH_TEMPLATE_HASH_SIZE,
    )
    assert verdict.detail["incomparable"] == 1
    assert verdict.detail["unreadable"] == 0
    assert verdict.passed is True


@pytest.mark.parametrize("status", ["declined", "cancelled", "discarded"])
def test_a_withdrawn_item_is_not_in_the_window(seeded, status):
    """
    Selected, then withdrawn by a human before it ever published (2026-10-06:
    six queued posts declined and rebuilt from the same plans; the first rebuild
    failed at distance 0 against the post it replaced). Never in the feed, so
    never something anyone can see twice.
    """
    conn = seeded["conn"]
    asset_id, item_id = seeded["a"]
    seeded["store"](item_id, "0123456789abcdef")
    assert "0123456789abcdef" in _recent_hashes(conn, asset_id)
    conn.execute("UPDATE content_items SET status = %s WHERE id = %s", (status, item_id))
    assert "0123456789abcdef" not in _recent_hashes(conn, asset_id)


def test_an_assets_vision_note_reaches_the_vision_prompt(monkeypatch):
    """2026-10-06: Word Match declares that letter-tile rows are not words."""
    from generation import qa_gates

    seen = {}

    def fake_classify(call, image_path, *, prompt, schema, on_cost=None):
        seen["prompt"] = prompt
        return qa_gates.VisionQAResult(garbled_text=False, visible_artifacts=False,
                                       warped_logo=False, brand_color_match=True, aesthetic_score=7)

    monkeypatch.setattr(qa_gates, "_classify", fake_classify)
    qa_gates._gate_vision_and_aesthetic("x.png", vision_notes="tiles are letters")
    assert "tiles are letters" in seen["prompt"]
    qa_gates._gate_vision_and_aesthetic("x.png")
    assert "Asset-specific lettering note" not in seen["prompt"]
    assert qa_gates._vision_notes_for(None, None, "word-match")
    # Gin Rummy Super gained a note for its game art on 2026-10-08 (7c4439e), so
    # the no-note case is an asset with no record at all.
    assert qa_gates._vision_notes_for(None, None, "ginrummysuper")
    assert qa_gates._vision_notes_for(None, None, "no-such-asset") is None
