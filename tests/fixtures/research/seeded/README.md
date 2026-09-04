# Seeded competitor fixture

`competitors.json` is a **hand-designed** competitor/post set shared by `tests/test_scoring.py`,
`tests/test_tagging.py` and `tests/test_digest.py`. It is not captured from a live source — unlike
`../creative_center/`, which is verbatim live envelopes and must never be edited by hand.

It is committed as reviewable data rather than built in a helper function for the same reason
03-05's clip scripts are: numbers that decide whether a test can fail belong in a diff.

## What each competitor exists to prove

| key     | platforms          | why it is shaped this way |
|---------|--------------------|---------------------------|
| `cross` | tiktok + youtube   | The grain proof. One competitor, two platforms, view scales an order of magnitude apart. Its TikTok median is **2,500** and its YouTube median is **250,000**; pooling the two gives **30,000**, which turns a genuine 3× TikTok breakout into a 0.25 "flop" and an utterly median YouTube post into an 8.33 "breakout". |
| `small` | tiktok             | The criterion-4 point. Median **400**, with one post at **4,800** — exactly **12×**. Also carries one post **200 days old** (views 999,999) that must not contaminate the trailing-90-day denominator. |
| `huge`  | tiktok             | The other half of the criterion-4 point. Median **1,000,000**, best post **1,100,000** — exactly **1.1×**. `small`'s 12× must outrank it. |

## Numbers chosen so a mutation is visible

* **Median ≠ mean everywhere.** `cross`/tiktok has median 2,500 and mean 7,400; `small` has median
  400 and mean 1,240. Swapping `statistics.median` for `mean` moves every hand-computed expectation.
* **Two unusable-view posts on `cross`/tiktok**, deliberately: one whose `captured_json` has no
  `views` key at all, and one where `views` came back as the **string** `"12000"`. If either were
  silently counted as zero, or the string coerced, the TikTok median moves off 2,500 and the
  hand-computed 3.0 fails. The skip path is therefore pinned by the arithmetic, not only by a log
  assertion.
* **Partition sizes straddle a floor.** `cross`/tiktok has 6 usable posts, everything else has 5.
  Run with `min_n=5` and all four partitions score; run with `min_n=6` and only `cross`/tiktok
  scores while its own YouTube sibling refuses — which is what makes "one platform can refuse while
  the other scores" a single-fixture test.

## Adding to it

Add posts; do not edit existing ones. Every number above is asserted literally in
`tests/test_scoring.py`, so a "harmless" tweak here surfaces as an unrelated-looking failure there.
