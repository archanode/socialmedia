"""
The learning spine, end to end, on CONSTRUCTED rows.

Read this before believing any number below
---------------------------------------------
Production holds ZERO KPI observations: `metrics_timeseries` 0, `post_scores` 0,
`posteriors` 0, `playbook` 0, `experiments` 0 (verified 2026-09-06), and the two
publications this system ever made were deleted from the platforms. Every row
this file scores was built by this file. Nothing here is evidence about content,
about attributes, or about what works -- it is evidence about MECHANISM: that
the gate refuses, that the arithmetic stays in range, that the provenance is
structural, and that the pipeline runs on the production state machine.

Every fixture and helper below says `constructed` in its name or its docstring
for exactly that reason. CLAUDE.md puts this phase last because "it needs
accumulated real data to be anything other than untested code", and the honest
job of this plan is to be correct and ready and to fail closed until data
arrives.

What each section proves
--------------------------
1. Arithmetic -- percentile, log-before-rank, winsorization, the [0, 1] bound.
2. The typed accessors -- posteriors and playbook, provenance and no truthiness.
3. The tracer -- create_run -> resume_run -> post_scores -> posterior ->
   a playbook row read back as a typed entry, every assertion reading the
   database.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import math

import pytest

from config import settings
from learning import playbook as playbook_module
from learning import posteriors as posteriors_module
from learning import scoring
from learning.playbook import (
    EVIDENCE_SOURCE_COMPETITOR_PRIOR,
    EVIDENCE_SOURCE_OWN,
    PlaybookEntry,
    read_playbook_entries,
    render_for_agent_context,
    write_playbook_entry,
)
from learning.posteriors import (
    PriorAlreadySeeded,
    PriorTooStrong,
    credible_interval,
    read_posterior,
    seed_prior,
    update_posterior,
)
from learning.scoring import (
    CompositeOutOfRange,
    ScoringUnmeasurable,
    score_newly_matured,
    score_publication,
)
from orchestrator.stages import learning_stage
from orchestrator.state_machine import create_run, load_stages, resume_run
from tests.conftest import seed_content_attributes

#: A fixed "now" so every constructed age is exact rather than clock-dependent.
NOW = dt.datetime(2026, 9, 7, 12, 0, tzinfo=dt.timezone.utc)

#: Supplied EXPLICITLY at every call site in this file. The production default
#: exists in `learning.scoring`, and a test that inherited it would be proving
#: the default rather than the behaviour -- the same rule Phase 5 applied to
#: `exploration_floor`.
WINSORIZE = 0.05


# ---------------------------------------------------------------------------
# Constructed-row helpers. Nothing here models a measurement.
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class ConstructedChannel:
    asset_id: int
    channel_id: int
    platform: str


def construct_channel(conn, *, platform: str = "tiktok") -> ConstructedChannel:
    """A CONSTRUCTED asset+channel. No brand, no account, no real handle."""
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) "
        "ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        (f"constructed-{platform}", "Constructed Asset", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, platform, f"@constructed_{platform}", "active"),
    ).fetchone()[0]
    return ConstructedChannel(asset_id, channel_id, platform)


def construct_publication(
    conn,
    channel: ConstructedChannel,
    *,
    days_ago: float,
    kind: str = "video",
    now: dt.datetime = NOW,
    metrics_state: str | None = None,
    with_attributes: bool = True,
) -> int:
    """
    One CONSTRUCTED published publication, back-dated by `days_ago`.

    `metrics_state` is written directly rather than through the collector: this
    file is testing what the SCORER does with a state, not how the state comes
    to be there (`tests/test_metrics_collector.py` owns that, and owns the
    transitions).
    """
    content_item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, %s, %s) RETURNING id",
        (channel.asset_id, kind, "published"),
    ).fetchone()[0]
    if with_attributes:
        seed_content_attributes(conn, content_item_id)
    published_at = now - dt.timedelta(days=days_ago)
    publication_id = conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, "
        "idempotency_key, platform_post_id, ai_disclosed, status, "
        "published_at, metrics_state) "
        "VALUES (%s, %s, %s, %s, true, 'published', %s, %s) RETURNING id",
        (
            content_item_id,
            channel.channel_id,
            f"constructed:{content_item_id}:{channel.channel_id}",
            f"post-{content_item_id}",
            published_at,
            metrics_state,
        ),
    ).fetchone()[0]
    return int(publication_id)


def construct_reading(
    conn,
    publication_id: int,
    value: float,
    *,
    platform: str = "tiktok",
    collected_at: dt.datetime = NOW,
) -> None:
    """One CONSTRUCTED `metrics_timeseries` row. No provider produced it."""
    conn.execute(
        "INSERT INTO metrics_timeseries (publication_id, metric_name, value, "
        "collected_at) VALUES (%s, %s, %s, %s)",
        (
            publication_id,
            scoring.CENTRAL_METRIC_BY_PLATFORM[platform],
            value,
            collected_at,
        ),
    )


def _stage_outputs(conn, run_id: int) -> dict[str, dict]:
    """
    Each stage's recorded `output_json`, read from the ROW.

    `load_stages` deliberately does not select `output_json` -- it is the resume
    cursor's query, and the cursor does not need it. What a stage RECORDED is a
    separate question, and reading it from the table is the point: a body's
    return value proves nothing about what survived the process boundary.
    """
    return {
        row[0]: dict(row[1] or {})
        for row in conn.execute(
            "SELECT stage_name, output_json FROM pipeline_stages "
            " WHERE run_id = %s ORDER BY id",
            (run_id,),
        ).fetchall()
    }


def construct_comparison_set(
    conn, channel: ConstructedChannel, values: list[float], *, days_ago: float = 30.0
) -> list[int]:
    """`len(values)` matured, read CONSTRUCTED publications on one channel."""
    ids = []
    for offset, value in enumerate(values):
        publication_id = construct_publication(
            conn, channel, days_ago=days_ago + offset
        )
        construct_reading(conn, publication_id, value, platform=channel.platform)
        ids.append(publication_id)
    return ids


# ---------------------------------------------------------------------------
# 1. The arithmetic
# ---------------------------------------------------------------------------


def test_the_window_comes_from_the_collector_and_is_not_restated():
    """
    REQ-004's window has ONE home. A second copy is how the collector's polling
    cadence and the scorer's gate drift into disagreeing about when a post is
    done, and the drift is invisible until a post is scored on numbers still
    moving.
    """
    from metrics import collector

    assert scoring.MATURATION_DAYS is collector.MATURATION_DAYS
    assert scoring.DEFAULT_MATURATION_DAYS is collector.DEFAULT_MATURATION_DAYS
    assert scoring.maturation_window_days("tiktok") == 10
    assert scoring.maturation_window_days("instagram") == 3
    # An unknown platform gets the LONGEST known window, not the shortest.
    assert (
        scoring.maturation_window_days("threads") == collector.DEFAULT_MATURATION_DAYS
    )


def test_the_comparison_window_is_the_retention_edge_imported():
    from metrics import collector

    assert scoring.COMPARISON_WINDOW_DAYS == collector.RETENTION_DAYS


def test_a_percentile_is_bounded_and_splits_ties():
    assert scoring._percentile_rank(5.0, [1.0, 2.0, 3.0]) == 1.0
    assert scoring._percentile_rank(0.0, [1.0, 2.0, 3.0]) == 0.0
    assert scoring._percentile_rank(2.0, [1.0, 2.0, 3.0]) == pytest.approx(0.5)
    with pytest.raises(ValueError):
        scoring._percentile_rank(1.0, [])


def test_the_log_transform_happens_before_the_rank_not_after():
    """
    The order IS the bound argument: the percentile of a log-transformed value
    is still a percentile, so `[0, 1]` survives. A log applied AFTER ranking
    would be an unbounded function of a bounded one, and `log(0)` is not even
    finite.

    Asserted as a property rather than by inspecting the source: a monotone
    transform cannot change a rank, so log-then-rank and rank must agree on
    every ordering -- which is exactly why doing it in this order is free.
    """
    raw = [10.0, 100.0, 1_000_000.0]
    logged = [scoring._log_transform(v) for v in raw]
    assert logged == sorted(logged)
    assert scoring._percentile_rank(
        scoring._log_transform(500.0), logged
    ) == scoring._percentile_rank(500.0, raw)
    assert math.isfinite(scoring._log_transform(0.0))


def test_winsorization_caps_the_top_tail_within_the_briefs_band():
    values = [1.0] * 95 + [1000.0] * 5
    capped = scoring._winsorize(values, 0.05)
    assert max(capped) == 1.0, "the top 5% must be pulled down to the rest"
    assert len(capped) == len(values)

    for outside in (0.0, 0.009, 0.06, 0.5, float("nan")):
        with pytest.raises(ValueError):
            scoring._winsorize(values, outside)


def test_winsorization_is_a_no_op_at_small_n_by_construction():
    """
    You cannot trim 5% of three posts. The honest answer is to trim nothing --
    always capping the maximum instead would delete the single most informative
    observation in a thin window, which is every window this project has.
    """
    values = [1.0, 2.0, 300.0]
    assert scoring._winsorize(values, 0.05) == values


def test_a_composite_outside_zero_to_one_is_a_typed_refusal():
    """
    06-RESEARCH's Pitfall 2, made mechanical. `agents.hypotheses.THRESHOLD_RANGE`
    pins `composite_score` to [0, 1] as a CROSS-PHASE contract: an out-of-range
    value dead-letters every Phase 5 cascade that evaluates a composite_score
    hypothesis against it.

    A typed exception and not a bare `assert`, because `python -O` strips
    asserts and this is the one boundary where losing the check turns a number
    into a row.
    """
    from agents.hypotheses import THRESHOLD_RANGE

    assert THRESHOLD_RANGE == (0.0, 1.0)
    assert 0.0 <= scoring._composite(1.0, 1.0) <= 1.0
    assert scoring._composite(1.0, 1.0) == pytest.approx(1.0)
    assert scoring._composite(0.0, 0.0) == pytest.approx(0.0)
    for bad in (1.5, -0.1, float("nan"), float("inf")):
        with pytest.raises(CompositeOutOfRange):
            scoring._composite(bad, 0.5)


def test_the_composite_weights_are_an_average_and_not_a_sum():
    """
    The structural reason the bound holds. A sum of three [0, 1] inputs lives in
    [0, 3]; a weighted average of them lives in [0, 1]. This is the invariant a
    later edit to the formula would have to break on purpose.
    """
    assert sum(scoring.COMPOSITE_WEIGHTS.values()) == pytest.approx(1.0)
    assert all(w >= 0 for w in scoring.COMPOSITE_WEIGHTS.values())


def test_no_platform_gets_a_guessed_central_metric():
    """
    `CENTRAL_METRIC_BY_PLATFORM` has no fallback. A platform nobody has chosen a
    metric for must refuse: a comparison set built from a metric nobody chose is
    a number with no meaning attached, and it would look exactly like one that
    does.
    """
    with pytest.raises(ScoringUnmeasurable) as caught:
        scoring._central_metric("threads")
    assert caught.value.reason == ScoringUnmeasurable.NO_CENTRAL_METRIC


# ---------------------------------------------------------------------------
# 2. Percentile scoring against constructed history
# ---------------------------------------------------------------------------


def test_a_matured_post_is_ranked_against_its_own_channels_history(
    clean_b5_tables,
):
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0, 400.0])

    subject = construct_publication(conn, channel, days_ago=20.0)
    construct_reading(conn, subject, 350.0, platform=channel.platform)

    score = score_publication(
        conn, subject, now=NOW, winsorize_fraction=WINSORIZE
    )
    assert score.comparators == 4
    assert score.percentile_rank == pytest.approx(0.75)
    assert 0.0 <= score.composite_score <= 1.0
    assert score.is_success is True
    assert score.breakout is False

    row = conn.execute(
        "SELECT matured_at, percentile_rank, composite_score, breakout, "
        "       negative_signal_flag, negative_signal_unmeasurable "
        "  FROM post_scores WHERE publication_id = %s",
        (subject,),
    ).fetchone()
    assert row is not None, "the score must reach the database"
    assert row[1] == pytest.approx(0.75)
    assert row[5] is True, (
        "REQ-019's signals are unmeasurable through the bridge provider today; "
        "recording only negative_signal_flag=False would assert a measurement "
        "nobody took"
    )


def test_the_matured_at_written_is_the_observed_window_close(clean_b5_tables):
    """
    Phase 5 built `write_post_score(matured_at=...)` as a caller-supplied seam
    on purpose (`learning/scorecards.py:275-278`): a score row whose maturity
    timestamp the WRITER filled in cannot be audited against REQ-004 afterwards.
    This is the caller supplying it.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0])
    subject = construct_publication(conn, channel, days_ago=20.0)
    construct_reading(conn, subject, 250.0, platform=channel.platform)

    published_at = conn.execute(
        "SELECT published_at FROM publications WHERE id = %s", (subject,)
    ).fetchone()[0]
    score_publication(conn, subject, now=NOW, winsorize_fraction=WINSORIZE)

    matured_at = conn.execute(
        "SELECT matured_at FROM post_scores WHERE publication_id = %s", (subject,)
    ).fetchone()[0]
    assert matured_at == published_at + dt.timedelta(days=10)


def test_a_breakout_is_the_ninetieth_percentile_of_trailing_history(
    clean_b5_tables,
):
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [float(v) for v in range(100, 1100, 100)])
    subject = construct_publication(conn, channel, days_ago=20.0)
    construct_reading(conn, subject, 5000.0, platform=channel.platform)

    score = score_publication(conn, subject, now=NOW, winsorize_fraction=WINSORIZE)
    assert score.percentile_rank == 1.0
    assert score.breakout is True


def test_too_few_comparators_refuses_instead_of_returning_a_percentile(
    clean_b5_tables,
):
    """
    The `cramers_v` refusal precedent: a "could not measure" that refuses rather
    than collapsing into a plausible-looking number.

    A percentile against one comparator can take exactly two values, 0.0 and
    1.0, whatever the underlying numbers are. That is undefined in the only
    sense that matters, not merely imprecise -- which is why the floor is a
    module constant with a docstring and NOT a governance number. Where "how
    much evidence is enough" genuinely begins is REQ-005's separate,
    variance-derived question.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0])
    subject = construct_publication(conn, channel, days_ago=20.0)
    construct_reading(conn, subject, 250.0, platform=channel.platform)

    with pytest.raises(ScoringUnmeasurable) as caught:
        score_publication(conn, subject, now=NOW, winsorize_fraction=WINSORIZE)
    assert caught.value.reason == ScoringUnmeasurable.TOO_FEW_COMPARATORS
    assert (
        conn.execute("SELECT count(*) FROM post_scores").fetchone()[0] == 0
    ), "a refusal must not leave a row behind"


def test_an_unmatured_comparator_is_not_a_comparator(clean_b5_tables):
    """
    REQ-004 arriving through the back door. An unmatured comparator's numbers
    are still moving, so ranking against them lets a provisional reading change
    a settled score.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0])
    # A third post published two days ago: read, but its window is still open.
    young = construct_publication(conn, channel, days_ago=2.0)
    construct_reading(conn, young, 999.0, platform=channel.platform)

    subject = construct_publication(conn, channel, days_ago=20.0)
    construct_reading(conn, subject, 150.0, platform=channel.platform)

    score = score_publication(conn, subject, now=NOW, winsorize_fraction=WINSORIZE)
    assert score.comparators == 2, "the two-day-old post must not be ranked against"


# ---------------------------------------------------------------------------
# 3. The typed accessors
# ---------------------------------------------------------------------------


def test_the_beta_quantile_matches_closed_forms_at_small_n():
    """
    The hand-rolled interval, checked against arithmetic rather than against
    itself. 06-RESEARCH is explicit that a normal approximation is measurably
    wrong at very small n -- which is every n this project will have for months
    -- so the exact incomplete-beta inverse is what shipped, and these are the
    two cases whose answers can be written down.

    Beta(1,1) is uniform, so its q-quantile is q. Beta(2,1) has CDF x^2, so its
    q-quantile is sqrt(q).
    """
    low, high = credible_interval(1.0, 1.0, level=0.9)
    assert low == pytest.approx(0.05, abs=1e-9)
    assert high == pytest.approx(0.95, abs=1e-9)

    low, high = credible_interval(2.0, 1.0, level=0.9)
    assert low == pytest.approx(math.sqrt(0.05), abs=1e-9)
    assert high == pytest.approx(math.sqrt(0.95), abs=1e-9)


def test_the_credible_level_is_never_defaulted():
    """
    `credible_level` is a governance number (`evidence_thresholds.<kpi>`), and a
    default inside the maths would be that number with nobody's name on it.
    """
    import inspect

    signature = inspect.signature(credible_interval)
    assert signature.parameters["level"].default is inspect.Parameter.empty
    for bad in (0.0, 1.0, 1.5, float("nan")):
        with pytest.raises(ValueError):
            credible_interval(2.0, 3.0, level=bad)


def test_a_conjugate_update_moves_alpha_beta_and_n_obs_together(clean_b5_tables):
    conn = clean_b5_tables
    record = update_posterior(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=2,
        failures=1,
    )
    assert (record.alpha, record.beta, record.n_obs) == (3.0, 2.0, 3)
    assert record.prior_source == posteriors_module.PRIOR_SOURCE_UNINFORMATIVE
    assert (record.prior_alpha, record.prior_beta) == (1.0, 1.0)

    again = update_posterior(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=1,
        failures=0,
    )
    assert (again.alpha, again.beta, again.n_obs) == (4.0, 2.0, 4)
    assert again.id == record.id, "one row per (scope, attribute, value)"


def test_a_competitor_seed_leaves_n_obs_at_zero(clean_b5_tables, monkeypatch):
    """
    06-RESEARCH's A3 rule, mechanical.

    The weight is supplied EXPLICITLY here -- injected into the parsed cache,
    never written to the governance file -- because `competitor_prior_weight` is
    null on disk and no test in this repository may set it there.
    """
    conn = clean_b5_tables
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["competitor_prior_weight"] = 10.0
    monkeypatch.setattr(settings, "_cache", patched)

    record = seed_prior(
        conn,
        scope="global",
        attribute="format",
        value="single_image",
        alpha0=8.0,
        beta0=3.0,
    )
    assert record.n_obs == 0, (
        "however much competitor evidence shaped the prior, this row has seen "
        "none of OUR posts -- REQ-005 gates on this counter specifically"
    )
    assert record.prior_source == posteriors_module.PRIOR_SOURCE_COMPETITOR
    assert (record.prior_alpha, record.prior_beta) == (8.0, 3.0)
    assert record.is_competitor_seeded is True
    # And the confident-looking mean is exactly the hazard the counter answers.
    assert record.mean > 0.7 and record.n_obs == 0

    # Own evidence then moves n_obs while the SEED stays legible.
    updated = update_posterior(
        conn,
        scope="global",
        attribute="format",
        value="single_image",
        successes=1,
        failures=1,
    )
    assert updated.n_obs == 2
    assert (updated.prior_alpha, updated.prior_beta) == (8.0, 3.0)
    assert updated.prior_source == posteriors_module.PRIOR_SOURCE_COMPETITOR


def test_seeding_a_prior_twice_is_refused(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["competitor_prior_weight"] = 10.0
    monkeypatch.setattr(settings, "_cache", patched)

    seed_prior(
        conn,
        scope="global",
        attribute="cta_type",
        value="comment_prompt",
        alpha0=3.0,
        beta0=2.0,
    )
    with pytest.raises(PriorAlreadySeeded):
        seed_prior(
            conn,
            scope="global",
            attribute="cta_type",
            value="comment_prompt",
            alpha0=3.0,
            beta0=2.0,
        )


def test_no_competitor_prior_can_be_seeded_while_the_weight_is_null(
    clean_b5_tables,
):
    """
    The null key with a real production refusal path. Today nothing can seed a
    competitor prior at all, which is the intended state and not an oversight.
    """
    conn = clean_b5_tables
    settings.load_invariants(refresh=True)
    with pytest.raises(settings.CompetitorPriorWeightNotSet):
        seed_prior(
            conn,
            scope="global",
            attribute="hook_type",
            value="question",
            alpha0=3.0,
            beta0=2.0,
        )
    assert conn.execute("SELECT count(*) FROM posteriors").fetchone()[0] == 0


def test_a_seed_above_the_configured_weight_is_refused(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["competitor_prior_weight"] = 2.0
    monkeypatch.setattr(settings, "_cache", patched)

    with pytest.raises(PriorTooStrong):
        seed_prior(
            conn,
            scope="global",
            attribute="hook_type",
            value="question",
            alpha0=20.0,
            beta0=5.0,
        )


def test_a_playbook_entry_has_no_truthiness_to_read(clean_b5_tables):
    """
    REQ-006 structurally. Asserted on the CLASS, not by convention: a dataclass
    that later grew a `__bool__` would satisfy every behavioural test in this
    file while re-opening the exact hazard.
    """
    assert "__bool__" not in PlaybookEntry.__dict__
    assert "__len__" not in PlaybookEntry.__dict__
    assert PlaybookEntry.__dataclass_params__.frozen is True

    conn = clean_b5_tables
    entry = write_playbook_entry(
        conn,
        scope="global",
        hypothesis="a 0.0 posterior is a real belief",
        posterior_prob=0.0,
        ci_low=0.0,
        ci_high=0.12,
        n_obs=25,
        evidence_source=EVIDENCE_SOURCE_OWN,
        status="validated",
    )
    # THE HAZARD, spelled out: a bare float of 0.0 is falsy, so a caller writing
    # `if row.posterior_prob:` reads a strongly-held "this does not work" as "no
    # belief at all". The typed entry has no such shortcut to offer.
    assert entry.posterior_prob == 0.0
    assert bool(entry) is True, (
        "Python's default truthiness applies; the point is that nothing here "
        "LOOKS like a yes/no answer, not that the object is falsy"
    )


def test_every_retrieval_returns_typed_records_not_floats_or_dicts():
    """
    Signature inspection over the two accessors' public read paths.

    A retrieval that returned a bare float, a dict or a plain tuple would
    re-open the boolean-read hazard for every caller at once, and it would do so
    while every functional test kept passing -- because the caller is what
    changes, not the module.
    """
    import inspect
    import typing

    forbidden = {"float", "dict", "tuple", "Any", "list"}
    for module in (playbook_module, posteriors_module):
        for name in module.__all__:
            member = getattr(module, name)
            if not inspect.isfunction(member):
                continue
            if not any(word in name for word in ("read", "update", "write", "seed")):
                continue
            annotation = typing.get_type_hints(member).get("return")
            rendered = str(annotation)
            assert annotation is not None, f"{module.__name__}.{name} has no return type"
            assert not any(
                rendered.strip().startswith(f"<class '{word}'>") for word in forbidden
            ), (
                f"{module.__name__}.{name} returns {rendered}; a belief must "
                f"leave these modules inside a typed record"
            )
            assert "PlaybookEntry" in rendered or "PosteriorRecord" in rendered, (
                f"{module.__name__}.{name} returns {rendered}, which is neither "
                f"PlaybookEntry nor PosteriorRecord"
            )


def test_is_a_rule_in_force_refuses_while_the_bar_is_unset(clean_b5_tables):
    """
    A belief cannot be "in force" under a bar nobody has set. Refusing IS the
    current behaviour and this pins it -- the direction a default would fail in
    is a hypothesis behaving like a rule.
    """
    conn = clean_b5_tables
    entry = write_playbook_entry(
        conn,
        scope="global",
        hypothesis="question hooks outperform",
        posterior_prob=0.95,
        ci_low=0.8,
        ci_high=0.99,
        n_obs=30,
        evidence_source=EVIDENCE_SOURCE_OWN,
        status="validated",
    )
    settings.load_invariants(refresh=True)
    with pytest.raises(settings.PlaybookRuleThresholdNotSet):
        _ = entry.is_a_rule_in_force


def test_is_a_rule_in_force_needs_the_status_as_well_as_the_number(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["playbook_rule_threshold"] = 0.8
    monkeypatch.setattr(settings, "_cache", patched)

    strong_hypothesis = write_playbook_entry(
        conn,
        scope="global",
        hypothesis="strong but unvalidated",
        posterior_prob=0.95,
        ci_low=0.8,
        ci_high=0.99,
        n_obs=30,
        evidence_source=EVIDENCE_SOURCE_OWN,
        status="hypothesis",
    )
    weak_validated = write_playbook_entry(
        conn,
        scope="global",
        hypothesis="validated but weak",
        posterior_prob=0.5,
        ci_low=0.2,
        ci_high=0.8,
        n_obs=30,
        evidence_source=EVIDENCE_SOURCE_OWN,
        status="validated",
    )
    strong_validated = write_playbook_entry(
        conn,
        scope="global",
        hypothesis="validated and strong",
        posterior_prob=0.9,
        ci_low=0.8,
        ci_high=0.98,
        n_obs=30,
        evidence_source=EVIDENCE_SOURCE_OWN,
        status="validated",
    )
    assert strong_hypothesis.is_a_rule_in_force is False
    assert weak_validated.is_a_rule_in_force is False
    assert strong_validated.is_a_rule_in_force is True

    # And it deliberately does NOT consult n_obs: REQ-005 is a separate gate
    # with a separate number, and folding both into one boolean would hide
    # which half failed.
    thin_but_confident = write_playbook_entry(
        conn,
        scope="global",
        hypothesis="confident on almost nothing",
        posterior_prob=0.9,
        ci_low=0.4,
        ci_high=0.99,
        n_obs=0,
        evidence_source=EVIDENCE_SOURCE_COMPETITOR_PRIOR,
        status="validated",
    )
    assert thin_but_confident.is_a_rule_in_force is True
    assert thin_but_confident.n_obs == 0, (
        "which is precisely why a promotion path must check n_obs itself"
    )


def test_a_rendered_belief_carries_its_label_and_its_thinness(clean_b5_tables):
    conn = clean_b5_tables
    write_playbook_entry(
        conn,
        scope="global",
        hypothesis="question hooks outperform the median",
        posterior_prob=0.62,
        ci_low=0.31,
        ci_high=0.88,
        n_obs=4,
        evidence_source=EVIDENCE_SOURCE_OWN,
        status="hypothesis",
    )
    entries = read_playbook_entries(conn, scope="global")
    assert all(isinstance(entry, PlaybookEntry) for entry in entries)
    assert isinstance(entries, tuple)

    rendered = render_for_agent_context(entries)
    assert "HYPOTHESIS UNDER TEST" in rendered
    assert "0.62" in rendered
    assert "0.31" in rendered and "0.88" in rendered
    assert "n_obs=4" in rendered
    assert "own evidence" in rendered
    assert render_for_agent_context(()) == "(no playbook entries)"


def test_a_competitor_seeded_belief_says_so_when_rendered(clean_b5_tables):
    conn = clean_b5_tables
    write_playbook_entry(
        conn,
        scope="global",
        hypothesis="a pattern seen on other people's accounts",
        posterior_prob=0.73,
        ci_low=0.5,
        ci_high=0.9,
        n_obs=0,
        evidence_source=EVIDENCE_SOURCE_COMPETITOR_PRIOR,
        status="hypothesis",
    )
    rendered = render_for_agent_context(read_playbook_entries(conn))
    assert EVIDENCE_SOURCE_COMPETITOR_PRIOR in rendered
    assert "n_obs=0" in rendered, (
        "n_obs=0 beside a confident posterior is the visible contradiction "
        "that makes the provenance legible without knowing the rule"
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"evidence_source": "vibes"},
        {"status": "believed"},
        {"posterior_prob": 1.4},
        {"ci_low": 0.9, "ci_high": 0.2},
        {"n_obs": -1},
    ],
)
def test_the_writer_refuses_before_the_database_has_to(clean_b5_tables, kwargs):
    """
    Two tiers, deliberately, for migration 011's reason: the schema is one
    migration away from being relaxed by anybody, and the earlier tier is the
    one that can name what the caller got wrong.
    """
    conn = clean_b5_tables
    base = dict(
        scope="global",
        hypothesis="x",
        posterior_prob=0.5,
        ci_low=0.2,
        ci_high=0.8,
        n_obs=3,
        evidence_source=EVIDENCE_SOURCE_OWN,
        status="hypothesis",
    )
    base.update(kwargs)
    with pytest.raises(ValueError):
        write_playbook_entry(conn, **base)


# ---------------------------------------------------------------------------
# 4. The tracer: through the production state machine
# ---------------------------------------------------------------------------


def test_the_learning_pipeline_is_registered_with_all_four_stages():
    """
    Registered NOW, not when the bodies get thick. `create_run` writes one
    `pipeline_stages` row per name at creation time, so a stage added later
    leaves every in-flight run with a stage list that no longer matches its
    pipeline.
    """
    from orchestrator.state_machine import PIPELINES, STAGE_REGISTRY

    assert PIPELINES["learning"] == [
        "learning_scoring",
        "learning_posteriors",
        "learning_stepcheck",
        "learning_promotion",
    ]
    for name in PIPELINES["learning"]:
        assert name in STAGE_REGISTRY, f"no body registered for {name}"
        # PREFIXED: STAGE_REGISTRY is one flat namespace, and a bare `scoring`
        # would be silently overwritten by the next pipeline to want the word.
        assert name.startswith("learning_")


def test_the_tracer_turns_constructed_matured_posts_into_a_typed_belief(
    clean_b5_tables, monkeypatch
):
    """
    THE TRACER. Constructed matured publications -> the learning pipeline on the
    production state machine -> `post_scores` -> a Beta posterior -> a playbook
    row read back as a typed `PlaybookEntry`.

    Every assertion reads the DATABASE. Not a log line, not a return value from
    a body called directly -- a module tested in isolation looks identical to a
    wired one in a green suite, and the thing being proven here is the wiring.

    CONSTRUCTED THROUGHOUT. Production has zero of every row this test creates.
    """
    conn = clean_b5_tables
    monkeypatch.setattr(learning_stage, "_now", lambda: NOW)

    channel = construct_channel(conn)
    # Six posts: three that will be scored this run plus a comparison set. All
    # matured, all read, all constructed.
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)
    subjects = []
    for offset, value in enumerate([150.0, 250.0, 400.0]):
        publication_id = construct_publication(conn, channel, days_ago=20.0 + offset)
        construct_reading(conn, publication_id, value, platform=channel.platform)
        subjects.append(publication_id)

    run_id = create_run(
        conn, channel.asset_id, "learning", learning_stage.STAGE_NAMES
    )
    status = resume_run(conn, run_id)
    stages = load_stages(conn, run_id)
    assert status == "completed", (
        f"the run did not complete: "
        f"{[(s['stage_name'], s['status']) for s in stages]}; "
        f"{_stage_outputs(conn, run_id)}"
    )

    assert [s["stage_name"] for s in stages] == learning_stage.STAGE_NAMES
    assert all(s["status"] == "completed" for s in stages)

    # --- post_scores, read back from the database -------------------------
    scored = {
        row[0]: row[1]
        for row in conn.execute(
            "SELECT publication_id, percentile_rank FROM post_scores"
        ).fetchall()
    }
    assert set(subjects) <= set(scored), (
        f"the three subject publications must be scored; got {sorted(scored)}"
    )

    # --- the posterior, with its provenance -------------------------------
    record = read_posterior(
        conn, scope="global", attribute="hook_type", value="question"
    )
    assert record is not None
    assert record.prior_source == posteriors_module.PRIOR_SOURCE_UNINFORMATIVE
    assert record.n_obs == len(scored), (
        "n_obs counts OWN matured observations -- one per scored publication"
    )
    assert record.alpha + record.beta == pytest.approx(2.0 + record.n_obs)

    # --- the playbook row, as a TYPED entry -------------------------------
    entries = read_playbook_entries(conn, scope="global")
    assert entries, "the posteriors stage must record its belief in the playbook"
    entry = next(e for e in entries if "hook_type=question" in e.hypothesis)
    assert isinstance(entry, PlaybookEntry)
    assert entry.evidence_source == EVIDENCE_SOURCE_OWN
    assert entry.status == "hypothesis", (
        "promotion to validated is REQ-023's held-out validation and belongs "
        "to 06-04; a stage that validated its own belief would be self-grading"
    )
    assert 0.0 <= entry.ci_low <= entry.posterior_prob <= entry.ci_high <= 1.0
    assert entry.n_obs == record.n_obs

    # --- the two thin stages recorded what they did NOT do ----------------
    by_name = _stage_outputs(conn, run_id)
    assert by_name["learning_stepcheck"]["checked"] == 0
    assert "06-05" in by_name["learning_stepcheck"]["not_yet_in_force"]
    assert by_name["learning_promotion"]["promoted"] == 0
    assert "06-04" in by_name["learning_promotion"]["not_yet_in_force"]


def test_the_stage_order_is_asserted_at_the_state_machine_seam(
    clean_b5_tables, monkeypatch
):
    """
    Order proven from `pipeline_stages` ROWS, never from the module's list.

    REQ-024's whole purpose is that a detected platform step-change stops
    strategy being updated on the back of it -- so stepcheck must precede
    promotion IN THE RUN. Asserting `STAGE_NAMES == [...]` would prove only that
    a Python list has the order the same file gave it; this asserts the order
    the state machine actually executed, by id and by completion time.
    """
    conn = clean_b5_tables
    monkeypatch.setattr(learning_stage, "_now", lambda: NOW)
    channel = construct_channel(conn)
    run_id = create_run(
        conn, channel.asset_id, "learning", learning_stage.STAGE_NAMES
    )
    assert resume_run(conn, run_id) == "completed"

    rows = conn.execute(
        "SELECT stage_name, id, completed_at FROM pipeline_stages "
        " WHERE run_id = %s ORDER BY id",
        (run_id,),
    ).fetchall()
    names = [row[0] for row in rows]
    assert names.index("learning_scoring") < names.index("learning_posteriors")
    assert names.index("learning_posteriors") < names.index("learning_stepcheck")
    assert names.index("learning_stepcheck") < names.index("learning_promotion"), (
        "a freeze detected by stepcheck must be visible to the SAME run's "
        "promotion stage"
    )
    completions = [row[2] for row in rows]
    assert all(a <= b for a, b in zip(completions, completions[1:])), (
        f"stages did not complete in registry order: "
        f"{list(zip(names, completions))}"
    )


def test_a_second_run_over_the_same_posts_scores_nothing_new(
    clean_b5_tables, monkeypatch
):
    """
    `write_post_score`'s `AlreadyScored` refusal is a real boundary, so the
    candidate query has to exclude scored publications rather than rely on the
    writer to refuse. If it did not, a second cycle would fail the stage.
    """
    conn = clean_b5_tables
    monkeypatch.setattr(learning_stage, "_now", lambda: NOW)
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)

    first = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert len(first.scored) == 3
    second = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert second.scored == ()
    assert second.deferred == ()
    assert second.excluded == ()
