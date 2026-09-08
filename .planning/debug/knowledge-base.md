# GSD Debug Knowledge Base

Resolved debug sessions, one entry each. Read at the START of any new debug
session (`gsd-debugger` Phase 0) so a symptom that has already been diagnosed
once surfaces as a hypothesis candidate rather than being re-derived.

**A match here is a HYPOTHESIS CANDIDATE, never a diagnosis.** Test it first,
but test it — do not assume it.

Evidence discipline (CLAUDE.md) applies to every line below: claims are marked
VERIFIED (measured or directly observed) or INFERRED (reasoned, unmeasured).
Never promote an INFERRED item to a fact when citing an entry.

Full session transcripts, with the whole evidence trail and the eliminated
hypotheses, live in `.planning/debug/resolved/<slug>.md`.

---

## rollback-rate-reads-zero — a window bound taken from the CLIENT clock silently drops the NEWEST server-stamped rows

- **Date:** 2026-09-08
- **Phase / requirement:** 06 (learning loop) · REQ-023 rollback health metric · WINDOWS #42
- **Session:** `.planning/debug/resolved/rollback-rate-reads-zero.md`
- **Error patterns:** `assert 0 == 1`; `RollbackRate(promotions=2, rollbacks=0, demotions=0, rate=0.0)`; a row that exists in the table with the correct category but is not counted; a test that passed yesterday and fails today with NO code change in the file under test; `RollbackRateUnmeasurable: no strategy.promoted events between ...`
- **Root cause(s):** AND-gated — two conditions, neither sufficient alone.
  1. **LATENT CODE DEFECT [VERIFIED].** `strategy.promotion.rollback_rate` compared two clocks. `events.ts` is `TIMESTAMPTZ NOT NULL DEFAULT now()`, stamped by the Postgres SERVER, but the default upper bound was `until = until or dt.datetime.now(dt.timezone.utc)` — the CLIENT process's wall clock. Present since the function was written.
  2. **ENVIRONMENT CHANGE [VERIFIED, measured].** The operator's machine clock drifted ~0.39s BEHIND the Supabase server (+0.386831 / +0.387752 / +0.388119 s across three samples, against an RTT of only 0.066 s — a real offset, an order of magnitude above round-trip noise).
- **Fix:** In `rollback_rate`, take the DEFAULT upper bound from the database instead of the client: `until = conn.execute("SELECT clock_timestamp()").fetchone()[0]`, guarded by `if until is None`. Caller-supplied bounds untouched. `clock_timestamp()` rather than `now()` because `now()` is transaction-START time, which would re-introduce the same truncation for any caller that wrapped the read in `conn.transaction()`.
- **Files changed:** `strategy/promotion.py`, `tests/test_strategy_promotion.py`
- **Why not caught:** Two gates failed, in different ways.
  - **(a) The test gate.** The unit test existed and encoded the correct behaviour, but it was an AMBIENT detector — it only goes red while the machine clock happens to be drifting. It was GREEN on 2026-09-07 with the defect fully present. A gate whose verdict depends on ambient machine state is not a gate.
  - **(b) The review gate.** The invariant WAS written down, in capitals, in the only production caller (`orchestrator/stages/learning_stage.py::_rollback_health`: "IT CLOSES ON THE DATABASE'S CLOCK, NOT ON THIS RUN'S `_now()` … both ends of this window have to come from the same frame as the rows being counted"). The docstring asserted the property; nothing checked that the callee delivered it. A documented invariant with no executable assertion reads as satisfied.
- **Recurrence guard:** `tests/test_strategy_promotion.py::test_the_default_window_closes_on_the_database_clock` — a drift-INDEPENDENT regression test. It stops the client clock dead (monkeypatching `strategy.promotion.dt` to report the year 2000, after all writes) and asserts the counts still come back AND that `window_end > max(events.ts)`. Oracle type: DERIVED (contract) — it checks the frame-consistency contract `_rollback_health` already states, not a hand-picked constant. It fails on any machine, drift or no drift.

### The transferable lesson — read this even if the symptom differs

**Comparing a CLIENT-sourced time bound against SERVER-stamped rows truncates
the window by the clock offset, and the truncation is ONE-SIDED.**

That one-sidedness is the whole trap. Skew at the UPPER bound silently drops the
NEWEST rows and leaves every older row in place, so the result is not obviously
broken — it is *plausible*. A count comes back, it is non-zero, it is merely
short. Nothing raises. Here `promotions=2` was right and only `rollbacks=0` was
wrong, purely because the rollback happened to be the LAST of the three writes.

Three consequences worth carrying:

1. **Both ends of a window must come from the same clock frame as the rows being
   counted.** If the column is server-stamped, both bounds must be
   server-sourced. Mixing frames is a defect even when the offset is currently
   zero — a synchronised clock hides it rather than removing it.
2. **"The early rows counted correctly" REFUTES NOTHING about clock skew — it
   PREDICTS it.** WINDOWS #42 ruled skew out on exactly this inverted logic and
   sent the investigation into an 8-commit bisect that had no answer in it. When
   a candidate cause predicts a partial symptom, observing that partial symptom
   is confirming evidence, not a refutation.
3. **A mystery regression with no implicated commit is a signal, not a
   frustration.** When the code did not change and the test did not change, the
   variable that changed is the ENVIRONMENT. Search that category before
   spending the bisect. Here `strategy/promotion.py` was never touched by ANY of
   the 8 suspect commits.

### Related, still open — do not cite these as fixed

- **Machine clock drift ~0.39s [VERIFIED, measured].** `rollback_rate` is now
  immune, but the drift itself is untouched and is a system-wide hazard on an
  unattended box. `w32tm /resync`. OPERATOR RECOMMENDATION — an operations item,
  not a code one.
- **The same two-clock pattern elsewhere [INFERRED ONLY, UNMEASURED — NOT a
  claimed defect].** `orchestrator/stages/learning_stage._now()` and
  `learning.step_change._utcnow()` return the client clock and are passed into
  comparisons against server-stamped columns (e.g.
  `score_newly_matured(conn, now=_now())`, which drives REQ-004's maturation
  windows). At day-scale a sub-second skew is harmless, so there is no evidence
  of a defect here — this is recorded as an UNEXAMINED instance of the pattern,
  in case a future window is ever made short. Never investigated, never
  measured. Swept separately.
- **Caller-supplied bounds [KNOWN LIMITATION].** The fix governs only the
  DEFAULT `until`. A caller passing a client-derived `since` over a short window
  still carries a skew-sized error at the LOWER bound. Production is unaffected
  (its `since` is `pipeline_runs.started_at`, server-stamped), but the API
  permits it.

---

## Follow-up: the codebase-wide sweep, run the same day

The bullet above left `learning_stage._now()` / `step_change._utcnow()` recorded
as an UNEXAMINED instance, to be swept separately. **That sweep has now run.** It
traced every candidate to its SQL predicate AND read the DDL to establish which
clock actually writes each column — rather than pattern-matching on
`datetime.now()`, which is how WINDOWS #42 originally ruled out the true cause.

**RESULT: no further defects. `rollback_rate` was the only one.** 15 sites
assessed. The two named above are cleared with evidence, not by assumption:

- `step_change._utcnow()` at :724 reaches `m.collected_at <= %s`, but
  `metrics_timeseries.collected_at` is **client-written** —
  `metrics/collector.py:1304` always binds it explicitly, so its `DEFAULT now()`
  never fires. Same clock both sides: NOT-THIS-PATTERN, not merely benign.
- `step_change._utcnow()` at :884 (`active_freeze`) never reaches SQL at all —
  `now < expires_at` is evaluated in Python; the SQL predicate is
  `released_at IS NULL` only.
- `learning_stage._now()` at :357 (`score_newly_matured`) likewise never reaches
  a SQL time predicate — `_unscored_candidates:1046` has no time bound, and the
  maturation gate is the Python comparison at `scoring.py:965`. Benign for a
  stronger reason than "the window is wide".

**The generalisable rule is narrower than it first looks.** A cross-frame
comparison is dangerous only when it is an **upper bound closing at "now" against
a genuinely server-stamped column.** Everything else here is safe structurally:

- **Lower-bound-only windows are safe in this direction.** With the client behind
  the server, a client-derived lower bound *widens* the window — it admits extra
  older rows and cannot drop a new one. `published_at >= %s` (`scoring.py`) and
  `detected_at >= %s` (`research/digest.py`) are this shape.
- **Several columns are correctly all-client:** `collected_at`, `planned_for`,
  `posted_at`, `token_expires_at` are bound explicitly by their writers, and
  `connectors/tiktok_oauth.py:588-592` documents this as deliberate.
- **`competitor_posts.posted_at` is a false positive by shape.** It closes at
  `generated_at` and looks identical to the bug, but it is the PLATFORM's publish
  time supplied by the scraper — never server-stamped.

**DO NOT make `clock_timestamp()` a blanket convention.** This repo already has
the better rule, written at `metrics/collector.py:613-621` and
`connectors/tiktok_oauth.py:588-592`: **pick one clock per column and use it for
both the write and the comparison.** Blanket-applying the fix would have broken
the four columns that are correctly client-framed. Enforce only the narrow rule:
*a bound that closes at "now" against a `DEFAULT now()` column must come from the
server.*

**Nearest structural sibling, for future reference:** `learning/agent_kpis.py:231`
(`s.matured_at >= %s AND < %s`) is the one other site with an upper bound against
a server-frame column. It escapes on three counts — both bounds are REQUIRED
arguments the caller states explicitly (deliberate, per its D-45 docstring note),
the periods are month-scale, and it has **no production caller**. If it ever gains
one over a short window, that is where this bug reappears.
