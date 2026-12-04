"""
Shared fixtures.

These tests talk to the REAL Supabase database over the Session Pooler. That is
not laziness about mocking -- it is forced by what the phase is proving. There
is no local Postgres anywhere in this architecture (Docker is rejected by D-19,
Supabase is the only Postgres by D-01/D-04), and the crash-resume proof's entire
premise is that state survives process death, which requires the state to be
genuinely COMMITTED. The usual "wrap each test in a transaction and roll back"
isolation trick would make that test vacuous: a child process cannot see rows
inside another process's uncommitted transaction, so there would be nothing to
resume from.

Isolation is therefore by truncation, not by rollback.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys

import pytest
from psycopg import sql

# Repo root on sys.path. pyproject.toml sets pythonpath too, but a subprocess
# spawned by a test does not inherit pytest's sys.path manipulation -- it needs
# PYTHONPATH in its environment, which this makes available consistently.
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# The venv interpreter, used for every subprocess a test launches. sys.executable
# is already this when pytest runs under the venv, but being explicit means a
# test cannot accidentally launch a system Python that has none of the pins.
#
# REPO_ROOT is the WORKTREE root when the suite runs from one, and a worktree has
# no .venv of its own -- the venv lives in the main checkout. Falling back to
# sys.executable keeps the guarantee the explicit path was buying: it is the
# interpreter pytest itself is running under, so it has the pins by
# construction. What the explicit path defends against is a test hardcoding some
# OTHER interpreter, and that is still impossible. Resolve once here rather than
# at each call site -- two of the four sites had the fallback and two did not,
# which is why the suite failed only inside a worktree.
VENV_PYTHON = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
if not VENV_PYTHON.exists():
    VENV_PYTHON = pathlib.Path(sys.executable)

# Where `clean_capability_probes` parks its durable snapshot (CR-03). Under
# backups/ rather than a pytest tmp dir on purpose: a tmp dir is cleaned up by
# the very process whose death is the failure mode being defended against, and
# the operator needs to find this file without knowing pytest's layout.
PROBE_SNAPSHOT_DIR = REPO_ROOT / "backups" / "capability_probes"

# Every table this plan's tests own. Truncated together with CASCADE because
# pipeline_stages -> pipeline_runs and dead_letter -> pipeline_stages are real
# FKs; truncating them separately in the wrong order fails.
# `write_ahead_intents` is here rather than in B5_TABLES because it is ops
# infrastructure (migration 003, D-12), not a §B5 table -- and it MUST be
# truncated between tests: an uncleared marker left behind by a crash-scenario
# test is, by design, indistinguishable from a real crash, so the next test to
# call begin_intent for the same key would fail with AlreadyInFlight for reasons
# that have nothing to do with what it was testing.
#: The secret entry holding the SUITE's own database. Set as the default for
#: `MEDIA_DB_SECRET_ENTRY` before any pool opens; an explicit env var still wins,
#: which is what lets a future CI point somewhere else without editing this file.
#: The fail-closed check below refuses to run if it resolves to production
#: anyway, so overriding it cannot quietly re-create G-02-1.
TEST_DB_SECRET_ENTRY = "supabase_db_url_test"

OPS_TABLES = (
    "dead_letter",
    "pipeline_stages",
    "pipeline_runs",
    "write_ahead_intents",
    "events",
)

# Every table migration 002 ported from Brief §B5, plus the ops tables, because
# pipeline_runs.asset_id now references assets(id) and a TRUNCATE of `assets`
# cannot leave that dangling.
#
# One TRUNCATE ... CASCADE over the whole set rather than per-table DELETEs in
# dependency order: the FK graph here is genuinely tangled (content_variants and
# generation_jobs reference each other), and CASCADE is the only ordering that
# is correct without being maintained by hand every time a table is added.
#
# RESTART IDENTITY matters more than it looks: without it, ids climb across test
# runs and a test that accidentally depends on "the first asset has id 1" passes
# once and then never again.
B5_TABLES = (
    # 04-04's selector store. Truncated like everything else the system writes,
    # and re-seeded by `research.selectors.seed_default_selectors`, which the
    # ingest path calls at run start anyway -- so a test needing a store calls
    # the same idempotent function production does rather than a fixture-only
    # shortcut that could drift from it.
    "selector_store",
    "cost_ledger",
    "agent_runs",
    "agent_scorecards",
    "experiments",
    "playbook",
    "posteriors",
    # Phase 6's REQ-024 freeze state (migration 014). Added in the same commit
    # that creates the table -- the drift check in
    # test_permission_discipline.py is why that is a rule here rather than a
    # habit. It is FK-attached to `channels`, so CASCADE would reach it anyway;
    # listing it explicitly is what makes "nobody truncates this" impossible to
    # arrive at by deleting an unrelated FK later.
    "strategy_freezes",
    # Phase 6's REQ-005 fold ledger (migration 016, 06-REVIEW CR-01). Listed for
    # the same reason `strategy_freezes` is: it is FK-attached to `publications`
    # so CASCADE reaches it anyway, and naming it is what stops "nobody
    # truncates this" from arriving silently if that FK is ever changed. A
    # leftover row here makes the NEXT test's fold a no-op, which shows up as a
    # belief that did not move rather than as an error.
    "posterior_folds",
    "post_scores",
    # Migration 040 (2026-11-22 rescore): shared-day readings moved out of
    # metrics_timeseries. FK-attached to publications; named for the same reason.
    "metrics_timeseries_quarantine",
    # Migration 041 (2026-11-25 family pooling): label->family assignments.
    # A leftover row would give the next test's pooled read family mass it
    # never seeded.
    "attribute_families",
    # Phase 8's synthetic verdicts (migration 018). Listed in the same commit
    # that creates the table, for the reason `strategy_freezes` and
    # `posterior_folds` above give: it is FK-attached to `content_variants` so
    # CASCADE reaches it anyway, and naming it is what stops "nobody truncates
    # this" from arriving silently if that FK is ever changed.
    #
    # The leftover-row failure is worse for this table than for most. Its rows
    # are PREDICTIONS keyed to a variant id, and ids restart with each
    # truncation -- so a verdict left behind by one test is a prediction about
    # somebody else's variant in the next, which reads as real data rather than
    # as residue.
    "sandbox_verdicts",
    # Phase 9's operator frequency override (migration 019, D-64). Listed in
    # the same commit that creates the table, for the same reason
    # `sandbox_verdicts` above gives: it is FK-attached to `channels` so
    # CASCADE reaches it anyway, and naming it is what stops "nobody
    # truncates this" from arriving silently if that FK is ever changed. A
    # leftover row here is an override that outlives the test that wrote it
    # and would read, in the next test, as a real operator decision on a
    # channel that never had one.
    "frequency_overrides",
    # The first-party click counter (migration 020, D-70). Listed in the commit
    # that noticed it was missing rather than the one that created the table --
    # which is the failure this list's drift check exists to catch, and it
    # caught it.
    #
    # It needs naming MORE than its neighbours above, not less. Those are
    # FK-attached and reached by CASCADE anyway, so listing them is belt and
    # braces. `link_clicks` has no foreign key ON PURPOSE -- `post_uuid` is TEXT
    # because a stranger can put any path segment in front of `/g/` and an
    # unrecognised uuid must be recorded rather than rejected -- so nothing
    # cascades to it and an explicit TRUNCATE is the only thing that empties it.
    # Leftover rows would read in the next test as clicks on somebody else's
    # post, against the one sensor the north-star metric has.
    "link_clicks",
    # Durable non-post CTA redirect links (migration 032). Listed in the commit
    # that creates the table, the habit `link_clicks` above exists to enforce.
    # FK-attached to NOTHING (like `link_clicks`), so nothing cascades to it and
    # an explicit TRUNCATE is the only thing that empties it. `source` is UNIQUE,
    # so a leftover `fb_page_cta` row would make the next test's mint read back a
    # stale uuid instead of creating its own.
    "cta_links",
    # Channel-grain follower observations (migration 025). Listed in the SAME
    # commit that creates the table -- the habit `link_clicks` above exists to
    # embarrass this file into keeping. FK-attached to `channels`, so CASCADE
    # reaches it anyway; naming it keeps "nobody truncates this" impossible to
    # arrive at by a later FK change. A leftover row would read in the next
    # test as a follower count somebody recorded for a channel id that now
    # belongs to a different constructed channel.
    "follower_counts",
    # Operator regeneration lineage (migration 021). Listed in the SAME commit
    # that creates the table, which is the habit `link_clicks` above exists to
    # embarrass this file into keeping.
    #
    # It is FK-attached to `content_items` twice, so CASCADE reaches it -- but
    # it must be truncated BEFORE `content_items`, which is why it sits here
    # rather than further down. A leftover row would make `regenerate_item`
    # refuse a clone in the next test, citing a live regeneration on an item id
    # that now belongs to somebody else.
    "content_regenerations",
    # The script-approval gate (migration 023). Listed in the commit that
    # creates it. FK-attached to `content_items`, so it must be truncated
    # BEFORE it -- and a leftover row is the expensive kind: the generation
    # stage would read it as "this item is already awaiting approval" and
    # silently decline to generate anything in the next test.
    "content_briefs",
    # Page-dedupe bookkeeping (migration 022). Listed in the commit that creates
    # it. It is FK-attached to NOTHING, so nothing cascades to it -- and a
    # leftover row is the worst kind for this table: it makes the NEXT test's
    # first page get suppressed as a duplicate, so a suppression test passes
    # while the thing it proves is broken.
    "operator_pages",
    "metrics_timeseries",
    # Own-post comment ingestion (migration 028). Listed in the commit that
    # creates both tables, which is the habit `link_clicks` above exists to
    # embarrass this file into keeping. Both are FK-attached to `publications`
    # so CASCADE reaches them -- and they must be truncated BEFORE it, which
    # is why they sit here. A leftover comment row is the expensive kind: ids
    # restart each truncation, so it would read in the next test as a pending
    # comment on somebody else's publication and the poll tick would spend a
    # (fake) reply on it.
    "own_post_comments",
    "own_post_comment_polls",
    # Migration 039, the Facebook group share queue. share_tasks references
    # publications and share_groups references assets, so CASCADE reaches
    # both; named for the same "nobody truncates this" reason as above.
    "share_tasks",
    "share_groups",
    "publications",
    "approvals",
    "generation_jobs",
    "content_variants",
    "content_attributes",
    "content_items",
    "tactics",
    "strategies",
    "trend_signals",
    "research_findings",
    "competitor_posts",
    "competitor_medians",
    "competitors",
    "accounts",
    "channels",
    "assets",
) + OPS_TABLES

# Tables that exist and are deliberately NOT truncated. Named, so that the
# drift test below can tell "excluded on purpose" from "nobody noticed" --
# which a pattern-based filter could not (WR-06).
#
# capability_probes holds observations a HUMAN made; it is snapshotted and
# restored by clean_capability_probes instead. schema_migrations is migration
# bookkeeping and truncating it would make the migrator replay everything.
NOT_TRUNCATED = ("capability_probes", "schema_migrations")


# Distinct from db/migrate.py's MIGRATION_LOCK_KEY: migrating and running the
# suite are different exclusivities, and sharing one key would make a migration
# block a test run for no reason.
TEST_SUITE_LOCK_KEY = 0x6D6564_69610002

#: How long a queued run waits for the lock before giving up and SAYING so.
#:
#: Long enough to outlast a full three-chunk suite run (~20 minutes measured),
#: because the normal reason to be queued is that a colleague is running the
#: suite and waiting is the correct behaviour. Bounded anyway, because the
#: alternative is a pytest process that hangs forever with no output.
TEST_SUITE_LOCK_WAIT_S = 1800.0

#: Poll interval while queued. Each attempt is a single fast
#: `pg_try_advisory_lock`, so this costs one round trip every few seconds.
TEST_SUITE_LOCK_POLL_S = 5.0


class SuiteLockUnavailable(RuntimeError):
    """The suite could not take exclusive use of the test database."""


def acquire_suite_lock(
    lock_conn,
    key: int = TEST_SUITE_LOCK_KEY,
    *,
    timeout_s: float = TEST_SUITE_LOCK_WAIT_S,
    poll_s: float = TEST_SUITE_LOCK_POLL_S,
    announce=print,
    clock=None,
    sleep=None,
) -> None:
    """
    Take the suite's advisory lock, or raise ONE legible refusal.

    Why this is not just `SELECT pg_advisory_lock(...)`
    -----------------------------------------------------
    It was, and both Phase 3 and Phase 4 verifiers walked into the same trap
    independently while running the suite concurrently. The blocking form waits
    inside a single statement, and the wait was unbounded while Supabase's
    `statement_timeout` was NOT. The server cancelled the statement, psycopg
    raised `QueryCanceled` out of this session-scoped autouse fixture, and
    pytest reported that as a setup ERROR on every single test that requested
    it -- **614 `QueryCanceled` tracebacks** in one case. Anyone reading that
    output concludes the phase is catastrophically broken. It is not a phase
    defect at all; it is two runs politely queueing.

    The suggested one-line fix was `SET LOCAL statement_timeout = 0`, and it
    would not have worked: `SET LOCAL` is scoped to the enclosing transaction,
    and this connection is `autocommit`, so each statement is its own
    transaction and the setting would be discarded before the lock statement
    ran. The session-scoped `SET` below is the form that survives, and it is
    applied here rather than at the call site so the two cannot drift.

    So: two independent defences and one contract.

      1. `SET statement_timeout = 0` on THIS connection only. It is dedicated
         to holding the lock and runs no test queries, so widening its timeout
         cannot mask a slow query anywhere that matters.
      2. Poll `pg_try_advisory_lock` instead of blocking. Every statement is
         then short by construction, so even a pooler-side cap that this
         session cannot clear has nothing long to cancel. This is the defence
         that does not depend on being allowed to change a setting.
      3. On timeout, raise ONE typed error carrying the whole explanation. The
         caller turns it into a single `pytest.exit`, so a queued run produces
         one paragraph instead of a wall of identical tracebacks.

    The trade against the blocking form is fairness: `pg_advisory_lock` queues
    FIFO and polling does not, so with three or more concurrent runs one could
    in principle be passed over. Two is the observed case, the wait is bounded,
    and a starved run now says so instead of hanging -- which is the better
    failure of the two.
    """
    import time

    clock = clock or time.monotonic
    sleep = sleep or time.sleep

    def _try() -> bool:
        return bool(
            lock_conn.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()[0]
        )

    try:
        lock_conn.execute("SET statement_timeout = 0")
        if _try():
            return
        announce(
            "\n[conftest] another pytest run holds the test database; waiting for "
            "it to finish rather than corrupting both runs. Waiting up to "
            f"{timeout_s / 60:.0f} minutes, polling every {poll_s:.0f}s.",
        )
        deadline = clock() + timeout_s
        while True:
            if clock() >= deadline:
                raise SuiteLockUnavailable(
                    "REFUSING TO RUN: another pytest process has held the test "
                    f"database's advisory lock (key {key:#x}) for the whole "
                    f"{timeout_s / 60:.0f}-minute wait.\n"
                    "This is NOT a defect in the code under test. Every "
                    "DB-touching test here runs against one shared live "
                    "Supabase project and the cleanup fixtures TRUNCATE whole "
                    "table sets, so two concurrent runs delete each other's "
                    "rows mid-test. Queueing is the correct behaviour; this "
                    "message means the queue did not clear.\n"
                    "Either wait for the other run to finish and re-run, or -- "
                    "if you are certain nothing else is running -- the holder "
                    "is a leaked session: find it with\n"
                    "    SELECT pid, state, query_start FROM pg_locks l "
                    "JOIN pg_stat_activity a USING (pid) "
                    f"WHERE l.locktype = 'advisory' AND l.objid = {key & 0xFFFFFFFF};\n"
                    "Set GSD_TEST_NO_DB_LOCK=1 to skip the lock entirely, but "
                    "only when you mean to reproduce the race deliberately."
                )
            sleep(poll_s)
            if _try():
                return
    except SuiteLockUnavailable:
        raise
    except Exception as exc:
        # Anything the database throws while queueing -- a cancelled statement,
        # a dropped connection, a pooler timeout -- becomes the SAME single
        # legible refusal. Letting it escape raw is what produced 614 identical
        # `QueryCanceled` tracebacks and made a healthy suite look destroyed.
        raise SuiteLockUnavailable(
            "REFUSING TO RUN: could not take the test database's advisory lock "
            f"(key {key:#x}): {type(exc).__name__}: {exc}\n"
            "This is a test-infrastructure failure, NOT a failure of the code "
            "under test. The lock serialises concurrent pytest runs against the "
            "one shared Supabase project; see tests/conftest.py."
        ) from exc


def pytest_sessionstart(session):
    """
    D-0119 offline mode, armed BEFORE collection so an import-time secret read
    or connection is caught too. See tests/_offline_guard.py for what it blocks.

        MEDIA_TESTS_OFFLINE=1 python -B -m pytest -p no:cacheprovider -q \
            tests/test_path_confinement.py tests/test_reply_outbound_check.py \
            tests/test_maintenance_guard.py tests/test_offline_guard.py
    """
    from tests import _offline_guard

    if not _offline_guard.enabled():
        return
    factory = getattr(session.config, "_tmp_path_factory", None)
    if factory is not None:
        root = factory.getbasetemp()
    else:  # pragma: no cover -- the tmp_path plugin is always loaded
        import tempfile

        root = pathlib.Path(tempfile.mkdtemp(prefix="media-offline-"))
    _offline_guard.install(root)


@pytest.fixture(scope="session", autouse=True)
def _migrated_database():
    """
    Assert credentials exist, then bring the schema up to date -- once per run.

    Autouse and session-scoped: no DB-touching test in this suite is meaningful
    against an unmigrated database, so making it opt-out rather than opt-in
    removes a whole class of confusing failure.

    `MEDIA_TESTS_NESTED=1` skips the MIGRATION AND THE LOCK -- and nothing
    else. `maintenance/proof.py` runs one named test inside a git worktree to
    prove a maintainer patch goes red-then-green, which is pytest inside
    pytest, and this fixture takes a SESSION-LEVEL ADVISORY LOCK: the outer
    session holds it, the inner one polls `pg_try_advisory_lock` forever, and
    the inner run hangs to its timeout. Measured 2026-09-23 at the full 900s,
    three times, 45 minutes of nothing.

    THE ESCAPE MUST NOT JUMP THE G-02-1 GUARD, and on 2026-09-23 it did.
    ---------------------------------------------------------------------
    The first version of this bypass was an early `yield; return` at the TOP of
    the fixture. Everything below it -- the pool-already-built check, the
    `setdefault` that redirects `MEDIA_DB_SECRET_ENTRY` to the SUITE'S OWN
    database, and the resolved-DSN comparison -- was skipped with it. So a
    nested run did not redirect, and its fixtures truncated `assets`,
    `channels`, `publications` and the rest on PRODUCTION.

    That is not hypothetical. `prove_patch` sets `MEDIA_TESTS_NESTED=1` on
    every child pytest it spawns; running the proof suite on 2026-09-24
    truncated the operator's live project, and the service's next tick reported
    a single asset called `healthtest` where three real ones had been.

    So the guard now runs FIRST, unconditionally, for every session nested or
    not -- redirecting the entry and refusing on a production DSN -- and the
    nested flag skips only the two things that actually deadlock. A bypass
    placed above a safety check disables the safety check; the order here is
    the whole protection.
    """
    import os as _os_probe

    _nested = _os_probe.environ.get("MEDIA_TESTS_NESTED") == "1"

    # D-22 as amended: the store is ops.secrets (machine-scoped DPAPI), not
    # keyring. The DPAPI migration repointed every source call site but left
    # these two test call sites on `import keyring` while uninstalling the
    # package -- which took the whole suite from 502 passing to 502 collection
    # errors, silently, because nothing re-ran it. Read through the same
    # accessor db/client.py uses so the two cannot diverge again.
    import os as _os

    from ops.secrets import get_secret, store_location

    from db.client import (
        DB_SECRET_ENTRY_ENV,
        KEYRING_DB_URL_ENTRY,
        KEYRING_SERVICE,
        close_pool,
    )

    # -- G-02-1: the suite gets its OWN database, fail-closed ------------------
    #
    # The cleanup fixtures below TRUNCATE `publications` -- REQ-001's
    # anti-double-post ledger -- along with `assets`, `channels` and `accounts`.
    # Against the production project that erases the operator's channel config
    # and the only record saying a post already went out, after which a resubmit
    # has nothing telling it to refuse. Once a real post exists, that is not
    # inconvenience, it is a live double-post waiting for someone to run pytest.
    #
    # SET FIRST, before anything can open a pool. `db/client` caches its pool, so
    # a single `get_conn()` earlier in collection would pin production for the
    # whole session and this guard would be checking a variable nobody reads.
    #
    # WR-11 (2026-08-31 review): that sentence was true and enforced by nothing.
    # `get_pool()` caches its ConnectionPool in a module-level global the first
    # time it is called, built from whatever `MEDIA_DB_SECRET_ENTRY` resolves to
    # AT THAT MOMENT. Any import-time call into `db.client` -- a future test
    # module, a plugin, another conftest -- runs during pytest's COLLECTION
    # phase, which precedes every fixture including session-scoped autouse ones.
    # It would pin `_pool` to the default entry (production, since
    # `db_secret_entry()` falls back to KEYRING_DB_URL_ENTRY when the env var is
    # unset) before this fixture ever runs. The DSN comparison below would then
    # pass -- it compares secret-entry resolutions, not what `_pool` is already
    # connected to -- and every later TRUNCATE would hit production silently.
    #
    # Nothing does this today; every module defers get_conn()/get_pool() to call
    # time on purpose, and db/client.py's own docstring says so. But the property
    # the isolation guard rests on was held by convention across the whole tree
    # and by no code anywhere. This turns "nothing does this" into "nothing can
    # do it silently", the same standard this file already applies to
    # OPS_TABLES/B5_TABLES drift.
    import db.client as _db_client

    if _db_client._pool is not None:
        pytest.exit(
            "REFUSING TO RUN: db.client's connection pool was already constructed "
            "before the test-database guard ran.\n"
            "Something imported at collection time called get_conn()/get_pool(), "
            "which pins the pool to whatever MEDIA_DB_SECRET_ENTRY resolved to at "
            "that moment -- the PRODUCTION entry, since the guard below had not yet "
            "redirected it. The DSN comparison cannot see this: it compares secret "
            "entries, not the live pool, so the suite would truncate publications, "
            "assets, channels and accounts on the production project while every "
            "check reported clean.\n"
            "Find the import-time database call and defer it to call time.",
            returncode=1,
        )

    # D-0119 offline mode: no secret read, no DSN comparison, no lock, no
    # migration -- nothing below runs. The G-02-1 refusal below is unchanged
    # for every non-offline run; offline it has nothing to guard, because the
    # guard armed in `pytest_sessionstart` makes any secret read or database
    # connection raise. A test that needs the database fails loudly here.
    from tests import _offline_guard

    if _offline_guard.enabled():
        if not _offline_guard._state["armed"]:
            pytest.exit("MEDIA_TESTS_OFFLINE=1 but the offline guard is not armed", returncode=1)
        yield
        return

    _os.environ.setdefault(DB_SECRET_ENTRY_ENV, TEST_DB_SECRET_ENTRY)
    entry = _os.environ[DB_SECRET_ENTRY_ENV]

    if not get_secret(entry):
        pytest.exit(
            f"Missing secret {entry!r} in the machine-scoped secret store "
            f"(service {KEYRING_SERVICE!r}, {store_location()}).\n"
            f"The suite runs against its OWN Supabase project so it cannot "
            f"truncate production data (G-02-1). Store that project's SESSION "
            f"POOLER URI (port 5432) with:\n"
            f"    .venv\\Scripts\\python.exe ops/store_secret.py {entry}",
            returncode=1,
        )

    # The guard that matters. Comparing the RESOLVED DSNs, not the entry names:
    # two entries can hold the same connection string, and it is the string that
    # decides which database gets truncated. A pointer check would pass while
    # both pointed at production.
    if get_secret(entry) == get_secret(KEYRING_DB_URL_ENTRY):
        pytest.exit(
            f"REFUSING TO RUN: {entry!r} resolves to the SAME database as "
            f"{KEYRING_DB_URL_ENTRY!r}.\n"
            f"The cleanup fixtures TRUNCATE publications, assets, channels and "
            f"accounts. Against production that erases the operator's channel "
            f"configuration and REQ-001's record of what has already been "
            f"published -- after which a resubmit can double-post to a live "
            f"brand account.\n"
            f"Point {entry!r} at a separate Supabase project.",
            returncode=1,
        )

    import os

    import psycopg

    from db.client import get_conn
    from db.migrate import apply_pending

    # --- Exclusivity across concurrent pytest processes -----------------------
    #
    # Every DB-touching test in this suite runs against ONE shared live Supabase
    # database, and the cleanup fixtures below `TRUNCATE ... CASCADE` whole table
    # sets. Two pytest processes therefore delete each other's rows mid-test.
    #
    # This is not hypothetical: during wave 2 two executors ran the suite
    # concurrently and produced `LookupError: no pipeline_runs row with id 2` and
    # `DeadlockDetected` in tests that passed cleanly on an exclusive re-run. Both
    # reported it independently. The real cost is not the failure -- it is that a
    # red run stops being evidence of a defect, so every failure has to be
    # re-checked for exclusivity before it can be believed. A test suite you have
    # to interrogate before trusting is barely a test suite.
    #
    # A session-level advisory lock makes concurrent runs QUEUE instead of
    # interleave. Same mechanism `db/migrate.py` uses, different key. Held on a
    # dedicated connection for the whole session: the pooled connections come and
    # go, and a session-level lock dies with the session that took it.
    #
    # The acquisition itself lives in `acquire_suite_lock` -- read its docstring
    # before changing anything here. Queueing was correct and its FAILURE MODE
    # was not: an unbounded wait against a bounded server-side
    # `statement_timeout` surfaced as hundreds of identical `QueryCanceled`
    # setup errors, which reads as a catastrophically broken phase rather than
    # as one run politely waiting for another.
    #
    # Set GSD_TEST_NO_DB_LOCK=1 to opt out (e.g. to reproduce the race deliberately).
    lock_conn = None
    # `_nested` joins the existing opt-out here rather than above the guard.
    # The outer session already holds this lock; an inner one polling for it is
    # the deadlock this flag exists for.
    if not os.environ.get("GSD_TEST_NO_DB_LOCK") and not _nested:
        from db.client import _fetch_db_url  # D-05 chokepoint owns DSN resolution

        lock_conn = psycopg.connect(_fetch_db_url(), connect_timeout=30)
        lock_conn.autocommit = True
        try:
            acquire_suite_lock(lock_conn)
        except SuiteLockUnavailable as exc:
            lock_conn.close()
            # ONE message, not one per test. `pytest.exit` stops the session
            # outright; letting the exception escape a session-scoped autouse
            # fixture would attach the same traceback to every test that
            # requested it, which is the reporting defect being fixed.
            pytest.exit(str(exc), returncode=1)

    try:
        # Same reasoning: the outer session migrated this database already, so a
        # nested run wants the schema rather than a second migration of it.
        if not _nested:
            with get_conn() as conn:
                apply_pending(conn)
        yield
    finally:
        close_pool()
        if lock_conn is not None:
            try:
                lock_conn.execute(
                    "SELECT pg_advisory_unlock(%s)", (TEST_SUITE_LOCK_KEY,)
                )
            finally:
                lock_conn.close()


@pytest.fixture()
def db_conn(_migrated_database):
    """A pooled connection (autocommit) for a single test."""
    from db.client import get_conn

    with get_conn() as conn:
        yield conn


@pytest.fixture()
def clean_ops_tables(db_conn):
    """
    Truncate the ops tables before the test body runs.

    Before, not after, on purpose: when a test fails, the rows it left behind
    are the evidence of why. Cleaning up afterwards would delete exactly the
    state worth inspecting.
    """
    # Table names cannot be bound as query parameters, so this composes them as
    # SQL identifiers rather than interpolating them into a string. OPS_TABLES is
    # a hardcoded constant so an f-string would be safe in fact -- but "safe
    # because of where the value happens to come from" is exactly the reasoning
    # that stops being true after someone edits it, and it would also trip the
    # static no-f-string-SQL check landing in plan 01-05.
    db_conn.execute(
        sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(
            sql.SQL(", ").join(sql.Identifier(t) for t in OPS_TABLES)
        )
    )
    return db_conn


@pytest.fixture()
def clean_b5_tables(db_conn):
    """
    Truncate the full §B5 table set before the test body runs.

    Same before-not-after rule as `clean_ops_tables`: a failed test's leftover
    rows are the evidence of why it failed.

    ONE exception to that rule is enforced by `cost_ledger` specifically -- see
    tests/test_spend_guard.py. Over-cap ledger rows left behind by a test are
    not evidence, they are a landmine: the next unrelated pipeline run reads
    them, trips the real spend cap, and refuses to launch for reasons that have
    nothing to do with the code under test. The spend tests keep their seeded
    amounts far below the operator's configured cap for that reason, and inject
    their own cap rather than relying on the real one.
    """
    db_conn.execute(
        sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(
            sql.SQL(", ").join(sql.Identifier(t) for t in B5_TABLES)
        )
    )
    return db_conn


#: A complete, plausible `content_attributes` row for a seeded content item.
#:
#: CONSTRUCTED, and labelled as constructed: no calendar produced these values
#: and no attribute-level result may be read off a test that uses them. They
#: exist so a seeded item is PUBLISHABLE -- `publish.guard.enforce_attributes_
#: present` refuses an item with no attributes row (REQ-021, plan 05-03), which
#: is exactly what a hand-seeded item used to be.
#:
#: The SHAPE was checked against the two real writers rather than invented:
#: `strategy.allocator._insert_content_attributes` writes these six categorical
#: columns and leaves `uses_trend_audio` to the schema default and `template_id`
#: NULL; `ops.submit._insert_hand_written_attributes` writes the same six plus an
#: optional `template_id`. A fixture that modelled a shape production cannot
#: produce would make every test using it evidence about nothing.
SEEDED_ATTRIBUTES = {
    "hook_type": "question",
    "format": "single_image",
    "topic_cluster": "card_strategy",
    "cta_type": "comment_prompt",
    "length_bucket": "short",
    "time_block": "evening",
}


def seed_content_attributes(conn, content_item_id: int) -> int:
    """
    Give a hand-seeded `content_items` row the attributes REQ-021 requires.

    One helper rather than eight copies of the INSERT, for the reason the
    correlation audit's own tests give: a seeded shape copied into several files
    drifts in one of them, and the one it drifts in is the one nobody re-reads.
    """
    conn.execute(
        "INSERT INTO content_attributes "
        "(content_item_id, hook_type, format, topic_cluster, cta_type, "
        " length_bucket, time_block) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            content_item_id,
            SEEDED_ATTRIBUTES["hook_type"],
            SEEDED_ATTRIBUTES["format"],
            SEEDED_ATTRIBUTES["topic_cluster"],
            SEEDED_ATTRIBUTES["cta_type"],
            SEEDED_ATTRIBUTES["length_bucket"],
            SEEDED_ATTRIBUTES["time_block"],
        ),
    )
    return content_item_id


def write_probe_snapshot(saved) -> pathlib.Path:
    """
    Park the operator's probe rows on DISK before anything deletes them (CR-03).

    Returns the path whether or not it was written -- an empty `saved` needs no
    file, and the restore side treats a missing file as "nothing to put back".
    """
    snapshot = PROBE_SNAPSHOT_DIR / f"capability_probes-{os.getpid()}.json"
    if saved:
        PROBE_SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        snapshot.write_text(
            json.dumps([list(row) for row in saved], default=str, indent=2),
            encoding="utf-8",
        )
        print(f"[conftest] capability_probes snapshotted to {snapshot}")
    return snapshot


def restore_probe_snapshot(conn, saved, snapshot: pathlib.Path) -> None:
    """
    Put the rows back, idempotently, and only then drop the disk copy.

    `ON CONFLICT DO NOTHING` makes a second run harmless, which is what lets the
    snapshot file be a real recovery path rather than a souvenir. The unlink is
    guarded on a COUNT read back from the database: if any INSERT raised -- a
    stale pooled connection is the documented way that happens -- this function
    propagates and the file survives for the operator.
    """
    conn.execute("DELETE FROM capability_probes")
    for row in saved:
        conn.execute(
            "INSERT INTO capability_probes "
            "(platform, capability, media_type, verified_at, evidence) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (platform, capability, media_type) DO NOTHING",
            row,
        )
    if not saved:
        return
    back = conn.execute("SELECT count(*) FROM capability_probes").fetchone()
    if back and back[0] >= len(saved):
        snapshot.unlink(missing_ok=True)


@pytest.fixture()
def clean_capability_probes(db_conn):
    """
    A test needs a known probe state; the operator needs their evidence back.

    `capability_probes` (migration 004) is deliberately NOT in `OPS_TABLES` or
    `B5_TABLES`, so it is never truncated by the fixtures above -- and the
    reason is specific rather than stylistic. Every table in those lists holds
    state the system PRODUCED. This one holds observations a HUMAN made: a
    logged-out browser check of a live post, a disclosure seen working on the
    wire. The suite runs against the same Supabase project the operator uses
    (`tests/conftest.py` truncates real tables by design), so adding this table
    to the truncate list would mean a test run silently destroys evidence that
    can only be recreated by publishing another live post and looking at it.

    The gate would re-arm, which is the safe direction -- but "safe direction"
    is not the standard here. `db/migrations/004_capability_probes.sql` states
    the whole point of the `evidence` column: an unevidenced flag is the
    `[M]`-laundered-into-fact failure this project is most likely to die of, and
    destroying the evidence while leaving the operator to re-record from memory
    is a way of arriving there.

    So: snapshot, clear, yield, restore. This is the one place in the suite that
    restores AFTER rather than only cleaning before, and it is the exception
    that proves the rule -- the rows being put back are not this test's leftover
    evidence, they are somebody else's.

    CR-03: the snapshot is written to DISK before the DELETE, not held only in
    this process's memory. Between the delete and the `finally` the rows existed
    in exactly one place -- a Python list -- and anything that skips the finally
    took the operator's evidence with it: a Ctrl-Break on Windows (SIGBREAK, not
    KeyboardInterrupt in the main thread), an NSSM-triggered reboot, `pytest -x`
    with a hard timeout, an OOM. So did the narrower case needing no kill at
    all: the restore INSERTs run on a pooled connection, and a stale one (the
    exact production failure `tests/test_pool_staleness.py` documents) raises
    inside the finally. A snapshot you cannot survive losing does not belong in
    RAM alone.
    """
    saved = db_conn.execute(
        "SELECT platform, capability, media_type, verified_at, evidence "
        "FROM capability_probes"
    ).fetchall()

    snapshot = write_probe_snapshot(saved)
    db_conn.execute("DELETE FROM capability_probes")
    try:
        yield db_conn
    finally:
        restore_probe_snapshot(db_conn, saved, snapshot)


@pytest.fixture()
def child_env():
    """
    Base environment for a subprocess-launched orchestrator.

    PYTHONPATH is set explicitly because `python -m orchestrator.main` in a child
    process does not inherit pytest's sys.path edits, and PYTHONUNBUFFERED so a
    child that gets killed mid-write does not lose its output to a stdio buffer.
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["PYTHONUNBUFFERED"] = "1"
    # Telegram is LIVE from plan 01-06 onward, and `orchestrator.main` builds a
    # real notifier at startup. Without this, any subprocess test that drives a
    # failing stage would send a real page to the operator's phone on every
    # suite run -- and the predictable response to that is to mute the channel,
    # which breaks the alert path in the only way that matters while every test
    # still passes. Live delivery is a deliberate human check
    # (`python -m notify.telegram --test`), never an automated one.
    env["MEDIA_LIVE_PAGING"] = "0"
    # Ensure a stale pause seam from a previous test can never leak in.
    env.pop("PIPELINE_TEST_PAUSE_AT_STAGE", None)
    env.pop("PIPELINE_TEST_PAUSE_MARKER", None)
    return env


# ---------------------------------------------------------------------------
# Phase 7 -- the dashboard's approval queue
# ---------------------------------------------------------------------------
#
# These live here rather than in one dashboard test module because BOTH
# `test_dashboard_approvals.py` and `test_dashboard_csrf.py` seed the same
# shape: a generated item with a pending `approvals` row. The CSRF module needs
# it for a genuinely load-bearing reason -- its assertions are "403 AND NO WRITE
# HAPPENED", and "no write happened" is only meaningful against a row that a
# correctly-tokened request WOULD have written.


#: What a pipeline test passes when it is NOT about the sandbox.
#:
#: `generate_variant`'s `sandbox_personas` defaults to `None`, meaning D-62's
#: real 15-20 persona panel, and a real panel with no `sandbox_classifier` makes
#: fifteen LIVE Haiku calls -- per variant, in the test suite. Plans 08-01 and
#: 08-03 avoided that by defaulting the panel to `()`, which had the far worse
#: property that PRODUCTION judged nothing while every test stayed green. Plan
#: 08-05 moved the default to the real panel and moved the emptiness HERE, where
#: it is stated per call site instead of inherited.
#:
#: Passing this is a positive statement -- "this test does not exercise the
#: sandbox" -- not an omission. The tests that DO exercise it are
#: `tests/test_sandbox_gates.py`, `tests/test_sandbox_pipeline.py` and
#: `tests/test_sandbox_cost_ledger.py`, and they pass a real panel with a stub
#: judge (or, in the cost test, a real one on purpose).
NO_SANDBOX_PANEL: tuple = ()


def passing_qa_verdicts(**overrides) -> dict:
    """
    All five REQ-018 gates passing, plus a passing caption verdict.

    Deliberately the same SHAPE as `test_submit_variant.py::passing_verdicts`,
    but read from the same source of truth (`generation.qa_gates.GATE_ORDER`),
    so a sixth gate added to REQ-018 makes both files fail rather than letting
    this one quietly seed an item that skips it.
    """
    from generation.qa_gates import COMPLIANCE_KEY, GATE_ORDER

    verdicts = {
        gate: {"passed": True, "skipped": False, "detail": {}} for gate in GATE_ORDER
    }
    verdicts[COMPLIANCE_KEY] = {"passed": True, "verdict": "allow"}
    verdicts.update(overrides)
    return verdicts


def seed_generated_item(
    conn,
    asset_id,
    *,
    asset_path,
    caption="A quiet table, three cards down. AI-generated.",
    kind="image",
    qa_json=None,
    is_selected=True,
    with_lineage=True,
):
    """
    A content item as the GENERATION STAGE leaves it. Returns (item_id, variant_id).

    `asset_path` is REQUIRED with no default, unlike its `test_submit_variant.py`
    sibling. That file can default because a module-scoped autouse fixture
    guarantees a signed artifact exists; there is no such guarantee here, and a
    default pointing at a path that may not exist would fail inside
    `publish.upload.upload_asset`'s `is_file()` refusal with an error about
    bytes rather than about the fixture -- CR-01's exact shape.
    """
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, %s, 'generated') RETURNING id",
        (asset_id, kind),
    ).fetchone()[0]
    # REQ-021 (plan 05-03): the publish guard refuses an item with no attributes
    # row before any of the variant refusals can run.
    seed_content_attributes(conn, item_id)
    variant_id = conn.execute(
        "INSERT INTO content_variants "
        "(content_item_id, label, asset_path, caption_text, qa_json, is_selected) "
        "VALUES (%s, 'v1', %s, %s, %s, %s) RETURNING id",
        (
            item_id,
            asset_path,
            caption,
            json.dumps(passing_qa_verdicts() if qa_json is None else qa_json),
            is_selected,
        ),
    ).fetchone()[0]
    if with_lineage:
        # D-50's lineage fact. `_publishable_variant` refuses a variant without
        # it, so an item seeded with `with_lineage=False` is testing the refusal.
        job_id = conn.execute(
            "INSERT INTO generation_jobs (variant_id, provider, model, status) "
            "VALUES (%s, 'higgsfield', 'text2image_soul_v2', 'completed') RETURNING id",
            (variant_id,),
        ).fetchone()[0]
        conn.execute(
            "UPDATE content_variants SET generation_job_id = %s WHERE id = %s",
            (job_id, variant_id),
        )
    return item_id, variant_id


def seed_pending_approval(conn, content_item_id: int) -> int:
    """
    An `approvals` row as `request_approval` leaves it: pending, undecided.

    Raw SQL rather than calling `publish.orchestrator.request_approval`, because
    a test that seeds through the function under test cannot distinguish "the
    queue reads pending rows" from "the queue reads rows this helper wrote".
    The shape is pinned against the real writer by a dedicated test in
    `test_dashboard_approvals.py`.
    """
    return conn.execute(
        "INSERT INTO approvals (content_item_id) VALUES (%s) RETURNING id",
        (content_item_id,),
    ).fetchone()[0]


@pytest.fixture(autouse=True)
def _artifact_stores_stay_out_of_production(request, tmp_path_factory, monkeypatch):
    r"""
    No test may write into the machine's real artifact stores.

    MEASURED, 2026-09-22, from the production directory listing::

        C:\ProgramData\media-system\variants\item1-variant1-asset.jpg
        C:\ProgramData\media-system\variants\item2-variant2-asset.jpg
        C:\ProgramData\media-system\rejected-variants\item1-variant1.jpg

    Production holds `content_items` 1 and 2 and `content_variants` 1 and 2, so
    those filenames are the SAME namespace a real artifact uses. Both rows
    happen to be `discarded` today, which is luck rather than protection: a
    suite run while item 1 held a live approved variant would have overwritten
    the bytes the publisher was about to upload, and `_require_provenance`
    would then have refused a post for a C2PA mismatch nobody could explain.

    The rejected-variants half predates the durable store and had been landing
    there unnoticed for as long as that directory has existed. Both are
    redirected here rather than in the modules, because a production path that
    reads differently under test is a production path whose real value nothing
    exercises.
    """
    # OPT-OUT, and the one test that needs it proves the fixture is honest.
    # `test_the_durable_dir_is_not_inside_the_temp_dir` asserts the REAL
    # constant does not live under the system temp root -- the single
    # assertion that would have caught the original defect -- and this fixture
    # points it at exactly such a directory. Patched, that test passes by
    # testing the patch. Marked, it reads the shipped value.
    if request.node.get_closest_marker("real_artifact_stores"):
        return

    store = tmp_path_factory.mktemp("artifact-stores")

    from generation import pipeline
    from orchestrator.stages import generation_stage

    monkeypatch.setattr(pipeline, "DURABLE_VARIANT_DIR", store / "variants")
    monkeypatch.setattr(
        generation_stage, "REJECTED_VARIANT_DIR", store / "rejected-variants"
    )
