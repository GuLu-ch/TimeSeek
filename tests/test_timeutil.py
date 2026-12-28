"""系统时间与格式化辅助函数测试（不会真正修改系统时间）。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

import pytest

from timeseek import timeutil
from timeseek.timeutil import (
    TimeSetError,
    describe_exception,
    enable_privilege,
    format_clock_time,
    format_datetime,
    format_duration,
    format_ms,
    format_offset,
    is_admin,
    self_command,
    unix_to_systemtime,
)


class TestFormatOffset:
    @pytest.mark.parametrize(
        ("seconds", "expected"),
        [
            (0.0, "0 ms"),
            (0.00001, "0 ms"),  # 小于 0.05 ms 视为零
            (-0.00001, "0 ms"),
            (0.0523, "+52.3 ms"),
            (-0.0523, "-52.3 ms"),
            (0.0005, "+0.5 ms"),
            (0.9999, "+999.9 ms"),
            (1.0, "+1.000 s"),
            (-1.0, "-1.000 s"),
            (1.25, "+1.250 s"),
            (-2.5, "-2.500 s"),
            (3600.0, "+3600.000 s"),
        ],
    )
    def test_values(self, seconds, expected):
        assert format_offset(seconds) == expected

    @pytest.mark.parametrize("value", [None, float("nan"), float("inf"), float("-inf")])
    def test_invalid_values(self, value):
        assert format_offset(value) == "—"


class TestFormatOthers:
    def test_format_ms(self):
        assert format_ms(0.0523) == "52.3 ms"
        assert format_ms(0.0523, digits=0) == "52 ms"
        assert format_ms(0.0) == "0.0 ms"
        assert format_ms(None) == "—"
        assert format_ms(float("nan")) == "—"

    def test_format_duration(self):
        assert format_duration(0.0523) == "52 ms"
        assert format_duration(0.999) == "999 ms"
        assert format_duration(1.234) == "1.23 s"
        assert format_duration(0.0) == "0 ms"
        assert format_duration(None) == "—"
        assert format_duration(float("inf")) == "—"

    def test_format_datetime_uses_local_time(self):
        ts = 1_700_000_000.0
        expected = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
        assert format_datetime(ts) == expected
        assert format_clock_time(ts) == datetime.fromtimestamp(ts).strftime("%H:%M:%S")

    @pytest.mark.parametrize("value", [None, float("nan"), 1e30, -1e30])
    def test_format_datetime_invalid(self, value):
        assert format_datetime(value) == "—"
        assert format_clock_time(value) == "—"

    def test_describe_exception(self):
        assert describe_exception(ValueError("坏值")) == "坏值"
        assert describe_exception(ValueError()) == "ValueError"
        assert describe_exception(RuntimeError("   ")) == "RuntimeError"


class TestSystemTimeConversion:
    def test_known_timestamp(self):
        base = datetime(2026, 12, 28, 12, 34, 56, tzinfo=timezone.utc)
        ts = base.timestamp() + 0.789
        st = unix_to_systemtime(ts)
        assert (st.wYear, st.wMonth, st.wDay) == (2026, 12, 28)
        assert (st.wHour, st.wMinute, st.wSecond, st.wMilliseconds) == (12, 34, 56, 789)
        assert st.wDayOfWeek == 0  # 由系统忽略

    def test_rounding_carries_over_midnight(self):
        base = datetime(2026, 1, 1, 23, 59, 59, tzinfo=timezone.utc)
        st = unix_to_systemtime(base.timestamp() + 0.9996)
        assert (st.wYear, st.wMonth, st.wDay) == (2026, 1, 2)
        assert (st.wHour, st.wMinute, st.wSecond, st.wMilliseconds) == (0, 0, 0, 0)

    def test_truncation_just_below_next_second(self):
        base = datetime(2026, 1, 1, 23, 59, 59, tzinfo=timezone.utc)
        st = unix_to_systemtime(base.timestamp() + 0.9994)
        assert (st.wDay, st.wHour, st.wMinute, st.wSecond, st.wMilliseconds) == (
            1,
            23,
            59,
            59,
            999,
        )

    @pytest.mark.parametrize(
        "value",
        [float("nan"), float("inf"), float("-inf"), -1e20, 1e20, 1e15, "not a number"],
    )
    def test_invalid_timestamp(self, value):
        with pytest.raises(TimeSetError):
            unix_to_systemtime(value)

    def test_epoch(self):
        st = unix_to_systemtime(0.0)
        assert (st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond) == (
            1970,
            1,
            1,
            0,
            0,
            0,
        )

    def test_millisecond_rounding(self):
        st = unix_to_systemtime(0.1234)
        assert st.wMilliseconds == 123
        st = unix_to_systemtime(0.1236)
        assert st.wMilliseconds == 124


class TestWindowsHelpers:
    def test_is_admin_returns_bool(self):
        assert isinstance(is_admin(), bool)

    @pytest.mark.skipif(not timeutil.IS_WINDOWS, reason="仅 Windows 可测试特权 API")
    def test_enable_privilege_returns_bool(self):
        # 普通权限下返回 False，管理员权限下返回 True；不应抛出异常
        assert isinstance(enable_privilege(), bool)

    def test_set_system_time_rejects_invalid_value_before_syscall(self):
        # 非法时间应在调用 SetSystemTime 之前被拒绝，不会真正改动系统时间
        with pytest.raises(TimeSetError):
            timeutil.set_system_time(float("nan"))

    def test_self_command_source_mode(self, monkeypatch):
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Python\python.exe")
        file, params, directory = self_command(["--autostart", "on"])
        assert file == r"C:\Python\python.exe"
        assert params == "-m timeseek --autostart on"
        assert directory is not None and directory.endswith("TimeSeek")

    def test_self_command_frozen_mode(self, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Apps\TimeSeek.exe")
        file, params, directory = self_command(["--autostart", "on", "--config", "a b.json"])
        assert file == r"C:\Apps\TimeSeek.exe"
        assert params == '--autostart on --config "a b.json"'
        assert directory is None

    def test_self_command_minimized(self, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Apps\TimeSeek.exe")
        assert self_command(["--minimized"])[1] == "--minimized"
