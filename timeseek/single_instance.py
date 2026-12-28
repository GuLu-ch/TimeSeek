"""Windows 单实例控制：命名互斥量防止多开，命名事件唤起已运行实例的窗口。"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

IS_WINDOWS = os.name == "nt"
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0x00000000

DEFAULT_MUTEX_NAME = "Local\\TimeSeek.SingleInstance"
DEFAULT_EVENT_NAME = "Local\\TimeSeek.ShowWindow"

if IS_WINDOWS:
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CreateEventW.argtypes = [
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.OpenEventW.restype = wintypes.HANDLE
    _kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    _kernel32.SetEvent.restype = wintypes.BOOL
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


class SingleInstance:
    """基于 Windows 命名内核对象的单实例控制器。

    使用方式::

        inst = SingleInstance()
        if not inst.acquire():
            inst.signal_existing()   # 已有实例：通知它显示窗口
            return 0
        inst.start_watcher(show_window_callback)
        ...
        inst.close()
    """

    def __init__(
        self,
        mutex_name: str = DEFAULT_MUTEX_NAME,
        event_name: str = DEFAULT_EVENT_NAME,
    ) -> None:
        self._mutex_name = mutex_name
        self._event_name = event_name
        self._mutex_handle = None
        self._event_handle = None
        self._stop = threading.Event()
        self._watcher: threading.Thread | None = None
        self._lock = threading.Lock()

    def acquire(self) -> bool:
        """尝试成为唯一实例。

        返回 True 表示当前进程获得了单实例所有权（或非 Windows 平台）；
        返回 False 表示已有实例在运行。
        """
        if not IS_WINDOWS:
            return True
        handle = _kernel32.CreateMutexW(None, False, self._mutex_name)
        error = ctypes.get_last_error()
        if not handle:
            log.warning("创建单实例互斥量失败（错误码 %s），跳过单实例检查", error)
            return True
        if error == ERROR_ALREADY_EXISTS:
            _kernel32.CloseHandle(handle)
            return False
        with self._lock:
            if self._mutex_handle:
                _kernel32.CloseHandle(self._mutex_handle)
            self._mutex_handle = handle
        return True

    def signal_existing(self, retries: int = 20, interval: float = 0.05) -> bool:
        """通知已运行实例显示主窗口（由第二个实例调用）。"""
        if not IS_WINDOWS:
            return False
        for _ in range(max(1, retries)):
            handle = _kernel32.OpenEventW(EVENT_MODIFY_STATE, False, self._event_name)
            if handle:
                try:
                    return bool(_kernel32.SetEvent(handle))
                finally:
                    _kernel32.CloseHandle(handle)
            # 首个实例可能刚创建互斥量、尚未创建事件，稍等重试
            time.sleep(interval)
        return False

    def start_watcher(self, callback: Callable[[], None]) -> None:
        """在首个实例中创建唤起事件并启动监听线程。"""
        if not IS_WINDOWS:
            return
        with self._lock:
            if self._watcher is not None and self._watcher.is_alive():
                return
            handle = _kernel32.CreateEventW(None, False, False, self._event_name)
            if not handle:
                log.warning("创建唤起事件失败（错误码 %s）", ctypes.get_last_error())
                return
            self._event_handle = handle
            self._stop.clear()
            self._watcher = threading.Thread(
                target=self._watch, args=(callback,), name="timeseek-instance-watcher", daemon=True
            )
            self._watcher.start()

    def _watch(self, callback: Callable[[], None]) -> None:
        handle = self._event_handle
        while not self._stop.is_set():
            result = _kernel32.WaitForSingleObject(handle, 200)
            if result == WAIT_OBJECT_0:
                try:
                    callback()
                except Exception:  # noqa: BLE001 - 监听线程不能因回调异常退出
                    log.exception("处理单实例唤起回调失败")

    def close(self) -> None:
        """停止监听并释放互斥量与事件句柄（可重复调用）。"""
        if not IS_WINDOWS:
            return
        self._stop.set()
        watcher = self._watcher
        if watcher is not None and watcher.is_alive() and watcher is not threading.current_thread():
            watcher.join(timeout=1.0)
        with self._lock:
            if self._event_handle:
                _kernel32.CloseHandle(self._event_handle)
                self._event_handle = None
            if self._mutex_handle:
                _kernel32.CloseHandle(self._mutex_handle)
                self._mutex_handle = None
            self._watcher = None
