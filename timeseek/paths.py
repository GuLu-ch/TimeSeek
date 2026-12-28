"""路径解析工具：数据目录、日志目录与打包后的资源路径。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME


def data_dir() -> Path:
    """返回用户数据目录（%APPDATA%\\TimeSeek）。"""
    base = os.environ.get("APPDATA")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / f".{APP_NAME.lower()}"


def config_path() -> Path:
    return data_dir() / "config.json"


def log_dir() -> Path:
    return data_dir() / "logs"


def log_file_base() -> Path:
    """按天分文件日志的基础路径 ``timeseek.log``（实际文件为 ``timeseek-YYYY-MM-DD.log``）。"""
    return log_dir() / "timeseek.log"


def log_file(day=None) -> Path:
    """返回某一天（默认今天）的日志文件路径。"""
    from .logging_setup import daily_log_path

    return daily_log_path(log_file_base(), day)


def resource_path(*parts: str) -> Path:
    """返回随程序分发的资源文件路径。

    同时兼容源码运行与 PyInstaller 单文件模式（解包目录保存在 ``sys._MEIPASS``）。
    """
    bundle_dir = getattr(sys, "_MEIPASS", None)
    if bundle_dir:
        return Path(bundle_dir).joinpath(*parts)
    return Path(__file__).resolve().parent.parent.joinpath(*parts)


def ensure_parent(path: Path) -> Path:
    """确保文件所在目录存在，并返回该路径。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
