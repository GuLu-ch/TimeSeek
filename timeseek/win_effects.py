"""Windows 窗口毛玻璃（DWM 系统背景）与圆角效果，旧版系统自动降级为绘制背景。"""

from __future__ import annotations

import ctypes
import logging
import os

log = logging.getLogger(__name__)

IS_WINDOWS = os.name == "nt"

# DwmSetWindowAttribute 属性编号
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38

# DWM_WINDOW_CORNER_PREFERENCE
DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2
DWMWCP_ROUNDSMALL = 3

# DWM_SYSTEMBACKDROP_TYPE（Windows 11 22H2+）
DWMSBT_AUTO = 0
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2  # Mica
DWMSBT_TRANSIENTWINDOW = 3  # Acrylic（桌面亚克力，模糊窗口后的内容）
DWMSBT_TABBEDWINDOW = 4  # Mica Alt

if IS_WINDOWS:
    from ctypes import wintypes

    _dwmapi = ctypes.WinDLL("dwmapi")
    _dwmapi.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long


def _set_dwm_attr(hwnd: int, attribute: int, value: int) -> bool:
    data = ctypes.c_int(value)
    try:
        result = _dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd), wintypes.DWORD(attribute), ctypes.byref(data), ctypes.sizeof(data)
        )
    except Exception:  # noqa: BLE001 - 旧系统或无效句柄
        return False
    return result == 0


def apply_backdrop(
    hwnd: int,
    *,
    backdrop: int = DWMSBT_TRANSIENTWINDOW,
    rounded: bool = True,
    dark: bool = True,
) -> bool:
    """为无边框半透明窗口启用 Windows 11 毛玻璃背景与圆角。

    - Windows 11 22H2+：``DwmSetWindowAttribute(38, 3)`` 启用亚克力模糊，
      同时由 DWM 提供圆角与阴影，返回 ``True``；
    - 更早的 Windows：调用失败，返回 ``False``，由窗口自身的绘制背景兜底。

    应在窗口 ``show()`` 之后（已获得有效 HWND）调用。
    """
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        hwnd = int(hwnd)
    except (TypeError, ValueError):
        return False

    if dark:
        # Win10 2004+ / Win11 使用属性 20，更早的 1809-1909 使用 19
        if not _set_dwm_attr(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1):
            _set_dwm_attr(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1, 1)
    if rounded:
        _set_dwm_attr(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
    ok = _set_dwm_attr(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, backdrop)
    log.debug(
        "DWM 背景设置 hwnd=%s backdrop=%s -> %s", hwnd, backdrop, "成功" if ok else "不受支持"
    )
    return ok
