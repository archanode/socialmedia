"""
The strategy cascade package, and the two writers its modules share.

Why anything at all lives in a package `__init__`
--------------------------------------------------
Two things in this package are needed by more than one of its modules, and both
are the kind of thing that goes wrong when it exists twice:

  * the REQ-009 ledger shape -- check the cap, RESERVE a documented bound
    BEFORE the model call, reconcile against the measured cost afterwards, and
    record an unmeasured cost as an ABSENCE. 04-VERIFICATION measured what
    happens when a call site re-derives this instead of reusing it: `research/
    tagging.py` ledgered $0.0050 for a call the SDK refused at $0.10, so
    REQ-009's rolling-sum breaker was reading a number at least 20x too small.
    Three call sites in this package spend money; one implementation.

  * the `strategies` INSERT, because `version` and `parent_version_id` are the
    cascade's chain. A second writer that computed `version` its own way would
    produce two rows claiming to be version 3 of the same level, and the
    recursive walk up `parent_version_id` would then have two answers.

This module deliberately imports NONE of its own submodules. `cmo.py`,
`cascade.py` and `allocator.py` all import from here, so an import back down
would be a cycle.
"""

from __future__ import annotations

import dataclasses
import json
from decimal import Decimal
from typing import Any, Callable

from config import settings
from db.client import log_event
from db.spend_guard import check_spend_cap

__all__ = [
    "LedgerReservation",
    "StrategyRow",
    "insert_strategy",
    "next_version",
    "reserve_model_call",
    "settle_reservation",
]


@dataclasses.dataclass
class LedgerReservation:
    """
    One `cost_ledger` row written before a model call, awaiting reconciliation.

    `measured_usd` stays `None` until the SDK reports a cost. `reported` is a
    separate flag rather than being inferred from `measured_usd is None`,
    because "the SDK told us the cost was None" and "the SDK never told us
    anything" are different facts and only one of them is worth an event
    saying the reservation stands.
    """

    ledger_id: int
    ref_id: str
    agent_role: str
    reserved_usd: Decimal
    measured_usd: Decimal | None = None
    reported: bool = False


def reserve_model_call(
    conn: Any,
    *,
    asset_id: int,
    agent_role: str,
    ref_id: str,
    reserved_usd: Decimal,
) -> LedgerReservation:
    """
    Fail closed on the spend cap, then write the reservation. Before the call.

    What goes in is the per-call CEILING, because at this instant it is the only
    figure about this call that is known to be true: the SDK is handed the same
    number as `max_budget_usd` and refuses past it, so the eventual cost is
    bounded above by what is written here. `settle_reservation` replaces it with
    the measurement. Between the two the ledger reads HIGH, never low, and
    REQ-009's breaker is only a breaker if it errs in that direction.

    Raises `SpendCapExceeded`/`SpendCapNotConfigured` before writing anything.
    There is no proceed-anyway branch.
    """
    cap_usd, window_days = settings.get_spend_cap()
    check_spend_cap(conn, asset_id, cap_usd, window_days)

    ledger_id = conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, 'anthropic', 'llm', %s, %s) RETURNING id",
        (asset_id, agent_role, reserved_usd, ref_id),
    ).fetchone()[0]

    return LedgerReservation(
        ledger_id=int(ledger_id),
        ref_id=ref_id,
        agent_role=agent_role,
        reserved_usd=reserved_usd,
    )


def cost_sink_for(
    conn: Any, reservation: LedgerReservation
) -> Callable[[Any], None]:
    """
    The `on_cost` callback that reconciles one reservation.

    Reconciles from INSIDE the call rather than after it: the sink fires while
    the SDK driver is still on the stack, so a call that reports a cost and THEN
    fails -- which is exactly what a budget refusal does -- still leaves the
    measurement on the row.

    A reported `None` updates nothing. The reservation STANDS at its ceiling,
    because a measurement that did not happen and a measurement of nothing are
    different facts and only one of them is safe to sum. `db/spend_guard.py`'s
    `refusal.balance` leaves None for the same reason.
    """

    def sink(amount_usd: Any) -> None:
        reservation.reported = True
        if amount_usd is None:
            return
        measured = Decimal(str(amount_usd))
        reservation.measured_usd = measured
        conn.execute(
            "UPDATE cost_ledger SET amount_usd = %s WHERE id = %s",
            (measured, reservation.ledger_id),
        )

    return sink


def settle_reservation(
    conn: Any, reservation: LedgerReservation, **context: Any
) -> None:
    """
    Record what the call actually cost, or that nothing measured it, or that
    there was nothing to measure.

    THREE OUTCOMES, not two, and the third was added 2026-09-14 after the second
    was found absorbing it:

      * MEASURED -- the SDK reported a cost. The row already holds it.
      * UNMEASURED -- a `ResultMessage` arrived but carried no cost. The call
        HAPPENED, so the reservation stands at its ceiling: a measurement that
        did not happen and a measurement of nothing are different facts, and
        only one of them is safe to sum.
      * RELEASED -- no `ResultMessage` ever arrived, so no exchange completed
        and nothing was billed. The row is zeroed. Holding a ceiling here
        charges an asset for work that did not occur.

    Every branch writes an event rather than staying silent. Those events are
    the only thing standing between "no measurement was available" and "a
    plausible constant was quietly substituted", and the second is the defect
    this whole shape exists to prevent.
    """
    if reservation.measured_usd is None:
        # NO RESULTMESSAGE EVER ARRIVED, so no exchange completed and nothing
        # was billed. Release the reservation instead of leaving the ceiling
        # standing against the asset.
        #
        # `reported` is the reliable discriminator and it is already exact.
        # `orchestrator/agent_stage.py` invokes `on_cost` the moment a
        # `ResultMessage` exists -- deliberately BEFORE the failure branches, so
        # a budget refusal or an error subtype still reports. The only paths
        # that leave `reported` False are the ones that raise before any
        # ResultMessage: a transport error, an auth or credit refusal, the
        # 600s hang timeout. Its own comment says so: "No `ResultMessage` ever
        # arrived, so `on_cost` is deliberately NOT invoked -- there is nothing
        # measured to report."
        #
        # WHY THIS IS NOT A WEAKENING OF THE ERR-HIGH RULE. `reserve_model_call`
        # argues the ledger must read HIGH rather than low, and that stands for
        # every call that HAPPENED. This is the case where none did. Charging
        # for it is not conservatism, it is a phantom, and phantoms compound in
        # one direction: on 2026-09-14 a single Fable call refused with "out of
        # usage credits" left $2.00 against word-match -- 21% of that asset's
        # entire ledger, for zero tokens.
        #
        # And the compounding is the real hazard, not the $2. A sustained model
        # outage reserves the full ceiling per attempt while consuming nothing,
        # exhausts the monthly cap on calls that never ran, and then REQ-009's
        # breaker keeps refusing every stage AFTER the outage clears. The
        # failure sustains itself, and no operator watching spend would see a
        # cause, because there is none to see.
        #
        # THE RESIDUAL RISK, stated rather than hidden: a crash mid-stream after
        # tokens were consumed also leaves `reported` False, and this releases
        # that too. The exposure is bounded by one partial call, against a
        # failure mode that can drain a whole month.
        #
        # The row is ZEROED, never deleted. `ref_id` and `agent_role` survive,
        # so "this call was attempted and cost nothing" stays visible and
        # auditable -- deleting it would make an attempt that failed
        # indistinguishable from one that never happened.
        if not reservation.reported:
            conn.execute(
                "UPDATE cost_ledger SET amount_usd = 0 WHERE id = %s",
                (reservation.ledger_id,),
            )
            log_event(
                conn,
                "strategy.model_cost_released",
                agent_role=reservation.agent_role,
                ref_id=reservation.ref_id,
                released_usd=str(reservation.reserved_usd),
                why=(
                    "no ResultMessage arrived, so no exchange completed and "
                    "nothing was billed"
                ),
                **context,
            )
            return
        log_event(
            conn,
            "strategy.model_cost_unmeasured",
            agent_role=reservation.agent_role,
            ref_id=reservation.ref_id,
            reserved_usd=str(reservation.reserved_usd),
            sdk_reported=reservation.reported,
            **context,
        )
        return
    log_event(
        conn,
        "strategy.model_cost_measured",
        agent_role=reservation.agent_role,
        ref_id=reservation.ref_id,
        reserved_usd=str(reservation.reserved_usd),
        measured_usd=str(reservation.measured_usd),
        **context,
    )


@dataclasses.dataclass(frozen=True)
class StrategyRow:
    """One committed `strategies` row, as the cascade reads it back."""

    id: int
    asset_id: int
    channel_id: int | None
    level: str
    version: int
    status: str
    constraints: dict[str, Any]
    hypotheses: list[dict[str, Any]]
    created_by_agent: str
    parent_version_id: int | None

    #: Which `pipeline_runs` row wrote this one (migration 010). `None` for a
    #: row written outside a run, and for every row written before that
    #: migration. Last, with a default, so the many existing constructions of
    #: this record stay valid -- a resume key is not something a reader of a
    #: strategy needs, only something the stage body that might rewrite it does.
    run_id: int | None = None


def next_version(
    conn: Any, *, asset_id: int, level: str, channel_id: int | None
) -> int:
    """
    The next `version` for one (asset, level, channel) lineage.

    `IS NOT DISTINCT FROM` rather than `=` for `channel_id`: portfolio and asset
    rows carry NULL there, and `NULL = NULL` is NULL, so an equality predicate
    would match nothing and every portfolio strategy would forever be version 1.

    What this function does NOT guarantee, checked while fixing UF-2
    -----------------------------------------------------------------
    `activate_strategy` had a compare-and-swap whose rowcount it discarded, so
    a lost race reported success. This function was checked for the same shape
    and does NOT have it: there is no UPDATE here, and `insert_strategy`
    consumes its INSERT's `RETURNING id` rather than throwing it away.

    It has a DIFFERENT and unfixed weakness, and it is written here rather than
    left implied. This is a read (`MAX(version) + 1`) followed by an INSERT in
    `insert_strategy`, on an autocommit connection, with NO unique index on
    `(asset_id, level, channel_id, version)` -- verified against
    `db/migrations/`, where the only unique index outside the primary keys is
    `uq_competitor_posts_competitor_url`. So two concurrent writers for the
    same lineage can both read 2 and both write version 3, and the recursive
    `parent_version_id` walk would then have two answers. Nothing but serial
    execution prevents it today.

    The fix is a migration adding that index plus a partial unique index for
    "one active row per level" (05-REVIEW WR-10), not a code change here, and
    it is deliberately NOT bundled into the UF-2 fix: adding a unique index to
    a table that may already hold a duplicate is its own operation with its own
    failure mode, and hiding it inside a rowcount fix would be the wrong place
    to discover that.
    """
    row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 FROM strategies "
        "WHERE asset_id = %s AND level = %s "
        "AND channel_id IS NOT DISTINCT FROM %s",
        (asset_id, level, channel_id),
    ).fetchone()
    return int(row[0])


def _record_label_families(
    conn: Any, *, asset_id: int, constraints: Any, strategy_id: int
) -> None:
    """
    Store the SMM's declared hook/topic families (operator 2026-11-25).

    `constraints` has already been validated, so a family map here covers its
    labels exactly and names only closed-list families. A strategy without the
    maps (older prompt, or a non-channel level) writes nothing. An operator
    assignment is never overwritten; a disagreement is logged so it is seen.
    """
    vocabulary = constraints.get("vocabulary") if isinstance(constraints, dict) else None
    if not isinstance(vocabulary, dict):
        return
    from learning.families import SOURCE_SMM, write_family_assignments

    for key, column in (("hook_family", "hook_type"), ("topic_family", "topic_cluster")):
        declared = vocabulary.get(key)
        if not isinstance(declared, dict) or not declared:
            continue
        outcome = write_family_assignments(
            conn, asset_id=asset_id, attribute=column,
            assignments={str(k): str(v) for k, v in declared.items()},
            source=SOURCE_SMM,
        )
        if outcome["written"] or outcome["kept_operator"]:
            log_event(
                conn,
                "strategy.label_families_written",
                strategy_id=strategy_id,
                asset_id=asset_id,
                attribute=column,
                written=outcome["written"],
                kept_operator_assignment=outcome["kept_operator"],
            )


def insert_strategy(
    conn: Any,
    *,
    asset_id: int,
    channel_id: int | None,
    level: str,
    output: Any,
    created_by_agent: str,
    evidence_refs: list[int] | tuple[int, ...] = (),
    parent_version_id: int | None = None,
    status: str = "draft",
    run_id: int | None = None,
) -> StrategyRow:
    """
    Write one `strategies` row from a VALIDATED `StrategyOutput`.

    `output` has already been through `StrategyOutput` validation by the time it
    reaches here -- neither `run_agent_stage` nor `run_structured_call` can
    return an object that has not. That is what makes REQ-011's "rejected by the
    schema, not by review" literally true at this line: there is no code path by
    which a narrative-only strategy arrives at this INSERT.

    `hypotheses_json` is built from `model_dump(mode="json")` rather than from
    the raw model response, so what lands in the database is the shape the
    schema accepted, not the shape the model happened to emit.

    `run_id` is the RESUME KEY (migration 010, CR-02). It is what lets a
    re-entered stage body ask "did I already write this level?" and get an
    answer about its OWN work rather than about the newest row -- which, days
    after a monthly cascade, is a different run's. Optional because this
    function is also reached from paths that have no run.
    """
    version = next_version(
        conn, asset_id=asset_id, level=level, channel_id=channel_id
    )
    dumped = output.model_dump(mode="json")
    constraints = dumped["constraints"]
    hypotheses = dumped["hypotheses"]

    strategy_id = conn.execute(
        "INSERT INTO strategies "
        "(asset_id, channel_id, level, version, parent_version_id, "
        " constraints_json, hypotheses_json, status, created_by_agent, "
        " evidence_refs, run_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (
            asset_id,
            channel_id,
            level,
            version,
            parent_version_id,
            json.dumps(constraints),
            json.dumps(hypotheses),
            status,
            created_by_agent,
            json.dumps(list(evidence_refs)),
            run_id,
        ),
    ).fetchone()[0]

    _record_label_families(conn, asset_id=asset_id, constraints=constraints,
                           strategy_id=int(strategy_id))

    log_event(
        conn,
        "strategy.row_written",
        strategy_id=int(strategy_id),
        asset_id=asset_id,
        channel_id=channel_id,
        level=level,
        version=version,
        created_by_agent=created_by_agent,
        hypotheses=len(hypotheses),
        evidence_refs=len(list(evidence_refs)),
        run_id=run_id,
    )

    return StrategyRow(
        id=int(strategy_id),
        asset_id=asset_id,
        channel_id=channel_id,
        level=level,
        version=version,
        status=status,
        constraints=constraints,
        hypotheses=hypotheses,
        created_by_agent=created_by_agent,
        parent_version_id=parent_version_id,
        run_id=run_id,
    )
