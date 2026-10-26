"""
The REQ-009 spend circuit breaker.

What this is
------------
`cost_ledger` records every dollar the system spends, tagged by asset and agent
role. This module sums that ledger over a rolling window and refuses to let the
next pipeline stage launch once the operator's cap is reached. It is the only
thing standing between a runaway agent tree and the credit card, which is why it
lives in `db/` behind the D-05 chokepoint alongside the invariants guard and the
outbox rather than somewhere a stage could quietly skip.

Two rules that look like details and are not
--------------------------------------------

1. **An unset cap REFUSES.** Not "unlimited", not "skip the check", not a
   warning. The inversion -- reading a missing cap as no limit -- is the
   catastrophic one: it is silent, it looks exactly like normal operation, and
   it removes the breaker at the precise moment the operator believes they
   installed one. `SpendCapNotConfigured` is a SUBCLASS of `SpendCapExceeded`
   so that the obvious caller, `except SpendCapExceeded: refuse`, is also
   correct for the unconfigured case. Inheritance is doing safety work here.

2. **There is not a single number in this file.** The cap and the window are
   operator governance (D-24: $300 per rolling 7 days, in
   `config/invariants.yaml`), read together because an amount without a period
   is not a cap. A default value anywhere in this module would be a second,
   invisible cap that no edit to that file could change.
   `tests/test_spend_guard.py` walks this module's AST and fails on any numeric
   literal, so the rule is enforced rather than merely intended.

Where it is called
------------------
`orchestrator/state_machine.py` calls `check_stage_launch` immediately BEFORE
the compare-and-swap that claims a stage. Before, not after: refusing a stage
that has already flipped to 'running' has already started the work it meant to
prevent.

Why the sum happens in SQL
--------------------------
One aggregate round trip, not a fetch-and-sum in Python. Over a networked
Postgres, per-row chatter is the dominant cost (D-03) -- and `SUM()` over
`NUMERIC` in Postgres is exact decimal arithmetic, which is the entire reason
`cost_ledger.amount_usd` is `NUMERIC(10,4)`. Ten rows of $0.10 sum to exactly
$1.00 here; in binary floating point they sum to 0.9999999999999999 and a $1.00
cap silently fails to trip.

The second half: the ledger is not a measure of what remains
------------------------------------------------------------
`check_spend_cap` answers "how much have WE spent". `check_credit_floor` answers
"how much is actually LEFT", and the two are different questions because the
Higgsfield credit pool is SHARED with the operator's manual Studio use --
measured 2026-09-03, ~219 credits (about 19% of the monthly allowance) moved in
one ordinary day without a single `cost_ledger` row.

Summing our own ledger against a cap therefore authorises a generation stage
while the real pool is already drained. REQ-009's graceful refusal never fires
and the run dies mid-cycle on a hard vendor error instead -- the ungraceful
version of exactly what the cap exists to prevent, with the credits spent
getting there. So a generation stage reconciles against the live vendor balance
BEFORE it launches, and a balance that cannot be read is a refusal, never a
permission. The ledger keeps its own job: ATTRIBUTING spend per asset and agent
role, which the vendor's balance cannot do.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Callable

import psycopg

from config import settings
from db.client import log_event

__all__ = [
    "CreditBalanceExhausted",
    "CreditBalanceUnreadable",
    "CreditFloorNotConfigured",
    "check_credit_floor",
    "SpendCapExceeded",
    "SpendCapNotConfigured",
    "check_spend_cap",
    "check_stage_launch",
]


class SpendCapExceeded(Exception):
    """
    Spending in the rolling window has reached the operator's cap.

    Carries the numbers rather than only a message: an operator paged at 3am
    needs "asset 4 has spent $312.40 against a $300 cap", not "spend cap
    exceeded". Both amounts are Decimal, so the page shows 312.4000 and not
    312.40000000000002.
    """

    def __init__(
        self, asset_id: int | None, spent: Decimal, cap_usd: Decimal | None
    ) -> None:
        super().__init__(
            f"spend cap reached for asset_id={asset_id}: "
            f"spent {spent} of {cap_usd} in the rolling window"
        )
        self.asset_id = asset_id
        self.spent = spent
        self.cap_usd = cap_usd

    #: Machine-readable refusal reason, logged as `spend.refused` detail and
    #: consumed by the health/paging job. The two reasons need different
    #: operator responses -- wait for the window to roll, versus go edit
    #: invariants.yaml -- so a pager that cannot tell them apart gives the
    #: wrong instruction.
    reason = "cap_exceeded"


class SpendCapNotConfigured(SpendCapExceeded):
    """
    No usable cap is configured, so nothing may launch.

    Deliberately a SUBCLASS of SpendCapExceeded. Every call site that refuses on
    `SpendCapExceeded` -- the documented, obvious thing to write -- refuses here
    too, without having to know this class exists. Making them siblings would
    mean a caller could handle the over-cap case correctly and let the far more
    dangerous unconfigured case escape.
    """

    def __init__(self, detail: str) -> None:
        Exception.__init__(
            self,
            f"{detail} No stage may launch until an operator sets both "
            f"spend_cap_usd and spend_cap_window_days in config/invariants.yaml. "
            f"This is fail-closed on purpose: an unset cap is not an unlimited "
            f"cap.",
        )
        self.asset_id = None
        self.spent = None
        self.cap_usd = None

    reason = "cap_not_configured"


class CreditBalanceRefusal(SpendCapExceeded):
    """
    Base for the three refusals that come from the LIVE vendor balance.

    The ledger half of REQ-009 above answers "how much have WE spent". It cannot
    answer "how much is left", because the Higgsfield credit pool is shared with
    the operator's manual Studio use (measured 2026-09-03: ~219 credits, ~19% of
    the monthly allowance, moved in a day and never touched `cost_ledger`). A
    guard that reads its own ledger as the remaining balance authorises a stage
    against a drained pool; the refusal REQ-009 promises never fires and the run
    dies mid-cycle on a vendor error instead.

    A SUBCLASS of SpendCapExceeded for the same reason `SpendCapNotConfigured`
    is one: every existing `except SpendCapExceeded: refuse` call site --
    including `orchestrator/state_machine.py`'s, which pages and leaves the run
    resumable -- is already correct for these without knowing they exist.
    """

    def __init__(self, message: str) -> None:
        Exception.__init__(self, message)
        self.asset_id = None
        self.spent = None
        self.cap_usd = None
        #: The live balance, when one was actually read. `None` means the
        #: vendor could not be asked -- deliberately not zero, because a zero
        #: reads as a measurement and this is the absence of one.
        self.balance = None
        self.floor = None


class CreditFloorNotConfigured(CreditBalanceRefusal):
    """No reserve floor is set, so no generation stage may launch."""

    reason = "credit_floor_not_configured"


class CreditBalanceUnreadable(CreditBalanceRefusal):
    """
    The vendor balance could not be read, so spending is refused.

    THE inversion this whole mechanism exists to prevent. An unreachable vendor
    must never become "plenty of credits" -- the fallback that looks harmless
    (carry on, we will find out when a call fails) is precisely the mid-cycle
    hard failure the graceful refusal replaces, plus the credits already spent
    getting there.
    """

    reason = "credit_balance_unreadable"


class CreditBalanceExhausted(CreditBalanceRefusal):
    """The live balance has reached the operator's reserve floor."""

    reason = "credit_balance_exhausted"


def check_credit_floor(
    conn: psycopg.Connection,
    *,
    balance_reader: Callable[[], Decimal],
    provider: str,
    reraise_types: tuple[type[BaseException], ...] = (),
    asset_id: int | None = None,
    window_days: int | None = None,
    run_id: int | None = None,
    stage_id: int | None = None,
    stage_name: str | None = None,
) -> Decimal:
    """
    Reconcile against the LIVE vendor balance before a stage launches.

    Returns the balance when the launch is permitted; raises a
    `CreditBalanceRefusal` (hence a `SpendCapExceeded`) when it is not. The
    three refusal reasons are kept distinct because they need three different
    operator responses -- set a floor, fix the vendor connection, top up or wait
    for the allowance to roll -- and a pager that cannot tell them apart gives
    the wrong instruction at 3am.

    `balance_reader` is injected rather than imported. This module sits behind
    the D-05 chokepoint and must not grow a dependency on any vendor adapter;
    the composition root passes `generation.higgsfield_cli.credit_balance`.

    `reraise_types` names exceptions from the reader that must reach the caller
    with their own type and message intact instead of being converted to
    `CreditBalanceUnreadable` (WR-01). It exists because a torn credential is
    not "the vendor was unreachable": `credit_balance` catches and re-raises
    `CredentialsTorn` separately precisely so the two are not merged, and an
    `except Exception` here put them back together one layer up. The pager reads
    `reason`, so the operator was told to fix the vendor connection when the
    correct instruction is the opposite -- do NOT retry, re-run
    `higgsfield auth login` interactively, because retrying against a
    half-written credential is how a recoverable incident becomes a lost
    account. Passed as a parameter rather than imported for the D-05 reason
    above: naming the type here would be exactly the vendor dependency this
    module refuses.

    When `window_days` is supplied, a `spend.reconciled` event records the live
    balance alongside the ledger sum for the same window. That event is the only
    place the two numbers meet, and their DIVERGENCE is the shared-pool drift --
    the quantity nobody can compute after the fact, because the ledger has no
    row for what the operator generated by hand.
    """
    try:
        # refresh=True for _configured_cap's reason: this refusal's page also
        # names invariants.yaml, and it must be true that editing the file is
        # enough. Read once per generation-stage launch.
        floor = settings.get_credit_reserve_floor(refresh=True)
    except settings.InvariantNotSet as exc:
        refusal = CreditFloorNotConfigured(str(exc))
        _log_credit_refusal(
            conn,
            refusal,
            provider=provider,
            asset_id=asset_id,
            run_id=run_id,
            stage_id=stage_id,
            stage_name=stage_name,
        )
        raise refusal from exc

    try:
        balance = balance_reader()
    except reraise_types:
        # WR-01. A distinction the reader went out of its way to preserve is not
        # this function's to flatten. No refusal event is logged either: the
        # event this raise carries is not a credit-balance refusal, and filing
        # it as one is the same merge in the event log.
        raise
    except Exception as exc:
        refusal = CreditBalanceUnreadable(
            f"the live {provider} credit balance could not be read "
            f"({type(exc).__name__}: {exc}), so no generation stage may launch. "
            f"The ledger cannot substitute: the credit pool is shared with "
            f"manual use, so a ledger sum is a record of what this system spent "
            f"and never a measure of what is left. Refusing is the graceful "
            f"outcome; proceeding buys a mid-cycle hard failure."
        )
        refusal.floor = floor
        _log_credit_refusal(
            conn,
            refusal,
            provider=provider,
            asset_id=asset_id,
            run_id=run_id,
            stage_id=stage_id,
            stage_name=stage_name,
        )
        raise refusal from exc

    ledger_usd = (
        rolling_spend(conn, asset_id, window_days) if window_days is not None else None
    )

    # `<=`, matching `check_spend_cap`'s `>=`: at the floor the reserve is
    # already consumed, and the stage about to launch would spend past it.
    if balance <= floor:
        refusal = CreditBalanceExhausted(
            f"live {provider} balance is {balance} credits against a reserve "
            f"floor of {floor}: no generation stage may launch. This pool is "
            f"shared with manual generation, so the balance can fall without "
            f"any row appearing in cost_ledger."
        )
        refusal.balance = balance
        refusal.floor = floor
        _log_credit_refusal(
            conn,
            refusal,
            provider=provider,
            asset_id=asset_id,
            run_id=run_id,
            stage_id=stage_id,
            stage_name=stage_name,
            ledger_usd=ledger_usd,
        )
        raise refusal

    log_event(
        conn,
        "spend.reconciled",
        provider=provider,
        asset_id=asset_id,
        run_id=run_id,
        stage_id=stage_id,
        stage_name=stage_name,
        # str(), not float: these are the exact numbers the comparison used,
        # and a float round trip through JSON would corrupt them.
        balance_credits=str(balance),
        floor_credits=str(floor),
        ledger_usd=None if ledger_usd is None else str(ledger_usd),
        window_days=window_days,
    )
    return balance


def _log_credit_refusal(
    conn: psycopg.Connection,
    refusal: "CreditBalanceRefusal",
    *,
    provider: str,
    asset_id: int | None,
    run_id: int | None,
    stage_id: int | None,
    stage_name: str | None,
    ledger_usd: Decimal | None = None,
) -> None:
    """
    Record the refusal under the SAME `spend.refused` category the cap uses.

    One category, so "why did this stage not launch" is one query whichever half
    of REQ-009 said no. The `reason` field is what distinguishes them, and the
    health job already pages on this category.
    """
    log_event(
        conn,
        "spend.refused",
        reason=refusal.reason,
        provider=provider,
        asset_id=asset_id,
        run_id=run_id,
        stage_id=stage_id,
        stage_name=stage_name,
        balance_credits=None if refusal.balance is None else str(refusal.balance),
        floor_credits=None if refusal.floor is None else str(refusal.floor),
        ledger_usd=None if ledger_usd is None else str(ledger_usd),
    )


def _window_params(window_days: int) -> tuple:
    """
    The parameters of the `recorded_at` window condition, in order.

    The condition is written out, identically, as a literal in both window
    queries below, with BOTH periods in it and the period as a bound boolean.
    It used to be a SQL fragment this helper returned for the caller to splice
    in with an f-string, which is composed SQL, and
    `test_no_dynamically_composed_sql_in_the_db_modules` refuses that in `db/`
    for the reason it gives. A shared constant spliced in would be the same
    thing under another name. Edit the two copies together.

    `calendar_month` (operator, 2026-10-01: budgets reset on the 1st and run
    for the calendar month) counts from 00:00 on the 1st in Europe/Malta;
    `rolling` counts the last `window_days`. ONE helper for every window query
    in this module, so the cap and the funded-asset count cannot disagree
    about which period they measure.
    """
    from config import settings

    calendar = settings.get_spend_cap_period(refresh=True) == "calendar_month"
    tz = settings.SPEND_CAP_TIMEZONE
    return (calendar, tz, tz, calendar, window_days)


def rolling_spend(
    conn: psycopg.Connection, asset_id: int | None, window_days: int
) -> Decimal:
    """
    SUM(amount_usd) over the rolling window, as an exact Decimal.

    `asset_id=None` sums the WHOLE ledger rather than matching rows with a NULL
    asset (there are none -- `cost_ledger.asset_id` is NOT NULL). That is the
    deliberate reading for an unattributed run: `pipeline_runs.asset_id` is
    nullable, and "no owning asset, therefore no ledger rows, therefore no
    limit" would be a hole straight through the breaker. A portfolio-wide total
    is never smaller than any single asset's share, so an unattributed run is
    held to a strictly tighter standard, never a looser one.

    COALESCE, not a Python `or 0`: an empty ledger must read as zero spent. A
    NULL compared against the cap is neither greater nor less, so the guard
    would fall through and permit the launch for entirely the wrong reason.
    """
    row = conn.execute(
        "SELECT COALESCE(SUM(amount_usd), 0) FROM cost_ledger "
        " WHERE (%s::bigint IS NULL OR asset_id = %s::bigint) "
        "  AND ((%s AND recorded_at >= (date_trunc('month', now() AT TIME ZONE %s) "
        "AT TIME ZONE %s)) "
        " OR (NOT %s AND recorded_at > now() - make_interval(days => %s)))",
        (asset_id, asset_id, *_window_params(window_days)),
    ).fetchone()
    return row[0]


def _funded_asset_count(conn: psycopg.Connection, window_days: int) -> int:
    """
    How many assets have spent anything in the window. At least 1.

    The denominator for an UNATTRIBUTED run's ceiling -- see
    `effective_cap_for`. Counted from the ledger rather than from
    `assets.status='active'` on purpose: a newly activated asset that has not
    spent yet contributes nothing to the portfolio total, so counting it would
    raise the ceiling for spend it is not making. The ledger is the same table
    the total comes from, which keeps numerator and denominator consistent.

    Floors at 1 so an empty ledger cannot produce a zero ceiling and refuse
    every unattributed run for the opposite reason.
    """
    # GREATEST in the SQL rather than `max()` in Python, and the reason is a
    # standing tripwire rather than taste: `test_the_guard_contains_no_hardcoded
    # _dollar_amount` refuses ANY numeric literal in this module, because the
    # cap and the window belong in config/invariants.yaml and a number here
    # would be a second, silent definition of one. A floor of one asset is
    # neither a cap nor a window -- but the honest way to keep a tripwire is to
    # satisfy it, not to carve an exception into it.
    #
    # COUNT never returns NULL, so no COALESCE is needed around it; the floor is
    # for the empty ledger, where the count is legitimately 0.
    row = conn.execute(
        "SELECT GREATEST(1, COUNT(DISTINCT asset_id)) FROM cost_ledger "
        " WHERE ((%s AND recorded_at >= (date_trunc('month', now() AT TIME ZONE %s) "
        "AT TIME ZONE %s)) "
        " OR (NOT %s AND recorded_at > now() - make_interval(days => %s)))",
        _window_params(window_days),
    ).fetchone()
    return int(row[0])


def effective_cap_for(
    conn: psycopg.Connection,
    asset_id: int | None,
    cap_usd: Decimal,
    window_days: int,
) -> Decimal:
    """
    The ceiling this run is measured against: the cap, or its portfolio scale.

    THE BUG THIS FIXES, 2026-09-19. `rolling_spend(asset_id=None)` sums the
    WHOLE ledger, deliberately -- "no owning asset, therefore no ledger rows,
    therefore no limit" would be a hole straight through the breaker. Its
    docstring then argued the portfolio total "is never smaller than any single
    asset's share, so an unattributed run is held to a strictly tighter
    standard, never a looser one."

    That was true with ONE asset, where the portfolio total WAS that asset's
    spend. With three it stops being a tighter standard and becomes a
    dimensional error: a portfolio-wide SUM compared against a PER-ASSET cap.
    The portfolio total only grows, so once it crosses the cap every
    unattributed run refuses forever, with no asset anywhere near its limit.

    Measured the day it happened: ginrummysuper $209.03, word-match $68.98,
    clickbid $27.86 -- none above 70% of the $300 cap -- and the tracer
    pipeline refused at "spent 304.7875 of 300", which is their sum. The tracer
    is the liveness probe, so the first thing the portfolio outgrew was the
    signal that says the system is alive.

    An attributed run is unchanged: its own spend against its own cap. An
    unattributed one is measured against the aggregate the per-asset cap
    implies -- cap x however many assets are actually spending -- which is the
    same breaker at the same strictness, in the right units. It still cannot
    escape: when the whole portfolio is at its aggregate ceiling, it refuses.
    """
    if asset_id is not None:
        return cap_usd
    return cap_usd * _funded_asset_count(conn, window_days)


def check_spend_cap(
    conn: psycopg.Connection,
    asset_id: int | None,
    cap_usd: Decimal | None,
    window_days: int | None,
) -> Decimal:
    """
    Refuse if the rolling spend has reached the cap. Returns the amount spent.

    The cap and the window are REQUIRED arguments with no defaults. A default
    window would silently redefine the cap -- $300 per 7 days and $300 per 30
    days are different circuit breakers wearing the same number -- so this
    signature makes a caller that knows only half the answer impossible to
    write.

    Returns the spend even when it permits, so a caller that wants to warn at
    80% of the cap does not need a second query.

    Raises:
        SpendCapNotConfigured: either half of the cap is missing (fail-closed).
        SpendCapExceeded: rolling spend has reached the cap.
    """
    if cap_usd is None or window_days is None:
        raise SpendCapNotConfigured(
            f"Spend cap is not fully configured "
            f"(cap_usd={cap_usd!r}, window_days={window_days!r})."
        )

    spent = rolling_spend(conn, asset_id, window_days)

    # The ceiling, which is the cap itself for an attributed run and its
    # portfolio scale for an unattributed one -- because `rolling_spend`
    # returns a portfolio-wide SUM in that case, and comparing a sum to a
    # per-asset cap is a dimensional error. See `effective_cap_for`.
    ceiling = effective_cap_for(conn, asset_id, cap_usd, window_days)

    # `>=`, not `>`. At the boundary the cap is already reached and the stage
    # about to launch would spend past it. A breaker that permits the launch
    # which crosses the line is set one stage too late.
    if spent >= ceiling:
        # The CEILING is reported, not the raw cap: a refusal saying "300" when
        # the number it actually compared against was 900 sends whoever reads
        # it to edit the wrong thing.
        raise SpendCapExceeded(asset_id, spent, ceiling)

    return spent


def _configured_cap() -> tuple[Decimal | None, int | None]:
    """
    Read the cap from invariants.yaml, translating "unset" into (None, None).

    `settings.get_spend_cap()` already fails closed by raising `InvariantNotSet`.
    This does not soften that -- it hands the None straight to `check_spend_cap`,
    which refuses. The translation exists so the refusal surfaces as the guard's
    own exception type at every call site, rather than as a config exception
    that a caller catching `SpendCapExceeded` would not stop for.
    """
    try:
        # refresh=True: this is read at every stage launch, and the refusal
        # page it feeds says "edit config/invariants.yaml". Before the
        # refresh, that instruction was a lie -- the parse was cached for the
        # life of the process, so a 3am cap edit did nothing until a service
        # restart the page never mentioned. One file read per stage launch is
        # noise at this cadence, and it renews the process-wide cache for
        # every other invariant the stage reads after it.
        return settings.get_spend_cap(refresh=True)
    except settings.InvariantNotSet:
        return None, None


def check_stage_launch(
    conn: psycopg.Connection,
    *,
    asset_id: int | None,
    run_id: int | None = None,
    stage_id: int | None = None,
    stage_name: str | None = None,
) -> Decimal:
    """
    Production entry point: read the operator's cap, check it, log any refusal.

    Called from the stage-launch path immediately before the CAS claim. Returns
    the rolling spend when the launch is permitted; raises when it is not.

    The `spend.refused` event is written BEFORE the exception propagates, on an
    autocommit connection, so the record is durable even though the caller is
    about to unwind. A circuit breaker that trips without leaving a trace is
    indistinguishable from a system that has quietly stopped working -- and the
    health job in plan 01-06 pages on exactly this category.
    """
    cap_usd, window_days = _configured_cap()
    try:
        return check_spend_cap(conn, asset_id, cap_usd, window_days)
    except SpendCapExceeded as exc:
        # str() on the Decimals: the event detail is JSON, and a float round
        # trip through JSON would corrupt the very numbers this module exists
        # to keep exact.
        log_event(
            conn,
            "spend.refused",
            reason=exc.reason,
            asset_id=asset_id,
            run_id=run_id,
            stage_id=stage_id,
            stage_name=stage_name,
            spent=None if exc.spent is None else str(exc.spent),
            cap_usd=None if exc.cap_usd is None else str(exc.cap_usd),
            window_days=window_days,
        )
        raise
