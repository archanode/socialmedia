"""
REQ-017's second half: the self-heal that is not allowed to trust itself.

The property under test
------------------------
A self-heal that accepts its own output on faith is a MECHANISM FOR SILENTLY
INGESTING GARBAGE, and that is strictly worse than a scraper that fails loudly:
the corruption reaches the digest and the operator reads it as fact. So the heal
path here has three controls, and each one is proven by a mutation that turns a
test red rather than by a docstring claiming it works:

    ledger-before-call   the attempt is recorded BEFORE the model is asked, so a
                         crash mid-heal cannot lose the fact that a heal happened
    grammar cage         the candidate is constrained BEFORE it is ever executed
    validate-before-     the candidate is re-run against the page that triggered
    persist              the failure and validated by the SAME schema that
                         flagged it, before anything is stored

No SDK anywhere in this file. `model_call` is an injected seam, following
`generation/qa_gates.py`'s `classifier` precedent, so the whole heal loop is
exercised without a key, a network or a cent.
"""

from __future__ import annotations

import pathlib
from decimal import Decimal

import pytest

from db.spend_guard import SpendCapExceeded, check_spend_cap
from research import selector_heal, selectors
from research.selector_heal import (
    HEAL_MAX_BUDGET_USD,
    HealAlreadyAttempted,
    HealAttempts,
    HealRejected,
    HealValidationFailed,
    SelectorFix,
    SelectorGrammarRejected,
    check_selector_grammar,
    heal_selector,
    validate_and_persist,
)
from research.selectors import OutcomeKind, extract, load_selector, seed_default_selectors

PAGES = pathlib.Path(__file__).resolve().parent / "fixtures" / "research" / "pages"
TIKTOK = "tiktok-profile"


def page(name: str) -> str:
    return (PAGES / name).read_text(encoding="utf-8")


def seed_asset(conn) -> int:
    return conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('heal-asset', 'Heal Asset', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]


def failing_outcome(html: str):
    """The outcome the seeded selector actually produces on `html`."""
    default = selectors.DEFAULT_SELECTORS[TIKTOK]
    return extract(
        html,
        default.selector,
        default.selector_kind,
        template=selectors.TEMPLATES[TIKTOK],
    )


def code_only(module) -> str:
    """
    The module's CODE, with docstrings and comments removed.

    A raw `read_text()` scan for a forbidden name is the wrong instrument, and
    03-05 hit the same wall: this module's own docstring EXPLAINS why it must
    not fetch and why it must not import the SDK, naming both -- so a substring
    scan fails on the prose that forbids the thing. Delimiting to real code is
    what makes the assertion about behaviour instead of vocabulary, and it is
    strictly stricter: a name appearing in `ast.unparse` output is a name the
    interpreter will act on.
    """
    import ast

    tree = ast.parse(pathlib.Path(module.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        body = node.body
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            node.body = body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def fixed_model(selector: str, kind: str = "css"):
    """A model that always proposes one selector, and counts its invocations."""

    calls: list[dict] = []

    def model_call(prompt: str, schema, *, max_budget_usd, model):
        calls.append(
            {"prompt": prompt, "max_budget_usd": max_budget_usd, "model": model}
        )
        return SelectorFix(
            selector=selector, selector_kind=kind, rationale="the container moved"
        )

    model_call.calls = calls  # type: ignore[attr-defined]
    return model_call


# ---------------------------------------------------------------------------
# Criterion 2, first clause: broken -> working, end to end
# ---------------------------------------------------------------------------


def test_a_broken_selector_heals_to_a_working_replacement_and_is_recorded(
    clean_b5_tables,
):
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    html = page("tiktok_profile_selector_drift.html")
    outcome = failing_outcome(html)
    assert outcome.kind is OutcomeKind.EMPTY  # the trigger, not an assumption

    model = fixed_model("script#__UNIVERSAL_DATA_V2__")
    healed = heal_selector(
        conn,
        template=selectors.TEMPLATES[TIKTOK],
        page_html=html,
        outcome=outcome,
        asset_id=asset_id,
        attempts=HealAttempts(),
        model_call=model,
    )

    # The replacement WORKS -- proven by running it, not by the model saying so.
    assert healed.selector == "script#__UNIVERSAL_DATA_V2__"
    reextracted = extract(
        html, healed.selector, healed.selector_kind, template=selectors.TEMPLATES[TIKTOK]
    )
    assert reextracted.kind is OutcomeKind.OK
    assert len(reextracted.rows) == 2

    # It is persisted, with the heal metadata that makes churn visible.
    stored = load_selector(conn, TIKTOK)
    assert stored.selector == "script#__UNIVERSAL_DATA_V2__"
    assert stored.heal_count == 1
    assert stored.last_healed_at is not None

    # And the event carries both selectors, so "what changed" is answerable
    # without diffing two snapshots of the store (T-04-17).
    events = conn.execute(
        "SELECT category, detail FROM events WHERE category LIKE 'research.heal%' "
        "ORDER BY id"
    ).fetchall()
    categories = [row[0] for row in events]
    assert categories == ["research.heal_attempted", "research.heal_succeeded"]
    detail = events[-1][1]
    assert detail["template_id"] == TIKTOK
    assert detail["old_selector"] == selectors.DEFAULT_SELECTORS[TIKTOK].selector
    assert detail["new_selector"] == "script#__UNIVERSAL_DATA_V2__"


def test_a_malformed_but_non_empty_outcome_drives_the_same_heal_path(clean_b5_tables):
    """
    Criterion 2's second clause at the heal seam. The trigger is a page whose
    records exist, are non-empty and fail the schema -- and the malformed RAW
    OUTPUT must never reach persistence.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    html = page("tiktok_profile_malformed.html")
    outcome = failing_outcome(html)
    assert outcome.kind is OutcomeKind.MALFORMED
    assert outcome.reason == "schema_violation"

    # The healed selector for this page is the one that would work if the page
    # carried integers -- it does not, so heal must REJECT rather than persist.
    model = fixed_model("script#__UNIVERSAL_DATA_FOR_REHYDRATION__")
    with pytest.raises(HealValidationFailed):
        heal_selector(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            page_html=html,
            outcome=outcome,
            asset_id=asset_id,
            attempts=HealAttempts(),
            model_call=model,
        )

    # The store is untouched and no row of the malformed raw output exists
    # anywhere. "1.2M" never became a number.
    assert load_selector(conn, TIKTOK).heal_count == 0
    assert conn.execute("SELECT count(*) FROM competitor_posts").fetchone()[0] == 0


def test_the_in_band_refusal_page_heals_and_is_rejected_not_ingested(clean_b5_tables):
    """
    HTTP 200 carrying {"code":40101,"msg":"no permission"} -- 04-01's measured
    envelope. No selector fixes a refusal, so the heal MUST fail, and the
    failing heal is the whole value: it converts an empty week that nobody
    notices into a rejected candidate with a reason attached.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    html = page("tiktok_profile_inband_refusal.html")
    outcome = failing_outcome(html)
    assert outcome.reason == "in_band_refusal"

    with pytest.raises(HealRejected):
        heal_selector(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            page_html=html,
            outcome=outcome,
            asset_id=asset_id,
            attempts=HealAttempts(),
            model_call=fixed_model("script#__UNIVERSAL_DATA_FOR_REHYDRATION__"),
        )

    assert load_selector(conn, TIKTOK).heal_count == 0


# ---------------------------------------------------------------------------
# Validate before persist -- the control the whole plan turns on
# ---------------------------------------------------------------------------


def test_a_candidate_failing_revalidation_is_never_persisted(clean_b5_tables):
    """
    MUTATION (a) TARGET. Skip the re-run validation in `validate_and_persist`
    and persist directly: this test must go red.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    html = page("tiktok_profile_selector_drift.html")
    outcome = failing_outcome(html)

    # Syntactically fine, passes the grammar cage, and matches nothing on this
    # page. Exactly the plausible-looking wrong answer the cage cannot catch and
    # only a re-run can.
    with pytest.raises(HealValidationFailed) as caught:
        heal_selector(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            page_html=html,
            outcome=outcome,
            asset_id=asset_id,
            attempts=HealAttempts(),
            model_call=fixed_model("div.video-feed-item"),
        )

    assert "div.video-feed-item" in str(caught.value)
    assert caught.value.candidate == "div.video-feed-item"

    stored = load_selector(conn, TIKTOK)
    assert stored.selector == selectors.DEFAULT_SELECTORS[TIKTOK].selector
    assert stored.heal_count == 0

    rejected = conn.execute(
        "SELECT detail FROM events WHERE category = 'research.heal_rejected'"
    ).fetchall()
    assert len(rejected) == 1
    assert rejected[0][0]["candidate"] == "div.video-feed-item"


def test_revalidation_runs_against_the_triggering_page_not_a_refetch(clean_b5_tables):
    """
    "The SAME page" is load-bearing. `validate_and_persist` takes the html as an
    argument and there is no fetch seam for it to reach for -- a refetch would
    validate the candidate against different bytes from the ones that failed,
    and a page that has since recovered would bless a broken selector.
    """
    conn = clean_b5_tables
    seed_asset(conn)
    seed_default_selectors(conn)

    source = code_only(selector_heal)
    for forbidden in ("httpx", "requests", "urlopen", "launch_scrape_job"):
        assert forbidden not in source, (
            f"research/selector_heal.py mentions {forbidden!r}; the heal path "
            "must validate against the html it was handed, never a fresh fetch"
        )

    html = page("tiktok_profile_selector_drift.html")
    stored = validate_and_persist(
        conn,
        template=selectors.TEMPLATES[TIKTOK],
        candidate=SelectorFix(
            selector="script#__UNIVERSAL_DATA_V2__",
            selector_kind="css",
            rationale="moved",
        ),
        page_html=html,
        previous_selector=selectors.DEFAULT_SELECTORS[TIKTOK].selector,
    )
    assert stored.heal_count == 1


def test_the_schema_used_for_revalidation_is_the_one_the_store_names(
    clean_b5_tables,
):
    """
    Criterion 2 says the SAME schema that flagged the failure. The template
    carries it and `selector_store.schema_name` records it; a mismatch between
    the two is a configuration error and must refuse rather than validate
    against whichever one the caller happened to pass.
    """
    conn = clean_b5_tables
    seed_asset(conn)
    seed_default_selectors(conn)
    conn.execute(
        "UPDATE selector_store SET schema_name = 'SomeOtherModel' "
        "WHERE template_id = %s",
        (TIKTOK,),
    )

    with pytest.raises(HealRejected) as caught:
        validate_and_persist(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            candidate=SelectorFix(
                selector="script#__UNIVERSAL_DATA_V2__",
                selector_kind="css",
                rationale="moved",
            ),
            page_html=page("tiktok_profile_selector_drift.html"),
            previous_selector="script#x",
        )
    assert "SomeOtherModel" in str(caught.value)


# ---------------------------------------------------------------------------
# The grammar cage -- rejected BEFORE execution
# ---------------------------------------------------------------------------

INJECTION_CORPUS = [
    "javascript:alert(1)",
    "JaVaScRiPt:alert(1)",
    'a[href="https://evil.test/x"]',
    'div[onclick="alert(1)"]',
    "<script>alert(1)</script>",
    "div; DROP TABLE selector_store",
    "x\" ; fetch('http://evil.test')",
    "div{color:red}",
    "script#a\nscript#b",
    "div[data-x='\x00']",
    "",
    "   ",
    "d" * 400,
    "url(http://evil.test)",
    "//*[document('http://evil.test')]",
    "\\65 vil",
]

#: LEGAL in the source language, REFUSED by the cage -- and the distinction from
#: INJECTION_CORPUS is the point. Every entry here is grammar a real parser
#: accepts: `(...)` grouping is ordinary XPath 1.0, and a frontier model asked to
#: repair a selector will produce it. The cage is narrower than XPath on purpose
#: (see `_check_paren_productions`), so these must be REFUSED -- but refused as
#: `SelectorGrammarRejected`, the class every caller dead-letters on.
#:
#: The exception class is named rather than caught as `HealRejected` on purpose.
#: The 04 review's CR-01 was that these three raised `AttributeError`, which is
#: not a `HealRejected` subclass, escaped `ingest_competitor_posts`' per-template
#: dead letter and `_canary_one`'s handler, failed the scrape stage, and cost the
#: whole weekly digest. A `pytest.raises(HealRejected)` here would have gone red
#: on that bug too, but only by accident of the taxonomy; naming the class is
#: what pins the contract.
LEGAL_GRAMMAR_THE_CAGE_STILL_REFUSES = [
    "//div[(@id='x')]",
    "//a[contains(@href,'x') and (1=1)]",
    "div, (span)",
]


VALID_CSS = [
    "script#__UNIVERSAL_DATA_FOR_REHYDRATION__",
    "div.post-card > a.link",
    'script[type="application/json"]',
    "ul li:nth-child(2)",
    "article:not(.pinned)",
    "main section article a",
]

VALID_XPATH = [
    '//script[@id="__UNIVERSAL_DATA_FOR_REHYDRATION__"]',
    '//div[contains(@class, "post")]/a',
    "//article//a[@href]",
]


@pytest.mark.parametrize("candidate", INJECTION_CORPUS)
def test_the_grammar_cage_rejects_the_injection_corpus(candidate):
    """MUTATION (c) TARGET. Disable the allowlist and these must go red."""
    with pytest.raises(SelectorGrammarRejected):
        check_selector_grammar(candidate, "css")
    with pytest.raises(SelectorGrammarRejected):
        check_selector_grammar(candidate, "xpath")


@pytest.mark.parametrize("candidate", LEGAL_GRAMMAR_THE_CAGE_STILL_REFUSES)
def test_a_bare_grouping_paren_is_refused_not_crashed_on(candidate):
    """
    04 review CR-01. A `(` with no identifier in front of it is REFUSED.

    Two properties, and the second is the one that regressed:
      1. it does not pass the cage (the candidate never reaches `extract`);
      2. the refusal is a `SelectorGrammarRejected`, so a caller's
         `except HealRejected` dead-letters the template instead of the
         exception escaping and failing the stage.
    """
    for kind in ("css", "xpath"):
        with pytest.raises(SelectorGrammarRejected):
            check_selector_grammar(candidate, kind)


@pytest.mark.parametrize("candidate", VALID_CSS)
def test_the_grammar_cage_admits_real_css_selectors(candidate):
    """A cage that rejects everything is not a cage, it is an outage."""
    check_selector_grammar(candidate, "css")


@pytest.mark.parametrize("candidate", VALID_XPATH)
def test_the_grammar_cage_admits_real_xpath_expressions(candidate):
    check_selector_grammar(candidate, "xpath")


def test_a_caged_candidate_is_rejected_before_extract_ever_runs_it(
    clean_b5_tables, monkeypatch
):
    """
    "Before it is ever executed" is the claim, so this observes the CALL rather
    than the outcome. With the cage removed, extract() runs the injected string
    and this assertion fires.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    ran: list[str] = []
    real_extract = selectors.extract

    def spy(html, selector, kind, *, template):
        ran.append(selector)
        return real_extract(html, selector, kind, template=template)

    monkeypatch.setattr(selector_heal, "extract", spy)

    html = page("tiktok_profile_selector_drift.html")
    with pytest.raises(SelectorGrammarRejected):
        heal_selector(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            page_html=html,
            outcome=failing_outcome(html),
            asset_id=asset_id,
            attempts=HealAttempts(),
            model_call=fixed_model('a[href="https://evil.test/x"]'),
        )

    assert ran == [], f"extract() executed a caged candidate: {ran}"


def test_the_paren_production_rule_is_not_a_substring_blocklist():
    """
    The cage's primary control is a PRODUCTION check, not a list of bad words:
    every '(' must follow an allowlisted functional pseudo-class (CSS) or
    function name (XPath). `alert(`, `fetch(`, `eval(` and anything else nobody
    thought of are rejected by the same rule that admits `:nth-child(`.
    """
    check_selector_grammar("li:nth-child(3)", "css")
    check_selector_grammar('//a[contains(@href, "x")]', "xpath")
    for bad in ["li:totally-made-up(3)", "div:alert(1)", "span:eval(0)"]:
        with pytest.raises(SelectorGrammarRejected):
            check_selector_grammar(bad, "css")
    with pytest.raises(SelectorGrammarRejected):
        check_selector_grammar("//a[madeup(@href)]", "xpath")


def test_a_candidate_that_does_not_compile_is_rejected_as_grammar():
    """The compile check is the third layer: something that passes the
    characters and the productions must still BE a selector."""
    with pytest.raises(SelectorGrammarRejected):
        check_selector_grammar("div[[unclosed", "css")
    with pytest.raises(SelectorGrammarRejected):
        check_selector_grammar("//div[", "xpath")


def test_selector_grammar_rejected_is_a_heal_rejection():
    """
    spend_guard's inheritance rule, applied here: a caller writing
    `except HealRejected: dead-letter` is already correct for a caged candidate
    without having to know the class exists.
    """
    assert issubclass(SelectorGrammarRejected, HealRejected)
    assert issubclass(HealValidationFailed, HealRejected)
    assert issubclass(HealAlreadyAttempted, HealRejected)


# ---------------------------------------------------------------------------
# Money: the ledger row exists before the model is asked
# ---------------------------------------------------------------------------


def test_the_cost_ledger_row_is_written_before_the_model_call(clean_b5_tables):
    """
    MUTATION (b) TARGET. Move the INSERT after the model call and this goes red.

    ORDERING, observed at the fake -- not presence. A test asserting only that
    a row exists afterwards passes identically against a ledger written last,
    and a ledger written last is lost by exactly the crash it exists to survive.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    seen: dict = {}

    def model_call(prompt, schema, *, max_budget_usd, model):
        seen["ledger_rows"] = conn.execute(
            "SELECT count(*) FROM cost_ledger"
        ).fetchone()[0]
        seen["attempt_events"] = conn.execute(
            "SELECT count(*) FROM events WHERE category = 'research.heal_attempted'"
        ).fetchone()[0]
        seen["amount"] = conn.execute(
            "SELECT amount_usd, agent_role, category, provider FROM cost_ledger"
        ).fetchone()
        return SelectorFix(
            selector="script#__UNIVERSAL_DATA_V2__",
            selector_kind="css",
            rationale="moved",
        )

    html = page("tiktok_profile_selector_drift.html")
    heal_selector(
        conn,
        template=selectors.TEMPLATES[TIKTOK],
        page_html=html,
        outcome=failing_outcome(html),
        asset_id=asset_id,
        attempts=HealAttempts(),
        model_call=model_call,
    )

    assert seen["ledger_rows"] == 1, "the model was asked before the spend was recorded"
    assert seen["attempt_events"] == 1, "the attempt was not recorded before the call"

    amount, agent_role, category, provider = seen["amount"]
    # The BUDGET is recorded, not an actual, because no actual exists yet. It
    # over-records rather than under-records, which is the safe direction for a
    # circuit breaker.
    assert amount == Decimal(str(HEAL_MAX_BUDGET_USD))
    assert (agent_role, category, provider) == ("researcher", "llm", "anthropic")


def test_the_model_call_carries_a_budget_and_a_truncated_prompt(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    model = fixed_model("script#__UNIVERSAL_DATA_V2__")
    html = page("tiktok_profile_selector_drift.html")
    heal_selector(
        conn,
        template=selectors.TEMPLATES[TIKTOK],
        page_html=html,
        outcome=failing_outcome(html),
        asset_id=asset_id,
        attempts=HealAttempts(),
        model_call=model,
    )

    call = model.calls[0]  # type: ignore[attr-defined]
    assert call["max_budget_usd"] == HEAL_MAX_BUDGET_USD
    assert call["model"] == selector_heal.HEAL_MODEL
    # The page is HOSTILE input and it is capped. An uncapped excerpt is an
    # uncapped prompt, which is an uncapped bill on a page an attacker controls.
    assert len(call["prompt"]) < selector_heal.HEAL_PROMPT_HTML_CHARS + 4000
    assert TIKTOK in call["prompt"]


def test_an_over_cap_ledger_refuses_the_heal_before_it_costs_anything(
    clean_b5_tables,
):
    """
    REQ-009 fail-closed, with the CAP injected and the REAL guard deciding --
    conftest's rule: never seed real-cap-sized amounts, and never fake the
    function under test.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)
    conn.execute(
        "INSERT INTO cost_ledger (asset_id, agent_role, provider, category, amount_usd) "
        "VALUES (%s, 'researcher', 'anthropic', 'llm', %s)",
        (asset_id, Decimal("1.50")),
    )

    model = fixed_model("script#__UNIVERSAL_DATA_V2__")
    html = page("tiktok_profile_selector_drift.html")

    with pytest.raises(SpendCapExceeded):
        heal_selector(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            page_html=html,
            outcome=failing_outcome(html),
            asset_id=asset_id,
            attempts=HealAttempts(),
            model_call=model,
            spend_check=lambda c, a: check_spend_cap(c, a, Decimal("1.00"), 7),
        )

    assert model.calls == []  # type: ignore[attr-defined]
    assert conn.execute("SELECT count(*) FROM cost_ledger").fetchone()[0] == 1


def test_the_production_spend_check_is_the_real_guard(clean_b5_tables):
    """
    The seam above is injectable, so the DEFAULT has to be proven wired --
    03-05's lesson that a module tested in isolation looks identical to a wired
    one in a green suite. This calls the production default directly against the
    operator's real configured cap.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    spent = selector_heal._default_spend_check(conn, asset_id)
    assert isinstance(spent, Decimal)
    assert conn.execute("SELECT count(*) FROM cost_ledger").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# Bounded: one heal per template per run
# ---------------------------------------------------------------------------


def test_a_second_heal_for_the_same_template_in_one_run_is_refused(clean_b5_tables):
    """
    T-04-16. A page that has permanently changed would otherwise be re-healed on
    every target in the run, every run, forever -- a budget leak whose only
    symptom is a bill.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    attempts = HealAttempts()
    html = page("tiktok_profile_selector_drift.html")
    model = fixed_model("script#__UNIVERSAL_DATA_V2__")

    heal_selector(
        conn,
        template=selectors.TEMPLATES[TIKTOK],
        page_html=html,
        outcome=failing_outcome(html),
        asset_id=asset_id,
        attempts=attempts,
        model_call=model,
    )

    with pytest.raises(HealAlreadyAttempted):
        heal_selector(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            page_html=html,
            outcome=failing_outcome(html),
            asset_id=asset_id,
            attempts=attempts,
            model_call=model,
        )

    assert len(model.calls) == 1  # type: ignore[attr-defined]
    assert conn.execute("SELECT count(*) FROM cost_ledger").fetchone()[0] == 1


def test_a_failed_heal_still_consumes_the_run_s_one_attempt(clean_b5_tables):
    """
    The attempt is claimed BEFORE the model call, not after a success. Claiming
    on success only would let a permanently-broken template retry on every
    target in the run -- which is the exact loop the bound exists to close.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    attempts = HealAttempts()
    html = page("tiktok_profile_selector_drift.html")

    with pytest.raises(HealValidationFailed):
        heal_selector(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            page_html=html,
            outcome=failing_outcome(html),
            asset_id=asset_id,
            attempts=attempts,
            model_call=fixed_model("div.nothing-here"),
        )

    with pytest.raises(HealAlreadyAttempted):
        heal_selector(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            page_html=html,
            outcome=failing_outcome(html),
            asset_id=asset_id,
            attempts=attempts,
            model_call=fixed_model("script#__UNIVERSAL_DATA_V2__"),
        )


def test_a_model_that_never_answers_is_a_rejection_not_a_pass(clean_b5_tables):
    """
    `run_structured_call` raises rather than returning a sentinel, for the
    reason its own docstring gives. The heal path must not convert that back
    into something a caller can mistake for success.
    """
    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    from orchestrator.agent_stage import StructuredCallFailed

    def model_call(prompt, schema, *, max_budget_usd, model):
        raise StructuredCallFailed("the stream ended with no ResultMessage")

    html = page("tiktok_profile_selector_drift.html")
    with pytest.raises(HealRejected):
        heal_selector(
            conn,
            template=selectors.TEMPLATES[TIKTOK],
            page_html=html,
            outcome=failing_outcome(html),
            asset_id=asset_id,
            attempts=HealAttempts(),
            model_call=model_call,
        )

    assert load_selector(conn, TIKTOK).heal_count == 0


# ---------------------------------------------------------------------------
# The tripwire 04-01 and Phase 3 both depend on
# ---------------------------------------------------------------------------


def test_the_heal_module_reaches_the_sdk_only_through_run_structured_call():
    """
    `tests/test_permission_discipline.py` asserts the SDK's `query` entrypoint
    appears in exactly ONE module, which is what makes "every query carries a
    budget and a schema" checkable. Widening that list for this module would
    convert a structural guarantee into a list somebody appends to.
    """
    source = code_only(selector_heal)
    assert "claude_agent_sdk" not in source
    assert "run_structured_call" in source


def test_the_production_model_call_really_drives_run_structured_call(
    clean_b5_tables, monkeypatch
):
    """
    The default `model_call` proven WIRED, not merely named in the source.

    Every other test here injects a fake at the seam, which leaves the seam's
    own default untested -- 03-05's built-but-unwired shape, and the reason the
    `spend_check` default gets the same treatment above. `generation/qa_gates.py`
    exercises its `_default_classifier` only in a LIVE slow test; this does
    better for free by faking one layer lower.

    The SDK's `query` is replaced and NOTHING ELSE is. So this run exercises the
    real `_default_model_call`, the real `run_structured_call`, the real
    `build_agent_options` (including the budget landing on the options object),
    and the real `SelectorFix` validation of the model's payload. Zero cost, and
    every link but the network.
    """
    import orchestrator.agent_stage as agent_stage
    from tests.agent_fakes import RecordingQuery, success_stream

    conn = clean_b5_tables
    asset_id = seed_asset(conn)
    seed_default_selectors(conn)

    query = RecordingQuery(
        success_stream(
            {
                "selector": "script#__UNIVERSAL_DATA_V2__",
                "selector_kind": "css",
                "rationale": "the rehydration container id rotated",
            }
        )
    )
    monkeypatch.setattr(agent_stage, "_default_query_fn", lambda: query)

    html = page("tiktok_profile_selector_drift.html")
    healed = heal_selector(
        conn,
        template=selectors.TEMPLATES[TIKTOK],
        page_html=html,
        outcome=failing_outcome(html),
        asset_id=asset_id,
        attempts=HealAttempts(),
        # No model_call: the PRODUCTION default is what runs.
    )

    assert healed.selector == "script#__UNIVERSAL_DATA_V2__"
    assert healed.heal_count == 1

    assert len(query.calls) == 1
    options = query.options_seen[0]
    assert options.max_budget_usd == HEAL_MAX_BUDGET_USD
    assert options.model == selector_heal.HEAL_MODEL
    # The hostile page really did reach the prompt, truncated.
    assert "UNTRUSTED PAGE CONTENT" in query.calls[0]["prompt"]


def test_the_heal_module_never_writes_invariants():
    """REQ-008. The self-heal writes selectors; it has no business anywhere near
    the file that holds the spend cap and the evidence thresholds."""
    source = code_only(selector_heal)
    assert "invariants.yaml" not in source
    assert "write_text" not in source
    assert "open(" not in source
