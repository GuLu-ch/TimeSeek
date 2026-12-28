"""日志初始化：滚动文件日志 + 可直接挂载的界面回调处理器。"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

from . import paths

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
FILE_LOG_MAX_BYTES = 512 * 1024
FILE_LOG_BACKUPS = 2
ROOT_LOGGER_NAME = "timeseek"


def setup_logging(
    log_path: Path | str | None = None,
    *,
    level: int = logging.INFO,
    console: bool = False,
) -> logging.Logger:
    """配置 ``timeseek`` 日志器；可重复调用而不会重复添加处理器。"""
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    # 清除本模块添加的旧处理器（便于测试/切换路径）
    for handler in list(logger.handlers):
        if getattr(handler, "_timeseek_managed", False):
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:  # noqa: BLE001 - 关闭旧处理器失败不影响主流程
                pass

    formatter = logging.Formatter(LOG_FORMAT)

    target = Path(log_path) if log_path is not None else paths.log_file()
    try:
        paths.ensure_parent(target)
        file_handler = RotatingFileHandler(
            target,
            maxBytes=FILE_LOG_MAX_BYTES,
            backupCount=FILE_LOG_BACKUPS,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        file_handler._timeseek_managed = True  # type: ignore[attr-defined]
        logger.addHandler(file_handler)
    except OSError as exc:  # 无法写文件时继续运行（例如只读环境）
        if console and sys.stderr is not None:
            print(f"[TimeSeek] 无法创建日志文件 {target}: {exc}", file=sys.stderr)

    if console and sys.stderr is not None:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(level)
        stream_handler.setFormatter(formatter)
        stream_handler._timeseek_managed = True  # type: ignore[attr-defined]
        logger.addHandler(stream_handler)

    return logger


class CallbackLogHandler(logging.Handler):
    """把格式化后的日志记录交给回调（用于界面日志区）。"""

    def __init__(self, callback: Callable[[str], None], level: int = logging.INFO) -> None:
        super().__init__(level)
        self._callback = callback
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", datefmt="%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._callback(self.format(record))
        except Exception:  # noqa: BLE001 - 界面已关闭时忽略
            pass


def attach_callback_handler(callback: Callable[[str], None], level: int = logging.INFO) -> CallbackLogHandler:
    """向 ``timeseek`` 日志器挂载一个回调处理器并返回它。"""
    handler = CallbackLogHandler(callback, level=level)
    handler._timeseek_managed = True  # type: ignore[attr-defined]
    logging.getLogger(ROOT_LOGGER_NAME).addHandler(handler)
    return handler
