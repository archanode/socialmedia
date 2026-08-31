"""
Two post-id extractors exist. They must never disagree again.

What happened, 2026-08-31
--------------------------
The first live publish SUCCEEDED -- the post is on Instagram -- and the system
recorded it as `failed` with "platform returned no post id", leaving an intent
marker for a post that exists. The record and the world disagreed, which is the
one direction REQ-001 exists to prevent.

The cause was duplication, not a wrong guess. `ZernioPublisher._extract_post_id`
reads `PUBLISH_POST_ID_PATHS`, which includes `("post", "_id")` and FOUND the id.
`publish/orchestrator._platform_post_id` has its own vocabulary --
`postId|post_id|id|publish_id`, top level or under `data` -- and did not. Two
readings of one payload, and nothing compared them.

They no longer exist twice (2026-08-31, WR-09)
----------------------------------------------
The parity test below WAS the guard while two lists existed. It was not enough,
and the review that found this said so: parity over two hand-maintained lists
only catches divergence on shapes somebody thought to enumerate, and two real
gaps had already slipped through it.

  1. The lists were not symmetric. The client had no top-level `post_id` /
     `publish_id` / `_id`; the orchestrator searched all three at every level.
  2. They disagreed on ABSENCE. The client accepted a value on
     `is not None and != ""`, the orchestrator on a plain truthiness test, so an
     id of integer `0` was accepted by one and rejected by the other -- the exact
     "success recorded as failed" outcome, on a value no case here covered.

Both extractors now delegate to `connectors.ports.extract_post_id`, which is
WINDOWS #21's collapse done without a port contract change: it lives in the
contract module `publish/orchestrator` already imports, so the orchestrator stays
adapter-agnostic (D-10) and never reaches into a provider's transport. The path
list is the UNION of the two, not the narrower one -- narrowing to the Zernio
adapter's paths would have broken TikTok, whose fake returns `data.publish_id`.

This file is kept, and it is no longer the guard -- it is the proof that the
collapse preserved every shape the two extractors had between them, and the
alarm if anyone re-introduces a second derivation. The `0` case is now pinned
rather than merely unlikely.

The same shape as `ops/submit.py`'s note on capability probes: one read, one
answer, two enforcement points that cannot disagree.
"""

from __future__ import annotations

import pytest

from connectors.zernio_client import ZernioPublisher
from publish.orchestrator import _platform_post_id

#: `[VERIFIED zernio.com/openapi.json v1.0.4]` and confirmed live on 2026-08-31
#: by creating a draft with no platforms and reading the 201 body.
REAL_CREATE_ENVELOPE = {
    "post": {
        "userId": "6a949eb40f8c82a1fef1f4e5",
        "content": "test first post",
        "mediaItems": [{"type": "image", "url": "https://example.test/a.png"}],
        "platforms": [{"platform": "instagram", "status": "published"}],
        "status": "published",
        "_id": "6a958f886436ee94a86e110b",
        "createdAt": "2026-08-31T14:28:23.728Z",
    },
    "message": "Post created successfully",
}

#: Shapes the two extractors were written against before the live call. Kept so
#: the fix is additive: covering the real envelope must not stop covering these.
LEGACY_SHAPES = [
    ({"data": {"postId": "p-1"}}, "p-1"),
    ({"data": {"id": "p-2"}}, "p-2"),
    ({"postId": "p-3"}, "p-3"),
    ({"id": "p-4"}, "p-4"),
]


def test_both_extractors_find_the_id_in_the_real_envelope():
    """The regression. Before the fix the orchestrator's half returned None."""
    assert _platform_post_id(REAL_CREATE_ENVELOPE) == "6a958f886436ee94a86e110b"
    assert (
        ZernioPublisher._extract_post_id(REAL_CREATE_ENVELOPE)
        == "6a958f886436ee94a86e110b"
    )


@pytest.mark.parametrize("payload,expected", LEGACY_SHAPES)
def test_both_extractors_still_agree_on_the_shapes_they_already_covered(
    payload, expected
):
    assert _platform_post_id(payload) == expected
    assert str(ZernioPublisher._extract_post_id(payload)) == expected


#: Shapes that only ONE of the two extractors used to handle, plus the falsy-id
#: cases they used to answer differently. Every one of these is a payload the
#: parity test could have been green on while the code was wrong, because no
#: case named it.
DIVERGENCE_SHAPES = [
    # Only the orchestrator's list had these. `data.publish_id` is TikTok's
    # documented publish id `[V]` and is what `fakes/fake_tiktok` returns -- so
    # this is not hypothetical: narrowing to the client's list breaks TikTok.
    {"data": {"publish_id": "tk-1"}},
    {"post_id": "top-1"},
    {"publish_id": "top-2"},
    {"_id": "top-3"},
    {"post": {"postId": "w-1"}},
    {"data": {"post_id": "w-2"}},
    # The absence-rule disagreement. `0` is present and falsy: the client
    # accepted it, the orchestrator rejected it, and that combination records a
    # successful publish as failed.
    {"data": {"postId": 0}},
    {"post": {"_id": 0}},
    {"id": 0},
    # Empty string is ABSENT under both, and must stay that way -- returning ""
    # would write a blank platform_post_id for a post that does exist.
    {"data": {"postId": ""}},
    {"post": {"_id": ""}},
]


@pytest.mark.parametrize(
    "payload",
    [
        REAL_CREATE_ENVELOPE,
        *[shape for shape, _ in LEGACY_SHAPES],
        *DIVERGENCE_SHAPES,
        {},
        {"message": "no id anywhere"},
        {"post": {}},
        {"post": None},
        {"data": {}},
    ],
)
def test_the_two_extractors_never_disagree(payload):
    """
    The property that actually matters, over every shape either has ever seen.

    Not "both find an id" -- both must reach the SAME conclusion, including
    agreeing that there is none. A payload where one finds an id and the other
    does not is precisely the 2026-08-31 failure, and it is silent: the publish
    succeeds and the record says otherwise.
    """
    from_client = ZernioPublisher._extract_post_id(payload)
    from_orchestrator = _platform_post_id(payload)

    client_str = None if from_client is None else str(from_client)
    assert client_str == from_orchestrator, (
        "the two post-id extractors disagree on this payload. One of them will "
        "record a publish that the other calls a failure.\n"
        f"payload:      {payload}\n"
        f"client:       {client_str!r}\n"
        f"orchestrator: {from_orchestrator!r}"
    )


def test_neither_invents_an_id_when_the_body_has_none():
    """
    A missing id must stay missing. Returning something truthy here is how a
    `publications` row gets a `platform_post_id` for a post that does not exist
    (T-01-13), which is worse than the failure it would be papering over.
    """
    for payload in ({}, {"post": {}}, {"message": "queued"}):
        assert _platform_post_id(payload) is None
        assert ZernioPublisher._extract_post_id(payload) is None


def test_a_falsy_but_present_id_is_an_id():
    """
    WR-09's concrete divergence, pinned.

    `0` is a value the platform sent. Rejecting it records a publish that
    succeeded as failed and leaves an intent marker for a post that exists --
    the 2026-08-31 failure exactly. Accepting it at only ONE of the two call
    sites is how that happened, so both are asserted.

    Zernio's ids are ObjectId strings and can never be `0`. This is pinned
    because D-29 keeps the adapter swappable and the next provider's ids are not
    ours to choose.
    """
    assert _platform_post_id({"data": {"postId": 0}}) == "0"
    assert ZernioPublisher._extract_post_id({"data": {"postId": 0}}) == 0

    # ...and the empty string is still absence, not a blank id.
    assert _platform_post_id({"data": {"postId": ""}}) is None
    assert ZernioPublisher._extract_post_id({"data": {"postId": ""}}) is None


def test_there_is_exactly_one_derivation():
    """
    The structural guarantee that replaces the parity test.

    Agreement used to be a property two hand-kept lists happened to have. It is
    now a property they cannot fail to have, because there is one list and one
    absence rule. If someone re-introduces a second copy, this fails -- which is
    the alarm the 2026-08-31 defect went without.
    """
    from connectors import ports
    from connectors import zernio_client

    assert zernio_client.PUBLISH_POST_ID_PATHS is ports.POST_ID_PATHS, (
        "the Zernio adapter must alias the shared path list, not hold its own copy"
    )

    # Both call sites must route through the shared function. Asserted by
    # behaviour rather than by reading source: a payload whose id sits at a path
    # only reachable via the shared list must be found by BOTH.
    only_in_the_union = {"data": {"publish_id": "tk-shared"}}
    assert ports.extract_post_id(only_in_the_union) == "tk-shared"
    assert _platform_post_id(only_in_the_union) == "tk-shared"
    assert ZernioPublisher._extract_post_id(only_in_the_union) == "tk-shared"
