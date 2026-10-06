"""
The strategy cascade's reader for the asset's own YAML record.

Three readers, and they answer three different questions. `identity_for` is
WHAT THE ASSET IS -- name, vertical, goal, audience, voice, content pillars,
off-limits topics -- and every level of the cascade needs it, because a
strategy model with no subject writes strategy for whatever product it has
seen before (see that function's docstring for the 2026-09-14 incident that
added it). `growth_directives_for` and `lane_mix_for` are OPERATOR GUIDANCE,
optional by nature: `config/assets/<slug>.yaml` carries a
`facebook_growth_directives` block -- an operator-supplied growth guide
(2026-09-11), admissible precisely BECAUSE it is an operator directive: every
algorithm claim inside it is `[M]` at best (no primary source), so the asset
file encodes each one as a TACTIC UNDER TEST with its REQ-011 hypothesis
named, never as a fact about the algorithm.

That difference decides how each treats absence. Missing guidance is the
ordinary state and yields `None` quietly. A missing IDENTITY is a defect, and
`strategy.cascade.identity_block` renders it as a loud region rather than an
empty one.

Why a third YAML reader exists rather than reusing an existing one
--------------------------------------------------------------------
`generation/compliance.py` and `generation/brand_kit.py` each read the asset
file for THEIR slice (compliance record, brand kit), and both live in a package
`strategy/` must not depend on -- the cascade runs monthly before any
generation exists, and importing a generation module for a YAML read would put
the whole generation import graph behind a strategy prompt. The file path
convention (`settings.ASSETS_DIR / f"{slug}.yaml"`) is shared through
`config.settings`, which all three import, so the one thing that must agree --
where the record lives -- has one owner.

Fail-open by absence, deliberately: an asset with no directives block, or no
YAML file at all, gets `None` and the cascade prompt simply carries no
operator-directives region. Directives are OPTIONAL guidance an operator chose
to write; their absence is the ordinary state of every asset except the one
whose operator wrote some. A malformed block, by contrast, RAISES -- an
operator wrote something and the system cannot honestly say what it binds.
"""

from __future__ import annotations

from typing import Any

import yaml

from config.settings import ASSETS_DIR

__all__ = [
    "growth_directives_for",
    "identity_for",
    "lane_mix_for",
    "research_industry_id_for",
    "research_terms_for",
]

#: Which platforms have a directives block key in the asset schema today.
#: Keyed by platform so a second platform's guide (should the operator write
#: one) is a one-line addition here rather than a new reader.
_DIRECTIVE_KEYS_BY_PLATFORM: dict[str, str] = {
    "facebook": "facebook_growth_directives",
}


def growth_directives_for(
    conn: Any, *, asset_id: int, platform: str
) -> dict[str, Any] | None:
    """
    The operator's growth-directives block for one (asset, platform), or None.

    `None` covers every absence: unknown platform, no asset row, no YAML file,
    no block in the file. All of those mean "the operator wrote no directives
    here", which is not an error -- see the module docstring.

    A block that exists but is not a mapping raises `ValueError`: an operator
    wrote SOMETHING and handing the cascade a half-read of it would bind the
    SMM to whatever survived the misparse.
    """
    key = _DIRECTIVE_KEYS_BY_PLATFORM.get(str(platform or "").strip().lower())

    row = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()
    if row is None:
        return None
    slug = str(row[0])

    path = ASSETS_DIR / f"{slug}.yaml"
    if not path.exists():
        return None
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        return None
    # CHANNEL CADENCE, operator 2026-10-06: "increase ... to 2 posts per
    # channel per day". `channel_posts_per_week` sizes EVERY channel of the
    # asset, not only the one a platform directive block covers; it is carried
    # as `posts_per_week` so the existing prompt line and `_enforce_directives`
    # bind it exactly as they bind the Facebook directive.
    # A mapping sizes each platform's calendar separately, and it has to:
    # one item publishes to EVERY channel whose platform supports its format
    # (`ops.publish_tick._targets_for`), so what a channel RECEIVES is the sum
    # of every channel's calendar for the shared formats, not its own.
    cadence = parsed.get("channel_posts_per_week")
    if isinstance(cadence, dict):
        cadence = cadence.get(str(platform or "").strip().lower())
    block = parsed.get(key) if key is not None else None
    if block is None:
        return {"posts_per_week": int(cadence)} if cadence is not None else None
    if not isinstance(block, dict):
        raise ValueError(
            f"{path.name}:{key} is {type(block).__name__}, not a mapping. An "
            f"operator wrote a directives block this reader cannot represent, "
            f"and binding the cascade to a misparse would execute directives "
            f"nobody gave."
        )
    out = dict(block)
    if cadence is not None:
        out["posts_per_week"] = int(cadence)
    return out


def lane_mix_for(conn: Any, *, asset_id: int) -> dict[str, float] | None:
    """
    The operator's target split between the image and video lanes, or None.

    ASSET-LEVEL, not per platform, unlike `growth_directives_for`: a still is
    2 credits and a five-clip video is 50, so this is a statement about how the
    subscription is spent, and the subscription is not divided by channel.

    A PRIOR, and the caller must keep it one. The lane split is not a dial
    anywhere in this system -- it emerges from the SMM's `vocabulary.format`
    list, because the balanced design draws UNIFORMLY across whatever that list
    contains. That uniformity is load-bearing: it is what makes REQ-021's
    quarterly attribute analysis valid, and a weighted draw would spend the
    decorrelation guarantee to hit a budget number. So this value shapes the
    vocabulary the SMM composes and nothing downstream of it.

    Absence is the ordinary state and returns None. A block that exists but
    cannot be read as two non-negative shares RAISES, for
    `growth_directives_for`'s reason: an operator wrote something, and binding
    the cascade to half of it executes a directive nobody gave.
    """
    row = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()
    if row is None:
        return None
    path = ASSETS_DIR / f"{str(row[0])}.yaml"
    if not path.exists():
        return None
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        return None
    block = parsed.get("lane_mix")
    if block is None:
        return None
    if not isinstance(block, dict):
        raise ValueError(
            f"{path.name}:lane_mix is {type(block).__name__}, not a mapping "
            f"of lane name to share."
        )
    mix: dict[str, float] = {}
    for lane in ("image", "video"):
        if lane not in block:
            raise ValueError(
                f"{path.name}:lane_mix is missing {lane!r}. Both lanes must be "
                f"named -- a half-stated split leaves the remainder to be "
                f"guessed, and the guess is what the operator was avoiding."
            )
        try:
            share = float(block[lane])
        except (TypeError, ValueError):
            raise ValueError(
                f"{path.name}:lane_mix.{lane} is {block[lane]!r}, not a number."
            ) from None
        if share < 0:
            raise ValueError(
                f"{path.name}:lane_mix.{lane} is {share}, which is negative."
            )
        mix[lane] = share
    if sum(mix.values()) <= 0:
        raise ValueError(
            f"{path.name}:lane_mix sums to {sum(mix.values())}, so it names no "
            f"split at all."
        )
    return mix


#: The identity keys `identity_for` lifts out of the asset record, in the order
#: they reach the prompt. A closed list, not "everything in the file": the
#: record also holds attribution ids, budget caps, competitor handles and
#: jurisdiction blocklists, none of which tell a strategy model what the
#: product IS, and all of which would cost prompt bytes at every level of the
#: cascade.
#:
#: `never_say` is deliberately ABSENT. It is a term blocklist enforced at COPY
#: time by `generation/compliance.py`, where the words it forbids actually get
#: written; carrying its full text through four cascade levels would spend
#: bytes at every one of them to restate a rule that binds somewhere else.
#: `topics_off_limits` IS here, because it binds at exactly this level -- the
#: SMM chooses `vocabulary.topic_cluster`, and a cluster naming an off-limits
#: topic is a bad strategy rather than a bad sentence.
_IDENTITY_KEYS: tuple[str, ...] = (
    "name",
    "vertical",
    "goal",
    "audience",
    "voice",
    "content_pillars",
    "topics_off_limits",
    # HOW THIS ASSET'S POSTS ARE MADE, when the operator has settled on a
    # form. Added 2026-09-24, after ClickBid's hook-and-screenshot treatment
    # was tested across twenty-four posts and approved: "after seeing
    # treatments work i approve it ... so the new posts after test campaign and
    # rescheduled ones will be according to this strategy".
    #
    # HERE RATHER THAN IN `*_growth_directives`, and the distinction is real.
    # Growth directives are keyed BY PLATFORM (`_DIRECTIVE_KEYS_BY_PLATFORM`
    # maps facebook only) and carry algorithm tactics under test. A creative
    # treatment is neither: it is the same on every platform, it is not a
    # hypothesis about a feed, and it is part of what the asset IS -- so it
    # belongs with the pillars and the voice, which every level of the cascade
    # already reads.
    #
    # OPTIONAL like the rest of this block. An asset whose operator has not
    # settled on a form simply has no key, and the cascade writes strategy the
    # way it always did.
    "creative_treatment",
)


def identity_for(conn: Any, *, asset_id: int) -> dict[str, Any] | None:
    """
    What the asset IS -- name, vertical, goal, audience, voice, pillars, and
    the topics it may not touch -- or None when the record cannot be read.

    WHY THIS EXISTS, dated 2026-09-14. Until this reader, the strategy cascade
    read almost nothing from the asset record: `growth_directives_for` and
    `lane_mix_for`, two optional operator blocks, and nothing else. `vertical`,
    `audience`, `content_pillars`, `voice` and `goal` were read by
    `generation/` at copy time and by NOTHING in `strategy/`. So the CMO and
    the SMM were never told what the asset was, and when a second asset
    arrived they produced strategy for the only product the system had ever
    had: Word Match, a WORD game, got channel tactics instructing captions to
    "name the exact cards shown in the image, using rank plus a bare suit
    symbol". There are no cards in Word Match. The model was not wrong so much
    as unasked -- it had a portfolio strategy, a platform catalogue and no
    subject.

    SHAPE-TOLERANT ON PURPOSE, and this is the one design point worth
    defending. `audience` is a plain string in `word-match.yaml` and a nested
    mapping in `ginrummysuper.yaml`; `content_pillars` carries `what`/`why` in
    one and `name`/`desc`/`target_mix` in the other. Both are correct records
    written by operators at different times, and normalising them here would
    mean inventing a schema that neither file was written against and dropping
    whatever did not fit. Every value is passed through VERBATIM and rendered
    as JSON data for a model to read -- the consumer of this is a language
    model, which is the one consumer that does not need the shape regularised.

    Returns None for every absence -- no asset row, no YAML file, a file that
    is not a mapping, or a file holding none of `_IDENTITY_KEYS`. None is NOT
    treated as the ordinary state the way `growth_directives_for`'s is:
    `strategy.cascade.identity_block` renders an explicit "no brand record"
    region for it rather than an empty string, because an asset that cannot
    say what it is is a defect, and a silently empty region is precisely how
    the 09-14 contamination stayed invisible.
    """
    row = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()
    if row is None:
        return None
    slug = str(row[0])

    path = ASSETS_DIR / f"{slug}.yaml"
    if not path.exists():
        return None
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        return None

    identity: dict[str, Any] = {"slug": slug}
    for key in _IDENTITY_KEYS:
        value = parsed.get(key)
        if value is not None:
            identity[key] = value
    # `slug` alone is not an identity -- it is the key we looked the file up
    # by. A record that carries nothing else has told the cascade nothing.
    if len(identity) == 1:
        return None
    return identity


def research_terms_for(conn: Any, *, asset_id: int) -> list[str] | None:
    """
    The search terms THIS asset's research corroborates against, or None.

    WHY THIS EXISTS, 2026-09-16, and it is the 09-14 contamination again in a
    third place. `orchestrator.stages.research_stage.DEFAULT_TRENDS_TERMS` was
    a MODULE CONSTANT -- `("gin rummy", "card games", "rummy")` -- seeded from
    `ginrummysuper.yaml` and applied to every asset the research tick drives.
    Running the tick for both assets on 2026-09-16 printed the proof twice:

        research source unavailable: google_trends:gin rummy
        research source unavailable: google_trends:card games
        research source unavailable: google_trends:rummy

    -- once for gin rummy, and once for word-match, a WORD game.

    HARMLESS TODAY AND NOT TOMORROW, which is the only reason it survived
    review this long. `research/trends.py`'s egress gate refuses without a
    residential proxy, so all three terms currently degrade to honest skips and
    nothing is actually queried. The moment competitor research is switched on
    by any route, word-match starts corroborating its trends against a card
    game and the findings land in its CMO prompt as evidence.

    ABSENCE RETURNS None AND THE CALLER SKIPS, rather than falling back to
    another asset's terms. That fallback is precisely the defect: a research
    run that quietly corroborates against the wrong product produces findings
    indistinguishable from real ones. A recorded skip naming the asset is worth
    more than a confident answer about somebody else's market.

    A malformed block RAISES, for `growth_directives_for`'s reason: an operator
    wrote something and binding research to a misparse queries terms nobody
    chose.
    """
    row = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()
    if row is None:
        return None
    path = ASSETS_DIR / f"{str(row[0])}.yaml"
    if not path.exists():
        return None
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        return None
    block = parsed.get("research_terms")
    if block is None:
        return None
    if not isinstance(block, (list, tuple)):
        raise ValueError(
            f"{path.name}:research_terms is {type(block).__name__}, not a list "
            f"of search terms. A string here would be spelled out one letter "
            f"per term -- the shape bug that put 807 bullet points in a copy "
            f"prompt on 2026-09-14."
        )
    terms = [str(t).strip() for t in block if str(t).strip()]
    return terms or None


def research_industry_id_for(conn: Any, *, asset_id: int) -> int | None:
    """
    The TikTok Creative Center industry THIS asset's trend feed is narrowed to.

    WHY THIS EXISTS, 2026-09-17, and it is the 09-14 contamination in a fourth
    place -- the one `research/creative_center.py` predicted in a comment and
    then did not build. That comment read "PER-ASSET FROM THE RECORD when an
    asset declares `research_industry_id`", which described a reader that
    existed nowhere. `research_stage` called `snapshot_trends(conn)` with no
    argument, so `GAMES_INDUSTRY_ID` applied to every asset unconditionally.

    Both assets in the portfolio today are mobile games, so nobody could see
    it. ClickBid is NOT a game, and would have silently drawn the Games
    hashtag feed as its research input -- findings indistinguishable from real
    ones, in the wrong market, landing in its CMO prompt as evidence. That is
    `research_terms_for`'s failure mode exactly, and this is its answer.

    ABSENCE RETURNS None AND THE CALLER RECORDS A SKIP. Not a fallback to
    Games: an unfiltered feed returns the three most popular hashtags on all
    of TikTok (the `#dollyparton` result b2f1606 fixed), and a Games feed for
    a non-game asset is the bug being closed. A named refusal is the only
    honest third option.

    A NON-INT RAISES, and this is not defensive coding -- it is the exact trap
    `GAMES_INDUSTRY_ID` documents. The REQUEST field `industryID` is an int;
    passing the string "25000000000" returns
    `HTTP 400 {"code":"InvalidRequest", ... expected int, actual value:
    25000000000 (string)}`, which raises `CreativeCenterUnavailable` and takes
    the one working research source dark. YAML writes an unquoted 25000000000
    as an int and a quoted "25000000000" as a str, so the difference is one
    pair of quotes in an operator's record. A bool is refused too: `bool` is a
    subclass of `int` in Python, and `industryID: true` is not an industry.
    """
    row = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()
    if row is None:
        return None
    path = ASSETS_DIR / f"{str(row[0])}.yaml"
    if not path.exists():
        return None
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        return None
    value = parsed.get("research_industry_id")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"{path.name}:research_industry_id is {type(value).__name__}, not "
            f"an int. The Creative Center REQUEST field `industryID` is an "
            f"int and refuses anything else with HTTP 400 -- a quoted "
            f'"25000000000" in the record takes the whole source dark. '
            f"Write it unquoted."
        )
    return value
