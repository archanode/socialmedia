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
import json
import math

import pytest
from psycopg.types.json import Jsonb

from agents.roster import GROWTH_AGENT_ROLE
from config import settings
from generation import qa_gates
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
from learning.scorecards import write_post_score
from orchestrator.state_machine import (
    claim_stage,
    complete_stage,
    create_run,
    load_stages,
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


def _unset(monkeypatch, key, value=None):
    """
    Put ONE governance key back in its unset state for this test.

    Injected rather than read off disk, since 2026-09-19: the operator ratified
    every Phase 6 number that day and every test reaching a refusal by finding a
    null file went red at once. The fail-closed behaviour has not changed and
    has not stopped mattering -- a number can be cleared and a fresh deployment
    starts with none of them set -- so the state under test is now supplied.

    Patching the parsed cache is sound for these paths because none of them
    launches a pipeline stage. A stage launch calls `get_spend_cap(refresh=True)`
    which RE-READS THE FILE and discards this patch; where that happens, the
    temp-file form in `tests/test_learning_cycle.py::withhold_governance` is the
    one to copy.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched[key] = value
    monkeypatch.setattr(settings, "_cache", patched)


def test_no_competitor_prior_can_be_seeded_while_the_weight_is_null(
    clean_b5_tables, monkeypatch
):
    """
    The null key with a real production refusal path.

    Until 2026-09-19 nothing could seed a competitor prior at all, and this test
    reached that by reading the file. The operator has since set
    `competitor_prior_weight`, so the unset state is injected -- the refusal is
    a property of `seed_prior`, not of what the operator had got round to.
    """
    conn = clean_b5_tables
    _unset(monkeypatch, "competitor_prior_weight")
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
            # `PooledPosterior` (037) is admitted by name: it is a frozen
            # wrapper whose `record` IS a PosteriorRecord, plus the pooling
            # inputs -- a typed record, not a bare number.
            assert any(
                typed in rendered
                for typed in ("PlaybookEntry", "PosteriorRecord", "PooledPosterior")
            ), (
                f"{module.__name__}.{name} returns {rendered}, which is neither "
                f"PlaybookEntry nor PosteriorRecord"
            )


def test_is_a_rule_in_force_refuses_while_the_bar_is_unset(
    clean_b5_tables, monkeypatch
):
    """
    A belief cannot be "in force" under a bar nobody has set. Refusing IS the
    behaviour and this pins it -- the direction a default would fail in is a
    hypothesis behaving like a rule.

    The unset bar is injected; the operator set `playbook_rule_threshold` on
    2026-09-19. Note the ORDER: the injection has to come after the write, since
    `settings.load_invariants(refresh=True)` used to sit here and would discard
    it -- the same refresh-versus-cache trap that silently disarmed five tests
    in `tests/test_spend_guard.py`.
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
    _unset(monkeypatch, "playbook_rule_threshold")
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

    # --- the two governance stages recorded what they did NOT do ----------
    #
    # UPDATED BY 06-05, which widened both bodies: they report what stopped
    # them rather than "this arrives in a later plan".
    #
    # UPDATED AGAIN 2026-09-19. This used to assert `stepcheck` REFUSED, naming
    # `step_change_sensitivity` -- true while that key was null, and the
    # operator has now set it. So the stage runs, and what it reports is that it
    # had nothing to judge: this tracer constructs no step-change candidate, and
    # `checked == 0` is the assertion that was always about the TRACER rather
    # than about the governance file.
    #
    # The refusal path is not lost with it. It is owned by
    # `tests/test_learning_cycle.py::test_the_pipeline_completes_with_every_
    # governance_key_null_and_names_each_refusal`, which withholds every key
    # deliberately -- a better home for it than a tracer that reached the
    # refusal by accident of what nobody had configured yet.
    by_name = _stage_outputs(conn, run_id)
    stepcheck = by_name["learning_stepcheck"]
    assert stepcheck["checked"] == 0
    promotion = by_name["learning_promotion"]
    assert promotion["promoted"] == 0
    assert promotion["challengers"] == []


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


# ---------------------------------------------------------------------------
# 4. REQ-019's two total exclusions, and REQ-020's remaining breadth (06-02)
#
# Every row below is CONSTRUCTED. The QA verdicts are the shape
# `generation.qa_gates.run_gates` writes, copied from that module's own
# `GateResult.to_json`, not invented -- but no gate ever ran on any of them, and
# no post any of this describes exists.
# ---------------------------------------------------------------------------


#: A test-scoped tier boundary set. `[ASSUMED]` and then some: every published
#: nano/micro/macro follower table is unsourced agency prose differing by an
#: order of magnitude between sources, which is exactly why
#: `account_tier_boundaries` ships NULL. These five numbers exist to exercise
#: the mechanism and nothing writes them to `config/invariants.yaml`.
TEST_TIER_BOUNDARIES = {
    "nano": 0,
    "micro": 1_000,
    "mid": 50_000,
    "macro": 500_000,
    "mega": 1_000_000,
}


def construct_selected_variant(conn, publication_id: int, *, qa_json: dict) -> int:
    """
    One CONSTRUCTED selected `content_variants` row carrying a QA verdict.

    The verdict SHAPE is `generation.qa_gates.GateResult.to_json`'s --
    `{"passed": bool, "skipped": bool, ...}` keyed by gate name -- read off that
    module rather than guessed, because a scorer tested against a shape
    production does not write is a scorer tested against nothing.
    """
    content_item_id = conn.execute(
        "SELECT content_item_id FROM publications WHERE id = %s", (publication_id,)
    ).fetchone()[0]
    return int(
        conn.execute(
            "INSERT INTO content_variants (content_item_id, label, qa_json, "
            "is_selected) VALUES (%s, %s, %s, true) RETURNING id",
            (content_item_id, "constructed", Jsonb(qa_json)),
        ).fetchone()[0]
    )


def passing_verdicts() -> dict:
    return {name: {"passed": True, "skipped": False} for name in qa_gates.GATE_ORDER}


def safety_failed_verdicts() -> dict:
    verdicts = passing_verdicts()
    verdicts["safety"] = {
        "passed": False,
        "skipped": False,
        "reason": "constructed brand-safety failure",
    }
    return verdicts


def construct_score(
    conn,
    publication_id: int,
    *,
    composite: float,
    percentile: float | None = None,
    breakout: bool = False,
    negative_signal_flag: bool = False,
) -> None:
    """
    One CONSTRUCTED `post_scores` row, written through the REAL writer.

    `learning.scorecards.write_post_score` is REQ-007's single writer, and a
    test that INSERTed directly would be proving the fold against a row shape
    the production writer might not produce.
    """
    write_post_score(
        conn,
        scored_by=GROWTH_AGENT_ROLE,
        publication_id=publication_id,
        matured_at=NOW,
        percentile_rank=composite if percentile is None else percentile,
        composite_score=composite,
        breakout=breakout,
        negative_signal_flag=negative_signal_flag,
        negative_signal_unmeasurable=True,
    )


# --- REQ-019: the brand-safety floor ---------------------------------------


def test_a_safety_failed_publication_never_reaches_scoring(clean_b5_tables):
    """
    REQ-019's first verification clause: "a safety-gate failure removes a post
    from the reward pool entirely".

    ENTIRELY means no `post_scores` row exists for it afterwards -- not a row
    with a lower number on it. The check runs before any metric is read, so
    there is nothing to down-weight even if somebody later wanted to.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)

    failed = construct_publication(conn, channel, days_ago=20.0)
    construct_reading(conn, failed, 5_000.0, platform=channel.platform)
    construct_selected_variant(conn, failed, qa_json=safety_failed_verdicts())

    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)

    assert failed not in {s.publication_id for s in outcome.scored}
    assert (failed, scoring.SAFETY_GATE_FAILED) in outcome.excluded
    assert (
        conn.execute(
            "SELECT count(*) FROM post_scores WHERE publication_id = %s", (failed,)
        ).fetchone()[0]
        == 0
    ), "an excluded post must have NO score row, not a small one"

    # And the exclusion is evented with the gate that failed, so an operator can
    # tell it from the 'we can never measure this' exclusion.
    event = conn.execute(
        "SELECT detail FROM events "
        " WHERE category = 'learning.scoring_excluded' "
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert event["reason"] == scoring.SAFETY_GATE_FAILED
    assert event["failed_gates"] == ["safety"]


def test_a_safety_failure_is_an_exclusion_even_before_the_window_closes(
    clean_b5_tables,
):
    """
    Excluded, not deferred. Waiting ten days changes nothing about a failed
    gate, and a deferral is a row that comes back next cycle.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    young = construct_publication(conn, channel, days_ago=1.0)
    construct_selected_variant(conn, young, qa_json=safety_failed_verdicts())

    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert (young, scoring.SAFETY_GATE_FAILED) in outcome.excluded
    assert young not in {pid for pid, _ in outcome.deferred}


@pytest.mark.parametrize(
    "gate", [*qa_gates.GATE_ORDER, qa_gates.COMPLIANCE_KEY]
)
def test_every_gate_the_pipeline_can_record_excludes_the_same_way(
    clean_b5_tables, gate
):
    """
    EVERY verdict key `run_gates` can write, including `COMPLIANCE_KEY` -- which
    is deliberately NOT a sixth member of `GATE_ORDER` and which the reward pool
    still has to honour.

    Parametrized over the IMPORTED list so a sixth gate added upstream is
    covered here the day it exists. The import lives in the TEST and not in
    `learning/scoring.py`: `tests/test_no_text_render_bypass.py` proves by
    import graph that nothing under `learning/` can reach `generation`, and that
    proof is the checkable ground for excluding this package from REQ-025's
    renderer tripwire. Production therefore reads the gate names off the stored
    row instead -- which covers an unknown sixth gate with nothing to keep in
    step -- and this test is where the two are held against each other.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)
    publication_id = construct_publication(conn, channel, days_ago=20.0)
    construct_reading(conn, publication_id, 250.0, platform=channel.platform)

    verdicts = passing_verdicts()
    verdicts[gate] = {"passed": False, "skipped": False, "reason": "constructed"}
    construct_selected_variant(conn, publication_id, qa_json=verdicts)

    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert (publication_id, scoring.SAFETY_GATE_FAILED) in outcome.excluded
    detail = conn.execute(
        "SELECT detail FROM events "
        " WHERE category = 'learning.scoring_excluded' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert detail["failed_gates"] == [gate], (
        "the gate that actually fired is the one an operator needs named"
    )


def test_the_scoring_module_does_not_reach_the_generation_package(clean_b5_tables):
    """
    The architectural constraint that shaped `_failed_safety_gates`, asserted
    where the temptation lives rather than only in the tripwire that found it.

    Reading Phase 3's QA verdict is exactly the kind of job that invites
    `from generation.qa_gates import GATE_ORDER`, and doing so silently
    invalidates the exclusion in `test_the_scanned_package_list_has_not_drifted`
    -- `learning/` would have to move into REQ-025's SCANNED_PACKAGES, on the
    strength of an import that only wanted five strings. Measured: the import
    turned `test_a_phase_five_package_cannot_reach_a_renderer[learning]` red.
    """
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "learning"
    offenders = {}
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        reached = [
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and (node.module or "").split(".")[0] == "generation"
        ]
        reached += [
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
            if alias.name.split(".")[0] == "generation"
        ]
        if reached:
            offenders[path.name] = reached
    assert offenders == {}, offenders


def test_a_skipped_gate_is_not_reported_as_the_failure(clean_b5_tables):
    """
    `run_gates` short-circuits: after the first failure every remaining gate is
    written as `{"passed": False, "skipped": True}`. Counting those would report
    five failures for one and bury the one that fired.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)
    publication_id = construct_publication(conn, channel, days_ago=20.0)
    construct_reading(conn, publication_id, 250.0, platform=channel.platform)

    # The exact shape `run_gates` writes when `spec` fails first.
    verdicts = {"spec": {"passed": False, "skipped": False, "reason": "constructed"}}
    for name in qa_gates.GATE_ORDER[1:]:
        verdicts[name] = {
            "passed": False,
            "skipped": True,
            "reason": "not run: gate 'spec' already failed",
        }
    construct_selected_variant(conn, publication_id, qa_json=verdicts)

    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert (publication_id, scoring.SAFETY_GATE_FAILED) in outcome.excluded
    detail = conn.execute(
        "SELECT detail FROM events "
        " WHERE category = 'learning.scoring_excluded' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert detail["failed_gates"] == ["spec"]


def test_a_missing_qa_verdict_is_not_a_safety_failure(clean_b5_tables):
    """
    The asymmetry with `qa_gates.all_passed`, asserted rather than assumed.

    `all_passed` treats a missing gate as a failure because it decides
    `is_selected` and "we never checked" must not select. This gate asks whether
    a RECORDED FAILURE exists, and a missing verdict is not one -- a publication
    that reached `published` already cleared `publish/guard.py`, and treating
    absence as failure here would silently drain the reward pool of every
    publication made before Phase 3's gates existed. Silent draining is the
    failure mode no test would ever show as an error.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)
    publication_id = construct_publication(conn, channel, days_ago=20.0)
    construct_reading(conn, publication_id, 250.0, platform=channel.platform)
    # A selected variant with an EMPTY verdict dict -- the pre-Phase-3 shape.
    construct_selected_variant(conn, publication_id, qa_json={})

    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert publication_id in {s.publication_id for s in outcome.scored}
    assert qa_gates.all_passed({}) is False, (
        "all_passed and the reward-pool gate disagree about an empty verdict, "
        "on purpose -- this pins that the disagreement is the designed one"
    )


# --- REQ-019: the negative-signal veto -------------------------------------


def test_a_flagged_post_contributes_zero_observations_to_the_posterior(
    clean_b5_tables,
):
    """
    REQ-019's second verification clause: "a high-engagement post with a
    negative-signal flag does not reinforce its attributes".

    Asserted on the POSTERIOR DELTAS -- alpha, beta and n_obs before and after,
    with and without the flagged row -- rather than on a count of pool members.
    A 0.5 down-weight would leave the count assertion passing and move alpha by
    half an observation, which is the same defect with a smaller coefficient and
    is exactly what this comparison catches.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)

    clean_ids = [construct_publication(conn, channel, days_ago=20.0 + i) for i in range(3)]
    for publication_id in clean_ids:
        construct_score(conn, publication_id, composite=0.9)

    flagged = construct_publication(conn, channel, days_ago=30.0)
    # TOP-PERCENTILE raw engagement, and vetoed anyway. That combination is the
    # requirement: veto power over an OTHERWISE HIGH-ENGAGEMENT post.
    construct_score(conn, flagged, composite=1.0, breakout=True, negative_signal_flag=True)

    pool = scoring.build_reward_pool(
        conn, clean_ids + [flagged], winsorize_fraction=WINSORIZE
    )
    assert pool.vetoed == (flagged,)
    assert flagged not in {o.publication_id for o in pool.observations}

    with_flagged = scoring.fold_scored_publications(
        conn, clean_ids + [flagged], winsorize_fraction=WINSORIZE
    )
    record_with = read_posterior(
        conn, scope="global", attribute="hook_type", value="question"
    )
    assert record_with is not None
    assert record_with.n_obs == len(clean_ids), (
        f"the flagged publication moved n_obs to {record_with.n_obs}; a vetoed "
        f"post must contribute ZERO observations, not a fractional one"
    )
    assert record_with.alpha == pytest.approx(1.0 + len(clean_ids))
    assert record_with.beta == pytest.approx(1.0)
    assert with_flagged.pool.vetoed == (flagged,)


def test_a_down_weighted_veto_would_be_visible_in_the_deltas(clean_b5_tables):
    """
    The same property from the other side: folding the clean posts ALONE
    produces byte-identical posterior parameters to folding them together with
    the vetoed one. If the veto were a weight rather than a removal, these two
    runs would differ -- which is what makes the assertion above a real check
    rather than a restatement of the implementation.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    clean_ids = [construct_publication(conn, channel, days_ago=20.0 + i) for i in range(3)]
    for publication_id in clean_ids:
        construct_score(conn, publication_id, composite=0.9)
    flagged = construct_publication(conn, channel, days_ago=30.0)
    construct_score(conn, flagged, composite=1.0, negative_signal_flag=True)

    scoring.fold_scored_publications(conn, clean_ids, winsorize_fraction=WINSORIZE)
    clean_only = read_posterior(
        conn, scope="global", attribute="hook_type", value="question"
    )

    # THE SECOND FOLD MUST BE INDEPENDENT OF THE FIRST, and since 06-REVIEW
    # CR-01 that takes three deletes rather than two: `posterior_folds` is the
    # ledger that makes a re-fold a no-op, so leaving it would have the second
    # call skip `clean_ids` and process only the vetoed post. The assertion
    # below is unchanged -- this resets the same class of state the other two
    # deletes already reset, and nothing about what is being compared moves.
    conn.execute("DELETE FROM playbook")
    conn.execute("DELETE FROM posteriors")
    conn.execute("DELETE FROM posterior_folds")

    scoring.fold_scored_publications(
        conn, clean_ids + [flagged], winsorize_fraction=WINSORIZE
    )
    with_vetoed = read_posterior(
        conn, scope="global", attribute="hook_type", value="question"
    )

    assert clean_only is not None and with_vetoed is not None
    assert (clean_only.alpha, clean_only.beta, clean_only.n_obs) == (
        with_vetoed.alpha,
        with_vetoed.beta,
        with_vetoed.n_obs,
    )


def test_the_negative_signal_has_no_source_and_no_proxy_was_substituted(
    clean_b5_tables,
):
    """
    THE TYPED ABSENCE, and the thing this test is really guarding.

    REQ-019 names four negative signals. Zernio's documented analytics contain
    NONE of them -- checked against `connectors.fakes.fake_zernio`'s captured
    field list, which is the contract-grounded shape the live client passes
    through verbatim (D-44). So the veto mechanism ships REAL and the signal
    source ships ABSENT, and every scored row says so.

    06-RESEARCH A6 raises a comment-sentiment proxy. That is an OPERATOR
    DECISION. A proxy adopted here would encode an unvalidated `[M]`
    correlation directly into the reward function that decides what the whole
    system optimizes toward.
    """
    from connectors.fakes import fake_zernio

    available = set(fake_zernio.ANALYTICS_FIELDS) | set(
        fake_zernio.INSTAGRAM_ANALYTICS_FIELDS
    )
    for absent in scoring.NEGATIVE_SIGNAL_FIELDS_ABSENT:
        assert absent not in available
    for suspicious in ("unfollow", "unfollows", "see_less", "reports", "sentiment"):
        assert not any(suspicious in field.lower() for field in available), (
            f"{suspicious!r} appeared in the provider's field list -- if a real "
            f"negative signal has arrived, REQ-019's veto has a source and the "
            f"typed absence must be revisited deliberately, not silently"
        )

    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)
    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert outcome.scored
    rows = conn.execute(
        "SELECT negative_signal_flag, negative_signal_unmeasurable FROM post_scores"
    ).fetchall()
    assert all(row[0] is False and row[1] is True for row in rows), (
        "flag false AND unmeasurable true -- 'there was no negative signal' and "
        "'nothing here can measure one' are different claims"
    )
    assert outcome.as_output()["negative_signal_unmeasurable"] is True
    assert outcome.as_output()["negative_signal_absent_fields"] == list(
        scoring.NEGATIVE_SIGNAL_FIELDS_ABSENT
    )


# --- REQ-019: winsorize BEFORE the update ----------------------------------


def test_winsorization_runs_before_the_posterior_update(clean_b5_tables):
    """
    ORDER, not presence. `tests/test_generation_cost_ledger.py`'s technique: the
    seams record what they were asked to do and WHEN, so an assertion about
    sequence is about sequence. A presence assertion passes with the two steps
    swapped, and swapped is precisely the defect -- an update that read the raw
    series would already have reinforced the spike before anything was capped.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    ids = [construct_publication(conn, channel, days_ago=20.0 + i) for i in range(4)]
    for publication_id in ids:
        construct_score(conn, publication_id, composite=0.9)

    calls: list[str] = []

    def recording_winsorize(values, fraction):
        calls.append("winsorize")
        return scoring._winsorize(values, fraction)

    def recording_update(conn_, **kwargs):
        calls.append("update")
        return update_posterior(conn_, **kwargs)

    scoring.fold_scored_publications(
        conn,
        ids,
        winsorize_fraction=WINSORIZE,
        winsorize=recording_winsorize,
        update=recording_update,
    )

    assert "winsorize" in calls and "update" in calls
    assert calls.index("winsorize") < calls.index("update"), calls
    assert calls.count("winsorize") == 1, (
        f"the reward series is capped ONCE, for the whole pool: {calls}"
    )


def test_the_winsorized_reward_decides_success_not_the_raw_one(clean_b5_tables):
    """
    What winsorize-before-update BUYS, in posterior parameters.

    Ninety-five constructed posts in the body and five spikes at the top. The
    brief's 5% band `[E]` names exactly those five, caps them into the body, and
    they stop counting as successes -- so the Beta update sees a hundred
    failures rather than ninety-five failures and five successes. That is
    REQ-019's "one clickbait-adjacent spike cannot drag strategy toward it",
    made arithmetic.

    All 100 rows are CONSTRUCTED and the composite values were chosen to
    straddle `SUCCESS_PERCENTILE`; they describe no post.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    body = [construct_publication(conn, channel, days_ago=20.0 + i) for i in range(95)]
    spikes = [construct_publication(conn, channel, days_ago=10.0 + i) for i in range(5)]
    for publication_id in body:
        construct_score(conn, publication_id, composite=0.10)
    for publication_id in spikes:
        construct_score(conn, publication_id, composite=0.99, breakout=True)

    pool = scoring.build_reward_pool(
        conn, body + spikes, winsorize_fraction=WINSORIZE
    )
    assert len(pool.observations) == 100
    assert max(o.raw_reward for o in pool.observations) == pytest.approx(0.99)
    assert max(o.reward for o in pool.observations) == pytest.approx(0.10), (
        "the top 5% must be pulled down to the body before success is decided"
    )
    assert not any(o.is_success for o in pool.observations)

    scoring.fold_scored_publications(conn, body + spikes, winsorize_fraction=WINSORIZE)
    record = read_posterior(conn, scope="global", attribute="hook_type", value="question")
    assert record is not None
    assert record.n_obs == 100
    assert record.alpha == pytest.approx(1.0), (
        f"alpha moved to {record.alpha}: the spikes were folded in as successes, "
        f"which means the winsorization did not reach the update"
    )
    assert record.beta == pytest.approx(101.0)


# --- REQ-020: breakout rate beside the central metric ----------------------


def test_the_breakout_rate_is_its_own_number_beside_the_central_metric(
    clean_b5_tables,
):
    """
    REQ-020's "breakout rate is tracked separately from the central metric".

    Proven by CONSTRUCTING two channels with the SAME median composite and
    DIFFERENT breakout counts. If the two figures were blended into one, the
    channels would be indistinguishable; they are not, and the central metric is
    identical while the rate differs. That is the conflict the requirement says
    these two numbers exist to keep visible.
    """
    conn = clean_b5_tables
    steady = construct_channel(conn, platform="tiktok")
    spiky = construct_channel(conn, platform="instagram")

    for index, composite in enumerate([0.5, 0.5, 0.5, 0.5]):
        publication_id = construct_publication(conn, steady, days_ago=20.0 + index)
        construct_score(conn, publication_id, composite=composite, breakout=False)
    for index, (composite, breakout) in enumerate(
        [(0.1, False), (0.1, False), (0.9, True), (0.9, True)]
    ):
        publication_id = construct_publication(conn, spiky, days_ago=20.0 + index)
        construct_score(conn, publication_id, composite=composite, breakout=breakout)

    steady_board = scoring.channel_scoreboard(conn, steady.channel_id, now=NOW)
    spiky_board = scoring.channel_scoreboard(conn, spiky.channel_id, now=NOW)

    assert steady_board.central_metric == pytest.approx(spiky_board.central_metric)
    assert steady_board.breakout_rate == 0.0
    assert spiky_board.breakout_rate == pytest.approx(0.5)
    assert (steady_board.posts, spiky_board.posts) == (4, 4)


def test_a_breakout_rate_over_no_posts_says_so_rather_than_reporting_zero(
    clean_b5_tables,
):
    """
    A rate of 0.0 with no count beside it reads as "this channel never breaks
    out". `posts == 0` is what tells the two apart, and the central metric is
    an explicit absence rather than a plausible number.

    `None` AND NOT NaN (06-REVIEW WR-05). NaN was the honest arithmetic for
    "median of nothing" and the wrong VALUE for a field that ends up inside
    `pipeline_stages.output_json`: `json.dumps` defaults to `allow_nan=True` and
    emits the bare token `NaN`, which is not valid JSON, so Postgres rejects the
    JSONB and the whole scoring stage dead-letters on a syntax error naming a
    byte offset. The absence still has to be an absence -- hence `is None`
    rather than a swap for `0.0`, which would be the plausible number this test
    exists to forbid.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    board = scoring.channel_scoreboard(conn, channel.channel_id, now=NOW)
    assert board.posts == 0
    assert board.central_metric is None
    assert not isinstance(board.central_metric, float), (
        "an empty window must not carry a float at all -- 0.0 would read as a "
        "measured median of zero and NaN cannot be serialised"
    )
    # It survives the exact serialisation the state machine performs, with the
    # guard that would have named the culprit last time.
    assert json.dumps(
        {"central_metric": board.central_metric}, default=str, allow_nan=False
    )


def test_a_non_finite_stage_output_is_refused_at_the_serialiser_not_by_postgres(
    clean_b5_tables,
):
    """
    06-REVIEW WR-05's SEAM half, which is worth having independently of the value.

    `complete_stage` serialises a stage's output with `json.dumps`, whose
    default `allow_nan=True` emits `NaN` / `Infinity` -- neither of which is
    JSON. `output_json` is JSONB, so Postgres rejected the string and the stage
    dead-lettered with a parse error naming a BYTE OFFSET, with nothing
    anywhere saying which field of which stage held the number.

    With `allow_nan=False` the same value raises a Python `ValueError` at the
    point of serialisation, inside the stage that produced it. A guard whose
    failure names the culprit is a different tool from one whose failure names
    an offset, which is why this is asserted on the EXCEPTION TYPE rather than
    on "it fails somehow" -- it failed somehow before, too.
    """
    conn = clean_b5_tables
    run_id = create_run(conn, None, "learning", ["learning_scoring"])
    stage_id = int(load_stages(conn, run_id)[0]["id"])
    # Claimed first: `complete_stage` now refuses any stage that is not
    # 'running' (the reaping-race CAS), and production always claims before it
    # completes -- this test follows the same protocol.
    assert claim_stage(conn, stage_id)

    with pytest.raises(ValueError):
        complete_stage(conn, stage_id, {"channel_metrics": [float("nan")]})

    # And a finite output still round-trips, so the guard is not simply refusing
    # everything.
    complete_stage(conn, stage_id, {"channel_metrics": [0.5]})
    stored = conn.execute(
        "SELECT output_json FROM pipeline_stages WHERE id = %s", (stage_id,)
    ).fetchone()[0]
    assert stored["channel_metrics"] == [0.5]


def test_a_scoring_pass_reports_both_channel_numbers_without_blending_them(
    clean_b5_tables,
):
    conn = clean_b5_tables
    channel = construct_channel(conn)
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)
    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    metrics = outcome.as_output()["channel_metrics"]
    assert metrics and metrics[0]["channel_id"] == channel.channel_id
    assert {"central_metric", "breakout_rate", "posts", "breakouts"} <= set(metrics[0])


# --- REQ-020: reach-based engagement rate ----------------------------------


def test_engagement_rate_is_reach_based_when_reach_is_present(clean_b5_tables):
    """
    REQ-020: "Engagement rate is reach-based, not follower-based, wherever the
    API exposes reach." Zernio exposes `reach` on every platform.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    publication_id = construct_publication(conn, channel, days_ago=20.0)
    for field, value in (
        ("likes", 30.0),
        ("comments", 10.0),
        ("shares", 5.0),
        ("saves", 5.0),
        ("reach", 1_000.0),
        ("impressions", 4_000.0),
    ):
        conn.execute(
            "INSERT INTO metrics_timeseries (publication_id, metric_name, value, "
            "collected_at) VALUES (%s, %s, %s, %s)",
            (publication_id, f"{channel.platform}.{field}", value, NOW),
        )

    rate = scoring.engagement_rate(
        conn, publication_id, platform=channel.platform
    )
    assert rate.basis == scoring.ENGAGEMENT_BASIS_REACH
    assert rate.denominator == 1_000.0, (
        "impressions was present and larger; reach must still win, or the rate "
        "silently becomes a different statistic"
    )
    # The provider's 10 `comments` are NOT counted (2026-10-30: that metric
    # includes our own first comment); people's comments come from
    # own_post_comments, and this post has none.
    assert rate.value == pytest.approx(40.0 / 1_000.0)


def test_engagement_rate_falls_back_to_impressions_with_the_basis_labelled(
    clean_b5_tables,
):
    """
    The fallback is LABELLED on the output, not silent. Reach-based and
    impressions-based rates are different statistics over the same numerator,
    and a series that switches between them without saying so has a step change
    in it that nobody can attribute -- which is the artefact REQ-024's detector
    would later go looking for a platform cause of.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    publication_id = construct_publication(conn, channel, days_ago=20.0)
    for field, value in (("likes", 20.0), ("impressions", 400.0)):
        conn.execute(
            "INSERT INTO metrics_timeseries (publication_id, metric_name, value, "
            "collected_at) VALUES (%s, %s, %s, %s)",
            (publication_id, f"{channel.platform}.{field}", value, NOW),
        )

    rate = scoring.engagement_rate(conn, publication_id, platform=channel.platform)
    assert rate.basis == scoring.ENGAGEMENT_BASIS_IMPRESSIONS
    assert rate.value == pytest.approx(20.0 / 400.0)

    bare = construct_publication(conn, channel, days_ago=21.0)
    with pytest.raises(ScoringUnmeasurable) as refusal:
        scoring.engagement_rate(conn, bare, platform=channel.platform)
    assert refusal.value.reason == ScoringUnmeasurable.NO_ENGAGEMENT_DENOMINATOR


def test_the_numerator_fields_are_the_providers_own_spellings():
    """
    IMPORTED shape, not invented. The collector stores provider field names
    verbatim and platform-prefixed (D-44), so the numerator has to be spelled
    the provider's way or it reads nothing at all -- silently, as a rate of
    zero.
    """
    from connectors.fakes import fake_zernio

    for field in scoring.ENGAGEMENT_NUMERATOR_FIELDS:
        if field == scoring.AUDIENCE_COMMENTS_FIELD:
            # Ours, not the provider's: resolved from own_post_comments
            # because the provider's `comments` counts our own first comment.
            continue
        assert field in fake_zernio.ANALYTICS_FIELDS
    assert scoring.ENGAGEMENT_BASIS_REACH in fake_zernio.ANALYTICS_FIELDS
    assert scoring.ENGAGEMENT_BASIS_IMPRESSIONS in fake_zernio.ANALYTICS_FIELDS


# --- REQ-020: tiers and the benchmark they select --------------------------


def test_the_tier_path_refuses_while_the_boundaries_are_unset(
    clean_b5_tables, monkeypatch
):
    """
    FAIL-CLOSED, on the production path: an unset boundary set is not one tier
    containing everybody.

    `account_tier_boundaries` was null on disk until the operator set the five
    tiers on 2026-09-19, so the null is injected now rather than borrowed.
    """
    conn = clean_b5_tables
    _unset(monkeypatch, "account_tier_boundaries")
    channel = construct_channel(conn)
    with pytest.raises(settings.TierBoundariesNotSet):
        scoring.retier_channel(conn, channel.channel_id, follower_count=25_000)

    # And with no tier assigned, the benchmark degrades WITH A REASON rather
    # than silently comparing across every channel in the system.
    channels, tier, reason = scoring.tier_benchmark_channels(conn, channel.channel_id)
    assert channels == (channel.channel_id,)
    assert tier is None
    assert "follower_tier" in reason


def test_a_tier_reclassification_changes_the_benchmark_set(clean_b5_tables):
    """
    REQ-020's third verification clause: "a channel's tier reclassification
    changes its benchmark".

    The boundaries are supplied EXPLICITLY -- test-scoped, `[ASSUMED]`, and
    never written to `config/invariants.yaml`. What is proven is the MECHANISM:
    growing across a boundary moves a channel into a different comparison set,
    and the set it lands in is the one its new tier-mates are in.
    """
    conn = clean_b5_tables
    subject = construct_channel(conn, platform="tiktok")
    micro_mates = [construct_channel(conn, platform="instagram") for _ in range(2)]
    mid_mates = [construct_channel(conn, platform="facebook") for _ in range(2)]
    for mate in micro_mates:
        scoring.retier_channel(
            conn, mate.channel_id, follower_count=5_000, boundaries=TEST_TIER_BOUNDARIES
        )
    for mate in mid_mates:
        scoring.retier_channel(
            conn, mate.channel_id, follower_count=80_000, boundaries=TEST_TIER_BOUNDARIES
        )

    previous, tier = scoring.retier_channel(
        conn, subject.channel_id, follower_count=5_000, boundaries=TEST_TIER_BOUNDARIES
    )
    assert (previous, tier) == (None, "micro")
    as_micro, micro_tier, reason = scoring.tier_benchmark_channels(
        conn, subject.channel_id
    )
    assert reason is None and micro_tier == "micro"
    assert set(as_micro) == {subject.channel_id, *(m.channel_id for m in micro_mates)}

    # It grows. Same channel, same call, different comparison set.
    previous, tier = scoring.retier_channel(
        conn, subject.channel_id, follower_count=80_000, boundaries=TEST_TIER_BOUNDARIES
    )
    assert (previous, tier) == ("micro", "mid")
    as_mid, mid_tier, reason = scoring.tier_benchmark_channels(conn, subject.channel_id)
    assert reason is None and mid_tier == "mid"
    assert set(as_mid) == {subject.channel_id, *(m.channel_id for m in mid_mates)}
    assert set(as_mid) != set(as_micro), (
        "a re-tiering that does not change the benchmark is bookkeeping"
    )


@pytest.mark.parametrize(
    "followers,expected",
    [(0, "nano"), (999, "nano"), (1_000, "micro"), (50_000, "mid"), (5_000_000, "mega")],
)
def test_a_boundary_is_an_inclusive_lower_bound(followers, expected):
    assert (
        scoring.resolve_tier(followers, boundaries=TEST_TIER_BOUNDARIES) == expected
    )
    with pytest.raises(ValueError):
        scoring.resolve_tier(-1, boundaries=TEST_TIER_BOUNDARIES)


def test_too_few_tier_mates_degrades_to_the_own_channel_percentile_with_a_label(
    clean_b5_tables,
):
    """
    Never a silent cross-tier comparison. A channel with one tier-mate has no
    tier-relative benchmark, and the degradation is recorded ON THE SCORE with
    its reason rather than inferred from the absence of a tier.
    """
    conn = clean_b5_tables
    channel = construct_channel(conn)
    scoring.retier_channel(
        conn, channel.channel_id, follower_count=5_000, boundaries=TEST_TIER_BOUNDARIES
    )
    construct_comparison_set(conn, channel, [100.0, 200.0, 300.0], days_ago=40.0)

    outcome = score_newly_matured(conn, now=NOW, winsorize_fraction=WINSORIZE)
    assert outcome.scored
    benchmark = outcome.scored[0].benchmark
    assert benchmark is not None
    assert benchmark.basis == scoring.Benchmark.BASIS_OWN_CHANNEL
    assert benchmark.degraded is True
    assert benchmark.tier == "micro"
    assert "floor" in benchmark.reason
    assert outcome.as_output()["benchmarks"][0]["degraded"] is True


def test_a_boosted_publication_is_excluded_from_the_learning_signal(clean_b5_tables):
    """
    Stage 1.1: a post the operator paid to boost never enters scoring.

    Paid reach inflates the exact engagement the loop ranks on, so a boosted
    post's organic performance can no longer be measured. `record_boost` sets
    `boosted_at`, and `_unscored_candidates` excludes it -- provably absent from
    the input set, so it never reaches a `post_score`, a posterior, or a playbook
    rule built on paid lift misread as quality. An unboosted sibling is still
    present, so the exclusion is the boost, not the channel.
    """
    from ops.boosts import record_boost

    conn = clean_b5_tables
    channel = construct_channel(conn)
    unboosted = construct_publication(conn, channel, days_ago=11.0)
    boosted = construct_publication(conn, channel, days_ago=11.0)
    construct_reading(conn, boosted, 250.0, platform="tiktok")

    before = set(scoring._unscored_candidates(conn))
    assert boosted in before and unboosted in before, "both start as candidates"

    record_boost(conn, publication_id=boosted, spend_usd="15.00")

    after = set(scoring._unscored_candidates(conn))
    assert boosted not in after, "a boosted post must not enter scoring"
    assert unboosted in after, "the exclusion is the boost, not the channel"
