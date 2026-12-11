param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$config = Join-Path $root 'config\config.yaml'
$obsSettings = Join-Path $env:APPDATA 'obs-studio\plugin_config\obs-websocket\config.json'

if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $config)) {
    throw 'WTP Operator needs its virtual environment and config/config.yaml.'
}
if (-not (Get-Process -Name obs64 -ErrorAction SilentlyContinue)) {
    throw 'Open OBS Studio and select WTP Review Desk Relay first.'
}

$obs = Get-Content -LiteralPath $obsSettings -Raw | ConvertFrom-Json
if (-not $obs.server_enabled -or -not $obs.auth_required -or -not $obs.server_password) {
    throw 'Enable the authenticated WebSocket server in OBS Studio before launching WTP Operator.'
}

$overrides = @{
    WTP_CONFIG_PATH = $config
    WTP_OBS__HOST = '127.0.0.1'
    WTP_OBS__PORT = [string]$obs.server_port
    WTP_OBS__PASSWORD = $obs.server_password
    WTP_APP__DEMO_MODE = 'false'
    WTP_APP__DRY_RUN = $DryRun.IsPresent.ToString()
}
$previous = @{}
try {
    foreach ($name in $overrides.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $overrides[$name], 'Process')
    }
    & $python -m wtp_operator.gui
    if ($LASTEXITCODE -ne 0) { throw "WTP Operator exited with code $LASTEXITCODE." }
} finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
}
