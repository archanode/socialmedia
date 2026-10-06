"""
Checks every asset's image-template rotation must pass, shared by
tests/test_word_match_image_lane.py and tests/test_clickbid_image_lane.py (the
same discipline as tests/test_grs_image_lane.py, written once). Each reads the
REAL asset record, so the next edit to a bank is checked too.
"""

from __future__ import annotations

import datetime as dt
import itertools
import pathlib
import re

from generation import compliance, grs_image_lane as L

NOW = dt.datetime(2026, 10, 10, 18, 0, tzinfo=dt.timezone.utc)

#: Every text/ground pair a theme draws: (text role, ground role).
TEXT_PAIRS = (
    ("text", "ground"), ("accent", "ground"), ("panel_text", "panel"), ("panel_accent", "panel"),
    ("panel_alt_text", "panel_alt"), ("panel_alt_accent", "panel_alt"), ("cta_text", "cta"),
    ("on_accent", "accent"), ("table_text", "table"), ("table_accent", "table"), ("tile_text", "tile_face"),
    ("muted", "ground"),
)

#: Meta Content Distribution Guidelines [V]: engagement bait is demoted.
BAIT = re.compile(
    r"\btag (a|your|someone|the|them|him|her)\b|\bcomment (a|an|the) (letter|number|emoji)\b|"
    r"\bcomment [0-9A-Z]\b|\bvote\b|\blike (this|if)\b|\bshare (this|if|with)\b|\bdrop (a|an) ",
    re.IGNORECASE,
)


def strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from strings(v)


def bank_strings(slug: str):
    """Every string a post can carry -- the banks, not the theme's palette keys."""
    cfg = dict(L.config(slug))
    for k in ("theme", "screen_refusals", "icon", "copy_rules"):
        cfg.pop(k, None)
    return list(strings(cfg))


def check_compliance(slug: str) -> None:
    rules = compliance.load_compliance_rules(slug)
    for s in [*bank_strings(slug), L.copy_rules(slug) or ""]:
        for term in (*rules.deny_terms, *rules.review_terms):
            assert not compliance.term_pattern(term).search(s), (term, s)


def check_no_bait(slug: str) -> None:
    cfg = L.config(slug)
    for t in cfg["targets_per_week"]:
        for e in L._bank(cfg, t):
            for s in strings({k: v for k, v in e.items() if k not in ("screen", "file")}):
                assert not BAIT.search(s), (t, e.get("key"), s)


def check_targets(slug: str, total: float = 14) -> None:
    cfg = L.config(slug)
    targets = cfg["targets_per_week"]
    assert sum(targets.values()) == total, targets
    for t, n in targets.items():
        if n > 0 and t not in cfg.get("vendor_templates", []):
            assert L.registered(t, slug), f"{t} is targeted but not drawable for {slug}"
            if t in L._BANK:
                assert L._bank(cfg, t), f"{t} has a target and an empty bank"
    for c in cfg["carousels"]:
        assert c in targets


def check_theme_pairs(slug: str) -> None:
    """Only the kit's approved pairs (or, with none declared, WCAG 4.5:1 computed)."""
    from generation import grs_templates as T
    from generation.brand_kit import load_brand_kit
    from generation.puzzle_card import _relative_luminance

    kit = load_brand_kit(slug)
    look = L.look_for(kit, slug)
    theme = {**T.GRS_THEME, **dict(look.theme)}
    approved = {(fg, bg) for fg, bg, _ in kit.approved_pairs}
    forbidden = {(fg, bg) for fg, bg, _ in kit.forbidden_pairs}
    for text, ground in TEXT_PAIRS:
        fg, bg = theme[text], theme[ground]
        assert fg in kit.palette and bg in kit.palette, (slug, text, fg, ground, bg)
        assert (fg, bg) not in forbidden, (slug, text, ground)
        if approved:
            assert (fg, bg) in approved or (bg, fg) in approved, (slug, text, fg, ground, bg)
        else:
            la, lb = sorted((_relative_luminance(kit.palette[fg]), _relative_luminance(kit.palette[bg])))
            assert (lb + 0.05) / (la + 0.05) >= 4.5, (slug, text, fg, ground, bg)


def choose(slug: str, fmt: str = "single_image", at: dt.datetime = NOW):
    return L.choose(None, asset_slug=slug, asset_id=1, item_id=999, content_format=fmt, planned_for=at)


def check_never_twice(slug: str, history: list) -> None:
    for day in range(30):
        at = NOW + dt.timedelta(hours=12 * day)
        template, key = choose(slug, at=at)
        if history:
            assert template != history[-1][0], (day, template)
        history.append((template, key, at))


def check_follows_targets(slug: str, history: list) -> None:
    targets = L.config(slug)["targets_per_week"]
    for step in range(28):                     # 14 a week for two weeks
        at = NOW + dt.timedelta(hours=12 * step)
        template, key = choose(slug, at=at)
        history.append((template, key, at))
    counts = {t: sum(1 for h in history if h[0] == t) for t in targets}
    for t, target in targets.items():
        if target >= 1:
            assert counts[t] >= 1, f"{t} never appeared in two weeks: {counts}"
        assert counts[t] <= 2 * target + 1, f"{t} over-chosen: {counts}"


def check_stories_never_carousels(slug: str, history: list) -> None:
    carousels = set(L.config(slug)["carousels"])
    for day in range(20):
        at = NOW + dt.timedelta(hours=12 * day)
        template, key = choose(slug, fmt="story_image", at=at)
        assert template not in carousels
        history.append((template, key, at))


def check_media_reviewed(slug: str, tmp_path: pathlib.Path) -> None:
    """Every frame inside a reviewed window; every screenshot listed and not refused."""
    from generation.gameplay import rejected_files

    cfg = L.config(slug)
    refused = rejected_files(slug) | set(cfg.get("screen_refusals") or ())
    entries = []
    for t in cfg["targets_per_week"]:
        for e in L._bank(cfg, t):
            entries.append(e)
            entries.extend(s for s in e.get("slides", []) if s.get("style") == "screen")
    media = [e for e in entries if e.get("screen") or e.get("file")]
    assert media, "no real media in any bank"
    for e in media:
        if e.get("screen"):
            assert e["screen"] not in refused
        path = L._media(slug, e, tmp_path / f"{e.get('key', 'slide')}.png")
        assert path.is_file()


def build_all(slug: str, tmp_path: pathlib.Path, seeds=range(1, 13)) -> dict[str, pathlib.Path]:
    """Every bank entry and every carousel slide, plus seeded puzzles; returns the phash stills."""
    from generation.brand_kit import load_brand_kit

    kit = load_brand_kit(slug)
    cfg = L.config(slug)
    stills: dict[str, pathlib.Path] = {}
    for template in cfg["targets_per_week"]:
        keys = [str(s) for s in seeds] if template in L.SEEDED else [e["key"] for e in L._bank(cfg, template)]
        for key in keys:
            built = L.build(kit, asset_slug=slug, template=template, key=key,
                            content_format="single_image", work=tmp_path / f"{template}-{key}")
            assert all(_size(s) == (1080, 1350) for s in built.slides), (template, key)
            for i, still in enumerate(built.phash_stills):
                stills[f"{template}:{key}:{i}"] = still
    return stills


def _size(path: pathlib.Path) -> tuple[int, int]:
    from PIL import Image

    return Image.open(path).size


def check_no_phash_collisions(stills: dict[str, pathlib.Path]) -> int:
    import imagehash
    from PIL import Image

    from generation import qa_gates

    size = qa_gates.PHASH_TEMPLATE_HASH_SIZE
    hashes = {k: imagehash.phash(Image.open(v), hash_size=size) for k, v in stills.items()}
    close = [(a, b, hashes[a] - hashes[b]) for a, b in itertools.combinations(hashes, 2)
             if hashes[a] - hashes[b] <= qa_gates.PHASH_DUPLICATE_DISTANCE]
    assert not close, close
    return min(hashes[a] - hashes[b] for a, b in itertools.combinations(hashes, 2))
