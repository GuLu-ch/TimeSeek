"""Windows Time 服务（w32time）诊断与一键修复。

TimeSeek 自身不依赖 w32time，但 Windows 自带的时间同步依赖它。本模块用于：
- 诊断 w32time 的注册状态、运行状态、启动类型、时间源与校正阈值；
- 一键修复：注册服务、设为自动启动、配置可靠的国内 NTP 来源、放宽校正阈值并立即同步。

所有命令需要管理员权限，由界面通过 UAC 提权辅助进程（``--repair-w32time``）调用。
"""

from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

IS_WINDOWS = os.name == "nt"
SERVICE_NAME = "w32time"
REG_PARAMETERS = r"SYSTEM\CurrentControlSet\Services\W32Time\Parameters"
REG_CONFIG = r"SYSTEM\CurrentControlSet\Services\W32Time\Config"
# 使用国内可达性较好的公共 NTP；0x8 表示客户端模式
DEFAULT_PEERS = "ntp.aliyun.com,0x8 ntp.tencent.com,0x8 ntp.ntsc.ac.cn,0x8"
# 允许的最大正向 / 负向校正量（秒）。默认放宽到 1 天，避免系统时间偏差较大时拒绝校准
DEFAULT_MAX_CORRECTION = 86400
_SERVICE_NOT_FOUND = 1060
_TIMEOUT = 60.0


class W32TimeError(Exception):
    """修复 w32time 失败。"""


@dataclass
class W32TimeStatus:
    registered: bool = False
    state: str = "UNKNOWN"  # RUNNING / STOPPED / UNKNOWN
    start_type: str = "UNKNOWN"  # AUTO / DEMAND / DISABLED / UNKNOWN
    ntp_server: str = ""
    sync_type: str = ""  # NTP / NT5DS / NoSync
    max_pos_phase: str = ""
    max_neg_phase: str = ""
    domain_joined: bool = False
    raw: dict[str, str] = field(default_factory=dict)

    @property
    def issues(self) -> list[str]:
        found: list[str] = []
        if not self.registered:
            found.append("Windows Time 服务未注册")
        else:
            if self.state != "RUNNING":
                found.append("Windows Time 服务未运行")
            if self.start_type == "DISABLED":
                found.append("启动类型为「已禁用」")
            elif self.start_type == "DEMAND":
                found.append("启动类型为「手动」")
            if self.sync_type.upper() == "NOSYNC":
                found.append("同步类型为 NoSync（不进行网络同步）")
            elif self.sync_type.upper() == "NT5DS" and self.domain_joined:
                found.append("域环境：由域控制器同步（NT5DS），本地设置可能被组策略覆盖")
            if self.sync_type.upper() == "NTP" and not self.ntp_server.strip():
                found.append("NTP 模式但未配置时间服务器")
        return found

    @property
    def ok(self) -> bool:
        return self.registered and self.state == "RUNNING" and self.start_type != "DISABLED" and not (
            self.sync_type.upper() == "NOSYNC" or (self.sync_type.upper() == "NTP" and not self.ntp_server.strip())
        )

    @property
    def start_type_label(self) -> str:
        return {"AUTO": "自动", "DEMAND": "手动", "DISABLED": "已禁用"}.get(self.start_type, "未知")

    @property
    def state_label(self) -> str:
        return {"RUNNING": "运行中", "STOPPED": "已停止"}.get(self.state, "未知")

    def summary(self) -> str:
        if not self.registered:
            return "Windows Time 服务未注册"
        parts = [f"服务{self.state_label}", f"启动类型：{self.start_type_label}"]
        if self.sync_type:
            parts.append(f"同步类型：{self.sync_type}")
        if self.ntp_server:
            parts.append(f"时间源：{self.ntp_server}")
        return " · ".join(parts)


def _run(args: list[str], *, timeout: float = _TIMEOUT) -> subprocess.CompletedProcess:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
    try:
        return subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=creationflags,  # type: ignore[call-overload]
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.error("执行命令失败 %s: %s", args, exc)
        return subprocess.CompletedProcess(args, 1, b"", str(exc).encode("utf-8"))


def _text(data: bytes | str | None) -> str:
    if not data:
        return ""
    if isinstance(data, str):
        return data
    for encoding in ("utf-8", "mbcs", "gbk"):
        try:
            return data.decode(encoding).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace").strip()


def _read_reg(path: str, name: str) -> str:
    if not IS_WINDOWS:
        return ""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return str(value) if value is not None else ""
    except OSError:
        return ""


def _is_domain_joined() -> bool:
    """通过 TCP/IP 参数中的 DNS 域名判断是否加入域（工作组环境下该值为空）。"""
    domain = _read_reg(r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters", "Domain").strip()
    return bool(domain)


def read_status() -> W32TimeStatus:
    """读取 w32time 当前状态（只读，不需要管理员权限）。"""
    status = W32TimeStatus(domain_joined=_is_domain_joined())
    if not IS_WINDOWS:
        return status
    query = _run(["sc", "query", SERVICE_NAME], timeout=15)
    query_text = _text(query.stdout) + "\n" + _text(query.stderr)
    if query.returncode != 0 and ("1060" in query_text or "不存在" in query_text or "does not exist" in query_text.lower()):
        status.registered = False
        return status
    status.registered = True
    lowered = query_text.upper()
    if "RUNNING" in lowered:
        status.state = "RUNNING"
    elif "STOPPED" in lowered:
        status.state = "STOPPED"
    qc = _run(["sc", "qc", SERVICE_NAME], timeout=15)
    qc_text = _text(qc.stdout).upper()
    for token, label in (("AUTO_START", "AUTO"), ("DEMAND_START", "DEMAND"), ("DISABLED", "DISABLED")):
        if token in qc_text:
            status.start_type = label
            break
    status.sync_type = _read_reg(REG_PARAMETERS, "Type")
    status.ntp_server = _read_reg(REG_PARAMETERS, "NtpServer")
    status.max_pos_phase = _read_reg(REG_CONFIG, "MaxPosPhaseCorrection")
    status.max_neg_phase = _read_reg(REG_CONFIG, "MaxNegPhaseCorrection")
    status.raw = {"query": query_text, "qc": qc_text}
    return status


def repair(
    *,
    peers: str = DEFAULT_PEERS,
    max_correction: int = DEFAULT_MAX_CORRECTION,
    resync: bool = True,
) -> tuple[bool, list[str]]:
    """一键修复 Windows Time 服务（需要管理员权限）。

    步骤：确保服务已注册 → 启动类型设为自动 → 配置 NTP 来源与校正阈值 →
    重启服务 → 立即同步。返回 ``(是否修复成功, 逐步报告)``。
    """
    report: list[str] = []
    if not IS_WINDOWS:
        return False, ["仅支持 Windows"]
    status = read_status()
    if not status.registered:
        result = _run(["w32tm", "/register"], timeout=30)
        report.append(f"注册 Windows Time 服务：{'成功' if result.returncode == 0 else '失败 ' + _text(result.stderr)}")
        if result.returncode != 0:
            return False, report
    else:
        report.append("Windows Time 服务已注册")

    result = _run(["sc", "config", SERVICE_NAME, "start=", "auto"], timeout=20)
    if result.returncode != 0:
        report.append("设置启动类型为自动失败：" + (_text(result.stderr) or f"退出码 {result.returncode}"))
        return False, report
    report.append("启动类型已设为自动")

    args = [
        "w32tm", "/config",
        "/syncfromflags:manual",
        f"/manualpeerlist:{peers}",
        "/reliable:no",
        f"/MaxPosPhaseCorrection:{int(max_correction)}",
        f"/MaxNegPhaseCorrection:{int(max_correction)}",
        "/update",
    ]
    result = _run(args, timeout=30)
    if result.returncode != 0:
        report.append("写入 NTP 配置失败：" + (_text(result.stderr) or _text(result.stdout) or f"退出码 {result.returncode}"))
        return False, report
    report.append(f"时间源已设为：{peers}")
    report.append(f"最大校正量已放宽至 {int(max_correction)} 秒")

    # 重启服务使配置生效（停止失败可以忽略：服务可能本来就没运行）
    _run(["net", "stop", SERVICE_NAME], timeout=30)
    result = _run(["net", "start", SERVICE_NAME], timeout=30)
    if result.returncode != 0 and "already been started" not in _text(result.stdout + result.stderr).lower() and "已经启动" not in _text(result.stdout + result.stderr):
        report.append("启动服务失败：" + (_text(result.stderr) or _text(result.stdout)))
        return False, report
    report.append("服务已启动")

    if resync:
        result = _run(["w32tm", "/resync", "/force"], timeout=45)
        output = _text(result.stdout) or _text(result.stderr)
        if result.returncode == 0:
            report.append("已执行立即同步")
        else:
            report.append("立即同步未成功（网络可能暂时不可达，Windows 会稍后自动重试）")
    after = read_status()
    report.append("当前状态：" + after.summary())
    if after.domain_joined:
        report.append("提示：本机已加入域，域组策略可能会覆盖本地时间源设置")
    return after.state == "RUNNING" and after.start_type != "DISABLED", report
