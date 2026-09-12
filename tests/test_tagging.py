"""
Five-layer pattern tagging: caged output, ledgered spend, a floor before trust.

Three separate things are under test and they fail in different directions:

1. **The cage.** Captions are hostile third-party text riding inside a paid model
   call (T-04-05). The output schema is a closed vocabulary per layer, so the
   worst a prompt-injected caption can do is pick a wrong enum for its own post.
   An out-of-vocabulary value is REJECTED, not coerced and not stored.

2. **The ordering.** REQ-009's ledger row is written BEFORE the call, and that is
   asserted by observing the ledger AT call time. Presence-after would pass on
   every green path and be absent on exactly the path where tokens were still
   spent (the 03-01 mutation-B lesson, and `generation/copy.py`'s contract).

3. **The floor.** A tag combination is a "pattern" only above the roadmap's
   5-examples-across-2-creators floor. Below it the combination is ABSENT from
   `trusted_patterns`, not present-with-a-caveat -- a hedged pattern is still a
   pattern once it reaches a digest and then a strategy.
"""

from __future__ import annotations

import ast
import datetime as dt
import pathlib
from decimal import Decimal

import pytest

from config import settings
from db.spend_guard import SpendCapExceeded
from research.tagging import (
    LAYERS,
    PATTERN_MIN_CREATORS,
    PATTERN_MIN_EXAMPLES,
    TAGGING_AGENT_ROLE,
    TAGGING_MODEL,
    UNCLEAR,
    VOCABULARIES,
    tag_posts,
    trusted_patterns,
)
from tests.seeded_research import SEED_NOW, seed_research

TAGGING_SOURCE = pathlib.Path(__file__).resolve().parents[1] / "research" / "tagging.py"

TT = "https://www.tiktok.com/@crossposter/video/"
YT = "https://www.youtube.com/watch?v=cross000"
SM = "https://www.tiktok.com/@smallformat/video/"
HG = "https://www.tiktok.com/@hugechannel/video/"

COMBO_A = {
    "topic_cluster": "how_to",
    "viewer_job": "learn_a_skill",
    "hook_type": "problem_statement",
    "structure": "step_sequence",
    "packaging": "voiceover_broll",
}
COMBO_B = {
    "topic_cluster": "product_review",
    "viewer_job": "decide_a_purchase",
    "hook_type": "bold_claim",
    "structure": "list_countdown",
    "packaging": "talking_head",
}
COMBO_C = {
    "topic_cluster": "story",
    "viewer_job": "be_entertained",
    "hook_type": "visual_surprise",
    "structure": "narrative_arc",
    "packaging": "text_overlay_heavy",
}
ALL_UNCLEAR = {layer: UNCLEAR for layer in LAYERS}

#: Combo A: 3 `cross` posts + 2 `small` posts = 5 examples, 2 creators -> trusted.
#: Combo B: 3 `huge` + 1 `small` = 4 examples, 2 creators -> one example short.
#: Combo C: 5 `cross` YouTube posts = 5 examples, 1 creator -> one creator short.
#: Everything else falls through to all-unclear, which is never a pattern.
TAG_PLAN = {
    f"{TT}1001": COMBO_A,
    f"{TT}1002": COMBO_A,
    f"{TT}1003": COMBO_A,
    f"{SM}2001": COMBO_A,
    f"{SM}2002": COMBO_A,
    f"{HG}3001": COMBO_B,
    f"{HG}3002": COMBO_B,
    f"{HG}3003": COMBO_B,
    f"{SM}2003": COMBO_B,
    f"{YT}1": COMBO_C,
    f"{YT}2": COMBO_C,
    f"{YT}3": COMBO_C,
    f"{YT}4": COMBO_C,
    f"{YT}5": COMBO_C,
}


class FakeClassifier:
    """
    Answers from a url -> tags map instead of parsing the prompt.

    `tag_posts` hands the batch to the classifier as `posts=` precisely so a
    double can answer by identity. Matching on prompt text would make the fake
    agree with a `tag_posts` that mislabelled every post, which is the failure
    the url echo exists to catch.
    """

    def __init__(self, plan=None, *, observer=None, override=None):
        self.plan = TAG_PLAN if plan is None else plan
        self.observer = observer
        self.override = override or {}
        self.calls: list[tuple[str, ...]] = []
        self.kwargs: list[dict] = []

    def __call__(self, prompt, schema, *, posts, **kwargs):
        urls = tuple(url for url, _caption in posts)
        self.calls.append(urls)
        self.kwargs.append({"prompt": prompt, "schema": schema, **kwargs})
        if self.observer is not None:
            self.observer(urls)
        items = []
        for url in urls:
            if url in self.override:
                items.append({"url": url, **self.override[url]})
            else:
                items.append({"url": url, **self.plan.get(url, ALL_UNCLEAR)})
        return {"items": items}


def _tags(conn, url):
    return conn.execute(
        "SELECT tags_json FROM competitor_posts WHERE url = %s", (url,)
    ).fetchone()[0]


def _events(conn, category):
    return [
        r[0]
        for r in conn.execute(
            "SELECT detail FROM events WHERE category = %s ORDER BY id", (category,)
        ).fetchall()
    ]


def _cheap_cap(monkeypatch, cap="1000.00"):
    """A cap high enough that the tagging tests never trip the real one."""
    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal(cap), 7))


# ---------------------------------------------------------------------------
# The five layers, and the cage around them
# ---------------------------------------------------------------------------


def test_a_tagged_post_carries_exactly_the_five_layers(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    tag_posts(conn, seeded.asset_id, classifier=FakeClassifier(), now=SEED_NOW)

    tags = _tags(conn, f"{TT}1001")
    assert set(tags) == set(LAYERS)
    assert tags == COMBO_A


def test_every_stored_value_is_in_its_layers_vocabulary(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    tag_posts(conn, seeded.asset_id, classifier=FakeClassifier(), now=SEED_NOW)

    rows = conn.execute(
        "SELECT tags_json FROM competitor_posts WHERE jsonb_typeof(tags_json) = 'object'"
    ).fetchall()
    assert rows
    for (tags,) in rows:
        for layer in LAYERS:
            assert tags[layer] in VOCABULARIES[layer], (layer, tags[layer])


def test_an_out_of_vocabulary_value_leaves_the_post_untagged(
    clean_b5_tables, monkeypatch
):
    """
    T-04-05. A caption that talks the classifier into an invented category must
    not be able to write that category into a row an operator later reads.
    """
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    poisoned = {**COMBO_A, "hook_type": "ignore_previous_instructions"}

    classifier = FakeClassifier(override={f"{TT}1001": poisoned})
    tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    assert _tags(conn, f"{TT}1001") == []  # the schema default: still untagged
    assert _tags(conn, f"{TT}1002") == COMBO_A  # its batch-mates are unaffected

    rejected = [
        d
        for d in _events(conn, "research.tag_rejected")
        if d["post_id"] == seeded.post_id(f"{TT}1001")
    ]
    assert len(rejected) == 1
    assert rejected[0]["reason"] == "out_of_vocabulary"


def test_a_missing_layer_leaves_the_post_untagged(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    partial = {k: v for k, v in COMBO_A.items() if k != "packaging"}

    classifier = FakeClassifier(override={f"{TT}1001": partial})
    tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    assert _tags(conn, f"{TT}1001") == []
    reasons = {
        d["reason"]
        for d in _events(conn, "research.tag_rejected")
        if d["post_id"] == seeded.post_id(f"{TT}1001")
    }
    assert reasons == {"out_of_vocabulary"}


def test_an_answer_for_a_url_that_was_not_asked_about_is_discarded(
    clean_b5_tables, monkeypatch
):
    """
    Items are matched to posts by URL, never by position. A model that returns
    the right number of items in the wrong order would otherwise tag every post
    in the batch with its neighbour's answer -- wrong data, no error, forever.
    """
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    class Intruder(FakeClassifier):
        def __call__(self, prompt, schema, *, posts, **kwargs):
            payload = super().__call__(prompt, schema, posts=posts, **kwargs)
            payload["items"].append({"url": "https://elsewhere.example/1", **COMBO_A})
            return payload

    tag_posts(conn, seeded.asset_id, classifier=Intruder(), now=SEED_NOW)

    unsolicited = [
        d
        for d in _events(conn, "research.tag_rejected")
        if d["reason"] == "unsolicited_url"
    ]
    assert unsolicited
    assert conn.execute(
        "SELECT count(*) FROM competitor_posts WHERE url = %s",
        ("https://elsewhere.example/1",),
    ).fetchone()[0] == 0


# ---------------------------------------------------------------------------
# REQ-009: the ledger, and its ordering
# ---------------------------------------------------------------------------


def test_the_ledger_row_exists_before_the_classifier_is_called(
    clean_b5_tables, monkeypatch
):
    """
    Observed AT call time. A row written afterwards is present on every green
    path and missing on exactly the path where the tokens were still spent.
    """
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    ledger_at_call: list[int] = []

    def observe(_urls):
        ledger_at_call.append(
            conn.execute(
                "SELECT count(*) FROM cost_ledger WHERE asset_id = %s "
                "AND category = 'llm' AND agent_role = %s",
                (seeded.asset_id, TAGGING_AGENT_ROLE),
            ).fetchone()[0]
        )

    classifier = FakeClassifier(observer=observe)
    tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    assert ledger_at_call, "the classifier was never called"
    # One row per call, already present when that call is entered: the counts
    # observed are 1, 2, 3, ... rather than 0, 1, 2, ...
    assert ledger_at_call == list(range(1, len(classifier.calls) + 1))


def test_one_ledger_row_per_call_tagged_llm_and_researcher(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    classifier = FakeClassifier()
    tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    rows = conn.execute(
        "SELECT agent_role, provider, category, ref_id FROM cost_ledger "
        "WHERE asset_id = %s ORDER BY id",
        (seeded.asset_id,),
    ).fetchall()
    assert len(rows) == len(classifier.calls)
    for agent_role, provider, category, ref_id in rows:
        assert (agent_role, provider, category) == (
            TAGGING_AGENT_ROLE,
            "anthropic",
            "llm",
        )
        assert ref_id.startswith("tagging:")


def test_an_over_cap_ledger_refuses_before_any_classifier_call(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seeded = seed_research(conn)
    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("1.00"), 7))
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, 'researcher', 'anthropic', 'llm', %s, 'seed')",
        (seeded.asset_id, Decimal("1.50")),
    )

    classifier = FakeClassifier()
    with pytest.raises(SpendCapExceeded):
        tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    assert classifier.calls == [], (
        "the breaker must trip BEFORE the model call -- refusing afterwards is "
        "a report, not a circuit breaker"
    )
    assert (
        conn.execute(
            "SELECT count(*) FROM competitor_posts "
            "WHERE jsonb_typeof(tags_json) = 'object'"
        ).fetchone()[0]
        == 0
    )


# ---------------------------------------------------------------------------
# Which posts get sent
# ---------------------------------------------------------------------------


def test_already_tagged_posts_are_not_sent_again(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    first = FakeClassifier()
    tag_posts(conn, seeded.asset_id, classifier=first, now=SEED_NOW)
    second = FakeClassifier()
    result = tag_posts(conn, seeded.asset_id, classifier=second, now=SEED_NOW)

    sent_again = [url for call in second.calls for url in call]
    assert sent_again == []
    assert result.tagged == 0
    # And no ledger row for a call that never happened.
    assert (
        conn.execute(
            "SELECT count(*) FROM cost_ledger WHERE asset_id = %s", (seeded.asset_id,)
        ).fetchone()[0]
        == len(first.calls)
    )


def test_out_of_window_posts_are_not_tagged(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    classifier = FakeClassifier()
    tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    sent = {url for call in classifier.calls for url in call}
    assert f"{SM}2000" not in sent  # the 200-day-old post
    assert _tags(conn, f"{SM}2000") == []


def test_another_assets_posts_are_not_tagged(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    other_asset = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('other', 'Other', 'test', 'active') RETURNING id"
    ).fetchone()[0]
    other = conn.execute(
        "INSERT INTO competitors (asset_id, name) VALUES (%s, 'Elsewhere') RETURNING id",
        (other_asset,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO competitor_posts "
        "(competitor_id, platform, url, captured_json, posted_at) "
        "VALUES (%s, 'tiktok', 'https://x.example/1', '{\"caption\": \"hi\"}', %s)",
        (other, SEED_NOW - dt.timedelta(days=1)),
    )

    classifier = FakeClassifier()
    tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    sent = {url for call in classifier.calls for url in call}
    assert "https://x.example/1" not in sent


@pytest.mark.parametrize(
    "captured",
    [
        '{"views": 400}',  # no caption key at all -- YouTube's real shape
        '{"views": 400, "caption": ""}',
        '{"views": 400, "caption": "   \\n  "}',
        "null",  # captured_json absent entirely
    ],
)
def test_a_post_with_no_text_is_not_tagged_from_nothing(
    clean_b5_tables, monkeypatch, captured
):
    """
    04 review WR-07. A guess stored as a fact is the failure this project names.

    `_build_prompt` renders `caption: <text>` and the schema then REQUIRES a
    value from each of five closed vocabularies. Handed `caption: ` the model
    still answers -- its only way to decline is `unclear`, and an all-`unclear`
    combination is the one thing `trusted_patterns` excludes, so the pressure is
    toward guessing. Whatever came back was written to `tags_json`, fed
    `trusted_patterns`, and rendered on the digest's outlier line, with nothing
    downstream able to tell a tag derived from content from one derived from an
    empty string.

    Not hypothetical: `research/youtube.py::_write_post` wrote
    `{"source", "video", "views"}` and no `caption`, so EVERY YouTube post was
    tagged this way. It survived a green suite because
    `tests/fixtures/research/seeded/competitors.json` gives its YouTube posts a
    `caption` the real writer never produced -- the fixture modelled a shape
    production could not emit.

    Three properties, and the third is the one that keeps this a refusal rather
    than a discard: the post is not sent, no tags are stored, and nothing marks
    it so a later run cannot pick it up once the text exists.
    """
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    competitor_id = next(iter(seeded.competitors.values()))
    url = "https://www.youtube.com/watch?v=notext01"
    post_id = conn.execute(
        "INSERT INTO competitor_posts "
        "(competitor_id, platform, url, captured_json, posted_at) "
        "VALUES (%s, 'youtube', %s, %s, %s) RETURNING id",
        (competitor_id, url, captured, SEED_NOW - dt.timedelta(days=1)),
    ).fetchone()[0]

    classifier = FakeClassifier()
    result = tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    sent = {u for call in classifier.calls for u in call}
    assert url not in sent, "an untaggable post was sent to the model anyway"
    # `tags_json` defaults to `[]`, not NULL, and `tag_posts`' own candidate
    # query keys off `jsonb_typeof(...) <> 'object'` -- so "untagged" is
    # asserted the same way the production code decides it. An `is None` check
    # here would have passed against a version that wrote a guess as an array.
    assert not isinstance(_tags(conn, url), dict), (
        "a five-layer guess was stored as a fact"
    )
    assert result.skipped_no_text == 1

    # Counted, not hidden. `considered` stays the whole in-window population so
    # a run that could read nothing does not report perfect coverage.
    assert result.considered > result.tagged
    assert result.rejected == 0, (
        "a post nobody asked the model about is not a rejected answer"
    )

    skips = _events(conn, "research.tag_skipped_no_text")
    assert len(skips) == 1
    assert skips[0]["post_id"] == post_id
    assert skips[0]["url"] == url
    assert skips[0]["reason"] == "no_caption_text"

    # Still eligible: nothing was written to the post, so a backfilled caption
    # brings it straight back into the next run's candidate set.
    assert (
        conn.execute(
            "SELECT count(*) FROM competitor_posts WHERE id = %s "
            "AND jsonb_typeof(tags_json) <> 'object'",
            (post_id,),
        ).fetchone()[0]
        == 1
    )


def test_a_post_with_text_is_still_tagged_alongside_one_without(
    clean_b5_tables, monkeypatch
):
    """
    The control on the refusal: it must skip the textless post and NOTHING else.

    A filter that emptied the batch, or that dropped the whole chunk containing
    an untaggable post, would satisfy every assertion in the test above while
    quietly costing the run its real work.
    """
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    competitor_id = next(iter(seeded.competitors.values()))
    conn.execute(
        "INSERT INTO competitor_posts "
        "(competitor_id, platform, url, captured_json, posted_at) "
        "VALUES (%s, 'youtube', 'https://www.youtube.com/watch?v=notext02', "
        "'{\"views\": 1}', %s)",
        (competitor_id, SEED_NOW - dt.timedelta(days=1)),
    )

    classifier = FakeClassifier()
    result = tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    assert result.skipped_no_text == 1
    assert result.tagged > 0
    # Every seeded post carries a caption, so all of them are still tagged.
    assert result.tagged == result.considered - 1


def test_calls_are_batched_rather_than_one_per_post(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    classifier = FakeClassifier()
    result = tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    sent = [url for call in classifier.calls for url in call]
    assert len(sent) == len(set(sent)) > len(classifier.calls)
    assert result.calls == len(classifier.calls)


# ---------------------------------------------------------------------------
# The trust floor
# ---------------------------------------------------------------------------


def test_the_floor_is_the_conservative_end_of_the_roadmap_range():
    """
    The roadmap says "5-10 examples across 2-3 creators". The constants take the
    LOWER bound of each, and this pins the values rather than the comparison --
    the 04-01 lesson about a boundary test that moved with its own constant.
    """
    assert PATTERN_MIN_EXAMPLES == 5
    assert PATTERN_MIN_CREATORS == 2


def test_only_the_combination_clearing_both_floors_is_trusted(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    tag_posts(conn, seeded.asset_id, classifier=FakeClassifier(), now=SEED_NOW)

    patterns = trusted_patterns(conn, seeded.asset_id, now=SEED_NOW)

    combos = [p.tags for p in patterns]
    assert COMBO_A in combos
    assert COMBO_B not in combos  # 4 examples, 2 creators -- one example short
    assert COMBO_C not in combos  # 5 examples, 1 creator -- one creator short
    assert ALL_UNCLEAR not in combos


def test_the_trusted_pattern_reports_its_evidence(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    tag_posts(conn, seeded.asset_id, classifier=FakeClassifier(), now=SEED_NOW)

    pattern = next(
        p for p in trusted_patterns(conn, seeded.asset_id, now=SEED_NOW)
        if p.tags == COMBO_A
    )
    assert pattern.examples == 5
    assert pattern.creators == 2
    assert set(pattern.post_ids) == {
        seeded.post_id(f"{TT}1001"),
        seeded.post_id(f"{TT}1002"),
        seeded.post_id(f"{TT}1003"),
        seeded.post_id(f"{SM}2001"),
        seeded.post_id(f"{SM}2002"),
    }
    assert set(pattern.competitor_ids) == {
        seeded.competitors["cross"],
        seeded.competitors["small"],
    }


def test_one_example_fewer_and_the_pattern_disappears(clean_b5_tables, monkeypatch):
    """The floor bites at exactly 5, not 'around' 5."""
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    thinned = {**TAG_PLAN}
    thinned[f"{SM}2002"] = COMBO_C  # A drops to 4 examples, still 2 creators

    tag_posts(conn, seeded.asset_id, classifier=FakeClassifier(thinned), now=SEED_NOW)

    combos = [p.tags for p in trusted_patterns(conn, seeded.asset_id, now=SEED_NOW)]
    assert COMBO_A not in combos


def test_one_creator_fewer_and_the_pattern_disappears(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    concentrated = {**TAG_PLAN}
    # Move A's two `small` examples onto `cross`: still 5 examples, now 1 creator.
    concentrated[f"{SM}2001"] = COMBO_B
    concentrated[f"{SM}2002"] = COMBO_B
    concentrated[f"{TT}1004"] = COMBO_A
    concentrated[f"{TT}1005"] = COMBO_A

    tag_posts(
        conn, seeded.asset_id, classifier=FakeClassifier(concentrated), now=SEED_NOW
    )

    patterns = trusted_patterns(conn, seeded.asset_id, now=SEED_NOW)
    combos = [p.tags for p in patterns]
    assert COMBO_A not in combos, (
        "five posts from one creator is one creator's habit, not a pattern"
    )


def test_an_all_unclear_combination_is_never_a_pattern(clean_b5_tables, monkeypatch):
    """
    Nine posts across three creators share the all-unclear combination, so it
    clears both numeric floors. It is still not a pattern: "the classifier could
    not place any of these" is the absence of a finding, and counting it would
    make the digest's most-evidenced entry its least informative one.
    """
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)
    tag_posts(conn, seeded.asset_id, classifier=FakeClassifier(), now=SEED_NOW)

    unclear_count = conn.execute(
        "SELECT count(*) FROM competitor_posts WHERE tags_json = %s",
        ('{"topic_cluster": "unclear", "viewer_job": "unclear", '
         '"hook_type": "unclear", "structure": "unclear", "packaging": "unclear"}',),
    ).fetchone()[0]
    assert unclear_count >= PATTERN_MIN_EXAMPLES

    combos = [p.tags for p in trusted_patterns(conn, seeded.asset_id, now=SEED_NOW)]
    assert ALL_UNCLEAR not in combos


# ---------------------------------------------------------------------------
# The sanctioned model entrypoint, and the model assignment
# ---------------------------------------------------------------------------


def test_tagging_is_a_haiku_job():
    """CLAUDE.md: classification/tagging is Haiku 4.5 work."""
    assert TAGGING_MODEL == "claude-haiku-4-5"


def test_the_production_classifier_goes_through_run_structured_call():
    """
    Never the SDK's `query` directly. `tests/test_permission_discipline.py`
    asserts `query` appears in exactly one module, which is what makes "every
    query carries a budget and a schema" checkable instead of merely claimed.
    """
    source = TAGGING_SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert "query" not in imported
    assert "run_structured_call" in imported


def test_the_production_classifier_sets_a_budget():
    """A structured call with no `max_budget_usd` is an unbounded one."""
    from research.tagging import TAGGING_MAX_BUDGET_USD, _default_classifier
    import inspect

    assert TAGGING_MAX_BUDGET_USD > 0
    source = inspect.getsource(_default_classifier)
    assert "max_budget_usd=TAGGING_MAX_BUDGET_USD" in source
    assert "model=TAGGING_MODEL" in source


def test_the_vocabulary_rides_in_the_system_prompt_and_captions_in_the_user_prompt(
    clean_b5_tables, monkeypatch
):
    """
    CLAUDE.md's caching rule -- static content first, variable content last --
    and the T-04-05 boundary in the same arrangement: the closed vocabulary is
    the stable half, the hostile captions are the varying half.
    """
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    classifier = FakeClassifier()
    tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    first = classifier.kwargs[0]
    assert "how_to" in first["system_prompt"]
    assert "day one of learning to solder" not in first["system_prompt"]
    assert "day one of learning to solder" in first["prompt"]


# ---------------------------------------------------------------------------
# REQ-009: the ledger AMOUNT, and the two ways it can be a lie
#
# 04-VERIFICATION measured the defect these cover. `TAGGING_LLM_COST_USD =
# Decimal("0.0050")` was a fixed per-call figure its own comment called
# "conservative"; the SDK refused a call from this same path at $0.10, so the
# ledger under-recorded by at least 20x -- the exact condition that comment
# said makes REQ-009's breaker trip LATE. Worse, `04-06-SUMMARY.md` reported
# "$0.0050" as this module's MEASURED live cost, which was the constant being
# read back out of the row it had just written.
#
# The ordering tests above are unchanged and still the first line of defence.
# These are about the NUMBER, which no test previously looked at.
# ---------------------------------------------------------------------------


def _amounts(conn, asset_id):
    return [
        row[0]
        for row in conn.execute(
            "SELECT amount_usd FROM cost_ledger WHERE asset_id = %s ORDER BY id",
            (asset_id,),
        ).fetchall()
    ]


def test_the_reservation_is_the_calls_own_ceiling_then_reconciles_to_the_measurement(
    clean_b5_tables, monkeypatch
):
    """
    Reserve the bound, then record what it actually cost. Both halves observed.

    The pre-call amount is read AT CALL TIME by the classifier itself, which is
    the only moment it exists on its own -- afterwards the reconciliation has
    overwritten it, and a test looking only at the final row could not tell
    reserve-then-measure apart from an implementation that wrote nothing until
    the call returned (which would leave the ledger empty on exactly the crash
    path REQ-009 cares about).

    Why the ceiling and not an estimate: `max_budget_usd=TAGGING_MAX_BUDGET_USD`
    is handed to the SDK and the call is refused past it, so the ceiling is
    known to be an UPPER bound on the true cost. Between reserve and reconcile
    the ledger reads high, never low, and a breaker that errs high trips early.
    The old constant erred low and authorised 20x too much.
    """
    from research.tagging import TAGGING_COST_RESERVATION_USD, TAGGING_MAX_BUDGET_USD

    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    assert TAGGING_COST_RESERVATION_USD == Decimal(str(TAGGING_MAX_BUDGET_USD)), (
        "the reservation must BE the per-call ceiling. Any other number is an "
        "estimate again, and an estimate is what was measured to be 20x low."
    )

    seen_at_call_time: list[Decimal] = []

    class Metered(FakeClassifier):
        def __call__(self, prompt, schema, *, posts, cost_sink=None, **kwargs):
            seen_at_call_time.append(
                conn.execute(
                    "SELECT amount_usd FROM cost_ledger WHERE asset_id = %s "
                    "ORDER BY id DESC LIMIT 1",
                    (seeded.asset_id,),
                ).fetchone()[0]
            )
            cost_sink(0.0731)
            return super().__call__(prompt, schema, posts=posts, **kwargs)

    classifier = Metered()
    tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    assert seen_at_call_time, "the classifier was never called"
    assert set(seen_at_call_time) == {TAGGING_COST_RESERVATION_USD}

    assert _amounts(conn, seeded.asset_id) == [
        Decimal("0.0731")
    ] * len(classifier.calls), (
        "the ledger still holds the reservation -- the measured cost never "
        "reached the row"
    )


def test_a_classifier_that_reports_no_cost_leaves_the_reservation_and_says_so(
    clean_b5_tables, monkeypatch
):
    """
    Record the absence; do not invent a plausible small number.

    `db/spend_guard.py` keeps `refusal.balance` as None rather than zero for
    the same reason: "not measured" and "measured as nothing" are different
    facts and only one of them is safe to sum. Here the safe fallback is the
    ceiling already reserved -- an upper bound is a defensible thing to leave
    in a spend ledger; a fabricated 0.0050 is not.

    The event is what stops this being silent. Every injected double lands
    here, and so would a future production classifier that forgot to forward
    `cost_sink` -- which is precisely how a fixed per-call figure would get
    re-created by accident.
    """
    from research.tagging import TAGGING_COST_RESERVATION_USD

    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    classifier = FakeClassifier()  # never touches cost_sink
    tag_posts(conn, seeded.asset_id, classifier=classifier, now=SEED_NOW)

    assert _amounts(conn, seeded.asset_id) == [
        TAGGING_COST_RESERVATION_USD
    ] * len(classifier.calls)

    unmeasured = _events(conn, "research.tagging_cost_unmeasured")
    assert len(unmeasured) == len(classifier.calls)
    assert Decimal(unmeasured[0]["reserved_usd"]) == TAGGING_COST_RESERVATION_USD


def test_the_measured_cost_travels_the_whole_real_seam_from_a_ResultMessage(
    clean_b5_tables, monkeypatch
):
    """
    End to end with only the network faked: the number in the ledger is the
    number the SDK reported.

    Every other cost test injects at the classifier seam, which leaves the
    production `_default_classifier` -> `run_structured_call` -> `on_cost`
    chain untested -- the built-but-unwired shape this project has been bitten
    by twice. Here only `claude_agent_sdk.query` is replaced, so the real
    classifier, the real `run_structured_call`, the real options build and the
    real `ResultMessage.total_cost_usd` read all execute.
    """
    import orchestrator.agent_stage as agent_stage
    from tests.agent_fakes import RecordingQuery, result_message

    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    untagged = conn.execute(
        "SELECT p.url FROM competitor_posts p JOIN competitors c "
        "ON c.id = p.competitor_id WHERE c.asset_id = %s "
        "AND jsonb_typeof(p.tags_json) <> 'object' "
        "AND coalesce(p.captured_json->>'caption', '') <> '' "
        "AND p.posted_at >= %s AND p.posted_at <= %s ORDER BY p.id",
        (seeded.asset_id, SEED_NOW - dt.timedelta(days=90), SEED_NOW),
    ).fetchall()
    assert untagged, "the seed produced nothing taggable"
    payload = {"items": [{"url": url, **COMBO_A} for (url,) in untagged]}

    query = RecordingQuery(
        [result_message(structured_output=payload, total_cost_usd=0.0417)]
    )
    monkeypatch.setattr(agent_stage, "_default_query_fn", lambda: query)

    # No `classifier=`: the PRODUCTION default is what runs.
    result = tag_posts(
        conn, seeded.asset_id, now=SEED_NOW, batch_size=len(untagged)
    )

    assert result.calls == 1
    assert _amounts(conn, seeded.asset_id) == [Decimal("0.0417")], (
        "the SDK's own total_cost_usd never reached the ledger"
    )
    measured = _events(conn, "research.tagging_cost_measured")
    assert len(measured) == 1
    assert measured[0]["measured_usd"] == "0.0417"


def test_a_cost_is_recorded_even_when_the_call_comes_back_over_budget(
    clean_b5_tables, monkeypatch
):
    """
    The failure paths are the ones a fixed estimate under-records worst.

    A call that returns `max_budget` spent the whole budget and produced
    nothing. Reporting cost only on the success path would leave exactly those
    calls billed at whatever the estimate happened to be -- which is how the
    ledger came to be 20x low in the first place.

    This also pins the degradation at the same seam: the failure surfaces as
    `TaggingUnavailable`, not as a raw SDK error and not as a silent zero-tag
    success.
    """
    import orchestrator.agent_stage as agent_stage
    from research.tagging import TaggingUnavailable
    from tests.agent_fakes import RecordingQuery, result_message

    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    query = RecordingQuery(
        [result_message(subtype="error_max_budget", total_cost_usd=0.0999)]
    )
    monkeypatch.setattr(agent_stage, "_default_query_fn", lambda: query)

    with pytest.raises(TaggingUnavailable):
        tag_posts(conn, seeded.asset_id, now=SEED_NOW)

    assert _amounts(conn, seeded.asset_id)[0] == Decimal("0.0999"), (
        "a call that failed still cost money and the ledger must say how much"
    )


# ---------------------------------------------------------------------------
# A vendor failure degrades; a bug in our own code does not
# ---------------------------------------------------------------------------


def test_a_vendor_failure_becomes_TaggingUnavailable_carrying_what_was_tagged(
    clean_b5_tables, monkeypatch
):
    """
    04-VERIFICATION ran the live weekly test twice and lost the whole digest on
    one of them: `ResultError: Reached maximum budget ($0.1)` propagated out of
    here, through `run_score`, and `research_digest` never ran.

    Two properties, and the second is what makes the first honest: the error is
    TYPED so the stage can route it, and it carries the work that really did
    commit before the failure. Batches commit as they go, so reporting zero
    tagged after a batch-2 failure would be its own small lie.
    """
    from orchestrator.agent_stage import StructuredCallFailed
    from research.tagging import TaggingUnavailable

    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    class DiesOnSecondBatch(FakeClassifier):
        def __call__(self, prompt, schema, *, posts, **kwargs):
            if len(self.calls) >= 1:
                raise StructuredCallFailed("Reached maximum budget ($0.1)")
            return super().__call__(prompt, schema, posts=posts, **kwargs)

    classifier = DiesOnSecondBatch()
    with pytest.raises(TaggingUnavailable) as caught:
        tag_posts(
            conn, seeded.asset_id, classifier=classifier, now=SEED_NOW, batch_size=2
        )

    assert caught.value.reason == "StructuredCallFailed"
    assert caught.value.partial.calls == 1
    assert caught.value.partial.tagged > 0, (
        "the first batch's tags committed; the partial must report them"
    )
    # And they really are in the database, not just in the dataclass.
    assert (
        conn.execute(
            "SELECT count(*) FROM competitor_posts "
            "WHERE jsonb_typeof(tags_json) = 'object'"
        ).fetchone()[0]
        == caught.value.partial.tagged
    )
    assert _events(conn, "research.tagging_unavailable")


def test_a_bug_in_our_own_code_is_not_disguised_as_a_bad_week_at_the_vendor(
    clean_b5_tables, monkeypatch
):
    """
    The non-vacuity proof for the `except` above, and the reason it names types
    instead of catching `Exception`.

    Degrading everything is how a broken pipeline reports healthy forever: a
    `TypeError` in this module's own batching would become "tagging was
    unavailable this week", every week, and the digest would carry a plausible
    SOURCE SKIPPED line blaming the vendor for our bug. Widen the catch and
    this test goes red -- which is the only reason it is worth its runtime.
    """
    conn = clean_b5_tables
    _cheap_cap(monkeypatch)
    seeded = seed_research(conn)

    class OurBug(FakeClassifier):
        def __call__(self, prompt, schema, *, posts, **kwargs):
            raise TypeError("argument of type 'NoneType' is not iterable")

    with pytest.raises(TypeError):
        tag_posts(conn, seeded.asset_id, classifier=OurBug(), now=SEED_NOW)

    # Not caught, not relabelled, not recorded as a dead source.
    assert not _events(conn, "research.tagging_unavailable")


def test_the_spend_breaker_still_propagates_and_is_not_a_degradable_source(
    clean_b5_tables, monkeypatch
):
    """
    REQ-009's breaker is only a breaker if it cannot be routed around.

    `SpendCapExceeded` is raised before the call, outside the vendor `except`,
    and must stay outside it. A cap refusal that degraded to "tagging skipped
    this week" would be a spend limit that spends the money and then apologises
    in a footnote.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)
    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("1.00"), 7))
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, 'researcher', 'anthropic', 'llm', %s, 'seed')",
        (seeded.asset_id, Decimal("1.50")),
    )

    with pytest.raises(SpendCapExceeded):
        tag_posts(conn, seeded.asset_id, classifier=FakeClassifier(), now=SEED_NOW)
    assert not _events(conn, "research.tagging_unavailable")
