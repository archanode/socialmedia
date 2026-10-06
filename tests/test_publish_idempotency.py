"""
REQ-001 and REQ-002, proven on the REAL entry path.

What "the real path" means here, and why it matters
---------------------------------------------------
Every test below drives `ops.submit.run_submit` or `publish.orchestrator.
publish_item` -- the same functions `python -m ops.submit` calls. There is no
test-only shim in the flow. D-38 chose a CLI entry point for exactly this
reason: the difference between testing the path and testing a rehearsal of it is
that only one of them still holds after somebody edits the path.

What is proven
--------------
  * one item publishes end to end to one channel, against a contract-grounded
    fake transport (the tracer slice);
  * a crash between the platform call and the local record replays to EXACTLY
    ONE platform post -- ROADMAP success criterion 2;
  * a crash mid-fan-out retries only the failed channel (D-40);
  * disclosure refusal is unconditional and side-effect free (REQ-002);
  * a Telegram approval from any chat but the operator's is ignored (T-01-23).

What is NOT proven, and not claimed
-----------------------------------
That a crash in the dangerous window is SURVIVABLE in the sense of never losing
information. It is not, and D-14 says so. What is survivable is the CONSEQUENCE:
the marker is committed before the call, so the next run probes the platform
rather than retrying blind, and the post it already made gets recorded instead of
made again. Every "exactly one" assertion below counts the fake's recorded
platform calls, never the absence of an exception -- absence of an exception is
what threat T-01-13 is about.

Mutation-verified
-----------------
Per the project's established discipline (a regression test that has never
failed is a guess), the crash tests were confirmed to FAIL with the bug
reintroduced before being trusted green. The mutations used are recorded in this
plan's SUMMARY.
"""

from __future__ import annotations

import ast
import contextlib
import pathlib
import subprocess
import sys

import pytest

from connectors.fakes.fake_zernio import DISCLOSURE_FIELDS as FAKE_DISCLOSURE_FIELDS
from connectors.fakes.fake_zernio import FakeZernioPublisher
from connectors.ports import PlatformError
from db.client import get_conn
from db.outbox import AlreadyInFlight, CrashInjected, begin_intent, pending_intents
from publish.guard import (
    DISCLOSURE_FIELDS,
    GATED_TOOL_NAME,
    AlreadyPublished,
    DisclosureNotSet,
    PlatformUnknown,
    PublishRefused,
    enforce_publish_invariants,
    idempotency_key_for,
)
from publish.orchestrator import (
    KIND,
    ChannelTarget,
    NotApproved,
    approve_and_begin,
    publish_item,
)

from ops.submit import UnsupportedPlatform, build_post_info, run_submit
from tests.conftest import SEEDED_ATTRIBUTES, seed_content_attributes

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

OPERATOR_CHAT = 424242
STRANGER_CHAT = 999999
DISCLOSURE_FIELD = "isAiGenerated"


# ---------------------------------------------------------------------------
# Test doubles for the two injected edges: the operator, and object storage.
# ---------------------------------------------------------------------------


class ApprovalNotifier:
    """
    A Telegram stand-in with the four methods the approval flow actually uses.

    Modelled on `notify/telegram.py`'s real semantics rather than on what is
    convenient: `poll_updates` returns updates from EVERY chat (Telegram
    delivers them from every chat the bot is in), and `from_operator` is what
    separates them. A fake that only ever produced operator updates would make
    the T-01-23 gate untestable and therefore decorative.
    """

    def __init__(self, decision="approve", chat_id=OPERATOR_CHAT, operator_chat=OPERATOR_CHAT):
        self.decision = decision
        self.chat_id = chat_id
        self.operator_chat = operator_chat
        self.requests: list[dict] = []
        self.answered: list[str] = []
        self._pending: list[dict] = []
        self._next_update_id = 1

    def request_approval(
        self,
        text: str,
        content_item_id: int,
        *,
        media_path: str | None = None,
        media_paths=None,
    ) -> dict:
        self.requests.append({"text": text, "content_item_id": content_item_id})
        if media_paths is not None:
            # A carousel's slides (2026-10-06): recorded so a test can assert
            # the operator was shown every slide, not just the cover.
            self.requests[-1]["media_paths"] = list(media_paths)
        if self.decision is not None:
            update_id = self._next_update_id
            self._next_update_id += 1
            self._pending.append(
                {
                    "update_id": update_id,
                    "callback_query": {
                        "id": f"cb-{update_id}",
                        "data": f"{self.decision}:{content_item_id}",
                        "message": {"chat": {"id": self.chat_id}},
                    },
                }
            )
        return {"ok": True, "result": {"message_id": len(self.requests)}}

    def poll_updates(self, offset=None) -> list[dict]:
        if offset is None:
            batch = list(self._pending)
        else:
            batch = [u for u in self._pending if u["update_id"] >= offset]
        # Telegram drops an update once its offset is acknowledged; modelling
        # that keeps the poll loop from looping forever on the same batch.
        self._pending = [u for u in self._pending if u not in batch]
        return batch

    def answer_callback_query(self, callback_query_id: str, text=None) -> dict:
        self.answered.append(callback_query_id)
        return {"ok": True}

    def from_operator(self, update: dict) -> bool:
        # Same traversal `notify/telegram.py:371-387` performs.
        for key in ("callback_query", "message", "edited_message"):
            item = update.get(key)
            if not isinstance(item, dict):
                continue
            chat = (
                item.get("message", {}).get("chat")
                if key == "callback_query"
                else item.get("chat")
            )
            if isinstance(chat, dict) and str(chat.get("id")) == str(self.operator_chat):
                return True
        return False


class RecordingUpload:
    """
    The D-36 upload step. Deterministic URL, keyed on the content UUID (D-35).

    Records its calls so a test can assert a refused publish produced ZERO
    external side effects -- an upload that happened before the guard refused
    would already have put the asset in a world-readable bucket.
    """

    BASE = "https://fake.supabase.invalid/storage/v1/object/public/content-assets/"

    def __init__(self):
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, content_uuid: str, asset_path: str | None) -> str:
        self.calls.append((content_uuid, asset_path))
        return f"{self.BASE}{content_uuid}"


def adapter_factory(by_channel: dict[int, object]):
    """`adapter_for(target, credential_ref)` over a prepared per-channel mapping."""

    def factory(target, credential_ref):
        return by_channel[target.channel_id]

    return factory


@contextlib.contextmanager
def restart(crashed_conn):
    """
    A genuine process restart, at the session level.

    The crashed connection stays checked out, so the pool must hand back a
    different physical backend -- asserted, not assumed. If both ends were the
    same session, "the marker survived" would prove nothing about commit
    durability. Copied from `tests/test_outbox.py:355-370`, including the
    vacuousness guard, because the guard is the part that makes it mean anything.
    """
    with get_conn() as fresh:
        assert fresh.info.backend_pid != crashed_conn.info.backend_pid, (
            "restart() handed back the same backend session; the durability "
            "assertions below would be vacuous"
        )
        yield fresh


# ---------------------------------------------------------------------------
# Fixtures -- raw SQL seeding, the established convention (test_outbox.py:373-391)
# ---------------------------------------------------------------------------


def _seed_asset(conn, slug="tracer-asset"):
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        (slug, "Tracer Asset", "active"),
    ).fetchone()[0]


def _seed_channel(conn, asset_id, handle, platform="instagram", account="zernio-acct"):
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, platform, handle, "active"),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, status) VALUES (%s, %s, %s)",
        (channel_id, account, "active"),
    )
    return channel_id


@pytest.fixture()
def tracer(clean_b5_tables):
    """One asset, one active Instagram channel, one Zernio-routed account."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = _seed_channel(conn, asset_id, "@tracer_ig")
    return conn, asset_id, channel_id


def _submit(conn, *, adapters, notifier=None, upload=None, handles=("@tracer_ig",), **kw):
    """
    Drive the real entry point with injected edges.

    `attributes` is supplied here rather than per test: REQ-021 (plan 05-03)
    makes it required on `run_submit`, and every test in this file is about the
    idempotency path rather than about attribute tagging. The values are the
    shared CONSTRUCTED set from conftest -- see `SEEDED_ATTRIBUTES` there for why
    they are labelled as constructed.
    """
    kw.setdefault("attributes", SEEDED_ATTRIBUTES)
    return run_submit(
        conn,
        asset_slug="tracer-asset",
        file_path=r"C:\clips\tracer.jpg",
        kind="image",
        caption="a hand-written tracer post",
        channel_handles=list(handles),
        notifier=notifier or ApprovalNotifier(),
        adapter_for=adapter_factory(adapters),
        upload=upload or RecordingUpload(),
        **kw,
    )


def _publications(conn, content_item_id=None):
    if content_item_id is None:
        rows = conn.execute(
            "SELECT content_item_id, channel_id, idempotency_key, platform_post_id, "
            "ai_disclosed, status, error FROM publications ORDER BY id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT content_item_id, channel_id, idempotency_key, platform_post_id, "
            "ai_disclosed, status, error FROM publications WHERE content_item_id = %s "
            "ORDER BY id",
            (content_item_id,),
        ).fetchall()
    return [
        {
            "content_item_id": r[0],
            "channel_id": r[1],
            "idempotency_key": r[2],
            "platform_post_id": r[3],
            "ai_disclosed": r[4],
            "status": r[5],
            "error": r[6],
        }
        for r in rows
    ]


def _events(conn, category):
    return conn.execute(
        "SELECT detail FROM events WHERE category = %s ORDER BY id", (category,)
    ).fetchall()


# ===========================================================================
# TASK 1 -- the tracer: submit -> approve -> guard -> publish -> record
# ===========================================================================


def test_single_channel_publish_end_to_end(tracer):
    """
    The tracer slice. One hand-written item, one channel, the whole path.

    Note what this ALSO exercises without meaning to look like it: the Instagram
    fake's `creator_info()` raises `AccountStatusUnavailable` by design (Zernio
    documents no such endpoint for Instagram), and the publish completes anyway.
    The graceful-skip path is not a branch some later test covers -- it is on the
    happy path from the first post.
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(platform="instagram")
    notifier = ApprovalNotifier()
    upload = RecordingUpload()

    result = _submit(conn, adapters={channel_id: fake}, notifier=notifier, upload=upload)

    # 1. the publications row exists, published, disclosed
    rows = _publications(conn, result.content_item_id)
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "published"
    assert row["ai_disclosed"] is True
    assert row["idempotency_key"] == f"{result.content_item_id}:{channel_id}"

    # 2. the recorded platform post id is the one the platform actually returned
    assert row["platform_post_id"] == fake.published[(result.content_item_id, channel_id)]

    # 3. the approval was decided, via telegram
    approval = conn.execute(
        "SELECT decision, decided_via, decided_at FROM approvals WHERE content_item_id = %s",
        (result.content_item_id,),
    ).fetchone()
    assert approval[0] == "approved"
    assert approval[1] == "telegram"
    assert approval[2] is not None

    # 4. no intent marker is left behind
    assert pending_intents(conn, KIND) == []

    # 5. EXACTLY ONE platform publish call -- counted, not inferred
    assert fake.publish_call_count(result.content_item_id, channel_id) == 1

    # 6. the upload ran once, keyed on the content UUID (D-35)
    assert upload.calls == [(result.content_uuid, r"C:\clips\tracer.jpg")]

    assert [r.status for r in result.results] == ["published"]
    assert result.ok


def test_a_spoofed_chat_approval_is_ignored(tracer):
    """
    T-01-23 / T-02-08. Telegram delivers updates from EVERY chat the bot is in.

    A consumer that parses `callback_data` without checking the chat lets anyone
    who finds the bot approve this system's publications. The item must stay
    unpublished, and the attempt must leave a row -- somebody pressing a button
    they should not have is worth knowing about.
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(platform="instagram")
    notifier = ApprovalNotifier(chat_id=STRANGER_CHAT, operator_chat=OPERATOR_CHAT)

    with pytest.raises(NotApproved):
        _submit(conn, adapters={channel_id: fake}, notifier=notifier)

    assert _publications(conn) == []
    assert pending_intents(conn, KIND) == []
    assert fake.calls == [], "a spoofed approval reached the platform"

    ignored = _events(conn, "publish.approval_ignored")
    assert len(ignored) == 1
    assert ignored[0][0]["reason"] == "not_from_operator"

    # And the approvals row is still PENDING -- an ignored callback is not a
    # rejection the operator made.
    decision = conn.execute("SELECT decision, decided_at FROM approvals").fetchone()
    assert decision == (None, None)


def test_account_status_unavailable_is_logged_graceful_skip(tracer):
    """
    The recorded absence and the code path agree: typed, logged, non-blocking.

    Instagram has no account-status endpoint at Zernio. The skip must be LOGGED
    (a silent skip loses the audit trail that would explain, months later, why
    the mandatory pre-flight never ran) and must NOT block the publish (blocking
    on an endpoint that does not exist makes Instagram permanently unpublishable).
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(platform="instagram")

    result = _submit(conn, adapters={channel_id: fake})

    assert [r.status for r in result.results] == ["published"]

    skipped = _events(conn, "publish.preflight_skipped")
    assert len(skipped) == 1
    detail = skipped[0][0]
    assert detail["platform"] == "instagram"
    assert detail["channel_id"] == channel_id
    assert "account-status" in detail["reason"]


def test_creator_info_other_error_fails_closed(tracer):
    """
    Any pre-flight error that is NOT the recorded absence fails that channel closed.

    The distinction is the whole reason `AccountStatusUnavailable` is a type. A
    4xx from the bridge means something is wrong with the account or the
    credential; publishing anyway would be guessing, and the guess is expensive
    because the result lands on a public platform.
    """
    conn, _asset_id, channel_id = tracer

    class RefusingPreflight(FakeZernioPublisher):
        def creator_info(self):
            self._record("creator_info")
            raise PlatformError("account suspended", payload={"error": {"code": "PLACEHOLDER"}})

    fake = RefusingPreflight(platform="instagram")
    result = _submit(conn, adapters={channel_id: fake})

    assert [r.status for r in result.results] == ["failed"]
    rows = _publications(conn, result.content_item_id)
    assert len(rows) == 1
    assert rows[0]["status"] == "failed"
    assert "account suspended" in rows[0]["error"]
    assert fake.publish_call_count(result.content_item_id, channel_id) == 0
    assert not result.ok


# ---------------------------------------------------------------------------
# The guard itself (D-41)
# ---------------------------------------------------------------------------


def test_the_guard_returns_the_deterministic_key(tracer):
    conn, _asset_id, channel_id = tracer
    key = enforce_publish_invariants(
        conn,
        content_item_id=7,
        channel_id=channel_id,
        platform="instagram",
        post_info={DISCLOSURE_FIELD: True},
    )
    assert key == f"7:{channel_id}"


def test_published_row_refuses_republish_but_failed_row_permits_retry(tracer):
    """
    [edge REQ-001/boundary] The difference between idempotent and single-shot.

    D-40 makes each channel an independent act with its own row. A failed channel
    must be retryable without re-approving the item or disturbing a sibling that
    succeeded -- so `failed` does not refuse, and `published` does.
    """
    conn, _asset_id, channel_id = tracer
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) VALUES "
        "((SELECT id FROM assets LIMIT 1), %s, %s) RETURNING id",
        ("image", "approved"),
    ).fetchone()[0]
    key = idempotency_key_for(item_id, channel_id)
    post_info = {DISCLOSURE_FIELD: True}

    conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, idempotency_key, "
        "status, error) VALUES (%s, %s, %s, 'failed', %s)",
        (item_id, channel_id, key, "boom"),
    )
    # A failed row does NOT refuse.
    assert (
        enforce_publish_invariants(
            conn,
            content_item_id=item_id,
            channel_id=channel_id,
            platform="instagram",
            post_info=post_info,
        )
        == key
    )

    conn.execute(
        "UPDATE publications SET status = 'published', platform_post_id = %s "
        "WHERE idempotency_key = %s",
        ("p-1", key),
    )
    with pytest.raises(AlreadyPublished) as exc:
        enforce_publish_invariants(
            conn,
            content_item_id=item_id,
            channel_id=channel_id,
            platform="instagram",
            post_info=post_info,
        )
    assert exc.value.reason == "already_published"
    detail = _events(conn, "publish.refused")[-1][0]
    assert detail["reason"] == "already_published"


def test_rejects_missing_and_false_disclosure_identically(tracer):
    """
    [edge REQ-002/adjacency] Present-but-false and absent are the same refusal.

    Treating a present `False` as "the caller decided" would make REQ-002 a
    default; treating an absent field as "nothing to disclose" would make it
    opt-in. It is an invariant, so both raise the same type with the same reason.
    """
    conn, _asset_id, channel_id = tracer
    refusals = []
    for post_info in (
        {},
        {DISCLOSURE_FIELD: False},
        {DISCLOSURE_FIELD: None},
        {DISCLOSURE_FIELD: 0},
        {DISCLOSURE_FIELD: "true"},
        {"caption": "no flag at all"},
    ):
        with pytest.raises(DisclosureNotSet) as exc:
            enforce_publish_invariants(
                conn,
                content_item_id=11,
                channel_id=channel_id,
                platform="instagram",
                post_info=post_info,
            )
        refusals.append(exc.value.reason)
    assert refusals == ["disclosure_not_set"] * 6

    events = _events(conn, "publish.refused")
    assert len(events) == 6
    assert {e[0]["disclosure_field"] for e in events} == {DISCLOSURE_FIELD}


def test_empty_post_info_refused(tracer):
    """
    [edge REQ-002/empty] No default payload is ever synthesized.

    A guard that filled in a missing payload would be the silent downgrade
    REQ-002's prohibition names, wearing a helpful face.
    """
    conn, _asset_id, channel_id = tracer
    for post_info in ({}, None):
        with pytest.raises(DisclosureNotSet):
            enforce_publish_invariants(
                conn,
                content_item_id=12,
                channel_id=channel_id,
                platform="instagram",
                post_info=post_info,
            )


def test_an_unknown_platform_refuses_closed(tracer):
    """
    Fail-closed by inheritance, the `db/spend_guard.py` trick.

    `PlatformUnknown` is a SUBCLASS of `DisclosureNotSet`, so a caller writing
    the obvious `except DisclosureNotSet` also refuses the case where the guard
    cannot prove anything. A typo'd `channels.platform` must not publish.
    """
    conn, _asset_id, channel_id = tracer
    with pytest.raises(DisclosureNotSet) as exc:
        enforce_publish_invariants(
            conn,
            content_item_id=13,
            channel_id=channel_id,
            platform="instagam",  # typo, on purpose
            post_info={DISCLOSURE_FIELD: True},
        )
    assert isinstance(exc.value, PlatformUnknown)
    assert exc.value.reason == "platform_unknown"
    assert issubclass(PlatformUnknown, PublishRefused)
    assert _events(conn, "publish.refused")[-1][0]["reason"] == "platform_unknown"


def test_the_payload_builder_cannot_build_an_undisclosed_payload():
    """REQ-002 at the other end: there is no door to unset the flag."""
    built = build_post_info("instagram", "hello")
    assert built[DISCLOSURE_FIELD] is True
    with pytest.raises(UnsupportedPlatform):
        build_post_info("facebook", "hello")


def test_the_fake_and_the_guard_name_the_same_disclosure_field():
    """
    The drift check that pays for the deliberate duplication.

    `fake_zernio.py` re-checks the disclosure flag at the transport boundary
    rather than trusting that the guard ran -- the `fake_tiktok.py` precedent,
    and the check that survives a caller who skipped the guard entirely. Two
    copies of the mapping is the cost; a test comparing them is what keeps the
    cost from becoming a payload that passes one and fails the other.
    """
    for platform, field in DISCLOSURE_FIELDS.items():
        assert FAKE_DISCLOSURE_FIELDS[platform] == field, (
            f"publish/guard.py and connectors/fakes/fake_zernio.py disagree about "
            f"{platform}'s disclosure field"
        )


# ---------------------------------------------------------------------------
# D-41 / WR-07 -- the gate registration
# ---------------------------------------------------------------------------


def test_the_publish_tool_name_is_registered_with_the_gate_at_import():
    """
    REQ-010's deny-all must cover Phase 2's concrete tool name.

    Asserted two ways. The SOURCE assertion proves the call is at module level
    (not inside a function nobody calls); the SUBPROCESS assertion proves the
    effect in a pristine interpreter. The runtime half needs a fresh process
    because `tests/test_invariants_guard.py` calls `reset_gated_tools()` in a
    finally block, which drops every registration for the rest of the session --
    an in-process assertion here would depend on test ordering and would be
    quietly false rather than red.
    """
    source = (REPO_ROOT / "publish" / "guard.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    module_level_calls = [
        node.value.func.id
        for node in tree.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
    ]
    assert "register_gated_tool" in module_level_calls, (
        "publish/guard.py must call register_gated_tool() at import (D-41, WR-07)"
    )

    proof = subprocess.run(
        [
            sys.executable,
            "-c",
            "import publish.guard as g, tools.hooks.gates as gates;"
            "print(gates.is_gated(g.GATED_TOOL_NAME))",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proof.returncode == 0, proof.stderr
    assert proof.stdout.strip() == "True", proof.stdout
    assert GATED_TOOL_NAME == "publish_content_item"


# ---------------------------------------------------------------------------
# D-39 -- the same-transaction requirement, asserted against the source
# ---------------------------------------------------------------------------


def test_the_approval_decision_and_every_intent_share_one_transaction():
    """
    REQ-001's *same-transaction* wording, checked structurally.

    A runtime test cannot distinguish "written in one transaction" from "written
    in two that both happened to commit" -- the end state is identical. Only the
    source can say which, so the source is what is asserted: the approvals
    decision write and `begin_intent` must both be inside ONE
    `with conn.transaction():` block.

    RETARGETED IN PHASE 7 (plan 07-01), and the reason matters more than the
    change. This test used to read `approve_and_begin`, because that is where
    the transaction was written. 07-01 extracted that block verbatim into
    `_finalize_decision` so the dashboard could reach the SAME transaction
    instead of copying it -- at which point this test failed, not because the
    guarantee weakened but because its premise (the transaction is lexically
    inside `approve_and_begin`) stopped being how the guarantee is expressed.

    It was retargeted rather than relaxed. Every original assertion is intact,
    now aimed at the function that owns the block; and because a transaction in
    a helper nothing calls would satisfy those assertions vacuously, the test
    additionally pins BOTH entry points to it. That makes this strictly stronger
    than the version it replaces: it now covers two approval origins where it
    used to cover one.
    """
    tree = ast.parse(
        (REPO_ROOT / "publish" / "orchestrator.py").read_text(encoding="utf-8")
    )
    functions = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    }
    func = functions["_finalize_decision"]
    with_blocks = [node for node in ast.walk(func) if isinstance(node, ast.With)]
    transaction_blocks = [
        block
        for block in with_blocks
        if any(
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Attribute)
            and item.context_expr.func.attr == "transaction"
            for item in block.items
        )
    ]
    assert len(transaction_blocks) == 1, (
        "_finalize_decision must open exactly one conn.transaction() block"
    )

    inner = list(ast.walk(transaction_blocks[0]))
    calls = [n for n in inner if isinstance(n, ast.Call)]
    called = {
        n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
        for n in calls
    }
    assert "begin_intent" in called, "begin_intent is outside the approval transaction"
    assert "execute" in called, "the approvals decision write is outside the transaction"

    sql_literals = [
        n.value
        for n in inner
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    assert any(
        "UPDATE approvals SET decision" in literal for literal in sql_literals
    ), "the approvals DECISION write is not inside the transaction"

    # The block above is only a guarantee if the paths that publish actually
    # reach it. Without this, `_finalize_decision` could be an orphan holding a
    # textbook-perfect transaction while both callers wrote their own.
    for entry_point in ("approve_and_begin", "approve_and_begin_now"):
        reached = {
            node.func.id
            for node in ast.walk(functions[entry_point])
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert "_finalize_decision" in reached, (
            f"{entry_point} does not reach _finalize_decision -- it has either "
            f"grown its own transaction or stopped writing the decision at all. "
            f"Both approval origins must share ONE finalization path (REQ-001)."
        )

    # And nothing else in the module may open an UNACCOUNTED-FOR one. This
    # used to assert exactly ONE transaction block module-wide; the 2026-09-11
    # review fixes added two more DECISION-ADJACENT writes that genuinely need
    # their own atomicity, so the tripwire is now an allowlist BY NAME -- the
    # point was never "one transaction", it was "no second implementation of
    # the approval finalization", and a named enumeration still catches
    # exactly that: a new transaction block anywhere in this module fails here
    # until somebody argues it into the list.
    #
    #   _finalize_decision       -- D-39's block, asserted in detail above.
    #                               Still the ONLY place 'approved' is written
    #                               together with begin_intent.
    #   _record_rejection        -- the rejection twin: decision='rejected' and
    #                               content_items.status='declined' commit
    #                               together or not at all, for the same
    #                               reason the approve side does. Shared by
    #                               the in-flow reject and the stray-tap
    #                               reject, so it exists exactly once.
    #   begin_intents_for_decided -- markers-only staging for a decision a
    #                               human ALREADY made (late-tap pickup /
    #                               bounded auto-retry). Writes NO decision;
    #                               its own body verifies the row says
    #                               'approved' before any marker commits.
    allowed = {
        "_finalize_decision": 1,
        "_record_rejection": 1,
        "begin_intents_for_decided": 1,
    }
    per_function: dict[str, int] = {}
    for name, fn in functions.items():
        count = sum(
            1
            for node in ast.walk(fn)
            if isinstance(node, ast.With)
            and any(
                isinstance(item.context_expr, ast.Call)
                and isinstance(item.context_expr.func, ast.Attribute)
                and item.context_expr.func.attr == "transaction"
                for item in node.items
            )
        )
        if count:
            per_function[name] = count
    assert per_function == allowed, (
        f"publish/orchestrator.py's transaction blocks moved: expected exactly "
        f"{allowed}, found {per_function}. A new conn.transaction() in this "
        f"module is, until argued otherwise, a second implementation of a "
        f"decision write REQ-001 requires to have exactly one."
    )
    # Belt: the per-function walk above misses only a transaction opened at
    # MODULE level (outside any def), which would be stranger still.
    module_transactions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.With)
        and any(
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Attribute)
            and item.context_expr.func.attr == "transaction"
            for item in node.items
        )
    ]
    assert len(module_transactions) == sum(allowed.values()), (
        f"publish/orchestrator.py opens {len(module_transactions)} transaction "
        f"blocks; only the {sum(allowed.values())} named ones are accounted for"
    )


# ---------------------------------------------------------------------------
# Structural REQ-001: the constraint, and the in-flight refusal
# ---------------------------------------------------------------------------


def test_duplicate_idempotency_key_raises(tracer):
    """
    [edge REQ-001/concurrency] The UNIQUE index IS the mechanism.

    REQ-001's verification contract asks for this directly. A pre-check without
    the constraint has a TOCTOU window between the SELECT and the POST; the
    constraint has none, and the pre-check exists only to refuse BEFORE the
    platform call rather than after it.
    """
    import psycopg.errors

    conn, asset_id, channel_id = tracer
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) VALUES (%s, %s, %s) RETURNING id",
        (asset_id, "image", "approved"),
    ).fetchone()[0]
    key = idempotency_key_for(item_id, channel_id)

    conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, idempotency_key, "
        "platform_post_id, ai_disclosed, status, published_at) "
        "VALUES (%s, %s, %s, %s, true, 'published', now())",
        (item_id, channel_id, key, "p-1"),
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(
            "INSERT INTO publications (content_item_id, channel_id, idempotency_key, "
            "platform_post_id, ai_disclosed, status, published_at) "
            "VALUES (%s, %s, %s, %s, true, 'published', now())",
            (item_id, channel_id, key, "p-2"),
        )


def test_second_begin_intent_for_same_channel_raises_already_in_flight(tracer):
    """
    [edge REQ-001/concurrency] Two workers cannot both believe they hold the intent.

    `begin_intent` refuses rather than overwriting, and the refusal comes from
    the unique index rather than a preceding SELECT -- a check-then-insert has a
    race between the two statements and the index does not.
    """
    conn, asset_id, channel_id = tracer
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) VALUES (%s, %s, %s) RETURNING id",
        (asset_id, "image", "approved"),
    ).fetchone()[0]
    key = idempotency_key_for(item_id, channel_id)

    begin_intent(conn, KIND, key, payload={"content_item_id": item_id})
    with pytest.raises(AlreadyInFlight):
        begin_intent(conn, KIND, key, payload={"content_item_id": item_id})


def test_idempotency_key_is_deterministic():
    """
    [edge REQ-001/precision] Byte-identical on every call. No clock, no randomness.

    Derived exactly as `db/migrations/002_full_schema.sql:418-422` dictates. A key
    with any time- or attempt-dependent component would collide with nothing on a
    retry, which is the same as having no constraint at all.
    """
    first = idempotency_key_for(42, 7)
    assert first == "42:7"
    assert all(idempotency_key_for(42, 7) == first for _ in range(50))


# ===========================================================================
# TASK 3 -- crash injection. REQ-001's structural-impossibility claim.
# ===========================================================================


def _only_content_item(conn):
    """(id, uuid) of the single seeded item. `clean_b5_tables` guarantees one."""
    row = conn.execute("SELECT id, uuid::text FROM content_items ORDER BY id").fetchone()
    assert row is not None, "no content_items row -- the crash happened too early"
    return row[0], row[1]


def _target(channel_id, platform="instagram", caption="a hand-written tracer post"):
    return ChannelTarget(
        channel_id=channel_id, platform=platform, post_info=build_post_info(platform, caption)
    )


def test_crash_between_platform_call_and_record_replays_to_exactly_one_post(tracer):
    """
    ROADMAP success criterion 2. THE test REQ-001 exists for.

    The window: the platform accepted the post and the process died before the
    local record committed. That loss cannot be prevented -- there is no
    distributed transaction between this database and a social platform, and D-14
    says so rather than pretending. What IS guaranteed is the consequence: the
    marker was committed BEFORE the call, so the next run finds it, asks the
    platform whether the post exists, and records the one it already made.

    The assertion that matters is the CALL COUNT, taken from the fake's own
    record of what it was asked to do. "No exception was raised" would prove
    nothing -- that is precisely what threat T-01-13 is about.
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(platform="instagram")
    upload = RecordingUpload()

    with pytest.raises(CrashInjected):
        _submit(
            conn, adapters={channel_id: fake}, upload=upload, crash_at="before_commit"
        )

    item_id, _uuid = _only_content_item(conn)

    # The state the crash left: the post EXISTS on the platform, nothing records
    # it, and the marker is the only evidence anything was attempted.
    assert fake.publish_call_count(item_id, channel_id) == 1
    assert fake.published[(item_id, channel_id)]
    assert _publications(conn, item_id) == []
    assert len(pending_intents(conn, KIND)) == 1

    with restart(conn) as fresh:
        results = publish_item(
            fresh, item_id, [_target(channel_id)], {channel_id: fake}, upload
        )

        assert [r.status for r in results] == ["published"]
        assert results[0].recovered is True, (
            "the publication was re-made rather than recovered"
        )

        # EXACTLY ONE platform post. Counted, not inferred.
        assert fake.publish_call_count(item_id, channel_id) == 1

        rows = _publications(fresh, item_id)
        assert len(rows) == 1
        assert rows[0]["status"] == "published"
        assert rows[0]["platform_post_id"] == fake.published[(item_id, channel_id)]
        assert rows[0]["ai_disclosed"] is True
        assert pending_intents(fresh, KIND) == []

        recovered = _events(fresh, "publish.recovered")
        assert len(recovered) == 1


def test_crash_after_marker_before_platform_call_retries_cleanly(tracer):
    """
    The other side of the same window: the marker exists and nothing happened.

    The probe answers "no post", so this one IS safely retryable -- and the retry
    must reuse the existing marker rather than opening a second one. Exactly one
    platform post results, and it is the retry's.
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(platform="instagram")
    upload = RecordingUpload()

    with pytest.raises(CrashInjected):
        _submit(conn, adapters={channel_id: fake}, upload=upload, crash_at="after_marker")

    item_id, _uuid = _only_content_item(conn)
    assert fake.publish_call_count(item_id, channel_id) == 0
    assert upload.calls == [], "the asset was uploaded before the crash point"
    assert len(pending_intents(conn, KIND)) == 1

    with restart(conn) as fresh:
        results = publish_item(
            fresh, item_id, [_target(channel_id)], {channel_id: fake}, upload
        )
        assert [r.status for r in results] == ["published"]
        assert results[0].recovered is False
        assert fake.publish_call_count(item_id, channel_id) == 1
        assert len(_publications(fresh, item_id)) == 1
        assert pending_intents(fresh, KIND) == []


def test_a_timeout_that_actually_landed_is_not_double_posted(tracer):
    """
    The ambiguous failure, which is the one the outbox is actually for.

    A timeout is a request the platform MAY have processed. A fake in which a
    raising mode never lands would model a world where failures have no side
    effects -- the exact false assumption `connectors/fakes/base.py` names -- and
    every idempotency test would agree with a broken design.

    Here the post landed and the caller was told nothing. The retry must probe,
    find it, and record it WITHOUT a second platform call. Note the retry reuses
    the same still-timing-out adapter and succeeds anyway: `publish` is never
    reached, because the probe answered first.
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(
        platform="instagram", fail_mode="timeout", landed_despite_failure=True
    )

    result = _submit(conn, adapters={channel_id: fake})
    assert [r.status for r in result.results] == ["failed"]
    item_id = result.content_item_id

    # The marker is DELIBERATELY left: we do not know whether it landed, and
    # clearing it would erase the only evidence an attempt was in flight.
    assert len(pending_intents(conn, KIND)) == 1
    assert _publications(conn, item_id)[0]["status"] == "failed"

    with restart(conn) as fresh:
        results = publish_item(
            fresh, item_id, [_target(channel_id)], {channel_id: fake}, RecordingUpload()
        )
        assert [r.status for r in results] == ["published"]
        assert results[0].recovered is True
        assert fake.publish_call_count(item_id, channel_id) == 1, (
            "the timed-out post was re-sent; the platform now holds two"
        )
        rows = _publications(fresh, item_id)
        assert len(rows) == 1
        assert rows[0]["status"] == "published"
        assert rows[0]["error"] is None


def test_crash_mid_fanout_retries_only_failed_channels(tracer):
    """
    D-40, and the realistic case: a crash mid-fan-out, not an all-or-nothing failure.

    All-or-nothing was rejected as a lie about the world -- the successful
    channel's post exists and cannot be unpublished, so a record that rolled it
    back would contradict reality. Under REQ-029 the channels are genuinely
    independent acts.

    The retry's adapter for channel 2 is a FRESH instance, and that is modelling
    rather than convenience: `fail_mode` is immutable by design ("the code under
    test must not be able to tell a configured fake from a live adapter having a
    bad day"), so "the outage ended" is expressed by a new adapter, exactly as it
    would be by a new process.
    """
    conn, asset_id, channel_1 = tracer
    channel_2 = _seed_channel(conn, asset_id, "@tracer_ig_two")
    channel_3 = _seed_channel(conn, asset_id, "@tracer_ig_three")

    good_1 = FakeZernioPublisher(platform="instagram")
    broken_2 = FakeZernioPublisher(platform="instagram", fail_mode="4xx")
    good_3 = FakeZernioPublisher(platform="instagram")

    result = _submit(
        conn,
        adapters={channel_1: good_1, channel_2: broken_2, channel_3: good_3},
        handles=("@tracer_ig", "@tracer_ig_two", "@tracer_ig_three"),
    )
    item_id = result.content_item_id

    assert [r.status for r in result.results] == ["published", "failed", "published"]
    by_channel = {row["channel_id"]: row for row in _publications(conn, item_id)}
    assert by_channel[channel_1]["status"] == "published"
    assert by_channel[channel_3]["status"] == "published"
    assert by_channel[channel_2]["status"] == "failed"
    assert "simulated platform rejection" in by_channel[channel_2]["error"]

    # Only the failed channel still holds a marker.
    assert [row["intent_key"] for row in pending_intents(conn, KIND)] == [
        idempotency_key_for(item_id, channel_2)
    ]

    calls_before = {
        channel_1: good_1.publish_call_count(item_id, channel_1),
        channel_3: good_3.publish_call_count(item_id, channel_3),
    }

    healed_2 = FakeZernioPublisher(platform="instagram")
    retry = publish_item(
        conn,
        item_id,
        [_target(channel_1), _target(channel_2), _target(channel_3)],
        {channel_1: good_1, channel_2: healed_2, channel_3: good_3},
        RecordingUpload(),
    )

    statuses = {r.channel_id: r for r in retry}
    assert statuses[channel_2].status == "published"
    # The two that succeeded are refused by the guard BEFORE any platform call.
    assert statuses[channel_1].status == "refused"
    assert statuses[channel_1].reason == "already_published"
    assert statuses[channel_3].status == "refused"

    assert good_1.publish_call_count(item_id, channel_1) == calls_before[channel_1] == 1
    assert good_3.publish_call_count(item_id, channel_3) == calls_before[channel_3] == 1
    assert healed_2.publish_call_count(item_id, channel_2) == 1
    assert broken_2.publish_call_count(item_id, channel_2) == 1

    rows = _publications(conn, item_id)
    assert len(rows) == 3
    assert {r["status"] for r in rows} == {"published"}
    assert pending_intents(conn, KIND) == []


def test_refusal_produces_zero_side_effects(tracer):
    """
    [edge REQ-002/ordering] The guard runs before the upload and before the platform.

    A refused payload must leave nothing behind anywhere: no bytes in a
    world-readable bucket, no platform call, no intent marker, no publications
    row. Ordering is what makes that true, so ordering is what is asserted --
    the same refusal after an upload would already have published the asset,
    just not the post.
    """
    conn, asset_id, channel_id = tracer
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) VALUES (%s, %s, %s) RETURNING id",
        (asset_id, "image", "approved"),
    ).fetchone()[0]

    fake = FakeZernioPublisher(platform="instagram")
    upload = RecordingUpload()
    undisclosed = ChannelTarget(
        channel_id=channel_id, platform="instagram", post_info={"caption": "no flag"}
    )

    results = publish_item(conn, item_id, [undisclosed], {channel_id: fake}, upload)

    assert results[0].status == "refused"
    assert results[0].reason == "disclosure_not_set"
    assert fake.calls == [], "a refused payload reached the platform"
    assert upload.calls == [], "a refused payload was uploaded to public storage"
    assert pending_intents(conn, KIND) == []
    assert _publications(conn, item_id) == []
    assert len(_events(conn, "publish.refused")) == 1


def test_a_pending_intent_with_no_probe_pages_instead_of_retrying(tracer):
    """
    D-14, at its edge: an adapter that cannot answer gets a human, not a retry.

    `db/outbox.py` ships no `recover()` because probing is per-kind. If the
    adapter for a kind offers no probe, the honest outcome is known-uncertain --
    the marker stays, nothing is retried, and an operator is told. Retrying blind
    is the double-post REQ-001 forbids; giving up silently loses a post. This
    matters concretely: whether Zernio exposes a lookup by our own reference is
    UNRESOLVED, so plan 02-04's live client may well land here.
    """
    conn, asset_id, channel_id = tracer
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) VALUES (%s, %s, %s) RETURNING id",
        (asset_id, "image", "approved"),
    ).fetchone()[0]
    # REQ-021 (05-03): an item with no attributes row is refused at the guard,
    # which would mask the needs_operator outcome this test is about.
    seed_content_attributes(conn, item_id)

    class Unprobeable(FakeZernioPublisher):
        published_post_id = None  # not callable -> no probe available

    fake = Unprobeable(platform="instagram")
    key = idempotency_key_for(item_id, channel_id)
    begin_intent(conn, KIND, key, payload={"content_item_id": item_id})

    results = publish_item(
        conn, item_id, [_target(channel_id)], {channel_id: fake}, RecordingUpload()
    )

    assert results[0].status == "needs_operator"
    assert fake.publish_call_count(item_id, channel_id) == 0
    assert len(pending_intents(conn, KIND)) == 1, "the marker was cleared blind"
    assert len(_events(conn, "publish.needs_operator")) == 1


class SlowOperatorNotifier(ApprovalNotifier):
    """
    An operator who is not holding their phone.

    `ApprovalNotifier` queues the button-press *inside* `request_approval`, so
    the very first `poll_updates` always has something to return -- a fake
    strictly more responsive than any human, which is exactly the shape that
    hides CR-01. This one withholds the answer for `silent_polls` polls first.

    Empty is what a real long-poll returns: `notify/telegram.py` calls
    `getUpdates` with `timeout=POLL_SECONDS` (30), so `[]` means "nothing in the
    last 30 seconds", never "the operator declined".
    """

    def __init__(self, *args, silent_polls=3, **kw):
        super().__init__(*args, **kw)
        self.silent_polls = silent_polls
        self.polls = 0

    def poll_updates(self, offset=None) -> list[dict]:
        self.polls += 1
        if self.polls <= self.silent_polls:
            return []
        return super().poll_updates(offset)


def test_an_operator_who_answers_late_still_approves(tracer):
    """
    CR-01. `max_polls` is the operator's window; an empty poll is not an answer.

    Telegram long-polls for 30 seconds and returns `[]` when nothing happened.
    Treating that as "no decision" collapsed `max_polls=10` to `max_polls=1` and
    gave the operator ~30 seconds total -- after which their Approve tap reached
    a process that had already raised `NotApproved` and left a permanently
    pending `approvals` row plus an orphaned draft `content_item`.
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(platform="instagram")
    notifier = SlowOperatorNotifier(silent_polls=3)

    result = _submit(conn, adapters={channel_id: fake}, notifier=notifier, max_polls=10)

    assert notifier.polls == 4, "the loop must keep polling through empty batches"
    assert result.ok
    assert [r.status for r in result.results] == ["published"]

    decision = conn.execute("SELECT decision FROM approvals").fetchone()
    assert decision == ("approved",)


def test_the_operator_window_is_bounded_by_max_polls(tracer):
    """
    The other half of CR-01: not-answering must still terminate, and at the
    documented bound. A loop that polls forever on empty is the opposite bug --
    an unattended stage that never returns wedges its pipeline (the Phase 1
    failure that suppressed the stall detector).
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(platform="instagram")
    notifier = SlowOperatorNotifier(silent_polls=999)

    with pytest.raises(NotApproved):
        _submit(conn, adapters={channel_id: fake}, notifier=notifier, max_polls=4)

    assert notifier.polls == 4, "polled fewer or more times than max_polls"
    assert fake.calls == []
    assert _publications(conn) == []
    assert pending_intents(conn, KIND) == []


# ---------------------------------------------------------------------------
# WINDOWS #20 -- "we never called the platform" is not "we cannot tell"
# ---------------------------------------------------------------------------


class FailingUpload:
    """An upload step that raises, exactly as the missing D-34 bucket did."""

    def __init__(self, message="Bucket not found"):
        self.message = message
        self.calls = 0

    def __call__(self, content_uuid, asset_path):
        self.calls += 1
        raise RuntimeError(self.message)


def test_an_upload_failure_clears_the_marker_because_the_platform_was_never_called(
    tracer,
):
    """
    WINDOWS #20. The upload runs BEFORE `adapter.publish`, so a failure there is
    not ambiguous: nothing was sent and no post can exist.

    On 2026-08-31 this left a pending marker for key '3:4' that needed manual
    `ops/publish_recover` resolution — operator busywork on a case the code could
    settle itself, and it compounds because `ZernioPublisher` implements no
    `published_post_id` probe, so every such marker is cleared by hand.

    Asserted together, because the pair is the claim: the channel FAILED, and no
    marker was left behind.
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(platform="instagram")
    upload = FailingUpload()

    result = _submit(conn, adapters={channel_id: fake}, upload=upload)

    assert not result.ok
    assert [r.status for r in result.results] == ["failed"]
    assert upload.calls == 1

    # No POST was attempted — that is what licenses the clear.
    #
    # Note the precision: `fake.calls` is NOT empty. The mandatory `creator_info`
    # pre-flight runs before the upload, so the adapter has been touched. But
    # creator_info is a READ that cannot create anything, and the question the
    # marker exists to answer is "might a post exist?". Asserting on `publish`
    # specifically says what is actually meant; asserting `fake.calls == []`
    # would be asserting something false about a system that is behaving
    # correctly.
    published = [c for c in fake.calls if c["method"] == "publish"]
    assert published == [], "adapter.publish ran despite the upload failing"

    # The row records the failure...
    rows = _publications(conn)
    assert len(rows) == 1
    assert rows[0]["status"] == "failed"
    assert "upload failed" in rows[0]["error"]

    # ...and NO marker is left for an operator to resolve by hand.
    assert pending_intents(conn, KIND) == [], (
        "an upload failure left a write-ahead marker; the platform was never "
        "called, so there is nothing uncertain to preserve"
    )


def test_a_platform_failure_still_leaves_the_marker(tracer):
    """
    The other half, and the one that must NOT change.

    A failure at or after `adapter.publish` IS ambiguous — a timeout is a request
    that may well have landed — so the marker stays and the next run probes.
    Without this test, "clear the marker on failure" could be widened to every
    failure and the suite would stay green while REQ-001's evidence was being
    thrown away.
    """
    conn, _asset_id, channel_id = tracer
    fake = FakeZernioPublisher(platform="instagram", fail_mode="timeout")

    result = _submit(conn, adapters={channel_id: fake})

    assert not result.ok
    assert [r.status for r in result.results] == ["failed"]

    pending = pending_intents(conn, KIND)
    assert len(pending) == 1, (
        "a platform-call failure cleared its marker; whether the post landed is "
        "unknown, and the marker is the only evidence an attempt was in flight"
    )
