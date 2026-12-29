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
    [ValidateSet("start", "stop", "restart", "status", "install-startup-task", "install-logon-task", "uninstall-task", "export-task-xml")]
    [string]$Action = "status",
    [string]$ServiceAccount = "$env:USERDOMAIN\$env:USERNAME"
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
    # Launch via Win32_Process.Create (WMI) so the standalone worker runs completely detached from
    # any parent PowerShell/IDE Job Object and survives terminal exit cleanly!
    $cmdLine = "cmd.exe /c `"set PYTHONPATH=$BackendDir && `"$PythonExe`" `"$WorkerScript`" --mode daemon --poll-seconds 30 >> `"$StdoutLog`" 2>> `"$StderrLog`"`""
    $res = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine      = $cmdLine
        CurrentDirectory = $BackendDir
    }
    if ($res.ReturnValue -ne 0) {
        Write-Host "[FAILED] Win32_Process.Create returned code $($res.ReturnValue)."
        exit 1
    }

    Start-Sleep -Seconds 5
    $realPid = $null
    if (Test-Path $PidFile) {
        $realPid = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
    }
    if (-not $realPid -or -not (Get-Process -Id ([int]$realPid) -ErrorAction SilentlyContinue)) {
        Write-Host "[FAILED] Detached worker did not acquire lease/PID. Last stderr:"
        if (Test-Path $StderrLog) { Get-Content $StderrLog -Tail 30 }
        exit 1
    }
    Write-Host "[STARTED] Detached Standalone Strategy Evolution Worker PID=$realPid (survives terminal exit)"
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
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($null -ne $task) {
        $trigTypes = ($task.Triggers | ForEach-Object { $_.CimClass.CimClassName }) -join ", "
        Write-Host "`nScheduled Task: REGISTERED ($TaskName | State=$($task.State) | Triggers=$trigTypes)"
    } else {
        Write-Host "`nScheduled Task: NOT REGISTERED (run 'install-startup-task' from an elevated PowerShell for unattended AtStartup boot launch)"
    }
}

function Export-StartupTaskXml {
    $xmlPath = Join-Path $ArtifactsDir "MarketLab-StrategyEvolutionWorker.xml"
    # IMPORTANT: Uses LogonType=Password (NOT S4U!) because Microsoft documents that S4U tasks have
    # NO outbound network access and cannot reach Upstox HTTPS/WebSocket or encrypted secrets.
    # Zero passwords or broker tokens are stored in this XML; Windows prompts securely at registration time.
    $xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Market Lab 4-Domain Strategy Evolution Standalone Worker (Paper-Only, DB-Fenced Singleton, Unattended AtStartup with Network Access via LogonType=Password). Reads DB/Upstox config from backend\.env at runtime; zero credentials hardcoded.</Description>
  </RegistrationInfo>
  <Triggers>
    <BootTrigger>
      <Enabled>true</Enabled>
      <Delay>PT30S</Delay>
    </BootTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$ServiceAccount</UserId>
      <LogonType>Password</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$PythonExe</Command>
      <Arguments>"$WorkerScript" --mode daemon --poll-seconds 30</Arguments>
      <WorkingDirectory>$BackendDir</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
    Set-Content -Path $xmlPath -Value $xml -Encoding Unicode
    return $xmlPath
}

function Install-StartupTask {
    $xmlPath = Export-StartupTaskXml
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) {
        Write-Host "[ELEVATION_REQUIRED] True Windows AtStartup (BootTrigger + LogonType=Password with full network access) requires Administrator privileges."
        Write-Host "Exported ready-to-import Task Scheduler XML (LogonType=Password, ZERO hardcoded credentials) to: $xmlPath"
        Write-Host "Run these TWO steps in an elevated (Run as Administrator) PowerShell:"
        Write-Host "  1) Verify environment & Upstox HTTPS/WebSocket access first:"
        Write-Host "       `$env:PYTHONPATH='$BackendDir'; & '$PythonExe' '$BackendDir\scripts\verify_worker_env.py'"
        Write-Host "  2) Register unattended AtStartup task (Windows will securely prompt for account password -- never hardcoded):"
        Write-Host "       schtasks /Create /TN `"$TaskName`" /XML `"$xmlPath`" /RU `"$ServiceAccount`" /RP * /F"
        exit 0
    }
    $cred = Get-Credential -UserName $ServiceAccount -Message "Enter password for least-privileged service account '$ServiceAccount' (required for Windows LogonType=Password with outbound network access to Upstox; never stored in repo)"
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($cred.Password)
    try {
        $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
        $action = New-ScheduledTaskAction -Execute $PythonExe `
            -Argument "`"$WorkerScript`" --mode daemon --poll-seconds 30" `
            -WorkingDirectory $BackendDir
        $triggerBoot = New-ScheduledTaskTrigger -AtStartup
        $triggerBoot.Delay = "PT30S"
        $principal = New-ScheduledTaskPrincipal -UserId $ServiceAccount -LogonType Password -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet `
            -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries `
            -StartWhenAvailable `
            -RestartInterval (New-TimeSpan -Minutes 1) `
            -RestartCount 999 `
            -ExecutionTimeLimit (New-TimeSpan -Days 0) `
            -MultipleInstances IgnoreNew

        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggerBoot -Principal $principal -Settings $settings `
            -User $ServiceAccount -Password $plain `
            -Description "Market Lab 4-Domain Strategy Evolution Standalone Worker (Unattended AtStartup, LogonType=Password with Network Access, Paper-Only)" -Force | Out-Null
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        $plain = $null
    }
    Write-Host "[INSTALLED_AT_STARTUP_PASSWORD] Windows Scheduled Task '$TaskName' registered (BootTrigger + 30s delay, LogonType=Password under $ServiceAccount, auto-restart every 1m x 999, MultipleInstances=IgnoreNew)."
}

function Install-LogonFallbackTask {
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

    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggerLogon -Settings $settings `
        -Description "Market Lab 4-Domain Strategy Evolution Standalone Worker (AtLogOn fallback - requires user sign-in or Windows autologon)" -Force | Out-Null
    Write-Host "[INSTALLED_AT_LOGON_FALLBACK] Registered '$TaskName' with AtLogOn trigger (NOTE: requires user sign-in; use 'install-startup-task' as Administrator for unattended boot launch)."
}

function Uninstall-ScheduledTask {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "[UNINSTALLED] Windows Scheduled Task '$TaskName' removed."
}

switch ($Action) {
    "start"                { Start-EvoWorker }
    "stop"                 { Stop-EvoWorker }
    "restart"              { Stop-EvoWorker; Start-EvoWorker }
    "status"               { Show-EvoStatus }
    "install-startup-task" { Install-StartupTask }
    "install-logon-task"   { Install-LogonFallbackTask }
    "export-task-xml"      { $p = Export-StartupTaskXml; Write-Host "[EXPORTED] $p" }
    "uninstall-task"       { Uninstall-ScheduledTask }
}
