---
name: creative-intel
description: Performance-informed creative for this media system. Use when asked "what's working", which hooks/formats/templates perform, before writing or briefing organic creative by hand, or when the user types /creative-intel refresh or /creative-intel report. Renders the learning loop's beliefs as a short playbook; never invents metrics.
---

# creative-intel

Reads what this system's learning loop has concluded from real, matured posts
and renders it as a short playbook. It is a VIEW of the learning loop
(`learning/`), not a second scorer: maturation (REQ-004), the evidence rule
(REQ-005), posteriors with credible intervals (REQ-006) and the exploration
floor (REQ-012) all live there. The loop runs Sundays 11:15 in the service.

## Commands

- `/creative-intel refresh [asset]` -- default asset `ginrummysuper`:
  `.venv\Scripts\python.exe -m learning.creative_intel refresh --asset <asset>`
  Show the user the rendered playbook (also written to
  `C:\ProgramData\media-system\creative_intel\<asset>\playbook.md`).
- `/creative-intel report [asset]`:
  `.venv\Scripts\python.exe -m learning.creative_intel report --asset <asset>`
  Shows what changed since the previous refresh.

## Rules

1. Never invent a metric. If a section says there is no data, say that.
2. Every claim keeps its label, posterior, credible interval and n. A
   HYPOTHESIS UNDER TEST is never described as "what works".
3. "Proven" means status `validated` (posterior >= the invariants'
   `playbook_rule_threshold`). Nothing else is proven.
4. Template families are descriptive (shrunk means with n), never verdicts.
5. Organic only. There is no paid/UA data pipeline yet; the Meta ads token in
   the secret store (`meta_ads_read_token`) is reserved for that phase and is
   read-only by policy: never call any endpoint that writes.
6. When data is thin, fall back to the craft notes
   (`config/assets/guides/_shared/craft.md`) and the operator playbooks, and
   label that advice "general practice, unvalidated here".
