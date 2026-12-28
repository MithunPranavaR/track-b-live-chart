<#
.SYNOPSIS
  24/7 Operational Control & Windows Task Scheduler Supervisor for Market Lab's
  Standalone Strategy Evolution Worker (independent of FastAPI :8000 and Vite :5173).

.DESCRIPTION
  Supports:
    .\evo_worker_ctl.ps1 start          - Launch detached standalone worker & verify PID + PG heartbeat
    .\evo_worker_ctl.ps1 stop           - Gracefully stop ONLY the standalone evolution worker PID
    .\evo_worker_ctl.ps1 restart        - Clean stop + start
    .\evo_worker_ctl.ps1 status         - Show OS PID, PostgreSQL lease/fencing token, heartbeat & Podman DB status
    .\evo_worker_ctl.ps1 install-task   - Register Windows Scheduled Task (auto-start on boot/logon + auto-restart on crash)
    .\evo_worker_ctl.ps1 uninstall-task - Remove the Windows Scheduled Task

  NEVER touches FastAPI (:8000) or Vite (:5173). Strictly paper-only & research-only.
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "restart", "status", "install-task", "uninstall-task")]
    [string]$Action = "status"
)

$ErrorActionPreference = "Stop"
$RepoRoot = "d:\Repository\track-b-live-chart"
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$WorkerScript = Join-Path $BackendDir "scripts\run_evolution_worker.py"
$ArtifactsDir = Join-Path $RepoRoot "artifacts\evolution"
$LogsDir = Join-Path $ArtifactsDir "logs"
$PidFile = Join-Path $ArtifactsDir "worker.pid"
$StdoutLog = Join-Path $LogsDir "worker_stdout.log"
$StderrLog = Join-Path $LogsDir "worker_stderr.log"
$TaskName = "MarketLab-StrategyEvolutionWorker"

New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null

function Get-WorkerProcess {
    if (-not (Test-Path $PidFile)) { return $null }
    $raw = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
    if (-not $raw -or $raw -notmatch '^\d+$') { return $null }
    $proc = Get-Process -Id ([int]$raw) -ErrorAction SilentlyContinue
    if ($null -eq $proc) { return $null }
    return $proc
}

function Start-EvoWorker {
    $existing = Get-WorkerProcess
    if ($null -ne $existing) {
        Write-Host "[ALREADY_RUNNING] Strategy Evolution Worker PID=$($existing.Id) Started=$($existing.StartTime)"
        return
    }
    $env:PYTHONPATH = $BackendDir
    $argsList = @($WorkerScript, "--mode", "daemon", "--poll-seconds", "30")
    $proc = Start-Process -FilePath $PythonExe `
        -ArgumentList $argsList `
        -WorkingDirectory $BackendDir `
        -RedirectStandardOutput $StdoutLog `
        -RedirectStandardError $StderrLog `
        -WindowStyle Hidden `
        -PassThru

    Start-Sleep -Seconds 4
    $alive = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
    if ($null -eq $alive) {
        Write-Host "[FAILED] Worker exited immediately. Last stderr:"
        if (Test-Path $StderrLog) { Get-Content $StderrLog -Tail 30 }
        exit 1
    }
    if (-not (Test-Path $PidFile)) {
        Set-Content -Path $PidFile -Value $proc.Id -Encoding ASCII
    }
    $realPid = (Get-Content $PidFile | Select-Object -First 1).Trim()
    Write-Host "[STARTED] Standalone Strategy Evolution Worker PID=$realPid (launcher=$($proc.Id))"
    Show-EvoStatus
}

function Stop-EvoWorker {
    $env:PYTHONPATH = $BackendDir
    $pidsToStop = New-Object System.Collections.Generic.HashSet[int]
    $existing = Get-WorkerProcess
    if ($null -ne $existing) { [void]$pidsToStop.Add($existing.Id) }
    # Also check DB lease PID (handles Windows Python .venv launcher -> child interpreter PID!)
    $statusJson = & $PythonExe $WorkerScript --mode status 2>$null | Out-String
    try {
        $st = $statusJson | ConvertFrom-Json
        if ($st.lease -and $st.lease.status -eq "ACTIVE" -and $st.lease.pid) {
            [void]$pidsToStop.Add([int]$st.lease.pid)
        }
    } catch {}

    if ($pidsToStop.Count -eq 0) {
        Write-Host "[STOPPED] No active worker process found."
        if (Test-Path $PidFile) { Remove-Item $PidFile -Force -ErrorAction SilentlyContinue }
        return
    }
    foreach ($p in $pidsToStop) {
        $gp = Get-Process -Id $p -ErrorAction SilentlyContinue
        if ($null -ne $gp -and $gp.ProcessName -like "python*") {
            Write-Host "[STOPPING] Terminating ONLY Strategy Evolution Worker PID=$p ($($gp.ProcessName))..."
            Stop-Process -Id $p -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Seconds 1
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    & $PythonExe $WorkerScript --mode mark-stopped | Out-Null
    Write-Host "[STOPPED] Standalone worker stopped cleanly."
}

function Show-EvoStatus {
    $proc = Get-WorkerProcess
    if ($null -ne $proc) {
        Write-Host "OS Process : RUNNING (PID=$($proc.Id), Started=$($proc.StartTime), WS=$([math]::Round($proc.WorkingSet64/1MB,1)) MB)"
    } else {
        Write-Host "OS Process : STOPPED"
    }
    $env:PYTHONPATH = $BackendDir
    & $PythonExe $WorkerScript --mode status
    $podman = Get-Command podman -ErrorAction SilentlyContinue
    if ($null -ne $podman) {
        Write-Host "`nPostgreSQL Podman Container:"
        & podman ps --filter "name=postgres" --format "  {{.Names}} | {{.Status}} | {{.Ports}}" 2>$null
    }
}

function Install-ScheduledTask {
    $action = New-ScheduledTaskAction -Execute $PythonExe `
        -Argument "`"$WorkerScript`" --mode daemon --poll-seconds 30" `
        -WorkingDirectory $BackendDir
    $triggerLogon = New-ScheduledTaskTrigger -AtLogOn
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -RestartCount 999 `
        -ExecutionTimeLimit (New-TimeSpan -Days 0) `
        -MultipleInstances IgnoreNew

    # Note: Registering for current user requires NO Administrator elevation!
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggerLogon -Settings $settings `
        -Description "Market Lab 4-Domain Strategy Evolution Standalone Worker (Paper-Only, DB-Fenced Singleton)" -Force | Out-Null
    Write-Host "[INSTALLED] Windows Scheduled Task '$TaskName' configured (AtLogOn + auto-restart every 1m up to 999x on failure, MultipleInstances=IgnoreNew)."
}

function Uninstall-ScheduledTask {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "[UNINSTALLED] Windows Scheduled Task '$TaskName' removed."
}

switch ($Action) {
    "start"          { Start-EvoWorker }
    "stop"           { Stop-EvoWorker }
    "restart"        { Stop-EvoWorker; Start-EvoWorker }
    "status"         { Show-EvoStatus }
    "install-task"   { Install-ScheduledTask }
    "uninstall-task" { Uninstall-ScheduledTask }
}
