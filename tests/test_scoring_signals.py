"""
The measurement-layer fixes in `learning.scoring`, proven on constructed rows.

Three claims, each of which was FALSE before this pass and none of which any
existing test could see:

  1. AS-OF RANKING. `_comparator_values` used each comparator's LATEST reading
     (up to day 90) while the scored post is read at maturation (~day 3/10).
     Reach only accumulates, so every fresh score was biased DOWNWARD by
     construction -- the learner being taught that new posts underperform.
     The bias test below constructs the exact series that exposes it.

  2. THE COMPOSITE SEAM. The reward composite was reach-only, with no path for
     engagement or clicks to ever enter it. `COMPOSITE_SIGNAL_WEIGHTS` is that
     path: the new signals are computed and stored at weight 0.0, an unset key
     means 0.0 (fail-closed), and the composite today is bit-for-bit what it
     was. Enabling a signal is an operator edit to the dict, never code here --
     the weights these tests pass are TEST-SCOPED governance values, supplied
     explicitly the way this suite supplies `winsorize_fraction`.

  3. PERSISTENCE. The engagement rate and comparator count were computed,
     put in stage output, and dropped; migration 024's columns now hold them.

Every row is constructed; production evidence is not involved (the same
statement `tests/test_learning_scoring.py` opens with).
"""

from __future__ import annotations

import datetime as dt

import pytest

from learning import scoring
from learning.scoring import (
    COMPOSITE_SIGNAL_WEIGHTS,
    SIGNAL_CENTRAL_METRIC_RANK,
    SIGNAL_CLICKS_PER_REACH_PERCENTILE,
    SIGNAL_ENGAGEMENT_RATE_PERCENTILE,
    score_newly_matured,
    score_publication,
)
from tests.test_learning_scoring import (
    NOW,
    WINSORIZE,
    construct_channel,
    construct_comparison_set,
    construct_publication,
    construct_reading,
)


@pytest.fixture()
def db(clean_b5_tables):
    return clean_b5_tables


def _named_reading(conn, publication_id, metric_name, value, collected_at):
    """A reading under an arbitrary metric name (engagement fields, extras)."""
    conn.execute(
        "INSERT INTO metrics_timeseries (publication_id, metric_name, value, "
        "collected_at) VALUES (%s, %s, %s, %s)",
        (publication_id, metric_name, value, collected_at),
    )


def _content_uuid(conn, publication_id) -> str:
    return conn.execute(
        "SELECT i.uuid::text FROM content_items i "
        "  JOIN publications p ON p.content_item_id = i.id WHERE p.id = %s",
        (publication_id,),
    ).fetchone()[0]


def _click(conn, uuid, *, family, clicked_at):
    conn.execute(
        "INSERT INTO link_clicks (post_uuid, destination, user_agent_family, "
        "clicked_at) VALUES (%s, 'android', %s, %s)",
        (uuid, family, clicked_at),
    )


# ---------------------------------------------------------------------------
# 1. The comparator age bias
# ---------------------------------------------------------------------------


def test_a_fresh_score_ranks_against_maturation_age_readings_not_day_forty(db):
    """
    THE BIAS, constructed exactly: three old comparators whose maturation-age
    readings were 100 and whose later readings grew to 10,000, against a
    freshly matured subject reading 350.

    The old latest-read ranked 350 against three 10,000s -> percentile 0.0,
    however well the fresh post actually did at the same age. As-of ranking
    reads each comparator at ITS OWN maturation cutoff -> 350 against three
    100s -> percentile 1.0. The two answers are the two ends of the scale, so
    this cannot pass by accident of tie-splitting.
    """
    channel = construct_channel(db, platform="tiktok")
    for days_ago in (40.0, 41.0, 42.0):
        comparator = construct_publication(db, channel, days_ago=days_ago)
        published_at = NOW - dt.timedelta(days=days_ago)
        # The maturation-age reading (day 10 of a 10-day window)...
        construct_reading(
            db, comparator, 100.0,
            platform="tiktok",
            collected_at=published_at + dt.timedelta(days=10),
        )
        # ...and the accumulated one the old code would have used.
        construct_reading(
            db, comparator, 10_000.0,
            platform="tiktok",
            collected_at=published_at + dt.timedelta(days=35),
        )

    subject = construct_publication(db, channel, days_ago=10.5)
    construct_reading(db, subject, 350.0, platform="tiktok", collected_at=NOW)

    score = score_publication(
        db, subject, now=NOW, winsorize_fraction=WINSORIZE
    )
    assert score.percentile_rank == 1.0, (
        f"percentile {score.percentile_rank}: the subject out-performed every "
        f"comparator AT THE SAME AGE and must rank first; 0.0 here is the "
        f"latest-read age bias this fix removes"
    )
    assert score.comparators == 3


def test_a_comparator_with_only_late_readings_still_counts(db):
    """
    The fallback direction: a comparator whose series only STARTS after its
    as-of cutoff (the shape every pre-existing fixture in this suite has --
    one reading at NOW for a post published 30 days ago) is read at its
    EARLIEST reading rather than dropped into TOO_FEW_COMPARATORS. Dropping
    it would shrink the reward pool (REQ-005's evidence) to fix a bias, which
    is the wrong trade.
    """
    channel = construct_channel(db, platform="tiktok")
    construct_comparison_set(db, channel, [100.0, 200.0])  # readings at NOW

    subject = construct_publication(db, channel, days_ago=10.5)
    construct_reading(db, subject, 150.0, platform="tiktok", collected_at=NOW)

    score = score_publication(
        db, subject, now=NOW, winsorize_fraction=WINSORIZE
    )
    assert score.comparators == 2
    assert score.percentile_rank == 0.5


# ---------------------------------------------------------------------------
# 2. The composite seam
# ---------------------------------------------------------------------------


def _seed_engagement_scenario(db, platform="instagram"):
    """
    A matured instagram subject with HIGH reach-rank and LOW engagement, and
    two comparators with the reverse -- so any nonzero engagement weight must
    MOVE the composite, and a zero weight must not.
    """
    channel = construct_channel(db, platform=platform)
    for days_ago, reach, likes in ((30.0, 100.0, 50.0), (31.0, 200.0, 90.0)):
        comparator = construct_publication(db, channel, days_ago=days_ago)
        at = NOW - dt.timedelta(days=days_ago - 3)
        construct_reading(db, comparator, reach, platform=platform, collected_at=at)
        _named_reading(db, comparator, f"{platform}.likes", likes, at)

    subject = construct_publication(db, channel, days_ago=3.5)
    construct_reading(db, subject, 1000.0, platform=platform, collected_at=NOW)
    _named_reading(db, subject, f"{platform}.likes", 10.0, NOW)
    return subject


def test_with_the_shipped_weights_engagement_count_moves_the_composite(db):
    """
    Operator 2026-10-30: reach and the engagement COUNT, half each; re-set
    2026-11-24 to 0.1 reach / 0.9 engagement. The subject is first on reach
    and last on likes, so the composite is the central blend at reach's weight
    only -- reach alone no longer wins the reward.
    """
    subject = _seed_engagement_scenario(db)
    score = score_publication(db, subject, now=NOW, winsorize_fraction=WINSORIZE)

    # Ranks: subject reach 1000 over comparators (100, 200) at their own age.
    assert score.percentile_rank == 1.0
    # Small n -> winsorize is a no-op -> trend rank equals the central rank.
    central = (
        scoring.COMPOSITE_WEIGHTS["central"] * 1.0
        + scoring.COMPOSITE_WEIGHTS["trend"] * 1.0
    )
    # 10 likes against 50 and 90 ranks last: engagement count percentile 0.0.
    w = COMPOSITE_SIGNAL_WEIGHTS
    assert score.composite_score == pytest.approx(
        w[SIGNAL_CENTRAL_METRIC_RANK] * central
        + w[scoring.SIGNAL_ENGAGEMENT_COUNT_PERCENTILE] * 0.0
    )
    assert score.composite_score < 0.5 * central

    # Engagement 10/1000 against comparators at 0.5 and 0.45 ranks LAST.
    assert score.engagement is not None and score.engagement.value == 0.01
    assert score.engagement_rate_percentile == 0.0


def test_our_own_first_comment_is_not_engagement_but_a_persons_comment_is(db):
    """
    2026-10-30: the provider's `comments` metric counts the system's own
    install-link comment, so it is not read. Audience comments come from
    own_post_comments, which never holds our own.
    """
    subject = _seed_engagement_scenario(db)
    # The provider says 3 comments; none of them is a person's.
    _named_reading(db, subject, "instagram.comments", 3.0, NOW)
    score = score_publication(db, subject, now=NOW, winsorize_fraction=WINSORIZE)
    assert score.engagement.numerator == 10.0

    subject_b = _seed_engagement_scenario(db)
    db.execute(
        "INSERT INTO own_post_comments (publication_id, platform_comment_id, body, "
        "commented_at, fetched_at) VALUES (%s, 'c1', 'Definitely coffee!', %s, %s)",
        (subject_b, NOW - dt.timedelta(hours=1), NOW),
    )
    score_b = score_publication(db, subject_b, now=NOW, winsorize_fraction=WINSORIZE)
    assert score_b.engagement.numerator == 11.0


def test_an_unset_weight_key_means_zero_and_report_only(db):
    """
    Fail-closed: weights that never mention the new signals and weights that
    name them at 0.0 are the SAME composite -- there is no code path on which
    an absent key becomes an invented weight.
    """
    subject_a = _seed_engagement_scenario(db)
    score_a = score_publication(
        db, subject_a, now=NOW, winsorize_fraction=WINSORIZE,
        signal_weights={SIGNAL_CENTRAL_METRIC_RANK: 1.0},
    )
    subject_b = _seed_engagement_scenario(db)
    score_b = score_publication(
        db, subject_b, now=NOW, winsorize_fraction=WINSORIZE,
        signal_weights={
            SIGNAL_CENTRAL_METRIC_RANK: 1.0,
            SIGNAL_ENGAGEMENT_RATE_PERCENTILE: 0.0,
            SIGNAL_CLICKS_PER_REACH_PERCENTILE: 0.0,
        },
    )
    assert score_a.composite_score == score_b.composite_score


def test_a_nonzero_weight_is_a_data_change_that_moves_the_composite(db):
    """
    Enabling a signal is a weights change and nothing else -- no code edit, no
    new column, no schema. The weight here is TEST-SCOPED (this suite's
    explicit-governance convention); the production dict stays at zero until
    an operator decides otherwise.
    """
    subject = _seed_engagement_scenario(db)
    score = score_publication(
        db, subject, now=NOW, winsorize_fraction=WINSORIZE,
        signal_weights={
            SIGNAL_CENTRAL_METRIC_RANK: 1.0,
            SIGNAL_ENGAGEMENT_RATE_PERCENTILE: 1.0,
        },
    )
    # central blend 1.0, engagement percentile 0.0, equal weights -> 0.5.
    assert score.composite_score == 0.5
    assert 0.0 <= score.composite_score <= 1.0


def test_the_shipped_weights_are_reach_and_engagement_count(db):
    """
    The governance surface itself. Operator 2026-10-30 ("more likes and
    comments for each post"): reach and the engagement COUNT, half each;
    re-set 2026-11-24 to 0.1 reach / 0.9 engagement ("any likes shares or
    comments"). The
    rate and clicks stay UNSET, which is what makes "an unset key means 0.0"
    the load-bearing rule rather than a redundancy. A future hand changing a
    number here is making a governance decision and this test makes them say so.
    """
    from learning.scoring import SIGNAL_ENGAGEMENT_COUNT_PERCENTILE

    assert COMPOSITE_SIGNAL_WEIGHTS == {
        SIGNAL_CENTRAL_METRIC_RANK: 0.1,
        SIGNAL_ENGAGEMENT_COUNT_PERCENTILE: 0.9,
    }
    assert SIGNAL_ENGAGEMENT_RATE_PERCENTILE not in COMPOSITE_SIGNAL_WEIGHTS
    assert SIGNAL_CLICKS_PER_REACH_PERCENTILE not in COMPOSITE_SIGNAL_WEIGHTS


# ---------------------------------------------------------------------------
# 3. Persistence (migration 024)
# ---------------------------------------------------------------------------


def test_engagement_rate_basis_and_comparator_count_persist_on_the_row(db):
    subject = _seed_engagement_scenario(db)
    score_publication(db, subject, now=NOW, winsorize_fraction=WINSORIZE)

    row = db.execute(
        "SELECT engagement_rate, engagement_basis, comparators "
        "  FROM post_scores WHERE publication_id = %s",
        (subject,),
    ).fetchone()
    assert row is not None
    assert float(row[0]) == 0.01
    assert row[1] == "reach"
    assert int(row[2]) == 2


def test_a_post_with_no_denominator_persists_null_not_zero(db):
    """
    NULL and 0.0 are opposite pieces of news (the `MaturedPostScore`
    discipline, now applied to the new columns): a tiktok subject with only a
    views series has no engagement denominator, so the row says NOTHING was
    measured -- and the paired CHECK keeps the basis NULL with it.
    """
    channel = construct_channel(db, platform="tiktok")
    construct_comparison_set(db, channel, [100.0, 200.0])
    subject = construct_publication(db, channel, days_ago=10.5)
    construct_reading(db, subject, 150.0, platform="tiktok", collected_at=NOW)

    score = score_publication(db, subject, now=NOW, winsorize_fraction=WINSORIZE)
    assert score.engagement is None

    row = db.execute(
        "SELECT engagement_rate, engagement_basis, comparators "
        "  FROM post_scores WHERE publication_id = %s",
        (subject,),
    ).fetchone()
    assert row[0] is None and row[1] is None
    assert int(row[2]) == 2


# ---------------------------------------------------------------------------
# 4. Clicks: bot-excluded, windowed to the as-of cutoff
# ---------------------------------------------------------------------------


def test_clicks_are_bot_excluded_and_windowed_to_the_maturation_read(db):
    subject = _seed_engagement_scenario(db)
    uuid = _content_uuid(db, subject)
    published_at = db.execute(
        "SELECT published_at FROM publications WHERE id = %s", (subject,)
    ).fetchone()[0]

    # Two humans inside the window, one bot inside it, one human far past the
    # as-of cutoff (instagram window 3 + margin 4 = 7 days).
    _click(db, uuid, family="android", clicked_at=published_at + dt.timedelta(days=1))
    _click(db, uuid, family="ios", clicked_at=published_at + dt.timedelta(days=2))
    _click(db, uuid, family="bot", clicked_at=published_at + dt.timedelta(days=1))
    _click(db, uuid, family="android", clicked_at=published_at + dt.timedelta(days=30))

    score = score_publication(db, subject, now=NOW, winsorize_fraction=WINSORIZE)
    assert score.clicks == 2, (
        f"clicks={score.clicks}: the bot must not count (link unfurlers hit "
        f"every caption URL) and neither may a click after the as-of cutoff"
    )
    # 2 clicks over the subject's reach of 1000, and a rank of 1.0 against
    # comparators whose zero clicks over positive reach are genuine zeros.
    assert score.clicks_per_reach == 2 / 1000.0
    assert score.clicks_per_reach_percentile == 1.0


# ---------------------------------------------------------------------------
# 5. The stage output carries the new signals and the weights in force
# ---------------------------------------------------------------------------


def test_the_stage_output_reports_signals_and_echoes_the_weights(db):
    subject = _seed_engagement_scenario(db)
    outcome = score_newly_matured(db, now=NOW, winsorize_fraction=WINSORIZE)
    output = outcome.as_output()

    assert output["composite_signal_weights"] == COMPOSITE_SIGNAL_WEIGHTS
    signals = {
        entry["publication_id"]: entry for entry in output["engagement_signals"]
    }
    assert subject in signals
    entry = signals[subject]
    assert entry["engagement_rate_percentile"] == 0.0
    assert entry["clicks"] == 0
    decomposition = entry["decomposition"]
    # The read-time decomposition names its parts; unmeasured ones are None,
    # never zero. (Shares tracked as one signal among several -- the IG
    # "sends is #1" claim is [M], so no rank exists anywhere to assert.)
    assert set(decomposition) == {
        "shares_rate", "saves_rate", "ctr", "ig_reels_avg_watch_time", "follows",
    }
    assert decomposition["shares_rate"] is None
    assert decomposition["follows"] is None
