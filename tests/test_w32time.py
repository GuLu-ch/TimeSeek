"""w32time 诊断与修复测试（所有系统命令均被模拟，不会改动系统）。"""

from __future__ import annotations

import subprocess

import pytest

from timeseek import w32time


def _completed(args, code=0, out=b"", err=b""):
    return subprocess.CompletedProcess(args, code, out, err)


def _patch_run(monkeypatch, responses):
    calls: list[list[str]] = []

    def fake_run(args, *, timeout=60.0):
        calls.append(list(args))
        response = responses.get(args[0]) if args[0] not in ("sc",) or len(args) < 2 else responses.get(f"sc {args[1]}")
        if callable(response):
            response = response(args)
        return response or _completed(args)

    monkeypatch.setattr(w32time, "_run", fake_run)
    return calls


class TestReadStatus:
    def test_unregistered(self, monkeypatch):
        _patch_run(monkeypatch, {"sc query": _completed([], 1060, b"", "The specified service does not exist")})
        status = w32time.read_status()
        assert status.registered is False
        assert "未注册" in status.issues[0]
        assert status.ok is False

    def test_running_auto_ntp(self, monkeypatch):
        _patch_run(
            monkeypatch,
            {
                "sc query": _completed([], 0, b"STATE : 4 RUNNING"),
                "sc qc": _completed([], 0, b"START_TYPE : 2 AUTO_START"),
            },
        )
        monkeypatch.setattr(w32time, "_read_reg", lambda path, name: {"Type": "NTP", "NtpServer": "ntp.aliyun.com,0x8"}.get(name, ""))
        status = w32time.read_status()
        assert status.ok is True
        assert status.state == "RUNNING" and status.start_type == "AUTO"
        assert status.issues == []
        assert "运行中" in status.summary()

    def test_stopped_disabled_issues(self, monkeypatch):
        _patch_run(
            monkeypatch,
            {
                "sc query": _completed([], 0, b"STATE : 1 STOPPED"),
                "sc qc": _completed([], 0, b"START_TYPE : 4 DISABLED"),
            },
        )
        monkeypatch.setattr(w32time, "_read_reg", lambda path, name: "NoSync" if name == "Type" else "")
        status = w32time.read_status()
        assert status.ok is False
        assert any("未运行" in issue for issue in status.issues)
        assert any("已禁用" in issue for issue in status.issues)
        assert any("NoSync" in issue for issue in status.issues)

    def test_domain_nt5ds_issue(self, monkeypatch):
        _patch_run(
            monkeypatch,
            {"sc query": _completed([], 0, b"RUNNING"), "sc qc": _completed([], 0, b"AUTO_START")},
        )
        reg = {"Type": "NT5DS", "Domain": "corp.example.com"}

        def read(path, name):
            if path.endswith("Tcpip\\Parameters"):
                return reg["Domain"]
            return reg.get(name, "")

        monkeypatch.setattr(w32time, "_read_reg", read)
        status = w32time.read_status()
        assert status.domain_joined is True
        assert any("域" in issue for issue in status.issues)
        assert status.ok is True
        monkeypatch.setattr(w32time, "_read_reg", lambda path, name: "")
        assert w32time._is_domain_joined() is False


class TestRepair:
    def test_repair_full_flow(self, monkeypatch):
        state = {"running": False}

        def sc_query(args):
            return _completed(args, 0, b"RUNNING" if state["running"] else b"STOPPED")

        def net(args):
            if args[1] == "start":
                state["running"] = True
            return _completed(args, 0, b"The Windows Time service was started successfully.")

        responses = {
            "sc query": sc_query,
            "sc qc": _completed([], 0, b"AUTO_START"),
            "sc config": _completed([], 0),
            "w32tm": _completed([], 0, b"The command completed successfully."),
            "net": net,
        }
        calls = _patch_run(monkeypatch, responses)
        monkeypatch.setattr(w32time, "_read_reg", lambda path, name: {"Type": "NTP", "NtpServer": w32time.DEFAULT_PEERS}.get(name, ""))
        ok, report = w32time.repair()
        assert ok is True
        assert any("自动" in line for line in report)
        assert any("立即同步" in line for line in report)
        commands = [" ".join(c) for c in calls]
        assert any(c.startswith("sc config w32time start= auto") for c in commands)
        assert any("/manualpeerlist:" in c and "/MaxPosPhaseCorrection:86400" in c for c in commands)
        assert any(c.startswith("net start w32time") for c in commands)
        assert any(c.startswith("w32tm /resync") for c in commands)

    def test_repair_registers_missing_service(self, monkeypatch):
        state = {"running": False}

        def sc_query(args):
            return _completed(args, 0, b"RUNNING" if state["running"] else b"", 0) if state["running"] else _completed(args, 1060, b"", "does not exist")

        def net(args):
            if args[1] == "start":
                state["running"] = True
            return _completed(args, 0, b"started")

        responses = {
            "sc query": sc_query,
            "sc qc": _completed([], 0, b"AUTO_START"),
            "sc config": _completed([], 0),
            "w32tm": _completed([], 0, b"ok"),
            "net": net,
        }
        calls = _patch_run(monkeypatch, responses)
        ok, report = w32time.repair()
        assert ok is True
        assert any(c[:2] == ["w32tm", "/register"] for c in calls)

    def test_repair_config_failure_reports(self, monkeypatch):
        responses = {
            "sc query": _completed([], 0, b"RUNNING"),
            "sc qc": _completed([], 0, b"AUTO_START"),
            "sc config": _completed([], 0),
            "w32tm": _completed([], 1, b"", "Access is denied."),
            "net": _completed([], 0, b"started"),
        }
        _patch_run(monkeypatch, responses)
        ok, report = w32time.repair()
        assert ok is False
        assert any("NTP 配置失败" in line for line in report)

    def test_repair_resync_failure_is_not_fatal(self, monkeypatch):
        responses = {
            "sc query": _completed([], 0, b"RUNNING"),
            "sc qc": _completed([], 0, b"AUTO_START"),
            "sc config": _completed([], 0),
            "w32tm": _completed([], 0, b"ok"),
            "net": _completed([], 0, b"started"),
        }
        responses["w32tm"] = lambda args: _completed(args, 1, b"", "The computer did not resync") if "/resync" in args else _completed(args)
        _patch_run(monkeypatch, responses)
        ok, report = w32time.repair()
        assert ok is True
        assert any("立即同步未成功" in line for line in report)


def test_cli_flag_parsing():
    from timeseek.app import build_parser

    assert build_parser().parse_args(["--repair-w32time"]).repair_w32time is True
    assert build_parser().parse_args([]).repair_w32time is False
