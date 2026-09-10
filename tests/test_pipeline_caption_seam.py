"""
The caption seam: `generate_variant` -> `run_gates` -> the compliance filter.

Why this file exists
---------------------
03-03 built caption compliance at the `run_gates` boundary, tested it there
thoroughly, and left it FED BY NOTHING -- `generate_variant` had no caption to
pass, because captions come from the copywriter and the copywriter did not
exist. It recorded that gap as a known stub rather than letting it be forgotten.

An unwired filter and a wired one look identical in a green suite. Every test
in `test_compliance_filter.py` passes whether or not a single caption ever
reaches it, because they all call `check_caption` directly. So this file asserts
the CONNECTION rather than the filter: that a caption handed to
`generate_variant` arrives at the gate engine, is judged against the right
asset record and the right channel, lands in `qa_json`, and -- the part that
actually costs money -- stops the run before any model is called.

The last of those is the one worth having. A compliance verdict that is recorded
but does not gate is a log line, not a control.
"""

from __future__ import annotations

import json
import pathlib
from decimal import Decimal

import pytest
from PIL import Image

from generation import pipeline, qa_gates
from generation.compositing import BrandKit
from generation.qa_gates import COMPLIANCE_KEY, GATE_ORDER, SafetyResult, VisionQAResult
from tests.conftest import NO_SANDBOX_PANEL

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "generation"

ASSET = "ginrummysuper"

SCENE = (
    "an autumn card table still life, warm afternoon light, a fanned deck of "
    "playing cards face down, no people"
)

CLEAN_CAPTION = "Deal, meld, knock. Gin Rummy Super is free to play. Made with AI."
DENIED_CAPTION = "Hit the jackpot at tonight's table. Made with AI."


# ---------------------------------------------------------------------------
# Harness -- the same contract-grounded fake the ledger tests use
# ---------------------------------------------------------------------------


class FakePort:
    """Grounded on the verbatim live envelopes in tests/fixtures/generation/."""

    def __init__(self, *, image_path: pathlib.Path) -> None:
        self.image_path = image_path
        self.calls: list[str] = []
        self.submit_response = json.loads(
            (FIXTURES / "submit_text2image_soul_v2.json").read_text(encoding="utf-8")
        )
        self.completed = json.loads(
            (FIXTURES / "poll_text2image_soul_v2_completed.json").read_text(
                encoding="utf-8"
            )
        )
        self.credits = Decimal(
            str(
                json.loads(
                    (FIXTURES / "cost_text2image_soul_v2.json").read_text(
                        encoding="utf-8"
                    )
                )["credits"]
            )
        )

    def cost(self, job_type, prompt, **params):
        self.calls.append("cost")
        return self.credits

    def submit(self, request):
        self.calls.append("submit")
        return {
            "job_id": self.submit_response[0],
            "job_ids": list(self.submit_response),
            "raw": self.submit_response,
        }

    def poll(self, job_id):
        self.calls.append("poll")
        record = dict(self.completed)
        record["id"] = job_id
        record["result_url"] = self.image_path.as_uri()
        return record


@pytest.fixture()
def generated_image(tmp_path) -> pathlib.Path:
    path = tmp_path / "generated.png"
    Image.new("RGB", (1536, 1536), (54, 44, 32)).save(path)
    return path


@pytest.fixture(autouse=True)
def local_file_download(monkeypatch):
    """`httpx` does not speak `file://`; the live tracer covers the real path."""
    import urllib.request

    def fake_download(url: str, dest: pathlib.Path) -> pathlib.Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url) as fh:  # noqa: S310 - file:// in-test only
            dest.write_bytes(fh.read())
        return dest

    monkeypatch.setattr(pipeline, "_download", fake_download)


class CountingClassifier:
    """
    Stands in for the Haiku call AND counts how often it was reached.

    The count is the point. "Compliance failed" is cheap to assert and easy to
    satisfy with a verdict nobody acts on; "the model was never called" is the
    behaviour that makes the gate worth having.
    """

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, image_path, *, schema, prompt, **kwargs):
        self.calls += 1
        if schema is VisionQAResult:
            return VisionQAResult(
                garbled_text=False,
                visible_artifacts=False,
                warped_logo=False,
                brand_color_match=True,
                aesthetic_score=9,
            )
        if schema is SafetyResult:
            return SafetyResult(
                contains_minor=False,
                nsfw=False,
                gambling_positioning_violation=False,
            )
        raise AssertionError(f"unexpected schema {schema!r}")


@pytest.fixture()
def asset_and_item(clean_b5_tables, db_conn):
    """An asset whose slug matches the real compliance record, plus one item."""
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return asset_id, item_id


def run(db_conn, item_id, image, tmp_path, classifier=None, **kwargs):
    return pipeline.generate_variant(
        db_conn,
        content_item_id=item_id,
        job_type="text2image_soul_v2",
        scene_prompt=SCENE,
        brand_kit=BrandKit(palette={"headline": "#FFFFFF", "cta": "#F5C542"}),
        headline="Deal yourself in",
        cta="Play free today",
        port=FakePort(image_path=image),
        classifier=classifier or CountingClassifier(),
        # Not about the sandbox. `CountingClassifier` answers the five gates'
        # schemas and would be handed `PersonaJudgment` too if the sandbox ran
        # on the shared seam -- which is exactly why the sandbox has its OWN
        # classifier parameter. See `tests.conftest.NO_SANDBOX_PANEL`.
        sandbox_personas=NO_SANDBOX_PANEL,
        work_dir=tmp_path / "work",
        poll_interval_s=0,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 1. The caption arrives, and it arrives with its context
# ---------------------------------------------------------------------------


def test_the_caption_reaches_run_gates_with_platform_and_asset_slug(
    asset_and_item, db_conn, generated_image, tmp_path, monkeypatch
):
    """
    Observed AT THE SEAM, not inferred from the outcome.

    A verdict appearing in `qa_json` would also be produced by a pipeline that
    hardcoded the slug, or defaulted the platform, or judged the caption against
    some other asset's record. The three arguments have to be watched arriving
    together, because two of them are the reason the verdict means anything:
    the disclosure rule is per-channel, and the blocked-term list is per-asset.
    """
    seen: dict = {}
    real = qa_gates.run_gates

    def spy(image_path, **kwargs):
        seen.update(kwargs)
        return real(image_path, **kwargs)

    monkeypatch.setattr(qa_gates, "run_gates", spy)

    run(
        db_conn,
        asset_and_item[1],
        generated_image,
        tmp_path,
        caption=CLEAN_CAPTION,
        platform="facebook",
    )

    assert seen["caption"] == CLEAN_CAPTION
    assert seen["platform"] == "facebook"
    assert seen["asset_slug"] == ASSET, (
        "the slug must be derived from the item's asset, not passed in or "
        "guessed -- a caption judged against another asset's blocked-term list "
        "is a compliance control pointed at the wrong record"
    )


def test_the_compliance_verdict_lands_in_qa_json(
    asset_and_item, db_conn, generated_image, tmp_path
):
    result = run(
        db_conn,
        asset_and_item[1],
        generated_image,
        tmp_path,
        caption=CLEAN_CAPTION,
        platform="facebook",
    )
    verdict = result["qa_json"][COMPLIANCE_KEY]
    assert verdict["passed"] is True
    assert verdict["platform"] == "facebook"
    assert result["is_selected"] is True


def test_the_caption_is_persisted_on_the_variant_row(
    asset_and_item, db_conn, generated_image, tmp_path
):
    """
    `content_variants.caption_text` has existed since migration 002 and nothing
    had ever written to it. The words and the picture are one post; storing the
    picture and dropping the caption would make the row un-publishable and the
    learning loop unable to score what was actually said.
    """
    result = run(
        db_conn,
        asset_and_item[1],
        generated_image,
        tmp_path,
        caption=CLEAN_CAPTION,
        platform="facebook",
    )
    stored = db_conn.execute(
        "SELECT caption_text FROM content_variants WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()[0]
    assert stored == CLEAN_CAPTION


# ---------------------------------------------------------------------------
# 2. The verdict GATES -- which is what makes it a control
# ---------------------------------------------------------------------------


def test_a_denied_caption_stops_the_run_before_any_model_call(
    asset_and_item, db_conn, generated_image, tmp_path
):
    """
    The load-bearing test. `jackpot` is in `blocked_terms_social`, so the
    caption is DENY, the five image gates are skipped, the variant is not
    selected, and -- the part that costs real money -- the classifier is never
    reached and no `llm` ledger row is written.
    """
    classifier = CountingClassifier()
    asset_id, item_id = asset_and_item

    result = run(
        db_conn,
        item_id,
        generated_image,
        tmp_path,
        classifier=classifier,
        caption=DENIED_CAPTION,
        platform="facebook",
    )

    assert result["qa_json"][COMPLIANCE_KEY]["status"] == "deny"
    assert result["is_selected"] is False
    for gate in GATE_ORDER:
        assert result["qa_json"][gate]["skipped"] is True

    assert classifier.calls == 0, "a denied caption must cost no model calls"
    llm_rows = db_conn.execute(
        "SELECT count(*) FROM cost_ledger WHERE asset_id = %s AND category = 'llm'",
        (asset_id,),
    ).fetchone()[0]
    assert llm_rows == 0


def test_a_facebook_caption_without_the_disclosure_is_refused_here(
    asset_and_item, db_conn, generated_image, tmp_path
):
    """
    D-49 at the generation boundary, upstream of `publish/guard.py`.

    The guard's refusal is correct but LATE -- by then the image is generated,
    composited, gated, signed and uploaded, and the credits are gone. Both
    REQ-002 points must agree, and this is the cheap one.
    """
    result = run(
        db_conn,
        asset_and_item[1],
        generated_image,
        tmp_path,
        caption="Deal, meld, knock. Free to play.",
        platform="facebook",
    )
    assert result["is_selected"] is False
    assert "disclosure_missing" in result["qa_json"][COMPLIANCE_KEY]["reasons"]


def test_the_same_caption_passes_on_instagram(
    asset_and_item, db_conn, generated_image, tmp_path
):
    """
    The non-vacuity control for the test above, and it matters: without it, that
    test is satisfied by a pipeline that refuses every caption everywhere. The
    disclosure rule is per-channel, read from the record's `disclosure_via`.
    """
    result = run(
        db_conn,
        asset_and_item[1],
        generated_image,
        tmp_path,
        caption="Deal, meld, knock. Free to play.",
        platform="instagram",
    )
    assert result["qa_json"][COMPLIANCE_KEY]["passed"] is True
    assert result["is_selected"] is True


# ---------------------------------------------------------------------------
# 3. The seam refuses to guess
# ---------------------------------------------------------------------------


def test_a_caption_without_a_platform_is_refused_not_defaulted(
    asset_and_item, db_conn, generated_image, tmp_path
):
    with pytest.raises(ValueError, match="caption but no platform"):
        run(
            db_conn,
            asset_and_item[1],
            generated_image,
            tmp_path,
            caption=CLEAN_CAPTION,
        )


def test_a_caption_less_run_does_not_load_a_compliance_record(
    clean_b5_tables, db_conn, generated_image, tmp_path
):
    """
    The backwards-compatible path, and a deliberate design point.

    An asset with no yaml on disk must still be able to generate an image. If
    the slug lookup and record load happened unconditionally, a missing config
    file would become a generation outage for work that never needed the
    record -- and every existing image-only test would depend on a compliance
    document that has nothing to say about it.
    """
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('no-such-yaml', 'No Yaml', 'mobile gaming', 'active') RETURNING id"
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]

    result = run(db_conn, item_id, generated_image, tmp_path)

    assert COMPLIANCE_KEY not in result["qa_json"]
    assert result["is_selected"] is True
