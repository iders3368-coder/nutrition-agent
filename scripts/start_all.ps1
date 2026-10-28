$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$stateDir = Join-Path $env:LOCALAPPDATA "nutrition-agent-local"
$manifestPath = Join-Path $stateDir "processes.json"
$logDir = Join-Path $stateDir "logs"
$null = New-Item -ItemType Directory -Force -Path $logDir

function Test-LocalPort([int]$port) {
    $client = [Net.Sockets.TcpClient]::new()
    try {
        $pending = $client.BeginConnect("127.0.0.1", $port, $null, $null)
        if (-not $pending.AsyncWaitHandle.WaitOne(500)) { return $false }
        $client.EndConnect($pending)
        return $true
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Wait-Http([string]$url, [int]$seconds) {
    $until = (Get-Date).AddSeconds($seconds)
    do {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 $url
            if ($response.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Milliseconds 400
    } while ((Get-Date) -lt $until)
    return $false
}

function Start-TrackedProcess([string]$name, [string]$exe, [object]$arguments, [string]$workingDirectory) {
    $safeName = $name.ToLowerInvariant()
    $process = Start-Process -FilePath $exe -ArgumentList $arguments -WorkingDirectory $workingDirectory `
        -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logDir "$safeName.out.log") `
        -RedirectStandardError (Join-Path $logDir "$safeName.err.log")
    return [pscustomobject]@{
        name = $name
        processId = $process.Id
        startTimeUtcTicks = $process.StartTime.ToUniversalTime().Ticks
    }
}

if (Test-Path $manifestPath) {
    $previous = Get-Content -Raw $manifestPath | ConvertFrom-Json
    $stillRunning = @($previous.processes | Where-Object { Get-Process -Id $_.processId -ErrorAction SilentlyContinue })
    if ($stillRunning.Count -gt 0) {
        throw "This launcher already has running processes. Run scripts/stop_all.ps1 first."
    }
}

$started = [System.Collections.Generic.List[object]]::new()
try {
    if (-not (Test-LocalPort 6379)) {
        $redisCandidates = @(
            $env:REDIS_SERVER_EXE,
            (Join-Path $root "tools\redis\redis-server.exe"),
            (Join-Path $PSScriptRoot "redis-server.exe"),
            (Join-Path $env:USERPROFILE "tools\redis8\Redis-8.10.2-Windows-x64-msys2\redis-server.exe"),
            (Join-Path $env:LOCALAPPDATA "Programs\Redis\redis-server.exe")
        ) | Where-Object { $_ -and (Test-Path $_) }
        $redisCommand = Get-Command redis-server.exe -ErrorAction SilentlyContinue
        if ($redisCommand) { $redisCandidates += $redisCommand.Source }
        $redisExe = $redisCandidates | Select-Object -First 1
        if (-not $redisExe) {
            throw "Redis is not listening and no portable redis-server.exe was found. Set REDIS_SERVER_EXE or place the green Redis binary at tools/redis/redis-server.exe."
        }
        # Flags must match README 9.4: no RDB snapshots, no AOF, capped memory, no eviction.
        # Without --save "" Redis dumps dump.rdb into the working directory (dirty sessions
        # come back to life on the next start) and pollutes the repository.
        # Keep this file ASCII-only: Windows PowerShell 5.1 reads BOM-less .ps1 as ANSI, so
        # non-ASCII comments break the parser with a bogus MissingEndCurlyBrace error.
        # Pass the arguments as ONE single-quoted string: Start-Process -ArgumentList refuses
        # an empty string element, so @("--save", "") cannot work; the embedded "" (literal,
        # inside single quotes) is what Redis reads as "no save points".
        $redisArguments = '--port 6379 --bind 127.0.0.1 --protected-mode yes --save "" ' +
                          '--appendonly no --maxmemory 256mb --maxmemory-policy noeviction'
        $started.Add((Start-TrackedProcess "redis" $redisExe $redisArguments $root))
        $deadline = (Get-Date).AddSeconds(20)
        while (-not (Test-LocalPort 6379) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 300 }
        if (-not (Test-LocalPort 6379)) { throw "Redis failed to listen on 127.0.0.1:6379. See $logDir\redis.err.log" }
    }

    $python = Join-Path $root ".venv\Scripts\python.exe"
    if (-not (Test-Path $python)) {
        $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
        if (-not $pythonCommand) { throw "Python was not found; create the project .venv first." }
        $python = $pythonCommand.Source
    }

    if (Test-LocalPort 8000) {
        if (-not (Wait-Http "http://127.0.0.1:8000/api/health" 2)) {
            throw "Port 8000 is occupied by a service that is not this Agent Service."
        }
        Write-Warning "Port 8000 was already serving an Agent Service started elsewhere; it is reused as-is and still runs the code that was on disk when it launched. Run scripts/stop_all.ps1 first to pick up new changes."
    } else {
        $started.Add((Start-TrackedProcess "agent-service" $python @("-m", "uvicorn", "service.app:app", "--host", "127.0.0.1", "--port", "8000") $root))
        if (-not (Wait-Http "http://127.0.0.1:8000/api/health" 30)) {
            throw "Agent Service did not become healthy. See $logDir\agent-service.err.log"
        }
    }

    if (Test-LocalPort 8080) {
        try { $null = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://127.0.0.1:8080/" }
        catch { throw "Port 8080 is occupied by a service that is not serving the testbench." }
    } else {
        $started.Add((Start-TrackedProcess "testbench" $python @("-m", "http.server", "8080", "--bind", "127.0.0.1", "--directory", (Join-Path $root "testbench")) $root))
        if (-not (Wait-Http "http://127.0.0.1:8080/" 15)) {
            throw "Testbench server did not become ready. See $logDir\testbench.err.log"
        }
    }

    [pscustomobject]@{ processes = @($started) } | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 $manifestPath
    Write-Output "Agent Service: http://127.0.0.1:8000"
    Write-Output "Testbench:     http://127.0.0.1:8080"
    Write-Output "Stop:          .\scripts\stop_all.ps1"
    Write-Output "Logs:          $logDir"
} catch {
    foreach ($entry in $started) {
        $process = Get-Process -Id $entry.processId -ErrorAction SilentlyContinue
        if ($process -and $process.StartTime.ToUniversalTime().Ticks -eq [long]$entry.startTimeUtcTicks) {
            Stop-Process -Id $entry.processId -Force -ErrorAction SilentlyContinue
        }
    }
    throw
}
