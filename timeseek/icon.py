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
