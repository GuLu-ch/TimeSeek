"""系统托盘图标与右键菜单（Qt QSystemTrayIcon）。

所有菜单回调只把命令放入应用事件队列，由主线程统一处理；
托盘状态通过 :meth:`TrayIcon.update` 从 :class:`Application` 读取并刷新。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import APP_NAME, APP_TITLE
from .icon import load_icon

if TYPE_CHECKING:
    from .app import Application

log = logging.getLogger(__name__)

INTERVAL_PRESETS = (15, 30, 60, 120)


def _style_popup(menu: QMenu) -> None:
    """让弹出菜单使用圆角半透明外观（样式由全局 QSS 提供）。"""
    menu.setWindowFlags(
        menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint
    )
    menu.setAttribute(Qt.WA_TranslucentBackground, True)


class TrayIcon:
    """封装 QSystemTrayIcon：动态菜单、状态文本与 Windows 系统通知。"""

    def __init__(self, app: "Application") -> None:
        self._app = app
        self._tray: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._started = False
        self._error: str | None = None
        self._status_action: QAction | None = None
        self._autostart_action: QAction | None = None
        self._scheduled_action: QAction | None = None
        self._interval_actions: dict[int, QAction] = {}

    @property
    def started(self) -> bool:
        return self._started

    @property
    def error(self) -> str | None:
        return self._error

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def start(self) -> bool:
        """创建托盘图标与菜单并显示。"""
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                self._error = "系统托盘不可用"
                log.warning("系统托盘不可用，将仅使用主窗口")
                return False
            tray = QSystemTrayIcon(load_icon(), self._app.qt_app)
            tray.setToolTip(APP_TITLE)

            menu = QMenu()
            _style_popup(menu)

            self._add_command(menu, "立即同步", "sync", "tray", bold=True)
            self._add_command(menu, "测试全部时间源", "probe")
            self._add_command(menu, "打开主窗口", "show_window")
            menu.addSeparator()

            self._status_action = QAction(self._app.tray_menu_status(), menu)
            self._status_action.setEnabled(False)
            menu.addAction(self._status_action)
            menu.addSeparator()

            self._autostart_action = QAction("开机自启", menu)
            self._autostart_action.setCheckable(True)
            self._autostart_action.triggered.connect(
                lambda _checked=False: self._enqueue("toggle_autostart")
            )
            menu.addAction(self._autostart_action)

            self._scheduled_action = QAction("定时同步", menu)
            self._scheduled_action.setCheckable(True)
            self._scheduled_action.triggered.connect(
                lambda _checked=False: self._enqueue("toggle_scheduled")
            )
            menu.addAction(self._scheduled_action)

            interval_menu = QMenu("同步间隔", menu)
            _style_popup(interval_menu)
            for minutes in INTERVAL_PRESETS:
                action = QAction(f"每 {minutes} 分钟", interval_menu)
                action.setCheckable(True)
                action.triggered.connect(
                    lambda _checked=False, m=minutes: self._enqueue("set_interval", m)
                )
                interval_menu.addAction(action)
                self._interval_actions[minutes] = action
            menu.addMenu(interval_menu)
            menu.addSeparator()

            self._add_command(menu, "查看日志", "open_log")
            self._add_command(menu, "打开数据目录", "open_data_dir")
            menu.addSeparator()
            self._add_command(menu, "退出", "quit")

            tray.setContextMenu(menu)
            tray.activated.connect(self._on_activated)
            tray.show()

            self._tray = tray
            self._menu = menu
            self._started = True
            self._error = None
            self.update()
            log.info("系统托盘图标已启动（右键菜单：同步/测试/开机自启/定时同步/查看日志等）")
            return True
        except Exception as exc:  # noqa: BLE001 - 托盘失败时降级为仅窗口模式
            self._tray = None
            self._started = False
            self._error = str(exc) or exc.__class__.__name__
            log.warning("创建系统托盘图标失败，将仅使用主窗口：%s", exc)
            return False

    def stop(self) -> None:
        self._started = False
        tray = self._tray
        if tray is None:
            return
        try:
            tray.hide()
            tray.setContextMenu(None)
        except Exception:  # noqa: BLE001 - 退出阶段忽略托盘异常
            log.debug("停止托盘图标时出现异常", exc_info=True)
        self._tray = None
        self._menu = None

    # ------------------------------------------------------------------
    # 更新与通知
    # ------------------------------------------------------------------
    def update(self) -> None:
        """刷新托盘提示、状态行与菜单勾选状态。"""
        tray = self._tray
        if tray is None or not self._started:
            return
        app = self._app
        try:
            tray.setToolTip(app.tray_tooltip())
            if self._status_action is not None:
                self._status_action.setText(app.tray_menu_status())
            if self._autostart_action is not None:
                self._autostart_action.setChecked(bool(app.autostart_enabled))
            if self._scheduled_action is not None:
                self._scheduled_action.setChecked(bool(app.config.scheduled_enabled))
            scheduled_on = bool(app.config.scheduled_enabled)
            for minutes, action in self._interval_actions.items():
                action.setChecked(scheduled_on and app.config.interval_minutes == minutes)
        except Exception:  # noqa: BLE001 - 托盘不可用不影响主流程
            log.debug("刷新托盘菜单失败", exc_info=True)

    def notify(self, message: str, title: str = APP_NAME) -> None:
        """发送 Windows 系统通知（气泡/通知中心）。"""
        tray = self._tray
        if tray is None or not self._started:
            return
        try:
            if not QSystemTrayIcon.supportsMessages():
                log.debug("当前系统托盘不支持消息通知")
                return
            tray.showMessage(title or APP_NAME, message, QSystemTrayIcon.Information, 6000)
        except Exception:  # noqa: BLE001 - 通知失败不影响主流程
            log.debug("发送系统通知失败", exc_info=True)

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------
    def _enqueue(self, name: str, payload=None) -> None:
        self._app.events.put(("cmd", name, payload))

    def _add_command(
        self, menu: QMenu, text: str, command: str, payload=None, *, bold: bool = False
    ) -> QAction:
        action = QAction(text, menu)
        action.triggered.connect(
            lambda _checked=False, c=command, p=payload: self._enqueue(c, p)
        )
        if bold:
            font = action.font()
            font.setBold(True)
            action.setFont(font)
        menu.addAction(action)
        return action

    def _on_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._enqueue("show_window")
