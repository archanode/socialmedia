"""
Per-brand learning, stage 2: the fold, the scoring sweep and the backfill.

`tests/test_per_asset_pooling.py` owns the pooling arithmetic and the writers;
this file owns what feeds them -- each post counted once at its brand and once
at the portfolio, a brand's run scoring its own posts, and the one-time backfill
re-counting pre-037 history so the two levels agree.

Every row here is CONSTRUCTED. No post, brand or outcome in this file is real.
"""

from __future__ import annotations

import datetime as dt

import pytest

from agents.roster import GROWTH_AGENT_ROLE
from learning import genres as genres_module
from learning import scoring
from learning.genres import genres_by_asset_id
from learning.playbook import EVIDENCE_SOURCE_OWN_POOLED, read_playbook_entries
from learning.posteriors import (
    asset_belief_keys,
    audit_hierarchy,
    read_posterior,
    update_posterior,
)
from learning.scorecards import write_post_score
from learning.scoring import AssetBackfillPending, fold_scored_publications
from ops import backfill_asset_posteriors as backfill
from orchestrator.stages import learning_stage

NOW = dt.datetime(2026, 10, 25, 12, 0, tzinfo=dt.timezone.utc)
WINSORIZE = 0.05


# ---------------------------------------------------------------------------
# Constructed rows
# ---------------------------------------------------------------------------


def brand(conn, slug, *, status="active"):
    """A CONSTRUCTED brand with one channel; returns (asset_id, channel_id)."""
    asset_id = int(
        conn.execute(
            "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
            (slug, slug, status),
        ).fetchone()[0]
    )
    channel_id = int(
        conn.execute(
            "INSERT INTO channels (asset_id, platform, handle, status) "
            "VALUES (%s, 'instagram', %s, 'active') RETURNING id",
            (asset_id, f"@{slug}"),
        ).fetchone()[0]
    )
    return asset_id, channel_id


def post(conn, owner, *, hook="question", composite=None):
    """One CONSTRUCTED published post; scored when `composite` is given."""
    asset_id, channel_id = owner
    item_id = int(
        conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image', 'published') RETURNING id",
            (asset_id,),
        ).fetchone()[0]
    )
    conn.execute(
        "INSERT INTO content_attributes "
        "(content_item_id, hook_type, format, topic_cluster, cta_type, "
        " length_bucket, time_block) "
        "VALUES (%s, %s, 'single_image', 'constructed', 'none', 'short', 'evening')",
        (item_id, hook),
    )
    publication_id = int(
        conn.execute(
            "INSERT INTO publications (content_item_id, channel_id, "
            "idempotency_key, platform_post_id, ai_disclosed, status, "
            "published_at) VALUES (%s, %s, %s, %s, true, 'published', %s) "
            "RETURNING id",
            (
                item_id,
                channel_id,
                f"constructed:{item_id}",
                f"post-{item_id}",
                NOW - dt.timedelta(days=20),
            ),
        ).fetchone()[0]
    )
    if composite is not None:
        write_post_score(
            conn,
            scored_by=GROWTH_AGENT_ROLE,
            publication_id=publication_id,
            matured_at=NOW,
            percentile_rank=composite,
            composite_score=composite,
            breakout=False,
            negative_signal_flag=False,
            negative_signal_unmeasurable=True,
        )
    return publication_id


def pre_037_fold(conn, publication_ids, *, run_id=None):
    """
    History as the pre-037 fold wrote it: ONE pool across every brand, the
    portfolio rows only, and ledger rows with no brand-level timestamp.
    """
    pool = scoring.build_reward_pool(conn, publication_ids, winsorize_fraction=WINSORIZE)
    tally = {}
    for observation in pool.observations:
        values = scoring._attributes_of(conn, observation.publication_id)
        # Non-levels (a pre-038 row's story_type) are not beliefs, at either
        # level -- the same rule the real fold applies.
        for column, value in scoring._belief_attributes(values):
            counts = tally.setdefault((column, value), [0, 0])
            counts[0 if observation.is_success else 1] += 1
    for (attribute, value), (successes, failures) in sorted(tally.items()):
        update_posterior(
            conn,
            scope="global",
            attribute=attribute,
            value=value,
            successes=successes,
            failures=failures,
        )
    for publication_id in publication_ids:
        conn.execute(
            "INSERT INTO posterior_folds (publication_id, run_id) VALUES (%s, %s)",
            (publication_id, run_id),
        )


def history_run(conn, asset_id):
    return int(
        conn.execute(
            "INSERT INTO pipeline_runs (asset_id, pipeline_type, status) "
            "VALUES (%s, 'learning', 'completed') RETURNING id",
            (asset_id,),
        ).fetchone()[0]
    )


def own(conn, asset_id, attribute, value):
    record = read_posterior(
        conn, scope="asset", asset_id=asset_id, attribute=attribute, value=value
    )
    if record is None:
        return None
    return (
        record.alpha - record.prior_alpha,
        record.beta - record.prior_beta,
        record.n_obs,
    )


# ---------------------------------------------------------------------------
# 1. The fold: two levels, one count, per-brand winsorization
# ---------------------------------------------------------------------------


def test_each_post_is_counted_at_its_brand_and_once_at_the_portfolio(clean_b5_tables):
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    chess = brand(conn, "constructed-chess")
    ids = [post(conn, gin, hook="cards", composite=0.9) for _ in range(3)]
    ids += [post(conn, chess, hook="mate", composite=0.1) for _ in range(2)]

    result = fold_scored_publications(conn, ids, winsorize_fraction=WINSORIZE)

    assert own(conn, gin[0], "hook_type", "cards") == (3, 0, 3)
    assert own(conn, chess[0], "hook_type", "mate") == (0, 2, 2)
    assert own(conn, chess[0], "hook_type", "cards") is None, (
        "a brand holds a row only for what it posted -- missing is not zero"
    )
    portfolio = read_posterior(
        conn, scope="global", attribute="format", value="single_image"
    )
    assert (portfolio.n_obs, portfolio.alpha - portfolio.prior_alpha) == (5, 3)
    assert audit_hierarchy(conn) == ()
    assert {u.asset_id for u in result.asset_updates} == {gin[0], chess[0]}
    assert all(u.asset_id is None for u in result.updates)
    stamped = conn.execute(
        "SELECT count(*) FROM posterior_folds WHERE asset_folded_at IS NOT NULL"
    ).fetchone()[0]
    assert stamped == 5


def test_a_second_fold_of_the_same_posts_moves_neither_level(clean_b5_tables):
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    ids = [post(conn, gin, composite=0.9) for _ in range(3)]
    fold_scored_publications(conn, ids, winsorize_fraction=WINSORIZE)

    again = fold_scored_publications(conn, ids, winsorize_fraction=WINSORIZE)

    assert again.updates == () and again.asset_updates == ()
    assert own(conn, gin[0], "format", "single_image") == (3, 0, 3)
    assert audit_hierarchy(conn) == ()


def test_each_brand_is_winsorized_within_itself(clean_b5_tables):
    """
    Decision 6. Forty card posts with two spikes and two chess posts that both
    did well: pooled together the 5% cap takes the two highest values -- the
    chess posts' -- and calls them failures. Per brand, two posts are too few
    for the cap to name one, and they stay successes.
    """
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    chess = brand(conn, "constructed-chess")
    ids = [post(conn, gin, hook="cards", composite=0.1) for _ in range(38)]
    ids += [post(conn, chess, hook="mate", composite=0.99) for _ in range(2)]

    calls = []

    def recording_winsorize(values, fraction):
        calls.append(len(values))
        return scoring._winsorize(values, fraction)

    result = fold_scored_publications(
        conn, ids, winsorize_fraction=WINSORIZE, winsorize=recording_winsorize
    )

    assert sorted(calls) == [2, 38], "one cap per brand, over that brand's posts only"
    assert own(conn, chess[0], "hook_type", "mate") == (2, 0, 2)
    assert dict(result.pools_by_asset).keys() == {gin[0], chess[0]}
    assert len(result.pool.observations) == 40


def test_the_fold_refuses_while_history_waits_for_the_backfill(clean_b5_tables):
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    old = [post(conn, gin, composite=0.9)]
    pre_037_fold(conn, old)
    new = [post(conn, gin, composite=0.9)]

    with pytest.raises(AssetBackfillPending) as refusal:
        fold_scored_publications(conn, new, winsorize_fraction=WINSORIZE)

    assert refusal.value.pending == 1
    assert asset_belief_keys(conn, gin[0]) == ()
    assert scoring.already_folded(conn, new) == frozenset()


# ---------------------------------------------------------------------------
# 2. A brand's run scores and folds its own posts, plus paused brands' leftovers
# ---------------------------------------------------------------------------


def test_a_brands_scoring_candidates_are_its_own_and_paused_brands(clean_b5_tables):
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    chess = brand(conn, "constructed-chess")
    paused = brand(conn, "constructed-paused", status="paused")
    mine = post(conn, gin)
    theirs = post(conn, chess)
    orphan = post(conn, paused)

    assert scoring._unscored_candidates(conn, gin[0]) == [mine, orphan]
    assert scoring._unscored_candidates(conn, chess[0]) == [theirs, orphan]
    assert scoring._unscored_candidates(conn) == [mine, theirs, orphan]


def test_a_brands_learning_run_folds_its_own_posts_and_writes_pooled_entries(
    clean_b5_tables,
):
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    chess = brand(conn, "constructed-chess")
    paused = brand(conn, "constructed-paused", status="paused")
    mine = [post(conn, gin, hook="cards", composite=0.9) for _ in range(3)]
    theirs = [post(conn, chess, hook="mate", composite=0.9) for _ in range(2)]
    orphan = [post(conn, paused, hook="cards", composite=0.1)]
    run_id = history_run(conn, gin[0])

    output = learning_stage.run_posteriors(run_id, 0, conn)

    assert scoring.already_folded(conn, mine + orphan + theirs) == frozenset(
        mine + orphan
    ), "another active brand's posts wait for that brand's own run"
    assert set(output["by_asset"]) == {str(gin[0]), str(paused[0])}
    assert output["orphans_folded"] == orphan
    assert audit_hierarchy(conn) == ()

    entries = read_playbook_entries(conn, scope="asset", asset_id=gin[0])
    assert entries, "the run's own brand gets its pooled entries"
    assert {e.evidence_source for e in entries} == {EVIDENCE_SOURCE_OWN_POOLED}
    cards = next(e for e in entries if e.hypothesis.startswith("hook_type=cards"))
    assert cards.n_obs == 3, "n_obs is the brand's own posts, never the borrowed mass"
    assert cards.prior_pseudo_obs > 0, "the paused brand's card post lends a prior"
    summary = output["brand_playbook"][str(gin[0])]
    assert summary["entries_written"] == len(entries)


def test_a_rerun_with_nothing_new_adds_no_playbook_history(clean_b5_tables):
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    other = brand(conn, "constructed-other")
    for _ in range(3):
        post(conn, gin, composite=0.9)
    post(conn, other, composite=0.1)
    fold_scored_publications(
        conn,
        [int(r[0]) for r in conn.execute("SELECT publication_id FROM post_scores")],
        winsorize_fraction=WINSORIZE,
    )

    first = learning_stage.refresh_brand_playbook(
        conn, asset_ids=[gin[0]], precision=None, support=None
    )
    rows = conn.execute("SELECT count(*) FROM playbook").fetchone()[0]
    second = learning_stage.refresh_brand_playbook(
        conn, asset_ids=[gin[0]], precision=None, support=None
    )

    assert first[str(gin[0])]["entries_written"] > 0
    assert second[str(gin[0])]["entries_written"] == 0
    assert second[str(gin[0])]["entries_unchanged"] == first[str(gin[0])]["entries_written"]
    assert conn.execute("SELECT count(*) FROM playbook").fetchone()[0] == rows


# ---------------------------------------------------------------------------
# 3. The backfill
# ---------------------------------------------------------------------------


@pytest.fixture
def history(clean_b5_tables):
    """
    Two pre-037 folds. The first pools a card brand's 38 posts with a chess
    brand's 2 good ones, so the shared 5% cap turns the chess posts into
    failures -- the case a per-brand recount would get wrong.
    """
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    chess = brand(conn, "constructed-chess")
    first = [post(conn, gin, hook="cards", composite=0.1) for _ in range(38)]
    first += [post(conn, chess, hook="mate", composite=0.99) for _ in range(2)]
    pre_037_fold(conn, first, run_id=history_run(conn, gin[0]))
    second = [post(conn, gin, hook="cards", composite=0.9) for _ in range(2)]
    pre_037_fold(conn, second)
    return conn, gin[0], chess[0]


def test_a_dry_run_writes_nothing_and_says_it_would_audit_clean(history):
    conn, gin, chess = history

    report = backfill.run_backfill(conn, apply=False)

    assert not report.applied
    assert report.rows_written > 0 and report.discrepancies == ()
    assert report.plan.folds_replayed == 2
    assert report.plan.observations == 42
    assert asset_belief_keys(conn, gin) == ()
    assert scoring.asset_backfill_pending(conn) == 42


def test_the_backfill_reproduces_how_history_was_first_counted(history):
    conn, gin, chess = history

    report = backfill.run_backfill(conn, apply=True, trigger_enabled=False)

    assert report.applied and report.discrepancies == ()
    assert own(conn, chess, "hook_type", "mate") == (0, 2, 2), (
        "the chess posts were failures in the pool that counted them; the "
        "brand row must say what the portfolio row already says"
    )
    assert own(conn, gin, "hook_type", "cards") == (2, 38, 40)
    assert audit_hierarchy(conn) == ()
    assert scoring.asset_backfill_pending(conn) == 0
    entries = read_playbook_entries(conn, scope="asset", asset_id=chess)
    assert entries and {e.evidence_source for e in entries} == {
        EVIDENCE_SOURCE_OWN_POOLED
    }


def test_after_the_backfill_the_per_brand_fold_runs_and_still_balances(history):
    conn, gin, chess = history
    backfill.run_backfill(conn, apply=True, trigger_enabled=False)
    new = [post(conn, (chess, _channel_of(conn, chess)), hook="mate", composite=0.9)]

    fold_scored_publications(conn, new, winsorize_fraction=WINSORIZE)

    assert own(conn, chess, "hook_type", "mate") == (1, 2, 3)
    assert audit_hierarchy(conn) == ()


def test_history_that_does_not_add_up_rolls_the_whole_backfill_back(history):
    conn, gin, chess = history
    # A portfolio success no ledger row explains.
    update_posterior(
        conn,
        scope="global",
        attribute="hook_type",
        value="mate",
        successes=1,
        failures=0,
    )

    report = backfill.run_backfill(conn, apply=True, trigger_enabled=False)

    assert not report.applied
    assert [(d.attribute, d.value) for d in report.discrepancies] == [
        ("hook_type", "mate")
    ]
    assert asset_belief_keys(conn, chess) == ()
    assert scoring.asset_backfill_pending(conn) == 42


def test_apply_refuses_while_the_learning_trigger_is_on(history):
    conn, _, _ = history
    with pytest.raises(backfill.BackfillPreflightRefused):
        backfill.run_backfill(conn, apply=True, trigger_enabled=True)


def test_the_backfill_refuses_while_a_learning_run_is_in_flight(history):
    conn, gin, _ = history
    conn.execute(
        "INSERT INTO pipeline_runs (asset_id, pipeline_type, status) "
        "VALUES (%s, 'learning', 'running')",
        (gin,),
    )
    with pytest.raises(backfill.BackfillPreflightRefused):
        backfill.run_backfill(conn, apply=False)


def _channel_of(conn, asset_id):
    return int(
        conn.execute(
            "SELECT id FROM channels WHERE asset_id = %s ORDER BY id LIMIT 1",
            (asset_id,),
        ).fetchone()[0]
    )


# ---------------------------------------------------------------------------
# 4. The genre map
# ---------------------------------------------------------------------------


def test_the_operators_genres_are_read_from_the_brand_files(clean_b5_tables):
    conn = clean_b5_tables
    ids = {
        slug: brand(conn, slug)[0]
        for slug in (
            "ginrummysuper",
            "oliver-vip-gin",
            "word-match",
            "blitzmate",
            "e4-chess-trainer",
            "constructed-no-file",
        )
    }

    genres = genres_by_asset_id(conn)

    assert {slug: genres[i] for slug, i in ids.items()} == {
        "ginrummysuper": "card",
        "oliver-vip-gin": "card",
        "word-match": "word",
        "blitzmate": "chess",
        "e4-chess-trainer": "chess",
        "constructed-no-file": None,
    }


def test_a_genre_that_is_not_a_word_is_refused(clean_b5_tables, tmp_path, monkeypatch):
    conn = clean_b5_tables
    brand(conn, "constructed-bad")
    (tmp_path / "constructed-bad.yaml").write_text("learning_genre: 3\n", encoding="utf-8")
    monkeypatch.setattr(genres_module, "ASSETS_DIR", tmp_path)

    with pytest.raises(ValueError, match="learning_genre"):
        genres_by_asset_id(conn)
