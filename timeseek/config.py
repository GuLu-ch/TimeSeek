"""应用配置：数据模型、校验与 JSON 原子读写。"""

from __future__ import annotations

import ipaddress
import json
import logging
import math
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger(__name__)

CONFIG_VERSION = 2
# 旧版本（version < 2）的默认值，读取旧配置时若某项仍等于旧默认值则升级为新默认值
_LEGACY_DEFAULTS_V1 = {"rounds": 2, "timeout": 2.0, "interval_minutes": 30}

# 校验边界
ROUNDS_MIN, ROUNDS_MAX = 1, 10
TIMEOUT_MIN, TIMEOUT_MAX = 0.2, 30.0
INTERVAL_MIN, INTERVAL_MAX = 1, 1440
DEFAULT_PORT = 123

# 同步与自动同步的默认值
DEFAULT_ROUNDS = 3
DEFAULT_TIMEOUT = 3.0
DEFAULT_INTERVAL_MINUTES = 120
MAX_DAILY_TIMES = 16
SCHEDULE_MODES = ("interval", "daily")  # 两种模式互斥，同一时间只有一种生效

# 默认时间源：阿里云、腾讯云、国家授时中心；用户可在界面/配置中自行添加更多来源
DEFAULT_SOURCES: tuple[tuple[str, int], ...] = (
    ("ntp.aliyun.com", DEFAULT_PORT),  # 阿里云
    ("ntp.tencent.com", DEFAULT_PORT),  # 腾讯云
    ("ntp.ntsc.ac.cn", DEFAULT_PORT),  # 国家授时中心
)


def normalize_host(host: Any) -> str | None:
    """校验并规范化主机名或 IP 地址，非法时返回 ``None``。"""
    if not isinstance(host, str):
        return None
    text = host.strip()
    if not text or len(text) > 253 or any(ch.isspace() for ch in text):
        return None
    # 允许形如 http:// 的误输入被明确拒绝（本工具只支持 NTP）
    if "://" in text or "/" in text:
        return None
    try:
        ipaddress.ip_address(text)
        return text
    except ValueError:
        pass
    labels = text.split(".")
    for label in labels:
        if not label or len(label) > 63:
            return None
        if label.startswith("-") or label.endswith("-"):
            return None
        if not all(ch.isascii() and (ch.isalnum() or ch == "-") for ch in label):
            return None
    return text


def normalize_daily_time(value: Any) -> str | None:
    """校验 ``HH:MM`` 格式的时刻（允许 ``H:MM``），非法返回 None。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        return datetime.strptime(text, "%H:%M").strftime("%H:%M")
    except ValueError:
        return None


def normalize_daily_times(values: Any, *, limit: int = MAX_DAILY_TIMES) -> list[str]:
    """规范化每天定时时刻列表：去重、排序、限制数量。"""
    if isinstance(values, str) or not isinstance(values, (list, tuple)):
        return []
    result: list[str] = []
    for item in values:
        parsed = normalize_daily_time(item)
        if parsed and parsed not in result:
            result.append(parsed)
    return sorted(result)[:limit]


def normalize_schedule_mode(value: Any) -> str:
    return value if value in SCHEDULE_MODES else "interval"


def _migrate_config(data: dict[str, Any]) -> dict[str, Any]:
    """把旧版本配置迁移到当前版本（只升级仍为旧默认值的项，保留用户自定义值）。"""
    raw_version = data.get("version", 1)
    version = raw_version if isinstance(raw_version, int) and not isinstance(raw_version, bool) else 1
    if version >= CONFIG_VERSION:
        return data
    migrated = dict(data)
    for key, old_default in _LEGACY_DEFAULTS_V1.items():
        value = migrated.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value == old_default:
            migrated[key] = getattr(Config, key)
    migrated["version"] = CONFIG_VERSION
    log.info("配置已从版本 %s 迁移到 %s（仅旧默认值被升级）", version, CONFIG_VERSION)
    return migrated


@dataclass
class SourceConfig:
    """一个 NTP 时间源。"""

    host: str
    port: int = DEFAULT_PORT
    enabled: bool = True

    def display(self) -> str:
        return self.host if self.port == DEFAULT_PORT else f"{self.host}:{self.port}"

    def to_dict(self) -> dict[str, Any]:
        return {"host": self.host, "port": self.port, "enabled": self.enabled}

    @classmethod
    def from_dict(cls, data: Any) -> "SourceConfig | None":
        if not isinstance(data, dict):
            return None
        host = normalize_host(data.get("host"))
        if not host:
            return None
        port = _clamp_int(data.get("port", DEFAULT_PORT), DEFAULT_PORT, 1, 65535)
        enabled = _to_bool(data.get("enabled", True), True)
        return cls(host=host, port=port, enabled=enabled)


@dataclass
class Config:
    """应用配置。"""

    version: int = CONFIG_VERSION
    sources: list[SourceConfig] = field(default_factory=lambda: default_sources())
    rounds: int = DEFAULT_ROUNDS
    timeout: float = DEFAULT_TIMEOUT
    interval_minutes: int = DEFAULT_INTERVAL_MINUTES
    scheduled_enabled: bool = True
    schedule_mode: str = "interval"  # interval（按间隔） / daily（每天定时，互斥）
    daily_times: list[str] = field(default_factory=list)  # ["HH:MM", ...]
    sync_on_start: bool = True
    minimize_to_tray: bool = True
    notify: bool = True
    dry_run: bool = False
    theme: str = "auto"  # auto（跟随系统） / dark / light
    http_fallback: bool = True  # 所有 NTP 来源失败时，使用 HTTPS Date 头做低精度兜底

    # ---- 校验后的字段读写 ----
    def normalize(self) -> "Config":
        """就地纠正字段到合法范围，并清理重复/非法来源。"""
        self.rounds = _clamp_int(self.rounds, DEFAULT_ROUNDS, ROUNDS_MIN, ROUNDS_MAX)
        self.timeout = _clamp_float(self.timeout, DEFAULT_TIMEOUT, TIMEOUT_MIN, TIMEOUT_MAX)
        self.interval_minutes = _clamp_int(
            self.interval_minutes, DEFAULT_INTERVAL_MINUTES, INTERVAL_MIN, INTERVAL_MAX
        )
        self.scheduled_enabled = _to_bool(self.scheduled_enabled, True)
        self.schedule_mode = normalize_schedule_mode(self.schedule_mode)
        self.daily_times = normalize_daily_times(self.daily_times)
        if self.schedule_mode == "daily" and not self.daily_times:
            # 没有任何时刻的「每天定时」无意义，退回按间隔模式
            self.schedule_mode = "interval"
        self.sync_on_start = _to_bool(self.sync_on_start, True)
        self.minimize_to_tray = _to_bool(self.minimize_to_tray, True)
        self.notify = _to_bool(self.notify, True)
        self.dry_run = _to_bool(self.dry_run, False)
        self.http_fallback = _to_bool(self.http_fallback, True)
        self.theme = normalize_theme(self.theme)
        self.sources = dedupe_sources(self.sources)
        return self

    def enabled_sources(self) -> list[SourceConfig]:
        return [s for s in self.sources if s.enabled]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "sources": [s.to_dict() for s in self.sources],
            "rounds": self.rounds,
            "timeout": self.timeout,
            "interval_minutes": self.interval_minutes,
            "schedule_mode": self.schedule_mode,
            "daily_times": list(self.daily_times),
            "scheduled_enabled": self.scheduled_enabled,
            "sync_on_start": self.sync_on_start,
            "minimize_to_tray": self.minimize_to_tray,
            "notify": self.notify,
            "dry_run": self.dry_run,
            "http_fallback": self.http_fallback,
            "theme": self.theme,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Config":
        """从字典宽松地构造配置：缺失或非法字段回退到默认值。"""
        default = cls()
        if not isinstance(data, dict):
            return default
        data = _migrate_config(data)
        sources_raw = data.get("sources")
        sources = default_sources()
        if isinstance(sources_raw, list):
            parsed: list[SourceConfig] = []
            for item in sources_raw:
                source = SourceConfig.from_dict(item)
                if source is not None:
                    parsed.append(source)
                else:
                    log.warning("忽略非法时间源配置项: %r", item)
            # 显式为空列表时尊重用户选择；仅当字段缺失/类型错误时使用默认来源
            if parsed or not sources_raw:
                sources = parsed
        cfg = cls(
            version=_clamp_int(data.get("version", CONFIG_VERSION), CONFIG_VERSION, 1, 999),
            sources=sources,
            rounds=data.get("rounds", default.rounds),
            timeout=data.get("timeout", default.timeout),
            interval_minutes=data.get("interval_minutes", default.interval_minutes),
            scheduled_enabled=data.get("scheduled_enabled", default.scheduled_enabled),
            schedule_mode=data.get("schedule_mode", default.schedule_mode),
            daily_times=data.get("daily_times", default.daily_times),
            sync_on_start=data.get("sync_on_start", default.sync_on_start),
            minimize_to_tray=data.get("minimize_to_tray", default.minimize_to_tray),
            notify=data.get("notify", default.notify),
            dry_run=data.get("dry_run", default.dry_run),
            http_fallback=data.get("http_fallback", default.http_fallback),
            theme=data.get("theme", default.theme),
        )
        return cfg.normalize()

    def copy(self) -> "Config":
        """返回深拷贝（通过字典往返，避免共享可变列表）。"""
        return Config.from_dict(self.to_dict())


THEME_CHOICES = ("auto", "dark", "light")


def normalize_theme(value: Any) -> str:
    """规范化主题偏好为 auto / dark / light，非法值回退 auto。"""
    if isinstance(value, str):
        text = value.strip().lower()
        if text in THEME_CHOICES:
            return text
    return "auto"


def default_sources() -> list[SourceConfig]:
    return [SourceConfig(host=h, port=p, enabled=True) for h, p in DEFAULT_SOURCES]


def dedupe_sources(sources: list[SourceConfig]) -> list[SourceConfig]:
    """去除无效与重复来源（按 host 不区分大小写 + port），保持原有顺序。"""
    result: list[SourceConfig] = []
    seen: set[tuple[str, int]] = set()
    for source in sources:
        host = normalize_host(getattr(source, "host", None))
        if not host:
            continue
        port = _clamp_int(getattr(source, "port", DEFAULT_PORT), DEFAULT_PORT, 1, 65535)
        key = (host.lower(), port)
        if key in seen:
            continue
        seen.add(key)
        result.append(
            SourceConfig(host=host, port=port, enabled=_to_bool(getattr(source, "enabled", True), True))
        )
    return result


# ---------------------------------------------------------------------------
# 类型转换辅助
# ---------------------------------------------------------------------------


def _to_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off"):
            return False
    return default


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if isinstance(value, float) and not value.is_integer():
        return default
    return max(low, min(high, number))


def _clamp_float(value: Any, default: float, low: float, high: float) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return max(low, min(high, number))


# ---------------------------------------------------------------------------
# 持久化
# ---------------------------------------------------------------------------


class ConfigStore:
    """配置文件的加载与保存（原子替换写入）。"""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else paths.config_path()

    def load(self) -> Config:
        """读取配置；文件不存在时写入默认配置，文件损坏时回退默认值。"""
        if not self.path.exists():
            config = Config()
            try:
                self.save(config)
            except OSError as exc:
                log.warning("无法写入默认配置文件 %s: %s", self.path, exc)
            return config
        try:
            raw = self.path.read_text(encoding="utf-8-sig")
            data = json.loads(raw)
            config = Config.from_dict(data)
            # 旧版本配置完成迁移后立即回写，避免每次启动重复迁移
            if isinstance(data, dict) and data.get("version", 1) != config.version:
                try:
                    self.save(config)
                except OSError as exc:
                    log.warning("回写迁移后的配置失败 %s: %s", self.path, exc)
            return config
        except (OSError, ValueError, TypeError) as exc:
            log.error("配置文件 %s 无法读取或格式错误，已使用默认配置: %s", self.path, exc)
            return Config()

    def save(self, config: Config) -> None:
        """校验后原子写入配置文件。"""
        config.normalize()
        paths.ensure_parent(self.path)
        text = json.dumps(config.to_dict(), ensure_ascii=False, indent=2) + "\n"
        tmp_path = self.path.with_name(self.path.name + ".tmp")
        try:
            tmp_path.write_text(text, encoding="utf-8")
            os.replace(tmp_path, self.path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
