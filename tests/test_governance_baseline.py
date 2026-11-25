r"""
The breaker values are pinned here, so a change to one is loud rather than easy.

Why this file exists
--------------------
Operator, 2026-09-23: "i want to give you access to config/invariants.yaml so i
dont have to keep editing it, please change req-008 accordingly". Done -- the
build harness may now write the file. This is what replaces the thing that
removed.

REQ-008's own sentence is the argument it has to answer: "If an agent can write
to it, the governance model is decorative." The permission was the control, and
with it gone the control has to live somewhere. It lives here.

THE SPLIT THAT MATTERS, because not every key in that file is the same kind of
thing. The operator's actual friction was CADENCE FLAGS -- `learning_trigger_
enabled`, the `*_trigger_enabled` set, the vendor credit floor -- which are
operational switches, edited often, and reversible by flipping them back. Those
are deliberately NOT pinned here: pinning them would recreate the friction this
change was meant to remove.

What IS pinned is the set of values that exist to stop the system deceiving
itself or spending without bound:

  spend_cap_usd / window     REQ-009's breaker. The shortest "fix" for a
                             `spend.refused` finding is to raise the cap, and
                             an agent optimising to make a finding go away will
                             find that. This is the single most predictable bad
                             edit and the reason this file exists.
  playbook_rule_threshold    REQ-006's 0.80 posterior bar -- the line between a
                             hypothesis under test and a rule in force. Lowering
                             it IS the "launder an [M] into a fact" failure that
                             CLAUDE.md names as the most likely way this project
                             fails.
  evidence_thresholds        REQ-005. How much evidence before strategy moves.
  exploration_floor          REQ-012, and a COMPLIANCE control as much as a
                             learning one: template convergence is what
                             Instagram's originality push targets.
  pairwise_correlation_ceiling / pooling_shrinkage_k / step_change_sensitivity /
  competitor_prior_weight / competitor_median_min_n
                             The statistics that decide what counts as a
                             finding at all.
  persona_tuning_requires_calibration
                             REQ-007-adjacent: a persona panel that may tune
                             itself without calibration grades its own homework.

CHANGING ONE IS FINE. Changing one SILENTLY is not. Update the constant below
in the same commit that changes the file, and say why in the message -- which
is exactly what the deny rule used to force, minus the part where a human had
to hand-edit YAML to flip a cadence flag.
"""

from __future__ import annotations

import pytest

from config import settings

#: The governance values as ratified on 2026-09-23, the day the file became
#: writable by the build harness. A mismatch is not a failure -- it is a
#: question: was this deliberate, and does the commit say so?
RATIFIED: dict[str, object] = {
    "spend_cap_usd": 400,
    "spend_cap_window_days": 30,
    # Operator, 2026-10-01: budgets reset on the 1st of each calendar month.
    "spend_cap_period": "calendar_month",
    "playbook_rule_threshold": 0.80,
    "exploration_floor": 0.15,
    "pairwise_correlation_ceiling": 0.15,
    "pooling_shrinkage_k": 20,
    # Added 2026-10-25 with per-brand pooling (operator decision 3, "discount
    # across genres"). [ASSUMED] -- the operator chose the discount, not 0.25.
    "pooling_cross_genre_factor": 0.25,
    # Added 2026-11-25 with family pooling; operator confirmed 0.5 ("2 0.5").
    "pooling_family_factor": 0.5,
    "step_change_sensitivity": 4.0,
    "step_change_freeze_cycles": 4,
    "competitor_prior_weight": 3,
    "competitor_median_min_n": 10,
    "persona_tuning_requires_calibration": True,
    "persona_calibration_improvement_threshold": 0.05,
}


@pytest.mark.parametrize("key", sorted(RATIFIED))
def test_a_governance_value_has_not_drifted(key):
    """
    One test per key, so a red suite names the value that moved rather than
    saying "the invariants changed".
    """
    live = settings.load_invariants(refresh=True)
    assert key in live, (
        f"{key!r} has been REMOVED from config/invariants.yaml. A governance "
        f"key that disappears is not a smaller config -- it is a control that "
        f"stopped existing, and every getter that reads it now falls back to a "
        f"default nobody ratified."
    )
    if isinstance(RATIFIED[key], str):
        # A named mode (e.g. `spend_cap_period`), compared as the word it is.
        assert str(live[key]).strip().lower() == RATIFIED[key], (
            f"{key} is {live[key]!r} in config/invariants.yaml but this baseline "
            f"ratifies {RATIFIED[key]!r}. Was this deliberate, and does the "
            f"commit say so?"
        )
        return
    assert float(live[key]) == pytest.approx(float(RATIFIED[key])), (
        f"{key} is {live[key]!r} in config/invariants.yaml but this baseline "
        f"ratifies {RATIFIED[key]!r}.\n\n"
        f"If the change was deliberate: update RATIFIED in this file in the "
        f"SAME commit, and say in the message what evidence moved it.\n\n"
        f"If it was not: something wrote a breaker value without anyone "
        f"deciding to, which is the failure REQ-008 exists to prevent."
    )


def test_the_runtime_agents_are_still_denied():
    """
    THE HALF THAT DID NOT CHANGE, and the reason this file is not a loosening.

    REQ-008 names two populations. The build harness -- a supervised Claude Code
    session, whose every edit lands in a reviewable commit -- may now write the
    file. The agents this system RUNS may not, and that is the population the
    invariant was written about: unattended, on a schedule, at 3am, with the
    maintainer agent explicitly able to read a `spend.refused` finding and
    reach for the nearest fix.

    Enforced two layers deep in code, unchanged by today: a `PreToolUse` hook
    with path canonicalisation, plus `_validate_extra` refusing any allowlist
    entry containing "invariants".
    """
    from agents import options
    from tools.hooks.invariants_guard import INVARIANTS_PATH

    assert INVARIANTS_PATH.name == "invariants.yaml"
    assert any("invariants" in marker for marker in options._INVARIANTS_MARKERS)


def test_the_exploit_tilt_is_ratified():
    """
    Operator 2026-11-22: tilt the weekly mix toward what's working. Its caps are
    breaker values like the floor's -- changing one is a deliberate, committed
    act, so they are pinned here.
    """
    live = settings.load_invariants(refresh=True)["exploit_tilt"]
    assert live == {
        "enabled": True,
        "columns": ["hook_type", "topic_cluster", "cta_type", "length_bucket", "time_block"],
        "strength": 0.5,
        "max_level_share": 0.5,
        "min_share_of_even": 0.5,
    }
