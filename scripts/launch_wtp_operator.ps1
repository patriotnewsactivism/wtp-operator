<#PSScriptInfo
.VERSION 0.1.0
.GUID 12345678-1234-1234-1234-123456789012
.AUTHOR Matthew Reardon
.COPYRIGHT (c) 2026 We The People News
.TAGS WTP, Operator, Studio, Automation
.LICENSE MIT
.PROJECTURI https://github.com/wtpnews/wtp-operator
#>

<#
.SYNOPSIS
    WTP Operator Windows Launcher - Installs and runs WTP Operator on Windows.

.DESCRIPTION
    This script sets up a Python virtual environment, installs WTP Operator
    with all dependencies, and provides menu options to run the CLI, GUI,
    demo, or benchmarks.

    Requirements:
    - Windows 10/11
    - Python 3.12+ installed and in PATH
    - Git (optional, for cloning)

.NOTES
    Run from PowerShell as current user (not Administrator).
    Default install location: %USERPROFILE%\WTP_Operator
#>

param(
    [Parameter(Mandatory=$false)]
    [string]$InstallDir = "$env:USERPROFILE\WTP_Operator",

    [Parameter(Mandatory=$false)]
    [string]$PythonExe = "python",

    [Parameter(Mandatory=$false)]
    [switch]$SkipVenv,

    [Parameter(Mandatory=$false)]
    [switch]$DevInstall,

    [Parameter(Mandatory=$false)]
    [ValidateSet("cli", "gui", "demo", "benchmark", "menu")]
    [string]$RunMode = "menu"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# Colors
$Green = [ConsoleColor]::Green
$Yellow = [ConsoleColor]::Yellow
$Red = [ConsoleColor]::Red
$Cyan = [ConsoleColor]::Cyan
$Gray = [ConsoleColor]::DarkGray

function Write-Header {
    param([string]$Text)
    Write-Host "`n=== $Text ===" -ForegroundColor $Cyan
}

function Write-Success {
    param([string]$Text)
    Write-Host "[OK] $Text" -ForegroundColor $Green
}

function Write-Warning {
    param([string]$Text)
    Write-Host "[WARN] $Text" -ForegroundColor $Yellow
}

function Write-ErrorMsg {
    param([string]$Text)
    Write-Host "[ERROR] $Text" -ForegroundColor $Red
}

function Check-Python {
    Write-Header "Checking Python"
    try {
        $version = & $PythonExe --version 2>&1
        if ($LASTEXITCODE -ne 0) { throw "Python not found" }
        Write-Success "Found: $version"
        # Check version >= 3.12
        if ($version -match 'Python (\d+)\.(\d+)') {
            $major = [int]$matches[1]
            $minor = [int]$matches[2]
            if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 12)) {
                Write-ErrorMsg "Python 3.12+ required, found $major.$minor"
                exit 1
            }
        }
        return $true
    } catch {
        Write-ErrorMsg "Python not found in PATH. Install Python 3.12+ from python.org"
        exit 1
    }
}

function Setup-Venv {
    param([string]$VenvDir)

    if (Test-Path "$VenvDir\Scripts\python.exe") {
        Write-Success "Virtual environment already exists"
        return "$VenvDir\Scripts\python.exe"
    }

    Write-Header "Creating virtual environment"
    & $PythonExe -m venv $VenvDir | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Write-ErrorMsg "Failed to create virtual environment"
        exit 1
    }
    Write-Success "Virtual environment created at $VenvDir"
    return "$VenvDir\Scripts\python.exe"
}

function Install-Package {
    param([string]$Python, [string]$Source, [switch]$Editable)

    Write-Header "Installing WTP Operator"
    $upgradeArgs = @("-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel")
    & $Python @upgradeArgs
    if ($LASTEXITCODE -ne 0) { Write-ErrorMsg "Failed to upgrade pip"; exit 1 }

    $pipArgs = @("-m", "pip", "install")
    if ($Editable) { $pipArgs += "-e" }
    if ($DevInstall) { $Source += "[dev]" }
    $pipArgs += $Source

    & $Python @pipArgs
    if ($LASTEXITCODE -ne 0) {
        Write-ErrorMsg "Failed to install package"
        exit 1
    }
    Write-Success "WTP Operator installed"
}

function Install-Playwright {
    param([string]$Python)

    Write-Header "Installing Playwright browsers"
    & $Python -m playwright install chromium
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Playwright install had issues (may work anyway)"
    } else {
        Write-Success "Playwright Chromium installed"
    }
}

function Create-Config {
    param([string]$ConfigDir, [string]$ExampleConfig)

    $configFile = "$ConfigDir\config.yaml"
    if (-not (Test-Path $configFile)) {
        Write-Header "Creating default configuration"
        if (Test-Path $exampleConfig) {
            Copy-Item $exampleConfig $configFile -Force
            Write-Success "Created config.yaml from example"
            Write-Warning "Edit $configFile to configure OBS connection, scene mapping, etc."
        }
    } else {
        Write-Success "Configuration already exists"
    }
}

function Run-CLI {
    param([string]$Python, [string[]]$CliArgs)

    Write-Header "Running WTP Operator CLI"
    & $Python -m wtp_operator.cli @CliArgs
}

function Run-GUI {
    param([string]$Python)

    Write-Header "Running WTP Operator GUI"
    Write-Host "Starting Tkinter GUI..." -ForegroundColor $Cyan
    & $Python -m wtp_operator.gui
}

function Run-Demo {
    param([string]$Python)

    Write-Header "Running WTP Operator Demo"
    & $Python -m wtp_operator.demo
}

function Run-Benchmark {
    param([string]$Python)

    Write-Header "Running WTP Operator Benchmarks"
    Write-Warning "This will run 20 tasks x 3 iterations each"
    & $Python -m wtp_operator.benchmarks.runner
}

function Show-Menu {
    param([string]$Python)

    while ($true) {
        Write-Host "`n=== WTP Operator Launcher ===" -ForegroundColor $Cyan
        Write-Host "1. Run CLI (interactive)"
        Write-Host "2. Run GUI (Tkinter)"
        Write-Host "3. Run Demo"
        Write-Host "4. Run Benchmarks"
        Write-Host "5. Show Config"
        Write-Host "6. Discover OBS Scenes"
        Write-Host "7. Exit"
        $choice = Read-Host "Select option"

        switch ($choice) {
            "1" { Run-CLI -Python $Python -CliArgs @("run", "--interactive") }
            "2" { Run-GUI -Python $Python }
            "3" { Run-Demo -Python $Python }
            "4" { Run-Benchmark -Python $Python }
            "5" { & $Python -m wtp_operator.cli config-show }
            "6" { & $Python -m wtp_operator.cli discover-scenes }
            "7" { return }
            default { Write-Warning "Invalid option" }
        }
    }
}

# ==================== MAIN ====================

Write-Host "WTP Operator Windows Launcher v0.1.0" -ForegroundColor $Cyan
Write-Host "We The People News Studio Automation" -ForegroundColor $Gray

# Check Python
Check-Python

# Determine install directory
$InstallDir = [System.Environment]::ExpandEnvironmentVariables($InstallDir)
if (-not (Test-Path $InstallDir)) {
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}
Write-Success "Install directory: $InstallDir"

# Setup virtual environment
if (-not $SkipVenv) {
    $VenvDir = "$InstallDir\.venv"
    $VenvPython = Setup-Venv -VenvDir $VenvDir
} else {
    $VenvPython = $PythonExe
}

# Install package
$PackageSource = "$PSScriptRoot\.."  # Parent of scripts dir = project root
if (-not (Test-Path "$PackageSource\pyproject.toml")) {
    # Try current directory
    $PackageSource = $PWD.Path
}
if (-not (Test-Path "$PackageSource\pyproject.toml")) {
    Write-ErrorMsg "Cannot find pyproject.toml. Run from project root or specify correct path."
    exit 1
}

Install-Package -Python $VenvPython -Source $PackageSource -Editable:$DevInstall

# Install Playwright
Install-Playwright -Python $VenvPython

# Create config
$ConfigDir = "$InstallDir\config"
if (-not (Test-Path $ConfigDir)) {
    New-Item -ItemType Directory -Path $ConfigDir -Force | Out-Null
}
Create-Config -ConfigDir $ConfigDir -ExampleConfig (Join-Path $PackageSource "config\config.yaml.example")

# Run requested mode
switch ($RunMode) {
    "cli" { Run-CLI -Python $VenvPython -CliArgs @("run", "--interactive") }
    "gui" { Run-GUI -Python $VenvPython }
    "demo" { Run-Demo -Python $VenvPython }
    "benchmark" { Run-Benchmark -Python $VenvPython }
    "menu" { Show-Menu -Python $VenvPython }
}

Write-Host "`nDone." -ForegroundColor $Green