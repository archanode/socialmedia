"""
REQ-009 at the generation call sites: the ledger row precedes the platform call.

This is the phase's carry-in from REQUIREMENTS' own "REQ-009 status detail":
`db/spend_guard.py` sums `cost_ledger` and refuses past the cap, and it does
that perfectly over whatever rows exist. **The guard fails open on a call site
that never writes a row** -- it sums correctly to a number that is wrong, and
nothing anywhere notices. So each phase that spends money has to carry a test
proving its own call sites write the ledger.

ORDER, not just presence
-------------------------
`test_the_ledger_row_is_written_before_the_platform_call` is the one that
matters. A row written after a successful submit satisfies "a row exists" on
every green path and vanishes on exactly the path where the money was still
spent -- a crash between the platform call and the local write. That is the same
shape as REQ-001's double-post hazard, which this project already solved with an
outbox precisely because after-the-fact recording is not recording.

The fake port records the wall-clock ordering of what it was asked to do, and
the test asserts the ledger row existed before `submit` was entered. Presence
alone would pass with the write moved after; the ordering assertion would not.
"""

from __future__ import annotations

import json
import pathlib
from decimal import Decimal

import pytest
from PIL import Image

from config import settings
from db.spend_guard import SpendCapExceeded
from generation import pipeline
from generation.briefs import GenerationBriefRefused
from generation.compositing import BrandKit
from generation.qa_gates import SafetyResult, VisionQAResult
from tests.conftest import NO_SANDBOX_PANEL

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "generation"

SCENE = (
    "an autumn card table still life, warm afternoon light, a fanned deck of "
    "playing cards face down, no people"
)


def fixture_kit() -> BrandKit:
    return BrandKit(
        logo_path=FIXTURES / "fixture_logo.png",
        palette={"headline": "#FFFFFF", "cta": "#F5C542"},
    )


class FakePort:
    """
    A `GenerationPort` grounded on the VERBATIM live envelopes.

    Response shapes come from `tests/fixtures/generation/`, captured from real
    `hf.exe --json` stdout, not composed here. That distinction is the whole
    reason those fixtures exist -- WINDOWS #4 is this project's ledger entry
    for a fake whose shape was invented, and it cost a live incident.

    `calls` records what happened and in what order, which is what lets the
    ordering assertions below be about ordering rather than about presence.
    """

    def __init__(self, *, image_path: pathlib.Path, observer=None) -> None:
        self.image_path = image_path
        self.calls: list[str] = []
        self.observer = observer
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

    def cost(self, job_type: str, prompt: str, **params) -> Decimal:
        self.calls.append("cost")
        return self.credits

    def submit(self, request: dict) -> dict:
        self.calls.append("submit")
        if self.observer is not None:
            self.observer("submit")
        return {
            "job_id": self.submit_response[0],
            "job_ids": list(self.submit_response),
            "raw": self.submit_response,
        }

    def poll(self, job_id: str) -> dict:
        self.calls.append("poll")
        record = dict(self.completed)
        record["id"] = job_id
        # Point the result at a local file so the pipeline's download step has
        # something real to fetch without a network call.
        record["result_url"] = self.image_path.as_uri()
        return record


@pytest.fixture()
def generated_image(tmp_path) -> pathlib.Path:
    """A 1:1, in-bounds image so the spec gate passes on the composite."""
    path = tmp_path / "generated.png"
    Image.new("RGB", (1536, 1536), (54, 44, 32)).save(path)
    return path


@pytest.fixture(autouse=True)
def local_file_download(monkeypatch):
    """
    Teach the pipeline's downloader to read a `file://` URL.

    `httpx` does not speak `file://`, and standing up an HTTP server to move
    bytes the test already has on disk would add a moving part that can fail
    for reasons unrelated to anything under test. The production path is
    exercised for real by the live tracer.
    """
    import urllib.request

    def fake_download(url: str, dest: pathlib.Path) -> pathlib.Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url) as fh:  # noqa: S310 - file:// in-test only
            dest.write_bytes(fh.read())
        return dest

    monkeypatch.setattr(pipeline, "_download", fake_download)


def passing_classifier(image_path, *, prompt, schema):
    if schema is VisionQAResult:
        return VisionQAResult(
            garbled_text=False,
            visible_artifacts=False,
            warped_logo=False,
            brand_color_match=True,
            aesthetic_score=8,
        )
    return SafetyResult(
        contains_minor=False, nsfw=False, gambling_positioning_violation=False
    )


def seed_asset_and_item(conn) -> tuple[int, int]:
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('ledger-asset', 'Ledger Asset', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return asset_id, item_id


def run_pipeline(conn, item_id, generated_image, tmp_path, port, **kwargs):
    return pipeline.generate_variant(
        conn,
        content_item_id=item_id,
        job_type="text2image_soul_v2",
        scene_prompt=SCENE,
        brand_kit=fixture_kit(),
        headline="Deal yourself in",
        cta="Free on the App Store",
        port=port,
        # Default to the passing classifier, but let a caller override it --
        # `kwargs.pop` here (evaluated before the `**kwargs` splat below) is what
        # lets a test drive a failing/cost-reporting classifier without handing
        # `generate_variant` the argument twice.
        classifier=kwargs.pop("classifier", passing_classifier),
        # This module counts LEDGER ROWS. The sandbox writes one per persona, so
        # a real panel here would add fifteen `llm` rows to every assertion in
        # the file about generation spend -- and make fifteen live calls doing
        # it. The sandbox's own ledger discipline is proven in
        # `tests/test_sandbox_gates.py` and measured in
        # `tests/test_sandbox_cost_ledger.py`.
        sandbox_personas=NO_SANDBOX_PANEL,
        work_dir=tmp_path / "work",
        poll_interval_s=0,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# The ordering assertion
# ---------------------------------------------------------------------------


def test_the_ledger_row_is_written_before_the_platform_call(
    clean_b5_tables, generated_image, tmp_path
):
    """
    The row must EXIST at the moment `submit` is entered, not afterwards.

    Mutation-verified: moving the `cost_ledger` INSERT in
    `generation/pipeline.py` to after `port.submit(...)` turns this red while
    leaving every presence-only assertion green.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)

    ledger_at_submit: list[int] = []

    def observe(event: str) -> None:
        if event == "submit":
            ledger_at_submit.append(
                conn.execute(
                    "SELECT count(*) FROM cost_ledger "
                    "WHERE asset_id = %s AND category = 'generation'",
                    (asset_id,),
                ).fetchone()[0]
            )

    port = FakePort(image_path=generated_image, observer=observe)
    run_pipeline(conn, item_id, generated_image, tmp_path, port)

    assert ledger_at_submit == [1], (
        "the generation cost_ledger row must already exist when submit() is "
        "entered. Written afterwards, it is present on every green path and "
        "absent on exactly the path where the credits were still spent."
    )


def test_the_price_comes_from_the_dry_run_before_the_submit(
    clean_b5_tables, generated_image, tmp_path
):
    """`cost` precedes `submit`. Pricing after the fact is not a pre-flight."""
    conn = clean_b5_tables
    _, item_id = seed_asset_and_item(conn)
    port = FakePort(image_path=generated_image)
    run_pipeline(conn, item_id, generated_image, tmp_path, port)
    assert port.calls.index("cost") < port.calls.index("submit")


# ---------------------------------------------------------------------------
# The amount
# ---------------------------------------------------------------------------


def test_the_amount_is_credits_times_the_rate_as_exact_decimal(
    clean_b5_tables, generated_image, tmp_path
):
    """
    Decimal throughout. Never float.

    `cost_ledger.amount_usd` is NUMERIC(10,4) and the schema refuses DOUBLE
    PRECISION there for a stated reason: this column is summed over thousands
    of rows and compared against a threshold that decides whether the system
    may keep spending. Binary float error accumulates in exactly that
    operation, so a float anywhere upstream defeats the column's choice.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)
    port = FakePort(image_path=generated_image)
    result = run_pipeline(conn, item_id, generated_image, tmp_path, port)

    rate = settings.get_higgsfield_credit_usd_rate()
    expected = (port.credits * rate).quantize(Decimal("0.0001"))

    amount = conn.execute(
        "SELECT amount_usd FROM cost_ledger "
        "WHERE asset_id = %s AND category = 'generation'",
        (asset_id,),
    ).fetchone()[0]

    assert isinstance(amount, Decimal)
    assert amount == expected
    assert result["cost_usd"] == expected
    assert not isinstance(result["credits"], float)


def test_raw_credits_survive_verbatim_so_the_rate_stays_reversible(
    clean_b5_tables, generated_image, tmp_path
):
    """
    The credit -> USD rate is UNRATIFIED (03-RESEARCH Open Question 1).

    Credits are a sunk subscription resource, so whether a generation's true
    marginal cost is the derived USD figure, $0, or something needing its own
    column is an operator governance call that plan 03-06 puts in front of the
    operator. Storing only the derived dollars would make that decision
    unactionable on history -- you cannot recover credits from dollars once the
    rate is the only thing you kept. Storing the credits keeps every past row
    recomputable without re-running a single generation.
    """
    conn = clean_b5_tables
    _, item_id = seed_asset_and_item(conn)
    port = FakePort(image_path=generated_image)
    result = run_pipeline(conn, item_id, generated_image, tmp_path, port)

    request_json = conn.execute(
        "SELECT request_json FROM generation_jobs WHERE id = %s",
        (result["generation_job_id"],),
    ).fetchone()[0]

    cost = request_json["cost"]
    assert Decimal(cost["credits"]) == port.credits
    assert Decimal(cost["rate_used"]) == settings.get_higgsfield_credit_usd_rate()
    assert cost["rate_ratified"] is False, (
        "the rate must be recorded as unratified until 03-06's operator "
        "decision -- a flag that silently flips to true is how an open "
        "question becomes a settled fact nobody agreed to"
    )


def test_the_qa_gates_write_their_own_llm_rows(
    clean_b5_tables, generated_image, tmp_path
):
    """Two model calls, two 'llm' rows. The gates spend too."""
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)
    port = FakePort(image_path=generated_image)
    run_pipeline(conn, item_id, generated_image, tmp_path, port)

    rows = conn.execute(
        "SELECT category, provider FROM cost_ledger WHERE asset_id = %s ORDER BY id",
        (asset_id,),
    ).fetchall()
    assert [c for c, _ in rows] == ["generation", "llm", "llm"]
    assert rows[0][1] == "higgsfield"
    assert {p for _, p in rows[1:]} == {"anthropic"}


def test_a_gate_call_that_crashes_still_leaves_its_ledger_row(
    clean_b5_tables, generated_image, tmp_path
):
    """
    WR-05. The gates' ledger rows are written BEFORE the model call, like every
    other spend site in this phase.

    `run_gates` was the one exception -- both `_record_llm_cost` calls sat AFTER
    their gate -- and `_default_classifier` raising (`StructuredCallFailed`, a
    budget overrun, a killed process) left the tokens spent and no row. Ironic,
    because the docstring for `llm_cost_usd` argues for the fixed figure using
    exactly this failure mode: "a gate that failed to produce output still
    consumed tokens".

    Asserted on the crash path, not on the happy path. A row written afterwards
    satisfies "two llm rows exist" on every green run and vanishes precisely
    when the money was still spent -- the same shape as REQ-001's double-post
    hazard, and the reason `test_the_ledger_row_is_written_before_the_platform_call`
    exists one function up.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)

    def exploding(image_path, *, prompt, schema):
        raise RuntimeError("the SDK gave up after retries")

    port = FakePort(image_path=generated_image)
    with pytest.raises(RuntimeError, match="gave up"):
        pipeline.generate_variant(
            conn,
            content_item_id=item_id,
            job_type="text2image_soul_v2",
            scene_prompt=SCENE,
            brand_kit=fixture_kit(),
            headline="Deal yourself in",
            cta="Free on the App Store",
            port=port,
            classifier=exploding,
            sandbox_personas=NO_SANDBOX_PANEL,
            work_dir=tmp_path / "work",
            poll_interval_s=0,
        )

    refs = [
        r[0]
        for r in conn.execute(
            "SELECT ref_id FROM cost_ledger WHERE asset_id = %s AND category = 'llm' "
            "ORDER BY id",
            (asset_id,),
        ).fetchall()
    ]
    # The vision call was made and it consumed tokens. The safety gate was never
    # reached, so it has no row -- which is also correct, and is what makes this
    # an ordering assertion rather than "always write two rows".
    assert refs == ["qa:vision_qa"]


# ---------------------------------------------------------------------------
# Fail-closed
# ---------------------------------------------------------------------------


def test_an_over_cap_ledger_refuses_before_any_platform_call(
    clean_b5_tables, generated_image, tmp_path, monkeypatch
):
    """
    REQ-009 fail-closed: the breaker trips before a credit is spent.

    The cap is INJECTED rather than read from the operator's real
    `invariants.yaml`, and the seeded row is small. `tests/conftest.py` spells
    out why: over-cap rows left behind by a test are not evidence, they are a
    landmine that makes the next unrelated run refuse to launch for reasons
    that have nothing to do with the code under test.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)

    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("1.00"), 7))
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, 'video_producer', 'higgsfield', 'generation', %s, 'seed')",
        (asset_id, Decimal("1.50")),
    )

    port = FakePort(image_path=generated_image)
    with pytest.raises(SpendCapExceeded):
        run_pipeline(conn, item_id, generated_image, tmp_path, port)

    assert "submit" not in port.calls, (
        "the breaker must trip BEFORE the platform call -- refusing after the "
        "credits are spent is a report, not a circuit breaker"
    )
    assert conn.execute(
        "SELECT count(*) FROM generation_jobs"
    ).fetchone()[0] == 0


def test_a_refused_brief_spends_nothing_at_all(
    clean_b5_tables, generated_image, tmp_path
):
    """REQ-025 fires before the price is even asked for."""
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)
    port = FakePort(image_path=generated_image)

    with pytest.raises(GenerationBriefRefused):
        pipeline.generate_variant(
            conn,
            content_item_id=item_id,
            job_type="text2image_soul_v2",
            scene_prompt="a card table with a banner reading Play Gin Rummy",
            brand_kit=fixture_kit(),
            headline="h",
            cta="c",
            port=port,
            classifier=passing_classifier,
            sandbox_personas=NO_SANDBOX_PANEL,
            work_dir=tmp_path / "work",
        )

    assert port.calls == []
    assert conn.execute(
        "SELECT count(*) FROM cost_ledger WHERE asset_id = %s", (asset_id,)
    ).fetchone()[0] == 0


def test_a_failed_job_keeps_its_ledger_row(
    clean_b5_tables, generated_image, tmp_path
):
    """
    The credits were spent whether or not the bytes arrived.

    A ledger that deletes or skips failed attempts lets a retry loop burn a
    subscription invisibly -- the breaker would see a spend of zero while the
    balance drained.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)

    class FailingPort(FakePort):
        def poll(self, job_id: str) -> dict:
            self.calls.append("poll")
            record = dict(self.completed)
            record["status"] = "failed"
            record["result_url"] = None
            return record

    port = FailingPort(image_path=generated_image)
    with pytest.raises(pipeline.GenerationFailed):
        run_pipeline(conn, item_id, generated_image, tmp_path, port)

    assert conn.execute(
        "SELECT count(*) FROM cost_ledger "
        "WHERE asset_id = %s AND category = 'generation'",
        (asset_id,),
    ).fetchone()[0] == 1
    status, error = conn.execute(
        "SELECT status, error FROM generation_jobs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert status == "failed"
    assert "GenerationFailed" in error


def test_a_failing_gate_leaves_the_variant_unselected(
    clean_b5_tables, generated_image, tmp_path
):
    """REQ-018's edge case: failing ANY gate means never selected."""
    conn = clean_b5_tables
    _, item_id = seed_asset_and_item(conn)

    def unsafe(image_path, *, prompt, schema):
        if schema is VisionQAResult:
            return VisionQAResult(
                garbled_text=False,
                visible_artifacts=False,
                warped_logo=False,
                brand_color_match=True,
                aesthetic_score=9,
            )
        return SafetyResult(
            contains_minor=True, nsfw=False, gambling_positioning_violation=False
        )

    port = FakePort(image_path=generated_image)
    result = pipeline.generate_variant(
        conn,
        content_item_id=item_id,
        job_type="text2image_soul_v2",
        scene_prompt=SCENE,
        brand_kit=fixture_kit(),
        headline="Deal yourself in",
        cta="Free on the App Store",
        port=port,
        classifier=unsafe,
        sandbox_personas=NO_SANDBOX_PANEL,
        work_dir=tmp_path / "work",
        poll_interval_s=0,
    )

    assert result["is_selected"] is False
    assert conn.execute(
        "SELECT is_selected FROM content_variants WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()[0] is False


# ---------------------------------------------------------------------------
# The prompt that is priced is the prompt that is submitted (D-68)
# ---------------------------------------------------------------------------


def test_the_priced_prompt_is_the_submitted_brief_not_the_bare_scene(
    clean_b5_tables, generated_image, tmp_path
):
    """
    On the text-in-image path the brief builder appends the render-text
    instruction (headline, CTA, treatment) to the scene, and that suffix is
    part of what the vendor is asked to do. `_price` used to quote the BARE
    scene prompt -- under-quoting exactly the requests that carry the most
    text, and the ledger row is computed from the quote.
    """
    conn = clean_b5_tables
    _, item_id = seed_asset_and_item(conn)

    class PricingPort(FakePort):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.priced_prompts: list[str] = []
            self.submitted_prompts: list[str] = []

        def cost(self, job_type, prompt, **params):
            self.priced_prompts.append(prompt)
            return super().cost(job_type, prompt, **params)

        def submit(self, request):
            self.submitted_prompts.append(request["prompt"])
            return super().submit(request)

    def text_aware_classifier(image_path, *, prompt, schema, **kwargs):
        # `text_in_image=True` arms the text-fidelity gate, which asks for a
        # transcription; the shared passing_classifier predates that schema.
        from generation.qa_gates import RenderedTextResult

        if schema is RenderedTextResult:
            return RenderedTextResult(
                transcription="Deal yourself in Free on the App Store"
            )
        return passing_classifier(image_path, prompt=prompt, schema=schema)

    port = PricingPort(image_path=generated_image)
    run_pipeline(
        conn,
        item_id,
        generated_image,
        tmp_path,
        port,
        text_in_image=True,
        classifier=text_aware_classifier,
    )

    assert port.priced_prompts == port.submitted_prompts, (
        "the quote and the submission describe different requests"
    )
    assert "Deal yourself in" in port.priced_prompts[0], (
        "the D-68 render-text suffix never reached the pricing call"
    )
    assert port.priced_prompts[0] != SCENE


# ---------------------------------------------------------------------------
# The gates' rows are reserved at the ceiling, then reconciled to measurement
# ---------------------------------------------------------------------------


def test_a_gate_classifier_that_reports_cost_reconciles_the_row(
    clean_b5_tables, generated_image, tmp_path
):
    """
    Reserve-then-reconcile at the gates. The row still precedes the call (the
    crash test above holds that); when the call reports its real price, the
    SAME row is updated in place -- so REQ-009 sums measurements where they
    exist instead of a fixed figure that predated the model assignments.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)

    def reporting_classifier(image_path, *, prompt, schema, on_cost=None):
        if on_cost is not None:
            on_cost(0.0033)
        return passing_classifier(image_path, prompt=prompt, schema=schema)

    port = FakePort(image_path=generated_image)
    run_pipeline(
        conn, item_id, generated_image, tmp_path, port,
        classifier=reporting_classifier,
    )

    rows = conn.execute(
        "SELECT ref_id, amount_usd FROM cost_ledger "
        "WHERE asset_id = %s AND category = 'llm' ORDER BY id",
        (asset_id,),
    ).fetchall()
    assert [r[0] for r in rows] == ["qa:vision_qa", "qa:safety"]
    assert all(r[1] == Decimal("0.0033") for r in rows), rows


def test_a_classifier_that_cannot_report_leaves_the_ceiling_standing(
    clean_b5_tables, generated_image, tmp_path
):
    """
    `passing_classifier` has the seam's ORIGINAL narrow signature -- no
    `on_cost`, no `**kwargs` -- and must keep working: the callback is simply
    withheld and the reservation stands at its ceiling. Erring HIGH is the
    only direction a rolling-sum breaker may err.
    """
    from generation.qa_gates import GATE_LLM_RESERVED_USD

    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)
    port = FakePort(image_path=generated_image)
    run_pipeline(conn, item_id, generated_image, tmp_path, port)

    rows = conn.execute(
        "SELECT amount_usd FROM cost_ledger "
        "WHERE asset_id = %s AND category = 'llm'",
        (asset_id,),
    ).fetchall()
    assert rows and all(r[0] == GATE_LLM_RESERVED_USD for r in rows), rows


# ---------------------------------------------------------------------------
# A carousel-formatted item is refused before a credit is spent
# ---------------------------------------------------------------------------


def test_a_carousel_item_is_refused_loudly_before_any_spend(
    clean_b5_tables, generated_image, tmp_path
):
    """
    The calendar's vocabulary can assign format='carousel'; this pipeline
    produces exactly one still per variant. Silently publishing a single image
    under a carousel attribute row teaches the learning loop about a post that
    never existed -- so the item is refused BY NAME, with no port call, no
    ledger row, and no variant. The forward fix is real multi-still carousel
    generation; until then 'carousel' should leave the assignable vocabulary.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)
    # Every attribute column is NOT NULL since migration 011, so a valid row
    # supplies all six -- only `format` is load-bearing for this test; the rest
    # are ordinary values the carousel refusal never reaches to read.
    conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block) "
        "VALUES (%s, 'question', 'carousel', 'gameplay_moment', 'install', "
        "'short', 'evening')",
        (item_id,),
    )

    port = FakePort(image_path=generated_image)
    with pytest.raises(pipeline.UnsupportedFormatRefused, match="carousel"):
        run_pipeline(conn, item_id, generated_image, tmp_path, port)

    assert port.calls == [], "the refusal must precede every port call"
    assert conn.execute(
        "SELECT count(*) FROM cost_ledger WHERE asset_id = %s", (asset_id,)
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT count(*) FROM content_variants WHERE content_item_id = %s",
        (item_id,),
    ).fetchone()[0] == 0
