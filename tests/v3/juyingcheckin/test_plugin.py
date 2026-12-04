"""聚影每日签到插件的离线流程测试。"""

import importlib.util
import sys
import types
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
PLUGIN_FILE = ROOT / "plugins.v3" / "juyingcheckin" / "__init__.py"


class FakePluginBase:
    def __init__(self):
        self.data = {}
        self.messages = []

    def save_data(self, key, value):
        self.data[key] = value

    def get_data(self, key):
        return self.data.get(key)

    def post_message(self, **kwargs):
        self.messages.append(kwargs)


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


class FakeSession:
    def __init__(self, checked_today=False):
        self.headers = {}
        self.cookies = {"csrftoken": "csrf-value"}
        self.checked_today = checked_today
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        if url.endswith("/api/app/checkin/stats/"):
            return FakeResponse({"checked_today": self.checked_today})
        return FakeResponse({})

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/api/app/login/"):
            return FakeResponse({"token": "session-token"})
        return FakeResponse({"status": "success", "message": "签到成功"})

    def close(self):
        return None


@pytest.fixture
def load_plugin(monkeypatch):
    """安装最小 MoviePilot 桩并加载签到插件。"""
    class Response:
        def __init__(self, success=True, message=None):
            self.success = success
            self.message = message

    logger = types.SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None,
                                   error=lambda *a, **k: None)
    modules = {
        "app": types.ModuleType("app"),
        "app.schemas": types.SimpleNamespace(Response=Response),
        "app.sdk": types.ModuleType("app.sdk"),
        "app.sdk.config": types.SimpleNamespace(settings=types.SimpleNamespace(TZ="Asia/Shanghai")),
        "app.sdk.logging": types.SimpleNamespace(logger=logger),
        "app.sdk.plugin": types.SimpleNamespace(_PluginBase=FakePluginBase),
    }
    modules["app"].schemas = modules["app.schemas"]
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("juyingcheckin", PLUGIN_FILE)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "juyingcheckin", module)
    spec.loader.exec_module(module)
    return module


def test_checkin_logs_in_checks_status_and_submits_once(load_plugin, monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(load_plugin.requests, "Session", lambda: session)
    plugin = load_plugin.JuYingCheckin()
    plugin.init_plugin({"username": "tester", "password": "secret", "notify": False})

    success, message = plugin.checkin()

    assert success is True
    assert message == "签到成功"
    posted_urls = [call[1] for call in session.calls if call[0] == "POST"]
    assert posted_urls == [
        "https://www.jying.top/api/app/login/",
        "https://www.jying.top/api/app/checkin/do/",
    ]
    assert session.headers["X-CSRFToken"] == "csrf-value"
    assert session.headers["X-App-User-Token"] == "session-token"
    assert plugin.data["last_result"]["success"] is True


def test_already_checked_skips_checkin_post(load_plugin, monkeypatch):
    session = FakeSession(checked_today=True)
    monkeypatch.setattr(load_plugin.requests, "Session", lambda: session)
    plugin = load_plugin.JuYingCheckin()
    plugin.init_plugin({"username": "tester", "password": "secret", "notify": False})

    success, message = plugin.checkin()

    assert success is True
    assert "已经签到" in message
    assert not any(call[0] == "POST" and call[1].endswith("/api/app/checkin/do/") for call in session.calls)


def test_daily_service_uses_configured_time(load_plugin):
    plugin = load_plugin.JuYingCheckin()
    plugin.init_plugin({"enabled": True, "username": "tester", "password": "secret", "hour": 7, "minute": 25})

    service = plugin.get_service()

    assert len(service) == 1
    assert service[0]["trigger"].timezone.zone == "Asia/Shanghai"
    assert str(service[0]["trigger"].fields[5]) == "7"
    assert str(service[0]["trigger"].fields[6]) == "25"
