<#PSScriptInfo>
.SYNOPSIS
    Pair this Windows PC with a WTP Remote Desk.

.DESCRIPTION
    Installs WTP Operator into a virtual environment (reusing the one
    launch_wtp_operator.ps1 creates) and starts the remote agent, which asks
    the desk for work and carries it out locally through the same validated
    runner the CLI uses.

    Get the pairing code from the desk: "Pair a computer" -> "Create pairing
    code". The code works once, for 15 minutes. Keep this window open while
    you want the phone to be able to reach this PC; closing it stops the agent
    (run the same command again to reconnect - no new code needed).

.EXAMPLE
    .\pair_remote_agent.ps1 -Hub https://desk.example.com -Code ABCD-2345
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Hub,

    [Parameter(Mandatory = $true)]
    [string]$Code,

    [string]$Name = $env:COMPUTERNAME,
    [string]$InstallDir = "$env:USERPROFILE\WTP_Operator",
    [string]$PythonExe = "python"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $InstallDir ".venv"
$Agent = Join-Path $VenvDir "Scripts\wtp-remote-agent.exe"

if (-not (Test-Path $Agent)) {
    $Python = Join-Path $VenvDir "Scripts\python.exe"
    if (-not (Test-Path $Python)) {
        Write-Host "Creating a virtual environment in $VenvDir"
        & $PythonExe -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create a virtual environment. Install Python 3.12+ from python.org first."
        }
    }
    Write-Host "Installing WTP Operator from $RepoRoot"
    & $Python -m pip install --upgrade pip | Out-Null
    & $Python -m pip install -e $RepoRoot
    if ($LASTEXITCODE -ne 0) { throw "Installing WTP Operator failed." }
}

Write-Host "Pairing '$Name' with $Hub - keep this window open." -ForegroundColor Cyan
& $Agent --hub $Hub --code $Code --name $Name
