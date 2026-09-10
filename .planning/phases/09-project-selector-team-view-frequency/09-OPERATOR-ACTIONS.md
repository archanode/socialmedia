# Phase 9 — Operator Actions

Collected here per the phase's unattended-run scope: nothing below blocks the autonomous execution
of Plans 09-01 through 09-07. Each item is something only the operator can decide or do.

## 1. The REQ-012 exploration-band decision at 7 posts/week (F-2, Criterion 6)

**Not resolved by this phase, and not resolvable by code.** At the live `exploration_floor = 0.15`,
daily posting (7 posts/week) can only land at an exploration share of 14.3% (below REQ-012's 15%
floor) or 28.6% (above its 25% ceiling) — no rounding rule reaches the band, because the band
contains no multiple of 1/7. The same arithmetic makes 1, 2 and 3 posts/week unreachable too.

Phase 9 refuses an operator override of `{1, 2, 3, 7}` posts/week at the entry point
(`strategy/frequency.py::set_frequency_override`), naming the arithmetic in the refusal. It does
**not** change what the cascade itself can still produce at those volumes, and it does **not**
resolve the underlying question.

**The decision, when you're ready to make it:** if you want daily posting (7/week) to be usable via
the override path, you must choose one of:
- Amend REQ-012's band to admit 14.3% or 28.6% at low weekly volumes (a requirements change), or
- Accept that daily posting is only reachable through the cascade's own recommendation (which can
  still land on 7 with `share_above_band=True` recorded, unchanged by this phase), never through an
  operator override, or
- Change `exploration_floor` in `config/invariants.yaml` to a value whose 1/7 multiples fall inside
  a revised band (re-run the satisfiability computation in `09-RESEARCH.md`'s "Criterion 6" section
  first — the `{1,2,3,7}` set is specific to `floor = 0.15` and will shift at a different floor).

This is deliberately not decided in code. It is a REQ-012 policy call.

## 2. Migration 019 has not been applied to production

Per the phase's unattended-run scope, migration 019 (`db/migrations/019_frequency_override.sql`)
is written and tested against the **test** database only. Applying it to production is an explicit
operator action — run the project's normal migration-apply procedure when ready to use the
frequency-override feature against the live asset.

## 3. `/` (the composed home page) stays portfolio-wide this phase

Per `09-RESEARCH.md`'s Open Question 2, this phase's default is: the composed home page (`/`)
keeps showing the whole portfolio, unscoped, exactly as Phase 7 built it. The new project selector
applies to `/performance`, `/graduation`, `/approvals`, `/team` and `/frequency` individually, not
to `/` itself. If you'd rather `/` itself narrow to a selected project (with a portfolio view moved
elsewhere), that's a design change for a future phase to plan — flagging it here rather than
deciding it silently.

## 4. Second real asset

Out of scope for this phase by design (roadmap: "Adding a second real asset (that is roster work,
and the operator's)"). All two-asset containment tests in this phase's plans seed synthetic
second assets inside the test database only; production continues to hold exactly one asset
(`assets.id=6`) until you add a second one through the asset-roster process.
