"""
Fill the hook cache for a treated asset. Renders only what is missing.

    .venv\\Scripts\\python.exe -m ops.render_hooks clickbid [--dry-run]

WHY THIS IS A COMMAND AND NOT A STEP IN THE GENERATION TICK. A hook archetype
costs one vendor render, ever, and is then correct in front of every approved
window forever -- see `generation.treatment.hook_clip`. Putting that render
inside the per-item lane would make a tick of twelve posts able to spend twelve
renders on four ideas, and would put a network call with a credit cost inside
the loop that has to survive one item failing. So the lane REFUSES on a cache
miss and names this command, and spending happens where a human ran something.

IDEMPOTENT. An archetype whose clip is already cached is skipped without a
call, so re-running this after adding a fifth archetype costs one render, not
five.

ADOPTION, not just rendering: `--from <dir>` copies already-approved clips into
the cache instead of paying to recreate them. That is how the four clips the
operator approved on 2026-09-24 became the production cache -- re-rendering
them would have bought four different takes of four approved ideas, and the
posts already scheduled would no longer match the ones that were reviewed.
"""

from __future__ import annotations

import argparse
import pathlib
import shutil
import sys
import time
import urllib.request

from generation import treatment
from generation.briefs import build_generation_brief

#: What the hook is rendered as. `duration=5` and then trimmed to 3.0s by the
#: stitch: the vendor's shortest setting overshoots the operator's "only 2-3
#: seconds long", and trimming what arrived is cheaper and more predictable
#: than asking for a length the model treats as a suggestion.
JOB_TYPE = "kling3_0_turbo"
ASPECT = "9:16"
DURATION = 5
POLL_SECONDS = 12
POLL_ATTEMPTS = 50


def adopt(asset_slug: str, source: pathlib.Path, *, dry_run: bool = False) -> int:
    """Copy `<key>.mp4` from a directory into the cache. Returns how many."""
    catalogue = treatment.catalogue_for(asset_slug)
    if catalogue is None:
        raise SystemExit(f"no treatment catalogue is registered for {asset_slug!r}")

    taken = 0
    for hook in catalogue.hooks:
        dest = treatment.HOOK_CACHE_DIR / asset_slug / f"{hook.key}.mp4"
        if dest.is_file() and dest.stat().st_size > 0:
            print(f"  {hook.key}: already cached")
            continue
        found = source / f"{hook.key}.mp4"
        if not found.is_file():
            print(f"  {hook.key}: NOT FOUND at {found}")
            continue
        print(f"  {hook.key}: {found} -> {dest}")
        if not dry_run:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(found, dest)
        taken += 1
    return taken


def render_missing(asset_slug: str, *, dry_run: bool = False) -> int:
    """Render every archetype with no cached clip. Returns how many."""
    catalogue = treatment.catalogue_for(asset_slug)
    if catalogue is None:
        raise SystemExit(f"no treatment catalogue is registered for {asset_slug!r}")

    missing = [
        hook
        for hook in catalogue.hooks
        if not (treatment.HOOK_CACHE_DIR / asset_slug / f"{hook.key}.mp4").is_file()
    ]
    if not missing:
        print("nothing to render -- every archetype is cached")
        return 0

    print(f"{len(missing)} archetype(s) to render: {[h.key for h in missing]}")
    if dry_run:
        return 0

    from generation.higgsfield_cli import HiggsfieldCLI

    cli = HiggsfieldCLI()
    done = 0
    for hook in missing:
        print(f"  rendering '{hook.key}' ...")
        treatment.hook_clip(
            asset_slug, hook, render=lambda h, path: _render_one(cli, h, path)
        )
        done += 1
    return done


def _render_one(cli, hook, path: pathlib.Path) -> pathlib.Path:
    # Through the builder, never a dict literal (REQ-025): it is the one place
    # the text-render deny-list is checked, and a hook prompt is a free-form
    # scene like any other. Same dict shape as before, so the cache is unaffected.
    response = cli.submit(
        build_generation_brief(
            JOB_TYPE, hook.prompt, aspect_ratio=ASPECT, duration=DURATION
        )
    )
    job_id = response["job_ids"][0]
    for _ in range(POLL_ATTEMPTS):
        record = cli.poll(job_id)
        status = str(record.get("status", "?")).lower()
        if status == "completed":
            urllib.request.urlretrieve(record["result_url"], path)
            print(f"    done -> {path}")
            return path
        if status in ("failed", "error"):
            raise RuntimeError(f"hook {hook.key!r} failed: {record}")
        time.sleep(POLL_SECONDS)
    raise RuntimeError(f"hook {hook.key!r} never completed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("asset_slug")
    parser.add_argument(
        "--from",
        dest="source",
        type=pathlib.Path,
        help="adopt approved clips named <key>.mp4 from this directory first",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if args.source is not None:
        print(f"adopting from {args.source}")
        adopt(args.asset_slug, args.source, dry_run=args.dry_run)

    render_missing(args.asset_slug, dry_run=args.dry_run)

    cached = sorted(
        (treatment.HOOK_CACHE_DIR / args.asset_slug).glob("*.mp4")
    )
    print(f"\ncache now holds {len(cached)}: {[p.stem for p in cached]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
