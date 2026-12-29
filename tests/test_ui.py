"""PySide6 界面组件与主窗口逻辑测试（使用 offscreen 平台插件，不需要真实显示器）。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QTime  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QPushButton  # noqa: E402

from timeseek import paths  # noqa: E402
from timeseek import APP_NAME, __version__  # noqa: E402
from timeseek import themes as themes_module  # noqa: E402
from timeseek import ui as ui_module  # noqa: E402
from timeseek.app import Application  # noqa: E402
from timeseek.config import ConfigStore  # noqa: E402
from timeseek.icon import icon_path, load_icon  # noqa: E402
from timeseek.syncer import ProbeResult, SourceResult, SyncOutcome  # noqa: E402
from timeseek.themes import (  # noqa: E402
    DARK,
    LIGHT,
    build_stylesheet,
    current_theme,
    resolve_theme,
    set_active_theme,
)
from timeseek.ui import (  # noqa: E402
    MainWindow,
    SourceDialog,
    Stepper,
    ToggleSwitch,
)


@pytest.fixture(scope="module")
def qapp():
    application = QApplication.instance() or QApplication([])
    yield application


class TestAssetsAndTheme:
    def test_icon_assets_exist(self):
        ico = paths.resource_path("assets", "icon.ico")
        png = paths.resource_path("assets", "icon.png")
        assert ico.exists() and ico.stat().st_size > 10_000
        assert png.exists() and png.stat().st_size > 10_000
        assert icon_path() == ico

    def test_load_icon(self, qapp):
        icon = load_icon()
        assert not icon.isNull()
        assert not icon.pixmap(32, 32).isNull()

    def test_stylesheet_defines_neutral_glass_theme(self):
        qss = build_stylesheet(DARK)
        assert 'QPushButton[variant="primary"]' in qss
        assert 'QFrame[role="card"]' in qss
        assert "border-radius" in qss
        assert 'QLabel[role="headline"][level="ok"]' in qss
        assert "QTreeWidget::item" in qss
        # 中性配色：不使用大面积渐变
        assert "qlineargradient" not in qss.lower()
        assert DARK["primary_bg"] in qss
        assert LIGHT["primary_bg"] in build_stylesheet(LIGHT)

    def test_themes_define_same_keys(self):
        assert set(DARK) == set(LIGHT)
        assert DARK["name"] == "dark" and LIGHT["name"] == "light"

    def test_resolve_theme(self):
        assert resolve_theme("dark") == "dark"
        assert resolve_theme("light") == "light"
        assert resolve_theme("auto") in ("dark", "light")
        assert resolve_theme("bogus") in ("dark", "light")
        assert isinstance(themes_module.system_prefers_light(), bool)

    def test_set_active_theme_does_not_mutate_palettes(self):
        try:
            assert set_active_theme("light")["name"] == "light"
            assert current_theme()["name"] == "light"
            assert set_active_theme("dark")["name"] == "dark"
            assert current_theme()["name"] == "dark"
        finally:
            set_active_theme("dark")

    def test_light_and_dark_have_distinct_text_colors(self):
        assert DARK["text"] != LIGHT["text"]
        assert DARK["window_top"] != LIGHT["window_top"]
        # 状态色克制：只保留语义色，不存在装饰性高饱和渐变
        for palette in (DARK, LIGHT):
            assert palette["ok"] and palette["warn"] and palette["error"] and palette["info"]


class TestStepper:
    def test_initial_value_and_format(self, qapp):
        stepper = Stepper(0.2, 30.0, step=0.5, decimals=1, value=2.0)
        assert stepper.value() == 2.0
        assert stepper._label.text() == "2.0"

    def test_nudge_and_emits(self, qapp):
        stepper = Stepper(1, 10, step=1, decimals=0, value=2)
        emitted: list[float] = []
        stepper.valueChanged.connect(emitted.append)
        stepper._nudge(1)
        assert stepper.value() == 3.0
        assert stepper._label.text() == "3"
        stepper._nudge(-1)
        assert stepper.value() == 2.0
        assert emitted == [3.0, 2.0]

    def test_clamps_to_range_and_disables_buttons(self, qapp):
        stepper = Stepper(0.2, 30.0, step=0.5, decimals=1, value=2.0)
        stepper._nudge(-1)
        stepper._nudge(-1)
        stepper._nudge(-1)
        stepper._nudge(-1)  # 0.0 → 截断为 0.2
        assert stepper.value() == 0.2
        assert stepper._minus.isEnabled() is False
        assert stepper._plus.isEnabled() is True
        stepper.setValue(999)
        assert stepper.value() == 30.0
        assert stepper._plus.isEnabled() is False
        stepper.setValue(-5)
        assert stepper.value() == 0.2

    def test_set_value_same_does_not_emit(self, qapp):
        stepper = Stepper(1, 10, value=5)
        emitted: list[float] = []
        stepper.valueChanged.connect(emitted.append)
        stepper.setValue(5)
        assert emitted == []
        stepper.setValue(6)
        assert emitted == [6.0]


class TestToggleSwitch:
    def test_set_checked_updates_offset_even_when_hidden(self, qapp):
        switch = ToggleSwitch()
        assert switch.isChecked() is False
        switch.setChecked(True)
        assert switch.isChecked() is True
        assert switch._get_offset() == 1.0
        switch.setChecked(False)
        assert switch._get_offset() == 0.0

    def test_user_click_emits_clicked_with_new_state(self, qapp):
        switch = ToggleSwitch()
        clicked: list[bool] = []
        switch.clicked.connect(lambda checked=False: clicked.append(checked))
        switch.click()
        assert switch.isChecked() is True
        assert clicked == [True]
        switch.click()
        assert switch.isChecked() is False
        assert clicked == [True, False]

    def test_disabled_switch_does_not_toggle(self, qapp):
        switch = ToggleSwitch()
        switch.setEnabled(False)
        switch.click()
        assert switch.isChecked() is False


class TestSourceDialog:
    def test_invalid_host_shows_inline_error(self, qapp):
        dialog = SourceDialog(None, "添加时间源")
        dialog.host_edit.setText("bad host")
        dialog._on_ok()
        assert dialog.result is None
        assert not dialog.error_label.isHidden()
        assert "合法的域名" in dialog.error_label.text()

    def test_empty_host_shows_inline_error(self, qapp):
        dialog = SourceDialog(None, "添加时间源")
        dialog.host_edit.setText("   ")
        dialog._on_ok()
        assert dialog.result is None
        assert not dialog.error_label.isHidden()

    def test_duplicate_source_is_rejected_case_insensitively(self, qapp):
        dialog = SourceDialog(None, "添加时间源", existing={("ntp.aliyun.com", 123)})
        dialog.host_edit.setText("NTP.ALIYUN.COM")
        dialog._on_ok()
        assert dialog.result is None
        assert "已经在时间源列表中" in dialog.error_label.text()

    def test_valid_host_creates_result(self, qapp):
        dialog = SourceDialog(None, "添加时间源")
        dialog.host_edit.setText("  ntp.example.com  ")
        dialog.port_stepper.setValue(1234)
        dialog.enabled_switch.setChecked(False)
        dialog._on_ok()
        assert dialog.result is not None
        assert (dialog.result.host, dialog.result.port, dialog.result.enabled) == (
            "ntp.example.com",
            1234,
            False,
        )

    def test_editing_same_source_keeps_existing_key_allowed(self, qapp):
        from timeseek.config import SourceConfig

        source = SourceConfig("ntp.aliyun.com", 123, True)
        dialog = SourceDialog(
            None, "编辑时间源", source=source, existing={("ntp.aliyun.com", 123)}
        )
        assert dialog.host_edit.text() == "ntp.aliyun.com"
        assert dialog.port_stepper.value() == 123
        dialog.host_edit.setText("ntp1.aliyun.com")
        dialog._on_ok()
        assert dialog.result is not None and dialog.result.host == "ntp1.aliyun.com"


GOOD = SourceResult(host="ntp.aliyun.com", port=123, ok=True, offset=0.03, delay=0.02, stratum=2, attempts=1)


def make_outcome(*, success=True, best=GOOD, results=None, error=None):
    if results is None:
        results = [best] if best is not None else []
    return SyncOutcome(
        success=success,
        best=best if success else None,
        results=results,
        rounds_used=1,
        elapsed=0.42,
        error=error,
    )


@pytest.fixture
def ui_app(tmp_path, qapp):
    application = Application(config_path=tmp_path / "config.json", logs_ready=True)
    application.qt_app = qapp
    window = MainWindow(application)
    application.window = window
    yield application, window
    application.scheduler.stop()
    window._closing = True
    window._clock_timer.stop()
    window.hide()


class TestMainWindow:
    def test_initial_state(self, ui_app):
        application, window = ui_app
        assert window.status_label.text() == "就绪"
        assert window.source_tree.topLevelItemCount() == len(application.config.sources)
        assert window.sync_btn.text() == "立即同步"
        assert window.sync_btn.isEnabled()
        badge = "admin" if application.admin else "user"
        assert window.admin_badge.property("badge") == badge
        assert window.elevate_btn.isHidden() is application.admin
        assert "自动同步" in window.schedule_hint.text()
        assert window.stack.currentIndex() == 0
        assert window.settings_btn.isHidden() is False
        assert window.back_btn.isHidden() is True
        assert window.source_count.text() == str(len(application.config.sources))
        assert window.source_tree.columnCount() == 4
        assert window.sync_btn.shortcut().toString() == "F5"

    def test_theme_toggle_updates_window_and_persists(self, ui_app):
        application, window = ui_app
        assert window.theme_name == resolve_theme(application.config.theme)
        application.set_theme("light")
        window.on_config_changed()
        assert window.theme_name == "light"
        assert window.theme["name"] == "light"
        assert "深色" in window.theme_btn.toolTip()
        assert not window.theme_btn.icon().isNull()
        assert current_theme()["name"] == "light"

        window._on_toggle_theme()  # 浅色 → 深色
        assert application.config.theme == "dark"
        assert window.theme_name == "dark"
        assert "浅色" in window.theme_btn.toolTip()
        assert current_theme()["name"] == "dark"

        window._on_toggle_theme()  # 深色 → 浅色
        assert application.config.theme == "light"
        assert window.theme_name == "light"

    def test_theme_switches_follow_current_theme_object(self, ui_app):
        _application, window = ui_app
        application = window.app
        application.set_theme("dark")
        window.on_config_changed()
        assert window.sw_minimize._theme is window.theme
        assert window.status_dot._theme is window.theme
        application.set_theme("light")
        window.on_config_changed()
        assert window.sw_minimize._theme is window.theme
        assert window.sw_minimize._theme["name"] == "light"

    def test_switch_tab(self, ui_app):
        _application, window = ui_app
        window._switch_tab(1)
        assert window.stack.currentIndex() == 1
        assert window.back_btn.isHidden() is False
        assert window.settings_btn.isHidden() is True
        assert window.title.text() == "设置"
        window._switch_tab(0)
        assert window.stack.currentIndex() == 0
        assert window.back_btn.isHidden() is True
        assert window.settings_btn.isHidden() is False
        assert window.title.text() == APP_NAME

    def test_open_schedule_shows_settings(self, ui_app):
        _application, window = ui_app
        window.open_schedule()
        assert window.stack.currentIndex() == 1
        assert window.sw_scheduled.hasFocus() or window.sw_scheduled.isEnabled()

    def test_schedule_modes_are_exclusive(self, ui_app):
        application, window = ui_app
        window._switch_tab(1)
        assert window.interval_btn.isChecked()
        assert window.interval_page.isHidden() is False
        assert window.daily_page.isHidden() is True
        assert application.config.schedule_mode == "interval"
        window.step_interval.editor.setValue(45)
        window.daily_btn.click()
        assert window.daily_btn.isChecked()
        assert not window.interval_btn.isChecked()
        assert window.interval_page.isHidden() is True
        assert window.daily_page.isHidden() is False
        assert window.time_field.editor.time().toString("HH:mm") == "09:00"
        assert window.apply_btn.isEnabled() is True

    def test_daily_times_add_remove_and_apply(self, ui_app, tmp_path, monkeypatch):
        application, window = ui_app
        window._switch_tab(1)
        window.daily_btn.click()
        assert window.daily_rows.count() == 0
        assert window.daily_count.text() == "0/16"
        window.time_field.editor.setTime(QTime(9, 30))
        window.add_time_btn.click()
        window.time_field.editor.setTime(QTime(7, 0))
        window.add_time_btn.click()
        window.time_field.editor.setTime(QTime(9, 30))
        window.add_time_btn.click()  # 重复时刻不添加
        assert window._daily_times == ["07:00", "09:30"]
        assert window.daily_rows.count() == 2
        assert window.daily_count.text() == "2/16"
        assert "已在列表中" in window.settings_feedback.text()
        # 删除第一个（07:00）：先弹窗确认，确认后才删除
        asked: list[tuple] = []
        monkeypatch.setattr(
            ui_module,
            "ask_confirm",
            lambda parent, title, text, **kw: asked.append((title, text, kw)) or True,
        )
        first_row = window.daily_rows.itemAt(0).widget()
        first_row.findChild(QPushButton).click()
        assert len(asked) == 1
        assert asked[0][0] == "删除定时时刻"
        assert "07:00" in asked[0][1]
        assert asked[0][2]["ok_text"] == "删除"
        assert window._daily_times == ["09:30"]
        # 应用：按间隔与每天定时互斥，选中每天定时后配置切换为 daily
        window.step_interval.editor.setValue(45)
        window._on_apply_settings()
        assert application.config.schedule_mode == "daily"
        assert application.config.daily_times == ["09:30"]
        assert application.config.interval_minutes == 45  # 间隔值保留，但不生效
        assert application.scheduler.daily_times == ["09:30"]
        assert application.scheduler.running is True
        loaded = ConfigStore(tmp_path / "config.json").load()
        assert loaded.schedule_mode == "daily"
        # 主页提示显示下一次时刻而不是「每 N 分钟」
        assert "下次自动同步" in window.schedule_hint.text()
        assert "09:30" in window.schedule_hint.text()
        assert "分钟" not in window.schedule_hint.text()
        # 切回按间隔：daily_times 保留但不再生效
        window.interval_btn.click()
        window._on_apply_settings()
        assert application.config.schedule_mode == "interval"
        assert application.scheduler.daily_times is None
        assert f"每 45 分钟" in window.schedule_hint.text()

    def test_remove_daily_time_cancel_keeps_item(self, ui_app, monkeypatch):
        _application, window = ui_app
        window._switch_tab(1)
        window.daily_btn.click()
        window._daily_times = ["08:00", "18:00"]
        window._render_daily_times()
        asked: list[bool] = []
        monkeypatch.setattr(ui_module, "ask_confirm", lambda *a, **k: asked.append(True) or False)
        window._on_remove_daily_clicked(0)
        assert asked == [True]
        assert window._daily_times == ["08:00", "18:00"]
        monkeypatch.setattr(ui_module, "ask_confirm", lambda *a, **k: True)
        window._on_remove_daily_clicked(0)
        assert window._daily_times == ["18:00"]
        window._on_remove_daily_clicked(99)  # 越界忽略
        assert window._daily_times == ["18:00"]

    def test_source_actions_use_plain_labels(self, ui_app):
        _application, window = ui_app
        assert window.btn_edit.text() == "编辑"
        assert window.btn_delete.text() == "删除"
        assert window.btn_toggle.text() == "禁用"
        window.source_tree.setCurrentItem(window.source_tree.topLevelItem(0))
        window.source_tree.topLevelItem(0).setSelected(True)
        window._update_source_buttons()
        window._toggle_source()
        assert window.btn_toggle.text() == "启用"

    def test_daily_mode_without_times_cannot_apply(self, ui_app):
        application, window = ui_app
        window._switch_tab(1)
        window.daily_btn.click()
        window._on_apply_settings()
        assert application.config.schedule_mode == "interval"
        assert "至少一个" in window.settings_feedback.text()

    def test_daily_times_loaded_from_config(self, ui_app):
        application, window = ui_app
        application.apply_settings(
            rounds=3, timeout=3.0, interval_minutes=120, scheduled_enabled=True,
            sync_on_start=True, minimize_to_tray=True, notify=True,
            schedule_mode="daily", daily_times=["08:00", "20:00"],
        )
        window.on_config_changed()
        assert window.daily_btn.isChecked()
        assert window._daily_times == ["08:00", "20:00"]
        assert window.daily_rows.count() == 2
        assert application.schedule_description() == "每天 08:00、20:00"

    def test_schedule_disabled_disables_controls(self, ui_app):
        application, window = ui_app
        window._switch_tab(1)
        window.sw_scheduled.setChecked(False)
        assert window.schedule_controls.isEnabled() is False
        assert window.add_time_btn.isEnabled() is False
        # 未应用前主页仍显示已生效的配置；应用后主页提示变为已关闭
        assert "下次自动同步" in window.schedule_hint.text()
        window._on_apply_settings()
        assert application.config.scheduled_enabled is False
        assert window.schedule_hint.text() == "自动同步已关闭"
        window.sw_scheduled.setChecked(True)
        assert window.schedule_controls.isEnabled() is True
        assert window.add_time_btn.isEnabled() is True

    def test_many_daily_times_do_not_grow_window(self, ui_app):
        _application, window = ui_app
        window._switch_tab(1)
        window.daily_btn.click()
        width, height = window.width(), window.height()
        scroll_height = window.daily_scroll.height()
        for hour in (7, 9, 12, 18, 22, 6, 8):
            window.time_field.editor.setTime(QTime(hour, 15))
            window.add_time_btn.click()
        assert window.daily_rows.count() == 7
        assert window.daily_count.text() == "7/16"
        # 添加时刻时窗口尺寸与滚动区高度保持不变：列表在固定高度的滚动区内部滚动
        assert (window.width(), window.height()) == (width, height)
        assert window.daily_scroll.height() == scroll_height == 82
        assert window.daily_scroll.widget() is window.daily_rows.parentWidget()
        # 切回主页：主页尺寸紧凑且固定（5 行时间源高度），不受每天定时列表影响
        window._switch_tab(0)
        home_size = (window.width(), window.height())
        assert home_size[1] < height
        assert window.source_tree.parentWidget().height() == 28 + 5 * 39 + 6
        window._switch_tab(1)
        assert (window.width(), window.height()) == (width, height)  # 回到每天定时仍贴合内容
        window.interval_btn.click()
        interval_size = (window.width(), window.height())
        # 按间隔模式不再为每天定时预留空白，明显比每天定时页矮
        assert interval_size[1] < height
        window.daily_btn.click()
        assert (window.width(), window.height()) == (width, height)
        window._switch_tab(0)
        assert (window.width(), window.height()) == home_size

    def test_about_dialog_shows_version_author_without_paths(self, ui_app, monkeypatch):
        _application, window = ui_app
        captured: dict = {}
        monkeypatch.setattr(
            ui_module,
            "show_message",
            lambda parent, title, text, kind="info": captured.update(title=title, text=text, kind=kind),
        )
        window._show_about()
        text = captured["text"]
        assert captured["title"] == f"关于 {APP_NAME}"
        assert f"v{__version__}" in text
        assert "作者：Gulu" in text
        assert "GitHub：GuLu-ch" in text
        assert "许可证：MIT" in text
        # 关于页不再显示日志目录、数据目录与配置文件路径
        assert "日志目录" not in text
        assert "数据目录" not in text
        assert "配置文件" not in text

    def test_sync_click_as_non_admin_asks_to_elevate(self, ui_app, monkeypatch):
        application, window = ui_app
        application.admin = False
        application.config.dry_run = False
        asked: list[tuple] = []
        restarted: list[bool] = []
        started: list[str] = []
        monkeypatch.setattr(ui_module, "ask_confirm", lambda *a, **k: asked.append((a, k)) or True)
        monkeypatch.setattr(application, "restart_as_admin", lambda: restarted.append(True))
        monkeypatch.setattr(application, "start_sync", lambda trigger="manual": started.append(trigger))
        window._on_sync_clicked()
        assert len(asked) == 1
        assert "管理员权限" in asked[0][0][1]
        assert "以管理员身份启动" in asked[0][0][2]
        assert asked[0][1]["ok_text"] == "以管理员身份启动"
        assert asked[0][1]["cancel_text"] == "取消"
        assert restarted == [True]
        assert started == []

    def test_ask_confirm_forwards_cancel_text(self, qapp, monkeypatch):
        captured: dict = {}

        class FakeDialog:
            def __init__(self, parent, title, text, **kwargs):
                captured.update(title=title, text=text, kwargs=kwargs)

            def exec(self):
                return QDialog.Accepted

        monkeypatch.setattr(ui_module, "ConfirmDialog", FakeDialog)
        assert ui_module.ask_confirm(None, "标题", "内容", ok_text="删除", cancel_text="取消", kind="error") is True
        assert captured["kwargs"] == {"ok_text": "删除", "cancel_text": "取消", "kind": "error"}

    def test_sync_click_non_admin_real_dialog_path(self, ui_app, monkeypatch):
        # 使用真实的 ask_confirm 走完整弹窗路径（只替换对话框的 exec），避免关键字参数不匹配等回归
        application, window = ui_app
        application.admin = False
        application.config.dry_run = False
        captured: dict = {}

        class FakeDialog:
            def __init__(self, parent, title, text, **kwargs):
                captured.update(title=title, text=text, kwargs=kwargs)

            def exec(self):
                return QDialog.Accepted

        restarted: list[bool] = []
        started: list[str] = []
        monkeypatch.setattr(ui_module, "ConfirmDialog", FakeDialog)
        monkeypatch.setattr(application, "restart_as_admin", lambda: restarted.append(True))
        monkeypatch.setattr(application, "start_sync", lambda trigger="manual": started.append(trigger))
        window._on_sync_clicked()
        assert captured["title"] == "需要管理员权限"
        assert captured["kwargs"]["ok_text"] == "以管理员身份启动"
        assert captured["kwargs"]["cancel_text"] == "取消"
        assert restarted == [True]
        assert started == []

    def test_sync_click_non_admin_cancel_does_nothing(self, ui_app, monkeypatch):
        application, window = ui_app
        application.admin = False
        application.config.dry_run = False
        restarted: list[bool] = []
        started: list[str] = []
        monkeypatch.setattr(ui_module, "ask_confirm", lambda *a, **k: False)
        monkeypatch.setattr(application, "restart_as_admin", lambda: restarted.append(True))
        monkeypatch.setattr(application, "start_sync", lambda trigger="manual": started.append(trigger))
        window._on_sync_clicked()
        assert restarted == [] and started == []

    def test_sync_click_as_admin_starts_sync_directly(self, ui_app, monkeypatch):
        application, window = ui_app
        application.admin = True
        application.config.dry_run = False
        called: list[bool] = []
        started: list[str] = []
        monkeypatch.setattr(ui_module, "ask_confirm", lambda *a, **k: called.append(True) or True)
        monkeypatch.setattr(application, "start_sync", lambda trigger="manual": started.append(trigger))
        window._on_sync_clicked()
        assert called == []
        assert started == ["manual"]

    def test_sync_click_as_non_admin_in_dry_run_start_sync(self, ui_app, monkeypatch):
        application, window = ui_app
        application.admin = False
        application.config.dry_run = True
        called: list[bool] = []
        started: list[str] = []
        monkeypatch.setattr(ui_module, "ask_confirm", lambda *a, **k: called.append(True) or True)
        monkeypatch.setattr(application, "start_sync", lambda trigger="manual": started.append(trigger))
        window._on_sync_clicked()
        assert called == []
        assert started == ["manual"]

    def test_status_levels_update_label_and_dot(self, ui_app):
        _application, window = ui_app
        for level in ("busy", "ok", "info", "warn", "error", "idle"):
            window._set_status("状态文本", level)
            assert window.status_label.property("level") == level
            assert window.status_dot._level == level

    def test_sync_started_and_finished_applied(self, ui_app):
        from timeseek.app import RunResult

        application, window = ui_app
        window.on_config_changed()
        window.on_sync_started("manual")
        assert window.sync_btn.isEnabled() is False
        assert window.sync_btn.text() == "同步中…"
        assert "正在同步" in window.status_label.text()
        assert window.status_label.property("level") == "busy"

        result = RunResult(
            outcome=make_outcome(),
            trigger="manual",
            applied=True,
            dry_run=False,
            admin=True,
            error=None,
            finished_at=1_700_000_000.0,
            target_time=1_700_000_000.03,
        )
        window.on_sync_finished(result)
        assert window.sync_btn.isEnabled() is True
        assert window.sync_btn.text() == "立即同步"
        assert window.status_label.text() == "时间已校准"
        assert window.status_label.property("level") == "ok"
        assert "ntp.aliyun.com" in window.detail_label.text()
        assert "修正 +30.0 ms" in window.detail_label.toolTip()
        assert "第 1 轮成功" in window.detail_label.toolTip()
        item = window.source_tree.topLevelItem(0)
        assert item.text(0) == "ntp.aliyun.com"
        assert item.text(1) == "20.0 ms"
        assert item.text(2) == "+30.0 ms"
        assert window.source_tree.itemWidget(item, 3) is not None
        assert application.scheduler is not None

    def test_sync_finished_failure_updates_tree(self, ui_app):
        from timeseek.app import RunResult

        _application, window = ui_app
        failed = SourceResult(host="ntp.aliyun.com", ok=False, error="请求超时", attempts=2)
        outcome = make_outcome(
            success=False, best=None, results=[failed], error="经过 2 轮尝试，所有来源失败"
        )
        result = RunResult(
            outcome=outcome,
            trigger="schedule",
            applied=False,
            dry_run=False,
            admin=False,
            error=outcome.error,
            finished_at=1_700_000_000.0,
        )
        window.on_sync_finished(result)
        assert window.status_label.text() == "同步失败"
        assert window.status_label.property("level") == "error"
        assert window.source_tree.topLevelItem(0).text(1) == "超时"
        assert "请求超时" in window.source_tree.topLevelItem(0).toolTip(1)
        assert window.sync_btn.isEnabled()

    def test_collect_window_error_is_neutral_in_tree(self, ui_app):
        from timeseek.app import RunResult
        from timeseek.syncer import COLLECT_WINDOW_ERROR

        _application, window = ui_app
        skipped = SourceResult(host="ntp.tencent.com", ok=False, error=COLLECT_WINDOW_ERROR, attempts=1)
        result = RunResult(
            outcome=make_outcome(results=[GOOD, skipped]),
            trigger="manual",
            applied=False,
            dry_run=True,
            admin=False,
            error=None,
            finished_at=1_700_000_000.0,
        )
        window.on_sync_finished(result)
        assert window.source_tree.topLevelItem(0).text(1) == "20.0 ms"
        assert window.source_tree.topLevelItem(1).text(1) == "未等待"
        assert window.status_label.property("level") == "info"
        assert window.status_label.text() == "仅检测"
        assert window.detail_label.text()

    def test_probe_running_and_finished(self, ui_app):
        _application, window = ui_app
        window.set_probe_running(True)
        assert window.test_btn.isEnabled() is False
        assert window.test_btn.text() == "测试中…"
        results = [
            ProbeResult(host="ntp.aliyun.com", port=123, ok=True, offset=0.01, delay=0.02, stratum=2),
            ProbeResult(host="ntp.tencent.com", port=123, ok=False, error="请求超时"),
            ProbeResult(host="ntp.ntsc.ac.cn", port=123, ok=True, offset=0.02, delay=0.03, stratum=3),
        ]
        window.on_probe_finished(results)
        assert window.test_btn.isEnabled() is True
        assert window.test_btn.text() == "测试全部"
        assert "2/3 正常" in window.detail_label.text()
        assert window.source_tree.topLevelItem(0).text(1) == "20.0 ms"
        assert window.source_tree.topLevelItem(1).text(1) == "超时"
        assert window.source_tree.topLevelItem(2).text(1) == "30.0 ms"

    def test_http_fallback_switch_applies(self, ui_app):
        application, window = ui_app
        window._switch_tab(1)
        assert window.sw_http_fallback.isChecked() is True
        window.sw_http_fallback.setChecked(False)
        window._on_apply_settings()
        assert application.config.http_fallback is False
        window.on_config_changed()
        assert window.sw_http_fallback.isChecked() is False

    def test_w32time_ui_states(self, ui_app, monkeypatch):
        from timeseek import w32time

        _application, window = ui_app
        window._switch_tab(1)
        window.set_w32time_busy(True)
        assert window.w32time_btn.isEnabled() is False
        assert window.w32time_btn.text() == "正在修复…"
        window.set_w32time_busy(False)
        ok_status = w32time.W32TimeStatus(registered=True, state="RUNNING", start_type="AUTO", sync_type="NTP", ntp_server="ntp.aliyun.com,0x8")
        window.on_w32time_status(ok_status)
        assert "运行正常" in window.w32time_status_label.text()
        bad = w32time.W32TimeStatus(registered=True, state="STOPPED", start_type="DISABLED", sync_type="NoSync")
        captured = {}
        monkeypatch.setattr(ui_module, "show_message", lambda *a, **k: captured.update(title=a[1], text=a[2]))
        window.on_w32time_repaired(False, "服务未运行", bad)
        assert "需要修复" in window.w32time_status_label.text()
        assert "未运行" in window.w32time_hint.text()
        assert captured["title"] == "Windows 时间服务修复未完成"
        assert window.w32time_btn.isEnabled() is True

    def test_w32time_button_requests_repair(self, ui_app, monkeypatch):
        application, window = ui_app
        requests = []
        monkeypatch.setattr(application, "request_repair_w32time", lambda: requests.append(True) or True)
        window.w32time_btn.click()
        assert requests == [True]

    def test_apply_settings_from_widgets(self, ui_app, tmp_path):
        application, window = ui_app
        window.step_rounds.setValue(4)
        window.step_timeout.setValue(1.5)
        window.step_interval.editor.setValue(15)
        window.sw_scheduled.setChecked(False)
        window.sw_dry_run.setChecked(True)
        window.sw_sync_on_start.setChecked(False)
        window.sw_minimize.setChecked(False)
        window.sw_notify.setChecked(False)
        window._on_apply_settings()
        assert application.config.rounds == 4
        assert application.config.timeout == 1.5
        assert application.config.interval_minutes == 15
        assert application.config.scheduled_enabled is False
        assert application.config.dry_run is True
        assert application.config.sync_on_start is False
        assert application.config.minimize_to_tray is False
        assert application.config.notify is False
        assert application.scheduler.running is False
        assert "已保存并生效" in window.settings_feedback.text()
        loaded = ConfigStore(tmp_path / "config.json").load()
        assert loaded.rounds == 4
        # 再切回定时同步开启
        window.sw_scheduled.setChecked(True)
        window._on_apply_settings()
        assert application.scheduler.running is True
        assert "每 15 分钟" in window.schedule_hint.text()

    def test_config_changed_keeps_unapplied_edits(self, ui_app):
        application, window = ui_app
        window._switch_tab(1)
        window.step_rounds.setValue(7)
        window.sw_notify.setChecked(False)
        window.step_interval.editor.setValue(20)  # 尚未应用
        application.set_theme("dark")  # 触发 on_config_changed
        window.on_config_changed()
        assert window.step_rounds.value() == 7
        assert window.sw_notify.isChecked() is False
        assert window.step_interval.editor.value() == 20
        # 托盘修改间隔时同步到界面
        application.set_interval(60)
        window.on_config_changed()
        assert window.step_interval.editor.value() == 60

    def test_autostart_busy_and_finished(self, ui_app):
        application, window = ui_app
        window.set_autostart_busy(True, True)
        assert window.sw_autostart.isEnabled() is False
        assert window.sw_autostart.isChecked() is True
        assert "正在设置开机自启" in window.autostart_hint.text()
        window.on_autostart_finished(True, "已启用开机自启")
        assert window.sw_autostart.isEnabled() is True
        assert window.autostart_hint.text().startswith("当前状态：")
        assert window.detail_label.text() == "已启用开机自启"
        assert window.sw_autostart.isChecked() is bool(application.autostart_enabled)

    def test_toggle_autostart_click_requests_app(self, ui_app, monkeypatch):
        application, window = ui_app
        requests: list[bool] = []
        monkeypatch.setattr(application, "request_set_autostart", lambda enabled: requests.append(enabled) or True)
        window.sw_autostart.click()
        assert requests == [not application.autostart_enabled]

    def test_toggle_autostart_rejected_restores_switch(self, ui_app, monkeypatch):
        application, window = ui_app
        monkeypatch.setattr(application, "request_set_autostart", lambda enabled: False)
        before = window.sw_autostart.isChecked()
        window.sw_autostart.click()
        assert window.sw_autostart.isChecked() is bool(application.autostart_enabled)
        assert before is bool(application.autostart_enabled)

    def test_source_selection_enables_buttons(self, ui_app):
        _application, window = ui_app
        assert window.btn_edit.isEnabled() is False
        window.source_tree.setCurrentItem(window.source_tree.topLevelItem(1))
        window.source_tree.topLevelItem(1).setSelected(True)
        window._update_source_buttons()
        assert window.btn_edit.isEnabled() is True
        assert window.btn_delete.isEnabled() is True
        assert window.btn_toggle.isEnabled() is True

    def test_open_log_file_creates_and_opens(self, ui_app, monkeypatch, tmp_path):
        _application, window = ui_app
        monkeypatch.setenv("APPDATA", str(tmp_path))
        opened: list[str] = []
        monkeypatch.setattr(window, "_open_path", lambda path: opened.append(str(path)))
        window.open_log_file()
        assert len(opened) == 1
        assert "timeseek-" in opened[0] and opened[0].endswith(".log")
        assert os.path.exists(opened[0])

    def test_open_data_dir_opens(self, ui_app, monkeypatch, tmp_path):
        _application, window = ui_app
        monkeypatch.setenv("APPDATA", str(tmp_path))
        opened: list[str] = []
        monkeypatch.setattr(window, "_open_path", lambda path: opened.append(str(path)))
        window.open_data_dir()
        assert len(opened) == 1
        assert opened[0].endswith("TimeSeek")
        assert os.path.isdir(opened[0])
