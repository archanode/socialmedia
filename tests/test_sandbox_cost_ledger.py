"""
What fifteen personas actually cost, measured -- or an honest refusal to guess.

D-62 is explicit: "Per-post cost figures in `08-RESEARCH.md` are `[ASSUMED]`,
extrapolated from `qa_gates.py`'s measured Haiku costs; no persona call has ever
been made in this codebase. Measure the real figure on the first run and record
it; do not carry the estimate forward as though it were measured."

Two things have to be true before that instruction can be carried out, and only
one of them is a test.

  1. THE MEASUREMENT HAS TO BE POSSIBLE AT ALL. Until this plan, every sandbox
     ledger row was written at the constant `SANDBOX_LLM_COST_USD` and nothing
     ever revised it -- so a "live measurement run" would have read back
     `0.0020 x 15` and reported the ASSUMED figure as a measured one. That is
     the precise defect 04-VERIFICATION found in `research/tagging.py`, where a
     call the SDK refused at $0.10 was ledgered at $0.0050 and REQ-009's breaker
     was reading a number 20x too small. `sandbox/gates.py` now reserves the row
     at the estimate and reconciles it from `ResultMessage.total_cost_usd`, and
     the tests below prove the reconciliation with no model involved.

  2. A LIVE RUN HAS TO HAPPEN. That one is not free, is not always possible,
     and is not something an unattended session may do by accident. See the
     skip conditions on `test_the_real_per_post_cost_at_fifteen_personas`.

MEASURED IN THIS ENVIRONMENT, 2026-09-08, and it is why the gate is what it is:
neither `ANTHROPIC_API_KEY` nor `CLAUDE_CODE_OAUTH_TOKEN` is set here, and a
`run_structured_call` made without one did not raise -- the `claude` subprocess
HUNG, indefinitely, twice, until it was killed. A credential check that only
guarded against a fast failure would therefore not have protected anything. So
the live test needs an explicit opt-in as well, and it carries `slow` for the
same reason the Phase 3 tracer does.
"""

from __future__ import annotations

import os
import pathlib
from decimal import Decimal

import pytest

from sandbox import gates as sandbox_gates
from sandbox.gates import SANDBOX_LLM_COST_USD, default_panel, run_sandbox
from tests.conftest import seed_generated_item
from tests.test_pipeline_caption_seam import ASSET

#: Set this to run the live measurement. Named, and its absence is a SKIP with
#: this string attached rather than a silent pass.
OPT_IN_ENV = "SANDBOX_COST_MEASUREMENT"

#: The credentials `orchestrator.agent_stage`'s SDK call needs. Restated here
#: rather than imported: this is a precondition check, and one that read its own
#: expectations out of the thing it is checking would be checking nothing.
CREDENTIAL_ENV = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")

NO_OPT_IN_SKIP_REASON = (
    f"{OPT_IN_ENV} is not set. This test makes fifteen REAL Haiku 4.5 calls and "
    f"spends real money (REQ-009), and a credential-less call in this "
    f"environment was measured HANGING rather than failing, so it is opt-in "
    f"rather than credential-detected. The per-post figure in 08-RESEARCH.md "
    f"remains [ASSUMED] until this runs."
)

NO_CREDENTIAL_SKIP_REASON = (
    f"none of {', '.join(CREDENTIAL_ENV)} is set, so no live model call can be "
    f"made. The per-post figure in 08-RESEARCH.md remains [ASSUMED]."
)


class _MeasuringJudge:
    """
    A stub that reports a KNOWN cost, standing in for the SDK's own report.

    This is not a substitute for the live run and does not produce a figure for
    `08-MEASURED-COSTS.md`. It proves the reconciliation MECHANISM -- that a
    reported number reaches the ledger row and replaces the estimate -- which is
    the half of D-62's instruction that can be proven without spending anything.
    """

    def __init__(self, per_call_usd: str) -> None:
        self.per_call_usd = per_call_usd
        self.calls = 0

    def __call__(self, rendered_path, *, prompt, schema, on_cost=None):
        self.calls += 1
        if on_cost is not None:
            on_cost(float(self.per_call_usd))
        return schema(
            verdict="accept",
            rank_score=0.5,
            reason="a constructed answer; no model was called",
        )


class _SilentJudge:
    """A call that answers but reports NO cost -- the unmeasured outcome."""

    def __call__(self, rendered_path, *, prompt, schema, on_cost=None):
        if on_cost is not None:
            on_cost(None)
        return schema(verdict="accept", rank_score=0.5, reason="no cost reported")


@pytest.fixture()
def asset_and_variant(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]
    _, variant_id = seed_generated_item(
        conn, asset_id, asset_path="C:/nonexistent/cost.jpg"
    )
    return conn, asset_id, variant_id


def _ledger(conn, asset_id):
    return [
        (r[0], r[1])
        for r in conn.execute(
            "SELECT ref_id, amount_usd FROM cost_ledger "
            "WHERE asset_id = %s AND category = 'llm' ORDER BY id",
            (asset_id,),
        ).fetchall()
    ]


# ---------------------------------------------------------------------------
# 1. The reconciliation mechanism, proven without spending anything
# ---------------------------------------------------------------------------


def test_a_reported_cost_replaces_the_estimate_on_the_row(asset_and_variant, tmp_path):
    """
    The defect 04-VERIFICATION found, closed here before it could be repeated.

    The row is written BEFORE the call at the assumed constant (WR-05 requires
    the write to come first, and the price cannot be known then). What must not
    survive is the constant: once the SDK reports, the row has to carry the real
    number, or REQ-009's rolling sum is a sum of estimates wearing a
    measurement's clothes.
    """
    conn, asset_id, variant_id = asset_and_variant
    panel = default_panel()
    assert len(panel) > 1, "a one-call panel would not exercise the sum below"

    judge = _MeasuringJudge("0.0137")
    run = run_sandbox(
        variant_id,
        tmp_path / "rendered.jpg",
        panel,
        conn=conn,
        asset_id=asset_id,
        classifier=judge,
    )

    assert judge.calls == len(panel)
    rows = _ledger(conn, asset_id)
    assert len(rows) == len(panel)
    assert all(amount == Decimal("0.0137") for _, amount in rows), rows
    assert Decimal(SANDBOX_LLM_COST_USD) != Decimal("0.0137"), (
        "the fixture cost equals the assumed constant, so this test cannot "
        "tell a reconciled row from an unreconciled one"
    )

    assert run.measured_usd == Decimal("0.0137") * len(panel)
    assert run.unmeasured_calls == 0


def test_an_unreported_cost_leaves_the_reservation_standing_not_zeroed(
    asset_and_variant, tmp_path
):
    """
    `None` is not zero, and the difference is the whole point.

    A call the SDK reported no cost for still happened and still burned tokens.
    Writing zero would remove it from REQ-009's rolling sum entirely -- a
    breaker that forgets the calls it could not price. The reservation stands at
    its ceiling and `unmeasured_calls` says how many rows are estimates.
    """
    conn, asset_id, variant_id = asset_and_variant
    panel = default_panel()

    run = run_sandbox(
        variant_id,
        tmp_path / "rendered.jpg",
        panel,
        conn=conn,
        asset_id=asset_id,
        classifier=_SilentJudge(),
    )

    rows = _ledger(conn, asset_id)
    assert len(rows) == len(panel)
    assert all(amount == Decimal(SANDBOX_LLM_COST_USD) for _, amount in rows), rows
    assert run.measured_usd is None, (
        "a panel nothing measured reported a number. `None` and 0 are different "
        "facts and only one of them is safe to sum."
    )
    assert run.unmeasured_calls == len(panel)


def test_a_partially_measured_panel_reports_the_partial_sum_and_the_gap(
    asset_and_variant, tmp_path
):
    """
    The dangerous middle case. A sum without its unmeasured count is how
    "the panel cost $0.014" comes to mean "one of fifteen calls cost $0.014".
    """
    conn, asset_id, variant_id = asset_and_variant
    panel = default_panel()
    priced = {0, 1, 2}

    class _Mixed:
        def __init__(self) -> None:
            self.n = 0

        def __call__(self, rendered_path, *, prompt, schema, on_cost=None):
            index = self.n
            self.n += 1
            if on_cost is not None:
                on_cost(0.01 if index in priced else None)
            return schema(verdict="accept", rank_score=0.5, reason="mixed")

    run = run_sandbox(
        variant_id,
        tmp_path / "rendered.jpg",
        panel,
        conn=conn,
        asset_id=asset_id,
        classifier=_Mixed(),
    )
    assert run.measured_usd == Decimal("0.01") * len(priced)
    assert run.unmeasured_calls == len(panel) - len(priced)
    assert run.unmeasured_calls > 0, "the mixed case collapsed into a clean one"


def test_the_production_judge_actually_passes_the_cost_callback_through():
    """
    STRUCTURAL, because the tests above all use stubs.

    Every assertion in this file so far is about a classifier the test wrote. If
    `_default_judge` -- the only judge production uses -- dropped `on_cost` on
    the floor, all of them would stay green while the live path went on
    ledgering the constant. That is precisely the shape of check this project
    has repeatedly found passing while examining nothing.
    """
    import ast
    import inspect

    source = inspect.getsource(sandbox_gates._default_judge)
    tree = ast.parse(source.lstrip())
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_structured_call"
    ]
    assert len(calls) == 1, f"expected one run_structured_call, found {len(calls)}"
    passed = {kw.arg for kw in calls[0].keywords}
    assert "on_cost" in passed, (
        "_default_judge does not forward on_cost to run_structured_call, so no "
        "production sandbox call can ever be measured and D-62's 'measure the "
        "real figure' cannot be carried out"
    )
    assert "max_budget_usd" in passed, "REQ-009's per-query ceiling went missing"


# ---------------------------------------------------------------------------
# 2. The live measurement itself
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_the_real_per_post_cost_at_fifteen_personas(asset_and_variant, tmp_path):
    """
    ONE variant, judged once, by the real panel, through the real model.

    Bounded and REQ-009-compliant by construction: one fixture variant, one run,
    no retry loop, and every call already carries `SANDBOX_MAX_BUDGET_USD`
    through `run_structured_call`'s existing contract. This is not a production
    cadence and must never become one.

    SKIPS rather than failing or faking when it cannot run, with the reason
    named -- `research/egress.py`'s `NO_PROXY_SKIP_REASON` shape. An unattended
    run that quietly substituted a stub here would produce a number in
    `08-MEASURED-COSTS.md` that looked measured and was not, which is the exact
    laundering CLAUDE.md names as this project's most likely death.
    """
    if not os.environ.get(OPT_IN_ENV):
        pytest.skip(NO_OPT_IN_SKIP_REASON)
    if not any(os.environ.get(name) for name in CREDENTIAL_ENV):
        pytest.skip(NO_CREDENTIAL_SKIP_REASON)

    conn, asset_id, variant_id = asset_and_variant
    panel = default_panel()
    rendered = pathlib.Path(__file__).parent / "fixtures" / "generation"
    image = next(rendered.glob("*.jpg"), None) or next(rendered.glob("*.png"), None)
    if image is None:
        pytest.skip("no fixture image to judge; nothing to measure a cost against")

    run = run_sandbox(
        variant_id,
        image,
        panel,
        conn=conn,
        asset_id=asset_id,
        classifier=None,  # the REAL judge, on purpose
    )

    assert len(run.per_persona) == len(panel)
    rows = _ledger(conn, asset_id)
    assert len(rows) == len(panel)

    # Reported, not asserted against a threshold. There is no prior figure this
    # could be compared to -- that is the entire reason the test exists -- and
    # inventing an expected range would be the assumption it is retiring, moved
    # into an assertion.
    print(
        f"\nMEASURED sandbox panel cost: personas={len(panel)} "
        f"total_usd={run.measured_usd} unmeasured_calls={run.unmeasured_calls} "
        f"assumed_total_usd={Decimal(SANDBOX_LLM_COST_USD) * len(panel)}"
    )
    assert run.measured_usd is not None or run.unmeasured_calls == len(panel), (
        "the run neither measured anything nor reported that it measured "
        "nothing, which leaves 08-MEASURED-COSTS.md with nothing honest to say"
    )
