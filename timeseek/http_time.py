"""HTTP 时间兜底：当所有 NTP 来源都不可达（例如出站 UDP 123 被拦截）时，
通过 HTTPS 响应头中的 ``Date`` 字段获取服务器时间。

精度受 HTTP 响应粒度（1 秒）与网络耗时影响，通常在 1 秒以内，仅作为兜底。
"""

from __future__ import annotations

import logging
import time
import urllib.request
from email.utils import parsedate_to_datetime
from typing import Any, Callable

from .sntp import NtpError, NtpResult

log = logging.getLogger(__name__)

# 国内可达性较好的 HTTPS 站点，任意一个返回 Date 头即可
DEFAULT_HTTP_TIME_URLS: tuple[str, ...] = (
    "https://www.baidu.com",
    "https://www.aliyun.com",
    "https://www.qq.com",
    "https://www.microsoft.com",
)
HTTP_STRATUM = 15  # 兜底结果标记为最低层级


def parse_http_date(value: str | None) -> float | None:
    """解析 HTTP ``Date`` 头（RFC 2822 / HTTP-date），返回 Unix 时间戳。"""
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def query_http_time(
    url: str,
    timeout: float = 5.0,
    *,
    opener: Callable[..., Any] | None = None,
    clock: Callable[[], float] = time.time,
) -> NtpResult:
    """向 ``url`` 发送 HEAD 请求，用 ``Date`` 头估算时间偏差。

    :raises NtpError: 网络错误、缺少 Date 头或格式非法
    """
    open_request = opener or urllib.request.urlopen
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "TimeSeek/1.0"})
    t1 = clock()
    try:
        with open_request(request, timeout=timeout) as response:
            date_header = response.headers.get("Date")
            t4 = clock()
    except NtpError:
        raise
    except Exception as exc:  # noqa: BLE001 - urllib 抛出的异常类型多样
        raise NtpError(f"网络错误: {exc.__class__.__name__}") from exc
    server_time = parse_http_date(date_header)
    if server_time is None:
        raise NtpError("响应缺少有效的 Date 头")
    # Date 头只有秒级精度，用请求往返的中间时刻近似本机时间
    local_mid = (t1 + t4) / 2.0
    offset = server_time - local_mid
    delay = max(0.0, t4 - t1)
    return NtpResult(
        host=url,
        port=443,
        offset=offset,
        delay=delay,
        stratum=HTTP_STRATUM,
        server_time=server_time,
        t1=t1,
        t4=t4,
    )
