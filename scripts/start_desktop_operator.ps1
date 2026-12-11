param([switch]$Listen)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '..\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Install the WTP Operator virtual environment before launching.'
}

$operatorArgs = @('-m', 'wtp_operator.gui', '--desktop')
if ($Listen) { $operatorArgs += '--listen' }
& $python @operatorArgs
exit $LASTEXITCODE
