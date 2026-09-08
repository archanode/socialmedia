# SPIKE-004 — Zernio analytics: a wider surface than we integrate, and one urgent question

**Opened 2026-09-08**, from an operator-forwarded Zernio product email announcing analytics for all
connected accounts "even for posts that were published natively, not through Zernio".

**Status:** OPEN. Nothing built on this yet, deliberately — the marketing claim was checked against
the live spec, but the live *API* has not been called.

---

## Why this is not simply good news

We already integrate Zernio analytics. `connectors/zernio_client.py` calls
`GET /v1/analytics` with a **`postId`** query parameter, recorded
`[VERIFIED zernio.com/openapi.json v1.0.4, fetched 2026-08-31]`, and listed in `COVERAGE.md`'s
Zernio table under D-33. So the email announces a capability we partly consume already.

**But the spec fetched 2026-09-08 does not report `postId` as an accepted analytics parameter.**

That is the whole reason this spike exists. If `postId` is gone, Phase 2's metrics collection is
calling a request shape the API no longer serves — and metrics are the input the entire learning
loop scores. A silently-empty metrics path would not announce itself: `collect_metrics` would simply
find nothing, which is indistinguishable from "no posts matured yet" on a system that has published
exactly one post.

**This is NOT yet a claimed defect.** The reading came from a summarising model that referred to
"the spec excerpt", so truncation is a real possibility, and the new per-platform post endpoint may
simply be where per-post analytics moved. **Verify before acting. Do not open a defect, and do not
"fix" the connector, on the strength of a summary.**

---

## What the 2026-09-08 spec fetch reported

`[V]` — read from `zernio.com/openapi.json`, OpenAPI format 3.1.0. The API's own `info.version` was
NOT captured and should be, to compare against the v1.0.4 our connector was verified against.

| Path | Method | Note |
|---|---|---|
| `/v1/analytics/{platform}/account` | GET | account-level, per platform |
| `/v1/analytics/{platform}/post` | GET | **per-post**, per platform |
| `/v1/analytics` | GET | aggregate |
| `/v1/analytics/delta` | GET | change over time |
| `/v1/analytics/googlebusiness/performance` | GET | not relevant to us |

Parameters reported: `accountId` (string), `since` / `until` (date), `granularity`, `breakdown`,
`metrics`, `range`. **`postId` reported ABSENT.**

Response envelope carries `success`, `accountId`, `platform`, `dateRange`, `metricType`,
`breakdown`, `metrics` (keyed by metric name, each with `total` / `values` / `breakdowns` / `unit`),
and **`unavailableMetrics`** — a list of metrics it could not serve. That last field is worth
building on: it distinguishes "zero" from "unknown", which is exactly the distinction REQ-006 and
this project's evidence discipline care about, and which most analytics APIs blur.

**Platform enum includes `facebook`** — verbatim, alongside `instagram`, `youtube`, `linkedin`,
`tiktok`. The email's platform list omitted Facebook; the spec does not. **The email was
incomplete marketing copy, not a capability boundary.** This matters more here than for most
projects: Facebook holds 35,000 followers against Instagram's 1,885 and is the primary channel.

**Retention window: ABSENT from the spec.** `since`/`until` exist; no maximum lookback is documented.
This is the second question that decides the spike's value — see below.

---

## The questions this spike must answer, in priority order

1. **Is `postId` still accepted, or has per-post analytics moved to `/v1/analytics/{platform}/post`?**
   Decides whether existing production code is calling a dead shape. Highest priority by a wide
   margin. Answer by calling the live API with the existing key, not by reading docs.
2. **What is the actual retention window?** `metrics/collector.py` is built around
   `RETENTION_DAYS = 90`, which is Instagram's own Insights retention `[V]` and the reason REQ-016
   exists. If Zernio retains longer, that constraint softens for anything routed through the bridge.
   If it retains the same or less, nothing changes and REQ-016 stands exactly as written.
3. **Is Facebook per-post data actually returned, or only listed?** A platform appearing in an enum
   is not the same as a platform returning data. Facebook is the primary channel; verify on a real
   post rather than on the enum.
4. **What metric NAMES come back per platform?** CLAUDE.md flags exact platform metric names as
   needing live verification. `metrics/collector.py` records platform metric names verbatim, "never
   renamed, never rounded, never unit-converted" — whatever this returns must be stored the same way.
5. **Does account-level data include follower growth over time?** We do not collect this today, and
   it is a genuine addition rather than a substitution.

---

## What this does NOT change

**D-54 stands. Learning still starts cold.** The "posts published natively" capability is precisely
the historical-baseline path the operator considered on 2026-09-08 and declined after reflection,
preferring the creative team's own generated output as the sole basis for learning. This spike makes
that path cheaper than it was — the Meta Graph connector D-54 priced in may not be needed — but
cheaper is not the reason it was declined. **Do not treat this as reopening D-54.** If the operator
wants to revisit it, that is their call to make explicitly.

**The transport/source distinction stands.** `metrics/collector.py:1274` deliberately attributes
metrics to the PLATFORM, not to `zernio.*` — "the bridge is the transport, not the source". Analytics
arriving through Zernio does not make Zernio the source, and the provenance recorded must stay the
platform's.

---

## Cost and dependency posture

Analytics is stated as "included on every account at no extra cost", so this adds **no new paid
service** and needs no CLAUDE.md "ask before adding a paid service" decision. It widens use of a
dependency already decided in D-29.

It does deepen our coupling to the bridge, which D-29 always intended to be replaceable once
REQ-032's audit clears. Anything built here should sit behind the existing connector port so that
swapping to direct platform APIs stays a transport change — the same discipline deviation 4 requires
of every external system.
