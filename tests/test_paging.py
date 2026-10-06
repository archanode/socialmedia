"""
ROADMAP criterion 3, the half that reaches a human: the operator gets paged.

Two layers, tested with two different fakes, on purpose:

  * The PIPELINE layer (a stage that raises, a launch the spend guard refuses)
    is tested against `FakeNotificationPort` from plan 01-04 and the real
    Supabase database. The claim being proven is "the failure path calls
    `.page(...)` with something an operator can act on", and that claim is about
    the state machine, not about Telegram.

  * The TRANSPORT layer (`TelegramNotifier`) is tested against an
    `httpx.MockTransport`. NO TEST IN THIS SUITE TOUCHES THE NETWORK. Live
    delivery is deliberately a human check (`python -m notify.telegram --test`),
    because an automated test that sends a real message spams the operator's
    phone on every run until they mute the channel -- at which point the alert
    path is broken in the only way that matters and every test still passes.

The token-leak tests are not decoration. The bot token is a path segment of
every Telegram URL, so `httpx`'s own `raise_for_status()` message embeds it:
`Client error '401 Unauthorized' for url 'https://api.telegram.org/bot<TOKEN>/...'`.
Letting that exception escape puts the token in the traceback, in the log file
NSSM captures, and in any dead_letter row that records the error -- which is
threat T-01-22 happening by default rather than by mistake.
"""

from __future__ import annotations

import inspect
import json
import logging

import httpx
import pytest

from connectors.fakes.fake_notification import FakeNotificationPort
from connectors.ports import NotificationPort
from db.client import log_event
from db.spend_guard import SpendCapExceeded
from notify import NullNotifier, NotifierNotConfigured, build_notifier
from notify.telegram import (
    MAX_MESSAGE_CHARS,
    TIMEOUT_SECONDS,
    TelegramError,
    TelegramNotConfigured,
    TelegramNotifier,
)

# WINDOWS #11: the D-10 import-ban scan below derives its package list from THE
# canonical one rather than keeping a second copy. Imported from the module that
# owns it and guards it — `test_the_production_package_list_covers_every_package_on_disk`
# fails if a package on disk is missing from it, so that one guard now protects
# this scan too.
from tests.test_permission_discipline import PRODUCTION_PACKAGES

#: The transport itself. Excluded from the scan because the ban is on importing
#: `notify.telegram` from OUTSIDE `notify/` — the package is allowed to import
#: its own module. Named rather than inlined so the test can assert it is
#: actually present in PRODUCTION_PACKAGES; a silent no-op exclusion would make
#: the scan flag the transport's own files.
TRANSPORT_PACKAGE = "notify"

# Imported for its import-time side effect: it populates STAGE_REGISTRY with the
# tracer bodies. Without it `collect` and `report` have no body, every run
# dead-letters on the first stage, and the "a healthy run pages nobody" test
# would pass for entirely the wrong reason.
from orchestrator import stages as _stages  # noqa: F401
from orchestrator.state_machine import STAGE_REGISTRY, create_run, resume_run

FAKE_TOKEN = "1234567890:AAH-FAKE-TOKEN-NEVER-REAL-abcdefghijk"
FAKE_CHAT_ID = "987654321"


# ---------------------------------------------------------------------------
# Transport-layer helpers
# ---------------------------------------------------------------------------


def stub_secrets(monkeypatch, token=FAKE_TOKEN, chat_id=FAKE_CHAT_ID):
    """
    Replace `get_secret` as seen by notify.telegram.

    Patched rather than injected: D-22 says the token is read from the secret
    store AT CALL TIME, and a constructor that accepted the token as an argument
    would let a caller (or a future refactor) supply it from anywhere -- an env
    var, a config file, a literal -- with no test noticing. Patching keeps the
    production code path the only code path.

    Patches the name BOUND IN notify.telegram, not `ops.secrets.get_secret`.
    The module does `from ops.secrets import get_secret`, so it holds its own
    reference; patching the source module would leave that binding untouched and
    the stub would silently not apply. The test would then hit the real store and
    pass or fail for reasons unrelated to what it claims to check.
    """
    values = {"telegram_bot_token": token, "telegram_chat_id": chat_id}

    def fake_get_secret(entry):
        return values.get(entry)

    monkeypatch.setattr("notify.telegram.get_secret", fake_get_secret)
    return values


def recording_transport(status=200, body=None, captured=None):
    """An httpx.MockTransport that records every request it is handed."""
    captured = [] if captured is None else captured

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        payload = body
        if payload is None:
            payload = {"ok": status == 200, "result": {"message_id": 42}}
        return httpx.Response(status, json=payload, request=request)

    return httpx.MockTransport(handler), captured


def sent_json(request: httpx.Request) -> dict:
    return json.loads(request.content.decode("utf-8"))


# ---------------------------------------------------------------------------
# D-10 -- the live adapter is a transport change and nothing else
# ---------------------------------------------------------------------------


def test_telegram_notifier_structurally_satisfies_the_notification_port():
    notifier = TelegramNotifier()
    assert isinstance(notifier, NotificationPort)


def test_the_live_adapter_and_the_fake_have_identical_port_signatures():
    """
    `runtime_checkable` only checks that the METHOD NAMES exist -- it says
    nothing about their parameters, so the isinstance test above is a weaker
    claim than it looks. This is the half that would actually catch a live
    adapter whose `page()` took different arguments from the fake every test in
    the suite was written against.
    """
    for method in ("page", "request_approval"):
        live = inspect.signature(getattr(TelegramNotifier, method))
        fake = inspect.signature(getattr(FakeNotificationPort, method))
        assert live == fake, f"{method}: live {live} != fake {fake}"


# ---------------------------------------------------------------------------
# sendMessage formatting
# ---------------------------------------------------------------------------


def test_page_posts_send_message_to_the_chat_id_read_from_the_secret_store(monkeypatch):
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()

    TelegramNotifier(transport=transport).page("Stage failed", "run 7 blew up")

    assert len(captured) == 1
    request = captured[0]
    assert request.method == "POST"
    assert str(request.url) == (
        f"https://api.telegram.org/bot{FAKE_TOKEN}/sendMessage"
    )
    payload = sent_json(request)
    assert payload["chat_id"] == FAKE_CHAT_ID
    assert "Stage failed" in payload["text"]
    assert "run 7 blew up" in payload["text"]


def test_page_html_escapes_the_body_so_a_stray_angle_bracket_cannot_break_it(
    monkeypatch,
):
    """
    `parse_mode: HTML` means Telegram parses the text. A dead_letter payload
    containing `<class 'RuntimeError'>` -- which is exactly what a Python error
    string looks like -- is invalid HTML, and Telegram answers 400 rather than
    delivering a mangled message. The page that fails to arrive is the one
    about the failure.
    """
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()

    TelegramNotifier(transport=transport).page(
        "<b>boom</b>", "raised <class 'RuntimeError'> & died"
    )

    text = sent_json(captured[0])["text"]
    assert "&lt;class &#x27;RuntimeError&#x27;&gt;" in text or "&lt;class" in text
    assert "&amp;" in text
    # The literal, unescaped tag from the caller must not survive into the text.
    assert "<b>boom</b>" not in text


def test_page_carries_meta_so_the_operator_can_find_the_run(monkeypatch):
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()

    TelegramNotifier(transport=transport).page(
        "Stage failed", "boom", run_id=12, stage="report", category="RuntimeError"
    )

    text = sent_json(captured[0])["text"]
    assert "run_id" in text and "12" in text
    assert "report" in text
    assert "RuntimeError" in text


def test_page_uses_a_ten_second_timeout(monkeypatch):
    """
    An unbounded pager blocks the failure path forever. httpx's default is 5s
    connect but no overall ceiling worth relying on, so the value is explicit --
    and asserted here, because a timeout nobody checks is a timeout somebody
    deletes.
    """
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()

    TelegramNotifier(transport=transport).page("t", "b")

    timeout = captured[0].extensions["timeout"]
    assert timeout["connect"] == TIMEOUT_SECONDS
    assert timeout["read"] == TIMEOUT_SECONDS


def test_an_over_long_body_is_truncated_below_telegrams_limit(monkeypatch):
    """
    Telegram rejects messages over 4096 characters outright. A dead_letter
    payload with a long traceback is well over it, so an untruncated pager
    fails precisely on the failures worth paging about.
    """
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()

    TelegramNotifier(transport=transport).page("t", "x" * 9000)

    text = sent_json(captured[0])["text"]
    assert len(text) <= MAX_MESSAGE_CHARS
    assert text.endswith("[truncated]")


# ---------------------------------------------------------------------------
# T-01-22 -- the token never escapes
# ---------------------------------------------------------------------------


def test_a_failed_send_raises_without_the_token_in_the_message(monkeypatch):
    stub_secrets(monkeypatch)
    transport, _ = recording_transport(
        status=401, body={"ok": False, "error_code": 401, "description": "Unauthorized"}
    )

    with pytest.raises(TelegramError) as excinfo:
        TelegramNotifier(transport=transport).page("t", "b")

    rendered = f"{excinfo.value!r} {excinfo.value}"
    assert FAKE_TOKEN not in rendered
    assert "REDACTED" in rendered
    # And nothing chained: httpx's own HTTPStatusError carries `.request.url`,
    # which is the token. `raise ... from None` is what drops it.
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None or excinfo.value.__suppress_context__


def test_a_transport_error_also_raises_without_the_token(monkeypatch):
    stub_secrets(monkeypatch)

    def explode(request):
        raise httpx.ConnectError("failed to connect", request=request)

    with pytest.raises(TelegramError) as excinfo:
        TelegramNotifier(transport=httpx.MockTransport(explode)).page("t", "b")

    assert FAKE_TOKEN not in f"{excinfo.value!r} {excinfo.value}"


def test_nothing_the_adapter_logs_contains_the_token_or_the_chat_id(
    monkeypatch, caplog
):
    stub_secrets(monkeypatch)
    transport, _ = recording_transport()

    with caplog.at_level(logging.DEBUG):
        TelegramNotifier(transport=transport).page("t", "b")

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert FAKE_TOKEN not in logged
    assert FAKE_CHAT_ID not in logged


def test_a_missing_secret_is_a_configuration_error_not_a_silent_no_op(monkeypatch):
    """
    Fail-closed, same rule as the spend guard: a pager that silently does
    nothing when its token is missing is indistinguishable from a system with
    nothing to report.
    """
    stub_secrets(monkeypatch, token=None)
    transport, captured = recording_transport()

    with pytest.raises(TelegramNotConfigured):
        TelegramNotifier(transport=transport).page("t", "b")
    assert captured == [], "no request should be attempted without a token"


# ---------------------------------------------------------------------------
# Approval scaffolding (Phase 7 consumes it; Phase 1 ships the alert path)
# ---------------------------------------------------------------------------


def test_request_approval_builds_the_inline_keyboard_shape_the_fake_records(
    monkeypatch,
):
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()

    result = TelegramNotifier(transport=transport).request_approval("ship it?", 77)

    payload = sent_json(captured[0])
    assert payload["reply_markup"]["inline_keyboard"] == [
        [
            {"text": "Approve", "callback_data": "approve:77"},
            {"text": "Reject", "callback_data": "reject:77"},
        ]
    ]
    assert result["ok"] is True

    # The fake and the live adapter must encode callback_data identically, or
    # the Phase 7 poll loop parses one shape and receives the other.
    fake = FakeNotificationPort()
    fake.request_approval("ship it?", 77)
    assert fake.approvals[0]["reply_markup"] == payload["reply_markup"]


def test_poll_updates_requests_long_polling_and_passes_the_offset(monkeypatch):
    stub_secrets(monkeypatch)
    transport, captured = recording_transport(body={"ok": True, "result": [{"a": 1}]})

    updates = TelegramNotifier(transport=transport).poll_updates(offset=15)

    assert updates == [{"a": 1}]
    request = captured[0]
    assert request.url.path.endswith("/getUpdates")
    assert request.url.params["offset"] == "15"
    assert int(request.url.params["timeout"]) > 0


def test_answer_callback_query_is_available_so_the_button_stops_spinning(monkeypatch):
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()

    TelegramNotifier(transport=transport).answer_callback_query("cb-1")

    assert captured[0].url.path.endswith("/answerCallbackQuery")
    assert sent_json(captured[0])["callback_query_id"] == "cb-1"


# ---------------------------------------------------------------------------
# The composition root's notifier factory
# ---------------------------------------------------------------------------


def test_live_paging_can_be_switched_off_for_tests_and_yields_a_null_notifier(
    monkeypatch,
):
    monkeypatch.setenv("MEDIA_LIVE_PAGING", "0")
    notifier = build_notifier()
    assert isinstance(notifier, NullNotifier)
    assert isinstance(notifier, NotificationPort)
    notifier.page("t", "b")  # no-op, must not raise


def test_an_unconfigured_notifier_refuses_at_the_composition_root(monkeypatch):
    """
    Fail at startup, not at 3am. A missing Telegram secret must stop the
    orchestrator from starting rather than surface as a page that never arrives
    on the one night it was needed.
    """
    monkeypatch.delenv("MEDIA_LIVE_PAGING", raising=False)
    monkeypatch.setattr("notify.telegram.get_secret", lambda entry: None)
    with pytest.raises(NotifierNotConfigured):
        build_notifier()


def test_build_notifier_returns_the_live_adapter_when_both_secrets_exist(monkeypatch):
    monkeypatch.delenv("MEDIA_LIVE_PAGING", raising=False)
    stub_secrets(monkeypatch)
    assert isinstance(build_notifier(), TelegramNotifier)


# ---------------------------------------------------------------------------
# ROADMAP criterion 3 -- the full chain, against the real database
# ---------------------------------------------------------------------------


def _exploding_stage(run_id, stage_id, conn):
    raise RuntimeError("paging test: stage body exploded on purpose")


@pytest.fixture(autouse=True)
def _isolate_page_dedupe(request):
    """
    Truncate the page-dedupe table for every DB test in this module.

    `operator_pages` (migration 022) is in B5_TABLES but not OPS_TABLES, so a
    test on `clean_ops_tables` inherits whatever dedupe slots earlier tests
    claimed -- and two tests here page the SAME key (`page_boom:RuntimeError`,
    both drive the boom stage through resume_run). Inside the six-hour
    cooldown the second test's page is suppressed as a duplicate, so its
    `page.failed == 1` assertion measures test order instead of the code:
    green alone, red in a full run, which is the worst failure mode a suite
    can have. Same shape and same remedy as test_health.py's
    `isolate_credential_sources`.
    """
    if "clean_ops_tables" in request.fixturenames:
        request.getfixturevalue("clean_ops_tables").execute(
            "TRUNCATE operator_pages"
        )


@pytest.fixture()
def boom_stage():
    STAGE_REGISTRY["page_boom"] = _exploding_stage
    try:
        yield "page_boom"
    finally:
        STAGE_REGISTRY.pop("page_boom", None)


@pytest.mark.slow
def test_a_failed_stage_dead_letters_stays_resumable_and_pages_exactly_once(
    clean_ops_tables, boom_stage
):
    conn = clean_ops_tables
    notifier = FakeNotificationPort()

    run_id = create_run(conn, None, "tracer", ["collect", boom_stage])
    status = resume_run(conn, run_id, notifier=notifier)

    assert status == "failed"

    # --- the durable half ---------------------------------------------------
    dead = conn.execute(
        "SELECT dl.error_payload FROM dead_letter dl "
        "JOIN pipeline_stages ps ON ps.id = dl.stage_id WHERE ps.run_id = %s",
        (run_id,),
    ).fetchall()
    assert len(dead) == 1

    # --- still resumable ----------------------------------------------------
    assert resume_run(conn, run_id, notifier=notifier) == "failed"

    # --- the human half -----------------------------------------------------
    assert len(notifier.pages) == 1, (
        f"expected exactly one page for one failure, got {notifier.pages}"
    )
    page = notifier.pages[0]
    blob = f"{page['title']} {page['body']} {page['meta']}"
    assert str(run_id) in blob, "the page must name the run"
    assert boom_stage in blob, "the page must name the stage"
    assert "RuntimeError" in blob, "the page must name the error category"


@pytest.mark.slow
def test_a_healthy_run_pages_nobody(clean_ops_tables):
    conn = clean_ops_tables
    notifier = FakeNotificationPort()
    run_id = create_run(conn, None, "tracer", ["collect", "report"])
    assert resume_run(conn, run_id, notifier=notifier) == "completed"
    assert notifier.pages == []


@pytest.mark.slow
def test_a_notifier_that_cannot_reach_telegram_does_not_swallow_the_failure(
    clean_ops_tables, boom_stage
):
    """
    The pager is called from inside the `except` block that dead-letters a
    stage. A pager that raises there would replace the original exception with
    its own, and the dead_letter row would describe Telegram being down instead
    of the thing that actually broke.
    """
    conn = clean_ops_tables
    notifier = FakeNotificationPort(fail_mode="timeout")

    run_id = create_run(conn, None, "tracer", ["collect", boom_stage])
    status = resume_run(conn, run_id, notifier=notifier)

    assert status == "failed"
    payload = conn.execute(
        "SELECT dl.error_payload FROM dead_letter dl "
        "JOIN pipeline_stages ps ON ps.id = dl.stage_id WHERE ps.run_id = %s",
        (run_id,),
    ).fetchone()[0]
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert "exploded on purpose" in payload["error"]

    # The undelivered page is itself logged, so "we never heard about it"
    # is answerable after the fact.
    failures = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'page.failed'"
    ).fetchone()[0]
    assert failures == 1


@pytest.mark.slow
def test_a_spend_refused_launch_pages_through_the_same_path(
    clean_ops_tables, monkeypatch
):
    """
    A refused launch is not a stage failure -- nothing is dead-lettered and the
    run stays resumable -- but it IS something the operator has to know about,
    because from the outside a circuit breaker that has tripped looks exactly
    like a system that quietly stopped working.
    """
    conn = clean_ops_tables
    notifier = FakeNotificationPort()
    run_id = create_run(conn, None, "tracer", ["collect"])

    def refuse(*args, **kwargs):
        raise SpendCapExceeded(None, __import__("decimal").Decimal("400"), None)

    monkeypatch.setattr("orchestrator.state_machine.check_stage_launch", refuse)

    with pytest.raises(SpendCapExceeded):
        resume_run(conn, run_id, notifier=notifier)

    assert len(notifier.pages) == 1
    blob = f"{notifier.pages[0]['title']} {notifier.pages[0]['body']} {notifier.pages[0]['meta']}"
    assert "spend" in blob.lower()
    assert str(run_id) in blob


@pytest.mark.slow
def test_resume_run_defaults_to_a_no_op_notifier(clean_ops_tables, boom_stage):
    """
    Every 01-01 test calls `resume_run(conn, run_id)` with two arguments. The
    notifier is optional and defaults to a no-op precisely so those stay valid
    -- the state machine takes a port, it does not know what Telegram is.
    """
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect", boom_stage])
    assert resume_run(conn, run_id) == "failed"


def test_no_module_outside_the_notify_package_imports_the_telegram_transport():
    """
    D-10, mechanically, and by AST rather than by grep.

    A text search would flag `state_machine.py` for the sentence in `fail_stage`
    explaining that the paging half is plan 01-06 -- and the obvious way to make
    that pass is to delete the explanation, which is exactly backwards. Parsing
    the imports asks the question that actually matters: does anything outside
    `notify/` DEPEND on the transport? The moment something does, swapping the
    adapter stops being "a transport change and nothing else".

    Same reasoning, and the same technique, as tests/test_permission_discipline.py.
    """
    import ast
    import pathlib

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    offenders = []
    # WINDOWS #11. This used to walk its OWN hand-maintained tuple of packages --
    # a second copy of PRODUCTION_PACKAGES that the drift guard in
    # test_permission_discipline.py does not cover. A package added and correctly
    # listed THERE silently stopped being scanned HERE, which is the same
    # decaying-inclusion-list shape that list's own docstring warns about, one
    # level up: the guard against a stale list was itself keyed to a stale list.
    #
    # Now derived. Adding a package to PRODUCTION_PACKAGES extends this scan
    # automatically, and the existing
    # `test_the_production_package_list_covers_every_package_on_disk` is what
    # keeps THAT list honest — so there is one list, one guard, and no second
    # promise maintained by memory.
    assert TRANSPORT_PACKAGE in PRODUCTION_PACKAGES, (
        f"{TRANSPORT_PACKAGE!r} is not in PRODUCTION_PACKAGES, so excluding it "
        f"below is a no-op and this scan would flag the transport's own modules "
        f"as offenders. The exclusion and the list have drifted apart."
    )
    for package in (p for p in PRODUCTION_PACKAGES if p != TRANSPORT_PACKAGE):
        for path in sorted((repo_root / package).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                    "notify.telegram"
                ):
                    offenders.append(path.relative_to(repo_root).as_posix())
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("notify.telegram"):
                            offenders.append(path.relative_to(repo_root).as_posix())

    assert offenders == [], (
        "the Telegram transport is imported outside notify/: " + "; ".join(offenders)
    )


# ---------------------------------------------------------------------------
# WR-03 -- the port must declare every method the publish path calls
# ---------------------------------------------------------------------------


def test_the_port_declares_every_method_the_publish_path_calls():
    """
    WR-03. `NotificationPort` declared `page` and `request_approval`.
    `_await_operator_decision` calls `poll_updates`, `from_operator` and
    `answer_callback_query` -- none of them on the port, none of them on the
    shared fake. The only object implementing all five was `ApprovalNotifier`,
    a class local to one test module.

    So `isinstance(notifier, NotificationPort)` was True for an object that
    crashes the publish path, and it crashes AFTER the approvals row is
    INSERTed -- leaving the same permanently pending row CR-01 produced, from a
    different direction. A Phase 5 tool wrapper or an operator debugging with
    `run_submit(..., notifier=FakeNotificationPort())` is all it takes.
    """
    required = {"page", "request_approval", "poll_updates", "from_operator",
                "answer_callback_query"}
    assert required <= set(NotificationPort.__protocol_attrs__)


def test_the_live_adapter_and_the_fake_agree_on_every_port_method():
    """
    The signature check, driven off the PORT rather than a hand-written tuple.

    The tuple it replaces was itself an inclusion list of the kind this phase
    kept getting bitten by: it named `page` and `request_approval`, so it went
    on passing against a fake missing the three methods that matter most.
    Iterating `__protocol_attrs__` means adding a method to the port is what
    puts it under test, with nothing to remember.
    """
    for method in sorted(NotificationPort.__protocol_attrs__):
        live = inspect.signature(getattr(TelegramNotifier, method))
        fake = inspect.signature(getattr(FakeNotificationPort, method))
        assert live == fake, f"{method}: live {live} != fake {fake}"


def test_the_shared_fake_can_drive_a_whole_approval_conversation():
    """
    A fake that satisfies the port by raising `NotImplementedError` would pass
    the two tests above and still crash the publish path. This one holds the
    round trip: request, poll, recognise the operator, acknowledge.
    """
    fake = FakeNotificationPort()
    fake.request_approval("publish this?", content_item_id=42)

    updates = fake.poll_updates()
    assert updates, "the queued approval card produced no update to poll"
    assert fake.from_operator(updates[0]) is True
    assert fake.answer_callback_query(updates[0]["callback_query"]["id"])["ok"]

    # Offset acknowledgement drops what was already read -- the real semantics
    # the poll loop's cursor depends on.
    assert fake.poll_updates(updates[-1]["update_id"] + 1) == []


# ---------------------------------------------------------------------------
# Approval previews: the operator sees the media type they are approving
# ---------------------------------------------------------------------------


def test_a_video_preview_goes_through_sendVideo(monkeypatch, tmp_path):
    """
    Every preview used to go through sendPhoto, so an mp4 got a 400 from
    Telegram, the fail-open handler downgraded the ask to text-only, and the
    operator approved every VIDEO post blind -- the one media type they can
    least judge from a caption.
    """
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"not really an mp4, but the transport is fake")

    TelegramNotifier(transport=transport).request_approval(
        "approve this reel?", 7, media_path=str(video)
    )

    paths = [httpx.URL(str(r.url)).path for r in captured]
    assert any(p.endswith("/sendVideo") for p in paths), paths
    assert not any(p.endswith("/sendPhoto") for p in paths), paths
    # The buttons still ride on the follow-up message, exactly as before.
    assert paths[-1].endswith("/sendMessage")


def test_an_image_preview_still_goes_through_sendPhoto(monkeypatch, tmp_path):
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()
    image = tmp_path / "still.jpg"
    image.write_bytes(b"jpeg-ish bytes")

    TelegramNotifier(transport=transport).request_approval(
        "approve this image?", 8, media_path=str(image)
    )

    paths = [httpx.URL(str(r.url)).path for r in captured]
    assert any(p.endswith("/sendPhoto") for p in paths), paths
    assert not any(p.endswith("/sendVideo") for p in paths), paths


def test_an_unknown_suffix_falls_back_to_the_photo_path(monkeypatch, tmp_path):
    """The pre-existing behaviour for exactly these files -- and if Telegram
    refuses it, the ask still goes out text-only (the caller's fail-open)."""
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()
    blob = tmp_path / "artifact.bin"
    blob.write_bytes(b"?")

    TelegramNotifier(transport=transport).request_approval(
        "approve?", 9, media_path=str(blob)
    )
    paths = [httpx.URL(str(r.url)).path for r in captured]
    assert any(p.endswith("/sendPhoto") for p in paths), paths


def _slides(tmp_path, count):
    out = []
    for index in range(count):
        path = tmp_path / f"slide-{index + 1}.jpg"
        path.write_bytes(f"slide {index + 1} bytes".encode())
        out.append(str(path))
    return out


def test_a_carousel_preview_is_one_media_group_with_every_slide(
    monkeypatch, tmp_path
):
    """
    2026-10-06. The operator approves the whole carousel, not its cover: every
    slide goes in ONE sendMediaGroup album, uploaded as bytes, in order. The
    buttons stay on their own sendMessage -- an album cannot carry a keyboard.
    """
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()
    slides = _slides(tmp_path, 3)

    TelegramNotifier(transport=transport).request_approval(
        "approve this carousel?", 11, media_path=slides[0], media_paths=slides
    )

    paths = [httpx.URL(str(r.url)).path for r in captured]
    assert [p.rsplit("/", 1)[-1] for p in paths] == ["sendMediaGroup", "sendMessage"]
    album = captured[0].content
    for index in range(3):
        assert f"attach://slide{index}".encode() in album
        assert f"slide {index + 1} bytes".encode() in album
    # Ordered: slide 1's bytes precede slide 3's in the multipart body.
    assert album.index(b"slide 1 bytes") < album.index(b"slide 3 bytes")
    assert "reply_markup" in sent_json(captured[-1])


def test_a_failed_album_still_asks_with_text_only(monkeypatch, tmp_path):
    """Fail-open, as for the single photo: a preview problem never blocks the ask."""
    stub_secrets(monkeypatch)
    captured: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path.endswith("/sendMediaGroup"):
            return httpx.Response(400, json={"ok": False}, request=request)
        return httpx.Response(200, json={"ok": True, "result": {}}, request=request)

    slides = _slides(tmp_path, 2)
    TelegramNotifier(transport=httpx.MockTransport(handler)).request_approval(
        "approve?", 12, media_path=slides[0], media_paths=slides
    )
    assert captured[-1].url.path.endswith("/sendMessage")
    assert "reply_markup" in sent_json(captured[-1])


def test_a_single_media_ask_never_sends_an_album(monkeypatch, tmp_path):
    stub_secrets(monkeypatch)
    transport, captured = recording_transport()
    image = tmp_path / "still.jpg"
    image.write_bytes(b"jpeg-ish bytes")
    TelegramNotifier(transport=transport).request_approval(
        "approve?", 13, media_path=str(image)
    )
    paths = [httpx.URL(str(r.url)).path for r in captured]
    assert not any(p.endswith("/sendMediaGroup") for p in paths), paths
