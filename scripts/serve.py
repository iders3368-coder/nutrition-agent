"""一键启动：前台托管 API + 前端 testbench，Ctrl+C 全部停止。

双击 启动.bat 调用的就是本文件。也可以用 python scripts/serve.py 直接跑。

设计约束：
- 三个服务都用 CREATE_NEW_PROCESS_GROUP 启动，Ctrl+C 只给到本脚本，
  由这里统一 terminate，避免半停不停。
- 正式评测的档案在本地 SQLite，Redis 只是旧会话兼容缓存：找不到 redis-server
  就跳过，不影响启动。
- 本脚本必须活到用户按 Ctrl+C；退出前一定把子进程收干净。
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / ".nutrition-agent-workspaces" / "launcher-logs"
DEFAULT_API_PORT = 8000
DEFAULT_WEB_PORT = 8080
PORT_ATTEMPTS = 100
MODEL_ENV_NAMES = ("SIRIO_API_KEY", "SIRIO_BASE_URL", "SIRIO_MODEL")
WINDOW_TITLE = "营养评估服务 · Ctrl+C 停止"

CREATE_NEW_PROCESS_GROUP = 0x00000200


def say(message: str = "") -> None:
    print(message, flush=True)


def set_window_title(title: str) -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetConsoleTitleW(title)
    except Exception:
        pass


def install_interrupt_handlers() -> None:
    """Ctrl+C 走 SIGINT；Ctrl+Break 是 SIGBREAK，不接管会直接杀进程、留下子服务。"""
    if os.name != "nt":
        return
    try:
        import signal

        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    except Exception:
        pass


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def find_available_port(preferred: int, excluded: set[int] | None = None) -> int:
    """Return the first local TCP port that can actually be bound."""
    excluded = excluded or set()
    for port in range(preferred, min(preferred + PORT_ATTEMPTS, 65536)):
        if port in excluded:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise RuntimeError(f"从 {preferred} 起没有找到可用端口")


def read_json_url(url: str, timeout: float = 1.5) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            if response.status != 200:
                return None
            value = json.loads(response.read().decode("utf-8", "replace"))
        return value if isinstance(value, dict) else None
    except Exception:
        return None


def existing_service_url(
    api_port: int = DEFAULT_API_PORT, web_port: int = DEFAULT_WEB_PORT
) -> str | None:
    """Detect a previously launched copy of this system, not an unrelated port user."""
    health = read_json_url(f"http://127.0.0.1:{api_port}/api/health")
    if not health or health.get("status") != "ok" or health.get("bankVersion") != "nutrition-profile-v4":
        return None
    if not wait_http(f"http://127.0.0.1:{web_port}/", 1, 'id="profileLibraryPanel"'):
        return None
    return f"http://127.0.0.1:{web_port}/"


def wait_http(url: str, seconds: float, marker: str = "") -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                body = response.read().decode("utf-8", "replace")
            if response.status == 200 and (not marker or marker in body):
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def find_python() -> Path:
    candidate = ROOT / ".venv" / "Scripts" / "python.exe"
    if candidate.exists():
        return candidate
    return Path(sys.executable)


def find_redis() -> Path | None:
    candidates = [
        os.environ.get("REDIS_SERVER_EXE"),
        str(ROOT / "tools" / "redis" / "redis-server.exe"),
        str(ROOT / "scripts" / "redis-server.exe"),
        str(Path(os.environ.get("USERPROFILE", "")) / "tools" / "redis8" /
            "Redis-8.10.2-Windows-x64-msys2" / "redis-server.exe"),
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Redis" / "redis-server.exe"),
        shutil.which("redis-server.exe"),
        shutil.which("redis-server"),
    ]
    for item in candidates:
        if item and Path(item).is_file():
            return Path(item)
    return None


def load_bundled_model_environment() -> None:
    """Load model settings shipped with a portable package."""
    config_path = ROOT / "config" / "model.env"
    if not config_path.is_file():
        return
    for raw_line in config_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if name in MODEL_ENV_NAMES and value:
            os.environ[name] = value


def load_user_model_environment() -> list[str]:
    """Load user-scope settings, then let bundled portable settings win."""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                for name in MODEL_ENV_NAMES:
                    try:
                        value, _ = winreg.QueryValueEx(key, name)
                    except FileNotFoundError:
                        continue
                    if isinstance(value, str) and value:
                        os.environ[name] = value
        except OSError as exc:
            say(f"模型用户环境读取失败：{exc}")
    load_bundled_model_environment()
    return [name for name in MODEL_ENV_NAMES if not os.environ.get(name)]


class Service:
    def __init__(self, name: str, process: subprocess.Popen, port: int, required: bool = True):
        self.name = name
        self.process = process
        self.port = port
        self.required = required

    def alive(self) -> bool:
        return self.process.poll() is None


def start(name: str, command: list[str], port: int, required: bool = True) -> Service:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(LOG_DIR / f"{name}.out.log", "w", encoding="utf-8", errors="replace")
    err = open(LOG_DIR / f"{name}.err.log", "w", encoding="utf-8", errors="replace")
    process = subprocess.Popen(
        command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
        stdout=out, stderr=err, creationflags=CREATE_NEW_PROCESS_GROUP,
    )
    return Service(name, process, port, required)


def first_exited_required(services: list["Service"]) -> "Service | None":
    """只有必须常驻的服务（API、前端）退出才需要整体停止。"""
    for service in services:
        if service.required and not service.alive():
            return service
    return None


def stop_all(services: list[Service]) -> None:
    for service in services:
        if not service.alive():
            continue
        say(f"  停止 {service.name} …")
        service.process.terminate()
    deadline = time.time() + 8
    for service in services:
        while service.alive() and time.time() < deadline:
            time.sleep(0.1)
        if service.alive():
            service.process.kill()
    for service in services:
        try:
            service.process.wait(timeout=5)
        except Exception:
            pass
    for service in services:
        until = time.time() + 8
        while port_open(service.port) and time.time() < until:
            time.sleep(0.2)


def tail(path: Path, lines: int = 8) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


def main() -> int:
    install_interrupt_handlers()
    set_window_title(WINDOW_TITLE)
    say("=" * 58)
    say(" 营养评估服务 · 一键启动（按 Ctrl+C 停止全部）")
    say("=" * 58)
    missing_model_settings = load_user_model_environment()
    if missing_model_settings:
        say("模型配置缺少：" + "、".join(missing_model_settings) + "；自由文本理解不可用。")
    else:
        say("模型配置已加载：" + os.environ["SIRIO_MODEL"] + "（仅表示参数已读入，网关调用仍需单独成功）")

    existing_url = existing_service_url()
    if existing_url:
        say("检测到本系统已经在运行，直接打开现有页面。")
        say("  现有页面: " + existing_url)
        if os.environ.get("NO_BROWSER") != "1":
            webbrowser.open(existing_url)
        return 0

    api_port = find_available_port(DEFAULT_API_PORT)
    web_port = find_available_port(DEFAULT_WEB_PORT, excluded={api_port})
    if api_port != DEFAULT_API_PORT:
        say(f"端口 {DEFAULT_API_PORT} 已被其他程序占用，API 自动改用 {api_port}。")
    if web_port != DEFAULT_WEB_PORT:
        say(f"端口 {DEFAULT_WEB_PORT} 已被其他程序占用，前端自动改用 {web_port}。")
    api_base = f"http://127.0.0.1:{api_port}"
    api_url = api_base + "/api/health"

    python = find_python()
    say(f"Python: {python}")

    services: list[Service] = []
    try:
        redis_exe = find_redis()
        if port_open(6379):
            say("Redis: 6379 已有实例在跑，直接复用（仅作旧会话缓存）")
        elif not redis_exe:
            say("Redis: 未找到 redis-server，跳过（正式评测不依赖 Redis）")
        else:
            redis_service = start("redis", [
                str(redis_exe), "--port", "6379", "--bind", "127.0.0.1",
                "--protected-mode", "yes", "--save", "", "--appendonly", "no",
                "--maxmemory", "256mb", "--maxmemory-policy", "noeviction",
            ], 6379, required=False)
            until = time.time() + 10
            while not port_open(6379) and time.time() < until:
                if redis_service.process.poll() is not None:
                    break  # 进程已退出，不必等满 10 秒
                time.sleep(0.2)
            if port_open(6379):
                services.append(redis_service)
                say("Redis: 已启动（仅作旧会话缓存）")
            else:
                # Redis 只服务旧会话兼容，起不来不影响正式评测，不进入托管列表。
                redis_service.process.terminate()
                say("Redis: 启动失败，继续（正式评测不依赖）")
                detail = tail(LOG_DIR / "redis.out.log", 3) or tail(LOG_DIR / "redis.err.log", 3)
                if detail:
                    say("  " + detail.replace("\n", "\n  "))

        services.append(start("agent-service", [
            str(python), "-m", "uvicorn", "service.app:app",
            "--host", "127.0.0.1", "--port", str(api_port),
        ], api_port))
        say("API: 启动中 …")
        if not wait_http(api_url, 60, '"status":"ok"'):
            say("API 没有起来。最后几行日志：")
            say(tail(LOG_DIR / "agent-service.err.log"))
            return 1
        say(f"API: {api_base} 就绪")

        services.append(start("testbench", [
            str(python), str(ROOT / "scripts" / "serve_testbench.py"),
            "--bind", "127.0.0.1", "--port", str(web_port), "--directory", "testbench",
        ], web_port))
        query = urlencode({
            "v": str((ROOT / "testbench" / "index.html").stat().st_mtime_ns),
            "api": api_base,
        })
        frontend_url = f"http://127.0.0.1:{web_port}/?{query}"
        if not wait_http(frontend_url, 20, 'id="profileLibraryPanel"'):
            say("前端没有起来。最后几行日志：")
            say(tail(LOG_DIR / "testbench.err.log"))
            return 1

        say("")
        say("  前端: " + frontend_url)
        say("  接口: " + api_url)
        say("  日志: " + str(LOG_DIR))
        say("")
        say("服务运行中。按 Ctrl+C 停止全部，然后回车关闭窗口。")

        if os.environ.get("NO_BROWSER") != "1":
            try:
                webbrowser.open(frontend_url)
            except Exception:
                pass

        while True:
            exited = first_exited_required(services)
            if exited is not None:
                say(f"{exited.name} 已退出（code={exited.process.returncode}），全部停止。")
                say(tail(LOG_DIR / f"{exited.name}.err.log"))
                return 1
            time.sleep(0.5)
    except KeyboardInterrupt:
        say("")
        say("收到 Ctrl+C，正在停止 …")
        return 0
    finally:
        stop_all(services)
        if services:
            say("已停止：端口 " + " / ".join(str(s.port) for s in services) + " 已释放。")


if __name__ == "__main__":
    try:
        code = main()
    except Exception:
        traceback.print_exc()
        code = 1
    try:
        input("按回车关闭窗口 …")
    except (EOFError, KeyboardInterrupt):
        pass
    sys.exit(code)
