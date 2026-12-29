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
    QTime,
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
    QAbstractSpinBox,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTimeEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import (
    APP_AUTHOR,
    APP_DESCRIPTION,
    APP_NAME,
    APP_TITLE,
    AUTHOR_GITHUB,
    REPO_URL,
    __version__,
    paths,
)
from .config import (
    DEFAULT_INTERVAL_MINUTES,
    DEFAULT_ROUNDS,
    DEFAULT_TIMEOUT,
    INTERVAL_MAX,
    INTERVAL_MIN,
    MAX_DAILY_TIMES,
    ROUNDS_MAX,
    ROUNDS_MIN,
    TIMEOUT_MAX,
    TIMEOUT_MIN,
    SourceConfig,
    normalize_host,
)
from .icon import load_icon, symbol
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
    from .syncer import ProbeResult, SourceResult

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
        self.setFocusPolicy(Qt.StrongFocus)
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
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(theme['input_focus_border']), 2))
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
    button.setFocusPolicy(Qt.TabFocus)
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
    parent: QWidget | None,
    title: str,
    text: str,
    ok_text: str = "确定",
    cancel_text: str = "取消",
    kind: str = "warn",
) -> bool:
    dialog = ConfirmDialog(parent, title, text, ok_text=ok_text, cancel_text=cancel_text, kind=kind)
    return dialog.exec() == QDialog.Accepted


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------


class SpinField(QWidget):
    """带自定义上下箭头的数字 / 时间输入框（替代系统默认的细小箭头）。"""

    def __init__(self, editor, width: int, *, step: int = 1) -> None:
        super().__init__()
        self.setProperty('role', 'stepper')
        self.editor = editor
        self._step = step
        self.setFixedSize(width, 31)
        editor.setButtonSymbols(QAbstractSpinBox.NoButtons)
        editor.setFrame(False)
        editor.setAlignment(Qt.AlignCenter)
        editor.setProperty('variant', 'bare')
        editor.setFocusPolicy(Qt.StrongFocus)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 4, 0)
        layout.setSpacing(2)
        layout.addWidget(editor, 1)
        column = QVBoxLayout()
        column.setSpacing(0)
        column.setContentsMargins(0, 3, 0, 3)
        self.up_btn = self._arrow('up', 1)
        self.down_btn = self._arrow('down', -1)
        column.addWidget(self.up_btn)
        column.addWidget(self.down_btn)
        layout.addLayout(column)

    def _arrow(self, name: str, direction: int) -> QPushButton:
        button = _make_button('', 'titlebar', height=13)
        button.setFixedWidth(18)
        button.setAccessibleName('增加' if direction > 0 else '减少')
        button.clicked.connect(lambda: self.editor.stepBy(self._step * direction))
        button._symbol_name = name  # type: ignore[attr-defined]
        return button

    def refresh_icons(self, color: str) -> None:
        for button in self.findChildren(QPushButton):
            name = getattr(button, '_symbol_name', None)
            if name:
                button.setIcon(symbol(name, color, 10))


class MainWindow(QWidget):
    """TimeSeek 主窗口。所有公开方法均在 Qt 主线程调用。"""

    WINDOW_WIDTH = 488
    WINDOW_HEIGHT = 500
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
        self._source_status: dict[tuple[str, int], ProbeResult | SourceResult] = {}
        self._symbols: list[tuple[QPushButton, str]] = []

        self._build_ui()
        self._apply_theme_to_widgets()
        self._load_config_to_vars()
        self._refresh_admin_ui()
        self._refresh_autostart_ui()
        self._refresh_summary_hints()
        self._refresh_sources_tree()
        self._set_status("就绪", "idle")
        self._set_detail("")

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
        for field in self.findChildren(SpinField):
            field.refresh_icons(self.theme['text_muted'])
        if hasattr(self, '_daily_times'):
            self._render_daily_times()
        for button, name in self._symbols:
            button.setIcon(symbol(name, self.theme['text_secondary']))
        self._refresh_theme_button()
        repolish(self.admin_badge)
        repolish(self.status_label)
        self._refresh_sources_tree()

    def _refresh_theme_button(self) -> None:
        dark = self.theme_name == 'dark'
        self.theme_btn.setIcon(symbol('light' if dark else 'dark', self.theme['text_secondary']))
        self.theme_btn.setToolTip('切换为浅色主题' if dark else '切换为深色主题')
        self.theme_btn.setAccessibleName(self.theme_btn.toolTip())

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

        alpha = int(theme["window_alpha"]) - 6 if self._glass_enabled else 255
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

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 0, 18, 12)
        outer.setSpacing(0)
        outer.addWidget(self._build_title_bar())
        outer.addWidget(_divider())
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_sources_page())
        self.stack.addWidget(self._build_settings_page())
        outer.addWidget(self.stack, 1)
        self._home_height = self.stack.widget(0).sizeHint().height()
        self.sync_btn.setShortcut('F5')
        self._switch_tab(0)

    def _fit_height(self) -> None:
        """窗口高度贴合当前内容：主页固定 5 行列表，设置页按按间隔 / 每天定时分别取紧凑高度。"""
        if self.stack.currentIndex() == 0:
            content = self._home_height
        elif self.daily_btn.isChecked():
            content = self._settings_interval_height + self._settings_extra
        else:
            content = self._settings_interval_height
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry().height() - 40 if screen is not None else 900
        self.setFixedSize(self.WINDOW_WIDTH, max(420, min(available, content + 61)))

    def _icon_button(self, name, tooltip, slot, *, variant='titlebar'):
        button = _make_button('', variant, height=30)
        button.setFixedWidth(30)
        button.setAccessibleName(tooltip)
        button.setToolTip(tooltip)
        button.clicked.connect(slot)
        self._symbols.append((button, name))
        return button

    def _build_title_bar(self) -> QWidget:
        bar = DragArea()
        bar.setFixedHeight(48)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        icon_label = QLabel()
        icon_label.setFixedSize(24, 24)
        icon_label.setPixmap(load_icon().pixmap(QSize(24, 24)))
        layout.addWidget(icon_label, 0, Qt.AlignVCenter)

        layout.addSpacing(3)
        self.back_btn = self._icon_button('back', '返回主页', lambda: self._switch_tab(0))
        self.title = _make_label(APP_NAME, 'app-title')
        layout.addWidget(self.back_btn)
        layout.addWidget(self.title)

        self.admin_badge = QLabel("普通权限")
        self.admin_badge.setProperty("role", "badge")
        self.admin_badge.setProperty("badge", "user")
        self.admin_badge.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.admin_badge, 0, Qt.AlignVCenter)
        layout.addStretch(1)
        self.theme_btn = self._icon_button('light', '切换主题', self._on_toggle_theme)
        self.settings_btn = self._icon_button('settings', '设置', lambda: self._switch_tab(1))
        layout.addWidget(self.theme_btn)
        layout.addWidget(self.settings_btn)
        layout.addSpacing(6)
        layout.addWidget(self._icon_button('minimize', '最小化', self.showMinimized))
        layout.addWidget(self._icon_button('close', '关闭', self.close, variant='close'))
        return bar

    def _build_status_card(self) -> QWidget:
        card = QWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        clock_col = QVBoxLayout()
        clock_col.setSpacing(0)
        self.clock_label = _make_label("--:--:--", "clock")
        self.date_label = _make_label("", "date")
        clock_col.addWidget(self.clock_label)
        clock_col.addWidget(self.date_label)
        top.addLayout(clock_col)
        top.addStretch()
        actions = QVBoxLayout()
        actions.setSpacing(2)
        self.sync_btn = _make_button('立即同步', 'primary', height=36, min_width=122)
        self.sync_btn.setToolTip('立即同步 (F5)')
        self.sync_btn.clicked.connect(self._on_sync_clicked)
        self.elevate_btn = _make_button('以管理员身份运行', 'link', height=22)
        self.elevate_btn.clicked.connect(self._on_elevate)
        actions.addWidget(self.sync_btn)
        actions.addWidget(self.elevate_btn)
        top.addLayout(actions)
        layout.addLayout(top)
        status = QHBoxLayout()
        status.setSpacing(6)
        self.status_dot = StatusDot('idle', self.theme)
        self.status_label = _make_label('就绪', 'headline')
        self.detail_label = _make_label('', 'detail')
        self.detail_label.setTextFormat(Qt.PlainText)
        self.detail_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        status.addWidget(self.status_dot)
        status.addWidget(self.status_label)
        status.addWidget(self.detail_label, 1)
        layout.addLayout(status)
        return card

    def _build_sources_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self._build_status_card())
        layout.addSpacing(2)
        self.schedule_hint = _make_button('', 'nav', height=34)
        self._symbols.append((self.schedule_hint, 'clock'))
        self.schedule_arrow = QLabel(self.schedule_hint)
        self.schedule_arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        arrow_layout = QHBoxLayout(self.schedule_hint)
        arrow_layout.setContentsMargins(0, 0, 10, 0)
        arrow_layout.addStretch()
        arrow_layout.addWidget(self.schedule_arrow)
        self.schedule_hint.setToolTip('设置自动同步')
        self.schedule_hint.clicked.connect(self.open_schedule)
        layout.addWidget(self.schedule_hint)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(4)
        toolbar.addWidget(_make_label('时间源', 'section'))
        self.source_count = _make_label('', 'muted')
        toolbar.addWidget(self.source_count)
        toolbar.addStretch()
        self.test_btn = _make_button('测试全部', 'compact', height=28)
        self.test_btn.clicked.connect(self._start_probe)
        toolbar.addWidget(self.test_btn)
        add_btn = _make_button('添加', 'compact', height=28)
        self._symbols.append((add_btn, 'add'))
        add_btn.clicked.connect(self._add_source)
        toolbar.addWidget(add_btn)
        layout.addLayout(toolbar)

        table_card = QFrame()
        table_card.setProperty("role", "panel")
        # 固定显示 5 行时间源（表头 28 + 5 × 39 行高 + 上下边距），更多来源在列表内滚动
        table_card.setFixedHeight(28 + 5 * 39 + 6)
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(7, 2, 7, 3)
        self.source_tree = QTreeWidget()
        self.source_tree.setHeaderLabels(['服务器', '延迟', '偏差', ''])
        self.source_tree.setRootIsDecorated(False)
        self.source_tree.setIndentation(0)
        self.source_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.source_tree.setSelectionMode(QTreeWidget.SingleSelection)
        self.source_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.source_tree.setMouseTracking(True)
        header = self.source_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setFixedHeight(28)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for column, width in ((1, 88), (2, 102), (3, 36)):
            self.source_tree.setColumnWidth(column, width)
        self.source_tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.source_tree.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.source_tree.itemDoubleClicked.connect(lambda *_: self._edit_source())
        self.source_tree.itemSelectionChanged.connect(self._update_source_buttons)
        self.source_tree.customContextMenuRequested.connect(self._on_tree_context_menu)
        self.source_menu = self._style_menu(QMenu(self))
        self.btn_edit = self.source_menu.addAction('编辑', self._edit_source)
        self.btn_toggle = self.source_menu.addAction('禁用', self._toggle_source)
        self.source_menu.addSeparator()
        self.btn_delete = self.source_menu.addAction('删除', self._delete_source)
        table_layout.addWidget(self.source_tree)
        layout.addWidget(table_card)
        layout.addStretch(1)
        layout.addWidget(self._build_footer())
        return page

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 2)
        layout.setSpacing(10)
        automatic = self._settings_group(layout)
        self.sw_scheduled = ToggleSwitch()
        self.sw_scheduled.setAccessibleName('自动同步')
        automatic.addWidget(self._setting_row('自动同步', self.sw_scheduled))
        self.schedule_controls = QWidget()
        schedule = QVBoxLayout(self.schedule_controls)
        schedule.setContentsMargins(0, 0, 0, 0)
        schedule.setSpacing(6)
        modes = QFrame()
        modes.setProperty('role', 'segment-bar')
        buttons = QHBoxLayout(modes)
        buttons.setContentsMargins(3, 3, 3, 3)
        buttons.setSpacing(0)
        self.interval_btn = _make_button('按间隔', 'segment', height=26)
        self.daily_btn = _make_button('每天定时', 'segment', height=26)
        for button in (self.interval_btn, self.daily_btn):
            button.setCheckable(True)
            buttons.addWidget(button)
        schedule.addWidget(modes)

        # 按间隔：每 N 分钟
        interval_page = QWidget()
        interval_row = QHBoxLayout(interval_page)
        interval_row.setContentsMargins(0, 0, 0, 0)
        spin = QSpinBox()
        spin.setRange(INTERVAL_MIN, INTERVAL_MAX)
        self.step_interval = SpinField(spin, 118, step=5)
        spin.setAccessibleName('同步间隔（分钟）')
        interval_row.addWidget(self._setting_row('每', self.step_interval))
        interval_row.addWidget(QLabel('分钟'), 0, Qt.AlignVCenter)
        interval_row.addStretch(1)

        # 每天定时：可添加多个时刻（类似闹钟）
        daily_page = QWidget()
        daily = QVBoxLayout(daily_page)
        daily.setContentsMargins(0, 0, 0, 0)
        daily.setSpacing(4)
        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        time_edit = QTimeEdit(QTime(9, 0))
        time_edit.setDisplayFormat('HH:mm')
        time_edit.setWrapping(True)
        time_edit.setAccessibleName('添加定时时刻')
        self.time_field = SpinField(time_edit, 118)
        add_row.addWidget(self._setting_row('添加时刻', self.time_field))
        add_row.addStretch(1)
        self.add_time_btn = _make_button('添加', height=30)
        self._symbols.append((self.add_time_btn, 'add'))
        self.add_time_btn.clicked.connect(self._add_daily_time)
        add_row.addWidget(self.add_time_btn)
        self.daily_count = _make_label(f'0/{MAX_DAILY_TIMES}', 'hint')
        add_row.addWidget(self.daily_count)
        daily.addLayout(add_row)
        # 固定高度的滚动区：约显示两条，添加更多时内部滚动，不会把窗口撑高
        self.daily_scroll = QScrollArea()
        self.daily_scroll.setObjectName('dailyScroll')
        self.daily_scroll.setWidgetResizable(True)
        self.daily_scroll.setFrameShape(QFrame.NoFrame)
        self.daily_scroll.setFixedHeight(82)
        self.daily_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.daily_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.daily_scroll.viewport().setAutoFillBackground(False)
        container = QWidget()
        container.setObjectName('dailyList')
        self.daily_rows = QVBoxLayout(container)
        self.daily_rows.setContentsMargins(0, 0, 4, 0)
        self.daily_rows.setSpacing(4)
        self.daily_rows.setAlignment(Qt.AlignTop)
        self.daily_scroll.setWidget(container)
        daily.addWidget(self.daily_scroll)

        # 只显示当前模式的控件，按间隔模式不再为每天定时预留空白
        self.interval_page = interval_page
        self.daily_page = daily_page
        self.schedule_fields = QWidget()
        fields_layout = QVBoxLayout(self.schedule_fields)
        fields_layout.setContentsMargins(0, 0, 0, 0)
        fields_layout.setSpacing(0)
        fields_layout.addWidget(interval_page)
        fields_layout.addWidget(daily_page)
        daily_page.hide()
        schedule.addWidget(self.schedule_fields)
        automatic.addWidget(self.schedule_controls)
        self._daily_times: list[str] = []
        self.interval_btn.clicked.connect(lambda: self._select_mode(False))
        self.daily_btn.clicked.connect(lambda: self._select_mode(True))
        self.sw_scheduled.toggled.connect(self._update_schedule_preview)

        options = self._settings_group(layout)
        strategy = QHBoxLayout()
        strategy.setSpacing(22)
        self.step_rounds = Stepper(ROUNDS_MIN, ROUNDS_MAX, value=DEFAULT_ROUNDS, width=96)
        self.step_timeout = Stepper(TIMEOUT_MIN, TIMEOUT_MAX, step=0.5, decimals=1, value=DEFAULT_TIMEOUT, width=96)
        strategy.addWidget(self._setting_row('最多轮数', self.step_rounds), 1)
        strategy.addWidget(self._setting_row('超时（秒）', self.step_timeout), 1)
        options.addLayout(strategy)
        self.sw_dry_run = ToggleSwitch()
        self.sw_sync_on_start = ToggleSwitch()
        self.sw_minimize = ToggleSwitch()
        self.sw_notify = ToggleSwitch()
        self.sw_http_fallback = ToggleSwitch()
        self.sw_http_fallback.setAccessibleName('HTTP 时间兜底')
        self.sw_autostart = ToggleSwitch()
        self.sw_autostart.setAccessibleName('开机自启')
        for label, switch in (
            ('仅检测，不修改系统时间', self.sw_dry_run),
            ('启动后立即同步', self.sw_sync_on_start),
            ('同步完成后通知', self.sw_notify),
            ('关闭窗口时隐藏到托盘', self.sw_minimize),
        ):
            options.addWidget(_divider())
            options.addWidget(self._setting_row(label, switch))
        options.addWidget(_divider())
        options.addWidget(self._setting_row('NTP 全部失败时使用网络时间兜底', self.sw_http_fallback))
        autostart = self._settings_group(layout)
        self.sw_autostart.clicked.connect(self._on_toggle_autostart)
        login = QHBoxLayout()
        login.addWidget(QLabel('开机自启'))
        self.autostart_hint = _make_label('', 'hint')
        login.addWidget(self.autostart_hint, 1)
        login.addWidget(self.sw_autostart)
        autostart.addLayout(login)

        # Windows 时间服务（w32time）诊断与一键修复
        w32 = self._settings_group(layout)
        w32_row = QHBoxLayout()
        w32_row.addWidget(_make_label('Windows 时间服务', 'section'), 1)
        self.w32time_btn = _make_button('一键修复', height=28)
        self._symbols.append((self.w32time_btn, 'sync'))
        self.w32time_btn.clicked.connect(lambda: self.app.request_repair_w32time())
        w32_row.addWidget(self.w32time_btn)
        w32.addLayout(w32_row)
        self.w32time_status_label = _make_label('正在读取 Windows 时间服务状态…', 'muted', wrap=True)
        w32.addWidget(self.w32time_status_label)
        self.w32time_hint = _make_label('', 'hint', wrap=True)
        w32.addWidget(self.w32time_hint)
        layout.addStretch(1)

        save_row = QHBoxLayout()
        save_row.setContentsMargins(0, 2, 0, 0)
        save_row.setSpacing(8)
        self.apply_btn = _make_button("应用设置", "primary", height=32, min_width=92)
        self.apply_btn.clicked.connect(self._on_apply_settings)
        defaults_btn = _make_button("恢复默认", height=32, min_width=80)
        defaults_btn.clicked.connect(self._on_restore_defaults)
        save_row.addWidget(defaults_btn)
        self.settings_feedback = _make_label('', 'muted')
        save_row.addStretch(1)
        save_row.addWidget(self.settings_feedback)
        save_row.addWidget(self.apply_btn)
        layout.addLayout(save_row)
        # 在两种模式都可见时测量：含每天定时列表的完整高度，以及列表比「按间隔」多出的高度
        self.interval_page.setVisible(True)
        self.daily_page.setVisible(True)
        self._settings_extra = max(
            0, self.daily_page.sizeHint().height() - self.interval_page.sizeHint().height()
        )
        self._select_mode(False)
        # 按间隔模式下的自然高度（此时每天定时列表隐藏，不含多余空白）
        self._settings_interval_height = page.sizeHint().height()
        return page

    @staticmethod
    def _settings_group(layout):
        frame = QFrame()
        frame.setProperty('role', 'card')
        group = QVBoxLayout(frame)
        group.setContentsMargins(14, 10, 14, 10)
        group.setSpacing(5)
        layout.addWidget(frame)
        return group

    def _select_mode(self, daily: bool) -> None:
        self.interval_btn.setChecked(not daily)
        self.daily_btn.setChecked(daily)
        self.interval_page.setVisible(not daily)
        self.daily_page.setVisible(daily)
        self._update_schedule_preview()
        if self.stack.currentIndex() == 1:
            self._fit_height()

    def _update_schedule_preview(self) -> None:
        enabled = self.sw_scheduled.isChecked()
        self.schedule_controls.setEnabled(enabled)
        self.add_time_btn.setEnabled(enabled and len(self._daily_times) < MAX_DAILY_TIMES)

    def _add_daily_time(self) -> None:
        text = self.time_field.editor.time().toString('HH:mm')
        if text in self._daily_times:
            self.settings_feedback.setText(f'{text} 已在列表中')
            return
        if len(self._daily_times) >= MAX_DAILY_TIMES:
            self.settings_feedback.setText(f'最多添加 {MAX_DAILY_TIMES} 个时刻')
            return
        self._daily_times.append(text)
        self._daily_times.sort()
        self.settings_feedback.clear()
        self._render_daily_times()

    def _on_remove_daily_clicked(self, index: int) -> None:
        if not 0 <= index < len(self._daily_times):
            return
        text = self._daily_times[index]
        if not ask_confirm(
            self._dialog_parent(),
            '删除定时时刻',
            f'确定要删除每天 {text} 的同步时刻吗？',
            ok_text='删除',
            cancel_text='取消',
            kind='error',
        ):
            return
        self._remove_daily_time(index)

    def _remove_daily_time(self, index: int) -> None:
        if 0 <= index < len(self._daily_times):
            self._daily_times.pop(index)
            self.settings_feedback.clear()
            self._render_daily_times()

    def _render_daily_times(self) -> None:
        while self.daily_rows.count():
            item = self.daily_rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.daily_count.setText(f'{len(self._daily_times)}/{MAX_DAILY_TIMES}')
        for index, text in enumerate(self._daily_times):
            row = QFrame()
            row.setProperty('role', 'panel')
            row.setFixedHeight(38)
            layout = QHBoxLayout(row)
            layout.setContentsMargins(12, 2, 4, 2)
            clock = QLabel()
            clock.setPixmap(symbol('clock', self.theme['text_muted'], 14).pixmap(14, 14))
            layout.addWidget(clock)
            layout.addWidget(_make_label(f'每天 {text} 同步'))
            layout.addStretch(1)
            remove = _make_button('', 'titlebar', height=26)
            remove.setFixedSize(26, 26)
            remove.setIcon(symbol('close', self.theme['text_muted'], 12))
            remove.setAccessibleName(f'删除 {text}')
            remove.setToolTip('删除该时刻')
            remove.clicked.connect(lambda _=False, i=index: self._on_remove_daily_clicked(i))
            layout.addWidget(remove)
            self.daily_rows.addWidget(row)
        # 新内容加入后滚到底部，方便看到刚添加的时刻
        QTimer.singleShot(0, self._scroll_daily_to_end)
        self._update_schedule_preview()

    def _scroll_daily_to_end(self) -> None:
        bar = self.daily_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def open_schedule(self) -> None:
        self._switch_tab(1)
        self.sw_scheduled.setFocus()

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer.setFixedHeight(28)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(2, 2, 0, 0)
        layout.setSpacing(2)
        log_btn = _make_button("查看日志", "link", height=24)
        self._symbols.append((log_btn, 'log'))
        log_btn.clicked.connect(self.open_log_file)
        dir_btn = _make_button("数据目录", "link", height=24)
        dir_btn.clicked.connect(self.open_data_dir)
        about_btn = _make_button("关于", "link", height=24)
        about_btn.clicked.connect(self._show_about)
        layout.addWidget(log_btn)
        layout.addStretch(1)
        layout.addWidget(dir_btn)
        layout.addWidget(about_btn)
        return footer

    @staticmethod
    def _setting_row(text: str, control: QWidget) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(8)
        control.setAccessibleName(text)
        layout.addWidget(QLabel(text))
        layout.addStretch(1)
        layout.addWidget(control)
        return row

    def _switch_tab(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.settings_btn.setVisible(index == 0)
        self.back_btn.setVisible(index == 1)
        self.title.setText('设置' if index else APP_NAME)
        self._fit_height()

    # ------------------------------------------------------------------
    # 配置读写与界面刷新
    # ------------------------------------------------------------------
    def _load_config_to_vars(self) -> None:
        cfg = self.app.config
        self._saved_schedule = self._schedule_signature()
        self.step_rounds.setValue(cfg.rounds)
        self.step_timeout.setValue(cfg.timeout)
        self.step_interval.editor.setValue(cfg.interval_minutes)
        self.sw_scheduled.setChecked(bool(cfg.scheduled_enabled))
        self._daily_times = list(cfg.daily_times)
        self._select_mode(cfg.schedule_mode == "daily")
        self._render_daily_times()
        self.sw_dry_run.setChecked(bool(cfg.dry_run))
        self.sw_sync_on_start.setChecked(bool(cfg.sync_on_start))
        self.sw_minimize.setChecked(bool(cfg.minimize_to_tray))
        self.sw_notify.setChecked(bool(cfg.notify))
        self.sw_http_fallback.setChecked(bool(cfg.http_fallback))

    def _schedule_signature(self):
        cfg = self.app.config
        return (cfg.scheduled_enabled, cfg.interval_minutes, cfg.schedule_mode, tuple(cfg.daily_times))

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
        self.schedule_arrow.setPixmap(symbol('next', self.theme['text_muted'], 12).pixmap(12, 12))
        self._last_hint_refresh = datetime.now()
        if not cfg.scheduled_enabled:
            self.schedule_hint.setText("自动同步已关闭")
            self.schedule_hint.setToolTip("点击设置自动同步")
            return
        if cfg.schedule_mode == "daily" and cfg.daily_times:
            when = self.app.next_automatic_sync_text()
            extra = f" · 共 {len(cfg.daily_times)} 个时刻" if len(cfg.daily_times) > 1 else ""
            self.schedule_hint.setText(f"下次自动同步 {when}{extra}")
            self.schedule_hint.setToolTip("每天 " + "、".join(cfg.daily_times))
        else:
            when = self.app.next_automatic_sync_text()
            self.schedule_hint.setText(f"下次自动同步 {when} · 每 {cfg.interval_minutes} 分钟")
            self.schedule_hint.setToolTip("按间隔自动同步")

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
            self.source_count.setText(str(len(sources)))
            idle = QColor(theme["tree_text"])
            disabled = QColor(theme["tree_disabled_text"])
            for index, source in enumerate(sources):
                result = self._source_status.get(_source_key(source))
                delay, offset = '待检测', '—'
                color = QColor(theme['text_muted'])
                description = ''
                if not source.enabled:
                    delay = '已禁用'
                    color = disabled
                elif result and result.ok:
                    delay, offset = format_ms(result.delay), format_offset(result.offset)
                    color = idle
                elif result and result.error == COLLECT_WINDOW_ERROR:
                    delay = '未等待'
                    description = '已有更快来源响应'
                elif result:
                    delay = '超时' if '超时' in (result.error or '') else '失败'
                    color = QColor(theme['error'])
                    description = result.error or '未知错误'
                item = QTreeWidgetItem([source.display(), delay, offset, ''])
                item.setForeground(0, QBrush(idle if source.enabled else disabled))
                item.setForeground(1, QBrush(color))
                item.setForeground(2, QBrush(idle if source.enabled else disabled))
                item.setToolTip(0, source.display())
                item.setToolTip(1, description)
                tree.addTopLevelItem(item)
                more = _make_button('', 'titlebar', height=28)
                more.setIcon(symbol('more', theme['text_secondary']))
                more.setToolTip('更多操作')
                more.setAccessibleName(f'{source.display()} 的更多操作')
                more.clicked.connect(lambda checked=False, i=index: self._open_source_actions(i))
                tree.setItemWidget(item, 3, more)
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
        index = self._selected_index()
        has_selection = index is not None
        if has_selection:
            self.btn_toggle.setText('禁用' if self.app.config.sources[index].enabled else '启用')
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
        # 切换主题或从托盘更改设置时，保留其他尚未应用的编辑（仅同步自动同步相关控件）。
        self._apply_theme()
        cfg = self.app.config
        signature = self._schedule_signature()
        if signature != self._saved_schedule:
            self.sw_scheduled.setChecked(cfg.scheduled_enabled)
            self._daily_times = list(cfg.daily_times)
            self._select_mode(cfg.schedule_mode == "daily")
            self.step_interval.editor.setValue(cfg.interval_minutes)
            self._render_daily_times()
            self._saved_schedule = signature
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
        # 「约 N 分钟后」会随时间变化，每 30 秒刷新一次主页提示
        if not hasattr(self, "_last_hint_refresh") or (now - self._last_hint_refresh).total_seconds() >= 30:
            self._refresh_summary_hints()

    def _set_status(self, text: str, level: str = "idle") -> None:
        self.status_label.setText(text)
        self.status_label.setProperty("level", level)
        repolish(self.status_label)
        self.status_dot.set_level(level)

    def _set_detail(self, text: str) -> None:
        self.detail_label.setToolTip(text)
        available = self.WINDOW_WIDTH - 76 - self.status_label.sizeHint().width()
        self.detail_label.setText(self.detail_label.fontMetrics().elidedText(
            text.replace('\n', ' · '), Qt.ElideRight, max(0, available)
        ))

    # ------------------------------------------------------------------
    # 同步状态事件
    # ------------------------------------------------------------------
    def _on_sync_clicked(self) -> None:
        if not self.app.admin and not self.app.config.dry_run:
            # 普通权限且未开启模拟模式：修改系统时间需要管理员权限，直接提示并可一键提权重启
            if ask_confirm(
                self._dialog_parent(),
                '需要管理员权限',
                '修改系统时间需要以管理员身份启动 TimeSeek。\n是否立即以管理员身份重新启动？',
                ok_text='以管理员身份启动',
                cancel_text='取消',
                kind='warn',
            ):
                self.app.restart_as_admin()
            return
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
        if level == 'error':
            headline = '同步失败'
            summary = result.error or result.outcome.error or '详情见日志'
        elif level == 'warn':
            headline = '未校准'
            summary = f'偏差 {format_offset(result.best.offset)}  ·  {result.error}'
        else:
            headline = '时间已校准' if result.applied else '仅检测'
            metric = '修正' if result.applied else '偏差'
            summary = f'{result.best.display()}  ·  {metric} {format_offset(result.best.offset)}'
        self._set_status(headline, level)
        self._set_detail(summary)
        self.detail_label.setToolTip(f"{summary}\n{result.detail()}")
        for item in result.outcome.results:
            self._source_status[_source_key((item.host, item.port))] = item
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
            ok_count += int(item.ok)
            self._source_status[_source_key((item.host, item.port))] = item
        self._refresh_sources_tree()
        if results:
            self._set_detail(f'时间源测试：{ok_count}/{len(results)} 正常')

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
        self._open_source_actions(self.source_tree.indexOfTopLevelItem(item), pos)

    def _open_source_actions(self, index: int, pos: QPoint | None = None) -> None:
        tree = self.source_tree
        item = tree.topLevelItem(index)
        tree.setCurrentItem(item)
        item.setSelected(True)
        if pos is None:
            pos = tree.visualItemRect(item).bottomRight()
            pos.setX(tree.viewport().width() - self.source_menu.sizeHint().width())
        self.source_menu.popup(tree.viewport().mapToGlobal(pos))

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
        daily = self.daily_btn.isChecked()
        if daily and not self._daily_times and self.sw_scheduled.isChecked():
            self.settings_feedback.setText("请先添加至少一个定时时刻")
            return
        saved = self.app.apply_settings(
            rounds=int(self.step_rounds.value()),
            timeout=float(self.step_timeout.value()),
            interval_minutes=int(self.step_interval.editor.value()),
            scheduled_enabled=bool(self.sw_scheduled.isChecked()),
            sync_on_start=bool(self.sw_sync_on_start.isChecked()),
            minimize_to_tray=bool(self.sw_minimize.isChecked()),
            notify=bool(self.sw_notify.isChecked()),
            dry_run=bool(self.sw_dry_run.isChecked()),
            http_fallback=bool(self.sw_http_fallback.isChecked()),
            schedule_mode="daily" if daily else "interval",
            daily_times=list(self._daily_times),
        )
        if saved:
            self.settings_feedback.setText('设置已保存并生效')

    def _on_restore_defaults(self) -> None:
        if not ask_confirm(
            self._dialog_parent(),
            "恢复默认设置",
            f"将同步与自动同步选项恢复为默认值（最多 {DEFAULT_ROUNDS} 轮、超时 {DEFAULT_TIMEOUT:g} 秒、"
            f"按间隔每 {DEFAULT_INTERVAL_MINUTES} 分钟等）。\n时间源与开机自启不受影响，点击「应用设置」后生效。",
            ok_text="填入默认值",
        ):
            return
        self.step_rounds.setValue(DEFAULT_ROUNDS)
        self.step_timeout.setValue(DEFAULT_TIMEOUT)
        self.step_interval.editor.setValue(DEFAULT_INTERVAL_MINUTES)
        self._daily_times = []
        self._select_mode(False)
        self.time_field.editor.setTime(QTime(9, 0))
        self.sw_scheduled.setChecked(True)
        self.sw_dry_run.setChecked(False)
        self.sw_sync_on_start.setChecked(True)
        self.sw_minimize.setChecked(True)
        self.sw_notify.setChecked(True)
        self.sw_http_fallback.setChecked(True)
        self.settings_feedback.setText('默认值待应用')

    def on_w32time_status(self, status) -> None:
        if self._closing:
            return
        self._refresh_w32time_ui(status)

    def set_w32time_busy(self, busy: bool) -> None:
        if self._closing:
            return
        self.w32time_btn.setEnabled(not busy)
        self.w32time_btn.setText('正在修复…' if busy else '一键修复')

    def on_w32time_repaired(self, ok: bool, report: str, status) -> None:
        if self._closing:
            return
        self.set_w32time_busy(False)
        self._refresh_w32time_ui(status)
        kind = 'ok' if ok else 'warning'
        show_message(self._dialog_parent(), 'Windows 时间服务修复完成' if ok else 'Windows 时间服务修复未完成', report or '没有返回结果', kind)

    def _refresh_w32time_ui(self, status) -> None:
        issues = status.issues if status is not None else []
        if status is None:
            self.w32time_status_label.setText('正在读取 Windows 时间服务状态…')
        elif status.ok and not issues:
            self.w32time_status_label.setText('Windows 时间服务运行正常 · ' + status.summary())
        else:
            self.w32time_status_label.setText('Windows 时间服务需要修复 · ' + (status.summary() or '未知'))
        self.w32time_hint.setText('；'.join(issues) if issues else '用于修复 Windows 自带的时间同步；TimeSeek 本身不依赖该服务。')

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
            f"{APP_NAME}  v{__version__}\n"
            f"{APP_DESCRIPTION}\n\n"
            f"作者：{APP_AUTHOR}（GitHub：{AUTHOR_GITHUB}）\n"
            f"项目主页：{REPO_URL}\n"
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
