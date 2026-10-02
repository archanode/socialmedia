"""
The operator's image/video spending target.

Operator, 2026-09-14: "keep videos/image post at about 70% image posts 30%
video posts". A still is ~2 credits and a five-clip video ~50, so the split is
a budget decision before it is a creative one.

WHAT THIS IS NOT. There is no lane-ratio dial in this system and this does not
add one. The realised split EMERGES from the SMM's `vocabulary.format` list,
because the calendar draws uniformly across whatever that list holds -- and
that uniformity is load-bearing, not incidental: it is what makes REQ-021's
quarterly attribute analysis valid. Weighting the draw to hit a budget number
would spend the decorrelation guarantee to buy a percentage. So the target is
carried into the SMM prompt to shape the vocabulary, and stops there.
"""

from __future__ import annotations

import pytest
import yaml

from config.settings import ASSETS_DIR
from strategy.cascade import _lane_mix_block
from strategy.directives import lane_mix_for


@pytest.fixture()
def asset(clean_b5_tables, db_conn):
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('lane-mix-test', 'Lane Mix', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    db_conn.commit()
    return asset_id


def _write(body) -> None:
    path = ASSETS_DIR / "lane-mix-test.yaml"
    path.write_text(yaml.safe_dump(body), encoding="utf-8")


@pytest.fixture(autouse=True)
def _cleanup_yaml():
    yield
    path = ASSETS_DIR / "lane-mix-test.yaml"
    if path.exists():
        path.unlink()


def test_the_shipped_asset_record_carries_the_operators_split(db_conn):
    """The real asset, read the way the cascade reads it."""
    asset_id = db_conn.execute(
        "SELECT id FROM assets WHERE slug = 'ginrummysuper'"
    ).fetchone()
    if asset_id is None:
        pytest.skip("ginrummysuper is not seeded in this database")
    mix = lane_mix_for(db_conn, asset_id=int(asset_id[0]))
    # Video paused by the operator 2026-10-02 pending remade recordings; the
    # standing split before that was image 0.7 / video 0.3.
    assert mix == {"image": 1.0, "video": 0.0}


def test_absence_is_the_ordinary_state_and_is_not_an_error(asset, db_conn):
    _write({"slug": "lane-mix-test"})
    assert lane_mix_for(db_conn, asset_id=asset) is None


def test_a_missing_asset_file_is_not_an_error(asset, db_conn):
    assert lane_mix_for(db_conn, asset_id=asset) is None


def test_a_half_stated_split_raises_rather_than_guessing_the_remainder(
    asset, db_conn
):
    """
    The guess is exactly what the operator was avoiding by writing a number.
    """
    _write({"slug": "lane-mix-test", "lane_mix": {"image": 0.7}})
    with pytest.raises(ValueError, match="missing 'video'"):
        lane_mix_for(db_conn, asset_id=asset)


def test_a_non_numeric_share_raises(asset, db_conn):
    _write({"slug": "lane-mix-test", "lane_mix": {"image": "most", "video": 0.3}})
    with pytest.raises(ValueError, match="not a number"):
        lane_mix_for(db_conn, asset_id=asset)


def test_a_negative_share_raises(asset, db_conn):
    _write({"slug": "lane-mix-test", "lane_mix": {"image": -1, "video": 0.3}})
    with pytest.raises(ValueError, match="negative"):
        lane_mix_for(db_conn, asset_id=asset)


def test_an_all_zero_split_names_nothing_and_raises(asset, db_conn):
    _write({"slug": "lane-mix-test", "lane_mix": {"image": 0, "video": 0}})
    with pytest.raises(ValueError, match="no split"):
        lane_mix_for(db_conn, asset_id=asset)


def test_shares_are_normalised_so_counts_work_as_well_as_fractions(
    asset, db_conn
):
    """`{image: 7, video: 3}` and `{image: 0.7, video: 0.3}` mean the same."""
    _write({"slug": "lane-mix-test", "lane_mix": {"image": 7, "video": 3}})
    mix = lane_mix_for(db_conn, asset_id=asset)
    block = "\n".join(_lane_mix_block(mix))
    assert "70% of posts in the IMAGE lane" in block
    assert "30% in the VIDEO lane" in block


def test_no_mix_contributes_no_prompt_region():
    assert _lane_mix_block(None) == []
    assert _lane_mix_block({}) == []


def test_the_prompt_asks_for_a_FORMAT_COUNT_not_a_percentage_of_posts():
    """
    The whole point. A model told "make 70% of posts images" has no mechanism
    to comply -- the allocator, not the SMM, decides which slot gets which
    combination. A model told "list two image formats per video format" is
    being asked for something it actually controls, and the uniform draw then
    produces the split by itself.
    """
    block = "\n".join(_lane_mix_block({"image": 0.7, "video": 0.3}))
    assert "HOW MANY image-lane formats you list" in block
    assert "draws uniformly" in block


def test_the_prompt_admits_the_target_is_not_exactly_reachable():
    """
    Two image formats and two video ones per catalogue means 50%, 67% or 33%
    and nothing between. Saying so is what stops a model inventing a format to
    hit 70% exactly -- and stops the next reader reading 67% as drift.
    """
    block = "\n".join(_lane_mix_block({"image": 0.7, "video": 0.3}))
    assert "67%" in block
    assert "do not invent a format" in block
