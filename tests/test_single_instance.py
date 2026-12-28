"""单实例控制测试（使用随机名称，不影响真实实例）。"""

from __future__ import annotations

import threading
import uuid

import pytest

from timeseek import single_instance
from timeseek.single_instance import SingleInstance

pytestmark = pytest.mark.skipif(
    not single_instance.IS_WINDOWS, reason="单实例内核对象仅在 Windows 上可用"
)


def _names() -> tuple[str, str]:
    token = uuid.uuid4().hex
    return f"Local\\TimeSeek.Test.Mutex.{token}", f"Local\\TimeSeek.Test.Event.{token}"


class TestSingleInstance:
    def test_second_acquire_fails_and_existing_can_be_signalled(self):
        mutex, event = _names()
        first = SingleInstance(mutex, event)
        second = SingleInstance(mutex, event)
        try:
            assert first.acquire() is True
            assert second.acquire() is False

            shown = threading.Event()
            first.start_watcher(shown.set)
            assert second.signal_existing(retries=20, interval=0.05) is True
            assert shown.wait(2.0), "首个实例应收到显示窗口信号"
        finally:
            second.close()
            first.close()

    def test_lock_is_released_after_close(self):
        mutex, event = _names()
        first = SingleInstance(mutex, event)
        assert first.acquire() is True
        first.close()
        second = SingleInstance(mutex, event)
        try:
            assert second.acquire() is True
        finally:
            second.close()

    def test_signal_without_existing_event_returns_false(self):
        _mutex, event = _names()
        instance = SingleInstance(f"Local\\TimeSeek.Test.Mutex.{uuid.uuid4().hex}", event)
        try:
            assert instance.signal_existing(retries=2, interval=0.01) is False
        finally:
            instance.close()

    def test_close_is_idempotent(self):
        mutex, event = _names()
        instance = SingleInstance(mutex, event)
        assert instance.acquire() is True
        instance.start_watcher(lambda: None)
        instance.close()
        instance.close()  # 不应抛出异常

    def test_multiple_signals_trigger_watcher_repeatedly(self):
        mutex, event = _names()
        first = SingleInstance(mutex, event)
        second = SingleInstance(mutex, event)
        seen = []
        first_shown = threading.Event()
        second_shown = threading.Event()

        def on_show():
            seen.append(1)
            if len(seen) >= 1:
                first_shown.set()
            if len(seen) >= 2:
                second_shown.set()

        try:
            assert first.acquire() is True
            first.start_watcher(on_show)
            assert second.signal_existing(retries=20, interval=0.05)
            assert first_shown.wait(2.0)
            assert second.signal_existing(retries=20, interval=0.05)
            assert second_shown.wait(2.0)
        finally:
            second.close()
            first.close()

    def test_watcher_survives_callback_exceptions(self):
        mutex, event = _names()
        first = SingleInstance(mutex, event)
        second = SingleInstance(mutex, event)
        calls = []
        recovered = threading.Event()

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("first callback fails")
            recovered.set()

        try:
            assert first.acquire() is True
            first.start_watcher(flaky)
            assert second.signal_existing(retries=20, interval=0.05)
            # 等待第一次回调执行（可能抛异常）
            for _ in range(40):
                if calls:
                    break
                threading.Event().wait(0.05)
            assert second.signal_existing(retries=20, interval=0.05)
            assert recovered.wait(2.0)
            assert len(calls) >= 2
        finally:
            second.close()
            first.close()
