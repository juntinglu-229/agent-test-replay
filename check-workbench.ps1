param([int]$Port = 8765)
$ErrorActionPreference = 'Stop'
$Response = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 3
if ($Response.status -ne 'ok') { throw "Unexpected health response: $($Response.status)" }
Write-Output "healthy: 127.0.0.1:$Port"
