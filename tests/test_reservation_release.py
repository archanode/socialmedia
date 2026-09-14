"""
A call that never happened must not charge the asset.

MEASURED 2026-09-14. A single CMO call refused with "out of usage credits"
before any exchange completed, and left its full $2.00 ceiling in `cost_ledger`
against `word-match` -- 21% of that asset's entire spend, for zero tokens.

THE COMPOUNDING IS THE HAZARD, not the $2. A sustained model outage reserves the
full ceiling per attempt while consuming nothing, exhausts the monthly cap on
calls that never ran, and then REQ-009's breaker keeps refusing every stage
AFTER the outage clears. The failure sustains itself and presents no cause.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from strategy import (
    cost_sink_for,
    reserve_model_call,
    settle_reservation,
)


@pytest.fixture()
def asset(clean_b5_tables, db_conn):
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('reservation-test', 'Reservation Test', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    db_conn.commit()
    return asset_id


def _reserve(conn, asset_id, ref="strategy:cmo:1:1"):
    return reserve_model_call(
        conn,
        asset_id=asset_id,
        agent_role="cmo",
        ref_id=ref,
        reserved_usd=Decimal("2.00"),
    )


def _amount(conn, ledger_id):
    return conn.execute(
        "SELECT amount_usd FROM cost_ledger WHERE id = %s", (ledger_id,)
    ).fetchone()[0]


def _last_event(conn, category):
    return conn.execute(
        "SELECT detail FROM events WHERE category = %s ORDER BY id DESC LIMIT 1",
        (category,),
    ).fetchone()


def test_a_call_that_never_reported_is_released_not_charged(asset, db_conn):
    """
    The live case. No `ResultMessage` arrived, so `on_cost` was never invoked
    and `reported` stayed False -- which `orchestrator/agent_stage.py`
    guarantees means no exchange completed.
    """
    res = _reserve(db_conn, asset)
    assert _amount(db_conn, res.ledger_id) == Decimal("2.00")

    settle_reservation(db_conn, res)  # on_cost never fired
    db_conn.commit()

    assert _amount(db_conn, res.ledger_id) == Decimal("0")
    assert _last_event(db_conn, "strategy.model_cost_released") is not None


def test_the_row_is_zeroed_never_deleted(asset, db_conn):
    """
    "Attempted and cost nothing" and "never attempted" are different facts.
    Deleting the row would make them indistinguishable.
    """
    res = _reserve(db_conn, asset, ref="strategy:cmo:9:9")
    settle_reservation(db_conn, res)
    db_conn.commit()

    row = db_conn.execute(
        "SELECT agent_role, ref_id, amount_usd FROM cost_ledger WHERE id = %s",
        (res.ledger_id,),
    ).fetchone()
    assert row == ("cmo", "strategy:cmo:9:9", Decimal("0"))


def test_a_call_that_reported_None_KEEPS_its_ceiling(asset, db_conn):
    """
    THE DISTINCTION THIS FIX TURNS ON, and the half that must not change. A
    `ResultMessage` arrived carrying no cost: the call HAPPENED and we simply
    cannot price it. `reserve_model_call`'s err-high rule governs here -- a
    measurement that did not happen and a measurement of nothing are different
    facts, and only one of them is safe to sum.
    """
    res = _reserve(db_conn, asset, ref="strategy:cmo:2:2")
    cost_sink_for(db_conn, res)(None)  # ResultMessage arrived, no cost on it
    settle_reservation(db_conn, res)
    db_conn.commit()

    assert _amount(db_conn, res.ledger_id) == Decimal("2.00")
    assert _last_event(db_conn, "strategy.model_cost_unmeasured") is not None


def test_a_measured_call_keeps_its_measurement(asset, db_conn):
    res = _reserve(db_conn, asset, ref="strategy:cmo:3:3")
    cost_sink_for(db_conn, res)(0.4586)
    settle_reservation(db_conn, res)
    db_conn.commit()

    assert _amount(db_conn, res.ledger_id) == Decimal("0.4586")
    assert _last_event(db_conn, "strategy.model_cost_measured") is not None


def test_released_spend_stops_counting_toward_the_cap(asset, db_conn):
    """
    The point of the whole fix. `db.spend_guard.rolling_spend` sums the ledger,
    so a phantom reservation is indistinguishable from real spend to REQ-009's
    breaker -- which is how an outage that consumes nothing can exhaust a
    month's budget and keep refusing afterwards.
    """
    from db.spend_guard import rolling_spend

    for i in range(5):
        settle_reservation(db_conn, _reserve(db_conn, asset, ref=f"s:cmo:{i}:x"))
    db_conn.commit()

    assert rolling_spend(db_conn, asset, 30) == Decimal("0")


def test_five_failed_calls_would_otherwise_have_burned_ten_dollars(
    asset, db_conn
):
    """
    Same scenario, stated as the arithmetic that makes it urgent: at a $2.00
    ceiling, five refused calls is $10 of budget for zero tokens, and a real
    outage produces far more than five.
    """
    from db.spend_guard import rolling_spend

    reservations = [_reserve(db_conn, asset, ref=f"s:cmo:b{i}:x") for i in range(5)]
    db_conn.commit()
    assert rolling_spend(db_conn, asset, 30) == Decimal("10.00")

    for res in reservations:
        settle_reservation(db_conn, res)
    db_conn.commit()
    assert rolling_spend(db_conn, asset, 30) == Decimal("0")
