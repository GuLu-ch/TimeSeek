"""开机自启管理。

优先使用 Windows 任务计划程序：登录时触发、以最高权限运行并隐藏到托盘，
这样开机后的自动校时无需再弹出 UAC。非管理员且未获得授权时，回退到
当前用户的注册表 Run 项（普通权限，仅能检测不能校时）。
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from xml.sax.saxutils import escape as xml_escape

from . import timeutil

log = logging.getLogger(__name__)

TASK_NAME = "TimeSeek"
RUN_VALUE_NAME = "TimeSeek"
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
MODE_TASK = "task"
MODE_RUN = "run"

# Task Scheduler 的 XML 命名空间与版本
_TASK_XML_NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"


@dataclass(frozen=True)
class AutostartStatus:
    """开机自启的真实状态（直接读取系统，不依赖配置文件）。"""

    enabled: bool
    mode: str = ""  # MODE_TASK / MODE_RUN / ""

    @property
    def label(self) -> str:
        if self.mode == MODE_TASK:
            return "已启用（任务计划，登录时以最高权限启动）"
        if self.mode == MODE_RUN:
            return "已启用（当前用户注册表，普通权限）"
        return "未启用"


# ---------------------------------------------------------------------------
# 启动命令构造
# ---------------------------------------------------------------------------


def launch_spec() -> tuple[str, str, str | None]:
    """返回开机自启使用的 ``(可执行文件, 参数, 工作目录)``。

    - 打包后：``TimeSeek.exe --minimized``，工作目录为 exe 所在目录；
    - 源码运行：``python -m timeseek --minimized``，工作目录为项目根目录。
    """
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return exe, "--minimized", str(Path(exe).parent)
    project_root = str(Path(__file__).resolve().parent.parent)
    return sys.executable, "-m timeseek --minimized", project_root


def run_command() -> str:
    """注册表 Run 项使用的命令行字符串。"""
    file, args, _directory = launch_spec()
    return f'"{file}" {args}'.strip()


# ---------------------------------------------------------------------------
# 任务计划（XML 方式，避免命令行引号与 261 字符限制）
# ---------------------------------------------------------------------------


def _current_user() -> str:
    domain = os.environ.get("USERDOMAIN", "").strip()
    user = os.environ.get("USERNAME", "").strip()
    if domain and user:
        return f"{domain}\\{user}"
    return user or "SYSTEM"


def build_task_xml(
    command: str,
    arguments: str = "--minimized",
    working_directory: str | None = None,
    user: str | None = None,
    *,
    delay_seconds: int = 10,
) -> str:
    """生成「登录时触发 + 最高权限」的任务计划 XML。"""
    user_id = xml_escape(user or _current_user())
    cwd = xml_escape(working_directory or "")
    working_dir_xml = f"\n      <WorkingDirectory>{cwd}</WorkingDirectory>" if cwd else ""
    delay_xml = f"\n        <Delay>PT{max(0, int(delay_seconds))}S</Delay>" if delay_seconds else ""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="{_TASK_XML_NS}">
  <RegistrationInfo>
    <Description>TimeSeek 开机自启：登录时以最高权限启动并隐藏到托盘，自动同步系统时间。</Description>
    <URI>\\{TASK_NAME}</URI>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{user_id}</UserId>{delay_xml}
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user_id}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{xml_escape(command)}</Command>
      <Arguments>{xml_escape(arguments)}</Arguments>{working_dir_xml}
    </Exec>
  </Actions>
</Task>
"""


def _run_schtasks(args: Sequence[str], timeout: float = 20.0) -> subprocess.CompletedProcess:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    command = ["schtasks", *args]
    log.debug("执行系统命令：%s", subprocess.list2cmdline(command))
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=creationflags,  # type: ignore[call-overload]
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.error("执行 schtasks 失败: %s", exc)
        return subprocess.CompletedProcess(command, 1, b"", str(exc).encode("utf-8"))
    log.debug(
        "schtasks 退出码 %s；stdout=%r；stderr=%r",
        result.returncode,
        _decode_output(result.stdout)[:400],
        _decode_output(result.stderr)[:400],
    )
    return result


def _decode_output(data: bytes | str | None) -> str:
    """解码 schtasks 的输出（Windows 下通常是 UTF-8 或系统 OEM 编码）。"""
    if not data:
        return ""
    if isinstance(data, str):
        return data.strip()
    for encoding in ("utf-8", "mbcs", "gbk"):
        try:
            return data.decode(encoding).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace").strip()


def task_exists(task_name: str = TASK_NAME) -> bool:
    """任务计划中是否存在 TimeSeek 任务（只读查询）。"""
    if os.name != "nt":
        return False
    result = _run_schtasks(["/Query", "/TN", task_name], timeout=10.0)
    return result.returncode == 0


def enable_task() -> tuple[bool, str]:
    """创建/覆盖登录时触发的最高权限任务计划（需要管理员权限）。"""
    if os.name != "nt":
        return False, "任务计划仅支持 Windows"
    command, arguments, working_directory = launch_spec()
    xml_text = build_task_xml(command, arguments, working_directory)
    temp_path: str | None = None
    try:
        # 任务计划 XML 必须为 Unicode（UTF-16）
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".xml", prefix="timeseek-task-", encoding="utf-16", delete=False
        ) as handle:
            handle.write(xml_text)
            temp_path = handle.name
        result = _run_schtasks(["/Create", "/TN", TASK_NAME, "/XML", temp_path, "/F"])
        if result.returncode == 0:
            log.info("已创建开机自启任务计划 %s: %s %s", TASK_NAME, command, arguments)
            return True, ""
        output = _decode_output(result.stderr) or _decode_output(result.stdout)
        log.error("创建任务计划失败（退出码 %s）: %s", result.returncode, output)
        return False, output or f"schtasks 退出码 {result.returncode}"
    finally:
        if temp_path:
            try:
                Path(temp_path).unlink(missing_ok=True)
            except OSError:
                pass


def disable_task() -> tuple[bool, str]:
    """删除任务计划（不存在视为成功；存在时需要管理员权限）。"""
    if os.name != "nt":
        return True, ""
    if not task_exists():
        return True, ""
    result = _run_schtasks(["/Delete", "/TN", TASK_NAME, "/F"])
    if result.returncode == 0:
        log.info("已删除开机自启任务计划 %s", TASK_NAME)
        return True, ""
    output = _decode_output(result.stderr) or _decode_output(result.stdout)
    log.error("删除任务计划失败（退出码 %s）: %s", result.returncode, output)
    return False, output or f"schtasks 退出码 {result.returncode}"


# ---------------------------------------------------------------------------
# 注册表 Run 项（兜底）
# ---------------------------------------------------------------------------


def run_entry() -> str | None:
    """读取 HKCU Run 项中 TimeSeek 的命令行，不存在返回 None。"""
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return str(value) if value else None
    except FileNotFoundError:
        return None
    except OSError as exc:
        log.warning("读取注册表 Run 项失败: %s", exc)
        return None


def set_run_entry(enabled: bool, command: str | None = None) -> bool:
    """写入或删除 HKCU Run 项（不需要管理员权限）。"""
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                value = command or run_command()
                winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, value)
                log.info("已写入开机自启注册表项: %s", value)
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE_NAME)
                    log.info("已删除开机自启注册表项")
                except FileNotFoundError:
                    pass
        return True
    except OSError as exc:
        log.error("写入开机自启注册表项失败: %s", exc)
        return False


# ---------------------------------------------------------------------------
# 状态查询与高层操作
# ---------------------------------------------------------------------------


def status() -> AutostartStatus:
    """读取开机自启的真实状态：任务计划优先于注册表 Run 项。"""
    if os.name != "nt":
        return AutostartStatus(False, "")
    if task_exists():
        return AutostartStatus(True, MODE_TASK)
    if run_entry():
        return AutostartStatus(True, MODE_RUN)
    return AutostartStatus(False, "")


def cli(enabled: bool) -> int:
    """``--autostart on|off`` 辅助进程入口（提权后由系统调用），返回退出码。"""
    if enabled:
        ok, _message = enable_task()
        if ok:
            set_run_entry(False)
            return 0
        return 1
    ok, _message = disable_task()
    set_run_entry(False)
    return 0 if ok else 1


def apply(enabled: bool, *, allow_elevation: bool = True) -> tuple[bool, str]:
    """启用或禁用开机自启（界面/托盘调用）。

    启用：管理员直接创建任务计划；非管理员先请求 UAC 提权创建任务计划，
    若用户取消授权则回退为当前用户注册表 Run 项。
    禁用：删除任务计划（需要时请求提权）并清理注册表 Run 项。

    :return: ``(是否成功, 面向用户的提示消息)``
    """
    if os.name != "nt":
        return False, "开机自启仅支持 Windows"
    log.debug(
        "开机自启请求：enabled=%s, allow_elevation=%s, admin=%s",
        enabled,
        allow_elevation,
        timeutil.is_admin(),
    )

    if enabled:
        if timeutil.is_admin():
            if cli(True) == 0 and task_exists():
                return True, "已启用开机自启：登录 Windows 时以最高权限启动并隐藏到托盘"
            return False, "创建开机自启任务计划失败，请查看日志文件"
        if allow_elevation:
            launched, exit_code, error = timeutil.run_elevated(["--autostart", "on"], wait=True)
            if launched and exit_code == 0 and task_exists():
                return True, "已启用开机自启：登录 Windows 时以最高权限启动并隐藏到托盘"
            if launched:
                log.error("提权创建开机自启任务失败（退出码 %s, %s）", exit_code, error)
                return False, "创建开机自启任务计划失败，请查看日志文件"
            log.info("未获得管理员授权（%s），回退到当前用户注册表自启", error)
        # 回退：当前用户注册表 Run 项（普通权限）
        if set_run_entry(True):
            return (
                True,
                "已启用当前用户开机自启（普通权限）。"
                "若希望开机后自动校准系统时间，请以管理员身份运行后重新开启",
            )
        return False, "写入开机自启注册表项失败"

    # ---- 禁用 ----
    if task_exists():
        if timeutil.is_admin():
            ok, message = disable_task()
            set_run_entry(False)
            if ok and not task_exists():
                return True, "已关闭开机自启"
            return False, f"关闭开机自启失败：{message or '任务计划仍存在'}"
        if not allow_elevation:
            return False, "关闭任务计划方式的开机自启需要管理员权限"
        launched, exit_code, error = timeutil.run_elevated(["--autostart", "off"], wait=True)
        if not launched:
            return False, f"关闭开机自启需要管理员权限：{error}"
        if exit_code != 0:
            return False, "关闭开机自启失败，请查看日志文件"
        set_run_entry(False)
        if task_exists():
            return False, "关闭开机自启失败：任务计划仍然存在"
        return True, "已关闭开机自启"

    # 仅有注册表项或未启用
    if set_run_entry(False):
        return True, "已关闭开机自启"
    return False, "清理开机自启注册表项失败"
