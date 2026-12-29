# Install & Verify Dedicated Windows Scheduled Task for Locked `L6_EARNINGS_DRIFT_PEAD` Daily EOD Runner
# Runs independently of the stopped Evolution worker, Mon-Fri at 18:30 IST (after NSE filings & EOD BhavCopy publish).
# Paper-only; ZERO live broker orders.
#
# LOGON MODELS:
#   Default (Interactive):
#     Runs ONLY when the registered Windows user is logged in. Has full outbound HTTPS network access.
#   -UnattendedPasswordLogon (User-Interactive Credential Prompt):
#     Prompts via Windows native Get-Credential (NEVER hardcoded or printed) and registers with
#     LogonType=Password so the task runs even when logged out AND retains outbound HTTPS access
#     (unlike S4U which blocks network credentialed access). Optionally combine with -WakeToRun.

param(
    [string]$TaskName = "MarketLab_L6_PEAD_Daily_EOD",
    [string]$RunTime = "18:30",
    [switch]$UnattendedPasswordLogon,
    [switch]$WakeToRun,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$PythonExe = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
$RunnerScript = Join-Path $RepoRoot "backend\scripts\run_l6_pead_daily_runner.py"
$LogDir = Join-Path $RepoRoot "artifacts\evolution\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "Uninstalled scheduled task: $TaskName"
    exit 0
}

if (-not (Test-Path $PythonExe)) {
    throw "Virtualenv Python not found at $PythonExe"
}
if (-not (Test-Path $RunnerScript)) {
    throw "Runner script not found at $RunnerScript"
}

$WrapperCmd = "`$env:PYTHONPATH='$RepoRoot\backend'; & '$PythonExe' '$RunnerScript' --mode live >> '$LogDir\l6_daily_runner.log' 2>&1"
$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -Command `"$WrapperCmd`"" `
    -WorkingDirectory $RepoRoot

$Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $RunTime

$SettingsParams = @{
    StartWhenAvailable = $true
    AllowStartIfOnBatteries = $true
    DontStopIfGoingOnBatteries = $true
    ExecutionTimeLimit = (New-TimeSpan -Minutes 20)
    MultipleInstances = "IgnoreNew"
}
if ($WakeToRun) {
    $SettingsParams["WakeToRun"] = $true
}
$Settings = New-ScheduledTaskSettingsSet @SettingsParams

$Desc = "Locked L6_EARNINGS_DRIFT_PEAD (Paper-Only) Daily EOD NSE Filing & Signal Runner (Mon-Fri 18:30 IST). Independent of Evolution worker."

if ($UnattendedPasswordLogon) {
    # Native Windows prompt — password is NEVER hardcoded, saved in scripts, or printed to stdout!
    $Cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message "Enter Windows password for unattended LogonType=Password execution of $TaskName (never logged)"
    $Plain = $Cred.GetNetworkCredential().Password
    try {
        Register-ScheduledTask `
            -TaskName $TaskName `
            -Action $Action `
            -Trigger $Trigger `
            -Settings $Settings `
            -User $Cred.UserName `
            -Password $Plain `
            -Description $Desc `
            -Force | Out-Null
    } finally {
        $Plain = $null
    }
} else {
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger $Trigger `
        -Settings $Settings `
        -Description $Desc `
        -Force | Out-Null
}

$Task = Get-ScheduledTask -TaskName $TaskName
$Info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Output ("REGISTERED_TASK: " + $Task.TaskName + " | State=" + $Task.State + " | LogonType=" + $Task.Principal.LogonType + " | WakeToRun=" + $Task.Settings.WakeToRun + " | NextRunTime=" + $Info.NextRunTime)
