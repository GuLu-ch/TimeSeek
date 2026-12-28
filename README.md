# TimeSeek

> **TimeSeek —— 轻量 Windows 时间同步工具**
>
> 多源并发 · 多轮重试 · 择优校时 · 托盘常驻 · 开机自启 · 定时同步 · 系统通知 · 完整日志

<p>
  <img alt="license" src="https://img.shields.io/badge/license-MIT-blue.svg">
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-2563EB.svg">
  <img alt="python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB.svg">
  <img alt="ui" src="https://img.shields.io/badge/UI-PySide6%20(Qt%206)-41CD52.svg">
</p>

GitHub：<https://github.com/GuLu-ch/TimeSeek>

---

## 为什么做 TimeSeek

Windows 自带的「Internet 时间」只配置了单个时间源，遇到网络丢包或服务器不可达时经常**一直转圈最后超时失败**，失败原因也不透明。

TimeSeek 用更可靠的策略替代它：

- **多来源并发**：默认内置阿里云、腾讯云、国家授时中心 3 个国内公共 NTP 服务器，可自由增删；
- **短超时 + 多轮重试**：每轮并发查询所有启用来源，单次超时默认 2 秒；本轮全部失败才进入下一轮重试，不再苦等；
- **择优采用**：收到成功响应后短暂收集其它响应（默认 0.35 秒），选择**往返延迟最低、层级最优**的结果校准系统时间；
- **轻量常驻**：现代简约的 PySide6 界面（深色 / 浅色双主题，支持 Windows 11 毛玻璃背景），关闭窗口即隐藏到系统托盘；
- **自动化**：登录后自动以最高权限启动（任务计划，无 UAC 弹窗）、定时同步、校时成功后发送 Windows 系统通知；
- **可排查**：完整的 DEBUG 级日志写入 `%APPDATA%\TimeSeek\logs\timeseek.log`，记录每一次地址解析、超时、失败原因与校时细节。

## 界面预览

| 深色主题（默认跟随系统） | 浅色主题 |
| --- | --- |
| ![深色主题](docs/screenshot-dark.png) | ![浅色主题](docs/screenshot-light.png) |
| ![深色设置页](docs/screenshot-dark-settings.png) | ![浅色设置页](docs/screenshot-light-settings.png) |

| 系统托盘右键菜单 | 添加时间源对话框 |
| --- | --- |
| ![托盘菜单](docs/screenshot-tray.png) | ![添加时间源](docs/screenshot-dialog.png) |

> 配色以中性灰为主，仅在状态圆点、状态标题与少量图标处使用语义色（绿 / 琥珀 / 红 / 蓝）。主题默认跟随 Windows 的浅色/深色设置，也可点击标题栏右上角的「浅色 / 深色」手动切换并记住选择。

## 功能特性

- **纯标准库 SNTP 客户端**：自己实现 RFC 4330 / RFC 5905 单播客户端（UDP 48 字节报文），不依赖 `w32tm` 或第三方 NTP 库。
- **多源并发、多轮重试、择优校时**：见上文；每个来源可单独启用/禁用、修改端口。
- **时间源管理**：添加、编辑（双击）、删除、启用/禁用、右键菜单、测试全部来源。
- **模拟模式**：只检测偏差，不修改系统时间，适合普通权限下体验或排查网络。
- **托盘常驻**：左键单击/双击打开主窗口，右键菜单包含全部常用操作。
- **Windows 系统通知**：校时成功始终提醒（可在设置中关闭）；失败、未修改时间或模拟模式在后台同步（定时 / 托盘 / 启动 / 窗口隐藏时）也会通知。
- **定时同步**：后台线程按设定间隔自动同步（1–1440 分钟）。
- **开机自启**：登录 Windows 后自动在托盘启动。使用**任务计划程序（最高权限）**注册，登录后直接拥有校时权限、无 UAC 弹窗；未获管理员授权时自动回退为当前用户注册表自启项。
- **管理员权限引导**：普通权限下仍可检测偏差，界面提供「以管理员身份运行」一键提权重启。
- **单实例**：重复启动时不会多开，而是唤起已运行实例的主窗口。
- **完整日志**：按大小滚动（1 MB × 3 个备份），详细程度见[日志](#日志与排查)。
- **深色 / 浅色主题 + Windows 11 毛玻璃**：使用 DWM 系统背景（Acrylic）与圆角；Windows 10 或更早系统自动降级为纯色背景，界面依然可用。

## 下载与运行

### 方式一：直接使用可执行文件（推荐）

1. 前往 [Releases](https://github.com/GuLu-ch/TimeSeek/releases) 下载 `TimeSeek.exe`（单文件，免安装）；
2. 双击运行。普通权限下可以检测偏差，但修改系统时间需要管理员权限——点击界面上的「以管理员身份运行」即可（只需授权一次；若启用了开机自启，之后登录时会由任务计划以最高权限自动启动，无需再次确认）；
3. 点击「立即同步」，或直接在托盘图标右键选择「立即同步」。

> 首次运行会在 `%APPDATA%\TimeSeek\` 下生成 `config.json` 与 `logs\timeseek.log`。

### 方式二：从源码运行

要求：**Windows 10 / 11**、**Python 3.10+**。

```powershell
git clone https://github.com/GuLu-ch/TimeSeek.git
cd TimeSeek
python -m pip install -r requirements.txt
python -m timeseek
```

> 如果 pip 下载 PySide6 较慢，可使用国内镜像，例如 `-i https://pypi.tuna.tsinghua.edu.cn/simple`。

## 使用方法

### 1. 立即同步

- 主窗口点击「立即同步」（或按 `F5`）；
- 托盘右键 →「立即同步」；
- 同步过程中会显示当前轮次；结束后状态标题会以对应颜色给出结果：
  - 绿色：`时间已校准：修正 +xx ms`；
  - 琥珀色：`检测到偏差 +xx ms，但未能修改系统时间`（通常是普通权限，点「以管理员身份运行」即可）；
  - 红色：`同步失败：……`（详细原因写入日志）；
  - 蓝色：模拟模式检测完成。
- 校时成功会弹出 Windows 系统通知（例如 `TimeSeek · 时间已校准 — 修正 +25.0 ms（来源 ntp.aliyun.com · 延迟 18.2 ms · 耗时 420 ms）`）。

### 2. 时间源管理

默认内置 3 个时间源：

| 名称 | 地址 |
| --- | --- |
| 阿里云 | `ntp.aliyun.com` |
| 腾讯云 | `ntp.tencent.com` |
| 国家授时中心 | `ntp.ntsc.ac.cn` |

- 「添加」：输入域名或 IP（不含 `http://` 等前缀与路径）和端口（NTP 默认 123），可选择是否启用；非法地址或重复来源会在对话框内直接提示；
- 「编辑」：选中后点击「编辑」或直接双击该行；
- 「启用 / 禁用」：右键菜单也可操作；禁用的来源仍保留在列表中，仅显示为灰色；
- 「删除」：删除前会二次确认；
- 「测试全部」：对每个来源**各查询一次**（不重试、不择优），结果直接更新到「最近状态」列，适合快速判断哪些服务器在当前网络下可用。

你可以添加其它公共 NTP 服务器，例如 `ntp1.aliyun.com`、`time1.cloud.tencent.com`、`ntp.sjtu.edu.cn`、`time.windows.com`、`time.apple.com`、`time.cloudflare.com`、`pool.ntp.org`、`cn.pool.ntp.org` 等。

### 3. 设置

修改后点击「应用设置」生效（时间源、主题与开机自启除外，它们立即生效）。

| 设置项 | 默认值 | 说明 |
| --- | --- | --- |
| 最大重试轮数 | 2 | 1–10 轮。每轮并发查询全部启用来源；本轮有任意成功即结束，全部失败才进入下一轮 |
| 单次超时（秒） | 2.0 | 0.2–30 秒，步进 0.5。单轮最坏耗时约为超时 + 0.3 秒 |
| 模拟模式（只检测，不修改时间） | 关 | 只测量偏差并展示结果，适合普通权限或调试 |
| 启动后立即同步一次 | 开 | 程序启动后自动同步一次（包括开机自启隐藏启动时） |
| 关闭窗口时最小化到托盘 | 开 | 关闭窗口（`X` / `Alt+F4`）仅隐藏到托盘；托盘「退出」才会真正退出 |
| 启用定时同步 | 开 | 开启后台定时同步线程；关闭后不再自动同步 |
| 同步间隔（分钟） | 30 | 1–1440 分钟，从上次同步完成时开始计时 |
| 同步完成后发送系统通知 | 开 | 控制 Windows 通知（校时成功始终提醒；见[系统通知规则](#系统通知规则)） |
| 开机自启 | 关 | 登录 Windows 后自动在托盘启动；启用时可能需要管理员授权 |

- 「恢复默认」：把上表中的同步/定时/通知选项填回默认值（时间源与开机自启不受影响），再点「应用设置」生效。
- 标题栏右上角「浅色 / 深色」按钮：切换主题并写入配置的 `theme` 字段（`auto` 跟随系统，`dark` 深色，`light` 浅色）。

### 4. 系统托盘右键菜单

托盘图标左键单击/双击可打开主窗口，右键菜单包含：

| 菜单项 | 作用 |
| --- | --- |
| 立即同步（加粗） | 后台立即执行一次同步（可与窗口按钮同时使用，正在同步时自动忽略重复请求） |
| 测试全部时间源 | 每个来源各查询一次，结果更新到主窗口列表 |
| 打开主窗口 | 显示并激活主窗口 |
| 状态：…… | 只读状态行：上次同步结果摘要与时间，或「正在同步…」/「尚未同步」 |
| 开机自启 | 勾选/取消开机自启（启用时可能弹出 UAC 授权） |
| 定时同步 | 勾选/取消定时同步 |
| 同步间隔 ▸ | 15 / 30 / 60 / 120 分钟单选 |
| 查看日志 | 用系统默认程序打开 `%APPDATA%\TimeSeek\logs\timeseek.log` |
| 打开数据目录 | 打开 `%APPDATA%\TimeSeek` |
| 退出 | 停止定时任务、移除托盘图标并退出程序 |

菜单配色与勾选状态会跟随当前主题并自动刷新。

### 5. 系统通知规则

- **校时成功**（已实际修改系统时间）：只要「同步完成后发送系统通知」开启，**始终**弹出 Windows 通知；
- **失败 / 检测到偏差但未修改时间 / 模拟模式**：在后台同步（定时、启动、托盘触发，或主窗口处于隐藏/最小化状态）时通知；在窗口可见时手动点击「立即同步」则不重复弹出；
- 在窗口隐藏到托盘后，**首次关闭窗口**会有一条「TimeSeek 已隐藏到系统托盘」的提示；
- 若系统未弹出通知，请检查 Windows 设置中的「通知」与「专注助手 / 勿扰模式」，或确认托盘图标处于可见状态。

### 6. 管理员权限说明

修改系统时间需要管理员权限（`SeSystemtimePrivilege`）。

- 普通权限启动时，界面右上角徽标显示「普通权限」，同步后只能测量偏差并提示「需要管理员权限才能修改系统时间」；点击「以管理员身份运行」会通过 UAC 重新以管理员身份启动 TimeSeek（窗口保持原来的显示/隐藏状态，自定义 `--config` 路径也会被保留）；
- **开机自启**优先通过任务计划程序注册：登录时以最高权限启动并隐藏到托盘，因此开机后的定时同步可以直接校时、无需再点 UAC；
- 若在非管理员进程中启用开机自启且**取消/拒绝了 UAC 授权**，会自动回退为当前用户的注册表 Run 项（普通权限，仅能检测，自动校时需要管理员）；
- 关闭自启时若涉及删除最高权限任务计划，同样可能需要一次 UAC 授权。

## 工作原理

```
每轮：并发查询所有「未成功」来源（每源一个守护线程，单轮上限 = 超时 + 0.3 秒）
   ├─ 任何一个来源成功 → 再等最多 0.35 秒收集其它快速响应 → 择优 → 结束
   └─ 本轮全部失败     → 未用尽轮数则进入下一轮重试；用尽仍无成功 → 同步失败
择优：delay 最小者优先；delay 相同则 stratum 更小者优先
校时：target = 当前 Unix 时间 + offset；调用 SetSystemTime(target)（UTC，毫秒精度）
```

- **SNTP 公式**：`offset = ((T2 − T1) + (T3 − T4)) / 2`，`delay = max(0, (T4 − T1) − (T3 − T2))`，其中 T1/T4 为本机发送/接收时刻，T2/T3 为服务器接收/发送时刻；
- **响应校验**：长度 ≥ 48、Mode = 4、Stratum 0（Kiss-o'-Death）与 Stratum ≥ 16 拒绝、LI = 3（未同步）拒绝、Originate 字段必须与请求逐字节一致、Transmit 不得为空；2036 年 NTP 秒字段回绕按本地时钟就近选择纪元；
- **多地址解析**：同一域名解析出多个地址（IPv6/IPv4）时在超时内依次尝试并平分剩余时间；
- **卡死不拖累整轮**：每次查询运行在守护线程中，超过本轮截止时间即被忽略（例如 DNS 解析卡顿、UDP 丢包），保证同步耗时可控；
- **为什么比 Windows 自带更快**：多个来源同时发起 + 收到首个成功后再等 0.35 秒即结束，典型成功耗时约 0.2–0.6 秒；Windows 单源掉线时则要等待很长的超时；
- **精度**：UDP 往返延迟通常为 10–50 ms，测量到写入之间的耗时在毫秒级，典型校时误差在数毫秒到十几毫秒量级（受网络抖动影响）。对需要微秒级精度的场景，请使用局域网内低延迟 NTP 服务器。

## 命令行

`TimeSeek.exe` 与 `python -m timeseek` 均支持：

| 参数 | 说明 |
| --- | --- |
| （无参数） | 启动主窗口 + 系统托盘 |
| `--minimized` | 启动后直接隐藏到托盘（开机自启使用） |
| `--sync` | 无界面同步一次后退出：退出码 `0` 成功，`1` 失败（含无管理员权限） |
| `--dry-run` | 配合 `--sync`：只检测并输出结果，不修改系统时间；若配置中 `"dry_run": true` 也视为模拟模式 |
| `--config PATH` | 使用指定配置文件路径（不传则使用 `%APPDATA%\TimeSeek\config.json`） |
| `--autostart on\|off` | 创建/删除开机自启项（供提权辅助进程调用，一般无需手动执行） |
| `--version` | 打印版本号并退出 |

示例：

```powershell
TimeSeek.exe --version
TimeSeek.exe --sync --dry-run     # 仅检测，不修改系统时间
TimeSeek.exe --sync               # 需要以管理员身份运行才能真正校时
TimeSeek.exe --minimized          # 隐藏启动到托盘
```

> 可执行文件使用「控制台子系统 + `hide-early`」：从命令行运行时正常输出；从资源管理器或任务计划启动时自动隐藏控制台窗口，不会出现黑框。

## 数据与配置

| 内容 | 路径 |
| --- | --- |
| 配置文件 | `%APPDATA%\TimeSeek\config.json` |
| 日志文件 | `%APPDATA%\TimeSeek\logs\timeseek.log`（滚动备份 `timeseek.log.1` ~ `.3`） |

配置文件示例（首次运行自动生成）：

```json
{
  "version": 1,
  "sources": [
    {"host": "ntp.aliyun.com", "port": 123, "enabled": true},
    {"host": "ntp.tencent.com", "port": 123, "enabled": true},
    {"host": "ntp.ntsc.ac.cn", "port": 123, "enabled": true}
  ],
  "rounds": 2,
  "timeout": 2.0,
  "interval_minutes": 30,
  "scheduled_enabled": true,
  "sync_on_start": true,
  "minimize_to_tray": true,
  "notify": true,
  "dry_run": false,
  "theme": "auto"
}
```

- 读写采用「临时文件 + 替换」的原子写入；文件缺失时写入默认配置；文件损坏/字段非法时回退默认值并在日志中记录，不会覆盖损坏文件；
- 字段越界会被自动纠正（例如 `rounds` 1–10、`timeout` 0.2–30、`interval_minutes` 1–1440）；重复或非法时间源会被清理；
- `theme` 可为 `auto`（跟随系统）、`dark`（深色）、`light`（浅色）；非法值回退 `auto`；
- 开机自启状态直接读取系统实际状态（任务计划 / 注册表 Run 项），不依赖配置文件。

## 日志与排查

日志文件位于 `%APPDATA%\TimeSeek\logs\timeseek.log`，UTF-8 编码，格式：

```
2026-12-28 17:18:27.153 [INFO   ] timeseek.app: 开始同步（触发：手动）
2026-12-28 17:18:27.171 [DEBUG  ] timeseek.sntp: SNTP 查询 ntp.ntsc.ac.cn:123（超时 2.00 秒，解析到 3 个地址：...）
2026-12-28 17:18:27.193 [DEBUG  ] timeseek.sntp:   收到 ntp.aliyun.com 响应：offset=+0.046712 s, delay=19.34 ms, stratum=2, rtt=19.36 ms
2026-12-28 17:18:27.540 [INFO   ] timeseek.app:   ✓ ntp.aliyun.com：偏差 +46.7 ms，延迟 19.3 ms，Stratum 2（尝试 1 次）
2026-12-28 17:18:27.541 [WARNING] timeseek.app: 检测完成但未修改系统时间（本机偏差 +46.7 ms，来源 ntp.aliyun.com）：需要管理员权限才能修改系统时间
```

日志级别为 DEBUG，单个文件 1 MB、保留 3 个历史备份。记录内容包括：

- 启动时的版本、权限、配置文件/日志目录、当前配置快照；
- 每次同步：触发方式（手动/托盘/定时/启动）、参数快照、每一轮查询的来源数；
- 每个来源的每次尝试：DNS 解析出的 IP 列表与耗时分配、是否超时、端口不可达、协议校验失败（KoD / 未同步 / Originate 不匹配等）、最终 offset / delay / stratum；
- 择优过程：本轮响应的来源列表与最终采用者；
- 校时阶段：校准前后的时间、目标时间、失败原因（权限、Win32 错误码）；未修改时间的原因；
- 时间源增删、设置变更、主题切换、开机自启的 `schtasks` 命令与输出、UAC 提权结果；
- 窗口背景是否启用毛玻璃、托盘启动、系统通知发送、主窗口隐藏/恢复、退出等。

**排查建议**：

1. 主窗口或托盘 →「查看日志」，或直接打开 `%APPDATA%\TimeSeek\logs\timeseek.log`；搜索 `[ERROR]`、`[WARNING]` 或来源名；
2. 使用「测试全部」确认哪些来源在当前网络可达（部分网络会屏蔽出站 UDP 123 端口，此时所有来源都会超时，可尝试切换网络或改用其它端口/服务器）；
3. 若某些来源经常超时但其它来源正常，同步仍会成功；可在时间源列表中禁用不稳定来源，或增大「单次超时」/「最大重试轮数」；
4. 若日志显示 `需要管理员权限才能修改系统时间`，请点「以管理员身份运行」或为开机自启授权管理员；
5. 若所有轮次都失败，日志中会逐个列出每个来源最后一次失败的具体原因。

## 构建可执行文件

要求：Python 3.10+（推荐使用 python.org 的标准 CPython；Anaconda 环境也可，`TimeSeek.spec` 已处理其 `ffi.dll` / `libexpat.dll` 依赖）。

```powershell
python -m pip install -r requirements-dev.txt
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
# 或者手动执行：
python scripts\make_icon.py
python -m PyInstaller --noconfirm --clean TimeSeek.spec
```

产物为 `dist\TimeSeek.exe`（单文件，约 35 MB），已嵌入图标（`assets/icon.ico`）与版本信息（`assets/version_info.txt`）。PyInstaller 的 `hide_console="hide-early"` 保证 GUI 启动无黑框、命令行模式仍可输出。

## 运行测试

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

- 单元测试覆盖：SNTP 协议编解码与校验、多源多轮同步引擎（成功/重试/超时/取消/择优）、配置读写与校验、调度器、开机自启流程（任务计划 XML 与分支逻辑）、日志、应用控制器与命令行、单实例、主题样式表、PySide6 控件（步进器 / 开关 / 对话框 / 主窗口逻辑，使用 `offscreen` 平台插件）、DWM 毛玻璃辅助函数等；
- 真实网络集成测试默认跳过，设置环境变量后启用：

```powershell
$env:TIMESEEK_NETWORK_TESTS = "1"
python -m pytest -q -k Real
```

## 项目结构

```
TimeSeek/
├─ timeseek/
│  ├─ __init__.py          # 版本与项目元信息
│  ├─ __main__.py          # python -m timeseek 入口
│  ├─ app.py               # 应用控制器、CLI、Qt 应用初始化、单实例协调
│  ├─ ui.py                # PySide6 主窗口、自定义控件、对话框
│  ├─ themes.py            # 中性深色/浅色主题与全局 QSS
│  ├─ win_effects.py       # Windows 11 DWM 毛玻璃（Acrylic）与圆角
│  ├─ tray.py              # QSystemTrayIcon 托盘图标与右键菜单
│  ├─ icon.py              # 图标加载
│  ├─ config.py            # 配置模型、校验与原子读写
│  ├─ sntp.py              # 纯标准库 SNTP 客户端
│  ├─ syncer.py            # 多源并发、多轮重试、择优与来源探测
│  ├─ timeutil.py          # SetSystemTime、权限、UAC 提权、格式化
│  ├─ autostart.py         # 任务计划 / 注册表开机自启
│  ├─ scheduler.py         # 后台定时同步线程
│  ├─ single_instance.py   # 命名互斥量 + 唤起事件
│  ├─ logging_setup.py     # 详细滚动文件日志
│  └─ paths.py             # 数据目录与资源路径
├─ assets/                 # icon.png / icon.ico / version_info.txt
├─ scripts/                # make_icon.py、build.ps1
├─ tests/                  # pytest 测试
├─ docs/                   # 设计计划与界面截图
├─ .github/workflows/ci.yml# Windows CI：测试、打包、tag 发布
├─ TimeSeek.spec           # PyInstaller 配置
├─ requirements.txt / requirements-dev.txt
├─ pyproject.toml
├─ LICENSE                 # MIT
└─ README.md
```

## 常见问题（FAQ）

**Q：为什么同步后提示「检测到偏差，但未能修改系统时间」？**
A：当前是普通权限。点击「以管理员身份运行」重新启动后再同步即可；校时成功会变绿并弹出系统通知。

**Q：启用开机自启时弹出 UAC 是正常的吗？**
A：正常，只需授权一次。TimeSeek 会创建名为 `TimeSeek` 的任务计划（登录时触发、最高权限运行），之后登录时自动在托盘启动并具备校时权限，不再弹 UAC。若取消授权，会回退为当前用户普通权限自启。

**Q：如何彻底退出 TimeSeek？**
A：关闭主窗口默认只是隐藏到托盘；请使用托盘右键菜单 →「退出」或主窗口标题栏的关闭按钮配合托盘退出。退出时会停止定时线程、移除托盘图标并释放单实例锁。

**Q：Windows 10 上没有毛玻璃效果？**
A：DWM 亚克力背景需要 Windows 11 22H2 及以上；旧系统会自动使用纯色背景（深色/浅色主题仍可用）。

**Q：没有弹出系统通知？**
A：确认设置中「同步完成后发送系统通知」已开启，并检查 Windows 通知设置 / 专注助手（勿扰模式）。校时成功在任意触发方式下都会提醒；失败或模拟模式仅在后台同步时提醒。若主窗口可见时手动点击「立即同步」，失败结果只显示在界面上。

**Q：所有时间源都超时怎么办？**
A：可能是当前网络屏蔽了出站 UDP 123 端口。查看「测试全部」结果与日志中的失败原因（`请求超时` / `连接被重置（服务器端口不可达）`）；可尝试更换网络、添加可用的自定义 NTP 服务器或增大超时/轮数（对端口被整体屏蔽的情况无效）。

**Q：本机时间差很多（几小时 / 几天）也能校准吗？**
A：可以。SNTP 会计算完整偏差；系统时间将被设为「当前时间 + 偏差」。若偏差导致年月超出 Windows 支持范围则无法设置，会在日志与界面中提示。

**Q：如何卸载？**
A：先在程序里关闭「开机自启」并退出程序；删除 `TimeSeek.exe`（及所在目录），再删除数据目录 `%APPDATA%\TimeSeek` 即可。若曾手动创建任务计划，可在「任务计划程序」中删除 `TimeSeek` 任务。

## 路线图

- 可选的多语言界面（English）；
- 托盘图标状态叠加（同步中 / 失败角标）；
- 自定义通知音 / 静默时段；
- 更多主题与字体缩放选项；
- 更细粒度的统计（历史延迟曲线）。

## 贡献

欢迎提交 Issue 与 Pull Request。提交前请尽量：

1. 运行 `python -m pytest -q` 确保测试通过；
2. 新增功能时补充对应测试；
3. 代码风格与现有模块保持一致（中文注释/日志、类型标注、`from __future__ import annotations`）。

## 许可证

本项目基于 [MIT License](LICENSE) 开源。图标由项目作者设计并提供，随项目一同以 MIT 许可发布。
