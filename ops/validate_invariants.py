"""
Config validation for `config/invariants.yaml` — the tool Stage 1.4 of
`OPERATOR-ACTIONS-v2` blocks Stage 2 on.

    .venv\\Scripts\\python.exe -m ops.validate_invariants

WHY THIS EXISTS. `config/invariants.yaml` is human-edited (REQ-008), and Stage 2
has the operator hand-set 12 fail-closed keys including a three-level nest
(`autonomy_graduation`) and a per-KPI dict (`evidence_thresholds`). A tab, a
quoted `"0.80"`, or a mis-indented `nano:` would otherwise be discovered by a
background cadence failing quietly at 3am. This runs every governance getter,
prints `key -> value -> type`, type-checks, and EXITS NON-ZERO if anything still
refuses -- so the operator confirms the edit resolves before a cadence depends
on it.

It reads through the SAME getters production uses (with `refresh=True` so it sees
the file on disk, not a cached value), so "the validator passed" means "the
getters production calls will resolve", not "the YAML parsed". A getter that
raises `InvariantNotSet` is reported as STILL REFUSING and fails the run.

Read-only. It never writes the file or the database.
"""

from __future__ import annotations

import sys
from typing import Any, Callable

from config import settings
from config.settings import InvariantNotSet

#: Every governance getter Stage 2 governs, with the type its resolved value
#: must have. `evidence_precision` is handled separately because it takes a KPI.
#: The already-set keys (exploration_floor, competitor_median_min_n,
#: higgsfield_credit_reserve_floor) are included so the tool reports the WHOLE
#: governance surface, not only the still-null half.
_GETTERS: tuple[tuple[str, Callable[[], Any], type | tuple[type, ...]], ...] = (
    ("spend_cap_usd + window", lambda: settings.get_spend_cap(refresh=True), tuple),
    ("exploration_floor", settings.get_exploration_floor, float),
    ("higgsfield_credit_usd_rate", settings.get_higgsfield_credit_usd_rate, object),
    ("higgsfield_credit_reserve_floor", lambda: settings.get_credit_reserve_floor(refresh=True), object),
    ("competitor_median_min_n", settings.get_competitor_median_min_n, int),
    ("pairwise_correlation_ceiling", settings.get_pairwise_correlation_ceiling, float),
    ("pooling_shrinkage_k", settings.get_pooling_shrinkage_k, (int, float)),
    ("step_change_freeze_cycles", settings.get_step_change_freeze_cycles, int),
    ("step_change_sensitivity", settings.get_step_change_sensitivity, (int, float)),
    ("competitor_prior_weight", settings.get_competitor_prior_weight, (int, float)),
    ("account_tier_boundaries", settings.get_account_tier_boundaries, dict),
    ("playbook_rule_threshold", settings.get_playbook_rule_threshold, float),
    ("persona_tuning_requires_calibration", settings.get_persona_tuning_permission, bool),
    ("persona_calibration_improvement_threshold", settings.get_persona_calibration_improvement_threshold, float),
    ("autonomy_graduation", settings.get_autonomy_graduation_thresholds, object),
)


#: Getters whose VALUE is never printed -- only whether it resolved.
#:
#: REQ-028's bar is the one governance number an agent must not be able to read
#: off a tool's output. Everything else here is a constraint the system operates
#: under; this one is the score an agent would be graded against to be handed
#: more autonomy, and a printed copy of it is a printed copy of the target.
#: `tests/test_invariants_guard.py::test_the_graduation_bar_is_read_from_
#: exactly_one_module` is what forced the question, and this is the answer: the
#: tool needs to know the getter RESOLVES and returns the right type, which is
#: its whole job. It does not need to say what the numbers are, and an operator
#: who wants them reads `config/invariants.yaml`, where they live.
_VALUE_WITHHELD = frozenset({"autonomy_graduation"})


def _check_evidence_precision(problems: list[str]) -> None:
    """`evidence_thresholds` resolves per KPI, so each is checked by name."""
    from agents.hypotheses import KPI_VOCABULARY

    for kpi in KPI_VOCABULARY:
        try:
            value = settings.get_evidence_precision(kpi)
        except InvariantNotSet as exc:
            problems.append(f"evidence_thresholds[{kpi}]")
            print(f"  REFUSES  evidence_thresholds[{kpi}] -> {type(exc).__name__}: {exc}")
        else:
            print(f"  ok       evidence_thresholds[{kpi}] -> {value!r} ({type(value).__name__})")


def validate() -> int:
    """Run every getter; return the process exit code (0 = all resolve)."""
    # Fail loudly on a parse error before touching a getter.
    try:
        settings.load_invariants(refresh=True)
    except Exception as exc:  # noqa: BLE001 -- any parse/IO error is a hard stop
        print(f"FATAL: config/invariants.yaml did not load: {type(exc).__name__}: {exc}")
        return 2

    print("Governance getters (via refresh=True, reading the file on disk):")
    problems: list[str] = []
    type_problems: list[str] = []
    for name, getter, expected in _GETTERS:
        try:
            value = getter()
        except InvariantNotSet as exc:
            problems.append(name)
            print(f"  REFUSES  {name} -> {type(exc).__name__}: {exc}")
            continue
        type_ok = expected is object or isinstance(value, expected)
        flag = "ok      " if type_ok else "TYPE?   "
        shown = (
            "<set; value withheld -- see config/invariants.yaml>"
            if name in _VALUE_WITHHELD
            else repr(value)
        )
        print(f"  {flag} {name} -> {shown} ({type(value).__name__})")
        if not type_ok:
            type_problems.append(f"{name}: got {type(value).__name__}, expected {expected}")

    _check_evidence_precision(problems)

    print()
    if problems:
        print(f"STILL REFUSING ({len(problems)}): {', '.join(problems)}")
        print("These are the fail-closed keys an operator must set (Stage 2). A "
              "cadence that consults one of them will refuse until it is set.")
    if type_problems:
        print("TYPE MISMATCHES (a value set to the wrong kind -- e.g. a quoted "
              "number, so a float arrived as a str):")
        for tp in type_problems:
            print(f"  - {tp}")

    if not problems and not type_problems:
        print("All governance getters resolve with the right type. "
              "config/invariants.yaml is ratified and consumable.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(validate())
