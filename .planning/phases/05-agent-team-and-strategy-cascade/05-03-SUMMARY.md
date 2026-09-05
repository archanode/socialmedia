---
phase: 05-agent-team-and-strategy-cascade
plan: 03
subsystem: governance
tags: [req-007, req-021, single-writer-chokepoint, ast-scan, publish-guard, d-41, mutation-testing, bypassrls, seam-order]
status: complete

requires:
  - phase: 05-agent-team-and-strategy-cascade
    plan: 01
    provides: "agents/roster.py AGENT_ROLES + GROWTH_AGENT_ROLE (the closed vocabulary derived from agents/hypotheses.py's AgentRole Literal)"
  - phase: 05-agent-team-and-strategy-cascade
    plan: 02
    provides: "strategy/correlation.py CATEGORICAL_COLUMNS -- the six content_attributes columns REQ-021's audit reads"
  - phase: 02-publish-path
    provides: "publish/guard.py PublishRefused family + _refuse/log_event; publish/orchestrator.py _publish_one_channel's pre-platform seam and publish_item; ops/submit.py run_submit + submit_variant; db/migrations/002_full_schema.sql agent_scorecards / post_scores / content_attributes"
  - phase: 01-foundation
    provides: "db/client.py's BYPASSRLS docstring (why the enforcement tier is Python); tests/test_permission_discipline.py PRODUCTION_PACKAGES and its disk-derived drift check"
provides:
  - "learning/scorecards.py: THE single writer of agent_scorecards and post_scores. write_scorecard, write_post_score, and a refusal family (ScorecardRefused / UnregisteredAgentRole / NotTheScoringRole / SelfAssessmentRefused / AlreadyScored)"
  - "tests/test_scorecard_writer.py: the two-rule AST single-writer scan with demonstrated teeth, AND the row-keyed self-grading refusal -- proven independently of each other in both directions"
  - "publish/guard.py: AttributesNotSet(PublishRefused) + enforce_attributes_present -- REQ-021's before-publish half, read-only, no repair path"
  - "publish/orchestrator.py: the attributes check wired at the ONE pre-platform seam, so both ops/submit.py entry points inherit it"
  - "ops/submit.py: run_submit now requires the six categorical attributes and writes them in the content item's own transaction; --attr NAME=VALUE on the CLI"
  - "tests/conftest.py: SEEDED_ATTRIBUTES + seed_content_attributes, the shared constructed row that makes a hand-seeded item publishable"
affects: [05-04, 05-05, 06-learning-loop]

actuals:
  tokens: 26800
  tasks: 2
  commits: 3

tech-stack:
  added: []
  patterns:
    - "a two-rule AST scan: a WRITE-STATEMENT rule over non-prose literals, plus a COMPOSED-SQL rule that fails closed on the constructs rule one cannot read"
    - "two clauses of one requirement mutated against each other -- each mutation must turn its own clause red while the other stays green, in BOTH directions"
    - "a refusal keyed on the ROW's subject rather than the caller, with the test driving the legitimate caller so only the row check can refuse"
    - "a sibling in an existing exception family rather than a widened signature, so every existing `except` handler is already correct"
    - "a required argument with no default on the path that CREATES the row, because a value this code chose is indistinguishable in the table from one somebody decided"

key-files:
  created:
    - learning/__init__.py
    - learning/scorecards.py
    - tests/test_scorecard_writer.py
    - tests/test_attributes_before_publish.py
  modified:
    - publish/guard.py
    - publish/orchestrator.py
    - ops/submit.py
    - tests/conftest.py
    - tests/test_permission_discipline.py
    - tests/test_no_text_render_bypass.py
    - tests/test_publish_idempotency.py
    - tests/test_provenance_before_upload.py
    - tests/test_submit_variant.py
    - tests/test_production_wiring.py

key-decisions:
  - "write_post_score takes `scored_by`, NOT `agent_role`. post_scores has no agent_role column -- it scores a PUBLICATION -- so a parameter by that name would be validated and then discarded, and a parameter that never reaches the row is a parameter nothing can enforce. The plan's signature named `agent_role` for both functions; using one name for the row's SUBJECT in one function and the caller's IDENTITY in the other is the two-readings-of-one-name failure class D-41 exists to prevent"
  - "`scored_by` exists on BOTH writers and is deliberately NOT what the self-assessment refusal consults. Its purpose is to make the Growth-grades-Growth test possible: with scored_by=growth_analytics the caller check PASSES, so only the row-keyed check can refuse, which is the whole content of REQ-007's second clause"
  - "The single-writer scan needs TWO rules. Rule W reads write statements out of non-prose string literals; Rule D refuses composed SQL near either guarded table, because `\"INSERT INTO \" + table` puts the verb and the table in different nodes and no regex can see it. db/'s own no-dynamic-SQL scan covers only db/, so this hole was open everywhere else"
  - "run_submit REQUIRES the six categorical attributes rather than defaulting them. REQ-021 says every post, and an operator's own JPEG is a post; a default would put a value this code chose into a column that is indistinguishable, in the table, from one the operator decided. Refused BEFORE the content_items INSERT so an incomplete submit leaves no orphan"
  - "ops/submit writes its own attributes INSERT rather than calling strategy.allocator._insert_content_attributes. That function is half of the calendar's fractional-factorial design; importing it would make an ad-hoc operator post look, in the call graph, like part of a design it is not part of. REQ-021's decorrelation guarantee is a claim about the CALENDAR only"
  - "REQ-001 is checked BEFORE REQ-021 at the seam. An item that already published and also lacks attributes reports already_published: 'do not post again' is the fact a caller must act on, and 'this was never tagged' is not fixable by retrying"

metrics:
  duration: "~3h"
  completed: 2026-09-06
  suite_before: 2397
  suite_after: 2462
  new_tests: 65
  live_cost_usd: 0.00
---

# Phase 5 Plan 03: Scorecard chokepoint and attributes-before-publish Summary

REQ-007's two clauses now hold through two different mechanisms and were mutated
against each other in both directions — deleting the self-grading refusal turns three
tests red while the single-writer scan stays green, and planting a second writer turns
exactly one test red while every refusal test stays green. REQ-021's refusal fires at the
publish seam on the real path, proven by removing the wiring and watching all 21 unit
tests stay green while five seam tests went red.

## What was built

| Artefact | What it does |
|---|---|
| `learning/scorecards.py` | The only module in the tree that writes `agent_scorecards` or `post_scores`. `write_scorecard`, `write_post_score`, and five named refusals. Keyword-only, role-validated against the roster, no override parameter on either function |
| `tests/test_scorecard_writer.py` | The two-rule AST scan with demonstrated teeth, plus the row-keyed self-grading refusal, plus the re-scoring boundary. 38 tests |
| `publish/guard.py` | `AttributesNotSet(PublishRefused)` and `enforce_attributes_present` — read-only, no repair path, routed through the existing `_refuse`/`log_event` shape |
| `publish/orchestrator.py` | The new check called from ONE place, beside `enforce_publish_invariants` in `_publish_one_channel` |
| `ops/submit.py` | `run_submit` requires the six categorical attributes and writes them in the item's own transaction; `--attr NAME=VALUE` on the CLI; `AttributesIncomplete` and `parse_attr_flags` |
| `tests/test_attributes_before_publish.py` | Unit, seam, seam-order, both submit paths, and the one-call-site structural check. 26 tests |
| `tests/conftest.py` | `SEEDED_ATTRIBUTES` + `seed_content_attributes`, checked against both real writers |

65 new tests. Suite 2,397 → 2,462 non-slow, 0 failing. Zero model calls; **$0.00**.

## Criterion 6: two clauses, two mechanisms, and the mutation that proves they are apart

REQUIREMENTS.md asks for two things that read like restatements of each other:

> test asserts no `AgentDefinition` other than Growth & Analytics has write access to
> `agent_scorecards` or `post_scores`, **and** that Growth cannot write its own scorecard
> row through the same path it writes others'.

One is about **who calls**. The other is about **whose row is written**. They are enforced
by different mechanisms and each mutation must kill only its own clause.

**Clause 1 — the chokepoint, enforced by an AST scan.** Not by a database grant, and the
reason is a fact about this stack rather than a preference: `db/client.py`'s own docstring
says the Supabase service-role credential carries `BYPASSRLS`, so RLS policies are *never
evaluated* for the pooled connection — not evaluated and passed, not evaluated at all. A
second, differently-privileged Postgres role would need its own connection, which
contradicts D-05 outright. The tier is therefore the one this codebase already uses three
times over: one Python module, plus a scan.

**Clause 2 — the row-keyed refusal, and why a caller check cannot do it.** This is the half
that is easy to get wrong in a way that looks right. When Growth grades Growth, **the
caller is the legitimate one** — every caller-identity check in the world answers YES on
exactly the call that must be refused. So `test_growth_grading_growth_is_refused_by_the_
most_privileged_caller` drives `scored_by=GROWTH_AGENT_ROLE, agent_role=GROWTH_AGENT_ROLE`
deliberately: the caller check passes, and only a check reading the ROW's subject can
refuse. It is called directly, with no stage and no hook in between — the most privileged
caller this system has.

### The independence, mutated in both directions

| # | Mutation (run, then reverted) | Clause-2 tests | Clause-1 scan |
|---|---|---|---|
| 1 | `if subject == GROWTH_AGENT_ROLE:` → `if False and ...` | **3 RED** | GREEN |
| 3 | `_SQL = "INSERT INTO post_scores (publication_id) VALUES (%s)"` planted in `learning/__init__.py` | GREEN (all 36) | **1 RED** |

Neither covers for the other. A single test named something like
`test_only_growth_writes_scorecards` would have let either mutation survive.

## The AST scan's write-context definition, recorded verbatim

Two rules, because one is structurally unable to see what the other catches.

**Rule W — the write statement.** Every string constant in a production module that is not
*prose*, lowercased with whitespace runs collapsed, is a write if it matches:

```
(insert into | update | delete from | truncate [table])  [only]  [public.]  ["']  <guarded table>
```

*Prose* is delimited exactly as `tests/test_audio_rights.py` delimits it — docstrings, plus
strings inside `raise` and `assert`. That is what lets `learning/scorecards.py` name these
tables in order to explain the rule. Comments never reach the walker at all; `ast` discards
them, which is why this is a scan and not a grep.

**Rule D — composed SQL near a guarded table.** Any `execute`/`executemany` call whose SQL
argument is not a single plain string literal, in a module that mentions either table name
anywhere. `"INSERT INTO " + table` puts the verb in a literal naming no table and the table
in a `Name` node; Rule W matches neither, and the honest response is not a cleverer regex.
"Cannot be scanned" lands in the same branch as "violates" — the fail-closed-by-inheritance
argument `publish/guard.PlatformUnknown` already makes. `db/`'s own no-dynamic-SQL scan
covers only `db/`, so this hole was open in every other package.

**Deliberately NOT a write:** `SELECT ... FROM post_scores`, and any JOIN against either
table. Phase 6's consumers read constantly, and a scan that forbade reading is a scan Phase
6 routes around on its first day. Four read shapes are asserted legal, including one module
that reads a guarded table and writes a different one.

## Mutation verification, all six, each run and reverted

### Task 1 — the scorecard chokepoint

| # | Mutation | Result |
|---|---|---|
| 1 | self-refusal branch disabled | **RED — 3**, all clause-2; scan green |
| 2 | role validation moved AFTER the INSERT | **RED — 7**, on the ROW-COUNT assertion |
| 3 | a second writer planted in `learning/__init__.py` | **RED — 1**, the scan only |
| 4 | `conn.execute("INSERT INTO " + _T + " ...")` planted | **RED — 1**, caught by rule D |
| 5 | `_prose_ids` neutered to return an empty set | **RED — 2**, one on its primary assertion |

**Mutation 2 is the one worth recording for what it asserts on.** Moving
`_require_registered(agent_role, ...)` after the INSERT still raises — so a test that only
checked `pytest.raises(UnregisteredAgentRole)` would have stayed green. Seven went red on
`assert conn.execute("SELECT count(*) FROM agent_scorecards").fetchone()[0] == 0`, which is
the actual claim: *before any SQL*. Validating after the write is strictly the worst
outcome — the verdict is recorded under an unregistered name **and** an exception is
raised that nobody can act on.

**Mutation 5 exposed a weak test and got a NEW one rather than a reshaped assertion.** With
the prose delimitation removed,
`test_the_scan_does_not_flag_the_module_that_forbids_the_write` did go red — but on its own
*non-vacuity guard* ("the delimitation is not being exercised"), not on its operative
assertion, because with `_prose_ids` empty there is no prose left for it to collect. A test
that can only fail through its own self-check is a test that notices a mutation without
naming it. Closed by `test_prose_that_names_a_write_in_order_to_forbid_it_is_not_a_write`,
a synthetic module whose only guarded-table mentions are a docstring and a `raise` message
— reaching `_prose_ids` through its two different branches. Mutation 5 was re-applied and
it goes red on its primary assertion.

Rule W's teeth are exercised over seven synthetic in-memory modules through the **real**
`guarded_table_writes` function, covering all four verbs, mixed case with embedded
newlines, a schema-qualified and quoted name, and the adjacent-literal concatenation this
codebase writes everywhere.

### Task 2 — the attributes refusal

| # | Mutation | Result |
|---|---|---|
| 6 | the `enforce_attributes_present` call deleted from `publish/orchestrator.py` | **RED — 5; the 21 unit tests all GREEN** |

This is the mutation the plan asked for and it landed exactly as specified. The five that
died: the seam test (`['failed'] != ['refused']`), the call-order test
(`['invariants', 'upload', 'platform']` — the "attributes" step simply absent), the
two-channel independence test, the `submit_variant` path, and the structural
one-call-site scan. Every unit test of `enforce_attributes_present` itself passed
untouched. **A module tested in isolation is indistinguishable, in a green suite, from a
module nobody wired in** — and this is the measurement of that, not the assertion.

## Criterion 4: the seam, and how the connector is prevented from being reached

`_publish_one_channel` is the single call site both `ops/submit.py` entry points reach
through `publish_item`, so one wiring covers `run_submit` (hand-written) and
`submit_variant` (pipeline-made). A per-path copy would be D-41's stated failure class:
two readings of one rule that agree today and drift on the day somebody edits one.
`test_the_orchestrator_calls_the_check_from_exactly_one_place` asserts the count by AST,
because a second call is invisible to every behavioural test — both would pass, both would
refuse the same items.

"Before any platform call" is enforced by the fake rather than inferred from a status
string: `RecordingPublisher.publish` raises an `AssertionError` if it is ever reached. The
upload seam is checked too — bytes in a world-readable bucket cannot be recalled.

The **order** is asserted on the legitimate path, where nothing else has any reason to
refuse, so "it was called" cannot be satisfied by some other failure:
`['invariants', 'attributes', 'upload', 'platform']`.

`AttributesNotSet` subclasses `PublishRefused`, which is what makes every existing
`except PublishRefused` caller correct for the new rule without being touched — asserted
through an actual `except` rather than `issubclass`.

**"Before or never" is a property of the schema, not of the function.**
`content_attributes` has no surrogate `id`; its primary key IS `content_item_id`
(migration 002; §B5 gives the table no id). So it holds zero or one row per item, and
there is no `ON CONFLICT DO UPDATE` shape by which a late write masquerades as an on-time
one without a second visible statement. That is why no timestamp comparison is needed and
why this check is a genuine test of the invariant rather than a proxy for it.

## Deviations from Plan

### 1. [Design] `write_post_score` takes `scored_by`, not `agent_role`

The plan's signature was
`write_post_score(conn, *, publication_id, agent_role, matured_at, ...)`. `post_scores` has
**no `agent_role` column** — it scores a publication, not an agent — so a parameter by that
name would have been validated against the roster and then discarded. A parameter that
never reaches the row is a parameter nothing can enforce.

Worse, it would have meant one name carrying two meanings inside one module: the row's
SUBJECT in `write_scorecard`, the caller's IDENTITY in `write_post_score`. That is exactly
the shape D-41 and WINDOWS #21 both name.

Both functions therefore take `scored_by` (the declaring caller), and `write_scorecard`
additionally takes `agent_role` (the row's subject). This turned out to be **better than
the plan for the plan's own purpose**: it is what makes the Growth-grades-Growth test
expressible at all.

`scored_by` is honestly labelled in the module docstring as a **declaration, not
authentication** — this process has no notion of an authenticated agent identity, a caller
that lies is not detected, and no test in the repository claims it proves clause 1. The
scan remains the enforcement tier for who calls; this is a legibility control on top.

### 2. [Rule 2 — Missing critical] `run_submit` had to gain the attributes it writes

**Found during:** Task 2, immediately after wiring the seam. 30 tests across five files
went red.

Twenty-nine of those were seeded items that simply needed an attributes row. **One was
not.** `ops/submit.run_submit` CREATES the `content_items` row it publishes — it is the
operator's hand-written path — and it wrote no attributes. Under the new rule it could
never publish again, and the only path that currently works end to end would have been
silently dead.

The prohibition in the plan is explicit that the guard may not repair this, and it is
right: an inferred attribute row is worse than a missing one, because in the table it is
indistinguishable from an honest one. So the fix is upstream. `run_submit` now takes a
**required** `attributes` mapping, validated against `strategy.correlation.
CATEGORICAL_COLUMNS` (imported, not restated — the audit reads exactly those six and
refuses a NULL in any of them, so a post tagged with five would be a post the audit can
never include). Refused **before** the `content_items` INSERT, asserted by row count, so an
incomplete submit leaves no orphan item sitting in the table looking publishable and
refusable forever.

The row is written inside `conn.transaction()` with the item and the variant, copied from
`build_week_calendar` for its reason: a process that dies between the two INSERTs must
leave neither.

`uses_trend_audio` is left to the schema's `NOT NULL DEFAULT false` rather than written —
REQ-026 keeps it false on every path, and a column this function set explicitly is a column
a future caller could set the other way.

The CLI gains `--attr NAME=VALUE`, repeatable. A **repeated name is refused** rather than
last-one-wins: a shell history where the operator edited a flag and left the old copy is
exactly how the wrong attribute gets recorded, and taking the second silently is the
version of that bug nobody sees.

`submit_variant` needed no production change — its items come from the calendar, which
writes attributes atomically. `test_submit_variant_inherits_the_check_from_the_same_call_
site` proves that by driving the real function against an untagged item and asserting the
refusal comes from the guard.

### 3. [Rule 3 — Blocking] `test_no_text_render_bypass.py`'s drift guard caught `learning/`

The same tripwire 05-01 hit. Logged as irrelevant on a **checkable** ground rather than a
vibe, and the existing `test_the_strategy_package_cannot_reach_a_renderer` was
parametrized over `["strategy", "learning"]` rather than copied — no module under
`learning/` imports `generation`, checked by import graph. The revisit condition is written
down: a Phase 6 playbook string reaching `build_generation_brief` moves `learning` into
`SCANNED_PACKAGES`.

### 4. [Design] Additional named refusals beyond the plan's three exports

The plan listed `write_scorecard`, `write_post_score`, `SelfAssessmentRefused`. Shipped
also: `ScorecardRefused` (base, so a caller can write one `except`),
`UnregisteredAgentRole`, `NotTheScoringRole`, `AlreadyScored`. Each carries a `reason`
string, for `PublishRefused`'s stated argument — a caller forced to parse a message is a
caller whose behaviour changes when somebody rewords a sentence.

`SelfAssessmentRefused` is deliberately **not** a subclass of `NotTheScoringRole`. A caller
that reported a self-grade as a permissions problem would invite the fix that widens
permissions, which is the opposite of the rule. Asserted directly.

## The re-scoring boundary, deferred to Phase 6 explicitly

`write_post_score` refuses a `publication_id` that already carries a score row. It does not
update it and there is no `force` parameter — asserted on the signature, so adding one
turns a test red rather than being reviewed by nobody.

`post_scores`' primary key IS `publication_id`, so "score it again" is a real question. The
answer depends on REQ-004's maturation window and REQ-023's symmetric promotion/demotion,
neither of which exists. An `ON CONFLICT DO UPDATE` written today would be Phase 6's policy
chosen by whoever typed the file, invisibly. The refusal is the honest placeholder: it
makes the second write a decision somebody has to come back and make.
`test_a_second_score_for_one_publication_is_refused_not_updated` asserts the stored value
is **unchanged**, not merely that something raised — a refusal that had already overwritten
would satisfy the raises-check and lose the original.

Related: `matured_at` is passed through rather than defaulted to `now()`. REQ-004 forbids
scoring before the window closes, and a maturity timestamp the writer filled in is a row
that cannot be audited against that rule.

## Known Stubs

| Stub | File | Why, and what resolves it |
|---|---|---|
| Neither `write_scorecard` nor `write_post_score` has a production caller | `learning/scorecards.py` | By plan, and it is the point. Building the write path and its access control BEFORE any caller exists is what makes "no agent other than Growth writes these tables" checkable from the first row ever written. **Phase 6** owns the measured scorer |
| The `scored_by` check is a declaration, not authentication | `learning/scorecards.py` | Stated in the module docstring rather than left to be inferred. This process has no authenticated agent identity to check against; the enforcement tier for who-calls is the AST scan, and no test claims otherwise. Resolvable only by an identity mechanism that does not exist and is not planned |

No `## Threat Flags` — every trust boundary this plan crosses was in the plan's
`<threat_model>` and each has a test: T-05-10 the AST scan with demonstrated teeth (two
rules, five teeth mutations); T-05-11 the closed-vocabulary validation with its
before-any-SQL order mutation-proven on the row count; T-05-12 the pre-platform refusal with
the wiring itself mutation-proven and no repair path in existence; T-05-13 the row-keyed
`SelfAssessmentRefused` driven by the most privileged caller.

No new stub, skipped test or unrun `<verify>` was left behind, so nothing was appended to
`.planning/WINDOWS.md`.

## Verification

| Check | Result |
|---|---|
| `tests/test_scorecard_writer.py` | 38 passing |
| `tests/test_attributes_before_publish.py` | 26 passing |
| `tests/test_permission_discipline.py` | 41 passing |
| `tests/test_publish_idempotency.py` | 26 passing |
| `tests/test_provenance_before_upload.py` | 9 passing |
| `tests/test_submit_variant.py` | 25 passing |
| `tests/test_production_wiring.py` + recover + paging + facebook + generation_stage | 74 passing |
| Chunk 1 (`test_[a-f]*`) | 893 passing |
| Chunk 2 (`test_[g-q]*`) | 733 passing |
| Chunk 3 (`test_[r-z]*`) | 836 passing |
| **Non-slow total** | **2,462 passing, 0 failing** (baseline 2,397) |
| Live cost | **$0.00** — no model call in either task, and none may be added to `learning/` |

## Self-Check: PASSED

All four created files present on disk (`learning/__init__.py`,
`learning/scorecards.py`, `tests/test_scorecard_writer.py`,
`tests/test_attributes_before_publish.py`). Both task commits present in `git log`:
`39aedd9` (task 1) and `918fcdc` (task 2). `learning` present in `PRODUCTION_PACKAGES`
and `enforce_attributes_present` present exactly once as a call in
`publish/orchestrator.py`.
