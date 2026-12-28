"""PySide6 主窗口：中性配色的圆角界面（深色 / 浅色主题，可跟随系统）。

窗口为无边框半透明：Windows 11 22H2+ 通过 DWM 系统背景（Acrylic）获得
柔和模糊与圆角阴影；旧系统自动降级为自绘的不透明背景。
配色克制：中性灰为主，仅状态圆点/标题使用少量语义色（绿/琥珀/红/蓝）。
"""

from __future__ import annotations

import logging
import os
import webbrowser
from datetime import datetime
from typing import TYPE_CHECKING

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import APP_DESCRIPTION, APP_NAME, APP_TITLE, REPO_URL, __version__, paths
from .config import (
    INTERVAL_MAX,
    INTERVAL_MIN,
    ROUNDS_MAX,
    ROUNDS_MIN,
    TIMEOUT_MAX,
    TIMEOUT_MIN,
    SourceConfig,
    normalize_host,
)
from .icon import load_icon
from .syncer import COLLECT_WINDOW_ERROR
from .themes import (
    Theme,
    build_stylesheet,
    current_theme,
    resolve_theme,
    set_active_theme,
)
from .timeutil import format_ms, format_offset
from .win_effects import DWMSBT_TRANSIENTWINDOW, apply_backdrop

if TYPE_CHECKING:
    from .app import Application, RunResult
    from .syncer import ProbeResult

log = logging.getLogger(__name__)

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
TRIGGER_LABELS = {"manual": "手动", "tray": "托盘", "schedule": "定时", "startup": "启动"}

LEVEL_COLOR_KEYS = {
    "idle": "dot_idle",
    "busy": "busy",
    "ok": "ok",
    "info": "info",
    "warn": "warn",
    "error": "error",
}
MESSAGE_KIND_LEVEL = {
    "info": "info",
    "ok": "ok",
    "warning": "warn",
    "warn": "warn",
    "error": "error",
}


def _source_key(source: SourceConfig | tuple[str, int]) -> tuple[str, int]:
    if isinstance(source, SourceConfig):
        return (source.host.lower(), source.port)
    return (str(source[0]).lower(), int(source[1]))


def repolish(widget: QWidget) -> None:
    """动态属性改变后刷新控件样式。"""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


# ---------------------------------------------------------------------------
# 基础小部件
# ---------------------------------------------------------------------------


class DragArea(QWidget):
    """标题栏拖拽区域：使用系统原生窗口移动，保证流畅。"""

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)


class StatusDot(QWidget):
    """状态指示圆点（纯色，克制）。"""

    def __init__(self, level: str = "idle", theme: Theme | None = None) -> None:
        super().__init__()
        self._level = level
        self._theme = theme or current_theme()
        self.setFixedSize(12, 12)

    def set_level(self, level: str) -> None:
        self._level = level
        self.update()

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = QColor(self._theme.get(LEVEL_COLOR_KEYS.get(self._level, "dot_idle"), "#9CA3AF"))
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        painter.drawEllipse(QRectF(cx - 4.0, cy - 4.0, 8.0, 8.0))


class ToggleSwitch(QAbstractButton):
    """圆角滑动开关（带动画，颜色跟随主题）。"""

    def __init__(self, theme: Theme | None = None) -> None:
        super().__init__()
        self._theme = theme or current_theme()
        self.setCheckable(True)
        self.setFixedSize(38, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._offset = 0.0
        self._anim = QPropertyAnimation(self, b"offset", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float) -> None:
        self._offset = float(value)
        self.update()

    offset = Property(float, _get_offset, _set_offset)

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        target = 1.0 if checked else 0.0
        if not self.isVisible():
            self._set_offset(target)
            return
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(target)
        self._anim.start()

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        super().setChecked(checked)
        if not self.isVisible():
            self._set_offset(1.0 if checked else 0.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        theme = self._theme
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        radius = rect.height() / 2.0
        if self.isChecked():
            color = QColor(theme["switch_on"] if self.isEnabled() else theme["switch_on_disabled"])
            painter.setBrush(color)
            painter.setPen(Qt.NoPen)
        else:
            painter.setBrush(QColor(theme["switch_off"]))
            painter.setPen(QPen(QColor(theme["switch_off_border"]), 1))
        painter.drawRoundedRect(rect, radius, radius)

        knob = 16.0
        x = 3.0 + self._offset * (self.width() - 6.0 - knob)
        y = (self.height() - knob) / 2.0
        painter.setPen(Qt.NoPen)
        painter.setBrush(
            QColor(theme["switch_knob"] if self.isEnabled() else theme["switch_disabled_knob"])
        )
        painter.drawEllipse(QRectF(x, y, knob, knob))


class Stepper(QFrame):
    """紧凑的数值步进器：[−] 数值 [+]，自动限制在范围内。"""

    valueChanged = Signal(float)

    def __init__(
        self,
        minimum: float,
        maximum: float,
        *,
        step: float = 1.0,
        decimals: int = 0,
        value: float | None = None,
        width: int = 104,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("role", "stepper")
        self._min = float(minimum)
        self._max = float(maximum)
        self._step = float(step)
        self._decimals = int(decimals)
        self._value = self._clamp(float(minimum if value is None else value))
        self.setFixedSize(width, 30)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)
        self._minus = QPushButton("−")
        self._minus.setProperty("variant", "stepper")
        self._minus.setFixedSize(26, 24)
        self._minus.setCursor(Qt.PointingHandCursor)
        self._minus.setFocusPolicy(Qt.NoFocus)
        self._minus.clicked.connect(lambda: self._nudge(-1))
        self._label = QLabel()
        self._label.setProperty("role", "stepper-value")
        self._label.setAlignment(Qt.AlignCenter)
        self._plus = QPushButton("+")
        self._plus.setProperty("variant", "stepper")
        self._plus.setFixedSize(26, 24)
        self._plus.setCursor(Qt.PointingHandCursor)
        self._plus.setFocusPolicy(Qt.NoFocus)
        self._plus.clicked.connect(lambda: self._nudge(1))
        layout.addWidget(self._minus)
        layout.addWidget(self._label, 1)
        layout.addWidget(self._plus)
        self._refresh()

    def _clamp(self, value: float) -> float:
        value = round(float(value), self._decimals + 3)
        return max(self._min, min(self._max, value))

    def _format(self) -> str:
        if self._decimals <= 0:
            return f"{self._value:.0f}"
        return f"{self._value:.{self._decimals}f}"

    def _refresh(self) -> None:
        self._label.setText(self._format())
        self._minus.setEnabled(self._value > self._min + 1e-9)
        self._plus.setEnabled(self._value < self._max - 1e-9)

    def _nudge(self, direction: int) -> None:
        new_value = self._clamp(self._value + direction * self._step)
        if abs(new_value - self._value) > 1e-9:
            self._value = new_value
            self._refresh()
            self.valueChanged.emit(self._value)

    def value(self) -> float:
        return self._value

    def setValue(self, value: float) -> None:  # noqa: N802
        clamped = self._clamp(value)
        if abs(clamped - self._value) > 1e-9:
            self._value = clamped
            self._refresh()
            self.valueChanged.emit(self._value)


def _make_button(
    text: str,
    variant: str | None = None,
    *,
    height: int = 32,
    min_width: int | None = None,
    cursor: bool = True,
) -> QPushButton:
    button = QPushButton(text)
    if variant:
        button.setProperty("variant", variant)
    button.setFixedHeight(height)
    if min_width is not None:
        button.setMinimumWidth(min_width)
    if cursor:
        button.setCursor(Qt.PointingHandCursor)
    button.setFocusPolicy(Qt.NoFocus)
    return button


def _make_label(text: str, role: str | None = None, *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    if role:
        label.setProperty("role", role)
    label.setWordWrap(wrap)
    return label


def _divider() -> QFrame:
    line = QFrame()
    line.setProperty("role", "divider")
    line.setFixedHeight(1)
    return line


# ---------------------------------------------------------------------------
# 对话框
# ---------------------------------------------------------------------------


class GlassDialog(QDialog):
    """无边框圆角对话框基类（可拖动，配色跟随当前主题）。"""

    def __init__(self, parent: QWidget | None = None, *, width: int = 400) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self._drag_pos: QPoint | None = None
        self._centered = False
        self.setFixedWidth(width)

    def paintEvent(self, event) -> None:  # noqa: N802
        theme = current_theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        gradient = QLinearGradient(0, 0, 0, self.height())
        top = QColor(theme["dialog_top"])
        bottom = QColor(theme["dialog_bottom"])
        top.setAlpha(252)
        bottom.setAlpha(252)
        gradient.setColorAt(0.0, top)
        gradient.setColorAt(1.0, bottom)
        painter.fillPath(path, gradient)
        painter.setPen(QPen(QColor(theme["dialog_border"]), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

    def _center(self) -> None:
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None and parent.isVisible():
            frame = self.frameGeometry()
            frame.moveCenter(parent.frameGeometry().center())
            self.move(frame.topLeft())
        else:
            screen = QApplication.primaryScreen()
            if screen is not None:
                frame = self.frameGeometry()
                frame.moveCenter(screen.availableGeometry().center())
                self.move(frame.topLeft())

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._centered:
            self._centered = True
            self._center()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)


class MessageDialog(GlassDialog):
    """信息/警告/错误提示对话框。"""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        text: str,
        kind: str = "info",
        ok_text: str = "确定",
    ) -> None:
        super().__init__(parent, width=420)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(StatusDot(MESSAGE_KIND_LEVEL.get(kind, "info")), 0, Qt.AlignVCenter)
        title_label = _make_label(title, "dialog-title", wrap=True)
        header.addWidget(title_label, 1)
        layout.addLayout(header)

        body = _make_label(text, "dialog-body", wrap=True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(body)
        layout.addSpacing(2)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        ok_button = _make_button(ok_text, "primary", height=32, min_width=88)
        ok_button.setDefault(True)
        ok_button.clicked.connect(self.accept)
        buttons.addWidget(ok_button)
        layout.addLayout(buttons)


class ConfirmDialog(GlassDialog):
    """确认对话框。"""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        text: str,
        ok_text: str = "确定",
        cancel_text: str = "取消",
        kind: str = "warn",
    ) -> None:
        super().__init__(parent, width=420)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(StatusDot(MESSAGE_KIND_LEVEL.get(kind, "warn")), 0, Qt.AlignVCenter)
        header.addWidget(_make_label(title, "dialog-title", wrap=True), 1)
        layout.addLayout(header)

        layout.addWidget(_make_label(text, "dialog-body", wrap=True))
        layout.addSpacing(2)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        cancel_button = _make_button(cancel_text, height=32, min_width=80)
        cancel_button.setAutoDefault(False)
        cancel_button.clicked.connect(self.reject)
        ok_button = _make_button(ok_text, "primary", height=32, min_width=88)
        ok_button.setDefault(True)
        ok_button.clicked.connect(self.accept)
        buttons.addWidget(cancel_button)
        buttons.addWidget(ok_button)
        layout.addLayout(buttons)


class SourceDialog(GlassDialog):
    """添加/编辑时间源对话框（校验错误直接显示在窗口内）。"""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        *,
        source: SourceConfig | None = None,
        existing: set[tuple[str, int]] | None = None,
    ) -> None:
        super().__init__(parent, width=420)
        self.result: SourceConfig | None = None
        self._existing = existing or set()
        self._original_key = _source_key(source) if source is not None else None
        self.setWindowTitle(title)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(8)
        layout.addWidget(_make_label(title, "dialog-title"))
        layout.addSpacing(2)

        layout.addWidget(_make_label("服务器地址（域名或 IP）", "hint"))
        self.host_edit = QLineEdit(source.host if source else "")
        self.host_edit.setPlaceholderText("例如 ntp.aliyun.com")
        self.host_edit.setFixedHeight(36)
        self.host_edit.returnPressed.connect(self._on_ok)
        layout.addWidget(self.host_edit)

        port_row = QHBoxLayout()
        port_row.setContentsMargins(0, 6, 0, 2)
        port_row.addWidget(_make_label("端口", "muted"))
        port_row.addStretch(1)
        self.port_stepper = Stepper(
            1, 65535, step=1, decimals=0, value=source.port if source else 123, width=118
        )
        port_row.addWidget(self.port_stepper)
        layout.addLayout(port_row)

        toggle_row = QHBoxLayout()
        toggle_row.setContentsMargins(0, 4, 0, 2)
        toggle_row.addWidget(_make_label("启用该时间源", "muted"))
        toggle_row.addStretch(1)
        self.enabled_switch = ToggleSwitch()
        self.enabled_switch.setChecked(source.enabled if source else True)
        toggle_row.addWidget(self.enabled_switch)
        layout.addLayout(toggle_row)

        self.error_label = _make_label("", "error-inline", wrap=True)
        self.error_label.hide()
        layout.addWidget(self.error_label)
        layout.addSpacing(4)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        cancel_button = _make_button("取消", height=32, min_width=80)
        cancel_button.setAutoDefault(False)
        cancel_button.clicked.connect(self.reject)
        ok_button = _make_button("确定", "primary", height=32, min_width=88)
        ok_button.setDefault(True)
        ok_button.clicked.connect(self._on_ok)
        buttons.addWidget(cancel_button)
        buttons.addWidget(ok_button)
        layout.addLayout(buttons)
        self.host_edit.setFocus()

    def _show_error(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.show()
        self._center()
        self.host_edit.setFocus()
        self.host_edit.selectAll()

    def _on_ok(self) -> None:
        host = normalize_host(self.host_edit.text())
        if not host:
            self._show_error("请输入合法的域名或 IP 地址（不含 http:// 等前缀、路径或空格）。")
            return
        port = int(self.port_stepper.value())
        key = (host.lower(), port)
        if key in self._existing and key != self._original_key:
            self._show_error(f"{host}:{port} 已经在时间源列表中。")
            return
        self.result = SourceConfig(
            host=host, port=port, enabled=bool(self.enabled_switch.isChecked())
        )
        self.accept()


def show_message(parent: QWidget | None, title: str, text: str, kind: str = "info") -> None:
    dialog = MessageDialog(parent, title, text, kind)
    dialog.exec()


def ask_confirm(
    parent: QWidget | None, title: str, text: str, ok_text: str = "确定", kind: str = "warn"
) -> bool:
    dialog = ConfirmDialog(parent, title, text, ok_text=ok_text, kind=kind)
    return dialog.exec() == QDialog.Accepted


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------


class MainWindow(QWidget):
    """TimeSeek 主窗口。所有公开方法均在 Qt 主线程调用。"""

    WINDOW_WIDTH = 600
    WINDOW_HEIGHT = 640
    RADIUS = 14

    def __init__(self, app: "Application") -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.Window)
        self.app = app
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(load_icon())
        self.setFixedSize(self.WINDOW_WIDTH, self.WINDOW_HEIGHT)

        self.theme_name = resolve_theme(app.config.theme)
        self.theme: Theme = set_active_theme(self.theme_name)

        self._closing = False
        self._force_close = False
        self._hidden_in_tray = False
        self._close_hint_shown = False
        self._probe_running = False
        self._autostart_busy = False
        self._glass_enabled = False
        self._glass_applied = False
        self._source_status: dict[tuple[str, int], str] = {}

        self._build_ui()
        self._apply_theme_to_widgets()
        self._load_config_to_vars()
        self._refresh_admin_ui()
        self._refresh_autostart_ui()
        self._refresh_summary_hints()
        self._refresh_sources_tree()
        self._set_status("就绪", "idle")
        self._set_detail("点击「立即同步」并发查询所有时间源并校准系统时间（F5）")

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(250)
        self._clock_timer.timeout.connect(self._update_clock)
        self._clock_timer.start()
        self._update_clock()

        screen = QApplication.primaryScreen()
        if screen is not None:
            frame = self.frameGeometry()
            frame.moveCenter(screen.availableGeometry().center())
            self.move(frame.topLeft())

    # ------------------------------------------------------------------
    # 主题与窗口绘制
    # ------------------------------------------------------------------
    def _apply_theme(self, *, force: bool = False) -> None:
        """根据配置（auto/dark/light）解析并应用主题。"""
        name = resolve_theme(self.app.config.theme)
        theme = set_active_theme(name)
        changed = force or name != self.theme_name or theme is not self.theme
        self.theme_name = name
        self.theme = theme
        if not changed:
            return
        qapp = QApplication.instance()
        if qapp is not None:
            qapp.setStyleSheet(build_stylesheet(theme))
        self._apply_theme_to_widgets()
        if self._glass_applied and self.isVisible():
            try:
                self._glass_enabled = apply_backdrop(
                    int(self.winId()),
                    backdrop=DWMSBT_TRANSIENTWINDOW,
                    dark=(name == "dark"),
                )
            except Exception:  # noqa: BLE001
                log.debug("切换主题时刷新毛玻璃背景失败", exc_info=True)
        self.update()

    def _apply_theme_to_widgets(self) -> None:
        for widget in self.findChildren(StatusDot):
            widget.set_theme(self.theme)
        for widget in self.findChildren(ToggleSwitch):
            widget.set_theme(self.theme)
        self._refresh_theme_button()
        repolish(self.admin_badge)
        repolish(self.status_label)
        self._refresh_sources_tree()

    def _refresh_theme_button(self) -> None:
        if self.theme_name == "dark":
            self.theme_btn.setText("浅色")
            self.theme_btn.setToolTip("切换为浅色主题")
        else:
            self.theme_btn.setText("深色")
            self.theme_btn.setToolTip("切换为深色主题")

    def _on_toggle_theme(self) -> None:
        new_name = "light" if self.theme_name == "dark" else "dark"
        log.info("用户切换主题：%s", "浅色" if new_name == "light" else "深色")
        self.app.set_theme(new_name)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._glass_applied:
            self._glass_applied = True
            QTimer.singleShot(0, self._apply_glass)

    def _apply_glass(self) -> None:
        try:
            hwnd = int(self.winId())
            ok = apply_backdrop(
                hwnd, backdrop=DWMSBT_TRANSIENTWINDOW, dark=(self.theme_name == "dark")
            )
            self._glass_enabled = ok
            log.info(
                "窗口背景：%s（主题：%s）",
                "Windows 11 毛玻璃（DWM 亚克力）" if ok else "自绘纯色背景（系统不支持 DWM 背景）",
                "深色" if self.theme_name == "dark" else "浅色",
            )
            self.update()
        except Exception:  # noqa: BLE001
            log.debug("启用毛玻璃背景失败", exc_info=True)

    def paintEvent(self, event) -> None:  # noqa: N802
        theme = self.theme
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self.RADIUS, self.RADIUS)

        alpha = int(theme["window_alpha"]) - (16 if self._glass_enabled else 0)
        top = QColor(theme["window_top"])
        bottom = QColor(theme["window_bottom"])
        top.setAlpha(max(0, min(255, alpha)))
        bottom.setAlpha(max(0, min(255, alpha)))
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0.0, top)
        gradient.setColorAt(1.0, bottom)
        painter.fillPath(path, gradient)

        # 外描边
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(theme["window_border"]), 1.0))
        painter.drawPath(path)

        # 顶部极细高光
        highlight = QColor(theme["window_highlight"])
        highlight.setAlpha(26 if theme["name"] == "dark" else 150)
        painter.setPen(QPen(highlight, 1.0))
        painter.drawLine(18, 2, self.width() - 18, 2)

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 0, 16, 10)
        outer.setSpacing(0)

        outer.addWidget(self._build_title_bar())
        outer.addWidget(self._build_status_card())

        tab_row = QHBoxLayout()
        tab_row.setContentsMargins(0, 12, 0, 8)
        seg_bar = QFrame()
        seg_bar.setProperty("role", "segment-bar")
        seg_layout = QHBoxLayout(seg_bar)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(2)
        self.tab_sources_btn = _make_button("时间源", "segment", height=28, min_width=84)
        self.tab_sources_btn.setCheckable(True)
        self.tab_sources_btn.setChecked(True)
        self.tab_settings_btn = _make_button("设置", "segment", height=28, min_width=84)
        self.tab_settings_btn.setCheckable(True)
        seg_layout.addWidget(self.tab_sources_btn)
        seg_layout.addWidget(self.tab_settings_btn)
        tab_row.addWidget(seg_bar)
        tab_row.addStretch(1)
        outer.addLayout(tab_row)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_sources_page())
        self.stack.addWidget(self._build_settings_page())
        outer.addWidget(self.stack, 1)

        outer.addWidget(self._build_footer())

        self.tab_sources_btn.clicked.connect(lambda: self._switch_tab(0))
        self.tab_settings_btn.clicked.connect(lambda: self._switch_tab(1))

    def _build_title_bar(self) -> QWidget:
        bar = DragArea()
        bar.setFixedHeight(48)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(2, 8, 0, 0)
        layout.setSpacing(8)

        icon_label = QLabel()
        icon_label.setFixedSize(24, 24)
        icon_label.setPixmap(load_icon().pixmap(QSize(24, 24)))
        layout.addWidget(icon_label, 0, Qt.AlignVCenter)

        layout.addWidget(_make_label("TimeSeek", "app-title"), 0, Qt.AlignVCenter)
        layout.addWidget(_make_label("轻量 Windows 时间同步工具", "subtitle"), 0, Qt.AlignVCenter)
        layout.addStretch(1)

        self.admin_badge = QLabel("普通权限")
        self.admin_badge.setProperty("role", "badge")
        self.admin_badge.setProperty("badge", "user")
        self.admin_badge.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.admin_badge, 0, Qt.AlignVCenter)
        layout.addSpacing(4)

        self.theme_btn = _make_button("浅色", "titlebar", height=26)
        self.theme_btn.setFixedWidth(42)
        self.theme_btn.clicked.connect(self._on_toggle_theme)
        layout.addWidget(self.theme_btn, 0, Qt.AlignVCenter)
        minimize_btn = _make_button("—", "titlebar", height=26)
        minimize_btn.setFixedWidth(28)
        minimize_btn.setToolTip("最小化")
        minimize_btn.clicked.connect(self.showMinimized)
        layout.addWidget(minimize_btn, 0, Qt.AlignVCenter)
        close_btn = _make_button("✕", "close", height=26)
        close_btn.setFixedWidth(28)
        close_btn.setToolTip("关闭（隐藏到托盘）")
        close_btn.clicked.connect(self.close)
        layout.addWidget(close_btn, 0, Qt.AlignVCenter)
        return bar

    def _build_status_card(self) -> QWidget:
        card = QFrame()
        card.setProperty("role", "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.status_dot = StatusDot("idle", self.theme)
        top.addWidget(self.status_dot, 0, Qt.AlignVCenter)
        self.status_label = _make_label("就绪", "headline", wrap=True)
        self.status_label.setProperty("level", "idle")
        self.status_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        top.addWidget(self.status_label, 1)

        clock_col = QVBoxLayout()
        clock_col.setSpacing(0)
        self.clock_label = _make_label("--:--:--", "clock")
        self.clock_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.date_label = _make_label("", "date")
        self.date_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        clock_col.addWidget(self.clock_label)
        clock_col.addWidget(self.date_label)
        top.addLayout(clock_col)
        layout.addLayout(top)

        self.detail_label = _make_label("", "detail", wrap=True)
        self.detail_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.detail_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 4, 0, 0)
        actions.setSpacing(8)
        self.sync_btn = _make_button("立即同步", "primary", height=36, min_width=128)
        self.sync_btn.clicked.connect(self._on_sync_clicked)
        actions.addWidget(self.sync_btn)
        self.elevate_btn = _make_button("以管理员身份运行", height=36)
        self.elevate_btn.clicked.connect(self._on_elevate)
        actions.addWidget(self.elevate_btn)
        actions.addStretch(1)
        self.schedule_hint = _make_label("", "muted")
        actions.addWidget(self.schedule_hint)
        layout.addLayout(actions)
        return card

    def _build_sources_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(
            _make_label(
                "并发查询所有已启用来源，全部失败才重试，按延迟择优 · 双击编辑，右键更多操作",
                "hint",
                wrap=True,
            )
        )

        table_card = QFrame()
        table_card.setProperty("role", "panel")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(6, 4, 6, 6)
        self.source_tree = QTreeWidget()
        self.source_tree.setColumnCount(2)
        self.source_tree.setHeaderLabels(["时间源", "最近状态"])
        self.source_tree.setRootIsDecorated(False)
        self.source_tree.setIndentation(0)
        self.source_tree.setUniformRowHeights(True)
        self.source_tree.setSelectionMode(QTreeWidget.SingleSelection)
        self.source_tree.setFocusPolicy(Qt.NoFocus)
        self.source_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.source_tree.setMouseTracking(True)
        header = self.source_tree.header()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setStretchLastSection(True)
        header.setFixedHeight(28)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.source_tree.setColumnWidth(0, 186)
        self.source_tree.itemDoubleClicked.connect(lambda *_: self._edit_source())
        self.source_tree.itemSelectionChanged.connect(self._update_source_buttons)
        self.source_tree.customContextMenuRequested.connect(self._on_tree_context_menu)
        table_layout.addWidget(self.source_tree)
        layout.addWidget(table_card, 1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 2, 0, 0)
        buttons.setSpacing(6)
        add_btn = _make_button("添加", height=30)
        add_btn.clicked.connect(self._add_source)
        self.btn_edit = _make_button("编辑", height=30)
        self.btn_edit.clicked.connect(self._edit_source)
        self.btn_delete = _make_button("删除", height=30)
        self.btn_delete.clicked.connect(self._delete_source)
        self.btn_toggle = _make_button("启用 / 禁用", height=30)
        self.btn_toggle.clicked.connect(self._toggle_source)
        for button in (add_btn, self.btn_edit, self.btn_delete, self.btn_toggle):
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.test_btn = _make_button("测试全部", "soft", height=30, min_width=92)
        self.test_btn.clicked.connect(self._start_probe)
        buttons.addWidget(self.test_btn)
        layout.addLayout(buttons)
        return page

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        cards = QHBoxLayout()
        cards.setSpacing(10)

        left = QFrame()
        left.setProperty("role", "card")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(14, 12, 14, 12)
        left_layout.setSpacing(4)
        left_layout.addWidget(_make_label("同步策略", "section"))
        self.step_rounds = Stepper(ROUNDS_MIN, ROUNDS_MAX, step=1, decimals=0, value=2, width=104)
        left_layout.addWidget(self._setting_row("最大重试轮数", self.step_rounds))
        self.step_timeout = Stepper(TIMEOUT_MIN, TIMEOUT_MAX, step=0.5, decimals=1, value=2.0, width=104)
        left_layout.addWidget(self._setting_row("单次超时（秒）", self.step_timeout))
        left_layout.addWidget(
            _make_label(
                "每轮并发查询所有启用来源，全部失败才重试；单轮最坏耗时约为超时 + 0.3 秒。",
                "hint",
                wrap=True,
            )
        )
        left_layout.addSpacing(2)
        left_layout.addWidget(_divider())
        left_layout.addSpacing(2)
        self.sw_dry_run = ToggleSwitch()
        left_layout.addWidget(self._toggle_row("模拟模式（只检测，不修改时间）", self.sw_dry_run))
        self.sw_sync_on_start = ToggleSwitch()
        left_layout.addWidget(self._toggle_row("启动后立即同步一次", self.sw_sync_on_start))
        self.sw_minimize = ToggleSwitch()
        left_layout.addWidget(self._toggle_row("关闭窗口时最小化到托盘", self.sw_minimize))
        left_layout.addStretch(1)

        right = QFrame()
        right.setProperty("role", "card")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(14, 12, 14, 12)
        right_layout.setSpacing(4)
        right_layout.addWidget(_make_label("定时 · 通知 · 自启", "section"))
        self.sw_scheduled = ToggleSwitch()
        right_layout.addWidget(self._toggle_row("启用定时同步", self.sw_scheduled))
        self.step_interval = Stepper(INTERVAL_MIN, INTERVAL_MAX, step=1, decimals=0, value=30, width=104)
        right_layout.addWidget(self._setting_row("同步间隔（分钟）", self.step_interval))
        right_layout.addWidget(_make_label("从上次同步完成时开始计时。", "hint", wrap=True))
        right_layout.addSpacing(2)
        right_layout.addWidget(_divider())
        right_layout.addSpacing(2)
        self.sw_notify = ToggleSwitch()
        right_layout.addWidget(self._toggle_row("同步完成后发送系统通知", self.sw_notify))
        right_layout.addSpacing(1)
        self.sw_autostart = ToggleSwitch()
        self.sw_autostart.clicked.connect(self._on_toggle_autostart)
        right_layout.addWidget(self._toggle_row("开机自启", self.sw_autostart))
        self.autostart_hint = _make_label("当前状态：未启用", "hint", wrap=True)
        right_layout.addWidget(self.autostart_hint)
        right_layout.addStretch(1)

        cards.addWidget(left, 1)
        cards.addWidget(right, 1)
        layout.addLayout(cards, 1)

        save_row = QHBoxLayout()
        save_row.setContentsMargins(0, 2, 0, 0)
        save_row.setSpacing(8)
        self.apply_btn = _make_button("应用设置", "primary", height=32, min_width=92)
        self.apply_btn.clicked.connect(self._on_apply_settings)
        defaults_btn = _make_button("恢复默认", height=32, min_width=80)
        defaults_btn.clicked.connect(self._on_restore_defaults)
        save_row.addWidget(self.apply_btn)
        save_row.addWidget(defaults_btn)
        save_row.addStretch(1)
        save_row.addWidget(_make_label("修改后点击「应用设置」生效", "hint"))
        layout.addLayout(save_row)
        return page

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer.setFixedHeight(28)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(2, 2, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(_make_label("日志：%APPDATA%\\TimeSeek\\logs", "hint"), 0, Qt.AlignVCenter)
        layout.addStretch(1)
        log_btn = _make_button("查看日志", "link", height=24)
        log_btn.clicked.connect(self.open_log_file)
        dir_btn = _make_button("数据目录", "link", height=24)
        dir_btn.clicked.connect(self.open_data_dir)
        about_btn = _make_button("关于", "link", height=24)
        about_btn.clicked.connect(self._show_about)
        layout.addWidget(log_btn)
        layout.addWidget(dir_btn)
        layout.addWidget(about_btn)
        return footer

    @staticmethod
    def _setting_row(text: str, control: QWidget) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(8)
        layout.addWidget(QLabel(text))
        layout.addStretch(1)
        layout.addWidget(control)
        return row

    @staticmethod
    def _toggle_row(text: str, switch: ToggleSwitch) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 3, 0, 3)
        layout.setSpacing(8)
        layout.addWidget(QLabel(text), 1)
        layout.addWidget(switch, 0, Qt.AlignRight | Qt.AlignVCenter)
        return row

    def _switch_tab(self, index: int) -> None:
        self.tab_sources_btn.setChecked(index == 0)
        self.tab_settings_btn.setChecked(index == 1)
        self.stack.setCurrentIndex(index)

    # ------------------------------------------------------------------
    # 配置读写与界面刷新
    # ------------------------------------------------------------------
    def _load_config_to_vars(self) -> None:
        cfg = self.app.config
        self.step_rounds.setValue(cfg.rounds)
        self.step_timeout.setValue(cfg.timeout)
        self.step_interval.setValue(cfg.interval_minutes)
        self.sw_scheduled.setChecked(bool(cfg.scheduled_enabled))
        self.sw_dry_run.setChecked(bool(cfg.dry_run))
        self.sw_sync_on_start.setChecked(bool(cfg.sync_on_start))
        self.sw_minimize.setChecked(bool(cfg.minimize_to_tray))
        self.sw_notify.setChecked(bool(cfg.notify))

    def _refresh_admin_ui(self) -> None:
        if self.app.admin:
            self.admin_badge.setText("管理员")
            self.admin_badge.setProperty("badge", "admin")
            self.elevate_btn.hide()
        else:
            self.admin_badge.setText("普通权限")
            self.admin_badge.setProperty("badge", "user")
            self.elevate_btn.show()
        repolish(self.admin_badge)

    def _refresh_autostart_ui(self) -> None:
        if self._autostart_busy:
            return
        self.sw_autostart.setChecked(bool(self.app.autostart_enabled))
        self.autostart_hint.setText(f"当前状态：{self.app.autostart_label}")

    def _refresh_summary_hints(self) -> None:
        cfg = self.app.config
        if cfg.scheduled_enabled:
            self.schedule_hint.setText(f"定时同步：每 {cfg.interval_minutes} 分钟")
        else:
            self.schedule_hint.setText("定时同步：已关闭")

    def _refresh_sources_tree(self, select: int | None = None) -> None:
        previous = self._selected_index()
        if select is None:
            select = previous
        theme = self.theme
        tree = self.source_tree
        tree.blockSignals(True)
        try:
            tree.clear()
            sources = self.app.config.sources
            normal = QColor(theme["ok"])
            failed = QColor(theme["error"])
            idle = QColor(theme["tree_text"])
            disabled = QColor(theme["tree_disabled_text"])
            for index, source in enumerate(sources):
                status = self._source_status.get(_source_key(source), "—")
                if not source.enabled:
                    color = disabled
                    status = f"已禁用 · {status}" if status != "—" else "已禁用"
                elif status.startswith("正常"):
                    color = normal
                elif status.startswith("失败"):
                    color = failed
                else:
                    color = idle
                item = QTreeWidgetItem([source.display(), status])
                item.setForeground(0, QBrush(idle if source.enabled else disabled))
                item.setForeground(1, QBrush(color))
                item.setToolTip(0, f"{source.host}:{source.port}")
                item.setToolTip(1, status)
                tree.addTopLevelItem(item)
            if sources and select is not None and 0 <= select < len(sources):
                tree.setCurrentItem(tree.topLevelItem(select))
        finally:
            tree.blockSignals(False)
        self._update_source_buttons()

    def _selected_index(self) -> int | None:
        item = self.source_tree.currentItem()
        if item is None or not item.isSelected():
            return None
        index = self.source_tree.indexOfTopLevelItem(item)
        return index if index >= 0 else None

    def _update_source_buttons(self) -> None:
        has_selection = self._selected_index() is not None
        for button in (self.btn_edit, self.btn_delete, self.btn_toggle):
            button.setEnabled(has_selection)
        total = len(self.app.config.sources)
        if not self._probe_running:
            self.test_btn.setEnabled(total > 0)
            self.test_btn.setText("测试全部")

    def on_config_changed(self) -> None:
        """配置被应用修改后刷新界面控件（含主题）。"""
        if self._closing:
            return
        self._apply_theme()
        self._load_config_to_vars()
        self._refresh_sources_tree()
        self._refresh_autostart_ui()
        self._refresh_summary_hints()

    # ------------------------------------------------------------------
    # 时钟与状态
    # ------------------------------------------------------------------
    def _update_clock(self) -> None:
        now = datetime.now()
        self.clock_label.setText(now.strftime("%H:%M:%S"))
        self.date_label.setText(f"{now.strftime('%Y-%m-%d')} {WEEKDAYS[now.weekday()]}")

    def _set_status(self, text: str, level: str = "idle") -> None:
        self.status_label.setText(text)
        self.status_label.setProperty("level", level)
        repolish(self.status_label)
        self.status_dot.set_level(level)

    def _set_detail(self, text: str) -> None:
        self.detail_label.setText(text)

    # ------------------------------------------------------------------
    # 同步状态事件
    # ------------------------------------------------------------------
    def _on_sync_clicked(self) -> None:
        self.app.start_sync("manual")

    def on_sync_started(self, trigger: str) -> None:
        if self._closing:
            return
        label = TRIGGER_LABELS.get(trigger, trigger)
        self._set_status(f"正在同步…（{label}）", "busy")
        self._set_detail("正在并发查询时间源，请稍候…")
        self.sync_btn.setEnabled(False)
        self.sync_btn.setText("同步中…")

    def on_sync_finished(self, result: "RunResult") -> None:
        if self._closing:
            return
        self.sync_btn.setEnabled(True)
        self.sync_btn.setText("立即同步")
        if result.outcome.success and result.best is not None:
            if result.applied:
                level = "ok"
            elif result.dry_run:
                level = "info"
            else:
                level = "warn"
        else:
            level = "error"
        self._set_status(result.headline(), level)
        self._set_detail(result.detail())
        for item in result.outcome.results:
            key = _source_key((item.host, item.port))
            if item.ok:
                self._source_status[key] = (
                    f"正常 · 延迟 {format_ms(item.delay)} · 偏差 {format_offset(item.offset)}"
                )
            elif item.error == COLLECT_WINDOW_ERROR:
                self._source_status[key] = "未等待（已有更快来源响应）"
            else:
                self._source_status[key] = f"失败：{item.error or '未知错误'}"
        self._refresh_sources_tree()

    def set_progress(self, message: str) -> None:
        if self._closing:
            return
        self._set_detail(message)

    def show_notice(self, message: str) -> None:
        if self._closing:
            return
        self._set_detail(message)

    def _dialog_parent(self) -> QWidget | None:
        return self if self.is_visible() else None

    def show_error(self, message: str) -> None:
        if self._closing:
            return
        show_message(self._dialog_parent(), "出了点问题", message, "error")

    # ------------------------------------------------------------------
    # 测试全部来源
    # ------------------------------------------------------------------
    def _start_probe(self) -> None:
        self.app.start_probe()

    def set_probe_running(self, running: bool) -> None:
        if self._closing:
            return
        self._probe_running = running
        if running:
            self.test_btn.setEnabled(False)
            self.test_btn.setText("测试中…")
            self._set_detail("正在并发测试全部时间源（每个来源查询一次，不重试）…")
        else:
            self.test_btn.setEnabled(bool(self.app.config.sources))
            self.test_btn.setText("测试全部")

    def on_probe_finished(self, results: "list[ProbeResult]") -> None:
        if self._closing:
            return
        self._probe_running = False
        self.test_btn.setText("测试全部")
        ok_count = 0
        for item in results or []:
            key = _source_key((item.host, item.port))
            if item.ok:
                ok_count += 1
                self._source_status[key] = (
                    f"正常 · 延迟 {format_ms(item.delay)} · 偏差 {format_offset(item.offset)}"
                )
            else:
                self._source_status[key] = f"失败：{item.error or '未知错误'}"
        self._refresh_sources_tree()
        if results:
            self._set_detail(f"时间源测试完成：{ok_count}/{len(results)} 正常（结果已更新到列表）")

    # ------------------------------------------------------------------
    # 时间源操作
    # ------------------------------------------------------------------
    def _style_menu(self, menu: QMenu) -> QMenu:
        menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        menu.setAttribute(Qt.WA_TranslucentBackground, True)
        return menu

    def _on_tree_context_menu(self, pos: QPoint) -> None:
        item = self.source_tree.itemAt(pos)
        if item is None:
            return
        self.source_tree.setCurrentItem(item)
        self._update_source_buttons()
        menu = self._style_menu(QMenu(self))
        edit_action = menu.addAction("编辑…")
        toggle_action = menu.addAction("启用 / 禁用")
        menu.addSeparator()
        delete_action = menu.addAction("删除")
        chosen = menu.exec(self.source_tree.viewport().mapToGlobal(pos))
        if chosen is edit_action:
            self._edit_source()
        elif chosen is toggle_action:
            self._toggle_source()
        elif chosen is delete_action:
            self._delete_source()

    def _add_source(self) -> None:
        sources = list(self.app.config.sources)
        existing = {_source_key(s) for s in sources}
        dialog = SourceDialog(self._dialog_parent(), "添加时间源", existing=existing)
        if dialog.exec() != QDialog.Accepted or dialog.result is None:
            return
        index = self._selected_index()
        insert_at = len(sources) if index is None else index + 1
        sources.insert(insert_at, dialog.result)
        self.app.set_sources(sources)
        self._refresh_sources_tree(select=insert_at)

    def _edit_source(self) -> None:
        index = self._selected_index()
        sources = list(self.app.config.sources)
        if index is None or not 0 <= index < len(sources):
            return
        existing = {_source_key(s) for s in sources}
        dialog = SourceDialog(
            self._dialog_parent(), "编辑时间源", source=sources[index], existing=existing
        )
        if dialog.exec() != QDialog.Accepted or dialog.result is None:
            return
        self._source_status.pop(_source_key(sources[index]), None)
        sources[index] = dialog.result
        self.app.set_sources(sources)
        self._refresh_sources_tree(select=index)

    def _delete_source(self) -> None:
        index = self._selected_index()
        sources = list(self.app.config.sources)
        if index is None or not 0 <= index < len(sources):
            return
        target = sources[index]
        if not ask_confirm(
            self._dialog_parent(),
            "删除时间源",
            f"确定要删除时间源 {target.display()} 吗？",
            ok_text="删除",
            kind="error",
        ):
            return
        removed = sources.pop(index)
        self._source_status.pop(_source_key(removed), None)
        self.app.set_sources(sources)
        new_index = min(index, len(sources) - 1) if sources else None
        self._refresh_sources_tree(select=new_index)

    def _toggle_source(self) -> None:
        index = self._selected_index()
        sources = list(self.app.config.sources)
        if index is None or not 0 <= index < len(sources):
            return
        source = sources[index]
        sources[index] = SourceConfig(source.host, source.port, not source.enabled)
        self.app.set_sources(sources)
        self._refresh_sources_tree(select=index)

    # ------------------------------------------------------------------
    # 设置操作
    # ------------------------------------------------------------------
    def _on_apply_settings(self) -> None:
        saved = self.app.apply_settings(
            rounds=int(self.step_rounds.value()),
            timeout=float(self.step_timeout.value()),
            interval_minutes=int(self.step_interval.value()),
            scheduled_enabled=bool(self.sw_scheduled.isChecked()),
            sync_on_start=bool(self.sw_sync_on_start.isChecked()),
            minimize_to_tray=bool(self.sw_minimize.isChecked()),
            notify=bool(self.sw_notify.isChecked()),
            dry_run=bool(self.sw_dry_run.isChecked()),
        )
        if saved:
            self._set_detail("设置已保存并生效。")

    def _on_restore_defaults(self) -> None:
        if not ask_confirm(
            self._dialog_parent(),
            "恢复默认设置",
            "将同步策略、定时与通知选项恢复为默认值（最多 2 轮、超时 2 秒、定时同步 30 分钟等）。\n时间源与开机自启不受影响，点击「应用设置」后生效。",
            ok_text="填入默认值",
        ):
            return
        self.step_rounds.setValue(2)
        self.step_timeout.setValue(2.0)
        self.step_interval.setValue(30)
        self.sw_scheduled.setChecked(True)
        self.sw_dry_run.setChecked(False)
        self.sw_sync_on_start.setChecked(True)
        self.sw_minimize.setChecked(True)
        self.sw_notify.setChecked(True)
        self._set_detail("已填入默认设置，点击「应用设置」后生效。")

    def _on_elevate(self) -> None:
        self.app.restart_as_admin()

    # ------------------------------------------------------------------
    # 开机自启
    # ------------------------------------------------------------------
    def _on_toggle_autostart(self, checked: bool) -> None:
        if not self.app.request_set_autostart(bool(checked)):
            self.sw_autostart.setChecked(bool(self.app.autostart_enabled))

    def set_autostart_busy(self, busy: bool, target: bool) -> None:
        if self._closing:
            return
        self._autostart_busy = busy
        if busy:
            self.sw_autostart.setChecked(bool(target))
            self.sw_autostart.setEnabled(False)
            self.autostart_hint.setText("正在设置开机自启…如弹出用户账户控制窗口，请选择「是」。")
        else:
            self.sw_autostart.setEnabled(True)

    def on_autostart_finished(self, ok: bool, message: str) -> None:
        if self._closing:
            return
        self._autostart_busy = False
        self.sw_autostart.setEnabled(True)
        self._refresh_autostart_ui()
        self._set_detail(message)
        if not ok and self.is_visible():
            show_message(self, "开机自启设置失败", message, "error")

    # ------------------------------------------------------------------
    # 日志、数据目录与关于
    # ------------------------------------------------------------------
    def open_log_file(self) -> None:
        """用系统默认程序打开日志文件（不存在时先创建）。"""
        target = paths.log_file()
        try:
            paths.ensure_parent(target)
            if not target.exists():
                target.touch()
        except OSError as exc:
            log.warning("无法创建日志文件 %s：%s", target, exc)
        self._open_path(target)

    def open_data_dir(self) -> None:
        try:
            paths.data_dir().mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log.warning("无法创建数据目录：%s", exc)
        self._open_path(paths.data_dir())

    def _open_path(self, path: os.PathLike | str) -> None:
        target = str(path)
        try:
            os.startfile(target)  # type: ignore[attr-defined]  # Windows 专用
            log.info("已用系统默认程序打开：%s", target)
        except OSError as exc:
            log.warning("无法打开 %s：%s", target, exc)
            self.show_error(f"无法打开 {target}：\n{exc}")

    def _open_homepage(self) -> None:
        try:
            webbrowser.open(REPO_URL)
        except Exception as exc:  # noqa: BLE001
            log.warning("无法打开浏览器：%s", exc)

    def _show_about(self) -> None:
        text = (
            f"版本 {__version__} · {APP_DESCRIPTION}\n\n"
            f"日志目录：{paths.log_dir()}\n"
            f"数据目录：{paths.data_dir()}\n"
            f"配置文件：{self.app.store.path}\n\n"
            f"GitHub：{REPO_URL}\n"
            f"技术栈：Python · PySide6（Qt 6）· 纯标准库 SNTP\n"
            f"许可证：MIT"
        )
        show_message(self._dialog_parent(), f"关于 {APP_NAME}", text, "info")

    # ------------------------------------------------------------------
    # 窗口显示、隐藏与退出
    # ------------------------------------------------------------------
    def is_visible(self) -> bool:
        return self.isVisible() and not self.isMinimized() and not self._closing

    def hide_to_tray(self) -> None:
        if self._closing:
            return
        self.hide()
        self._hidden_in_tray = True

    def withdraw_initial(self) -> None:
        self.hide_to_tray()

    def show_and_focus(self) -> None:
        if self._closing:
            return
        self._hidden_in_tray = False
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._force_close:
            event.accept()
            return
        tray = self.app.tray
        if self.app.config.minimize_to_tray and tray is not None and tray.started:
            event.ignore()
            self.hide_to_tray()
            if not self._close_hint_shown:
                self._close_hint_shown = True
                tray.notify(
                    "TimeSeek 已隐藏到系统托盘，仍在后台运行。双击托盘图标可重新打开主窗口。",
                    APP_NAME,
                )
            log.info("主窗口已隐藏到系统托盘")
        else:
            event.accept()
            self._closing = True
            QTimer.singleShot(0, self.app.quit)

    def destroy_for_exit(self) -> None:
        if self._closing and self._force_close:
            return
        self._closing = True
        self._force_close = True
        self._hidden_in_tray = True
        self._clock_timer.stop()
        self.hide()
        application = QApplication.instance()
        if application is not None:
            application.quit()
