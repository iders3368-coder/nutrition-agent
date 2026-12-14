from scripts.serve import Service, first_exited_required, load_user_model_environment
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
    assert os.environ['SIRIO_MODEL'] == 'deepseek-v4.1-flash-1017'
    output = capsys.readouterr().out
    assert 'SIRIO_API_KEY' not in output
    assert 'sk-' not in output


def test_testbench_static_responses_disable_browser_cache():
    assert ("Cache-Control", "no-store, max-age=0") in NO_CACHE_HEADERS
    assert ("Pragma", "no-cache") in NO_CACHE_HEADERS
