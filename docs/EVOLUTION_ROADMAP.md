# Deepin Computer Use 演进路线图（专注 Deepin OS V25 / Treeland，对齐并超越 macOS / Windows CUA）

本文档基于 Deepin OS V25（Treeland / `treeland-protocols`）实机验证与 DeepSeek Harness（`dsh` `0.3.0-rc.3`）原生集成实践，梳理已完成能力、真实差距与下一步演进规划。

**核心定位**：**「一核多壳 · 人机共存」**——专注于 Deepin OS V25 + Treeland 合成器，以纯 Python 原生协议驱动为统一内核（`deepin_computer_use`），对外同时输出 **MCP Server**、**DeepSeek Harness 原生 CUA 插件（`@penguy-up/dsh-cua-linux`）** 与 **`trycua/cua` 适配器** 三种形态；不硬拼 Wayland 架构禁止的“后台伪造鼠标”，而是以 **AT-SPI + RapidOCR 混合语义树** 与 **Headless 隔离虚拟桌面** 打造差异化护城河。

---

## 一、核心维度对比：Deepin 25 Treeland vs macOS / Windows CUA

| 维度 | 官方 macOS / Windows 能力 | 当前 `deepin-computer-use`（v1.7.1） | 当前状态与实机缺口 |
| :--- | :--- | :--- | :--- |
| **图像采集** | `ScreenCaptureKit` / WGC 后台单窗口采集 | 原生 `ext_image_copy_capture_v1`（SHM + `zwp_linux_dmabuf_v1` + `libgbm` 后台单窗抓帧，`grim -` 兜底） | **已追平**（注：Treeland 对最小化窗口暂停合成，需先 `show()` 或跑在 Headless 虚拟桌面） |
| **多屏 & HiDPI 坐标** | 原生逻辑 Point 坐标统一 | `zxdg_output_v1` + `treeland_output_manager_v2` 主屏识别 + `align_logical` 自动归一化 | **已追平** |
| **窗口与工作区** | `CGWindowList` / Win32 HWND | 常驻 `WaylandSessionMonitor`（`treeland_foreign_toplevel_v3` / `wlr_v1`）+ `identifier`/`handle_id` 稳定 `win-<n>` + `WINDOW_CHANGED` 校验 | **已追平**（缺口：普通非最大化窗口全局 `(x, y)` 仍依赖 AT-SPI） |
| **无障碍树与语义控制** | AX / UIA 树 + `showDiff` + `invoke` + `setValue` + `selectText` | AT-SPI2 快照生命周期、`showDiff`、`invoke`、`setValue`、`selectText` + 稀疏树自动 RapidOCR 虚拟节点（`VirtualOcrNode` + HiDPI 坐标换算） | **已追平并在自绘/Electron 场景补齐**（可选 `rapidocr-onnxruntime` 缺失时静默降级） |
| **输入注入与防撞车** | `CGEvent` / `SendInput` + `heldInputs` + `inputGap` 用户退让 | 持久化 `zwp_virtual_keyboard_v1`（`sendKeyEvent`）+ `ext_data_control_v1` + `/dev/uinput` + `heldInputs` 逆序释放 + `treeland_active_notify_v1` `inputGap` 防撞车与自激抑制 | **已追平**（注：Wayland 不支持后台定向假鼠标；`active_notify` 覆盖鼠标/滚轮/拖拽） |
| **后台无打扰与隔离** | `CGVirtualDisplay` 虚拟副屏 | **Headless 虚拟桌面（`create_isolated_desktop`）+ `bwrap` 沙箱**（`socket_path`/`desktop_id` 全链路隔离） | **架构领先**（缺口：尚未在 `@penguy-up/dsh-cua-linux` 中暴露一键隔离模式） |
| **视觉反馈与投屏** | `dsh-cua-animations`（钴蓝边框/指针波纹）+ `dsh-app-cast` 投屏 | 暂未实现 Linux 原生覆盖层进程 | **待补齐** |

---

## 二、已落地里程碑（v1.0 – v1.7.1）

- **v1.0 – v1.4（底层协议与零抢占底座）** ✅
  - `ext_image_copy_capture_v1` SHM 全屏 + DMA-BUF 后台单窗抓帧、`zxdg_output_v1` 多屏 HiDPI 归一化。
  - 持久化 `zwp_virtual_keyboard_v1`、`ext_data_control_v1`、`/dev/uinput` 绝对坐标指针、AT-SPI 2.0 语义控制与 Cursor/Focus Guard。
  - `RapidOCR`（含 64-bit dHash 感知哈希缓存）+ `SoM` + 可插拔 Grounding（OmniParser v2 / UI-TARS）。
  - Headless 虚拟桌面（`treeland` / `labwc` / `sway` / `weston`）+ `bwrap` 沙箱、`DCU_HITL_MODE` 安全护栏、`DCU_AUDIT_LOG` 回放、`trycua/cua` 适配器与 `py3-none-any` 多架构分发。
- **v1.5.0（原生剪贴板、智能同步与批处理）** ✅
  - 新增 `get_clipboard` / `set_clipboard`、`wait_for_window`、`wait_for_screen_change`（dHash + `settle_ms`）与 `batch_actions`。
- **v1.6.0（DeepSeek Harness 原生 CUA 插件 `@penguy-up/dsh-cua-linux`）** ✅
  - 新增 [packages/dsh-cua-linux/](../packages/dsh-cua-linux/README.md) Cordis 插件与常驻 Python Helper（`deepin_computer_use.dsh_helper`），完整实现 `@deepseek-ai/dsh-cua` 的 25 个 CUA 方法、应用授权与 XDG 图标、AT-SPI2 快照 `showDiff` / `selectText`、`sendKeyEvent` 与 `heldInputs` 逆序自动释放，支持独立 `.tgz` Release 安装。
- **v1.7.0（常驻 Wayland 监听、`inputGap` 防撞车与 RapidOCR 混合无障碍树）** ✅
  - **常驻 `WaylandSessionMonitor`**：单一长连接同时订阅 `treeland_foreign_toplevel_manager_v3`（含 `zwlr_foreign_toplevel_manager_v1` 降级）与 `treeland_active_notify_manager_v1`，配合 `identifier`/`handle_id` 稳定 `windowId` 映射、动态 `wl_output.name` 解析、断线指数退避重连及 `WINDOW_CHANGED` 校验。
  - **`inputGap` 防撞车与自激抑制**：`dsh_helper` 支持 `inputGapMs` / `userActivePolicy`（`wait` | `reject`）/ `inputGapWaitTimeoutMs`，并在指针注入前后设置抑制窗口过滤迟到去抖事件，避免连续操作自激。
  - **AT-SPI + RapidOCR 混合虚拟无障碍树**：当目标窗口未最小化且有效 AT-SPI 节点 `< 5` 个时，自动截取后台窗口帧运行 RapidOCR，按 HiDPI 比例换算为全局逻辑坐标的 `VirtualOcrNode`，无缝支持 `getState`、`showDiff`、`maxElements` 截断标记与 `click(elementId)`。
- **v1.7.1（`dsh v0.3.0-rc.3` 适配）** ✅
  - 新增 `engines.dsh`（`>=0.3.0-rc.2 <0.4.0-0`）官方兼容性声明并更新 `dshReleases`（支持 `0.3.0-rc.2` 与 `0.3.0-rc.3+`）；放宽 `@deepseek-ai/schemastery` peerDependencies 下界至 `>=3.18.0 <4.0.0` 以消除 `dsh-market` 宿主版本告警，并基于 `dsh 0.3.0-rc.3` 类型定义重新编译验证。

---

## 三、下一步演进规划（v1.8 → v2.0）

### 1. v1.8 · 视觉反馈体验层对齐
- **Linux 版 `dsh-cua-animator`**：基于 `zwlr_layer_shell_v1`（overlay 层 + 空 `wl_region` 鼠标穿透）实现轻量化覆盖层进程，接入 `dsh-cua-animations` 协议（`configure` / `point` / `settle` / `clear`），还原钴蓝窗口边框与虚拟指针点击波纹。
- **非最大化窗口全局坐标增强**：结合 AT-SPI 组件边界与合成器扩展，提升非全屏/非最大化窗口坐标映射精度。

### 2. v2.0 · Rust 单一原生内核跃迁与零依赖 `dsh plugin add`
以已定型的 v1.7 stdio NDJSON 协议与 148+ 单测为行为真源和黑盒验收标准，采用**绞杀者模式（Strangler Fig）**从 Python 探索期平滑跃迁至「Rust 单一原生内核 + 极薄多端外壳」：
- **新建 `core/`（Rust workspace）**：产出单一原生二进制 `dcu`（`dcu dsh-helper` / `dcu mcp` / `dcu animator` / `dcu doctor`），按 `wayland(treeland-protocols)` → `atspi(zbus)` → `input(uinput)` → `dcu dsh-helper` → `dcu animator` → `dcu mcp` 逐步替换。
- **纯 `dsh plugin add` 零依赖分发**：通过 GitHub Actions 自动产出 `linux-x64` / `linux-arm64` 预编译二进制并随 `@penguy-up/dsh-cua-linux` npm 包分发，普通 Deepin V25 用户无需安装 Python / `python3-gi` / `Pillow` / `evdev` 即可开箱即用；小众或未预编译架构仍可优雅回退至 Python 后端。
- **DSH 原生 Headless 隔离模式与泛 Wayland 兼容**：在 `@penguy-up/dsh-cua-linux` 中支持 `isolatedDesktop: true` 后台虚拟桌面运行（零打扰、无最小化限制），并在保持 Deepin / Treeland 为一等公民的前提下逐步扩展至标准 `wlroots`（Sway / Hyprland / labwc）与 `xdg-desktop-portal`（GNOME / KDE）。
