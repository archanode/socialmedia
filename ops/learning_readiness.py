"""
Is there enough real data to switch the learning loop on yet?

WHY THIS EXISTS AS A REPORT AND NOT AS AN AUTOMATION. The obvious version of
this is a scheduled job that flips `learning_trigger_enabled` when some
condition goes true. That job must not be written. `config/invariants.yaml` is
read-only to agents (REQ-008), enforced by deny rules in `.claude/settings.json`
and witnessed by `tests/test_invariants_guard.py`, and the whole point of that
rule is that the system cannot widen its own permissions. A cron job that edits
the file on the system's behalf routes around the single control the governance
model rests on, and it does so while looking like a convenience.

So this answers the question and stops. A human reads the verdict and flips the
switch, which takes about ten seconds and keeps the decision where it belongs.

WHY "FOUR DAYS" IS THE WRONG TRIGGER, which is what prompted this file. Elapsed
time is not the gate. Three separate conditions have to hold, and none of them
is a calendar:

  1. Posts must have MATURED. REQ-004: 10 days TikTok, 3 days Instagram. A post
     read before its window closes may trigger a safety pull, never a strategy
     change.
  2. There must be ENOUGH of them. REQ-005 puts the evidence bar at roughly
     20-30 observations of the relevant attribute, computed from that
     attribute's own variance rather than a constant. Four days of daily
     posting is four posts; the loop would run and correctly refuse.
  3. The loop's own governance numbers must be SET. Five keys are null today
     and each disables a named production symbol. With them null the loop
     starts, refuses, and dead-letters -- fail-closed, but it teaches nothing
     and costs a support conversation about why nothing happened.

Run it:

    python -m ops.learning_readiness

Exit codes: 0 ready, 1 not ready, 2 could not tell (database unreachable).
"""

from __future__ import annotations

import sys

from config import settings
from db.client import get_conn

#: REQ-005's evidence bar, as a floor for the "is there enough" question. The
#: real threshold is per-attribute and computed from that attribute's observed
#: variance -- this is deliberately the LOW end of the stated 20-30 band, used
#: only to answer "is it even worth looking yet". Being ready by this count is
#: necessary, not sufficient; the loop applies its own per-attribute test after.
MIN_SCORED_POSTS = 20

#: The governance keys the learning loop itself reads. Each resolver raises
#: `InvariantNotSet` while its key is null, and the name here is the operator-
#: facing key in `config/invariants.yaml`, not the resolver.
LEARNING_KEYS = (
    ("playbook_rule_threshold", "get_playbook_rule_threshold"),
    ("pooling_shrinkage_k", "get_pooling_shrinkage_k"),
    ("step_change_sensitivity", "get_step_change_sensitivity"),
    ("step_change_freeze_cycles", "get_step_change_freeze_cycles"),
    ("competitor_prior_weight", "get_competitor_prior_weight"),
)


def _counts(conn) -> dict[str, int]:
    """Published, matured and scored counts. One round trip each, few rows."""
    out: dict[str, int] = {}
    out["publications"] = conn.execute("SELECT count(*) FROM publications").fetchone()[0]
    out["post_scores"] = conn.execute("SELECT count(*) FROM post_scores").fetchone()[0]
    # Matured = published longer ago than the platform's own window (REQ-004).
    # Instagram 3 days, TikTok 10. Facebook rides Instagram's window; it is the
    # same maturation shape and the same 3-day figure in the brief.
    out["matured"] = conn.execute(
        """
        SELECT count(*)
          FROM publications p
          JOIN channels c ON c.id = p.channel_id
         WHERE p.published_at IS NOT NULL
           AND p.published_at < now() - (
                 CASE WHEN c.platform = 'tiktok' THEN interval '10 days'
                      ELSE interval '3 days' END)
        """
    ).fetchone()[0]
    return out


def _unset_keys() -> list[str]:
    """Which of the learning loop's own governance keys are still null."""
    unset = []
    for key, resolver in LEARNING_KEYS:
        try:
            getattr(settings, resolver)()
        except settings.InvariantNotSet:
            unset.append(key)
        except Exception:  # noqa: BLE001 - a resolver that errors otherwise is not our question
            pass
    return unset


def report() -> int:
    try:
        with get_conn() as conn:
            counts = _counts(conn)
    except Exception as exc:  # noqa: BLE001
        print(f"could not read the database: {type(exc).__name__}: {exc}")
        return 2

    unset = _unset_keys()
    already_on = settings.learning_trigger_enabled()

    print("LEARNING LOOP READINESS")
    print("=" * 58)
    print(f"  posts published          {counts['publications']:>6}")
    print(f"  of those, matured        {counts['matured']:>6}   (REQ-004: 3d IG/FB, 10d TikTok)")
    print(f"  scored posts             {counts['post_scores']:>6}   (need ~{MIN_SCORED_POSTS} to be worth switching on)")
    print(f"  governance keys unset    {len(unset):>6}   {', '.join(unset) if unset else '(none)'}")
    print(f"  learning_trigger_enabled {str(already_on):>6}")
    print("=" * 58)

    if already_on:
        print("VERDICT: already on. Nothing to do.")
        return 0

    blockers = []
    if counts["post_scores"] < MIN_SCORED_POSTS:
        blockers.append(
            f"only {counts['post_scores']} scored posts; the loop needs roughly "
            f"{MIN_SCORED_POSTS}-30 before REQ-005 lets it change anything"
        )
    if unset:
        blockers.append(
            f"{len(unset)} governance key(s) still null, so the loop would start "
            f"and refuse: {', '.join(unset)}"
        )

    if blockers:
        print("VERDICT: NOT READY.")
        for b in blockers:
            print(f"  - {b}")
        print()
        print("Nothing to do about this except keep posting. Re-run when the")
        print("numbers above have moved; this reads the database, not a calendar.")
        return 1

    print("VERDICT: READY.")
    print()
    print("  Set `learning_trigger_enabled: true` in config/invariants.yaml,")
    print("  then restart the service -- the scheduler registers the learning")
    print("  trigger at STARTUP, so an edit under a running service does")
    print("  nothing until it restarts.")
    print()
    print("  That edit is yours to make. This tool deliberately cannot make it:")
    print("  invariants.yaml being unwritable by the system is the governance")
    print("  model, not an inconvenience (REQ-008).")
    return 0


def _main() -> int:
    return report()


if __name__ == "__main__":
    sys.exit(_main())
