"""
The ONLY module that writes `playbook`, and the ONLY one that READS its
statistical columns.

REQ-006 in one sentence: "no code path may read a playbook entry as a boolean."

Why that needs an ENFORCED READER and not just an enforced writer
------------------------------------------------------------------
`learning/scorecards.py` established this project's single-writer discipline for
REQ-007 and stated -- correctly, for that requirement -- that "reading either
table is legal everywhere... a rule that forbade reading is a rule that gets
routed around." Do not carry that sentence over here. REQ-007 restricts WHO
WRITES; open reads cost it nothing. REQ-006 restricts HOW A BELIEF MAY BE READ,
and the typed object below prevents a boolean read only for callers who go
through it.

The concrete unguarded path, which is not hypothetical -- it is what a
reasonable person builds next: an agent-context builder runs its own
`SELECT posterior_prob, status FROM playbook`, gets a bare float, and writes
`if row.posterior_prob:`. A posterior of exactly 0.0 -- a real, valid, strongly
held belief that the attribute does NOT work -- is falsy in Python and reads as
"no belief at all". The belief inverts silently, and every test of the accessor
stays green because the accessor was not involved.

So `tests/test_playbook_writer.py` scans statistical READS as well as writes
(its Rule R), and its docstring carries the full argument, because the next
reader's instinct will be to simplify Rule R back to the weaker precedent.
06-RESEARCH asked for exactly this from the start: "one enforced writer, ONE
ENFORCED READER, both scanned."

What is deliberately still legal from anywhere: `SELECT count(*) FROM playbook`
and `SELECT id FROM playbook`. Existence and cardinality cannot misread a
belief, and 06-04's rollback proof counts this table.

Why the entry has no truthiness
---------------------------------
`PlaybookEntry` defines neither `__bool__` nor `__len__`. Python's default makes
every instance truthy, so `if entry:` is uninformative rather than wrong -- and
that is the point. Nothing on this object LOOKS like a yes/no answer by
accident; a caller has to name the field or the property it wants, and
`is_a_rule_in_force` is the only thing here that answers a yes/no question at
all. It refuses today, because the bar it consults is null.

Every proof of this module runs against CONSTRUCTED rows. Production holds zero
`playbook` rows (verified 2026-09-06), so nothing here has ever rendered a
belief anyone measured.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import math
from typing import Any

import psycopg

from config.settings import get_playbook_rule_threshold
from learning.evidence import EvidenceVerdict

__all__ = [
    "BORROWED_HEADER",
    "BRAND_NEUTRAL_ATTRIBUTES",
    "BrandBeliefs",
    "EVIDENCE_SOURCES",
    "EVIDENCE_SOURCE_BLENDED",
    "EVIDENCE_SOURCE_COMPETITOR_PRIOR",
    "EVIDENCE_SOURCE_OWN",
    "EVIDENCE_SOURCE_OWN_POOLED",
    "PLAYBOOK_STATUSES",
    "PlaybookEntry",
    "PlaybookJudgementRefused",
    "brand_beliefs",
    "judge_playbook_entry",
    "playbook_prompt_region",
    "read_playbook_entries",
    "render_for_agent_context",
    "write_playbook_entry",
]


#: `playbook.evidence_source`, migration 014's closed vocabulary.
#:
#: Restated nowhere else in production code, and asserted against both the
#: migration file's text and the live CHECK -- `apply_pending` never re-runs an
#: applied file, so a database assertion alone proves nothing about the file
#: that is still on disk.
EVIDENCE_SOURCE_OWN = "own"
EVIDENCE_SOURCE_COMPETITOR_PRIOR = "competitor_prior"
EVIDENCE_SOURCE_BLENDED = "blended"
#: Migration 037. A brand's belief: its own posts, on a prior borrowed from the
#: other brands (`learning.posteriors.read_pooled_posterior`). `n_obs` is the
#: brand's own count; `prior_pseudo_obs` says how much was borrowed.
EVIDENCE_SOURCE_OWN_POOLED = "own_pooled"
EVIDENCE_SOURCES: tuple[str, ...] = (
    EVIDENCE_SOURCE_OWN,
    EVIDENCE_SOURCE_COMPETITOR_PRIOR,
    EVIDENCE_SOURCE_BLENDED,
    EVIDENCE_SOURCE_OWN_POOLED,
)

#: `playbook.status`, migration 002's closed vocabulary.
PLAYBOOK_STATUSES: tuple[str, ...] = ("hypothesis", "validated", "deprecated")


@dataclasses.dataclass(frozen=True)
class PlaybookEntry:
    """
    One stored belief: the number, its uncertainty, its evidence and its label.

    Frozen, with non-optional floats for `posterior_prob`, `ci_low` and
    `ci_high`. Those annotations are honest only because migration 014 made the
    columns NOT NULL -- a non-optional field over a nullable column is a crash
    deferred to the first NULL row, which is why the schema change came first in
    this plan rather than after the type.

    NO `__bool__`, NO `__len__`. See the module docstring.
    """

    id: int
    asset_id: int | None
    scope: str
    hypothesis: str
    posterior_prob: float
    ci_low: float
    ci_high: float
    #: OWN matured observations. A competitor-seeded belief has zero here no
    #: matter how confident `posterior_prob` looks -- see `learning.posteriors`.
    n_obs: int
    evidence_source: str
    status: str
    first_validated_at: dt.datetime | None = None
    last_reaffirmed_at: dt.datetime | None = None
    #: Migration 029's supersession pointer. `None` means THIS row is the live
    #: belief for its (scope, hypothesis); a value names the row that replaced
    #: it. History rows are read only on request (`include_superseded=True`).
    superseded_by: int | None = None
    #: Migration 037. Observations' worth of OTHER brands' evidence inside
    #: `posterior_prob`. 0 for portfolio and own-only beliefs.
    prior_pseudo_obs: float = 0.0

    @property
    def is_a_rule_in_force(self) -> bool:
        """
        Is this belief strong enough to act on? NOT "is there enough evidence".

        Two conditions, both necessary: the entry is `validated`, and its
        posterior is at or above `playbook_rule_threshold`.

        RAISES `PlaybookRuleThresholdNotSet` today, because that key is null.
        That is the answer, not a failure: a belief cannot be "in force" under a
        bar nobody has set, and the direction a default would fail in is a
        hypothesis behaving like a rule.

        What this property deliberately does NOT check is `n_obs`. REQ-005's
        evidence threshold is a separate question with a separate number, and a
        caller doing strategy promotion must check it itself -- reading
        `posterior_prob` without `n_obs` is 06-RESEARCH's named laundering trap,
        and folding both into one boolean here would hide which half failed.
        This property answers "is the belief strong". It never answers "is there
        enough of our own evidence to act on it".
        """
        return (
            self.status == "validated"
            and self.posterior_prob >= get_playbook_rule_threshold()
        )

    @property
    def ci_width(self) -> float:
        return self.ci_high - self.ci_low


def _row_to_entry(row: Any) -> PlaybookEntry:
    return PlaybookEntry(
        id=int(row[0]),
        asset_id=None if row[1] is None else int(row[1]),
        scope=str(row[2]),
        hypothesis=str(row[3]),
        posterior_prob=float(row[4]),
        ci_low=float(row[5]),
        ci_high=float(row[6]),
        n_obs=int(row[7]),
        evidence_source=str(row[8]),
        status=str(row[9]),
        first_validated_at=row[10],
        last_reaffirmed_at=row[11],
        superseded_by=None if row[12] is None else int(row[12]),
        prior_pseudo_obs=float(row[13]),
    )




def write_playbook_entry(
    conn: psycopg.Connection,
    *,
    scope: str,
    hypothesis: str,
    posterior_prob: float,
    ci_low: float,
    ci_high: float,
    n_obs: int,
    evidence_source: str,
    status: str,
    asset_id: int | None = None,
    first_validated_at: dt.datetime | None = None,
    last_reaffirmed_at: dt.datetime | None = None,
    prior_pseudo_obs: float = 0.0,
) -> PlaybookEntry:
    """
    Write one belief. The only path by which a `playbook` row comes into being.

    Every statistical field is REQUIRED -- no defaults, no `| None`. The
    database now refuses a row missing any of them (migration 014), and this
    signature refuses it one tier earlier, where the caller can still be told
    which one it forgot. Two tiers, deliberately, for migration 011's reason:
    the schema is one migration away from being relaxed by anybody.

    SUPERSEDE-OR-INSERT since migration 029, and no longer INSERT-only. The
    INSERT-only regime wrote one row per belief PER MONTH with nothing marking
    which was current, so no reader could find "the" entry and no prompt could
    be trusted with any of them. Now: if a LIVE row exists for this
    (scope, hypothesis), the new row replaces it and the old row's
    `superseded_by` is pointed at the new one, all inside one transaction --
    history is kept as a chain, and the partial unique index makes a second
    live row impossible at the database.

    TWO THINGS CARRY FORWARD ACROSS A SUPERSESSION, and the second is the
    subtle one. `first_validated_at` carries because it is a fact about the
    BELIEF's history, not about any one row. And a predecessor's `validated`
    STATUS survives a routine re-fold that passes `status="hypothesis"`: the
    monthly fold reports new evidence about the same belief, and letting the
    fold demote a rule would be a status change made by accumulation rather
    than by the evidence gate -- in production, `judge_playbook_entry` is the
    only path that changes a status in either direction, and it consults
    REQ-005's sufficiency and REQ-006's bar to do it. (The writer itself still
    accepts an explicit `status="validated"` for a FRESH belief -- test
    fixtures construct those -- but the production fold never passes it; the
    carry-forward rule above is what keeps the fold from demoting.)

    ONE LIVE ROW PER BELIEF PER BRAND since 037: the live row is found by
    (scope, asset_id, hypothesis), and `scope='asset'` exactly when `asset_id`
    is set. A supersession never changes `asset_id` -- the previous version's
    UPDATE set it from the caller, which would have re-homed a portfolio belief
    onto whichever brand wrote it next.
    """
    if (scope == "asset") != (asset_id is not None):
        raise ValueError(
            f"scope {scope!r} with asset_id={asset_id!r}: a brand's belief is "
            f"scope 'asset' with its asset_id, and every other scope has none "
            f"(037's playbook_scope_key_shape)."
        )
    if not math.isfinite(prior_pseudo_obs) or prior_pseudo_obs < 0.0:
        raise ValueError(
            f"prior_pseudo_obs is {prior_pseudo_obs!r}; it counts borrowed "
            f"observations and must be finite and non-negative."
        )
    if evidence_source not in EVIDENCE_SOURCES:
        raise ValueError(
            f"evidence_source {evidence_source!r} is not one of "
            f"{list(EVIDENCE_SOURCES)} (migration 014's CHECK). Provenance is "
            f"not a free-text field: an unrecognised source is a belief nobody "
            f"can trace back to whose posts it came from."
        )
    if status not in PLAYBOOK_STATUSES:
        raise ValueError(
            f"status {status!r} is not one of {list(PLAYBOOK_STATUSES)} "
            f"(migration 002's CHECK)."
        )
    for name, number in (
        ("posterior_prob", posterior_prob),
        ("ci_low", ci_low),
        ("ci_high", ci_high),
    ):
        if not (0.0 <= float(number) <= 1.0):
            raise ValueError(
                f"{name} is {number!r}; a posterior probability and its "
                f"credible bounds are all in [0, 1]."
            )
    if ci_low > ci_high:
        raise ValueError(
            f"ci_low ({ci_low}) is above ci_high ({ci_high}); that is not an "
            f"interval."
        )
    if n_obs < 0:
        raise ValueError(
            f"n_obs is {n_obs!r}. It counts our own matured observations, and "
            f"a negative count would un-observe something that happened."
        )

    with conn.transaction():
        # The live row, locked so two concurrent writers of one belief
        # serialise: the loser waits, re-reads the winner's state as its
        # predecessor, and folds on top rather than racing the partial unique
        # index. (On the no-row path two concurrent INSERTs still race; the
        # index turns the loser into an integrity error rather than a second
        # live row, which is the fail-closed direction.)
        live = conn.execute(
            "SELECT id, status, first_validated_at, last_reaffirmed_at, "
            "       posterior_prob, ci_low, ci_high, n_obs, evidence_source, "
            "       asset_id, prior_pseudo_obs "
            "  FROM playbook "
            " WHERE scope = %s AND asset_id IS NOT DISTINCT FROM %s::bigint "
            "   AND hypothesis = %s AND superseded_by IS NULL "
            " ORDER BY id LIMIT 1 "
            "   FOR UPDATE",
            (scope, asset_id, hypothesis),
        ).fetchone()

        if live is None:
            row = conn.execute(
                "INSERT INTO playbook "
                "(asset_id, scope, hypothesis, posterior_prob, ci_low, "
                "ci_high, n_obs, evidence_source, status, first_validated_at, "
                "last_reaffirmed_at, prior_pseudo_obs) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "RETURNING id, asset_id, scope, hypothesis, posterior_prob, "
                "ci_low, ci_high, n_obs, evidence_source, status, "
                "first_validated_at, last_reaffirmed_at, superseded_by, "
                "prior_pseudo_obs",
                (
                    asset_id,
                    scope,
                    hypothesis,
                    float(posterior_prob),
                    float(ci_low),
                    float(ci_high),
                    int(n_obs),
                    evidence_source,
                    status,
                    first_validated_at,
                    last_reaffirmed_at,
                    float(prior_pseudo_obs),
                ),
            ).fetchone()
            return _row_to_entry(row)

        # A live row exists. THE LIVE ROW KEEPS ITS ID and is updated in
        # place; the state it held until now is appended as a HISTORY row,
        # born already superseded (`superseded_by` = the live id). Insert-new
        # -then-supersede-old was the obvious shape and cannot work here: a
        # partial unique index is enforced per statement, so the moment the
        # new row went in there would be two live rows for one belief and the
        # INSERT would be refused. Snapshot-then-update never has two live
        # rows at any instant, and it gives readers a stable id for "the"
        # entry as a bonus.
        (
            live_id,
            live_status,
            live_first_validated,
            live_last_reaffirmed,
            live_posterior,
            live_ci_low,
            live_ci_high,
            live_n_obs,
            live_source,
            live_asset_id,
            live_prior_pseudo_obs,
        ) = live

        conn.execute(
            "INSERT INTO playbook "
            "(asset_id, scope, hypothesis, posterior_prob, ci_low, ci_high, "
            "n_obs, evidence_source, status, first_validated_at, "
            "last_reaffirmed_at, superseded_by, prior_pseudo_obs) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                live_asset_id,
                scope,
                hypothesis,
                live_posterior,
                live_ci_low,
                live_ci_high,
                live_n_obs,
                live_source,
                live_status,
                live_first_validated,
                live_last_reaffirmed,
                live_id,
                live_prior_pseudo_obs,
            ),
        )

        # The carry-forward rule from the docstring: a routine
        # hypothesis-status write over a validated live row keeps the rule in
        # force -- only `judge_playbook_entry` demotes, on evidence.
        effective_status = status
        if status == "hypothesis" and str(live_status) == "validated":
            effective_status = "validated"

        row = conn.execute(
            "UPDATE playbook SET "
            "posterior_prob = %s, ci_low = %s, ci_high = %s, "
            "n_obs = %s, evidence_source = %s, status = %s, "
            "prior_pseudo_obs = %s, "
            "first_validated_at = COALESCE(first_validated_at, %s), "
            "last_reaffirmed_at = COALESCE(%s, last_reaffirmed_at) "
            "WHERE id = %s "
            "RETURNING id, asset_id, scope, hypothesis, posterior_prob, "
            "ci_low, ci_high, n_obs, evidence_source, status, "
            "first_validated_at, last_reaffirmed_at, superseded_by, "
            "prior_pseudo_obs",
            (
                float(posterior_prob),
                float(ci_low),
                float(ci_high),
                int(n_obs),
                evidence_source,
                effective_status,
                float(prior_pseudo_obs),
                first_validated_at,
                last_reaffirmed_at,
                live_id,
            ),
        ).fetchone()
        return _row_to_entry(row)


def read_playbook_entries(
    conn: psycopg.Connection,
    *,
    scope: str | None = None,
    asset_id: int | None = None,
    status: str | None = None,
    include_superseded: bool = False,
) -> tuple[PlaybookEntry, ...]:
    """
    Every matching belief, as typed entries. Never dicts, never bare floats.

    LIVE rows only, by default. Migration 029 made the playbook a ledger --
    one live row per (scope, hypothesis) plus its supersession history -- and
    a reader asking "what does the system believe" must not be handed July's
    answer next to September's as though they were two beliefs. History is a
    question a caller has to ASK for (`include_superseded=True`), the same
    make-the-weaker-read-explicit shape `is_a_rule_in_force` has.

    Returns a tuple rather than a list for the same reason `PlaybookEntry` is
    frozen: a caller that can mutate the result can build a "simplified" view of
    it, and the simplification that gets built is always the one that drops the
    fields REQ-006 requires to travel together.
    """
    # ONE plain string literal, with NULL-tolerant predicates rather than a
    # WHERE clause assembled from fragments. Composed SQL beside a governed
    # table is a Rule D violation in `tests/test_playbook_writer.py`, and the
    # rule is right even though this module is excluded from it: SQL a scanner
    # cannot read has to land in the same branch as SQL that violates. Writing
    # the filters as `%s IS NULL OR column = %s` keeps the statement literal and
    # keeps every value parameterised.
    rows = conn.execute(
        "SELECT id, asset_id, scope, hypothesis, posterior_prob, ci_low, "
        "ci_high, n_obs, evidence_source, status, first_validated_at, "
        "last_reaffirmed_at, superseded_by, prior_pseudo_obs "
        "FROM playbook "
        " WHERE (%s::text IS NULL OR scope = %s) "
        "   AND (%s::bigint IS NULL OR asset_id = %s) "
        "   AND (%s::text IS NULL OR status = %s) "
        "   AND (%s::boolean OR superseded_by IS NULL) "
        " ORDER BY id",
        (scope, scope, asset_id, asset_id, status, status, include_superseded),
    ).fetchall()
    return tuple(_row_to_entry(row) for row in rows)


#: Operator decision 2, 2026-10-25 (PLAN-per-brand-learning section 8): the
#: attributes a brand with NO beliefs of its own may see portfolio beliefs for.
#: Delivery facts -- how a post is shaped and when it goes out -- plausibly carry
#: across audiences. `hook_type` and `topic_cluster` are each brand's own
#: vocabulary (gin rummy's "opponent_move" means nothing to a chess app), so
#: they never cross.
BRAND_NEUTRAL_ATTRIBUTES: tuple[str, ...] = (
    "format",
    "length_bucket",
    "time_block",
    "cta_type",
)


@dataclasses.dataclass(frozen=True)
class BrandBeliefs:
    """
    What ONE brand believes, and what it may borrow -- kept apart.

    `own` is the brand's entries (`scope='asset'`, pooled since 037); for the
    portfolio view (`asset_id=None`) it is the portfolio's own entries.
    `borrowed` is non-empty only for a brand with no entries at all: the
    portfolio's beliefs about `BRAND_NEUTRAL_ATTRIBUTES`, which every reader
    must label as other brands' data. Two fields rather than one list with a
    flag, so a reader cannot render the two together by forgetting to look.
    """

    own: tuple[PlaybookEntry, ...]
    borrowed: tuple[PlaybookEntry, ...] = ()


def _attribute_of(entry: PlaybookEntry) -> str:
    return entry.hypothesis.split(" ", 1)[0].split("=", 1)[0]


def brand_beliefs(conn: psycopg.Connection, *, asset_id: int | None) -> BrandBeliefs:
    """
    The beliefs a brand's prompts and reports may show. The ONE place that
    decides it, so the strategy prompt, the per-post generation context and
    creative intel cannot disagree about what a brand believes.

    A brand reads ITS OWN entries only. Before 037 every brand read the
    portfolio's, which is how Word Match was handed Gin Rummy Super's hook
    names; since 037 a brand's entry already carries what it borrows from the
    others, as a pooled prior with its weight on the line
    (`prior_pseudo_obs`), so adding the portfolio's entries beside it would
    count the other brands twice and hide which number is whose.

    `asset_id=None` is the portfolio's view: portfolio entries only, never
    every brand's.
    """
    if asset_id is None:
        return BrandBeliefs(own=read_playbook_entries(conn, scope="global"))
    own = read_playbook_entries(conn, scope="asset", asset_id=asset_id)
    if own:
        return BrandBeliefs(own=own)
    return BrandBeliefs(
        own=(),
        borrowed=tuple(
            entry
            for entry in read_playbook_entries(conn, scope="global")
            if _attribute_of(entry) in BRAND_NEUTRAL_ATTRIBUTES
        ),
    )


#: Heads a borrowed block in every prompt that shows one.
BORROWED_HEADER = (
    "THIS BRAND HAS NO SCORED POSTS YET. The lines below are OTHER BRANDS' "
    "beliefs (the portfolio), shown only for delivery attributes (format, "
    "length, time of day, call to action). They describe other audiences: "
    "weak hints to test, never this brand's results."
)


def render_for_agent_context(
    entries: tuple[PlaybookEntry, ...] | list[Any], *, borrowed: bool = False
) -> str:
    """
    Render beliefs for an agent prompt, with the label attached to the number.

    Every line carries the posterior, the credible interval, `n_obs`, the
    evidence source AND the status word together, and they travel together
    because a model reading "0.62" with nothing beside it will treat it as a
    fact for exactly the reason a human would.

    A `hypothesis` entry is rendered as HYPOTHESIS UNDER TEST, in those words.
    Not "likely", not "probably" -- 06-RESEARCH's Pitfall 1 is a confident-
    looking number reaching a reader who has no way to tell how thin it is, and
    hedging adverbs are what that failure sounds like on its way past review.

    A competitor-seeded entry says so on its own line. `n_obs=0` next to a
    confident posterior is the visible contradiction that makes the provenance
    legible without the reader having to know the rule.

    `borrowed=True` is `BrandBeliefs.borrowed`: portfolio entries shown to a
    brand that has none, and every line says they are other brands' evidence.
    The portfolio row's own `evidence_source` reads "own evidence", which is
    true of the portfolio and false of the brand reading it.
    """
    if not entries:
        return "(no playbook entries)"

    lines: list[str] = []
    for entry in entries:
        label = (
            "HYPOTHESIS UNDER TEST"
            if entry.status == "hypothesis"
            else entry.status.upper()
        )
        if borrowed:
            provenance = "OTHER BRANDS' evidence (portfolio), not this brand's"
        elif entry.evidence_source == EVIDENCE_SOURCE_OWN:
            provenance = "own evidence"
        elif entry.evidence_source == EVIDENCE_SOURCE_OWN_POOLED:
            # A pooled belief's n is this brand's own posts; the borrowed weight
            # is said beside it, or "posterior 0.81, n=4" would hide that other
            # brands' audiences are holding the number up (037).
            provenance = (
                f"own evidence; prior worth {entry.prior_pseudo_obs:.0f} obs "
                f"from other brands (portfolio)"
            )
        else:
            provenance = f"evidence source: {entry.evidence_source}"
        lines.append(
            f"[{label}] {entry.hypothesis} "
            f"(posterior {entry.posterior_prob:.2f}, "
            f"{int(round(100 * (entry.ci_high - entry.ci_low)))}%-wide CI "
            f"[{entry.ci_low:.2f}, {entry.ci_high:.2f}], "
            f"n_obs={entry.n_obs}, {provenance})"
        )
    return "\n".join(lines)


def playbook_prompt_region(
    conn: psycopg.Connection, *, asset_id: int | None = None
) -> str:
    """
    The playbook, rendered for a strategy prompt. The loop-closing read.

    `render_for_agent_context` shipped with ZERO production callers -- beliefs
    were written monthly and read by nothing, so every calendar was invariant
    to everything the system had learned. This function is the read:
    `orchestrator.stages.strategy_stage.run_cascade` calls it once per run and
    hands the string to the CMO and every channel-level SMM call, where
    `strategy.cascade.playbook_block` wraps it in a delimited region.

    A STRING crosses the boundary, not entries, because `strategy/` imports
    nothing from `learning/` (the seam rule `learning.posteriors` documents),
    and because handing typed entries to a prompt builder would put a second
    reader of the statistical columns outside this module -- the single-
    accessor rule REQ-006's scan enforces.

    THE BRAND'S OWN BELIEFS ONLY, since the per-brand rollout's last step
    (`brand_beliefs`). Until then the asset's entries AND every portfolio entry
    were included, which handed one brand's hook vocabulary to another. A brand
    with no entries yet sees the portfolio's delivery beliefs under
    `BORROWED_HEADER`, never its hooks or topics.

    An empty playbook renders an EXPLICIT no-learnings sentence, never an
    empty region: `build_cmo_prompt`'s no-findings rule, applied to beliefs --
    a model handed a blank section still answers, and nothing downstream can
    tell an answer derived from learnings from one derived from a blank.
    """
    view = brand_beliefs(conn, asset_id=asset_id)
    if view.borrowed:
        return BORROWED_HEADER + "\n" + render_for_agent_context(
            view.borrowed, borrowed=True
        )
    entries = view.own
    if not entries:
        return (
            "NO VALIDATED LEARNINGS YET, AND NO HYPOTHESES UNDER TEST. The "
            "playbook is empty: this system has not yet accumulated enough "
            "matured, scored posts to hold any belief about content "
            "attributes. Do not invent one -- set strategy from the research "
            "findings and the constraints alone, and say in your narrative "
            "that no learnings informed this strategy."
        )
    return render_for_agent_context(entries)


def attribute_beliefs_region(
    conn: psycopg.Connection,
    *,
    asset_id: int | None,
    attributes: dict[str, Any],
) -> str | None:
    """
    The beliefs about ONE post's own attributes, for a generation prompt.

    Operator 2026-10-06 (docs/SKILL_ROUTING.md): the generators -- not only
    strategy -- read what the loop has learned. The whole playbook is ~66 lines
    of hypotheses about attributes the calendar has ALREADY chosen for this
    post; handing all of it to a copywriter is noise. Only the entries whose
    `attribute=value` matches this post travel, labelled exactly as
    `render_for_agent_context` labels everything (REQ-006: posterior, CI, n and
    the status word together, never a bare number).

    The brand's own beliefs only, or -- for a brand with none -- the
    portfolio's delivery beliefs labelled as other brands' (`brand_beliefs`).

    None when nothing matches -- the caller says so in its own words.
    """
    wanted = {f"{k}={v}" for k, v in attributes.items() if v}
    if not wanted:
        return None
    view = brand_beliefs(conn, asset_id=asset_id)
    if view.borrowed:
        borrowed = tuple(
            e for e in view.borrowed if e.hypothesis.split(" ", 1)[0] in wanted
        )
        if not borrowed:
            return None
        return BORROWED_HEADER + "\n" + render_for_agent_context(
            borrowed, borrowed=True
        )
    entries = tuple(e for e in view.own if e.hypothesis.split(" ", 1)[0] in wanted)
    return render_for_agent_context(entries) if entries else None


class PlaybookJudgementRefused(Exception):
    """
    A playbook status change did not happen, and this says why.

    `strategy.promotion.PromotionRefused`'s shape, applied to beliefs:
    `reason` is a short machine-readable token so the stage body can record
    refusals by name without parsing prose.
    """

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


def judge_playbook_entry(
    conn: psycopg.Connection,
    *,
    scope: str,
    hypothesis: str,
    verdict: EvidenceVerdict,
    support_threshold: float | None = None,
    asset_id: int | None = None,
    own_posterior_prob: float | None = None,
) -> str:
    """
    Move ONE live belief across the hypothesis/validated line, on evidence.

    THE ONLY PATH THAT CHANGES A PLAYBOOK STATUS, in either direction, and it
    consults the same two numbers, in the same order, as
    `strategy.promotion._cleared_verdict` -- REQ-005's sufficiency first
    (`verdict.threshold_met`, the interval-width stopping rule computed from
    the attribute's own variance), then REQ-006's bar
    (`playbook_rule_threshold`, or the explicit `support_threshold` a test
    supplies). Same gate discipline, same fail-closed getters, same "an unset
    bar is not a bar of zero".

    This is NOT self-grading (REQ-007): the verdict is arithmetic over
    measured, matured KPI observations against operator-set targets --
    external measurement deciding, with the stage merely recording. What
    REQ-007 forbids is an agent's own assessment triggering a change, and no
    agent judgement appears anywhere in this path.

    Returns what happened: `"validated"` (first crossing), `"reaffirmed"`
    (already validated, still clears), `"demoted"` (validated, sufficient
    evidence now says it is not a rule -- the SAME bar, opposite side,
    REQ-023's symmetry applied to beliefs), or `"still_hypothesis"`
    (sufficient evidence, does not clear the bar, was never validated).

    Raises `PlaybookJudgementRefused` when nothing may change: no live entry,
    or insufficient evidence (REQ-005: a status change in EITHER direction
    below the threshold is a strategy change on thin evidence).

    A BRAND's belief (`asset_id` set) must clear the bar TWICE -- operator
    decision 1, 2026-10-25: the pooled posterior (`verdict.posterior_prob`) AND
    the brand's own-only posterior (`own_posterior_prob`,
    `PooledPosterior.own_mean`). Without the second, a pooled mean near 0.80
    could validate a brand's rule partly on other brands' outcomes -- the
    laundering the plan's section 7 names. `own_posterior_prob` is therefore required
    for a brand and refused for the portfolio.
    """
    if (asset_id is None) != (own_posterior_prob is None):
        raise ValueError(
            f"asset_id={asset_id!r} with own_posterior_prob="
            f"{own_posterior_prob!r}: a brand's belief is judged on its pooled "
            f"AND its own-only posterior (decision 1), and the portfolio's on "
            f"its single posterior. Supply both or neither."
        )
    if not verdict.threshold_met:
        raise PlaybookJudgementRefused(
            f"the evidence about {hypothesis!r} is insufficient: its "
            f"{verdict.credible_level:.0%} own-evidence half-width is "
            f"{verdict.observed_halfwidth:.4f} against a target of "
            f"{verdict.target_halfwidth:.4f} (n_obs={verdict.n_obs}). "
            f"REQ-005: no status change in either direction below the "
            f"threshold -- a hypothesis is not validated on thin evidence "
            f"and a rule is not withdrawn on it either.",
            reason="insufficient_evidence",
        )
    if support_threshold is None:
        support_threshold = get_playbook_rule_threshold()
    support_threshold = float(support_threshold)
    supported = verdict.posterior_prob >= support_threshold and (
        own_posterior_prob is None or own_posterior_prob >= support_threshold
    )

    with conn.transaction():
        live = conn.execute(
            "SELECT id, status FROM playbook "
            " WHERE scope = %s AND asset_id IS NOT DISTINCT FROM %s::bigint "
            "   AND hypothesis = %s AND superseded_by IS NULL "
            " ORDER BY id LIMIT 1 "
            "   FOR UPDATE",
            (scope, asset_id, hypothesis),
        ).fetchone()
        if live is None:
            raise PlaybookJudgementRefused(
                f"no live playbook entry exists for ({scope!r}, "
                f"{hypothesis!r}); there is nothing to judge. A judgement "
                f"that inserted its own subject would be a gate writing the "
                f"thing it gates.",
                reason="no_live_entry",
            )
        live_id, live_status = int(live[0]), str(live[1])

        if supported:
            outcome = "reaffirmed" if live_status == "validated" else "validated"
            # An in-place status flip, not a supersession: this is a judgement
            # about the SAME belief -- the statistics are unchanged -- and the
            # two timestamp columns are the judgement's own history.
            conn.execute(
                "UPDATE playbook SET status = 'validated', "
                "first_validated_at = COALESCE(first_validated_at, now()), "
                "last_reaffirmed_at = now() "
                "WHERE id = %s",
                (live_id,),
            )
            return outcome

        if live_status == "validated":
            conn.execute(
                "UPDATE playbook SET status = 'hypothesis' WHERE id = %s",
                (live_id,),
            )
            return "demoted"
        return "still_hypothesis"
