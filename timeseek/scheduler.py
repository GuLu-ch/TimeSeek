"""后台定时同步调度器。"""

from __future__ import annotations

import logging
import math
import threading
import time
from datetime import datetime, timedelta
from typing import Callable

log = logging.getLogger(__name__)


def seconds_until_next_daily(times, now: datetime | None = None) -> float:
    """计算距离 ``HH:MM`` 列表中下一个时刻的秒数（已过今天的时刻顺延到明天）。"""
    return max(0.0, (next_daily_time(times, now) - (now or datetime.now())).total_seconds())


def next_daily_time(times, now: datetime | None = None) -> datetime:
    """返回 ``HH:MM`` 列表中下一个将到来的本地时间。"""
    from .config import normalize_daily_time

    now = now or datetime.now()
    candidates = []
    for item in times:
        parsed = normalize_daily_time(item)
        if not parsed:
            continue
        hour, minute = (int(part) for part in parsed.split(":"))
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        candidates.append(candidate)
    if not candidates:
        # 没有有效时刻：一天后再检查，避免空转
        return now + timedelta(days=1)
    return min(candidates)


class SyncScheduler:
    """在后台守护线程中按固定间隔触发同步回调。

    - 计时基准是「上次同步开始（或调用 :meth:`reset`）的时刻」；
    - :meth:`reset` 会从当前时刻重新计时（每次同步完成后调用）；
    - :meth:`set_interval` 修改间隔后立即按新间隔重新计算到期时间；
    - 回调在调度线程中执行，抛出的异常会被记录而不会终止线程。
    """

    def __init__(
        self,
        callback: Callable[[], None],
        interval_minutes: float = 30.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not callable(callback):
            raise TypeError("callback 必须可调用")
        self._callback = callback
        self._clock = clock
        self._interval_minutes = self._validate_interval(interval_minutes)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_run = clock()
        self._daily_times: list[str] | None = None

    @staticmethod
    def _validate_interval(minutes: float) -> float:
        try:
            value = float(minutes)
        except (TypeError, ValueError) as exc:
            raise ValueError("同步间隔必须是数字") from exc
        if not math.isfinite(value) or value <= 0:
            raise ValueError("同步间隔必须为正数")
        return value

    # ---- 属性 ----
    @property
    def interval_minutes(self) -> float:
        with self._lock:
            return self._interval_minutes

    @property
    def running(self) -> bool:
        with self._lock:
            thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop.is_set()

    # ---- 控制 ----
    def start(self) -> None:
        """启动调度线程（已在运行则忽略）。计时从启动时刻开始。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive() and not self._stop.is_set():
                return
            self._stop.clear()
            self._wake.clear()
            self._last_run = self._clock()
            self._thread = threading.Thread(
                target=self._run, name="timeseek-scheduler", daemon=True
            )
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """请求停止并等待线程退出（在回调线程内调用时不会等待自身）。"""
        with self._lock:
            thread = self._thread
        self._stop.set()
        self._wake.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        with self._lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None

    def set_interval(self, minutes: float) -> None:
        """修改同步间隔（分钟），立即生效。"""
        value = self._validate_interval(minutes)
        with self._lock:
            self._interval_minutes = value
        self._wake.set()

    def reset(self) -> None:
        """把计时基准重置为当前时刻（下一次触发 = 现在 + 间隔；每天定时模式下无影响）。"""
        with self._lock:
            self._last_run = self._clock()
        self._wake.set()

    def set_daily_times(self, times) -> None:
        """切换为「每天定时」模式（传入 HH:MM 列表）；传入空列表/None 则回到按间隔模式。"""
        from .config import normalize_daily_times

        normalized = normalize_daily_times(times)
        with self._lock:
            self._daily_times = normalized or None
        self._wake.set()

    @property
    def daily_times(self) -> list[str] | None:
        with self._lock:
            return list(self._daily_times) if self._daily_times else None

    def next_run_in(self) -> float:
        """距离下一次定时触发还有多少秒（不小于 0）。"""
        with self._lock:
            daily = self._daily_times
            interval = self._interval_minutes * 60.0
            due = self._last_run + interval
        if daily:
            return seconds_until_next_daily(daily)
        return max(0.0, due - self._clock())

    def _wait_seconds(self) -> float:
        """当前模式下的等待秒数：每天定时按「下一个时刻」计算，按间隔按「上次同步 + 间隔」。"""
        with self._lock:
            daily = self._daily_times
            interval = self._interval_minutes * 60.0
            due = self._last_run + interval
        if daily:
            return seconds_until_next_daily(daily)
        return max(0.0, due - self._clock())

    # ---- 线程主体 ----
    def _run(self) -> None:
        while not self._stop.is_set():
            wait = self._wait_seconds()
            if wait > 0:
                self._wake.wait(wait)
                self._wake.clear()
                continue
            if self._stop.is_set():
                break
            # 以触发时刻作为新的计时基准，防止回调耗时造成连续触发
            with self._lock:
                self._last_run = self._clock()
            try:
                self._callback()
            except Exception:  # noqa: BLE001 - 回调异常不能杀死调度线程
                log.exception("定时同步回调抛出异常")
