"""DWM 毛玻璃辅助函数测试（只测试安全的边界情况，不创建真实窗口）。"""

from __future__ import annotations

from timeseek import win_effects


class TestConstants:
    def test_dwm_attribute_ids(self):
        assert win_effects.DWMWA_SYSTEMBACKDROP_TYPE == 38
        assert win_effects.DWMWA_WINDOW_CORNER_PREFERENCE == 33
        assert win_effects.DWMWA_USE_IMMERSIVE_DARK_MODE == 20
        assert win_effects.DWMSBT_MAINWINDOW == 2
        assert win_effects.DWMSBT_TRANSIENTWINDOW == 3
        assert win_effects.DWMWCP_ROUND == 2


class TestApplyBackdrop:
    def test_zero_handle_is_rejected(self):
        assert win_effects.apply_backdrop(0) is False

    def test_none_handle_is_rejected(self):
        assert win_effects.apply_backdrop(None) is False  # type: ignore[arg-type]

    def test_invalid_handle_is_rejected(self):
        assert win_effects.apply_backdrop("not-a-handle") is False  # type: ignore[arg-type]
        assert win_effects.apply_backdrop(object()) is False  # type: ignore[arg-type]

    def test_non_existent_window_returns_false(self):
        # 无效 HWND：DwmSetWindowAttribute 失败，应安全返回 False 而不是抛出异常
        assert win_effects.apply_backdrop(0x7FFFFFF0) is False
