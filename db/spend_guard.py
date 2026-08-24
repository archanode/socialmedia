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
"""

from __future__ import annotations

from decimal import Decimal

import psycopg

from config import settings
from db.client import log_event

__all__ = [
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
        """
        SELECT COALESCE(SUM(amount_usd), 0)
          FROM cost_ledger
         WHERE (%s::bigint IS NULL OR asset_id = %s::bigint)
           AND recorded_at > now() - make_interval(days => %s)
        """,
        (asset_id, asset_id, window_days),
    ).fetchone()
    return row[0]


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

    # `>=`, not `>`. At the boundary the cap is already reached and the stage
    # about to launch would spend past it. A breaker that permits the launch
    # which crosses the line is set one stage too late.
    if spent >= cap_usd:
        raise SpendCapExceeded(asset_id, spent, cap_usd)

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
        return settings.get_spend_cap()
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
