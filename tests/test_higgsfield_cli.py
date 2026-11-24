"""
The fake's shapes are checked against the live envelopes BY MACHINE, not by review.

Why this file exists at all
---------------------------
WINDOWS #4 is this project's ledger entry for a fake whose response envelope was
invented. 838 tests agreed with the invention, every one of them green, and the
disagreement surfaced as a live publish failure -- because a fake that invents
its shape does not test an integration, it tests the invention. The response was
a rule: a fake's shapes come from an observed envelope or they are marked
PLACEHOLDER.

A rule enforced by discipline is enforced until the first hurry. So this file
enforces it structurally. It loads the raw JSON that `hf.exe --json` actually
printed on 2026-09-03, recursively collects every key in it, and asserts that
every key `FakeHiggsfieldCLI` emits appears there. **A field with no observed
provenance is a test failure, not a review finding.**

The exception lists are CLOSED, and that is the whole design
--------------------------------------------------------------
An escape hatch shaped like "keys we decided are fine" reopens the hole it was
built to close: the next invented key gets added to the hatch, because adding it
is one line and arguing about it is a conversation. So there are exactly two
exception sets, both frozen, both enumerated below, and both independently
grounded by their own test:

  ADAPTER_NORMALIZATION_KEYS  proved to be the REAL adapter's own top-level keys
                              by driving `HiggsfieldCLI.submit` over the fixture
                              (`test_the_normalization_keys_are_the_real_adapters_own`)
  PLACEHOLDER_KEYS            proved to carry a literal "PLACEHOLDER" value
                              (`test_every_placeholder_exception_actually_says_placeholder`)

Neither can absorb an invented field. A new key in the fake is in neither set,
is absent from the fixtures, and the suite goes red.

Grounding is checked PER VERB, not against a pooled key set
------------------------------------------------------------
Unioning every fixture's keys would let `model get`'s vocabulary (`name`,
`type`, `default`, `required`, `enum`, `rules`, `cel`) silently authorise a
`poll` record field. So `submit` is checked against the submit capture and
`poll` against the three poll captures, and nothing else. The submit capture is
a bare array of id strings and therefore contributes ZERO keys, which is exactly
the fact 03-RESEARCH got wrong and is worth having the test depend on.
"""

from __future__ import annotations

import json
import pathlib
from decimal import Decimal

import pytest
from PIL import Image

from connectors.fakes.fake_higgsfield import (
    OBSERVED_CREDITS,
    FakeHiggsfieldCLI,
)
from connectors.ports import PlatformError
from generation import higgsfield_cli, pipeline
from generation.compositing import BrandKit
from generation.higgsfield_cli import HiggsfieldCLI, HiggsfieldCLIError
from generation.qa_gates import SafetyResult, VisionQAResult
from tests.conftest import NO_SANDBOX_PANEL

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "generation"

SUBMIT_FIXTURE = "submit_text2image_soul_v2.json"
POLL_FIXTURES = (
    "poll_text2image_soul_v2_queued.json",
    "poll_text2image_soul_v2_in_progress.json",
    "poll_text2image_soul_v2_completed.json",
)
COST_FIXTURE = "cost_text2image_soul_v2.json"

SCENE = (
    "an autumn card table still life, warm afternoon light, a fanned deck of "
    "playing cards face down, no people"
)


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def collect_keys(node) -> set[str]:
    """
    Every mapping key anywhere in a JSON document, at any depth.

    Recursive rather than top-level-only because the invented field this guards
    against is likeliest to appear NESTED -- a plausible extra entry inside
    `params` or `style` reads as detail, which is precisely what makes it
    convincing. A top-level-only check would have waved WINDOWS #4 through.
    """
    keys: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            keys.add(key)
            keys |= collect_keys(value)
    elif isinstance(node, list):
        for item in node:
            keys |= collect_keys(item)
    return keys


# --- The observed vocabularies, read from the raw captures ------------------

SUBMIT_OBSERVED_KEYS = collect_keys(load(SUBMIT_FIXTURE))
POLL_OBSERVED_KEYS = set().union(*(collect_keys(load(n)) for n in POLL_FIXTURES))
COST_OBSERVED_KEYS = collect_keys(load(COST_FIXTURE))

# --- The two closed exception sets ------------------------------------------

#: `generation.higgsfield_cli.HiggsfieldCLI.submit`'s own normalization of the
#: bare `["<uuid>"]` array. NOT vendor fields -- they are our adapter's contract,
#: which is why the fake (which substitutes for the adapter, not for the CLI)
#: emits them. Grounded against the real adapter below; this list is not
#: permission to invent, it is a record of what the adapter already does.
ADAPTER_NORMALIZATION_KEYS = frozenset({"job_id", "job_ids", "raw"})

#: Keys whose VALUE announces that nothing was observed. Exactly one: no error
#: body has ever been captured from this CLI. Each is asserted to literally
#: contain "PLACEHOLDER", so a key cannot be parked here to dodge grounding.
PLACEHOLDER_KEYS = frozenset({"error"})


# ---------------------------------------------------------------------------
# THE GROUNDING TEST (WINDOWS #4 closure)
# ---------------------------------------------------------------------------


def _emitted_key_sets() -> dict[str, tuple[set[str], set[str]]]:
    """
    Every response the fake can emit, paired with the capture that grounds it.

    Built by DRIVING the fake rather than by reading its module constants: a
    check against the constants would pass while `submit` decorated the dict it
    returns, and decorating the returned dict is how an extra field gets added
    when adding it to the constant felt too obvious.
    """
    emitted: dict[str, tuple[set[str], set[str]]] = {}

    fake = FakeHiggsfieldCLI(polls_until_complete=2)
    submitted = fake.submit({"job_type": "text2image_soul_v2", "prompt": SCENE})
    emitted["submit"] = (collect_keys(submitted), SUBMIT_OBSERVED_KEYS)

    job_id = submitted["job_id"]
    for label in ("poll_queued", "poll_in_progress", "poll_completed"):
        emitted[label] = (collect_keys(fake.poll(job_id)), POLL_OBSERVED_KEYS)

    partial = FakeHiggsfieldCLI("partial_write")
    emitted["submit_partial_write"] = (
        collect_keys(partial.submit({"job_type": "t", "prompt": SCENE})),
        SUBMIT_OBSERVED_KEYS,
    )
    emitted["poll_partial_write"] = (
        collect_keys(partial.poll("any-id")),
        POLL_OBSERVED_KEYS,
    )

    emitted["error_payload"] = (
        collect_keys(FakeHiggsfieldCLI.error_payload),
        COST_OBSERVED_KEYS,
    )
    return emitted


@pytest.mark.parametrize("response_name", sorted(_emitted_key_sets()))
def test_the_fake_emits_no_key_the_live_cli_never_produced(response_name):
    """
    The plan's non-negotiable, and the reason the fixtures were captured.

    DEMONSTRATED RED, not asserted: adding `"progress": 0.4` to the record
    `FakeHiggsfieldCLI._record_for` returns -- a field this kind of API very
    plausibly has, which is what makes it dangerous -- turns this red for all
    five poll and submit rows. It is in no fixture and in neither exception set,
    so there is nowhere for it to hide.
    """
    emitted, observed = _emitted_key_sets()[response_name]
    ungrounded = emitted - observed - ADAPTER_NORMALIZATION_KEYS - PLACEHOLDER_KEYS
    assert not ungrounded, (
        f"FakeHiggsfieldCLI's {response_name} response emits "
        f"{sorted(ungrounded)}, which appear in no envelope hf.exe was observed "
        f"to print and in neither closed exception set. A fake grounded on an "
        f"invented envelope tests the invention (WINDOWS #4). Either capture a "
        f"live envelope containing the field, or mark the field PLACEHOLDER."
    )


def test_the_submit_capture_really_is_a_bare_array_of_id_strings():
    """
    The fact the grounding above rests on, pinned so it cannot rot silently.

    If someone ever "tidied" this fixture into `{"id": "..."}`, the submit row
    of the test above would start accepting an `id` key and the guard would
    quietly weaken. 03-RESEARCH modelled this envelope as a dict; `payload["id"]`
    on the real thing raises `TypeError: list indices must be integers`.
    """
    payload = load(SUBMIT_FIXTURE)
    assert isinstance(payload, list)
    assert payload and all(isinstance(item, str) for item in payload)
    assert SUBMIT_OBSERVED_KEYS == set(), (
        "the submit envelope carries no keys at all; anything the fake emits "
        "there must be adapter normalization and must be listed as such"
    )


def test_the_poll_capture_is_an_object_and_its_vocabulary_is_non_empty():
    """The guard on the guard: an empty observed set would pass everything."""
    for name in POLL_FIXTURES:
        assert isinstance(load(name), dict), f"{name} should be a single object"
    assert len(POLL_OBSERVED_KEYS) >= 20, (
        "the observed poll vocabulary looks truncated; a shrunken key set makes "
        "the grounding test weaker without failing"
    )


def test_the_normalization_keys_are_the_real_adapters_own(monkeypatch, tmp_path):
    """
    `ADAPTER_NORMALIZATION_KEYS` is not a free pass -- it is a measurement.

    Drives the REAL `HiggsfieldCLI.submit` over the captured envelope with the
    subprocess replaced, and asserts its top-level keys are exactly the fake's.
    If the adapter's contract changes, the exception list stops matching and
    this fails -- so the fake cannot claim normalization keys the adapter does
    not actually produce.
    """
    monkeypatch.setattr(higgsfield_cli, "CRED_PATH", tmp_path / "absent.json")
    monkeypatch.setattr(higgsfield_cli, "_run", lambda args, **kw: load(SUBMIT_FIXTURE))

    real = HiggsfieldCLI().submit({"job_type": "text2image_soul_v2", "prompt": SCENE})
    fake = FakeHiggsfieldCLI().submit(
        {"job_type": "text2image_soul_v2", "prompt": SCENE}
    )

    assert set(real) == set(fake) == ADAPTER_NORMALIZATION_KEYS
    assert real["job_id"] == fake["job_id"] == load(SUBMIT_FIXTURE)[0], (
        "the fake's first job id is the observed one, so a test may cross-check "
        "it against the capture"
    )
    assert real["raw"] == load(SUBMIT_FIXTURE)


def test_every_placeholder_exception_actually_says_placeholder():
    """
    A key may sit in `PLACEHOLDER_KEYS` only if its value admits to being one.

    Without this, `PLACEHOLDER_KEYS` is just a list of forgiven names and the
    closed-list property is decorative: anyone could add a key here and give it
    a confident-looking value.
    """
    payload = FakeHiggsfieldCLI.error_payload
    assert set(payload) == PLACEHOLDER_KEYS
    for key in PLACEHOLDER_KEYS:
        assert "PLACEHOLDER" in str(payload[key]), (
            f"{key!r} is excepted from grounding but its value {payload[key]!r} "
            f"does not say PLACEHOLDER -- an exception must announce itself"
        )
    assert FakeHiggsfieldCLI.error_status is None, (
        "this integration is a SUBPROCESS. There is no HTTP status to observe, "
        "and a plausible-looking 400 would model a transport we do not use."
    )


def test_the_fake_reproduces_the_observed_status_sequence():
    """
    `queued` -> `in_progress` -> `completed`, with `result_url` null until the end.

    `queued` did not appear until the SECOND live run, which is the entire
    argument for the adapter reading anything outside a known-terminal set as
    still-running. A fake that jumped straight to `completed` would let a poll
    loop that mishandles non-terminal records pass.
    """
    fake = FakeHiggsfieldCLI(polls_until_complete=2)
    job_id = fake.submit({"job_type": "text2image_soul_v2", "prompt": SCENE})["job_id"]
    records = [fake.poll(job_id) for _ in range(3)]

    assert [r["status"] for r in records] == ["queued", "in_progress", "completed"]
    assert [r["result_url"] for r in records[:2]] == [None, None]
    assert records[-1]["result_url"]
    assert all(r["id"] == job_id for r in records)


def test_the_fake_never_invents_a_failure_status():
    """
    `failed`/`canceled`/`cancelled` are `[M]` -- inferred from help text, never
    witnessed. A fake that claimed to know what a failure record looks like
    would hand every later plan a shape to code against that may not exist.
    """
    fake = FakeHiggsfieldCLI(polls_until_complete=0)
    job_id = fake.submit({"job_type": "text2image_soul_v2", "prompt": SCENE})["job_id"]
    assert fake.poll(job_id)["status"] == "completed"


def test_the_cost_envelope_is_the_observed_one_and_is_not_a_float():
    """One key, `credits`, and a Decimal -- it is multiplied into a money column."""
    assert COST_OBSERVED_KEYS == {"credits"}
    assert OBSERVED_CREDITS == Decimal(str(load(COST_FIXTURE)["credits"]))
    assert isinstance(FakeHiggsfieldCLI().cost("text2image_soul_v2", SCENE), Decimal)


# ---------------------------------------------------------------------------
# Where the fake and the real adapter deliberately differ
# ---------------------------------------------------------------------------


def test_poll_of_an_unknown_id_raises_rather_than_reporting_not_ready():
    """
    A poll loop that reads "no such job" as "not ready yet" spins to its timeout
    and then reports the wrong cause. `HiggsfieldCLIError` is the type the real
    adapter raises on any nonzero exit; the message is PLACEHOLDER because no
    stderr for this case has ever been captured.
    """
    fake = FakeHiggsfieldCLI()
    with pytest.raises(HiggsfieldCLIError) as excinfo:
        fake.poll("a-job-nobody-submitted")
    assert "PLACEHOLDER" in str(excinfo.value)


def test_the_real_adapter_refuses_the_partial_write_the_port_allows(
    monkeypatch, tmp_path
):
    """
    The one place the fake and the adapter diverge, recorded rather than assumed.

    `ports.py` defines `partial_write` as an accepted-looking body with the id
    missing and NO exception. `HiggsfieldCLI` closes that mode -- given an array
    it can read no id from, it raises. That is a property of OUR adapter, not of
    the port, so the fake keeps the port's contract and `generate_variant` is
    tested against the weaker guarantee. A future provider's adapter may not
    raise; the pipeline must be safe either way.
    """
    monkeypatch.setattr(higgsfield_cli, "CRED_PATH", tmp_path / "absent.json")
    monkeypatch.setattr(higgsfield_cli, "_run", lambda args, **kw: [])

    with pytest.raises(HiggsfieldCLIError):
        HiggsfieldCLI().submit({"job_type": "text2image_soul_v2", "prompt": SCENE})

    accepted = FakeHiggsfieldCLI("partial_write").submit(
        {"job_type": "text2image_soul_v2", "prompt": SCENE}
    )
    assert accepted["job_id"] is None, "the port's nastiest mode does not raise"


# ---------------------------------------------------------------------------
# generate_variant's obligations under each failure class
# ---------------------------------------------------------------------------


class PricesThenFails(FakeHiggsfieldCLI):
    """
    Prices cleanly, then fails at `submit`.

    `fail_mode` is constructor-only by design (D-09), and the base fake fails
    EVERY verb -- the right model of a platform that is down for all endpoints,
    and the reason `cost` raises there too. But the state worth asserting on is
    the one where the dry run succeeded, the ledger row was written, and THEN
    the call failed: that is the row a resume has to reason about. Two instances
    cannot express it, so this subclass restores just the pricing call.
    """

    def cost(self, job_type: str, prompt: str, **params):
        self._record("cost", job_type=job_type, prompt=prompt, params=params)
        return OBSERVED_CREDITS


def fixture_kit() -> BrandKit:
    return BrandKit(
        logo_path=FIXTURES / "fixture_logo.png",
        palette={"headline": "#FFFFFF", "cta": "#F5C542"},
    )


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


@pytest.fixture()
def generated_image(tmp_path) -> pathlib.Path:
    """A 1:1, in-bounds image so the spec gate passes on the composite."""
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


def seed_asset_and_item(conn) -> tuple[int, int]:
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('hf-fake-asset', 'HF Fake Asset', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return asset_id, item_id


def run_pipeline(conn, item_id, tmp_path, port):
    return pipeline.generate_variant(
        conn,
        content_item_id=item_id,
        job_type="text2image_soul_v2",
        scene_prompt=SCENE,
        brand_kit=fixture_kit(),
        headline="Deal yourself in",
        cta="Free on the App Store",
        port=port,
        classifier=passing_classifier,
        sandbox_personas=NO_SANDBOX_PANEL,  # tests.conftest explains why
        work_dir=tmp_path / "work",
        poll_interval_s=0,
    )


def job_row(conn, variant_label: str = "v1"):
    return conn.execute(
        "SELECT status, error FROM generation_jobs ORDER BY id DESC LIMIT 1"
    ).fetchone()


def ledger_count(conn, asset_id: int) -> int:
    return conn.execute(
        "SELECT count(*) FROM cost_ledger WHERE asset_id = %s AND category = 'generation'",
        (asset_id,),
    ).fetchone()[0]


def test_the_happy_path_walks_the_observed_status_sequence(
    clean_b5_tables, generated_image, tmp_path
):
    """The fake drives the whole pipeline with no credits and no network."""
    conn = clean_b5_tables
    _, item_id = seed_asset_and_item(conn)
    port = FakeHiggsfieldCLI(polls_until_complete=2, result_url=generated_image.as_uri())

    result = run_pipeline(conn, item_id, tmp_path, port)

    assert result["is_selected"] is True
    assert result["credits"] == OBSERVED_CREDITS
    assert [c["method"] for c in port.calls] == ["cost", "submit", "poll", "poll", "poll"]
    assert job_row(conn)[0] == "completed"


@pytest.mark.parametrize("mode", ["timeout", "network_reset"])
def test_an_ambiguous_submit_failure_stays_resumable_and_keeps_the_ledger_row(
    clean_b5_tables, generated_image, tmp_path, mode
):
    """
    A timed-out or reset submit MAY have created the job and spent the credits.

    So the row must not say `failed`. `failed` is a claim -- "this did not
    happen" -- and we do not know that; if it did happen, marking it failed
    strands a job nobody will ever reconcile while the credits are gone. The row
    stays `submitted` (with the error recorded, which is what distinguishes it
    from one that has not been attempted) because "we told them, we do not know
    what happened" is the true state. Same reasoning as REQ-001's outbox: an
    ambiguous outcome recorded as a definite one is the bug.

    The `cost_ledger` row STAYS either way. The credits were spent whether or
    not the bytes arrived, and a ledger that forgets failed attempts lets a
    retry loop burn a subscription invisibly.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)
    port = PricesThenFails(mode, result_url=generated_image.as_uri())

    with pytest.raises((TimeoutError, ConnectionResetError)):
        run_pipeline(conn, item_id, tmp_path, port)

    status, error = job_row(conn)
    assert status == "submitted", (
        "an ambiguous failure must leave a resumable row, not a claim that the "
        "job did not happen"
    )
    assert error, "the row must carry why, or nothing can distinguish it from fresh"
    assert ledger_count(conn, asset_id) == 1
    assert "poll" not in [c["method"] for c in port.calls]


def test_a_4xx_rejection_is_recorded_as_a_definite_failure(
    clean_b5_tables, generated_image, tmp_path
):
    """
    The platform ANSWERED. Retrying unchanged will fail again, and there is no
    orphan job to reconcile -- so `failed` is the honest record here, and the
    error text goes in the row so an operator is not left grepping logs.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)
    port = PricesThenFails("4xx", result_url=generated_image.as_uri())

    with pytest.raises(PlatformError):
        run_pipeline(conn, item_id, tmp_path, port)

    status, error = job_row(conn)
    assert status == "failed"
    assert "PlatformError" in error
    assert ledger_count(conn, asset_id) == 1


def test_a_partial_write_is_caught_before_the_poll_loop_or_a_running_status(
    clean_b5_tables, generated_image, tmp_path
):
    """
    THE NASTY ONE (T-01-13). An accepted-looking body with the id missing, and
    no exception raised at all.

    `pipeline.generate_variant` used to do `job_id = str(submitted["job_id"])`,
    which turns `None` into the truthy string `"None"` -- so the job was marked
    `running`, a bogus id was polled, and the real cause only surfaced as an
    unrelated poll error later. This asserts the detection happens FIRST:
    nothing polled, and the status never claims `running`.

    Ambiguous, not failed: the platform may well have queued and charged for a
    job whose id we never received.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)
    port = PricesThenFails("partial_write", result_url=generated_image.as_uri())

    with pytest.raises(pipeline.GenerationFailed) as excinfo:
        run_pipeline(conn, item_id, tmp_path, port)

    assert "no job id" in str(excinfo.value).lower()
    assert "poll" not in [c["method"] for c in port.calls], (
        "a null id must never reach the poll loop"
    )
    status, error = job_row(conn)
    assert status == "submitted"
    assert error
    assert ledger_count(conn, asset_id) == 1


def test_a_platform_down_for_every_verb_spends_and_records_nothing(
    clean_b5_tables, generated_image, tmp_path
):
    """
    The base fake fails `cost` too, which models the platform being down for
    every endpoint rather than only for the interesting one. The dry run is the
    FIRST call, so the pipeline dies before it writes anything -- no orphan
    `generation_jobs` row and no ledger entry for a call that never happened.
    """
    conn = clean_b5_tables
    asset_id, item_id = seed_asset_and_item(conn)
    port = FakeHiggsfieldCLI("timeout")

    with pytest.raises(TimeoutError):
        run_pipeline(conn, item_id, tmp_path, port)

    assert ledger_count(conn, asset_id) == 0
    assert (
        conn.execute("SELECT count(*) FROM generation_jobs").fetchone()[0] == 0
    ), "nothing was attempted, so nothing should be recorded"


def test_an_nsfw_refusal_is_terminal_not_still_running():
    """
    `nsfw` was OBSERVED live (2026-11-24, generation_job 1289): the provider's
    content filter refused the render and returned `status: nsfw` with no
    result. Read as still running, the row stayed `running` for five days and
    blocked every safe restart. It has to end the poll, and as a non-success.
    """
    from generation import pipeline
    from generation.higgsfield_cli import SUCCESS_STATUS, TERMINAL_STATUSES

    assert "nsfw" in TERMINAL_STATUSES
    assert SUCCESS_STATUS != "nsfw"

    class _Refused:
        calls = 0

        def poll(self, job_id):
            self.calls += 1
            return {"id": job_id, "status": "nsfw", "result_url": None}

    port = _Refused()
    record = pipeline._poll_until_done(port, "job-x", timeout_s=5, interval_s=0, sleep=lambda s: None)
    assert record["status"] == "nsfw"
    assert port.calls == 1
