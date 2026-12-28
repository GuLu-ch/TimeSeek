"""日志初始化：按天/大小滚动的详细文件日志。

日志文件默认位于 ``%APPDATA%\\TimeSeek\\logs\\timeseek.log``（即用户数据目录），
文件级别为 DEBUG，记录每次查询的地址解析、超时、协议校验失败、校时结果、
设置变更与开机自启命令输出等细节，便于排查问题；单文件 1 MB，保留 3 个历史文件。
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import paths

LOG_FORMAT = "%(asctime)s.%(msecs)03d [%(levelname)-7s] %(name)s: %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
FILE_LOG_MAX_BYTES = 1024 * 1024  # 1 MB
FILE_LOG_BACKUPS = 3
ROOT_LOGGER_NAME = "timeseek"


def setup_logging(
    log_path: Path | str | None = None,
    *,
    level: int = logging.DEBUG,
    console: bool = False,
    console_level: int = logging.INFO,
) -> logging.Logger:
    """配置 ``timeseek`` 日志器；可重复调用而不会重复添加处理器。

    :param log_path: 日志文件路径，默认 ``%APPDATA%\\TimeSeek\\logs\\timeseek.log``
    :param level: 文件日志级别（默认 DEBUG，记录完整细节）
    :param console: 是否同时输出到 stderr（调试时使用）
    :param console_level: 控制台日志级别
    """
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    # 清除本模块之前添加的处理器（便于测试/切换路径）
    for handler in list(logger.handlers):
        if getattr(handler, "_timeseek_managed", False):
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:  # noqa: BLE001 - 关闭旧处理器失败不影响主流程
                pass

    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)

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
        stream_handler.setLevel(console_level)
        stream_handler.setFormatter(formatter)
        stream_handler._timeseek_managed = True  # type: ignore[attr-defined]
        logger.addHandler(stream_handler)

    return logger
