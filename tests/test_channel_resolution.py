"""
A handle that matches two channels is REFUSED, never resolved by luck.

The bug this pins, observed live 2026-08-31
--------------------------------------------
`_resolve_channels` built `by_handle = {row[2]: ... for row in rows}` -- a dict
comprehension keyed on the handle alone. A brand with the same @name on
Instagram and Facebook therefore produced two rows with one key, the second
silently overwrote the first, and the higher channel id won.

An operator ran `--channels "@ginrummysuper"` intending Instagram and the submit
resolved to the FACEBOOK channel. It was caught only because Facebook happened
to be refused-closed by REQ-002's disclosure gate; with that probe recorded, the
post would have published to the wrong platform and reported success.

Why refusing is right, rather than adding a unique constraint
--------------------------------------------------------------
`channels` deliberately has no uniqueness constraint on (asset_id, handle),
because one brand legitimately uses the same @name across platforms. The
ambiguity is real data, not a data error, so it cannot be designed away at the
schema level -- it belongs to the caller, who says which platform they meant.

Same shape as CR-02 in `build_facebook_post_info`: when two candidates exist and
nothing in the call says which, there is no safe ranking, only a refusal.
"""

from __future__ import annotations

import pytest

from ops.submit import AmbiguousChannel, UnknownChannel, _resolve_channels

# (channel_id, platform, handle, credential_ref) -- the SELECT's column order.
ROWS = [
    (4, "instagram", "@ginrummysuper", "ig-account"),
    (5, "facebook", "@ginrummysuper", "fb-account"),
    (9, "instagram", "@other", "other-account"),
]


class _FakeConn:
    """Returns the rows whose handle is in the query's ANY(%s) list."""

    def __init__(self, rows=ROWS):
        self.rows = rows

    def execute(self, _sql, params):
        _asset_id, handles = params
        wanted = set(handles)
        rows = [r for r in self.rows if r[2] in wanted]

        class _Result:
            def fetchall(self_inner):
                return rows

        return _Result()


def test_an_ambiguous_handle_is_refused_not_silently_routed():
    """The regression. Before the fix this returned the Facebook channel."""
    with pytest.raises(AmbiguousChannel) as excinfo:
        _resolve_channels(_FakeConn(), 6, ["@ginrummysuper"])

    message = str(excinfo.value)
    # Both candidates must be NAMED. "ambiguous" alone leaves the operator to go
    # digging; the remedy should be readable in the refusal itself.
    assert "instagram:@ginrummysuper (channel 4)" in message
    assert "facebook:@ginrummysuper (channel 5)" in message
    assert "instagram:@ginrummysuper" in message  # the suggested qualifier


def test_a_platform_qualified_handle_resolves_to_that_platform():
    assert _resolve_channels(_FakeConn(), 6, ["instagram:@ginrummysuper"]) == [
        (4, "instagram", "ig-account")
    ]
    assert _resolve_channels(_FakeConn(), 6, ["facebook:@ginrummysuper"]) == [
        (5, "facebook", "fb-account")
    ]


def test_an_unambiguous_bare_handle_still_works():
    """
    The fix must not make every caller qualify. A handle used on ONE platform
    resolves bare, which is the common case and what Phase 3's generator emits.
    """
    assert _resolve_channels(_FakeConn(), 6, ["@other"]) == [
        (9, "instagram", "other-account")
    ]


def test_a_qualifier_naming_a_platform_the_handle_lacks_is_refused():
    with pytest.raises(UnknownChannel) as excinfo:
        _resolve_channels(_FakeConn(), 6, ["tiktok:@ginrummysuper"])
    assert "tiktok" in str(excinfo.value)


def test_order_is_preserved_across_mixed_bare_and_qualified_requests():
    """
    Channels are independent acts (D-40) and the caller's order is the order
    results come back in -- `_in_request_order` downstream depends on it.
    """
    resolved = _resolve_channels(
        _FakeConn(), 6, ["@other", "facebook:@ginrummysuper", "instagram:@ginrummysuper"]
    )
    assert [platform for _id, platform, _ref in resolved] == [
        "instagram",
        "facebook",
        "instagram",
    ]
    assert [cid for cid, _p, _r in resolved] == [9, 5, 4]


def test_a_handle_containing_a_colon_is_not_mistaken_for_a_qualifier():
    """
    Only a known platform word before a colon qualifies. Otherwise a handle that
    contains a colon would become unreachable -- a fix that broke a different
    set of handles than the one it repaired.
    """
    rows = [(11, "instagram", "weird:handle", "ref")]
    assert _resolve_channels(_FakeConn(rows), 6, ["weird:handle"]) == [
        (11, "instagram", "ref")
    ]


def test_a_missing_handle_still_raises_unknown_channel():
    with pytest.raises(UnknownChannel):
        _resolve_channels(_FakeConn(), 6, ["@nobody"])
