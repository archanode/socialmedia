# Phase 9: Multi-project selector, the Team view, and frequency override - Research

**Researched:** 2026-09-08
**Domain:** Internal codebase extension — FastAPI/HTMX dashboard (Phase 7), strategy cascade (Phase
5), learning-loop scorecards (Phase 6/8). No new external libraries, no new vendors.
**Confidence:** HIGH for the leakage audit and the frequency-satisfiability numbers (all read or
computed directly against the source this session); MEDIUM for the Team-view data-source design
(the tables exist and are read/write-verified, but no reader has ever been built against them);
LOW/flagged-`[ASSUMED]` only for the provenance-vocabulary design choice, which is explicitly left
open by the roadmap for the planner to decide.

No CONTEXT.md exists yet for this phase (`.planning/phases/09-project-selector-team-view-frequency/`
had no files before this research ran). There is therefore no `## User Constraints` section to
transcribe — D-63's three decisions (recorded in ROADMAP.md and repeated below in Phase Requirements)
are the only locked constraints in force, and CONTEXT.md, when it exists, supersedes nothing written
here that it does not explicitly override.

<phase_requirements>
## Phase Requirements

| Decision / Criterion | Description | Research Support |
|---|---|---|
| D-63.1 / Criterion 2, 3 | Team view is READ-ONLY; no code path writes `agent_scorecards`, `post_scores`, `posteriors`, `playbook` | See "Criterion 3 — the containment scan" and "Team view data sources" below |
| D-63.2 / Criterion 4, 5, 6 | Frequency stays a cascade decision; operator may override per channel with reason/author/timestamp/age; allocator-unsatisfiable values refused at entry | See "Frequency override" below |
| D-63.3 / Criterion 1 | Project selector; no view aggregates across assets | See "Project selector — the leakage audit" below |
| REQ-007 (constraining) | Growth & Analytics is the only scorer; self-assessment is refused at the row | `learning/scorecards.py::write_scorecard` — unaffected by this phase, cited for the containment scan's target list |
| REQ-008 | `config/invariants.yaml` is agent-read-only | Frequency override is NOT a config-file change; it is operator data through the dashboard, so REQ-008 does not gate it — see "Where an override should live" |
| REQ-028 | Autonomy graduation is per-channel; vocabulary lives in code | `ops/graduation.py` — cited as the direct precedent for how the frequency override should be modelled (level column + event log) |
| Open provenance question | Does REQ-033 cover an operator override, or does this need REQ-034? | See "The provenance question" below — framed, not resolved, per the roadmap's own instruction |

</phase_requirements>

## Summary

Three features of very different difficulty share one phase. The **project selector** is UI
plumbing wrapped around a real defect: three of five dashboard read paths already carry `asset_id`
on every row and simply never filter by it, and one (`ops/graduation.py::channel_autonomy_rows`)
does not even select `asset_id`, so it cannot be scoped without a code change first. The **Team
view** is not a UI problem at all — it is a data-modelling one. `pipeline_stages.output_json` is
per-**stage**, not per-**agent**, so it is the wrong table to read from; the real per-agent record
lives in `strategies.created_by_agent` and `tactics.owner_agent`, columns that already exist and are
already written, but that have never had a reader built against them for this purpose. Critique is
**persisted** (not transient — this settles the roadmap's central open question) but only for the
two authoring roles (`cmo`, `smm`); the five critics never receive critique themselves in this
design, because the critique round exists only at the portfolio level. That asymmetry has to be
stated in the UI, not designed around. The **frequency override** is the hardest of the three
because it changes an existing single-writer flow (`plan_from_constraints` reading
`channel.constraints_json["posts_per_week"]` directly) and interacts with a real, already-measured
defect in `strategy/allocator.py`: at the now-set `exploration_floor = 0.15`, exactly four weekly
volumes — 1, 2, 3, 7 — cannot land inside REQ-012's band no matter what the operator does, and this
phase is what first exposes that defect to an operator's own input rather than to the cascade's.

**Primary recommendation:** scope every existing portfolio-wide read by filtering in Python on the
`asset_id` already present in each row (matching the "two queries, whole portfolio" cost discipline
this codebase has already committed to); add `asset_id` to `channel_autonomy_rows`' SQL as a
prerequisite fix; build the Team view against `strategies`/`tactics`, not `pipeline_stages`; and
refuse — do not silently clamp — any frequency override that lands the channel's `posts_per_week` on
{1, 2, 3, 7} at the operator's own risk unless a from-scratch rounding fix ships alongside it.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|---|---|---|---|
| Project (asset) selector | Frontend Server (dashboard route layer) | Database (per-row `asset_id` already present) | Filtering happens in the route/presentation layer over data the DB layer already returns; no new query shape is needed except for `channel_autonomy_rows` |
| Team view (decisions, scorecards, critique) | Frontend Server (new dashboard route + new reader module) | Database (`strategies`, `tactics`, `agent_scorecards`, `pipeline_stages`) | Read-only aggregation across four existing tables; no business logic changes below the dashboard |
| Frequency override — storage | Database (new column(s) on `channels` or a new table) | — | Needs durable, queryable state with author/reason/timestamp, following the `channels.autonomy_level` + event-log precedent from REQ-028 |
| Frequency override — resolution | API / Backend (`orchestrator/stages/strategy_stage.py::run_calendar`) | — | The seam that already reads `plan.posts_per_week` is the correct interception point; this is business logic, not a dashboard concern |
| Frequency override — write path | Frontend Server (dashboard POST route) → API / Backend (a new `ops`-tier function) | — | Matches every existing state-changing dashboard route: the route calls exactly one `ops`/`strategy`-tier function, never composes SQL itself (07-UI-SPEC's established pattern) |
| Allocator satisfiability check | API / Backend (`strategy/allocator.py`) | Frontend Server (surfaces the refusal) | The math the check is against already lives in `strategy/allocator.py`; the dashboard's job is to call it before accepting an override, not to reimplement it |

## Standard Stack

No new libraries. This phase extends the existing FastAPI + HTMX + Jinja2 dashboard (Phase 7) and
the existing `psycopg`/Supabase Postgres data layer. All code patterns below are internal-convention
citations, not third-party API usage.

### Alternatives Considered

| Instead of | Could use | Tradeoff |
|---|---|---|
| Filtering existing portfolio-wide queries in Python | Adding `WHERE asset_id = %s` to every query | SQL-side filtering avoids transferring unselected assets' rows over the network, but breaks the "two queries, whole portfolio" cost discipline `ops/reporting.py` already documents (Cost & Performance renders the WHOLE portfolio on `/`, and only narrows per-asset when a selector is active on a *different* route/tab). Recommend: keep the existing whole-portfolio queries for the composed home page, and add a `WHERE asset_id = %s` variant only where a selector is genuinely scoping a single-asset view. Both are legitimate; the planner should pick per-view rather than uniformly. |
| A `channels` column pair for the frequency override | A new `frequency_overrides` table | See "Where an override should live" below — full trade-off table there. |

## Package Legitimacy Audit

Not applicable — this phase installs no external packages.

## Architecture Patterns

### System Architecture Diagram

```
                    ┌─────────────────────────────────────────────┐
                    │  GET /  and every dashboard route            │
                    │  (dashboard/routes/*.py)                     │
                    └───────────────┬───────────────────────────────┘
                                     │  asset_id from a new selector param
                                     ▼
        ┌─────────────────────────────────────────────────────────────────┐
        │  ops/reporting.py            ops/graduation.py                   │
        │  asset_spend_rows()          channel_autonomy_rows()  <-- FIX:   │
        │  channel_performance_rows()                          add asset_id│
        │  ops/submit.py                                                   │
        │  pending_approval_rows()  -- all return ALL assets today         │
        └───────────────┬───────────────────────────────┬─────────────────┘
                         │ filter by selected asset_id    │ (health/backups:
                         │ IN PYTHON, at the route layer   │  stay portfolio-wide
                         ▼                                 │  — see leakage audit)
        ┌────────────────────────────┐                     │
        │  Scoped view render          │◄───────────────────┘
        └────────────────────────────┘

   NEW: Team view read path                       NEW: Frequency override write path
   ┌────────────────────────────┐                  ┌───────────────────────────────┐
   │ GET /team (new route)       │                  │ POST /frequency/{ch}/override  │
   │  -> learning/team_view.py   │                  │  -> strategy/frequency.py       │
   │     (new reader, modelled   │                  │     set_frequency_override()    │
   │     on read_matured_        │                  │     (new fn, ops-tier)          │
   │     post_scores)            │                  └───────────────┬───────────────┘
   │  reads:                     │                                  │ writes channels.
   │   strategies.created_by_    │                                  │ frequency_override_*
   │     agent  (decisions)      │                                  │ (or new table)
   │   tactics.owner_agent       │                                  ▼
   │     (decisions)             │                  ┌───────────────────────────────┐
   │   agent_scorecards          │                  │ orchestrator/stages/           │
   │     (Growth's grades)       │                  │ strategy_stage.py::run_calendar │
   │   pipeline_stages.          │                  │  plan = plan_from_constraints() │
   │     output_json WHERE       │                  │  effective = override or        │
   │     stage_name='strategy_   │                  │              plan.posts_per_week│
   │     critique' (critique     │                  │  (cascade's own number stays    │
   │     verdicts, cmo/smm only) │                  │   visible alongside it)         │
   └────────────────────────────┘                  └───────────────┬───────────────┘
                                                                     ▼
                                                     ┌───────────────────────────────┐
                                                     │ strategy/allocator.py          │
                                                     │ allocate_exploration_slots()    │
                                                     │  -- REFUSE volumes {1,2,3,7}    │
                                                     │  at floor=0.15 (criterion 6)    │
                                                     └───────────────────────────────┘
```

### Recommended Project Structure

No new top-level package. Add:
```
dashboard/routes/
├── team.py              # new — the Team view (read-only)
└── frequency.py          # new — the Frequency tab (one state-changing route + reads)
learning/
└── team_view.py           # new — the typed accessor(s) for agent_scorecards, decisions
strategy/
└── frequency.py           # new — set_frequency_override / resolve_effective_frequency,
                            #        the ops-tier function the dashboard route calls
db/migrations/
└── 0NN_frequency_override.sql   # new — see "Where an override should live"
```
This mirrors the existing convention exactly: `dashboard/routes/graduation.py` is a thin caller of
`ops/graduation.py`; `dashboard/routes/backups.py` is a thin caller of `ops/backup.py`. The Team view
and Frequency tab should be thin callers of new `learning/` and `strategy/` modules respectively —
never composing SQL or writing tables directly from `dashboard/`.

### Pattern 1: Read-only dashboard section, composed into the home page
**What:** A `*_context(conn)` function returning a plain dict, called both by the section's own
`GET` route and by `dashboard/routes/home.py`'s `_merge` wrapper so a failure in one section does not
blank the page.
**When to use:** Team view and (if added to the composed home page) Frequency tab.
**Example (existing code, this session, `dashboard/routes/health.py:82-104`):**
```python
def health_context(conn, *, limit: int | None = FINDING_DISPLAY_LIMIT) -> dict:
    run = latest_health_run(conn)
    if not run["checked"]:
        return {"checked": False, "checked_at": None, "findings": [], "hidden": 0,
                "total_findings": 0}
    ...
```
Team view's `team_context(conn, *, asset_id)` should follow this exact shape.

### Pattern 2: State-changing dashboard route calls exactly one `ops`/`strategy`-tier function
**What:** The route never composes SQL and never updates a governed column directly — it calls one
named function, which is the sole legal writer, and that function does the event-log write, the
idempotency, and the `from`/`to` capture.
**When to use:** The frequency-override POST route.
**Example (existing code, this session, `dashboard/routes/graduation.py:97-123`):**
```python
@router.post("/graduation/{channel_id}/gate", ..., dependencies=[Depends(require_csrf)])
def force_gate(request: Request, channel_id: int) -> HTMLResponse:
    with get_conn() as conn:
        demote(conn, channel_id, reason=DEMOTED_BY_OPERATOR)
        log_event(conn, "dashboard.force_gated", channel_id=channel_id)
        row = _row_for(conn, channel_id)
    ...
```
The frequency route should call one function, e.g. `strategy.frequency.set_override(conn,
channel_id, posts_per_week=..., reason=..., author="operator")`, and nothing lower.

### Pattern 3: Single typed accessor for a guarded/no-reader-yet table
**What:** A narrow, keyword-only, `asset_id`-scoped reader function that lives beside the table's
writer, rather than a raw `SELECT` composed at the call site.
**When to use:** Reading `agent_scorecards` for the Team view — no reader exists today (verified this
session: `grep -rn "SELECT.*agent_scorecards" --include=*.py` outside `tests/` returns nothing).
**Example (existing code, this session, `learning/scorecards.py:474-530`):**
```python
def read_matured_post_scores(
    conn: psycopg.Connection, *, asset_id: int
) -> tuple[MaturedPostScore, ...]:
    if isinstance(asset_id, bool) or not isinstance(asset_id, int):
        raise TypeError(...)
    rows = conn.execute(
        "SELECT s.publication_id, ... FROM post_scores s JOIN publications p ..."
        " WHERE s.matured_at IS NOT NULL AND i.asset_id = %s ORDER BY s.publication_id",
        (asset_id,),
    ).fetchall()
    ...
```
A new `learning/team_view.py::read_agent_scorecards(conn, *, asset_id: int | None)` should follow
this shape. `asset_id` must be **nullable** here (unlike `read_matured_post_scores`), because
`agent_scorecards.asset_id` is itself nullable (portfolio-wide scorecards are a real, written shape —
`db/migrations/002_full_schema.sql:569`: `asset_id BIGINT REFERENCES assets(id) ON DELETE RESTRICT`,
no `NOT NULL`) — a reader that forbade `None` would be unable to render a scorecard the system
legitimately writes.

### Anti-Patterns to Avoid
- **Reading `pipeline_stages.output_json` to attribute a decision to an agent.** `pipeline_stages`
  has no `agent_role` column at all (`db/migrations/001_ops_core.sql:65-77`:
  `id, run_id, stage_name, status, started_at, heartbeat_at, completed_at, output_json, retry_count,
  error` — no agent column). One stage covers multiple agents' work (`strategy_cascade` covers both
  CMO and SMM; `strategy_tactics` covers four specialists at once). Parsing the JSON blob to guess
  which sub-object belongs to which agent is fragile and duplicates information the schema already
  states cleanly in `strategies.created_by_agent` and `tactics.owner_agent`.
- **Filtering the Approval Queue, Cost & Performance, or Autonomy panel by adding a `WHERE asset_id`
  clause to every existing query without checking whether the composed home page still wants the
  whole portfolio.** `/` composes all five sections in ONE connection and is explicitly documented as
  a portfolio view; a selector that silently narrows the composed page's queries would change Phase
  7's contract. Scope the *new* per-asset views; do not retrofit `/` without a decision the planner
  should surface (does `/` gain a selector too, or stay portfolio-wide with a link to per-asset
  detail?).
- **Writing the frequency override into `config/invariants.yaml` or a per-asset YAML file.** REQ-008
  makes `config/invariants.yaml` agent-read-only and its whole design assumes governance values that
  change rarely and are edited by the operator directly in a text file. A frequency override is
  operator DATA entered through a live UI, changes per-channel, needs an audit trail (author,
  reason, timestamp, supersession), and needs to be queried inside a database transaction alongside
  `channels`/`strategies` rows — none of which fits the YAML file's contract or its read path
  (`config/settings.py`, loaded once at process start, not re-read per request).

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---|---|---|---|
| Detecting a dashboard-side write to a guarded table | A new regex/string scan from scratch | Reuse `tests/test_sandbox_writer.py`'s pattern: `GUARDED_TABLE_WRITERS` name-list (`write_post_score`, `write_scorecard`, `write_playbook_entry`, `update_posterior`, `seed_prior`) checked BY NAME, imported alongside Rule W/Rule D from `tests/test_scorecard_writer.py` | `tests/test_scorecard_writer.py`'s ORIGINAL scan (still unfixed — see WINDOWS #57 below) only catches raw SQL string literals and one named function (`activate_strategy`). It has **no rule for a plain Python call** to `write_scorecard`/`write_post_score`/etc. — `from learning.scorecards import write_scorecard` in `dashboard/` would pass it silently. `tests/test_sandbox_writer.py` already built and proved the fix for Phase 8; Phase 9's own scan should copy that fix, not reproduce the blind spot a third time. |
| Computing whether a weekly post count is allocator-satisfiable | A new ad-hoc `slots * floor` check in the dashboard route | Call `strategy.allocator.allocate_exploration_slots(slots, floor)` and `exploration_share(slots, floor)` directly, comparing against `EXPLORATION_FLOOR_BAND[1]` | The allocator already owns this arithmetic and its own docstring states the ruling precisely ("the band bounds the FLOOR an operator may set... not... the resulting share"). A second implementation in the dashboard is exactly the kind of drift this project's evidence discipline exists to prevent. |
| A per-channel "current autonomy level" or "current frequency" audit trail | A dashboard-local log table | Follow `ops/graduation.py`'s existing precedent: a column on the owning row (`channels.autonomy_level`) for CURRENT state, plus `log_event(conn, "graduation.promoted"/"graduation.demoted", channel_id=..., reason=...)` in the shared `events` table for history | This is the identical shape the frequency override needs (current value + reason + author + timestamp + history), and it is already proven, tested, and read by `channel_autonomy_rows`'s `_AUTONOMY_PANEL_SQL` `LEFT JOIN LATERAL` pattern. |

**Key insight:** every piece of machinery this phase needs a "don't hand-roll" answer for already
exists in this codebase, built for an almost-identical problem in an earlier phase. The risk here is
not missing a library — it is not noticing the precedent and rebuilding a weaker version of it.

## Common Pitfalls

### Pitfall 1: Treating "the row has `asset_id`" as "the view is scoped"
**What goes wrong:** `asset_spend_rows`, `channel_performance_rows`, and `pending_approval_rows` (via
`_approval_states`) all already SELECT `asset_id` into every row they return — verified this session
by reading each query. It is tempting to conclude these are "already scoped" because the data is
there. They are not: none of the three has a `WHERE asset_id = %s` clause or any parameter that would
narrow them, and none of their route-layer callers filters the result either. A second asset's rows
are present in the Python list returned to every existing route today; the only reason production
never shows this is that production has exactly one asset (`assets.id=6`, per the phase brief).
**Why it happens:** the per-asset test suite has only ever run these functions against a single
seeded asset (or, per `tests/test_dashboard_performance.py:485`, against exactly two, but that test
targets the query-COUNT contract, not a filtering contract — nothing in this codebase currently
asserts that asset A's rows are ABSENT from a view scoped to asset B, because no view is scoped at
all yet).
**How to avoid:** treat "carries `asset_id`" and "is filtered by `asset_id`" as two separate,
independently-necessary properties. Add the filter at the route layer (in Python, over the
already-fetched rows, to preserve the "two queries regardless of asset count" cost discipline) for
every view the planner decides should be single-asset-scoped.
**Warning signs:** a test that seeds two assets and asserts on the RETURN VALUE'S row count for a
NARROWED view, not merely on query count or on the presence of both assets' data somewhere in an
unfiltered return.

### Pitfall 2: `channel_autonomy_rows` cannot be scoped without a prior code change
**What goes wrong:** unlike the three views above, `ops/graduation.py`'s `_AUTONOMY_PANEL_SQL`
(`ops/graduation.py:404-417`) does not select `asset_id` at all:
```sql
SELECT c.id, c.platform, c.handle, c.autonomy_level, c.status,
       e.category, e.ts, e.detail
  FROM channels c
  LEFT JOIN LATERAL (...) e ON TRUE
 ORDER BY c.platform, c.handle, c.id
```
`channels.asset_id` exists on the table (`db/migrations/002_full_schema.sql:89`:
`asset_id BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT`), so `c.asset_id` is available to
add, but a planner who assumes "just filter the existing rows in Python like the other three views"
will find there is nothing to filter ON — the row has no asset attribution at all in its current
shape. This is the one place in the leakage audit where the fix must touch the SQL, not just the
route.
**Why it happens:** `channel_autonomy_rows` was written for a portfolio-wide single-asset-in-production
world (Phase 7) where there was no reason to select a column nothing consumed.
**How to avoid:** add `c.asset_id` to the SELECT list and to the returned dict BEFORE attempting to
filter this view by project.
**Warning signs:** a `KeyError: 'asset_id'` on the Autonomy panel's row dict, or (worse) a silent
`None`/absent key that a naive `.get("asset_id")` filter treats as "matches every asset".

### Pitfall 3: Assuming critique is symmetric across all seven agents
**What goes wrong:** criterion 2 asks the Team view to show, for each of the seven agents, "critique
received from peers." Verified this session (`strategy/critique.py`'s module docstring and
`orchestrator/stages/strategy_stage.py:440-490`, `run_critique`): the critique round runs **once per
cascade run, against the PORTFOLIO strategy only**, and is judged by exactly the five roles
`agents/roster.py::critic_roles()` returns — derived as "the roster minus the authors"
(`agents/roster.py:367-369`: `AUTHORING_ROLES: tuple[str, ...] = ("cmo", "smm")`), i.e.
`copywriter, art_director, video_producer, growth_analytics, community_manager`. Those five agents
**give** critique; they never **receive** it in this cascade, because tactics (their own output) are
never critiqued — `strategy_stage.py:453-464`'s own comment states plainly: "What this stage does NOT
review... The round is per RUN, not per level... So activation is restricted to the row that was
actually critiqued." A Team view that shows an empty "critique received" panel for
`copywriter`/`art_director`/`video_producer`/`growth_analytics`/`community_manager` is not a bug or a
cold-start artifact — it is the honest state of a design where only `cmo` and `smm` are ever
critiqued.
**Why it happens:** the roadmap's criterion 2 reads as if all seven agents symmetrically both give
and receive critique; the actual cascade is asymmetric by design (05-04's rubric-bound, single-round
architecture).
**How to avoid:** the Team view's copy for the five critic-only roles should say something like "This
agent reviews others' strategy; its own tactics are not currently critiqued by peers" rather than
rendering a silently-empty section that reads as a data gap.
**Warning signs:** a UAT reviewer asking "why does the Copywriter never show any critique it
received" after the empty state has shipped as if it were cold-start-only.

### Pitfall 4: Confusing "no legal floor works for 7/week" with "7 is refused"
**What goes wrong:** `.planning/GOVERNANCE-KEYS.md`'s own language ("no legal `exploration_floor`
works for exactly 7 posts/week") is about the FLOOR side of the equation — it says no choice of
`exploration_floor` in the legal [0.15, 0.25] band produces an in-band SHARE at 7 slots/week. It does
NOT mean `strategy/allocator.py` currently refuses 7 posts/week — it does not; it silently records
`share_above_band=True` and proceeds (`strategy/allocator.py:294-311`,
`allocate_exploration_slots`: "It may be above the band's top at small weekly volumes; that is the
module docstring's ruling and it is not clamped here or anywhere"). Criterion 6 is asking Phase 9 to
CHANGE this for operator-entered overrides specifically — either fix the rounding globally, or refuse
these values AT THE OVERRIDE ENTRY POINT. Conflating "the module already refuses this" with "the
module already flags this" will produce a plan that adds no new control at all.
**How to avoid:** the Validation Architecture section below states the exact computed set; treat
`share_above_band=True` (existing, informational) and "REFUSED AT ENTRY" (criterion 6's new
requirement) as two different mechanisms, one of which does not exist yet.
**Warning signs:** a plan that cites `share_above_band` as if it already satisfies criterion 6.

## Code Examples

### The exact leakage audit, verified this session

| Read path | File:function | Selects `asset_id`? | Filters by it? | Verdict |
|---|---|---|---|---|
| Spend per asset | `ops/reporting.py::asset_spend_rows` (line 92-117) | Yes, `asset_id: int(asset_id)` per row | No — `SELECT ... FROM assets a LEFT JOIN cost_ledger c ...` has no `WHERE a.id = %s` | **UNSCOPED, filterable in Python** |
| Channel performance | `ops/reporting.py::channel_performance_rows` (line 179-283) | Yes, `"asset_id": asset_id` per row | No — driven `FROM channels ch` with no asset predicate | **UNSCOPED, filterable in Python** |
| Approval queue | `ops/submit.py::pending_approval_rows` → `_approval_states` (line 1326-1394) | Yes, `"asset_id": row[5]` per row | No — `clauses` only ever add `a.decided_at IS NULL` / `a.id = %s`, never an asset predicate | **UNSCOPED, filterable in Python** |
| Autonomy panel | `ops/graduation.py::channel_autonomy_rows` / `_AUTONOMY_PANEL_SQL` (line 404-466) | **No** — `SELECT c.id, c.platform, c.handle, c.autonomy_level, c.status, e.category, e.ts, e.detail FROM channels c ...` | No | **UNSCOPED, needs a SQL change before it can be filtered at all** |
| Health findings | `ops/reporting.py::latest_health_run` + `ops/health.py`'s `Finding` dataclass (`ops/health.py:158-171`: `kind, subject, title, body, detail` — no asset/channel field) | No — `Finding` has structurally no asset dimension | N/A | **PORTFOLIO-WIDE BY DESIGN** — flag as an explicit exception to criterion 1, not a leak to fix (see Pitfall discussion below) |
| Backups panel | `dashboard/routes/backups.py::backups_context` (reads the filesystem manifest of the newest whole-database snapshot) | N/A — one backup covers the whole Postgres instance | N/A | **PORTFOLIO-WIDE BY DESIGN** — a backup is not a per-asset artifact; scoping it would misrepresent what was actually backed up |
| Matured post scores (the "good" example) | `learning/scorecards.py::read_matured_post_scores` (line 474-530) | Yes, and REQUIRED, keyword-only | Yes — `WHERE ... i.asset_id = %s`, and raises `TypeError` if `asset_id` is not an `int` | **PROPERLY SCOPED — the pattern to copy** |

Health and Backups are not oversights to close; they are two views whose subject matter has no
per-asset dimension at all. The planner should record this explicitly in the phase's own
Validation Architecture (below) rather than let a blanket "every dashboard view is scoped" reading of
criterion 1 force an artificial asset filter onto data that is not about any one asset.

### The Team view's real data sources (not `pipeline_stages`)

```sql
-- "Decisions taken", per agent, asset-scoped via the strategy chain:
-- cmo:      strategies WHERE level = 'portfolio' AND created_by_agent = 'cmo'
--           (strategy/cmo.py:376: created_by_agent=CMO_AGENT_ROLE)
-- smm:      strategies WHERE level IN ('asset','channel') AND created_by_agent = 'smm'
--           (strategy/cascade.py:399,466: created_by_agent=SMM_AGENT_ROLE)
-- copywriter / art_director / video_producer / community_manager:
--           tactics WHERE owner_agent = '<role>' (via tactics.strategy_id -> strategies.asset_id)
-- growth_analytics: writes no strategies/tactics row (tactic_roles() excludes it by schema,
--           agents/roster.py:391-403) -- its "decision" IS the scorecard it writes for others.
SELECT id, level, channel_id, created_by_agent, created_at, constraints_json, hypotheses_json
  FROM strategies
 WHERE asset_id = %(asset_id)s AND created_by_agent = %(agent_role)s
 ORDER BY created_at DESC;
```

Both `strategies.asset_id` (`db/migrations/002_full_schema.sql:236`:
`asset_id BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT`) and `strategies.created_by_agent`
(`db/migrations/002_full_schema.sql:250`: `created_by_agent TEXT NOT NULL`) are `NOT NULL`, so this
query needs no null-handling for the asset or agent-attribution dimensions — a real improvement over
`pipeline_stages`, which has no agent column to filter on at all.

### Critique is persisted — settling the roadmap's open question

`strategy/critique.py`'s own module docstring (lines 44-52) states the mechanism directly: *"A
blocked critique is NOT a stage failure... so it has to be PERSISTED into the stage's `output_json`
alongside all five verdicts."* Confirmed at the write site, `orchestrator/stages/strategy_stage.py:
468-478`:
```python
outcome = critique_draft(conn, strategy=portfolio, asset_id=asset_id,
                          context={"run_id": run_id, "stage_id": stage_id})
return {"asset_id": asset_id, "strategy_id": portfolio.id, "enforced": True,
        **outcome.as_output(), ...}
```
This return dict becomes `pipeline_stages.output_json` for the `strategy_critique` stage row
(`STAGE_CRITIQUE = "strategy_critique"`, `orchestrator/stages/strategy_stage.py:102`). So: **critique
is persisted, not transient** — it survives past the cascade run and is queryable, by joining
`pipeline_stages` (`stage_name = 'strategy_critique'`) back to the `run_id`/`asset_id` it belongs to.
What is NOT true is that all seven agents receive it (see Pitfall 3) — the honest framing for the
Team view is "critique is a real, persisted record, but only `cmo` and `smm` are ever its subject."

## State of the Art

Not applicable in the conventional sense — this phase extends internal conventions established in
Phases 5-8 of this same project, verified directly against source rather than against external
publication dates.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|---|---|---|
| A1 | A `channels`-column-pair (or sibling `frequency_overrides` table) plus an `events` log entry is the right shape for the override, mirroring `channels.autonomy_level` | "Don't Hand-Roll" / Architecture | Low — this is a design recommendation the planner is free to substitute; the roadmap explicitly asks for options with trade-offs, not a single answer |
| A2 | The composed home page (`/`) should stay portfolio-wide and the project selector should apply to NEW or newly-scoped per-asset views, rather than narrowing `/` itself | "Anti-Patterns to Avoid" | Medium — if the planner instead narrows `/` itself, every `_FALLBACKS` entry in `dashboard/routes/home.py` and the whole five-section composition needs re-auditing for a second dimension of failure (missing section AND wrong asset) |
| A3 | Health and Backups should be documented as portfolio-wide EXCEPTIONS to criterion 1 rather than forced into per-asset scoping | Code Examples / leakage audit table | Medium — if the operator actually wants per-asset health (e.g., per-asset scraper block rate is already per-PLATFORM in `ops/health.py::_block_rate`, which could in principle be extended to per-asset), this assumption undersells what's buildable; flagged explicitly for CONTEXT.md discussion |

**All other claims in this document are `[VERIFIED]`** against source read directly this session (file
paths and line numbers cited inline) or are `[VERIFIED: tool]` computed values (the allocator
satisfiability table below, executed against the real `strategy/allocator.py` formula this session).
None rest on training-data recall of this project's own code.

## Open Questions

1. **Does REQ-033's provenance vocabulary cover an operator override, or does this need REQ-034?**
   - What we know: REQ-033 (`.planning/REQUIREMENTS.md:450-482`) draws a binary distinction —
     "synthetic prior" (the system imagined it) vs. "observed posterior" (the world did it) — and its
     one built implementation, migration 018's `sandbox_verdicts.provenance` column, is a CHECK
     constraint with exactly one legal value: `CHECK (provenance IN ('sandbox'))`
     (`db/migrations/018_sandbox_verdicts.sql:92-93`, verified this session). This is not a general
     synthetic/measured framework reusable elsewhere — it is narrowly scoped to the sandbox's own
     table.
   - What's unclear: an operator override is neither synthetic (the system did not imagine it) nor
     measured (it is not an observation about content performance) — it is a third class,
     human-directed, that REQ-033's existing binary was never built to hold.
   - Recommendation: this is explicitly the roadmap's own open question, framed here rather than
     resolved, per the roadmap's instruction. Two honest paths: (a) write REQ-034 naming a
     three-way vocabulary (synthetic / measured / operator-directed) and give the frequency-override
     table its own `provenance`-style column under that new requirement, or (b) treat the override's
     `author`/`reason`/`timestamp` fields as sufficient provenance on their own, without inventing a
     shared vocabulary column, on the grounds that this data was never going to be blended into
     `post_scores`/`posteriors`/`playbook` the way REQ-033 is defending against. Both are defensible;
     CONTEXT.md should record which the operator picked and why.

2. **Should `/` (the composed home page) gain the project selector, or only the newly-scoped
   sub-views?**
   - What we know: `/` currently renders all five Phase-7 sections portfolio-wide in one connection
     (`dashboard/routes/home.py`). Narrowing it changes an established Phase 7 contract.
   - What's unclear: whether the operator wants "the whole system, one page" to remain the entry
     point (with per-asset detail one click away) or wants `/` itself to become "my selected
     project's view."
   - Recommendation: default to leaving `/` portfolio-wide (lowest risk to Phase 7's existing
     contract and tests) and add the selector to new/scoped views only, flagged for confirmation.

## Environment Availability

Not applicable — no new external dependency, tool, runtime, or service is introduced by this phase.
All work is against the already-provisioned Supabase Postgres connection and the already-running
dashboard FastAPI service.

## Validation Architecture

### Test Framework

| Property | Value |
|---|---|
| Framework | `pytest` (existing, project-wide) |
| Config file | `pyproject.toml` (markers declared there; verified this session — `pyproject.toml:6`) |
| Quick run command | `C:\Users\dangh\Projects\media\.venv\Scripts\python.exe -m pytest tests/test_dashboard_<new_file>.py -q` |
| Full suite command | `C:\Users\dangh\Projects\media\.venv\Scripts\python.exe -m pytest tests/ -q -m "slow or not slow"` (this is the project's own documented full-suite invocation, `.planning/HANDOFF.md:1382`; **do not run it during planning or research** — it is ~3,500 tests and, per the phase brief, ~13 hours) |

### Phase Requirements → Test Map

| Req/Criterion | Behavior | Test Type | Automated Command | File Exists? |
|---|---|---|---|---|
| Criterion 1 — leakage | Two seeded assets; a view scoped to asset A returns zero rows belonging to asset B | unit/integration | `pytest tests/test_dashboard_<selector>.py -k two_asset -x` | ❌ Wave 0 — build on the existing two-asset seeding helper already present at `tests/test_dashboard_performance.py:485` (`_seed_asset(db, "port-b", "Port B")`) |
| Criterion 1 — `channel_autonomy_rows` fix | The Autonomy panel's row carries `asset_id` and can be filtered | unit | `pytest tests/test_dashboard_graduation.py -k asset_id -x` | ❌ Wave 0 — this is a NEW assertion; the row shape must change before it can be tested |
| Criterion 2 — Team view renders all seven roles | All seven `AgentRole` values (`cmo, smm, copywriter, art_director, video_producer, growth_analytics, community_manager` — `agents/hypotheses.py:151-159`, verified this session) appear, with Growth's `unassessable` status shown, not omitted | unit | `pytest tests/test_dashboard_team.py -k seven_roles -x` | ❌ Wave 0 |
| Criterion 3 — containment scan (name-based) | The dashboard package calling `write_scorecard`/`write_post_score`/`write_playbook_entry`/`update_posterior`/`seed_prior` BY NAME (no SQL literal at the call site) is caught | static/AST | `pytest tests/test_dashboard_writer.py -k guarded_table_writers -x` | ❌ Wave 0 — build by importing `GUARDED_TABLE_WRITERS`-style detection from `tests/test_sandbox_writer.py` (lines ~122-141), NOT from `tests/test_scorecard_writer.py`'s original, which WINDOWS #57 (`.planning/WINDOWS.md:74`) documents as still missing this exact rule |
| Criterion 4 — override recorded with value/reason/author/timestamp/age; refused with no reason | An override with `reason=None` or `reason=""` is refused | unit | `pytest tests/test_frequency_override.py -k requires_reason -x` | ❌ Wave 0 |
| Criterion 5 — cascade value used when no override exists | `run_calendar` with no active override reads `plan.posts_per_week` unchanged (regression against the existing behavior) | unit | `pytest tests/test_strategy_cycle.py -k no_override_uses_cascade_value -x` | ❌ Wave 0 — extend the existing `strategy_stage`/`run_calendar` test module |
| Criterion 6 — unsatisfiable volumes refused at entry | Setting an override to 1, 2, 3, or 7 posts/week (at the live `exploration_floor = 0.15`) is refused with a named reason; 4-6, 8-21 are accepted | unit | `pytest tests/test_frequency_override.py -k unsatisfiable_volumes -x` | ❌ Wave 0 — see the exact computed table below |

### Criterion 6 — the exact satisfiability table, computed this session

`config/invariants.yaml:463` currently reads `exploration_floor: 0.15` (verified this session by
direct read). `strategy/cascade.py:124` fixes `MAX_POSTS_PER_WEEK = 21` (verified this session).
Running `strategy/allocator.py`'s own formula — `share = ceil(slots * floor) / slots`, compared
against `EXPLORATION_FLOOR_BAND[1] = 0.25` (`strategy/allocator.py:197`, verified this session) — for
every `slots` in `1..21`, executed this session with the real Python `math.ceil`:

```
UNSATISFIABLE (share > 0.25, so REFUSED-AT-ENTRY candidates):
  1 -> 1.0000     2 -> 0.5000     3 -> 0.3333     7 -> 0.2857

SATISFIABLE (share <= 0.25, all 17 remaining legal volumes):
  4 -> 0.2500   5 -> 0.2000   6 -> 0.1667   8 -> 0.2500   9 -> 0.2222
 10 -> 0.2000  11 -> 0.1818  12 -> 0.1667  13 -> 0.1538  14 -> 0.2143
 15 -> 0.2000  16 -> 0.1875  17 -> 0.1765  18 -> 0.1667  19 -> 0.1579
 20 -> 0.1500  21 -> 0.1905
```

This matches `.planning/GOVERNANCE-KEYS.md`'s own independently-computed table (lines 70-75) exactly,
cross-checked by re-running the arithmetic this session rather than trusting the document alone. The
planner's decision (per criterion 6's own text, "deciding which is the planner's call") is between:

- **Fix the rounding** in `strategy/allocator.py` so no weekly volume can produce a share above the
  band — this is a change to shared cascade-facing code, not just to the override path, and would
  also silently change what the CASCADE itself produces at 1/2/3/7 posts/week, not only what an
  operator can request.
- **Refuse the override at entry** for {1, 2, 3, 7} with a named reason (e.g.
  `FrequencyOverrideUnsatisfiable`), leaving the allocator's existing behavior (and the cascade's own
  ability to still land on 1/2/3/7 with `share_above_band=True` recorded, unchanged) exactly as it is
  today. This is the narrower, lower-risk fix and does not touch code outside this phase's declared
  scope.

## Security Domain

`security_enforcement` is `true` in `.planning/config.json` (verified this session, no override) at
`security_asvs_level: 1`.

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---|---|---|
| V1 Architecture | Yes | Reuse the existing "route is a thin caller of one `ops`/`strategy`-tier function" pattern (Architecture Pattern 2 above); no new architectural tier is introduced |
| V2 Authentication | No (unchanged) | D-57: Tailscale is the only authentication for this whole dashboard; this phase does not change that boundary |
| V4 Access Control | Yes (constraining, per D-63.1) | The containment scan (criterion 3) is the access-control mechanism — no dashboard code path may write `agent_scorecards`/`post_scores`/`posteriors`/`playbook`. See "Don't Hand-Roll" for the exact reuse target and WINDOWS #57 for the exact gap in the existing scan that must not be inherited. |
| V5 Input Validation | Yes | The frequency-override POST route must validate `posts_per_week` is an integer in `1..MAX_POSTS_PER_WEEK` (reuse `strategy/cascade.py`'s own bound, `MAX_POSTS_PER_WEEK = 21`) AND run the allocator-satisfiability check (criterion 6) before writing anything |
| V13 API and Web Service | Yes (constraining, per D-57) | Every new state-changing route (`POST /frequency/{channel_id}/override`, and any Team-view POST if one is ever added — though D-63.1 says none should exist) MUST carry `dependencies=[Depends(require_csrf)]`, following `dashboard/auth.py`'s existing, single, uniformly-applied scheme — `tests/test_dashboard_csrf.py::test_every_state_changing_route_carries_the_csrf_dependency` already walks the live route table and will fail if a new POST route omits it |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---|---|---|
| Cross-site request forgery on the frequency-override POST (no session cookie, D-57 makes this the PRIMARY threat model for any state-changing route) | Spoofing / Elevation of Privilege | `dashboard/auth.py::require_csrf` — synchronizer token + Origin/Referer check, exactly as every existing state-changing route already uses |
| A second writer of `agent_scorecards`/`post_scores`/`posteriors`/`playbook` reached via a named Python call rather than raw SQL | Tampering | Name-based AST scan reusing `tests/test_sandbox_writer.py`'s `GUARDED_TABLE_WRITERS` pattern (see "Don't Hand-Roll" and WINDOWS #57) — the ORIGINAL `tests/test_scorecard_writer.py` scan does not catch this today |
| An asset-A operator viewing an asset-B-scoped dashboard tab and being shown asset-B's spend/performance/queue rows (D-57 means EVERY tailnet device has full access — there is no per-asset access control, only per-asset DATA correctness) | Information Disclosure | The leakage-audit fixes above (filter in Python on `asset_id`, add `asset_id` to `channel_autonomy_rows`) — note this is a data-correctness threat, not an authorization threat, since D-57 already grants any tailnet device full access to every asset; the risk is an operator mis-reading which project's numbers they are looking at, not an unauthorized party reaching data they should not |
| A stale frequency override silently overriding a cascade that has since changed its own recommendation, with the operator unaware the override is stale | Repudiation / a "quiet decision drift" failure mode named explicitly in D-63.2 | Surface the override's AGE wherever the effective number is shown (D-63.2's own stated requirement) — no STRIDE-standard mitigation exists for this; it is a UI/product control, not a security control, but is included here because D-63.2 frames it as the primary risk this phase must design against |

## Sources

### Primary (HIGH confidence — read directly this session)
- `.planning/ROADMAP.md` (lines 782-870, the full Phase 9 section) — the scope statement
- `.planning/phases/07-dashboard-graduation-and-hardening/07-UI-SPEC.md` (full file) — the design contract this phase extends
- `.planning/phases/07-dashboard-graduation-and-hardening/07-CONTEXT.md` (full file) — D-56/D-57/D-58
- `.planning/REQUIREMENTS.md` — REQ-007, REQ-008, REQ-012, REQ-028, REQ-033 (full text of each)
- `.planning/GOVERNANCE-KEYS.md` (full file) — exploration_floor recommendation and its own satisfiability table, cross-checked by re-computation
- `.planning/WINDOWS.md` — entry #51 and #57 (REQ-007 scan gaps)
- `config/invariants.yaml:443-463` — `exploration_floor: 0.15` confirmed live
- `db/migrations/001_ops_core.sql`, `002_full_schema.sql`, `018_sandbox_verdicts.sql` — schema for `pipeline_runs`, `pipeline_stages`, `channels`, `assets`, `strategies`, `tactics`, `agent_scorecards`, `sandbox_verdicts`
- `ops/reporting.py`, `ops/graduation.py`, `ops/health.py`, `ops/submit.py` (relevant functions, full read)
- `dashboard/routes/{home,performance,approvals,graduation,health,backups}.py`, `dashboard/app.py`, `dashboard/auth.py`, `dashboard/templates/base.html` (full read)
- `agents/hypotheses.py` (AgentRole, CritiqueVerdict, CONSTRAINT_DOMAINS), `agents/roster.py` (`critic_roles`, `tactic_roles`, `AUTHORING_ROLES`)
- `strategy/critique.py`, `strategy/cascade.py`, `strategy/allocator.py`, `orchestrator/stages/strategy_stage.py` (relevant functions, full read)
- `learning/scorecards.py`, `learning/agent_kpis.py` (full read)
- `tests/test_sandbox_writer.py` (the fixed name-based scan pattern), `tests/test_dashboard_performance.py` (existing two-asset seeding helper)
- `strategy/allocator.py`'s satisfiability formula — re-executed against live source this session via `C:\Users\dangh\Projects\media\.venv\Scripts\python.exe`, not merely cited from GOVERNANCE-KEYS.md

### Secondary (MEDIUM confidence)
None — no web search or external documentation lookup was performed. This is a pure internal-codebase
research task with no new libraries; `.planning/config.json` has every external search provider
(`brave_search`, `exa_search`, `firecrawl`, `tavily_search`, `ref_search`, `perplexity`, `jina`) set to
`false`, and none was needed for the scope of this phase.

### Tertiary (LOW confidence)
None.

## Metadata

**Confidence breakdown:**
- Project selector (leakage audit): HIGH — every query read directly this session, every claim tied
  to a specific line range
- Team view data sources: MEDIUM — the tables and their write paths are fully verified, but no reader
  has ever been built or run against `agent_scorecards`/`strategies`/`tactics` for this purpose, so
  the recommended query shapes are designed, not battle-tested
- Frequency override mechanism: HIGH for the satisfiability numbers (independently recomputed against
  live source); MEDIUM for the storage-shape recommendation (a design choice, not a verified fact)
- Provenance question: explicitly unresolved, framed per the roadmap's own instruction

**Research date:** 2026-09-08
**Valid until:** This research is tied to the exact state of `exploration_floor` (0.15,
`config/invariants.yaml:463`) and the exact set of dashboard routes present at HEAD. If the operator
changes `exploration_floor` before this phase is planned, re-run the satisfiability computation in
"Criterion 6" above — the {1,2,3,7} set is specific to floor=0.15 and will change at a different
floor. Otherwise valid for the life of this phase (no external dependency to go stale).
