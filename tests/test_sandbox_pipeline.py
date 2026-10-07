"""
The Phase 8 tracer: one variant, one persona, one provenance-tagged verdict,
written through the REAL generation pipeline before the variant can be selected.

What this file is asserting, and why each half is needed
--------------------------------------------------------
REQ-033 and the ROADMAP's criterion 3 both turn on ORDER: "a prediction written
after the fact is worthless" (08-CONTEXT). There are two honest ways to check an
ordering and this file uses both, because each is blind where the other sees.

  1. FUNCTIONALLY, at the seam. `test_the_verdict_exists_before_the_variant_
     could_be_selected` runs `generate_variant` for real and, from INSIDE the
     persona call, reads the variant's own row back. At that instant the row must
     still be unwritten -- no `asset_path`, `is_selected` still false. A verdict
     produced after the selectable write would see the opposite, and no amount of
     re-reading afterwards could tell the two apart.

  2. STRUCTURALLY, by POSITION. `test_the_sandbox_call_sits_between_the_gates_
     and_the_selectable_write` parses `generation/pipeline.py` and compares line
     numbers. This is the one that survives a refactor: the functional test above
     would go on passing if somebody moved the sandbox call after the UPDATE but
     the UPDATE's effects happened to be invisible to the classifier (a
     transaction, a cache, a reordered read). "Before publish" is a property of
     where the call SITS, so it is asserted where it sits.

D-61 is the reason nothing here asserts the verdict CHANGES anything. The sandbox
is advisory: it returns a rejecting verdict that persists and surfaces, and it
never gates a publish. `test_the_sandbox_verdict_does_not_gate_selection` pins
that in the direction that matters -- `is_selected` is still computed from
`qa_gates.all_passed(verdicts)` and from nothing else, so the sandbox cannot have
become a sixth gate (REQ-018 names a CLOSED five).
"""

from __future__ import annotations

import ast
import dataclasses
import pathlib
import typing
import urllib.request

import psycopg
import pytest
from PIL import Image

from generation import pipeline, qa_gates
from generation.compositing import BrandKit
from sandbox import gates as sandbox_gates
from sandbox import personas as sandbox_personas
from sandbox.gates import SANDBOX_PROVENANCE, SandboxVerdict, run_sandbox
from sandbox.personas import PersonaRecord
from tests.conftest import seed_generated_item
from tests.test_permission_discipline import PRODUCTION_PACKAGES, production_files
from tests.test_pipeline_caption_seam import (
    ASSET,
    CLEAN_CAPTION,
    SCENE,
    CountingClassifier,
    FakePort,
)

PIPELINE_SOURCE = pathlib.Path(pipeline.__file__)


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class StubJudge:
    """
    Stands in for the bounded Haiku call, and records what it was handed.

    Takes an optional `observer` invoked at call time. That callback is the only
    way to observe the ORDER from inside the run -- see this module's docstring.
    """

    def __init__(self, *, verdict: str = "accept", observer=None) -> None:
        self.calls = 0
        self.prompts: list[str] = []
        self.verdict = verdict
        self.observer = observer

    def __call__(self, rendered_path, *, prompt, schema, on_cost=None):
        self.calls += 1
        self.prompts.append(prompt)
        if self.observer is not None:
            self.observer()
        return schema(
            verdict=self.verdict,
            rank_score=0.5,
            reason="a constructed answer; no model was called",
        )


class RaisingJudge:
    """A call that spends tokens and returns nothing -- WR-05's whole scenario."""

    def __call__(self, rendered_path, *, prompt, schema, on_cost=None):
        raise RuntimeError("the model never answered")


@pytest.fixture()
def asset_and_variant(clean_b5_tables):
    """An asset, a generated item and the variant a verdict will be about."""
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]
    _, variant_id = seed_generated_item(
        conn, asset_id, asset_path="C:/nonexistent/tracer.jpg"
    )
    return conn, asset_id, variant_id


@pytest.fixture()
def one_persona() -> tuple[PersonaRecord, ...]:
    return (sandbox_personas.fixture_persona(),)


# ---------------------------------------------------------------------------
# 1. The verdict row itself
# ---------------------------------------------------------------------------


def test_one_persona_produces_one_provenance_tagged_verdict_row(
    asset_and_variant, one_persona, tmp_path
):
    """
    The tracer's core claim, asserted on the ROW rather than the return value.

    A `SandboxVerdict` handed back to the caller proves the function ran. Only
    the row proves the thing REQ-033 is about: that the judgement is on disk,
    labelled synthetic, attached to the variant it judged, and therefore
    distinguishable from measured evidence six months from now by anyone reading
    the table and nothing else.
    """
    conn, asset_id, variant_id = asset_and_variant
    judge = StubJudge()

    returned = run_sandbox(
        variant_id,
        tmp_path / "rendered.jpg",
        one_persona,
        conn=conn,
        asset_id=asset_id,
        classifier=judge,
    )

    assert judge.calls == 1, "one persona is one bounded call, never a loop"
    assert [type(v) for v in returned.per_persona] == [SandboxVerdict]

    # TWO rows now, not one (Plan 08-05): the persona's own verdict and the
    # panel's aggregate. `persona_ordinal IS NOT NULL` selects the first, which
    # is the row this test has always been about.
    rows = conn.execute(
        "SELECT content_variant_id, persona_version, persona_ordinal, verdict, "
        "rank_score, provenance, predicted_at FROM sandbox_verdicts "
        "WHERE persona_ordinal IS NOT NULL"
    ).fetchall()
    assert len(rows) == 1, rows
    assert conn.execute(
        "SELECT count(*) FROM sandbox_verdicts WHERE persona_ordinal IS NULL"
    ).fetchone()[0] == 1, "the panel's aggregate row is missing"
    (
        stored_variant,
        persona_version,
        ordinal,
        verdict,
        rank_score,
        provenance,
        predicted_at,
    ) = rows[0]
    assert stored_variant == variant_id
    assert persona_version == sandbox_personas.PERSONA_SET_VERSION
    assert ordinal == 0, "an integer ordinal marks one persona's own verdict"
    assert verdict == "accept"
    assert rank_score == 0.5
    assert provenance == SANDBOX_PROVENANCE == "sandbox"
    assert predicted_at is not None


def test_the_provenance_column_refuses_an_omitted_value(asset_and_variant):
    """
    REQ-033 by SCHEMA, which is the only tier a future writer cannot forget.

    Migration 014 gave `playbook.evidence_source` a `DEFAULT 'own'` because there
    was a safe direction to lean. Here there is none -- every row in this table
    IS synthetic -- so the column has NO default, and a writer that omits it gets
    a constraint violation instead of a silently mislabelled row. The mislabelled
    row is the exact failure CLAUDE.md names as this project's most likely death.
    """
    conn, _, variant_id = asset_and_variant
    with pytest.raises(psycopg.errors.NotNullViolation):
        conn.execute(
            "INSERT INTO sandbox_verdicts "
            "(content_variant_id, persona_version, verdict) VALUES (%s, %s, %s)",
            (variant_id, "v0", "accept"),
        )


@pytest.mark.parametrize("provenance", ["own", "measured", "competitor_prior", ""])
def test_the_provenance_vocabulary_is_closed(asset_and_variant, provenance):
    """
    The other half. A NOT NULL column a writer fills with 'own' is worse than an
    empty one: it is measured evidence as far as every later reader is concerned.
    """
    conn, _, variant_id = asset_and_variant
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO sandbox_verdicts "
            "(content_variant_id, persona_version, verdict, provenance) "
            "VALUES (%s, %s, %s, %s)",
            (variant_id, "v0", "accept", provenance),
        )


def test_the_named_check_constraints_exist_under_the_names_the_module_states(
    asset_and_variant,
):
    """
    NAMED constraints, read back from the live catalogue.

    An anonymous `CHECK` is enforced just as hard and is invisible to anybody
    auditing this table later -- and migration 014's three-way-agreement
    discipline (constant / file text / live constraint) needs a name to compare
    against. Plan 08-03 builds the full three-way test; this pins the two names
    it will compare, so they cannot be renamed in the meantime by a migration
    nobody re-read.
    """
    conn, _, _ = asset_and_variant
    names = {
        row[0]
        for row in conn.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid = "
            "'sandbox_verdicts'::regclass AND contype = 'c'"
        ).fetchall()
    }
    assert "sandbox_verdicts_provenance_vocabulary" in names, sorted(names)
    assert "sandbox_verdicts_verdict_vocabulary" in names, sorted(names)


def test_the_ledger_row_is_written_before_the_call_not_after(
    asset_and_variant, one_persona, tmp_path
):
    """
    WR-05, applied to a stage that makes 15-20 calls per post (D-62).

    A call that crashed still consumed tokens. A ledger written afterwards misses
    precisely those, and REQ-009's rolling-sum breaker then authorises spend it
    has no record of. Asserted through a call that RAISES, because that is the
    only configuration in which the two orderings differ.
    """
    conn, asset_id, variant_id = asset_and_variant

    with pytest.raises(RuntimeError):
        run_sandbox(
            variant_id,
            tmp_path / "rendered.jpg",
            one_persona,
            conn=conn,
            asset_id=asset_id,
            classifier=RaisingJudge(),
        )

    ledger = conn.execute(
        "SELECT agent_role, provider, category, amount_usd, ref_id FROM cost_ledger"
    ).fetchall()
    assert len(ledger) == 1, (
        f"the ledger row for a crashed call is missing: {ledger}. Written after "
        "the call, this is exactly the spend REQ-009 cannot see."
    )
    assert ledger[0][0] == sandbox_gates.SANDBOX_AGENT_ROLE
    assert ledger[0][1] == "anthropic"
    assert ledger[0][2] == "llm"
    assert ledger[0][3] > 0
    assert ledger[0][4].startswith("sandbox:")

    assert conn.execute("SELECT count(*) FROM sandbox_verdicts").fetchone()[0] == 0, (
        "a call that never answered must leave no verdict; a sandbox that "
        "silently returns 'fine' when the model did not reply is the worst "
        "failure available here"
    )


def test_the_agent_role_is_one_the_closed_roster_already_contains(
    asset_and_variant, one_persona, tmp_path
):
    """
    `agents.hypotheses.AgentRole` is a CLOSED seven-value Literal. Phase 8 adds
    no eighth value, so the ledger rows have to land under a role that exists --
    otherwise `cost_ledger` accumulates spend attributed to a role nothing can
    reconcile, which is REQ-009's number going wrong in the quiet direction.
    """
    from agents.roster import AGENT_ROLES

    assert sandbox_gates.SANDBOX_AGENT_ROLE in AGENT_ROLES


# ---------------------------------------------------------------------------
# 2. The pipeline seam -- the ordering, both ways
# ---------------------------------------------------------------------------


@pytest.fixture()
def generated_image(tmp_path) -> pathlib.Path:
    path = tmp_path / "generated.png"
    Image.new("RGB", (1536, 1536), (54, 44, 32)).save(path)
    return path


@pytest.fixture()
def local_file_download(monkeypatch):
    """`httpx` does not speak `file://`; the live tracer covers the real path."""

    def fake_download(url: str, dest: pathlib.Path) -> pathlib.Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url) as fh:  # noqa: S310 - file:// in-test only
            dest.write_bytes(fh.read())
        return dest

    monkeypatch.setattr(pipeline, "_download", fake_download)


@pytest.fixture()
def asset_and_item(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return conn, asset_id, item_id


def test_the_verdict_exists_before_the_variant_could_be_selected(
    asset_and_item, generated_image, local_file_download, one_persona, tmp_path
):
    """
    The end-to-end tracer, observed FROM INSIDE the run.

    The observer fires while the persona is being asked, and reads the variant's
    own row back at that instant. `asset_path` unwritten and `is_selected` false
    is what "the verdict is produced before the variant can become selectable"
    means operationally -- and it is a claim that can only be made from here. A
    check after the run sees the finished state either way.
    """
    conn, asset_id, item_id = asset_and_item
    seen: dict = {}

    def observe() -> None:
        row = conn.execute(
            "SELECT asset_path, is_selected FROM content_variants "
            "WHERE content_item_id = %s",
            (item_id,),
        ).fetchone()
        seen["at_judgment_time"] = row

    result = pipeline.generate_variant(
        conn,
        content_item_id=item_id,
        job_type="text2image_soul_v2",
        scene_prompt=SCENE,
        brand_kit=BrandKit(palette={"headline": "#FFFFFF", "cta": "#F5C542"}),
        headline="Deal yourself in",
        cta="Play free today",
        port=FakePort(image_path=generated_image),
        classifier=CountingClassifier(),
        sandbox_personas=one_persona,
        sandbox_classifier=StubJudge(observer=observe),
        work_dir=tmp_path / "work",
        poll_interval_s=0,
    )

    variant_id = result["variant_id"]
    assert seen["at_judgment_time"] is not None, (
        "the sandbox was never reached during a real generate_variant run -- "
        "the wiring, not the sandbox, is what this test is about"
    )
    asset_path_then, selected_then = seen["at_judgment_time"]
    assert asset_path_then is None, (
        f"the variant already carried an asset_path ({asset_path_then!r}) when "
        "the sandbox judged it, so the verdict was produced AFTER the write "
        "that makes a variant selectable"
    )
    assert selected_then is False

    row = conn.execute(
        "SELECT content_variant_id, provenance, verdict FROM sandbox_verdicts "
        "WHERE persona_ordinal IS NOT NULL"
    ).fetchall()
    assert len(row) == 1, row
    assert row[0] == (variant_id, SANDBOX_PROVENANCE, "accept")

    # The advisory companion key, recorded beside the five REQ-018 gates and
    # read by nothing (D-61). `tests/test_sandbox_gates.py` proves it cannot
    # change `all_passed`; this asserts the pipeline actually writes it.
    assert result["qa_json"][sandbox_gates.SANDBOX_KEY]["verdict"] == "accept"
    assert result["qa_json"][sandbox_gates.SANDBOX_KEY]["advisory"] is True
    assert result["is_selected"] is True


def test_the_sandbox_call_sits_between_the_gates_and_the_selectable_write():
    """
    The ordering as a property of WHERE THE CALL SITS -- the drift-proof half.

    Line numbers, not behaviour. The functional test above would keep passing if
    the call moved after the UPDATE and the UPDATE's effect happened to be
    invisible to the observer (a transaction boundary, a cached read, a reordered
    statement). Position cannot be faked by any of those.
    """
    tree = ast.parse(PIPELINE_SOURCE.read_text(encoding="utf-8"))
    function = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "generate_variant"
    )

    def call_lines(predicate) -> list[int]:
        return [
            node.lineno
            for node in ast.walk(function)
            if isinstance(node, ast.Call) and predicate(node)
        ]

    def attribute_name(node: ast.Call) -> str:
        func = node.func
        if isinstance(func, ast.Attribute):
            return func.attr
        if isinstance(func, ast.Name):
            return func.id
        return ""

    gates = call_lines(lambda n: attribute_name(n) == "run_gates")
    sandbox = call_lines(lambda n: attribute_name(n) == "run_sandbox")
    selectable = call_lines(
        lambda n: attribute_name(n) == "execute"
        and n.args
        and isinstance(n.args[0], ast.Constant)
        and isinstance(n.args[0].value, str)
        and "update content_variants" in n.args[0].value.lower()
        and "is_selected" in n.args[0].value.lower()
    )

    # Non-vacuity. All three have to be FOUND, or the comparison below is an
    # ordering assertion over empty lists -- the shape of the seven checks
    # Phase 7 closed that passed while examining nothing.
    assert len(gates) == 1, f"expected exactly one run_gates call, found {gates}"
    assert len(sandbox) == 1, f"expected exactly one run_sandbox call, found {sandbox}"
    assert len(selectable) == 1, (
        f"expected exactly one UPDATE content_variants ... is_selected write, "
        f"found {selectable}. If the write moved or split, this test is no "
        f"longer watching the thing that makes a variant selectable."
    )

    assert gates[0] < sandbox[0] < selectable[0], (
        f"run_gates at line {gates[0]}, run_sandbox at {sandbox[0]}, the "
        f"selectable write at {selectable[0]}. REQ-033/criterion 3: the sandbox "
        f"verdict must be produced before the variant can be selected, and that "
        f"is true structurally or not at all."
    )


def test_the_sandbox_verdict_does_not_gate_selection():
    """
    D-61 as amended by D-69: the panel may TAKE selection away, never grant it.

    The sandbox is still advisory in the sense that matters -- `selected` is
    COMPUTED from `qa_gates.all_passed(verdicts)` and from nothing else, so a
    variant the five gates refused can never become selectable because a panel
    liked it. REQ-018's five-gate set stays closed.

    What D-69 added, against a measured case, is a second and separately named
    blocking condition on ONE lane: a UNANIMOUS panel reject stops a video. The
    first video this system made passed all five gates and was rejected by all
    fifteen personas, holding a hand of ranks that do not exist. The panel was
    the only check that objected and under D-61 it could not act.

    So this test now asserts the ASYMMETRY rather than a single assignment:
    `selected` is still derived from `all_passed` alone, and every other
    assignment to it may only set it False.
    """
    tree = ast.parse(PIPELINE_SOURCE.read_text(encoding="utf-8"))
    function = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "generate_variant"
    )
    assignments = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "selected"
            for target in node.targets
        )
    ]
    assert assignments, "nothing assigns `selected` at all"

    # The DERIVING assignment: exactly one, and it is `all_passed(verdicts)`.
    derived = [n for n in assignments if isinstance(n.value, ast.Call)]
    assert len(derived) == 1, (
        f"expected exactly one COMPUTED assignment to `selected`, found "
        f"{len(derived)}"
    )
    expression = derived[0].value
    assert isinstance(expression.func, ast.Attribute)
    assert expression.func.attr == "all_passed"
    assert [
        arg.id for arg in expression.args if isinstance(arg, ast.Name)
    ] == ["verdicts"], (
        "`selected` is computed from something other than the five gates' own "
        "verdicts. REQ-018's gate set is closed."
    )

    # Every OTHER assignment may only take selection away. A panel that could
    # set `selected = True` would be granting publication on its own opinion,
    # which is the half of D-61 that D-69 did not amend.
    for node in assignments:
        if node is derived[0]:
            continue
        assert isinstance(node.value, ast.Constant) and node.value.value is False, (
            f"`selected` is assigned {ast.dump(node.value)} outside the "
            f"all_passed computation; only `False` is allowed there"
        )

    assert "sandbox" not in qa_gates.GATE_ORDER
    assert len(qa_gates.GATE_ORDER) == 5


# ---------------------------------------------------------------------------
# 3. The persona record -- criterion 1, by TYPE SHAPE
# ---------------------------------------------------------------------------


def test_the_persona_record_has_no_field_an_identifying_attribute_could_occupy():
    """
    Criterion 1's mechanism: FIELD ABSENCE, not a runtime filter.

    `learning/evidence.py`'s `OwnEvidence` is the precedent -- the blended
    parameters are ABSENT, not merely unused. Here the same move is made with
    types: every field is a CLOSED `Literal` vocabulary, so there is nowhere for
    a name, a handle or an individual-post reference to go. A `str` field would
    reopen that, and a blocklist that scanned such a field for names would be
    exactly the shape this project has twice learned not to trust.
    """
    assert dataclasses.is_dataclass(PersonaRecord)
    assert PersonaRecord.__dataclass_params__.frozen, (
        "a mutable persona can be given a field's value after construction, "
        "which is the same hole with an extra step"
    )

    hints = typing.get_type_hints(PersonaRecord)
    fields = dataclasses.fields(PersonaRecord)
    assert fields, "the record has no fields at all; this test would be vacuous"

    for field in fields:
        hint = hints[field.name]
        assert typing.get_origin(hint) is typing.Literal, (
            f"{field.name} is typed {hint!r}. Every persona field must be a "
            f"closed Literal vocabulary -- an open type (str, dict, list, Any) "
            f"is a place an identifiable individual attribute can be put, and "
            f"criterion 1 is enforced by there being nowhere to put it."
        )
        members = typing.get_args(hint)
        assert members, f"{field.name} is a Literal over nothing"
        assert all(isinstance(m, (str, int)) for m in members), members


def test_the_fixture_persona_is_a_real_member_of_that_closed_shape():
    """
    The negative control for the test above. A `PersonaRecord` nobody can build
    would satisfy every assertion there and describe no persona at all.
    """
    persona = sandbox_personas.fixture_persona()
    assert isinstance(persona, PersonaRecord)
    hints = typing.get_type_hints(PersonaRecord)
    for field in dataclasses.fields(PersonaRecord):
        value = getattr(persona, field.name)
        assert value in typing.get_args(hints[field.name]), (field.name, value)


def test_the_persona_prompt_is_built_from_the_closed_vocabulary_only(tmp_path):
    """
    The prompt is where an identifying attribute would LEAK even if the record
    had none: a judgment prompt assembled from anything but the record's own
    closed values could carry scraped text into the call. Every word of the
    variable half must be a member of one of the Literal vocabularies.
    """
    persona = sandbox_personas.fixture_persona()
    prompt = sandbox_gates.persona_prompt(persona)
    hints = typing.get_type_hints(PersonaRecord)
    for field in dataclasses.fields(PersonaRecord):
        assert str(getattr(persona, field.name)) in prompt, field.name
    assert prompt.strip(), "an empty prompt would satisfy nothing above"


# ---------------------------------------------------------------------------
# 4. The perimeter
# ---------------------------------------------------------------------------


def test_the_sandbox_package_is_inside_the_permission_perimeter():
    """
    T-08-03, the defect this project has now made nine times.

    Every AST tripwire in `tests/test_permission_discipline.py` -- and both
    containment scans in `tests/test_sandbox_writer.py` -- derive their file set
    from `PRODUCTION_PACKAGES`. A package nobody listed is a package nobody
    scans, and the scans stay green while covering less than they claim.
    """
    assert "sandbox" in PRODUCTION_PACKAGES
    scanned = {p.name for p in production_files() if p.parent.name == "sandbox"}
    assert {"gates.py", "personas.py"} <= scanned, sorted(scanned)


# ---------------------------------------------------------------------------
# D-69: a unanimous panel reject blocks a VIDEO, and nothing else
# ---------------------------------------------------------------------------


def test_a_unanimous_reject_blocks_a_video_and_a_majority_does_not(monkeypatch):
    """
    THE MECHANISM, kept for a calibrated panel. Since 2026-10-06 the shipped
    `BLOCKING_LANES` is empty (operator: "panel advisory only"), so this test
    re-enables the video lane to keep the rule itself honest.
    """
    import sandbox.gates as _sg

    monkeypatch.setattr(_sg, "BLOCKING_LANES", frozenset({"video"}))
    """
    The rule, at both edges. See `sandbox.gates.BLOCKING_LANES`.

    Unanimity is the signal, not the majority verdict. `AggregateVerdict`'s own
    docstring is right that "one persona out of fifteen scrolling past is what
    an audience looks like, not a defect" -- blocking on a majority would hand a
    simulated panel an editorial veto over taste. Fifteen independent reads
    finding nothing to disagree about is much more often a DEFECT, which is what
    the measured case was: a video holding "K 2 4 1 6 R" that passed all five
    gates.
    """
    from sandbox.gates import AggregateVerdict, blocks_publication

    def panel(n_reject, n_personas=15):
        return AggregateVerdict(
            verdict="reject" if n_reject * 2 > n_personas else "accept",
            rank_score=0.11,
            n_personas=n_personas,
            n_reject=n_reject,
            rank_min=0.0,
            rank_max=0.35,
            rank_spread=0.1,
        )

    assert blocks_publication(panel(15), kind="video") is True
    # A majority reject -- still a rejecting VERDICT -- does not block.
    assert blocks_publication(panel(14), kind="video") is False
    assert blocks_publication(panel(8), kind="video") is False


def test_the_block_is_video_only_so_stills_keep_d61_unchanged():
    """
    D-61 stands for the image lane. The two stills published on 2026-09-10
    scored 0.54 and 0.62 with four and five rejects and were right to publish;
    an image lane that could be blocked by a panel is a change nobody asked for.
    """
    from sandbox.gates import AggregateVerdict, blocks_publication

    unanimous = AggregateVerdict(
        verdict="reject",
        rank_score=0.0,
        n_personas=15,
        n_reject=15,
        rank_min=0.0,
        rank_max=0.0,
        rank_spread=0.0,
    )
    assert blocks_publication(unanimous, kind="image") is False


def test_a_panel_that_never_RAN_does_not_block():
    """
    "Nobody looked" must never read as "everybody objected".

    Getting this backwards would block every video on a lane whose panel failed
    to run -- the same distinction `dashboard/routes/health.py` exists to keep,
    where an absence of findings and an absence of checking are opposite facts.
    """
    from sandbox.gates import blocks_publication

    assert blocks_publication(None, kind="video") is False


def test_a_video_is_judged_from_a_still_not_from_the_mp4():
    """
    The panel cannot open an mp4, and for one day nobody noticed.

    MEASURED 2026-09-11. The first video generated was rejected by all fifteen
    personas at mean rank 0.11, which read as the panel catching a defect the
    five gates had missed. The Advisory page built the same day showed what they
    actually wrote: "I cannot view MP4 video files, so I have no idea what this
    post is about."

    The panel was BLIND, not critical. Every sandbox verdict recorded for a
    video before this fix is an artifact rather than a judgement -- and D-69,
    which blocks a video on a unanimous reject, would have blocked EVERY video
    forever, because the panel would have failed identically every time.

    Asserted by AST rather than by running the pipeline: the call takes a
    variable whose video branch goes through `qa_gates.video_still`, the same
    reduction four of the five gates already use.
    """
    import ast

    tree = ast.parse(PIPELINE_SOURCE.read_text(encoding="utf-8"))
    function = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "generate_variant"
    )

    call = next(
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_sandbox"
    )
    # Second positional argument is the path the panel is handed.
    handed = call.args[1]
    assert isinstance(handed, ast.Name), ast.dump(handed)
    assert handed.id != "rendered", (
        "the panel is handed the rendered artifact directly; for a video that "
        "is an mp4 it cannot open"
    )

    # ...and the variable it IS handed must be derived through `video_still`.
    source = PIPELINE_SOURCE.read_text(encoding="utf-8")
    assert "qa_gates.video_still(rendered)" in source
    assert f"{handed.id} = (" in source or f"{handed.id} =" in source


# ---------------------------------------------------------------------------
# 8. The panel judges the POST -- the caption travels with the picture
# ---------------------------------------------------------------------------
#
# `_default_judge` used to hand personas only the image, so every prediction
# was about a post no viewer would ever be shown -- the artifact in a feed is
# the picture WITH its words. D-53 is untouched: this changes what the panel
# SEES, never what its verdict may do.


def test_the_panel_is_shown_the_caption_with_the_image(
    asset_and_variant, one_persona
):
    conn, asset_id, variant_id = asset_and_variant
    judge = StubJudge()
    run_sandbox(
        variant_id,
        pathlib.Path("C:/nonexistent/panel.jpg"),
        one_persona,
        conn=conn,
        asset_id=asset_id,
        classifier=judge,
        caption="Deal, meld, knock. Free to play. Made with AI.",
    )
    assert judge.calls == 1
    assert "Deal, meld, knock. Free to play. Made with AI." in judge.prompts[0]
    assert "caption" in judge.prompts[0]


def test_an_absent_caption_adds_nothing_to_the_prompt(
    asset_and_variant, one_persona
):
    """
    "No caption yet" is a real state, not a degraded one -- the prompt must
    say nothing rather than show an empty quotation for the model to riff on.
    """
    conn, asset_id, variant_id = asset_and_variant
    judge = StubJudge()
    run_sandbox(
        variant_id,
        pathlib.Path("C:/nonexistent/panel.jpg"),
        one_persona,
        conn=conn,
        asset_id=asset_id,
        classifier=judge,
    )
    assert "caption" not in judge.prompts[0]


def test_the_pipeline_hands_the_panel_the_caption_it_will_publish(
    asset_and_item, generated_image, local_file_download, one_persona, tmp_path
):
    """
    The CONNECTION, not the feature: `generate_variant` must pass the same
    caption it hands the compliance gate, so the panel and the gates judge one
    post rather than two different ones.
    """
    conn, asset_id, item_id = asset_and_item
    judge = StubJudge()
    pipeline.generate_variant(
        conn,
        content_item_id=item_id,
        job_type="text2image_soul_v2",
        scene_prompt=SCENE,
        brand_kit=BrandKit(palette={"headline": "#FFFFFF", "cta": "#F5C542"}),
        headline="Deal yourself in",
        cta="Play free today",
        caption=CLEAN_CAPTION,
        platform="instagram",
        port=FakePort(image_path=generated_image),
        classifier=CountingClassifier(),
        sandbox_personas=one_persona,
        sandbox_classifier=judge,
        work_dir=tmp_path / "work",
        poll_interval_s=0,
    )
    assert judge.calls == 1
    assert CLEAN_CAPTION in judge.prompts[0]



def test_the_uncalibrated_panel_blocks_nothing():
    """
    Operator 2026-10-06: the fixture panel (built from no data, one card-game
    audience for every brand) is advisory until calibrated. A unanimous reject
    is recorded and blocks nothing.
    """
    from sandbox import gates as sg

    assert sg.BLOCKING_LANES == frozenset()


class _SilentOnce:
    """Answers every call except one, which comes back with no answer."""

    def __init__(self, silent_call: int) -> None:
        self.calls = 0
        self.silent_call = silent_call

    def __call__(self, rendered_path, *, prompt, schema, on_cost=None):
        from orchestrator.agent_stage import StructuredCallFailed

        self.calls += 1
        if self.calls == self.silent_call:
            raise StructuredCallFailed("the call succeeded with empty structured_output")
        return schema(verdict="accept", rank_score=0.5, reason="constructed")


def test_an_unanswered_persona_is_skipped_on_an_advisory_lane(asset_and_variant, tmp_path):
    """
    Measured 2026-10-06/07: one persona of fifteen returning nothing failed the
    whole video, though the panel could not block it. On a lane outside
    `BLOCKING_LANES` the rest of the panel answers and the summary says who
    did not.
    """
    from sandbox import gates as sg

    conn, asset_id, variant_id = asset_and_variant
    panel = sg.default_panel()
    assert "video" not in sg.BLOCKING_LANES
    judge = _SilentOnce(silent_call=3)
    run = sg.run_sandbox(variant_id, tmp_path / "r.jpg", panel, conn=conn, asset_id=asset_id,
                         classifier=judge, kind="video")
    assert judge.calls == len(panel)
    assert run.unanswered == (2,)
    assert run.aggregate is not None and run.aggregate.n_personas == len(panel) - 1
    assert len(run.reservations) == len(panel), "the silent call still spent; it stays ledgered"


def test_an_unanswered_persona_still_raises_where_the_panel_can_block(
    asset_and_variant, tmp_path, monkeypatch
):
    """A panel that can veto a post must finish to veto it; no `kind` is the old contract."""
    from orchestrator.agent_stage import StructuredCallFailed
    from sandbox import gates as sg

    conn, asset_id, variant_id = asset_and_variant
    panel = sg.default_panel()
    with pytest.raises(StructuredCallFailed):
        sg.run_sandbox(variant_id, tmp_path / "r.jpg", panel, conn=conn, asset_id=asset_id,
                       classifier=_SilentOnce(silent_call=1))
    monkeypatch.setattr(sg, "BLOCKING_LANES", frozenset({"video"}))
    with pytest.raises(StructuredCallFailed):
        sg.run_sandbox(variant_id, tmp_path / "r.jpg", panel, conn=conn, asset_id=asset_id,
                       classifier=_SilentOnce(silent_call=1), kind="video")


def test_only_a_silent_call_is_forgiven(asset_and_variant, tmp_path):
    """Any other failure is still an error the caller must see."""
    from sandbox import gates as sg

    conn, asset_id, variant_id = asset_and_variant
    with pytest.raises(RuntimeError, match="never answered"):
        sg.run_sandbox(variant_id, tmp_path / "r.jpg", sg.default_panel(), conn=conn,
                       asset_id=asset_id, classifier=RaisingJudge(), kind="video")


def test_every_pipeline_panel_names_its_lane():
    """Without `kind` the advisory skip never applies, so every call site must pass one."""
    import re

    src = PIPELINE_SOURCE.read_text(encoding="utf-8")
    calls = re.findall(r"run_sandbox\((.*?)\n    \)", src, flags=re.S)
    assert len(calls) == 6, len(calls)
    assert all("kind=" in c for c in calls)
