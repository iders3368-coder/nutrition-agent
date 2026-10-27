# Local Run

On Windows, start the Agent Service and testbench from the repository root:

```powershell
.\scripts\start_all.ps1
```

The launcher reuses Redis, the Agent Service, or the testbench when their expected local ports are already healthy. If Redis is not listening, it looks for the portable `redis-server.exe` in `tools/redis/redis-server.exe`, `scripts/redis-server.exe`, `%LOCALAPPDATA%/Programs/Redis/redis-server.exe`, or the `REDIS_SERVER_EXE` environment variable. It does not download Redis. Place the approved green Redis distribution at one of those locations before starting when Redis is absent.

Open `http://127.0.0.1:8000` for the Agent Service API and `http://127.0.0.1:8080` for the testbench. Stop only processes started by this launcher with:

```powershell
.\scripts\stop_all.ps1
```

Process IDs and start times are stored under `%LOCALAPPDATA%/nutrition-agent-local/processes.json`; logs are in its `logs` folder. Services that were already running are never recorded or stopped by the launcher.
