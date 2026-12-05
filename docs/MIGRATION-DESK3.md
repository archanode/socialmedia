# Migration: MobileDesk -> desk3 (operator decision 2026-12-05)

Operator chose a FULL MOVE: the old PC (`MobileDesk`) stops for good; desk3 becomes the live
machine against the SAME Supabase database. Nothing in the database moves.

**The one rule: never run the services on both machines.** Same DB, same Telegram bot (Telegram
allows ONE `getUpdates` consumer), same scheduler, same maintainer autofix. On MobileDesk both
services are STOPPED and set to `Disabled` (done 2026-12-05). Leave them that way.

State at hand-off (2026-12-05): only Blitzmate FB/IG + E4 FB publish; channels 4-10 (GRS, Word
Match, ClickBid, Oliver) and 14 (E4 IG, Meta appeal) are `paused` in the DB. That travels with the
DB; nothing to redo.

## 1. Install on desk3 (prerequisites)

- Git, Python **3.14.3** (same as the old venv), Node.js (for the Higgsfield CLI).
- Claude Code, logged in as the operator. `ops/cli_path.py` finds `claude.exe` under any
  `C:\Users\*\.local\bin`, so no service configuration is needed for it.
- NSSM 2.24 at `C:\nssm\nssm-2.24\win64\nssm.exe` (`ops/install_service.ps1`'s default path).
  Copy the folder `C:\nssm` from MobileDesk, or download 2.24.
- Tailscale, signed in to the same tailnet (dashboard access).
- `npm i -g @higgsfield/cli`, then `higgsfield auth login` (writes
  `%USERPROFILE%\.config\higgsfield\credentials.json`; tokens are NOT copied, log in fresh).

## 2. Code

```powershell
git clone <private GitHub repo URL> C:\Users\<you>\Projects\media
cd C:\Users\<you>\Projects\media
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
```

The nodriver 3.14 encoding patch re-applies itself (`worker_scraper/nodriver_patch.py`).

## 3. Files that are NOT in git (copy with RustDesk / network share)

From the MobileDesk project folder into the same relative place on desk3:

| Path | Size | Why it matters |
|---|---|---|
| `GRS/`, `WM/` | 130 MB | Screen-capture footage. FINAL (no new captures), irreplaceable |
| `creatives/` | 1.7 GB | Generated media the DB rows point at |
| `backups/` | 1.4 GB | DB backups |
| `Guides/`, `*.pdf` in the root | small | Operator guides the prompts were built from |
| `site/.env.local`, `site/.vercel/` | small | Vercel link for the public site |
| `.gsd/`, `logs/` (optional) | 100 MB | History only |
| `tests/fixtures/generation/qa/hazard_minor.jpg` | small | A test fixture |

From `C:\ProgramData\media-system\` copy into the same path: `ffmpeg\`, `hooks\`,
`creative_intel\`, `variants\`, `rejected-variants\`, `watchdog_state.json`.
**Do NOT copy `secrets.dat` or `c2pa\`.** They come from the bundle in step 4.

Optional, for continuity of Claude Code memory: copy
`C:\Users\dangh\.claude\projects\C--Users-dangh-Projects-media\` to
`C:\Users\<you>\.claude\projects\<same name for the new path>\` (the folder name is the project path with
`:\` and `\` replaced by `-`).

## 4. Secrets and C2PA key

`secrets.dat` is DPAPI machine-scoped and will NOT decrypt on desk3. The old machine exported it:
`media-secrets.bundle` + `media-secrets.passphrase.txt` (MobileDesk Desktop, `media-migration\`).
Copy both over, then from an **elevated** shell in the repo:

```powershell
$env:PYTHONPATH = (Get-Location).Path
.\.venv\Scripts\python.exe -m ops.migrate_secrets import <path>\media-secrets.bundle --passphrase-file <path>\media-secrets.passphrase.txt
.\.venv\Scripts\python.exe -m ops.store_secret --list
```

Expect: `imported 19 secrets (round-trip verified) and 2 C2PA files`. Then **delete both files on
both machines**.

## 5. Services (elevated)

Verify mode first, then the full install. See the header of `ops/install_service.ps1`.

```powershell
.\ops\install_service.ps1 -ServiceName MediaSystemOrchestrator -EntryModule orchestrator.main -VerifyOnly
.\ops\install_service.ps1 -ServiceName MediaSystemOrchestrator -EntryModule orchestrator.main
.\ops\install_service.ps1 -ServiceName MediaSystemDashboard -EntryModule dashboard.main -LogFile logs\dashboard.log
```

Still unproven from Phase 1: the claude.exe-as-SYSTEM canary (`ops/canary_cli_as_system.py`, needs
elevation). Run it on desk3 now; this is a fresh chance to close it.

## 6. Verify

- `python -m ops.health` is clean apart from known paused-channel states.
- Telegram: the bot answers; the next approval card arrives from desk3.
- First Blitzmate/E4 publish tick posts once (check Zernio), with no duplicates.
- Test runs: `-m "not slow"` only (see memory: test-suite-runs).

## Later: "online"

On 2026-11-24 the operator decided to stay desktop-only, and this move keeps that. Going online
later reopens that decision: the secret store (DPAPI), NSSM and the `claude.exe` discovery are
Windows-specific, and Brief §B4 rejected Docker. Plan that as its own phase.
