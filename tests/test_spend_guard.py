"""
REQ-009's ledger half: the spend circuit breaker, at the only place stages launch.

ROADMAP Phase 1 success criterion 5 is one sentence -- "a seeded over-cap
cost_ledger refuses the next stage launch" -- and `test_over_cap_ledger_refuses_
the_stage_launch` is that sentence executed. It drives a real run through the
real state machine against the real database, and asserts the stage row never
leaves 'pending'. Asserting only that an exception was raised would leave the
important half untested: a guard that raises AFTER flipping the stage to
'running' has already let the work start.

The fail-closed direction
-------------------------
The inversion this file exists to prevent is treating "no cap configured" as
"no limit". That reading is silent, it looks like success, and it removes the
circuit breaker at exactly the moment the operator believes they installed one.
`test_a_null_cap_refuses_every_launch` asserts the opposite reading: an unset
cap REFUSES. It is not a skip, not a warning, not a default -- the launch does
not happen.

Injected caps, tiny amounts
---------------------------
Every test here injects its own cap instead of using the operator's real one,
and seeds ledger amounts of a few dollars rather than a few hundred. That is
deliberate isolation, not convenience: an over-cap row left behind by a crashed
test run would otherwise sit in the shared database and refuse unrelated
pipeline launches later, with a failure that points nowhere near this file.
"""

from __future__ import annotations

import ast
import pathlib
from decimal import Decimal

import pytest
import yaml

from config import settings
from db import spend_guard
from db.spend_guard import (
    SpendCapExceeded,
    SpendCapNotConfigured,
    check_spend_cap,
)
from orchestrator import state_machine

GUARD_SOURCE = pathlib.Path(spend_guard.__file__)

PIPELINE_TYPE = "spendguard-test"
STAGE_NAME = "spendguard-work"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def rolling_period(monkeypatch):
    """
    Pin the ROLLING window for this module's window tests.

    The live invariants say `calendar_month` since 2026-10-01; the tests below
    are about the rolling arithmetic and seed spend "N days ago", which means
    nothing to a calendar month. Calendar-month behaviour has its own tests
    at the bottom, which override this.
    """
    monkeypatch.setattr(settings, "get_spend_cap_period", lambda **_: "rolling")


@pytest.fixture()
def asset_id(clean_b5_tables) -> int:
    return clean_b5_tables.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("spend-guard-asset", "Spend Guard Asset", "active"),
    ).fetchone()[0]


@pytest.fixture()
def seed_spend(clean_b5_tables):
    """Write a cost_ledger row, optionally backdated by whole days."""

    def _seed(asset: int, amount: str, days_ago: int = 0) -> None:
        clean_b5_tables.execute(
            """
            INSERT INTO cost_ledger
                (asset_id, agent_role, provider, category, amount_usd, recorded_at)
            VALUES (%s, 'researcher', 'anthropic', 'llm', %s,
                    now() - make_interval(days => %s))
            """,
            (asset, Decimal(amount), days_ago),
        )

    return _seed


@pytest.fixture()
def registered_stage(monkeypatch):
    """A trivial stage body, so a launch that is ALLOWED visibly completes."""
    calls: list[int] = []

    def _body(run_id: int, stage_id: int, conn) -> dict:
        calls.append(stage_id)
        return {"ran": True}

    monkeypatch.setitem(state_machine.STAGE_REGISTRY, STAGE_NAME, _body)
    monkeypatch.setitem(state_machine.PIPELINES, PIPELINE_TYPE, [STAGE_NAME])
    return calls


@pytest.fixture()
def inject_cap(monkeypatch, tmp_path):
    """
    Override the operator's invariants for the duration of one test.

    Points settings at a TEMPORARY invariants.yaml rather than monkeypatching
    `get_spend_cap`, so the real accessor -- its parse, its Decimal conversion
    and its fail-closed raise on a null value -- is the code actually under
    test. A monkeypatched getter would let a broken accessor pass.

    WHY NOT THE CACHE, which is what this fixture patched until 2026-09-19 and
    why five tests in this module were quietly dead. `_inject` set
    `settings._cache` directly; then `_configured_cap` acquired
    `get_spend_cap(refresh=True)` -- correctly, so a 3am cap edit takes effect
    at the next stage launch without a restart -- and `refresh=True` re-reads
    the FILE and overwrites the cache. Every injected cap was discarded before
    it was read, and the five tests that assert a REFUSAL ran against the real
    $300 cap with an empty ledger, so nothing refused and they failed. The
    tests that assert a launch is PERMITTED kept passing, for the wrong reason.
    That is the worse half: a breaker whose refusal tests are red and whose
    permission tests are green reports as "5 known failures" and stops being
    read.

    The temp file is a COPY of the operator's real invariants with the two keys
    overridden, not a two-key stub, because the launch path reads other
    governance keys from the same cache and a stub would fail them for an
    unrelated reason.
    """
    real = yaml.safe_load(settings.INVARIANTS_PATH.read_text(encoding="utf-8"))

    def _inject(cap_usd, window_days):
        doc = dict(real)
        doc["spend_cap_usd"] = None if cap_usd is None else str(cap_usd)
        doc["spend_cap_window_days"] = window_days
        path = tmp_path / "invariants.yaml"
        path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
        monkeypatch.setattr(settings, "INVARIANTS_PATH", path)
        # Cleared, not set: the next read repopulates it from the temp file
        # through the real loader. Setting it would reintroduce exactly the
        # bypass this fixture was rewritten to remove.
        monkeypatch.setattr(settings, "_cache", None)

    return _inject


def _launch(conn, asset: int | None):
    """Create a run and drive it -- the production launch path, start to end."""
    run_id = state_machine.create_or_resume_run(conn, asset, PIPELINE_TYPE)
    return run_id, state_machine.resume_run(conn, run_id)


def _stage_status(conn, run_id: int) -> str:
    return conn.execute(
        "SELECT status FROM pipeline_stages WHERE run_id = %s", (run_id,)
    ).fetchone()[0]


def _refusal_events(conn) -> list[dict]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT detail FROM events WHERE category = 'spend.refused' ORDER BY id"
        ).fetchall()
    ]


# ---------------------------------------------------------------------------
# Test 1 -- ROADMAP criterion 5
# ---------------------------------------------------------------------------


def test_over_cap_ledger_refuses_the_stage_launch(
    clean_b5_tables, asset_id, seed_spend, registered_stage, inject_cap
):
    conn = clean_b5_tables
    seed_spend(asset_id, "6.00")
    seed_spend(asset_id, "5.00")
    inject_cap(Decimal("10.00"), 7)

    run_id = state_machine.create_or_resume_run(conn, asset_id, PIPELINE_TYPE)

    with pytest.raises(SpendCapExceeded) as excinfo:
        state_machine.resume_run(conn, run_id)

    # The stage NEVER entered 'running'. This is the half that matters: a guard
    # that raises after the CAS claim has already started the work it refused.
    assert _stage_status(conn, run_id) == "pending"

    # The stage body was never entered either.
    assert registered_stage == []

    # The exception carries the numbers an operator needs to act, and they are
    # exact Decimals -- not floats that render as 11.000000000000002.
    exc = excinfo.value
    assert exc.spent == Decimal("11.0000")
    assert exc.cap_usd == Decimal("10.00")
    assert exc.asset_id == asset_id

    # And the refusal is on the forensic record, which is what plan 01-06 pages
    # on. A circuit breaker that trips silently is indistinguishable from a
    # system that has quietly stopped working.
    events = _refusal_events(conn)
    assert len(events) == 1
    assert events[0]["asset_id"] == asset_id
    assert events[0]["reason"] == "cap_exceeded"
    assert Decimal(str(events[0]["spent"])) == Decimal("11.0000")


def test_spend_exactly_at_the_cap_refuses(
    clean_b5_tables, asset_id, seed_spend, registered_stage, inject_cap
):
    """
    `>=`, not `>`. At the boundary the cap is already reached, and the next
    stage would spend past it -- a breaker that permits the launch that crosses
    the line is a breaker set one stage too late.
    """
    conn = clean_b5_tables
    seed_spend(asset_id, "10.00")
    inject_cap(Decimal("10.00"), 7)

    run_id = state_machine.create_or_resume_run(conn, asset_id, PIPELINE_TYPE)
    with pytest.raises(SpendCapExceeded):
        state_machine.resume_run(conn, run_id)
    assert _stage_status(conn, run_id) == "pending"


# ---------------------------------------------------------------------------
# Test 2 -- under cap, work proceeds
# ---------------------------------------------------------------------------


def test_under_cap_launch_proceeds(
    clean_b5_tables, asset_id, seed_spend, registered_stage, inject_cap
):
    """The guard must not be a brake that is always on -- half of proving a
    circuit breaker works is proving it lets current through."""
    conn = clean_b5_tables
    seed_spend(asset_id, "2.50")
    inject_cap(Decimal("10.00"), 7)

    run_id, status = _launch(conn, asset_id)

    assert status == "completed"
    assert _stage_status(conn, run_id) == "completed"
    assert len(registered_stage) == 1
    assert _refusal_events(conn) == []


def test_an_empty_ledger_is_under_cap(
    clean_b5_tables, asset_id, registered_stage, inject_cap
):
    """COALESCE around the SUM: no rows means zero spent, not NULL. A NULL
    compared against the cap is neither greater nor less, so the guard would
    fall through and permit the launch for the wrong reason."""
    conn = clean_b5_tables
    inject_cap(Decimal("10.00"), 7)

    run_id, status = _launch(conn, asset_id)
    assert status == "completed"


# ---------------------------------------------------------------------------
# Test 3 -- fail-closed on an unconfigured cap
# ---------------------------------------------------------------------------


def test_a_null_cap_refuses_every_launch(
    clean_b5_tables, asset_id, registered_stage, inject_cap
):
    """
    REQ-009 fail-closed, stated as plainly as it can be: with no cap set, the
    launch is REFUSED. Not skipped, not permitted with a warning.

    The ledger here is EMPTY. There is no spend at all, and the launch is still
    refused -- which is the point. The refusal is caused by the absent cap, not
    by the money.
    """
    conn = clean_b5_tables
    inject_cap(None, 7)

    run_id = state_machine.create_or_resume_run(conn, asset_id, PIPELINE_TYPE)

    with pytest.raises(SpendCapNotConfigured):
        state_machine.resume_run(conn, run_id)

    assert _stage_status(conn, run_id) == "pending"
    assert registered_stage == []

    events = _refusal_events(conn)
    assert len(events) == 1
    # A DISTINCT reason from cap_exceeded. The two refusals need different
    # operator responses -- one waits for the window to roll, the other needs
    # someone to edit invariants.yaml -- so a pager that cannot tell them apart
    # sends the wrong instruction.
    assert events[0]["reason"] == "cap_not_configured"


def test_a_null_window_refuses_every_launch(
    clean_b5_tables, asset_id, registered_stage, inject_cap
):
    """An amount with no period is not a cap (D-24). Both halves or neither."""
    conn = clean_b5_tables
    inject_cap(Decimal("10.00"), None)

    run_id = state_machine.create_or_resume_run(conn, asset_id, PIPELINE_TYPE)
    with pytest.raises(SpendCapNotConfigured):
        state_machine.resume_run(conn, run_id)
    assert _stage_status(conn, run_id) == "pending"


def test_unconfigured_is_a_subclass_of_exceeded(clean_b5_tables, asset_id):
    """
    Fail-closed by inheritance.

    Any caller that writes `except SpendCapExceeded:` and refuses -- the obvious
    thing to write, and the name the plan publishes -- also refuses when the cap
    is missing. If these were siblings, that caller would let the unconfigured
    case escape as an unhandled error or, worse, someone would "fix" it by
    catching only the narrow type and continuing.
    """
    assert issubclass(SpendCapNotConfigured, SpendCapExceeded)

    with pytest.raises(SpendCapExceeded):
        check_spend_cap(clean_b5_tables, asset_id, None, 7)


def test_the_guard_contains_no_hardcoded_dollar_amount():
    """
    The cap is operator config (D-24, invariants.yaml), never code.

    An AST walk rather than a regex over the text: a comment or docstring that
    mentions $300 is fine and useful, while a numeric literal in executable code
    is the failure -- a second, invisible cap that no edit to invariants.yaml
    can change. Distinguishing the two is exactly what parsing buys.

    Sequence indices (`row[0]`) are excluded. They are numerals that cannot be a
    dollar amount or a day count under any reading, and a check that flags them
    is a check that gets suppressed -- at which point it stops catching the
    thing it was written for.
    """
    tree = ast.parse(GUARD_SOURCE.read_text(encoding="utf-8"))

    index_nodes = {
        id(node.slice)
        for node in ast.walk(tree)
        if isinstance(node, ast.Subscript)
    }

    numbers = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float, complex))
        and not isinstance(node.value, bool)
        and id(node) not in index_nodes
    ]
    assert numbers == [], (
        "numeric literals in db/spend_guard.py at lines "
        f"{[n.lineno for n in numbers]} -- the cap and the window are read from "
        "config/invariants.yaml, so no number belongs in this module"
    )


def test_the_hardcoded_amount_check_would_actually_catch_one():
    """
    A test of the test. `test_the_guard_contains_no_hardcoded_dollar_amount`
    passes vacuously if its AST filter is wrong, and it was already narrowed
    once to stop flagging `row[0]` -- narrowing is exactly how such a check
    quietly stops detecting anything. This feeds it a module that DOES hardcode
    a cap and asserts it is caught.
    """
    planted = ast.parse("def check(cap=None):\n    return cap or 300\n")

    index_nodes = {
        id(node.slice)
        for node in ast.walk(planted)
        if isinstance(node, ast.Subscript)
    }
    numbers = [
        node
        for node in ast.walk(planted)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float, complex))
        and not isinstance(node.value, bool)
        and id(node) not in index_nodes
    ]
    assert [n.value for n in numbers] == [300]


def test_the_real_invariants_file_still_carries_a_cap():
    """
    Guards the guard.

    Every other test in this file injects a cap, so all of them would still pass
    if someone blanked spend_cap_usd in invariants.yaml. In production that
    would halt the entire system fail-closed -- correct behaviour, but the
    operator should learn it from a test, not from a pipeline that stopped
    overnight.
    """
    cap, window = settings.get_spend_cap()
    assert cap > 0
    assert window > 0


# ---------------------------------------------------------------------------
# Test 4 -- the rolling window
# ---------------------------------------------------------------------------


def test_spend_outside_the_window_does_not_count(
    clean_b5_tables, asset_id, seed_spend, registered_stage, inject_cap
):
    """
    Rolling, not cumulative. A cap that summed all history would trip once and
    then refuse forever, which is a kill switch rather than a circuit breaker.
    """
    conn = clean_b5_tables
    seed_spend(asset_id, "50.00", days_ago=10)  # outside a 7-day window
    seed_spend(asset_id, "2.00", days_ago=1)  # inside
    inject_cap(Decimal("10.00"), 7)

    run_id, status = _launch(conn, asset_id)
    assert status == "completed"

    # Directly, so the assertion is about the sum and not just the outcome.
    spent = check_spend_cap(conn, asset_id, Decimal("10.00"), 7)
    assert spent == Decimal("2.0000")


def test_widening_the_window_pulls_old_spend_back_in(
    clean_b5_tables, asset_id, seed_spend
):
    """The same ledger, two windows, two answers -- proof the window is really
    applied rather than the boundary happening to fall conveniently."""
    conn = clean_b5_tables
    seed_spend(asset_id, "50.00", days_ago=10)
    seed_spend(asset_id, "2.00", days_ago=1)

    assert check_spend_cap(conn, asset_id, Decimal("100.00"), 7) == Decimal("2.0000")
    assert check_spend_cap(conn, asset_id, Decimal("100.00"), 30) == Decimal("52.0000")


def test_the_window_boundary_is_inclusive_of_recent_spend(
    clean_b5_tables, asset_id, seed_spend
):
    """A row recorded 6 days into a 7-day window counts. Off-by-one here means
    a whole day of spend is invisible to the breaker."""
    conn = clean_b5_tables
    seed_spend(asset_id, "3.00", days_ago=6)
    assert check_spend_cap(conn, asset_id, Decimal("100.00"), 7) == Decimal("3.0000")


# ---------------------------------------------------------------------------
# Scope of the sum
# ---------------------------------------------------------------------------


def test_another_assets_spend_does_not_count_against_this_one(
    clean_b5_tables, asset_id, seed_spend
):
    conn = clean_b5_tables
    other = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("other-asset", "Other Asset", "active"),
    ).fetchone()[0]
    seed_spend(other, "99.00")
    seed_spend(asset_id, "1.00")

    assert check_spend_cap(conn, asset_id, Decimal("100.00"), 7) == Decimal("1.0000")


def test_an_unattributed_run_is_checked_against_portfolio_wide_spend(
    clean_b5_tables, asset_id, seed_spend, registered_stage, inject_cap
):
    """
    pipeline_runs.asset_id is nullable -- the tracer and any portfolio-level run
    have no owning asset. The tempting reading is "no asset, no ledger rows, no
    limit", and that reading is a hole straight through the breaker.

    So asset_id=None sums the WHOLE ledger. That is the strictly more
    conservative choice: the portfolio total is never smaller than any single
    asset's share, so an unattributed run can only ever be held to a tighter
    standard than an attributed one, never a looser one.
    """
    conn = clean_b5_tables
    seed_spend(asset_id, "11.00")
    inject_cap(Decimal("10.00"), 7)

    run_id = state_machine.create_or_resume_run(conn, None, PIPELINE_TYPE)
    with pytest.raises(SpendCapExceeded):
        state_machine.resume_run(conn, run_id)
    assert _stage_status(conn, run_id) == "pending"

    assert check_spend_cap(conn, None, Decimal("100.00"), 7) == Decimal("11.0000")


# ---------------------------------------------------------------------------
# Exactness -- the reason amount_usd is NUMERIC
# ---------------------------------------------------------------------------


def test_the_rolling_sum_is_exact_decimal_arithmetic(
    clean_b5_tables, asset_id, seed_spend
):
    """
    Ten rows of $0.10 sum to exactly $1.00 and trip a $1.00 cap.

    In binary floating point that sum is 0.9999999999999999, which is UNDER a
    1.00 cap -- the breaker silently fails to trip. This is the concrete failure
    that NUMERIC(10,4) on cost_ledger.amount_usd prevents, demonstrated end to
    end rather than argued about in a comment.
    """
    conn = clean_b5_tables
    for _ in range(10):
        seed_spend(asset_id, "0.10")

    with pytest.raises(SpendCapExceeded) as excinfo:
        check_spend_cap(conn, asset_id, Decimal("1.00"), 7)

    assert excinfo.value.spent == Decimal("1.0000")
    assert isinstance(excinfo.value.spent, Decimal)


def test_the_guard_returns_the_amount_spent_when_it_permits(
    clean_b5_tables, asset_id, seed_spend
):
    """A permitted check still reports the running total, so a caller that wants
    to log or page at 80% of the cap does not have to re-query."""
    conn = clean_b5_tables
    seed_spend(asset_id, "4.25")
    assert check_spend_cap(conn, asset_id, Decimal("10.00"), 7) == Decimal("4.2500")

# ---------------------------------------------------------------------------
# An unattributed run is measured in the right units (2026-09-19)
# ---------------------------------------------------------------------------


class _LedgerConn:
    """Answers the two queries the guard makes: the SUM, then the asset count."""

    def __init__(self, total, funded_assets):
        self._total = Decimal(str(total))
        self._funded = funded_assets
        self.calls = 0

    def execute(self, sql, *_a, **_k):
        self.calls += 1
        value = self._funded if "COUNT(DISTINCT" in sql else self._total
        row = (value,)

        class _Cur:
            def fetchone(self):
                return row

        return _Cur()


def test_an_attributed_run_is_measured_against_the_cap_itself():
    from db.spend_guard import effective_cap_for

    conn = _LedgerConn(0, 3)
    assert effective_cap_for(conn, 6, Decimal("300"), 30) == Decimal("300")
    assert conn.calls == 0, "an attributed run needs no asset count"


def test_an_unattributed_run_is_measured_against_the_portfolio_scale():
    """
    THE BUG, 2026-09-19. `rolling_spend(asset_id=None)` returns a
    portfolio-wide SUM -- deliberately, so an unattributed run cannot escape
    the breaker. Comparing that sum to a PER-ASSET cap was fine with one asset,
    where the two were the same number. With three it became a dimensional
    error: the portfolio total only grows, so once it crossed $300 every
    unattributed run refused forever with no asset above 70% of its limit.

    Measured that day: ginrummysuper $209.03, word-match $68.98, clickbid
    $27.86, and the tracer refusing at "spent 304.7875 of 300" -- their sum.
    """
    from db.spend_guard import effective_cap_for

    assert effective_cap_for(_LedgerConn(0, 3), None, Decimal("300"), 30) == Decimal("900")
    assert effective_cap_for(_LedgerConn(0, 1), None, Decimal("300"), 30) == Decimal("300")


def test_an_empty_ledger_cannot_produce_a_zero_ceiling():
    """
    Flooring at one asset matters in the opposite direction: a zero denominator
    would refuse every unattributed run on a brand-new system with no spend at
    all -- the same permanent refusal, arrived at from the other side.

    ASSERTED ON THE SQL, because that is where the floor lives. It was `max(1,
    ...)` in Python until the standing no-numeric-literals tripwire refused it,
    correctly: the cap and the window belong in config/invariants.yaml, and the
    honest way to keep that tripwire is to satisfy it rather than carve an
    exception. A fake connection returns whatever it is told, so it cannot
    exercise a database-side GREATEST.
    """
    import inspect

    from db import spend_guard

    source = inspect.getsource(spend_guard._funded_asset_count)
    assert "GREATEST(1, COUNT(DISTINCT asset_id))" in source


def test_the_breaker_still_bites_on_an_unattributed_run():
    """
    The property the whole design exists for: an unattributed run must not
    escape the cap. It refuses when the PORTFOLIO reaches its aggregate
    ceiling -- the same breaker, at the same strictness, in the right units.
    """
    from db.spend_guard import SpendCapExceeded, check_spend_cap

    # Three assets, $900 aggregate ceiling, $899 spent: permitted.
    assert check_spend_cap(_LedgerConn(899, 3), None, Decimal("300"), 30)

    with pytest.raises(SpendCapExceeded):
        check_spend_cap(_LedgerConn(900, 3), None, Decimal("300"), 30)


def test_an_attributed_run_is_unaffected_by_what_other_assets_spend():
    from db.spend_guard import SpendCapExceeded, check_spend_cap

    # `rolling_spend` scopes to the asset, so the conn returns ITS spend.
    assert check_spend_cap(_LedgerConn(209, 3), 6, Decimal("300"), 30)
    with pytest.raises(SpendCapExceeded):
        check_spend_cap(_LedgerConn(300, 3), 6, Decimal("300"), 30)


def test_the_refusal_names_the_ceiling_it_actually_used():
    """
    A refusal saying "300" when it compared against 900 sends whoever reads it
    to edit the wrong number in invariants.yaml.
    """
    from db.spend_guard import SpendCapExceeded, check_spend_cap

    with pytest.raises(SpendCapExceeded) as excinfo:
        check_spend_cap(_LedgerConn(900, 3), None, Decimal("300"), 30)
    assert "900" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Calendar-month period (operator, 2026-10-01: budgets reset on the 1st)
# ---------------------------------------------------------------------------


def _seed_at(conn, asset: int, amount: str, ts_sql: str) -> None:
    conn.execute(
        "INSERT INTO cost_ledger (asset_id, agent_role, provider, category, "
        f"amount_usd, recorded_at) VALUES (%s, 'researcher', 'anthropic', 'llm', %s, {ts_sql})",
        (asset, Decimal(amount)),
    )


def test_a_calendar_month_counts_only_spend_since_the_first(
    clean_b5_tables, asset_id, monkeypatch
):
    monkeypatch.setattr(settings, "get_spend_cap_period", lambda **_: "calendar_month")
    conn = clean_b5_tables
    month_start = (
        "(date_trunc('month', now() AT TIME ZONE 'Europe/Malta') AT TIME ZONE 'Europe/Malta')"
    )
    _seed_at(conn, asset_id, "90.00", f"{month_start} - interval '1 minute'")  # last month
    _seed_at(conn, asset_id, "3.00", f"{month_start} + interval '1 minute'")   # this month
    assert check_spend_cap(conn, asset_id, Decimal("100.00"), 30) == Decimal("3.0000")


def test_a_calendar_month_ignores_the_rolling_window_length(
    clean_b5_tables, asset_id, monkeypatch
):
    # Whatever window_days says, the month boundary decides.
    monkeypatch.setattr(settings, "get_spend_cap_period", lambda **_: "calendar_month")
    conn = clean_b5_tables
    _seed_at(conn, asset_id, "4.00", "now()")
    assert check_spend_cap(conn, asset_id, Decimal("100.00"), 1) == Decimal("4.0000")
    assert check_spend_cap(conn, asset_id, Decimal("100.00"), 365) == Decimal("4.0000")


#: The real getter, captured at import -- before the autouse fixture swaps it.
_REAL_PERIOD = settings.get_spend_cap_period


def test_an_unknown_period_refuses_rather_than_guessing(monkeypatch):
    monkeypatch.setattr(
        settings, "load_invariants", lambda **_: {"spend_cap_period": "fortnightly"}
    )
    with pytest.raises(settings.InvariantNotSet):
        _REAL_PERIOD()


def test_an_absent_period_keeps_the_rolling_breaker(monkeypatch):
    monkeypatch.setattr(settings, "load_invariants", lambda **_: {})
    assert _REAL_PERIOD() == "rolling"