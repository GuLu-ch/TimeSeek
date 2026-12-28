"""Windows 系统时间设置、权限检测、UAC 提权与展示格式化辅助。"""

from __future__ import annotations

import ctypes
import math
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

IS_WINDOWS = os.name == "nt"

ERROR_NOT_ALL_ASSIGNED = 1300
ERROR_CANCELLED = 1223
SEE_MASK_NOCLOSEPROCESS = 0x00000040
SEE_MASK_FLAG_NO_UI = 0x00000400
SW_SHOWNORMAL = 1
TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_QUERY = 0x0008
SE_PRIVILEGE_ENABLED = 0x00000002
SE_SYSTEMTIME_NAME = "SeSystemtimePrivilege"
WAIT_OBJECT_0 = 0
INFINITE = 0xFFFFFFFF

# 以毫秒精度取整时允许的时间范围（约 1601-01-01 至 9999-12-31）
_MIN_UNIX_TS = -11_644_473_600.0
_MAX_UNIX_TS = 253_402_300_799.0


class TimeSetError(Exception):
    """修改系统时间失败。异常消息面向最终用户。"""


if IS_WINDOWS:
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    class SYSTEMTIME(ctypes.Structure):
        _fields_ = [
            ("wYear", wintypes.WORD),
            ("wMonth", wintypes.WORD),
            ("wDayOfWeek", wintypes.WORD),
            ("wDay", wintypes.WORD),
            ("wHour", wintypes.WORD),
            ("wMinute", wintypes.WORD),
            ("wSecond", wintypes.WORD),
            ("wMilliseconds", wintypes.WORD),
        ]

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class LUID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [
            ("PrivilegeCount", wintypes.DWORD),
            ("Privileges", LUID_AND_ATTRIBUTES * 1),
        ]

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIcon", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.SetSystemTime.argtypes = [ctypes.POINTER(SYSTEMTIME)]
    _kernel32.SetSystemTime.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL

    _advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _advapi32.OpenProcessToken.restype = wintypes.BOOL
    _advapi32.LookupPrivilegeValueW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.POINTER(LUID),
    ]
    _advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
    _advapi32.AdjustTokenPrivileges.argtypes = [
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.POINTER(TOKEN_PRIVILEGES),
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    _advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL

    _shell32.IsUserAnAdmin.restype = wintypes.BOOL
    _shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    _shell32.ShellExecuteExW.restype = wintypes.BOOL
    _shell32.ShellExecuteW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    _shell32.ShellExecuteW.restype = ctypes.c_ssize_t


# ---------------------------------------------------------------------------
# 权限与系统时间
# ---------------------------------------------------------------------------


def is_admin() -> bool:
    """当前进程是否拥有管理员权限。"""
    if not IS_WINDOWS:
        return False
    try:
        return bool(_shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 - 权限检测失败按非管理员处理
        return False


def _win_error_message(code: int) -> str:
    try:
        return ctypes.FormatError(code).strip() or f"错误码 {code}"
    except Exception:  # noqa: BLE001
        return f"错误码 {code}"


def enable_privilege(name: str = SE_SYSTEMTIME_NAME) -> bool:
    """为当前进程启用指定特权，成功返回 True。

    非管理员进程即使调用成功也可能未实际获得特权（ERROR_NOT_ALL_ASSIGNED），
    此时返回 False。
    """
    if not IS_WINDOWS:
        return False
    token = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(
        _kernel32.GetCurrentProcess(),
        TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
        ctypes.byref(token),
    ):
        code = ctypes.get_last_error()
        raise TimeSetError(f"无法打开进程访问令牌：{_win_error_message(code)}")
    try:
        luid = LUID()
        if not _advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            code = ctypes.get_last_error()
            raise TimeSetError(f"无法查询特权 {name}：{_win_error_message(code)}")
        privileges = TOKEN_PRIVILEGES()
        privileges.PrivilegeCount = 1
        privileges.Privileges[0].Luid = luid
        privileges.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
        if not _advapi32.AdjustTokenPrivileges(
            token, False, ctypes.byref(privileges), 0, None, None
        ):
            code = ctypes.get_last_error()
            raise TimeSetError(f"无法调整进程特权：{_win_error_message(code)}")
        # AdjustTokenPrivileges 即使返回成功，也可能一个特权都没分配
        return ctypes.get_last_error() != ERROR_NOT_ALL_ASSIGNED
    finally:
        _kernel32.CloseHandle(token)


def unix_to_systemtime(unix_ts: float) -> "SYSTEMTIME":
    """把 Unix 时间戳（秒，可为小数）转换为 UTC 的 SYSTEMTIME（毫秒精度）。"""
    try:
        valid = math.isfinite(unix_ts) and _MIN_UNIX_TS <= unix_ts <= _MAX_UNIX_TS
    except TypeError:
        valid = False
    if not valid:
        raise TimeSetError(f"目标时间超出可设置范围：{unix_ts!r}")
    try:
        total_ms = int(round(unix_ts * 1000.0))
        seconds, millis = divmod(total_ms, 1000)
        dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError) as exc:
        raise TimeSetError(f"目标时间无法表示：{unix_ts!r}（{exc}）") from exc
    return SYSTEMTIME(
        dt.year,
        dt.month,
        0,  # wDayOfWeek 被 SetSystemTime 忽略
        dt.day,
        dt.hour,
        dt.minute,
        dt.second,
        millis,
    )


def set_system_time(unix_ts: float) -> None:
    """把系统 UTC 时间设置为给定的 Unix 时间戳（秒）。

    :raises TimeSetError: 非 Windows、缺少权限或系统调用失败
    """
    if not IS_WINDOWS:
        raise TimeSetError("设置系统时间仅支持 Windows")
    if not enable_privilege(SE_SYSTEMTIME_NAME):
        raise TimeSetError("当前进程缺少修改系统时间的权限，请以管理员身份运行 TimeSeek")
    system_time = unix_to_systemtime(unix_ts)
    if not _kernel32.SetSystemTime(ctypes.byref(system_time)):
        code = ctypes.get_last_error()
        raise TimeSetError(f"设置系统时间失败：{_win_error_message(code)}（错误码 {code}）")


# ---------------------------------------------------------------------------
# 以管理员身份启动自身
# ---------------------------------------------------------------------------


def self_command(args: Sequence[str]) -> tuple[str, str, str | None]:
    """构造启动自身副本所需的 ``(可执行文件, 参数串, 工作目录)``。

    - 打包后（PyInstaller）：直接运行 exe；
    - 源码运行：使用 ``python -m timeseek <args>``，工作目录设为项目根目录，
      以保证包能被正确导入。
    """
    if getattr(sys, "frozen", False):
        return sys.executable, subprocess.list2cmdline(list(args)), None
    project_root = str(Path(__file__).resolve().parent.parent)
    return (
        sys.executable,
        subprocess.list2cmdline(["-m", "timeseek", *args]),
        project_root,
    )


def run_elevated(
    args: Sequence[str], *, wait: bool = False, timeout_ms: int = 60_000
) -> tuple[bool, int | None, str]:
    """通过 UAC 以管理员身份启动自身的新进程。

    返回 ``(是否成功启动, 退出码或 None, 错误消息)``。用户取消 UAC 时
    返回 ``(False, None, "已取消")``。非 Windows 返回错误。
    """
    if not IS_WINDOWS:
        return False, None, "仅支持 Windows"
    file, params, directory = self_command(args)
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI
    info.hwnd = None
    info.lpVerb = "runas"
    info.lpFile = file
    info.lpParameters = params
    info.lpDirectory = directory
    info.nShow = SW_SHOWNORMAL

    if not _shell32.ShellExecuteExW(ctypes.byref(info)):
        code = ctypes.get_last_error()
        if code == ERROR_CANCELLED:
            return False, None, "用户取消了管理员授权"
        return False, None, f"无法启动管理员进程：{_win_error_message(code)}"

    handle = info.hProcess
    if not handle:
        return True, None, ""
    try:
        if not wait:
            return True, None, ""
        wait_result = _kernel32.WaitForSingleObject(handle, timeout_ms)
        if wait_result != WAIT_OBJECT_0:
            return True, None, "等待管理员进程结束超时"
        exit_code = wintypes.DWORD(0)
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return True, None, ""
        return True, int(exit_code.value), ""
    finally:
        _kernel32.CloseHandle(handle)


def open_new_instance(args: Sequence[str]) -> bool:
    """以当前权限级别启动一个新的自身进程（不等待）。"""
    if not IS_WINDOWS:
        return False
    file, params, directory = self_command(args)
    try:
        result = _shell32.ShellExecuteW(None, "open", file, params, directory, SW_SHOWNORMAL)
    except Exception:  # noqa: BLE001
        return False
    return result > 32


# ---------------------------------------------------------------------------
# 展示格式化
# ---------------------------------------------------------------------------


def format_offset(seconds: float | None) -> str:
    """把时间偏差格式化为带符号的紧凑字符串，例如 ``+52.3 ms``、``-1.250 s``。"""
    if seconds is None or not math.isfinite(seconds):
        return "—"
    if abs(seconds) < 5e-5:  # 小于 0.05 ms 视为零
        return "0 ms"
    sign = "+" if seconds > 0 else "-"
    value = abs(seconds)
    if value < 1.0:
        return f"{sign}{value * 1000:.1f} ms"
    return f"{sign}{value:.3f} s"


def format_ms(seconds: float | None, digits: int = 1) -> str:
    """把以秒为单位的时间格式化为毫秒字符串。"""
    if seconds is None or not math.isfinite(seconds):
        return "—"
    return f"{seconds * 1000:.{digits}f} ms"


def format_duration(seconds: float | None) -> str:
    """把耗时格式化为易读字符串（小于 1 秒用毫秒，否则用秒）。"""
    if seconds is None or not math.isfinite(seconds):
        return "—"
    if seconds < 1.0:
        return f"{seconds * 1000:.0f} ms"
    return f"{seconds:.2f} s"


def format_datetime(unix_ts: float | None) -> str:
    """把 Unix 时间戳格式化为本地时间 ``YYYY-MM-DD HH:MM:SS``。"""
    if unix_ts is None or not math.isfinite(unix_ts):
        return "—"
    try:
        return datetime.fromtimestamp(unix_ts).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "—"


def format_clock_time(unix_ts: float | None) -> str:
    """把 Unix 时间戳格式化为本地时间 ``HH:MM:SS``。"""
    if unix_ts is None or not math.isfinite(unix_ts):
        return "—"
    try:
        return datetime.fromtimestamp(unix_ts).strftime("%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "—"


def describe_exception(exc: BaseException) -> str:
    """提取异常的可读消息（避免空消息）。"""
    text = str(exc).strip()
    return text if text else exc.__class__.__name__
