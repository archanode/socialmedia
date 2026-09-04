# TikTok Creative Center response envelopes — observed, not composed

Every `.json` file in this directory is a **verbatim HTTP response body**,
captured on **2026-09-04** from the **anonymous** Creative Center surface while
executing plan 04-01. No login, no cookies, no browser, no proxy, no signed
headers — a plain `httpx` request from this machine's own IP. Nothing here was
written from documentation, from a schema, or from memory.

`manifest.json` records, per capture: the exact URL, method, request body, HTTP
status, content-type, byte count, and which rate-limit headers were present
(none were, on any call).

That matters because plan 04-01 builds `connectors/fakes/fake_creative_center.py`
against these files and carries a structural test that fails on any key absent
from them. WINDOWS #4 is the ledger entry for the last time this project shipped
a fake whose shape was invented — it cost a live incident.

## The endpoint moved, and the old one fails in the worst possible way

`04-01-PLAN.md`, `04-RESEARCH.md` and every public write-up name the
`creative_radar_api` family. **For an anonymous caller that family is retired:**

```
GET https://ads.tiktok.com/creative_radar_api/v1/popular_trend/hashtag/list?...
    -> HTTP 200
    {"code":40101,"msg":"no permission","request_id":"..."}
```

Captured as `retired_creative_radar_api_no_permission.json`. Note the failure
mode, which is why it is a fixture rather than a footnote: **HTTP 200 with the
refusal in the body.** A client that branched on `response.status_code` would
have called that a success and ingested nothing, silently, forever.

The live surface is a Modern.js BFF route, found by walking the trends page's own
route manifest into `static/js/async/2424.7fa18601.js`, which contains the
request builder verbatim (`m.genBaseURL("/CreativeOne/KnowledgeAPI/GetHashtagList")`,
`method:"POST"`):

```
POST https://ads.tiktok.com/CreativeOne/KnowledgeAPI/GetHashtagList
{"timeRange": 7|30|90, "countryCode": "US", "industryID": ..., "page": 1, "limit": N}
```

`timeRange` is an enum of exactly 7 / 30 / 90 — from the bundle's own
`SevenDays=7, ThirtyDays=30, NinetyDays=90`.

## The files

| File | Request | What it proves |
|---|---|---|
| `hashtag_list_30d_us.json` | `timeRange 30, US, limit 20` | The happy path, and **`limit` is clamped**: 20 asked, 3 returned, `pagination.limit` rewritten to 3 |
| `hashtag_list_30d_us_limit2.json` | `timeRange 30, US, limit 2` | 2 asked, **2 returned**, `hasMore: true`, `totalCount: 3` — so the clamp above is a real ceiling of 3, not "only 3 hashtags happened to be trending" |
| `hashtag_list_90d_us.json` | `timeRange 90, US, limit 20` | **A curve SHORTER than the requested window** — `quietonthecreek` has 62 daily points for a 90-day request. This is the live evidence behind `VelocityUnmeasurable("baseline_window_incomplete")` |
| `hashtag_list_empty_unknown_country.json` | `countryCode ZZ` | **200, `items: []`, `BaseResp.StatusCode: 0`** — a successful, well-formed, completely empty answer. The `fake_research` stall hazard, from the live surface |
| `hashtag_list_missing_items_empty_request.json` | `{}` | 200 with **no `items` key at all** — the shape-change signal, distinct from an empty list |
| `retired_creative_radar_api_no_permission.json` | old GET endpoint | The retirement, above |

## The shape facts that would otherwise have been guessed wrong

1. **`popularityCurve` is a normalised INDEX, not a count.** Values are floats,
   the window maximum is exactly `100`, and there is no unit. `publishCnt` next
   to it *is* a count. Storing a curve value in `trend_signals.uses_48h` would
   put an index in a column named for a count — `research/creative_center.py`
   refuses to, and explains the algebra that makes the *ratio* still valid.

2. **There is no honest 48-hour count on this surface.** `publishCnt` is a
   TRAILING-WINDOW total, so differencing two daily snapshots of it yields
   (posts added in the last two days) minus (posts that fell off the back of the
   window) — two terms that are not separable from outside. `uses_48h` is
   therefore always NULL for rows this module writes, deliberately.

3. **`pagination.totalCount` is not a population count.** With `limit 20` it
   reported `3`; with `limit 2` it reported `3` and `hasMore: true`. It tracks
   the clamped result set, so nothing may treat it as "how many exist".

4. **`rankIndex` does not start at 1 for every window.** A `timeRange 7` probe
   during discovery returned ranks 2, 3, 4 with no rank 1. Recorded verbatim;
   nothing derives meaning from rank density.

5. **Curve timestamps are STRINGS holding epoch seconds**, while `publishCnt`,
   `vv` and `rankIndex` are JSON numbers. The Pydantic model coerces the first;
   a hand-rolled `int(...)`-free parser would have compared strings.

## Rate limits — a deliberate negative result

**No rate-limit header of any kind was present on any response**: no
`Retry-After`, no `X-RateLimit-*`. `manifest.json` records that per capture.

TikTok publishes no rate limit for this surface and none was observed — **because
this capture deliberately did not go looking for one.** Six requests, spaced two
seconds apart, is not a probe. 04-RESEARCH Assumption A7 says the limit is
unknown; that is still true after this capture, and inventing a requests-per-hour
number from six spaced calls would be exactly the `[M]`-laundered-into-fact
failure CLAUDE.md warns about. `research/creative_center.py` therefore honours
`Retry-After` reactively (both RFC 9110 forms) and controls load proactively with
a once-daily cadence, since there is no quota header to be proactive with.

## Re-capturing

`tests/test_creative_center.py::test_live_creative_center_end_to_end`
(`-m slow`) re-captures every file here from the live surface and then drives the
full snapshot → digest → page path against it. Run it when the surface is
suspected of having changed; the diff is the evidence.
