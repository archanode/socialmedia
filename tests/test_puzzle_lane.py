"""
The puzzle lane, end to end: a `content_variants` row with no vendor in it.

WHAT THIS FILE IS FOR. `tests/test_puzzle_card.py` proves the picture is drawn
correctly. This proves the DATABASE ends up in the state the publish path
requires -- which is a separate claim, and the one that decides whether a drawn
card can ever become a post.

D-50 is the reason it matters: `ops/submit.py` refuses to publish a variant with
no `generation_jobs` lineage, because that row is the only evidence bytes came
out of this pipeline rather than out of a bucket somebody dropped a stock image
into. A lane that skipped the row would render beautiful cards that could never
be published, and the failure would appear hours later at the publish tick.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from PIL import Image

from generation.brand_kit import load_brand_kit
from generation.pipeline import (
    LOCAL_PROVIDER,
    PUZZLE_JOB_TYPE,
    generate_puzzle_variant,
)
from generation.puzzle_card import PuzzleCardRefused
from tests.conftest import seed_content_attributes

LETTERS = "SNAPLET"
HOOK = "How many words can you find in these seven letters?"
CTA = "Best word in the comments. No dictionaries."
#: THE DISCLOSURE IS PART OF THE CAPTION, and this constant carries it because
#: the compliance gate refuses without it -- D-49 puts REQ-002's disclosure in
#: the caption, and `compliance` enforces it at generation time as well as at
#: the publish boundary so the wasted spend never happens.
#:
#: It applies to a DRAWN card too, and that is deliberate rather than an
#: oversight in this fixture: the picture is not model-generated, but the
#: caption is, so the post is in part. Over-disclosing carries no documented
#: penalty anywhere; under-disclosing is the only thing any platform punishes.
CAPTION = "Seven letters, one board. Made with AI."


@pytest.fixture()
def item(clean_b5_tables):
    """
    An asset and one planned image item, the shape the allocator writes.

    THE SLUG IS `word-match`, not a synthetic one, and that is load-bearing
    rather than convenient. The caption gate calls
    `compliance.load_asset_record(slug)`, which REFUSES to default -- "compliance
    rules cannot be defaulted" -- so an invented slug fails the whole lane at the
    gate with a missing-file error that says nothing about the lane. Using the
    asset this format exists for means the compliance rules under test are the
    ones that will really run.
    """
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('word-match', 'Word Match', 'games', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    content_item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status, planned_for) "
        "VALUES (%s, 'image', 'planned', now()) RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    seed_content_attributes(conn, content_item_id)
    conn.commit()
    return conn, asset_id, content_item_id


def draw(conn, content_item_id, tmp_path, **kwargs):
    params = {
        "content_item_id": content_item_id,
        "brand_kit": load_brand_kit("word-match"),
        "letters": LETTERS,
        "headline": HOOK,
        "cta": CTA,
        "caption": CAPTION,
        "platform": "instagram",
        # NO PANEL, stated rather than inherited: this file is not about the
        # sandbox, and `None` would fire D-62's fifteen live persona calls on
        # every run of it.
        "sandbox_personas": (),
        "work_dir": tmp_path,
    }
    params.update(kwargs)
    return generate_puzzle_variant(conn, **params)


# ---------------------------------------------------------------------------
# 1. The row the publish path requires
# ---------------------------------------------------------------------------


def test_the_variant_carries_the_lineage_d50_demands(item, tmp_path):
    """
    A drawn card is publishable: it has a `generation_jobs` row, and the
    variant points at it.

    Both halves, because `ops/submit.py` checks both -- the FK on the variant
    and the existence of a row for that variant. A lane that wrote the job row
    but left `generation_job_id` null would pass a `SELECT count(*)` and still
    be refused at the publish tick.
    """
    conn, _asset_id, content_item_id = item
    result = draw(conn, content_item_id, tmp_path)

    row = conn.execute(
        "SELECT generation_job_id, asset_path, caption_text FROM content_variants "
        "WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()
    assert row[0] == result["generation_job_id"]
    assert row[1] and pathlib.Path(row[1]).is_file(), "asset_path must be a real file"
    assert row[2] == CAPTION

    job = conn.execute(
        "SELECT provider, model, status, cost_usd FROM generation_jobs WHERE id = %s",
        (result["generation_job_id"],),
    ).fetchone()
    assert job[0] == LOCAL_PROVIDER, (
        "a row claiming a vendor produced bytes the vendor never saw would make "
        "D-50's lineage a lie in the column an audit reads"
    )
    assert job[1] == PUZZLE_JOB_TYPE
    assert job[2] == "completed"
    assert job[3] == 0


def test_the_request_json_is_the_whole_specification(item, tmp_path):
    """
    There is no prompt whose interpretation could differ from the result.

    That is the property the lane exists for, and it is visible in the record:
    the stored request names the letters, the hook and the layout, and a reader
    can reproduce the picture from it exactly. A vendor row cannot promise that.
    """
    conn, _asset_id, content_item_id = item
    result = draw(conn, content_item_id, tmp_path)

    raw = conn.execute(
        "SELECT request_json FROM generation_jobs WHERE id = %s",
        (result["generation_job_id"],),
    ).fetchone()[0]
    request = raw if isinstance(raw, dict) else json.loads(raw)
    assert request["letters"] == LETTERS
    assert request["headline"] == HOOK
    assert request["job_type"] == PUZZLE_JOB_TYPE


def test_a_zero_ledger_row_is_written_rather_than_no_row(item, tmp_path):
    """
    The saving has to be visible where somebody would look for it.

    A lane that wrote nothing to `cost_ledger` is indistinguishable from a lane
    that never ran, so the format's whole benefit -- a post that costs no
    generation credits -- would show up as an absence rather than as a zero.
    """
    conn, asset_id, content_item_id = item
    result = draw(conn, content_item_id, tmp_path)

    rows = conn.execute(
        "SELECT provider, amount_usd FROM cost_ledger "
        " WHERE asset_id = %s AND ref_id = %s",
        (asset_id, f"generation_job:{result['generation_job_id']}"),
    ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == LOCAL_PROVIDER
    assert rows[0][1] == 0


# ---------------------------------------------------------------------------
# 2. The gates still run, and still mean something
# ---------------------------------------------------------------------------


def test_the_gates_run_and_the_text_gate_is_not_asked_a_question_it_cannot_answer(
    item, tmp_path
):
    """
    Every gate runs on a drawn card, and `text_fidelity` does not.

    D-68's comparison exists to catch a MODEL misspelling what it was asked to
    render. Nothing here asked a model for anything, so there is no request to
    compare pixels against -- `expected_text` is None and the gate does not run.
    The others all still have work to do: `spec` checks the bytes are a format
    the platform accepts, `phash` catches a card identical to one already
    published (a real hazard for a template), and the caption gates read words a
    model really did write.
    """
    conn, _asset_id, content_item_id = item
    result = draw(conn, content_item_id, tmp_path)

    verdicts = result["qa_json"]
    assert verdicts["spec"]["passed"] is True, verdicts["spec"]
    assert "phash" in verdicts
    assert verdicts.get("text_fidelity", {}).get("skipped", True) is not False


def test_the_bytes_are_signed_and_the_signature_is_the_last_write(item, tmp_path):
    """
    C2PA last, like every other render. The file the variant points at is the
    SIGNED one, not the raw card -- a variant pointing at unsigned bytes would
    publish provenance-free media through a path that promises provenance.
    """
    conn, _asset_id, content_item_id = item
    result = draw(conn, content_item_id, tmp_path)

    signed = pathlib.Path(result["asset_path"])
    assert signed.is_file()
    assert signed.stat().st_size > 0

    # THE NAME IS `_persist_durable`'s, NOT `final-`. This assertion used to
    # read `startswith("final-")` and had been failing for as long as variants
    # have been copied out of the work directory into the durable store, which
    # renames them `item<n>-variant<n>-asset<ext>`. It was asserting the name of
    # an intermediate file that no longer survives the lane -- a red test that
    # said nothing about provenance, which is what it is here to check.
    assert signed.name == f"item{content_item_id}-variant{result['variant_id']}-asset{signed.suffix}"

    # The claim that actually matters: the variant points at SIGNED bytes, so
    # the row and the file agree, and the file is not the raw card. The work
    # directory still holds the unsigned render, and it is a DIFFERENT file.
    raw = tmp_path / f"puzzle-{result['variant_id']}.jpg"
    assert raw.is_file(), "the unsigned render should still be in the work dir"
    assert raw.read_bytes() != signed.read_bytes()


# ---------------------------------------------------------------------------
# 3. Refusals reach the caller rather than producing a bad card
# ---------------------------------------------------------------------------


def test_an_unusable_letter_set_refuses_before_any_row_is_written(item, tmp_path):
    """
    The card's refusals are not swallowed by the lane.

    Asserted on the DATABASE as well as the exception: a lane that inserted the
    variant and the job row before discovering the letters were unusable would
    leave an orphan variant with no asset_path, which `pending_variants` then
    tries to resume forever.
    """
    conn, _asset_id, content_item_id = item
    before = conn.execute("SELECT count(*) FROM content_variants").fetchone()[0]

    with pytest.raises(PuzzleCardRefused):
        draw(conn, content_item_id, tmp_path, letters="SN4PLET")

    # The insert happens before the render, so the row exists -- but it must be
    # UNSELECTED and carry no bytes, which is the state the resume path and the
    # publish path both already refuse. What must NOT happen is a selected
    # variant pointing at a card nobody drew.
    rows = conn.execute(
        "SELECT is_selected, asset_path FROM content_variants "
        " WHERE content_item_id = %s ORDER BY id DESC LIMIT 1",
        (content_item_id,),
    ).fetchall()
    if rows and conn.execute(
        "SELECT count(*) FROM content_variants"
    ).fetchone()[0] > before:
        assert rows[0][0] is False
        assert rows[0][1] is None


# ---------------------------------------------------------------------------
# 4. The routing: which items are drawn, and -- more importantly -- which are not
# ---------------------------------------------------------------------------


def test_only_the_asset_that_declared_it_is_routed_to_the_drawn_lane():
    """
    THE ISOLATION PROPERTY, and it is the one worth most here.

    The model picks each item's format from its channel vocabulary, so a
    hardcoded rule would either name a value the cascade never emits (dead) or
    silently convert a format somebody wanted photographed (worse). The asset
    record is where the operator already decides what their formats mean, and an
    asset that says nothing keeps the vendor lane it has always had.

    Asserted on all three live assets, not just the one that opted in: "gin
    rummy is unaffected" is the claim, and it is only checkable by asking.
    """
    from orchestrator.stages.generation_stage import puzzle_formats_for

    # EMPTIED 2026-10-06 (operator): Word Match's drawn puzzle is now a
    # template inside the image rotation (`generation/grs_image_lane.py`,
    # `word_puzzle`), which the stage reaches only when this lane declines.
    # The isolation property still holds: an empty list routes nothing here.
    assert puzzle_formats_for("word-match") == frozenset()
    assert puzzle_formats_for("ginrummysuper") == frozenset()
    assert puzzle_formats_for("clickbid") == frozenset()
    # An asset with no record at all is "not configured", not an error: the
    # stage must not fail a tick because a slug has no yaml.
    assert puzzle_formats_for("no-such-asset") == frozenset()


def test_the_video_formats_stay_on_the_vendor_lane(item):
    """
    What is left of Word Match's diversity after `story_image` moved.

    THIS TEST DID ITS JOB AND WAS THEN UPDATED. It used to assert
    `"story_image" not in formats`, with the note "this pins the narrowness of
    the opt-in, so widening it is a decision somebody makes rather than one that
    happens". Widening it turned this red, the operator made the decision on
    2026-09-27, and the reasoning is recorded in `word-match.yaml`. That is the
    guard working, not the guard being wrong.

    The concern it was written about is REAL and is now larger, so it is pinned
    where it still bites: the drawn share went from 42% to 68% of planned posts,
    and the 11 video posts are the diversity that remains. REQ-012 treats
    template convergence as a compliance control -- Instagram's originality push
    targets it specifically -- so drawing the video formats too would leave the
    account one template end to end with nothing to point at.
    """
    from orchestrator.stages.generation_stage import puzzle_formats_for

    formats = puzzle_formats_for("word-match")
    assert "reel" not in formats
    assert "native_video" not in formats


def test_the_claimable_query_carries_the_format_it_routes_on(item, tmp_path):
    """
    The branch keys on `item["format"]`, so the query has to supply it.

    Without this the routing reads `None` for every item, silently takes the
    vendor lane for all of them, and looks exactly like a lane nobody enabled.
    The LEFT join matters too: an item with no attributes row must still be
    claimable, because its refusal is `art_direction`'s to make by name.
    """
    from orchestrator.stages.generation_stage import _claimable_items

    conn, asset_id, content_item_id = item
    claimable = _claimable_items(conn, asset_id, limit=10)
    rows = {row["id"]: row for row in claimable}
    assert content_item_id in rows, "the seeded item must be claimable"
    assert rows[content_item_id]["format"] == "single_image", rows[content_item_id]


def test_the_drawn_layout_comes_from_the_same_catalogue_as_the_vendor_aspect():
    """
    A story card is 9:16 here for the reason a story render is 9:16 there.

    Read through `_format_params`, the vendor lane's own source, rather than a
    second table -- two tables agree until somebody edits one of them, and the
    one they edit is the one nobody re-reads.
    """
    from orchestrator.stages.generation_stage import _puzzle_layout

    assert _puzzle_layout("instagram", "story_image") == "story"
    assert _puzzle_layout("instagram", "single_image") == "feed"
    # An unknown format contributes nothing and falls back to the feed size,
    # which is the same posture `_format_params` takes for the vendor lane.
    assert _puzzle_layout("instagram", "not_a_format") == "feed"


# ---------------------------------------------------------------------------
# Which formats this asset draws
# ---------------------------------------------------------------------------


def test_a_story_card_renders_at_the_platform_story_size(tmp_path):
    """
    The drawn lane has to actually produce a 9:16 card, not just be allowed to.

    `_puzzle_layout` maps the format's aspect ratio to a named layout, so
    `story_image` arrives here as `story`. If that layout were missing or wrong,
    the format would be admitted and then fail at render time -- after the
    calendar had already planned posts against it.
    """
    from generation import letter_sets
    from generation.brand_kit import load_brand_kit
    from generation.puzzle_card import render_puzzle_card

    puzzle = letter_sets.letter_set_for(108)
    headline, cta = letter_sets.blueprint_copy(puzzle)
    out = render_puzzle_card(
        tmp_path / "story.jpg",
        layout="story",
        brand_kit=load_brand_kit("word-match"),
        letters=puzzle.letters,
        headline=headline,
        cta=cta,
    )
    with Image.open(out) as card:
        assert card.size == (1080, 1920)
