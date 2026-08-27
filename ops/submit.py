"""
D-38: the CLI submit command. The REAL entry point, not a test shim.

    python ops/submit.py --asset my-brand --file C:\\clips\\hero.mp4 \\
        --kind video --caption "..." --channels @my_brand_ig

Why a CLI, and why the crash tests drive THIS
---------------------------------------------
D-38 picked a scriptable entry point specifically so the crash-injection tests
behind ROADMAP success criterion 2 exercise the real path rather than a rehearsal
of it. `run_submit(...)` below takes its connection, notifier, adapters and
upload step as parameters; `main()` supplies the production ones. A test supplies
fakes. Nothing else differs -- there is no test-only branch anywhere in the flow,
because a branch is exactly where the tested path and the real path start to
disagree.

Phase 3's generator later feeds this same function instead of a human (D-36), so
a hand-written post and a generated one travel identically. That is what makes
Phase 2 a rehearsal for the real thing rather than a demo of one case.

What `main()` deliberately will NOT do yet
------------------------------------------
Publish. The production adapter (`connectors/zernio_client.ZernioPublisher`) does
not exist until plan 02-04 and the production upload step (`publish/upload.py`)
until plan 02-08, which is also where both are wired in as the defaults here.
Until then `main()` constructs the real connection and the real Telegram
notifier -- proving that half of the wiring -- and then exits with a typed
message naming 02-08, rather than publishing through something half-connected.
A CLI that half-works is worse than one that refuses: the operator finds out at
the platform, not at the prompt.
"""

from __future__ import annotations

import argparse
import dataclasses
import pathlib
import sys
from typing import Any, Callable, Sequence

# Running this as a SCRIPT (`python ops/submit.py`) puts `ops/` on sys.path
# rather than the repo root, so `from publish.orchestrator import ...` would fail
# with ModuleNotFoundError. Running it as a MODULE works without this. Both are
# supported deliberately, for the reason `ops/store_secret.py:36-45` gives: the
# script form is what an operator types, and a tool that only works when invoked
# the less obvious way is a tool that gets abandoned at the first error message.
_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from db.client import get_conn  # noqa: E402  (imports follow the sys.path bootstrap)

# `notify`, never `notify.telegram`: an AST tripwire
# (`tests/test_paging.py::test_no_module_outside_the_notify_package_imports_the_
# telegram_transport`) asserts that nothing outside `notify/` depends on the
# transport, because the moment something does, swapping the adapter stops being
# "a transport change and nothing else" (D-10). `build_notifier()` is the
# composition root's factory and it FAILS CLOSED -- and its null fallback raises
# on `request_approval` rather than returning a fabricated yes, which is exactly
# the behaviour a publish path needs.
from notify import build_notifier  # noqa: E402
from publish.guard import DISCLOSURE_FIELDS  # noqa: E402
from publish.orchestrator import (  # noqa: E402
    ApprovalOutcome,
    ChannelResult,
    ChannelTarget,
    approve_and_begin,
    publish_item,
)

__all__ = [
    "ProductionWiringIncomplete",
    "SubmitResult",
    "UnknownChannel",
    "UnsupportedPlatform",
    "build_post_info",
    "cmd_submit",
    "main",
    "run_submit",
]

CONTENT_KINDS = ("image", "video")

#: Platforms whose payload CANNOT be built by the minimal helper below, mapped
#: to the invariant that makes a minimal payload wrong. Not a to-do list: these
#: are refusals, and `connectors/payload_builders.py` is where a compliant
#: payload for them comes from.
BUILDER_REQUIRED_PLATFORMS = {
    "tiktok": "REQ-032/D-32 -- privacy_level must be present and is never defaulted",
    "facebook": "REQ-029 -- a post with no mediaItems is text-only or link-only",
}


class UnsupportedPlatform(ValueError):
    """No AI-disclosure field is known for this platform, so nothing may be built."""


class UnknownChannel(LookupError):
    """A requested channel handle does not exist on this asset."""


class ProductionWiringIncomplete(RuntimeError):
    """The production adapter/upload defaults are not connected yet (plan 02-08)."""


@dataclasses.dataclass(frozen=True)
class SubmitResult:
    content_item_id: int
    content_uuid: str
    approval: ApprovalOutcome
    results: list[ChannelResult]

    @property
    def published(self) -> list[ChannelResult]:
        return [r for r in self.results if r.status == "published"]

    @property
    def ok(self) -> bool:
        return bool(self.results) and all(r.status == "published" for r in self.results)


def build_post_info(platform: str, caption: str) -> dict:
    """
    The minimal per-platform payload. REQ-002's flag is set and cannot be unset.

    There is deliberately no `**overrides` parameter and no way to pass the
    disclosure field in. `fake_tiktok.build_post_info` took overrides and had to
    grow a guard refusing `is_aigc=False`; not offering the door at all is the
    stronger version of the same rule. REQ-002's prohibition is absolute -- no
    code path, config value or override may publish with the flag unset, not even
    as a fallback.

    An unknown platform raises rather than building a payload without the flag.
    `DISCLOSURE_FIELDS` is imported from `publish/guard.py` rather than restated
    here so the builder cannot name a different field than the guard checks --
    a drift between the two would be a payload that passes the guard and
    discloses nothing, or one that discloses and is refused.

    TEMPORARY HOME. `connectors/payload_builders.py` (plan 02-03) owns the
    grounded, full-vocabulary version of this -- privacy level pinned to
    SELF_ONLY until D-32's probe, the REQ-029 link-post rejection, and the
    TikTok field set. This is the honest subset needed to publish one Instagram
    item, not a design. Plan 02-08 wires the real builders in here.

    TikTok and Facebook are refused OUTRIGHT rather than given a minimal
    payload, and that is a correctness rule, not tidiness. A minimal TikTok
    payload carries no `privacy_level`, so REQ-032's SELF_ONLY cap would be
    decided by the platform; a minimal Facebook payload carries no `mediaItems`,
    which is the text-or-link post REQ-029 forbids. For those two, "minimal" and
    "compliant" are mutually exclusive, so the only honest minimum is to refuse
    and name the module that can build one.
    """
    platform_key = str(platform).strip().lower()
    if platform_key in BUILDER_REQUIRED_PLATFORMS:
        raise UnsupportedPlatform(
            f"{platform_key!r} payloads cannot be built here: a minimal payload "
            f"for this platform would omit a field an invariant depends on "
            f"({BUILDER_REQUIRED_PLATFORMS[platform_key]}). Use "
            f"connectors.payload_builders, which refuses to build a "
            f"non-compliant payload at all."
        )
    field = DISCLOSURE_FIELDS.get(platform_key)
    if field is None:
        raise UnsupportedPlatform(
            f"no AI-disclosure field is known for platform {platform!r}; "
            f"REQ-002 forbids building a payload that cannot disclose. "
            f"Known platforms: {sorted(DISCLOSURE_FIELDS)}"
        )
    return {
        field: True,
        # UNCONFIRMED field name: Zernio's docs fetched 2026-08-27 list
        # `contentType`, `shareToFeed`, `isAiGenerated`, `firstComment` and
        # `mediaItems` for Instagram but do not name the caption field. Plan
        # 02-03 grounds the full payload against a live call. Nothing branches on
        # this key today.
        "caption": caption,
    }


def _resolve_asset(conn: Any, slug: str) -> int:
    row = conn.execute("SELECT id FROM assets WHERE slug = %s", (slug,)).fetchone()
    if row is None:
        raise LookupError(f"no asset with slug {slug!r}")
    return row[0]


def _resolve_channels(
    conn: Any, asset_id: int, handles: Sequence[str]
) -> list[tuple[int, str, str | None]]:
    """
    (channel_id, platform, credential_ref) for each requested handle, in order.

    `credential_ref` carries the bridge account id under the Zernio model:
    there is ONE shared API key covering every connected account, and each
    account is identified by a Zernio-assigned `accountId` which is not a secret
    at all (RESEARCH Pattern 3). The column's contract is "a REFERENCE to a
    credential, never the credential", and an account id honours it.

    One query rather than one per handle -- Supabase is across the network, and
    per-row chatter is the cost model this project was told to design around.
    """
    rows = conn.execute(
        "SELECT DISTINCT ON (c.id) c.id, c.platform, c.handle, acc.credential_ref "
        "FROM channels c "
        "LEFT JOIN accounts acc ON acc.channel_id = c.id AND acc.status = 'active' "
        "WHERE c.asset_id = %s AND c.handle = ANY(%s) "
        "ORDER BY c.id, acc.id",
        (asset_id, list(handles)),
    ).fetchall()

    by_handle = {row[2]: (row[0], row[1], row[3]) for row in rows}
    missing = [h for h in handles if h not in by_handle]
    if missing:
        raise UnknownChannel(
            f"asset {asset_id} has no channel(s) with handle(s) {missing!r}"
        )
    return [by_handle[h] for h in handles]


def run_submit(
    conn: Any,
    *,
    asset_slug: str,
    file_path: str,
    kind: str,
    caption: str,
    channel_handles: Sequence[str],
    notifier: Any,
    adapter_for: Callable[[ChannelTarget, str | None], Any],
    upload: Callable[[str, str | None], str],
    crash_at: str | None = None,
    max_polls: int = 10,
) -> SubmitResult:
    """
    Write the item, ask the operator, publish. The whole path, in one call.

    Everything external is a parameter: the connection, the notifier, the
    per-channel adapter factory and the upload step. That is what lets the
    crash-injection tests drive this exact function with fakes while `main()`
    drives it with the real things -- same code, different edges.

    `adapter_for(target, credential_ref)` returns ONE adapter instance per
    channel, closing over that channel's bridge account id (RESEARCH Pattern 2).
    """
    if kind not in CONTENT_KINDS:
        raise ValueError(f"unknown kind {kind!r}; expected one of {CONTENT_KINDS}")
    if not channel_handles:
        raise ValueError("at least one channel handle is required")

    asset_id = _resolve_asset(conn, asset_slug)

    # `uuid` defaults server-side via gen_random_uuid(), so the stable external
    # identifier REQ-001 builds on exists from the instant the row does -- it is
    # never supplied by the caller and never generated in Python.
    content_item_id, content_uuid = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, %s, %s) RETURNING id, uuid::text",
        (asset_id, kind, "draft"),
    ).fetchone()

    # The hand-written post's bytes and copy land where a generated one will:
    # `content_variants` is the schema's home for asset_path + caption_text, and
    # Phase 3 selects a variant here instead of a human writing one.
    conn.execute(
        "INSERT INTO content_variants "
        "(content_item_id, label, asset_path, caption_text, is_selected) "
        "VALUES (%s, %s, %s, %s, true)",
        (content_item_id, "hand-written", file_path, caption),
    )

    resolved = _resolve_channels(conn, asset_id, channel_handles)
    targets = [
        ChannelTarget(
            channel_id=channel_id,
            platform=platform,
            post_info=build_post_info(platform, caption),
        )
        for channel_id, platform, _ in resolved
    ]

    # D-39: the operator's reply is what opens the transaction that writes the
    # approval decision and every per-channel intent marker together.
    approval = approve_and_begin(
        conn, content_item_id, targets, notifier, max_polls=max_polls
    )

    conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        ("approved", content_item_id),
    )

    adapters = {
        target.channel_id: adapter_for(target, credential_ref)
        for target, (_, _, credential_ref) in zip(targets, resolved)
    }

    results = publish_item(
        conn, content_item_id, targets, adapters, upload, crash_at=crash_at
    )
    return SubmitResult(
        content_item_id=content_item_id,
        content_uuid=content_uuid,
        approval=approval,
        results=results,
    )


# ---------------------------------------------------------------------------
# Production wiring -- completed by plan 02-08
# ---------------------------------------------------------------------------


def production_defaults() -> tuple[
    Callable[[ChannelTarget, str | None], Any], Callable[[str, str | None], str]
]:
    """
    The real `(adapter_for, upload)` pair. Raises until plan 02-08 wires them.

    Raising is the point. The alternative -- a default that publishes through
    something half-connected, or silently through a fake -- is how a "successful"
    submit becomes a post that never existed, or worse, one that did and was
    never recorded. REQ-001's whole argument is that the record and the world
    agree; a placeholder default would break that before the first real post.
    """
    raise ProductionWiringIncomplete(
        "the production publish wiring is not connected yet. "
        "connectors/zernio_client.ZernioPublisher lands in plan 02-04 and "
        "publish/upload.py in plan 02-08; plan 02-08 wires BOTH in as this "
        "command's defaults. Until then `run_submit(...)` runs only with "
        "explicitly supplied adapters and upload step (which is how the "
        "crash-injection tests drive it)."
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def cmd_submit(args: argparse.Namespace) -> int:
    handles = [h.strip() for h in args.channels.split(",") if h.strip()]
    if not handles:
        print("submit: --channels must name at least one channel handle", file=sys.stderr)
        return 1

    source = pathlib.Path(args.file)
    if not source.is_file():
        print(f"submit: no such file: {source}", file=sys.stderr)
        return 1

    # The real connection (through the D-05 chokepoint) and the real notifier
    # (through the composition root's fail-closed factory), constructed NOW --
    # this half of the wiring is done and stays exercised rather than being
    # written blind in a later plan.
    with get_conn() as conn:
        notifier = build_notifier()
        try:
            adapter_for, upload = production_defaults()
        except ProductionWiringIncomplete as exc:
            print(f"submit: {exc}", file=sys.stderr)
            return 2

        result = run_submit(
            conn,
            asset_slug=args.asset,
            file_path=str(source),
            kind=args.kind,
            caption=args.caption,
            channel_handles=handles,
            notifier=notifier,
            adapter_for=adapter_for,
            upload=upload,
        )

    for channel in result.results:
        print(
            "  channel %s: %s%s"
            % (
                channel.channel_id,
                channel.status,
                f" ({channel.platform_post_id})" if channel.platform_post_id else "",
            )
        )
    print("content_item_id=%s uuid=%s" % (result.content_item_id, result.content_uuid))
    return 0 if result.ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ops.submit",
        description="Submit one hand-written item to the publish path (D-38).",
    )
    parser.add_argument("--asset", required=True, help="asset slug")
    parser.add_argument("--file", required=True, help="local path to the asset file")
    parser.add_argument("--kind", required=True, choices=list(CONTENT_KINDS))
    parser.add_argument("--caption", required=True, help="caption text")
    parser.add_argument(
        "--channels", required=True, help="comma-separated channel handles"
    )
    args = parser.parse_args(argv)
    return cmd_submit(args)


if __name__ == "__main__":
    sys.exit(main())
