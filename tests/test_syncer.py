"""多源多轮同步引擎测试（注入假的 query_fn，不访问网络）。"""

from __future__ import annotations

import os
import threading
import time

import pytest

from timeseek.config import Config, SourceConfig
from timeseek.sntp import NtpError, NtpResult
from timeseek.syncer import (
    COLLECT_WINDOW_ERROR,
    TIMEOUT_ERROR,
    sync_time,
)


def make_config(
    hosts: tuple[str, ...] = ("a.test", "b.test", "c.test"),
    *,
    rounds: int = 2,
    timeout: float = 0.3,
    enabled: dict[str, bool] | None = None,
) -> Config:
    enabled = enabled or {}
    return Config(
        sources=[SourceConfig(h, 123, enabled.get(h, True)) for h in hosts],
        rounds=rounds,
        timeout=timeout,
    )


def ok_result(host: str, offset: float = 0.012, delay: float = 0.02, stratum: int = 2) -> NtpResult:
    return NtpResult(
        host=host,
        port=123,
        offset=offset,
        delay=delay,
        stratum=stratum,
        server_time=1_700_000_000.0,
        t1=1_700_000_000.0,
        t4=1_700_000_000.0 + delay,
    )


class FakeQuery:
    """按主机配置行为序列：异常则抛出，NtpResult 则返回，可调用对象则延迟执行。

    序列中最后一项会被重复使用（模拟「每次都失败」或「重试后成功」）。
    """

    def __init__(self, behaviours: dict[str, list] | None = None, default=None) -> None:
        self._behaviours = {h: list(seq) for h, seq in (behaviours or {}).items()}
        self._default = default
        self.calls: list[tuple[str, int, float]] = []
        self._lock = threading.Lock()

    def calls_for(self, host: str) -> int:
        return sum(1 for call in self.calls if call[0] == host)

    def __call__(self, host: str, port: int, timeout: float):
        with self._lock:
            self.calls.append((host, port, timeout))
            seq = self._behaviours.get(host)
            if seq:
                item = seq.pop(0) if len(seq) > 1 else seq[0]
            else:
                item = self._default
        if callable(item) and not isinstance(item, BaseException):
            item = item(host, port, timeout)
        if isinstance(item, BaseException):
            raise item
        return item


def run(cfg: Config, fake: FakeQuery, **kwargs):
    kwargs.setdefault("round_grace", 0.08)
    kwargs.setdefault("success_grace", 0.05)
    return sync_time(cfg, query_fn=fake, **kwargs)


class TestSuccessSelection:
    def test_first_round_success_picks_lowest_delay(self):
        fake = FakeQuery(
            {
                "a.test": [ok_result("a.test", offset=0.10, delay=0.30)],
                "b.test": [ok_result("b.test", offset=0.20, delay=0.10)],
                "c.test": [ok_result("c.test", offset=0.30, delay=0.20)],
            }
        )
        outcome = run(make_config(), fake)
        assert outcome.success is True
        assert outcome.rounds_used == 1
        assert outcome.error is None
        assert outcome.best is not None
        assert outcome.best.host == "b.test"
        assert outcome.best.offset == pytest.approx(0.20)
        assert outcome.best.delay == pytest.approx(0.10)
        assert outcome.best.attempts == 1
        assert len(outcome.results) == 3
        assert [r.attempts for r in outcome.results] == [1, 1, 1]
        assert len(outcome.succeeded) == 3
        assert outcome.failed == []
        assert len(fake.calls) == 3
        assert {c[0] for c in fake.calls} == {"a.test", "b.test", "c.test"}
        assert all(c[2] == 0.3 for c in fake.calls)

    def test_tie_on_delay_prefers_lower_stratum(self):
        fake = FakeQuery(
            {
                "a.test": [ok_result("a.test", delay=0.05, stratum=3)],
                "b.test": [ok_result("b.test", delay=0.05, stratum=1)],
                "c.test": [ok_result("c.test", delay=0.06, stratum=1)],
            }
        )
        outcome = run(make_config(), fake)
        assert outcome.success and outcome.best.host == "b.test"

    def test_negative_offset_is_preserved(self):
        fake = FakeQuery(
            {
                "a.test": [ok_result("a.test", offset=-1.5, delay=0.01)],
                "b.test": [ok_result("b.test", offset=0.0, delay=0.50)],
                "c.test": [ok_result("c.test", offset=0.0, delay=0.50)],
            }
        )
        outcome = run(make_config(), fake)
        assert outcome.success
        assert outcome.best.offset == pytest.approx(-1.5)

    def test_partial_failure_still_succeeds_without_retry(self):
        fake = FakeQuery(
            {
                "a.test": [NtpError(TIMEOUT_ERROR)],
                "b.test": [ok_result("b.test", delay=0.04)],
                "c.test": [NtpError("域名解析失败: c.test")],
            }
        )
        outcome = run(make_config(rounds=3), fake)
        assert outcome.success is True
        assert outcome.rounds_used == 1
        assert outcome.best.host == "b.test"
        a, b, c = outcome.results
        assert (a.ok, a.error, a.attempts) == (False, TIMEOUT_ERROR, 1)
        assert (b.ok, b.error, b.attempts) == (True, None, 1)
        assert (c.ok, c.error, c.attempts) == (False, "域名解析失败: c.test", 1)
        assert fake.calls_for("a.test") == 1
        assert fake.calls_for("c.test") == 1
        assert len(outcome.failed) == 2
        assert len(outcome.succeeded) == 1

    def test_only_enabled_sources_are_queried(self):
        fake = FakeQuery(
            {
                "a.test": [ok_result("a.test")],
                "b.test": [NtpError("不应被查询")],
                "c.test": [ok_result("c.test", delay=0.5)],
            }
        )
        cfg = make_config(enabled={"b.test": False})
        outcome = run(cfg, fake)
        assert outcome.success
        assert [r.host for r in outcome.results] == ["a.test", "c.test"]
        assert fake.calls_for("b.test") == 0

    def test_custom_port_is_forwarded(self):
        cfg = Config(sources=[SourceConfig("a.test", 12345, True)], rounds=1, timeout=0.5)
        fake = FakeQuery({"a.test": [ok_result("a.test")]})
        outcome = run(cfg, fake)
        assert outcome.success
        assert fake.calls[0][1] == 12345
        assert outcome.best.port == 12345

    def test_results_keep_source_order(self):
        fake = FakeQuery(
            {
                "a.test": [ok_result("a.test", delay=0.3)],
                "b.test": [ok_result("b.test", delay=0.1)],
                "c.test": [ok_result("c.test", delay=0.2)],
            }
        )
        outcome = run(make_config(), fake)
        assert [r.host for r in outcome.results] == ["a.test", "b.test", "c.test"]
        assert outcome.best.host == "b.test"


class TestRetries:
    def test_full_failure_then_retry_success(self):
        fake = FakeQuery(
            {
                "a.test": [NtpError("请求超时"), ok_result("a.test", delay=0.2, offset=0.5)],
                "b.test": [NtpError("连接被重置（服务器端口不可达）")],
                "c.test": [NtpError("请求超时"), ok_result("c.test", delay=0.1, offset=0.7)],
            }
        )
        outcome = run(make_config(rounds=3), fake)
        assert outcome.success is True
        assert outcome.rounds_used == 2
        assert outcome.best.host == "c.test"
        a, b, c = outcome.results
        assert (a.ok, a.attempts) == (True, 2)
        assert (b.ok, b.attempts) == (False, 2)
        assert (c.ok, c.attempts) == (True, 2)
        assert fake.calls_for("a.test") == 2
        assert fake.calls_for("b.test") == 2
        assert fake.calls_for("c.test") == 2
        assert b.error == "连接被重置（服务器端口不可达）"

    def test_all_rounds_fail(self):
        fake = FakeQuery({"a.test": [NtpError("请求超时")]}, default=NtpError("请求超时"))
        outcome = run(make_config(rounds=3), fake)
        assert outcome.success is False
        assert outcome.best is None
        assert outcome.rounds_used == 3
        assert outcome.error is not None
        assert "3 轮" in outcome.error and "3 个时间源" in outcome.error
        assert [r.attempts for r in outcome.results] == [3, 3, 3]
        assert all(not r.ok for r in outcome.results)
        assert all(r.error == "请求超时" for r in outcome.results)
        assert len(fake.calls) == 9

    def test_last_error_is_kept(self):
        fake = FakeQuery(
            {
                "a.test": [NtpError("请求超时"), NtpError("服务器拒绝请求（KoD: RATE）")],
                "b.test": [NtpError("请求超时")],
                "c.test": [NtpError("请求超时")],
            }
        )
        outcome = run(make_config(hosts=("a.test", "b.test", "c.test"), rounds=2), fake)
        assert outcome.success is False
        assert outcome.results[0].attempts == 2
        assert outcome.results[0].error == "服务器拒绝请求（KoD: RATE）"

    def test_single_round_config(self):
        fake = FakeQuery(default=NtpError("请求超时"))
        outcome = run(make_config(hosts=("a.test",), rounds=1), fake)
        assert outcome.success is False
        assert outcome.rounds_used == 1
        assert fake.calls_for("a.test") == 1

    def test_no_enabled_sources(self):
        fake = FakeQuery(default=ok_result("x"))
        cfg = Config(sources=[SourceConfig("a.test", enabled=False)], rounds=2, timeout=0.3)
        outcome = run(cfg, fake)
        assert outcome.success is False
        assert outcome.best is None
        assert outcome.results == []
        assert outcome.rounds_used == 0
        assert "没有启用的时间源" in outcome.error
        assert fake.calls == []

    def test_empty_sources(self):
        outcome = run(Config(sources=[]), FakeQuery(default=None))
        assert outcome.success is False
        assert "没有启用的时间源" in outcome.error


class TestTimeoutAndCancel:
    def test_stuck_query_is_cut_off_at_round_deadline(self):
        def stuck(host, port, timeout):
            time.sleep(5.0)
            return ok_result(host)

        fake = FakeQuery(
            {"a.test": [stuck], "b.test": [NtpError("域名解析失败")], "c.test": [NtpError("请求超时")]}
        )
        started = time.monotonic()
        outcome = run(make_config(rounds=1, timeout=0.1), fake)
        elapsed = time.monotonic() - started
        assert outcome.success is False
        assert outcome.results[0].error == TIMEOUT_ERROR
        assert outcome.results[0].attempts == 1
        # 整轮上限 timeout(0.1) + grace(0.08)，远小于卡住线程的 5 秒
        assert elapsed < 0.8

    def test_stuck_query_does_not_block_retry_round_success(self):
        def stuck(host, port, timeout):
            time.sleep(5.0)
            return ok_result(host)

        fake = FakeQuery(
            {
                "a.test": [stuck, NtpError("请求超时")],
                "b.test": [ok_result("b.test", delay=0.05), ok_result("b.test", delay=0.05)],
            }
        )
        started = time.monotonic()
        outcome = run(make_config(hosts=("a.test", "b.test"), rounds=2, timeout=0.1), fake)
        elapsed = time.monotonic() - started
        assert outcome.success is True
        assert outcome.best.host == "b.test"
        assert outcome.rounds_used == 1
        assert elapsed < 1.0

    def test_early_exit_after_first_success_does_not_wait_for_full_timeout(self):
        def stuck(host, port, timeout):
            time.sleep(5.0)
            return ok_result(host)

        fake = FakeQuery(
            {"a.test": [ok_result("a.test", delay=0.01)], "b.test": [stuck], "c.test": [stuck]}
        )
        started = time.monotonic()
        # timeout 很大（2 秒），但收到首个成功后只等待 success_grace(0.1 秒) 收集窗口
        outcome = run(make_config(timeout=2.0), fake, success_grace=0.1, round_grace=0.3)
        elapsed = time.monotonic() - started
        assert outcome.success is True
        assert outcome.best.host == "a.test"
        assert elapsed < 0.9
        b = next(r for r in outcome.results if r.host == "b.test")
        assert (b.ok, b.error, b.attempts) == (False, COLLECT_WINDOW_ERROR, 1)

    def test_collect_window_gathers_slower_sources_for_better_choice(self):
        # a 先成功（延迟较大），b 稍晚但在收集窗口内成功（延迟更小）→ 应选 b
        def delayed(host, port, timeout):
            time.sleep(0.05)
            return ok_result(host, delay=0.001)

        fake = FakeQuery(
            {
                "a.test": [ok_result("a.test", delay=0.3)],
                "b.test": [delayed],
                "c.test": [NtpError("请求超时")],
            }
        )
        outcome = run(make_config(timeout=1.0), fake, success_grace=0.3, round_grace=0.2)
        assert outcome.success
        assert outcome.best.host == "b.test"
        assert outcome.rounds_used == 1

    def test_cancel_before_start(self):
        cancel = threading.Event()
        cancel.set()
        fake = FakeQuery(default=ok_result("a.test"))
        outcome = run(make_config(), fake, cancel_event=cancel)
        assert outcome.success is False
        assert outcome.error == "同步已取消"
        assert outcome.rounds_used == 0
        assert fake.calls == []

    def test_cancel_during_round_returns_quickly(self):
        def stuck(host, port, timeout):
            time.sleep(5.0)
            return ok_result(host)

        fake = FakeQuery(default=stuck)
        cancel = threading.Event()
        timer = threading.Timer(0.1, cancel.set)
        timer.start()
        started = time.monotonic()
        try:
            outcome = run(make_config(timeout=5.0), fake, cancel_event=cancel, round_grace=1.0)
        finally:
            timer.cancel()
        elapsed = time.monotonic() - started
        assert outcome.success is False
        assert outcome.error == "同步已取消"
        assert elapsed < 1.0


class TestValidationAndRobustness:
    @pytest.mark.parametrize(
        ("bad", "fragment"),
        [
            (lambda h: ok_result(h, offset=float("nan")), "数值非法"),
            (lambda h: ok_result(h, offset=float("inf")), "数值非法"),
            (lambda h: NtpResult(h, 123, 0.0, -0.1, 2, 0.0, 0.0, 0.0), "数值非法"),
            (lambda h: NtpResult(h, 123, 0.0, float("nan"), 2, 0.0, 0.0, 0.0), "数值非法"),
            (lambda h: ok_result(h, stratum=0), "层级无效"),
            (lambda h: ok_result(h, stratum=16), "层级无效"),
            (lambda h: object(), "响应数据无效"),
            (lambda h: None, "响应数据无效"),
        ],
    )
    def test_invalid_results_are_rejected(self, bad, fragment):
        fake = FakeQuery({"a.test": [bad("a.test")]})
        outcome = run(make_config(hosts=("a.test",), rounds=1), fake)
        assert outcome.success is False
        assert outcome.best is None
        assert fragment in outcome.results[0].error

    def test_unexpected_exception_is_wrapped(self):
        fake = FakeQuery(default=RuntimeError("boom"))
        outcome = run(make_config(hosts=("a.test",), rounds=1), fake)
        assert outcome.success is False
        assert "内部错误" in outcome.results[0].error
        assert "boom" in outcome.results[0].error

    def test_internal_error_after_retry_can_still_succeed(self):
        fake = FakeQuery(
            {"a.test": [RuntimeError("boom"), ok_result("a.test")]},
            default=NtpError("请求超时"),
        )
        outcome = run(make_config(hosts=("a.test", "b.test"), rounds=2), fake)
        assert outcome.success is True
        assert outcome.best.host == "a.test"
        assert outcome.rounds_used == 2

    def test_progress_callback_receives_round_messages(self):
        messages: list[str] = []
        fake = FakeQuery(default=ok_result("a.test", delay=0.02))
        outcome = run(make_config(hosts=("a.test",), rounds=2), fake, on_progress=messages.append)
        assert outcome.success
        assert any("第 1/2 轮" in m for m in messages)
        assert any("第 1 轮成功" in m for m in messages)
        assert any("a.test" in m for m in messages)

    def test_progress_callback_reports_retry(self):
        messages: list[str] = []
        fake = FakeQuery(default=NtpError("请求超时"))
        outcome = run(make_config(hosts=("a.test",), rounds=2), fake, on_progress=messages.append)
        assert not outcome.success
        assert any("准备重试" in m for m in messages)
        round2 = [m for m in messages if "第 2 轮未获得有效响应" in m]
        assert round2 and "准备重试" not in round2[0]

    def test_progress_callback_exception_is_ignored(self):
        def boom(_: str) -> None:
            raise RuntimeError("ui gone")

        fake = FakeQuery(default=ok_result("a.test"))
        outcome = run(make_config(hosts=("a.test",)), fake, on_progress=boom)
        assert outcome.success is True

    def test_sync_does_not_mutate_config(self):
        cfg = make_config()
        before = cfg.to_dict()
        run(cfg, FakeQuery(default=ok_result("a.test")))
        assert cfg.to_dict() == before


class TestHttpFallback:
    def _config(self, **kw):
        cfg = make_config(rounds=1)
        return cfg

    def test_fallback_used_when_all_ntp_fail(self):
        fake = FakeQuery(default=NtpError("请求超时"))
        http_results = []

        def http_query(url, timeout):
            http_results.append(url)
            return NtpResult(host=url, port=443, offset=1.5, delay=0.3, stratum=15, server_time=1.0, t1=0.8, t4=1.1)

        outcome = sync_time(
            self._config(), query_fn=fake, http_fallback=True, http_query=http_query,
            http_urls=("https://a.test", "https://b.test"), round_grace=0.05, success_grace=0.05,
        )
        assert outcome.success is True
        assert outcome.via_http_fallback is True
        assert outcome.best is not None and outcome.best.low_precision is True
        assert outcome.best.host == "https://a.test"
        assert "HTTP 兜底" in outcome.best.display()
        assert http_results == ["https://a.test"]  # 第一个成功即停止
        assert outcome.rounds_used == 1
        assert len(outcome.failed) == 3
        assert len(outcome.results) == 4

    def test_fallback_disabled_keeps_failure(self):
        fake = FakeQuery(default=NtpError("请求超时"))
        calls = []
        outcome = sync_time(
            self._config(), query_fn=fake, http_fallback=False,
            http_query=lambda u, t: calls.append(u), round_grace=0.05, success_grace=0.05,
        )
        assert outcome.success is False
        assert calls == []
        assert "HTTP" not in (outcome.error or "")

    def test_fallback_all_urls_fail_reports_hint(self):
        fake = FakeQuery(default=NtpError("请求超时"))

        def http_query(url, timeout):
            raise NtpError("网络错误: timeout")

        outcome = sync_time(
            self._config(), query_fn=fake, http_fallback=True, http_query=http_query,
            http_urls=("https://a.test", "https://b.test"), round_grace=0.05, success_grace=0.05,
        )
        assert outcome.success is False
        assert "UDP 123" in outcome.error

    def test_fallback_skipped_when_cancelled(self):
        cancel = threading.Event()
        fake = FakeQuery(default=lambda h, p, t: (cancel.set(), NtpError("请求超时"))[1])
        calls = []
        outcome = sync_time(
            self._config(), query_fn=fake, cancel_event=cancel, http_fallback=True,
            http_query=lambda u, t: calls.append(u), round_grace=0.05, success_grace=0.05,
        )
        assert outcome.success is False
        assert outcome.error == "同步已取消"
        assert calls == []

    def test_fallback_not_used_when_ntp_succeeds(self):
        fake = FakeQuery(default=ok_result("a.test"))
        calls = []
        outcome = sync_time(
            self._config(), query_fn=fake, http_fallback=True,
            http_query=lambda u, t: calls.append(u), round_grace=0.05, success_grace=0.05,
        )
        assert outcome.success is True
        assert outcome.via_http_fallback is False
        assert calls == []


class TestProbeSources:
    def test_probes_each_source_once_and_waits_for_all(self):
        from timeseek.syncer import probe_sources

        def slow_ok(host, port, timeout):
            time.sleep(0.06)
            return ok_result(host, delay=0.03, offset=-0.02)

        fake = FakeQuery(
            {
                "a.test": [NtpError("请求超时")],
                "b.test": [ok_result("b.test", delay=0.01, offset=0.01)],
                "c.test": [slow_ok],
            }
        )
        cfg = make_config()
        results = probe_sources(cfg.sources, timeout=0.5, query_fn=fake, round_grace=0.1)
        assert [r.host for r in results] == ["a.test", "b.test", "c.test"]
        assert results[0].ok is False and results[0].error == "请求超时"
        assert results[1].ok is True and results[1].delay == pytest.approx(0.01)
        # 即使 b 先成功，也要等待较慢的 c 返回
        assert results[2].ok is True and results[2].offset == pytest.approx(-0.02)
        assert results[2].delay == pytest.approx(0.03)
        assert [fake.calls_for(h) for h in ("a.test", "b.test", "c.test")] == [1, 1, 1]

    def test_probe_stuck_source_is_bounded(self):
        from timeseek.syncer import probe_sources

        def stuck(host, port, timeout):
            time.sleep(5.0)
            return ok_result(host)

        fake = FakeQuery(
            {"a.test": [stuck], "b.test": [NtpError("域名解析失败")], "c.test": [NtpError("请求超时")]}
        )
        started = time.monotonic()
        results = probe_sources(make_config().sources, timeout=0.1, query_fn=fake, round_grace=0.08)
        elapsed = time.monotonic() - started
        assert results[0].ok is False and results[0].error == TIMEOUT_ERROR
        assert elapsed < 0.8

    def test_probe_empty_and_disabled_sources(self):
        from timeseek.syncer import probe_sources

        assert probe_sources([], timeout=0.1) == []
        # probe_sources 只探测传入的来源，不关心 enabled 标志（由调用方决定传哪些）
        fake = FakeQuery(default=ok_result("a.test"))
        results = probe_sources([SourceConfig("a.test", enabled=False)], timeout=0.2, query_fn=fake, round_grace=0.05)
        assert len(results) == 1 and results[0].ok is True

    def test_probe_invalid_result_is_reported(self):
        from timeseek.syncer import probe_sources

        fake = FakeQuery({"a.test": [ok_result("a.test", offset=float("nan"))]})
        results = probe_sources([SourceConfig("a.test")], timeout=0.2, query_fn=fake, round_grace=0.05)
        assert results[0].ok is False
        assert "数值非法" in results[0].error


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("TIMESEEK_NETWORK_TESTS") != "1",
    reason="设置 TIMESEEK_NETWORK_TESTS=1 后运行真实网络集成测试",
)
class TestRealSync:
    def test_default_sources_real_sync(self):
        from timeseek.config import DEFAULT_SOURCES

        cfg = Config(timeout=2.0, rounds=2)
        assert len(cfg.sources) == len(DEFAULT_SOURCES)
        messages: list[str] = []
        outcome = sync_time(cfg, on_progress=messages.append)
        print("\n".join(messages))
        for r in outcome.results:
            if r.ok:
                print(f"OK   {r.display():28s} offset={r.offset:+.4f}s delay={r.delay*1000:.1f}ms stratum={r.stratum}")
            else:
                print(f"FAIL {r.display():28s} {r.error}")
        assert outcome.success is True
        assert outcome.best is not None
        assert abs(outcome.best.offset) < 3600.0
        assert outcome.rounds_used in (1, 2)
        # 快速结束：远小于 2 轮 × 2 秒的最坏情况
        assert outcome.elapsed < 3.0
