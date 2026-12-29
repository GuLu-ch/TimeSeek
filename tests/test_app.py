"""应用控制器（Application）、RunResult 与命令行入口测试（不弹窗、不改系统时间）。"""

from __future__ import annotations

import logging
import queue
import threading
import time

import pytest

from timeseek import app as app_module
from timeseek import autostart
from timeseek.app import Application, RunResult
from timeseek.config import Config, ConfigStore, SourceConfig
from timeseek.syncer import COLLECT_WINDOW_ERROR, SourceResult, SyncOutcome
from timeseek.timeutil import TimeSetError

GOOD_SOURCE = SourceResult(
    host="ntp.aliyun.com", port=123, ok=True, offset=0.052, delay=0.02, stratum=2, attempts=1
)


def make_outcome(
    *,
    success: bool = True,
    best: SourceResult | None = None,
    results: list[SourceResult] | None = None,
    rounds_used: int = 1,
    elapsed: float = 0.4,
    error: str | None = None,
) -> SyncOutcome:
    if success and best is None and results is None:
        best = GOOD_SOURCE
    if results is None:
        results = [best] if best is not None else []
    return SyncOutcome(
        success=success,
        best=best if success else None,
        results=results,
        rounds_used=rounds_used,
        elapsed=elapsed,
        error=error,
    )


def make_result(outcome: SyncOutcome | None = None, **overrides) -> RunResult:
    data = dict(
        outcome=outcome or make_outcome(),
        trigger="manual",
        applied=True,
        dry_run=False,
        admin=True,
        error=None,
        finished_at=1_700_000_000.0,
        target_time=1_700_000_000.052,
    )
    data.update(overrides)
    return RunResult(**data)


# ---------------------------------------------------------------------------
# RunResult 展示文本
# ---------------------------------------------------------------------------


class TestRunResultTexts:
    def test_applied(self):
        result = make_result()
        assert result.ok is True
        assert result.tray_summary() == "已校准 +52.0 ms"
        assert "时间已校准" in result.headline()
        assert "+52.0 ms" in result.headline()
        detail = result.detail()
        assert "ntp.aliyun.com" in detail
        assert "20.0 ms" in detail
        assert "第 1 轮成功" in detail
        assert "400 ms" in detail
        title, message = result.notification()
        assert "时间已校准" in title
        assert "修正 +52.0 ms" in message
        assert result.trigger_label() == "手动"

    def test_dry_run_measure_only(self):
        result = make_result(applied=False, dry_run=True, admin=False)
        assert result.ok is True
        assert "模拟" in result.tray_summary()
        assert "模拟模式" in result.headline()
        title, message = result.notification()
        assert "模拟" in title
        assert "本机偏差 +52.0 ms" in message

    def test_detected_but_not_applied(self):
        result = make_result(
            applied=False, admin=False, error="需要管理员权限才能修改系统时间"
        )
        assert result.ok is False
        assert "未修改时间" in result.tray_summary()
        assert "但未能修改系统时间" in result.headline()
        assert "需要管理员权限" in result.detail()
        title, message = result.notification()
        assert "未修改时间" in title
        assert "需要管理员权限" in message

    def test_network_failure(self):
        failed = SourceResult(host="ntp.aliyun.com", error="请求超时", attempts=2)
        outcome = make_outcome(success=False, best=None, results=[failed], rounds_used=2, error="全部失败")
        result = make_result(outcome=outcome, applied=False, error="全部失败")
        assert result.ok is False
        assert result.tray_summary() == "同步失败：全部失败"
        assert "同步失败" in result.headline()
        assert "2 轮" in result.detail()
        title, message = result.notification()
        assert "同步失败" in title
        assert message == "全部失败"
        assert result.best is None

    def test_trigger_labels(self):
        labels = {
            trigger: make_result(trigger=trigger).trigger_label()
            for trigger in ("manual", "tray", "schedule", "startup", "weird")
        }
        assert labels == {
            "manual": "手动",
            "tray": "托盘",
            "schedule": "定时",
            "startup": "启动",
            "weird": "weird",
        }


# ---------------------------------------------------------------------------
# Application 夹具
# ---------------------------------------------------------------------------


@pytest.fixture
def app(tmp_path):
    application = Application(config_path=tmp_path / "config.json", logs_ready=True)
    yield application
    application.scheduler.stop()


def drain_events(target: Application, until_kind: str | None = None, timeout: float = 3.0) -> list[tuple]:
    events: list[tuple] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            item = target.events.get(timeout=0.05)
        except queue.Empty:
            if until_kind is None and events:
                break
            continue
        events.append(item)
        if until_kind is not None and item[0] == until_kind:
            break
    return events


class TestFinalizeSync:
    def test_admin_applies_time(self, app, monkeypatch):
        monkeypatch.setattr(app_module, "is_admin", lambda: True)
        calls: list[float] = []
        monkeypatch.setattr(app_module, "set_system_time", lambda ts: calls.append(ts))
        before = time.time()
        result = app._finalize_sync(Config(), make_outcome(), "manual")
        assert result.applied is True
        assert result.error is None
        assert result.ok is True
        assert result.admin is True
        assert result.target_time is not None
        assert len(calls) == 1
        assert calls[0] == result.target_time
        assert before + 0.052 - 0.01 <= calls[0] <= time.time() + 0.052 + 0.01

    def test_non_admin_does_not_apply(self, app, monkeypatch):
        monkeypatch.setattr(app_module, "is_admin", lambda: False)

        def forbidden(_ts):
            raise AssertionError("非管理员不应调用 set_system_time")

        monkeypatch.setattr(app_module, "set_system_time", forbidden)
        result = app._finalize_sync(Config(), make_outcome(), "manual")
        assert result.applied is False
        assert result.admin is False
        assert result.ok is False
        assert result.target_time is None
        assert "管理员权限" in result.error

    def test_dry_run_never_touches_system_time(self, app, monkeypatch):
        monkeypatch.setattr(app_module, "is_admin", lambda: True)

        def forbidden(_ts):
            raise AssertionError("模拟模式不应调用 set_system_time")

        monkeypatch.setattr(app_module, "set_system_time", forbidden)
        cfg = Config(dry_run=True)
        result = app._finalize_sync(cfg, make_outcome(), "manual")
        assert result.applied is False
        assert result.dry_run is True
        assert result.error is None
        assert result.ok is True

    def test_time_set_error_is_reported(self, app, monkeypatch):
        monkeypatch.setattr(app_module, "is_admin", lambda: True)

        def failing(_ts):
            raise TimeSetError("拒绝访问（错误码 5）")

        monkeypatch.setattr(app_module, "set_system_time", failing)
        result = app._finalize_sync(Config(), make_outcome(), "manual")
        assert result.applied is False
        assert result.ok is False
        assert "拒绝访问" in result.error
        assert "但未能修改系统时间" in result.headline()
        assert "拒绝访问" in result.detail()

    def test_failed_outcome_keeps_error(self, app, monkeypatch):
        monkeypatch.setattr(app_module, "is_admin", lambda: True)
        failed = SourceResult(
            host="ntp.aliyun.com", ok=False, error="请求超时", attempts=2
        )
        partial = SourceResult(
            host="ntp.tencent.com",
            ok=False,
            error=COLLECT_WINDOW_ERROR,
            attempts=2,
        )
        outcome = make_outcome(
            success=False, best=None, results=[failed, partial], rounds_used=2, error="全部时间源失败"
        )
        result = app._finalize_sync(Config(), outcome, "schedule")
        assert result.applied is False
        assert result.ok is False
        assert result.error == "全部时间源失败"
        assert result.trigger_label() == "定时"


class TestStartSync:
    def test_start_sync_success_emits_events(self, app, monkeypatch):
        monkeypatch.setattr(app_module, "is_admin", lambda: False)

        def fake_sync(cfg, on_progress=None, cancel_event=None, **kw):
            if on_progress:
                on_progress("fake round progress")
            return make_outcome()

        monkeypatch.setattr(app_module, "sync_time", fake_sync)
        assert app.start_sync("manual") is True
        events = drain_events(app, until_kind="sync_finished")
        kinds = [e[0] for e in events]
        assert kinds[0] == "sync_started"
        assert events[0][1] == "manual"
        assert "progress" in kinds
        assert kinds[-1] == "sync_finished"
        finished = events[-1][1]
        assert isinstance(finished, RunResult)
        assert finished.outcome.success is True
        assert app.last_result is finished
        assert app.syncing is False

    def test_second_sync_while_busy_is_rejected(self, app, monkeypatch):
        entered = threading.Event()
        release = threading.Event()

        def blocking_sync(cfg, on_progress=None, cancel_event=None, **kw):
            entered.set()
            release.wait(3.0)
            return make_outcome()

        monkeypatch.setattr(app_module, "is_admin", lambda: False)
        monkeypatch.setattr(app_module, "sync_time", blocking_sync)
        assert app.start_sync("manual") is True
        assert entered.wait(2.0)
        assert app.syncing is True
        assert app.start_sync("tray") is False
        release.set()
        events = drain_events(app, until_kind="sync_finished")
        assert any(e[0] == "notice" for e in events)
        assert app.syncing is False

    def test_sync_exception_is_caught(self, app, monkeypatch):
        def boom(cfg, on_progress=None, cancel_event=None, **kw):
            raise RuntimeError("kaboom")

        monkeypatch.setattr(app_module, "sync_time", boom)
        assert app.start_sync("manual") is True
        events = drain_events(app, until_kind="sync_finished")
        result = events[-1][1]
        assert result.ok is False
        assert result.outcome.success is False
        assert "kaboom" in result.outcome.error
        assert app.syncing is False

    def test_start_sync_when_quitting(self, app):
        app._quitting = True
        assert app.start_sync("manual") is False


class TestProbe:
    def test_probe_success_events(self, app, monkeypatch):
        from timeseek.syncer import ProbeResult

        probes = [
            ProbeResult(host="ntp.aliyun.com", port=123, ok=True, offset=0.01, delay=0.02, stratum=2),
            ProbeResult(host="ntp.tencent.com", port=123, ok=False, error="请求超时"),
        ]
        monkeypatch.setattr(app_module, "probe_sources", lambda sources, timeout: probes)
        assert app.start_probe() is True
        events = drain_events(app, until_kind="probe_finished")
        kinds = [e[0] for e in events]
        assert kinds[0] == "probe_started"
        assert kinds[-1] == "probe_finished"
        assert events[-1][1] == probes
        assert app._probe_running is False

    def test_probe_without_sources_is_rejected(self, app):
        app.config.sources = []
        assert app.start_probe() is False
        events = drain_events(app, until_kind="notice")
        assert events and "没有可测试的时间源" in events[-1][1]

    def test_probe_exception_is_reported(self, app, monkeypatch):
        def boom(sources, timeout):
            raise RuntimeError("probe failed")

        monkeypatch.setattr(app_module, "probe_sources", boom)
        assert app.start_probe() is True
        events = drain_events(app, until_kind="probe_finished")
        assert any(e[0] == "notice" and "probe failed" in e[1] for e in events)
        assert events[-1][0] == "probe_finished" and events[-1][1] == []
        assert app._probe_running is False


class TestAutostartFlow:
    def test_request_set_autostart_runs_in_thread(self, app, monkeypatch):
        calls: list[bool] = []
        monkeypatch.setattr(autostart, "apply", lambda enabled: calls.append(enabled) or (True, "已启用测试"))
        monkeypatch.setattr(
            autostart, "status", lambda: autostart.AutostartStatus(True, autostart.MODE_TASK)
        )
        assert app.request_set_autostart(True) is True
        events = drain_events(app, until_kind="autostart_finished")
        kinds = [e[0] for e in events]
        assert "autostart_busy" in kinds
        assert events[-1][1:] == (True, "已启用测试")
        assert calls == [True]
        assert app.autostart_enabled is True
        assert app.autostart_mode == autostart.MODE_TASK
        assert "任务计划" in app.autostart_label

    def test_autostart_apply_exception_is_reported(self, app, monkeypatch):
        def boom(enabled):
            raise RuntimeError("uac broken")

        monkeypatch.setattr(autostart, "apply", boom)
        monkeypatch.setattr(autostart, "status", lambda: autostart.AutostartStatus(False, ""))
        assert app.request_set_autostart(True) is True
        events = drain_events(app, until_kind="autostart_finished")
        ok, message = events[-1][1], events[-1][2]
        assert ok is False
        assert "uac broken" in message
        assert app.autostart_enabled is False

    def test_autostart_busy_rejects_second_request(self, app, monkeypatch):
        release = threading.Event()

        def blocking(enabled):
            release.wait(3.0)
            return True, "ok"

        monkeypatch.setattr(autostart, "apply", blocking)
        monkeypatch.setattr(autostart, "status", lambda: autostart.AutostartStatus(False, ""))
        assert app.request_set_autostart(True) is True
        time.sleep(0.05)
        assert app.request_set_autostart(False) is False
        release.set()
        events = drain_events(app, until_kind="autostart_finished")
        assert any(e[0] == "notice" for e in events)


class TestConfigMutations:
    def test_apply_settings_persists_and_controls_scheduler(self, app, tmp_path):
        assert app.scheduler.running is False  # 初始不会自动启动
        app.apply_settings(
            rounds=4,
            timeout=1.5,
            interval_minutes=15,
            scheduled_enabled=True,
            sync_on_start=False,
            minimize_to_tray=False,
            notify=False,
            dry_run=True,
        )
        assert app.config.rounds == 4
        assert app.config.timeout == 1.5
        assert app.config.interval_minutes == 15
        assert app.config.scheduled_enabled is True
        assert app.config.sync_on_start is False
        assert app.config.minimize_to_tray is False
        assert app.config.notify is False
        assert app.config.dry_run is True
        assert app.scheduler.running is True
        assert app.scheduler.interval_minutes == 15
        loaded = ConfigStore(tmp_path / "config.json").load()
        assert loaded.to_dict() == app.config.to_dict()

        app.apply_settings(
            rounds=200,
            timeout=0.01,
            interval_minutes=99999,
            scheduled_enabled=False,
            sync_on_start=True,
            minimize_to_tray=True,
            notify=True,
            dry_run=False,
        )
        assert (app.config.rounds, app.config.timeout, app.config.interval_minutes) == (10, 0.2, 1440)
        assert app.config.dry_run is False
        assert app.scheduler.running is False

    def test_set_dry_run_persists(self, app, tmp_path):
        app.set_dry_run(True)
        assert app.config.dry_run is True
        assert ConfigStore(tmp_path / "config.json").load().dry_run is True
        app.set_dry_run(False)
        assert ConfigStore(tmp_path / "config.json").load().dry_run is False

    def test_http_fallback_setting(self, app, tmp_path):
        assert app.config.http_fallback is True
        app.apply_settings(
            rounds=3, timeout=3.0, interval_minutes=120, scheduled_enabled=True,
            sync_on_start=True, minimize_to_tray=True, notify=True, http_fallback=False,
        )
        assert app.config.http_fallback is False
        assert ConfigStore(tmp_path / "config.json").load().http_fallback is False

    def test_repair_w32time_as_admin(self, app, monkeypatch):
        reports = []
        monkeypatch.setattr(app_module.w32time, "repair", lambda: (reports.append(True) or (True, ["服务已启动"])))
        monkeypatch.setattr(app_module.w32time, "read_status", lambda: app_module.w32time.W32TimeStatus(registered=True, state="RUNNING", start_type="AUTO"))
        app.admin = True
        assert app.request_repair_w32time() is True
        events = drain_events(app, until_kind="w32time_repaired")
        ok, report, status = events[-1][1], events[-1][2], events[-1][3]
        assert ok is True and "服务已启动" in report
        assert status.state == "RUNNING"
        assert app.w32time_status is not None
        assert app._w32time_busy is False
        # 再次请求时不会重复启动
        assert app.request_repair_w32time() is True

    def test_repair_w32time_non_admin_uses_elevation(self, app, monkeypatch):
        app.admin = False
        monkeypatch.setattr(
            app_module,
            "run_elevated",
            lambda args, wait=False, timeout_ms=60000: (True, 0, "") if args == ["--repair-w32time"] and wait else (False, None, "bad"),
        )
        monkeypatch.setattr(app_module.w32time, "read_status", lambda: app_module.w32time.W32TimeStatus(registered=True, state="RUNNING", start_type="AUTO"))
        assert app.request_repair_w32time() is True
        events = drain_events(app, until_kind="w32time_repaired")
        assert events[-1][1] is True
        assert "管理员授权" in events[-1][2]

    def test_repair_w32time_elevation_cancelled(self, app, monkeypatch):
        app.admin = False
        monkeypatch.setattr(app_module, "run_elevated", lambda args, wait=False, timeout_ms=60000: (False, None, "用户取消了管理员授权"))
        monkeypatch.setattr(app_module.w32time, "read_status", lambda: app_module.w32time.W32TimeStatus())
        assert app.request_repair_w32time() is True
        events = drain_events(app, until_kind="w32time_repaired")
        assert events[-1][1] is False
        assert "取消" in events[-1][2]

    def test_cli_repair_w32time(self, monkeypatch):
        monkeypatch.setattr(app_module.w32time, "repair", lambda: (True, ["服务已启动"]))
        assert app_module.main(["--repair-w32time"]) == 0
        monkeypatch.setattr(app_module.w32time, "repair", lambda: (False, ["失败"]))
        assert app_module.main(["--repair-w32time"]) == 1

    def test_refresh_w32time_status_emits_event(self, app):
        app.refresh_w32time_status()
        events = drain_events(app, until_kind="w32time_status")
        assert events[-1][0] == "w32time_status"
        assert isinstance(events[-1][1], app_module.w32time.W32TimeStatus)

    def test_set_theme_persists_and_validates(self, app, tmp_path):
        app.set_theme("light")
        assert app.config.theme == "light"
        assert ConfigStore(tmp_path / "config.json").load().theme == "light"
        app.set_theme("dark")
        assert ConfigStore(tmp_path / "config.json").load().theme == "dark"
        app.set_theme("auto")
        assert app.config.theme == "auto"
        app.set_theme("not-a-theme")
        assert app.config.theme == "auto"

    def test_set_sources_dedupes_and_persists(self, app, tmp_path):
        app.set_sources(
            [
                SourceConfig("ntp.aliyun.com", 123, True),
                SourceConfig("NTP.ALIYUN.COM", 123, False),
                SourceConfig("custom.example.com", 1234, False),
                SourceConfig("bad host", 123, True),
            ]
        )
        assert [(s.host, s.port, s.enabled) for s in app.config.sources] == [
            ("ntp.aliyun.com", 123, True),
            ("custom.example.com", 1234, False),
        ]
        loaded = ConfigStore(tmp_path / "config.json").load()
        assert [s.host for s in loaded.sources] == ["ntp.aliyun.com", "custom.example.com"]

    def test_toggle_scheduled_and_set_interval(self, app, tmp_path):
        assert app.config.scheduled_enabled is True
        app.toggle_scheduled()
        assert app.config.scheduled_enabled is False
        assert app.scheduler.running is False
        app.toggle_scheduled()
        assert app.config.scheduled_enabled is True
        assert app.scheduler.running is True
        app.set_interval(0)
        assert app.config.interval_minutes == 1
        app.set_interval(5000)
        assert app.config.interval_minutes == 1440
        app.set_interval(60)
        assert app.config.interval_minutes == 60
        assert app.scheduler.interval_minutes == 60
        assert ConfigStore(tmp_path / "config.json").load().interval_minutes == 60

    def test_save_failure_reports_error(self, app, monkeypatch):
        monkeypatch.setattr(app.store, "save", lambda cfg: (_ for _ in ()).throw(OSError("disk full")))
        assert app.set_dry_run(True) is None  # 不抛出
        assert app.config.dry_run is True
        assert app._save_config() is False


class TestCommandsAndStatus:
    def test_tray_status_texts(self, app):
        assert app.tray_status_text() == "尚未同步"
        assert "尚未同步" in app.tray_menu_status()
        assert app.tray_tooltip().startswith("TimeSeek — ")
        app.syncing = True
        assert app.tray_status_text() == "正在同步…"
        app.syncing = False
        app.last_result = make_result()
        assert "已校准 +52.0 ms" in app.tray_status_text()
        assert app.tray_tooltip().startswith("TimeSeek — 已校准")

    def test_handle_command_set_interval(self, app):
        app._handle_event("cmd", "set_interval", 15)
        assert app.config.interval_minutes == 15
        app._handle_event("cmd", "toggle_scheduled")
        assert app.config.scheduled_enabled is False

    def test_handle_command_sync(self, app, monkeypatch):
        monkeypatch.setattr(app_module, "is_admin", lambda: False)
        monkeypatch.setattr(app_module, "sync_time", lambda cfg, on_progress=None, cancel_event=None, **kw: make_outcome())
        app._handle_event("cmd", "sync", "tray")
        events = drain_events(app, until_kind="sync_finished")
        assert events[0] == ("sync_started", "tray")

    def test_unknown_event_and_command_do_not_raise(self, app):
        app._handle_event("unknown-kind", 1, 2)
        app._handle_event("cmd", "no-such-command", None)
        app._handle_event("progress", "step")
        app._handle_event("notice", "note")
        app._handle_event("sync_started", "manual")
        app._handle_event("sync_finished", make_result())
        app._handle_event("probe_started")
        app._handle_event("probe_finished", [])
        app._handle_event("autostart_busy", True)
        assert app.syncing is False

    def test_handle_command_probe(self, app, monkeypatch):
        called: list[bool] = []
        monkeypatch.setattr(app, "start_probe", lambda: called.append(True) or True)
        app._handle_event("cmd", "probe", None)
        assert called == [True]

    def test_handle_command_open_log_and_data_dir(self, app, monkeypatch):
        calls: list[str] = []

        class FakeWindow:
            def open_log_file(self):
                calls.append("log")

            def open_data_dir(self):
                calls.append("data")

        monkeypatch.setattr(app, "window", FakeWindow())
        app._handle_event("cmd", "open_log", None)
        app._handle_event("cmd", "open_data_dir", None)
        assert calls == ["log", "data"]

    def test_handle_command_open_paths_without_window(self, app, monkeypatch):
        calls: list[str] = []
        monkeypatch.setattr(app, "window", None)
        calls: list[str] = []
        monkeypatch.setattr(app, "_open_path", lambda p: calls.append(str(p)))
        app._handle_event("cmd", "open_log", None)
        app._handle_event("cmd", "open_data_dir", None)
        assert len(calls) == 2
        assert "timeseek-" in calls[0] and calls[0].endswith(".log")
        assert calls[1].endswith("TimeSeek")


class _FakeTray:
    def __init__(self):
        self.notifications: list[tuple[str, str]] = []

    def notify(self, message: str, title: str = "") -> None:
        self.notifications.append((title, message))

    def update(self) -> None:
        pass


class _FakeWindow:
    def __init__(self, visible: bool):
        self.visible = visible
        self.finished_results: list = []

    def is_visible(self) -> bool:
        return self.visible

    def on_sync_finished(self, result):
        self.finished_results.append(result)

    def on_sync_started(self, trigger):
        pass

    def set_progress(self, message):
        pass


class TestNotifications:
    def _setup(self, app, monkeypatch, *, visible: bool, notify: bool = True):
        tray = _FakeTray()
        monkeypatch.setattr(app, "tray", tray)
        monkeypatch.setattr(app, "window", _FakeWindow(visible))
        cfg = app.config.copy()
        cfg.notify = notify
        app.config = cfg
        return tray

    def test_success_always_notifies_even_when_window_visible(self, app, monkeypatch):
        tray = self._setup(app, monkeypatch, visible=True)
        result = make_result(trigger="manual", applied=True)
        app._maybe_notify(result)
        assert len(tray.notifications) == 1
        title, message = tray.notifications[0]
        assert "时间已校准" in title
        assert "修正 +52.0 ms" in message

    def test_failure_manual_with_visible_window_does_not_notify(self, app, monkeypatch):
        tray = self._setup(app, monkeypatch, visible=True)
        failed = make_result(
            outcome=make_outcome(success=False, best=None, results=[], error="全部失败"),
            applied=False,
            error="全部失败",
        )
        app._maybe_notify(failed)
        assert tray.notifications == []

    def test_failure_scheduled_notifies_even_when_window_visible(self, app, monkeypatch):
        tray = self._setup(app, monkeypatch, visible=True)
        failed = make_result(
            outcome=make_outcome(success=False, best=None, results=[], error="全部失败"),
            applied=False,
            error="全部失败",
            trigger="schedule",
        )
        app._maybe_notify(failed)
        assert len(tray.notifications) == 1
        assert "同步失败" in tray.notifications[0][0]

    def test_failure_manual_with_hidden_window_notifies(self, app, monkeypatch):
        tray = self._setup(app, monkeypatch, visible=False)
        failed = make_result(
            outcome=make_outcome(success=False, best=None, results=[], error="全部失败"),
            applied=False,
            error="全部失败",
        )
        app._maybe_notify(failed)
        assert len(tray.notifications) == 1

    def test_notify_disabled_in_config(self, app, monkeypatch):
        tray = self._setup(app, monkeypatch, visible=False, notify=False)
        app._maybe_notify(make_result(applied=True))
        assert tray.notifications == []

    def test_no_tray_is_safe(self, app, monkeypatch):
        monkeypatch.setattr(app, "tray", None)
        app._maybe_notify(make_result(applied=True))

    def test_sync_finished_event_calls_notification(self, app, monkeypatch):
        tray = self._setup(app, monkeypatch, visible=False)
        app._handle_event("sync_finished", make_result(trigger="schedule", applied=True))
        assert len(tray.notifications) == 1
        assert "时间已校准" in tray.notifications[0][0]


# ---------------------------------------------------------------------------
# 命令行 --sync
# ---------------------------------------------------------------------------


class TestCliSync:
    @pytest.fixture(autouse=True)
    def _isolate(self, tmp_path, monkeypatch):
        monkeypatch.setenv("APPDATA", str(tmp_path))
        yield

    def _patch_outcome(self, monkeypatch, outcome):
        monkeypatch.setattr(app_module, "sync_time", lambda cfg, on_progress=None, cancel_event=None, **kw: outcome)

    def test_dry_run_success(self, monkeypatch, capsys):
        self._patch_outcome(monkeypatch, make_outcome())
        monkeypatch.setattr(app_module, "is_admin", lambda: True)
        monkeypatch.setattr(
            app_module, "set_system_time", lambda ts: (_ for _ in ()).throw(AssertionError("不应修改时间"))
        )
        rc = app_module.cli_sync(None, dry_run=True)
        assert rc == 0
        text = capsys.readouterr().out
        assert "检测成功" in text and "ntp.aliyun.com" in text

    def test_real_sync_success_as_admin(self, monkeypatch, capsys):
        self._patch_outcome(monkeypatch, make_outcome())
        monkeypatch.setattr(app_module, "is_admin", lambda: True)
        calls: list[float] = []
        monkeypatch.setattr(app_module, "set_system_time", lambda ts: calls.append(ts))
        rc = app_module.cli_sync(None, dry_run=False)
        assert rc == 0
        assert len(calls) == 1
        assert abs(calls[0] - (time.time() + 0.052)) < 1.0
        assert "同步成功" in capsys.readouterr().out

    def test_real_sync_without_admin_fails(self, monkeypatch, capsys):
        self._patch_outcome(monkeypatch, make_outcome())
        monkeypatch.setattr(app_module, "is_admin", lambda: False)
        monkeypatch.setattr(
            app_module, "set_system_time", lambda ts: (_ for _ in ()).throw(AssertionError("不应修改时间"))
        )
        rc = app_module.cli_sync(None, dry_run=False)
        assert rc == 1
        captured = capsys.readouterr()
        assert "管理员权限" in captured.err

    def test_config_dry_run_is_respected(self, tmp_path, monkeypatch, capsys):
        cfg_path = tmp_path / "config.json"
        store = ConfigStore(cfg_path)
        cfg = Config()
        cfg.dry_run = True
        store.save(cfg)
        self._patch_outcome(monkeypatch, make_outcome())
        monkeypatch.setattr(app_module, "is_admin", lambda: True)
        monkeypatch.setattr(
            app_module, "set_system_time", lambda ts: (_ for _ in ()).throw(AssertionError("不应修改时间"))
        )
        assert app_module.cli_sync(str(cfg_path), dry_run=False) == 0
        assert "模拟模式" in capsys.readouterr().out

    def test_failed_outcome(self, monkeypatch, capsys):
        failed = SourceResult(host="ntp.aliyun.com", error="请求超时", attempts=2)
        outcome = make_outcome(success=False, best=None, results=[failed], rounds_used=2, error="所有来源失败")
        self._patch_outcome(monkeypatch, outcome)
        rc = app_module.cli_sync(None, dry_run=True)
        assert rc == 1
        captured = capsys.readouterr()
        assert "同步失败" in captured.err
        assert "所有来源失败" in captured.err

    def test_time_set_error_fails(self, monkeypatch, capsys):
        self._patch_outcome(monkeypatch, make_outcome())
        monkeypatch.setattr(app_module, "is_admin", lambda: True)

        def failing(_ts):
            raise TimeSetError("拒绝访问")

        monkeypatch.setattr(app_module, "set_system_time", failing)
        rc = app_module.cli_sync(None, dry_run=False)
        assert rc == 1
        assert "拒绝访问" in capsys.readouterr().err


class TestDetailedLogging:
    """验证日志文件记录了足够排查问题的细节。"""

    def test_sync_failure_details_are_logged(self, tmp_path, monkeypatch):
        monkeypatch.setenv("APPDATA", str(tmp_path))
        from timeseek import paths

        log_path = paths.log_file()
        application = Application(config_path=tmp_path / "config.json", logs_ready=False)
        failed = SourceResult(
            host="ntp.aliyun.com", ok=False, error="请求超时", attempts=2
        )
        not_waited = SourceResult(
            host="ntp.tencent.com", ok=False, error=COLLECT_WINDOW_ERROR, attempts=2
        )
        outcome = make_outcome(
            success=False,
            best=None,
            results=[failed, not_waited],
            rounds_used=2,
            elapsed=2.4,
            error="经过 2 轮尝试，2 个时间源均未返回有效响应",
        )

        def fake_sync(cfg, on_progress=None, cancel_event=None, **kw):
            if on_progress:
                on_progress("第 1/2 轮：正在并发查询 2 个时间源…")
            return outcome

        monkeypatch.setattr(app_module, "sync_time", fake_sync)
        try:
            assert application.start_sync("schedule") is True
            drain_events(application, until_kind="sync_finished")
            application._handle_event("sync_finished", application.last_result)
            logger = logging.getLogger("timeseek")
            for handler in logger.handlers:
                handler.flush()
            text = log_path.read_text(encoding="utf-8")
            assert "开始同步（触发：定时）" in text
            assert "第 1/2 轮：正在并发查询 2 个时间源…" in text
            assert "✗ ntp.aliyun.com：请求超时（尝试 2 次）" in text
            assert "同步失败（定时，耗时 2.40 s）" in text
            assert "DEBUG" in text
            assert "[ERROR" in text
        finally:
            application.scheduler.stop()
            logger = logging.getLogger("timeseek")
            for handler in list(logger.handlers):
                if getattr(handler, "_timeseek_managed", False):
                    logger.removeHandler(handler)
                    handler.close()

    def test_successful_apply_detail_is_logged(self, app, monkeypatch, tmp_path):
        log_path = tmp_path / "timeseek.log"
        from timeseek.logging_setup import setup_logging

        setup_logging(log_path)
        monkeypatch.setattr(app_module, "is_admin", lambda: True)
        monkeypatch.setattr(app_module, "set_system_time", lambda ts: None)
        app._finalize_sync(Config(), make_outcome(), "manual")
        for handler in logging.getLogger("timeseek").handlers:
            handler.flush()
        text = log_path.read_text(encoding="utf-8")
        assert "✓ ntp.aliyun.com：偏差 +52.0 ms，延迟 20.0 ms，Stratum 2（尝试 1 次）" in text
        assert "正在校准系统时间" in text
        assert "已校准系统时间：目标" in text


class TestArgParser:
    def test_version_flag(self, capsys):
        assert app_module.main(["--version"]) == 0
        assert "TimeSeek" in capsys.readouterr().out

    def test_dry_run_requires_sync(self):
        with pytest.raises(SystemExit) as excinfo:
            app_module.main(["--dry-run"])
        assert excinfo.value.code == 2

    def test_parser_defaults(self):
        args = app_module.build_parser().parse_args([])
        assert args.sync is False and args.minimized is False and args.config is None
        args = app_module.build_parser().parse_args(["--sync", "--dry-run", "--config", "x.json"])
        assert args.sync is True and args.dry_run is True and args.config == "x.json"
        args = app_module.build_parser().parse_args(["--autostart", "on"])
        assert args.autostart == "on"
