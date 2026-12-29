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
from .icon import load_icon, symbol
from .themes import current_theme

if TYPE_CHECKING:
    from .app import Application

log = logging.getLogger(__name__)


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
        self._autostart_action: QAction | None = None
        self._icons: dict[QAction, str] = {}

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

            menu = self._build_menu()

            tray.setContextMenu(menu)
            tray.activated.connect(self._on_activated)
            tray.show()

            self._tray = tray
            self._menu = menu
            self._started = True
            self._error = None
            self.update()
            log.info("系统托盘图标已启动（右键菜单：立即同步 / 打开主窗口 / 开机自启 / 退出）")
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
        self._icons.clear()

    def _build_menu(self) -> QMenu:
        menu = QMenu()
        menu.setObjectName('tray')
        _style_popup(menu)
        self._sync_action = self._add_command(menu, '立即同步', 'sync', 'tray')
        self._icons[self._sync_action] = 'sync'
        self._icons[self._add_command(menu, '打开主窗口', 'show_window')] = 'window'
        menu.addSeparator()
        self._autostart_action = self._add_command(menu, '开机自启', 'toggle_autostart')
        self._autostart_action.setCheckable(True)
        menu.addSeparator()
        self._icons[self._add_command(menu, '退出', 'quit')] = 'exit'
        menu.aboutToShow.connect(self._refresh_menu)
        self._refresh_menu()
        return menu

    def _refresh_menu(self) -> None:
        app = self._app
        theme = current_theme()
        enabled = bool(app.autostart_enabled)
        # 开机自启开启时：左侧显示绿色对勾图标，文字标注「已开启」，状态一目了然
        self._icons[self._autostart_action] = 'check' if enabled else 'calendar'
        self._autostart_action.setText('开机自启（已开启）' if enabled else '开机自启')
        self._autostart_action.setChecked(enabled)
        for action, name in self._icons.items():
            color = theme['ok'] if action is self._autostart_action and enabled else theme['text_secondary']
            action.setIcon(symbol(name, color))
        self._sync_action.setEnabled(not app.syncing)
        self._sync_action.setText('同步中…' if app.syncing else '立即同步')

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
            self._refresh_menu()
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
