"""
Read-only accessors over config/invariants.yaml, plus process-level constants.

config/invariants.yaml is the immutable governance layer (Brief §B3/§B6). This
module is the ONLY thing that reads it, and it never writes it -- there is
deliberately no setter anywhere in this file. An agent that wants to change an
invariant has to go through a human editing the YAML, which is the entire point.

Fail-closed semantics are load-bearing: an unset cap raises rather than
returning None or infinity, so a missing value can never be mistaken for
"unlimited" by a caller that forgot to check.
"""

from __future__ import annotations

import math
import pathlib
from decimal import Decimal
from typing import Any

import yaml

CONFIG_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = CONFIG_DIR.parent
INVARIANTS_PATH = CONFIG_DIR / "invariants.yaml"
ASSETS_DIR = CONFIG_DIR / "assets"

# --- Process-level caps (REQ-009) -------------------------------------------
# Consumed by orchestrator/main.py, which exports them into the process
# environment as its very first action. They live here rather than in
# invariants.yaml because they are an engineering ceiling on subagent fan-out,
# not a governance decision the operator is expected to tune.
#
# Claude Code's own defaults are 3 (spawn depth) and 20 (concurrent subagents).
# These are tighter on purpose: this system's failure mode of interest is a
# runaway agent tree burning the spend cap, and nothing in the design needs a
# three-deep tree of twenty siblings.
SUBAGENT_SPAWN_DEPTH = 2
MAX_CONCURRENT_SUBAGENTS = 5

# Per-query ceiling handed to every ClaudeAgentOptions build (REQ-009). This is
# the SDK-level half of the spend control and it is a different instrument from
# the spend cap in invariants.yaml: the cap is a rolling-window circuit breaker
# the operator tunes, while this is a per-call ceiling that stops one looping
# agent from burning the whole window's budget before the breaker is next
# consulted. It lives here rather than in invariants.yaml because it is an
# engineering ceiling, not a governance decision -- same reasoning as the
# subagent caps above.
#
# There is deliberately no "unlimited" value. agents/options.py rejects a
# non-positive budget, so every query carries a real number.
DEFAULT_MAX_BUDGET_USD = 2.50


class InvariantNotSet(Exception):
    """
    A required invariant is null in invariants.yaml.

    Raised rather than returning a default, because every invariant in that file
    is a circuit breaker and a silently-defaulted circuit breaker is an absent
    one. Callers are expected to let this propagate and refuse the work.
    """


class CorrelationCeilingNotConfigured(InvariantNotSet):
    """
    `pairwise_correlation_ceiling` is null, so the REQ-021 audit cannot judge.

    A NAMED subclass rather than a bare `InvariantNotSet`, so a caller can tell
    "the operator has not chosen a correlation ceiling" apart from "the spend
    cap is unset" without matching on message text -- while every existing
    `except InvariantNotSet` handler keeps catching it, which is what makes the
    fail-closed behaviour uniform rather than a new special case.

    It lives here, beside the reader that raises it, because config/ cannot
    import strategy/. `strategy.correlation` re-exports it so the module that
    documents the audit also names its refusal.
    """


_cache: dict[str, Any] | None = None


def load_invariants(*, refresh: bool = False) -> dict[str, Any]:
    """Parse invariants.yaml. Cached; pass refresh=True to re-read from disk."""
    global _cache
    if _cache is None or refresh:
        with INVARIANTS_PATH.open("r", encoding="utf-8") as fh:
            # safe_load, never load: this file is trusted input today, but a
            # YAML parser that can construct arbitrary Python objects is not
            # something to leave switched on in a governance file's reader.
            parsed = yaml.safe_load(fh)
        if not isinstance(parsed, dict):
            raise ValueError(f"{INVARIANTS_PATH} did not parse to a mapping")
        _cache = parsed
    return _cache


def get_spend_cap() -> tuple[Decimal, int]:
    """
    Return (cap_usd, window_days) for the REQ-009 spend circuit breaker.

    Both come back together by design -- see the comment in invariants.yaml.
    A caller that reads only the amount and picks its own window has silently
    changed the cap.

    Raises InvariantNotSet if the operator has not set a cap (fail-closed).
    """
    inv = load_invariants()
    cap = inv.get("spend_cap_usd")
    window = inv.get("spend_cap_window_days")
    if cap is None:
        raise InvariantNotSet(
            "spend_cap_usd is null in config/invariants.yaml. Every stage launch "
            "is refused until an operator sets a number. This is fail-closed on "
            "purpose -- an unset cap is not an unlimited cap."
        )
    if window is None:
        raise InvariantNotSet(
            "spend_cap_window_days is null in config/invariants.yaml. A cap "
            "amount without a window is not a cap."
        )
    # str() first: float -> Decimal would inherit binary float error into money.
    return Decimal(str(cap)), int(window)


def get_exploration_floor() -> float:
    """Minimum exploration share. Fail-closed -- raises when unset."""
    value = load_invariants().get("exploration_floor")
    if value is None:
        raise InvariantNotSet(
            "exploration_floor is null in config/invariants.yaml."
        )
    return float(value)


def get_higgsfield_credit_usd_rate() -> Decimal:
    """
    USD per Higgsfield credit, for the REQ-009 ledger. Fail-closed -- raises.

    Same shape and the same reason as `get_spend_cap`: an unset rate is not a
    free generation. Without this number a generation cannot be priced, and a
    generation that cannot be priced must not run -- an unpriced call is one the
    spend breaker cannot see, which is the one failure mode REQ-009 exists to
    prevent.

    `Decimal(str(...))`, never `Decimal(float)`: this multiplies a credit count
    and lands in `cost_ledger.amount_usd`, a NUMERIC column that is summed over
    thousands of rows and compared against a threshold. Binary float error
    accumulates in exactly that operation, which is why the schema refuses
    DOUBLE PRECISION there and why the reader refuses it here.
    """
    value = load_invariants().get("higgsfield_credit_usd_rate")
    if value is None:
        raise InvariantNotSet(
            "higgsfield_credit_usd_rate is null in config/invariants.yaml. "
            "Generation is billed in credits, so without a conversion no "
            "generation call can write a cost_ledger row -- and a call the "
            "spend breaker cannot see is exactly what REQ-009 forbids. This is "
            "fail-closed on purpose."
        )
    rate = Decimal(str(value))
    if rate < 0:
        raise InvariantNotSet(
            f"higgsfield_credit_usd_rate is {value!r}. A negative rate would "
            f"credit the ledger back under the cap, which the cost_ledger CHECK "
            f"constraint already refuses at the database."
        )
    return rate


def get_credit_reserve_floor() -> Decimal:
    """
    Credit balance below which no generation stage may launch. Fail-closed.

    The companion to `get_spend_cap`, covering what that cap structurally
    cannot: the Higgsfield pool is SHARED with the operator's manual Studio use,
    so `cost_ledger` -- which only records calls this system makes -- is a
    record of attribution and never a measure of what remains. See the block
    comment in invariants.yaml and `generation_budget.shared_pool` in
    config/assets/ginrummysuper.yaml for the measurement this follows from.

    Raises `InvariantNotSet` when unset, and that refusal is the point: an
    unwritten reserve is not a zero reserve. Whether the headroom the operator
    keeps for hand use is per-asset or portfolio-wide is a governance decision,
    and a default here would make it silently.
    """
    value = load_invariants().get("higgsfield_credit_reserve_floor")
    if value is None:
        raise InvariantNotSet(
            "higgsfield_credit_reserve_floor is null in config/invariants.yaml. "
            "No generation stage may launch until an operator sets a number. "
            "This is fail-closed for the same reason spend_cap_usd is: the "
            "credit pool is shared with manual Studio use, so an unset reserve "
            "is not an unlimited one."
        )
    floor = Decimal(str(value))
    if floor < 0:
        raise InvariantNotSet(
            f"higgsfield_credit_reserve_floor is {value!r}. A negative reserve "
            f"is a floor that can never be reached, i.e. no floor at all."
        )
    return floor


def generation_trigger_enabled() -> bool:
    """
    Whether the scheduler registers a recurring `generation` trigger.

    Absent or null reads as FALSE, and this is the one invariant reader that
    does not raise when unset -- deliberately, because here the missing value
    and the safe value are the same thing. Everywhere else in this file an
    unset invariant is a missing circuit breaker, so raising IS the safe
    direction; here an unset flag means "no unattended spend on a cadence
    nobody chose", which is already what a refusal would achieve. Raising
    would only mean a scheduler that cannot start.
    """
    return bool(load_invariants().get("generation_trigger_enabled") or False)


def get_competitor_median_min_n() -> int:
    """
    Minimum in-window posts before a competitor's median is a usable denominator.

    Fail-closed, and the shape is `get_credit_reserve_floor`'s exactly. The
    parallel is not stylistic: both guard a computation whose output looks
    identical whether or not the guard was consulted. An outlier score computed
    against a two-post "median" is a float with decimal places, indistinguishable
    on sight from one computed against thirty posts, and it is the kind of wrong
    that propagates -- into a strategy, into a playbook posterior, into whatever
    reads the playbook next.

    Raises `InvariantNotSet` when unset, and 04-01 ships it UNSET on purpose.
    04-RESEARCH suggests ~10 and flags it as Assumption A2 in the same breath:
    the brief's 5-10 floor was for trusting a PATTERN, never for a median
    denominator, so the number is borrowed rather than sourced. Defaulting to it
    here -- or letting a test default it -- would launder somebody's reasonable
    guess into a governance constant, which is precisely the `[M]`-into-fact
    failure this project is most likely to die of.
    """
    value = load_invariants().get("competitor_median_min_n")
    if value is None:
        raise InvariantNotSet(
            "competitor_median_min_n is null in config/invariants.yaml. Outlier "
            "scoring is refused until an operator sets a number. This is "
            "fail-closed on purpose: an unset floor is not a floor of one, and a "
            "median over two posts still returns a confident-looking number."
        )
    floor = int(value)
    if floor < 1:
        raise InvariantNotSet(
            f"competitor_median_min_n is {value!r}. A floor below one post is a "
            f"floor nothing can fail, i.e. no floor at all."
        )
    return floor


def get_pairwise_correlation_ceiling() -> float:
    """
    Highest pairwise Cramer's V the calendar design may show (REQ-021).

    Fail-closed, and the shape is `get_competitor_median_min_n`'s exactly --
    for a sharper version of the same reason. That one guards a number the
    brief at least discussed; this one guards a number NOTHING in this project
    has ever defined. The roadmap's criterion 5 says correlation "stays below
    the defined ceiling", and no ceiling is defined in REQUIREMENTS.md, in the
    roadmap, or in invariants.yaml. 05-RESEARCH proposes 0.3 and labels it
    Assumption A1 in the same sentence: a general-statistics convention, not a
    project decision.

    So the null is not an oversight to be tidied up with a sensible default. It
    is the honest state of the question, and defaulting it -- here, or in a
    test that omits the argument -- would manufacture the governance decision
    instead of surfacing it.

    Raises `CorrelationCeilingNotConfigured`, which subclasses `InvariantNotSet`
    so every handler already written for a missing invariant keeps working.
    """
    value = load_invariants().get("pairwise_correlation_ceiling")
    if value is None:
        raise CorrelationCeilingNotConfigured(
            "pairwise_correlation_ceiling is null in config/invariants.yaml. "
            "The calendar correlation audit is refused until an operator sets "
            "a number. This is fail-closed on purpose: an unset ceiling is not "
            "a ceiling of 1.0, and REQ-021's 'defined ceiling' has never been "
            "defined anywhere in this project -- see the comment on the key."
        )
    ceiling = float(value)
    if not math.isfinite(ceiling) or not (0.0 < ceiling <= 1.0):
        raise CorrelationCeilingNotConfigured(
            f"pairwise_correlation_ceiling is {value!r}. Cramer's V is bounded "
            f"[0, 1], so a ceiling outside (0, 1] is either a ceiling nothing "
            f"can fail or one nothing can pass."
        )
    return ceiling


def research_trigger_enabled() -> bool:
    """
    Whether the scheduler registers a recurring `research` trigger.

    Absent or null reads as FALSE, matching `generation_trigger_enabled` and
    for the same reason: here the missing value and the safe value coincide, so
    raising would buy nothing except a scheduler that cannot start. The safe
    state is "no unattended external fetching on a cadence nobody chose" -- and
    the cost of getting that wrong is not money, since the Creative Center
    surface is free. It is the source itself: an undocumented public endpoint
    polled on a schedule nobody picked is how something that needs no login
    today starts refusing us tomorrow.
    """
    return bool(load_invariants().get("research_trigger_enabled") or False)


def strategy_trigger_enabled() -> bool:
    """
    Whether the scheduler registers a recurring monthly `strategy` trigger.

    Absent or null reads as FALSE, matching `generation_trigger_enabled` and
    `research_trigger_enabled`, and for the third time the same reason applies:
    here the missing value and the safe value coincide, so raising would buy
    nothing except a scheduler that cannot start.

    What makes this one different from the other two is not the money -- though
    a full cascade is seventeen model calls for a two-channel asset, measured
    against 2026-09-05's $0.10-$0.29 per bounded call. It is that a cascade run
    WRITES GOVERNANCE: constraints every level below is bound by, promoted to
    `active` when the critique passes. An unattended job that changes what the
    system is allowed to do is a different class of thing from one that collects
    data, and turning it on is an operator edit made once, visibly, next to the
    spend cap it interacts with.
    """
    return bool(load_invariants().get("strategy_trigger_enabled") or False)


def get_evidence_thresholds() -> dict[str, Any]:
    """Evidence minimums for promotion. Empty dict is a legitimate value."""
    return dict(load_invariants().get("evidence_thresholds") or {})


def get_brand_voice() -> dict[str, Any]:
    """Portfolio-level voice constraints. Empty dict is a legitimate value."""
    return dict(load_invariants().get("brand_voice") or {})


def get_legal() -> dict[str, Any]:
    """Legal/compliance constraints. Empty dict is a legitimate value."""
    return dict(load_invariants().get("legal") or {})
