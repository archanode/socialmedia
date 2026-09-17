"""
Set a channel's autonomy level by hand, with the governance bar stated out loud.

    python -m ops.set_autonomy --asset-slug clickbid --level unattended \\
        --reason "operator wants ClickBid posting without approval" --i-accept-the-bar

WHY THIS IS A SCRIPT AND NOT A ONE-LINER
-----------------------------------------
`unattended` is the only string on this system that lets a post reach a public
page with no human in the loop. `ops/graduation.py` already refuses to make
raising a channel a one-click action -- its own comment says "the operator's own
force-gate has no symmetric force-promote precisely because raising a channel
must never be a one-click action" -- so this does not become one either. It
makes the action explicit, reviewable, logged, and forces the person running it
to see what they are overruling.

WHAT IT DOES NOT DO: decide. `evaluate_promotion` reads REQ-028's bar -- the
quality-gate pass rate and the human-approval rate across the trailing
`autonomy_graduation.min_cycles` cycles. When a channel has not earned the bar,
this still sets the level IF `--i-accept-the-bar` is passed, and records an
override event saying so. That is deliberate: the operator owns the risk, and a
tool that silently refused their instruction would just be run as raw SQL
instead, losing the audit record. What it will not do is let the override be
implicit.

WHAT UNATTENDED ACTUALLY CHANGES, measured rather than assumed (2026-09-17):

  * `ops.submit.submit_variant` takes the AUTONOMY BRANCH only when EVERY
    publishable target is unattended -- `all`, not `any`. One gated channel in
    the set and a human still owns the whole item.
  * `publish.approve_and_publish_unattended` opens the approvals row SILENTLY
    and finalises it with `decided_via='auto'`, which is the audit record that
    no human saw it. The outbox, REQ-001's same-transaction markers and the
    publications UNIQUE key are byte-identical to the gated path.
  * `_notify_auto_published` then writes a `publish.auto_published` event and
    sends a Telegram message naming every channel that got a `platform_post_id`
    and every channel that did not. The message is best-effort on top of the
    event: the post already happened and no notifier outage can undo it.

So unattended is "do not ask me, but tell me" -- not "do this silently".
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from db.client import get_conn, log_event  # noqa: E402
from ops.graduation import (  # noqa: E402
    DEMOTED_BY_OPERATOR,
    GATED,
    UNATTENDED,
    autonomy_level_for,
    demote,
    evaluate_promotion,
    promote,
)

LEVELS = (UNATTENDED, GATED)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--asset-slug", required=True)
    ap.add_argument("--level", required=True, choices=LEVELS)
    ap.add_argument(
        "--platform",
        action="append",
        dest="platforms",
        help="limit to these platforms; default is every channel on the asset",
    )
    ap.add_argument("--reason", required=True, help="recorded in the event log")
    ap.add_argument(
        "--i-accept-the-bar",
        action="store_true",
        help=(
            "required to raise a channel that has NOT earned REQ-028's "
            "promotion bar. Ignored when lowering to gated -- the safe "
            "direction never needs a ceremony."
        ),
    )
    args = ap.parse_args(argv)

    if not args.reason.strip():
        ap.error("--reason cannot be empty")

    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, status FROM assets WHERE slug = %s", (args.asset_slug,)
        ).fetchone()
        if row is None:
            print(f"no asset with slug {args.asset_slug!r}")
            return 1
        asset_id, asset_status = row

        channels = conn.execute(
            "SELECT id, platform, handle FROM channels WHERE asset_id = %s "
            "ORDER BY id",
            (asset_id,),
        ).fetchall()
        if args.platforms:
            wanted = {p.strip().lower() for p in args.platforms}
            channels = [c for c in channels if c[1] in wanted]
        if not channels:
            print("no channels matched")
            return 1

        print(f"asset {args.asset_slug!r} (id={asset_id}, status={asset_status})")

        unearned = []
        for channel_id, platform, handle in channels:
            current = autonomy_level_for(conn, channel_id)
            earned = evaluate_promotion(conn, channel_id)
            print(
                f"  channel {channel_id:<3} {platform:<10} {handle:<16} "
                f"now={current:<11} earned_the_bar={earned}"
            )
            if args.level == UNATTENDED and not earned:
                unearned.append(channel_id)

        if unearned and not args.i_accept_the_bar:
            print()
            print("REFUSED. These channels have NOT earned REQ-028's promotion bar:")
            print(f"  {unearned}")
            print()
            print("The bar is a measured quality-gate pass rate AND a measured")
            print("human-approval rate across the trailing min_cycles cycles. A")
            print("channel that has published nothing has no cycles to measure, so")
            print("this is 'no evidence', not 'bad evidence'.")
            print()
            print("Re-run with --i-accept-the-bar to override. The override is")
            print("recorded in the event log with your reason.")
            return 2

        for channel_id, platform, _handle in channels:
            if args.level == UNATTENDED:
                promote(conn, channel_id)
            else:
                # `demote` is unconditional by design -- the safe direction
                # never consults the bar and never needs a ceremony.
                demote(
                    conn,
                    channel_id,
                    reason=f"{DEMOTED_BY_OPERATOR}: {args.reason.strip()}",
                )

        log_event(
            conn,
            "graduation.operator_set_autonomy",
            asset_id=asset_id,
            asset_slug=args.asset_slug,
            level=args.level,
            channel_ids=[c[0] for c in channels],
            bar_overridden=sorted(unearned),
            reason=args.reason.strip(),
        )
        conn.commit()

        print()
        for channel_id, platform, handle in channels:
            print(
                f"  channel {channel_id} {platform} {handle} -> "
                f"{autonomy_level_for(conn, channel_id)}"
            )
        if args.level == UNATTENDED:
            print()
            print("Posts on these channels now publish WITHOUT asking, and send a")
            print("Telegram message naming what posted and what failed.")
            print("To reverse: re-run with --level gated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
