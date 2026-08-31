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

Why both still exist
--------------------
Collapsing them is the right fix and is recorded as WINDOWS #21, but it is a port
contract change: `PublisherPort.publish` returns the provider's payload, and the
orchestrator must stay adapter-agnostic (D-10) rather than importing a Zernio
module. Until that is planned properly, this file is the guard -- divergence
becomes a red test instead of a post recorded as failed.

The same shape as `ops/submit.py`'s note on capability probes: one read, one
answer, two enforcement points that cannot disagree. Here they COULD disagree,
so the agreement is asserted.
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


@pytest.mark.parametrize(
    "payload",
    [
        REAL_CREATE_ENVELOPE,
        *[shape for shape, _ in LEGACY_SHAPES],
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
