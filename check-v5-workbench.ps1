param([int]$Port = 8766)
$ErrorActionPreference = 'Stop'
$response = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 3
if ($response.status -ne 'ok' -or $response.workbench -ne '127.0.0.1') {
    throw "Unexpected workbench health response: $($response | ConvertTo-Json -Compress)"
}
Write-Output ($response | ConvertTo-Json -Compress)
