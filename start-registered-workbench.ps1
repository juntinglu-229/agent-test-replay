param([int]$Port=8893,[string]$Data="data/registered-panel",[string]$PythonExe="",[switch]$NoBrowser)
$ErrorActionPreference="Stop"
if ($PythonExe) {
    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { Write-Error "Python executable not found. Install Python 3.11+ manually; no installation was attempted."; exit 1 }
    $python=(Resolve-Path -LiteralPath $PythonExe).Path
} else {
    $command=Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $command) { Write-Error "Python executable not found. Install Python 3.11+ manually; no installation was attempted."; exit 1 }
    $python=$command.Source
}
$launcher=Join-Path $PSScriptRoot "platform/scripts/registered_launcher.py"
$arguments=@($launcher,"start","--port",$Port,"--data",$Data)
if ($NoBrowser) { $arguments+="--no-browser" }
& $python @arguments
exit $LASTEXITCODE
