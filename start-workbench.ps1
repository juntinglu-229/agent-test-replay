param([int]$Port = 8765)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw 'Python 3.11+ is required.' }
$Version = python -c "import sys; print(sys.version_info[:2] >= (3,11))"
if ($Version -ne 'True') { throw 'Python 3.11 or newer is required.' }
$env:PYTHONPATH = Join-Path $Root 'src'
python -m agent_test_replay.cli workbench --port $Port
