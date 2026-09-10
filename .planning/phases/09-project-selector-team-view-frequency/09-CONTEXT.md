# Phase 9 — CONTEXT

**Captured 2026-09-08.** D-63's three decisions are the operator's and are LOCKED in the ROADMAP.
The four decisions the research left open are settled here and marked `[DECIDED]`; each is cheap to
overrule. Two findings materially refine the phase scope and are recorded before any plan is written.

---

## The two findings that change the scope

### F-1 — Peer critique IS persisted, but it is ASYMMETRIC. Criterion 2 assumed symmetry.

The roadmap's open question is settled: critique is not transient. It lives in
`pipeline_stages.output_json` for the `strategy_critique` stage
(`orchestrator/stages/strategy_stage.py:468-478`).

**But only `cmo` and `smm` are ever critiqued.** The other five roles — `copywriter`,
`art_director`, `video_producer`, `growth_analytics`, `community_manager` — are the *critics*
(`agents/roster.py::critic_roles()`). They give critique and receive none in this cascade.

**Consequence for the Team view:** "critique received from peers" has data for **2 of 7 agents**.
The remaining five must be framed explicitly in the UI — *"this role critiques others and is not
critiqued in the current cascade"* — **not rendered as an empty panel**. An empty panel says "no
feedback yet"; the truth is "no such feedback exists by design". Those read identically to an
operator and mean opposite things, which is the same conflation Phase 7 was careful about with
health-good versus health-unknown.

**Also:** `pipeline_stages` has **no agent column at all**, so it is the wrong source for "decisions
taken". The real sources are `strategies.created_by_agent` and `tactics.owner_agent`, both already
`NOT NULL`.

### F-2 — The exploration band is arithmetically UNREACHABLE at 1, 2, 3 and 7 posts/week

**Not a rounding defect.** An earlier framing — in the ROADMAP, in `invariants.yaml` and twice to
the operator — called this "a rounding fix in the allocator". That was wrong and is corrected in all
three places.

Computed against the live formula at `exploration_floor = 0.15`:

| slots | reachable shares | in [15%, 25%]? |
|---|---|---|
| 1, 2, 3 | 100%, 50%, 33% | no |
| **7 (daily)** | **14.3% or 28.6%** | **no** |
| 4–6, 8–21 | — | yes |

At 7 slots the band contains no multiple of 1/7. Better rounding only trades "above the ceiling" for
"below the floor". **So {1, 2, 3, 7} is refused at the override entry point, naming the arithmetic.**

**⚠ 7 posts/week is DAILY POSTING.** The operator-facing truth is not "daily posting is
unsupported" — it is "daily posting requires a REQ-012 band decision nobody has made". Surface it
that way in this phase's artifacts and in `09-OPERATOR-ACTIONS.md`.

---

## Decisions settled here

### `[DECIDED]` D-64 — The override lives in its own TABLE, not a column pair on `channels`

A column pair (`frequency_override`, `frequency_override_reason`) cannot hold history, and D-63.2's
whole point is that an override carries **reason, author, timestamp and a visible age**. A table
keeps supersessions rather than overwriting them, so "why is this channel at 4?" stays answerable
after the third change. The cascade's own `posts_per_week` remains where it is; the override never
overwrites it.

### `[DECIDED]` D-65 — REQ-033 is EXTENDED to three provenance classes, rather than a new REQ-034

REQ-033 already owns the principle — *provenance is a column with a `CHECK`, written by the schema,
never a comment*. It currently distinguishes **measured** from **synthetic**. An operator override
is a third class: **human-directed**.

Extending REQ-033's vocabulary keeps one requirement owning one concern. A REQ-034 would fragment
"how do we know where a judgement came from" across two requirements, and the next reader would have
to know both to trust a row. **Amend REQ-033 explicitly** — do not leave a human decision stored
under a vocabulary designed for a different distinction.

### `[DECIDED]` D-66 — The selector scopes per-asset views; portfolio-wide views stay portfolio-wide and SAY SO

The research separated genuine leaks from legitimate portfolio views:

- **Must be scoped (real leaks):** `ops/reporting.py::asset_spend_rows`, `channel_performance_rows`,
  `ops/submit.py::pending_approval_rows` — all already carry `asset_id` per row and simply do not
  filter. `ops/graduation.py::channel_autonomy_rows` (`_AUTONOMY_PANEL_SQL:404-417`) does not even
  SELECT `asset_id` and needs a SQL change first.
- **Legitimately portfolio-wide, NOT leaks:** `ops/health.py` (its `Finding` has no asset field —
  a stalled pipeline is a system fact) and Backups (one whole-DB snapshot).

**The portfolio-wide views must be LABELLED as portfolio-wide in the UI.** An unlabelled
whole-system number sitting under a project selector reads as that project's number. That is the
leak the selector introduces even where the query is correct.

### `[DECIDED]` D-67 — The containment scan copies the FIXED pattern, never the original

Criterion 3 needs a scan proving the dashboard cannot write `agent_scorecards`, `post_scores`,
`posteriors` or `playbook`. **Copy `tests/test_sandbox_writer.py`'s name-based
`GUARDED_TABLE_WRITERS` pattern** (fixed 2026-09-08 in `dc98d65`), **not**
`tests/test_scorecard_writer.py`, which still has the Python-call blind spot and is open in
`WINDOWS.md`.

Both non-vacuity floors are mandatory: plant a real violation, watch the named check go RED, revert
before committing. This project has closed eight checks that passed while examining nothing;
building a ninth inside the control that keeps a dashboard out of the evidence tables would be the
worst place for it.

---

## Constraints carried in

- **D-57: Tailscale is the only auth, so CSRF is a PRIMARY threat** — no session cookie means
  `SameSite` protects nothing. The frequency override is a **state-changing route** and inherits the
  uniform token scheme and the fail-closed Tailscale-only bind.
- **The Team view writes NOTHING** (D-63.1). Read-only, and Growth's `unassessable` exclusion is
  displayed rather than omitted.
- **Follow `07-UI-SPEC.md`** — tokens, 4-size type scale, universal 44×44px touch target, the
  empty-state conventions, and Ink `#1f2937` for text. This phase adds tabs to that dashboard; it
  does not invent a second visual language.
- **Cold start is the default state.** Zero `strategies`, zero `post_scores`, 970 tracer runs. The
  Team view has nothing to show and the Frequency tab has no cascade value to override. Build the
  empty states first, and make "no agent has run yet" read differently from "this agent did nothing".

## Out of scope

- Adding a second real asset (that is roster work, and the operator's).
- Any change to who decides frequency beyond D-63.2's override.
- Resolving the REQ-012 band question at 7 posts/week — surfaced for the operator, not decided here.
