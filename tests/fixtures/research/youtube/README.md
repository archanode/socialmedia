# YouTube Data API v3 fixtures — DOC-GROUNDED, not live-captured

**Provenance class: DOC-GROUNDED `[V]`-against-documentation, `[M]`-against-the-live-surface.**

Every file in this directory was copied from Google's own published response
bodies for YouTube Data API v3, on **2026-09-04**. None of them has yet been
confirmed against a live round-trip, because **no API key exists on this machine
yet** — the key is operator-gated (see `ops/store_secret.py`, entry
`youtube_api_key`).

This is D-10's definition of contract-grounded applied honestly: "request/response
shapes copied from real API docs". It is a weaker grounding than
`tests/fixtures/research/creative_center/`, whose envelopes are verbatim bytes off
the live wire, and the difference is stated here rather than smoothed over. A
doc-grounded fake proves the client parses the shape Google documents. It does
**not** prove Google still sends that shape.

## Sources

| File | Reference |
|---|---|
| `channels_list_forhandle.json` | `channels.list` — https://developers.google.com/youtube/v3/docs/channels/list (`snippet`, `contentDetails`, `statistics` parts) |
| `channels_list_unresolvable_handle.json` | `channels.list` with a handle that resolves to nothing: HTTP **200**, `items: []`, `pageInfo.totalResults: 0` |
| `playlist_items_list.json` | `playlistItems.list` — https://developers.google.com/youtube/v3/docs/playlistItems/list (`contentDetails` part) |
| `playlist_items_empty.json` | `playlistItems.list` against a channel that has never uploaded |
| `videos_list.json` | `videos.list` — https://developers.google.com/youtube/v3/docs/videos/list (`snippet`, `statistics` parts) |
| `error_quota_exceeded.json` | https://developers.google.com/youtube/v3/docs/errors — `youtube.quota` / `quotaExceeded`, HTTP 403 |
| `error_backend_error.json` | Google API standard error envelope, HTTP 500 `backendError` |

Video ids, channel ids, titles and counts are illustrative. The **shapes** are
what these files exist to pin, and two of those shapes are load-bearing:

1. **`statistics.viewCount` is a STRING, not a number.** Every count in the
   `statistics` part is a JSON string (`"90000"`, not `90000`). A row written
   straight through would put a string into `captured_json.views`, and
   `research/scoring.py::read_views` rejects a non-numeric value — so every
   YouTube post would silently drop out of its own median with reason
   `not_a_number`, and the partition would refuse for lack of history rather
   than for a reason anyone could see. `research/youtube.py` coerces at the
   boundary, and `tests/test_youtube.py` asserts the coercion against these
   files.

2. **An unresolvable handle is an HTTP 200 with an empty list, not a 404.**
   04-01 learned the general form of this the hard way on Creative Center (a 200
   carrying `{"code": 40101}`). Here the same trap has a different face: nothing
   raises, `items` is simply empty, and a client that assumed `items[0]` would
   `IndexError` at 3am while a client that assumed success would ingest an empty
   channel forever.

## What the live test does to this directory

`tests/test_youtube.py::test_live_youtube_channels_round_trip` is marked `slow`
and **skips** while no key is stored. When one is stored, it performs a real
`channels.list` round-trip and rewrites `channels_list_forhandle.json` with the
verbatim bytes that arrived — upgrading this directory from doc-grounded to
captured, one file at a time, with no code change.

**Any re-capture must be scrubbed of credentials before it is committed.** That
is not left to discipline:
`tests/test_youtube.py::test_no_committed_fixture_carries_an_api_key` scans this
directory — the real one on disk, not a copy — for an API-key query parameter and
for the leak-scan sentinel, and fails in CI rather than letting an unscrubbed
capture reach git history unnoticed.

The credential is not in the URL at all, by construction:
`research/youtube.py` injects it as an `X-goog-api-key` **request header** rather
than as a query parameter, so a captured request line has nothing to scrub. The
scan exists because "by construction" is a claim about today's code.
