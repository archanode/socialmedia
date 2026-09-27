"""
Seed or re-seed one asset and its channels with their Zernio account ids.

    python ops/seed_channels.py --asset-slug acme --asset-name "Acme" \\
        --channel instagram:@acme_ig:zn_acct_123 \\
        --channel tiktok:@acme_tt:zn_acct_456

Why this exists, and why it is not a test fixture
-------------------------------------------------
`tests/conftest.py`'s `clean_b5_tables` TRUNCATEs `assets`, `channels`,
`accounts` and `publications` -- and it runs against the SAME Supabase project
the live system uses (G-02-1). So a full pytest run erases the operator's
production channel configuration, and this script is how it comes back.

That is a workaround for a defect, not a feature. The real fix is a separate
Supabase project for the suite; see G-02-1's `missing` list in `02-UAT.md`. When
that lands, this script keeps its narrower job -- first-time setup and adding a
channel -- and stops being disaster recovery.

What is a secret here and what is not
--------------------------------------
Nothing this script takes is a secret, which is why the values are allowed on
argv at all. Under the bridge model (RESEARCH Pattern 3) `credential_ref` holds
the Zernio `accountId`, a REFERENCE; the one real secret is the shared
`zernio_api_key`, which lives in the machine-scoped store and is fetched at call
time by the client. If you ever find yourself passing a token here, something
upstream is wrong -- `accounts.credential_ref` is read by anything holding the
service-role key.

Idempotence, and the one thing it refuses to do quietly
--------------------------------------------------------
Re-running with the same arguments is a no-op that reports what already exists.
Re-running with a DIFFERENT accountId for a channel that already has one is
REFUSED unless `--update` is passed, for the same reason `ops/record_probe.py`
refuses a silent duplicate: an accountId that changes underneath a publishing
channel is how a post lands on somebody else's account, and it should take a
deliberate keystroke rather than a re-run of a command you half remember.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

# Running this as a SCRIPT puts `ops/` on sys.path rather than the repo root,
# so `from db.client import ...` would fail. Both invocations are supported for
# the same reason ops/store_secret.py supports both.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from db.client import get_conn, log_event  # noqa: E402

#: Platforms the publish path knows. A typo here becomes a channel that can
#: never get an adapter (`ZernioPublisher` refuses an unknown platform), so it
#: is caught at seed time instead of at the first publish attempt.
PLATFORMS = ("instagram", "facebook", "tiktok")


def parse_channel(spec: str) -> tuple[str, str, str]:
    """`platform:handle:accountId` -> the triple, validated."""
    parts = spec.split(":")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(
            f"--channel wants platform:handle:accountId, got {spec!r}"
        )
    platform, handle, account_id = (p.strip() for p in parts)
    if platform.lower() not in PLATFORMS:
        raise argparse.ArgumentTypeError(
            f"unknown platform {platform!r}; expected one of {', '.join(PLATFORMS)}"
        )
    if not handle or not account_id:
        raise argparse.ArgumentTypeError(
            f"both handle and accountId must be non-empty in {spec!r}"
        )
    return platform.lower(), handle, account_id


def seed(
    conn, *, slug: str, name: str, channels, update: bool, status: str = "active"
) -> int:
    """
    Create or update one asset and its channels.

    RETURNS THE NUMBER OF REFUSALS, not the asset id -- the caller is `main`,
    which uses it as the exit code. (An earlier version of this docstring said
    "the asset id", which was wrong and would have made a caller that trusted
    it look up whichever asset happened to share that number.)

    `status` DEFAULTS TO ACTIVE because that is what this script was written
    for -- restoring a live configuration the test suite truncated. It is a
    parameter since 2026-09-27, when three assets were registered before they
    had anything to post.

    DRAFT IS NOT A LESSER ACTIVE, it is the only safe state for an asset with
    no record yet. All five pipelines select `WHERE status = 'active'`, and
    `compliance.load_asset_record` REFUSES to default -- "compliance rules
    cannot be defaulted" -- so an active asset with no `config/assets/<slug>.yaml`
    is one that fails at the first gate of the first tick, on every tick. Draft
    keeps it out of the schedule until somebody has written down what it is.

    The status of an EXISTING asset is left alone. Re-running this to add a
    channel must never quietly promote a draft into the live rotation, or
    demote a live one.
    """
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) "
        "ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        (slug, name, status),
    ).fetchone()[0]
    actual = conn.execute(
        "SELECT status FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()[0]
    print(f"asset {slug!r} -> id {asset_id} (status {actual})")

    refused = 0
    for platform, handle, account_id in channels:
        row = conn.execute(
            "SELECT id FROM channels WHERE asset_id = %s AND platform = %s "
            "AND handle = %s",
            (asset_id, platform, handle),
        ).fetchone()
        if row:
            channel_id = row[0]
        else:
            channel_id = conn.execute(
                "INSERT INTO channels (asset_id, platform, handle, status) "
                "VALUES (%s, %s, %s, 'active') RETURNING id",
                (asset_id, platform, handle),
            ).fetchone()[0]

        existing = conn.execute(
            "SELECT id, credential_ref FROM accounts WHERE channel_id = %s "
            "AND status = 'active' ORDER BY id LIMIT 1",
            (channel_id,),
        ).fetchone()

        if existing is None:
            conn.execute(
                "INSERT INTO accounts (channel_id, credential_ref, status) "
                "VALUES (%s, %s, 'active')",
                (channel_id, account_id),
            )
            log_event(
                conn,
                "channel.seeded",
                channel_id=channel_id,
                platform=platform,
                handle=handle,
                credential_ref=account_id,
            )
            print(f"  {platform:<10} {handle:<20} -> channel {channel_id}, accountId set")
        elif existing[1] == account_id:
            print(f"  {platform:<10} {handle:<20} -> channel {channel_id}, unchanged")
        elif update:
            conn.execute(
                "UPDATE accounts SET credential_ref = %s WHERE id = %s",
                (account_id, existing[0]),
            )
            log_event(
                conn,
                "channel.credential_ref_updated",
                channel_id=channel_id,
                platform=platform,
                handle=handle,
                previous=existing[1],
                credential_ref=account_id,
            )
            print(
                f"  {platform:<10} {handle:<20} -> channel {channel_id}, "
                f"accountId CHANGED {existing[1]} -> {account_id}"
            )
        else:
            refused += 1
            print(
                f"  {platform:<10} {handle:<20} -> REFUSED. channel {channel_id} "
                f"already points at accountId {existing[1]!r}, not {account_id!r}.\n"
                f"      An accountId changing underneath a publishing channel is "
                f"how a post lands on somebody else's account.\n"
                f"      Pass --update if you mean it.",
                file=sys.stderr,
            )
    return refused


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="ops.seed_channels",
        description=(
            "Seed one asset and its channels with Zernio account ids. "
            "Re-runnable; refuses to change an existing accountId without "
            "--update."
        ),
    )
    ap.add_argument("--asset-slug", required=True)
    ap.add_argument("--asset-name", required=True)
    ap.add_argument(
        "--status",
        choices=("active", "draft"),
        default="active",
        help=(
            "status for a NEW asset; an existing one keeps the status it has. "
            "Use draft for an asset that has no config/assets/<slug>.yaml yet "
            "-- every pipeline selects on active, and the compliance reader "
            "refuses to default, so an active asset with no record fails at "
            "the first gate of every tick."
        ),
    )
    ap.add_argument(
        "--channel",
        action="append",
        dest="channels",
        default=[],
        type=parse_channel,
        metavar="platform:handle:accountId",
        help=(
            "repeatable; the accountId is a reference, never a secret. "
            "Optional since 2026-09-27: an asset can be registered before its "
            "accounts exist, which is the normal order when the channels are "
            "still being connected in Zernio. Omit it with --status draft and "
            "re-run with --channel later."
        ),
    )
    ap.add_argument(
        "--update",
        action="store_true",
        help="allow changing an accountId a channel already has",
    )
    args = ap.parse_args(argv)

    with get_conn() as conn:
        refused = seed(
            conn,
            slug=args.asset_slug,
            name=args.asset_name,
            channels=args.channels,
            update=args.update,
            status=args.status,
        )
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
