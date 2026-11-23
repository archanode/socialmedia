#!/usr/bin/env python3
"""
Zarzilla Video Builder  -  vertical short-form video pipeline (--brand grs|wordmatch|blitzmate|e4)
=========================================================================
Builds 1080x1920 (9:16) videos for Reels / Stories / Shorts / TikTok from:

    [HOOK clip 1.5-3s]  --flash-cut-->  [GAMEPLAY made vertical]  --fade-->  [END CARD + QR]

* Horizontal gameplay is turned vertical WITHOUT black bars: a blurred, colour-boosted,
  full-bleed copy of the same footage fills the frame behind a sharp, slightly zoomed
  gameplay "band" (the same look as the reference example).
* Text (hook caption, beat captions, end card) is rendered with Pillow -> crisp, centred,
  boxed, and kept inside the platform safe zones (top 210px / bottom 320px / right 120px).
* A QR code of the post's Singular link appears as a badge during the gameplay and large
  on the end card, together with "Gin Rummy Super - Play Now!" and "Game link in Bio".
* Audio is crossfaded at every cut and loudness-normalised to -14 LUFS (social standard).

Requirements:  ffmpeg + ffprobe on PATH,  Python 3.9+,  pip install pillow qrcode

Sub-commands
------------
  build   one video          (see --help)
  matrix  every hook x every gameplay video -> jobs.json, then renders them all
  jobs    render a jobs.json written by you / the social media system
  qr      just make a QR png for a link

Examples (Windows PowerShell, run from the folder containing this script):
  python grs_video_builder.py build --hook "..\\video\\hooks\\H01_shock_reaction.mp4" `
      --gameplay "..\\video\\gin1.mp4" --link "https://zarzilla.sng.link/XXXX/abcd" `
      --hook-text "POV: you finally found a gin rummy game that feels like the kitchen table" `
      --beats "[{\"t\":2.0,\"d\":1.2,\"text\":\"Your move...\"},{\"t\":9.5,\"d\":1.5,\"text\":\"KNOCK!\"}]" `
      --out "..\\video\\output\\GRS_gin1_H01.mp4"

  python grs_video_builder.py matrix --videos-dir "..\\video" --hooks-dir "..\\video\\hooks" `
      --hooks-csv "..\\video\\hooks\\hooks_manifest.csv" `
      --link-template "https://zarzilla.sng.link/XXXX/abcd?pcrn={creative_id}" `
      --out-dir "..\\video\\output"
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except ImportError:  # pragma: no cover
    sys.exit("Missing dependency: pip install pillow qrcode")
try:
    import qrcode
    from qrcode.constants import ERROR_CORRECT_H
except ImportError:  # pragma: no cover
    sys.exit("Missing dependency: pip install pillow qrcode")

# ----------------------------------------------------------------------------- constants
W, H, FPS = 1080, 1920, 30
SAFE_TOP, SAFE_BOTTOM, SAFE_RIGHT, SAFE_LEFT = 210, 320, 120, 60   # strictest of IG/TikTok/Shorts
AR, AC = 48000, 2
BRAND_NAVY = (18, 32, 84)
BRAND_RED = (150, 18, 30)
BRAND_GOLD = (255, 200, 60)
BRAND_PURPLE = (92, 32, 150)
END_TITLE = "Gin Rummy Super - Play Now!"
END_BIO = "Game link in Bio"
PREFIX = "GRS"

TITLE_STROKE = (40, 10, 60)      # end-card title outline
BEAT_STROKE = (45, 10, 70)       # gold beat-caption outline
END_GROUND = None                # None = the navy | red split; else a (top, bottom) gradient

# Brand presets: --brand grs (default) | wordmatch
# Optional keys (title_stroke, beat_stroke, end_ground) default to the GRS look above.
BRANDS = {
    "grs": dict(navy=(18, 32, 84), red=(150, 18, 30), gold=(255, 200, 60),
                title="Gin Rummy Super - Play Now!", prefix="GRS"),
    # From config/assets/brand/word-match/brand.yaml (sampled from the logo):
    # stroke_cocoa #650E04, word_red #AC0000, match_yellow #FFD000, and the app
    # icon's duel_teal #16D6C0 as the end-card ground. The logo restrictions
    # forbid placing the logo straight on red or dark brown, so the end card is
    # teal (the icon's own ground), not the navy|red split GRS uses.
    "wordmatch": dict(navy=(101, 14, 4), red=(172, 0, 0), gold=(255, 208, 0),
                      title="Word Match 1v1 - Play Now!", prefix="WM",
                      title_stroke=(101, 14, 4), beat_stroke=(101, 14, 4),
                      end_ground=((22, 214, 192), (8, 112, 100))),
    # From config/assets/brand/blitzmate/brand.yaml: bg_app #0E0E11, surface_raised
    # #1E1E23, accent #FF5A4D (logo "MATE", your clock). The logo is a wide
    # wordmark lockup, so it is fitted whole rather than centre-cropped.
    "blitzmate": dict(navy=(14, 14, 17), red=(255, 90, 77), gold=(255, 90, 77),
                      title="Blitzmate - Play Now!", prefix="BM",
                      title_stroke=(14, 14, 17), beat_stroke=(14, 14, 17),
                      end_ground=((30, 30, 35), (14, 14, 17)), logo_lockup=True),
    # From config/assets/brand/e4-chess-trainer/brand.yaml: ink #022B2D, teal_deep
    # #004E52, gold #D4AF5A. Wide "E4 Chess Trainer" lockup, fitted whole.
    "e4": dict(navy=(2, 43, 45), red=(0, 78, 82), gold=(212, 175, 90),
               title="E4 Chess Trainer - Free to start", prefix="E4",
               title_stroke=(2, 43, 45), beat_stroke=(2, 43, 45),
               end_ground=((0, 78, 82), (2, 43, 45)), logo_lockup=True,
               # A web app: the iOS/Android apps are "coming soon".
               end_scan="Scan to start"),
}
LOGO_LOCKUP = False              # True = a wide logo is a wordmark, fit it whole
END_SCAN = "Scan to download"    # the end-card QR label


def apply_brand(name: str) -> None:
    global BRAND_NAVY, BRAND_RED, BRAND_GOLD, END_TITLE, PREFIX
    global TITLE_STROKE, BEAT_STROKE, END_GROUND, LOGO_LOCKUP, END_SCAN
    b = BRANDS.get((name or "grs").lower())
    if b is None:
        sys.exit(f"Unknown --brand {name}; choose from {', '.join(BRANDS)}")
    BRAND_NAVY, BRAND_RED, BRAND_GOLD = b["navy"], b["red"], b["gold"]
    END_TITLE, PREFIX = b["title"], b["prefix"]
    TITLE_STROKE = b.get("title_stroke", (40, 10, 60))
    BEAT_STROKE = b.get("beat_stroke", (45, 10, 70))
    END_GROUND = b.get("end_ground")
    LOGO_LOCKUP = bool(b.get("logo_lockup"))
    END_SCAN = b.get("end_scan", "Scan to download")


def slug(text: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower() or "video"

HERE = Path(__file__).resolve().parent

# ffmpeg/ffprobe executables. Plain names (resolved on PATH) when run by hand;
# the media system's service sets these to its own toolchain
# (C:\ProgramData\media-system\ffmpeg\bin), because LocalSystem's PATH has no
# ffmpeg on it. Overridable with the environment variables below.
FFMPEG_BIN = os.environ.get("GRS_FFMPEG", "ffmpeg")
FFPROBE_BIN = os.environ.get("GRS_FFPROBE", "ffprobe")
# The environment ffmpeg/ffprobe run with. None (inherit) for a standalone run;
# the pipeline's `generation/grs_cut.py` sets a constructed one, because there
# this file runs inside the orchestrator, which holds the Agent SDK's tokens.
CHILD_ENV: dict[str, str] | None = None
FONT_CANDIDATES = [
    HERE / "assets" / "fonts" / "Poppins-Bold.ttf",
    Path("C:/Windows/Fonts/arialbd.ttf"),
    Path("C:/Windows/Fonts/segoeuib.ttf"),
    Path("/usr/share/fonts/truetype/google-fonts/Poppins-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
]


# ----------------------------------------------------------------------------- helpers
def find_font(user_font: str | None) -> str:
    if user_font and Path(user_font).exists():
        return str(user_font)
    for p in FONT_CANDIDATES:
        if p.exists():
            return str(p)
    sys.exit("No bold font found - pass --font path/to/font.ttf")


def run(cmd: list[str], cwd: str | None = None) -> None:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=CHILD_ENV)
    if proc.returncode != 0:
        sys.stderr.write("\n".join(proc.stderr.splitlines()[-25:]) + "\n")
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd[:6])} ...")


def probe(path: str) -> dict:
    out = subprocess.run(
        [FFPROBE_BIN, "-v", "error", "-show_entries",
         "stream=codec_type,width,height:format=duration", "-of", "json", path],
        capture_output=True, text=True, check=True, env=CHILD_ENV).stdout
    j = json.loads(out)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        raise ValueError(f"No video stream in {path}")
    return {
        "w": int(v["width"]), "h": int(v["height"]),
        "dur": float(j["format"]["duration"]),
        "audio": any(s["codec_type"] == "audio" for s in j["streams"]),
    }


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def wrap_to_width(draw, text, fnt, max_w):
    words, lines, cur = text.split(), [], ""
    for wd in words:
        test = (cur + " " + wd).strip()
        if draw.textlength(test, font=fnt) <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    return lines


def text_card_png(out_png, text, font_path, *, size=64, max_w=W - SAFE_LEFT - SAFE_RIGHT - 40,
                  style="box", fg=(0, 0, 0), box=(255, 255, 255, 245), stroke=0,
                  stroke_fill=(0, 0, 0)):
    """Render centred multi-line text to a transparent PNG (W x auto).
    style='box'   -> TikTok-style white rounded boxes behind each line (hook captions)
    style='punch' -> big yellow text with heavy dark stroke (beat captions like KNOCK!)
    """
    fnt = font(font_path, size)
    scratch = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    lines = wrap_to_width(scratch, text, fnt, max_w)
    asc, desc = fnt.getmetrics()
    lh = asc + desc
    pad_x, pad_y, gap = 26, 12, 6
    total_h = len(lines) * (lh + 2 * pad_y + gap) + 2 * stroke + 20
    img = Image.new("RGBA", (W, total_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    y = 10 + stroke
    for ln in lines:
        tw = d.textlength(ln, font=fnt)
        x = (W - tw) / 2
        if style == "box":
            d.rounded_rectangle([x - pad_x, y, x + tw + pad_x, y + lh + 2 * pad_y],
                                radius=18, fill=box)
        d.text((x, y + pad_y), ln, font=fnt, fill=fg, stroke_width=stroke, stroke_fill=stroke_fill)
        y += lh + 2 * pad_y + gap
    if style == "punch":   # soft drop shadow for depth
        shadow = img.copy().filter(ImageFilter.GaussianBlur(8))
        base = Image.new("RGBA", img.size, (0, 0, 0, 0))
        base.alpha_composite(Image.eval(shadow, lambda a: a // 2), (0, 6))
        base.alpha_composite(img)
        img = base
    img.save(out_png)
    return img.size


def make_qr(link: str, out_png: str, px: int = 420) -> str:
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_H, box_size=12, border=2)
    qr.add_data(link)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGBA")
    img = img.resize((px, px), Image.NEAREST)
    img.save(out_png)
    return out_png


def qr_badge_png(link, out_png, font_path, qr_px=210):
    """White rounded card: QR left, 'Scan to play' / 'Link in bio' right."""
    qr_tmp = out_png + ".qr.png"
    make_qr(link, qr_tmp, qr_px)
    q = Image.open(qr_tmp)
    card_w, card_h = qr_px + 400, qr_px + 30
    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle([0, 0, card_w - 1, card_h - 1], radius=28, fill=(255, 255, 255, 240),
                        outline=BRAND_GOLD + (255,), width=5)
    card.alpha_composite(q, (15, 15))
    f1, f2 = font(font_path, 46), font(font_path, 34)
    tx = qr_px + 40
    d.text((tx, card_h / 2 - 62), "Scan to play", font=f1, fill=BRAND_NAVY)
    d.text((tx, card_h / 2 + 4), "or tap link in bio", font=f2, fill=(60, 60, 60))
    card.save(out_png)
    os.remove(qr_tmp)
    return card.size


def cover_crop(img: Image.Image, w: int, h: int) -> Image.Image:
    s = max(w / img.width, h / img.height)
    img = img.resize((int(img.width * s + 0.5), int(img.height * s + 0.5)), Image.LANCZOS)
    l, t = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((l, t, l + w, t + h))


def endcard_png(out_png, link, font_path, logo=None, bg=None, title=END_TITLE, bio=END_BIO):
    """Static 1080x1920 end card; animated later with a slow push-in."""
    if bg and Path(bg).exists():
        base = cover_crop(Image.open(bg).convert("RGB"), W, H).filter(ImageFilter.GaussianBlur(6))
    elif END_GROUND:  # vertical gradient between the brand's two ground colours
        (r0, g0, b0), (r1, g1, b1) = END_GROUND
        base = Image.new("RGB", (W, H))
        gd = ImageDraw.Draw(base)
        for yy in range(H):
            f = yy / (H - 1)
            gd.line([(0, yy), (W, yy)], fill=(round(r0 + (r1 - r0) * f),
                                              round(g0 + (g1 - g0) * f),
                                              round(b0 + (b1 - b0) * f)))
    else:  # brand split navy | red like the existing GRS end card
        base = Image.new("RGB", (W, H), BRAND_NAVY)
        ImageDraw.Draw(base).rectangle([W // 2, 0, W, H], fill=BRAND_RED)
        base = base.filter(ImageFilter.GaussianBlur(40))
    base = base.convert("RGBA")
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 70))
    base.alpha_composite(shade)
    d = ImageDraw.Draw(base)

    y = SAFE_TOP + 20
    if logo and Path(logo).exists():
        lg = Image.open(logo).convert("RGBA")
        if lg.width / lg.height > 1.3 and not LOGO_LOCKUP:   # wide splash screenshot -> centre-crop the logo area
            lg = cover_crop(lg, int(lg.height * 1.15), lg.height)
            mask = Image.new("L", lg.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, lg.width, lg.height], radius=60, fill=255)
            lg.putalpha(mask)
        target_w = 760
        lg = lg.resize((target_w, int(lg.height * target_w / lg.width)), Image.LANCZOS)
        if lg.height > 440:
            lg = lg.resize((int(lg.width * 440 / lg.height), 440), Image.LANCZOS)
        base.alpha_composite(lg, ((W - lg.width) // 2, y))
        y += lg.height + 30
    else:
        y += 60

    # title
    tf = font(font_path, 78)
    lines = wrap_to_width(d, title, tf, W - 160)
    for ln in lines:
        tw = d.textlength(ln, font=tf)
        d.text(((W - tw) / 2, y), ln, font=tf, fill=BRAND_GOLD, stroke_width=6, stroke_fill=TITLE_STROKE)
        y += 96
    y += 25

    # QR panel -- only when a link is given. The pipeline passes none since
    # 2026-11-23 (operator: no QR at the end of Facebook/Instagram posts).
    if link:
        qr_px = 340
        qtmp = out_png + ".qr.png"
        make_qr(link, qtmp, qr_px)
        q = Image.open(qtmp)
        panel = 40
        d.rounded_rectangle([(W - qr_px) / 2 - panel, y, (W + qr_px) / 2 + panel, y + qr_px + 2 * panel + 60],
                            radius=36, fill=(255, 255, 255, 250), outline=BRAND_GOLD + (255,), width=8)
        base.alpha_composite(q, ((W - qr_px) // 2, y + panel))
        sf = font(font_path, 40)
        s = END_SCAN
        d.text(((W - d.textlength(s, font=sf)) / 2, y + panel + qr_px + 8), s, font=sf, fill=BRAND_NAVY)
        y += qr_px + 2 * panel + 60 + 30
        os.remove(qtmp)
    else:
        y += 40

    # "Game link in Bio" pill (kept above the bottom dead zone)
    bf = font(font_path, 60)
    bw = d.textlength(bio, font=bf)
    py = y
    if py + 110 > H - SAFE_BOTTOM:
        print("WARNING: end card content runs into the bottom safe zone - use a shorter title")
    d.rounded_rectangle([(W - bw) / 2 - 50, py, (W + bw) / 2 + 50, py + 110], radius=55,
                        fill=BRAND_GOLD + (255,), outline=(120, 60, 0, 255), width=4)
    d.text(((W - bw) / 2, py + 18), bio, font=bf, fill=(60, 20, 0))
    base.convert("RGB").save(out_png)


# ----------------------------------------------------------------------------- segments
ENC_V = ["-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
         "-r", str(FPS)]
ENC_A = ["-c:a", "aac", "-b:a", "192k", "-ar", str(AR), "-ac", str(AC)]


def seg_hook(work, hook, start, dur, hook_text, font_path, hook_volume):
    info = probe(hook)
    dur = min(dur, max(0.5, info["dur"] - start))
    inputs = ["-ss", f"{start}", "-t", f"{dur}", "-i", hook]
    fc = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
          f"fps={FPS},setsar=1,format=yuv420p[v0]")
    last = "v0"
    if hook_text:
        _, th = text_card_png(os.path.join(work, "hook_txt.png"), hook_text, font_path, size=60)
        inputs += ["-loop", "1", "-t", f"{dur}", "-i", "hook_txt.png"]
        fc += f";[1:v]format=rgba[t];[{last}][t]overlay=0:{SAFE_TOP + 60}:shortest=1[v1]"
        last = "v1"
    if info["audio"]:
        fc += f";[0:a]aresample={AR},volume={hook_volume},apad[a]"
    else:
        inputs += ["-f", "lavfi", "-t", f"{dur}", "-i", f"anullsrc=r={AR}:cl=stereo"]
        fc += f";[{len([i for i in inputs if i == '-i']) - 1}:a]anull[a]"
    out = os.path.join(work, "s1_hook.mp4")
    run([FFMPEG_BIN, "-y", "-v", "error", *inputs, "-filter_complex", fc,
         "-map", f"[{last}]", "-map", "[a]", "-t", f"{dur}", *ENC_V, *ENC_A, out], cwd=work)
    return out, dur


def seg_body(work, gameplay, start, dur, zoom, beats, headline, link, font_path,
             qr_from_frac, game_volume, crop=None):
    info = probe(gameplay)
    dur = min(dur, info["dur"] - start) if dur else info["dur"] - start
    # sharp gameplay band geometry
    GOLD_HEX = "%02X%02X%02X" % BRAND_GOLD
    crop_w = int(info["w"] / zoom) // 2 * 2
    band_w, band_x = W, 0
    if crop:
        # PORTRAIT captures: a (y, h) window of the source rows, e.g. the board
        # and both clocks without the status bar or anything above or below.
        # A band taller than the room between the headline and the QR badge is
        # scaled down whole and centred over the blurred fill, never squashed.
        crop_y, crop_h = int(crop[0]) // 2 * 2, int(crop[1]) // 2 * 2
        band_h = int(crop_h * W / crop_w) // 2 * 2
        band_y = SAFE_TOP + 230
        room = H - SAFE_BOTTOM - 250 - 50 - band_y   # the QR badge is 240 tall
        if band_h > room:
            band_w = int(W * room / band_h) // 2 * 2
            band_h = room // 2 * 2
            band_x = (W - band_w) // 2
        crop_expr = f"crop={crop_w}:{crop_h}:(iw-{crop_w})/2:{crop_y}"
    else:
        band_h = int(info["h"] * W / crop_w) // 2 * 2
        band_y = max(SAFE_TOP + 300, (H - band_h) // 2 - 60)
        crop_expr = f"crop={crop_w}:ih:(iw-{crop_w})/2:0"
    inputs = ["-ss", f"{start}", "-t", f"{dur}", "-i", gameplay]
    fc = (
        f"[0:v]fps={FPS},setsar=1,split[a][b];"
        # full-bleed background: same footage, cover-scaled, blurred, darkened, saturated
        f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        f"gblur=sigma=38,eq=brightness=-0.10:saturation=1.35[bg];"
        f"[b]{crop_expr},scale={band_w}:{band_h}:flags=lanczos,"
        f"unsharp=5:5:0.6[fg];"
        f"[bg][fg]overlay={band_x}:{band_y},"
        f"drawbox=x={band_x}:y={band_y - 6}:w={band_w}:h=6:color=0x{GOLD_HEX}@0.95:t=fill,"
        f"drawbox=x={band_x}:y={band_y + band_h}:w={band_w}:h=6:color=0x{GOLD_HEX}@0.95:t=fill,"
        f"format=yuv420p[v0]"
    )
    last, idx = "v0", 1
    top_zone_y = SAFE_TOP + 40

    def add_png(png, x, y, t0, t1, fade=0.18):
        nonlocal fc, last, idx, inputs
        inputs += ["-loop", "1", "-t", f"{dur}", "-i", png]
        fc += (f";[{idx}:v]format=rgba,fade=in:st={t0}:d={fade}:alpha=1,"
               f"fade=out:st={max(t0, t1 - fade)}:d={fade}:alpha=1[o{idx}];"
               f"[{last}][o{idx}]overlay={x}:{y}:enable='between(t,{t0},{t1})'[v{idx}]")
        last = f"v{idx}"
        idx += 1

    if headline:
        # headline sits in the top zone the whole time, hidden only while a beat caption shows
        text_card_png(os.path.join(work, "headline.png"), headline, font_path, size=58)
        hide = "+".join(f"between(t,{b['t']},{b['t'] + b['d']})" for b in beats) or "0"
        inputs += ["-loop", "1", "-t", f"{dur}", "-i", "headline.png"]
        fc += (f";[{idx}:v]format=rgba,fade=in:st=0:d=0.2:alpha=1[o{idx}];"
               f"[{last}][o{idx}]overlay=0:{top_zone_y}:enable='not({hide})'[v{idx}]")
        last = f"v{idx}"
        idx += 1
    for i, b in enumerate(beats):
        name = f"beat{i}.png"
        _, bh = text_card_png(os.path.join(work, name), b["text"], font_path, size=110,
                              style="punch", fg=BRAND_GOLD + (255,), stroke=9,
                              stroke_fill=BEAT_STROKE)
        y = band_y - bh - 20 if band_y - bh - 20 > SAFE_TOP else top_zone_y
        add_png(name, 0, y, b["t"], min(dur, b["t"] + b["d"]))
    if link:
        bw, bh = qr_badge_png(link, os.path.join(work, "qr_badge.png"), font_path)
        qy = min(band_y + band_h + 50, H - SAFE_BOTTOM - bh - 10)
        add_png("qr_badge.png", (W - bw) // 2, qy, round(dur * qr_from_frac, 2), dur)

    if info["audio"]:
        fc += f";[0:a]aresample={AR},volume={game_volume},apad[a]"
    else:
        inputs += ["-f", "lavfi", "-t", f"{dur}", "-i", f"anullsrc=r={AR}:cl=stereo"]
        fc += f";[{idx}:a]anull[a]"
    out = os.path.join(work, "s2_body.mp4")
    run([FFMPEG_BIN, "-y", "-v", "error", *inputs, "-filter_complex", fc,
         "-map", f"[{last}]", "-map", "[a]", "-t", f"{dur}", *ENC_V, *ENC_A, out], cwd=work)
    return out, dur


def seg_end(work, link, font_path, logo, bg, dur, title, bio):
    endcard_png(os.path.join(work, "endcard.png"), link, font_path, logo, bg, title, bio)
    frames = int(dur * FPS)
    fc = (f"[0:v]scale={W * 2}:{H * 2},zoompan=z='min(zoom+0.0006,1.04)':d={frames}:"
          f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},setsar=1,format=yuv420p[v]")
    out = os.path.join(work, "s3_end.mp4")
    run([FFMPEG_BIN, "-y", "-v", "error", "-loop", "1", "-t", f"{dur}", "-i", "endcard.png",
         "-f", "lavfi", "-t", f"{dur}", "-i", f"anullsrc=r={AR}:cl=stereo",
         "-filter_complex", fc, "-map", "[v]", "-map", "1:a", "-t", f"{dur}",
         *ENC_V, *ENC_A, out], cwd=work)
    return out, dur


def join(work, s1, d1, s2, d2, s3, d3, out, music, music_volume, t1, t1_dur, t2, t2_dur):
    off1 = d1 - t1_dur
    off2 = off1 + d2 - t2_dur
    total = off2 + d3
    inputs = ["-i", s1, "-i", s2, "-i", s3]
    fc = (f"[0:v][1:v]xfade=transition={t1}:duration={t1_dur}:offset={off1:.3f}[x1];"
          f"[x1][2:v]xfade=transition={t2}:duration={t2_dur}:offset={off2:.3f},format=yuv420p[v];"
          f"[0:a][1:a]acrossfade=d={t1_dur}[ax];[ax][2:a]acrossfade=d={t2_dur}[am]")
    if music:
        inputs += ["-stream_loop", "-1", "-i", music]
        fc += (f";[3:a]aresample={AR},volume={music_volume},afade=t=in:d=0.4,"
               f"afade=t=out:st={total - 1.2:.2f}:d=1.2[mu];"
               f"[am][mu]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[am2]")
        alast = "am2"
    else:
        alast = "am"
    fc += f";[{alast}]loudnorm=I=-14:TP=-1.5:LRA=11,aresample={AR}[a]"
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    run([FFMPEG_BIN, "-y", "-v", "error", *inputs, "-filter_complex", fc, "-map", "[v]",
         "-map", "[a]", "-t", f"{total:.3f}", *ENC_V, *ENC_A, "-profile:v", "high",
         "-movflags", "+faststart", out])
    return total


# ----------------------------------------------------------------------------- build
def build(job: dict, defaults: argparse.Namespace) -> dict:
    g = lambda k, dv=None: job.get(k, getattr(defaults, k, dv))  # noqa: E731
    apply_brand(g("brand", "grs"))
    font_path = find_font(g("font"))
    work = tempfile.mkdtemp(prefix="grs_")
    try:
        shutil.copy(font_path, os.path.join(work, "font.ttf"))
        fp = os.path.join(work, "font.ttf")
        beats = job.get("beats") or []
        if isinstance(beats, str):
            beats = json.loads(beats) if beats.strip() else []
        s1, d1 = seg_hook(work, job["hook"], float(g("hook_start", 0)), float(g("hook_dur", 2.8)),
                          job.get("hook_text", ""), fp, float(g("hook_volume", 1.0)))
        # `qr: false` drops the QR badge and the end-card QR (the pipeline's
        # setting since 2026-11-23); the CLI default keeps them.
        link = job.get("link") if job.get("qr", True) else None
        s2, d2 = seg_body(work, job["gameplay"], float(g("body_start", 0)), g("body_dur"),
                          float(g("zoom", 1.2)), beats, job.get("headline", ""), link,
                          fp, float(g("qr_from", 0.55)), float(g("game_volume", 0.9)),
                          crop=job.get("crop"))
        s3, d3 = seg_end(work, link or "", fp, g("logo"), g("endcard_bg"),
                         float(g("end_dur", 3.0)), g("end_title") or END_TITLE, g("end_bio") or END_BIO)
        total = join(work, s1, d1, s2, d2, s3, d3, job["out"], g("music"),
                     float(g("music_volume", 0.22)), g("transition", "fadewhite"),
                     float(g("transition_dur", 0.22)), "fade", 0.4)
        return {"out": job["out"], "seconds": round(total, 2), "hook_s": round(d1, 2),
                "body_s": round(d2, 2), "end_s": d3}
    finally:
        if not getattr(defaults, "keep_temp", False):
            shutil.rmtree(work, ignore_errors=True)


def add_common(p):
    p.add_argument("--font")
    p.add_argument("--logo", help="GRS logo (transparent PNG best; a splash screenshot also works)")
    p.add_argument("--endcard-bg", dest="endcard_bg", help="optional end card background image")
    p.add_argument("--music", help="optional licensed music bed (looped, ducked to --music-volume)")
    p.add_argument("--music-volume", dest="music_volume", type=float, default=0.22)
    p.add_argument("--hook-dur", dest="hook_dur", type=float, default=2.8)
    p.add_argument("--hook-start", dest="hook_start", type=float, default=0.0)
    p.add_argument("--hook-volume", dest="hook_volume", type=float, default=1.0)
    p.add_argument("--body-start", dest="body_start", type=float, default=0.0,
                   help="skip loading screens at the start of the gameplay recording")
    p.add_argument("--body-dur", dest="body_dur", type=float, default=None)
    p.add_argument("--game-volume", dest="game_volume", type=float, default=0.9)
    p.add_argument("--zoom", type=float, default=1.2,
                   help="horizontal zoom of the gameplay band (1.0 = full width, 1.2 trims 8%% each side)")
    p.add_argument("--qr-from", dest="qr_from", type=float, default=0.55,
                   help="fraction of gameplay after which the QR badge appears")
    p.add_argument("--end-dur", dest="end_dur", type=float, default=3.0)
    p.add_argument("--brand", default="grs", help="brand preset: grs (default) or wordmatch")
    p.add_argument("--end-title", dest="end_title", default=None,
                   help="defaults to the brand's '<Game> - Play Now!' line")
    p.add_argument("--end-bio", dest="end_bio", default=END_BIO)
    p.add_argument("--transition", default="fadewhite",
                   help="hook->gameplay xfade: fadewhite (flash cut), zoomin, slideup, smoothup, circleopen")
    p.add_argument("--transition-dur", dest="transition_dur", type=float, default=0.22)
    p.add_argument("--keep-temp", dest="keep_temp", action="store_true")


def load_hooks_csv(path):
    rows = {}
    if path and Path(path).exists():
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("filename"):
                    rows[r["filename"]] = r
                if r.get("hook_id"):
                    rows.setdefault(r["hook_id"], r)
    return rows


def main():
    ap = argparse.ArgumentParser(description="GRS vertical video builder")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="build one video")
    b.add_argument("--hook", required=True)
    b.add_argument("--gameplay", required=True)
    b.add_argument("--link", required=True, help="the Singular link assigned to this post")
    b.add_argument("--hook-text", dest="hook_text", default="")
    b.add_argument("--headline", default="")
    b.add_argument("--beats", default="", help='JSON list [{"t":2.0,"d":1.2,"text":"KNOCK!"}]')
    b.add_argument("--out", required=True)
    add_common(b)

    m = sub.add_parser("matrix", help="every hook x every gameplay video")
    m.add_argument("--videos-dir", required=True)
    m.add_argument("--hooks-dir", required=True)
    m.add_argument("--hooks-csv", help="hooks_manifest.csv (overlay text, trim points)")
    m.add_argument("--link-template", required=True,
                   help="e.g. https://xxx.sng.link/A/B?pcrn={creative_id}")
    m.add_argument("--out-dir", required=True)
    m.add_argument("--limit", type=int, default=0)
    m.add_argument("--dry-run", action="store_true", help="only write jobs.json")
    add_common(m)

    j = sub.add_parser("jobs", help="render a jobs.json")
    j.add_argument("jobs_file")
    add_common(j)

    q = sub.add_parser("qr", help="make a QR png")
    q.add_argument("--link", required=True)
    q.add_argument("--out", required=True)

    a = ap.parse_args()

    if a.cmd == "qr":
        make_qr(a.link, a.out, 600)
        print(a.out)
        return

    if a.cmd == "build":
        job = {"hook": a.hook, "gameplay": a.gameplay, "link": a.link, "hook_text": a.hook_text,
               "headline": a.headline, "beats": a.beats, "out": a.out}
        print(json.dumps(build(job, a), indent=2))
        return

    if a.cmd == "matrix":
        hooks_meta = load_hooks_csv(a.hooks_csv)
        vids = sorted(p for p in Path(a.videos_dir).glob("*.mp4"))
        hooks = sorted(p for p in Path(a.hooks_dir).iterdir()
                       if p.suffix.lower() in {".mp4", ".mov", ".webm", ".m4v"})
        jobs = []
        for v in vids:
            for h in hooks:
                meta = hooks_meta.get(h.name) or hooks_meta.get(h.stem.split("_")[0], {})
                if meta.get("status", "ready") not in ("ready", "to_source", "live"):
                    continue  # skip retired / rejected hooks
                hook_id = meta.get("hook_id") or h.stem.split("_")[0]
                apply_brand(a.brand)
                cid = f"{PREFIX}_{slug(v.stem)}_{hook_id}"
                jobs.append({
                    "creative_id": cid, "gameplay": str(v), "hook": str(h),
                    "hook_text": meta.get("overlay_text_1", ""),
                    "hook_start": float(meta.get("trim_start") or 0),
                    "hook_dur": float(meta.get("trim_dur") or a.hook_dur),
                    "link": a.link_template.format(creative_id=cid),
                    "out": str(Path(a.out_dir) / f"{cid}.mp4"),
                })
        if a.limit:
            jobs = jobs[: a.limit]
        Path(a.out_dir).mkdir(parents=True, exist_ok=True)
        jf = Path(a.out_dir) / "jobs.json"
        jf.write_text(json.dumps(jobs, indent=2), encoding="utf-8")
        print(f"{len(jobs)} jobs -> {jf}")
        if a.dry_run:
            return
        a.jobs_file = str(jf)

    jobs = json.loads(Path(a.jobs_file).read_text(encoding="utf-8"))
    results = []
    for i, job in enumerate(jobs, 1):
        try:
            r = build(job, a)
            r["creative_id"] = job.get("creative_id", "")
            r["link"] = job.get("link", "")
            print(f"[{i}/{len(jobs)}] OK  {r['out']}  ({r['seconds']}s)")
        except Exception as e:  # keep going, report at the end
            r = {"creative_id": job.get("creative_id", ""), "out": job.get("out"), "error": str(e)}
            print(f"[{i}/{len(jobs)}] FAIL {job.get('out')}: {e}")
        results.append(r)
    rep = Path(jobs[0]["out"]).parent / "render_report.csv" if jobs else None
    if rep:
        keys = sorted({k for r in results for k in r})
        with open(rep, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(results)
        print(f"report -> {rep}")


if __name__ == "__main__":
    main()
