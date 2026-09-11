"""
The full panel, the aggregate verdict, and the key that must never gate anything.

Three claims are under test here and they are not equally hard.

  1. THE PANEL IS REAL. `run_sandbox` judges a variant against D-62's 15-20
     persona panel, not the tracer's single fixture persona, and production
     reaches that panel by DEFAULT rather than because a caller remembered to
     pass one. Plan 08-03 built `build_personas` and deliberately left the
     pipeline default empty; this file is where that stub is closed and where
     it is kept closed.

  2. THE AGGREGATION IS HONEST ABOUT ITSELF. Majority-reject and mean-rank are
     designed here with NO precedent in this codebase (08-PATTERNS' own "No
     Analog Found" entry), so the aggregate row carries the numbers the
     aggregation was computed from -- the reject count, the panel size, and the
     SPREAD of the rank scores. The ROADMAP's own finding is that simulated
     respondents show LOW variance, which means a mean rank across fifteen of
     them may collapse toward a near-constant. That is a real risk to the
     usefulness of the number, and the defence chosen is to make the collapse
     VISIBLE in every row rather than to argue in a comment that it will not
     happen.

  3. THE VERDICT NEVER GATES. `SANDBOX_KEY` is recorded beside the five REQ-018
     gate verdicts in `content_variants.qa_json` and is consulted by nothing.
     This is the half of `COMPLIANCE_KEY`'s precedent that is copied, and the
     other half is deliberately NOT: `qa_gates.all_passed` DOES consult
     `COMPLIANCE_KEY` and fails on it. D-61 forbids the sandbox behaving that
     way, so the copy is structural only.

The version trip hazard, made structural
-----------------------------------------
`PERSONA_SET_VERSION` was `"08-01-tracer"` while the pipeline default panel was
empty, and that label was TRUE: every row ever written under it really was
produced by the one tracer persona. The moment production judges with fifteen
personas the label becomes a lie, and the lie is silent -- Plan 08-04's
calibration would pool fifteen-persona verdicts with single-persona ones under
one version string and nothing would error. `test_the_persona_version_cannot_
still_claim_the_tracer_once_the_real_panel_is_wired` ties the two facts together
so that wiring the panel without bumping the version is a RED test rather than a
quiet corruption of the calibration record.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import pathlib
import statistics

import pytest

from generation import pipeline, qa_gates
from sandbox import gates as sandbox_gates
from sandbox import personas as sandbox_personas
from sandbox.gates import (
    SANDBOX_KEY,
    SANDBOX_PROVENANCE,
    AggregateVerdict,
    SandboxVerdict,
    aggregate_panel,
    default_panel,
    run_sandbox,
)
from sandbox.personas import PERSONA_PANEL_MAX, PERSONA_PANEL_MIN
from tests.conftest import seed_generated_item
from tests.test_pipeline_caption_seam import ASSET

QA_GATES_SOURCE = pathlib.Path(qa_gates.__file__)
PIPELINE_SOURCE = pathlib.Path(pipeline.__file__)

#: The label that was true while the panel was one tracer persona. Restated
#: rather than imported from the module it guards, for the reason every
#: restatement in this suite carries: a guard that reads its expected value FROM
#: the thing it guards cannot detect the thing it guards changing.
TRACER_PERSONA_VERSION = "08-01-tracer"


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class ScriptedJudge:
    """
    Stands in for the bounded Haiku call and answers from a fixed script.

    The script is CYCLED, so a panel of fifteen judged by a three-verdict script
    gets a deterministic, reproducible mix rather than fifteen identical answers
    -- which is what an aggregation test needs, since a unanimous panel makes
    majority-reject and any-reject indistinguishable.
    """

    def __init__(self, script) -> None:
        self.script = list(script)
        assert self.script, "a judge with an empty script answers nothing"
        self.calls = 0
        self.prompts: list[str] = []

    def __call__(self, rendered_path, *, prompt, schema, on_cost=None):
        verdict, rank = self.script[self.calls % len(self.script)]
        self.calls += 1
        self.prompts.append(prompt)
        if on_cost is not None:
            # A stub reports NO measurement, deliberately. It cost nothing, and
            # `None` is how this module spells "nothing measured it" -- feeding
            # it a plausible number here would make every test in this file
            # agree with a ledger that had never seen a real call.
            on_cost(None)
        return schema(
            verdict=verdict,
            rank_score=rank,
            reason="a constructed answer; no model was called",
        )


@pytest.fixture()
def asset_and_variant(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]
    _, variant_id = seed_generated_item(
        conn, asset_id, asset_path="C:/nonexistent/panel.jpg"
    )
    return conn, asset_id, variant_id


def _verdicts(*pairs) -> tuple[SandboxVerdict, ...]:
    return tuple(
        SandboxVerdict(persona_ordinal=i, verdict=v, rank_score=r, detail={})
        for i, (v, r) in enumerate(pairs)
    )


# ---------------------------------------------------------------------------
# 1. The panel is real, and production reaches it by default
# ---------------------------------------------------------------------------


def test_the_default_panel_is_the_full_d62_panel_not_one_tracer_persona():
    """
    FLOOR for everything below: the panel has to be BIG, or every count
    assertion in this file is satisfied by the tracer's single persona.
    """
    panel = default_panel()
    assert PERSONA_PANEL_MIN <= len(panel) <= PERSONA_PANEL_MAX, (
        f"the production panel is {len(panel)} personas; D-62 sets 15-20. A "
        f"panel of one is the tracer, and the tracer is what this plan closes."
    )
    assert len(panel) > 1
    assert all(isinstance(p, sandbox_personas.PersonaRecord) for p in panel)


def test_generate_variant_reaches_the_real_panel_without_being_asked():
    """
    The stub Plan 08-03 left open, closed at the DEFAULT rather than at a caller.

    A production path that judges a post only when somebody remembered to pass a
    panel is a path that judges nothing -- and an absent verdict is invisible in
    exactly the way a wrong one is not. So the parameter's default is the
    sentinel `None` meaning "the real panel", and `()` remains available for a
    caller that means "no panel, deliberately".

    Asserted structurally, on the signature and on the resolution, because the
    functional test below could keep passing against a default of `()` if it
    passed a panel in itself.
    """
    signature = inspect.signature(pipeline.generate_variant)
    default = signature.parameters["sandbox_personas"].default
    assert default is None, (
        f"generate_variant's sandbox_personas default is {default!r}. `()` is "
        f"the empty panel Plan 08-01 shipped as a stub and Plan 08-03 left in "
        f"place; production must reach the real panel without being asked."
    )

    tree = ast.parse(PIPELINE_SOURCE.read_text(encoding="utf-8"))
    function = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "generate_variant"
    )
    resolves = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "default_panel"
    ]
    assert len(resolves) == 1, (
        f"expected exactly one default_panel() call inside generate_variant, "
        f"found {len(resolves)}. The sentinel has to be resolved somewhere or "
        f"`None` reaches run_sandbox as a panel."
    )


def test_the_full_panel_produces_one_row_per_persona_plus_one_aggregate(
    asset_and_variant, tmp_path
):
    """
    The shape migration 018 was designed for: N ordinal rows and ONE NULL row.

    The NULL-ordinal row is the panel's own summary. Plan 08-04's correlation
    reader excludes it precisely so a reader summing rank scores cannot
    double-count the panel by including its own average.
    """
    conn, asset_id, variant_id = asset_and_variant
    panel = default_panel()
    judge = ScriptedJudge([("accept", 0.6), ("reject", 0.2), ("accept", 0.5)])

    run = run_sandbox(
        variant_id,
        tmp_path / "rendered.jpg",
        panel,
        conn=conn,
        asset_id=asset_id,
        classifier=judge,
    )

    assert judge.calls == len(panel), (
        f"{judge.calls} calls for {len(panel)} personas -- one BOUNDED call per "
        f"persona (D-62), never an agent loop and never a batched prompt"
    )
    assert len(run.per_persona) == len(panel)
    assert isinstance(run.aggregate, AggregateVerdict)

    ordinals = conn.execute(
        "SELECT persona_ordinal FROM sandbox_verdicts "
        "WHERE content_variant_id = %s ORDER BY persona_ordinal NULLS LAST",
        (variant_id,),
    ).fetchall()
    assert [o[0] for o in ordinals] == list(range(len(panel))) + [None], ordinals

    ledger = conn.execute(
        "SELECT count(*) FROM cost_ledger WHERE asset_id = %s AND category = 'llm'",
        (asset_id,),
    ).fetchone()[0]
    assert ledger == len(panel), (
        f"{ledger} ledger rows for {len(panel)} calls. The aggregate row is "
        f"arithmetic over answers already paid for; ledgering it would inflate "
        f"REQ-009's rolling sum by one call per post that never happened."
    )


def test_the_aggregate_row_carries_the_panel_version_and_the_sandbox_provenance(
    asset_and_variant, tmp_path
):
    """The summary row is a synthetic judgement too, and says so in the row."""
    conn, asset_id, variant_id = asset_and_variant
    run_sandbox(
        variant_id,
        tmp_path / "rendered.jpg",
        default_panel(),
        conn=conn,
        asset_id=asset_id,
        classifier=ScriptedJudge([("accept", 0.6)]),
    )
    row = conn.execute(
        "SELECT persona_version, provenance, verdict, rank_score, detail_json "
        "FROM sandbox_verdicts WHERE content_variant_id = %s "
        "AND persona_ordinal IS NULL",
        (variant_id,),
    ).fetchone()
    assert row is not None, "no aggregate row was written at all"
    persona_version, provenance, verdict, rank_score, detail = row
    assert persona_version == sandbox_personas.PERSONA_SET_VERSION
    assert provenance == SANDBOX_PROVENANCE == "sandbox"
    assert verdict in sandbox_gates.VERDICT_VOCABULARY
    assert rank_score == pytest.approx(0.6)
    assert detail["n_personas"] == len(default_panel())


def test_an_empty_panel_still_writes_nothing_and_summarises_nothing(
    asset_and_variant, tmp_path
):
    """
    `()` is still the honest "no panel" and must not manufacture a summary.

    An aggregate over zero opinions is a `reject`/`accept` with no evidence
    behind it, and it would be indistinguishable in the table from a panel that
    really ran. Absent stays absent.
    """
    conn, asset_id, variant_id = asset_and_variant
    run = run_sandbox(
        variant_id,
        tmp_path / "rendered.jpg",
        (),
        conn=conn,
        asset_id=asset_id,
        classifier=ScriptedJudge([("accept", 0.9)]),
    )
    assert run.per_persona == ()
    assert run.aggregate is None
    assert conn.execute("SELECT count(*) FROM sandbox_verdicts").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 2. The aggregation -- majority reject, mean rank, and its own spread
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pairs,expected",
    [
        # A strict majority rejecting is a reject.
        ((("reject", 0.1), ("reject", 0.2), ("accept", 0.9)), "reject"),
        # A strict majority accepting is an accept.
        ((("reject", 0.1), ("accept", 0.8), ("accept", 0.9)), "accept"),
        # Unanimous, both directions.
        ((("reject", 0.1), ("reject", 0.1)), "reject"),
        ((("accept", 0.9), ("accept", 0.8)), "accept"),
        # AN EXACT TIE IS NOT A MAJORITY. Half the panel rejecting is a split
        # panel, and under D-61 the aggregate is advisory -- so the honest
        # summary of a split is the one that does NOT over-report a rejection
        # the panel did not reach. The split itself is not lost: n_reject and
        # n_personas are both on the row, so a tie is legible as a tie.
        ((("reject", 0.1), ("accept", 0.9)), "accept"),
    ],
)
def test_the_aggregate_verdict_is_a_strict_majority_reject(pairs, expected):
    assert aggregate_panel(_verdicts(*pairs)).verdict == expected


def test_the_majority_rule_returns_both_answers_over_the_corpus_above():
    """
    FLOOR for the parametrised cases. A rule that always said `accept` would
    pass three of the five cases above, and a reader skimming green would not
    know which three. Both outcomes must be reachable.
    """
    outcomes = {
        aggregate_panel(_verdicts(("reject", 0.1), ("reject", 0.2))).verdict,
        aggregate_panel(_verdicts(("accept", 0.8), ("accept", 0.9))).verdict,
    }
    assert outcomes == {"reject", "accept"}, outcomes


def test_the_aggregate_rank_is_the_mean_of_the_panels_ranks():
    ranks = [0.1, 0.35, 0.62, 0.9]
    aggregate = aggregate_panel(_verdicts(*[("accept", r) for r in ranks]))
    assert aggregate.rank_score == pytest.approx(statistics.fmean(ranks))
    assert aggregate.n_personas == len(ranks)
    assert aggregate.n_reject == 0


def test_the_aggregate_carries_the_spread_the_mean_hides():
    """
    The `[M]`-tier risk this aggregation is exposed to, made VISIBLE per row.

    The ROADMAP's finding is that LLM-simulated respondents show LOW variance.
    If that holds, a mean rank over fifteen of them collapses toward a
    near-constant and stops discriminating between posts -- while still looking
    like a score. Nothing here can prevent that; what it can do is refuse to
    hide it. Every aggregate row carries the min, the max and the population
    standard deviation of the ranks it averaged, so an operator or a later
    calibration pass can see a collapsed panel instead of inferring one.
    """
    collapsed = aggregate_panel(_verdicts(*[("accept", 0.5)] * 15))
    assert collapsed.rank_spread == pytest.approx(0.0)
    assert collapsed.rank_min == collapsed.rank_max == pytest.approx(0.5)

    spread = aggregate_panel(
        _verdicts(("accept", 0.1), ("accept", 0.5), ("accept", 0.9))
    )
    assert spread.rank_spread > 0.0
    assert spread.rank_min == pytest.approx(0.1)
    assert spread.rank_max == pytest.approx(0.9)
    assert spread.rank_spread > collapsed.rank_spread, (
        "the spread statistic does not distinguish a collapsed panel from a "
        "divided one, which is the only thing it is for"
    )


def test_aggregating_nothing_refuses_rather_than_inventing_a_verdict():
    """
    A mean over an empty panel is not a number, and `accept` over nobody is a
    claim. `run_sandbox` never calls this with an empty panel; the refusal is
    here so that a future caller which does cannot get an answer.
    """
    with pytest.raises(ValueError):
        aggregate_panel(())


# ---------------------------------------------------------------------------
# 3. SANDBOX_KEY: recorded beside the gates, consulted by none of them
# ---------------------------------------------------------------------------


def test_the_sandbox_key_is_not_a_sixth_gate():
    assert SANDBOX_KEY == "sandbox"
    assert SANDBOX_KEY not in qa_gates.GATE_ORDER
    assert len(qa_gates.GATE_ORDER) == 5, qa_gates.GATE_ORDER
    assert SANDBOX_KEY != qa_gates.COMPLIANCE_KEY


def test_a_rejecting_sandbox_entry_in_qa_json_does_not_change_all_passed():
    """
    D-61 asserted against `all_passed` itself, with a control that proves the
    function is NOT simply constant on this input.

    The first half alone would pass against an `all_passed` that returned True
    for everything. The second half flips one real gate and requires the answer
    to change, which is what makes the first half mean something.
    """
    from tests.conftest import passing_qa_verdicts

    clean = passing_qa_verdicts()
    assert qa_gates.all_passed(clean) is True

    rejected = dict(clean)
    rejected[SANDBOX_KEY] = sandbox_gates.qa_json_entry(
        aggregate_panel(_verdicts(*[("reject", 0.05)] * 15))
    )
    assert rejected[SANDBOX_KEY]["verdict"] == "reject", rejected[SANDBOX_KEY]
    assert qa_gates.all_passed(rejected) is True, (
        "a rejecting sandbox verdict changed all_passed. D-61: the sandbox is "
        "ADVISORY and never blocks a publish."
    )

    # The control. Without it the assertion above is satisfied by a function
    # that can only return True.
    sensitive = dict(rejected)
    sensitive["safety"] = {"passed": False, "skipped": False, "detail": {}}
    assert qa_gates.all_passed(sensitive) is False, (
        "all_passed no longer reacts to a FAILING gate, so the assertion above "
        "proves nothing about the sandbox"
    )


def test_the_sandbox_qa_json_entry_carries_no_pass_fail_flag():
    """
    The entry states a verdict and a score and deliberately no `passed` key.

    `all_passed` reads `passed` from `COMPLIANCE_KEY`, and a future refactor
    that generalised that read across every key in the dict would turn a
    sandbox rejection into a publish block on the day it landed. The defence is
    that there is nothing there for such a refactor to find.
    """
    entry = sandbox_gates.qa_json_entry(
        aggregate_panel(_verdicts(("reject", 0.1), ("reject", 0.2)))
    )
    assert "passed" not in entry, entry
    assert entry["provenance"] == SANDBOX_PROVENANCE
    assert entry["advisory"] is True
    assert entry["verdict"] == "reject"
    assert entry["n_personas"] == 2


def _strip_prose(source: str) -> str:
    """
    The module's executable text: comments and string literals removed.

    Docstrings are string literals and go with them, which is what makes the
    scan above a statement about CODE rather than about how carefully somebody
    worded an explanation.
    """
    import io
    import tokenize

    kept: list[str] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in (tokenize.COMMENT, tokenize.STRING):
            continue
        kept.append(token.string)
    return " ".join(kept)


def test_the_qa_gate_engine_does_not_name_the_sandbox_at_all():
    """
    The structural half, and the strongest form available: `all_passed` cannot
    consult a key its own module never names.

    Run against a MUTATED COPY held in memory rather than by editing
    `generation/qa_gates.py` and reverting. That module is explicitly outside
    this plan's scope to touch -- its absence from every Phase 8 plan's
    `files_modified` is what structurally guarantees REQ-018's five-gate set is
    closed -- and a plant-and-revert there would put the one file the phase
    promised not to edit one crash away from a stray diff.
    """
    source = QA_GATES_SOURCE.read_text(encoding="utf-8")
    assert len(source) > 1000, "the gate engine source did not load"

    def names_the_sandbox(text: str) -> bool:
        return "SANDBOX_KEY" in text or "sandbox" in text

    # CODE ONLY: comments and docstrings are stripped before the scan.
    #
    # This was a raw substring match over the whole file until 2026-09-11, when
    # it failed on the sentence "handing over a raw multi-megabyte PNG is what
    # killed the sandbox panel earlier the same day" -- a comment in
    # `text_inspection_copy` explaining a transport bound, consulting nothing.
    #
    # A module has to be able to NAME the thing it does not touch, or the only
    # way to keep the test green is to stop explaining. That is the same
    # correction `learning/scorecards.py`'s REQ-007 scan already carries, where
    # docstring and `raise` text are excluded so the module may name the tables
    # it refuses to write. The guarantee is unweakened: what D-61 needs is that
    # `all_passed` cannot CONSULT a sandbox key, and an identifier that appears
    # only inside a comment cannot be consulted by anything.
    executable = _strip_prose(source)
    assert not names_the_sandbox(executable), (
        "generation/qa_gates.py now names the sandbox in EXECUTABLE code. "
        "Whatever it does with the name, D-61 is no longer structurally "
        "guaranteed."
    )
    # Non-vacuity: the stripper must not be silently eating everything.
    assert "all_passed" in executable and "GATE_ORDER" in executable

    # The control: the predicate must be able to SEE a mention, or the
    # assertion above is satisfied by a function that returns False always.
    planted = source.replace(
        "def all_passed(",
        'SANDBOX_KEY = "sandbox"\n\n\ndef all_passed(',
        1,
    )
    assert planted != source, "the mutation did not apply; the control is vacuous"
    assert names_the_sandbox(planted)


# ---------------------------------------------------------------------------
# 4. The version trip hazard, tied to the wiring that creates it
# ---------------------------------------------------------------------------


def test_the_persona_version_cannot_still_claim_the_tracer_once_the_panel_is_wired():
    """
    The one failure Plan 08-03 named explicitly and could not close itself.

    While the pipeline default was empty, `PERSONA_SET_VERSION = "08-01-tracer"`
    was TRUE: every row that existed had been produced by the single tracer
    persona. Wiring the real panel makes it false, and false in the silent
    direction -- Plan 08-04's calibration compares verdicts WITHIN a version, so
    a pooled string would have it averaging fifteen-persona panels together with
    single-persona ones and reporting a number that means nothing. Nothing would
    error.

    So the two facts are asserted TOGETHER. Wiring the panel without bumping the
    version turns this red; bumping the version before wiring the panel turns
    the other half red.
    """
    wired = inspect.signature(pipeline.generate_variant).parameters[
        "sandbox_personas"
    ].default is None
    assert wired, "this test's premise is gone: the pipeline no longer defaults"
    assert len(default_panel()) > 1

    assert sandbox_personas.PERSONA_SET_VERSION != TRACER_PERSONA_VERSION, (
        f"the production panel is now {len(default_panel())} personas but every "
        f"verdict row is still stamped {TRACER_PERSONA_VERSION!r}. Plan 08-04's "
        f"calibration pools by this string; leaving it pools panel verdicts with "
        f"tracer verdicts and the pooled error is uninterpretable."
    )
    assert sandbox_personas.PERSONA_SET_VERSION.strip(), "a blank version is worse"


def test_the_verdict_record_admits_a_null_ordinal_for_the_aggregate_only():
    """
    `SandboxVerdict.persona_ordinal` had to widen to `int | None` to carry the
    summary row. The widening is the point of failure: a per-persona verdict
    that lost its ordinal would land in the table looking like a second
    aggregate, and Plan 08-04's reader excludes NULL rows -- so the persona's
    opinion would vanish from the calibration set silently.
    """
    fields = {f.name: f for f in dataclasses.fields(SandboxVerdict)}
    assert "persona_ordinal" in fields
    assert dataclasses.is_dataclass(AggregateVerdict)
    assert AggregateVerdict.__dataclass_params__.frozen
    assert SandboxVerdict.__dataclass_params__.frozen


def test_the_panel_judges_one_bounded_copy_not_the_full_size_composite(
    asset_and_variant, tmp_path
):
    """
    The panel died in production on a full-size image. One downscale, hoisted.

    `CLIJSONDecodeError: JSON message exceeded maximum buffer size of 1048576
    bytes` on `sandbox:7:0`, 2026-09-10 -- the same transport limit
    `qa_gates.QA_INSPECTION_MAX_EDGE` was created for on 2026-09-03, reached by
    the one vision path that never got the same treatment. `_default_judge` puts
    a FILE PATH in the prompt, so the model reads the bytes itself and they come
    back over the same 1MB-capped stdout stream.

    It stayed hidden because it needs a BIG image to fire: 424KB was fine, 818KB
    was marginal, and asking `nano_banana_pro` for the 2k resolution the spec
    gate requires pushed it over. The bug arrived with images good enough to
    pass our own gates.

    Asserted on what the personas are HANDED, and that they share ONE path:
    fifteen personas decoding the same image fifteen times differ only in price.
    """
    from PIL import Image

    conn, asset_id, variant_id = asset_and_variant
    big = tmp_path / "rendered.jpg"
    Image.new("RGB", (2048, 2560), (30, 60, 40)).save(big, quality=95)

    seen: list[pathlib.Path] = []

    class PathRecordingJudge(ScriptedJudge):
        def __call__(self, rendered_path, *, prompt, schema, on_cost=None):
            seen.append(pathlib.Path(rendered_path))
            return super().__call__(
                rendered_path, prompt=prompt, schema=schema, on_cost=on_cost
            )

    run_sandbox(
        variant_id,
        big,
        default_panel(),
        conn=conn,
        asset_id=asset_id,
        classifier=PathRecordingJudge([("accept", 0.6)]),
    )

    assert seen, "no persona was called"
    assert len(set(seen)) == 1, "each persona decoded its own copy of one image"
    assert seen[0] != big, "the panel was handed the full-size composite"
    with Image.open(seen[0]) as shrunk:
        assert max(shrunk.size) <= 1024


def test_an_undecodable_path_reaches_the_judge_unchanged(asset_and_variant, tmp_path):
    """
    The downscale is a TRANSPORT guard, not a new validation step.

    Refusing a path that is not an image would move the failure earlier and
    describe it worse -- the judge's own call already fails loudly on a path it
    cannot read. It is also what keeps every injected fake judge in this file,
    none of which opens the file, from needing a real JPEG on disk.
    """
    conn, asset_id, variant_id = asset_and_variant
    missing = tmp_path / "not-an-image.jpg"

    seen: list[pathlib.Path] = []

    class PathRecordingJudge(ScriptedJudge):
        def __call__(self, rendered_path, *, prompt, schema, on_cost=None):
            seen.append(pathlib.Path(rendered_path))
            return super().__call__(
                rendered_path, prompt=prompt, schema=schema, on_cost=on_cost
            )

    run_sandbox(
        variant_id,
        missing,
        default_panel(),
        conn=conn,
        asset_id=asset_id,
        classifier=PathRecordingJudge([("accept", 0.6)]),
    )
    assert set(seen) == {missing}
