param([int]$Port=8893,[string]$PythonExe="")
$ErrorActionPreference="Stop"
if ($PythonExe) {
    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { Write-Error "Python executable not found. No process was stopped."; exit 1 }
    $python=(Resolve-Path -LiteralPath $PythonExe).Path
} else {
    $command=Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $command) { Write-Error "Python executable not found. No process was stopped."; exit 1 }
    $python=$command.Source
}
$launcher=Join-Path $PSScriptRoot "platform/scripts/registered_launcher.py"
& $python $launcher stop --port $Port
exit $LASTEXITCODE
