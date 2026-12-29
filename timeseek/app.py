"""应用控制器与命令行入口。

- GUI/托盘模式：加载配置 → 创建主窗口与托盘 → 调度后台同步与定时任务；
- 命令行模式：``--sync`` 无界面同步一次；``--autostart on|off`` 供提权辅助进程调用。
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import APP_DESCRIPTION, APP_NAME, APP_TITLE, __version__, autostart, paths, w32time
from .config import Config, ConfigStore, SourceConfig, dedupe_sources
from .logging_setup import setup_logging
from .scheduler import SyncScheduler
from .single_instance import SingleInstance
from .syncer import COLLECT_WINDOW_ERROR, ProbeResult, SyncOutcome, probe_sources, sync_time
from .timeutil import (
    TimeSetError,
    describe_exception,
    format_clock_time,
    format_datetime,
    format_duration,
    format_ms,
    format_offset,
    is_admin,
    run_elevated,
    set_system_time,
)

log = logging.getLogger("timeseek.app")

TRIGGER_LABELS = {
    "manual": "手动",
    "tray": "托盘",
    "schedule": "定时",
    "startup": "启动",
}


@dataclass
class RunResult:
    """一次同步（含校时阶段）的完整结果。"""

    outcome: SyncOutcome
    trigger: str
    applied: bool
    dry_run: bool
    admin: bool
    error: str | None
    finished_at: float
    target_time: float | None = None

    @property
    def best(self):
        return self.outcome.best

    @property
    def ok(self) -> bool:
        """同步成功且没有需要报告的错误（已校准或模拟模式检测成功）。"""
        return self.outcome.success and self.error is None

    def trigger_label(self) -> str:
        return TRIGGER_LABELS.get(self.trigger, self.trigger)

    def tray_summary(self) -> str:
        """供托盘状态行/提示使用的单行摘要。"""
        if self.outcome.success and self.outcome.best is not None:
            best = self.outcome.best
            if self.applied:
                return f"已校准 {format_offset(best.offset)}"
            if self.dry_run:
                return f"检测 {format_offset(best.offset)}（模拟）"
            return f"偏差 {format_offset(best.offset)}（未修改时间）"
        reason = self.error or self.outcome.error or "未知错误"
        return f"同步失败：{reason}"

    @property
    def low_precision(self) -> bool:
        """本次是否使用了 HTTP 时间兜底（精度约 1 秒）。"""
        return self.outcome.via_http_fallback

    def notification(self) -> tuple[str, str]:
        """返回托盘通知的 ``(标题, 内容)``。"""
        best = self.outcome.best
        if not self.outcome.success or best is None:
            return (f"{APP_NAME} · 同步失败", self.error or self.outcome.error or "未知错误")
        detail = (
            f"来源 {best.display()} · 延迟 {format_ms(best.delay)} · "
            f"耗时 {format_duration(self.outcome.elapsed)}"
        )
        if self.applied:
            suffix = "（HTTP 兜底，精度约 1 秒）" if self.low_precision else ""
            return (f"{APP_NAME} · 时间已校准", f"修正 {format_offset(best.offset)}{suffix}（{detail}）")
        if self.dry_run:
            return (
                f"{APP_NAME} · 检测完成（模拟）",
                f"本机偏差 {format_offset(best.offset)}（{detail}）",
            )
        return (
            f"{APP_NAME} · 检测完成，但未修改时间",
            f"本机偏差 {format_offset(best.offset)}；{self.error or '未知原因'}",
        )

    def headline(self) -> str:
        """界面状态区的大标题。"""
        best = self.outcome.best
        if self.outcome.success and best is not None:
            suffix = "（HTTP 兜底）" if self.low_precision else ""
            if self.applied:
                return f"时间已校准{suffix}：修正 {format_offset(best.offset)}"
            if self.dry_run:
                return f"检测完成（模拟模式）{suffix}：本机偏差 {format_offset(best.offset)}"
            return f"检测到偏差 {format_offset(best.offset)}，但未能修改系统时间"
        return f"同步失败：{self.outcome.error or self.error or '未知错误'}"

    def detail(self) -> str:
        """界面状态区的说明文字（保持两行以内，更多细节写入日志）。"""
        best = self.outcome.best
        if self.outcome.success and best is not None:
            text = (
                f"来源 {best.display()} · 延迟 {format_ms(best.delay)} · "
                f"{len(self.outcome.succeeded)}/{len(self.outcome.results)} 个来源响应 · "
                f"第 {self.outcome.rounds_used} 轮成功 · 耗时 {format_duration(self.outcome.elapsed)}"
            )
            if self.error:
                text += f"\n未修改系统时间：{self.error}"
            return text
        return (
            f"已尝试 {len(self.outcome.results)} 个时间源、共 {self.outcome.rounds_used} 轮，"
            f"耗时 {format_duration(self.outcome.elapsed)} · 详细原因见日志"
        )


class Application:
    """TimeSeek 的中央控制器：协调配置、同步引擎、调度器、托盘与主窗口。"""

    def __init__(
        self,
        config_path: Path | str | None = None,
        *,
        instance: SingleInstance | None = None,
        logs_ready: bool = False,
    ) -> None:
        if not logs_ready:
            setup_logging()
        self.instance = instance
        self.store = ConfigStore(config_path)
        self.config: Config = self.store.load()
        self.events: queue.Queue = queue.Queue()
        self.admin = is_admin()
        self.last_result: RunResult | None = None
        self.syncing = False
        self._sync_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._quitting = False
        self._autostart_busy = False
        self.w32time_status: w32time.W32TimeStatus | None = None
        self._w32time_busy = False
        self._probe_running = False
        self.autostart_enabled = False
        self.autostart_mode = ""
        self.autostart_label = autostart.AutostartStatus(False, "").label
        self.qt_app = None
        self._pump_timer = None
        self.window = None
        self.tray = None
        self.scheduler = SyncScheduler(self._on_schedule_tick, self.config.interval_minutes)
        self._refresh_autostart_state()
        log.info(
            "TimeSeek %s 启动（管理员权限：%s；配置文件：%s；日志目录：%s）",
            __version__,
            "是" if self.admin else "否",
            self.store.path,
            paths.log_dir(),
        )
        log.info(
            "当前配置：来源 %d 个（启用 %d 个）；最多 %d 轮；单次超时 %g 秒；"
            "定时同步 %s（间隔 %d 分钟）；启动同步 %s；关闭到托盘 %s；通知 %s；模拟模式 %s",
            len(self.config.sources),
            len(self.config.enabled_sources()),
            self.config.rounds,
            self.config.timeout,
            "开启" if self.config.scheduled_enabled else "关闭",
            self.config.interval_minutes,
            "开启" if self.config.sync_on_start else "关闭",
            "开启" if self.config.minimize_to_tray else "关闭",
            "开启" if self.config.notify else "关闭",
            "开启" if self.config.dry_run else "关闭",
        )

    # ------------------------------------------------------------------
    # 状态文本（供界面与托盘读取；均在主线程调用）
    # ------------------------------------------------------------------
    def tray_status_text(self) -> str:
        if self.syncing:
            return "正在同步…"
        result = self.last_result
        if result is None:
            return "尚未同步"
        return f"{result.tray_summary()} · {format_clock_time(result.finished_at)}"

    def tray_tooltip(self) -> str:
        return f"{APP_NAME} — {self.tray_status_text()}"[:127]

    def tray_menu_status(self) -> str:
        return f"状态：{self.tray_status_text()}"

    def is_window_visible(self) -> bool:
        return bool(self.window is not None and self.window.is_visible())

    # ------------------------------------------------------------------
    # 同步
    # ------------------------------------------------------------------
    def _on_schedule_tick(self) -> None:
        # 由调度线程调用；start_sync 线程安全
        self.start_sync("schedule")

    def start_sync(self, trigger: str = "manual") -> bool:
        """启动一次后台同步；已在同步时忽略并返回 False。"""
        if self._quitting:
            return False
        with self._sync_lock:
            if self.syncing:
                log.info("已有同步正在进行，忽略本次请求（触发：%s）", trigger)
                self.events.put(("notice", "正在同步中，请稍候…"))
                return False
            self.syncing = True
            self._cancel_event = threading.Event()
            cancel_event = self._cancel_event
        cfg = self.config.copy()
        log.info("开始同步（触发：%s）", TRIGGER_LABELS.get(trigger, trigger))
        log.debug(
            "同步参数快照：rounds=%s timeout=%s 来源=%s 模拟模式=%s",
            cfg.rounds,
            cfg.timeout,
            [f"{s.display()}({'启用' if s.enabled else '禁用'})" for s in cfg.sources],
            cfg.dry_run,
        )
        self.events.put(("sync_started", trigger))
        threading.Thread(
            target=self._sync_worker,
            args=(trigger, cfg, cancel_event),
            name="timeseek-sync",
            daemon=True,
        ).start()
        return True

    def _sync_worker(self, trigger: str, cfg: Config, cancel_event: threading.Event) -> None:
        started = time.monotonic()
        try:

            def progress(message: str) -> None:
                log.info(message)
                self.events.put(("progress", message))

            outcome = sync_time(
                cfg,
                on_progress=progress,
                cancel_event=cancel_event,
                http_fallback=cfg.http_fallback,
            )
            result = self._finalize_sync(cfg, outcome, trigger)
        except Exception as exc:  # noqa: BLE001 - 兜底，避免工作线程静默失败
            log.exception("同步过程出现未预期错误")
            outcome = SyncOutcome(
                success=False,
                best=None,
                results=[],
                rounds_used=0,
                elapsed=time.monotonic() - started,
                error=f"内部错误：{describe_exception(exc)}",
            )
            result = RunResult(
                outcome=outcome,
                trigger=trigger,
                applied=False,
                dry_run=cfg.dry_run,
                admin=self.admin,
                error=outcome.error,
                finished_at=time.time(),
            )
        finally:
            with self._sync_lock:
                self.syncing = False
        self.last_result = result
        self.events.put(("sync_finished", result))

    def _finalize_sync(self, cfg: Config, outcome: SyncOutcome, trigger: str) -> RunResult:
        """记录每个来源的结果，并按需把系统时间校准到目标值。"""
        finished_at = time.time()
        label = TRIGGER_LABELS.get(trigger, trigger)
        if not outcome.success or outcome.best is None:
            error = outcome.error or "同步失败"
            log.error(
                "同步失败（%s，耗时 %s）：%s", label, format_duration(outcome.elapsed), error
            )
            for item in outcome.results:
                log.info(
                    "  ✗ %s：%s（尝试 %d 次）",
                    item.display(),
                    item.error or "未知错误",
                    item.attempts,
                )
            return RunResult(
                outcome=outcome,
                trigger=trigger,
                applied=False,
                dry_run=cfg.dry_run,
                admin=self.admin,
                error=error,
                finished_at=finished_at,
            )

        for item in outcome.results:
            if item.ok and item.low_precision:
                log.warning(
                    "  ⚠ %s：HTTP 时间兜底（偏差 %s，延迟 %s，精度约 1 秒）",
                    item.display(),
                    format_offset(item.offset),
                    format_ms(item.delay),
                )
            elif item.ok:
                log.info(
                    "  ✓ %s：偏差 %s，延迟 %s，Stratum %s（尝试 %d 次）",
                    item.display(),
                    format_offset(item.offset),
                    format_ms(item.delay),
                    item.stratum,
                    item.attempts,
                )
            elif item.error == COLLECT_WINDOW_ERROR:
                log.info("  … %s：已有更快来源响应，本轮未等待其返回", item.display())
            else:
                log.info(
                    "  ✗ %s：%s（尝试 %d 次）",
                    item.display(),
                    item.error or "未知错误",
                    item.attempts,
                )

        best = outcome.best
        admin_now = is_admin()
        applied = False
        error: str | None = None
        target_time: float | None = None

        if cfg.dry_run:
            log.info("模拟模式：仅检测，不修改系统时间")
        elif not admin_now:
            error = "需要管理员权限才能修改系统时间"
        else:
            # 以当前时刻 + 测量得到的偏移作为目标时间（测量到写入仅间隔毫秒级）
            target_time = time.time() + best.offset
            try:
                before = time.time()
                target_time = time.time() + best.offset
                log.info(
                    "正在校准系统时间：本机 %s（%+.6f 秒）→ 目标 %s",
                    format_datetime(before),
                    best.offset,
                    format_datetime(target_time),
                )
                set_system_time(target_time)
                applied = True
                log.info(
                    "已校准系统时间：目标 %s（修正 %s，来源 %s，第 %s 轮成功，耗时 %s）",
                    format_datetime(target_time),
                    format_offset(best.offset),
                    best.display(),
                    outcome.rounds_used,
                    format_duration(outcome.elapsed),
                )
            except TimeSetError as exc:
                error = describe_exception(exc)
                log.error("修改系统时间失败（来源 %s，偏差 %s）：%s", best.display(), format_offset(best.offset), error)
            except Exception as exc:  # noqa: BLE001 - 未预期异常也要完整记录
                error = f"内部错误：{describe_exception(exc)}"
                log.exception("修改系统时间时发生未预期错误")

        if error:
            log.warning(
                "检测完成但未修改系统时间（本机偏差 %s，来源 %s）：%s",
                format_offset(best.offset),
                best.display(),
                error,
            )

        return RunResult(
            outcome=outcome,
            trigger=trigger,
            applied=applied,
            dry_run=cfg.dry_run,
            admin=admin_now,
            error=error,
            finished_at=finished_at,
            target_time=target_time,
        )

    # ------------------------------------------------------------------
    # 测试全部时间源
    # ------------------------------------------------------------------
    def start_probe(self) -> bool:
        """并发探测所有时间源各一次（不重试）。"""
        if self._quitting:
            return False
        log.info("开始测试全部时间源：共 %d 个，单次超时 %g 秒", len(self.config.sources), self.config.timeout)
        if not self.config.sources:
            self.events.put(("notice", "当前没有可测试的时间源，请先添加"))
            return False
        with self._sync_lock:
            if self.syncing:
                self.events.put(("notice", "正在同步中，请稍候…"))
                return False
            if self._probe_running:
                self.events.put(("notice", "正在测试时间源，请稍候…"))
                return False
            self._probe_running = True
        sources = list(self.config.sources)
        timeout = float(self.config.timeout)
        self.events.put(("probe_started", None))
        threading.Thread(
            target=self._probe_worker,
            args=(sources, timeout),
            name="timeseek-probe",
            daemon=True,
        ).start()
        return True

    def _probe_worker(self, sources: list[SourceConfig], timeout: float) -> None:
        try:
            results = probe_sources(sources, timeout)
        except Exception as exc:  # noqa: BLE001
            log.exception("测试时间源时出错")
            self.events.put(("notice", f"测试时间源失败：{describe_exception(exc)}"))
            results = []
        finally:
            with self._sync_lock:
                self._probe_running = False
        if results:
            ok_count = sum(1 for r in results if r.ok)
            log.info("时间源测试完成：%d/%d 正常", ok_count, len(results))
            for r in results:
                if r.ok:
                    log.info(
                        "  ✓ %s：延迟 %s，偏差 %s，Stratum %s",
                        r.display(),
                        format_ms(r.delay),
                        format_offset(r.offset),
                        r.stratum,
                    )
                else:
                    log.info("  ✗ %s：%s", r.display(), r.error or "未知错误")
        self.events.put(("probe_finished", results))

    # ------------------------------------------------------------------
    # 开机自启
    # ------------------------------------------------------------------
    def _refresh_autostart_state(self) -> None:
        try:
            status = autostart.status()
        except Exception as exc:  # noqa: BLE001
            log.warning("读取开机自启状态失败：%s", exc)
            status = autostart.AutostartStatus(False, "")
        self.autostart_enabled = status.enabled
        self.autostart_mode = status.mode
        self.autostart_label = status.label

    def request_set_autostart(self, enabled: bool) -> bool:
        """请求启用/禁用开机自启（可能弹出 UAC，在后台线程执行）。"""
        if self._quitting:
            return False
        if self._autostart_busy:
            self.events.put(("notice", "正在设置开机自启，请稍候…"))
            return False
        log.info("请求%s开机自启", "启用" if enabled else "关闭")
        self._autostart_busy = True
        self.events.put(("autostart_busy", enabled))
        threading.Thread(
            target=self._autostart_worker,
            args=(enabled,),
            name="timeseek-autostart",
            daemon=True,
        ).start()
        return True

    def _autostart_worker(self, enabled: bool) -> None:
        try:
            ok, message = autostart.apply(enabled)
        except Exception as exc:  # noqa: BLE001
            log.exception("设置开机自启时发生错误")
            ok, message = False, f"设置开机自启时发生错误：{describe_exception(exc)}"
        finally:
            self._autostart_busy = False
        # 在后台线程中读取真实系统状态，主线程处理事件时直接使用
        self._refresh_autostart_state()
        self.events.put(("autostart_finished", ok, message))

    # ------------------------------------------------------------------
    # Windows Time 服务（w32time）诊断与一键修复
    # ------------------------------------------------------------------
    def refresh_w32time_status(self) -> None:
        """在后台线程读取 w32time 状态（执行 sc 命令，避免阻塞界面）。"""
        if self._w32time_busy:
            return
        self._w32time_busy = True
        threading.Thread(
            target=self._w32time_status_worker, name="timeseek-w32time-status", daemon=True
        ).start()

    def _w32time_status_worker(self) -> None:
        try:
            self.w32time_status = w32time.read_status()
        except Exception as exc:  # noqa: BLE001
            log.warning("读取 Windows Time 服务状态失败：%s", exc)
            self.w32time_status = w32time.W32TimeStatus()
        finally:
            self._w32time_busy = False
        self.events.put(("w32time_status", self.w32time_status))

    def request_repair_w32time(self) -> bool:
        """请求一键修复 Windows Time 服务（需要管理员权限，可能弹出 UAC）。"""
        if self._quitting or self._w32time_busy:
            return False
        self._w32time_busy = True
        self.events.put(("w32time_busy", None))
        threading.Thread(
            target=self._w32time_repair_worker, name="timeseek-w32time-repair", daemon=True
        ).start()
        return True

    def _w32time_repair_worker(self) -> None:
        ok: bool = False
        report: list[str] = []
        try:
            if self.admin:
                ok, report = w32time.repair()
            else:
                launched, exit_code, error = run_elevated(["--repair-w32time"], wait=True)
                report.append("已通过管理员授权执行修复" if launched else f"未获得管理员授权：{error}")
                if launched:
                    after = w32time.read_status()
                    ok = exit_code == 0 and after.ok
                    report.append("当前状态：" + after.summary())
        except Exception as exc:  # noqa: BLE001
            log.exception("修复 Windows Time 服务时发生错误")
            report.append(f"修复时发生错误：{describe_exception(exc)}")
        finally:
            self._w32time_busy = False
        for line in report:
            (log.info if ok else log.warning)("w32time：%s", line)
        try:
            self.w32time_status = w32time.read_status()
        except Exception:  # noqa: BLE001
            pass
        self.events.put(("w32time_repaired", ok, "\n".join(report), self.w32time_status))

    # ------------------------------------------------------------------
    # 配置修改（主线程调用）
    # ------------------------------------------------------------------
    def _save_config(self) -> bool:
        try:
            self.store.save(self.config)
            return True
        except OSError as exc:
            log.error("保存配置失败：%s", exc)
            if self.window is not None and not self._quitting:
                self.window.show_error(f"保存配置失败：{exc}")
            return False

    def _after_config_changed(self) -> None:
        if self.window is not None:
            self.window.on_config_changed()
        if self.tray is not None:
            self.tray.update()

    def _sync_scheduler_state(self, *, reset_timer: bool = False) -> None:
        if self.config.scheduled_enabled and not self._quitting:
            self.scheduler.set_interval(self.config.interval_minutes)
            daily = self.config.daily_times if self.config.schedule_mode == "daily" else None
            self.scheduler.set_daily_times(daily)
            if not self.scheduler.running:
                self.scheduler.start()
            elif reset_timer:
                self.scheduler.reset()
        elif self.scheduler.running:
            self.scheduler.stop()

    def apply_settings(
        self,
        *,
        rounds: int,
        timeout: float,
        interval_minutes: int,
        scheduled_enabled: bool,
        sync_on_start: bool,
        minimize_to_tray: bool,
        notify: bool,
        dry_run: bool = False,
        http_fallback: bool = True,
        schedule_mode: str = "interval",
        daily_times: list[str] | None = None,
    ) -> bool:
        """应用「设置」页的全部选项并保存。"""
        cfg = self.config.copy()
        cfg.rounds = rounds
        cfg.timeout = float(timeout)
        cfg.interval_minutes = interval_minutes
        cfg.scheduled_enabled = bool(scheduled_enabled)
        cfg.schedule_mode = schedule_mode
        cfg.daily_times = list(daily_times or [])
        cfg.sync_on_start = bool(sync_on_start)
        cfg.minimize_to_tray = bool(minimize_to_tray)
        cfg.notify = bool(notify)
        cfg.dry_run = bool(dry_run)
        cfg.http_fallback = bool(http_fallback)
        cfg.normalize()
        self.config = cfg
        saved = self._save_config()
        self._sync_scheduler_state(reset_timer=True)
        log.info(
            "设置已应用：最多 %d 轮；单次超时 %g 秒；自动同步 %s（%s）；"
            "启动同步 %s；关闭到托盘 %s；系统通知 %s；模拟模式 %s",
            cfg.rounds,
            cfg.timeout,
            "开启" if cfg.scheduled_enabled else "关闭",
            self.schedule_description(),
            "开启" if cfg.sync_on_start else "关闭",
            "开启" if cfg.minimize_to_tray else "关闭",
            "开启" if cfg.notify else "关闭",
            "开启" if cfg.dry_run else "关闭",
        )
        self._after_config_changed()
        return saved

    def schedule_description(self) -> str:
        """当前自动同步模式的可读描述（每 N 分钟 / 每天 HH:MM…）。"""
        cfg = self.config
        if cfg.schedule_mode == "daily" and cfg.daily_times:
            return "每天 " + "、".join(cfg.daily_times)
        return f"每 {cfg.interval_minutes} 分钟"

    def next_automatic_sync_text(self) -> str | None:
        """主页提示用的「下次自动同步」文字；自动同步关闭时返回 None。"""
        cfg = self.config
        if not cfg.scheduled_enabled:
            return None
        if cfg.schedule_mode == "daily" and cfg.daily_times:
            from .scheduler import next_daily_time

            upcoming = next_daily_time(cfg.daily_times)
            days = (upcoming.date() - datetime.now().date()).days
            when = "今天" if days == 0 else ("明天" if days == 1 else f"{days} 天后")
            return f"{when} {upcoming:%H:%M}"
        minutes = max(1, round(self.scheduler.next_run_in() / 60.0))
        return f"约 {minutes} 分钟后"

    def set_dry_run(self, enabled: bool) -> None:
        cfg = self.config.copy()
        cfg.dry_run = bool(enabled)
        self.config = cfg
        self._save_config()
        log.info("模拟模式已%s", "开启（只检测偏差，不修改系统时间）" if enabled else "关闭")
        self._after_config_changed()

    def set_sources(self, sources: list[SourceConfig]) -> bool:
        cfg = self.config.copy()
        old = {(s.host.lower(), s.port, s.enabled) for s in cfg.sources}
        cfg.sources = dedupe_sources([SourceConfig(s.host, s.port, s.enabled) for s in sources])
        new = {(s.host.lower(), s.port, s.enabled) for s in cfg.sources}
        self.config = cfg
        saved = self._save_config()
        added = sorted(f"{h}:{p}" for h, p, _ in new - old)
        removed = sorted(f"{h}:{p}" for h, p, _ in old - new)
        log.info(
            "时间源已更新：共 %d 个，启用 %d 个%s%s",
            len(cfg.sources),
            sum(1 for s in cfg.sources if s.enabled),
            f"；新增 {', '.join(added)}" if added else "",
            f"；移除 {', '.join(removed)}" if removed else "",
        )
        log.debug("当前时间源列表：%s", [f"{s.display()}({'启用' if s.enabled else '禁用'})" for s in cfg.sources])
        self._after_config_changed()
        return saved

    def toggle_scheduled(self) -> None:
        cfg = self.config.copy()
        cfg.scheduled_enabled = not cfg.scheduled_enabled
        self.config = cfg
        self._save_config()
        self._sync_scheduler_state(reset_timer=True)
        log.info(
            "定时同步已%s（间隔 %d 分钟）",
            "开启" if cfg.scheduled_enabled else "关闭",
            cfg.interval_minutes,
        )
        self._after_config_changed()

    def set_interval(self, minutes: int) -> None:
        """切换为「按间隔」模式并设置间隔（分钟）。"""
        cfg = self.config.copy()
        cfg.interval_minutes = minutes
        cfg.schedule_mode = "interval"
        cfg.normalize()
        self.config = cfg
        self._save_config()
        self._sync_scheduler_state(reset_timer=True)
        log.info("自动同步已切换为按间隔：%d 分钟", cfg.interval_minutes)
        self._after_config_changed()

    def set_theme(self, theme: str) -> None:
        """切换界面主题（auto / dark / light）并保存。"""
        cfg = self.config.copy()
        cfg.theme = theme
        cfg.normalize()
        self.config = cfg
        self._save_config()
        log.info("界面主题偏好已设为：%s", cfg.theme)
        self._after_config_changed()

    # ------------------------------------------------------------------
    # 提权与退出
    # ------------------------------------------------------------------
    def restart_as_admin(self) -> None:
        """以管理员身份重新启动自身；成功后当前实例退出。"""
        if self.admin:
            if self.window is not None:
                self.window.show_notice("当前已经是管理员权限")
            return
        args: list[str] = []
        if self.window is not None and not self.window.is_visible():
            args.append("--minimized")
        try:
            default_config = paths.config_path().resolve()
            if self.store.path.resolve() != default_config:
                args += ["--config", str(self.store.path.resolve())]
        except OSError:
            pass
        log.info("正在请求以管理员身份重新启动 TimeSeek…")
        instance = self.instance
        released = False
        if instance is not None:
            # 先释放单实例锁，避免新进程启动时被判定为重复实例而直接退出
            instance.close()
            released = True
        ok, _code, error = run_elevated(args, wait=False)
        if ok:
            self.quit()
            return
        log.warning("以管理员身份启动失败：%s", error)
        if released and instance is not None:
            # 恢复单实例所有权与唤起监听
            if instance.acquire():
                instance.start_watcher(self.show_window)
            else:
                log.warning("重新获取单实例锁失败")
        if self.window is not None:
            self.window.show_error(f"无法以管理员身份启动：{error}")

    def show_window(self) -> None:
        """线程安全地请求显示主窗口。"""
        self.events.put(("cmd", "show_window", None))

    def quit(self) -> None:
        """请求退出应用（停止调度器、托盘并销毁窗口）。"""
        if self._quitting:
            return
        self._quitting = True
        log.info("正在退出 TimeSeek…")
        self._cancel_event.set()
        try:
            self.scheduler.stop()
        except Exception:  # noqa: BLE001
            log.exception("停止定时调度器失败")
        if self.window is not None:
            self.window.destroy_for_exit()

    # ------------------------------------------------------------------
    # 事件分发（主线程）
    # ------------------------------------------------------------------
    def log_paths_info(self) -> None:
        """把关键路径写入日志（启动时调用）。"""
        log.debug(
            "路径信息：数据目录=%s；配置文件=%s；日志文件=%s",
            paths.data_dir(),
            self.store.path,
            paths.log_file(),
        )

    @staticmethod
    def _open_path(path) -> None:
        """在窗口不可用时直接调用系统默认程序打开文件/目录。"""
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]  # Windows 专用
            log.info("已用系统默认程序打开：%s", path)
        except OSError as exc:
            log.warning("无法打开 %s：%s", path, exc)

    def _handle_command(self, name: str, payload) -> None:
        log.debug("处理命令：%s（参数：%r）", name, payload)
        window = self.window
        if name == "sync":
            self.start_sync("tray" if payload is None else str(payload))
        elif name == "probe":
            self.start_probe()
        elif name == "show_window":
            if window is not None:
                window.show_and_focus()
        elif name == "toggle_autostart":
            self.request_set_autostart(not self.autostart_enabled)
        elif name == "toggle_scheduled":
            self.toggle_scheduled()
        elif name == "set_interval":
            self.set_interval(int(payload))
        elif name == "open_log":
            if window is not None:
                window.open_log_file()
            else:
                self._open_path(paths.log_file())
        elif name == "open_data_dir":
            if window is not None:
                window.open_data_dir()
            else:
                self._open_path(paths.data_dir())
        elif name == "repair_w32time":
            self.request_repair_w32time()
        elif name == "quit":
            self.quit()
        else:
            log.warning("未知的托盘命令：%s", name)

    def _handle_event(self, kind: str, *payload) -> None:
        window = self.window
        tray = self.tray
        if kind == "progress":
            if window is not None:
                window.set_progress(payload[0])
        elif kind == "notice":
            if window is not None:
                window.show_notice(payload[0])
        elif kind == "sync_started":
            if window is not None:
                window.on_sync_started(payload[0])
            if tray is not None:
                tray.update()
        elif kind == "sync_finished":
            result: RunResult = payload[0]
            if window is not None:
                window.on_sync_finished(result)
            self.scheduler.reset()
            if tray is not None:
                tray.update()
            self._maybe_notify(result)
        elif kind == "probe_started":
            if window is not None:
                window.set_probe_running(True)
        elif kind == "probe_finished":
            if window is not None:
                window.on_probe_finished(payload[0])
        elif kind == "autostart_busy":
            if window is not None:
                window.set_autostart_busy(True, bool(payload[0]))
        elif kind == "autostart_finished":
            ok, message = bool(payload[0]), str(payload[1])
            if ok:
                log.info(message)
            else:
                log.warning(message)
            if window is not None:
                window.on_autostart_finished(ok, message)
            if tray is not None:
                tray.update()
            if tray is not None and not self.is_window_visible():
                title = APP_NAME if ok else f"{APP_NAME} · 开机自启设置失败"
                tray.notify(message, title)
        elif kind == "w32time_status":
            self.w32time_status = payload[0]
            if window is not None:
                window.on_w32time_status(payload[0])
        elif kind == "w32time_busy":
            if window is not None:
                window.set_w32time_busy(True)
        elif kind == "w32time_repaired":
            ok, report, status = bool(payload[0]), str(payload[1]), payload[2]
            self.w32time_status = status
            if window is not None:
                window.on_w32time_repaired(ok, report, status)
        elif kind == "cmd":
            self._handle_command(payload[0], payload[1] if len(payload) > 1 else None)
        else:
            log.debug("忽略未知事件：%r", kind)

    def _maybe_notify(self, result: RunResult) -> None:
        """发送 Windows 系统通知（托盘气泡）。

        - 校时成功（已修改系统时间）：只要开启通知就始终提醒；
        - 失败、未修改时间或模拟模式：仅在非「窗口可见时的手动同步」时提醒，
          避免界面上刚显示结果又弹一条通知。
        """
        if not self.config.notify or self.tray is None:
            return
        manual_with_visible_window = (
            result.trigger == "manual" and self.is_window_visible()
        )
        if result.applied:
            should_notify = True
        else:
            should_notify = not manual_with_visible_window
        if not should_notify:
            return
        title, message = result.notification()
        log.debug("发送系统通知：%s — %s", title, message)
        self.tray.notify(message, title)

    def _pump(self) -> None:
        """在主线程中消费事件队列，刷新界面与托盘（由 QTimer 周期性调用）。"""
        try:
            for _ in range(200):
                item = self.events.get_nowait()
                kind, *payload = item
                try:
                    self._handle_event(kind, *payload)
                except Exception:  # noqa: BLE001
                    log.exception("处理事件 %s 时出错", kind)
                if self._quitting:
                    break
        except queue.Empty:
            pass

    # ------------------------------------------------------------------
    # 运行与清理
    # ------------------------------------------------------------------
    def run(self, start_minimized: bool = False) -> int:
        """创建 Qt 主窗口与托盘并进入事件循环。"""
        qt_app = create_qt_application()
        self.qt_app = qt_app
        self._start_runtime(start_minimized)
        try:
            return int(qt_app.exec())
        finally:
            self._quitting = True
            if self._pump_timer is not None:
                self._pump_timer.stop()
            self._cleanup()

    def _start_runtime(self, start_minimized: bool = False) -> bool:
        """创建窗口、托盘、事件泵并启动同步/定时任务（需已有 QApplication）。"""
        from PySide6.QtCore import QTimer

        from .themes import apply_to_application
        from .tray import TrayIcon
        from .ui import MainWindow

        apply_to_application(self.qt_app, self.config.theme)
        self.window = MainWindow(self)
        self.tray = TrayIcon(self)
        tray_ok = self.tray.start()
        if not tray_ok and self.window is not None:
            self.window.show_notice("系统托盘不可用，关闭窗口将直接退出程序")
            log.warning("托盘不可用：%s", self.tray.error)
        if self.instance is not None:
            self.instance.start_watcher(self.show_window)
        self._refresh_autostart_state()
        self.refresh_w32time_status()
        self.window.on_config_changed()
        self._sync_scheduler_state(reset_timer=False)
        if self.config.sync_on_start:
            QTimer.singleShot(400, lambda: self.start_sync("startup"))
        self.log_paths_info()
        if start_minimized and tray_ok:
            self.window.withdraw_initial()
        else:
            self.window.show_and_focus()
        self._quitting = False
        self._pump_timer = QTimer()
        self._pump_timer.setInterval(80)
        self._pump_timer.timeout.connect(self._pump)
        self._pump_timer.start()
        return tray_ok

    def _cleanup(self) -> None:
        try:
            self.scheduler.stop()
        except Exception:  # noqa: BLE001
            pass
        if self.tray is not None:
            self.tray.stop()
        if self.instance is not None:
            self.instance.close()
        log.info("TimeSeek 已退出")


# ---------------------------------------------------------------------------
# Qt 应用初始化与命令行
# ---------------------------------------------------------------------------


def create_qt_application():
    """创建并配置 QApplication（Fusion 风格 + 全局玻璃主题样式表）。"""
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    from .icon import load_icon
    from .themes import apply_to_application

    qt_app = QApplication.instance() or QApplication(sys.argv[:1])
    qt_app.setApplicationName(APP_NAME)
    qt_app.setOrganizationName(APP_NAME)
    qt_app.setWindowIcon(load_icon())
    qt_app.setQuitOnLastWindowClosed(False)
    try:
        qt_app.setStyle("Fusion")
    except Exception:  # noqa: BLE001
        pass
    qt_app.setFont(QFont("Microsoft YaHei UI", 9))
    apply_to_application(qt_app, "auto")
    return qt_app


def _emit(text: str, *, err: bool = False) -> None:
    """向控制台输出一行文本；窗口模式（stdout/stderr 为 None）下静默忽略。"""
    stream = sys.stderr if err else sys.stdout
    if stream is None:
        return
    try:
        print(text, file=stream, flush=True)
    except UnicodeError:
        try:
            print(text.encode("ascii", "replace").decode("ascii"), file=stream, flush=True)
        except Exception:  # noqa: BLE001
            pass
    except OSError:
        pass


def cli_sync(config_path: str | None = None, dry_run: bool = False) -> int:
    """``--sync``：无界面同步一次，退出码 0 成功 / 1 失败。"""
    # 控制台输出由 _emit 负责（避免与日志重复），日志文件仍完整记录
    setup_logging(console=False)
    store = ConfigStore(config_path)
    cfg = store.load()
    dry_run = bool(dry_run or cfg.dry_run)
    mode_text = "，模拟模式（不修改系统时间）" if dry_run else ""
    _emit(
        f"{APP_NAME} {__version__}：开始同步（{len(cfg.enabled_sources())} 个启用来源，"
        f"最多 {cfg.rounds} 轮，单次超时 {cfg.timeout:g} 秒{mode_text}）"
    )

    def progress(message: str) -> None:
        log.info(message)
        _emit(f"  {message}")

    outcome = sync_time(cfg, on_progress=progress, http_fallback=cfg.http_fallback)
    for item in outcome.results:
        if item.ok:
            _emit(
                f"  [OK]   {item.display():<28} 偏差 {format_offset(item.offset):>11}  "
                f"延迟 {format_ms(item.delay):>8}  Stratum {item.stratum}  尝试 {item.attempts} 次"
            )
        elif item.error == COLLECT_WINDOW_ERROR:
            _emit(f"  [SKIP] {item.display():<28} 未等待（已有更快来源响应）")
        else:
            _emit(
                f"  [FAIL] {item.display():<28} {item.error}（尝试 {item.attempts} 次）"
            )

    if not outcome.success or outcome.best is None:
        error = outcome.error or "同步失败"
        log.error("命令行同步失败：%s", error)
        _emit(f"同步失败：{error}", err=True)
        return 1

    best = outcome.best
    summary = (
        f"偏差 {format_offset(best.offset)}，来源 {best.display()}，"
        f"延迟 {format_ms(best.delay)}，耗时 {format_duration(outcome.elapsed)}"
    )
    if dry_run:
        log.info("命令行同步（模拟模式）：%s", summary)
        _emit(f"检测成功（模拟模式，未修改系统时间）：{summary}")
        return 0

    if not is_admin():
        error = "需要管理员权限才能修改系统时间（请以管理员身份运行，或加 --dry-run 仅检测）"
        log.error("命令行同步失败：%s", error)
        _emit(f"检测成功但无法校准系统时间：{error}", err=True)
        return 1

    try:
        target = time.time() + best.offset
        set_system_time(target)
    except TimeSetError as exc:
        error = describe_exception(exc)
        log.error("命令行同步失败：%s", error)
        _emit(f"修改系统时间失败：{error}", err=True)
        return 1
    log.info("命令行同步成功：已校准系统时间，%s", summary)
    _emit(f"同步成功：已校准系统时间（{summary}）")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=APP_NAME,
        description=f"{APP_TITLE} —— {APP_DESCRIPTION}",
    )
    parser.add_argument("--version", action="store_true", help="显示版本号并退出")
    parser.add_argument("--minimized", action="store_true", help="启动后直接隐藏到系统托盘")
    parser.add_argument(
        "--sync", action="store_true", help="无界面同步一次后退出（退出码 0 成功，1 失败）"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="配合 --sync 使用：仅检测并输出结果，不修改系统时间",
    )
    parser.add_argument("--config", metavar="PATH", help="使用指定的配置文件路径")
    parser.add_argument(
        "--autostart",
        choices=("on", "off"),
        help="创建/删除开机自启项（供提权辅助进程调用）",
    )
    parser.add_argument(
        "--repair-w32time",
        action="store_true",
        help="一键修复 Windows Time 服务（供提权辅助进程调用）",
    )
    parser.add_argument("--log-console", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.version:
        _emit(f"{APP_NAME} {__version__}")
        return 0

    if args.autostart:
        setup_logging()
        return autostart.cli(args.autostart == "on")

    if args.repair_w32time:
        setup_logging()
        ok, report = w32time.repair()
        for line in report:
            (log.info if ok else log.error)("w32time 修复：%s", line)
        return 0 if ok else 1

    if args.sync:
        return cli_sync(args.config, dry_run=args.dry_run)

    if args.dry_run:
        parser.error("--dry-run 只能与 --sync 一起使用")

    setup_logging(console=args.log_console)
    instance = SingleInstance()
    if not instance.acquire():
        if instance.signal_existing():
            log.info("TimeSeek 已在运行，已通知其显示主窗口")
        else:
            log.info("TimeSeek 已在运行（未能通知其显示主窗口）")
        return 0

    def thread_excepthook(hook_args) -> None:
        if issubclass(hook_args.exc_type, SystemExit):
            return
        log.error(
            "线程 %s 未捕获异常",
            getattr(hook_args.thread, "name", "?"),
            exc_info=(hook_args.exc_type, hook_args.exc_value, hook_args.exc_traceback),
        )

    threading.excepthook = thread_excepthook
    try:
        app = Application(config_path=args.config, instance=instance, logs_ready=True)
        return app.run(start_minimized=args.minimized)
    except Exception as exc:  # noqa: BLE001 - 启动失败时给出可见提示
        log.exception("TimeSeek 启动失败")
        try:
            ctypes.windll.user32.MessageBoxW(
                None, f"TimeSeek 启动失败：\n{describe_exception(exc)}", APP_NAME, 0x10
            )
        except Exception:  # noqa: BLE001
            pass
        return 1
    finally:
        instance.close()
