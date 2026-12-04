# INC-0008 — moving the service off LocalSystem (owner's steps, NOT performed)

Written 2026-12-04 on branch `directive/D-0117`. Nothing below has been run.
Every step is for the machine owner, in an **elevated** PowerShell, after the
branch is reviewed and merged. Do not perform them during a publish window.

## What runs where after this branch

* **Model-written tests** no longer run inside the service at all. The
  unattended sweep only queues a patch (`maintainer.patch_awaiting_approval`);
  `maintenance/proof.py::_run_pytest` refuses without a `HumanApproval`, and
  the only code path that supplies one is a human calling
  `diagnose_findings(..., approve=...)` / `prove_patch(..., approval=...)`
  from their own session — under the owner's account, never LocalSystem.
* **The maintainer and reply agents** run inside the orchestrator service, so
  they inherit its account. That account is the thing to change.

## The account

`NT SERVICE\MediaSystemOrchestrator` — the Windows **virtual service account**
for the existing NSSM service `MediaSystemOrchestrator`.

Why this one: it has no password (this machine is Windows Hello-only, which is
what broke the operator-account logon in deviation 3), it is not an
administrator, it has no network-admin or SeDebug/SeTcb rights, and it can be
granted exactly the ACLs below and nothing else.

## Steps

```powershell
$svc  = 'MediaSystemOrchestrator'
$acct = "NT SERVICE\$svc"
$repo = '<live checkout path>'            # the folder the service runs from
$cli  = '<folder holding claude.exe>'     # what ops/cli_path.py resolves
$hf   = '<operator profile>\.config\higgsfield'

# 1. Stop the service (owner's decision when; nothing publishes while stopped).
nssm stop $svc

# 2. Read-only on the code, write ONLY on the folders the service writes.
icacls $repo /grant "${acct}:(OI)(CI)RX"
#    Then grant (OI)(CI)M on each runtime-output folder the service writes
#    (render/work dirs, logs). List them first:
#    Get-ChildItem $repo -Directory | Select Name
#    Do NOT grant M on the repo root, .git, agents, tools, maintenance,
#    config, publish, connectors or community.

# 3. Secrets: replace SYSTEM's grant with this account's, read-only.
icacls 'C:\ProgramData\media-system' /grant "${acct}:(OI)(CI)R"
#    Leave SYSTEM / Administrators / operator as they are until step 7 passes.

# 4. The Claude CLI and its config.
icacls $cli /grant "${acct}:(OI)(CI)RX"
#    The CLI keeps its login under the RUNNING account's profile. A virtual
#    account's profile is C:\Windows\ServiceProfiles\$svc; log the CLI in for
#    that profile or point it at a ProgramData config the account can read.

# 5. Higgsfield credentials: the CLI rewrites this file in place, so M.
icacls $hf /grant "${acct}:(OI)(CI)M"

# 6. Switch the logon. No password for a virtual account.
nssm set $svc ObjectName $acct
sc.exe qc $svc            # SERVICE_START_NAME must read NT SERVICE\MediaSystemOrchestrator

# 7. Prove it before trusting it (see the canary pattern in ops/canary_cli_as_system.py).
nssm start $svc
#    Check: health page green, one dry-run reply draft, one generate stage,
#    the DB reachable. If any fails: nssm set $svc ObjectName LocalSystem; nssm start $svc

# 8. Only after 7 passes: remove SYSTEM's grant on the secret store if the owner
#    wants the store readable by this account alone.
```

## Not verified / open

* `ops/cli_path.py` globs `C:\Users\*`; the virtual account needs RX on that
  path for discovery to succeed — step 4 covers the folder, not the glob of
  other profiles, which it should NOT get.
* `ops/secrets.py` documents the ACL model for SYSTEM; whether it needs a code
  change for a non-SYSTEM reader has not been checked on this branch.
* Git: the maintainer no longer commits from the service, so the service
  account needs no write on `.git`. Anything else in the service that runs git
  (health's build-sha read) needs only RX.
