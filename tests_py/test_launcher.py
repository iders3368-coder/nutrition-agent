from scripts.serve import (
    Service,
    existing_service_url,
    find_available_port,
    first_exited_required,
    load_user_model_environment,
)
from scripts.serve_testbench import NO_CACHE_HEADERS


class FakeProcess:
    def __init__(self, code):
        self.returncode = code

    def poll(self):
        return self.returncode


def test_optional_service_exit_does_not_stop_the_launcher():
    redis = Service("redis", FakeProcess(1), 6379, required=False)
    api = Service("agent-service", FakeProcess(None), 8000)
    assert first_exited_required([redis, api]) is None


def test_required_service_exit_stops_the_launcher():
    redis = Service("redis", FakeProcess(1), 6379, required=False)
    api = Service("agent-service", FakeProcess(1), 8000)
    assert first_exited_required([redis, api]) is api


def test_launcher_reloads_current_user_model_settings_without_printing_secret(capsys, monkeypatch):
    import os
    for name in ('SIRIO_API_KEY', 'SIRIO_BASE_URL', 'SIRIO_MODEL'):
        monkeypatch.delenv(name, raising=False)
    missing = load_user_model_environment()
    assert missing == []
    assert os.environ['SIRIO_MODEL'] == 'deepseek-v4.1-flash-1214'
    output = capsys.readouterr().out
    assert 'SIRIO_API_KEY' not in output
    assert 'sk-' not in output


def test_testbench_static_responses_disable_browser_cache():
    assert ("Cache-Control", "no-store, max-age=0") in NO_CACHE_HEADERS
    assert ("Pragma", "no-cache") in NO_CACHE_HEADERS


def test_launcher_skips_a_port_that_is_already_bound():
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        port = occupied.getsockname()[1]
        assert find_available_port(port) != port


def test_launcher_does_not_treat_unrelated_service_as_existing_system(monkeypatch):
    monkeypatch.setattr("scripts.serve.read_json_url", lambda *args, **kwargs: {"status": "ok"})
    assert existing_service_url() is None


def test_launcher_recognizes_the_same_running_system(monkeypatch):
    monkeypatch.setattr(
        "scripts.serve.read_json_url",
        lambda *args, **kwargs: {"status": "ok", "bankVersion": "nutrition-profile-v4"},
    )
    monkeypatch.setattr("scripts.serve.wait_http", lambda *args, **kwargs: True)
    assert existing_service_url() == "http://127.0.0.1:8080/"


def test_testbench_accepts_launcher_api_port_override():
    from pathlib import Path

    html = Path("testbench/index.html").read_text(encoding="utf-8")
    assert 'get("api")' in html
    assert "API_PORT_OVERRIDE||localStorage.getItem" in html


def test_launcher_supports_portable_and_source_python_environments():
    from pathlib import Path

    launcher_path = Path("启动.bat")
    launcher_bytes = launcher_path.read_bytes()
    assert not launcher_bytes.startswith(b"\xef\xbb\xbf")
    assert launcher_bytes.count(b"\r\n") == launcher_bytes.count(b"\n")
    launcher = launcher_bytes.decode("utf-8")
    assert all(ord(ch) >= 32 or ch in "\r\n\t" for ch in launcher)
    for item in (
        r"runtime\python.exe",
        r".venv\Scripts\python.exe",
        r"scripts\serve.py",
        r"service\app.py",
        r"testbench\index.html",
    ):
        assert item in launcher
    assert launcher.index(r"runtime\python.exe") < launcher.index(r".venv\Scripts\python.exe")
    assert "ZIP 便携包" in launcher
    assert "源码目录" in launcher
