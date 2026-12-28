"""配置、路径与日志基础设施测试。"""

from __future__ import annotations

import json
import logging
import sys

import pytest

from timeseek import paths
from timeseek.config import (
    DEFAULT_SOURCES,
    Config,
    ConfigStore,
    SourceConfig,
    dedupe_sources,
    normalize_host,
)
from timeseek.logging_setup import (
    FILE_LOG_BACKUPS,
    FILE_LOG_MAX_BYTES,
    ROOT_LOGGER_NAME,
    setup_logging,
)


class TestDefaults:
    def test_default_config(self):
        cfg = Config()
        assert len(cfg.sources) == len(DEFAULT_SOURCES)
        assert all(s.enabled for s in cfg.sources)
        assert cfg.rounds == 2
        assert cfg.timeout == 2.0
        assert cfg.interval_minutes == 30
        assert cfg.scheduled_enabled is True
        assert cfg.sync_on_start is True
        assert cfg.minimize_to_tray is True
        assert cfg.notify is True
        assert cfg.dry_run is False
        assert cfg.theme == "auto"

    def test_default_sources_are_valid_and_unique(self):
        hosts = [s.host for s in Config().sources]
        assert len(hosts) == len(set(hosts))
        assert all(normalize_host(h) == h for h in hosts)
        assert all(s.port == 123 for s in Config().sources)

    def test_enabled_sources_filter(self):
        cfg = Config(
            sources=[
                SourceConfig("a.example.com", enabled=True),
                SourceConfig("b.example.com", enabled=False),
            ]
        )
        assert [s.host for s in cfg.enabled_sources()] == ["a.example.com"]


class TestNormalizeHost:
    @pytest.mark.parametrize(
        "value",
        [
            "ntp.aliyun.com",
            "pool.ntp.org",
            "time.windows.com",
            "ntp1.tencent.com",
            "192.168.1.1",
            "2001:4860:4860::8888",
            "localhost",
            "  ntp.aliyun.com  ",
        ],
    )
    def test_valid_hosts(self, value):
        assert normalize_host(value) == value.strip()

    @pytest.mark.parametrize(
        "value",
        [
            None,
            123,
            "",
            "   ",
            "http://ntp.aliyun.com",
            "ntp.aliyun.com/path",
            "bad host.com",
            "-leading.example.com",
            "trailing-.example.com",
            "a" * 260,
        ],
    )
    def test_invalid_hosts(self, value):
        assert normalize_host(value) is None


class TestFromDict:
    def test_missing_fields_use_defaults(self):
        cfg = Config.from_dict({})
        assert len(cfg.sources) == len(DEFAULT_SOURCES)
        assert cfg.rounds == 2
        assert cfg.timeout == 2.0

    def test_non_dict_returns_default(self):
        assert Config.from_dict("oops").rounds == 2
        assert Config.from_dict(None).timeout == 2.0

    def test_values_are_clamped(self):
        cfg = Config.from_dict(
            {
                "rounds": 999,
                "timeout": 0.0001,
                "interval_minutes": 0,
            }
        )
        assert cfg.rounds == 10
        assert cfg.timeout == 0.2
        assert cfg.interval_minutes == 1

        cfg = Config.from_dict({"rounds": -5, "timeout": 100, "interval_minutes": 99999})
        assert cfg.rounds == 1
        assert cfg.timeout == 30.0
        assert cfg.interval_minutes == 1440

    def test_garbage_values_fall_back_to_defaults(self):
        cfg = Config.from_dict(
            {
                "rounds": "abc",
                "timeout": "fast",
                "interval_minutes": None,
                "scheduled_enabled": "maybe",
                "sync_on_start": [],
                "minimize_to_tray": {},
                "notify": "no",
                "dry_run": "yes",
                "theme": "neon",
            }
        )
        assert cfg.rounds == 2
        assert cfg.timeout == 2.0
        assert cfg.interval_minutes == 30
        assert cfg.scheduled_enabled is True
        assert cfg.sync_on_start is True
        assert cfg.minimize_to_tray is True
        assert cfg.notify is False
        assert cfg.dry_run is True
        assert cfg.theme == "auto"

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("dark", "dark"),
            ("light", "light"),
            ("auto", "auto"),
            (" LIGHT ", "light"),
            ("Light", "light"),
            ("neon", "auto"),
            ("", "auto"),
            (None, "auto"),
            (123, "auto"),
        ],
    )
    def test_theme_is_normalized(self, raw, expected):
        cfg = Config.from_dict({"theme": raw})
        assert cfg.theme == expected

    def test_nan_and_inf_timeout_fall_back(self):
        assert Config.from_dict({"timeout": float("nan")}).timeout == 2.0
        assert Config.from_dict({"timeout": float("inf")}).timeout == 2.0

    def test_bool_is_not_accepted_as_int(self):
        cfg = Config.from_dict({"rounds": True, "interval_minutes": False})
        assert cfg.rounds == 2
        assert cfg.interval_minutes == 30

    def test_explicit_empty_sources_are_respected(self):
        cfg = Config.from_dict({"sources": []})
        assert cfg.sources == []

    def test_invalid_sources_are_skipped(self):
        cfg = Config.from_dict(
            {
                "sources": [
                    {"host": "ntp.aliyun.com", "port": 123, "enabled": True},
                    {"host": "", "port": 123},
                    {"host": "bad host", "port": 123},
                    "not-a-dict",
                    {"host": "ntp.aliyun.com", "port": 123},  # 重复
                    {"host": "NTP.ALIYUN.COM", "port": 123},  # 大小写重复
                    {"host": "custom.local", "port": 12345, "enabled": False},
                ]
            }
        )
        assert [(s.host, s.port, s.enabled) for s in cfg.sources] == [
            ("ntp.aliyun.com", 123, True),
            ("custom.local", 12345, False),
        ]

    def test_all_invalid_sources_fall_back_to_defaults(self):
        cfg = Config.from_dict({"sources": [{"host": ""}]})
        assert len(cfg.sources) == len(DEFAULT_SOURCES)

    def test_port_clamped(self):
        cfg = Config.from_dict({"sources": [{"host": "a.example.com", "port": 70000}]})
        assert cfg.sources[0].port == 65535
        cfg = Config.from_dict({"sources": [{"host": "a.example.com", "port": -1}]})
        assert cfg.sources[0].port == 1

    def test_roundtrip_via_dict(self):
        cfg = Config.from_dict(
            {
                "sources": [{"host": "a.example.com", "port": 123, "enabled": False}],
                "rounds": 4,
                "timeout": 1.5,
                "interval_minutes": 15,
                "scheduled_enabled": False,
                "sync_on_start": False,
                "minimize_to_tray": False,
                "notify": False,
            }
        )
        again = Config.from_dict(cfg.to_dict())
        assert again.to_dict() == cfg.to_dict()

    def test_copy_is_independent(self):
        cfg = Config()
        clone = cfg.copy()
        clone.sources[0].enabled = False
        clone.rounds = 9
        assert cfg.sources[0].enabled is True
        assert cfg.rounds == 2


class TestDedupeSources:
    def test_dedupe_preserves_order_and_filters_invalid(self):
        sources = [
            SourceConfig("b.example.com"),
            SourceConfig("a.example.com", port=1234),
            SourceConfig("B.EXAMPLE.COM"),
            SourceConfig("a.example.com", port=1234),
            SourceConfig("   "),
        ]
        result = dedupe_sources(sources)
        assert [s.display() for s in result] == ["b.example.com", "a.example.com:1234"]

    def test_display(self):
        assert SourceConfig("ntp.aliyun.com").display() == "ntp.aliyun.com"
        assert SourceConfig("ntp.aliyun.com", 123).display() == "ntp.aliyun.com"
        assert SourceConfig("ntp.aliyun.com", 1234).display() == "ntp.aliyun.com:1234"


class TestConfigStore:
    def test_missing_file_creates_default(self, tmp_path):
        path = tmp_path / "nested" / "config.json"
        store = ConfigStore(path)
        cfg = store.load()
        assert cfg.rounds == 2
        assert path.exists()
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["rounds"] == 2
        assert len(data["sources"]) == len(DEFAULT_SOURCES)

    def test_save_load_roundtrip(self, tmp_path):
        path = tmp_path / "config.json"
        store = ConfigStore(path)
        cfg = Config()
        cfg.sources = [SourceConfig("custom.example.com", 1234, False)]
        cfg.rounds = 3
        cfg.timeout = 1.25
        cfg.interval_minutes = 60
        cfg.notify = False
        store.save(cfg)
        loaded = store.load()
        assert loaded.to_dict() == cfg.to_dict()
        assert not (tmp_path / "config.json.tmp").exists()

    def test_save_normalizes_before_writing(self, tmp_path):
        path = tmp_path / "config.json"
        store = ConfigStore(path)
        cfg = Config(rounds=999, timeout=-1, interval_minutes=0)
        store.save(cfg)
        loaded = store.load()
        assert loaded.rounds == 10
        assert loaded.timeout == 0.2
        assert loaded.interval_minutes == 1

    def test_corrupt_json_falls_back_to_defaults(self, tmp_path, caplog):
        path = tmp_path / "config.json"
        path.write_text("{not valid json", encoding="utf-8")
        store = ConfigStore(path)
        cfg = store.load()
        assert cfg.rounds == 2
        # 损坏的文件不应被静默覆盖
        assert path.read_text(encoding="utf-8") == "{not valid json"

    def test_file_with_bom_is_readable(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"rounds": 5}), encoding="utf-8-sig")
        cfg = ConfigStore(path).load()
        assert cfg.rounds == 5

    def test_unicode_hostname_roundtrip(self, tmp_path):
        path = tmp_path / "config.json"
        store = ConfigStore(path)
        cfg = Config()
        cfg.sources = [SourceConfig("例子.测试")]  # 非法主机名，保存时被清理
        store.save(cfg)
        assert store.load().sources == []


class TestPaths:
    def test_data_dir_uses_appdata(self, monkeypatch, tmp_path):
        monkeypatch.setenv("APPDATA", str(tmp_path))
        assert paths.data_dir() == tmp_path / "TimeSeek"
        assert paths.config_path() == tmp_path / "TimeSeek" / "config.json"
        assert paths.log_file() == tmp_path / "TimeSeek" / "logs" / "timeseek.log"

    def test_resource_path_in_source_tree(self):
        path = paths.resource_path("assets", "icon.ico")
        assert path.parts[-2:] == ("assets", "icon.ico")
        assert path.is_absolute()

    def test_resource_path_uses_meipass(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        assert paths.resource_path("assets", "icon.png") == tmp_path / "assets" / "icon.png"


class TestLogging:
    def teardown_method(self):
        logger = logging.getLogger(ROOT_LOGGER_NAME)
        for handler in list(logger.handlers):
            # 仅清理本模块添加的处理器，保留 pytest 日志插件挂载的捕获处理器
            if getattr(handler, "_timeseek_managed", False):
                logger.removeHandler(handler)
                try:
                    handler.close()
                except Exception:  # noqa: BLE001
                    pass

    def test_setup_logging_writes_file(self, tmp_path):
        log_path = tmp_path / "logs" / "timeseek.log"
        logger = setup_logging(log_path)
        logger.info("hello timeseek")
        for handler in logger.handlers:
            handler.flush()
        text = log_path.read_text(encoding="utf-8")
        assert "hello timeseek" in text

    def test_setup_logging_is_idempotent(self, tmp_path):
        log_path = tmp_path / "timeseek.log"
        setup_logging(log_path)
        logger = setup_logging(log_path)
        managed = [h for h in logger.handlers if getattr(h, "_timeseek_managed", False)]
        assert len(managed) == 1

    def test_debug_details_are_written_with_milliseconds(self, tmp_path):
        log_path = tmp_path / "timeseek.log"
        logger = setup_logging(log_path)
        logger.debug("SNTP 细节 offset=%+.6f", 0.123456)
        for handler in logger.handlers:
            handler.flush()
        text = log_path.read_text(encoding="utf-8")
        assert "SNTP 细节 offset=+0.123456" in text
        assert "[DEBUG" in text
        import re

        assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} \[DEBUG", text)

    def test_rotation_limits(self, tmp_path):
        logger = setup_logging(tmp_path / "timeseek.log")
        file_handlers = [h for h in logger.handlers if hasattr(h, "maxBytes")]
        assert len(file_handlers) == 1
        assert file_handlers[0].maxBytes == FILE_LOG_MAX_BYTES == 1024 * 1024
        assert file_handlers[0].backupCount == FILE_LOG_BACKUPS == 3

    def test_console_handler_is_optional(self, tmp_path):
        def managed_handlers():
            # 忽略 pytest 日志插件自己的捕获处理器（LogCaptureHandler，非本模块添加）
            return [
                h
                for h in setup_logging(tmp_path / "timeseek.log", console=False).handlers
                if getattr(h, "_timeseek_managed", False)
            ]

        handlers = managed_handlers()
        assert len(handlers) == 1
        assert isinstance(handlers[0], logging.FileHandler)
        assert isinstance(handlers[0], logging.StreamHandler)  # FileHandler 是 StreamHandler 的子类
        assert not [h for h in handlers if type(h) is logging.StreamHandler]

        console_logger = setup_logging(tmp_path / "timeseek.log", console=True)
        streams = [
            h
            for h in console_logger.handlers
            if getattr(h, "_timeseek_managed", False)
            and isinstance(h, logging.StreamHandler)
            and not hasattr(h, "maxBytes")
        ]
        assert len(streams) == 1
        assert streams[0].level == logging.INFO
