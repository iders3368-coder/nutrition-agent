$ErrorActionPreference = "Stop"
$manifestPath = Join-Path $env:LOCALAPPDATA "nutrition-agent-local\processes.json"
if (-not (Test-Path $manifestPath)) {
    Write-Output "No launcher-owned processes are recorded."
    exit 0
}

$manifest = Get-Content -Raw $manifestPath | ConvertFrom-Json

function Get-ProcessTree([int]$rootId) {
    # The tracked PID is the venv redirector shim; the process that actually
    # owns the listening port is its child. Stopping only the recorded PID
    # leaves the child running, and the next start_all.ps1 then silently
    # reuses that stale service instead of launching the current code.
    $parents = [System.Collections.Generic.List[int]]::new()
    $parents.Add($rootId)
    $tree = [System.Collections.Generic.List[object]]::new()
    for ($depth = 0; $depth -lt 10 -and $parents.Count -gt 0; $depth++) {
        $filter = ($parents | ForEach-Object { "ParentProcessId=$_" }) -join " or "
        $children = @(Get-CimInstance Win32_Process -Filter $filter -ErrorAction SilentlyContinue)
        if ($children.Count -eq 0) { break }
        $tree.AddRange([object[]]$children)
        $parents = [System.Collections.Generic.List[int]]::new()
        foreach ($child in $children) { $parents.Add([int]$child.ProcessId) }
    }
    return @($tree)
}

$stopped = [System.Collections.Generic.List[string]]::new()
foreach ($entry in @($manifest.processes)) {
    $process = Get-Process -Id $entry.processId -ErrorAction SilentlyContinue
    if (-not $process) { continue }
    if ($process.StartTime.ToUniversalTime().Ticks -ne [long]$entry.startTimeUtcTicks) {
        Write-Warning "PID $($entry.processId) was reused; leaving it untouched."
        continue
    }
    foreach ($descendant in (Get-ProcessTree ([int]$entry.processId) | Sort-Object ProcessId -Descending)) {
        $child = Get-Process -Id $descendant.ProcessId -ErrorAction SilentlyContinue
        if (-not $child) { continue }
        Stop-Process -Id $child.Id -Force -ErrorAction SilentlyContinue
        $null = $child.WaitForExit(5000)
        $stopped.Add("$($entry.name):child-$($descendant.Name)")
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
