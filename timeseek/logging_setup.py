"""日志初始化：按天分文件的详细日志，自动保留最近 30 天。

日志目录默认为 ``%APPDATA%\\TimeSeek\\logs``，每天一个文件
``timeseek-YYYY-MM-DD.log``（UTC 日期以本机时区为准），文件级别为 DEBUG，
记录每次查询的地址解析、超时、协议校验失败、校时结果、设置变更与
开机自启命令输出等细节，便于排查问题；超过 30 天的旧日志会在启动与跨天时自动删除。
"""

from __future__ import annotations

import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from . import paths

LOG_FORMAT = "%(asctime)s.%(msecs)03d [%(levelname)-7s] %(name)s: %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
LOG_KEEP_DAYS = 30
ROOT_LOGGER_NAME = "timeseek"
_LOG_PREFIX = "timeseek"
_LOG_SUFFIX = ".log"


def daily_log_path(base: Path, day: date | None = None) -> Path:
    """返回某一天对应的日志文件路径，例如 ``timeseek-2026-12-28.log``。"""
    day = day or date.today()
    return base.with_name(f"{base.stem}-{day:%Y-%m-%d}{base.suffix}")


def parse_daily_log_date(path: Path, stem: str = _LOG_PREFIX) -> date | None:
    """从 ``timeseek-YYYY-MM-DD.log`` 文件名解析日期，不匹配返回 None。"""
    name = path.name
    if not name.startswith(f"{stem}-") or not name.endswith(_LOG_SUFFIX):
        return None
    try:
        return datetime.strptime(name[len(stem) + 1 : -len(_LOG_SUFFIX)], "%Y-%m-%d").date()
    except ValueError:
        return None


def cleanup_old_logs(directory: Path, *, keep_days: int = LOG_KEEP_DAYS, today: date | None = None) -> list[Path]:
    """删除超过 ``keep_days`` 天的按天日志，返回被删除的文件列表。"""
    today = today or date.today()
    oldest = today - timedelta(days=max(1, keep_days) - 1)
    removed: list[Path] = []
    try:
        candidates = list(directory.glob(f"{_LOG_PREFIX}-*{_LOG_SUFFIX}"))
    except OSError:
        return removed
    for path in candidates:
        day = parse_daily_log_date(path)
        if day is not None and day < oldest:
            try:
                path.unlink()
                removed.append(path)
            except OSError:
                pass
    return removed


class DailyFileHandler(logging.Handler):
    """按天写入日志文件的处理 handler。

    - ``daily=True``：写入 ``<stem>-YYYY-MM-DD.log``，跨天时自动切换文件并清理旧日志；
    - ``daily=False``：始终写入指定文件（供测试或自定义路径使用）。
    """

    def __init__(self, path: Path | str, *, daily: bool = True, keep_days: int = LOG_KEEP_DAYS) -> None:
        super().__init__()
        self._base = Path(path)
        self._daily = daily
        self._keep_days = keep_days
        self._stream = None
        self._current_day: date | None = None
        self._current_path: Path | None = None

    @property
    def current_path(self) -> Path | None:
        return self._current_path

    def _target(self) -> Path:
        if not self._daily:
            return self._base
        return daily_log_path(self._base)

    def _open(self) -> None:
        target = self._target()
        paths.ensure_parent(target)
        self._stream = open(target, "a", encoding="utf-8")
        self._current_path = target
        self._current_day = date.today()
        if self._daily:
            cleanup_old_logs(target.parent, keep_days=self._keep_days)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if self._stream is None or (self._daily and date.today() != self._current_day):
                self._close_stream()
                self._open()
            self._stream.write(self.format(record) + "\n")
            self._stream.flush()
        except Exception:  # noqa: BLE001 - 按 logging 约定交给 handleError
            self.handleError(record)

    def flush(self) -> None:
        if self._stream is not None:
            try:
                self._stream.flush()
            except Exception:  # noqa: BLE001
                pass

    def _close_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None

    def close(self) -> None:
        self._close_stream()
        super().close()


def setup_logging(
    log_path: Path | str | None = None,
    *,
    level: int = logging.DEBUG,
    console: bool = False,
    console_level: int = logging.INFO,
    keep_days: int = LOG_KEEP_DAYS,
) -> logging.Logger:
    """配置 ``timeseek`` 日志器；可重复调用而不会重复添加处理器。

    :param log_path: 日志文件路径。不传时使用 ``%APPDATA%\\TimeSeek\\logs\\timeseek.log``
        作为基础名并按天分文件；显式传入时固定写入该文件（便于测试）。
    :param level: 文件日志级别（默认 DEBUG，记录完整细节）
    :param console: 是否同时输出到 stderr（调试时使用）
    :param console_level: 控制台日志级别
    :param keep_days: 按天日志保留天数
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

    daily = log_path is None
    target = Path(log_path) if log_path is not None else paths.log_file_base()
    try:
        file_handler = DailyFileHandler(target, daily=daily, keep_days=keep_days)
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        file_handler._timeseek_managed = True  # type: ignore[attr-defined]
        logger.addHandler(file_handler)
        if daily:
            cleanup_old_logs(target.parent, keep_days=keep_days)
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
