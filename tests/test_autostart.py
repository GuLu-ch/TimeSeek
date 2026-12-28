"""开机自启管理测试：任务计划 XML、启动命令与高层流程（不修改真实系统）。"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from timeseek import autostart
from timeseek.autostart import (
    MODE_RUN,
    MODE_TASK,
    TASK_NAME,
    AutostartStatus,
)

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def _text(root: ET.Element, path: str) -> str | None:
    node = root.find(path, NS)
    return node.text if node is not None else None


class TestTaskXml:
    def test_generates_valid_logon_highest_privilege_task(self):
        xml_text = autostart.build_task_xml(
            r"C:\Program Files\TimeSeek\TimeSeek.exe",
            "--minimized",
            r"C:\Program Files\TimeSeek",
            user=r"PC\alice",
        )
        root = ET.fromstring(xml_text)
        assert root.tag == "{http://schemas.microsoft.com/windows/2004/02/mit/task}Task"
        assert root.get("version") == "1.2"
        assert _text(root, "t:RegistrationInfo/t:URI") == r"\TimeSeek"
        assert "开机自启" in (_text(root, "t:RegistrationInfo/t:Description") or "")

        trigger = root.find("t:Triggers/t:LogonTrigger", NS)
        assert trigger is not None
        assert _text(root, "t:Triggers/t:LogonTrigger/t:Enabled") == "true"
        assert _text(root, "t:Triggers/t:LogonTrigger/t:UserId") == r"PC\alice"
        assert _text(root, "t:Triggers/t:LogonTrigger/t:Delay") == "PT10S"

        assert _text(root, "t:Principals/t:Principal/t:UserId") == r"PC\alice"
        assert _text(root, "t:Principals/t:Principal/t:LogonType") == "InteractiveToken"
        assert _text(root, "t:Principals/t:Principal/t:RunLevel") == "HighestAvailable"

        # 电池供电也要运行、不因切到电池而停止、无执行时长限制
        assert _text(root, "t:Settings/t:DisallowStartIfOnBatteries") == "false"
        assert _text(root, "t:Settings/t:StopIfGoingOnBatteries") == "false"
        assert _text(root, "t:Settings/t:ExecutionTimeLimit") == "PT0S"
        assert _text(root, "t:Settings/t:MultipleInstancesPolicy") == "IgnoreNew"
        assert _text(root, "t:Settings/t:Enabled") == "true"

        exec_node = root.find("t:Actions/t:Exec", NS)
        assert exec_node is not None
        assert _text(root, "t:Actions/t:Exec/t:Command") == r"C:\Program Files\TimeSeek\TimeSeek.exe"
        assert _text(root, "t:Actions/t:Exec/t:Arguments") == "--minimized"
        assert _text(root, "t:Actions/t:Exec/t:WorkingDirectory") == r"C:\Program Files\TimeSeek"

    def test_xml_escaping(self):
        command = r'C:\A&B\<TimeSeek>"x".exe'
        working = r"C:\Work & Play\<dir>"
        user = r"DOM\a&b<c"
        xml_text = autostart.build_task_xml(command, '--config "a&b.json"', working, user=user)
        root = ET.fromstring(xml_text)
        assert _text(root, "t:Actions/t:Exec/t:Command") == command
        assert _text(root, "t:Actions/t:Exec/t:Arguments") == '--config "a&b.json"'
        assert _text(root, "t:Actions/t:Exec/t:WorkingDirectory") == working
        assert _text(root, "t:Principals/t:Principal/t:UserId") == user
        # 确保原文中确实进行了转义
        assert "&amp;" in xml_text and "&lt;" in xml_text

    def test_optional_working_directory_and_delay(self):
        xml_text = autostart.build_task_xml("time.exe", "--minimized", None, user="u", delay_seconds=0)
        root = ET.fromstring(xml_text)
        assert root.find("t:Actions/t:Exec/t:WorkingDirectory", NS) is None
        assert root.find("t:Triggers/t:LogonTrigger/t:Delay", NS) is None

    def test_custom_delay(self):
        xml_text = autostart.build_task_xml("time.exe", "--minimized", "C:\\", user="u", delay_seconds=25)
        root = ET.fromstring(xml_text)
        assert _text(root, "t:Triggers/t:LogonTrigger/t:Delay") == "PT25S"

    def test_default_user_from_environment(self, monkeypatch):
        monkeypatch.setenv("USERDOMAIN", "TESTPC")
        monkeypatch.setenv("USERNAME", "bob")
        root = ET.fromstring(autostart.build_task_xml("time.exe"))
        assert _text(root, "t:Principals/t:Principal/t:UserId") == r"TESTPC\bob"

    def test_default_user_without_domain(self, monkeypatch):
        monkeypatch.delenv("USERDOMAIN", raising=False)
        monkeypatch.setenv("USERNAME", "bob")
        root = ET.fromstring(autostart.build_task_xml("time.exe"))
        assert _text(root, "t:Principals/t:Principal/t:UserId") == "bob"


class TestLaunchSpec:
    def test_frozen_mode(self, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Apps\TimeSeek.exe")
        file, args, cwd = autostart.launch_spec()
        assert file == r"C:\Apps\TimeSeek.exe"
        assert args == "--minimized"
        assert cwd == r"C:\Apps"

    def test_source_mode(self, monkeypatch):
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Python\python.exe")
        file, args, cwd = autostart.launch_spec()
        assert file == r"C:\Python\python.exe"
        assert args == "-m timeseek --minimized"
        assert cwd is not None
        assert Path(cwd).is_dir()
        assert (Path(cwd) / "timeseek" / "__init__.py").exists()

    def test_run_command_quotes_executable(self, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Program Files\TimeSeek\TimeSeek.exe")
        assert autostart.run_command() == r'"C:\Program Files\TimeSeek\TimeSeek.exe" --minimized'


class TestStatus:
    def test_labels(self):
        assert "未启用" in AutostartStatus(False).label
        assert "任务计划" in AutostartStatus(True, MODE_TASK).label
        assert "注册表" in AutostartStatus(True, MODE_RUN).label
        assert AutostartStatus(True, MODE_RUN).enabled is True

    def test_task_takes_precedence(self, monkeypatch):
        monkeypatch.setattr(autostart, "task_exists", lambda: True)
        monkeypatch.setattr(autostart, "run_entry", lambda: '"C:\\x.exe" --minimized')
        status = autostart.status()
        assert (status.enabled, status.mode) == (True, MODE_TASK)

    def test_run_entry_mode(self, monkeypatch):
        monkeypatch.setattr(autostart, "task_exists", lambda: False)
        monkeypatch.setattr(autostart, "run_entry", lambda: '"C:\\x.exe" --minimized')
        status = autostart.status()
        assert (status.enabled, status.mode) == (True, MODE_RUN)

    def test_disabled(self, monkeypatch):
        monkeypatch.setattr(autostart, "task_exists", lambda: False)
        monkeypatch.setattr(autostart, "run_entry", lambda: None)
        status = autostart.status()
        assert (status.enabled, status.mode) == (False, "")

    def test_real_read_only_queries_do_not_raise(self):
        assert isinstance(autostart.task_exists(), bool)
        assert autostart.run_entry() is None or isinstance(autostart.run_entry(), str)


class TestCliHelper:
    def test_enable_success_cleans_run_entry(self, monkeypatch):
        monkeypatch.setattr(autostart, "enable_task", lambda: (True, ""))
        calls: list[bool] = []
        monkeypatch.setattr(autostart, "set_run_entry", lambda enabled, command=None: calls.append(enabled) or True)
        assert autostart.cli(True) == 0
        assert calls == [False]

    def test_enable_failure(self, monkeypatch):
        monkeypatch.setattr(autostart, "enable_task", lambda: (False, "拒绝访问"))
        calls: list[bool] = []
        monkeypatch.setattr(autostart, "set_run_entry", lambda enabled, command=None: calls.append(enabled) or True)
        assert autostart.cli(True) == 1
        assert calls == []

    def test_disable_success(self, monkeypatch):
        monkeypatch.setattr(autostart, "disable_task", lambda: (True, ""))
        calls: list[bool] = []
        monkeypatch.setattr(autostart, "set_run_entry", lambda enabled, command=None: calls.append(enabled) or True)
        assert autostart.cli(False) == 0
        assert calls == [False]

    def test_disable_failure_still_cleans_run_entry(self, monkeypatch):
        monkeypatch.setattr(autostart, "disable_task", lambda: (False, "拒绝访问"))
        calls: list[bool] = []
        monkeypatch.setattr(autostart, "set_run_entry", lambda enabled, command=None: calls.append(enabled) or True)
        assert autostart.cli(False) == 1
        assert calls == [False]


class TestApply:
    """app.autostart.apply() 的分支逻辑（全部 mock 系统调用）。"""

    def _patch(self, monkeypatch, *, admin, task_seq=(False,), elevation=None, set_run_ok=True, enable_task=(True, ""), disable_task=(True, "")):
        state = {
            "task": None,
            "run_set_calls": [],
            "elevated_calls": [],
            "enable_calls": 0,
            "disable_calls": 0,
        }
        seq = list(task_seq)

        def fake_task_exists():
            # 先按 seq 返回预设值；耗尽后反映 mock 维护的真实任务状态
            if seq:
                return seq.pop(0)
            return bool(state["task"])

        def fake_enable_task():
            state["enable_calls"] += 1
            if enable_task[0]:
                state["task"] = True
            return enable_task

        def fake_disable_task():
            state["disable_calls"] += 1
            if disable_task[0]:
                state["task"] = False
            return disable_task

        def fake_set_run(enabled, command=None):
            state["run_set_calls"].append(enabled)
            return set_run_ok

        def fake_run_elevated(args, wait=False, timeout_ms=60000):
            state["elevated_calls"].append((list(args), wait))
            if elevation is None:
                return False, None, "未配置"
            launched, code, err = elevation
            if launched and code == 0:
                if "on" in args:
                    state["task"] = True
                else:
                    state["task"] = False
            return elevation

        monkeypatch.setattr(autostart, "task_exists", fake_task_exists)
        monkeypatch.setattr(autostart, "enable_task", fake_enable_task)
        monkeypatch.setattr(autostart, "disable_task", fake_disable_task)
        monkeypatch.setattr(autostart, "set_run_entry", fake_set_run)
        monkeypatch.setattr(autostart.timeutil, "is_admin", lambda: admin)
        monkeypatch.setattr(autostart.timeutil, "run_elevated", fake_run_elevated)
        return state

    # ---- 启用 ----
    def test_admin_enable_creates_task_and_clears_run(self, monkeypatch):
        state = self._patch(monkeypatch, admin=True, task_seq=[True])
        ok, message = autostart.apply(True)
        assert ok is True
        assert "最高权限" in message
        assert state["enable_calls"] == 1
        assert state["run_set_calls"] == [False]
        assert state["elevated_calls"] == []

    def test_admin_enable_failure(self, monkeypatch):
        state = self._patch(monkeypatch, admin=True, task_seq=[False], enable_task=(False, "拒绝访问"))
        ok, message = autostart.apply(True)
        assert ok is False
        assert "失败" in message
        assert state["enable_calls"] == 1

    def test_non_admin_enable_uses_elevation(self, monkeypatch):
        state = self._patch(monkeypatch, admin=False, elevation=(True, 0, ""), task_seq=[])
        ok, message = autostart.apply(True)
        assert ok is True
        assert "最高权限" in message
        assert state["elevated_calls"] == [(["--autostart", "on"], True)]
        assert state["run_set_calls"] == []

    def test_non_admin_enable_falls_back_to_run_when_elevation_cancelled(self, monkeypatch):
        state = self._patch(monkeypatch, admin=False, elevation=(False, None, "用户取消了管理员授权"), task_seq=[])
        ok, message = autostart.apply(True)
        assert ok is True
        assert "普通权限" in message
        assert state["run_set_calls"] == [True]
        assert state["elevated_calls"] == [(["--autostart", "on"], True)]

    def test_non_admin_enable_fallback_failure(self, monkeypatch):
        self._patch(monkeypatch, admin=False, elevation=(False, None, "取消"), task_seq=[False], set_run_ok=False)
        ok, message = autostart.apply(True)
        assert ok is False
        assert "注册表" in message

    def test_non_admin_enable_elevation_failure_does_not_fall_back(self, monkeypatch):
        state = self._patch(monkeypatch, admin=False, elevation=(True, 1, ""), task_seq=[])
        ok, message = autostart.apply(True)
        assert ok is False
        assert "失败" in message
        assert state["run_set_calls"] == []

    def test_non_admin_enable_without_elevation_permission_uses_run(self, monkeypatch):
        state = self._patch(monkeypatch, admin=False, task_seq=[])
        ok, message = autostart.apply(True, allow_elevation=False)
        assert ok is True
        assert state["elevated_calls"] == []
        assert state["run_set_calls"] == [True]

    # ---- 禁用 ----
    def test_admin_disable_removes_task(self, monkeypatch):
        state = self._patch(monkeypatch, admin=True, task_seq=[True])
        ok, message = autostart.apply(False)
        assert ok is True
        assert "已关闭" in message
        assert state["disable_calls"] == 1
        assert state["run_set_calls"] == [False]
        assert state["elevated_calls"] == []

    def test_admin_disable_failure(self, monkeypatch):
        self._patch(monkeypatch, admin=True, task_seq=[True], disable_task=(False, "拒绝访问"))
        ok, message = autostart.apply(False)
        assert ok is False
        assert "拒绝访问" in message

    def test_non_admin_disable_uses_elevation(self, monkeypatch):
        state = self._patch(monkeypatch, admin=False, elevation=(True, 0, ""), task_seq=[True])
        ok, message = autostart.apply(False)
        assert ok is True
        assert state["elevated_calls"] == [(["--autostart", "off"], True)]
        assert state["run_set_calls"] == [False]

    def test_non_admin_disable_elevation_cancelled(self, monkeypatch):
        state = self._patch(monkeypatch, admin=False, elevation=(False, None, "用户取消了管理员授权"), task_seq=[True])
        ok, message = autostart.apply(False)
        assert ok is False
        assert "管理员权限" in message
        assert state["run_set_calls"] == []

    def test_non_admin_disable_without_elevation(self, monkeypatch):
        state = self._patch(monkeypatch, admin=False, task_seq=[True])
        ok, message = autostart.apply(False, allow_elevation=False)
        assert ok is False
        assert "管理员权限" in message
        assert state["elevated_calls"] == []
        assert state["disable_calls"] == 0

    def test_disable_only_run_entry(self, monkeypatch):
        state = self._patch(monkeypatch, admin=False, task_seq=[False])
        ok, message = autostart.apply(False)
        assert ok is True
        assert state["run_set_calls"] == [False]
        assert state["elevated_calls"] == []

    def test_disable_run_entry_failure(self, monkeypatch):
        state = self._patch(monkeypatch, admin=False, task_seq=[False], set_run_ok=False)
        ok, message = autostart.apply(False)
        assert ok is False
        assert state["run_set_calls"] == [False]


class TestTaskConstants:
    def test_names(self):
        assert TASK_NAME == "TimeSeek"
        assert autostart.RUN_VALUE_NAME == "TimeSeek"
