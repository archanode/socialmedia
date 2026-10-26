"""
Per-brand learning, stage 4: what a brand's prompts and reports may show.

`learning.playbook.brand_beliefs` is the one place that decides it, and three
readers go through it: the strategy prompt region, the per-post generation
region and creative intel. Before this step every brand read the portfolio's
entries beside its own, which is how Word Match was handed Gin Rummy Super's
hook names. Operator decision 2 (2026-10-25): a brand with no beliefs of its
own sees the portfolio's DELIVERY beliefs only, labelled as other brands'.

Every row here is CONSTRUCTED. No brand or belief in this file is real.
"""

from __future__ import annotations

import json

from learning import creative_intel
from learning.playbook import (
    BORROWED_HEADER,
    BRAND_NEUTRAL_ATTRIBUTES,
    EVIDENCE_SOURCE_OWN,
    EVIDENCE_SOURCE_OWN_POOLED,
    attribute_beliefs_region,
    brand_beliefs,
    playbook_prompt_region,
    write_playbook_entry,
)


def brand(conn, slug):
    return int(
        conn.execute(
            "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
            "RETURNING id",
            (slug, slug),
        ).fetchone()[0]
    )


def belief(attribute, value):
    return f"{attribute}={value} outperforms its channel's median"


def portfolio_entry(conn, attribute, value, *, n_obs=40):
    write_playbook_entry(
        conn,
        scope="global",
        hypothesis=belief(attribute, value),
        posterior_prob=0.7,
        ci_low=0.6,
        ci_high=0.8,
        n_obs=n_obs,
        evidence_source=EVIDENCE_SOURCE_OWN,
        status="hypothesis",
    )


def brand_entry(conn, asset_id, attribute, value, *, n_obs=6, borrowed=20.0):
    write_playbook_entry(
        conn,
        scope="asset",
        asset_id=asset_id,
        hypothesis=belief(attribute, value),
        posterior_prob=0.64,
        ci_low=0.5,
        ci_high=0.78,
        n_obs=n_obs,
        evidence_source=EVIDENCE_SOURCE_OWN_POOLED,
        prior_pseudo_obs=borrowed,
        status="hypothesis",
    )


def portfolio_with_card_hooks(conn):
    """The pre-rollout leak, constructed: a card hook and a delivery belief."""
    portfolio_entry(conn, "hook_type", "opponent_move")
    portfolio_entry(conn, "topic_cluster", "rules_strategy")
    portfolio_entry(conn, "format", "reel")
    portfolio_entry(conn, "time_block", "evening")


# ---------------------------------------------------------------------------
# brand_beliefs -- the one decision
# ---------------------------------------------------------------------------


def test_a_brand_with_beliefs_reads_its_own_and_nothing_of_the_portfolio(
    clean_b5_tables,
):
    conn = clean_b5_tables
    words = brand(conn, "constructed-words")
    portfolio_with_card_hooks(conn)
    brand_entry(conn, words, "hook_type", "letter_set_open")

    view = brand_beliefs(conn, asset_id=words)
    assert [e.hypothesis for e in view.own] == [belief("hook_type", "letter_set_open")]
    assert view.borrowed == ()

    region = playbook_prompt_region(conn, asset_id=words)
    assert "letter_set_open" in region
    assert "opponent_move" not in region, "another brand's hook reached this prompt"
    assert "rules_strategy" not in region
    assert "reel" not in region, (
        "a brand with beliefs of its own borrows through its pooled prior, never "
        "by listing the portfolio's entries beside them"
    )
    assert BORROWED_HEADER not in region


def test_another_brands_entries_never_reach_this_brand(clean_b5_tables):
    conn = clean_b5_tables
    cards = brand(conn, "constructed-cards")
    words = brand(conn, "constructed-words")
    brand_entry(conn, cards, "hook_type", "opponent_move")
    brand_entry(conn, words, "hook_type", "letter_set_open")

    region = playbook_prompt_region(conn, asset_id=words)
    assert "letter_set_open" in region and "opponent_move" not in region


def test_a_brand_with_no_beliefs_borrows_delivery_beliefs_only_and_says_so(
    clean_b5_tables,
):
    conn = clean_b5_tables
    chess = brand(conn, "constructed-chess")
    portfolio_with_card_hooks(conn)

    view = brand_beliefs(conn, asset_id=chess)
    assert view.own == ()
    borrowed = {e.hypothesis.split("=", 1)[0] for e in view.borrowed}
    assert borrowed == {"format", "time_block"}
    assert borrowed <= set(BRAND_NEUTRAL_ATTRIBUTES)

    region = playbook_prompt_region(conn, asset_id=chess)
    assert region.startswith(BORROWED_HEADER)
    assert "reel" in region and "evening" in region
    assert "opponent_move" not in region, "hooks never cross brands (decision 2)"
    assert "rules_strategy" not in region, "topics never cross brands (decision 2)"
    for line in region.splitlines()[1:]:
        assert "OTHER BRANDS' evidence" in line, f"an unlabelled borrowed line: {line}"
        assert "own evidence" not in line


def test_the_portfolio_view_is_the_portfolio_never_every_brand(clean_b5_tables):
    conn = clean_b5_tables
    cards = brand(conn, "constructed-cards")
    portfolio_entry(conn, "format", "reel")
    brand_entry(conn, cards, "hook_type", "opponent_move")

    region = playbook_prompt_region(conn, asset_id=None)
    assert "format=reel" in region
    assert "opponent_move" not in region


def test_nothing_at_all_still_says_so_in_words(clean_b5_tables):
    conn = clean_b5_tables
    chess = brand(conn, "constructed-chess")
    portfolio_entry(conn, "hook_type", "opponent_move")  # not borrowable

    assert "NO VALIDATED LEARNINGS YET" in playbook_prompt_region(conn, asset_id=chess)


def test_a_pooled_line_says_how_much_it_borrowed(clean_b5_tables):
    conn = clean_b5_tables
    words = brand(conn, "constructed-words")
    brand_entry(conn, words, "format", "reel", n_obs=4, borrowed=20.0)

    region = playbook_prompt_region(conn, asset_id=words)
    assert "n_obs=4" in region
    assert "prior worth 20 obs from other brands" in region


# ---------------------------------------------------------------------------
# attribute_beliefs_region -- the per-post generation read
# ---------------------------------------------------------------------------


def test_a_posts_region_reads_its_brands_beliefs_only(clean_b5_tables):
    conn = clean_b5_tables
    words = brand(conn, "constructed-words")
    portfolio_with_card_hooks(conn)
    brand_entry(conn, words, "format", "reel")

    region = attribute_beliefs_region(
        conn,
        asset_id=words,
        attributes={"format": "reel", "hook_type": "opponent_move"},
    )
    assert region is not None
    assert "format=reel" in region and "opponent_move" not in region
    assert BORROWED_HEADER not in region


def test_a_new_brands_post_borrows_only_matching_delivery_beliefs(clean_b5_tables):
    conn = clean_b5_tables
    chess = brand(conn, "constructed-chess")
    portfolio_with_card_hooks(conn)

    region = attribute_beliefs_region(
        conn,
        asset_id=chess,
        attributes={"format": "reel", "hook_type": "opponent_move"},
    )
    assert region is not None and region.startswith(BORROWED_HEADER)
    assert "format=reel" in region and "opponent_move" not in region

    assert (
        attribute_beliefs_region(
            conn, asset_id=chess, attributes={"hook_type": "opponent_move"}
        )
        is None
    ), "a hook is never borrowed, so a hook-only post has nothing to read"


# ---------------------------------------------------------------------------
# creative intel -- the page a person reads
# ---------------------------------------------------------------------------


def test_creative_intel_keeps_own_and_borrowed_apart(clean_b5_tables):
    conn = clean_b5_tables
    words = brand(conn, "constructed-words")
    chess = brand(conn, "constructed-chess")
    portfolio_with_card_hooks(conn)
    brand_entry(conn, words, "hook_type", "letter_set_open", borrowed=12.0)

    own, borrowed = creative_intel._entries(conn, words)
    assert [e["hypothesis"] for e in own] == [belief("hook_type", "letter_set_open")]
    assert borrowed == []
    assert "plus a prior worth 12 posts from other brands" in creative_intel._fmt(own[0])

    own, borrowed = creative_intel._entries(conn, chess)
    assert own == []
    assert {e["hypothesis"].split("=", 1)[0] for e in borrowed} == {"format", "time_block"}


def test_the_first_report_after_the_rollout_refuses_to_compare(tmp_path, monkeypatch):
    monkeypatch.setattr(creative_intel, "OUT_ROOT", tmp_path)
    snaps = tmp_path / "x" / "snapshots"
    snaps.mkdir(parents=True)
    base = {"asset": "x", "families": [], "published": 10, "scored": 5, "entries": []}
    (snaps / "1.json").write_text(json.dumps({**base, "generated_at": "2026-10-19T00:00"}))
    (snaps / "2.json").write_text(
        json.dumps({**base, "generated_at": "2026-10-26T00:00", "borrowed_entries": []})
    )
    assert "predates per-brand beliefs" in creative_intel.report("x")
