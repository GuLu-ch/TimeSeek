"""多来源、并发、多轮重试的时间同步引擎。"""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, Sequence

from .config import Config, SourceConfig
from .sntp import NtpError, NtpResult, query as sntp_query
from .timeutil import describe_exception, format_ms, format_offset

log = logging.getLogger(__name__)

# query_fn(host, port, timeout) -> NtpResult；可注入以便测试
QueryFn = Callable[[str, int, float], NtpResult]
ProgressFn = Callable[[str], None]

# 整轮等待的额外宽限：覆盖线程调度与 DNS 解析等非 socket 超时开销
DEFAULT_ROUND_GRACE = 0.3
# 收到首个成功响应后，再短暂收集其它来源的响应（用于择优），随后立即结束本轮
DEFAULT_SUCCESS_GRACE = 0.35
TIMEOUT_ERROR = "请求超时"
COLLECT_WINDOW_ERROR = "未在收集时间内响应"


@dataclass
class SourceResult:
    """单个时间源在一次同步过程中的最终结果。"""

    host: str
    port: int = 123
    ok: bool = False
    offset: float | None = None  # 服务器时间 - 本机时间（秒）
    delay: float | None = None  # 往返延迟（秒）
    stratum: int | None = None
    error: str | None = None
    attempts: int = 0

    def display(self) -> str:
        return self.host if self.port == 123 else f"{self.host}:{self.port}"


@dataclass
class ProbeResult:
    """「测试全部来源」时单个来源的探测结果（只查询一次，不重试）。"""

    host: str
    port: int = 123
    ok: bool = False
    offset: float | None = None
    delay: float | None = None
    stratum: int | None = None
    error: str | None = None

    def display(self) -> str:
        return self.host if self.port == 123 else f"{self.host}:{self.port}"


@dataclass
class SyncOutcome:
    """一次完整同步的结果汇总。"""

    success: bool
    best: SourceResult | None
    results: list[SourceResult]
    rounds_used: int
    elapsed: float  # 总耗时（秒）
    error: str | None = None

    @property
    def failed(self) -> list[SourceResult]:
        return [r for r in self.results if not r.ok]

    @property
    def succeeded(self) -> list[SourceResult]:
        return [r for r in self.results if r.ok]


@dataclass
class _Attempt:
    """一轮中单个来源的一次查询尝试。"""

    ok: bool
    offset: float | None = None
    delay: float | None = None
    stratum: int | None = None
    error: str | None = None


def _safe_progress(on_progress: ProgressFn | None, message: str) -> None:
    if on_progress is None:
        return
    try:
        on_progress(message)
    except Exception:  # noqa: BLE001 - 进度回调异常不影响同步
        log.debug("进度回调抛出异常", exc_info=True)


def _do_query(query_fn: QueryFn, host: str, port: int, timeout: float) -> _Attempt:
    """执行一次查询并校验返回值，永不抛出异常。"""
    try:
        raw = query_fn(host, port, timeout)
    except NtpError as exc:
        return _Attempt(False, error=describe_exception(exc))
    except Exception as exc:  # noqa: BLE001
        return _Attempt(False, error=f"内部错误：{describe_exception(exc)}")

    try:
        offset = float(getattr(raw, "offset"))
        delay = float(getattr(raw, "delay"))
        stratum = int(getattr(raw, "stratum"))
    except (AttributeError, TypeError, ValueError):
        return _Attempt(False, error="响应数据无效")
    if not (math.isfinite(offset) and math.isfinite(delay)) or delay < 0:
        return _Attempt(False, error="响应数据无效（数值非法）")
    if not 1 <= stratum <= 15:
        return _Attempt(False, error=f"响应层级无效（Stratum={stratum}）")
    return _Attempt(True, offset=offset, delay=delay, stratum=stratum)


def _attempt_round(
    sources: Sequence[SourceConfig],
    query_fn: QueryFn,
    timeout: float,
    grace: float,
    cancel_event: threading.Event | None,
    success_grace: float = DEFAULT_SUCCESS_GRACE,
    wait_all: bool = False,
) -> list[_Attempt]:
    """并发查询给定来源一次。

    结束条件（任一满足）：
    - 全部来源都已返回；
    - （``wait_all=False`` 时）收到首个成功响应后经过了 ``success_grace`` 秒
      （短暂收集其它响应用于择优）；
    - 达到整轮截止时间 ``timeout + grace``；
    - 收到取消信号。

    每个查询运行在独立守护线程中。未在结束前返回的查询会被忽略
    （其线程在后台自行结束），从而保证 DNS 解析卡住等情况不会拖慢整轮同步。
    """
    count = len(sources)
    if count == 0:
        return []

    outcomes: list[_Attempt | None] = [None] * count
    lock = threading.Lock()
    remaining = count
    all_done = threading.Event()
    first_success_at: float | None = None

    def worker(index: int, host: str, port: int) -> None:
        nonlocal remaining, first_success_at
        try:
            attempt = _do_query(query_fn, host, port, timeout)
        except BaseException as exc:  # noqa: BLE001 - 守护线程不得静默失败
            attempt = _Attempt(False, error=f"内部错误：{describe_exception(exc)}")
        if attempt.ok:
            log.debug(
                "来源 %s:%s 成功：offset=%+.6fs, delay=%.2f ms, stratum=%s",
                host,
                port,
                attempt.offset,
                (attempt.delay or 0.0) * 1000.0,
                attempt.stratum,
            )
        else:
            log.debug("来源 %s:%s 失败：%s", host, port, attempt.error)
        with lock:
            outcomes[index] = attempt
            remaining -= 1
            if attempt.ok and first_success_at is None:
                first_success_at = time.monotonic()
            if remaining == 0:
                all_done.set()

    for index, source in enumerate(sources):
        threading.Thread(
            target=worker,
            args=(index, source.host, source.port),
            name=f"timeseek-query-{source.host}",
            daemon=True,
        ).start()

    deadline = time.monotonic() + max(0.0, timeout) + max(0.0, grace)
    cancelled = False
    while not all_done.wait(0.02):
        now = time.monotonic()
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        if now >= deadline:
            break
        if not wait_all:
            with lock:
                first_ok = first_success_at
            if first_ok is not None and now >= first_ok + max(0.0, success_grace):
                break

    snapshot = list(outcomes)
    any_ok = any(item is not None and item.ok for item in snapshot)
    if any_ok and not wait_all:
        missing_error = COLLECT_WINDOW_ERROR
    elif cancelled:
        missing_error = "已取消"
    else:
        missing_error = TIMEOUT_ERROR
    result: list[_Attempt] = []
    for item in snapshot:
        if item is None:
            result.append(_Attempt(False, error=missing_error))
        else:
            result.append(item)
    return result


def sync_time(
    config: Config,
    *,
    query_fn: QueryFn | None = None,
    on_progress: ProgressFn | None = None,
    cancel_event: threading.Event | None = None,
    round_grace: float = DEFAULT_ROUND_GRACE,
    success_grace: float = DEFAULT_SUCCESS_GRACE,
) -> SyncOutcome:
    """按配置执行一次多源、多轮同步。

    流程：每轮并发查询所有尚未成功的来源；本轮出现任意成功响应后，
    再短暂收集其它来源的响应（默认 0.25 秒）用于择优，然后立即返回；
    若本轮全部失败，则仅对失败的来源进入下一轮重试，直到用尽轮数。

    择优规则：``delay`` 最小者优先，延迟相同则 ``stratum`` 更小者优先。
    """
    query = query_fn or sntp_query
    sources = config.enabled_sources()
    rounds = max(1, int(config.rounds))
    timeout = float(config.timeout)
    started = time.monotonic()

    if not sources:
        return SyncOutcome(
            success=False,
            best=None,
            results=[],
            rounds_used=0,
            elapsed=0.0,
            error="没有启用的时间源，请先添加并启用至少一个时间源",
        )

    results = [SourceResult(host=s.host, port=s.port) for s in sources]
    pending = list(range(len(sources)))
    rounds_used = 0
    log.debug(
        "同步引擎启动：%d/%d 个启用来源，最多 %d 轮，单次超时 %.2f 秒，成功收集窗口 %.2f 秒",
        len(sources),
        len(config.sources),
        rounds,
        timeout,
        success_grace,
    )

    for round_no in range(1, rounds + 1):
        if cancel_event is not None and cancel_event.is_set():
            return SyncOutcome(
                success=False,
                best=None,
                results=results,
                rounds_used=rounds_used,
                elapsed=time.monotonic() - started,
                error="同步已取消",
            )

        rounds_used = round_no
        _safe_progress(
            on_progress,
            f"第 {round_no}/{rounds} 轮：正在并发查询 {len(pending)} 个时间源…",
        )

        attempts = _attempt_round(
            [sources[i] for i in pending],
            query,
            timeout,
            round_grace,
            cancel_event,
            success_grace,
        )

        if cancel_event is not None and cancel_event.is_set():
            return SyncOutcome(
                success=False,
                best=None,
                results=results,
                rounds_used=rounds_used,
                elapsed=time.monotonic() - started,
                error="同步已取消",
            )

        ok_indexes: list[int] = []
        for idx, attempt in zip(pending, attempts):
            item = results[idx]
            item.attempts += 1
            if attempt.ok:
                item.ok = True
                item.offset = attempt.offset
                item.delay = attempt.delay
                item.stratum = attempt.stratum
                item.error = None
                ok_indexes.append(idx)
            else:
                item.ok = False
                item.error = attempt.error or "未知错误"
                log.debug(
                    "第 %d 轮 %s 失败: %s", round_no, item.display(), item.error
                )

        if ok_indexes:
            best_index = min(
                ok_indexes,
                key=lambda i: (
                    results[i].delay if results[i].delay is not None else math.inf,
                    results[i].stratum if results[i].stratum is not None else 99,
                ),
            )
            best = results[best_index]
            elapsed = time.monotonic() - started
            log.debug(
                "第 %d 轮响应来源：%s；择优采用 %s（delay=%.2f ms, stratum=%s）",
                round_no,
                ", ".join(
                    f"{results[i].display()}({format_ms(results[i].delay)})" for i in ok_indexes
                ),
                best.display(),
                (best.delay or 0.0) * 1000.0,
                best.stratum,
            )
            _safe_progress(
                on_progress,
                f"第 {round_no} 轮成功：{len(ok_indexes)}/{len(pending)} 个来源响应，"
                f"采用 {best.display()}（延迟 {format_ms(best.delay)}，"
                f"偏差 {format_offset(best.offset)}）",
            )
            return SyncOutcome(
                success=True,
                best=best,
                results=results,
                rounds_used=rounds_used,
                elapsed=elapsed,
                error=None,
            )

        pending = [i for i in range(len(sources)) if not results[i].ok]
        _safe_progress(
            on_progress,
            f"第 {round_no} 轮未获得有效响应（{len(pending)} 个来源失败）"
            + ("，准备重试…" if round_no < rounds else ""),
        )

    elapsed = time.monotonic() - started
    return SyncOutcome(
        success=False,
        best=None,
        results=results,
        rounds_used=rounds_used,
        elapsed=elapsed,
        error=f"经过 {rounds_used} 轮尝试，{len(sources)} 个时间源均未返回有效响应",
    )


def probe_sources(
    sources: Sequence[SourceConfig],
    timeout: float,
    *,
    query_fn: QueryFn | None = None,
    round_grace: float = DEFAULT_ROUND_GRACE,
) -> list[ProbeResult]:
    """并发探测给定来源各一次（不重试、不择优、等待全部返回或超时）。

    用于界面的「测试全部来源」。返回顺序与输入一致。
    """
    source_list = list(sources)
    if not source_list:
        return []
    attempts = _attempt_round(
        source_list,
        query_fn or sntp_query,
        float(timeout),
        round_grace,
        None,
        success_grace=0.0,
        wait_all=True,
    )
    return [
        ProbeResult(
            host=source.host,
            port=source.port,
            ok=attempt.ok,
            offset=attempt.offset,
            delay=attempt.delay,
            stratum=attempt.stratum,
            error=attempt.error,
        )
        for source, attempt in zip(source_list, attempts)
    ]
