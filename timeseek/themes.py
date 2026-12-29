"""中性配色主题（深色 / 浅色）与全局 Qt 样式表。

配色风格参考简洁的桌面工具：中性灰、细分隔线、少量状态色（绿/琥珀/红/蓝），
不使用大面积渐变与装饰光晕。默认跟随 Windows 系统浅色/深色设置，也可手动切换。
"""

from __future__ import annotations

import logging
import os
from string import Template

log = logging.getLogger(__name__)

Theme = dict[str, str]

DARK: Theme = {
    "name": "dark",
    # 窗口玻璃底层
    "window_top": "#18191C",
    "window_bottom": "#121316",
    "window_alpha": "232",
    "window_border": "#34363D",
    "window_highlight": "#FFFFFF",
    "dialog_top": "#1D1E22",
    "dialog_bottom": "#18191C",
    "dialog_border": "#3A3C43",
    # 文本
    "text": "#EDEDEF",
    "text_secondary": "#A8A9B3",
    "text_muted": "#ACACB4",
    "text_disabled": "rgba(237, 237, 239, 0.34)",
    "subtitle": "#8E909B",
    "hint": "#A1A1AA",
    "section": "#C9CAD2",
    "detail": "#B5B6C0",
    "error_inline": "#FCA5A5",
    # 状态色
    "ok": "#4ADE80",
    "warn": "#FBBF24",
    "error": "#F87171",
    "info": "#60A5FA",
    "busy": "#60A5FA",
    "headline_idle": "#F4F4F5",
    "dot_idle": "#6B6C76",
    # 容器
    "card_bg": "rgba(255, 255, 255, 0.045)",
    "card_border": "rgba(255, 255, 255, 0.07)",
    "panel_bg": "rgba(255, 255, 255, 0.03)",
    "panel_border": "rgba(255, 255, 255, 0.065)",
    "divider": "rgba(255, 255, 255, 0.07)",
    # 普通按钮
    "btn_bg": "#24252A",
    "btn_hover": "#2D2E34",
    "btn_pressed": "#34353C",
    "btn_border": "rgba(255, 255, 255, 0.07)",
    "btn_text": "#E6E6EA",
    "btn_disabled_bg": "rgba(255, 255, 255, 0.03)",
    "btn_disabled_text": "rgba(230, 230, 234, 0.30)",
    "btn_disabled_border": "rgba(255, 255, 255, 0.04)",
    # 主按钮（深色主题使用浅色胶囊，保持中性）
    "primary_bg": "#ECECEE",
    "primary_hover": "#FFFFFF",
    "primary_pressed": "#D9D9DE",
    "primary_text": "#18181B",
    "primary_border": "#ECECEE",
    "primary_disabled_bg": "rgba(255, 255, 255, 0.07)",
    "primary_disabled_text": "rgba(255, 255, 255, 0.32)",
    "primary_disabled_border": "rgba(255, 255, 255, 0.04)",
    # 柔和强调按钮
    "soft_bg": "rgba(96, 165, 250, 0.13)",
    "soft_hover": "rgba(96, 165, 250, 0.21)",
    "soft_text": "#A5CBFF",
    "soft_border": "rgba(96, 165, 250, 0.24)",
    "soft_disabled_bg": "rgba(255, 255, 255, 0.03)",
    "soft_disabled_text": "rgba(230, 230, 234, 0.30)",
    "soft_disabled_border": "rgba(255, 255, 255, 0.04)",
    # 链接按钮
    "link_text": "#9CA3AF",
    "link_hover_bg": "rgba(255, 255, 255, 0.07)",
    "link_hover_text": "#F4F4F5",
    # 标题栏按钮
    "titlebar_text": "#9CA0AA",
    "titlebar_hover_bg": "rgba(255, 255, 255, 0.09)",
    "titlebar_hover_text": "#FFFFFF",
    "close_hover_bg": "#E5484D",
    # 分段选项卡
    "segment_bg": "#1F2024",
    "segment_border": "rgba(255, 255, 255, 0.05)",
    "segment_text": "#8B8C96",
    "segment_hover_text": "#D4D4D8",
    "segment_active_bg": "#32333A",
    "segment_active_text": "#F4F4F5",
    # 步进器
    "stepper_bg": "#202126",
    "stepper_border": "rgba(255, 255, 255, 0.075)",
    "stepper_btn_text": "#A1A1AA",
    "stepper_btn_hover_bg": "rgba(255, 255, 255, 0.09)",
    "stepper_btn_hover_text": "#FFFFFF",
    "stepper_value_text": "#F0F0F2",
    # 输入框
    "input_bg": "#1F2024",
    "input_border": "rgba(255, 255, 255, 0.10)",
    "input_focus_border": "#60A5FA",
    "input_focus_bg": "#222329",
    "input_text": "#F4F4F5",
    "placeholder": "#6F707A",
    "selection_bg": "#3B82F6",
    "selection_text": "#FFFFFF",
    # 列表
    "tree_text": "#E1E1E6",
    "tree_hover_bg": "rgba(255, 255, 255, 0.045)",
    "tree_selected_bg": "rgba(255, 255, 255, 0.09)",
    "tree_selected_text": "#FFFFFF",
    "tree_header_text": "#A1A1AA",
    "tree_disabled_text": "#63646E",
    "scrollbar": "rgba(255, 255, 255, 0.16)",
    "scrollbar_hover": "rgba(255, 255, 255, 0.28)",
    # 菜单/提示
    "menu_bg": "#1E1F23",
    "menu_border": "rgba(255, 255, 255, 0.10)",
    "menu_text": "#E4E4E7",
    "menu_hover_bg": "rgba(255, 255, 255, 0.07)",
    "menu_disabled": "#6F707A",
    "menu_separator": "rgba(255, 255, 255, 0.08)",
    "tooltip_bg": "#24252A",
    "tooltip_border": "rgba(255, 255, 255, 0.10)",
    "tooltip_text": "#E4E4E7",
    # 徽标
    "badge_admin_bg": "rgba(74, 222, 128, 0.13)",
    "badge_admin_fg": "#86EFAC",
    "badge_admin_border": "rgba(74, 222, 128, 0.25)",
    "badge_user_bg": "rgba(251, 191, 36, 0.12)",
    "badge_user_fg": "#FCD34D",
    "badge_user_border": "rgba(251, 191, 36, 0.25)",
    # 滑动开关
    "switch_off": "#505158",
    "switch_off_border": "#606167",
    "switch_on": "#3B82F6",
    "switch_on_disabled": "#38517A",
    "switch_knob": "#FFFFFF",
    "switch_disabled_knob": "#A1A1AA",
}

LIGHT: Theme = {
    "name": "light",
    "window_top": "#F8F9FB",
    "window_bottom": "#EEF0F3",
    "window_alpha": "240",
    "window_border": "#C9CED6",
    "window_highlight": "#FFFFFF",
    "dialog_top": "#FFFFFF",
    "dialog_bottom": "#F5F6F8",
    "dialog_border": "#C9CED6",
    "text": "#1F2328",
    "text_secondary": "#4B5563",
    "text_muted": "#616975",
    "text_disabled": "rgba(31, 35, 40, 0.32)",
    "subtitle": "#6B7280",
    "hint": "#626B78",
    "section": "#374151",
    "detail": "#4B5563",
    "error_inline": "#DC2626",
    "ok": "#15803D",
    "warn": "#B45309",
    "error": "#DC2626",
    "info": "#2563EB",
    "busy": "#2563EB",
    "headline_idle": "#111827",
    "dot_idle": "#9CA3AF",
    "card_bg": "rgba(255, 255, 255, 0.84)",
    "card_border": "rgba(15, 23, 42, 0.09)",
    "panel_bg": "rgba(255, 255, 255, 0.70)",
    "panel_border": "rgba(15, 23, 42, 0.08)",
    "divider": "rgba(15, 23, 42, 0.08)",
    "btn_bg": "#FFFFFF",
    "btn_hover": "#F3F4F6",
    "btn_pressed": "#E5E7EB",
    "btn_border": "rgba(15, 23, 42, 0.14)",
    "btn_text": "#374151",
    "btn_disabled_bg": "rgba(255, 255, 255, 0.55)",
    "btn_disabled_text": "rgba(55, 65, 81, 0.35)",
    "btn_disabled_border": "rgba(15, 23, 42, 0.06)",
    "primary_bg": "#2563EB",
    "primary_hover": "#1D4ED8",
    "primary_pressed": "#1E40AF",
    "primary_text": "#FFFFFF",
    "primary_border": "#2563EB",
    "primary_disabled_bg": "rgba(37, 99, 235, 0.35)",
    "primary_disabled_text": "#FFFFFF",
    "primary_disabled_border": "rgba(37, 99, 235, 0.10)",
    "soft_bg": "#EFF4FF",
    "soft_hover": "#E0EAFF",
    "soft_text": "#1D4ED8",
    "soft_border": "#C7D7FE",
    "soft_disabled_bg": "rgba(255, 255, 255, 0.55)",
    "soft_disabled_text": "rgba(55, 65, 81, 0.35)",
    "soft_disabled_border": "rgba(15, 23, 42, 0.06)",
    "link_text": "#4B5563",
    "link_hover_bg": "rgba(15, 23, 42, 0.06)",
    "link_hover_text": "#111827",
    "titlebar_text": "#6B7280",
    "titlebar_hover_bg": "rgba(15, 23, 42, 0.07)",
    "titlebar_hover_text": "#111827",
    "close_hover_bg": "#E81123",
    "segment_bg": "#E9EBEF",
    "segment_border": "rgba(15, 23, 42, 0.04)",
    "segment_text": "#6B7280",
    "segment_hover_text": "#1F2937",
    "segment_active_bg": "#FFFFFF",
    "segment_active_text": "#111827",
    "stepper_bg": "#FFFFFF",
    "stepper_border": "rgba(15, 23, 42, 0.14)",
    "stepper_btn_text": "#6B7280",
    "stepper_btn_hover_bg": "#F3F4F6",
    "stepper_btn_hover_text": "#111827",
    "stepper_value_text": "#111827",
    "input_bg": "#FFFFFF",
    "input_border": "rgba(15, 23, 42, 0.15)",
    "input_focus_border": "#2563EB",
    "input_focus_bg": "#FFFFFF",
    "input_text": "#111827",
    "placeholder": "#9CA3AF",
    "selection_bg": "#2563EB",
    "selection_text": "#FFFFFF",
    "tree_text": "#1F2328",
    "tree_hover_bg": "rgba(15, 23, 42, 0.04)",
    "tree_selected_bg": "#E8F0FE",
    "tree_selected_text": "#1F2328",
    "tree_header_text": "#626B78",
    "tree_disabled_text": "#A1A7B3",
    "scrollbar": "rgba(15, 23, 42, 0.18)",
    "scrollbar_hover": "rgba(15, 23, 42, 0.32)",
    "menu_bg": "#FFFFFF",
    "menu_border": "rgba(15, 23, 42, 0.12)",
    "menu_text": "#1F2328",
    "menu_hover_bg": "#F3F4F6",
    "menu_disabled": "#A1A7B3",
    "menu_separator": "rgba(15, 23, 42, 0.08)",
    "tooltip_bg": "#FFFFFF",
    "tooltip_border": "rgba(15, 23, 42, 0.12)",
    "tooltip_text": "#1F2328",
    "badge_admin_bg": "#DCFCE7",
    "badge_admin_fg": "#166534",
    "badge_admin_border": "#BBF7D0",
    "badge_user_bg": "#FEF3C7",
    "badge_user_fg": "#92400E",
    "badge_user_border": "#FDE68A",
    "switch_off": "#D1D5DB",
    "switch_off_border": "#C4C9D2",
    "switch_on": "#2563EB",
    "switch_on_disabled": "#AFC5EE",
    "switch_knob": "#FFFFFF",
    "switch_disabled_knob": "#F0F0F2",
}

THEMES: dict[str, Theme] = {"dark": DARK, "light": LIGHT}
DEFAULT_THEME_NAME = "dark"
THEME_CHOICES = ("auto", "dark", "light")

_ACTIVE_THEME: Theme = DARK


def set_active_theme(name: str) -> Theme:
    """设置当前界面使用的主题（供自绘控件与对话框读取）。"""
    global _ACTIVE_THEME
    _ACTIVE_THEME = THEMES.get(name, THEMES[DEFAULT_THEME_NAME])
    return _ACTIVE_THEME


def current_theme() -> Theme:
    return _ACTIVE_THEME


def system_prefers_light() -> bool:
    """读取 Windows 的浅色/深色应用设置；无法读取时默认深色。"""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return bool(value)
    except OSError:
        return False


def resolve_theme(preference: str) -> str:
    """把配置里的主题偏好（auto/dark/light）解析为实际主题名。"""
    if preference in ("dark", "light"):
        return preference
    return "light" if system_prefers_light() else "dark"


_QSS_TEMPLATE = Template(
    """
* { font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif; }
QWidget { color: $text; font-size: 13px; }
QLabel { background: transparent; }
QLabel[role="app-title"] { color: $text; font-size: 16px; font-weight: 800; }
QLabel[role="dialog-title"] { color: $text; font-size: 15px; font-weight: 700; }
QLabel[role="subtitle"] { color: $subtitle; font-size: 12px; }
QLabel[role="muted"] { color: $text_muted; font-size: 12px; }
QLabel[role="hint"] { color: $hint; font-size: 11px; }
QLabel[role="section"] { color: $section; font-size: 13px; font-weight: 700; }
QLabel[role="headline"] { color: $headline_idle; font-size: 13px; font-weight: 600; }
QLabel[role="headline"][level="busy"] { color: $busy; }
QLabel[role="headline"][level="ok"] { color: $ok; }
QLabel[role="headline"][level="info"] { color: $info; }
QLabel[role="headline"][level="warn"] { color: $text; }
QLabel[role="headline"][level="error"] { color: $error; }
QLabel[role="detail"] { color: $detail; font-size: 12px; }
QLabel[role="dialog-body"] { color: $detail; font-size: 13px; }
QLabel[role="clock"] { color: $headline_idle; font-family: "Segoe UI", sans-serif; font-size: 33px; font-weight: 600; }
QLabel[role="date"] { color: $text_muted; font-size: 12px; }
QLabel[role="badge"] { font-size: 11px; font-weight: 600; padding: 2px 9px; border-radius: 9px; }
QLabel[role="badge"][badge="admin"] { background: $badge_admin_bg; color: $badge_admin_fg; border: 1px solid $badge_admin_border; }
QLabel[role="badge"][badge="user"] { color: $text_muted; }
QLabel[role="error-inline"] { color: $error_inline; font-size: 12px; }
QLabel[role="stepper-value"] { color: $stepper_value_text; font-size: 13px; font-weight: 600; }

QFrame[role="card"] { background: $card_bg; border: 1px solid $card_border; border-radius: 12px; }
QFrame[role="panel"] { background: $panel_bg; border: 1px solid $panel_border; border-radius: 12px; }
QFrame[role="segment-bar"] { background: $segment_bg; border: 1px solid $segment_border; border-radius: 10px; }
QFrame[role="stepper"] { background: $stepper_bg; border: 1px solid $stepper_border; border-radius: 8px; }
QFrame[role="divider"] { background: $divider; border: none; min-height: 1px; max-height: 1px; }

QPushButton { border: 1px solid $btn_border; border-radius: 8px; padding: 6px 14px; font-size: 13px; color: $btn_text; background: $btn_bg; }
QPushButton:hover { background: $btn_hover; }
QPushButton:pressed { background: $btn_pressed; }
QPushButton:disabled { color: $btn_disabled_text; background: $btn_disabled_bg; border-color: $btn_disabled_border; }
QPushButton[variant="primary"] { background: $primary_bg; color: $primary_text; font-weight: 700; border: 1px solid $primary_border; }
QPushButton[variant="primary"]:hover { background: $primary_hover; border-color: $primary_border; }
QPushButton[variant="primary"]:pressed { background: $primary_pressed; }
QPushButton[variant="primary"]:disabled { background: $primary_disabled_bg; color: $primary_disabled_text; border-color: $primary_disabled_border; }
QPushButton[variant="soft"] { background: $soft_bg; color: $soft_text; border: 1px solid $soft_border; }
QPushButton[variant="soft"]:hover { background: $soft_hover; }
QPushButton[variant="soft"]:disabled { background: $soft_disabled_bg; color: $soft_disabled_text; border-color: $soft_disabled_border; }
QPushButton[variant="link"] { background: transparent; border: none; color: $link_text; padding: 3px 6px; font-size: 12px; border-radius: 6px; }
QPushButton[variant="link"]:hover { background: $link_hover_bg; color: $link_hover_text; }
QPushButton[variant="titlebar"] { background: transparent; border: none; color: $titlebar_text; border-radius: 7px; padding: 0; font-size: 12px; }
QPushButton[variant="titlebar"]:hover { background: $titlebar_hover_bg; color: $titlebar_hover_text; }
QPushButton[variant="close"] { background: transparent; border: none; color: $titlebar_text; border-radius: 7px; padding: 0; font-size: 12px; }
QPushButton[variant="close"]:hover { background: $close_hover_bg; color: #FFFFFF; }
QPushButton[variant="segment"] { background: transparent; border: none; color: $segment_text; border-radius: 7px; padding: 0 10px; font-weight: 600; }
QPushButton[variant="segment"]:hover { color: $segment_hover_text; background: transparent; }
QPushButton[variant="segment"]:checked { background: $segment_active_bg; color: $segment_active_text; }
QPushButton[variant="stepper"] { background: transparent; border: none; color: $stepper_btn_text; border-radius: 6px; padding: 0; font-size: 15px; font-weight: 700; }
QPushButton[variant="stepper"]:hover { background: $stepper_btn_hover_bg; color: $stepper_btn_hover_text; }
QPushButton[variant="stepper"]:disabled { color: $text_disabled; background: transparent; }

QLineEdit { background: $input_bg; border: 1px solid $input_border; border-radius: 8px; padding: 7px 10px; color: $input_text; selection-background-color: $selection_bg; selection-color: $selection_text; }
QLineEdit:focus { border: 1px solid $input_focus_border; background: $input_focus_bg; }
QAbstractSpinBox[variant="bare"] { background: transparent; border: none; padding: 0; color: $stepper_value_text; selection-background-color: $selection_bg; selection-color: $selection_text; font-size: 14px; font-weight: 600; }
QAbstractSpinBox[variant="bare"]:focus { border: none; background: transparent; }
QPushButton[variant="nav"] { color: $text_secondary; text-align: left; padding: 0 12px; border: 1px solid $card_border; background: $card_bg; }
QPushButton[variant="nav"]:hover { background: $tree_hover_bg; }
QPushButton[variant="compact"] { color: $text_secondary; border: none; background: transparent; padding: 0 8px; }
QPushButton[variant="compact"]:hover { background: $tree_hover_bg; }
QPushButton[variant="compact"]:disabled { color: $text_muted; }
QPushButton:focus, QTreeWidget:focus { border: 1px solid $input_focus_border; }

QTreeWidget { background: transparent; border: none; outline: 0; color: $tree_text; font-size: 13px; }
QTreeWidget::item { height: 39px; padding: 0 6px; border-bottom: 1px solid $divider; }
QTreeWidget::item:hover { background: $tree_hover_bg; }
QTreeWidget::item:selected { background: $tree_selected_bg; color: $tree_selected_text; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section { background: transparent; color: $tree_header_text; border: none; padding: 6px 6px; font-size: 11px; font-weight: 700; }

QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: $scrollbar; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: $scrollbar_hover; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; width: 0; background: transparent; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollArea#dailyScroll, QScrollArea#dailyScroll > QWidget > QWidget { background: transparent; border: none; }
QWidget#dailyList { background: transparent; }

QMenu { background-color: $menu_bg; border: 1px solid $menu_border; border-radius: 11px; padding: 6px; color: $menu_text; }
QMenu::item { padding: 8px 26px 8px 12px; border-radius: 6px; font-size: 13px; background: transparent; }
QMenu#tray { min-width: 215px; }
QMenu#tray::item { padding: 8px 24px 8px 32px; }
QMenu#tray::item:disabled { padding: 6px 10px; color: $text_muted; font-size: 12px; }
QMenu::item:selected { background: $menu_hover_bg; }
QMenu::item:disabled { color: $menu_disabled; }
QMenu::separator { height: 1px; background: $menu_separator; margin: 4px 8px; }
QMenu::indicator { width: 0px; height: 0px; }

QToolTip { background-color: $tooltip_bg; color: $tooltip_text; border: 1px solid $tooltip_border; padding: 6px 10px; font-size: 12px; border-radius: 7px; }
"""
)


def build_stylesheet(theme: Theme | None = None) -> str:
    """根据主题生成全局 QSS。"""
    active = theme or current_theme()
    return _QSS_TEMPLATE.substitute(active)


def apply_to_application(qapp, preference: str) -> str:
    """把配置的主题偏好应用到 QApplication，返回实际使用的主题名。"""
    name = resolve_theme(preference)
    set_active_theme(name)
    qapp.setStyleSheet(build_stylesheet(THEMES[name]))
    return name
