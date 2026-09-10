# Phase 9: Project Selector, Team View, Frequency Override — Pattern Map

**Mapped:** 2026-09-08
**Files analyzed:** ~9 new/modified files (route+template+test triples for Team view and
Frequency tab, plus 4 read-path fixes, 1 migration, 1 containment-scan extension, 1
`run_calendar` seam)
**Analogs found:** 8 / 10 (2 explicit NO ANALOG EXISTS)

All excerpts below are VERIFIED by direct read this session unless marked INFERRED.

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|---|---|---|---|---|
| `dashboard/routes/team.py` (new) | route + reader | request-response, CRUD-read | `dashboard/routes/health.py` | role-match (read-only panel, own empty-state split) |
| `learning/team_view.py` (new) | service/accessor | CRUD-read | `learning/scorecards.py::read_matured_post_scores` | exact (asset-scoped typed reader) |
| `dashboard/routes/frequency.py` (new) | route | request-response, event-driven write | `dashboard/routes/graduation.py` | exact (one CSRF POST → one ops-tier fn → re-read row) |
| `strategy/frequency.py` (new) | service | CRUD write + validation | `ops/graduation.py` (`demote`, `channel_autonomy_rows`) | role-match (current-value column + `log_event` history, same shape D-64 asks for) |
| `db/migrations/019_frequency_override.sql` (new) | migration | CRUD | `db/migrations/018_sandbox_verdicts.sql` | exact (new table, provenance-style `TEXT NOT NULL` no `DEFAULT`, named `CHECK`) |
| `tests/test_dashboard_team.py` (new) | test | request-response | `tests/test_dashboard_graduation.py` | exact (TestClient harness, `clean_b5_tables`, seeding helpers) |
| `tests/test_frequency_override.py` (new) | test | CRUD | `tests/test_dashboard_graduation.py` (POST half) | role-match |
| `tests/test_dashboard_containment.py` or extension of `tests/test_sandbox_writer.py` | test | static/AST | `tests/test_sandbox_writer.py` | exact — copy the FIXED scan, per D-67 |
| `ops/reporting.py::asset_spend_rows`, `channel_performance_rows` (modify) | service | CRUD-read | itself (extend, don't replace) | exact — add route-layer Python filter |
| `ops/submit.py::pending_approval_rows` (modify) | service | CRUD-read | itself | exact |
| `ops/graduation.py::channel_autonomy_rows` / `_AUTONOMY_PANEL_SQL` (modify) | service | CRUD-read | itself | exact — SQL must change first (no `asset_id` today) |
| `orchestrator/stages/strategy_stage.py::run_calendar` (modify, seam only) | orchestrator stage | CRUD | itself, `plan.posts_per_week` seam at line 982/989 | exact |
| Project-selector control (new UI component) | component | request-response | — | **NO ANALOG EXISTS** |
| Per-agent aggregation (`strategies`/`tactics`/`agent_scorecards` join in `team.py`) | service | transform/aggregate | — | **NO ANALOG EXISTS** |

## Pattern Assignments

### `dashboard/routes/team.py` + `learning/team_view.py` (new route + reader)

**Analog:** `dashboard/routes/health.py:82-171` (route+context shape) and
`learning/scorecards.py:474-530` (`read_matured_post_scores`, asset-scoped typed accessor).

**Imports pattern** (`dashboard/routes/health.py:33-40`):
```python
from __future__ import annotations
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from dashboard.auth import csrf_token
from db.client import get_conn
from ops.reporting import latest_health_run
```
Team view swaps `ops.reporting` for the new `learning.team_view` reader — same shape, `dashboard/`
still composes, never opens SQL of its own (`tests/test_dashboard_graduation.py`-style AST scan
walks the whole package for `execute` calls).

**Context-function pattern** (`dashboard/routes/health.py:82-153`, `team_context(conn, *,
asset_id)` should follow exactly): one query/one call per data source, returns a plain dict, takes
a connection rather than opening one so `home.py` COULD compose it later.

**Reader-accessor pattern** (`learning/scorecards.py:474-530`, VERIFIED per RESEARCH.md's own
citation — read this file directly before writing `team_view.py`):
```python
def read_matured_post_scores(
    conn: psycopg.Connection, *, asset_id: int
) -> tuple[MaturedPostScore, ...]:
    if isinstance(asset_id, bool) or not isinstance(asset_id, int):
        raise TypeError(...)
    rows = conn.execute("SELECT ... WHERE ... i.asset_id = %s ORDER BY ...", (asset_id,)).fetchall()
```
`read_agent_scorecards(conn, *, asset_id: int | None)` must make `asset_id` **nullable** —
unlike this analog — because `agent_scorecards.asset_id` itself has no `NOT NULL`
(`db/migrations/002_full_schema.sql:569`, per RESEARCH.md; not re-verified independently this
session — INFERRED from RESEARCH.md's citation).

**Route registration** (`dashboard/app.py:69-74`): `app.include_router(team.router)` — add one
line, same list, same order convention (comment at `dashboard/app.py:9` names exactly this
pattern for the next section).

**Two-kinds-of-nothing empty state** — copy `health.py`'s `checked` boolean split
(`dashboard/routes/health.py:1-14, 106-113`) for Growth's `unassessable` role and for the five
critic-only roles' "not critiqued by design" state. Two ORTHOGONAL splits needed in `team.py`:
1. cold-start ("no strategy/tactic row yet for this role") vs. populated — mirrors
   `checked=False` vs `checked=True, findings=[]`.
2. structurally-absent ("this role is never critiqued", "Growth cannot self-score") vs.
   not-yet-observed — **this second split has NO existing analog** (health.py's split is
   run-happened vs. not; this one is by-design-absent vs. not-yet). See NO ANALOG EXISTS below.

---

### `dashboard/routes/frequency.py` + `strategy/frequency.py` (new POST route + ops-tier writer)

**Analog:** `dashboard/routes/graduation.py` in full (thin-caller route) and `ops/graduation.py`
lines 390-466 (`_AUTONOMY_PANEL_SQL`, `channel_autonomy_rows`, current-value-plus-history shape).

**Route pattern — one CSRF POST calling exactly one ops-tier function**
(`dashboard/routes/graduation.py:97-142`):
```python
@router.post(
    "/graduation/{channel_id}/gate",
    response_class=HTMLResponse,
    dependencies=[Depends(require_csrf)],
)
def force_gate(request: Request, channel_id: int) -> HTMLResponse:
    with get_conn() as conn:
        demote(conn, channel_id, reason=DEMOTED_BY_OPERATOR)
        log_event(conn, "dashboard.force_gated", channel_id=channel_id)
        row = _row_for(conn, channel_id)
    if row is None:
        return _render(request, "graduation_row.html", row=None, channel_id=channel_id, error=(...))
    return _render(request, "graduation_row.html", row=row, forced=True)
```
`frequency.py`'s POST should be identical in shape: `set_frequency_override(conn, channel_id,
posts_per_week=..., reason=..., author="operator")` is the ONE function called (never a raw
`UPDATE`), followed by a `log_event(conn, "dashboard.frequency_overridden", ...)` **second,
dashboard-scoped** event row — matching the documented reason two events exist
(`dashboard/routes/graduation.py:118-123`: the governance event says the value moved, the
dashboard event says the request came through the web surface). Re-read the row after write
(`_row_for` pattern, lines 57-69) so the swapped fragment and a reload agree.

**Fragment-not-status convention** (`dashboard/routes/graduation.py:21-25`): HTTP 200 + HTML
fragment encoding outcome in markup; the CSRF 403 is the one real error status. Copy verbatim for
the frequency route's error cases (unsatisfiable volume, missing reason).

**Refusal-at-entry pattern for criterion 6** — no direct dashboard analog; the arithmetic check
itself already exists and must be CALLED, not reimplemented:
`strategy/allocator.py::allocate_exploration_slots` / `exploration_share`, compared against
`EXPLORATION_FLOOR_BAND[1]` (RESEARCH.md, `strategy/allocator.py:197`, re-executed this session
per RESEARCH.md — not re-verified independently in this pass, treat as VERIFIED via RESEARCH.md's
own re-execution). `strategy/frequency.py::set_frequency_override` must call this before writing
anything and raise a named exception (e.g. `FrequencyOverrideUnsatisfiable`) for `{1,2,3,7}` —
same "validate before the one write" shape `ops/graduation.py::demote` doesn't need (no
satisfiability question there) but `dashboard/auth.py::require_csrf` embodies structurally
(reject BEFORE the handler body runs, `dashboard/auth.py:90-101`).

**Storage shape — current value + history, not overwrite-in-place**
(`ops/graduation.py:390-417`, `_AUTONOMY_PANEL_SQL`): `channels.autonomy_level` is the CURRENT
column; `events` (`category IN ('graduation.promoted','graduation.demoted')`, JOIN LATERAL on
`detail->>'channel_id'`) is the history. D-64's override table is the equivalent shape but as
its OWN table (not a channels column pair, per D-64's own reasoning) — model `frequency_overrides`
with a `channel_id`, `posts_per_week`, `reason`, `author`, `created_at`, and let "current" be
"most recent row per channel" (`ORDER BY created_at DESC LIMIT 1`), same as `_AUTONOMY_PANEL_SQL`'s
`LATERAL ... ORDER BY ev.id DESC LIMIT 1`.

---

### `db/migrations/019_frequency_override.sql` (new table)

**Migration 019 is confirmed the next free number** — VERIFIED: `db/migrations/` lists 001
through `018_sandbox_verdicts.sql`, no 019 present.

**Analog:** `db/migrations/018_sandbox_verdicts.sql` in full (read this session).

Key elements to copy:
- `provenance`/class column as `TEXT NOT NULL` with **no `DEFAULT`** (018's deliberate deviation
  from migration 014's `DEFAULT 'own'`) — matches D-65's third provenance class
  (`human-directed`); a writer that forgets to state it should get a loud `NOT NULL` violation,
  not a silent default.
- **Named** `CHECK` constraint, added defensively via `DO $$ ... IF NOT EXISTS (SELECT 1 FROM
  pg_constraint WHERE conname = ...) ... END $$` (018 lines 76-96) — not an anonymous inline
  `CHECK`, so the migration-file/constant/live-constraint three-way-agreement test pattern has
  something to compare against.
- `ON DELETE RESTRICT` on the FK to `channels(id)` (018's `content_variant_id` FK, line 61-62) —
  same reasoning: an override record disappearing when a channel row is touched destroys the
  audit trail D-64 exists for.
- `id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY` (018 line 60) — the table's own PK
  convention, not a natural key.
- An index on the FK column mirroring `idx_sandbox_verdicts_variant` (018 lines 101-103), scoped
  to `channel_id` for the "most recent row per channel" query pattern above.

**Three-way agreement test** — copy the pattern named in 018's own header comment
(migration file / module constant / live `pg_constraint` check), same as migration 014
established for `evidence_source`. INFERRED shape (the actual test file for 014/018's
three-way-agreement was not read this session — locate and copy its test, likely
`tests/test_migrations.py` or similar, before writing 019's own version).

---

### Containment scan — copy the FIXED file, never the original (D-67)

**Analog:** `tests/test_sandbox_writer.py`, specifically:

**The name-based guard list** (`tests/test_sandbox_writer.py:135-141`):
```python
GUARDED_TABLE_WRITERS = (
    "write_post_score",
    "write_scorecard",
    "write_playbook_entry",
    "update_posterior",
    "seed_prior",
)
```

**AST scan structure** — a call is caught whether it's `module.write_scorecard(...)`
(`ast.Attribute`), a bare `write_scorecard(...)` after `from ... import write_scorecard`
(`ast.Name`), or the import itself (`ast.alias.name in GUARDED_TABLE_WRITERS`) — three checks,
lines 327-333.

**The two mandatory non-vacuity floors, both quoted verbatim:**

1. **Forward-scan floor** (`tests/test_sandbox_writer.py:589-600`,
   `test_the_forward_scan_catches_a_real_write`): parametrized over `FORWARD_EVASIONS` — a list
   of synthetic source strings covering raw `INSERT/UPDATE/DELETE/TRUNCATE` against each guarded
   table, in every disguise (schema-qualified + quoted, multi-line, adjacent-literal
   concatenation). Each case asserts `forbidden_access(ast.parse(source), source)` returns a hit
   with `rule == "W"`. Companion floor `test_every_guarded_table_appears_in_the_corpus` (line
   603-610) proves the parametrization actually covers every guarded table, not just one.
2. **Reverse-scan floor** (same file, lines 886-965 per the earlier grep:
   `test_the_reverse_scan_reads_the_whole_production_tree`,
   `test_the_reverse_scan_catches_a_real_write`, `test_the_reverse_scan_leaves_readers_alone`):
   proves nothing OUTSIDE the phase's own writer module reaches the table by calling its writer
   function BY NAME — the exact blind spot D-67 flags in `test_scorecard_writer.py`.

**D-67's explicit instruction, restated for the executor:** do NOT model Phase 9's containment
scan on `tests/test_scorecard_writer.py` — it has the `_call_name`/`_normalize`/`_prose_ids`
helpers `test_sandbox_writer.py` itself imports FROM it (`tests/test_sandbox_writer.py:74`), but
its own Rule W/D only catch raw SQL string literals and one named function
(`activate_strategy`) — it has **no rule for a plain Python call** to
`write_scorecard`/`write_post_score`/etc. Phase 9's new guard for
`agent_scorecards`/`post_scores`/`posteriors`/`playbook` must extend/import
`GUARDED_TABLE_WRITERS`-style detection from the FIXED file, and must include both floors above,
each "plant a real violation → watch it go RED → revert" per D-67's own text.

---

### `orchestrator/stages/strategy_stage.py::run_calendar` — the override seam

**VERIFIED**, read directly: `run_calendar` at line 942; the seam is `plan =
plan_from_constraints(channel_strategy)` (line 982) immediately followed by
`existing = _week_already_planned(conn, channel_id=channel.id, week_start=week_start,
slots=plan.posts_per_week)` (lines 985-990). `plan.posts_per_week` is read exactly ONCE per
channel, inside the per-channel loop (line 978 `for channel in channels:`), and is the value
`_week_already_planned`/`build_week_calendar` both key off.

**The smallest seam:** immediately after `plan = plan_from_constraints(channel_strategy)`
(line 982), resolve an effective value —
```python
override = resolve_effective_frequency(conn, channel_id=channel.id)
effective_slots = override if override is not None else plan.posts_per_week
```
— and pass `effective_slots` into `_week_already_planned`'s `slots=` and into
`build_week_calendar` wherever `plan.posts_per_week` is currently threaded onward. The cascade's
own `plan.posts_per_week` MUST remain in scope alongside `effective_slots` (RESEARCH.md's
architecture diagram, "cascade's own number stays visible alongside it") — do not overwrite
`plan.posts_per_week` itself; that field is read elsewhere in this same function for reporting
(the `written`/`reused` counters and `per_channel` dict, lines 974-976 onward) and overwriting it
would make the cascade's own recommendation unrecoverable from this run's own output.

**Torn-week reasoning to preserve** (lines 879-905): the existing code already learned the hard
way (WR-01) that comparing against `slots` computed fresh each call, rather than what was
RECORDED at design time, breaks resumability. Any override resolution added here must NOT change
the meaning of `_recorded_slot_count` / the `planned != count` check — those still compare
against what was persisted at build time, never against a re-resolved override on a later call.

---

## Shared Patterns

### CSRF on the one new state-changing route
**Source:** `dashboard/auth.py::require_csrf`, `CSRF_HEADER`, full file read this session.
**Apply to:** `POST /frequency/{channel_id}/override` — and ONLY that route; the Team view is
read-only per D-63.1 and needs no CSRF dependency at all.
```python
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
_TOKEN = secrets.token_urlsafe(32)
def require_csrf(request: Request) -> None:
    if request.method.upper() in SAFE_METHODS:
        return
    supplied = request.headers.get(CSRF_HEADER)
    if not supplied or not secrets.compare_digest(supplied, _TOKEN):
        raise HTTPException(status_code=403, detail="csrf_token_invalid")
    # + Origin/Referer host check when present
```
`tests/test_dashboard_csrf.py::test_every_state_changing_route_carries_the_csrf_dependency`
walks the LIVE route table — the new frequency POST route will be caught automatically if the
dependency is omitted; no new test needed for this specific guarantee, but the new route MUST
carry `dependencies=[Depends(require_csrf)]`.

### One-connection composition discipline
**Source:** `dashboard/routes/home.py:70-109` (`home()`, `_merge`, `_FALLBACKS`).
**Apply to:** if the Team view or Frequency tab is ever composed into `/`, follow `_merge`'s
try/except-per-section pattern so one section's failure doesn't blank the page. Per RESEARCH.md's
Anti-Patterns and CONTEXT.md's own scope note, `/` likely stays portfolio-wide and untouched this
phase — but if a planner does add these tabs to the composed page, this is the only sanctioned
shape (`_FALLBACKS` dict keyed by context variable, `logger.exception` + `section_errors` append).

### Route-layer Python filtering, not SQL `WHERE asset_id`
**Source:** RESEARCH.md's own leakage audit table + Pitfall 1 — every one of the three scopable
reads (`asset_spend_rows`, `channel_performance_rows`, `pending_approval_rows`) already SELECTs
`asset_id` per row; the fix is filtering the ALREADY-FETCHED Python list at the route layer, to
preserve the documented "two queries, whole portfolio" cost discipline
(`ops/reporting.py`'s own stated contract, per RESEARCH.md). Do not add `WHERE asset_id = %s` to
these three queries — that changes the composed-home-page contract (Pitfall discussed in
RESEARCH.md's Anti-Patterns).

**`channel_autonomy_rows` is the one exception**: `_AUTONOMY_PANEL_SQL`
(`ops/graduation.py:404-417`, VERIFIED read this session) does not select `c.asset_id` at all —
add it to the `SELECT` list and to the returned dict (`ops/graduation.py:439-465`,
`channel_autonomy_rows`'s row-construction loop) BEFORE attempting to filter. This is the one
place the fix is SQL, not route-layer Python.

### Provenance vocabulary — a third CHECK'd class (D-65)
**Source:** migration 018's `provenance TEXT NOT NULL CHECK (provenance IN ('sandbox'))` pattern,
extended per D-65's instruction to REQ-033 rather than a new requirement. Whatever column
`019_frequency_override.sql` uses to mark human-directed rows should follow 018's "no DEFAULT"
discipline exactly, even though this table's provenance is single-valued in practice (every row
here IS human-directed) — the same argument 018 made for its own single-valued CHECK applies:
a default would only spare a writer from stating what's true, and the writer that forgets is the
one whose row should fail loudly.

## No Analog Found

| File / Shape | Role | Data Flow | Reason |
|---|---|---|---|
| Project-selector UI control itself | component | request-response | No existing dashboard view has ever offered a multi-asset selector — production has run one asset (`assets.id=6`) since Phase 7. `07-UI-SPEC.md` has no selector pattern to extend (VERIFIED: grepped for "empty state" language only, no selector/dropdown component found in the 07-UI-SPEC excerpts read). **Convention the executor must establish:** a query-param or path-segment `asset_id`, threaded through the route the same way `channel_id` already is on `/graduation/{channel_id}/gate`, with the selector rendered as a `<select>`/link list in `base.html`'s nav area (07-UI-SPEC's token/type-scale/touch-target constraints still apply — 44×44px targets, Ink `#1f2937` text — but the control shape itself is new). |
| Per-agent aggregation across `strategies`/`tactics`/`agent_scorecards`/`pipeline_stages` | service (transform) | transform/aggregate, event-driven | No reader has ever been built against `agent_scorecards`, `strategies.created_by_agent`, or `tactics.owner_agent` for a per-agent rollup (RESEARCH.md: "no reader exists today," grep-confirmed). `learning/agent_kpis.py::AgentKPIRollup` (read this session) is the closest SHAPE — a dataclass with an explicit `unassessable: dict[str, str]` field, "always non-empty (Growth)" — but it aggregates KPIs from `post_scores`, not decisions-taken from `strategies`/`tactics`, so it is a pattern for the STRUCTURE of "state the gap explicitly" rather than a query to copy. **Convention the executor must establish:** a `TeamMemberSummary`-style dataclass/dict per role, combining (a) `strategies`/`tactics` row counts keyed by `created_by_agent`/`owner_agent`, (b) `agent_scorecards` rows if present, (c) a literal two-state gap marker distinguishing "no strategy/tactic row yet" (cold start) from "this role is structurally never critiqued" (five critic roles, by design) — modeled on `AgentKPIRollup.unassessable`'s shape but covering a different, currently-unbuilt join. |

## Metadata

**Analog search scope:** `dashboard/routes/`, `dashboard/auth.py`, `dashboard/app.py`, `ops/`,
`learning/`, `strategy/`, `orchestrator/stages/strategy_stage.py`, `agents/roster.py`,
`db/migrations/`, `tests/test_dashboard_*.py`, `tests/test_sandbox_writer.py`,
`tests/test_scorecard_writer.py` (read for the D-67 exclusion, not for copying).
**Files scanned/read this session:** `dashboard/routes/{health,graduation,home}.py`,
`dashboard/auth.py`, `dashboard/app.py`, `ops/reporting.py` (partial:
`asset_spend_rows`/`channel_performance_rows` signatures+docstrings), `ops/submit.py` (partial:
`_approval_states`/`pending_approval_rows`), `ops/graduation.py` (lines 390-467),
`db/migrations/018_sandbox_verdicts.sql` (full), `tests/test_sandbox_writer.py` (partial:
`GUARDED_TABLE_WRITERS` block + both non-vacuity floor tests),
`orchestrator/stages/strategy_stage.py` (lines 860-999), `agents/roster.py` (`critic_roles`,
`tactic_roles`, `AUTHORING_ROLES`), `learning/agent_kpis.py` (`AgentKPIRollup` +
`unassessable`), `tests/test_dashboard_graduation.py` (lines 1-120, 276-352),
`.planning/phases/07-dashboard-graduation-and-hardening/07-UI-SPEC.md` (empty-state grep only),
`db/migrations/` directory listing.
**Pattern extraction date:** 2026-09-08
