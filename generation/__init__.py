"""
The generation pipeline: brief -> model -> composite -> QA gates -> C2PA -> upload.

D-50 makes this package the SOLE source of publishable media for every pillar,
so nothing here is a tracer scaffold to be thrown away. Plan 03-01 wired one
image path end to end on live infrastructure; every later plan in the phase
widens that path rather than replacing it.

Module order is the pipeline order, and the order is load-bearing twice:

  briefs        REQ-025's choke point. The ONLY constructor of a model prompt.
  higgsfield_cli  GenerationPort over the vendored hf.exe, credential-watched.
  compositing   Pillow lays text/logo/CTA on the generated background.
  qa_gates      Five verdicts, cheapest-first, into content_variants.qa_json.
  c2pa_embed    REQ-002's manifest, on the FINAL bytes. Nothing writes after it.
  pipeline      generate_variant(): the driver that holds that order in place.

`c2pa_embed` running last is not stylistic. 03-TOOLING-PROBE.md §4 measured a
Pillow re-encode after signing leaving `ManifestNotFound: no JUMBF data found` --
the manifest does not degrade, it disappears. `tests/test_c2pa_embed.py` pins
that both ways round so a future reordering fails a test instead of shipping
unprovenanced bytes.
"""
