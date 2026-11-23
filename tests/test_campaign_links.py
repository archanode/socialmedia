"""
Blitzmate's Singular tracking links (operator instructions, 2026-10-21).

Pinned against the instructions' own checklist (section 7): the right base
link per platform, pcn/pscn/pcrn present with pscn from the allowed list, a
pcrn unique per post, every plain value ^[a-z0-9_]+$, utm_* mirroring
pcn/pcrn, no other parameters, under 2,000 characters. Plus the placements the
operator chose: Facebook in the post text, Instagram "Link in bio." with NO
link comment (operator 2026-11-23), and one bio link set by hand (no rotation).
"""

from __future__ import annotations

import datetime as dt
import re
from urllib.parse import parse_qsl, urlsplit

import pytest

from generation import attribution as A

LIVE = dt.datetime(2026, 10, 22, 17, 0, tzinfo=dt.timezone.utc)
IG = "https://blitzmate.sng.link/Eidqjk/3biz"
FB = "https://blitzmate.sng.link/Eidqjk/o82t"
ALLOWED_KEYS = {"pcn", "pscn", "pcrn", "pcrid", "utm_source", "utm_medium", "utm_campaign", "utm_content"}
CAPTION = ("Mate in 2, White to move.\nMore boards like this on Blitzmate. Links in the first comment.\n"
           "How long did it take you to see it?\n\nMade with AI.\n\n#chess #bullet")


def _post(platform, *, fmt="single_image", item_id=456, tid="tpl:chess_puzzle:446"):
    return A.campaign_post_text("blitzmate", caption=CAPTION, platform=platform, content_format=fmt,
                                item_id=item_id, live_at=LIVE, template_id=tid)


def _links(text):
    return re.findall(r"https://\S+", text or "")


def _check(url, *, base, pscn):
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == base
    q = dict(parse_qsl(parts.query))
    assert set(q) == ALLOWED_KEYS
    assert q["pscn"] == pscn and q["pscn"] in A.ALLOWED_PSCN
    for v in q.values():
        assert re.fullmatch(r"[a-z0-9_]+", v), v
    assert q["utm_campaign"] == q["pcn"] and q["utm_content"] == q["pcrn"]
    assert q["utm_source"] == pscn.split("_")[0] and q["utm_medium"] == pscn.split("_", 1)[1]
    assert len(url) < 2000
    return q


def test_facebook_carries_its_own_link_in_the_post_text_and_no_comment():
    caption, comment = _post("facebook")
    (url,) = _links(caption)
    q = _check(url, base=FB, pscn="facebook_post")
    assert q["pcn"] == "202610_chess_puzzle" and q["pcrn"] == "20261022_chess_puzzle_456_a"
    assert q["pcrid"] == "p456"
    assert comment is None
    assert caption.rstrip().endswith("#chess #bullet")        # the link sits above the hashtags
    assert "Made with AI." in caption                          # REQ-002 untouched


def test_instagram_says_link_in_bio_and_posts_no_link_comment():
    caption, comment = _post("instagram")
    assert _links(caption) == [] and "Link in bio." in caption
    assert comment is None


def test_in_first_comment_cannot_bring_the_instagram_comment_back(monkeypatch):
    record = A.compliance.load_asset_record("blitzmate")
    patched = {**record, "attribution": {**record["attribution"], "campaign_links": {
        **record["attribution"]["campaign_links"], "in_first_comment": ["instagram"]}}}
    monkeypatch.setattr(A.compliance, "load_asset_record", lambda _slug: patched)
    assert _post("instagram")[1] is None


def test_the_old_first_comment_pointer_is_removed_from_existing_captions():
    for platform in ("facebook", "instagram"):
        caption, _ = _post(platform)
        assert "first comment" not in caption.lower()


@pytest.mark.parametrize("fmt,pscn", [("reel", "facebook_reel"), ("native_video", "facebook_video"),
                                      ("carousel", "facebook_post"), ("story_image", "facebook_story")])
def test_facebook_pscn_follows_the_format(fmt, pscn):
    caption, _ = _post("facebook", fmt=fmt)
    _check(_links(caption)[0], base=FB, pscn=pscn)


def test_every_post_gets_its_own_pcrn():
    a = dict(parse_qsl(urlsplit(_links(_post("facebook", item_id=456)[0])[0]).query))
    b = dict(parse_qsl(urlsplit(_links(_post("facebook", item_id=457)[0])[0]).query))
    assert a["pcrn"] != b["pcrn"] and a["pcrid"] != b["pcrid"]


def test_a_post_with_no_template_falls_back_to_its_topic():
    caption = A.campaign_post_text("blitzmate", caption="x\n\nMade with AI.", platform="facebook",
                                   content_format="reel", item_id=9, live_at=LIVE, template_id=None,
                                   topic_cluster="Speed Chess!")[0]
    q = _check(_links(caption)[0], base=FB, pscn="facebook_reel")
    assert q["pcn"] == "202610_speed_chess"


def test_the_bio_link_is_instagram_profile_on_the_instagram_base():
    url = A.campaign_bio_link("blitzmate", platform="instagram", set_on=LIVE)
    q = dict(parse_qsl(urlsplit(url).query))
    assert url.startswith(IG + "?") and q["pscn"] == "instagram_profile"
    assert q["pcrn"] == "bio_20261022_profile" and "pcrid" not in q
    for v in q.values():
        assert re.fullmatch(r"[a-z0-9_]+", v)


def test_an_asset_without_campaign_links_keeps_its_per_post_link_path():
    assert A.campaign_post_text("ginrummysuper", caption="x", platform="facebook", content_format=None,
                                item_id=1, live_at=LIVE, template_id=None) is None


def test_no_published_blitzmate_link_is_the_old_browser_or_store_link():
    block = A.compliance.load_asset_record("blitzmate")["attribution"]
    assert "extra_links" not in block
    assert block["campaign_links"]["base_urls"] == {"instagram": IG, "facebook": FB}


def test_publish_builds_each_channels_text_from_the_post_itself():
    """`ops.submit` hands every channel its own campaign text; other assets get None."""
    from ops import submit

    class Conn:
        def __init__(self, slug):
            self.slug = slug

        def execute(self, sql, params):
            slug = self.slug

            class Row:
                def fetchone(self):
                    return (slug,)
            return Row()

    item = {"asset_id": 5, "caption": CAPTION, "format": "single_image", "content_item_id": 456,
            "planned_for": LIVE, "template_id": "tpl:chess_puzzle:446", "topic_cluster": "x"}
    fb_caption, fb_comment = submit._campaign_text_for(Conn("blitzmate"), item, "facebook")
    ig_caption, ig_comment = submit._campaign_text_for(Conn("blitzmate"), item, "instagram")
    assert FB in fb_caption and fb_comment is None
    assert "Link in bio." in ig_caption and ig_comment is None
    assert submit._campaign_text_for(Conn("ginrummysuper"), item, "facebook") is None
