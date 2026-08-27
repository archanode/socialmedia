"""
Record an OBSERVED capability probe. Operator-only, evidence required.

    python ops/record_probe.py --list
    python ops/record_probe.py --platform tiktok --capability public_visibility \\
        --evidence "post 7412... opened in a logged-out Firefox private window
                    on 2026-09-02, video played, no login wall"
    python ops/record_probe.py --platform facebook --capability ai_disclosure \\
        --media-type photo --evidence "..."
    python ops/record_probe.py --revoke --platform tiktok --capability public_visibility

What this command is for
------------------------
`capability_probes` holds probe-then-trust flags (D-32, generalized). A row in
it LIFTS a refusal: with no `('tiktok','public_visibility')` row the payload
builder and the publish guard pin TikTok visibility to `SELF_ONLY`; with no
`('facebook','ai_disclosure', …)` row the guard refuses a Facebook publish
outright rather than publishing undisclosed.

So this command is the operator saying "I watched this work." It is not a
config toggle, and `--evidence` is required and must be non-empty for the
reason `db/migrations/004_capability_probes.sql` states at length: an
unevidenced probe row is an `[M]` claim laundered into a fact, which
`CLAUDE.md` names as the most likely way this project fails.

Why there is no `--force` and no evidence default
-------------------------------------------------
Both would exist only to make it easier to record a probe nobody ran. The
awkwardness of having to type what you saw is the feature.

Agents never call this. `db/migrations/004_capability_probes.sql` documents the
constraint and Phase 5 must add the hook-level guard when agents arrive (WR-07).
"""

from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import sys
from typing import Any

# Running this as a SCRIPT (`python ops/record_probe.py`) puts `ops/` on
# sys.path rather than the repo root. Running it as a MODULE works without this.
# Both are supported deliberately, for the reason `ops/store_secret.py:36-45`
# gives: the script form is what an operator is told to type, and a tool that
# only works when invoked the less obvious way gets abandoned at the first error.
_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from db.client import get_conn, log_event  # noqa: E402  (follows the sys.path bootstrap)

__all__ = [
    "CAPABILITIES",
    "delete_probe",
    "list_probes",
    "main",
    "record_probe",
]

#: The capabilities Phase 2 defines. Advisory rather than enforced -- the table
#: takes plain TEXT on purpose (see the migration header) -- but printed by
#: `--list` and used to warn on a typo, because a probe recorded under
#: `public_visibilty` lifts nothing and looks like it did.
CAPABILITIES = {
    "public_visibility": (
        "D-32. A PUBLIC_TO_EVERYONE post was observed publicly visible from a "
        "LOGGED-OUT view. Until this row exists, visibility is pinned SELF_ONLY."
    ),
    "ai_disclosure": (
        "REQ-002. The platform's AI-disclosure flag was observed working ON THE "
        "WIRE for this media type. Until this row exists, the guard refuses that "
        "publish rather than publishing undisclosed."
    ),
}

# The column list is written out literally in every query below rather than
# composed from a shared constant. It is five words and it is the same five
# words each time -- but "safe because of where the value happens to come from"
# is exactly the reasoning that stops being true after someone edits it, and
# `db/outbox.py:243-251` already set the precedent of preferring two literal
# queries over one composed one. The AST tripwire in
# `tests/test_permission_discipline.py` scans for f-strings in SQL; keeping
# none here means the scan never has to decide this one is benign.


def _row_to_dict(row: tuple) -> dict[str, Any]:
    return {
        "platform": row[0],
        "capability": row[1],
        "media_type": row[2],
        "verified_at": row[3],
        "evidence": row[4],
    }


def record_probe(
    conn: Any,
    *,
    platform: str,
    capability: str,
    media_type: str = "any",
    evidence: str,
    verified_at: dt.datetime | None = None,
) -> tuple[dict[str, Any], bool]:
    """
    Insert one probe row. Returns (row, inserted).

    `inserted` is False when a row for this (platform, capability, media_type)
    already exists -- the existing row is returned unchanged rather than
    overwritten. Overwriting would silently replace one operator's observation
    with another's and destroy the earlier evidence; a duplicate is reported so
    the operator can look at what is already recorded and decide. `--revoke`
    then re-record is the deliberate two-step for genuinely superseding a row.

    Empty evidence raises. The column is `NOT NULL` but Postgres would happily
    accept `''`, and an empty string is the same lie as a NULL with better
    manners.
    """
    evidence = (evidence or "").strip()
    if not evidence:
        raise ValueError(
            "--evidence is required and must not be empty. A probe row without "
            "evidence is an [M] claim laundered into a fact -- write down what "
            "you actually observed."
        )
    platform = str(platform).strip().lower()
    capability = str(capability).strip().lower()
    media_type = (str(media_type).strip().lower() or "any")
    if not platform or not capability:
        raise ValueError("--platform and --capability are required and must not be empty")

    existing = conn.execute(
        "SELECT platform, capability, media_type, verified_at, evidence "
        "FROM capability_probes "
        "WHERE platform = %s AND capability = %s AND media_type = %s",
        (platform, capability, media_type),
    ).fetchone()
    if existing is not None:
        return _row_to_dict(existing), False

    row = conn.execute(
        "INSERT INTO capability_probes "
        "(platform, capability, media_type, verified_at, evidence) "
        "VALUES (%s, %s, %s, %s, %s) "
        "RETURNING platform, capability, media_type, verified_at, evidence",
        (
            platform,
            capability,
            media_type,
            verified_at or dt.datetime.now(dt.timezone.utc),
            evidence,
        ),
    ).fetchone()

    # A probe row lifts a refusal, so recording one is a governance event and
    # not bookkeeping. Logged with the evidence included: this is the one place
    # where the payload IS the point.
    log_event(
        conn,
        "capability.probe_recorded",
        platform=platform,
        capability=capability,
        media_type=media_type,
        evidence=evidence,
    )
    return _row_to_dict(row), True


def delete_probe(conn: Any, *, platform: str, capability: str, media_type: str = "any") -> bool:
    """
    Remove a probe row, re-arming the gate it lifted. Returns True if one went.

    Deliberately unguarded: this direction only ever refuses MORE. If an
    observation turns out to have been wrong, the safe response is to take the
    row away immediately, and anything that made that harder would be a
    mechanism for keeping a false permission in force.
    """
    platform = str(platform).strip().lower()
    capability = str(capability).strip().lower()
    media_type = (str(media_type).strip().lower() or "any")
    row = conn.execute(
        "DELETE FROM capability_probes "
        "WHERE platform = %s AND capability = %s AND media_type = %s "
        "RETURNING platform",
        (platform, capability, media_type),
    ).fetchone()
    if row is None:
        return False
    log_event(
        conn,
        "capability.probe_revoked",
        platform=platform,
        capability=capability,
        media_type=media_type,
    )
    return True


def list_probes(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT platform, capability, media_type, verified_at, evidence "
        "FROM capability_probes "
        "ORDER BY platform, capability, media_type"
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _print_probes(probes: list[dict[str, Any]]) -> None:
    if not probes:
        print("No capability probes recorded.")
        print()
        print("Every probe-gated capability is therefore REFUSED:")
        print("  - TikTok visibility is pinned to SELF_ONLY (D-32)")
        print("  - Facebook publishes are refused (REQ-002, Open Question 2)")
        print("  - TikTok photo publishes are refused (REQ-002, Assumption A2)")
        print()
        print("That is the correct default state, not an error.")
        return
    width = max(len(p["platform"]) for p in probes)
    cwidth = max(len(p["capability"]) for p in probes)
    for p in probes:
        print(
            "  %-*s  %-*s  %-6s  %s"
            % (width, p["platform"], cwidth, p["capability"], p["media_type"],
               p["verified_at"])
        )
        print("      evidence: %s" % p["evidence"])
    print()
    print("%d probe(s) recorded." % len(probes))


def cmd_list() -> int:
    with get_conn() as conn:
        _print_probes(list_probes(conn))
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    if args.capability not in CAPABILITIES:
        # A warning, not a refusal: the table is deliberately open-vocabulary so
        # a capability nobody has named yet can still be recorded. But a typo
        # here records a row that lifts nothing, which is the failure worth
        # catching loudly.
        print(
            "WARNING: %r is not one of the capabilities this phase reads (%s).\n"
            "         A row under an unrecognised capability lifts nothing.\n"
            % (args.capability, ", ".join(sorted(CAPABILITIES)))
        )
    try:
        with get_conn() as conn:
            row, inserted = record_probe(
                conn,
                platform=args.platform,
                capability=args.capability,
                media_type=args.media_type,
                evidence=args.evidence,
            )
    except ValueError as exc:
        print("REFUSED: %s" % exc)
        return 1

    if inserted:
        print("Recorded probe: %s / %s / %s" % (row["platform"], row["capability"],
                                                row["media_type"]))
    else:
        print(
            "ALREADY RECORDED -- nothing changed. The existing row is kept so the\n"
            "earlier observation is not overwritten. Use --revoke first if you\n"
            "genuinely mean to supersede it."
        )
        print("  %s / %s / %s  verified_at=%s" % (row["platform"], row["capability"],
                                                  row["media_type"], row["verified_at"]))
        print("  evidence: %s" % row["evidence"])
    print()
    print("Flag state now:")
    with get_conn() as conn:
        _print_probes(list_probes(conn))
    return 0


def cmd_revoke(args: argparse.Namespace) -> int:
    with get_conn() as conn:
        gone = delete_probe(
            conn,
            platform=args.platform,
            capability=args.capability,
            media_type=args.media_type,
        )
    if not gone:
        print("No such probe: %s / %s / %s" % (args.platform, args.capability,
                                               args.media_type))
        return 1
    print("Revoked %s / %s / %s -- the gate it lifted is armed again."
          % (args.platform, args.capability, args.media_type))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "Record an OBSERVED platform capability. Evidence is required: a "
            "probe row lifts a refusal, and an unevidenced row is an [M] claim "
            "laundered into a fact."
        )
    )
    ap.add_argument("--list", action="store_true", help="show recorded probes")
    ap.add_argument("--platform", help="lowercase platform, e.g. tiktok")
    ap.add_argument(
        "--capability",
        help="one of: %s" % ", ".join(sorted(CAPABILITIES)),
    )
    ap.add_argument(
        "--media-type",
        default="any",
        dest="media_type",
        help="'any' (default), 'photo' or 'video'. A photo observation does NOT "
             "lift the gate for video.",
    )
    ap.add_argument("--evidence", help="what you actually observed. Required, non-empty.")
    ap.add_argument(
        "--revoke",
        action="store_true",
        help="remove a probe row, re-arming the gate it lifted",
    )
    args = ap.parse_args(argv)

    if args.list:
        return cmd_list()
    if args.revoke:
        if not (args.platform and args.capability):
            ap.error("--revoke needs --platform and --capability")
        return cmd_revoke(args)
    if args.platform or args.capability or args.evidence:
        missing = [
            name
            for name, value in (
                ("--platform", args.platform),
                ("--capability", args.capability),
                ("--evidence", args.evidence),
            )
            if not (value or "").strip()
        ]
        if missing:
            print("REFUSED: missing required option(s): %s" % ", ".join(missing))
            return 1
        return cmd_record(args)

    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
