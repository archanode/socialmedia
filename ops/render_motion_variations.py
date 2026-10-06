"""
Render ClickBid's motion variations for review, with a contact sheet each.

    .venv\\Scripts\\python.exe -m ops.render_motion_variations            # all
    .venv\\Scripts\\python.exe -m ops.render_motion_variations V03 V07    # some
    ... --no-story                                                      # full cuts only

Writes `<output_dir>/<id>_<slug>.mp4` (and `_story.mp4` for the 9-12s cut),
`sheets/<id>_<slug>.png` (one frame a second), and `manifest.json` with the
ffprobe facts, render time, the stock hooks used with their licence URLs,
and the on-screen text of every cut. No DB, no vendor, no spend: this is the
review tool the operator watches before the lane goes live.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

from generation import clickbid_motion as motion


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--asset", default="clickbid")
    ap.add_argument("--no-story", action="store_true")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    cfg = motion.config(args.asset)
    if not cfg:
        print(f"{args.asset} has no video_motion block", file=sys.stderr)
        return 2
    out_dir = pathlib.Path(args.out) if args.out else motion.repo_data_path(cfg["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    for v in cfg["variations"]:
        if args.ids and v["id"] not in args.ids:
            continue
        entry = {
            "id": v["id"], "slug": v["slug"], "style": v["style"], "hook": v["hook"],
            "hook_style": v.get("hook_style"), "structure": v.get("structure"),
            "description": v["description"], "story_capable": motion.is_story_capable(v),
            "cuts": {},
        }
        cuts = [False] + ([True] if motion.is_story_capable(v) and not args.no_story else [])
        for story in cuts:
            name = f"{v['id']}_{v['slug']}{'_story' if story else ''}"
            video = out_dir / f"{name}.mp4"
            facts = motion.render(v, cfg, video, story=story)
            info = motion.probe(video)
            vs = next(s for s in info["streams"] if s["codec_type"] == "video")
            aus = next((s for s in info["streams"] if s["codec_type"] == "audio"), {})
            sheet = motion.contact_sheet(video, out_dir / "sheets" / f"{name}.png")
            entry["cuts"]["story" if story else "full"] = {
                "file": video.name, "sheet": f"sheets/{sheet.name}",
                "seconds": round(float(info["format"]["duration"]), 3),
                "width": vs["width"], "height": vs["height"], "fps": vs["r_frame_rate"],
                "video_codec": vs["codec_name"], "pix_fmt": vs.get("pix_fmt"),
                "audio_codec": aus.get("codec_name"), "audio_rate": aus.get("sample_rate"),
                "bytes": video.stat().st_size, "render_s": facts["render_s"],
                "shows_money": facts["shows_money"], "stock_hooks": facts["stock_hooks"],
                "on_screen_text": motion.on_screen_text(v, cfg, story=story),
                "disclaimer_s": round(motion.disclaimer_seconds(v, cfg, story=story), 2),
            }
            print(f"{name}: {entry['cuts']['story' if story else 'full']['seconds']}s "
                  f"rendered in {facts['render_s']}s", flush=True)
        manifest[v["id"]] = entry
    manifest_path.write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
