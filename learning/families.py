"""
Label families: which hook and topic labels pool with each other across brands.

OPERATOR DECISION, 2026-11-25 (.planning/PLAN-cross-brand-family-pooling.md).
Exact-label pooling did almost nothing for these two columns, because the SMM
invents labels per channel: `question`, `question_first`, `challenge_question`
and `position_question` were four unrelated beliefs. A family groups them, and
`learning.posteriors.read_pooled_posterior` lets a label borrow from its family
siblings at `pooling_family_factor`, inside the same `pooling_shrinkage_k` cap.

[M], NOT A FACT. "Labels in one family perform alike" is a prior the system
tests (`family_coherence`), never evidence: family mass enters `prior_alpha`/
`prior_beta` only and never `n_obs`, so REQ-005 eligibility and REQ-006
validation see none of it.

TWO SOURCES OF ASSIGNMENTS, ONE TABLE. `config/learning_families.yaml` holds
the closed family list and the operator-approved backfill for every label that
existed on 2026-11-25; `ops.seed_attribute_families` writes that into
`attribute_families` once. After that, the SMM declares a family for each label
it invents (`ChannelVocabulary.hook_family` / `topic_family`) and
`strategy.insert_strategy` writes it. Pooling reads only the table. An
operator assignment is never overwritten by the SMM: the operator approved it,
and a model re-labelling it would undo that review silently.

FAIL CLOSED. A label with no row, or a row whose family is NULL, borrows
exact-label only -- exactly the behaviour before this module existed.
"""

from __future__ import annotations

import functools
from typing import Any, Mapping

import yaml

from config.settings import CONFIG_DIR

__all__ = [
    "FAMILY_ATTRIBUTES",
    "FAMILIES_PATH",
    "SOURCE_OPERATOR",
    "SOURCE_SMM",
    "backfill_assignments",
    "family_coherence",
    "family_definitions",
    "family_map",
    "load_families_config",
    "unmapped_labels",
    "write_family_assignments",
]

FAMILIES_PATH = CONFIG_DIR / "learning_families.yaml"

#: The two columns that have families. Every other categorical column pools on
#: exact labels as before -- their vocabularies already overlap across brands.
FAMILY_ATTRIBUTES: tuple[str, ...] = ("hook_type", "topic_cluster")

SOURCE_OPERATOR = "operator_backfill"
SOURCE_SMM = "smm"


@functools.lru_cache(maxsize=1)
def _cached(path: str, mtime: float) -> dict[str, Any]:
    parsed = yaml.safe_load(open(path, encoding="utf-8").read())
    if not isinstance(parsed, dict) or not isinstance(parsed.get("families"), dict):
        raise ValueError(f"{path}: needs a top-level `families` mapping")
    for attribute in FAMILY_ATTRIBUTES:
        names = parsed["families"].get(attribute)
        if not isinstance(names, dict) or not names:
            raise ValueError(f"{path}: families.{attribute} must be a non-empty mapping")
    return parsed


def load_families_config() -> dict[str, Any]:
    """The parsed yaml. Re-read when the file changes (keyed on mtime)."""
    return _cached(str(FAMILIES_PATH), FAMILIES_PATH.stat().st_mtime)


def family_definitions(attribute: str) -> dict[str, str]:
    """The closed family list for one attribute: {family: one-line definition}."""
    if attribute not in FAMILY_ATTRIBUTES:
        raise KeyError(f"{attribute!r} has no families; only {FAMILY_ATTRIBUTES}")
    return {str(k): str(v) for k, v in load_families_config()["families"][attribute].items()}


def backfill_assignments() -> list[tuple[str, str, str, str | None]]:
    """
    Every approved (slug, attribute, label, family-or-None) from the yaml.

    Raises on a family that is not in the closed list -- the backfill is the
    operator's review, and a typo in it should stop the seed, not seed nothing.
    """
    config = load_families_config()
    rows: list[tuple[str, str, str, str | None]] = []
    for slug, by_attr in (config.get("backfill") or {}).items():
        for attribute, labels in (by_attr or {}).items():
            closed = family_definitions(attribute)
            for label, family in (labels or {}).items():
                if family is not None and family not in closed:
                    raise ValueError(
                        f"backfill {slug}.{attribute}.{label}: {family!r} is not "
                        f"one of {sorted(closed)}"
                    )
                rows.append((str(slug), str(attribute), str(label), family))
    return rows


def family_map(conn: Any) -> dict[tuple[int, str, str], str | None]:
    """
    Every assignment, keyed (asset_id, attribute, label). One query per call.

    Callers that pool many beliefs read this once and pass it down: the
    database is remote (deviation 1), and a query per belief is the per-row
    chatter that deviation warns against.
    """
    return {
        (int(a), str(attr), str(v)): (None if f is None else str(f))
        for a, attr, v, f in conn.execute(
            "SELECT asset_id, attribute, value, family FROM attribute_families"
        ).fetchall()
    }


def write_family_assignments(
    conn: Any,
    *,
    asset_id: int,
    attribute: str,
    assignments: Mapping[str, str | None],
    source: str,
) -> dict[str, list[str]]:
    """
    Upsert one brand's label->family assignments. Returns what happened.

    An SMM write never replaces an operator row; a disagreement is returned
    (and logged by the caller) so it is visible rather than silently lost.
    Families outside the closed list raise: the schema validates the SMM's
    output before it gets here, so reaching this with one is a bug.
    """
    if source not in (SOURCE_OPERATOR, SOURCE_SMM):
        raise ValueError(f"unknown source {source!r}")
    closed = family_definitions(attribute)
    outcome: dict[str, list[str]] = {"written": [], "kept_operator": [], "unchanged": []}
    existing = {
        str(v): (f, s)
        for v, f, s in conn.execute(
            "SELECT value, family, source FROM attribute_families "
            "WHERE asset_id = %s AND attribute = %s",
            (asset_id, attribute),
        ).fetchall()
    }
    for label, family in assignments.items():
        if family is not None and family not in closed:
            raise ValueError(f"{attribute}.{label}: {family!r} is not one of {sorted(closed)}")
        prior = existing.get(str(label))
        if prior is not None:
            old_family, old_source = prior
            if old_family == family:
                outcome["unchanged"].append(str(label))
                continue
            if source == SOURCE_SMM and old_source == SOURCE_OPERATOR:
                outcome["kept_operator"].append(str(label))
                continue
        conn.execute(
            "INSERT INTO attribute_families (asset_id, attribute, value, family, source) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (asset_id, attribute, value) DO UPDATE "
            "SET family = EXCLUDED.family, source = EXCLUDED.source, set_at = now()",
            (asset_id, attribute, str(label), family, source),
        )
        outcome["written"].append(str(label))
    return outcome


def unmapped_labels(conn: Any) -> list[tuple[int, str, str]]:
    """
    (asset_id, attribute, label) beliefs with no `attribute_families` row.

    A NULL-family row is a decision ("no family") and is not unmapped. These
    pool exact-label only; the health check raises one finding per label so
    the map does not rot silently as the SMM coins new ones.
    """
    from learning.posteriors import asset_belief_keys_for

    mapped = set(family_map(conn))
    return [key for key in asset_belief_keys_for(conn, FAMILY_ATTRIBUTES) if key not in mapped]


#: A member's own interval only counts toward incoherence with at least this
#: many own observations; below it every interval is wide and "disjoint" would
#: be noise. Not a governance number -- it gates a REPORT, never a decision.
COHERENCE_MIN_N = 10
COHERENCE_LEVEL = 0.9


def family_coherence(conn: Any) -> list[dict[str, Any]]:
    """
    Do the labels in each family actually perform alike? Report-only.

    The family claim is `[M]`; this is the measurement that tests it. For every
    (attribute, family), each member (brand, label) gets its OWN-only
    Beta(1 + s, 1 + f) mean and 90% interval. A family is `incoherent` when two
    members with own n >= COHERENCE_MIN_N have DISJOINT intervals -- one label
    is credibly better than its sibling, so pooling them blurs a real
    difference. Operator 2026-11-25: report-only for the first month
    (until ~2026-12-25); whether an incoherent family stops pooling is the
    operator's later decision, made on this data.
    """
    from learning.posteriors import credible_interval, family_member_own_counts

    rows = family_member_own_counts(conn)
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for attribute, family, asset_id, value, s, f, n in rows:
        a, b = 1.0 + float(s), 1.0 + float(f)
        low, high = credible_interval(a, b, level=COHERENCE_LEVEL)
        grouped.setdefault((str(attribute), str(family)), []).append({
            "asset_id": int(asset_id), "label": str(value), "n": int(n),
            "own_mean": a / (a + b), "ci": (low, high),
        })
    report: list[dict[str, Any]] = []
    for (attribute, family), members in grouped.items():
        measured = [m for m in members if m["n"] >= COHERENCE_MIN_N]
        disjoint = [
            (x["label"], x["asset_id"], y["label"], y["asset_id"])
            for i, x in enumerate(measured) for y in measured[i + 1:]
            if x["ci"][1] < y["ci"][0] or y["ci"][1] < x["ci"][0]
        ]
        report.append({
            "attribute": attribute, "family": family,
            "members": len(members), "measured_members": len(measured),
            "incoherent": bool(disjoint), "disjoint_pairs": disjoint,
        })
    return report
