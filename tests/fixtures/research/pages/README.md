# Page fixtures for selector extraction and self-heal (04-04)

## Provenance — read this before treating any of these as evidence

**Every file in this directory is `[M]`: CONSTRUCTED to the documented shape, not captured
live.** They are built from the page structures that SPIKE-003's cited vendor documentation
describes for the logged-out surfaces:

- TikTok profile metadata rides in a `<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"
  type="application/json">` container under a `__DEFAULT_SCOPE__` key.
- Instagram posts are reachable logged-out through the GraphQL `doc_id` surface, whose payload
  is rooted at `data.xdt_shortcode_media`.

Both of those statements are `[M]` — vendor-blog and community sourced, no primary confirmation.
The *field names inside* the containers (`itemList`, `stats.playCount`, `desc`, `createTime`,
`video_view_count`, `taken_at_timestamp`, `edge_media_to_caption`) are the commonly reported ones
and are **also `[M]`**. Nothing here was measured against a live page, because live scraping is
gated on a residential proxy nobody has purchased (04-03, REQ-013 clause 1).

**What that means for anyone reading a green test:** these fixtures prove the *extraction and
heal machinery* is correct — that empty and malformed are distinguishable, that a heal validates
before it persists, that a refusal never reaches the database. They prove **nothing** about
whether the selectors seeded in `research/selectors.py` match the real 2026 TikTok or Instagram
DOM. The first live capture through the proxy is what settles that, and the self-heal path exists
precisely because the answer changes every 2–4 weeks anyway `[V]`.

## The fixture-upgrade path

Same path 03-01 used for the Higgsfield CLI envelopes and 04-01 used for the Creative Center
bodies: when the proxy exists, capture a real page, save it here **verbatim**, record the capture
date and URL in this README, and delete the constructed file it replaces. The tests do not change
— they already drive `research/selectors.py`'s production `extract()` over whatever bytes are in
these files. A constructed fixture and a captured one are the same input to the same code; only
the confidence tag moves, from `[M]` to `[V]`.

Do not "upgrade" a fixture by editing it to match a live page you looked at once. Capture it.

## The files

| File | What it is for |
|---|---|
| `tiktok_profile_ok.html` | The happy path. Three well-formed posts in the rehydration container, plus a `ld+json` `BreadcrumbList` block that real profile pages carry — that second block is what the deliberately-wrong-selector test aims at |
| `tiktok_profile_selector_drift.html` | The container's `id` has rotated to `__UNIVERSAL_DATA_V2__`. The seeded selector matches **zero** nodes → `empty` → heal. The working replacement is present on the page, so a heal can produce a genuinely working selector and be proven to have done so |
| `tiktok_profile_malformed.html` | The container is present and non-empty, and the values are wrong: `playCount` arrives as the display string `"1.2M"` and one `desc` is empty. Records are produced and **fail `CompetitorPostExtract`** → `malformed(schema_violation)`. This is criterion 2's literal case |
| `tiktok_profile_inband_refusal.html` | The container holds `{"code":40101,"msg":"no permission"}` — the HTTP-200-carrying-a-refusal shape 04-01 **measured** on TikTok's retired Creative Radar endpoint. Non-empty, parses cleanly, and must never be ingested → `malformed(in_band_refusal)` |
| `tiktok_profile_small_account.html` | Structurally identical to `tiktok_profile_ok.html`, with view counts an ORDER OF MAGNITUDE smaller (900 / 1,000 / 7,500). Added by 04-06 so the end-to-end pipeline test has a competitor whose TikTok scale and YouTube scale (the doc-grounded `videos_list.json`: 12k / 30k / 90k) are ~30x apart. That gap is the whole point: with a per-platform median the 7,500-view TikTok post scores **7.5x** and is a real breakout, while a POOLED median scores it **0.77x** and drops it from the digest entirely. Migration 006's grain is what stands between those two numbers, and a single-scale fixture cannot tell them apart |
| `instagram_post_ok.html` | One post through the `xdt_shortcode_media` shape, with `video_view_count` as a **display string** — which is why the Instagram template carries a count normalizer and TikTok's does not |
| `instagram_post_malformed.html` | Same container, `video_view_count` is `"—"` (an em dash, what the surface shows when a count is hidden). The normalizer refuses to invent a number and passes it through unchanged, so the schema rejects it → `malformed(schema_violation)` |

## One thing deliberately absent

There is **no fixture containing a live creator's real posts.** RESEARCH V12 / Brief §A2's GDPR
note: this system stores the post-level fields its schema names and accumulates no creator-level
dossier. A fixture of real scraped people would be exactly such a dossier, sitting in git forever.
The handles and captions here are invented.
