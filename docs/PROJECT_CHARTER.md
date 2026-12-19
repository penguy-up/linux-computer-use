# 项目宪章：背景、需求、目标与负面清单

> 仓库：`github.com/penguy-up/linux-computer-use` · 许可：Apache-2.0 · 当前版本：`v1.9.0-rc1`（预发布；最近正式发布 v1.8.4） · 维护：2026-09-14 起单人维护
> 本文是“为什么做、做什么、不做什么、怎么衡量”的单一真源。实测数字均附环境与日期；未测量的指标如实写“未测量”。

## 0. 文档分工与更新规则

| 文档 | 职责 |
| --- | --- |
| [README.md](../README.md) | 功能介绍与快速上手 |
| [EVOLUTION_ROADMAP.md](EVOLUTION_ROADMAP.md) | 版本里程碑与规划 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 分层、协议、Treeland 能力矩阵与架构缺口 |
| [SECURITY.md](SECURITY.md) | 威胁模型、权限清单、护栏现状与已知限制 |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | 开发环境、测试、提交与发布规范 |
| [CUA_ADAPTER.md](CUA_ADAPTER.md) | `trycua/cua` 适配器说明 |
| [E2E_TEST_PLAN.md](E2E_TEST_PLAN.md) | 真机 E2E 任务集：分层承载、口径、任务表、看板与门禁 |

- 变更第 3 节（目标）或第 4 节（负面清单）必须在 PR 描述中说明理由。
- 指标数字必须附测量环境与日期；未测量写“未测量”，不得用经验值冒充基线。

## 1. 背景与现状

- **Wayland 终结了 X11 旧栈**：XTest、全局坐标直换与 `xdotool` 建立在“客户端可见并操纵整个会话”之上；Wayland 合成器隔离是特性而非缺陷，但让 Linux 失去了传统 CUA 底座。
- **平台空白**：macOS（AX / ScreenCaptureKit / CGEvent）与 Windows（UIA / WGC / SendInput）均有成熟栈与官方 DSH provider；Linux 缺少等价的原生 Wayland 运行时。
- **切入点**：Deepin OS V25 / 27（Treeland 合成器）。实测机：Deepin 27（内核 6.18，Treeland，eDP-1 `1706x1066@1.5x`）。
- **接入定位**：面向任意 Agent 宿主的 **Deepin/Treeland 原生 Computer Use 底座**，架构采用「一核多壳 · 人机共存」。**DSH 原生插件 `dsh-deepin-cua`**（DeepSeek Harness 推荐）与 **标准 MCP Server `deepin-computer-use`**（Antigravity App 等通用客户端推荐）并列主力；`trycua/cua` 适配器为可选生态桥接。

Treeland 四条硬约束与应对：

| 硬约束 | 应对 |
| --- | --- |
| 普通窗口无全局坐标 | AT-SPI frame 相对坐标 + `boundsSource` 可信分级 + `WINDOW_CHANGED` 校验 |
| 最小化窗口无合成帧 | 返回 `WINDOW_MINIMIZED` 拒绝；需 `show()` 或隔离桌面 |
| 禁止后台注入指针 | 宿主指针只走 `/dev/uinput`（未暴露 `zwp_virtual_pointer`）；语义动作走 AT-SPI |
| AT-SPI 依赖工具链开启 | 启动注入 `QT_LINUX_ACCESSIBILITY_ALWAYS_ON` / `QT_ACCESSIBILITY`；稀疏树（<5 节点）用 OCR 虚拟节点兜底 |

**现状摘要（v1.8.5）**：Python 内核约 15.7k 行、DSH TS 插件 291 行、测试约 7.2k 行（211 个离线单测通过，另 2 个 integration 默认排除）。npm 随版本发布 `dsh-deepin-cua`；Python 包暂经 git 安装；CI 仅 `ubuntu-latest`（无 `gi`、无合成器）。主要债项见 [SECURITY.md](SECURITY.md) §6 与 [ARCHITECTURE.md](ARCHITECTURE.md) §7（核心包括：三壳护栏不对等、`inputGap` 默认 `0`、密码框写入/动作未全拦、`platform: "windows"` 上游兼容伪装、`/dev/input` 旁听面过宽、无真机 E2E 看板）。

## 2. 需求

> 优先级：观测与动作是核心闭环；安全与人机共存不得被功能需求覆盖；接入与分发决定触达面。

| 维度 | 核心功能需求 | 关键非功能约束 |
| --- | --- | --- |
| **观测**（看得见） | 窗口枚举与真实状态、屏幕/窗口截图、AT-SPI 语义树、稀疏树兜底 | 交互级观测数百 ms 内；重观测异步不阻塞动作；失败显式报错，禁止臆造或过期坐标 |
| **动作**（摸得着） | 语义动作优先（`invoke`/`setValue`/`selectText`/`pressKey`）、坐标与键盘兜底、窗口激活/恢复 | 语义动作不走截图（ms 级）；坐标动作前须校验新鲜度；禁止静默失败 |
| **人机共存**（不撞车） | 用户输入优先、held-input 自动释放、双 Esc 急停、窗口竞态守卫 | 语义动作不抢焦点/不动指针；急停响应目标 ≤200 ms（当前未测量） |
| **安全**（不出事） | 状态/权限/锁屏真实化、fail-closed、不可关闭且带哈希链审计、最小权限、高危 HITL 有效 | 护栏在内核统一实现、三壳一致；不静默提权、不绕过拒绝 |
| **接入**（接得上） | 统一内核并列服务 DSH 插件与 Antigravity MCP（可选 trycua）、协议真源 `protocol/dsh-helper.v1.json` | 三端版本一致（CI 校验）；MCP 工具数严格受控（≤47） |
| **分发**（装得上） | npm `dsh-deepin-cua`、GitHub Releases（wheel + tgz）、git / 后续 PyPI | 声明全部系统依赖；常规单测全离线 |

## 3. 目标与指标基线

**北极星**：在 Deepin/Treeland 上为任意 Agent 宿主（当前主力服务 DSH 原生插件与 Antigravity MCP）提供 macOS/Windows 级可靠性、速度与安全的桌面操控底座，并在三个**长期能力维度**上反超：
1. **后台彻底隔离并发**：不与人争抢物理桌面与键鼠；
2. **低打扰人机共存**：不抢焦点、不劫持输入、随时无损接管；
3. **开源桌面与合成器级协同演进**：贴合 Treeland 原生协议并推动上游演进。

**①②的达成手段是③**：两者本质是**合成器能力诉求**（见 §3.4 上游能力需求清单）。宿主 Treeland 未暴露受控虚拟指针与虚拟输出之前，`/dev/uinput` 与旁路 headless 合成器（`labwc`/`sway`）仅作**阶段性桥接**；桥接之上不再扩展超出桥接所需的用户态补偿，新增补偿须先在 §3.4 登记对应上游需求。

> Headless 虚拟桌面、AT-SPI、RapidOCR 混合树是 **v1.x 阶段性技术路径**，不是北极星本身；后续随多模态定位与协议演进持续迭代。

基线环境：**Deepin 27 / 内核 6.18 / Treeland / eDP-1 `1706x1066@1.5x`**，日期 **2026-12-19**。

### 3.1 体验与共存目标

| ID | 目标 | 指标 | 基线（2026-12-19） | 目标值 | 期限 |
| --- | --- | --- | --- | --- | --- |
| G1 | 交互观测提速 | 全屏截图延迟（原生 `ext_image_copy_capture_v1`） | `--bench` PNG: p50 225.09 / p95 234.13 ms；`raw_jpeg80`: p50 57.52 / p95 68.94 ms；MCP `jpeg`: p50 118.16 / p95 120.62 ms | 保持 PNG p50 ≤250 ms、JPEG p50 ≤150 ms | v1.10 |
| G2 | 重观测不阻塞 | 全屏 OCR（降采样 1280） | p50 11,204 ms | p50 ≤5,000 ms 且异步化 | v1.10 |
| G3 | 语义树覆盖 | 按应用 AT-SPI 节点数（depth 10，上限 600） | Chrome 3 / antigravity 2 / dde-file-manager 116 / deepin-terminal 120 / wechat 86 / clash-verge 132 / TelegramDesktop 600 | 会话级默认开启（§3.4 U4）+ 启动注入生效，Agent 拉起的 Chrome/Electron ≥100；其余不低于基线；用户已运行的应用无语义路径，登记为已知缺口 | v1.9 |
| G4 | 窗口枚举保持 | `list_windows` 延迟（`--bench`） | p50 5.05 / p95 9.20 ms | p95 ≤50 ms | v1.10 |
| G5 | 后台隔离并发 | 隔离模式下观测+动作闭环 | 未测量（Deepin 27 默认 headless `treeland` 无 `zwlr_virtual_pointer_manager_v1`，当前需 `labwc`/`sway`） | 桥接态：DSH 透出 isolatedDesktop，跑通标准任务集并显式化后端依赖（labwc/sway）；旁路合成器不再加投，目标态见 §3.4 U2 | v1.9 |
| G6 | 操作可视化 | Linux animator | 无 | 基于 `zwlr_layer_shell_v1` + `treeland_dde_shell_manager_v2` 落地（避开密码框） | v1.11 |

### 3.2 安全目标

| ID | 目标 | 基线（2026-12-19） | 目标值 | 期限 |
| --- | --- | --- | --- | --- |
| S1 | 状态语义真实化 | `sessionLocked` 已接入 `org.freedesktop.login1` `LockedHint`（helper fail-closed）；余 `requestPermission` 恒 `granted`、`permissionStatus` 伪装 `platform: "windows"` | 剩余伪装随上游 `@deepseek-ai/dsh-cua` 合入 `linux` 枚举清零 | v1.9（随上游） |
| S2 | 密码框全路径拦截与 HITL 加固 | helper `invoke`/`performAction`/`setValue` 与 MCP `set_element_value` 未拦密码框；HITL 默认 `off` 且可自确认 | 全路径拦截密码框读写/触发；安全默认翻转：HITL 默认 confirm、审计默认开、DCU_INPUT_GAP_MS 默认 300 ms；宿主人机确认通道闭环 | v1.9 |
| S3 | 合核：MCP 壳退化为 helper 协议翻译层 | helper 无 HITL/审计；MCP 无急停/inputGap/held-input/锁屏/竞态守卫；常驻 `WaylandSessionMonitor` 仅服务 helper | MCP server 经 protocol/dsh-helper.v1.json 调用内核，与 DSH 插件共用同一动作/观测管线与护栏；三份窗口逻辑归一；MCP 工具数向 helper 公开 method 数收敛；E1 扩展到 MCP 回归；三壳对等验收 | v1.10 |
| S4 | 急停与最小权限 | `sg input` 可读全部 `/dev/input`；`treeland_shortcut_manager_v3` 已被 DDE 独占（`occupied`）；活动感知已接 `ext_idle_notifier_v1` v2 + `treeland_active_notify_v1`（`inputGap` 默认 `0`） | **两阶段去 `sg input`**：短期 udev 只放行 `uinput` 写并丢组，长期走 DDE 快捷键 D-Bus 或 `xdg-desktop-portal` `GlobalShortcuts`（急停 §3.4 U3；指针目标态 §3.4 U1） | v1.10 |
| S5 | 遮挡 Fail-closed | 无 `WINDOW_OBSCURED`；`onCurrentSpace` 硬编码 `True` | 遮挡显式化并 fail-closed；`onCurrentSpace` 真实化 | v1.10 |
| S6 | 审计、资源与错误码 | 审计可关无哈希链；helper 内存无淘汰；错误码无枚举 | 审计哈希链（默认开已随 S2 于 v1.9 落地）；LRU/TTL 淘汰；schema 固化 `x-error-codes` | v1.10 |

> 残余风险：像素层密码框遮蔽、stdio 同用户无调用方鉴权已登记于 [SECURITY.md](SECURITY.md) §6（限制 7、8），暂不阻塞 v1.9/v1.10。

### 3.3 生态与条件目标

| ID | 目标 | 基线 | 目标值 | 期限 |
| --- | --- | --- | --- | --- |
| E1 | 真机 E2E 任务集 | 0（任务成功率/打扰次数/急停耗时均未测量） | ≥20 任务 + 看板；成功率目标 ≥90%、急停 ≤200 ms | v1.9 |
| E2 | 版本与发布一致 | CI 校验；npm 已发 1.8.4 | 持续保持，wheel + tgz 齐全 | 持续 |
| E3 | PyPI 上架 | 仅 git 安装 | PyPI 可 `pip install` | v1.10 |
| E4 | 第二维护者 | 1 人 | ≥2 人（含完整评审权限） | v2 前置 |

**v2.0 Rust 内核条件目标**：须同时满足 ① `protocol/dsh-helper.v1.json` 连续 2 版本无破坏性变更；② 第二维护者到位（E4）；③ 真机 E2E 任务集可作黑盒验收（E1）。未满足前不启动重写。

**度量纪律**：全局 AT-SPI 树（depth 4）基线 p50 184.85 / p95 206.84 ms（目标 ≤500 ms，`--bench`）。成功率、打扰次数、急停耗时在 E1 建成前一律写“未测量”；macOS 对比仅作方向参考，不进入基线。

### 3.4 上游能力需求清单（北极星①②的目标态）

> 北极星①②本质是合成器/上游能力诉求；下表是桥接态的退出条件，也是工程原则 8（上游化优先于 workaround）的登记簿。每版复审；新增任何用户态补偿须先在此登记对应行。

| ID | 上游需求 | 服务维度 | 当前桥接（v1.x） | 目标落点 | 提出期限 |
| --- | --- | --- | --- | --- | --- |
| U1 | Treeland 一次性授权、持 token 的虚拟指针协议 | ② 低打扰共存 | `/dev/uinput` + `input` 组；`inputGap` / `restore_cursor` / `restore_focus` 用户态补偿 | Treeland 暴露 `zwp_virtual_pointer_v1`（或 treeland 原生等价）+ 一次性授权 / 持久 token | v1.10 |
| U2 | Treeland 虚拟输出 + 每输出虚拟指针 | ① 隔离并发 | headless `labwc`/`sway` 旁路合成器 + `bwrap` | 虚拟 output 走 `ext_image_copy_capture` 直采，应用保留会话 D-Bus | v1.10 |
| U3 | 非独占全局快捷键观察者（Treeland 或 DDE） | ② 急停（S4） | `/dev/input` evdev 旁听 | `treeland_shortcut_manager_v3` 非独占模式 / `org.deepin.dde.Keybinding1` / portal `GlobalShortcuts` | v1.10 |
| U4 | Chromium/Electron 会话级无障碍默认开启 | 观测（G3） | Qt 启动注入 + RapidOCR 兜底 | DDE 会话默认 `ACCESSIBILITY_ENABLED=1`（或等价 a11y 总线默认启用） | v1.9 |
| U5 | `@deepseek-ai/dsh-cua` 增 `linux` 平台枚举与真实权限语义 | S1 | `platform: "windows"` 伪装、`requestPermission` 恒 `granted` | 上游 PR 合入 | v1.9 |

## 4. 负面清单

1. **不伪装能力、权限或锁屏语义** — 假状态导致误判与不可归因 | 永不。
2. **不绕过合成器安全模型**（无后台假指针、不独占全局快捷键；`treeland_shortcut_manager_v3` 已被 DDE 占用；`/dev/uinput` 为宿主未暴露虚拟指针期间的已登记桥接，目标态见 §3.4 U1） — 押注漏洞会随上游碎裂 | 官方暴露非独占受控接口时按语义接入。
3. **不把 X11 当一等公民** — 维护第二套护栏真源成本过高 | X11 重为 Deepin 默认时。
4. **不在 Treeland 达标前做泛 Linux 合成器一等支持** — 单合成器问题未解时摊开必平庸 | Treeland E2E 连续达标后。
5. **不现在做 Rust 重写** — 协议未稳、单人维护、无黑盒验收 | 3.3 节三前提全满足时。
6. **不净增 MCP 工具数** — 47 个已超 agent 可靠选择上限 | 严格 ≤47（净增 ≤0）；S3 合核后以 helper 公开 method 数为上限继续收敛。
7. **不在壳上长护栏，也不维护第二条动作/观测管线** — 必致三壳不对等 | 永不；MCP 壳只做 `dsh-helper.v1.json` 翻译（S3 合核）。
8. **不读用户输入内容** — 旁听仅服务双 Esc 急停 | S4 两阶段迁移后彻底移除旁听，永不回头。
9. **不做浏览器自动化引擎**（`browser: false`） — 复用专用浏览器工具栈 | 最多考虑“打开 URL”级桥接。
10. **不做通用 OCR / 视觉平台** — OCR 仅作 UI 理解兜底 | 永不；不训练模型，不默认依赖云。
11. **不承诺最小化窗口截图或后台指针** — 物理边界而非 bug | 合成器提供离屏帧或受控接口时重评。
12. **不宣称未经实测的“追平”** — 拒绝空头支票 | 真机 E2E 看板给出同口径数据后。
13. **不做 Windows / macOS 支持** — 已有官方 DSH provider | 除非上游邀请且第二维护者到位。
14. **不以用户态补偿替代合成器能力诉求** — `/dev/uinput`、旁路合成器与各项 restore/gap 补偿都是桥接，不是终态 | 桥接态期间：新增补偿须先在 §3.4 登记对应上游需求。

## 5. 工程原则

1. **物理定律与 Treeland 原生优先**：优先贴合原生协议（如 `ext_image_copy_capture_v1`、`ext_idle_notifier_v1`）而非 CLI 绕路；最小化窗口诚实返回 `WINDOW_MINIMIZED`。
2. **语义优先、坐标兜底**：AT-SPI 能做的不动指针、不抢焦点。
3. **人机共存**：用户输入永远优先，held-input 绝不悬挂。
4. **一核多壳**：护栏长在内核，壳保持薄；MCP 壳不做第二套动作/观测实现。
5. **协议即真源**：行为以 `protocol/dsh-helper.v1.json` 为准，三端一致性测试守门。
6. **Fail-closed**：不确定状态拒绝而非猜测（`WINDOW_CHANGED`、`WINDOW_OBSCURED`）。
7. **可证伪**：每个“追平/反超”都必须有同口径数据与测试。
8. **上游化优先于 workaround**：能推上游修的根因（如无障碍默认开关、枚举支持）绝不永久本地绕；每个 workaround 对应 §3.4 一条上游需求。
