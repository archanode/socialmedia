"""
The §B5 schema port, asserted against the LIVE database catalog.

Why information_schema and not a reading of the .sql file
--------------------------------------------------------
A test that parses `002_full_schema.sql` proves the file says the right thing.
This suite proves the DATABASE is the right thing, which is a different and
stronger claim -- it would still fail if a migration were never applied, applied
partially, or if someone altered a column by hand in the Supabase dashboard.
Every assertion below reads pg_catalog / information_schema on the same
connection the orchestrator uses.

The load-bearing test in this file is `test_money_columns_are_numeric` together
with `test_statistical_columns_are_double_precision`. Those two are a tripwire,
not a formality: SQLite's untyped REAL masked the money/statistics distinction
in the original brief, and a mechanical REAL -> DOUBLE PRECISION port would have
silently reintroduced float-money into the exact column (cost_ledger.amount_usd)
that the REQ-009 spend circuit breaker sums and compares against a threshold.
"""

from __future__ import annotations

import pytest

# ---------------------------------------------------------------------------
# MEDIA_SYSTEM_BRIEF.md §B5, transcribed. Table name -> its column names.
#
# This is the D-06 contract in executable form: the brief must stay readable as
# documentation of the live schema, which is only true while the names match.
# Asserted as SET EQUALITY, so this catches an invented column just as loudly as
# a missing one -- schema drift in either direction breaks the brief's claim to
# document reality.
# ---------------------------------------------------------------------------
B5_SCHEMA: dict[str, frozenset[str]] = {
    # --- assets / channels / accounts ---
    "assets": frozenset(
        "id slug name vertical audience goal voice_ref status created_at".split()
    ),
    "channels": frozenset(
        "id asset_id platform handle follower_tier autonomy_level status".split()
    ),
    "accounts": frozenset(
        "id channel_id credential_ref token_expires_at status".split()
    ),
    # --- research ---
    "competitors": frozenset(
        "id asset_id name platform_handles median_views last_scraped_at".split()
    ),
    "competitor_posts": frozenset(
        "id competitor_id platform url captured_json outlier_score tags_json "
        "posted_at scraped_at".split()
    ),
    "research_findings": frozenset(
        "id asset_id source_type source_url summary tags confidence "
        "discovered_at agent_run_id".split()
    ),
    "trend_signals": frozenset(
        "id platform kind identifier uses_48h uses_30d velocity_ratio stage "
        "detected_at".split()
    ),
    # --- strategy (versioned) ---
    #
    # `run_id` on BOTH tables is the third documented extension, added by
    # migration 010 for 05-REVIEW CR-02. Recorded by NAME, for the reason the
    # `attribution_url` comment above gives at length: the discharge for a
    # deliberate extension is writing it down, not relaxing the equality check
    # that would otherwise have caught it. Rationale lives in
    # db/migrations/010_strategy_run_linkage.sql -- in short, `resume_run`
    # re-enters an interrupted stage from line one, and the only safe answer to
    # "did I already write this level?" is keyed on the RUN. Keyed on "the
    # latest row" instead, an emergency re-run would mistake last month's
    # cascade for its own work and write nothing.
    "strategies": frozenset(
        "id asset_id channel_id level version parent_version_id "
        "constraints_json hypotheses_json status created_by_agent "
        "evidence_refs created_at run_id".split()
    ),
    "tactics": frozenset(
        "id strategy_id owner_agent description target_kpi mechanism "
        "eval_window_days status created_at run_id".split()
    ),
    # --- content ---
    "content_items": frozenset(
        "id asset_id tactic_id uuid kind planned_for is_exploration status "
        "created_at".split()
    ),
    "content_attributes": frozenset(
        "content_item_id hook_type format topic_cluster cta_type "
        "length_bucket time_block uses_trend_audio template_id".split()
    ),
    # `attribution_url` is NOT in Brief §B5. It is a deliberate, documented
    # extension added by migration 005 (D-51, plan 03-04), and it is recorded
    # here rather than exempted because this test's whole value is that the
    # schema stays described by its specification -- an extension nobody wrote
    # down is indistinguishable from a schema quietly drifting, which is the
    # exact failure the set-equality check exists to catch. Adding the name here
    # is the discharge; loosening the assertion to a subset check would not be.
    # Rationale for the column lives in db/migrations/005_attribution_url.sql.
    #
    # `cover_path` is the second such extension, added by migration 009 after
    # 03-VERIFICATION found that the assembled cut's cover frame was extracted
    # and then dropped -- so ROADMAP criterion 5's "a SELECTED cover frame" had
    # nothing to select. Recorded by NAME here for the reason stated above: the
    # discharge for a deliberate extension is writing it down, not relaxing the
    # equality check that would otherwise have caught it. Rationale lives in
    # db/migrations/009_variant_cover_path.sql.
    "content_variants": frozenset(
        "id content_item_id label asset_path caption_text generation_job_id "
        "qa_json is_selected attribution_url cover_path".split()
    ),
    "generation_jobs": frozenset(
        "id variant_id provider model request_json cost_usd status "
        "started_at completed_at error".split()
    ),
    # --- publish & measure ---
    "approvals": frozenset(
        "id content_item_id requested_at decision decided_at decided_via "
        "notes".split()
    ),
    # `metrics_state`, `metrics_state_reason` and `metrics_state_at` are the
    # third documented extension, added by migration 012 on 2026-09-06. Recorded
    # by NAME for the reason stated above `content_variants`: the discharge for a
    # deliberate extension is writing it down, not relaxing the equality check.
    #
    # They record what the collector CONCLUDED about a publication's metrics and
    # why. `metrics_state` is NULL for every publication nothing has been
    # concluded about, and one of two values otherwise -- a closed vocabulary,
    # widened from one to two by migration 013 on 2026-09-07 and still closed:
    #
    #   'unreadable'    the platform answered 404 for that specific post.
    #                   Polling STOPS (migration 012).
    #   'sync_stalled'  the provider kept answering HTTP 202 'still syncing'
    #                   past the post's maturation window with zero rows to show
    #                   for it. Polling CONTINUES; only the repeated page stops,
    #                   and the state clears itself if a reading lands
    #                   (migration 013).
    #
    # Both replace the same defect from opposite ends: the collector used to
    # retry a hopeless read to `RETENTION_DAYS = 90` and page every day on the
    # way. Neither value claims a post was deleted -- see WINDOWS #34 and #36.
    #
    # Worth noting HERE, next to the vocabulary, why they are not one more value
    # of `status`: `status` is the publish path's own vocabulary and REQ-001's
    # idempotency check reads it, so moving a row out of 'published' because its
    # metrics became unreadable would invent a state the publish path has to
    # interpret -- and the direction that fails in is a republish. Rationale
    # lives in db/migrations/012_publications_metrics_state.sql.
    "publications": frozenset(
        "id content_item_id channel_id idempotency_key platform_post_id "
        "ai_disclosed status published_at error "
        "metrics_state metrics_state_reason metrics_state_at".split()
    ),
    "metrics_timeseries": frozenset(
        "id publication_id metric_name value collected_at".split()
    ),
    # `negative_signal_unmeasurable` is the fourth documented extension, added
    # by migration 014 on 2026-09-07. Recorded by NAME for the reason stated
    # above `content_variants`: the discharge for a deliberate extension is
    # writing it down, not relaxing the equality check.
    #
    # `negative_signal_flag` is BOOLEAN NOT NULL DEFAULT false, so "there was no
    # negative signal" and "nothing in this system can measure one" are the same
    # stored value -- and today it is always the second. No REQ-019 negative
    # signal (hide rate, not-interested rate, unfollow) is retrievable through
    # the bridge provider at all, so a row recording only `false` would assert a
    # measurement nobody took. Same instrument as `metrics_state_reason`'s
    # UNVERIFIED above. Rationale lives in
    # db/migrations/014_learning_provenance.sql.
    "post_scores": frozenset(
        "publication_id matured_at percentile_rank composite_score breakout "
        "negative_signal_flag negative_signal_unmeasurable".split()
    ),
    # --- learning ---
    # `prior_source`, `prior_alpha` and `prior_beta` are the fifth documented
    # extension (migration 014, 2026-09-07), and `playbook.evidence_source` the
    # sixth. Both make PROVENANCE structural rather than conventional.
    #
    # The load-bearing rule they exist to serve, restated here beside the
    # columns because a schema comment outlives a docstring: **`n_obs` counts
    # OUR OWN matured, scored observations and nothing else.** A
    # competitor-seeded prior moves `prior_alpha`/`prior_beta` and therefore
    # `alpha`/`beta`, and leaves `n_obs` at zero however much competitor
    # evidence shaped it. REQ-005's threshold gates on that counter
    # specifically, which is what stops a confident-looking prior with no own
    # evidence behind it from firing a strategy change -- CLAUDE.md's named
    # worst failure, an `[M]` laundered into a fact, reached through arithmetic.
    #
    # `prior_source` is not a fourth value of `scope`, for the same shape of
    # reason `metrics_state` is not a value of `status`: `scope` answers "which
    # level of the hierarchy is this belief about", and a provenance answer
    # there would make the pooling code special-case a level that is not one.
    "posteriors": frozenset(
        "id scope attribute value alpha beta n_obs updated_at "
        "prior_source prior_alpha prior_beta".split()
    ),
    "playbook": frozenset(
        "id asset_id scope hypothesis posterior_prob ci_low ci_high n_obs "
        "status first_validated_at last_reaffirmed_at evidence_source".split()
    ),
    "experiments": frozenset(
        "id asset_id hypothesis design_json status started_at concluded_at "
        "result_json".split()
    ),
    "agent_scorecards": frozenset(
        "id agent_role asset_id period kpi_json verdict created_at".split()
    ),
    # --- ops: the two tables 001 did not ship ---
    "agent_runs": frozenset(
        "id stage agent_role asset_id model tokens_in tokens_out cost_usd "
        "duration_ms session_id outcome created_at".split()
    ),
    "cost_ledger": frozenset(
        "id asset_id agent_role provider category amount_usd ref_id "
        "recorded_at".split()
    ),
}

# Shipped by migration 001. Their columns are that plan's contract, so this file
# only asserts they still exist -- §B5 is not fully ported without them.
OPS_TABLES_FROM_001 = ("pipeline_runs", "pipeline_stages", "dead_letter")

# --- The float-money tripwire -----------------------------------------------
# Every column in this schema that holds DOLLARS. NUMERIC, exactly, always.
MONEY_COLUMNS = (
    ("cost_ledger", "amount_usd"),
    ("generation_jobs", "cost_usd"),
    ("agent_runs", "cost_usd"),
)

# Every column that holds a CONTINUOUS STATISTIC. DOUBLE PRECISION is correct
# here for the same reason it is wrong above -- these are estimates from
# real-valued mathematics, not exact quantities of money.
STATISTICAL_COLUMNS = (
    ("post_scores", "percentile_rank"),
    ("post_scores", "composite_score"),
    ("posteriors", "alpha"),
    ("posteriors", "beta"),
    ("playbook", "posterior_prob"),
    ("playbook", "ci_low"),
    ("playbook", "ci_high"),
    ("trend_signals", "velocity_ratio"),
    ("competitors", "median_views"),
    ("competitor_posts", "outlier_score"),
    ("research_findings", "confidence"),
    ("metrics_timeseries", "value"),
)


def _columns(conn, table: str) -> dict[str, str]:
    """{column_name: data_type} for a public-schema table."""
    rows = conn.execute(
        """
        SELECT column_name, data_type
          FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name = %s
        """,
        (table,),
    ).fetchall()
    return {r[0]: r[1] for r in rows}


# ---------------------------------------------------------------------------
# Table and column fidelity (D-06)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("table", sorted(B5_SCHEMA) + list(OPS_TABLES_FROM_001))
def test_b5_table_exists(db_conn, table):
    exists = db_conn.execute(
        "SELECT to_regclass(%s) IS NOT NULL", (f"public.{table}",)
    ).fetchone()[0]
    assert exists, f"§B5 table {table!r} is missing from the database"


#: Columns this schema has grown SINCE the brief, each with the migration that
#: added it and what it is for.
#:
#: WHY THIS EXISTS RATHER THAN A SUBSET CHECK. The test below is a SET EQUALITY
#: on purpose -- its own docstring says a subset check "would pass while the
#: port quietly grew columns the brief does not document, which is precisely how
#: a schema stops being described by its own specification". That argument is
#: right and is not weakened here: growth is still refused by default, and a new
#: column still turns this test red until somebody writes down what it is. The
#: list is the place to write it.
#:
#: What changed is that three migrations have since added columns for reasons
#: the brief could not have anticipated, and leaving the test red would have
#: meant either deleting the equality or living with a permanent failure. Both
#: are worse than an inventory that has to be maintained deliberately.
ADDED_AFTER_THE_BRIEF: dict[str, dict[str, str]] = {
    "content_attributes": {
        "story_type": (
            "038_content_attributes_story_type.sql. Meta's Reels story types as "
            "a seventh categorical attribute, so the narrative shape of a reel "
            "is an experiment the loop scores. Video only: 'none' on stills, "
            "'unspecified' where no story type was recorded."
        ),
    },
    "playbook": {
        "superseded_by": (
            "029_playbook_lifecycle.sql. The playbook became a LEDGER with one "
            "live row per belief. It was INSERT-only, so every monthly "
            "posteriors run wrote a fresh row per (scope, hypothesis) with "
            "nothing marking which was current -- and because nothing could "
            "update a row, nothing could write status='validated' either, "
            "leaving REQ-006's `is_a_rule_in_force` structurally False forever. "
            "This column is what points a retired row at the one that replaced "
            "it."
        ),
        "prior_pseudo_obs": (
            "037_per_asset_posteriors.sql. A brand's belief is pooled with the "
            "other brands', and its n_obs counts only its own posts. This is how "
            "many observations' worth of OTHER brands' evidence the posterior "
            "borrowed, so REQ-006's 'number travels with its n' does not hide "
            "that somebody else's audience is holding the number up."
        ),
    },
    "posteriors": {
        "asset_id": (
            "037_per_asset_posteriors.sql. Beliefs per BRAND: until 037 every "
            "posterior was one global pool across gin rummy, a word game and two "
            "chess apps, and every brand's prompt rendered the same beliefs. "
            "NULL is the portfolio level; 037's CHECK ties it to scope."
        ),
    },
    "post_scores": {
        "engagement_rate": (
            "024_post_scores_engagement.sql. `score_publication` computed "
            "REQ-020's engagement rate and then wrote a row that did not "
            "contain it -- the one durable record of how a post did held only "
            "the reach-rank family."
        ),
        "engagement_basis": (
            "024_post_scores_engagement.sql. WHICH denominator the rate was "
            "computed against. A rate whose basis is unrecorded cannot be "
            "compared across platforms that count reach differently."
        ),
        "comparators": (
            "024_post_scores_engagement.sql. How many posts the percentile was "
            "ranked against. `MIN_COMPARATORS` gates the score and the count "
            "travelled on the dataclass, so the row could not answer 'was that "
            "0.8 composite ranked against 2 posts or 30?'."
        ),
    },
    "publications": {
        "boosted_at": (
            "031_publications_boost.sql, Stage 1.1 of OPERATOR-ACTIONS-v2. The "
            "operator manually boosts posts the dashboard flags at high "
            "engagement, while the learning loop ranks posts BY engagement -- "
            "so paid reach inflates exactly the posts the loop already believes "
            "are winners and the loop reads the inflation as confirmation. A "
            "boosted post is excluded from the learning signal entirely, and "
            "these three columns are how a row says it was boosted."
        ),
        "boost_spend": ("031_publications_boost.sql, with `boosted_at`."),
        "boost_ended_at": ("031_publications_boost.sql, with `boosted_at`."),
        "shared_to_groups_at": (
            "039, the Facebook group share queue. The first time an operator "
            "confirmed sharing the post into a group. Unlike `boosted_at` the "
            "post STAYS in scoring (excluding shared posts would starve the "
            "cold-start loop); the column lets the loop compare shared and "
            "unshared posts as a confound to model."
        ),
    },
    "content_items": {
        "is_test": (
            "035_test_campaign.sql. A test campaign item: generated on demand "
            "for the operator to look at, never published until promoted. An "
            "explicit flag rather than a NULL `planned_for`, because the publish "
            "tick reads a NULL slot as 'due now' -- the one shape that would put "
            "a test post on a live brand account."
        ),
    },
    "content_variants": {
        "media_paths": (
            "036_variant_media_paths.sql. The ordered slides of an Instagram "
            "carousel, media_paths[0] = asset_path. NULL for single media, so "
            "every reader written before carousels behaves exactly as before; "
            "every slide is C2PA-signed and re-verified before upload (REQ-002)."
        ),
    },
}


@pytest.mark.parametrize("table", sorted(B5_SCHEMA))
def test_b5_column_names_match_the_brief(db_conn, table):
    """
    Names as the brief writes them -- no renames, no extras (D-06).

    Set equality rather than a subset check. A subset check would pass while the
    port quietly grew columns the brief does not document, which is precisely
    how a schema stops being described by its own specification.
    """
    actual = frozenset(_columns(db_conn, table))
    expected = B5_SCHEMA[table] | frozenset(ADDED_AFTER_THE_BRIEF.get(table, {}))
    assert actual == expected, (
        f"{table}: missing={sorted(expected - actual)} "
        f"unexpected={sorted(actual - expected)}. A column the brief does not "
        f"document needs a row in ADDED_AFTER_THE_BRIEF naming the migration "
        f"that added it and what it is for."
    )


@pytest.mark.parametrize("table", sorted(ADDED_AFTER_THE_BRIEF))
def test_no_post_brief_column_is_recorded_that_does_not_exist(db_conn, table):
    """
    The inventory cannot outlive its columns.

    A row left behind after a migration dropped its column is standing
    permission to reintroduce an undocumented name -- the same rot
    `tests/test_permission_discipline.py::test_no_exemption_is_stale` exists to
    stop, applied to this list. Each entry must also carry a reason: an
    inventory of blank strings would satisfy the equality above while
    documenting nothing.
    """
    actual = frozenset(_columns(db_conn, table))
    for column, reason in ADDED_AFTER_THE_BRIEF[table].items():
        assert column in actual, (
            f"{table}.{column} is recorded in ADDED_AFTER_THE_BRIEF but is not "
            f"in the database; delete the entry rather than leaving it"
        )
        assert column not in B5_SCHEMA[table], (
            f"{table}.{column} IS in the brief -- recording it as an addition "
            f"hides it from the equality that guards the brief's own columns"
        )
        assert reason.strip(), f"{table}.{column} is recorded with no reason"


# ---------------------------------------------------------------------------
# The money / statistics split -- the highest-value assertion in this file
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("table,column", MONEY_COLUMNS)
def test_money_columns_are_numeric(db_conn, table, column):
    """
    Dollars are NUMERIC. Not real, not double precision, not float.

    cost_ledger.amount_usd is summed over an entire rolling window and compared
    against the spend cap. Accumulated binary-float error in that sum moves the
    circuit breaker's trip point by an amount nobody can predict or reproduce.
    """
    data_type = _columns(db_conn, table).get(column)
    assert data_type == "numeric", (
        f"{table}.{column} is {data_type!r}, must be 'numeric' -- this column "
        f"holds money and floating point is wrong for money"
    )


@pytest.mark.parametrize("table,column", STATISTICAL_COLUMNS)
def test_statistical_columns_are_double_precision(db_conn, table, column):
    data_type = _columns(db_conn, table).get(column)
    assert data_type == "double precision", (
        f"{table}.{column} is {data_type!r}, expected 'double precision'"
    )


def test_money_columns_have_four_decimal_places(db_conn):
    """
    NUMERIC(10,4), not bare NUMERIC.

    Per-call LLM costs land in the third and fourth decimal place. An unscaled
    NUMERIC would store them faithfully, but declaring the scale is what makes
    the intent auditable and stops a later migration from rounding to cents.
    """
    for table, column in MONEY_COLUMNS:
        row = db_conn.execute(
            """
            SELECT numeric_precision, numeric_scale
              FROM information_schema.columns
             WHERE table_schema = 'public'
               AND table_name = %s AND column_name = %s
            """,
            (table, column),
        ).fetchone()
        assert row == (10, 4), f"{table}.{column} is NUMERIC{row}, expected (10, 4)"


def test_ledger_sum_is_exact_decimal(db_conn, clean_b5_tables):
    """
    The float-money bug, demonstrated rather than asserted about.

    Three rows of $0.10 must sum to exactly $0.30. In binary floating point
    0.1+0.1+0.1 is 0.30000000000000004; a cap comparison against that value is
    a coin flip at the boundary. psycopg maps NUMERIC to Decimal, so this also
    proves the exactness survives the round trip into Python, not just the sum
    inside Postgres.
    """
    from decimal import Decimal

    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("exactness-probe", "Exactness Probe", "active"),
    ).fetchone()[0]

    for _ in range(3):
        db_conn.execute(
            "INSERT INTO cost_ledger (asset_id, agent_role, provider, category, "
            "amount_usd) VALUES (%s, %s, %s, %s, %s)",
            (asset_id, "probe", "test", "llm", Decimal("0.10")),
        )

    total = db_conn.execute(
        "SELECT SUM(amount_usd) FROM cost_ledger WHERE asset_id = %s", (asset_id,)
    ).fetchone()[0]

    assert isinstance(total, Decimal)
    assert total == Decimal("0.3000")
    # The point of the test: exact equality, which float arithmetic fails.
    assert str(total) == "0.3000"


# ---------------------------------------------------------------------------
# Type-mapping rules applied across the whole port
# ---------------------------------------------------------------------------


def test_no_bare_timestamp_columns_anywhere(db_conn):
    """
    Every timestamp is TIMESTAMPTZ across all of §B5.

    Written as a catalog sweep rather than a per-column list on purpose: a
    hand-maintained list silently stops covering columns added by later
    migrations, and 'without time zone' is the kind of default that creeps back
    in one column at a time.
    """
    bad = db_conn.execute(
        """
        SELECT table_name, column_name, data_type
          FROM information_schema.columns
         WHERE table_schema = 'public'
           AND data_type IN ('timestamp without time zone', 'time without time zone')
         ORDER BY table_name, column_name
        """
    ).fetchall()
    assert bad == [], f"bare TIMESTAMP columns found: {bad}"


def test_no_float_or_real_columns_anywhere(db_conn):
    """
    `real` (float4) appears nowhere. A mechanical SQLite REAL -> real port is
    exactly the mistake this schema was written to avoid, and unlike the money
    columns above this sweep also catches it in tables added later.
    """
    bad = db_conn.execute(
        """
        SELECT table_name, column_name
          FROM information_schema.columns
         WHERE table_schema = 'public' AND data_type = 'real'
         ORDER BY table_name, column_name
        """
    ).fetchall()
    assert bad == [], f"single-precision `real` columns found: {bad}"


def test_json_columns_are_jsonb_not_json(db_conn):
    bad = db_conn.execute(
        """
        SELECT table_name, column_name
          FROM information_schema.columns
         WHERE table_schema = 'public' AND data_type = 'json'
         ORDER BY table_name, column_name
        """
    ).fetchall()
    assert bad == [], f"plain `json` columns found (should be jsonb): {bad}"


def test_content_items_uuid_defaults_to_gen_random_uuid(db_conn):
    row = db_conn.execute(
        """
        SELECT data_type, column_default, is_nullable
          FROM information_schema.columns
         WHERE table_schema = 'public'
           AND table_name = 'content_items' AND column_name = 'uuid'
        """
    ).fetchone()
    data_type, default, nullable = row
    assert data_type == "uuid"
    assert nullable == "NO"
    assert default is not None and "gen_random_uuid()" in default, default


def test_content_items_uuid_is_unique(db_conn):
    """§B5 marks this column UNIQUE; a stable external id that repeats is not one."""
    count = db_conn.execute(
        """
        SELECT count(*) FROM pg_constraint c
          JOIN pg_class t ON t.oid = c.conrelid
         WHERE t.relname = 'content_items' AND c.contype = 'u'
           AND pg_get_constraintdef(c.oid) LIKE '%%(uuid)%%'
        """
    ).fetchone()[0]
    assert count == 1


# ---------------------------------------------------------------------------
# GENERATED ALWAYS AS IDENTITY -- the accidental-explicit-id footgun
# ---------------------------------------------------------------------------


def test_identity_column_rejects_an_explicit_id(db_conn, clean_b5_tables):
    """
    GENERATED ALWAYS, not BY DEFAULT.

    Under BY DEFAULT an explicit id INSERT succeeds and leaves the sequence
    behind the table's actual maximum, so the failure surfaces much later as a
    duplicate-key error on an unrelated insert. ALWAYS turns it into an error at
    the line that caused it.
    """
    import psycopg

    with pytest.raises(psycopg.errors.GeneratedAlways):
        db_conn.execute(
            "INSERT INTO assets (id, slug, name, status) VALUES (%s, %s, %s, %s)",
            (999_001, "explicit-id-probe", "Explicit Id Probe", "active"),
        )


def test_every_b5_id_column_is_generated_always(db_conn):
    """The rule holds for every table that has an `id`, not just the one probed."""
    tables_with_id = [t for t, cols in B5_SCHEMA.items() if "id" in cols]
    rows = db_conn.execute(
        """
        SELECT table_name, is_identity, identity_generation
          FROM information_schema.columns
         WHERE table_schema = 'public'
           AND column_name = 'id'
           AND table_name = ANY(%s)
         ORDER BY table_name
        """,
        (tables_with_id,),
    ).fetchall()
    assert len(rows) == len(tables_with_id)
    wrong = [(t, ident, gen) for t, ident, gen in rows if gen != "ALWAYS"]
    assert wrong == [], f"id columns not GENERATED ALWAYS: {wrong}"


# ---------------------------------------------------------------------------
# Constraints that carry a requirement
# ---------------------------------------------------------------------------


def test_publications_idempotency_key_is_unique(db_conn):
    """
    REQ-001's structural half. The UNIQUE constraint IS the idempotency
    mechanism -- a retry recomputes the same deterministic key and collides,
    rather than running a check-then-insert with a TOCTOU window across an
    external POST.
    """
    count = db_conn.execute(
        """
        SELECT count(*) FROM pg_constraint c
          JOIN pg_class t ON t.oid = c.conrelid
         WHERE t.relname = 'publications' AND c.contype = 'u'
           AND pg_get_constraintdef(c.oid) LIKE '%%(idempotency_key)%%'
        """
    ).fetchone()[0]
    assert count == 1


def test_pipeline_runs_asset_id_fk_was_attached(db_conn):
    """
    Migration 001 deliberately left this FK off because `assets` did not exist
    yet, with a comment pointing at 002. This asserts the loop actually closed
    -- a deferred constraint that nobody remembers to add is indistinguishable
    from one that was never intended.
    """
    definition = db_conn.execute(
        """
        SELECT pg_get_constraintdef(c.oid)
          FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
         WHERE t.relname = 'pipeline_runs' AND c.contype = 'f'
        """
    ).fetchall()
    assert any("REFERENCES assets(id)" in d[0] for d in definition), definition


def test_cost_ledger_refuses_a_negative_amount(db_conn, clean_b5_tables):
    """
    A negative ledger row would credit spend back under the cap. The guard sums
    this column, so a sign flip is a cap bypass, not a bookkeeping quirk.
    """
    import psycopg
    from decimal import Decimal

    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("negative-probe", "Negative Probe", "active"),
    ).fetchone()[0]

    with pytest.raises(psycopg.errors.CheckViolation):
        db_conn.execute(
            "INSERT INTO cost_ledger (asset_id, agent_role, provider, category, "
            "amount_usd) VALUES (%s, %s, %s, %s, %s)",
            (asset_id, "probe", "test", "llm", Decimal("-1.0000")),
        )


def test_cost_ledger_category_vocabulary_is_enforced(db_conn, clean_b5_tables):
    import psycopg
    from decimal import Decimal

    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("category-probe", "Category Probe", "active"),
    ).fetchone()[0]

    with pytest.raises(psycopg.errors.CheckViolation):
        db_conn.execute(
            "INSERT INTO cost_ledger (asset_id, agent_role, provider, category, "
            "amount_usd) VALUES (%s, %s, %s, %s, %s)",
            (asset_id, "probe", "test", "not-a-category", Decimal("1.0000")),
        )


# ---------------------------------------------------------------------------
# D-03: Postgres full-text replaces FTS5 for the playbook index
# ---------------------------------------------------------------------------


def test_playbook_has_a_working_full_text_index(db_conn, clean_b5_tables):
    """
    D-03 traded FTS5 for Postgres full-text when the system of record moved.
    Asserting the index EXISTS is weak -- a GIN index over a non-IMMUTABLE
    expression cannot even be created, but one over the wrong expression is
    created happily and then never used. So this runs an actual match query.
    """
    indexdef = db_conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE tablename = 'playbook' "
        "AND indexname = 'idx_playbook_hypothesis_fts'"
    ).fetchone()
    assert indexdef is not None, "playbook full-text index is missing"
    assert "gin" in indexdef[0].lower()
    assert "to_tsvector" in indexdef[0]

    # `posterior_prob`, `ci_low` and `ci_high` became NOT NULL in migration 014
    # (REQ-006: a playbook entry always carries a posterior, an interval and an
    # n), so this row supplies them. CONSTRUCTED values -- this test is about
    # the text index, and nothing may read a number off it.
    db_conn.execute(
        "INSERT INTO playbook (scope, hypothesis, status, posterior_prob, "
        "ci_low, ci_high) VALUES (%s, %s, %s, %s, %s, %s)",
        (
            "global",
            "Hooks phrased as a question outperform statements",
            "hypothesis",
            0.5,
            0.2,
            0.8,
        ),
    )
    hits = db_conn.execute(
        "SELECT count(*) FROM playbook "
        "WHERE to_tsvector('english', hypothesis) @@ plainto_tsquery('english', %s)",
        ("outperforming hooks",),
    ).fetchone()[0]
    # 'outperforming' stems to 'outperform', 'hooks' to 'hook' -- a LIKE query
    # would miss both, which is the whole reason this is a text-search index.
    assert hits == 1


def test_pgvector_is_not_installed(db_conn):
    """
    CONTEXT defers the pgvector question to Phase 6. This asserts the deferral
    held -- an extension added speculatively is surface nobody owns, and its
    absence should be a decision rather than an oversight discovered later.
    """
    installed = db_conn.execute(
        "SELECT count(*) FROM pg_extension WHERE extname = 'vector'"
    ).fetchone()[0]
    assert installed == 0
