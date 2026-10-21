"""
Cross-promotion between Gin Rummy Super and Word Match (operator 2026-10-21).

"In Gin rummy super to run posts for Word Match with the Title, Have you tried
our other games? ... and singular link to word match", the reverse on Word
Match, twice a week each. These pin what makes that safe to run unattended:
the post shows and links the OTHER game, never enters the rotation or the
learning loop, is planned with its attributes at planning time, and -- because
Gin Rummy Super is 18+ and Word Match's audience is 13+ (operator: "Both, with
18+ wording") -- every Gin Rummy Super promo on Word Match says so and shows no
coin bar.
"""

from __future__ import annotations

import datetime as dt

import pytest

from generation import grs_image_lane as L
from strategy import cross_promo

HOSTS = {"ginrummysuper": "word-match", "word-match": "ginrummysuper"}
TITLE = "Have you tried our other games?"


@pytest.mark.parametrize("host,other", HOSTS.items())
def test_each_host_promotes_the_other_twice_a_week_with_the_operators_title(host, other):
    block = cross_promo.rota(host)
    assert block["promote"] == other
    assert len(block["days"]) == 2
    for e in block["bank"]:
        assert e["promote"] == other and e["headline"] == TITLE


@pytest.mark.parametrize("host", HOSTS)
def test_the_rotation_never_picks_a_cross_promotion(host):
    """Only the planner schedules one; the rotation's targets never name it."""
    assert L.CROSS_PROMO not in L.config(host)["targets_per_week"]
    assert L.registered(L.CROSS_PROMO, host)


def test_every_grs_promo_on_word_match_says_18_plus_and_hides_the_coin_bar():
    for e in L._bank(L.config("word-match"), L.CROSS_PROMO):
        assert "18+" in e["sub"], e["key"]
        assert "18+" in e["copy_note"], e["key"]
        assert float(e.get("crop_top", 0)) > 0, e["key"]


@pytest.mark.parametrize("host,other", HOSTS.items())
def test_the_post_is_drawn_from_the_other_games_media_and_names_it_as_promoted(host, other, tmp_path):
    from generation.brand_kit import load_brand_kit

    key = L._bank(L.config(host), L.CROSS_PROMO)[0]["key"]
    built = L.build(load_brand_kit(host), asset_slug=host, template=L.CROSS_PROMO, key=key,
                    content_format="single_image", work=tmp_path / "w")
    assert built.extra["promoted_asset"] == other
    assert built.slides[0].exists()
    name = {"word-match": "Word Match", "ginrummysuper": "Gin Rummy Super"}[other]
    assert name in built.describe and "CROSS-PROMOTION" in built.describe
    assert built.extra["vision_notes"].startswith(f"This post shows {name}")


def test_the_promoted_link_is_the_other_games_singular_link_with_this_posts_id():
    from generation import attribution

    url, _ = attribution.attribution_for_post("word-match", "abc-123", platform="instagram")
    assert url.startswith("https://wordmatch.sng.link/") and "pcrid=abc-123" in url


def test_slots_are_tuesday_and_friday_at_five_pm_new_york():
    block = cross_promo.rota("ginrummysuper")
    got = cross_promo.slots(dt.date(2026, 10, 26), block)
    assert [s.isoformat() for s in got] == ["2026-10-27T21:00:00+00:00", "2026-10-30T21:00:00+00:00"]


def test_plan_week_writes_attributes_with_the_item_and_is_idempotent(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('word-match', 'Word Match', 'games', 'active') RETURNING id"
    ).fetchone()[0]
    now = dt.datetime(2026, 10, 21, 12, 0, tzinfo=dt.timezone.utc)

    first = cross_promo.plan_week(conn, dt.date(2026, 10, 26), now=now)
    assert len(first) == 2
    rows = conn.execute(
        "SELECT ci.tactic_id, ci.kind, ci.status, ca.format, ca.topic_cluster, ca.template_id "
        "FROM content_items ci JOIN content_attributes ca ON ca.content_item_id = ci.id "
        "WHERE ci.asset_id = %s ORDER BY ci.planned_for",
        (asset_id,),
    ).fetchall()
    assert len(rows) == 2
    for tactic_id, kind, status, fmt, topic, tid in rows:
        assert tactic_id is None and kind == "image" and status == "planned"
        assert fmt == "single_image" and topic == "cross_promo"
        assert tid.startswith("tpl:cross_promo:grs_")
    assert rows[0][5] != rows[1][5]     # the bank rotates

    assert cross_promo.plan_week(conn, dt.date(2026, 10, 26), now=now) == []

    # A week already under way: only the slots still ahead are planned.
    friday_only = cross_promo.plan_week(conn, dt.date(2026, 10, 19), now=now)
    assert [r["planned_for"].weekday() for r in friday_only] == [4]


def test_scoring_never_reads_a_cross_promotion():
    """The exclusion `learning.scoring` applies, pinned to the id the planner writes."""
    import inspect

    from learning import scoring

    assert scoring.CROSS_PROMO_TEMPLATE_LIKE == f"{L.PREFIX}:{L.CROSS_PROMO}:%"
    src = inspect.getsource(scoring._unscored_candidates) + inspect.getsource(scoring)
    assert src.count("NOT LIKE %s") >= 2
