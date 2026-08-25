# API Coverage — Phase 1 (Foundations and ops skeleton)

> Full coverage by default. Opt-outs are explicit, reasoned decisions.

Phase 1 ships **fakes only** for every external system except two: the **Telegram Bot API**
(live, `notify/telegram.py` — the operator paging path) and **Supabase Postgres** (live, the
system of record). Those two are the surface this matrix decides. `connectors/` holds ports and
contract-grounded fakes and makes **no** live call, so it is not an integration and gets no rows —
see "Not integrated in this phase" below, which exists so Phase 2 cannot silently inherit an
opt-out it never made.

| capability | decision | reason |
|---|---|---|
| `telegram.sendMessage` | INTEGRATE | |
| `telegram.getUpdates` | INTEGRATE | |
| `telegram.answerCallbackQuery` | INTEGRATE | |
| `telegram.webhook` (`setWebhook`/`deleteWebhook`/`getWebhookInfo`) | OPT-OUT | a webhook needs an inbound public HTTPS endpoint; the orchestrator is desktop-resident behind Tailscale and has none. Long polling via `getUpdates` covers the same need with no ingress. |
| `telegram.media` (`sendPhoto`/`sendVideo`/`sendDocument`/`sendMediaGroup`) | OPT-OUT | not needed yet — a page is text. Revisit in Phase 7 if approval cards preview the creative rather than linking it. |
| `telegram.messageEditing` | OPT-OUT | not needed yet — covers `editMessageText`, `editMessageReplyMarkup`, `deleteMessage`. Phase 7 will want it to collapse an approval keyboard after a press, so it is tracked, not dismissed. |
| `telegram.getMe` | OPT-OUT | not needed — `--check` proves config by reading both secrets, which is the failure mode that actually occurs. A liveness ping would not have caught it. |
| `telegram.chatAdministration` (bans, invites, permissions, forum topics) | OPT-OUT | explicitly out of scope — the bot serves exactly one private operator chat, and REQ-003 forbids automated outbound engagement anywhere in this system. |
| `telegram.consumerFeatures` | OPT-OUT | explicitly out of scope — inline mode, stickers, games, payments, business accounts. None has a use in an operator-alerting bot. |
| `supabase.postgres` (SQL over the wire protocol, via psycopg) | INTEGRATE | |
| `supabase.restApi` | OPT-OUT | explicitly out of scope — PostgREST. Deviation 1 makes Supabase storage, not a runtime. A second access path with a second auth model buys nothing and must be kept consistent with the first. |
| `supabase.edgeFunctions` | OPT-OUT | explicitly out of scope — Deviation 1 names this directly: *"Do not move pipeline execution into Edge Functions."* |
| `supabase.pgCron` | OPT-OUT | explicitly out of scope — Deviation 1: *"do not use `pg_cron` as the scheduler."* APScheduler plus the `pipeline_runs` state machine owns scheduling. |
| `supabase.auth` (GoTrue) | OPT-OUT | not needed — there are no end users. The only human is the operator, who authenticates to Telegram and to the Phase 7 dashboard over Tailscale. |
| `supabase.storage` | OPT-OUT | not needed yet — generated media lives on local disk in Phase 3. Revisit if assets must outlive the desktop, which is the same open question as desktop-vs-VPS. |
| `supabase.realtime` | OPT-OUT | not needed — the orchestrator is the only writer and polls its own state machine. A subscription would be a second source of truth for run state. |

## Not integrated in this phase — no opt-out is being recorded

These have ports and contract-grounded fakes in `connectors/`, and **zero live calls**. They are
listed so the next phase starts from a **full-coverage baseline** rather than inheriting silence
from this file, which is the asymmetry the coverage rule exists to prevent:

- **TikTok** — Phase 2. D-29 chose the `bridge` adapter; its provider surface is unenumerated and
  Phase 2 must produce its **own** `COVERAGE.md`. One row is already known to be load-bearing:
  the **AI-disclosure flag**. REQ-002 makes it mandatory on every published item, so it is
  `INTEGRATE` or the provider is disqualified — it may not be opted out at any price.
- **Higgsfield / Seedream 4.5 / Nano Banana Pro** — Phase 3 (generation).
- **Instagram / Facebook (Graph API)** — Phase 2.
- **Vercel** — the public site is deployed from git; nothing in the runtime calls a Vercel API.
  Not an integration, and no row is implied.

## Evidence note

Every `INTEGRATE` row above is a method this repo actually calls today —
`sendMessage`, `getUpdates` and `answerCallbackQuery` are the only three in `notify/telegram.py`,
and `supabase.postgres` is `db/client.py`. Nothing here is aspirational. `getUpdates` and
`answerCallbackQuery` are Phase 7 scaffolding (D-21, D-28): the code paths exist and are tested,
but no Phase 1 consumer reads a callback yet.
