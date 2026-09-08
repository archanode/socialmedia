"""
D-64's override table, D-65's third provenance class, and Plan 09-05's
business logic on top of both.

`FREQUENCY_OVERRIDE_TABLE` and `HUMAN_DIRECTED` are the two constants Plan
09-02 landed for the schema-agreement test and this module to share --
`tests/test_frequency_override_migration.py` compares them against migration
019's declared CHECK and the live constraint, three ways.

`HUMAN_DIRECTED` is the Python-side leg of REQ-033's (D-65) three-way
agreement: migration 019 declares `CHECK (provenance IN ('human-directed'))`
by name (`frequency_overrides_provenance_vocabulary`), the live constraint
enforces it, and this constant is what a writer actually passes. All three
are compared directly in `tests/test_frequency_override_migration.py`, the
same discipline `sandbox.gates.SANDBOX_PROVENANCE` established for 018.

`set_frequency_override` and `resolve_effective_frequency` are Plan 09-05's
business logic (D-64, D-63.2, F-2). Neither reimplements the exploration-band
arithmetic -- both call `strategy.allocator`'s own functions against the LIVE
floor (`orchestrator.stages.strategy_stage.resolve_exploration_floor`), so a
future change to `exploration_floor` in `config/invariants.yaml` changes the
refused set automatically rather than requiring a code edit to notice it did.

F-2, restated for this module: {1, 2, 3, 7} posts/week are refused not
because of a list written here, but because `strategy.allocator.
exploration_share` returns a value above `EXPLORATION_FLOOR_BAND[1]` for each
of them at today's floor (0.15) -- the SAME "share_above_band" fact
`strategy.allocator.WeekCalendar` already carries per week. `ceil` rounding
guarantees the share is never BELOW the floor (see `allocator`'s own module
docstring), so checking only the band's upper bound is complete, not a
simplification.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

from db.client import log_event
from strategy.allocator import EXPLORATION_FLOOR_BAND, exploration_share
from strategy.cascade import MAX_POSTS_PER_WEEK

__all__ = [
    "FREQUENCY_OVERRIDE_TABLE",
    "HUMAN_DIRECTED",
    "FrequencyOverride",
    "FrequencyOverrideReasonRequired",
    "FrequencyOverrideUnsatisfiable",
    "resolve_effective_frequency",
    "set_frequency_override",
]

#: The table migration 019 creates. Named here so a caller never has to spell
#: the table name as a string literal at a second call site.
FREQUENCY_OVERRIDE_TABLE = "frequency_overrides"

#: REQ-033's (D-65) third provenance class: an operator decided this value
#: directly, as opposed to MEASURED (the world did it) or SYNTHETIC (the
#: system imagined it). This is the one value `frequency_overrides.provenance`
#: is ever allowed to hold -- every row in this table is human-directed.
HUMAN_DIRECTED = "human-directed"


class FrequencyOverrideUnsatisfiable(ValueError):
    """
    `posts_per_week` cannot land inside REQ-012's exploration band at the
    live floor -- computed live via `strategy.allocator.exploration_share`,
    never read off a hardcoded set. See F-2 in `09-CONTEXT.md`: this is
    arithmetic, not a bug, and there is no rounding fix.

    A `ValueError` subclass on `strategy.allocator.ExplorationFloorOutOfBand`'s
    own precedent -- refuse rather than silently clamp to the nearest
    satisfiable volume, because a clamp would produce a compliant-looking
    override from a request that was never satisfiable.
    """


class FrequencyOverrideReasonRequired(ValueError):
    """
    D-64: an override with no reason, or a blank/whitespace-only one, is
    refused. Distinct from `FrequencyOverrideUnsatisfiable` so a caller (and
    a test) can tell "the volume can't work" apart from "you didn't say why".
    """


@dataclasses.dataclass(frozen=True)
class FrequencyOverride:
    """
    One `frequency_overrides` row, as `resolve_effective_frequency` reads it
    back -- the most recent row for a channel, never a merge of several.

    Carries `created_at` rather than a precomputed age: age is a function of
    "now", and baking it in here would make this record stale the instant it
    is held past a single call. A caller (the dashboard, per D-63.2) computes
    `now() - created_at` at render time instead.
    """

    id: int
    channel_id: int
    posts_per_week: int
    reason: str
    author: str
    created_at: dt.datetime


def set_frequency_override(
    conn: Any,
    channel_id: int,
    *,
    posts_per_week: int,
    reason: str,
    author: str,
) -> int:
    """
    Validate and store one operator override. INSERT-only -- a second call
    for the same channel adds a second row (D-64: supersession is kept,
    never overwritten by an UPDATE).

    Refuses, in order, without writing anything:
      1. `posts_per_week` outside `1..MAX_POSTS_PER_WEEK` (plain `ValueError`).
      2. A missing or blank `reason` (`FrequencyOverrideReasonRequired`).
      3. A `posts_per_week` whose exploration share -- computed live against
         `resolve_exploration_floor()` -- lands above REQ-012's band
         (`FrequencyOverrideUnsatisfiable`). At exactly 7 (daily posting) the
         message names the REQ-012 band decision explicitly, per F-2 --
         never "unsupported".

    Returns the new row's id.
    """
    if isinstance(posts_per_week, bool) or not isinstance(posts_per_week, int):
        raise ValueError(
            f"posts_per_week must be an integer, got {posts_per_week!r}"
        )
    if not 1 <= posts_per_week <= MAX_POSTS_PER_WEEK:
        raise ValueError(
            f"posts_per_week {posts_per_week!r} is outside 1..{MAX_POSTS_PER_WEEK} "
            f"(strategy.cascade.MAX_POSTS_PER_WEEK)."
        )

    if reason is None or not isinstance(reason, str) or not reason.strip():
        raise FrequencyOverrideReasonRequired(
            f"set_frequency_override requires a non-blank reason (D-64), "
            f"got {reason!r}. An override nobody can explain afterwards is "
            f"a channel the operator finds changed with no account of why."
        )

    # Imported here, not at module level -- `resolve_exploration_floor` lives
    # in `orchestrator.stages.strategy_stage`, and importing it at module
    # scope would make `strategy.frequency` depend on the orchestrator
    # package for a single function call. Deferred import keeps the
    # dependency where it is used, matching this module's own guidance that
    # the floor "arrives as an explicit parameter" everywhere except the one
    # production entry point that resolves it.
    from orchestrator.stages.strategy_stage import resolve_exploration_floor

    floor = resolve_exploration_floor()
    share = exploration_share(posts_per_week, floor)
    low, high = EXPLORATION_FLOOR_BAND
    if share > high:
        if posts_per_week == 7:
            raise FrequencyOverrideUnsatisfiable(
                f"7 posts/week is daily posting. At the live exploration "
                f"floor ({floor:.0%}) the only reachable exploration shares "
                f"at 7 slots are 1/7 (14.3%) and 2/7 (28.6%) -- neither is "
                f"inside REQ-012's [{low:.0%}, {high:.0%}] band, and no "
                f"rounding rule fixes that. Honouring this volume requires "
                f"a REQ-012 band decision nobody has made yet: an operator "
                f"must choose between over-exploring (28.6%) and "
                f"under-exploring (14.3%) before this volume can be set."
            )
        raise FrequencyOverrideUnsatisfiable(
            f"{posts_per_week} posts/week lands at {share:.1%} exploration "
            f"share at the live floor ({floor:.0%}) -- above REQ-012's "
            f"[{low:.0%}, {high:.0%}] band. No integer count of exploration "
            f"slots at this weekly volume falls inside the band, so "
            f"honouring this request would over-explore rather than merely "
            f"round awkwardly. This is arithmetic, not a bug (F-2) -- there "
            f"is no rounding fix."
        )

    row = conn.execute(
        f"INSERT INTO {FREQUENCY_OVERRIDE_TABLE} "  # noqa: S608 - module constant
        "(channel_id, posts_per_week, reason, author, provenance) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (channel_id, posts_per_week, reason, author, HUMAN_DIRECTED),
    ).fetchone()

    override_id = int(row[0])

    log_event(
        conn,
        "frequency.overridden",
        channel_id=channel_id,
        posts_per_week=posts_per_week,
        reason=reason,
        author=author,
        override_id=override_id,
    )

    return override_id


def resolve_effective_frequency(
    conn: Any, *, channel_id: int
) -> FrequencyOverride | None:
    """
    The most recent override for this channel, or `None`.

    `None` means "no override exists" -- the caller falls back to the
    cascade's own `posts_per_week` (Criterion 5's contract); this function has
    no opinion about that value at all and never reads it.

    When a row exists, only the MOST RECENT one is returned
    (`ORDER BY created_at DESC LIMIT 1`), matching `ops.graduation`'s
    `_AUTONOMY_PANEL_SQL` precedent for "current state from a history table".
    Every earlier row stays in `frequency_overrides` untouched -- this
    function reads history, it never trims it.

    `id DESC` is a secondary sort key, not a stylistic addition: two
    overrides for the same channel set in quick succession can land in the
    same microsecond of `created_at`, and `id` -- `GENERATED ALWAYS AS
    IDENTITY`, strictly increasing in insertion order -- is what keeps
    "most recent" well-defined when the timestamp alone is not.
    """
    row = conn.execute(
        f"SELECT id, channel_id, posts_per_week, reason, author, created_at "  # noqa: S608
        f"FROM {FREQUENCY_OVERRIDE_TABLE} "
        "WHERE channel_id = %s "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (channel_id,),
    ).fetchone()

    if row is None:
        return None

    return FrequencyOverride(
        id=int(row[0]),
        channel_id=int(row[1]),
        posts_per_week=int(row[2]),
        reason=row[3],
        author=row[4],
        created_at=row[5],
    )
