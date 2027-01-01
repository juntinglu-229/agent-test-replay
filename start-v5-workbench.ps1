param([int]$Port = 8766)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PYTHONPATH = Join-Path $root 'src'
$db = Join-Path $root 'workbench-data\v5-workbench.db'
$logDir = Join-Path $root 'evidence\v5'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$healthUrl = "http://127.0.0.1:$Port/health"
try {
    $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
    if ($health.workbench -eq '127.0.0.1') {
        Write-Output "Already running: $healthUrl"
        exit 0
    }
} catch { }
$stdout = Join-Path $logDir 'workbench.stdout.log'
$stderr = Join-Path $logDir 'workbench.stderr.log'
$arguments = @('-m', 'agent_test_replay.http_workbench', '--port', "$Port", '--db', $db)
$process = Start-Process -FilePath (Get-Command python).Source -ArgumentList $arguments `
    -WorkingDirectory $root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $stdout -RedirectStandardError $stderr
for ($attempt = 0; $attempt -lt 40; $attempt++) {
    Start-Sleep -Milliseconds 250
    if ($process.HasExited) {
        throw "Workbench exited with code $($process.ExitCode). See $stderr"
    }
    try {
        $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 1
        if ($health.status -eq 'ok') {
            Write-Output "Started PID $($process.Id): $healthUrl"
            exit 0
        }
    } catch { }
}
throw "Workbench did not become healthy at $healthUrl. See $stderr"
