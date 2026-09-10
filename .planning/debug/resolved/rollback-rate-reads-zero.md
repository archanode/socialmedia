---
slug: rollback-rate-reads-zero
status: resolved
trigger: "test_rollback_rate_reads_rollbacks_over_promotions fails deterministically on main — WINDOWS #42, REQ-023 rollback health metric"
created: 2026-09-08
updated: 2026-09-08
resolved: 2026-09-08
phase: "06 (learning loop) / blocks 6.1"
requirement: REQ-023
windows_entry: 42
windows_entry_status: fixed
---

# Debug: rollback_rate counts zero rollbacks

## Symptoms

**Expected behavior**
`strategy.promotion.rollback_rate` returns the ratio of rolled-back strategies to
promoted ones over its window. With two promotions and one rollback written, the
test `test_rollback_rate_reads_rollbacks_over_promotions` expects the rollback to
be counted — this is REQ-023's rollback health metric.

**Actual behavior**
`rollback_rate` returns `promotions=2, rollbacks=0`. The two `EVENT_PROMOTED`
rows land inside the window; the `EVENT_ROLLED_BACK` row does not — even though
all three go through the same `log_event`, on the same connection, microseconds
apart.

**Error messages**
Assertion failure in
`tests/test_strategy_promotion.py::test_rollback_rate_reads_rollbacks_over_promotions`.
Exact output to be captured as first evidence (a run was started at session
creation but the suite's Supabase-backed fixtures exceeded 5 minutes; capture the
assertion text before theorising).

**Timeline — this is a REGRESSION, and the window is narrow**
- **PASSED** in the 2026-09-07 verification run (chunk r-z, 1057 passed).
- **FAILS** as of 2026-09-08 08:03, when WINDOWS entry 42 was recorded.
- Reproduced from the **unmodified shared checkout at merged HEAD**, so it is not
  a worktree artifact.
- Explicitly **NOT** caused by the 2026-09-08 T-06-15 / NF-1 work (`cb3ff4d`).
- Suspect range is therefore the 8 commits between the passing run and the entry:
  `012e35f` (CR-04 zero-MAD baseline) · `57fe221` (CR-03 step-change RISE no
  longer freezes) · `5380459` (CR-05 `posteriors` unique key) · `0a792a7` (CR-01
  the fold gets a natural key) · `4901198` (CR-02 degenerate holdout refuses by
  name) · `72aea9c` (WR-01/WR-02 wiring) · `4346614` (WR-11/WR-05/WR-06) ·
  `38aa40c` (pending-migration list derived from disk).

**Reproduction**
```
cd C:\Users\dangh\Projects\media\.claude\worktrees\g-02-2-capsys-token-tests
C:\Users\dangh\Projects\media\.venv\Scripts\python.exe -m pytest tests/test_strategy_promotion.py -q -k "rollback_rate"
```
Note: this worktree has **no `.venv` of its own** — use the interpreter from the
main checkout with the worktree as cwd. Fixture setup is slow (Supabase Postgres
over the network); allow well over 5 minutes, or run in the background.

## Already ruled out (from WINDOWS #42, recorded 2026-09-08 08:03)

- **Clock skew** — the two promotions counted correctly.
- **Category-constant mismatch** — all three event-category literals verified.
- **Migrations 014–016** — they mention events only in comments.
- A **silently-failed swap** — `rollback_strategy` logs inside
  `with conn.transaction()` after two `_swap` calls, and T-06-19 makes
  `rowcount != 1` raise BEFORE the log, so a failed swap would have propagated an
  exception rather than an assertion failure.

## Current Focus

bug_class: >-
  Bohrbug at the level of "fails every run on this machine today", but with a
  Heisenbug's ancestry: nothing in the code changed, so the state that changed
  is environmental. That points the search at the ENVIRONMENT category before
  the code category.

hypothesis: >-
  **CLOCK SKEW AT THE UPPER BOUND** — the client's wall clock is BEHIND the
  Postgres server's clock, and `rollback_rate`'s `until` default is taken from
  the CLIENT while `events.ts` is stamped by the SERVER.

  `rollback_rate` does `until = until or dt.datetime.now(dt.timezone.utc)` and
  filters `ts < until`. `events.ts` is `TIMESTAMPTZ NOT NULL DEFAULT now()` —
  the SERVER clock. So a row written at client-instant T is stored as T + Δ,
  where Δ is (server clock − client clock). `until` is evaluated at client
  instant T4, AFTER all three writes. A row is counted iff `T_write + Δ < T4`.

  That predicate is not uniform across the three rows, and the non-uniformity
  runs in exactly the observed direction. The two promotions are written early
  in the test body (T1, T2); the rollback is written LAST (T3), a hair before
  `until` is read at T4. So `T4 − T3` is milliseconds while `T4 − T1` is ~1.5
  seconds. Any Δ between those two magnitudes silently truncates the LAST rows
  written and keeps the earlier ones — "same `log_event`, same connection,
  microseconds apart, yet only one row outside the window", which is the
  symptom verbatim.

  This also explains the two facts that make the regression puzzling:
  (a) `strategy/promotion.py` was NOT TOUCHED by any of the 8 suspect commits
      (verified — see E2), so a code-cause has nothing to point at; and
  (b) WINDOWS #42 "ruled out clock skew" on the grounds that "the two
      promotions counted correctly". That inference is INVERTED: skew at the
      UPPER bound is *expected* to spare the early rows and cut only the
      latest. The observation offered as refutation is a prediction of the
      hypothesis.

  NOTE this REPLACES the recorded `now()`-vs-`clock_timestamp()` transaction-
  start hypothesis, which E1's arithmetic makes implausible (an hour-wide
  window versus a millisecond-long transaction).

test: >-
  Read-only. Measure Δ directly: `SELECT now()` on the suite's own test
  connection alongside `datetime.now(utc)` on the client, several times.
  Then re-run the failing test with the `events` rows dumped (ts, category)
  against the computed window bounds.

expecting: >-
  If the hypothesis holds, Δ is POSITIVE (server ahead of client) and larger
  than the sub-second gap between the rollback write and the `until` read.
  The ROLLED_BACK row will be PRESENT in `events` with the right category, and
  its `ts` will be GREATER THAN OR EQUAL TO `window_end`. That last clause is
  the falsifier: if the row is absent, or its ts is inside the window, this
  hypothesis is dead.

next_action: >-
  NONE — session CLOSED 2026-09-08. Fix applied, verified, independently
  re-checked by the coordinator, and archived. Two items survive this session
  and are tracked below under "Logged, NOT fixed": the machine-clock drift
  (operator RECOMMENDATION) and the unmeasured `learning_stage` /
  `step_change` instances of the same two-clock pattern (INFERENCE ONLY).

reasoning_checkpoint:
  hypothesis: >-
    `rollback_rate` mixes two clocks. `events.ts` is stamped by the DATABASE
    (`TIMESTAMPTZ NOT NULL DEFAULT now()`), but the default upper bound is
    stamped by the CLIENT (`until = until or dt.datetime.now(dt.timezone.utc)`).
    The operator's machine clock currently runs ~0.39s BEHIND the Supabase
    server, so every event written within ~0.39s of the call is stamped ABOVE
    the client-sourced `until` and silently drops out of `ts < until`.
  confirming_evidence:
    - "E3: server clock measured +0.387s ahead of client, stable across 3 samples (0.3868 / 0.3878 / 0.3881) against an RTT of only 0.066s -- a real offset, not round-trip noise."
    - "E3: the ROLLED_BACK row EXISTS with the correct category ('strategy.rolled_back'), correct detail, and `in_window=False` at `ts_minus_until=+0.055812`. The two promotions, written 0.5s and 1.0s earlier, sit at -0.524 and -1.046 and are counted."
    - "E3: `strategies` statuses after the call are (4,'rolled_back') and (3,'active') -- the rollback really happened; only its COUNTING failed."
    - "E4: the production caller `_rollback_health` documents this exact invariant as already-required -- 'IT CLOSES ON THE DATABASE'S CLOCK, NOT ON THIS RUN'S `_now()` ... both ends of this window have to come from the same frame as the rows being counted' -- and its call site says `until` is left to the default 'for the reason in the docstring: it must sit in the same frame as `events.ts`'. That belief is FALSE of the current default."
  falsification_test: >-
    The row being absent from `events`, or present with its `ts` INSIDE the
    window, would have killed this. Row present, ts outside, by an amount
    smaller than the measured skew. Additionally: if the skew were zero the
    test would pass -- which is precisely what the 2026-09-07 green run was.
  fix_rationale: >-
    Take the default upper bound from the same clock that stamps the rows:
    `SELECT clock_timestamp()` on the connection already in hand. This does not
    invent a policy -- it makes `rollback_rate` do what its only production
    caller already documents it as doing, and it puts `window_end` in the same
    frame as production's `window_start` (`pipeline_runs.started_at`, also DB
    clock). `clock_timestamp()` rather than `now()` because `now()` is
    transaction-START time, which would re-introduce a truncation bug for any
    caller that ever wrapped this read in a transaction.
  blind_spots: >-
    The caller-SUPPLIED `since`/`until` remain in whatever frame the caller
    chose; this fix only governs the DEFAULT. In production `since` comes from
    `pipeline_runs.started_at` (DB clock), so production ends up correct on
    both ends -- but a caller passing a client-derived `since` over a SHORT
    window still has a skew-sized error at the lower bound. Not fixed here:
    out of scope, and unfixable without changing the API.
  candidate_causes:
    - "ENVIRONMENT: operator machine clock drifted behind the Supabase server between 2026-09-07 and 2026-09-08 -- the trigger."
    - "CODE: `rollback_rate`'s default `until` reads the client clock while `events.ts` reads the server clock -- the latent defect the drift exposed."
    - "(ruled out) CODE-in-window: `strategy/promotion.py` was NOT MODIFIED by any of the 8 suspect commits (E2)."
    - "(ruled out) DATA: `events` has no unique key and `log_event` is a plain INSERT with no ON CONFLICT, so no upsert can discard a row."
  and_gate: >-
    YES -- this failure genuinely required TWO conditions simultaneously, and
    that is why it presented as a mystery regression. The code defect has been
    latent since `rollback_rate` was written; it stayed invisible while the
    machine clock was synchronised. Neither condition alone produces the
    symptom. This is also why "which of the 8 commits broke it" had no answer:
    none of them did.

## Evidence

- timestamp: 2026-09-08 (E4) VERIFIED by reading the production caller
  checked: "`orchestrator/stages/learning_stage.py::_rollback_health`, lines 1205-1300."
  found: >-
    The only production caller of `rollback_rate` states the violated invariant
    in capitals in its own docstring: "IT CLOSES ON THE DATABASE'S CLOCK, NOT ON
    THIS RUN'S `_now()`, and that is not a detail. `events.ts` is written by
    `log_event` on the DB clock, and `pipeline_runs.started_at` is too, so both
    ends of this window have to come from the same frame as the rows being
    counted." At the call site: "`until` is left to `rollback_rate`'s own
    default -- the wall clock -- for the reason in the docstring: it must sit in
    the same frame as `events.ts`." It also reports `window_source` to
    `output_json` as "closes on the database clock, the same frame events.ts is
    written in".
  implication: >-
    DECISIVE for classification. The caller believes the default `until` is the
    DATABASE's wall clock. It is the CLIENT's. The invariant is not something I
    am choosing -- it is already written down, already relied upon, and already
    reported to the operator as true. So this is a plain defect, NOT a
    behavioural change a suspect commit made deliberately, and NOT a test
    encoding stale behaviour. No operator checkpoint is required. It also
    settles `clock_timestamp()` as the fix rather than a caller-side change:
    production's `since` is `pipeline_runs.started_at`, already DB-clock, so
    correcting the default `until` puts BOTH ends in the frame the docstring
    demands.

- timestamp: 2026-09-08 (E3) VERIFIED by a read-only probe (tests/test_zz_scratch_skew.py, since deleted)
  checked: >-
    Two probes on the suite's own test database. (i) `SELECT now(),
    clock_timestamp()` sampled 3x against `datetime.now(utc)`. (ii) An exact
    mirror of the failing test that dumps `SELECT id, ts, category, detail FROM
    events ORDER BY id` plus `strategies.status`, against the computed bounds.
  found: |
    CLOCK: server ahead of client by +0.386831 / +0.387752 / +0.388119 s,
    with RTT only 0.066 s. A stable offset, an order of magnitude above the
    round-trip noise.
    ROWS (n=3, window 08:01:39.024 -> 09:01:40.660):
      id=1 cat='strategy.promoted'    ts=09:01:39.614  in_window=True   (-1.046)
      id=2 cat='strategy.promoted'    ts=09:01:40.136  in_window=True   (-0.524)
      id=3 cat='strategy.rolled_back' ts=09:01:40.716  in_window=FALSE  (+0.056)
    STATUSES: [(1,'superseded'), (2,'active'), (3,'active'), (4,'rolled_back')]
  implication: >-
    HYPOTHESIS CONFIRMED, and the stated falsifier survived: the row is present,
    carries the right category constant, and its `ts` is ABOVE `window_end`. The
    rollback genuinely executed (status 4='rolled_back', 3='active'), so nothing
    was lost, discarded or mis-categorised -- only mis-COUNTED. The +0.056s
    overshoot is smaller than the ~0.39s skew because the client spent ~0.33s
    between the `log_event` and reading `until`; that arithmetic is consistent.
    This also corrects E0's steer in one respect (see E5).

- timestamp: 2026-09-08 (E5) reasoning correction, no new measurement
  checked: "E0's inference (a), against the failing test's own assertions."
  found: >-
    E0 argues that `demotions=0` alongside `rollbacks=0` is "the most
    information-dense signal available" and that a correct explanation must
    account for BOTH zero counters. That is a false lead:
    `test_rollback_rate_reads_rollbacks_over_promotions` performs NO demotion
    and explicitly asserts `measured.demotions == 0` as the EXPECTED value.
  implication: >-
    `demotions=0` is correct-by-construction and carries zero diagnostic
    information. Only ONE counter is anomalous. Recorded so a later reader does
    not re-open the search for a two-counter explanation that does not exist.
    E0's other steers -- inspect the rows before reasoning about the query, and
    do not bypass the conftest DB lock -- were both sound and were followed.

- timestamp: 2026-09-08 (E2) VERIFIED by git
  checked: >-
    `git log --stat 012e35f^..HEAD -- strategy/promotion.py db/client.py
    tests/conftest.py db/migrations tests/test_strategy_promotion.py`, plus
    `git show 0a792a7 -- tests/conftest.py`.
  found: >-
    Across all 8 suspect commits, `strategy/promotion.py`, `db/client.py` and
    `tests/test_strategy_promotion.py` were NOT TOUCHED AT ALL. The only hits
    are two NEW migrations (015 `posteriors_natural_key`, 016 `posterior_folds`)
    and a 7-line addition to `conftest.py` adding `"posterior_folds"` to the
    truncate list. Migrations 014-016 contain no trigger and reference `events`
    only in comments. `events` is `(id, ts TIMESTAMPTZ NOT NULL DEFAULT now(),
    category, detail)` with NO unique key, and `log_event` is a bare INSERT with
    no ON CONFLICT. `events` IS truncated between tests (`OPS_TABLES`, appended
    into `B5_TABLES`), so cross-test leakage is not in play.
  implication: >-
    Kills the whole "which commit broke it" framing, and with it both competing
    explanations the session offered: no unique/natural key can discard an
    `events` row, and no window predicate moved because the file defining it was
    never edited. If the code did not change and the test did not change, the
    changed variable is the ENVIRONMENT -- which is what redirected the search
    to the clock.

- timestamp: 2026-09-08 (E0) VERIFIED by an independent reproduction run
  source: >-
    Relayed by the session coordinator from the run started at session creation,
    which completed `1 failed, 2 passed, 36 deselected in 431.97s`. Recorded here
    by the session-manager because SendMessage is disabled and the running
    investigator could not be redirected in flight. CONFIRMS and EXTENDS E1,
    which was derived independently.
  checked: >-
    Same assertion, same three-counter result object, reached from the shared
    checkout rather than this worktree.
  found: >-
    Identical failure: `assert 0 == 1` from
    `RollbackRate(promotions=2, rollbacks=0, demotions=0, rate=0.0, ...)` with an
    hour-wide window (window_start 07:57:46, window_end 08:57:48). Two further
    facts not captured in E1:
    (a) **`demotions=0` while `promotions=2` is correct** -- TWO of the three
    counters read zero, not one.
    (b) The 431.97s duration was **lock contention, not fixture slowness**. The
    run printed: `[conftest] another pytest run holds the test database; waiting
    for it to finish rather than corrupting both runs. Waiting up to 30 minutes,
    polling every 5s.` A second research agent held the lock concurrently.
  implication: >-
    Two corrections to the framing, both load-bearing.
    (a) The symptom is NOT "the rollback row fell outside the window" -- that was
    WINDOWS #42's INTERPRETATION, never an observation, and the hour-wide window
    refutes it on arithmetic (E1 reached the same result independently). Reframe
    as: **the rollback was never COUNTED**. Ask why it was not counted, not where
    it landed in time. An explanation that accounts for BOTH zero counters
    (rollbacks AND demotions) at once is more likely correct than one explaining
    only the rollback -- this is the most information-dense signal available.
    Cheap candidates, in rough order of cost: `rollback_strategy` not writing the
    event row at all on this path; the event written with a different category
    constant than `rollback_rate` reads; `rollback_rate` counting from a
    different table/column than `log_event` writes to; or a natural/unique key
    from CR-01 (`0a792a7`) or CR-05 (`5380459`) colliding so the row is discarded
    on upsert. Confirm by inspecting WHAT ROWS ACTUALLY EXIST after
    `rollback_strategy` returns, BEFORE reasoning about the query.
    (b) E1's implication (a) is half right and the other half matters: the
    UNCONTENDED scoped run really is ~6s, so iterating is cheap -- but the
    Symptoms note was describing a CONTENDED run. The conftest database lock is
    CORRECT and deliberate. Do NOT bypass, disable, or work around it; it exists
    to stop two concurrent runs corrupting the shared test database. Expect
    occasional multi-minute waits that are NOT hangs.

- timestamp: 2026-09-08 (E0b) AMENDMENT to E0, by the session-manager
  correction: >-
    E0's implication (a) leaned on "TWO of the three counters read zero" as the
    most information-dense signal. That inference is NOT yet established and
    should not be treated as fact. The test body shown in E0 performs two
    promotions and ONE ROLLBACK -- it performs NO DEMOTION. If that is the whole
    body, then `demotions=0` is simply CORRECT, carries no information, and the
    anomaly is the single counter `rollbacks=0`, exactly as originally framed.
    Verify against the actual test body before weighting it. Flagged because E0
    offered it as the strongest available signal and it may be an artifact of
    reading the result object without the fixture.
  status: >-
    Does not affect E0's PRIMARY finding, which stands: the hour-wide window
    refutes the transaction-start `now()` theory on arithmetic, and WINDOWS #42's
    "fell outside the window" was an interpretation, not an observation.

- timestamp: 2026-09-08 (E1) VERIFIED by running the test
  checked: >-
    `pytest tests/test_strategy_promotion.py -q -k rollback_rate` in this
    worktree with the main checkout's interpreter.
  found: >-
    1 failed, 2 passed, 36 deselected **in 5.58s**. Assertion output:
    `assert 0 == 1` where
    `RollbackRate(promotions=2, rollbacks=0, demotions=0, rate=0.0,
    window_start=2026-09-08 07:57:58.5..., window_end=2026-09-08 08:58:00.055151)`.
    Failure is at line 1281 (`measured.rollbacks == 1`); `promotions == 2`
    passed. `rollback_strategy` itself did NOT raise.
  implication: >-
    Two things fall out immediately. (a) The "fixture setup exceeds five
    minutes" note in Symptoms is WRONG -- the scoped run takes under six
    seconds, so iterating experimentally is cheap. (b) The window is a full
    HOUR wide (07:57:58 -> 08:58:00) and every write happened inside it. The
    recorded `now()`-vs-`clock_timestamp()` hypothesis would have to shift the
    rollback row's `ts` by ~an hour to explain this; the enclosing transaction
    lasts milliseconds. That hypothesis is therefore very weak on arithmetic
    alone -- but it is not yet formally eliminated, because it predicts a
    DIRECTION and I have not yet looked at the stored `ts` values.

- timestamp: 2026-09-08 (session created)
  note: >-
    Regression window narrowed to 8 commits by comparing the 2026-09-07
    verification record (chunk r-z, 1057 passed) against WINDOWS entry 42's
    recording time. Commit list captured above from `git log --since`.

## Eliminated

(see "Already ruled out" above — carried in from WINDOWS #42 rather than
re-derived; re-verify any of them cheaply if the investigation contradicts one)

- hypothesis: "Postgres `now()` returns transaction-start time, so the rollback's ts falls BELOW the window's lower bound"
  evidence: >-
    Refuted on both arithmetic and direct measurement. The window is an hour
    wide while the enclosing transaction lasts milliseconds (E1), and the probe
    shows the rollback row's ts is ABOVE the UPPER bound (+0.056s), not below
    the lower one (E3). Right family of cause -- clocks -- wrong bound, wrong
    mechanism, and the proposed `clock_timestamp()` change to `log_event` would
    not have fixed it.
  timestamp: 2026-09-08

- hypothesis: "A unique/natural key from CR-01 (0a792a7) or CR-05 (5380459) made an upsert discard the rollback row"
  evidence: >-
    `events` has no unique key at all and `log_event` is a bare INSERT with no
    ON CONFLICT clause (E2). Neither migration touches `events`. The row is in
    the table (E3).
  timestamp: 2026-09-08

- hypothesis: "The window boundary moved in one of the 8 suspect commits"
  evidence: >-
    `strategy/promotion.py` -- the file that defines the boundary -- was not
    modified by any of the 8 commits (E2). Neither was the test.
  timestamp: 2026-09-08

- hypothesis: "WINDOWS #42's ruling-out of clock skew, on the grounds that the two promotions counted correctly"
  evidence: >-
    RE-VERIFIED CHEAPLY AND OVERTURNED. The inference was inverted: skew at the
    UPPER bound is expected to spare the early rows and cut only the newest, so
    the promotions counting correctly is a PREDICTION of the skew hypothesis
    rather than a refutation of it. Direct measurement puts the server 0.387s
    ahead of the client (E3).
  timestamp: 2026-09-08

- hypothesis: "A correct explanation must account for BOTH rollbacks=0 and demotions=0 (E0)"
  evidence: >-
    The test performs no demotion and asserts `measured.demotions == 0` as its
    EXPECTED value. That counter is correct-by-construction and carries no
    diagnostic information (E5). Only one counter was ever anomalous.
  timestamp: 2026-09-08

## Resolution

root_cause: >-
  TWO conditions, and the AND-gate genuinely fired -- neither alone produces the
  failure, which is why it looked like an unattributable regression.

  (1) LATENT CODE DEFECT: `strategy.promotion.rollback_rate` compared two
  different clocks. `events.ts` is `TIMESTAMPTZ NOT NULL DEFAULT now()`, stamped
  by the Postgres server, but the default upper bound was
  `until = until or dt.datetime.now(dt.timezone.utc)` -- the CLIENT process's
  wall clock. Present since the function was written.

  (2) ENVIRONMENT CHANGE: the operator's machine clock drifted ~0.39s BEHIND the
  Supabase server between 2026-09-07 and 2026-09-08. Measured at +0.386831 /
  +0.387752 / +0.388119 s against an RTT of 0.066 s.

  Together, every event written within ~0.39s of the call is stamped above the
  client-sourced bound and drops out of `ts < until`. The truncation is
  one-sided: it removes the NEWEST rows and leaves older ones, so the result
  stays plausible. In the failing test the rollback is the last of three writes,
  so it alone was cut -- promotions=2, rollbacks=0. NONE of the 8 suspect
  commits is implicated; `strategy/promotion.py` was never touched by any of
  them.

  Not a test defect. The test encodes correct behaviour, and the invariant it
  depends on is already documented by the production caller
  `_rollback_health`, which states that the window "closes on the database
  clock, the same frame events.ts is written in" and reports that claim to the
  operator in `output_json`. The code did not do what the caller documented.
  This is a real production defect, not a test artifact: REQ-023's metric is
  read in the direction where a LOW rollback figure is the alarming one, and a
  defect that can only ever REMOVE rollbacks from the numerator biases it toward
  the precise misreading the requirement warns about.

fix: >-
  In `rollback_rate`, take the default upper bound from the database rather than
  the client: `until = conn.execute("SELECT clock_timestamp()").fetchone()[0]`,
  guarded by `if until is None`. Caller-supplied bounds are untouched.
  `clock_timestamp()` rather than `now()` because `now()` is transaction-START
  time, which would re-introduce the same truncation for any caller that wrapped
  the read in `conn.transaction()`. Production's `since` is
  `pipeline_runs.started_at`, also server-stamped, so both ends of the window
  now sit in one frame -- exactly what `_rollback_health` documents.

  Plus one regression guard, because the original test is an AMBIENT detector:
  it only goes red while the machine clock happens to be drifting, and it was
  green on 2026-09-07 with the defect fully present.
  `test_the_default_window_closes_on_the_database_clock` stops the client clock
  dead (monkeypatching `strategy.promotion.dt` to report the year 2000, after
  all writes) and asserts the counts still come back and that `window_end`
  exceeds the newest event's `ts`. It fails deterministically on any machine,
  drift or no drift.

verification:
  original_repro: >-
    PASS. `test_rollback_rate_reads_rollbacks_over_promotions` green.
    `tests/test_strategy_promotion.py` -- 40 passed in 46.52s.
  regression: >-
    PASS. `tests/test_strategy_promotion.py` + `tests/test_learning_cycle.py`
    run together -- **113 passed in 895.26s (0:14:55)**, zero failures.
    `test_learning_cycle.py` is included deliberately: it exercises
    `_rollback_health`, the only production caller, so the frame-consistency
    claim it reports to `output_json` is covered by a live run and not just by
    the unit test. The 15-minute duration was the conftest advisory DB lock
    (E0(b)), not the change; the lock was waited out, never bypassed.
  revert_check: >-
    PASS -- the strongest signal. With the fix reverted in place
    (`until = dt.datetime.now(dt.timezone.utc)`) and everything else identical,
    BOTH tests go red: the original with `assert 0 == 1`, and the new guard with
    `RollbackRateUnmeasurable: no strategy.promoted events between
    2026-09-08T08:07:11+00:00 and 2000-01-01T00:00:00+00:00` -- the stopped
    client clock appearing verbatim in the bound, which is the defect named
    directly. The bug returns on revert, so the fix is what closes it.
  oracle_type: >-
    DERIVED (contract). The assertion is not a hand-picked constant: it checks
    the frame-consistency contract `_rollback_health` already states -- the
    window bound must come from the same clock as `events.ts` -- via
    `window_end > max(events.ts)`.
  not_verified: >-
    Not run: the full suite (out of scope per instruction). Not fixed: a
    caller-SUPPLIED `since` in client frame still carries a skew-sized error at
    the LOWER bound over short windows. Production is unaffected because its
    `since` is server-stamped, but the API permits it.
  human_confirmation: >-
    CONFIRMED FIXED 2026-09-08 by the coordinator, who re-checked on disk rather
    than relaying the investigator's own report. Independently verified:
    (i) `pytest tests/test_strategy_promotion.py -q -k "rollback_rate or
    database_clock"` -> 4 passed, 36 deselected, 7.41s, UNCONTENDED -- the
    previously-red `test_rollback_rate_reads_rollbacks_over_promotions` among
    them; (ii) `git diff strategy/promotion.py` -> exactly ONE behavioural line,
    guarded by `if until is None`, using `clock_timestamp()`, caller-supplied
    bounds untouched; (iii) `git diff --stat tests/test_strategy_promotion.py`
    -> 63 insertions, 0 DELETIONS, so the original assertion is intact;
    (iv) grep for `skip|xfail|approx|tolerance` in the test file -> one hit, at
    line 84, in a PRE-EXISTING comment about a TARGET constant; nothing
    introduced. The guard test asserts `window_end > latest_event_ts`, a
    deterministic invariant rather than an ambient drift detector.
  guardrail_verdict: accepted

files_changed:
  - "strategy/promotion.py: `rollback_rate` takes its default `until` from `SELECT clock_timestamp()` instead of the client wall clock."
  - "tests/test_strategy_promotion.py: added `test_the_default_window_closes_on_the_database_clock`, a drift-independent regression guard."

## Logged, NOT fixed (out of scope for this defect)

**Both items below remain OPEN after this session is archived.** Closing this
debug session does NOT close them. They were deliberately excluded from the fix
and are carried forward for the operator and for a separate sweep.

- **The operator's machine clock is ~0.39s behind real time.** This fix makes
  `rollback_rate` immune to it, but the drift itself is unaddressed and is a
  system-wide latent hazard on an unattended box. Windows time sync is worth
  checking (`w32tm /resync`). Flagged as an OPERATIONS item, not a code one.
  MEASURED (E3), so this one is a fact, not an inference — the drift is real.
  STAYS OPEN as a RECOMMENDATION to the operator; this session fixed the one
  code path that tripped over it, not the clock.
- **Same two-clock pattern, unverified, elsewhere.** `learning_stage._now()`
  and `learning.step_change._utcnow()` return the client clock and are passed
  into functions that compare against server-stamped columns -- e.g.
  `score_newly_matured(conn, now=_now())`, which drives REQ-004's maturation
  windows (10 days TikTok / 3 days Instagram). At day-scale a sub-second skew is
  harmless, so this is NOT claimed as a defect; it is recorded as an unexamined
  instance of the same pattern in case a future window ever gets short. NOT
  INVESTIGATED -- **INFERENCE ONLY, UNMEASURED.** Do not cite this as a known
  defect; it has never been run, probed, or reproduced. STAYS OPEN — the
  coordinator sweeps it separately.
