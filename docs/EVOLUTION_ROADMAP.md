# Deepin Computer Use 演进路线图（专注 Deepin OS V25 / Treeland，对标 macOS Computer Use）

本文档基于 Deepin OS V25（Treeland 0.12.4 / `treeland-protocols 0.9.1`）实机验证，对标 macOS Computer Use 方案（`ScreenCaptureKit` + `AXUIElement` + `CGEvent` + `CGVirtualDisplay`），梳理已完成能力、当前差距与后续演进方向。

**核心定位**：本项目**专注于 Deepin OS V25 + Treeland 合成器**，只将极薄的 Treeland 原生协议驱动保持自研，上层评测、沙箱、专用视觉模型与 Agent 编排优先复用成熟开源生态（不重复造轮子）。

---

## 一、核心维度对比：macOS Computer Use vs 当前项目

| 维度 | macOS Computer Use | 当前 `deepin-computer-use`（Treeland 0.12.4） | 当前状态 |
| :--- | :--- | :--- | :--- |
| **图像采集** | `ScreenCaptureKit`（GPU 加速、支持**按窗口独立截屏**，窗口被遮挡也能抓） | 原生 `ext_image_copy_capture_v1`：SHM 输出全屏捕获 + **`zwp_linux_dmabuf_v1` + `libgbm` 后台单窗抓帧**（`grim -` 兜底） | **已追平** |
| **多屏 & HiDPI 坐标** | 原生逻辑 Point 坐标统一 | `zxdg_output_v1` + `treeland_output_manager_v2` 主屏识别 + `align_logical` 自动归一化 | **已追平** |
| **窗口与工作区** | `CGWindowList` / 私有 Spaces API（受限） | `treeland_foreign_toplevel_v3`（PID/输出/父子）+ `ext_workspace_v1` + `treeland_compositor_action_v1` | **优于 macOS** |
| **UI 语义与定位** | `AXUIElement` 生态统一，支持按坐标反查 | **`AT-SPI 2.0` → 本地 `RapidOCR`（`find_text`/`click_text`/`wait_for_text`）→ `SoM` 编号标注** 三级混合定位 | **已基本追平** |
| **输入注入** | `CGEvent` 原生 Unicode 直注（免 root），支持读取真实物理鼠标位置 | 持久化 `zwp_virtual_keyboard_v1` + 持久化 `ext_data_control_v1` 剪贴板（0.8ms 粘贴+自动还原）+ Caps Lock 感知 + `/dev/uinput` 绝对坐标指针 | **接近追平**（Wayland 仍无法读物理光标坐标；中文经由剪贴板） |
| **后台无打扰** | 支持虚拟副屏（`CGVirtualDisplay`）+ 后台窗口截屏 | 已支持后台单窗抓帧、工作区切换，以及 **Headless Wayland 虚拟桌面（`create_isolated_desktop`）+ `bwrap` 沙箱**（`socket_path`/`desktop_id` 全链路隔离） | **已追平** |
| **安全与审计** | 系统级 TCC 授权 + 常见 HITL 人工确认 | 已有安全 `compositor_action` 白名单、隔离 PID 防误杀、**`DCU_HITL_MODE` 敏感操作确认钩子（`needs_user_confirmation`）+ `DCU_AUDIT_LOG` JSONL & 关键帧回放** | **已追平** |

---

## 二、已落地阶段总结

### 阶段一（P0 · 底层链路打磨）
1. **零落盘截屏 + 原生全屏输出捕获** ✅（`ext_image_copy_capture_v1` SHM 输出 + `grim -` 兜底）
2. **多显示器、主屏识别与 HiDPI 分数缩放归一化** ✅（`zxdg_output_manager_v1` + `treeland_output_manager_v2` + `treeland_output_uuid_manager_v1` + `align_logical`）
3. **后台被遮挡单窗口截屏（DMA-BUF）** ✅（Treeland 版本守卫 + `zwp_linux_dmabuf_v1` + `libgbm` 线性 BO 读回 + `grim_window_crop` 安全降级）
4. **本地轻量 OCR 混合定位引擎** ✅（`rapidocr_onnxruntime` 驱动 `find_text` / `click_text` / `wait_for_text`）
5. **面向 VLM 的 Set-of-Mark（SoM）视觉标注** ✅（`screenshot(som=true)` 融合 AT-SPI + OCR 去重编号 + `click_mark`）

### 阶段二（P1 · Treeland 0.12.4 原生协议拓展）
1. **原生工作区与安全合成器动作** ✅（`ext_workspace_manager_v1` + `treeland_compositor_action_v1`）
2. **全局键盘锁与鼠标/拖拽活动感知** ✅（`treeland_keyboard_state_notify_v1` + `treeland_active_notify_v1`）
3. **键盘与剪贴板持久化驻留连接** ✅（纯 Python `zwp_virtual_keyboard_v1` + `ext_data_control_v1` + `SCM_RIGHTS`，消除 `wtype`/`wl-copy` 子进程 fork 与首键丢键）

---

## 三、后续演进方向（专注 Deepin + 复用成熟生态）

1. **OCR 推理加速与专用图标定位接入** ✅
   - 已落地 `compute_frame_dhash` + 64-bit 感知哈希 LRU 缓存（解决动态光标闪烁导致的精确哈希未命中）与 `det_limit_side_len=736` 多线程调优。
   - 已提供可插拔视觉 Grounding 接口（`deepin_computer_use/vision/grounding.py`），内置 `OmniParserGrounder`（OmniParser v2）与 `UITarsGrounder`（UI-TARS），支持与 SoM 融合。
2. **真·后台无打扰虚拟桌面（复用现成 Headless 合成器 + `bwrap`）** ✅
   - 已落地 `create_isolated_desktop` / `list_isolated_desktops` / `stop_isolated_desktop` 与 `launch_isolated_app(create_desktop=..., sandbox=True)`，支持 Treeland Headless、`labwc`、`sway`、`weston` 与 `/usr/bin/bwrap` 沙箱，并完成全链路 `socket_path` 隔离（`WaylandVirtualPointer` + `WaylandVirtualKeyboard` + `ext_image_copy_capture_v1`）。
3. **对接上层生态与生产级护栏**
   - **上层生态复用** ✅：已提供零依赖 `trycua/cua` 兼容后端适配器（`deepin_computer_use/adapters/cua_backend.py`，详见 [CUA_ADAPTER.md](CUA_ADAPTER.md)），同时支持直连主桌面与指向隔离虚拟桌面。
   - **安全策略与 HITL** ✅：已落地 `deepin_computer_use/safety.py`，提供 `DCU_HITL_MODE`（`off`/`confirm`/`strict`）高危操作确认钩子（`needs_user_confirmation`）与 `DCU_AUDIT_LOG` JSONL + 关键帧 PNG 操作回放日志。
   - **多架构分发** ✅：已移除仓库内嵌 x86-64 预编译二进制依赖，输出纯 Python `py3-none-any` wheel，原生支持 Deepin 主流架构（`x86_64`、`arm64`、`loongarch64`）。
4. **v1.5.0 原生剪贴板、智能同步与批量动作编排** ✅
   - **原生 Wayland 剪贴板工具**：暴露 `get_clipboard` / `set_clipboard` MCP 工具（基于持久化 `ext_data_control_v1` + `wl-paste`/`wl-copy` 兜底），并在 `DeepinCuaInterface` 中补齐 `get_clipboard()` 与 `DCU_AUDIT_REDACT_TEXT=1` 脱敏。
   - **零 OCR 智能 UI 同步原语**：新增 `wait_for_window`（轮询窗口出现并支持 `desktop_id`/`socket_path` 隔离）与 `wait_for_screen_change`（基于 64-bit dHash 感知哈希检测画面变化与 `settle_ms` 稳定等待，无需 OCR 依赖）。
   - **原子化多步动作批处理**：新增 `batch_actions`（单次 MCP 往返顺序执行最多 20 个动作，支持 `desktop_id`/`socket_path` 继承、`stop_on_error`、步骤间延迟及 HITL 预检与审计脱敏）。
