$ErrorActionPreference = "Stop"
$manifestPath = Join-Path $env:LOCALAPPDATA "nutrition-agent-local\processes.json"
if (-not (Test-Path $manifestPath)) {
    Write-Output "No launcher-owned processes are recorded."
    exit 0
}

$manifest = Get-Content -Raw $manifestPath | ConvertFrom-Json
$stopped = [System.Collections.Generic.List[string]]::new()
foreach ($entry in @($manifest.processes)) {
    $process = Get-Process -Id $entry.processId -ErrorAction SilentlyContinue
    if (-not $process) { continue }
    if ($process.StartTime.ToUniversalTime().Ticks -ne [long]$entry.startTimeUtcTicks) {
        Write-Warning "PID $($entry.processId) was reused; leaving it untouched."
        continue
    }
    $null = $process.CloseMainWindow()
    if (-not $process.WaitForExit(3000)) {
        Stop-Process -Id $entry.processId -ErrorAction Stop
        $null = $process.WaitForExit(5000)
    }
    $stopped.Add($entry.name)
}
Remove-Item -LiteralPath $manifestPath -Force
if ($stopped.Count -eq 0) {
    Write-Output "No launcher-owned processes were running."
} else {
    Write-Output ("Stopped: " + ($stopped -join ", "))
}
