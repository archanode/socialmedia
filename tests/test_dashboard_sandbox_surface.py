"""
The advisory verdict on the operator's screen, and the button it must not touch.

D-61 is a UI property as much as a pipeline one. `tests/test_sandbox_pipeline.py`
already proves the sandbox cannot change `is_selected`; this file proves the
other place the same rule could be broken quietly -- the screen where a human
decides. A queue that hid, greyed, reordered or re-worded the approve action on
a `reject` would be giving an unvalidated signal a veto, just through the
interface instead of through the code path. The ROADMAP's finding is that
LLM-simulated audience response is `[M]` at best as a predictor, and criterion 5
requires predictive validity to be reported UNKNOWN until real KPIs exist. A
veto exercised through a missing button is still a veto, and it is the harder
one to notice -- you never see the posts it killed.

So the central test here is a NEGATIVE, and it is stated as one:
`test_a_rejecting_panel_leaves_the_approve_action_exactly_as_it_was` renders the
same row twice, once with a rejecting verdict and once with none, and requires
the form to be byte-identical.

The other half is containment. `dashboard/` gained a READ of `sandbox_verdicts`
in this plan, and reads are explicitly allowed -- `tests/test_sandbox_writer.py`
says forbidding them would forbid the only thing that makes writing the table
worthwhile. What is not allowed is `dashboard/` composing its own SQL against
it, because a package that composes one statement is one refactor from
composing an INSERT, in the layer least able to notice. That is asserted by a
scan over the real package, with the scan itself demonstrated against a
violation planted on disk (see the SUMMARY).
"""

from __future__ import annotations

import ast
import pathlib
import re

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from dashboard.app import app
from dashboard.routes import approvals as approvals_route
from sandbox.gates import (
    SANDBOX_PROVENANCE,
    StoredAggregateVerdict,
    read_aggregate_verdict,
    read_aggregate_verdicts,
)
from sandbox.personas import PERSONA_SET_VERSION
from tests.conftest import seed_generated_item, seed_pending_approval

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DASHBOARD = REPO_ROOT / "dashboard"

#: The table `dashboard/` may READ through the accessor and must never name in
#: SQL of its own. Restated rather than imported, for the reason every guard in
#: this suite restates its expected value: one that reads the name FROM the
#: thing it guards is disarmed by editing the thing it guards.
VERDICT_TABLE = "sandbox_verdicts"

CAPTION = "A quiet table, three cards down. AI-generated."
ASSET_PATH_HOLDER: dict[str, str] = {}


@pytest.fixture(scope="module", autouse=True)
def _signed_asset_file(tmp_path_factory):
    """
    Really-signed bytes, matching `test_dashboard_approvals.py`'s fixture.

    The queue itself does not verify provenance, but the row it renders comes
    from `pending_approval_rows`, and a fixture that diverged from the one the
    approval tests use would be testing a different queue.
    """
    from generation import c2pa_embed

    work = tmp_path_factory.mktemp("sandbox-surface")
    raw = work / "composite.jpg"
    Image.new("RGB", (1080, 1350), (28, 64, 44)).save(raw, quality=92)
    path = c2pa_embed.embed_manifest(
        raw,
        work / "final-sandbox-0.jpg",
        model="text2image_soul_v2",
        prompt_digest=c2pa_embed.digest_prompt("a card table still life"),
        signing_dir=tmp_path_factory.mktemp("c2pa-signer-sandbox"),
    )
    ASSET_PATH_HOLDER["path"] = str(path)
    yield path
    ASSET_PATH_HOLDER.clear()


def _seed_channel(conn, asset_id, handle="@sandbox_ig"):
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, 'instagram', %s, 'active', 'gated') RETURNING id",
        (asset_id, handle),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, status) "
        "VALUES (%s, 'zernio-acct', 'active')",
        (channel_id,),
    )
    return channel_id


def _write_aggregate(
    conn,
    variant_id,
    *,
    verdict="reject",
    rank_score=0.21,
    n_personas=15,
    n_reject=11,
    rank_spread=0.04,
    persona_version=None,
):
    """
    A NULL-ordinal aggregate row, written the way `run_sandbox` writes one.

    Raw SQL rather than driving `run_sandbox`, and deliberately: this file is
    about the READ and the RENDER. Seeding through the writer under test in
    another file would make "the queue shows the verdict" indistinguishable from
    "the queue shows what run_sandbox happened to return", and it would drag
    fifteen stub judge calls into a dashboard test.
    """
    conn.execute(
        "INSERT INTO sandbox_verdicts "
        "(content_variant_id, persona_version, persona_ordinal, verdict, "
        " rank_score, provenance, detail_json) "
        "VALUES (%s, %s, NULL, %s, %s, %s, %s)",
        (
            variant_id,
            persona_version or PERSONA_SET_VERSION,
            verdict,
            rank_score,
            SANDBOX_PROVENANCE,
            f'{{"n_personas": {n_personas}, "n_reject": {n_reject}, '
            f'"rank_spread": {rank_spread}}}',
        ),
    )


@pytest.fixture()
def queued(clean_b5_tables, clean_capability_probes):
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) "
        "VALUES ('sandbox-surface-asset', 'Sandbox Surface', 'active') RETURNING id"
    ).fetchone()[0]
    _seed_channel(conn, asset_id)
    item_id, variant_id = seed_generated_item(
        conn, asset_id, asset_path=ASSET_PATH_HOLDER["path"], caption=CAPTION
    )
    approval_id = seed_pending_approval(conn, item_id)
    return conn, approval_id, item_id, variant_id


def _text(html: str) -> str:
    return " ".join(html.split())


def _approve_form(html: str) -> str:
    """
    The approve form's markup, or "" if there is none.

    SELECTED BY ITS ACTION, NOT BY BEING FIRST ON THE PAGE. The original
    helper took `re.search(r"<form\\b.*?</form>")` -- the first form in the
    document -- which was the approve form right up until Plan 09-01 put the
    project selector's own `<form method="get">` into `base.html`'s shared
    nav. From that commit on, every page in this dashboard opens with a form
    that has nothing to do with approvals, and this helper returned THAT one.

    THE VACUITY FLOOR DID ITS JOB, and that is the part worth keeping.
    `assert "Approve" in clean` went red immediately -- so this never became a
    test that passed while proving nothing, which is the failure mode the
    floor exists to prevent. What it DID become is a test that was red for a
    reason with no bearing on its own subject: it could no longer tell "the
    sandbox vetoed the operator's button" from "the helper grabbed the wrong
    form", because both arrive as the same red. A guard that catches the
    displacement is not the same as a selector that cannot be displaced, and
    only the second one leaves D-61 actually under test.

    Matching on `action="/approvals/<id>/approve"` ties the helper to the
    thing the test is about. The count floor below is the other half -- a
    helper that finds two forms and returns one of them is back to guessing,
    and `approvals_row.html` really does render a second `/approve` form in
    its `retry` branch.
    """
    forms = re.findall(r"<form\b.*?</form>", html, flags=re.S)
    approve = [f for f in forms if re.search(r'action="/approvals/\d+/approve"', f)]
    assert len(approve) <= 1, (
        f"{len(approve)} approve forms on the page; this helper returns one and "
        "the comparison would silently be about whichever came first"
    )
    return approve[0] if approve else ""


# ---------------------------------------------------------------------------
# 1. The verdict is on the screen
# ---------------------------------------------------------------------------


def test_a_judged_variant_shows_its_verdict_rank_and_provenance(queued):
    conn, _, _, variant_id = queued
    _write_aggregate(conn, variant_id)

    with TestClient(app) as client:
        response = client.get("/approvals")
    assert response.status_code == 200
    body = _text(response.text)

    assert CAPTION in body, (
        "the queue row itself did not render, so every assertion below would be "
        "about an empty page"
    )
    assert "reject" in body
    assert "11/15" in body, body
    assert "0.21" in body
    assert SANDBOX_PROVENANCE in body
    assert PERSONA_SET_VERSION in body
    assert "predictive validity is UNKNOWN" in body, (
        "the verdict is on screen without the one caveat criterion 5 requires "
        "to travel with it"
    )


def test_an_unjudged_variant_renders_the_queue_with_no_verdict_block(queued):
    """
    The honest empty case. A row with no panel verdict must not render an
    invented one, and must not fail to render.
    """
    conn, _, _, _ = queued
    with TestClient(app) as client:
        response = client.get("/approvals")
    body = _text(response.text)
    assert CAPTION in body, "the unjudged row did not render at all"
    assert "Simulated panel" not in body
    assert conn.execute("SELECT count(*) FROM sandbox_verdicts").fetchone()[0] == 0


def test_the_row_shows_the_version_the_ROW_carries_not_the_modules_current_one(
    queued,
):
    """
    A verdict written under an older panel must display THAT panel's version.

    Stamping a version per row (Plan 08-03) exists so a panel revision cannot
    silently re-label the history preceding it. Rendering
    `PERSONA_SET_VERSION` instead of the stored value would undo that in the one
    place a human actually reads it -- and this is not hypothetical: every row
    written before Plan 08-05 carries `08-01-tracer`.
    """
    conn, _, _, variant_id = queued
    _write_aggregate(conn, variant_id, persona_version="08-01-tracer")
    assert PERSONA_SET_VERSION != "08-01-tracer", (
        "this test's premise is gone: the version was never bumped"
    )

    with TestClient(app) as client:
        body = _text(client.get("/approvals").text)
    assert "08-01-tracer" in body
    assert PERSONA_SET_VERSION not in body


# ---------------------------------------------------------------------------
# 2. D-61: the button is untouched
# ---------------------------------------------------------------------------


def test_a_rejecting_panel_leaves_the_approve_action_exactly_as_it_was(queued):
    """
    The negative this file exists for, asserted by COMPARISON rather than by a
    list of properties.

    Checking "the button is present" and "it has no disabled attribute" is a
    list, and a list is exactly what a later change slips past -- a `secondary`
    class, a reordered form, an `aria-disabled`, a confirm dialog. Rendering the
    same row with and without a rejecting verdict and requiring the form markup
    to be IDENTICAL has no such gap: any difference at all, in any attribute
    nobody thought of, fails.
    """
    conn, _, _, variant_id = queued

    with TestClient(app) as client:
        clean = _approve_form(client.get("/approvals").text)
    assert clean, "no approve form rendered at all; the comparison would be vacuous"
    assert "Approve" in clean

    _write_aggregate(conn, variant_id, verdict="reject", n_reject=15, rank_score=0.02)
    with TestClient(app) as client:
        rejected_page = client.get("/approvals").text
    rejected = _approve_form(rejected_page)

    assert "Simulated panel" in _text(rejected_page), (
        "the rejecting verdict never reached the page, so an identical form "
        "below proves nothing"
    )
    assert rejected == clean, (
        "the approve action changed when the simulated panel rejected the post. "
        "D-61: the sandbox is ADVISORY and never blocks a publish -- including "
        "by withdrawing, disabling or re-wording the operator's own button."
    )


def test_the_queue_is_neither_filtered_nor_reordered_by_a_rejecting_panel(queued):
    """
    The other shape the same veto could take. Two queued posts, one rejected by
    the panel and one not: both must still be present, in the same order.
    """
    conn, _, item_id, variant_id = queued
    asset_id = conn.execute(
        "SELECT asset_id FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]
    second_item, second_variant = seed_generated_item(
        conn,
        asset_id,
        asset_path=ASSET_PATH_HOLDER["path"],
        caption="A second post nobody judged.",
    )
    seed_pending_approval(conn, second_item)
    _write_aggregate(conn, variant_id, verdict="reject", n_reject=14)

    with TestClient(app) as client:
        body = client.get("/approvals").text
    assert CAPTION in body
    assert "A second post nobody judged." in body
    assert body.index(CAPTION) < body.index("A second post nobody judged."), (
        "the rejected post moved. `pending_approval_rows` orders by requested_at "
        "and the sandbox has no say in it."
    )


# ---------------------------------------------------------------------------
# 3. The accessor, and what the dashboard is not allowed to do
# ---------------------------------------------------------------------------


def test_the_accessor_returns_the_aggregate_row_and_ignores_persona_rows(queued):
    conn, _, _, variant_id = queued
    for ordinal in range(3):
        conn.execute(
            "INSERT INTO sandbox_verdicts "
            "(content_variant_id, persona_version, persona_ordinal, verdict, "
            " rank_score, provenance) VALUES (%s, %s, %s, 'accept', 0.9, %s)",
            (variant_id, PERSONA_SET_VERSION, ordinal, SANDBOX_PROVENANCE),
        )
    _write_aggregate(conn, variant_id, verdict="reject", rank_score=0.21)

    stored = read_aggregate_verdict(conn, variant_id)
    assert isinstance(stored, StoredAggregateVerdict)
    assert stored.verdict == "reject", (
        "the accessor picked up a persona's own row. Plan 08-04's reader "
        "excludes NULL ordinals precisely so the two populations stay apart."
    )
    assert stored.rank_score == pytest.approx(0.21)
    assert stored.n_personas == 15
    assert stored.provenance == SANDBOX_PROVENANCE


def test_the_accessor_reads_a_whole_queue_in_one_statement(queued):
    """
    FLOOR: the batch read is a batch. `ops/submit.pending_approval_rows` is one
    statement for the whole queue because Supabase is across the network; a
    verdict lookup per row would reintroduce exactly the per-row chatter
    CLAUDE.md's deviation 1 says to design around.
    """
    conn, _, item_id, variant_id = queued
    asset_id = conn.execute(
        "SELECT asset_id FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]
    variants = [variant_id]
    for n in range(3):
        _, extra = seed_generated_item(
            conn, asset_id, asset_path=ASSET_PATH_HOLDER["path"], caption=f"p{n}"
        )
        variants.append(extra)
    for v in variants:
        _write_aggregate(conn, v)

    executed: list[str] = []

    class CountingConn:
        def execute(self, sql, params=None):
            executed.append(sql)
            return conn.execute(sql, params)

    found = read_aggregate_verdicts(CountingConn(), variants)
    assert len(found) == len(variants) > 1, found
    assert len(executed) == 1, (
        f"{len(executed)} statements for {len(variants)} variants: "
        f"{executed}"
    )


def test_an_empty_id_list_asks_the_database_nothing(queued):
    """An empty queue must not cost a round trip, and must not be an error."""

    class Exploding:
        def execute(self, sql, params=None):  # pragma: no cover - must not run
            raise AssertionError(f"queried the database for nothing: {sql}")

    assert read_aggregate_verdicts(Exploding(), []) == {}


def _dashboard_files() -> list[pathlib.Path]:
    return sorted(p for p in DASHBOARD.rglob("*.py") if "__pycache__" not in p.parts)


def _sql_naming_the_verdict_table(tree: ast.AST) -> list[str]:
    """
    Every SQL-looking string constant in a module that names the verdict table.

    Deliberately catches READS as well as writes, because the rule for
    `dashboard/` is stricter than the tree-wide one: this package must reach the
    table through `sandbox.gates`' accessor and not by composing statements of
    its own. `tests/test_sandbox_writer.py` already forbids the whole tree from
    WRITING it; this is the narrower "and the dashboard does not even read it
    directly" that keeps the accessor from being routed around.
    """
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and VERDICT_TABLE in node.value
        and any(
            verb in node.value.lower()
            for verb in ("select", "insert", "update", "delete", "from", "into")
        )
    ]


def test_the_dashboard_package_composes_no_sql_against_the_verdict_table():
    conn_files = _dashboard_files()
    assert len(conn_files) >= 3, (
        f"the dashboard scan found {len(conn_files)} files; an empty walk "
        f"reports no offences and passes"
    )
    offences = {
        str(path.relative_to(REPO_ROOT)): found
        for path in conn_files
        if (found := _sql_naming_the_verdict_table(
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        ))
    }
    assert not offences, (
        f"dashboard/ composes SQL against {VERDICT_TABLE}: {offences}. Read it "
        f"through sandbox.gates.read_aggregate_verdicts instead -- a package "
        f"that composes one statement against this table is one refactor from "
        f"composing an INSERT, in the layer least able to notice."
    )


def test_the_dashboard_sql_scan_catches_a_planted_statement():
    """
    FLOOR for the scan above, run against the REAL route with a violation
    spliced in. A scan that parsed nothing, or whose verb list had drifted,
    would report no offences and look identical to a clean package.

    (The same violation was also planted ON DISK, the scan observed red, and the
    plant reverted before the commit. See the plan SUMMARY -- an in-memory
    control alone cannot prove the file set is the one on disk, and an on-disk
    plant alone leaves nothing behind in the suite.)
    """
    real = pathlib.Path(approvals_route.__file__).read_text(encoding="utf-8")
    planted = real.replace(
        "def _row_for(conn, approval_id: int):",
        "def _leak(conn, v):\n"
        f'    return conn.execute("SELECT verdict FROM {VERDICT_TABLE} '
        'WHERE content_variant_id = %s", (v,))\n\n\n'
        "def _row_for(conn, approval_id: int):",
        1,
    )
    assert planted != real, "the mutation did not apply; this control is vacuous"
    assert not _sql_naming_the_verdict_table(ast.parse(real))
    assert _sql_naming_the_verdict_table(ast.parse(planted))
