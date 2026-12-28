"""后台定时同步调度器测试（使用很短的间隔，控制总耗时）。"""

from __future__ import annotations

import threading
import time

import pytest

from timeseek.scheduler import SyncScheduler


def minutes(seconds: float) -> float:
    return seconds / 60.0


def wait_for(event: threading.Event, timeout: float = 3.0) -> bool:
    return event.wait(timeout)


class TestBasicOperation:
    def test_not_running_before_start(self):
        scheduler = SyncScheduler(lambda: None, 1)
        assert scheduler.running is False
        assert scheduler.interval_minutes == 1

    def test_fires_repeatedly(self):
        calls: list[float] = []
        fired_twice = threading.Event()

        def callback():
            calls.append(time.monotonic())
            if len(calls) >= 2:
                fired_twice.set()

        scheduler = SyncScheduler(callback, minutes(0.15))
        scheduler.start()
        try:
            assert scheduler.running is True
            assert wait_for(fired_twice, 3.0), "调度器应在 3 秒内至少触发两次"
        finally:
            scheduler.stop()
        assert len(calls) >= 2
        assert calls[1] - calls[0] >= 0.1
        assert scheduler.running is False

    def test_callback_runs_in_scheduler_thread(self):
        names: list[str] = []
        done = threading.Event()

        def callback():
            names.append(threading.current_thread().name)
            done.set()

        scheduler = SyncScheduler(callback, minutes(0.05))
        scheduler.start()
        try:
            assert wait_for(done)
        finally:
            scheduler.stop()
        assert names == ["timeseek-scheduler"]

    def test_start_is_idempotent(self):
        scheduler = SyncScheduler(lambda: None, 60)
        scheduler.start()
        try:
            thread = scheduler._thread  # noqa: SLF001 - 验证不会重复创建线程
            scheduler.start()
            assert scheduler._thread is thread  # noqa: SLF001
        finally:
            scheduler.stop()

    def test_stop_without_start(self):
        scheduler = SyncScheduler(lambda: None, 1)
        scheduler.stop()
        assert scheduler.running is False

    def test_stop_stops_further_calls(self):
        calls = 0
        first = threading.Event()

        def callback():
            nonlocal calls
            calls += 1
            first.set()

        scheduler = SyncScheduler(callback, minutes(0.08))
        scheduler.start()
        assert wait_for(first)
        scheduler.stop()
        count_after_stop = calls
        time.sleep(0.3)
        assert calls == count_after_stop
        assert scheduler.running is False

    def test_stop_is_prompt_even_with_long_interval(self):
        scheduler = SyncScheduler(lambda: None, 60)
        scheduler.start()
        started = time.monotonic()
        scheduler.stop()
        assert time.monotonic() - started < 1.0

    def test_restart_after_stop(self):
        calls = 0
        restarted = threading.Event()
        phase = {"after_restart": False}

        def callback():
            nonlocal calls
            calls += 1
            if phase["after_restart"]:
                restarted.set()

        scheduler = SyncScheduler(callback, minutes(0.08))
        scheduler.start()
        time.sleep(0.2)
        scheduler.stop()
        calls_before_restart = calls
        assert calls_before_restart >= 1
        phase["after_restart"] = True
        scheduler.start()
        try:
            assert wait_for(restarted, 2.0)
        finally:
            scheduler.stop()
        assert calls > calls_before_restart

    def test_callback_exception_does_not_kill_scheduler(self):
        calls = 0
        recovered = threading.Event()

        def callback():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("第一次回调故意失败")
            recovered.set()

        scheduler = SyncScheduler(callback, minutes(0.08))
        scheduler.start()
        try:
            assert wait_for(recovered, 3.0)
        finally:
            scheduler.stop()
        assert calls >= 2


class TestTimingControl:
    def test_reset_postpones_next_run(self):
        calls: list[float] = []
        fired = threading.Event()

        def callback():
            calls.append(time.monotonic())
            fired.set()

        scheduler = SyncScheduler(callback, minutes(1.0))
        scheduler.start()
        try:
            time.sleep(0.4)
            scheduler.reset()  # 新的到期时间 ≈ 启动后 1.4 秒
            reset_at = time.monotonic()
            time.sleep(0.3)  # 此时约 0.7 秒，已过原到期时间 1.0 秒之前，不应触发
            assert calls == []
            assert wait_for(fired, 3.0), "reset 后仍应在新的到期时间触发"
            assert calls[0] - reset_at >= 0.85
        finally:
            scheduler.stop()

    def test_set_interval_shortens_wait(self):
        fired = threading.Event()
        scheduler = SyncScheduler(fired.set, 60)
        scheduler.start()
        try:
            time.sleep(0.05)
            scheduler.set_interval(minutes(0.15))
            assert wait_for(fired, 2.0)
        finally:
            scheduler.stop()
        assert scheduler.interval_minutes == pytest.approx(minutes(0.15))

    def test_set_interval_extends_wait(self):
        calls = 0

        def callback():
            nonlocal calls
            calls += 1

        scheduler = SyncScheduler(callback, minutes(0.25))
        scheduler.start()
        try:
            time.sleep(0.08)
            scheduler.set_interval(60)
            time.sleep(0.45)
            assert calls == 0
        finally:
            scheduler.stop()

    def test_next_run_in_bounds(self):
        scheduler = SyncScheduler(lambda: None, 10)
        remaining = scheduler.next_run_in()
        assert 0.0 < remaining <= 600.0
        assert remaining > 599.0
        scheduler.set_interval(5)
        remaining = scheduler.next_run_in()
        assert 0.0 < remaining <= 300.0
        scheduler.reset()
        assert 299.0 < scheduler.next_run_in() <= 300.0

    def test_reset_wakes_long_wait_promptly(self):
        scheduler = SyncScheduler(lambda: None, 60)
        scheduler.start()
        try:
            time.sleep(0.05)
            started = time.monotonic()
            scheduler.reset()
            time.sleep(0.05)
            # 仅验证 reset 之后计时被刷新且线程仍在运行
            assert scheduler.running
            assert time.monotonic() - started < 0.5
            assert scheduler.next_run_in() > 3599.0
        finally:
            scheduler.stop()


class TestValidation:
    @pytest.mark.parametrize("bad", [0, -1, -0.5, float("nan"), float("inf"), "abc", None])
    def test_invalid_interval_in_constructor(self, bad):
        with pytest.raises(ValueError):
            SyncScheduler(lambda: None, bad)

    @pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"), "abc"])
    def test_invalid_interval_in_setter(self, bad):
        scheduler = SyncScheduler(lambda: None, 1)
        with pytest.raises(ValueError):
            scheduler.set_interval(bad)
        assert scheduler.interval_minutes == 1

    def test_non_callable_callback(self):
        with pytest.raises(TypeError):
            SyncScheduler("not callable", 1)  # type: ignore[arg-type]
