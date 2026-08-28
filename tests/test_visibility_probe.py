"""
REQ-032 / D-32: TikTok visibility is pinned to SELF_ONLY until the probe passes.

What is actually being asserted
------------------------------
D-32's wording is precise and this file holds it to the letter: "Passing flips a
STORED FLAG, not a code path." So the tests below prove a behaviour change with
NO code change, NO reimport and NO restart -- a row appears in
`capability_probes` and the same live guard, on the same connection, in the same
process, starts permitting what it refused a line earlier. Then the row goes
away and the refusal comes back.

That round trip is the test. A test that only checked the refusal would pass
just as well against a guard that refuses unconditionally, which would be a
different (and permanently broken) system that looks identical from the outside
until the day someone runs the probe.

Why the gate exists at all
--------------------------
TikTok's published rule is that "all content posted by unaudited clients will be
restricted to private viewing mode" `[V]`. D-29 publishes through Zernio's
already-audited app, and Zernio's blog says it "handles the TikTok side... no
separate approval required" -- but that is a VENDOR claiming how TikTok treats
its own client, which is `[M]`, and the whole of D-29's premise rests on it.
A 200 response cannot tell you whether the post landed public or silently
private. Under this project's evidence discipline an `[M]` is a prior the system
tests; this probe is that test, and until it runs the prior does not get to act
like a fact.
"""

from __future__ import annotations

import json

import psycopg
import pytest

from tests.conftest import restore_probe_snapshot, write_probe_snapshot
from connectors import payload_builders
from connectors.payload_builders import build_tiktok_post_info
from connectors.ports import PlatformError
from ops.record_probe import delete_probe, record_probe
from publish.guard import (
    PRIVACY_LEVELS,
    SELF_ONLY,
    PublishRefused,
    VisibilityNotProbed,
    VisibilityNotSet,
    capability_probe_passed,
    enforce_publish_invariants,
)

#: The three enum values that are not SELF_ONLY. Every one of them is a public-ish
#: visibility the D-32 cap must refuse, and they are enumerated rather than
#: represented by PUBLIC_TO_EVERYONE alone: a cap written as
#: `!= "PUBLIC_TO_EVERYONE"` would let FOLLOWER_OF_CREATOR through, and
#: "followers only" is still not private. `[edge REQ-032/adjacency]`
NON_SELF_ONLY = tuple(level for level in PRIVACY_LEVELS if level != SELF_ONLY)

EVIDENCE = (
    "post 7412000000000000000 opened in a logged-out private window on "
    "2026-09-02; the video played and no login wall appeared"
)


def _tiktok_post_info(privacy_level=SELF_ONLY, **extra):
    """A guard-valid TikTok payload apart from whatever the test changes."""
    post_info = {"video_made_with_ai": True}
    if privacy_level is not None:
        post_info["privacy_level"] = privacy_level
    post_info.update(extra)
    return post_info


def _enforce(conn, post_info, *, channel_id=901, content_item_id=801):
    return enforce_publish_invariants(
        conn,
        content_item_id=content_item_id,
        channel_id=channel_id,
        platform="tiktok",
        post_info=post_info,
    )


@pytest.fixture()
def guarded(clean_b5_tables, clean_capability_probes):
    """
    A clean publications/events state AND a known-empty probe table.

    Both fixtures resolve to the same pooled connection, so the guard reads the
    probe rows this test writes -- which is the point: the read happens at call
    time on the caller's connection, not through some separately-configured
    channel a test could accidentally isolate itself from.
    """
    assert clean_b5_tables is clean_capability_probes
    return clean_capability_probes


# ===========================================================================
# The builder half -- REQ-032 before a connection is even involved
# ===========================================================================


@pytest.mark.parametrize("absent", [{}, {"privacy_level": None}])
def test_builder_refuses_an_absent_privacy_level(absent):
    """
    `[edge REQ-032/empty]` Never defaulted, not even to the safe value.

    Defaulting to SELF_ONLY would LOOK like the cautious choice and would be
    worse: REQ-032's cap is a decision, and a builder that makes it silently for
    a caller who forgot has converted an invariant into a convenience nobody has
    to think about -- which is exactly how it later gets overridden by someone
    who does not know it was a decision.
    """
    with pytest.raises(PlatformError) as exc:
        build_tiktok_post_info(**absent)
    assert "privacy_level" in str(exc.value)
    assert "never defaulted" in str(exc.value)


def test_builder_refuses_an_invalid_privacy_level():
    with pytest.raises(PlatformError) as exc:
        build_tiktok_post_info(privacy_level="PUBLIC")  # plausible, and not the enum
    assert "invalid privacy_level" in str(exc.value)


@pytest.mark.parametrize("level", NON_SELF_ONLY)
def test_builder_refuses_non_self_only_until_the_probe_boolean_is_true(level):
    with pytest.raises(PlatformError) as exc:
        build_tiktok_post_info(privacy_level=level)
    assert "REQ-032" in str(exc.value)

    permitted = build_tiktok_post_info(privacy_level=level, public_visibility_verified=True)
    assert permitted["privacy_level"] == level


def test_builder_permits_self_only_with_no_probe_at_all():
    """The cap is a cap, not a block: SELF_ONLY always builds."""
    assert build_tiktok_post_info(privacy_level=SELF_ONLY)["privacy_level"] == SELF_ONLY


def test_the_guard_and_the_builder_agree_on_the_privacy_enum():
    """
    The guard restates `PRIVACY_LEVELS` rather than importing it from
    `connectors/`, so that the enforcement layer does not depend on the layer it
    enforces against. Two copies is the cost; this test is what pays for it.
    """
    assert PRIVACY_LEVELS == payload_builders.PRIVACY_LEVELS
    assert SELF_ONLY == payload_builders.SELF_ONLY


# ===========================================================================
# The guard half -- DB-backed, read at call time
# ===========================================================================


@pytest.mark.parametrize("level", NON_SELF_ONLY)
def test_guard_refuses_every_non_self_only_level_while_unprobed(guarded, level):
    """`[edge REQ-032/adjacency]` All three, not just the obvious one."""
    conn = guarded
    with pytest.raises(VisibilityNotProbed) as exc:
        _enforce(conn, _tiktok_post_info(level))
    assert exc.value.reason == "visibility_not_probed"

    logged = conn.execute(
        "SELECT detail FROM events WHERE category = 'publish.refused' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert logged["reason"] == "visibility_not_probed"
    assert logged["privacy_level"] == level


def test_guard_permits_self_only_while_unprobed(guarded):
    conn = guarded
    assert _enforce(conn, _tiktok_post_info(SELF_ONLY)) == "801:901"


@pytest.mark.parametrize("absent", [{}, {"privacy_level": None}, {"privacy_level": "PUBLIC"}])
def test_guard_refuses_a_payload_that_names_no_valid_privacy_level(guarded, absent):
    """
    `[edge REQ-032/empty]` at the guard, not only at the builder.

    A hand-assembled payload that skips the builder must not reach TikTok with
    the visibility decision left open -- and note this refusal survives the
    probe being recorded, unlike the probe gate. Once a `public_visibility` row
    exists, "not SELF_ONLY" stops being a refusal, so a payload with no level at
    all would sail straight through if this check were folded into that one.
    """
    conn = guarded
    post_info = {"video_made_with_ai": True}
    post_info.update(absent)
    with pytest.raises(VisibilityNotSet) as exc:
        _enforce(conn, post_info)
    assert exc.value.reason == "visibility_not_set"

    record_probe(
        conn,
        platform="tiktok",
        capability="public_visibility",
        evidence=EVIDENCE,
    )
    with pytest.raises(VisibilityNotSet):
        _enforce(conn, post_info)


def test_recording_the_probe_flips_the_outcome_with_no_restart(guarded):
    """
    `[edge REQ-032/ordering]` The heart of D-32: a stored flag, not a code path.

    Same process, same imported module object, same connection. Nothing is
    reimported and nothing is reconstructed between the refusal and the
    permission -- the only thing that changes is a row in a table. If this ever
    needs a restart to pass, the flag has been cached somewhere and an operator
    revoking a wrong observation would not actually revoke anything.
    """
    conn = guarded
    post_info = _tiktok_post_info("PUBLIC_TO_EVERYONE")

    assert capability_probe_passed(conn, "tiktok", "public_visibility") is False
    with pytest.raises(VisibilityNotProbed):
        _enforce(conn, post_info)

    row, inserted = record_probe(
        conn,
        platform="tiktok",
        capability="public_visibility",
        evidence=EVIDENCE,
    )
    assert inserted is True
    assert row["evidence"] == EVIDENCE

    assert capability_probe_passed(conn, "tiktok", "public_visibility") is True
    assert _enforce(conn, post_info) == "801:901"

    # ... and revoking it re-arms the gate, in the same process, immediately.
    assert delete_probe(conn, platform="tiktok", capability="public_visibility") is True
    assert capability_probe_passed(conn, "tiktok", "public_visibility") is False
    with pytest.raises(VisibilityNotProbed):
        _enforce(conn, post_info)


def test_a_probe_for_a_different_platform_lifts_nothing(guarded):
    """
    An observation is about the platform it was made on.

    Recording that Instagram behaved is not evidence about TikTok, and a gate
    keyed loosely enough to be lifted by the wrong row is a gate that can be
    opened by accident.
    """
    conn = guarded
    record_probe(
        conn,
        platform="instagram",
        capability="public_visibility",
        evidence="not evidence about TikTok",
    )
    with pytest.raises(VisibilityNotProbed):
        _enforce(conn, _tiktok_post_info("PUBLIC_TO_EVERYONE"))


def test_a_probe_for_a_different_capability_lifts_nothing(guarded):
    """A disclosure observation says nothing about whether the post was visible."""
    conn = guarded
    record_probe(
        conn,
        platform="tiktok",
        capability="ai_disclosure",
        evidence="disclosure seen on the wire; says nothing about visibility",
    )
    with pytest.raises(VisibilityNotProbed):
        _enforce(conn, _tiktok_post_info("FOLLOWER_OF_CREATOR"))


def test_a_probe_row_cannot_be_recorded_without_evidence(guarded):
    """
    The `NOT NULL` column is the schema's half; this is the code's half.

    Postgres would accept `''` happily, and an empty string is the same lie as a
    NULL with better manners. Without this, the one control standing between a
    vendor's `[M]` marketing claim and a hard-coded rule is a column constraint
    that a caller can satisfy by typing two quote marks.
    """
    conn = guarded
    for evidence in ("", "   ", None):
        with pytest.raises(ValueError):
            record_probe(
                conn,
                platform="tiktok",
                capability="public_visibility",
                evidence=evidence,
            )
    assert capability_probe_passed(conn, "tiktok", "public_visibility") is False


# ---------------------------------------------------------------------------
# CR-03 -- the operator's evidence must survive a process that never unwinds
# ---------------------------------------------------------------------------

ROW = ("tiktok", "public_visibility", "video", "2026-08-28T10:00:00+00:00",
       "logged-out view of https://tiktok.com/@brand/video/123 showed the post")


def test_the_probe_snapshot_lands_on_disk_before_the_delete(clean_capability_probes):
    """
    CR-03. The rows must exist somewhere other than this process's memory while
    the table is empty. A Ctrl-Break, an NSSM reboot or an OOM skips the
    `finally`; before this fix that took the operator's only copy with it, and
    migration 004 says the sole way back is to publish another live post and
    look at it again.
    """
    conn = clean_capability_probes
    saved = [ROW]

    snapshot = write_probe_snapshot(saved)
    try:
        assert snapshot.exists(), "the delete would have been the only copy"
        assert json.loads(snapshot.read_text(encoding="utf-8")) == [list(ROW)]
    finally:
        snapshot.unlink(missing_ok=True)


def test_a_restore_that_puts_nothing_back_leaves_the_snapshot_behind(
    clean_capability_probes,
):
    """
    The unlink is guarded on rows being READ BACK, not on the INSERTs having
    been issued without raising.

    That distinction is the whole fix. An exception anywhere in the restore
    already leaves the file alone -- it propagates before the unlink either way,
    so a raising connection proves nothing about the guard (the first version of
    this test raised on the DELETE and passed against the unguarded code; it was
    measuring nothing). The case that needs the guard is the quiet one: the
    statements run, no error surfaces, and the rows are still not there --
    `ON CONFLICT DO NOTHING` against a table someone else repopulated
    differently, or a transaction that will not commit. Unlinking there is
    silent data loss inside a green run.
    """
    saved = [ROW]
    snapshot = write_probe_snapshot(saved)

    class QuietlyEmptyConn:
        """Accepts every write, then reports the table is still empty."""

        def execute(self, query, params=None):
            self.last = query
            return self

        def fetchone(self):
            return (0,)

    try:
        restore_probe_snapshot(QuietlyEmptyConn(), saved, snapshot)
        assert snapshot.exists(), (
            "the rows never landed and the only other copy was deleted anyway"
        )
    finally:
        snapshot.unlink(missing_ok=True)


def test_a_raising_restore_also_leaves_the_snapshot_behind(clean_capability_probes):
    """
    The stale-pooled-connection case from `test_pool_staleness.py`, pinned for
    completeness. This one holds by control flow rather than by the guard -- the
    raise propagates before any unlink -- so it is here to stop someone
    "simplifying" the unlink to a `finally`, which would break it.
    """
    saved = [ROW]
    snapshot = write_probe_snapshot(saved)

    class StaleConn:
        def execute(self, *_a, **_kw):
            raise psycopg.OperationalError("consuming input failed: server closed")

    try:
        with pytest.raises(psycopg.OperationalError):
            restore_probe_snapshot(StaleConn(), saved, snapshot)
        assert snapshot.exists(), "a failed restore deleted the only copy"
    finally:
        snapshot.unlink(missing_ok=True)


def test_the_restore_is_idempotent_and_then_drops_the_disk_copy(clean_capability_probes):
    """
    Re-running the restore must be harmless -- that is what makes the snapshot a
    recovery path an operator can use twice without thinking. Only once the rows
    are read back from the database does the file go.
    """
    conn = clean_capability_probes
    saved = [ROW]

    snapshot = write_probe_snapshot(saved)
    restore_probe_snapshot(conn, saved, snapshot)
    assert not snapshot.exists(), "rows are back; the disk copy is redundant"

    rows = conn.execute(
        "SELECT platform, capability, media_type FROM capability_probes"
    ).fetchall()
    assert rows == [(ROW[0], ROW[1], ROW[2])]

    # Second pass over the same rows: no duplicate-key error, same single row.
    snapshot = write_probe_snapshot(saved)
    restore_probe_snapshot(conn, saved, snapshot)
    assert conn.execute("SELECT count(*) FROM capability_probes").fetchone() == (1,)


# ---------------------------------------------------------------------------
# WR-08 -- `draft` is an invariant-bearing field and was the one left unrefused
# ---------------------------------------------------------------------------


def test_the_tiktok_builder_refuses_a_draft_override():
    """
    WR-08. The builder refuses overrides that unset `video_made_with_ai`,
    `content_preview_confirmed` and `express_consent_given`, and let `draft`
    through -- the one field TIKTOK_FIELDS itself documents as "True sends to
    Creator Inbox instead of publishing".
    """
    with pytest.raises(PlatformError) as exc:
        build_tiktok_post_info(privacy_level=SELF_ONLY, draft=True)
    assert "draft" in str(exc.value)

    # draft=False is the value the builder already sets; restating it is legal.
    assert build_tiktok_post_info(privacy_level=SELF_ONLY, draft=False)["draft"] is False


def test_the_guard_refuses_a_tiktok_payload_that_is_a_draft(guarded):
    """
    The second half, and the reason the builder fix alone is not enough: REQ-002
    and REQ-032 are enforced at the guard because a payload can arrive from
    anywhere, and D-41 says there is exactly one door.

    A draft that the bridge honours returns a post id and a 200. `publications`
    then records status='published' with a platform_post_id for a post sitting
    in the Creator Inbox that nobody can see -- a publication row describing a
    post that was never published. Which of `settings.draft` and the top-level
    `draft` Zernio honours is [ASSUMED], and an assumption is not a thing to
    publish on.
    """
    with pytest.raises(PublishRefused) as exc:
        _enforce(guarded, _tiktok_post_info(draft=True))
    assert "draft" in str(exc.value).lower()

    # The ordinary payload -- draft=False, as the builder sets it -- still passes.
    assert _enforce(guarded, _tiktok_post_info(draft=False))
