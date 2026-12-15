# Deepin Computer Use 演进路线图（专注 Deepin OS V25 / Treeland，对齐并超越 macOS / Windows CUA）

本文档基于 Deepin OS V25（Treeland / `treeland-protocols`）实机验证与 DeepSeek Harness（`dsh` `0.3.0-rc.2`）原生集成实践，梳理已完成能力、真实差距与下一步演进规划。

**核心定位**：**「一核多壳 · 人机共存」**——专注于 Deepin OS V25 + Treeland 合成器，以纯 Python 原生协议驱动为统一内核（`deepin_computer_use`），对外同时输出 **MCP Server**、**DeepSeek Harness 原生 CUA 插件（`@penguy-up/dsh-cua-linux`）** 与 **`trycua/cua` 适配器** 三种形态；不硬拼 Wayland 架构禁止的“后台伪造鼠标”，而是以 **AT-SPI + RapidOCR 混合语义树** 与 **Headless 隔离虚拟桌面** 打造差异化护城河。

---

## 一、核心维度对比：Deepin 25 Treeland vs macOS / Windows CUA

| 维度 | 官方 macOS / Windows 能力 | 当前 `deepin-computer-use`（v1.6.0） | 当前状态与实机缺口 |
| :--- | :--- | :--- | :--- |
| **图像采集** | `ScreenCaptureKit` / WGC 后台单窗口采集 | 原生 `ext_image_copy_capture_v1`（SHM + `zwp_linux_dmabuf_v1` + `libgbm` 后台单窗抓帧，`grim -` 兜底） | **已追平**（注：Treeland 对最小化窗口暂停合成，需先 `show()` 或跑在 Headless 虚拟桌面） |
| **多屏 & HiDPI 坐标** | 原生逻辑 Point 坐标统一 | `zxdg_output_v1` + `treeland_output_manager_v2` 主屏识别 + `align_logical` 自动归一化 | **已追平** |
| **窗口与工作区** | `CGWindowList` / Win32 HWND | `treeland_foreign_toplevel_v3` + `ext_workspace_v1` + `treeland_compositor_action_v1`；`dsh_helper` 维护稳定 `win-<n>` 映射 | **基本追平**（缺口：目前每次短连接拉取窗口列表，且普通非最大化窗口全局 `(x, y)` 依赖 AT-SPI） |
| **无障碍树与语义控制** | AX / UIA 树 + `showDiff` + `invoke` + `setValue` + `selectText` | AT-SPI2 快照生命周期、`showDiff`、`invoke`、`setValue`、`selectText`；MCP 层另支持 RapidOCR + SoM + Grounding | **存在缺口**（实测 Chrome/Electron 等应用 AT-SPI 树常仅 1 行，且 RapidOCR 尚未接入 `dsh_helper`） |
| **输入注入与防撞车** | `CGEvent` / `SendInput` + `heldInputs` + `inputGap` 用户退让 | 持久化 `zwp_virtual_keyboard_v1`（含 `sendKeyEvent`）+ `ext_data_control_v1` + `/dev/uinput` + `heldInputs` 逆序释放 + Cursor/Focus Guard | **接近追平**（缺口：`treeland_active_notify_v1` 尚未接入 `dsh_helper` 的 `inputGap` 礼让机制；Wayland 不支持后台定向假鼠标） |
| **后台无打扰与隔离** | `CGVirtualDisplay` 虚拟副屏 | **Headless 虚拟桌面（`create_isolated_desktop`）+ `bwrap` 沙箱**（`socket_path`/`desktop_id` 全链路隔离） | **架构领先**（缺口：尚未在 `@penguy-up/dsh-cua-linux` 中暴露一键隔离模式） |
| **视觉反馈与投屏** | `dsh-cua-animations`（钴蓝边框/指针波纹）+ `dsh-app-cast` 投屏 | 暂未实现 Linux 原生覆盖层进程 | **待补齐** |

---

## 二、已落地里程碑（v1.0 – v1.6.0）

- **v1.0 – v1.4（底层协议与零抢占底座）** ✅
  - `ext_image_copy_capture_v1` SHM 全屏 + DMA-BUF 后台单窗抓帧、`zxdg_output_v1` 多屏 HiDPI 归一化。
  - 持久化 `zwp_virtual_keyboard_v1`、`ext_data_control_v1`、`/dev/uinput` 绝对坐标指针、AT-SPI 2.0 语义控制与 Cursor/Focus Guard。
  - `RapidOCR`（含 64-bit dHash 感知哈希缓存）+ `SoM` + 可插拔 Grounding（OmniParser v2 / UI-TARS）。
  - Headless 虚拟桌面（`treeland` / `labwc` / `sway` / `weston`）+ `bwrap` 沙箱、`DCU_HITL_MODE` 安全护栏、`DCU_AUDIT_LOG` 回放、`trycua/cua` 适配器与 `py3-none-any` 多架构分发。
- **v1.5.0（原生剪贴板、智能同步与批处理）** ✅
  - 新增 `get_clipboard` / `set_clipboard`、`wait_for_window`、`wait_for_screen_change`（dHash + `settle_ms`）与 `batch_actions`。
- **v1.6.0（DeepSeek Harness 原生 CUA 插件 `@penguy-up/dsh-cua-linux`）** ✅
  - 新增 [packages/dsh-cua-linux/](../packages/dsh-cua-linux/README.md) Cordis 插件与常驻 Python Helper（`deepin_computer_use.dsh_helper`），完整实现 `@deepseek-ai/dsh-cua` 的 25 个 CUA 方法、应用授权与 XDG 图标、AT-SPI2 快照 `showDiff` / `selectText`、`sendKeyEvent` 与 `heldInputs` 逆序自动释放，支持独立 `.tgz` Release 安装。

---

## 三、下一步演进规划（v1.7 → v1.8 → v2.0）

### 1. v1.7 · 补齐体验短板并实现核心能力反超（高优先级）
- **AT-SPI + RapidOCR 混合虚拟无障碍树**：在 `dsh_helper/accessibility.py` 中，当目标窗口 AT-SPI 节点过少（如 Electron/国产自绘应用 `< 5` 个节点）时，自动对后台窗口帧运行 RapidOCR，将文本/按钮合成为带 `elementId` 与精确 `bounds` 的虚拟节点，无缝打通 `getAccessibilityTree`、`showDiff` 与 `click(elementId)`。
- **接入 `treeland_active_notify_v1` 实现 `inputGap` 防撞车**：复用 `wayland/input_state.py`，在 `dsh_helper` 执行 `activate` / `click` / `drag` / `typeText` 前检测用户活动静默期，用户正在操作时礼让等待或返回 `USER_ACTIVE`。
- **常驻 Wayland Toplevel 监听**：在 `dsh_helper` 中维持单条常驻连接订阅 `treeland_foreign_toplevel_manager_v3` 事件，替代短连接轮询，实现毫秒级窗口枚举与准确 `WINDOW_CHANGED` 检测。

### 2. v1.8 · 视觉反馈体验层对齐
- **Linux 版 `dsh-cua-animator`**：基于 `zwlr_layer_shell_v1`（overlay 层 + 空 `wl_region` 鼠标穿透）实现轻量化覆盖层进程，接入 `dsh-cua-animations` 协议（`configure` / `point` / `settle` / `clear`），还原钴蓝窗口边框与虚拟指针点击波纹。
- **非最大化窗口全局坐标增强**：结合 AT-SPI 组件边界与合成器扩展，提升非全屏/非最大化窗口坐标映射精度。

### 3. v2.0 · 差异化超越与跨发行版扩展
- **DSH 原生 Headless 隔离模式**：在 `@penguy-up/dsh-cua-linux` 中支持 `isolatedDesktop: true`，将 Agent 操作的应用运行于后台 Headless Treeland 虚拟桌面中（彻底零打扰、无最小化/遮挡限制），并提供轻量预览视图。
- **泛 Wayland 桌面兼容**：在保持 Deepin / Treeland 为一等公民的前提下，逐步扩展对标准 `wlroots`（Sway / Hyprland / labwc）与 `xdg-desktop-portal`（GNOME / KDE）的兼容。
