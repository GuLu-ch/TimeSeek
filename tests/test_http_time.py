"""HTTP 时间兜底测试（不访问网络）。"""

from __future__ import annotations

import email.utils
import io
from datetime import datetime, timezone

import pytest

from timeseek.http_time import HTTP_STRATUM, parse_http_date, query_http_time
from timeseek.sntp import NtpError


class _FakeResponse(io.IOBase):
    def __init__(self, headers):
        self.headers = headers


def test_parse_http_date_valid():
    text = "Tue, 29 Dec 2026 01:02:03 GMT"
    assert parse_http_date(text) == pytest.approx(
        datetime(2026, 12, 29, 1, 2, 3, tzinfo=timezone.utc).timestamp()
    )


@pytest.mark.parametrize("value", [None, "", "not a date"])
def test_parse_http_date_invalid(value):
    assert parse_http_date(value) is None


def test_query_http_time_computes_offset():
    server = datetime(2026, 12, 29, 1, 2, 3, tzinfo=timezone.utc)
    header = email.utils.format_datetime(server, usegmt=True)
    real = datetime(2026, 12, 29, 1, 2, 0, tzinfo=timezone.utc).timestamp()  # 本机慢 3 秒

    class FakeTime:
        def __init__(self):
            self.now = real
            self.calls = 0

        def time(self):
            self.calls += 1
            return self.now + (0.2 if self.calls > 1 else 0.0)

    import timeseek.http_time as module

    fake = FakeTime()
    original = module.time.time
    module.time.time = fake.time
    try:
        result = query_http_time("https://example.test", 2.0, opener=lambda req, timeout: _FakeResponse({"Date": header}))
    finally:
        module.time.time = original
    assert result.host == "https://example.test"
    assert result.port == 443
    assert result.stratum == HTTP_STRATUM
    assert result.offset == pytest.approx(3.0 - 0.1, abs=0.01)
    assert result.delay == pytest.approx(0.2, abs=1e-6)


def test_query_http_time_missing_date_header():
    with pytest.raises(NtpError, match="Date"):
        query_http_time("https://example.test", 2.0, opener=lambda req, timeout: _FakeResponse({}))


def test_query_http_time_network_error():
    def boom(req, timeout):
        raise OSError("refused")

    with pytest.raises(NtpError, match="网络错误"):
        query_http_time("https://example.test", 2.0, opener=boom)
