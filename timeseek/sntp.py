"""纯 Python 实现的 SNTP 客户端（RFC 4330 / RFC 5905 子集），仅依赖标准库。

只实现客户端最常用的单播模式（Mode 3 请求 / Mode 4 响应），
返回服务器时间相对本机时间的偏差 offset 与往返延迟 delay。
"""

from __future__ import annotations

import logging
import math
import socket
import struct
import time
from dataclasses import dataclass

log = logging.getLogger(__name__)

NTP_PORT = 123
NTP_PACKET_SIZE = 48
NTP_EPOCH_OFFSET = 2_208_988_800  # 1900-01-01 到 1970-01-01 的秒数
_NTP_ERA_SECONDS = 1 << 32
_FRACTION_SCALE = 1 << 32

_MODE_CLIENT = 3
_MODE_SERVER = 4
_VERSION = 3
_LI_ALARM = 3

# 响应中关键字段的切片位置
_RESP_HEADER = 0
_RESP_STRATUM = 1
_RESP_REFID = slice(12, 16)
_RESP_ORIGINATE = slice(24, 32)
_RESP_RECEIVE = slice(32, 40)
_RESP_TRANSMIT = slice(40, 48)


class NtpError(Exception):
    """SNTP 查询失败。异常消息面向最终用户，可直接展示。"""


@dataclass(frozen=True)
class NtpResult:
    """一次成功的 SNTP 查询结果。"""

    host: str
    port: int
    offset: float  # 服务器时间 - 本机时间（秒），正数表示本机慢了
    delay: float  # 网络往返延迟（秒，已扣除服务器处理时间）
    stratum: int  # 服务器层级，1 为最优
    server_time: float  # 服务器发送响应时的 Unix 时间（秒）
    t1: float  # 本机发送请求时刻（Unix 时间）
    t4: float  # 本机收到响应时刻（Unix 时间）

    @property
    def rtt(self) -> float:
        """本机观测到的请求-响应耗时（含服务器处理时间）。"""
        return max(0.0, self.t4 - self.t1)


# ---------------------------------------------------------------------------
# 时间戳换算
# ---------------------------------------------------------------------------


def unix_to_ntp(unix_ts: float) -> tuple[int, int]:
    """把 Unix 时间（秒）转换为 NTP 的（32 位秒，32 位小数）二元组。"""
    if not math.isfinite(unix_ts):
        raise ValueError("时间戳必须是有限数值")
    whole = math.floor(unix_ts)
    fraction = unix_ts - whole
    frac_units = int(round(fraction * _FRACTION_SCALE))
    seconds = whole + NTP_EPOCH_OFFSET
    if frac_units >= _FRACTION_SCALE:
        frac_units -= _FRACTION_SCALE
        seconds += 1
    seconds &= 0xFFFFFFFF  # 32 位回绕（2036 年后进入 era 1）
    return seconds, frac_units


def ntp_to_unix(seconds: int, fraction: int, reference: float | None = None) -> float:
    """把 NTP 时间戳转换为 Unix 时间（秒）。

    NTP 的 32 位秒字段每 2^32 秒（约 136 年）回绕一次。由于 RFC 4330 的
    era 0 覆盖 1900–2036、era 1 覆盖 2036–2172，当提供 ``reference``
    （通常是本机收到的时刻）时，选择与参考时间最接近的纪元，从而正确处理
    2036 年回绕；本机时钟误差只要在 ±68 年内都能得到正确结果。
    """
    base = seconds - NTP_EPOCH_OFFSET + fraction / _FRACTION_SCALE
    if reference is None:
        return base
    best = base
    best_distance = abs(base - reference)
    for era in (-1, 1, 2):
        candidate = base + era * _NTP_ERA_SECONDS
        distance = abs(candidate - reference)
        if distance < best_distance:
            best = candidate
            best_distance = distance
    return best


# ---------------------------------------------------------------------------
# 报文构造与解析
# ---------------------------------------------------------------------------


def build_request(transmit_unix: float) -> tuple[bytes, bytes]:
    """构造 48 字节的 SNTP 客户端请求包。

    返回 ``(packet, originate)``：``originate`` 是写入报文的 Transmit 字段
    （8 字节），用于后续校验响应的 Originate 字段是否与之一致。
    """
    seconds, fraction = unix_to_ntp(transmit_unix)
    packet = bytearray(NTP_PACKET_SIZE)
    # LI = 0（无警告）, VN = 3, Mode = 3（client）
    packet[0] = (_VERSION << 3) | _MODE_CLIENT
    originate = struct.pack("!II", seconds, fraction)
    packet[40:48] = originate
    return bytes(packet), originate


def _decode_code(raw: bytes) -> str:
    return raw.decode("ascii", errors="ignore").strip("\x00 ") or "UNKNOWN"


def parse_response(
    data: bytes,
    originate: bytes,
    *,
    host: str = "",
    port: int = NTP_PORT,
    t1: float,
    t4: float,
) -> NtpResult:
    """校验并解析服务器响应，计算 offset 与 delay。

    :param data: 收到的 UDP 载荷
    :param originate: 请求包中发送的 Transmit 字段（8 字节）
    :param t1: 本机发送请求的时刻
    :param t4: 本机收到响应的时刻
    :raises NtpError: 响应不合法（长度、模式、KoD、未同步、校验失败等）
    """
    if not isinstance(data, (bytes, bytearray)):
        raise NtpError("响应格式无效")
    if len(data) < NTP_PACKET_SIZE:
        raise NtpError(f"响应长度不足（{len(data)} 字节，至少需要 {NTP_PACKET_SIZE} 字节）")

    header = data[_RESP_HEADER]
    leap = (header >> 6) & 0x03
    mode = header & 0x07
    stratum = data[_RESP_STRATUM]

    if mode != _MODE_SERVER:
        raise NtpError(f"响应模式无效（Mode={mode}）")

    if stratum == 0:
        code = _decode_code(bytes(data[_RESP_REFID]))
        raise NtpError(f"服务器拒绝请求（KoD: {code}）")

    if leap == _LI_ALARM:
        raise NtpError("服务器时间尚未同步（LI=3）")

    if stratum >= 16:
        raise NtpError(f"服务器时间不可用（Stratum={stratum}）")

    if bytes(data[_RESP_ORIGINATE]) != bytes(originate):
        raise NtpError("响应校验失败（Originate 不匹配）")

    recv_raw = bytes(data[_RESP_RECEIVE])
    tx_raw = bytes(data[_RESP_TRANSMIT])

    # 服务器没有填写 Transmit 时间戳
    if tx_raw == b"\x00" * 8:
        raise NtpError("响应缺少发送时间戳")

    recv_sec, recv_frac = struct.unpack("!II", recv_raw)
    tx_sec, tx_frac = struct.unpack("!II", tx_raw)

    t2 = ntp_to_unix(recv_sec, recv_frac, reference=t4)
    t3 = ntp_to_unix(tx_sec, tx_frac, reference=t4)

    offset = ((t2 - t1) + (t3 - t4)) / 2.0
    delay = (t4 - t1) - (t3 - t2)
    if not (math.isfinite(offset) and math.isfinite(delay)):
        raise NtpError("响应时间戳无效")

    return NtpResult(
        host=host,
        port=port,
        offset=offset,
        delay=max(0.0, delay),
        stratum=stratum,
        server_time=t3,
        t1=t1,
        t4=t4,
    )


# ---------------------------------------------------------------------------
# 网络查询
# ---------------------------------------------------------------------------


def _resolve(host: str, port: int) -> list[tuple[int, tuple]]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)
    except socket.gaierror as exc:
        raise NtpError(f"域名解析失败: {host}") from exc
    except OSError as exc:
        raise NtpError(f"地址解析失败: {host}（{exc}）") from exc

    addresses: list[tuple[int, tuple]] = []
    seen: set[tuple[int, tuple]] = set()
    for family, _socktype, _proto, _canonname, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        key = (family, sockaddr)
        if key in seen:
            continue
        seen.add(key)
        addresses.append((family, sockaddr))
    if not addresses:
        raise NtpError(f"无法解析到可用的 IP 地址: {host}")
    return addresses


def query(host: str, port: int = NTP_PORT, timeout: float = 2.0) -> NtpResult:
    """向指定 NTP 服务器发起一次 SNTP 查询。

    同一域名解析出多个地址（如 IPv6 + IPv4）时会依次尝试，整体耗时不超过
    ``timeout`` 秒。

    :raises NtpError: 超时、DNS 失败、网络错误或响应不合法
    """
    if not host:
        raise NtpError("服务器地址为空")
    timeout = float(timeout)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout 必须为正数")

    addresses = _resolve(host, port)
    log.debug(
        "SNTP 查询 %s:%s（超时 %.2f 秒，解析到 %d 个地址：%s）",
        host,
        port,
        timeout,
        len(addresses),
        ", ".join(str(item[1]) for item in addresses),
    )
    overall_deadline = time.monotonic() + timeout
    last_error: NtpError | None = None

    for index, (family, sockaddr) in enumerate(addresses):
        now = time.monotonic()
        remaining = overall_deadline - now
        if remaining <= 0:
            break
        # 多个地址平分剩余时间，避免第一个不可达的地址耗尽全部超时
        left = len(addresses) - index
        attempt_timeout = remaining if left <= 1 else max(0.2, remaining / left)
        attempt_deadline = min(overall_deadline, now + attempt_timeout)
        log.debug("  尝试 %s（本次最多等待 %.2f 秒）", sockaddr, attempt_timeout)

        t1 = time.time()
        request, originate = build_request(t1)
        sock: socket.socket | None = None
        try:
            sock = socket.socket(family, socket.SOCK_DGRAM)
            sock.settimeout(max(0.01, attempt_deadline - time.monotonic()))
            sock.connect(sockaddr)
            sock.send(request)
            remaining = attempt_deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout()
            sock.settimeout(remaining)
            data = sock.recv(512)
            t4 = time.time()
            result = parse_response(
                data, originate, host=host, port=port, t1=t1, t4=t4
            )
            log.debug(
                "  收到 %s 响应：offset=%+.6f s, delay=%.2f ms, stratum=%s, rtt=%.2f ms",
                host,
                result.offset,
                result.delay * 1000.0,
                result.stratum,
                (t4 - t1) * 1000.0,
            )
            return result
        except socket.timeout:
            last_error = NtpError("请求超时")
            log.debug("  %s 地址 %s 超时（%.2f 秒内无响应）", host, sockaddr, attempt_timeout)
        except ConnectionResetError:
            # Windows 下 UDP 端口不可达会触发 ICMP 并被转换为连接重置
            last_error = NtpError("连接被重置（服务器端口不可达）")
            log.debug("  %s 地址 %s 端口不可达（ConnectionResetError）", host, sockaddr)
        except NtpError as exc:
            # 收到响应但内容不合法：换一个地址也没有意义，直接报告
            log.debug("  %s 响应校验失败：%s", host, exc)
            raise exc
        except OSError as exc:
            last_error = NtpError(f"网络错误: {exc.strerror or exc}")
            log.debug("  %s 地址 %s 网络错误：%s", host, sockaddr, exc)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    log.debug("SNTP 查询 %s 最终失败：%s", host, last_error or "请求超时")
    raise last_error or NtpError("请求超时")
