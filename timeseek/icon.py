"""应用图标加载：使用随程序分发的 assets/icon.ico 与 assets/icon.png。"""

from __future__ import annotations

from pathlib import Path

from . import paths


def icon_path() -> Path:
    """返回优先使用的图标文件路径（.ico 优先，缺失时退回 .png）。"""
    ico = paths.resource_path("assets", "icon.ico")
    if ico.exists():
        return ico
    return paths.resource_path("assets", "icon.png")


def load_icon():
    """返回带多尺寸的 ``QIcon``（窗口、任务栏与系统托盘共用）。

    PySide6 在函数内延迟导入，避免命令行模式（--version / --sync）加载 Qt。
    """
    from PySide6.QtGui import QIcon

    icon = QIcon()
    ico = paths.resource_path("assets", "icon.ico")
    if ico.exists():
        icon.addFile(str(ico))
    png = paths.resource_path("assets", "icon.png")
    if png.exists():
        icon.addFile(str(png))
    return icon


# Windows 10 / 11 自带的 Segoe MDL2 Assets 字形。按钮及菜单共用同一套线性图标。
GLYPHS = {
    'sync': '\ue895', 'settings': '\ue713', 'back': '\ue72b', 'add': '\ue710',
    'more': '\ue712', 'close': '\ue8bb', 'minimize': '\ue921', 'clock': '\ue823',
    'next': '\ue76c', 'log': '\ue8a5', 'folder': '\ue8b7', 'info': '\ue946',
    'window': '\ue8a7', 'exit': '\ue7e8', 'test': '\ue9d9', 'calendar': '\ue787',
    'light': '\ue706', 'dark': '\ue708', 'edit': '\ue70f', 'delete': '\ue74d',
    'up': '\ue70e', 'down': '\ue70d', 'trash': '\ued60', 'check': '\ue73e',
}


def symbol(name: str, color: str, size: int = 15):
    """以两倍分辨率绘制小图标，兼容高 DPI。"""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.transparent)
    font = QFont('Segoe MDL2 Assets')
    font.setPixelSize((size - 1) * 2)
    with QPainter(pixmap) as painter:
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(pixmap.rect(), Qt.AlignCenter, GLYPHS[name])
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)
