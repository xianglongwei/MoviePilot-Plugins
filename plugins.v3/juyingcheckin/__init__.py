"""聚影每日签到：使用网页登录流程执行普通签到。"""

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pytz
import requests
from apscheduler.triggers.cron import CronTrigger

from app import schemas
from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase


PLUGIN_ID = "JuYingCheckin"
BASE_URL = "https://www.jying.top"


class JuYingCheckin(_PluginBase):
    """通过聚影站点网页接口，每天执行一次普通签到。"""

    plugin_name = "聚影每日签到"
    plugin_desc = "使用聚影账号密码自动进行每日普通签到，支持手动签到和签到通知。"
    plugin_icon = "https://www.jying.top/static/vue/favicon.svg"
    plugin_version = "0.1.0"
    plugin_label = "聚影,签到,每日任务"
    plugin_author = "xianglongwei"
    plugin_config_prefix = "juyingcheckin_"
    plugin_order = 61
    auth_level = 1

    _enabled = False
    _username = ""
    _password = ""
    _hour = 8
    _minute = 0
    _notify = True

    def init_plugin(self, config: Optional[dict] = None) -> None:
        self.stop_service()
        config = config or {}
        self._enabled = bool(config.get("enabled"))
        self._username = str(config.get("username") or "").strip()
        self._password = str(config.get("password") or "")
        self._hour = self._bounded_int(config.get("hour"), 8, 0, 23)
        self._minute = self._bounded_int(config.get("minute"), 0, 0, 59)
        self._notify = bool(config.get("notify", True))

    @staticmethod
    def _bounded_int(value: Any, default: int, low: int, high: int) -> int:
        try:
            return max(low, min(high, int(value)))
        except (TypeError, ValueError):
            return default

    def get_state(self) -> bool:
        return self._enabled

    def get_service(self) -> List[Dict[str, Any]]:
        if not self._enabled or not self._username or not self._password:
            return []
        try:
            trigger = CronTrigger(hour=self._hour, minute=self._minute, timezone=pytz.timezone(settings.TZ))
        except Exception as err:
            logger.error(f"聚影每日签到：无法创建定时任务：{err}")
            return []
        return [{
            "id": f"{PLUGIN_ID}Daily",
            "name": "聚影每日签到",
            "trigger": trigger,
            "func": self.checkin,
            "kwargs": {},
        }]

    def stop_service(self) -> None:
        return None

    def get_api(self) -> List[Dict[str, Any]]:
        return [{
            "path": "/checkin", "endpoint": self.api_checkin, "methods": ["POST"],
            "auth": "bear", "summary": "立即执行聚影签到", "response_model": schemas.Response,
        }]

    def api_checkin(self) -> schemas.Response:
        success, message = self.checkin()
        return schemas.Response(success=success, message=message)

    def checkin(self) -> Tuple[bool, str]:
        """按站点网页使用的登录、查状态、普通签到流程执行一次。"""
        if not self._username or not self._password:
            return self._report(False, "请先在插件配置中填写聚影用户名和密码")

        session = requests.Session()
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/checkin",
            "X-Requested-With": "XMLHttpRequest",
        })
        try:
            csrf = session.get(f"{BASE_URL}/api/csrf/", timeout=20)
            csrf.raise_for_status()
            csrf_token = session.cookies.get("csrftoken")
            if csrf_token:
                session.headers["X-CSRFToken"] = csrf_token

            login = session.post(
                f"{BASE_URL}/api/app/login/",
                json={"username": self._username, "password": self._password},
                timeout=20,
            )
            login.raise_for_status()
            login_data = login.json()
            token = login_data.get("token")
            if not token:
                return self._report(False, str(login_data.get("message") or "聚影登录失败，未返回登录凭据"))
            session.headers["X-App-User-Token"] = str(token)

            stats_response = session.get(f"{BASE_URL}/api/app/checkin/stats/", timeout=20)
            stats_response.raise_for_status()
            stats = stats_response.json()
            if stats.get("checked_today"):
                return self._report(True, "聚影今天已经签到，无需重复操作")

            result_response = session.post(f"{BASE_URL}/api/app/checkin/do/", json={}, timeout=20)
            result_response.raise_for_status()
            result = result_response.json()
            message = str(result.get("message") or "聚影签到请求已完成")
            succeeded = result.get("status") == "success" or result.get("success") is True
            if not succeeded and result.get("status") not in (None, ""):
                return self._report(False, message)
            return self._report(True, message)
        except requests.RequestException as err:
            # Keep response bodies out of logs: server errors may include account metadata.
            status = getattr(getattr(err, "response", None), "status_code", None)
            detail = f"（HTTP {status}）" if status else ""
            logger.error(f"聚影每日签到：请求失败{detail}")
            return self._report(False, f"聚影签到请求失败{detail}，请检查网络或账号状态")
        except (ValueError, TypeError) as err:
            logger.error(f"聚影每日签到：响应解析失败：{err}")
            return self._report(False, "聚影返回的数据无法识别，请稍后检查插件日志")
        except Exception as err:
            logger.error(f"聚影每日签到：执行失败：{err}")
            return self._report(False, "聚影签到执行失败，请检查插件日志")
        finally:
            session.close()

    def _report(self, success: bool, message: str) -> Tuple[bool, str]:
        result = {
            "success": success,
            "message": message,
            "time": datetime.now(pytz.timezone(settings.TZ)).strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.save_data("last_result", result)
        if self._notify:
            self.post_message(title="【聚影每日签到】" + ("成功" if success else "失败"), text=message)
        logger.info(f"聚影每日签到：{message}") if success else logger.warning(f"聚影每日签到：{message}")
        return success, message

    def get_form(self):
        return [{"component": "VForm", "content": [
            {"component": "VRow", "content": [
                {"component": "VCol", "props": {"cols": 12, "md": 3}, "content": [
                    {"component": "VSwitch", "props": {"model": "enabled", "label": "启用插件"}}]},
                {"component": "VCol", "props": {"cols": 12, "md": 3}, "content": [
                    {"component": "VSwitch", "props": {"model": "notify", "label": "发送结果通知"}}]},
                {"component": "VCol", "props": {"cols": 12, "md": 3}, "content": [
                    {"component": "VTextField", "props": {"model": "username", "label": "聚影用户名或邮箱", "autocomplete": "username"}}]},
                {"component": "VCol", "props": {"cols": 12, "md": 3}, "content": [
                    {"component": "VTextField", "props": {"model": "password", "label": "聚影密码", "type": "password", "autocomplete": "current-password"}}]},
            ]},
            {"component": "VRow", "content": [
                {"component": "VCol", "props": {"cols": 12, "md": 6}, "content": [
                    {"component": "VTextField", "props": {"model": "hour", "label": "签到小时", "type": "number", "hint": "按 MoviePilot 时区，0 到 23 点", "persistent-hint": True}}]},
                {"component": "VCol", "props": {"cols": 12, "md": 6}, "content": [
                    {"component": "VTextField", "props": {"model": "minute", "label": "签到分钟", "type": "number", "hint": "0 到 59 分钟", "persistent-hint": True}}]},
            ]},
        ]}], {"enabled": False, "username": "", "password": "", "hour": 8, "minute": 0, "notify": True}

    def get_page(self) -> List[Dict[str, Any]]:
        last = self.get_data("last_result") or {}
        page: List[Dict[str, Any]] = [{
            "component": "VBtn", "props": {"color": "primary", "class": "mb-3"},
            "text": "立即签到", "events": {"click": {"api": f"plugin/{PLUGIN_ID}/checkin", "method": "post"}},
        }]
        if last:
            page.append({"component": "VAlert", "props": {
                "type": "success" if last.get("success") else "error",
                "variant": "tonal",
                "text": f"最近执行：{last.get('time', '')} · {last.get('message', '')}",
            }})
        else:
            page.append({"component": "VAlert", "props": {
                "type": "info", "variant": "tonal", "text": "尚无执行记录。请先配置账号密码并启用插件。"
            }})
        return page
