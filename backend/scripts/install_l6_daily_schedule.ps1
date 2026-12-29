# Install & Verify Dedicated Windows Scheduled Task for Locked `L6_EARNINGS_DRIFT_PEAD` Daily EOD Runner
# Runs independently of the stopped Evolution worker, Mon-Fri at 18:30 IST (after NSE filings & EOD BhavCopy publish).
# Paper-only; ZERO live broker orders.

param(
    [string]$TaskName = "MarketLab_L6_PEAD_Daily_EOD",
    [string]$RunTime = "18:30",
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

# Run every Monday-Friday at 18:30 local IST (after NSE 15:30 close, BhavCopy ~17:30, and EOD filings)
$Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $RunTime

$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Locked L6_EARNINGS_DRIFT_PEAD (Paper-Only) Daily EOD NSE Filing & Signal Runner (Mon-Fri 18:30 IST). Independent of Evolution worker." `
    -Force | Out-Null

$Task = Get-ScheduledTask -TaskName $TaskName
$Info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Output ("REGISTERED_TASK: " + $Task.TaskName + " | State=" + $Task.State + " | NextRunTime=" + $Info.NextRunTime)
