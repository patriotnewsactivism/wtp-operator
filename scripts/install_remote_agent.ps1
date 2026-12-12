<#PSScriptInfo>
.SYNOPSIS
    Install the WTP Remote Agent on this Windows PC and keep it running.

.DESCRIPTION
    Bundles the agent's source into a private folder, installs it into its own
    virtual environment, and registers a scheduled task named "WTP Remote Agent"
    that starts the agent at every logon and restarts it if it stops.

    The task runs in your interactive desktop session on purpose: the actions
    the phone asks for (DaVinci Resolve, the WordPress draft list) use Windows UI
    Automation, which cannot reach your desktop from a Windows service running in
    session 0.

    The pairing code comes from the desk ("Pair a computer"). It works once; the
    token is saved in the install folder, so later logons reconnect without one.

.PARAMETER Hub
    Public URL of the desk, e.g. https://desk.example.com. Required on a first
    install, optional once this PC is paired.

.PARAMETER Code
    One-time pairing code from the desk. Required on a first install.

.PARAMETER Name
    How this PC appears on the desk. Defaults to the computer name.

.PARAMETER InstallDir
    Where the agent lives. Defaults to %LOCALAPPDATA%\WTP_RemoteAgent.

.PARAMETER Status
    Show the task state, pairing and the end of the agent log, then exit.

.PARAMETER Uninstall
    Stop and remove the scheduled task. Add -Purge to delete the install folder
    (including the saved pairing) as well.

.EXAMPLE
    .\install_remote_agent.ps1 -Hub https://desk.example.com -Code ABCD-2345

.EXAMPLE
    .\install_remote_agent.ps1 -Status

.EXAMPLE
    .\install_remote_agent.ps1 -Uninstall -Purge
#>
[CmdletBinding()]
param(
    [string]$Hub,
    [string]$Code,
    [string]$Name = $env:COMPUTERNAME,
    [string]$InstallDir = "$env:LOCALAPPDATA\WTP_RemoteAgent",
    [string]$PythonExe = "python",
    [switch]$Status,
    [switch]$Uninstall,
    [switch]$Purge
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$TaskName = "WTP Remote Agent"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$InstallDir = [System.Environment]::ExpandEnvironmentVariables($InstallDir)
$AppDir = Join-Path $InstallDir "app"
$VenvDir = Join-Path $InstallDir "venv"
$ConfigPath = Join-Path $InstallDir "agent.json"
$LogPath = Join-Path $InstallDir "agent.log"

function Write-Step { param([string]$Text) Write-Host "`n== $Text" -ForegroundColor Cyan }
function Write-Ok { param([string]$Text) Write-Host "   $Text" -ForegroundColor Green }
function Write-Warn { param([string]$Text) Write-Host "   $Text" -ForegroundColor Yellow }

function Show-Status {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $task) {
        Write-Warn "The '$TaskName' task is not installed. Run this script with -Hub and -Code to add it."
    } else {
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Write-Ok "Task state: $($task.State)"
        Write-Ok "Last run: $($info.LastRunTime)  result: $($info.LastTaskResult)  next: $($info.NextRunTime)"
    }
    if (Test-Path $ConfigPath) {
        $config = Get-Content $ConfigPath -Raw | ConvertFrom-Json
        Write-Ok "Paired as '$($config.name)' ($($config.target)) -> $($config.hub)"
    } else {
        Write-Warn "No saved pairing in $ConfigPath"
    }
    if (Test-Path $LogPath) {
        Write-Step "Last 20 lines of $LogPath"
        Get-Content $LogPath -Tail 20
    }
}

function Assert-Python {
    try {
        $version = & $PythonExe -c "import sys; print('%d.%d' % sys.version_info[:2])"
    } catch {
        throw "Python was not found. Install Python 3.12 or newer from python.org and run this again."
    }
    if ([version]::Parse("$version") -lt [version]"3.12") {
        throw "Python $version is too old. Install Python 3.12 or newer from python.org."
    }
    Write-Ok "Python $version"
}

function Invoke-Uninstall {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Ok "Removed the '$TaskName' task"
    } else {
        Write-Warn "No '$TaskName' task to remove"
    }
    if ($Purge -and (Test-Path $InstallDir)) {
        Remove-Item $InstallDir -Recurse -Force
        Write-Ok "Deleted $InstallDir (pairing forgotten; pair this PC again to use the desk)"
    } elseif (Test-Path $InstallDir) {
        Write-Warn "Left $InstallDir in place (add -Purge to delete it)"
    }
}

if ($Status) {
    Show-Status
    exit 0
}

if ($Uninstall) {
    Invoke-Uninstall
    exit 0
}

# --- install ------------------------------------------------------------
if (-not $Hub -and -not (Test-Path $ConfigPath)) {
    throw "First install needs -Hub (the desk address) and -Code (from 'Pair a computer')."
}

Write-Step "Checking Python"
Assert-Python

if ($Hub) {
    $Hub = $Hub.TrimEnd("/")
    Write-Step "Reaching the desk at $Hub"
    try {
        $session = Invoke-RestMethod -Uri "$Hub/api/session" -TimeoutSec 15
    } catch {
        throw "Could not reach $Hub/api/session ($($_.Exception.Message)). Check the address and that the desk is running."
    }
    if ($session.configured -ne $true) {
        Write-Warn "That desk has not been claimed yet - claim it with a PIN on the phone before pairing."
    }
    Write-Ok "Desk answered"
}

Write-Step "Bundling the agent into $InstallDir"
New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
if (Test-Path $AppDir) { Remove-Item $AppDir -Recurse -Force }
New-Item -ItemType Directory -Path $AppDir -Force | Out-Null
Copy-Item (Join-Path $RepoRoot "pyproject.toml") $AppDir
Copy-Item (Join-Path $RepoRoot "README.md") $AppDir
Copy-Item (Join-Path $RepoRoot "src") $AppDir -Recurse
Copy-Item (Join-Path $PSScriptRoot "run_remote_agent.py") $InstallDir -Force
Write-Ok "Copied the package source and the log wrapper"

Write-Step "Installing into a virtual environment"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPythonw = Join-Path $VenvDir "Scripts\pythonw.exe"
if (-not (Test-Path $VenvPython)) {
    & $PythonExe -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Could not create a virtual environment in $VenvDir" }
}
& $VenvPython -m pip install --upgrade pip | Out-Null
& $VenvPython -m pip install $AppDir
if ($LASTEXITCODE -ne 0) { throw "Installing the agent failed (see the pip output above)." }
& $VenvPython -m playwright install chromium
if ($LASTEXITCODE -ne 0) { Write-Warn "Browser navigation needs Chromium. Retry with '$VenvPython -m playwright install chromium'." }
Write-Ok "Agent installed in $VenvDir"

Write-Step "Registering the logon task '$TaskName'"
$taskArgs = @("-m", "run_remote_agent", "--log", "`"$LogPath`"")
if ($Hub) { $taskArgs += @("--hub", $Hub) }
if ($Code) { $taskArgs += @("--code", $Code) }
$taskArgs += @("--name", "`"$Name`"", "--config", "`"$ConfigPath`"")

$action = New-ScheduledTaskAction -Execute $VenvPythonw -Argument ($taskArgs -join " ") -WorkingDirectory $InstallDir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -RestartCount 5 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Write-Ok "Task registered: starts at logon, restarts up to 5 times if it stops"

Write-Step "Starting the agent and pairing"
Start-ScheduledTask -TaskName $TaskName
$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $deadline -and -not (Test-Path $ConfigPath)) {
    Start-Sleep -Seconds 2
}

if (Test-Path $ConfigPath) {
    $config = Get-Content $ConfigPath -Raw | ConvertFrom-Json
    Write-Ok "Paired as '$($config.name)' ($($config.target))"
    Write-Ok "Log: $LogPath"
    Write-Ok "Check any time with: .\install_remote_agent.ps1 -Status"
} else {
    Write-Warn "The agent did not finish pairing. Its log says why:"
    if (Test-Path $LogPath) { Get-Content $LogPath -Tail 15 }
    Write-Warn "A code is only good for 15 minutes and works once - create a fresh one on the desk and run this script again."
    exit 1
}
