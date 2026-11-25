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

import dataclasses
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


# --- Phase 6's governance numbers, one named subclass each -------------------
#
# Every one of these subclasses `InvariantNotSet`, so `except InvariantNotSet`
# handlers already written in the stage bodies and the spend guard keep catching
# them without being told a new exception exists. The names are what let a
# dead-letter READER tell "nobody has chosen a shrinkage strength" from "nobody
# has chosen a spend cap" without matching on message text.
#
# Six of the seven guard a number this project has never defined anywhere. The
# seventh (`EvidencePrecisionNotSet`) guards a per-KPI entry that may be absent
# from a dict that is legitimately empty -- absent is not "no precision
# required".


class EvidencePrecisionNotSet(InvariantNotSet):
    """No precision target for this KPI in `evidence_thresholds`."""


class ShrinkageStrengthNotSet(InvariantNotSet):
    """`pooling_shrinkage_k` is null, so partial pooling cannot be weighted."""


class CrossGenreFactorNotSet(InvariantNotSet):
    """`pooling_cross_genre_factor` is null or outside [0, 1]."""


class FreezeWindowNotSet(InvariantNotSet):
    """`step_change_freeze_cycles` is null, so REQ-024 cannot freeze."""


class StepChangeSensitivityNotSet(InvariantNotSet):
    """`step_change_sensitivity` is null, so no drop can be called a step."""


class CompetitorPriorWeightNotSet(InvariantNotSet):
    """`competitor_prior_weight` is null, so no prior may be seeded."""


class TierBoundariesNotSet(InvariantNotSet):
    """`account_tier_boundaries` is null, so REQ-020 has no comparison set."""


class PlaybookRuleThresholdNotSet(InvariantNotSet):
    """`playbook_rule_threshold` is null, so no belief may be 'in force'."""


class AutonomyGraduationThresholdsNotSet(InvariantNotSet):
    """
    `autonomy_graduation` is unset or incomplete, so no channel may be promoted.

    Phase 7's REQ-028 number, and a NAMED subclass for the same reason
    `PlaybookRuleThresholdNotSet` is one: a caller that wants to say "we cannot
    grade this channel yet" distinctly from "the spend cap is missing" can catch
    this by name, while every `except InvariantNotSet` handler keeps working.
    """


class PersonaTuningNotPermitted(InvariantNotSet):
    """
    `persona_tuning_requires_calibration` is unset or false, so no persona
    version may change.

    D-53.3: until real KPIs exist, personas cannot be tuned at all. Production
    holds zero matured `post_scores` rows, so the fail-closed state is also the
    factually correct one -- there is nothing a persona could be calibrated
    against. A NAMED subclass, on `PlaybookRuleThresholdNotSet`'s pattern, so
    `sandbox.calibration` can say "nobody has authorised persona tuning"
    distinctly from "nobody has set the improvement bar" without matching on
    message text, while every `except InvariantNotSet` handler keeps catching it.
    """


class CalibrationImprovementThresholdNotSet(InvariantNotSet):
    """
    `persona_calibration_improvement_threshold` is null, so no persona change
    can be judged legitimate.

    Left null deliberately, matching `pooling_shrinkage_k` and
    `pairwise_correlation_ceiling`'s precedent of shipping an unset number rather
    than inventing one. How much prediction error a persona change must remove
    before it is worth making is a question about a sandbox nobody has yet
    measured; answering it now would be picking a bar to clear.
    """


_cache: dict[str, Any] | None = None


def load_invariants(*, refresh: bool = False) -> dict[str, Any]:
    """
    Parse invariants.yaml. Cached; pass refresh=True to re-read from disk.

    WHO REFRESHES AND WHO STAYS CACHED (audited 2026-09-11). The cache is
    process-wide, so one refresh renews it for every getter. Two getters take
    a `refresh` parameter because they sit at stage-LAUNCH/refusal time and
    their refusal pages tell the operator to edit this file: `get_spend_cap`
    and `get_credit_reserve_floor`. The spend-guard chokepoint passes
    refresh=True on every stage launch, which as a side effect renews the
    cache for every governance getter the stage body consults afterwards --
    so a 3am edit takes effect at the next launch, with no restart.

    The four `*_trigger_enabled` flags are the deliberate exception: they are
    consumed at SCHEDULER BUILD time, where a fresh read would change nothing
    (the jobs are already registered or not), so flipping one still requires
    `nssm restart MediaSystemOrchestrator` -- any page or doc that names one
    of those keys must say so.
    """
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


def get_spend_cap(*, refresh: bool = False) -> tuple[Decimal, int]:
    """
    Return (cap_usd, window_days) for the REQ-009 spend circuit breaker.

    Both come back together by design -- see the comment in invariants.yaml.
    A caller that reads only the amount and picks its own window has silently
    changed the cap.

    `refresh=True` re-reads the file from disk. The stage-launch chokepoint
    (`db/spend_guard._configured_cap`) passes it, because the refusal page
    tells a 3am operator to edit invariants.yaml -- an instruction that was a
    lie while the process cached the parse forever: the edit did nothing
    until a service restart nobody was told about. One file read per stage
    launch is nothing at this cadence. A refresh here also repopulates the
    module-wide cache, so every OTHER getter consulted later in the same
    stage reads the operator's edit too.

    Raises InvariantNotSet if the operator has not set a cap (fail-closed).
    """
    inv = load_invariants(refresh=refresh)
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


#: The two ways the REQ-009 window can be measured. `calendar_month` is the
#: operator's budget model (2026-10-01): "all projects budgets resets today and
#: is for one calendar month from today, resetting every month".
SPEND_CAP_PERIODS = ("rolling", "calendar_month")

#: Whose calendar a `calendar_month` window follows. The operator is in Malta,
#: and "resets on the 1st" means the 1st there, not in UTC two hours earlier.
SPEND_CAP_TIMEZONE = "Europe/Malta"


def get_spend_cap_period(*, refresh: bool = False) -> str:
    """
    How the spend window is measured: `rolling` (the last `window_days`) or
    `calendar_month` (since 00:00 on the 1st, Europe/Malta).

    Absent means `rolling`, the behaviour before this key existed -- so an
    older invariants file keeps its breaker exactly as it was. An unknown
    value raises rather than guessing: a typo here would silently redefine the
    cap, which is the failure `get_spend_cap` refuses for the same reason.
    """
    value = load_invariants(refresh=refresh).get("spend_cap_period") or "rolling"
    value = str(value).strip().lower()
    if value not in SPEND_CAP_PERIODS:
        raise InvariantNotSet(
            f"spend_cap_period {value!r} in config/invariants.yaml is not one of "
            f"{SPEND_CAP_PERIODS}. Refusing to guess how the cap is measured."
        )
    return value


def get_maintainer_autofix_enabled(*, refresh: bool = False) -> bool:
    """
    Whether the maintainer applies fixes by itself, code included (operator,
    2026-10-02: "Fix everything automatically"). Absent means False.
    """
    return bool(load_invariants(refresh=refresh).get("maintainer_autofix_enabled", False))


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


def get_credit_reserve_floor(*, refresh: bool = False) -> Decimal:
    """
    Credit balance below which no generation stage may launch. Fail-closed.

    `refresh=True` re-reads invariants.yaml from disk, for `get_spend_cap`'s
    reason exactly: this is consulted at stage-launch/refusal time, its
    refusal page names the file, and a cached parse turned that page's
    instruction into a restart nobody was told about. The credit-floor
    chokepoint (`db/spend_guard.check_credit_floor`) passes it.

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
    value = load_invariants(refresh=refresh).get("higgsfield_credit_reserve_floor")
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


def publish_trigger_enabled() -> bool:
    """
    Whether the scheduler registers a recurring `publish` trigger.

    Absent or null reads as FALSE, matching the other four flags in this family,
    and the same reasoning holds: an unset flag means "do not act on a cadence
    nobody chose", which is already the safe direction, so this reader does not
    raise the way the governance-number readers do.

    WHAT IT DOES AND DOES NOT TURN ON is worth being exact about, because the
    word "publish" reads more alarming than the thing is. Both live channels are
    `gated`, so the tick this enables ASKS -- it inserts a pending approval and
    sends the operator the post and its image -- and publishes only what comes
    back approved. Turning it on does not grant the system permission to post;
    it grants permission to raise the question without a human running a
    command first. Autonomy lives in `channels.autonomy_level`, where an
    operator set it deliberately, and not here.
    """
    return bool(load_invariants().get("publish_trigger_enabled") or False)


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


def learning_trigger_enabled() -> bool:
    """
    Whether the scheduler registers a recurring `learning` trigger.

    Absent or null reads as FALSE, matching `strategy_trigger_enabled` exactly
    -- the fourth member of the one reader family in this file where the missing
    value and the safe value coincide, so raising would buy nothing except a
    scheduler that cannot start.

    False today for a reason beyond caution: production holds zero rows in
    `metrics_timeseries`, `post_scores`, `posteriors` and `playbook` (verified
    2026-09-06), and six of the numbers below are null. A recurring trigger
    would run a pipeline that correctly refuses, on a cadence, forever.
    """
    return bool(load_invariants().get("learning_trigger_enabled") or False)


def maintainer_trigger_enabled() -> bool:
    """
    Whether the scheduler registers a recurring `maintainer` sweep.

    Absent or null reads as FALSE, the fifth member of the same reader family
    and for the same reason: the missing value and the safe value coincide.

    False when written (2026-09-23), and the reason is not caution about the
    sweep itself -- which only declines items whose defect was MEASURED, and
    fails safe in every direction. It is that the sensor underneath it is
    hours old. `ops.health`'s two output checks shipped that afternoon and
    produced, in their first day, one real finding, one false positive of their
    own, and one gap that had to be patched. Running an unattended actor on top
    of a sensor nobody has watched for a week means acting confidently on
    noise.

    Flip it once the findings have a known shape.
    """
    return bool(load_invariants().get("maintainer_trigger_enabled") or False)


def get_evidence_thresholds() -> dict[str, Any]:
    """Evidence minimums for promotion. Empty dict is a legitimate value."""
    return dict(load_invariants().get("evidence_thresholds") or {})


def get_evidence_precision(kpi: str) -> tuple[float, float]:
    """
    The (credible_level, target_halfwidth) precision target for one KPI.

    A SEPARATE function from `get_evidence_thresholds`, deliberately. That
    contract is unchanged and still correct: an empty dict is a legitimate
    stored value, and a caller asking "what precision targets are configured"
    should get an honest empty answer rather than an exception. This function
    asks a different question -- "how precise must THIS KPI be before a belief
    stops being provisional" -- and there is no honest empty answer to that.

    Fail-closed on a MISSING ENTRY, which is the shape this key needs and
    `get_pairwise_correlation_ceiling`'s null-value shape cannot express. Absent
    is not "no precision required"; it is "nobody has said how precise is
    precise enough", and collapsing those two into one answer is how a belief
    gets promoted against a bar that was never set.

    Why a precision target and not a count: REQ-005 requires the evidence
    threshold be "computed from that attribute's own observed variance, not a
    hardcoded constant", and its verification text asks for a test proving the
    number is derived. A count stored in the governance file would be exactly
    that constant. A target interval width is a stopping RULE; how many
    observations it takes to reach falls out of the data.
    """
    targets = get_evidence_thresholds()
    entry = targets.get(kpi)
    if entry is None:
        raise EvidencePrecisionNotSet(
            f"evidence_thresholds has no precision target for {kpi!r} in "
            f"config/invariants.yaml (configured KPIs: "
            f"{sorted(targets) or 'none'}). Evidence sufficiency for this KPI "
            f"is refused until an operator sets one. This is fail-closed on "
            f"purpose: a missing precision target is not 'any precision will "
            f"do' -- see the repurposing note on the key."
        )
    if not isinstance(entry, dict):
        raise EvidencePrecisionNotSet(
            f"evidence_thresholds[{kpi!r}] is {entry!r}, not a mapping. This "
            f"key was REPURPOSED in Phase 6 to hold per-KPI precision targets "
            f"({{credible_level, target_halfwidth}}) rather than raw counts -- "
            f"a bare number here is REQ-005's hardcoded constant wearing the "
            f"governance file's authority. See the comment on the key."
        )

    level = entry.get("credible_level")
    halfwidth = entry.get("target_halfwidth")
    if level is None or halfwidth is None:
        raise EvidencePrecisionNotSet(
            f"evidence_thresholds[{kpi!r}] is missing "
            f"{'credible_level' if level is None else 'target_halfwidth'} in "
            f"config/invariants.yaml. Both halves are required: an interval "
            f"width means nothing without the confidence it is a width OF."
        )

    level = float(level)
    halfwidth = float(halfwidth)
    if not math.isfinite(level) or not (0.0 < level < 1.0):
        raise EvidencePrecisionNotSet(
            f"evidence_thresholds[{kpi!r}].credible_level is {level!r}. A "
            f"credible level is a probability strictly inside (0, 1) -- 1.0 is "
            f"an interval covering everything, which no amount of evidence can "
            f"narrow."
        )
    if not math.isfinite(halfwidth) or not (0.0 < halfwidth <= 0.5):
        raise EvidencePrecisionNotSet(
            f"evidence_thresholds[{kpi!r}].target_halfwidth is {halfwidth!r}. "
            f"Every KPI in this system is bounded [0, 1], so a half-width above "
            f"0.5 is wider than the whole range and is a target nothing can "
            f"fail; zero or below is a target nothing can meet."
        )
    return level, halfwidth


def get_pooling_shrinkage_k() -> float:
    """
    Partial-pooling shrinkage strength `k` (REQ-020, consumed by 06-03).

    A channel belief with `n` own observations is pulled toward its platform
    parent with weight `k / (k + n)`, so `k` is "how many observations of our
    own it takes before we trust ourselves as much as the parent".

    Fail-closed, shape copied from `get_pairwise_correlation_ceiling`. An unset
    `k` is emphatically NOT `k = 0`: zero means "never pool", which is the
    strong statistical claim that every channel is unrelated to every other
    channel on the same platform -- a claim nobody made, arriving by default.
    """
    value = load_invariants().get("pooling_shrinkage_k")
    if value is None:
        raise ShrinkageStrengthNotSet(
            "pooling_shrinkage_k is null in config/invariants.yaml. "
            "Hierarchical pooling is refused until an operator sets a number. "
            "This is fail-closed on purpose: an unset k is not k = 0, and k = 0 "
            "is the claim that no channel tells us anything about any other."
        )
    k = float(value)
    if not math.isfinite(k) or k < 1.0:
        raise ShrinkageStrengthNotSet(
            f"pooling_shrinkage_k is {value!r}. Below 1 the parent carries less "
            f"weight than a single observation of our own, which is shrinkage "
            f"that does not shrink."
        )
    return k


def get_pooling_cross_genre_factor() -> float:
    """
    How much of a brand's borrowed prior another GENRE may fill (per-brand learning).

    Operator decision 3, 2026-10-25: same-genre brands lend at full weight,
    other genres at this fraction and only for the part of the `k` cap their
    own genre cannot fill. See `learning.posteriors.read_pooled_posterior`.

    Fail-closed like `get_pooling_shrinkage_k`. 0 is a legal DECISION (genres
    never lend) and 1 is "no discount"; null is neither, and outside [0, 1] a
    discount would amplify another genre's evidence or invert it.
    """
    value = load_invariants().get("pooling_cross_genre_factor")
    if value is None:
        raise CrossGenreFactorNotSet(
            "pooling_cross_genre_factor is null in config/invariants.yaml. "
            "Per-brand pooling is refused until an operator says how much one "
            "genre's audience may say about another's."
        )
    factor = float(value)
    if not math.isfinite(factor) or not (0.0 <= factor <= 1.0):
        raise CrossGenreFactorNotSet(
            f"pooling_cross_genre_factor is {value!r}; it must be in [0, 1]. "
            f"Above 1 another genre would count for MORE than the brand's own "
            f"genre, and below 0 it would subtract evidence."
        )
    return factor


def get_pooling_family_factor() -> float:
    """
    How much a label's FAMILY siblings may lend to its prior (operator 2026-11-25).

    See `learning.posteriors.read_pooled_posterior` and
    `config/learning_families.yaml`. Fail-closed like the genre factor: 0 is a
    legal decision (families off), null and out-of-range values refuse.
    """
    value = load_invariants().get("pooling_family_factor")
    if value is None:
        raise CrossGenreFactorNotSet(
            "pooling_family_factor is null in config/invariants.yaml. Family "
            "pooling is refused until an operator says how much a similar "
            "label may say about another."
        )
    factor = float(value)
    if not math.isfinite(factor) or not (0.0 <= factor <= 1.0):
        raise CrossGenreFactorNotSet(
            f"pooling_family_factor is {value!r}; it must be in [0, 1]."
        )
    return factor


def get_step_change_freeze_cycles() -> int:
    """
    How many MONTHLY cycles a channel stays frozen after a step-change (REQ-024).

    Fail-closed. Cycles, never days: the check fires monthly (Brief §B2 Stage 7)
    and `strategy_freezes.freeze_cycles` stores the same unit, so a
    days-here/cycles-there mismatch cannot arise -- the silent almost-equivalence
    D-45 already cost this project once.

    Like `pairwise_correlation_ceiling` before Phase 5, this number has never
    been defined anywhere: the roadmap's criterion 7 names "the defined window"
    as though one existed. It does not.
    """
    value = load_invariants().get("step_change_freeze_cycles")
    if value is None:
        raise FreezeWindowNotSet(
            "step_change_freeze_cycles is null in config/invariants.yaml. "
            "Step-change freezing is refused until an operator sets a number of "
            "monthly cycles. This is fail-closed on purpose: an unset window is "
            "not a window of zero, and REQ-024's 'defined window' has never "
            "been defined anywhere in this project."
        )
    cycles = int(value)
    if cycles < 1:
        raise FreezeWindowNotSet(
            f"step_change_freeze_cycles is {value!r}. A freeze shorter than one "
            f"cycle freezes nothing, i.e. no freeze at all."
        )
    return cycles


def get_step_change_sensitivity() -> float:
    """
    How many MADs from the baseline MEDIAN counts as a step-change (REQ-024).

    THE STATISTIC, EXACTLY, because this docstring is where an operator sets the
    number from and the previous wording described a different one. The quantity
    compared against this multiplier is

        |recent 30-day rolling median - baseline median| / MAD(baseline daily values)

    -- MEDIAN ABSOLUTE DEVIATIONS from a MEDIAN, not standard deviations from a
    mean. For Gaussian data MAD and sigma differ by roughly 1.48x, so an
    operator translating a familiar "3 sigma" intuition into this key would set
    a bar about 1.5x TIGHTER than they intended (06-REVIEW WR-10). The full rule
    is in `learning/step_change.py` under "THE DETECTION RULE, STATED IN FULL",
    and it is `[ASSUMED]`: REQ-024 names the property and specifies no method.

    DIRECTION. Detection is direction-blind -- the numerator is an absolute
    value, so a RISE of the same size registers the same departure. The FREEZE
    is not: only a drop, or a break classified `platform_wide` across two or
    more distinct assets, writes a `strategy_freezes` row. A channel-side rise
    is detected and reported and freezes nothing, because freezing a channel for
    improving would refuse the promotion of the strategy that improved it
    (06-REVIEW CR-03). `learning.step_change.FREEZE_DIRECTIONS` is the one place
    that rule lives.

    Fail-closed, and it ships null for a reason worth naming: 06-RESEARCH
    records the freeze WINDOW as ungoverned by anything in this project, and the
    detection threshold is the same class of number. Hardcoding one while
    null-ing the other would claim the project had settled the harder half.
    """
    value = load_invariants().get("step_change_sensitivity")
    if value is None:
        raise StepChangeSensitivityNotSet(
            "step_change_sensitivity is null in config/invariants.yaml. "
            "Step-change detection is refused until an operator sets a "
            "multiplier. This is fail-closed on purpose: an unset sensitivity "
            "is not a sensitivity of zero, which would call every dip a "
            "platform step-change and freeze the channel for it."
        )
    sigma = float(value)
    if not math.isfinite(sigma) or sigma <= 0.0:
        raise StepChangeSensitivityNotSet(
            f"step_change_sensitivity is {value!r}. A non-positive multiplier "
            f"is cleared by every departure there is, including a departure of "
            f"zero -- it calls every channel a step-change, on every run."
        )
    return sigma


def get_competitor_prior_weight() -> float:
    """
    Pseudo-observations a cleared competitor pattern may contribute to a SEED.

    Fail-closed, so no competitor-seeded prior can be written at all today.
    That is the intended state: CLAUDE.md names laundering an `[M]` into a fact
    as this project's most likely cause of death, and a competitor prior is that
    laundering's shortest path -- other people's posts becoming a confident
    number about ours. The weight is the size of that leap.

    What this number does NOT do, and the distinction is load-bearing: it never
    touches `n_obs`. `posteriors.n_obs` counts OUR OWN matured observations
    exclusively (migration 014's comment states the rule at length), so a
    competitor-seeded row starts at zero no matter how large this weight is.
    REQ-005's threshold gates on that counter for exactly this reason.
    """
    value = load_invariants().get("competitor_prior_weight")
    if value is None:
        raise CompetitorPriorWeightNotSet(
            "competitor_prior_weight is null in config/invariants.yaml. "
            "Seeding a posterior from competitor evidence is refused until an "
            "operator sets a weight. This is fail-closed on purpose: an unset "
            "weight is not a weight of zero -- it is nobody having decided how "
            "much somebody else's audience may say about ours."
        )
    weight = float(value)
    if not math.isfinite(weight) or weight <= 0.0:
        raise CompetitorPriorWeightNotSet(
            f"competitor_prior_weight is {value!r}. A non-positive weight means "
            f"a competitor prior that shifts nothing, which is a seeding path "
            f"whose result is indistinguishable from not seeding -- express "
            f"that by not seeding."
        )
    return weight


#: The five tiers REQ-020 names, in order. Restated nowhere else.
ACCOUNT_TIERS: tuple[str, ...] = ("nano", "micro", "mid", "macro", "mega")


def get_account_tier_boundaries() -> dict[str, int]:
    """
    Follower-count lower bounds for nano/micro/mid/macro/mega (REQ-020).

    Fail-closed. Returns an ordered mapping tier -> inclusive lower bound, and
    refuses anything that is not exactly the five named tiers with strictly
    increasing non-negative integer bounds -- a boundary set that is not
    monotone does not partition anything, and a tier list that is not this one
    is a different taxonomy wearing REQ-020's name.

    Ships null because every nano/micro/macro follower table this project has
    seen is agency prose with no primary source, differing by an order of
    magnitude between sources. `channels.follower_tier` is NULL everywhere
    today, so refusing breaks nothing that currently works.
    """
    value = load_invariants().get("account_tier_boundaries")
    if value is None:
        raise TierBoundariesNotSet(
            "account_tier_boundaries is null in config/invariants.yaml. "
            "Size-comparable scoring is refused until an operator sets the "
            "boundaries. This is fail-closed on purpose: an unset boundary set "
            "is not one tier containing everybody, and every published "
            "nano/micro/macro table is unsourced marketing prose."
        )
    if not isinstance(value, dict):
        raise TierBoundariesNotSet(
            f"account_tier_boundaries is {value!r}, not a mapping of tier name "
            f"to inclusive lower bound."
        )
    missing = [tier for tier in ACCOUNT_TIERS if tier not in value]
    extra = [tier for tier in value if tier not in ACCOUNT_TIERS]
    if missing or extra:
        raise TierBoundariesNotSet(
            f"account_tier_boundaries must name exactly {list(ACCOUNT_TIERS)}; "
            f"missing {missing}, unexpected {extra}. A partial boundary set "
            f"leaves accounts in no tier at all, and a scoring path with an "
            f"unassignable channel has no comparison set to score against."
        )
    bounds = {tier: int(value[tier]) for tier in ACCOUNT_TIERS}
    ordered = [bounds[tier] for tier in ACCOUNT_TIERS]
    if ordered[0] < 0:
        raise TierBoundariesNotSet(
            f"account_tier_boundaries[{ACCOUNT_TIERS[0]!r}] is {ordered[0]}; a "
            f"follower count below zero is not a follower count."
        )
    if any(b <= a for a, b in zip(ordered, ordered[1:])):
        raise TierBoundariesNotSet(
            f"account_tier_boundaries must be strictly increasing across "
            f"{list(ACCOUNT_TIERS)}; got {ordered}. Equal or descending bounds "
            f"do not partition the follower range -- an account would fall into "
            f"two tiers or none."
        )
    return bounds


def get_playbook_rule_threshold() -> float:
    """
    Posterior probability at or above which a validated entry is a RULE (REQ-006).

    Fail-closed, and the null is the point rather than an oversight. REQ-006
    says "below ~80% posterior it is a hypothesis under test, not a rule in
    force". The tilde is why this key exists: 0.80 is a target, and writing it
    into code turns an approximation into a boundary that later work cites as
    exact -- the `[M]`-into-fact failure, arriving through a constant.

    NOT the whole promotion gate. REQ-005 additionally requires enough of our
    OWN evidence (`n_obs`), which is a separate check against a separate number.
    This one answers "is the belief strong", never "is there enough evidence to
    act on it" -- see `learning.playbook.PlaybookEntry.is_a_rule_in_force`.
    """
    value = load_invariants().get("playbook_rule_threshold")
    if value is None:
        raise PlaybookRuleThresholdNotSet(
            "playbook_rule_threshold is null in config/invariants.yaml. "
            "Calling any playbook entry a rule in force is refused until an "
            "operator sets the bar. This is fail-closed on purpose: an unset "
            "threshold "
            "is not a threshold of zero, and REQ-006's '~80%' is a target "
            "rather than a constant -- see the comment on the key."
        )
    threshold = float(value)
    if not math.isfinite(threshold) or not (0.0 < threshold <= 1.0):
        raise PlaybookRuleThresholdNotSet(
            f"playbook_rule_threshold is {value!r}. A posterior probability is "
            f"bounded [0, 1], so a threshold outside (0, 1] is either a bar "
            f"nothing can fail or one nothing can pass."
        )
    return threshold


def get_persona_tuning_permission() -> bool:
    """
    Whether ANY persona parameter may change at all (D-53.3, Phase 8).

    Returns `True`, or RAISES. It never returns `False`, and that asymmetry is
    the point rather than an oddity: a boolean getter invites
    `if get_persona_tuning_permission():` with no `else`, and the branch nobody
    wrote is the branch that tunes anyway. A caller that wants to proceed must
    survive the call.

    Fail-closed on the same pattern as `get_playbook_rule_threshold`, and here
    the null is also the factually correct state. D-53.3 permits a persona change
    on ONE justification -- a measured reduction in prediction error against real
    published-post KPIs -- and production holds zero matured `post_scores` rows,
    so there is nothing any persona could be calibrated against today. Tuning
    against sandbox scores instead is the Goodhart loop the decision exists to
    forbid: scores rise, the personas look more realistic, and the system has
    manufactured an audience that likes whatever it already makes.

    NOT the whole gate. `sandbox.calibration.apply_persona_tuning` additionally
    requires a measured improvement clearing
    `get_persona_calibration_improvement_threshold`, which is a separate check
    against a separate number. This one answers "may personas be tuned", never
    "did this change earn it".
    """
    value = load_invariants().get("persona_tuning_requires_calibration")
    if value is not True:
        raise PersonaTuningNotPermitted(
            f"persona_tuning_requires_calibration is {value!r} in "
            f"config/invariants.yaml, so no persona version may change. D-53.3: "
            f"until real KPIs exist, personas cannot be tuned at all. Only the "
            f"literal `true` opens this gate -- a truthy string or a nonzero "
            f"number is somebody's YAML accident, and a governance key must not "
            f"be openable by accident."
        )
    return True


def get_persona_calibration_improvement_threshold() -> float:
    """
    How much mean absolute prediction error a persona change must REMOVE (D-53.3).

    Fail-closed, and the null is deliberate rather than an oversight -- the same
    argument `pooling_shrinkage_k` and `pairwise_correlation_ceiling` make. How
    much better a persona set must predict reality before the change is worth
    making is a question about a sandbox nobody has yet measured, and answering
    it today would be inventing a bar in order to clear it.

    Bounded (0, 1]. Both sides of the comparison are mean absolute errors between
    two quantities in [0, 1] -- `sandbox_verdicts.rank_score` and
    `post_scores.composite_score` -- so an improvement can never exceed 1.0, and
    a bar above that is one nothing can pass.

    ZERO IS REFUSED, and not as input validation. An unset threshold is not a
    threshold of zero: a bar of exactly 0.0 admits any change whose error did not
    get strictly worse, which over a small calibration set is noise. That is the
    Goodhart loop again, arriving through a number that looks conservative.
    """
    value = load_invariants().get("persona_calibration_improvement_threshold")
    if value is None:
        raise CalibrationImprovementThresholdNotSet(
            "persona_calibration_improvement_threshold is null in "
            "config/invariants.yaml. No persona change can be judged legitimate "
            "until an operator sets the bar, and a tuning run that cannot be "
            "judged must not be applied. D-53.3."
        )
    threshold = float(value)
    if not math.isfinite(threshold) or not (0.0 < threshold <= 1.0):
        raise CalibrationImprovementThresholdNotSet(
            f"persona_calibration_improvement_threshold is {value!r}. The "
            f"improvement it bounds is a difference of two mean absolute errors "
            f"over quantities in [0, 1], so a bar outside (0, 1] is either one "
            f"nothing can fail or one nothing can pass."
        )
    return threshold


@dataclasses.dataclass(frozen=True)
class AutonomyGraduationThresholds:
    """
    The three numbers that decide when a channel stops needing a human (REQ-028).

    Returned as ONE frozen object rather than three getters, for the reason
    `get_spend_cap` returns its amount and window together: they are only
    meaningful read as a set. A caller that read the pass-rate floor and picked
    its own window has silently changed the bar, and a caller that checked one
    rate and not the other has replaced REQ-028's conjunction with a weaker
    claim. Frozen so nothing downstream can adjust a governance number in place
    on its way to the comparison.
    """

    min_cycles: int
    pass_rate_threshold: float
    approval_rate_threshold: float


#: The keys `autonomy_graduation` must carry, in the order they are reported.
_AUTONOMY_GRADUATION_KEYS = (
    "min_cycles",
    "pass_rate_threshold",
    "approval_rate_threshold",
)


def get_autonomy_graduation_thresholds() -> AutonomyGraduationThresholds:
    """
    The bar a channel must clear to go unattended (REQ-028, D-58's per-channel grain).

    Fail-closed, on the same pattern as `get_spend_cap` and
    `get_playbook_rule_threshold`: a missing block, a missing key or a null
    value RAISES `AutonomyGraduationThresholdsNotSet` rather than returning a
    default. All three ship null, and that is the designed state rather than an
    oversight -- this system has published one real post, so there is no cohort
    to calibrate a pass rate against, and inventing three plausible numbers here
    would hand later work a governance constant sourced from nobody.

    The refusal has teeth in the right direction: `ops.graduation` cannot
    promote anything while this raises, so every channel stays gated and every
    post keeps waiting for a human. An unset bar is not a bar of zero.

    ONE CALLER, ON PURPOSE. `ops/graduation.py` is the only module that calls
    this, and `tests/test_invariants_guard.py` asserts it stays that way. The
    thresholds are unreachable to agents because they live in
    `config/invariants.yaml` (REQ-008's hook + allowlist denial, both already in
    force); keeping the READ path narrow is what stops a dashboard route or an
    agent-facing tool from becoming a second, unguarded way to learn or echo
    them.
    """
    block = load_invariants().get("autonomy_graduation")
    if block is None:
        raise AutonomyGraduationThresholdsNotSet(
            "autonomy_graduation is null in config/invariants.yaml. No channel "
            "may be promoted to unattended until an operator sets min_cycles, "
            "pass_rate_threshold and approval_rate_threshold. This is "
            "fail-closed on purpose: an unset bar is not a bar of zero, and "
            "REQ-028's 'above threshold for a defined number of cycles' has no "
            "defined number yet -- see the comment on the key."
        )
    if not isinstance(block, dict):
        raise AutonomyGraduationThresholdsNotSet(
            f"autonomy_graduation is {block!r}, not a mapping of "
            f"{list(_AUTONOMY_GRADUATION_KEYS)} to numbers."
        )

    # Reported TOGETHER rather than one at a time. An operator filling this in
    # gets the whole remaining list in one refusal instead of discovering the
    # third missing key on the third attempt.
    missing = [k for k in _AUTONOMY_GRADUATION_KEYS if block.get(k) is None]
    if missing:
        raise AutonomyGraduationThresholdsNotSet(
            f"autonomy_graduation is missing or null for {missing} in "
            f"config/invariants.yaml. All three are required together: a cycle "
            f"count without rate floors promotes on volume alone, and a rate "
            f"floor without a cycle count promotes on a single lucky post."
        )

    cycles = int(block["min_cycles"])
    if cycles < 1:
        raise AutonomyGraduationThresholdsNotSet(
            f"autonomy_graduation.min_cycles is {block['min_cycles']!r}. A "
            f"window of zero cycles is a promotion on no evidence at all, which "
            f"is the opposite of what a graduation gate is for."
        )

    rates: dict[str, float] = {}
    for key in ("pass_rate_threshold", "approval_rate_threshold"):
        rate = float(block[key])
        if not math.isfinite(rate) or not (0.0 < rate <= 1.0):
            raise AutonomyGraduationThresholdsNotSet(
                f"autonomy_graduation.{key} is {block[key]!r}. A rate is bounded "
                f"[0, 1], so a floor outside (0, 1] is either a bar nothing can "
                f"fail or one nothing can pass."
            )
        rates[key] = rate

    return AutonomyGraduationThresholds(min_cycles=cycles, **rates)


def get_brand_voice() -> dict[str, Any]:
    """Portfolio-level voice constraints. Empty dict is a legitimate value."""
    return dict(load_invariants().get("brand_voice") or {})


def get_legal() -> dict[str, Any]:
    """Legal/compliance constraints. Empty dict is a legitimate value."""
    return dict(load_invariants().get("legal") or {})


# --- Comment-reply go-live controls (Stage 1.5) ------------------------------
# These govern whether the system SENDS automated replies to comments on its
# own posts (REQ-003 permits only that, never outbound engagement). They live
# here, with the other operator-owned controls, because a public brand page
# speaking for players aged 45+ is a legal/safety surface, not an agent's to
# tune -- REQ-008. And they are read with refresh=True at every reply attempt
# (1.3), so a kill-switch flip takes effect on the next poll tick with no
# restart -- unlike the scheduler's *_trigger_enabled flags.
#
# THE FAIL-CLOSED DIRECTION IS THE OPPOSITE OF THE OTHER GETTERS. The spend-cap
# getters REFUSE when unset, because there is no safe default cap. Here the safe
# default is "do not send": an absent `comment_replies` block means the kill
# switch is engaged and the mode is dry-run, so a fresh install, a deleted key,
# or a typo that parses to nothing all land on silence rather than on a brand
# account posting unreviewed text. The operator OPTS IN to sending by writing
# the block (v2 §7.5, after the mandatory 72-hour dry-run) -- the system never
# opts itself in.

#: Default per-hour send cap when the operator has not set one but HAS enabled
#: sending. Conservative: the failure of a cap set too low is a reply that waits
#: for the next tick; too high is a brand page visibly machine-gunning replies.
DEFAULT_COMMENT_REPLY_HOURLY_CAP = 10


def _comment_replies_block(*, refresh: bool = False) -> dict[str, Any]:
    block = load_invariants(refresh=refresh).get("comment_replies")
    return dict(block) if isinstance(block, dict) else {}


def get_comment_replies_enabled(*, refresh: bool = False) -> bool:
    """
    The kill switch. True only when the operator has explicitly enabled sending.

    Default FALSE (fail-closed): no `comment_replies` block, or no `enabled`
    key, or any non-true value means nothing is sent -- drafting included. One
    flip of this key to false stops every reply in flight, read fresh on the
    next tick (1.3). This is the emergency off; `mode` is the staging axis.
    """
    return _comment_replies_block(refresh=refresh).get("enabled") is True


def get_comment_reply_mode(*, refresh: bool = False) -> str:
    """
    'dry_run' (draft and log, never send) or 'live' (send). Default 'dry_run'.

    Any value other than the literal 'live' resolves to 'dry_run', so a typo
    ('Live', 'true', 'on') fails to the safe side rather than silently sending.
    The kill switch (`enabled`) still has to be true for either mode to draft at
    all; mode only decides whether an eligible draft is sent or merely logged.
    """
    value = _comment_replies_block(refresh=refresh).get("mode")
    return "live" if str(value).strip().lower() == "live" else "dry_run"


def get_comment_reply_hourly_cap(*, refresh: bool = False) -> int:
    """
    Max replies SENT per rolling hour, across all channels. Fail-closed to a
    small positive default, never to unlimited.

    A value <= 0 or unparseable resolves to the conservative default rather than
    to "no cap": an operator who means "stop" uses the kill switch, so a
    zero-ish cap here is far more likely a mistake than an intent to halt, and
    the safe reading of a mistake is a low cap, not an open throttle.
    """
    raw = _comment_replies_block(refresh=refresh).get("hourly_cap")
    try:
        cap = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_COMMENT_REPLY_HOURLY_CAP
    return cap if cap > 0 else DEFAULT_COMMENT_REPLY_HOURLY_CAP


@dataclasses.dataclass(frozen=True)
class ExploitTilt:
    """`exploit_tilt` from invariants.yaml (operator 2026-11-22). See there."""

    columns: tuple[str, ...]
    strength: float
    max_level_share: float
    min_share_of_even: float


class ExploitTiltInvalid(InvariantNotSet):
    """The exploit_tilt block is malformed; the week stays untilted."""


#: Columns a tilt may move. `format` is excluded on purpose (lane split = spend),
#: and `story_type` is nested in the video lane (its own balanced pass).
EXPLOIT_TILT_COLUMNS = ("hook_type", "topic_cluster", "cta_type", "length_bucket", "time_block")


def get_exploit_tilt(*, refresh: bool = False) -> ExploitTilt | None:
    """
    The tilt policy, or None when it is off or absent (the untilted week).

    Fail-closed on a malformed block: raises `ExploitTiltInvalid` rather than
    guessing a number, and the strategy stage records the refusal and plans
    the balanced week.
    """
    block = load_invariants(refresh=refresh).get("exploit_tilt")
    if not isinstance(block, dict) or not block.get("enabled"):
        return None
    try:
        columns = tuple(str(c) for c in block.get("columns") or ())
        strength = float(block["strength"])
        max_share = float(block["max_level_share"])
        min_even = float(block["min_share_of_even"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ExploitTiltInvalid(f"exploit_tilt is malformed: {exc!r}") from exc
    bad = [c for c in columns if c not in EXPLOIT_TILT_COLUMNS]
    if not columns or bad:
        raise ExploitTiltInvalid(
            f"exploit_tilt.columns {list(columns)} must be a non-empty subset of "
            f"{list(EXPLOIT_TILT_COLUMNS)} (format moves spend; story_type is nested)."
        )
    if not (0.0 <= strength <= 1.0 and 0.0 < max_share <= 1.0 and 0.0 <= min_even <= 1.0):
        raise ExploitTiltInvalid(
            f"exploit_tilt numbers out of range: strength {strength}, "
            f"max_level_share {max_share}, min_share_of_even {min_even}"
        )
    return ExploitTilt(columns, strength, max_share, min_even)
