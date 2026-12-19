# 演进路线图（Deepin OS V25 / 27 · Treeland）

面向任意 Agent 宿主的 **Deepin OS V25 / 27 + Treeland 原生 Computer Use 底座**——并列服务 **DSH 原生插件 `dsh-deepin-cua`** 与 **标准 MCP Server（Antigravity 等推荐）**，可选 `trycua/cua` 适配器。北极星、指标基线与负面清单见 [PROJECT_CHARTER.md](PROJECT_CHARTER.md)；在真机 E2E 看板建成前不宣称“已追平”。

## 一、核心维度现状（v1.8.5）

| 维度 | 官方 macOS / Windows | 当前实现 | 状态与关键缺口 |
| :--- | :--- | :--- | :--- |
| **图像采集** | ScreenCaptureKit / WGC 单窗采集 | 原生 `ext_image_copy_capture_v1`（SHM + DMA-BUF，`capture_screenshot_raw` 已优先走原生路径，`grim -` / DSR 兜底） | 通路已通；最小化无帧；性能/稳定性待 E2E 看板验证 |
| **多屏 & HiDPI** | 原生逻辑 Point 坐标 | `zxdg_output_v1` + `treeland_output_manager_v2` + `align_logical` | 通路已通；异构缩放待 E2E 回归 |
| **窗口与工作区** | `CGWindowList` / HWND | `WaylandSessionMonitor`（`treeland_foreign_toplevel_v3` / `wlr_v1`）+ `WINDOW_CHANGED` + 最小化防护/自动 `unminimize` | 通路已通；非最大化无全局 `(x,y)`；监视器未下沉至 MCP 壳 |
| **无障碍与语义** | AX / UIA + `invoke`/`setValue` | AT-SPI2 + `showDiff` + `selectText` + 稀疏树 OCR 虚拟节点（阶段方案）+ Qt/玲珑启动注入 | 主链路可用；Chrome/Electron 树极稀；密码框写入/动作待补拦 |
| **输入与防撞车** | CGEvent / SendInput + 退让 | `zwp_virtual_keyboard_v1` + `ext_data_control_v1` + `/dev/uinput` + `heldInputs` + `ext_idle_notifier_v1` v2 + `treeland_active_notify_v1` + `logind` 锁屏守卫 | 通路已通；`inputGapMs` 默认 `0`；护栏未下沉 MCP；`/dev/input` 待收缩 |
| **后台隔离并发** | CGVirtualDisplay | Headless 虚拟桌面 + `bwrap` 沙箱 | 雏形具备；Deepin 27 默认 headless `treeland` 无虚拟指针（需 `labwc`/`sway`）；未接入 DSH |
| **视觉反馈/投屏** | `dsh-cua-animations` / `app-cast` | 暂未实现 Linux 覆盖层 | 待补齐 |

## 二、已落地里程碑（v1.0 – v1.8.5）

- **v1.0 – v1.4**：`ext_image_copy_capture_v1`（SHM + DMA-BUF）、`zxdg_output_v1` HiDPI 归一化、持久化 `zwp_virtual_keyboard_v1` / `ext_data_control_v1` / `/dev/uinput`、AT-SPI 2.0、RapidOCR / SoM / Grounding、Headless 虚拟桌面 + `bwrap`、HITL/审计、`trycua/cua` 适配器。
- **v1.5.0**：原生剪贴板、`wait_for_window`、`wait_for_screen_change`（dHash + `settle_ms`）、`batch_actions`。
- **v1.6.0**：新增 DSH 原生插件 [packages/dsh-cua-linux/](../packages/dsh-cua-linux/README.md) 与常驻 `dsh_helper`（25 个公开方法、`showDiff`/`selectText`/`sendKeyEvent`/`heldInputs`）。
- **v1.7.0 – v1.7.1**：常驻 `WaylandSessionMonitor`、`inputGap` 与自激抑制、AT-SPI + RapidOCR 混合虚拟树、适配 `dsh 0.3.0-rc.3`。
- **v1.8.0 – v1.8.2**：适配 `dsh 0.3.0-rc.4`；AT-SPI 密码框读取脱敏；`(pid, start_time)` 指纹绑定；`protocol/dsh-helper.v1.json` 协议真源与五段耗时诊断；`findApps` 补 `displayName`；无 `python3-gi` CI 兜底；窗口坐标可信源与 `foregroundChanged`。
- **v1.8.3 – v1.8.4**：滚轮脉冲修复、双 Esc 急停（`input/kill_switch.py`）、方法级 Schema 与 `server.py` 拆解、`--bench` 与 CI 门禁、虚拟键盘 Shift 与尾字符修复、OCR 防脏读与单窗 SoM 护栏、Qt 无障碍启动注入；npm 包更名为无作用域 `dsh-deepin-cua`。
- **v1.8.5**：最小化窗口 `WINDOW_MINIMIZED` 全路径防护与 `focus_window` 自动 `unminimize`、跨连接稳定聚焦、Qt/玲珑（`ll-cli`）AT-SPI 启动注入；`capture_screenshot_raw()` 优先走原生 `ext_image_copy_capture_v1`；`WaylandSessionMonitor` 接入 `ext_idle_notifier_v1` v2；`sessionLocked` 接入 `org.freedesktop.login1` `LockedHint` 与 helper 壳 `SESSION_LOCKED` fail-closed 拦截；修复 `launchApp` 契约（补 `dispatched`/`foregroundChanged`）、幽灵应用 fail-closed 启动（含 `ll-cli run` 兜底）、`findApps`/`resolve_app` 本地化名称匹配与语义动作 `foregroundChanged` 采样。

## 三、下一步规划（指标与期限以 [PROJECT_CHARTER.md](PROJECT_CHARTER.md) §3 为准）

### 1. v1.9.0 · 隔离模式、覆盖层与 P0 安全闭环
- **状态语义真实化（S1 剩余项）**：`platform: "windows"` 与 `requestPermission` 随上游 `@deepseek-ai/dsh-cua` 合入 `linux` 枚举清零。
- **密码框全路径拦截与 HITL 加固（S2）**：补齐 helper `invoke`/`performAction`/`setValue` 与 MCP `set_element_value` 拦截；闭环 HITL 默认策略与宿主确认通道。
- **DSH Headless 隔离模式（G5）**：透出 `isolatedDesktop` / `isolatedDesktopBackend`，打通 `socket_path` 全链路并 Fail-Closed（注明需 `labwc`/`sway` 提供隔离指针）。
- **Linux `dsh-cua-animator`（G6）**：基于 `zwlr_layer_shell_v1` + `treeland_dde_shell_manager_v2` 实现穿透式钴蓝边框与点击波纹（避开密码框）。
- **Chromium / Electron 无障碍覆盖（G3）**：完善启动注入与指引，节点数 ≥100。

### 2. v1.10.0 · 护栏下沉、最小权限、真机 E2E 与 PyPI
- **护栏与监视下沉内核（S3）**：HITL、审计、急停、`inputGap`、held-input、锁屏/竞态守卫与 `WaylandSessionMonitor` 统一下沉，实现 DSH 插件 / Antigravity MCP / cua 适配器三壳对等。
- **急停与最小权限（S4）**：短期 udev 只放行 `uinput` 写并丢组；长期走 DDE 快捷键 D-Bus 或 `xdg-desktop-portal` `GlobalShortcuts`，移除 `/dev/input` 旁听（`treeland_shortcut_manager_v3` 已被 DDE 占用）。
- **遮挡 fail-closed / 审计与资源 / 观测性能（S5 / S6 / G2 / G4）**：`WINDOW_OBSCURED` 与真实 `onCurrentSpace`；审计默认开 + 哈希链、LRU/TTL 淘汰、`x-error-codes` 枚举；OCR ≤5s 且异步化。
- **真机 E2E 任务集与 PyPI（E1 / E3）**：建成 ≥20 任务看板（成功率唯一口径）并上架 PyPI。

### 3. v2.0 · Rust 原生内核跃迁（条件目标）
按 [PROJECT_CHARTER.md](PROJECT_CHARTER.md) §3.3，**三前提全满足才启动**：① 协议连续 2 版本无破坏性变更；② 第二维护者到位；③ 真机 E2E 任务集可作黑盒验收。

满足后以绞杀者模式新建 `core/`（`protocol` / `traits` / `atspi`（`zbus` 去 `python3-gi`）/ `wayland` & `input` / `cli` 单一二进制 `dcu`），并随 `dsh-deepin-cua` 分发预编译二进制（`xdg-desktop-portal` 仅作降级兜底后端，Treeland 北极星达标前不做泛 Linux 一等支持）。

---

版本命名、三端版本真源与发布流程见 [CONTRIBUTING.md](../CONTRIBUTING.md)。
