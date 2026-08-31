<#
.SYNOPSIS
    Install the media-system orchestrator as a Windows service under NSSM (D-19),
    running as LocalSystem against a MACHINE-scoped secret store (amended D-22).

.DESCRIPTION
    Run elevated. Two modes:

        .\ops\install_service.ps1 -VerifyOnly
            Installs the service pointed at the secret canary, starts it once,
            prints what the SERVICE context could read, then re-points the
            service at the orchestrator. Do this FIRST.

        .\ops\install_service.ps1
            Full install: auto-start on boot, restart on crash, logs, subagent
            env caps, and the powercfg settings that stop the desktop sleeping.

    WHY THERE IS NO PASSWORD PROMPT HERE ANY MORE

    The original design set `ObjectName ".\<operator>"` with the operator's
    Windows password, because secrets lived in Credential Manager -- DPAPI in
    USER scope, readable only by the account that stored them. LocalSystem is a
    different principal with a different master key, so under nssm's default the
    service would read nothing, start cleanly, and fail later with an error
    pointing at the database rather than at the account. RESEARCH called that the
    single biggest day-loss risk in the phase.

    It was also impossible on this machine. Windows Hello-only sign-in is enabled
    (`DevicePasswordLessBuildVersion = 2`), so the account's lock-screen
    credential is a PIN and there is no password Windows can hand to a service.
    Event 7038 confirmed it twice: "The user name or password is incorrect."

    The fix was to change the store, not the login. Secrets are now machine-scoped
    (see ops/secrets.py) and live in C:\ProgramData\media-system, ACLed to SYSTEM,
    Administrators and the operator. LocalSystem can read them, so this script
    stores NO credential anywhere -- one fewer secret on the system than the
    original design, not one more.

    The canary is unchanged in purpose and still gates the full install. Proving
    the SERVICE context can read a secret matters exactly as much as it did; only
    the reason it might fail has changed.

    The security trade-off of machine scope, and the conditions that would make
    it the wrong choice, are documented at the top of ops/secrets.py. Read that
    before changing the store.

.NOTES
    USE `Start-Service` / `Get-Service`, OR `sc.exe` WITH THE EXTENSION.

    In PowerShell, bare `sc` is an alias for `Set-Content`, not the service
    control binary. `sc start MediaSystemOrchestrator` therefore runs
    `Set-Content start MediaSystemOrchestrator`, which silently creates a FILE
    named `start` containing the service name and never touches the service.
    It prints nothing, so it reads as success. Observed 2026-08-25: it created
    `start` and `query` in the repo root while the service stayed stopped.

    Correct forms:
        Start-Service MediaSystemOrchestrator
        Get-Service   MediaSystemOrchestrator
        sc.exe query  MediaSystemOrchestrator

    NSSM 2.24 is already extracted to C:\nssm\nssm-2.24 on this machine and is
    NOT on PATH (D-27). -NssmPath defaults to that absolute location and falls
    back to `nssm` on PATH if the file is missing. Do not "fix" a failing
    `where nssm` by concluding NSSM is absent.
#>

[CmdletBinding()]
param(
    [string] $ServiceName = "MediaSystemOrchestrator",

    # D-27: the binary is here, and it is not on PATH.
    [string] $NssmPath = "C:\nssm\nssm-2.24\win64\nssm.exe",

    # Resolved in the body, not here. `$MyInvocation.MyCommand.Path` is null
    # inside a param() default when the script is launched with
    # `powershell.exe -File ...` -- which is the most natural way to run it --
    # and Split-Path then fails during PARAMETER BINDING, before any of this
    # script's own error handling exists. [V] observed on PowerShell 5.1.26100.
    [string] $RepoRoot = "",

    # Prove the service context can read a stored secret, then stop. Run this
    # before the full install: after is too late to be a check.
    [switch] $VerifyOnly,

    [switch] $Uninstall
)

$ErrorActionPreference = "Stop"

# REQ-009's subagent fan-out caps. Belt-and-suspenders alongside the setdefault
# in orchestrator/main.py: the Python side makes the ceiling a property of the
# program, this makes it a property of the service definition too, so neither
# one silently becoming wrong removes the cap.
$SubagentDepthVar      = "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"
$SubagentConcurrentVar = "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"
$SubagentDepth         = 2
$SubagentConcurrent    = 5

# $PSScriptRoot is populated for both -File and -Command invocations; the
# $MyInvocation fallback covers dot-sourcing into an older host.
if (-not $RepoRoot) {
    $scriptDir = $PSScriptRoot
    if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $RepoRoot = Split-Path -Parent $scriptDir
}

$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$LogDir     = Join-Path $RepoRoot "logs"
$LogFile    = Join-Path $LogDir  "service.log"

function Write-Step($message) { Write-Host "`n==> $message" -ForegroundColor Cyan }
function Write-Warn($message) { Write-Host "    ! $message" -ForegroundColor Yellow }
function Write-Ok($message)   { Write-Host "    - $message" -ForegroundColor Green }

# `exit 1`, not `throw`. A top-level throw in a script invoked as
# `powershell.exe -Command .\install_service.ps1` prints a red error and still
# returns exit code 0 (observed on PowerShell 5.1.26100). Anything wrapping this
# in a batch file, a scheduled task or a CI step would read that as success --
# so a precondition failure exits with a code that means what it says.
function Fail($message) {
    Write-Host "`nERROR: $message" -ForegroundColor Red
    exit 1
}

# ---------------------------------------------------------------------------
# Preconditions
# ---------------------------------------------------------------------------

function Assert-Elevated {
    $identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Fail "This script must run in an ELEVATED PowerShell. Installing a Windows service requires it, and there is no way around that -- which is why the service-context proof is a human step and not an automated test."
    }
}

function Resolve-Nssm {
    if (Test-Path $NssmPath) { return (Resolve-Path $NssmPath).Path }
    $onPath = Get-Command nssm -ErrorAction SilentlyContinue
    if ($onPath) {
        Write-Warn "$NssmPath not found; using nssm from PATH at $($onPath.Source)"
        return $onPath.Source
    }
    Fail "NSSM not found at '$NssmPath' and not on PATH. Download from nssm.cc/download and extract, or pass -NssmPath."
}

function Invoke-Nssm {
    param([Parameter(ValueFromRemainingArguments = $true)] $Args)
    & $script:Nssm @Args
    if ($LASTEXITCODE -ne 0) {
        Fail "nssm $($Args -join ' ') failed with exit code $LASTEXITCODE"
    }
}

function Test-ServiceExists {
    return $null -ne (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)
}

# ---------------------------------------------------------------------------

Assert-Elevated
$script:Nssm = Resolve-Nssm
Write-Ok "nssm: $script:Nssm"

if ($Uninstall) {
    Write-Step "Removing $ServiceName"
    if (Test-ServiceExists) {
        & $script:Nssm stop $ServiceName confirm | Out-Null
        Invoke-Nssm remove $ServiceName confirm
        Write-Ok "removed"
    } else {
        Write-Ok "not installed; nothing to do"
    }
    exit 0
}

if (-not (Test-Path $VenvPython)) {
    Fail "No venv interpreter at $VenvPython. The service must point at the venv's python.exe, not a system Python -- a system Python has none of the pinned dependencies and the service would fail on import."
}
Write-Ok "python: $VenvPython"
Write-Ok "repo:   $RepoRoot"

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# ---------------------------------------------------------------------------
# Install / reconfigure
# ---------------------------------------------------------------------------

if (Test-ServiceExists) {
    Write-Step "$ServiceName already exists -- stopping and reconfiguring"
    & $script:Nssm stop $ServiceName confirm | Out-Null
} else {
    Write-Step "Installing $ServiceName"
    Invoke-Nssm install $ServiceName $VenvPython "-m" "orchestrator.main"
}

Write-Step "Configuring"
Invoke-Nssm set $ServiceName Application    $VenvPython
Invoke-Nssm set $ServiceName AppParameters  "-m orchestrator.main"
Invoke-Nssm set $ServiceName AppDirectory   $RepoRoot

# Both streams to the SAME file so nssm can interleave them coherently -- a
# traceback split across two files has to be reassembled by timestamp at exactly
# the moment nobody wants to be doing that.
Invoke-Nssm set $ServiceName AppStdout $LogFile
Invoke-Nssm set $ServiceName AppStderr $LogFile

# Restart on crash, throttled. Without AppThrottle a process that fails on
# import spins the CPU restarting forever; with it, a crash-loop is slow enough
# to be survivable and the health job's silent-stop check still notices (T-01-26).
Invoke-Nssm set $ServiceName AppExit Default Restart
Invoke-Nssm set $ServiceName AppThrottle 1500

Invoke-Nssm set $ServiceName AppEnvironmentExtra `
    "$SubagentDepthVar=$SubagentDepth" "$SubagentConcurrentVar=$SubagentConcurrent"

Write-Ok "application, logging, restart policy and env caps set"

# ---------------------------------------------------------------------------
# Service account -- LocalSystem, deliberately (amended D-22/D-25, 2026-08-24)
# ---------------------------------------------------------------------------
#
# This block used to prompt for a Windows password and set
# `ObjectName .\<operator>`, because DPAPI in USER scope meant only the account
# that stored a secret could read it.
#
# That is now wrong, and it could never have worked on this machine. Windows
# Hello-only sign-in is enabled here (`DevicePasswordLessBuildVersion = 2`), so
# the lock-screen credential is a PIN and the account has no service-usable
# password. Event 7038 said so twice: "The user name or password is incorrect."
#
# The secret store is machine-scoped now (see ops/secrets.py), so LocalSystem can
# read it and NO password belongs in this service's configuration -- one fewer
# credential on the system rather than one more. Set explicitly rather than
# relying on it being nssm's default, so a future reader sees a decision instead
# of an omission.

Write-Step "Service account"
Invoke-Nssm set $ServiceName ObjectName "LocalSystem"
Write-Ok "ObjectName = LocalSystem (machine-scoped secrets; no password needed)"
Write-Host "    Secrets live in C:\ProgramData\media-system, ACLed to SYSTEM,"
Write-Host "    Administrators and the operator. The canary below still proves the"
Write-Host "    SERVICE context can actually read one -- it is the same check, and"
Write-Host "    it must still pass before the full install."

# ---------------------------------------------------------------------------
# -VerifyOnly: prove the SERVICE context can read a secret, then re-point
# ---------------------------------------------------------------------------

if ($VerifyOnly) {
    Write-Step "Canary run: does the SERVICE context see the keyring secret?"

    # Everything below re-points the LIVE service definition at a one-shot canary
    # and takes it off auto-start, so the restore runs in a `finally` rather than
    # as the next statement.
    #
    # WR-10 (2026-08-31 review). The 2026-08-31 fix restored SERVICE_AUTO_START,
    # but only on the happy path: `Invoke-Nssm` calls `Fail` on any non-zero nssm
    # exit code, and `Start SERVICE_DEMAND_START` runs BEFORE the restore. A
    # transient nssm failure in between -- a locked service database, antivirus
    # holding nssm.exe, a concurrent invocation -- exited 1 with the orchestrator
    # left demand-start AND pointed at the canary. The operator sees a red error
    # and reasonably concludes nothing happened; in fact the next Windows Update
    # reboot comes back with no orchestrator and no error anywhere. That is the
    # same silent failure the fix was written to close, reached by a different
    # door.
    #
    # `Fail` exits rather than throws -- deliberately, see its own note -- and
    # PowerShell runs `finally` blocks while unwinding an `exit`, so the restore
    # still happens on that path. The `finally` restores the whole production
    # definition, not just the start type: a service left pointed at
    # `-m ops.verify_service_secret` boots into a one-shot instead of the
    # orchestrator, which is just as silent.
    try {
        # Exit, not Restart, and demand-start: the canary is a one-shot. Under the
        # production restart policy nssm would relaunch it forever.
        Invoke-Nssm set $ServiceName AppParameters "-m ops.verify_service_secret"
        Invoke-Nssm set $ServiceName AppExit Default Exit
        Invoke-Nssm set $ServiceName Start SERVICE_DEMAND_START
        Invoke-Nssm set $ServiceName AppEnvironmentExtra `
            "$SubagentDepthVar=$SubagentDepth" "$SubagentConcurrentVar=$SubagentConcurrent" `
            "MEDIA_SERVICE_CONTEXT=1"

        & $script:Nssm start $ServiceName | Out-Null
        Start-Sleep -Seconds 12
        & $script:Nssm stop $ServiceName confirm | Out-Null

        Write-Step "What the service context found"
        & $VenvPython -m ops.verify_service_secret --report
        $verdict = $LASTEXITCODE

        Write-Host ""
        Write-Host "    Raw result file: $LogDir\service_secret_check.json"
        Write-Host "    Service log:     $LogFile"
        if ($verdict -ne 0) {
            Write-Warn "The service context did NOT read the secret. Do not proceed to"
            Write-Warn "the full install until it does -- that is the failure this check"
            Write-Warn "exists to catch before deployment rather than after."
        }
    }
    finally {
        # Restoring the service to the orchestrator.
        #
        # Bare `& $script:Nssm`, never `Invoke-Nssm`: the latter calls `Fail`,
        # and a `Fail` raised while unwinding an earlier `exit` would replace the
        # original error with this one and abandon the remaining restore steps.
        # Each step therefore reports its own failure and the next one still
        # runs -- a partial restore beats stopping at the first broken step.
        #
        # The START TYPE line is the 2026-08-31 regression fix: the canary sets
        # demand-start above so nssm cannot relaunch a one-shot forever, and
        # SERVICE_AUTO_START was only re-applied by the FULL install path, which
        # -VerifyOnly exits before reaching. A "verify" that mutates start-up
        # state is not read-only, and the damage is invisible until a reboot.
        Write-Step "Restoring the service to the orchestrator"

        $restoreFailures = @()

        & $script:Nssm set $ServiceName AppParameters "-m orchestrator.main" | Out-Null
        if ($LASTEXITCODE -ne 0) { $restoreFailures += "AppParameters (-m orchestrator.main)" }

        & $script:Nssm set $ServiceName AppExit Default Restart | Out-Null
        if ($LASTEXITCODE -ne 0) { $restoreFailures += "AppExit Default Restart" }

        & $script:Nssm set $ServiceName AppEnvironmentExtra `
            "$SubagentDepthVar=$SubagentDepth" "$SubagentConcurrentVar=$SubagentConcurrent" | Out-Null
        if ($LASTEXITCODE -ne 0) { $restoreFailures += "AppEnvironmentExtra" }

        & $script:Nssm set $ServiceName Start SERVICE_AUTO_START | Out-Null
        if ($LASTEXITCODE -ne 0) { $restoreFailures += "Start SERVICE_AUTO_START" }

        if ($restoreFailures.Count -gt 0) {
            Write-Warn "RESTORE INCOMPLETE. Could not reset: $($restoreFailures -join '; ')"
            Write-Warn "The service may still point at the canary and/or sit on demand-start."
            Write-Warn "Both survive a reboot as a MISSING orchestrator with no error anywhere,"
            Write-Warn "so do not leave the machine in this state. Fix it by re-running this"
            Write-Warn "script WITHOUT -VerifyOnly, or by hand:"
            Write-Warn "  nssm set $ServiceName AppParameters `"-m orchestrator.main`""
            Write-Warn "  nssm set $ServiceName AppExit Default Restart"
            Write-Warn "  nssm set $ServiceName Start SERVICE_AUTO_START"
        }
        else {
            Write-Ok "Service restored to the orchestrator; Start type SERVICE_AUTO_START"
        }
    }

    exit $verdict
}

# ---------------------------------------------------------------------------
# Full install
# ---------------------------------------------------------------------------

Write-Step "Start type"
Invoke-Nssm set $ServiceName Start SERVICE_AUTO_START
Write-Ok "SERVICE_AUTO_START -- survives a Windows Update forced reboot"

# Brief B4. Without these, Windows sleeps the desktop regardless of what
# SERVICE_AUTO_START promises, and a machine that sleeps is a machine that
# misses its schedule.
Write-Step "Power settings (Brief B4)"
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
Write-Ok "standby-timeout-ac 0 and hibernate-timeout-ac 0"

Write-Step "Done"
Write-Host @"
    Service:  $ServiceName
    Account:  LocalSystem  (no credential is stored in the service configuration)
    Command:  $VenvPython -m orchestrator.main
    Logs:     $LogFile

    Start it:   $script:Nssm start $ServiceName
    Stop it:    $script:Nssm stop $ServiceName
    Remove it:  .\ops\install_service.ps1 -Uninstall

    If you have not already, run this script with -VerifyOnly first. An
    interactive secret read proves nothing about the service account.
"@
