"""SNTP 协议客户端测试：时间戳换算、报文解析与本地 UDP 回环。"""

from __future__ import annotations

import math
import os
import socket
import struct
import threading
import time

import pytest

from timeseek.sntp import (
    NTP_EPOCH_OFFSET,
    NTP_PACKET_SIZE,
    NtpError,
    build_request,
    ntp_to_unix,
    parse_response,
    query,
    unix_to_ntp,
)

T1 = 1_700_000_000.0
ORIGINATE = struct.pack("!II", *unix_to_ntp(T1))


def _ts(unix_ts: float) -> bytes:
    return struct.pack("!II", *unix_to_ntp(unix_ts))


def make_response(
    *,
    li: int = 0,
    vn: int = 4,
    mode: int = 4,
    stratum: int = 2,
    refid: bytes = b"LOCL",
    originate: bytes = ORIGINATE,
    recv_ts: bytes | None = None,
    tx_ts: bytes | None = None,
    recv_unix: float = T1,
    tx_unix: float = T1,
    padding: bytes = b"",
) -> bytes:
    packet = bytearray(NTP_PACKET_SIZE)
    packet[0] = (li << 6) | (vn << 3) | mode
    packet[1] = stratum
    packet[2] = 6  # poll
    packet[3] = 0xEC  # precision
    packet[12:16] = refid
    packet[24:32] = originate
    packet[32:40] = recv_ts if recv_ts is not None else _ts(recv_unix)
    packet[40:48] = tx_ts if tx_ts is not None else _ts(tx_unix)
    return bytes(packet) + padding


# ---------------------------------------------------------------------------
# 时间戳换算
# ---------------------------------------------------------------------------


class TestTimestampConversion:
    def test_unix_epoch_maps_to_ntp_epoch(self):
        assert unix_to_ntp(0.0) == (NTP_EPOCH_OFFSET, 0)

    def test_half_second_fraction(self):
        sec, frac = unix_to_ntp(10.5)
        assert sec == NTP_EPOCH_OFFSET + 10
        assert frac == 1 << 31

    def test_rounding_carry_into_seconds(self):
        # 小数部分四舍五入后进位到秒
        sec, frac = unix_to_ntp(100.99999999999)
        assert frac == 0
        assert sec == NTP_EPOCH_OFFSET + 101

    @pytest.mark.parametrize(
        "ts",
        [
            0.0,
            1.5,
            1_700_000_000.123456,
            1_893_456_000.0,  # 2030
            2_100_000_000.0,  # 2036 之后
            2_208_988_800.0,  # 2040
        ],
    )
    def test_roundtrip_with_reference(self, ts):
        sec, frac = unix_to_ntp(ts)
        assert 0 <= sec < 1 << 32
        result = ntp_to_unix(sec, frac, reference=ts)
        assert result == pytest.approx(ts, abs=1e-6)

    def test_2036_wraparound_uses_reference(self):
        future = 2_200_000_000.0  # 2039 年，秒字段已经回绕
        sec, frac = unix_to_ntp(future)
        raw_sec = future + NTP_EPOCH_OFFSET
        assert raw_sec > 1 << 32  # 确认确实跨越了回绕点
        assert sec == raw_sec - (1 << 32)
        assert ntp_to_unix(sec, frac, reference=future) == pytest.approx(future, abs=1e-6)

    def test_reference_in_era0_picks_era0(self):
        ts = 1_700_000_000.0
        sec, frac = unix_to_ntp(ts)
        assert ntp_to_unix(sec, frac, reference=ts + 3600) == pytest.approx(ts, abs=1e-6)

    def test_invalid_timestamp_raises(self):
        with pytest.raises(ValueError):
            unix_to_ntp(float("nan"))
        with pytest.raises(ValueError):
            unix_to_ntp(float("inf"))


# ---------------------------------------------------------------------------
# 请求构造
# ---------------------------------------------------------------------------


class TestBuildRequest:
    def test_header_and_length(self):
        packet, originate = build_request(T1)
        assert len(packet) == NTP_PACKET_SIZE
        assert packet[0] == 0x1B  # LI=0, VN=3, Mode=3
        assert packet[1] == 0  # stratum 由客户端填 0
        assert packet[2] == 0  # poll
        assert packet[3] == 0  # precision
        assert packet[12:40] == b"\x00" * 28  # 未填写的字段保持为空
        assert packet[40:48] == originate
        assert len(originate) == 8
        assert struct.unpack("!II", originate) == unix_to_ntp(T1)

    def test_nonzero_transmit(self):
        packet, _ = build_request(T1)
        assert packet[40:48] != b"\x00" * 8


# ---------------------------------------------------------------------------
# 响应解析
# ---------------------------------------------------------------------------


class TestParseResponse:
    def test_offset_and_delay_positive_offset(self):
        offset_true = 10.0
        one_way = 0.05
        proc = 0.001
        t2 = T1 + one_way + offset_true
        t3 = t2 + proc
        t4 = T1 + 2 * one_way
        data = make_response(originate=ORIGINATE, recv_unix=t2, tx_unix=t3)
        result = parse_response(data, ORIGINATE, host="example.test", t1=T1, t4=t4)
        assert result.offset == pytest.approx(offset_true + proc / 2, abs=1e-6)
        assert result.delay == pytest.approx(2 * one_way - proc, abs=1e-6)
        assert result.stratum == 2
        assert result.host == "example.test"
        assert result.port == 123
        assert result.server_time == pytest.approx(t3, abs=1e-6)
        assert result.rtt == pytest.approx(t4 - T1)

    def test_negative_offset_local_clock_ahead(self):
        offset_true = -3.25
        t2 = T1 + 0.02 + offset_true
        t3 = t2 + 0.0005
        t4 = T1 + 0.04
        data = make_response(recv_unix=t2, tx_unix=t3)
        result = parse_response(data, ORIGINATE, t1=T1, t4=t4)
        assert result.offset == pytest.approx(offset_true + 0.00025, abs=1e-6)
        assert result.delay == pytest.approx(0.0395, abs=1e-6)

    def test_negative_delay_is_clamped_to_zero(self):
        # 服务器处理时间比本机观测的 RTT 还长（时钟精度导致），延迟不应为负
        data = make_response(recv_unix=T1 + 0.1, tx_unix=T1 + 0.5)
        result = parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.2)
        assert result.delay == 0.0

    def test_fractional_timestamps_preserve_precision(self):
        t2 = 1_700_000_000.123456
        t3 = 1_700_000_000.123999
        t4 = T1 + 0.1
        data = make_response(recv_unix=t2, tx_unix=t3)
        result = parse_response(data, ORIGINATE, t1=T1, t4=t4)
        expected_offset = ((t2 - T1) + (t3 - t4)) / 2
        assert result.offset == pytest.approx(expected_offset, abs=1e-6)

    def test_stratum_one(self):
        data = make_response(stratum=1, recv_unix=T1, tx_unix=T1)
        assert parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01).stratum == 1

    def test_extra_payload_is_ignored(self):
        data = make_response(padding=b"\x01\x02\x03\x04")
        result = parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01)
        assert result.offset == pytest.approx(-0.005, abs=1e-6)

    def test_version_field_not_restricted(self):
        for vn in (1, 3, 4):
            data = make_response(vn=vn)
            assert parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01).stratum == 2

    def test_kiss_o_death(self):
        data = make_response(stratum=0, refid=b"RATE")
        with pytest.raises(NtpError, match="KoD: RATE"):
            parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01)

    def test_kiss_o_death_unknown_code(self):
        data = make_response(stratum=0, refid=b"\x00\x00\x00\x00")
        with pytest.raises(NtpError, match="UNKNOWN"):
            parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01)

    def test_unsynchronized_leap_indicator(self):
        data = make_response(li=3)
        with pytest.raises(NtpError, match="尚未同步"):
            parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01)

    def test_stratum_16_unsynchronized(self):
        data = make_response(stratum=16)
        with pytest.raises(NtpError, match="Stratum=16"):
            parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01)

    def test_wrong_mode(self):
        for mode in (0, 1, 2, 3, 5, 7):
            data = make_response(mode=mode)
            with pytest.raises(NtpError, match="模式无效"):
                parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01)

    def test_originate_mismatch(self):
        data = make_response(originate=b"\x01" * 8)
        with pytest.raises(NtpError, match="Originate 不匹配"):
            parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01)

    def test_short_packet(self):
        with pytest.raises(NtpError, match="长度不足"):
            parse_response(make_response()[:47], ORIGINATE, t1=T1, t4=T1 + 0.01)

    def test_missing_transmit_timestamp(self):
        data = make_response(tx_ts=b"\x00" * 8)
        with pytest.raises(NtpError, match="缺少发送时间戳"):
            parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01)

    def test_non_bytes_payload(self):
        with pytest.raises(NtpError, match="格式无效"):
            parse_response("not bytes", ORIGINATE, t1=T1, t4=T1 + 0.01)  # type: ignore[arg-type]

    def test_receive_timestamp_zero_is_still_parsed_by_formula(self):
        # 接收时间戳为 0 时公式仍可计算（由 syncer 侧决定是否可信），不应崩溃
        data = make_response(recv_ts=b"\x00" * 8, tx_unix=T1)
        result = parse_response(data, ORIGINATE, t1=T1, t4=T1 + 0.01)
        assert math.isfinite(result.offset)


# ---------------------------------------------------------------------------
# 本地 UDP 回环测试（不依赖外网）
# ---------------------------------------------------------------------------


class _FakeNtpServer:
    """运行在 127.0.0.1 随机端口上的极简 NTP 服务器，用于回环测试。"""

    def __init__(self, offset: float = 0.0, respond: bool = True) -> None:
        self.offset = offset
        self.respond = respond
        self.requests: list[bytes] = []
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.settimeout(0.05)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> "_FakeNtpServer":
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self._sock.close()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                break
            self.requests.append(data)
            if not self.respond:
                continue
            now = time.time() + self.offset
            originate = data[40:48] if len(data) >= 48 else b"\x00" * 8
            packet = bytearray(NTP_PACKET_SIZE)
            packet[0] = 0x24  # LI=0, VN=4, Mode=4
            packet[1] = 2
            packet[12:16] = b"FAKE"
            packet[24:32] = originate
            packet[32:40] = _ts(now)
            packet[40:48] = _ts(now)
            self._sock.sendto(bytes(packet), addr)


class TestQueryLoopback:
    def test_successful_query(self):
        with _FakeNtpServer(offset=0.0) as server:
            result = query("127.0.0.1", server.port, timeout=2.0)
        assert result.host == "127.0.0.1"
        assert result.port == server.port
        assert abs(result.offset) < 0.5  # 回环延迟极小，偏移接近 0
        assert result.delay >= 0.0
        assert result.stratum == 2
        assert len(server.requests) == 1
        assert server.requests[0][0] == 0x1B
        assert len(server.requests[0]) == NTP_PACKET_SIZE

    def test_offset_towards_simulated_server_clock(self):
        with _FakeNtpServer(offset=120.0) as server:
            result = query("127.0.0.1", server.port, timeout=2.0)
        assert 119.5 < result.offset < 120.5

    def test_timeout_when_server_silent(self):
        with _FakeNtpServer(respond=False) as server:
            started = time.monotonic()
            with pytest.raises(NtpError, match="超时"):
                query("127.0.0.1", server.port, timeout=0.3)
            elapsed = time.monotonic() - started
        assert 0.25 <= elapsed < 1.5

    def test_invalid_arguments(self):
        with pytest.raises(NtpError):
            query("", 123, timeout=1.0)
        with pytest.raises(ValueError):
            query("127.0.0.1", 123, timeout=0.0)
        with pytest.raises(ValueError):
            query("127.0.0.1", 123, timeout=float("nan"))

    def test_unresolvable_host(self, monkeypatch):
        def fail_getaddrinfo(*args, **kwargs):
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

        monkeypatch.setattr(socket, "getaddrinfo", fail_getaddrinfo)
        with pytest.raises(NtpError, match="域名解析失败"):
            query("nonexistent-host-timeseek.invalid", 123, timeout=0.5)


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("TIMESEEK_NETWORK_TESTS") != "1",
    reason="设置 TIMESEEK_NETWORK_TESTS=1 后运行真实网络集成测试",
)
class TestRealNetwork:
    @pytest.mark.parametrize("host", ["ntp.aliyun.com", "ntp.tencent.com"])
    def test_public_ntp_servers(self, host):
        result = query(host, 123, timeout=3.0)
        assert abs(result.offset) < 60.0
        assert result.delay >= 0.0
        assert 1 <= result.stratum < 16
