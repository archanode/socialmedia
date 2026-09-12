"""
REQ-009's shared-pool half: reconcile against the LIVE vendor balance.

The gap this closes, stated once
---------------------------------
`cost_ledger` records every credit THIS SYSTEM spends. The Higgsfield credit
pool is shared with the operator's manual Studio use -- operator-confirmed
2026-09-03, and measured: the balance fell 1132.5 -> 912.99 in about a day while
Phase 3's plans accounted for 0.60 of it. The other ~219 credits were hand
generation, entirely legitimate and entirely invisible to the ledger.

So a guard that authorises spend by summing its own ledger against a cap will
approve a generation stage against an already-drained pool. The refusal REQ-009
promises never fires; the run dies mid-cycle on a hard vendor error instead.
That is the ungraceful version of the outcome the cap exists to prevent, and it
costs the credits spent getting there.

What is asserted here
----------------------
1. A live balance at or below the operator's reserve floor REFUSES.
2. An UNREADABLE balance refuses too. This is the inversion the whole mechanism
   exists to prevent -- "we could not ask" must never become "plenty left".
3. An unset floor refuses (fail-closed, same rule as `spend_cap_usd`).
4. Every refusal is a `SpendCapExceeded`, so the state machine's existing
   `except SpendCapExceeded` path pages and leaves the run resumable without
   knowing these types exist.
5. A permitted launch records the live balance NEXT TO the ledger sum. Their
   divergence is the shared-pool drift, and that event is the only place the two
   numbers ever meet.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from config import settings
from db.spend_guard import (
    CreditBalanceExhausted,
    CreditBalanceUnreadable,
    CreditFloorNotConfigured,
    SpendCapExceeded,
    check_credit_floor,
)
from generation import higgsfield_cli

PROVIDER = "higgsfield"


@pytest.fixture()
def floor_set(monkeypatch):
    """An operator who has set a reserve floor of 100 credits."""
    monkeypatch.setattr(settings, "get_credit_reserve_floor", lambda **_: Decimal("100"))
    return Decimal("100")


def events(conn, category):
    return conn.execute(
        "SELECT detail FROM events WHERE category = %s ORDER BY id",
        (category,),
    ).fetchall()


# ---------------------------------------------------------------------------
# 1. The refusals
# ---------------------------------------------------------------------------


def test_a_balance_at_the_floor_refuses(clean_ops_tables, db_conn, floor_set):
    """
    `<=`, not `<`. At the floor the reserve is already consumed and the stage
    about to launch would spend past it -- the same boundary reasoning as
    `check_spend_cap`'s `>=`.
    """
    with pytest.raises(CreditBalanceExhausted) as caught:
        check_credit_floor(
            db_conn,
            balance_reader=lambda: Decimal("100"),
            provider=PROVIDER,
            stage_name="generate",
        )
    assert caught.value.balance == Decimal("100")
    assert caught.value.floor == Decimal("100")
    assert caught.value.reason == "credit_balance_exhausted"


def test_a_balance_below_the_floor_refuses(clean_ops_tables, db_conn, floor_set):
    with pytest.raises(CreditBalanceExhausted):
        check_credit_floor(
            db_conn, balance_reader=lambda: Decimal("12.5"), provider=PROVIDER
        )


def test_a_balance_above_the_floor_permits_and_returns_it(
    clean_ops_tables, db_conn, floor_set
):
    balance = check_credit_floor(
        db_conn, balance_reader=lambda: Decimal("912.84"), provider=PROVIDER
    )
    assert balance == Decimal("912.84")


def test_an_unreadable_balance_refuses_rather_than_reading_as_plenty(
    clean_ops_tables, db_conn, floor_set
):
    """
    THE inversion. A vendor that cannot be reached is not a vendor with credits.

    The tempting fallback -- carry on, we will find out when a call fails -- is
    precisely the mid-cycle hard failure the graceful refusal replaces, plus
    whatever was spent getting there.
    """

    def unreachable():
        raise higgsfield_cli.CreditBalanceUnavailable("hf.exe timed out")

    with pytest.raises(CreditBalanceUnreadable) as caught:
        check_credit_floor(
            db_conn, balance_reader=unreachable, provider=PROVIDER
        )
    # Deliberately NOT zero. A zero reads as a measurement; this is the absence
    # of one, and the distinction decides what the operator should do next.
    assert caught.value.balance is None
    assert caught.value.reason == "credit_balance_unreadable"
    assert "hf.exe timed out" in str(caught.value)


def test_an_unset_floor_refuses(clean_ops_tables, db_conn, monkeypatch):
    """
    Fail-closed, exactly as `spend_cap_usd` is. An unwritten reserve is not a
    zero reserve -- how much headroom to leave for manual generation is a
    governance decision, and a default would make it silently.
    """

    def unset(**_):
        raise settings.InvariantNotSet("higgsfield_credit_reserve_floor is null")

    monkeypatch.setattr(settings, "get_credit_reserve_floor", unset)

    called: list[str] = []

    def reader():
        called.append("read")
        return Decimal("999999")

    with pytest.raises(CreditFloorNotConfigured):
        check_credit_floor(db_conn, balance_reader=reader, provider=PROVIDER)

    # The floor is read BEFORE the vendor is asked: an unconfigured guard must
    # not spend a subprocess launch discovering it is unconfigured.
    assert called == []


def test_the_operator_has_set_the_floor_to_a_positive_number():
    """
    UPDATED 2026-09-12 (Stage 3): the operator has RATIFIED the floor (300).

    This test used to assert the repo ships it UNSET -- a guard against an
    executor settling an open operator decision (03-RESEARCH Open Question 2's
    sibling) by defaulting a number. That guard did its job: the value was
    decided by a human editing invariants.yaml, not defaulted in code. Now that
    it is set, the live invariant is that the floor is a positive number the
    credit guard can actually enforce -- a null here would turn the guard off,
    and a zero or negative one would be nonsense. If it reverts to null, this
    reverts to the old must-decide assertion.
    """
    floor = settings.load_invariants(refresh=True).get("higgsfield_credit_reserve_floor")
    assert floor is not None, (
        "higgsfield_credit_reserve_floor is null again. If deliberate, restore "
        "the must-decide assertion; an unset floor turns the credit guard off."
    )
    assert float(floor) > 0, f"the reserve floor must be positive, got {floor!r}"


# ---------------------------------------------------------------------------
# 2. Inheritance is doing the safety work
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "refusal",
    [CreditBalanceExhausted, CreditBalanceUnreadable, CreditFloorNotConfigured],
)
def test_every_credit_refusal_is_a_spend_cap_exceeded(refusal):
    """
    `orchestrator/state_machine.py` refuses, pages and leaves the run resumable
    on `except SpendCapExceeded`. That call site was written before this half
    existed and is not edited by it -- which only holds if these are subclasses.
    Siblings would let the new refusals escape the one handler that knows what
    to do with a tripped breaker.
    """
    assert issubclass(refusal, SpendCapExceeded)


# ---------------------------------------------------------------------------
# 3. The refusals and the reconciliation are on the forensic log
# ---------------------------------------------------------------------------


def test_a_refusal_lands_under_the_same_category_the_cap_uses(
    clean_ops_tables, db_conn, floor_set
):
    """
    One `spend.refused` category whichever half said no, distinguished by
    `reason`. The health job already pages on this category; a new category
    would be a refusal nobody is watching for.
    """
    with pytest.raises(CreditBalanceExhausted):
        check_credit_floor(
            db_conn,
            balance_reader=lambda: Decimal("3"),
            provider=PROVIDER,
            stage_name="generate",
        )

    rows = events(db_conn, "spend.refused")
    assert len(rows) == 1
    detail = rows[0][0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["reason"] == "credit_balance_exhausted"
    assert detail["balance_credits"] == "3"
    assert detail["floor_credits"] == "100"
    assert detail["stage_name"] == "generate"


def test_a_permitted_launch_records_the_balance_beside_the_ledger_sum(
    clean_b5_tables, clean_ops_tables, db_conn, floor_set
):
    """
    The shared-pool drift, made queryable.

    The ledger says what this system spent; the balance says what is left. Their
    divergence is the operator's manual use, and it cannot be reconstructed
    afterwards -- there is no row for it anywhere. So the one moment both
    numbers are in hand is the moment to write them down together.
    """
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, status) "
        "VALUES ('reconcile-me', 'Reconcile', 'active') RETURNING id"
    ).fetchone()[0]
    db_conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, 'video_producer', 'higgsfield', 'generation', %s, 'x')",
        (asset_id, Decimal("0.0198")),
    )

    check_credit_floor(
        db_conn,
        balance_reader=lambda: Decimal("912.84"),
        provider=PROVIDER,
        asset_id=asset_id,
        window_days=7,
        stage_name="generate",
    )

    rows = events(db_conn, "spend.reconciled")
    assert len(rows) == 1
    detail = rows[0][0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["balance_credits"] == "912.84"
    assert detail["ledger_usd"] == "0.0198"
    assert detail["window_days"] == 7
    # str, not float: these are the exact numbers the comparison used, and this
    # column is JSON.
    assert isinstance(detail["balance_credits"], str)


def test_the_ledger_sum_is_skipped_when_no_window_is_given(
    clean_ops_tables, db_conn, floor_set
):
    """
    A cap amount without a window is not a cap (the module's own rule), so a
    ledger sum without one is not a ledger sum either. It is omitted rather than
    computed over an invented window.
    """
    check_credit_floor(
        db_conn, balance_reader=lambda: Decimal("500"), provider=PROVIDER
    )
    detail = events(db_conn, "spend.reconciled")[0][0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["ledger_usd"] is None


# ---------------------------------------------------------------------------
# 4. The reader itself: parsing the vendor envelope
# ---------------------------------------------------------------------------


WORKSPACES = [
    {
        "id": "61dac200-4177-4923-ac0f-92e5d43da429",
        "name": None,
        "plan_type": "ultra",
        "credits": 913.9500122070312,
        "is_selected": True,
        "user_role": "owner",
    }
]


def test_the_balance_comes_from_the_selected_workspace(monkeypatch, tmp_path):
    """Against the verbatim live envelope captured by 03-01."""
    monkeypatch.setattr(
        higgsfield_cli, "WORKSPACE_CONFIG_PATH", tmp_path / "absent.json"
    )
    monkeypatch.setattr(
        higgsfield_cli,
        "call_with_credential_watch",
        lambda *a, **k: WORKSPACES,
    )
    balance = higgsfield_cli.credit_balance()
    # Decimal(str(float)) preserves the vendor's digits exactly. Decimal(float)
    # would carry binary representation error into a governance comparison.
    assert balance == Decimal("913.9500122070312")


def test_the_config_files_workspace_wins_over_the_listings_flag(
    monkeypatch, tmp_path
):
    """
    `config.json` holds the id `ensure_workspace` actually SET, so it is the
    workspace `generate` will bill. Reading another workspace's balance while
    this one's credits are spent is a guard pointed at the wrong number.
    """
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"workspace_id": "second"}), encoding="utf-8")
    monkeypatch.setattr(higgsfield_cli, "WORKSPACE_CONFIG_PATH", config)
    monkeypatch.setattr(
        higgsfield_cli,
        "call_with_credential_watch",
        lambda *a, **k: [
            {"id": "first", "credits": 900, "is_selected": True},
            {"id": "second", "credits": 4, "is_selected": False},
        ],
    )
    assert higgsfield_cli.credit_balance() == Decimal("4")


def test_several_workspaces_and_no_unique_selection_refuses(monkeypatch, tmp_path):
    monkeypatch.setattr(
        higgsfield_cli, "WORKSPACE_CONFIG_PATH", tmp_path / "absent.json"
    )
    monkeypatch.setattr(
        higgsfield_cli,
        "call_with_credential_watch",
        lambda *a, **k: [
            {"id": "a", "credits": 900},
            {"id": "b", "credits": 4},
        ],
    )
    with pytest.raises(higgsfield_cli.CreditBalanceUnavailable):
        higgsfield_cli.credit_balance()


@pytest.mark.parametrize(
    "listing",
    [
        [],
        "not a list",
        [{"id": "a", "is_selected": True}],  # present, no credits key
        [{"id": "a", "is_selected": True, "credits": None}],
        [{"id": "a", "is_selected": True, "credits": "lots"}],
    ],
)
def test_every_unusable_envelope_refuses_rather_than_defaulting(
    monkeypatch, tmp_path, listing
):
    """
    Five shapes, one outcome. Any of them silently becoming a number is the
    failure -- `credits or 0` would turn a missing key into an exhausted pool
    (harmless), and a `credits or DEFAULT` would turn it into a full one (not).
    """
    monkeypatch.setattr(
        higgsfield_cli, "WORKSPACE_CONFIG_PATH", tmp_path / "absent.json"
    )
    monkeypatch.setattr(
        higgsfield_cli, "call_with_credential_watch", lambda *a, **k: listing
    )
    with pytest.raises(higgsfield_cli.CreditBalanceUnavailable):
        higgsfield_cli.credit_balance()


def test_a_failing_cli_call_becomes_an_unavailable_balance(monkeypatch, tmp_path):
    monkeypatch.setattr(
        higgsfield_cli, "WORKSPACE_CONFIG_PATH", tmp_path / "absent.json"
    )

    def boom(*a, **k):
        raise higgsfield_cli.HiggsfieldCLIError("rc=1")

    monkeypatch.setattr(higgsfield_cli, "call_with_credential_watch", boom)
    with pytest.raises(higgsfield_cli.CreditBalanceUnavailable):
        higgsfield_cli.credit_balance()


def test_a_torn_credential_is_not_flattened_into_an_unreadable_balance(
    monkeypatch, tmp_path
):
    """
    T-03-01 is its own page. "The credential file is half-written" and "we could
    not read the balance" need different operator responses -- re-authenticate
    versus check the network -- so the more specific exception passes through.
    """
    monkeypatch.setattr(
        higgsfield_cli, "WORKSPACE_CONFIG_PATH", tmp_path / "absent.json"
    )

    def torn(*a, **k):
        raise higgsfield_cli.CredentialsTorn("credentials.json unparseable")

    monkeypatch.setattr(higgsfield_cli, "call_with_credential_watch", torn)
    with pytest.raises(higgsfield_cli.CredentialsTorn):
        higgsfield_cli.credit_balance()


def test_the_guard_does_not_re_flatten_the_torn_credential_one_layer_up(
    clean_ops_tables, db_conn, floor_set
):
    """
    WR-01. The test above proves `credit_balance` keeps the distinction; this
    proves `check_credit_floor` does not immediately undo it.

    Its `except Exception` converted every reader failure into
    `CreditBalanceUnreadable`, whose `reason` tells the pager to fix the vendor
    connection. For a torn credential the correct instruction is the opposite --
    do NOT retry, re-run `higgsfield auth login` interactively -- because a
    retry against a half-written credential is how a recoverable incident
    becomes a lost account. Two layers each doing the right thing and the merge
    happening between them is exactly the shape that survives review.
    """

    def torn():
        raise higgsfield_cli.CredentialsTorn("credentials.json unparseable")

    with pytest.raises(higgsfield_cli.CredentialsTorn) as caught:
        check_credit_floor(
            db_conn,
            balance_reader=torn,
            provider=PROVIDER,
            reraise_types=(higgsfield_cli.CredentialsTorn,),
        )
    assert "credentials.json unparseable" in str(caught.value)

    # And it is NOT filed in the event log as a credit-balance refusal, which
    # would put the wrong reason in front of whoever reads the timeline.
    reasons = [
        row[0]
        for row in db_conn.execute(
            "SELECT detail->>'reason' FROM events WHERE category = %s",
            ("spend.refused",),
        ).fetchall()
    ]
    assert "credit_balance_unreadable" not in reasons


def test_an_unlisted_reader_exception_is_still_an_unreadable_balance(
    clean_ops_tables, db_conn, floor_set
):
    """
    The negative control for the test above.

    `reraise_types` must be a named, narrow exemption -- not a hole that lets
    every reader failure escape as itself. An escaping `CreditBalanceUnavailable`
    would stop being a `SpendCapExceeded`, and `orchestrator/state_machine.py`'s
    `except SpendCapExceeded` handler -- the one that pages and leaves the run
    RESUMABLE -- would no longer catch it.
    """

    def unreachable():
        raise higgsfield_cli.CreditBalanceUnavailable("hf.exe timed out")

    with pytest.raises(CreditBalanceUnreadable) as caught:
        check_credit_floor(
            db_conn,
            balance_reader=unreachable,
            provider=PROVIDER,
            reraise_types=(higgsfield_cli.CredentialsTorn,),
        )
    assert caught.value.reason == "credit_balance_unreadable"
