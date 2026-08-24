# Project Research Summary

**This project's research is `MEDIA_SYSTEM_BRIEF.md` in the repo root — ~92KB, Parts A–C.**

No `gsd-project-researcher` fan-out was run at initialization, deliberately. The brief already
contains the domain research this stage would produce, with 40+ primary sources and per-claim
evidence tagging. Fresh generic web research on "autonomous social media systems" would return the
growth-advice corpus that Brief §A3 exists specifically to counteract, and merging it into
REQUIREMENTS.md is the exact failure mode the operator flagged: an unconfirmed `[M]` claim laundered
into a stated fact.

Agents whose `required_reading` names this file should read `MEDIA_SYSTEM_BRIEF.md` instead, or in
addition, for the section relevant to their phase.

## Where to look

| You need | Read |
|---|---|
| Platform API reality — what IG / FB / TikTok actually allow, quotas, auth paths, App Review | Brief §A1 |
| AI-disclosure policy and why non-disclosure is the only penalized behavior | Brief §A1 |
| Research sources that work, scraping tool benchmark, selector churn, identity isolation, legal posture | Brief §A2 |
| What actually drives performance — evidence separated from folklore, per platform | Brief §A3 |
| Generation stack — Higgsfield verification, image model comparison, audio rights trap, QA gates | Brief §A4 |
| **The learning loop and its statistical constraints — read twice** | Brief §A5 |
| Agent roster and the test applied to each role | Brief §B1 |
| Pipeline stages and the optimization cadence pyramid | Brief §B2 |
| Governance layers — what agents may and may not change | Brief §B3 |
| Runtime architecture and Agent SDK specifics | Brief §B4 |
| Data model | Brief §B5 |
| Repository structure | Brief §B6 |
| Critical path, ranked risks, cost model, phased build | Brief §B7 |
| Asset onboarding schema | Brief §B8 |
| Full source list (platform primary, large-sample studies, generation stack, scraping, agents/optimization, policy) | Brief §Sources |

**Part D of the brief is superseded** by `GSD_KICKOFF.md`. Ignore it.

## Key Findings

**Stack:** Python, Claude Agent SDK, SQLite WAL single-writer, APScheduler over an explicit state
machine in `pipeline_runs`/`pipeline_stages`, FastAPI + HTMX + Jinja2, Telegram bot, Tailscale,
NSSM, `keyring`, `higgsfield-client`, Seedream 4.5 + Nano Banana Pro, nodriver in a separate worker
process, Pillow/Satori + ffmpeg + local Whisper, Pydantic everywhere. Durability lives in the
database, not the scheduler. Full rationale and the list of deliberately rejected alternatives:
Brief §B4.

**Table stakes:** idempotent publishing, AI disclosure at upload, token lifecycle that survives
TikTok's daily rotation, continuous metrics persistence (Instagram Insights are retained only 90
days), pre-publish quality gates, crash-resume.

**Watch out for:**

1. **TikTok audit** — the only multi-week external dependency (3–6 weeks), gates all public posting,
   needs a public website with linked Privacy Policy and ToS first, real rejection risk on the "not
   for private or personal use" criterion. Start it now, in parallel.
2. **Token lifecycle breaking silently** — TikTok's access token expires daily with a single-use
   rotating refresh token. Highest-probability silent outage in the system.
3. **The loop producing confident nonsense** — LLMs produce "trendslop" when asked for strategy:
   polished, authoritative, interchangeable. Defense is structural: falsifiable hypotheses enforced
   by schema, minimum evidence thresholds, an independent scorer, symmetric promotion/demotion.
4. **Template convergence** — both a quality and a **compliance** issue. It is the specific pattern
   Instagram's originality push and YouTube's monetization policy target.
5. **Per-post significance testing** — do not build it. At this cadence and this variance it either
   never triggers or gets its threshold lowered until it fires on noise.
6. **Per-agent credit assignment** — do not regress post KPIs onto individual agents. The affordable
   method showed negative R² against ground truth in exactly this topology.

## Implications for Roadmap

The seven-phase structure in `ROADMAP.md` comes verbatim from `GSD_KICKOFF.md` §4, which follows
Brief §B7's phased build. The two ordering constraints that are not negotiable:

- **The publish path is proven before anything upstream of it.** A system that generates content it
  cannot publish is worth nothing, and every later phase is easier to debug once posting is proven.
- **The learning loop is last.** It needs accumulated real data to be anything other than untested
  code.

Three spikes gate three phases (SPIKE-002 → Phase 2, SPIKE-001 → Phase 3, SPIKE-003 → Phase 4)
because each is a place where a wrong assumption costs weeks.

## Sources

See `MEDIA_SYSTEM_BRIEF.md` §Sources — platform primary docs, large-sample studies (Metricool 2026,
Buffer 2.1M posts, Socialinsider 25M posts and 6M videos, Nowadays Media 15,000+ accounts),
generation-stack vendor docs, scraping benchmarks and case law, and the agent/optimization
literature (GEPA, Reflexion, TACL 2025 self-correction survey, Clickbait vs. Quality WWW 2024,
removal-based attribution, HiPlan).
