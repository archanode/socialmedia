# Google Trends fixtures — `[M]` DOC-DERIVED, and the weakest grounding in this tree

**Provenance class: `[M]`. Constructed from the documented response FRAMING of an
UNDOCUMENTED endpoint. Not captured, and not capturable here.**

These four files were written on 2026-09-04 from the request/response framing that
`pytrends` (archived April 2025) and the community write-ups around it describe
for `trends.google.com/trends/api/`. Nothing in this directory came off the wire,
and — unlike `../youtube/`, which at least mirrors a body Google publishes — there
is no vendor document to check them against. Google has never published this
endpoint.

They could not be captured even if someone wanted to. `research/trends.py`
refuses to make a request without a residential research proxy
(`ops/store_secret.py`, entry `research_proxy_url`), which has not been
purchased. That refusal is the point and is not a temporary inconvenience: a
Trends block landing on this machine's home IP would land on **the same address
the publishing identity posts from**, which is REQ-013's clustering hazard
arriving through a side door nobody was watching.

## What each file models

| File | Framing |
|---|---|
| `explore_widgets.txt` | Step 1, `/trends/api/explore`. XSSI guard `)]}'` then a JSON object whose `widgets` array contains the `TIMESERIES` entry carrying `token` and `request` |
| `widgetdata_multiline.txt` | Step 2, `/trends/api/widgetdata/multiline`. XSSI guard `)]}',` (note the comma — the two endpoints differ) then `default.timelineData`, 30 daily points |
| `explore_no_timeseries_widget.txt` | Step 1 answering with widgets but **no** `TIMESERIES` among them — a framing change that must refuse rather than half-parse |
| `unrecognised_framing.txt` | An HTML interstitial where JSON was expected: what a throttle or a block actually returns |

The `token` in `explore_widgets.txt` is a made-up string. It is **not** a
credential in any case — the explore step mints it per request — but it is
invented rather than borrowed so nothing here can be mistaken for a captured
session value.

## The number these values are, and are not

`timelineData[].value[0]` is Google Trends' **normalised interest index**: the
series maximum is 100 and the values carry no unit. It is not a search count and
it is not comparable across keywords or across time ranges.

That constrains what may be written down, exactly as 04-01's `publishCnt` versus
`popularityCurve` distinction constrained Creative Center:

* `trend_signals.uses_48h` and `uses_30d` are written **NULL** for every row this
  module produces. There is no count on this surface at all, so neither column
  has an honest value, and a normalised index dropped into a column named for a
  count would be indistinguishable on sight from a real one.
* `velocity_ratio` **is** computable from the series, and legitimately, for
  `research/velocity.py`'s reason: the ratio is scale-invariant, so the
  normalisation constant cancels. The levels are meaningless; the ratio is not.

The fixture series is deliberately shaped to stage `rising` (28 flat-ish days,
then a genuine lift) rather than sitting on a threshold boundary, so a test that
asserts the stage is asserting the parse and not the arithmetic's tie-breaking.

## This whole module is expendable, by design

`research/trends.py` has no consumers and
`tests/test_trends.py::test_nothing_imports_the_trends_module` proves it with an
AST scan across `research/`, `orchestrator/` and `worker_scraper/`. When this
endpoint changes shape — not if — the correct response is that
`TrendsUnavailable` is raised, the caller proceeds without corroboration, and
these fixtures are updated or the module is deleted. Criterion 5's trend velocity
is already delivered by Creative Center's `popularityCurve` (04-01); Trends
corroborates and never carries.
