# TimeSeek 设计与实施计划

> 轻量 Windows 时间同步工具 —— 多源并发、多次重试、托盘常驻、开机自启、定时校时。

## 1. 背景与目标

Windows 自带的「Internet 时间」同步常常出现**一直转圈、最终超时失败**的问题，原因主要有：

1. **单源依赖**：默认只配置 `time.windows.com`，在国内网络环境下丢包/不可达概率高。
2. **超时过长**：`w32tm` 的单次探测等待时间长，失败后要等很久才返回错误。
3. **无自动重试**：一次失败就结束，不会尝试其它时间服务器。

TimeSeek 的目标：

- **多来源**：默认内置阿里云、腾讯云、国家授时中心 3 个国内公共 NTP 服务器，可自由添加其它来源、启用/禁用或删除。
- **多轮并发重试**：每轮同时查询所有启用的来源，全部失败才进入下一轮重试，单轮超时可控（默认约 2 秒）。
- **择优采用**：从成功的响应中选择往返延迟最低、层级（stratum）最优的结果来校准系统时间。
- **托盘常驻**：关闭窗口即隐藏到系统托盘，托盘菜单可快速同步、打开窗口、切换开机自启/定时同步、退出。
- **开机自启**：通过「任务计划程序（登录时触发、最高权限）」注册，开机后无需 UAC 弹窗即可自动校时；无管理员权限时回退到当前用户注册表 Run 项。
- **定时同步**：后台调度器按设定间隔（默认 30 分钟）自动同步。
- **可观测**：每次同步记录每个来源的耗时、延迟、偏差与失败原因，界面和日志文件均可查看。

## 2. 技术栈

| 领域 | 选型 | 说明 |
| --- | --- | --- |
| 语言 | Python 3.9+（开发环境 3.13） | 仅使用标准库实现协议与系统调用 |
| 托盘 | pystray + Pillow | 跨 Windows 托盘图标与菜单 |
| 界面 | tkinter / ttk | 标准库自带，体积小 |
| 系统调用 | ctypes（kernel32 / advapi32 / shell32） | 设置系统时间、提权、单实例、注册表 |
| 打包 | PyInstaller（单文件 + 图标） | 产出免安装 `TimeSeek.exe` |
| 测试 | pytest | 协议解析、同步引擎、配置、调度器单元测试 |
| CI | GitHub Actions | Windows 上跑测试并构建 exe 产物 |

## 3. 总体架构

```
                 ┌──────────────────────────────┐
                 │           app.py             │
                 │  CLI 入口 / 单实例 / 控制器    │
                 └───────┬───────────┬──────────┘
        ┌────────────────┤           ├─────────────────┐
        ▼                ▼           ▼                 ▼
   ┌─────────┐     ┌──────────┐  ┌─────────┐    ┌──────────┐
   │  gui.py │     │  tray.py │  │scheduler│    │autostart │
   │ tkinter │     │ pystray  │  │ 定时线程 │    │ 任务计划  │
   └────┬────┘     └────┬─────┘  └────┬────┘    └────┬─────┘
        │  事件队列/回调  │             │              │
        └───────────────┴──────┬──────┘              │
                               ▼                     ▼
                        ┌─────────────┐       ┌─────────────┐
                        │  syncer.py  │       │  timeutil   │
                        │ 多源多轮引擎 │       │ 设时间/提权  │
                        └──────┬──────┘       └─────────────┘
                               ▼
                        ┌─────────────┐       ┌─────────────┐
                        │  sntp.py    │       │ config.py   │
                        │ 纯 Python   │       │ JSON 配置    │
                        │ SNTP 客户端 │       │ paths / log │
                        └─────────────┘       └─────────────┘
```

### 目录结构（规划）

```
TimeSeek/
├─ timeseek/
│  ├─ __init__.py          # 版本号与项目元信息
│  ├─ __main__.py          # python -m timeseek 入口
│  ├─ app.py               # 应用控制器、单实例、CLI 分发
│  ├─ config.py            # 配置模型、校验、原子读写
│  ├─ sntp.py              # SNTP 请求构造 / 响应解析 / 查询
│  ├─ syncer.py            # 多源并发、多轮重试、择优
│  ├─ timeutil.py          # SetSystemTime、管理员检测、UAC 提权、格式化
│  ├─ autostart.py         # 任务计划 / 注册表 Run 开机自启
│  ├─ scheduler.py         # 后台定时同步线程
│  ├─ tray.py              # 托盘图标与菜单
│  ├─ gui.py               # tkinter 主窗口
│  ├─ icon.py              # 代码绘制图标（运行时兜底 + 生成 ico/png）
│  ├─ paths.py             # 数据目录、资源路径（兼容 PyInstaller）
│  └─ logging_setup.py     # 文件日志与界面日志桥接
├─ assets/                 # icon.ico / icon.png（由脚本生成并提交）
├─ scripts/                # make_icon.py / build.ps1
├─ tests/                  # pytest 单元测试
├─ docs/                   # PLAN.md、截图等
├─ .github/workflows/      # CI
├─ TimeSeek.spec           # PyInstaller 配置
├─ requirements.txt
├─ pyproject.toml
└─ README.md
```

## 4. 核心设计

### 4.1 SNTP 客户端（`sntp.py`，纯标准库）

- 请求包 48 字节：首字节 `0x1B`（LI=0, VN=3, Mode=3），Transmit Timestamp 填入本地发送时刻（NTP 纪元，1900-01-01 起算）。
- 响应校验：
  - 长度 ≥ 48，Mode = 4（server）；
  - Stratum 0 视为 Kiss-o'-Death，携带 4 字节 ASCII 原因（如 `RATE`、`DENY`）；
  - Stratum 16 或 LI = 3 视为服务器未同步；
  - Originate Timestamp（字节 24–31）必须与请求的 Transmit 字段逐字节一致，防止错包/伪造包。
- 时间计算：
  - `offset = ((T2 - T1) + (T3 - T4)) / 2`
  - `delay  = max(0, (T4 - T1) - (T3 - T2))`
  - T1、T4 取本机 `time.time()`，T2、T3 取服务器时间戳，按 32 位秒 + 32 位小数精确换算。
  - NTP 纪元回绕（2036 年）：在 era 0 / era 1 两个候选中选择与本地时钟最接近的一个。
- 网络：`getaddrinfo` 解析全部地址（兼容 IPv4/IPv6）依次尝试；使用 `connect` + `send`/`recv` 的 UDP socket，在 Windows 上能立即感知 ICMP 端口不可达；每次尝试受 `timeout` 限制。
- 错误统一包装为 `NtpError`，附带面向用户的中文原因。

### 4.2 多源多轮同步引擎（`syncer.py`）

配置项：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `sources` | 3 个国内公共 NTP（阿里云 / 腾讯云 / 国家授时中心） | 每项含 `host`、`port`（默认 123）、`enabled`，可自行添加 |
| `rounds` | 2 | 最大重试轮数（1–10） |
| `timeout` | 2.0 秒 | 单次请求超时（0.2–30） |
| `interval_minutes` | 30 | 定时同步间隔（1–1440） |
| `scheduled_enabled` | true | 是否启用定时同步 |
| `sync_on_start` | true | 启动后立即同步一次 |
| `minimize_to_tray` | true | 关闭主窗口时最小化到托盘 |
| `notify` | true | 后台/定时同步完成后发送托盘通知 |

同步算法：

1. 取所有 `enabled` 来源，进入第 1 轮。
2. 每轮对仍是「失败」状态的来源**并发**发起一次查询（每个查询运行在独立守护线程中，整轮等待上限 `timeout + 0.3s`，防止 DNS 解析卡死拖慢同步）。
3. 某个来源返回合法响应即记为成功；收到首个成功后只再等待约 0.25 秒的「收集窗口」用于汇聚其它快速响应，随后立即结束本轮，无需苦等不可达的来源。若本轮全部失败且轮数未用尽，仅对失败的来源进入下一轮重试；若用尽轮数仍无成功，则返回失败，并保留每个来源最后一次错误原因。
5. 择优：在成功结果中选 `delay` 最小者（延迟相同则 stratum 更小者优先），记录 `offset`、`delay`、`stratum`、`attempts`。
6. 计算目标时间：`target = time.time() + offset`。

同步结果数据结构：

- `SourceResult`：host、port、ok、offset、delay、stratum、error、attempts。
- `SyncOutcome`：success、best、results（与来源顺序一致）、rounds_used、elapsed、error。

`query_fn` 可注入，便于用假数据完整测试重试、择优、超时逻辑。

### 4.3 修改系统时间与提权（`timeutil.py`）

- `is_admin()`：`shell32.IsUserAnAdmin()`。
- `set_system_time(unix_ts)`：
  1. `OpenProcessToken` → `LookupPrivilegeValueW("SeSystemtimePrivilege")` → `AdjustTokenPrivileges` 启用权限；
  2. 将目标时间转为 UTC `SYSTEMTIME`（毫秒精度），调用 `kernel32.SetSystemTime`；
  3. 失败抛出 `TimeSetError`（附系统错误码与中文描述）。
- 非管理员运行：仍可完成「检测」流程，但不修改系统时间，界面提示「需要管理员权限」，并提供「以管理员身份重启」按钮（`ShellExecuteW("runas")`；退出前释放单实例锁）。
- 以管理员身份运行且非模拟模式时：同步成功即校准系统时间。

### 4.4 开机自启（`autostart.py`）

- 首选方案：Windows 任务计划程序
  - `schtasks /Create /F /TN TimeSeek /TR "\"<exe>\" --minimized" /SC ONLOGON /RL HIGHEST`
  - 登录时触发、最高权限运行，进入托盘且拥有校时权限，**无 UAC 弹窗**。
  - 仅在「用户登录」时触发（无需系统启动阶段，因为校时需要用户会话）。
- 回退方案（非管理员且用户拒绝对话框）：当前用户注册表
  `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 写入 `"<exe>" --minimized`。
- 启用/禁用时若涉及任务计划且当前非管理员，通过 `ShellExecuteExW("runas")` 启动
  `TimeSeek --autostart on|off` 辅助进程并等待其退出，然后重新读取真实状态。
- 状态查询以系统实际状态为准（任务是否存在 / Run 值是否存在），不依赖配置文件。

### 4.5 定时同步（`scheduler.py`）

- 一个守护线程 + `threading.Event` 唤醒机制：
  - 距上次同步（手动或自动）满 `interval_minutes` 后触发回调；
  - 修改间隔、手动同步完成、启停定时任务时调用 `reschedule()/reset()` 立即重算下一次时间；
  - `stop()` 可快速退出。
- 关闭「定时同步」或设为 0 时停止线程；应用退出时一并停止。

### 4.6 托盘（`tray.py`）

- 使用 Pillow 动态绘制时钟图标（蓝色圆盘 + 白色指针），运行时若 `assets` 缺失可即时生成。
- 菜单项：
  - `立即同步`
  - `打开主窗口`
  - 状态文本（禁用项）：上次同步时间/结果
  - `开机自启`（勾选）
  - `定时同步`（勾选）+ 间隔子菜单（15/30/60/120 分钟）
  - `退出`
- 菜单回调只投递事件/调用控制器，不直接操作 tkinter 控件；托盘菜单状态通过 `icon.update_menu()` 刷新。
- 后台同步完成时通过 `icon.notify` 发系统通知（可关闭）。

### 4.7 主窗口（`gui.py`）

- 顶部：标题 + 管理员状态徽标；实时本机时间（每 250ms 刷新）；当前状态（就绪 / 正在同步第 N 轮… / 成功 / 失败）。
- 结果卡片：上次同步结果摘要（偏移量、来源、延迟、完成时间）。
- 操作区：`立即同步`、`以管理员身份重启`（非管理员时显示/可点）。
- 时间源管理：`ttk.Treeview` 列表（地址、端口、启用、状态/延迟），按钮：添加、删除、启用/禁用、上移、下移、测试全部。双击可编辑。
- 同步设置：重试轮数、单次超时、定时同步开关与间隔、启动时同步开关、关闭到托盘开关、通知开关、模拟模式（只检测不修改时间，便于非管理员体验与调试）。
- 日志区：滚动文本，展示带时间戳的同步明细。
- 菜单栏：文件（打开配置目录、打开日志、退出）、帮助（关于）。
- 线程模型：
  - 主线程运行 tkinter `mainloop`；
  - 同步在工作线程执行，通过 `queue.Queue` 向 GUI 发送 `sync_started / progress / per-source / sync_finished / log` 事件；
  - GUI 每 100ms 轮询队列刷新界面与托盘菜单；
  - 关闭窗口（X）：默认隐藏到托盘并首次提示；托盘「退出」才真正退出。
- 窗口尺寸约 860×680，使用 `ttk` 主题与统一的边距/字体，支持最小尺寸。

### 4.8 应用控制器与入口（`app.py`）

命令行参数：

| 参数 | 作用 |
| --- | --- |
| （无） | 启动主窗口 + 托盘 |
| `--minimized` | 启动后直接隐藏到托盘（开机自启使用） |
| `--sync` | 无界面同步一次并退出（退出码 0 成功 / 1 失败），可配合任务计划 |
| `--dry-run` | 配合 `--sync`：只检测并打印结果，不修改系统时间 |
| `--autostart on\|off` | 创建/删除开机自启项（供提权辅助进程调用） |
| `--config PATH` | 使用指定配置文件路径 |
| `--version` | 打印版本 |

- 单实例：`CreateMutexW("Local\\TimeSeek.SingleInstance")`；已有实例时通过命名事件 `Local\\TimeSeek.ShowWindow` 通知其显示窗口后退出（`--sync`、`--autostart` 不参与单实例限制）。
- 启动流程：
  1. 加载配置（首次运行写入默认配置）与日志；
  2. 创建控制器、调度器、托盘、主窗口（按 `--minimized` 决定是否显示）；
  3. 启动单实例展示事件监听线程、调度器；
  4. 若 `sync_on_start` 则触发一次后台同步；
  5. 进入 tkinter 主循环，并轮询事件队列。
- 退出流程：停止调度器、移除托盘图标、释放单实例锁、`root.destroy()`。

### 4.9 配置与日志

- 配置路径：`%APPDATA%\TimeSeek\config.json`（`--config` 可覆盖）。
- 原子写入：先写 `.tmp` 再 `os.replace`；读取失败/字段非法时回退默认值并记录警告。
- 日志路径：`%APPDATA%\TimeSeek\logs\timeseek.log`，`RotatingFileHandler`（512 KB × 2）。
- 配置示例：

```json
{
  "version": 1,
  "sources": [
    {"host": "ntp.aliyun.com", "port": 123, "enabled": true},
    {"host": "ntp.tencent.com", "port": 123, "enabled": true}
  ],
  "rounds": 2,
  "timeout": 2.0,
  "interval_minutes": 30,
  "scheduled_enabled": true,
  "sync_on_start": true,
  "minimize_to_tray": true,
  "notify": true
}
```

### 4.10 打包与发布（PyInstaller）

- `scripts/make_icon.py` 生成 `assets/icon.ico`（多尺寸）与 `assets/icon.png`；生成结果入库。
- `TimeSeek.spec`：单文件、`windowed`（GUI 无控制台）或 `console + hide-console`
  以避免 GUI 启动时闪黑框——实施时根据 PyInstaller 6.x 的 `hide-console` 行为择一验证。
- 入口 `timeseek/__main__.py`，资源通过 `--add-data` 打入并在 `paths.resource_path` 中兼容 `sys._MEIPASS`。
- 构建脚本：`scripts/build.ps1`（安装依赖 → 生成图标 → `pyinstaller TimeSeek.spec`）。
- CI：push / PR 时运行测试；windows-latest 上构建 `TimeSeek.exe` 并上传 artifact；推送 `v*` 标签时创建 Release 并附带 exe。

## 5. 测试计划

- `tests/test_sntp.py`
  - 请求包格式（48 字节、首字节 0x1B、Transmit 字段非零）；
  - 构造响应包验证 offset/delay 计算（含人为偏移与延迟）；
  - KoD（stratum 0 + RATE）、未同步（LI=3 / stratum 16）、originate 不匹配、模式错误、短包均报错；
  - NTP 纪元转换：常规日期、2036 年后回绕、小数精度。
- `tests/test_syncer.py`（注入假 `query_fn`）
  - 首轮成功只尝试一次、选延迟最小者；
  - 首轮部分失败、部分成功 → 直接成功且不重试失败者；
  - 首轮全失败、次轮成功 → `attempts == 2`、`rounds_used == 2`，且第二轮只查询失败的来源；
  - 全部轮次失败 → 失败结果包含每个来源最后错误；
  - 卡死的查询被整轮超时截断（整轮耗时接近 `timeout + grace`）；
  - 无启用来源、非法偏移（NaN/inf）处理。
- `tests/test_config.py`：默认值、保存/读取往返、缺字段兼容、非法值纠正、增删去重。
- `tests/test_scheduler.py`：短间隔触发、重置延后、更新间隔、停止退出。
- `tests/test_timeutil.py`：偏移/时长格式化、SYSTEMTIME 转换（不改系统时间）。
- 手动/集成验证：本机真实查询默认来源；`--sync --dry-run` 输出；GUI 冒烟启动；构建 exe 并运行 `--version`、`--sync --dry-run`。

## 6. 实施步骤与提交规划（分步提交）

| # | 提交信息 | 内容 |
| --- | --- | --- |
| 1 | `chore: initialize repository with .gitignore and MIT license` | 仓库初始化 |
| 2 | `docs: add design and implementation plan` | 本文件 |
| 3 | `feat: add config, paths and logging foundation` | paths/config/logging + 配置测试 |
| 4 | `feat: implement pure-python SNTP client` | sntp.py + 协议测试 |
| 5 | `feat: add multi-source retry sync engine and time setting` | syncer.py/timeutil.py + 测试 |
| 6 | `feat: add autostart management and scheduled sync` | autostart.py/scheduler.py + 测试 |
| 7 | `feat: add tray icon, tkinter GUI and app controller` | icon/tray/gui/app/入口 |
| 8 | `build: add icon assets, PyInstaller spec and CI workflow` | 资源/打包/CI |
| 9 | `docs: add comprehensive README` | 中文 README（含使用、CLI、构建、FAQ） |
| 10 | 发布（可选） | 打标签 `v1.0.0` 并推送 |

完成定义（DoD）：

- [ ] 所有单元测试通过；
- [ ] 真实网络下 `--sync --dry-run` 能从多个来源得到一致偏移；
- [ ] 源码方式启动 GUI + 托盘正常，关闭窗口进入托盘，托盘可唤起窗口与退出；
- [ ] PyInstaller 构建的 exe 可运行 `--version`、`--sync --dry-run`，且 `--minimized` 启动后无控制台窗口；
- [ ] README、LICENSE、CI 就绪；
- [ ] 代码已分步提交并推送到 GitHub `GuLu-ch/TimeSeek`。

## 7. 风险与对策

| 风险 | 对策 |
| --- | --- |
| DNS 解析阻塞超过超时 | 每次查询放入守护线程，按整轮截止时间收集结果，超时即放弃 |
| 非管理员无法校时 | 界面明确提示 + 一键提权重启；开机自启优先用最高权限任务计划 |
| 关闭到托盘与「退出」混淆 | X 仅隐藏并首次提示；退出只走托盘/菜单，退出时清理托盘与单实例锁 |
| tkinter 跨线程崩溃 | 工作线程只投递队列事件，所有控件操作在主线程 `after` 轮询中执行 |
| pystray 与 tkinter 主循环冲突 | 托盘使用 `run_detached()`（独立线程），主线程专供 tkinter |
| 2036 年 NTP 时间戳回绕 | 解析时按本地时钟就近选择纪元 |
| 普通用户不信任公共 NTP | 默认来源公开透明、全部可编辑/禁用，配置保存在本地可审计的 JSON |

## 8. 实施记录与设计变更（v1.0 定型）

上面的章节是项目启动时的初始设计；实现过程中根据实际效果与反馈做了以下调整，最终以本节及源码为准：

1. **默认时间源精简为 3 个**：阿里云 `ntp.aliyun.com`、腾讯云 `ntp.tencent.com`、国家授时中心 `ntp.ntsc.ac.cn`，其它来源由用户按需添加。
2. **同步引擎增强**：
   - 每轮在收到首个成功响应后只再等待 0.35 秒「收集窗口」即结束，避免被不可达来源拖慢；未在窗口内返回的来源在界面中标记为「未等待（已有更快来源响应）」而非失败；
   - 新增 `probe_sources()`：每个来源只查询一次、等待全部返回或超时，用于「测试全部时间源」。
3. **界面技术栈从 tkinter / pystray / Pillow 迁移到 PySide6（Qt 6）+ QSystemTrayIcon**：
   - 原因：tkinter/ttk 难以实现圆角、现代控件与统一配色；Qt 自绘与 QSS 可以做到更克制的现代桌面外观；
   - 托盘与窗口共用一份图标与全局样式表，系统通知使用 `QSystemTrayIcon.showMessage`；
   - 运行时依赖仅剩 `PySide6-Essentials`；Pillow 仅在开发期用于图标生成脚本。
4. **配色重构为「中性灰」双主题**：
   - 移除了初版的深蓝渐变、霓虹蓝/青与装饰光晕（过于花哨）；
   - 深色主题：炭灰底（`#18191C` / `#121316`）、细分隔线、浅色胶囊主按钮、仅状态圆点/标题使用绿/琥珀/红/蓝；
   - 浅色主题：浅灰底（`#F8F9FB` / `#EEF0F3`）、白色卡片、浅灰描边、蓝色主按钮（参考常见后台设置面板的干净风格）；
   - 默认 `theme = "auto"` 跟随 Windows 深浅色设置，标题栏「浅色 / 深色」按钮可立即切换并写入配置。
5. **毛玻璃实现**：`win_effects.py` 在窗口显示后调用 `DwmSetWindowAttribute(hwnd, 38, 3)`（`DWMSBT_TRANSIENTWINDOW`，桌面亚克力）与 `DWMWA_WINDOW_CORNER_PREFERENCE = ROUND`，Windows 11 22H2+ 由 DWM 提供模糊、圆角与阴影；旧系统自动降级为自绘纯色圆角背景。
6. **图标**：使用项目作者提供的 PNG 图标，`scripts/make_icon.py` 生成 `assets/icon.png`（512px）与多尺寸 `assets/icon.ico`（16–256px）。窗口图标、任务栏图标、托盘图标与 exe 图标统一使用它，不再出现默认 Python 图标。
7. **窗口结构（`ui.py`）**：`600×640` 固定尺寸、无边框圆角窗口；标题栏（图标、标题、权限徽标、主题切换、最小化、关闭）+ 同步状态卡片（状态圆点、标题、时钟、摘要、主按钮、提权按钮、定时提示）+ 分段选项卡（时间源 / 设置）+ 底部日志入口。不使用独立的日志面板，日志写入文件并可通过「查看日志」直接打开。
8. **托盘右键菜单功能扩展**：立即同步、测试全部时间源、打开主窗口、状态行、开机自启、定时同步、同步间隔子菜单（15/30/60/120 分钟）、查看日志、打开数据目录、退出。
9. **系统通知规则**：校时成功始终通知；失败/未修改/模拟模式仅在不处于「窗口可见时的手动同步」时通知。
10. **完整日志**：
    - 日志文件 `%APPDATA%\TimeSeek\logs\timeseek.log`，UTF-8，含毫秒时间戳，文件级别 DEBUG，1 MB × 3 备份；
    - SNTP 层记录 DNS 解析结果、每个地址的尝试与超时、响应校验失败原因、offset/delay/stratum/rtt；
    - 同步层记录参数快照、每轮进度、成功/失败来源、择优过程；
    - 应用层记录校时前后时间、权限与 Win32 错误、设置/时间源变更、主题切换、通知发送、开机自启的 `schtasks` 命令与输出、UAC 提权结果、窗口隐藏/恢复与退出。
11. **模块变化**：移除 `gui.py`（tkinter）；新增 `ui.py`、`themes.py`、`win_effects.py`、`single_instance.py`、`icon.py`（改为加载静态图标）；`tray.py` 改为 Qt 实现；`app.py` 增加 Qt 事件循环、事件泵（`QTimer` 80 ms）与主题、命令分发。
12. **测试**：pytest 共 330 项（其中 3 项真实网络集成测试默认跳过），新增 Qt 控件与主窗口逻辑测试（`offscreen` 平台插件）、主题测试、单实例测试、应用控制器与 CLI 测试、启动自启流程测试、DWM 辅助函数测试。
13. **打包**：`TimeSeek.spec` 产出单文件 `dist\TimeSeek.exe`（约 35 MB），`console=True` + `hide_console="hide-early"`（命令行可用且 GUI 无黑框），嵌入图标与版本信息；对 Anaconda 环境自动补充 `ffi.dll` / `libexpat.dll`；CI 在 windows-latest 上运行测试、打包并上传产物，推送 `v*` 标签时自动创建 Release 并附带 exe。
14. **界面与托盘菜单精简（v1.0.1）**：
    - 主窗口缩小为 488×500：首页只保留大号时钟、「立即同步」、一行自动同步入口和时间源列表；设置独立成页（齿轮进入，左上角返回），按「自动同步 / 同步选项 / 开机自启」分组，顶部去除分段选项卡；
    - 时间源列表改为「服务器 / 延迟 / 偏差」三列，每行「…」弹出编辑 / 启用禁用 / 删除；状态行只显示「时间已校准 / 未校准 / 仅检测 / 同步失败」与一行摘要，完整信息放在悬停提示中；
    - 自动同步提供「按间隔」与「每天定时」两种模式，后者使用 `QTimeEdit` 时间组件；**每天定时目前仅为界面预览，暂未接入调度**（选中时「应用设置」不可用并给出提示）；
    - 托盘右键菜单重构为「TimeSeek · 状态」标题 + 立即同步 / 打开主窗口 / 自动同步 / 同步计划 ▸（预设与自定义）/ 开机自启 / 工具 ▸ / 退出，全部带线性图标（Segoe MDL2 Assets），每次弹出时刷新状态；
    - 主题切换改为标题栏图标按钮；浅色主题关闭状态的开关、弱化文字对比度已调整；焦点状态（Tab 键）可见。

15. **自动同步双模式与日志按天分文件**：
    - 默认值调整为最多 3 轮、超时 3 秒、按间隔 120 分钟；
    - 自动同步改为互斥的两种模式：`interval`（按间隔）与 `daily`（每天定时，`daily_times` 为多个 `HH:MM` 时刻，类似闹钟）；调度器 `SyncScheduler` 新增 `set_daily_times()` 与 `seconds_until_next_daily()`，每天定时模式下按「下一个时刻」触发，错过不补；没有任何时刻时回退按间隔；
    - 设置页的每天定时提供「添加时刻（时间选择器）+ 时刻列表（可删除）」，数字/时间输入框改为自定义上下箭头的 `SpinField`，替代系统默认难以辨认的小箭头；窗口高度随设置页内容自适应；
    - 主页「下次自动同步」提示按模式显示「今天 09:00」或「约 N 分钟后」，关闭时显示「自动同步已关闭」；
    - 托盘右键菜单精简为：立即同步、打开主窗口、开机自启、退出；
    - 日志改为按天分文件 `timeseek-YYYY-MM-DD.log`，`DailyFileHandler` 跨天自动切换，启动与跨天时自动清理 30 天前的旧日志。

16. **细节优化**：
    - 配置版本升为 2：读取旧版配置时，仅把仍为旧默认值的 `rounds=2`、`timeout=2.0`、`interval_minutes=30` 自动升级为 `3 / 3.0 / 120`，自定义值保留；
    - 每天定时的时刻列表改为固定高度（约两条）的滚动区，最多 16 个；窗口高度在构建时一次算定，添加/删除时刻、切换按间隔或主页都不再改变窗口尺寸；
    - 去掉「从上次同步完成时开始计时」「尚未添加时刻…」「请至少添加一个时刻…」等说明性文字与占位提示；
    - 普通权限且未开启模拟模式时，点击「立即同步」先弹窗提示「需要管理员权限」，可直接选择「以管理员身份运行」提权重启；取消则不做任何操作；管理员或模拟模式下直接开始同步。
17. **关于页面重做（v1.1.1）**：
    - 版本号来源统一为 `timeseek.__version__`（同步更新 exe 版本资源）；关于页醒目显示 `TimeSeek  v1.1.1`；
    - 移除日志目录、数据目录、配置文件三行路径信息，新增「作者：Gulu（GitHub：GuLu-ch）」。

18. **界面细节再优化（v1.1.2）**：
    - 主页时间区更紧凑（时钟 33px、间距收紧），时间源列表固定 5 行高度（表头 28 + 5×39），超出滚动；
    - 设置页不再用 QStackedWidget 固定为两页最大高度：按间隔 / 每天定时仅显示当前模式的控件，窗口高度按当前页面分别贴合（主页约 508、按间隔约 515、每天定时约 601），按间隔模式不再有大片空白；
    - 非管理员点击「立即同步」的弹窗改为「取消」/「以管理员身份启动」两个选项；
    - 托盘「开机自启」开启时左侧显示绿色对勾图标、文字为「开机自启（已开启）」（QSS indicator 图片在菜单中不生效，改用图标 + 文本方案）。

19. **细节修复（v1.1.3）**：
    - 修复 `ask_confirm()` 缺少 `cancel_text` 参数导致非管理员点击「立即同步」时抛 `TypeError`、弹窗不出现的问题，并新增走真实 `ask_confirm` 路径的回归测试；
    - 时间源「…」菜单项改为「编辑」「禁用（启用）」「删除」；
    - 每天定时时刻的删除按钮改为 × 图标，点击后先弹窗确认再删除；
    - 优化 Tooltip 样式（内边距 6×10、12px 字号、圆角 7px）。

20. **稳定性增强：HTTP 时间兜底 + Windows 时间服务一键修复（v1.2.0）**：
    - 新增 `http_time.py`：`query_http_time()` 通过 HTTPS HEAD 请求的 `Date` 头估算偏差（以请求往返中间时刻近似本机时间）；`sync_time()` 在 `http_fallback` 开启且所有轮次失败后，依次尝试百度 / 阿里云 / 腾讯 / 微软站点，首个成功即作为低精度结果返回（`SourceResult.low_precision=True`，`display()` 标注「HTTP 兜底」）；界面、通知与日志均标注兜底来源；
    - 新增 `w32time.py`：`read_status()` 解析 `sc query/qc` 与注册表（Type、NtpServer、MaxPos/NegPhaseCorrection、域成员身份），`issues` 给出可读问题；`repair()` 依次执行注册、自动启动、配置 `manualpeerlist` 与 86400 秒校正阈值、重启服务、`/resync /force`，并返回逐步报告；
    - 应用层：`Application.refresh_w32time_status()`（后台线程）、`request_repair_w32time()`（管理员直接执行，否则通过 `--repair-w32time` 提权辅助进程），事件 `w32time_status / w32time_busy / w32time_repaired`；设置页新增「Windows 时间服务」卡片（状态、问题提示、一键修复按钮）与「NTP 全部失败时使用网络时间兜底」开关；
    - 配置新增 `http_fallback`（默认开启）。
