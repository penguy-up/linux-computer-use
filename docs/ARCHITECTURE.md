# 架构总览

> 适用版本：`v1.9.0-rc1`（预发布；现状描述截至 v1.8.5；三端版本号由 `.github/workflows/ci.yml` 强制一致）。本文描述「一核多壳」目标架构并如实标注当前实现差距。

## 1. 一核多壳分层

```
┌──────────────────────── 壳层（独立进程/接入形态） ────────────────────────┐
│ DSH 插件 packages/dsh-cua-linux (TS) │ MCP Server server.py │ trycua 适配器 │
│      ⇅ NDJSON stdio (dsh_helper)     │   ⇅ JSON-RPC stdio   │  ⇅ 进程内异步  │
└──────────────────────────────────┬───────────────────────────────────────┘
                                   ▼
┌────────────────────── 内核层 deepin_computer_use ────────────────────────┐
│ wayland/ · input/ · windowing/ · atspi/ · vision/ · isolation/           │
│ proc_identity.py · safety.py · dsh_helper/accessibility.py               │
└──────────────────────────────────┬───────────────────────────────────────┘
                                   ▼
┌──────────────────────────────── OS Seam ─────────────────────────────────┐
│ Treeland/Wayland socket · /dev/uinput · /dev/input · AT-SPI · DRM · bwrap│
└──────────────────────────────────────────────────────────────────────────┘
```

- **职责与依赖方向**：壳只做协议翻译与会话管理；内核承载协议客户端、护栏、视觉与语义；OS Seam 封装权限敏感 I/O。依赖严格单向：**壳 → 内核 → OS Seam**。
- **两条禁令（目标态）**：
  1. **壳间不互调** — ✅ 已满足（MCP 壳与 DSH helper 各自直调内核）。
  2. **护栏只长在内核** — ❌ 未满足（现状见 §6；S3 合核待偿还：MCP 壳退化为 `dsh-helper.v1.json` 翻译层）。

## 2. 壳与协议面

- **DSH Helper（NDJSON stdio）**：协议单一真源 `protocol/dsh-helper.v1.json`（Draft 2020-12，兼容 `dsh >=0.3.0-rc.2`），含 25 个公开方法 + 6 个 NativeOnly 方法 + `x-methods` 参数/返回值 Schema；帧型涵盖 `RequestFrame` / `ControlFrame`（`cancel`/`dispatch`）/ `ResponseFrame` / `ErrorFrame` / `PrepareFrame` / `DiagnosticFrame`（`capture`/`atspi`/`ocr`/`input`/`settle`/`request`）/ `WindowBoundsSource`。`CuaHelperServer`（`dsh_helper/server.py`）单 worker 线程串行调度 31 个处理器，`tests/test_protocol_spec.py` 校验 Schema × Python × TS 三方一致。
- **MCP Server（JSON-RPC stdio）**：入口 `deepin_computer_use/server.py`，47 个工具按 6 组注册（`capture` 6 / `input` 14 / `windowing` 11 / `vision` 6 / `atspi` 4 / `isolation` 6，`tool_schemas.py`），支持 `DCU_TOOL_GROUPS` / `DCU_DISABLED_TOOL_GROUPS` 裁剪与 `batch_actions`（≤20 步）。`tools/call` 接入 HITL 与审计。
- **`trycua/cua` 适配器**：`adapters/cua_backend.py`（`DeepinCuaInterface`），支持主桌面与 `isolated=True` 无头桌面，当前纯透传、未接护栏。
- **helper 典型请求流（以带 `prepare` 的 `click` 为例）**：读取 NDJSON → worker 入队 → `inputGap` 检查 → `(pid, start_time)` / 最小化 / `atspi-suspect` / `WINDOW_CHANGED` 校验 → 发送 `prepare` 帧等待 `dispatch`（2s 超时，可被 `cancel`/急停打断）→ `/dev/uinput` 派发并追踪 `heldInputs` → 回传响应与 `DiagnosticFrame`。

## 3. 观测链路

- **像素采集（`wayland/capture.py`）**：全屏与后台单窗走 `ext_image_copy_capture_v1`（SHM + `zwp_linux_dmabuf_v1` + `libgbm`，被遮挡窗口可抓帧）；`screenshot.py` 的 `capture_screenshot_raw()` 优先调用原生 `capture_output_image()`（`grim -` / DSR 仅兜底）；Treeland `< 0.12.4` 由 `is_window_copy_capture_safe()` 拦截已知 UAF 崩溃。
- **语义观测（`dsh_helper/accessibility.py`、`atspi/tree.py`）**：`SnapshotStore` 维护活跃快照，按可信窗口原点 rebase；`resolve_window_bounds_with_source` 对可疑 AT-SPI 坐标标为 `atspi-suspect`；有效节点 `<5` 且未最小化时自动抓窗跑 RapidOCR 合成 `VirtualOcrNode`（剔除 SSD 标题栏）。
- **坐标与 HiDPI（`wayland/outputs.py`）**：`zxdg_output_manager_v1` + `treeland_output_manager_v2` 识别逻辑分辨率、分数缩放与主屏；helper 暴露 `screenshot-pixels`，MCP 壳另支持 `normalized`（0–1000）与 `align_logical`。
- **常驻监视器（`wayland/session_monitor.py`）**：`WaylandSessionMonitor` 单长连接订阅 foreign-toplevel 与 `treeland_active_notify_v1`，支持 `wl_output.name` 动态解析与 0.5–5s 指数退避重连（目前仅 helper 壳使用）。键盘锁定态经 `treeland_keyboard_state_notify_manager_v1` 短连接查询（`wayland/input_state.py`）。
- **视觉增强（`vision/`）**：RapidOCR（默认关闭模糊 dHash 缓存，输入后清缓存）、SoM（排除密码节点）、可插拔 Grounding（`omniparser` / `uitars`）。

## 4. 动作链路

优先级：**AT-SPI 语义 → 剪贴板粘贴 → 虚拟键盘 → 指针**。
- **语义（零抢占）**：`invoke` / `performAction` / `setValue` / `selectText` 走 D-Bus，不动指针、不抢焦点；OCR 虚拟节点仅支持点击。
- **键盘**：持久化 `zwp_virtual_keyboard_manager_v1`（`wayland/virtual_keyboard.py`），含首键预热、逐键 `sendKeyEvent`、焦点预检与 `foregroundChanged` 回传。
- **指针**：宿主走 `/dev/uinput` 绝对坐标设备（`input/uinput_device.py`，`pointer.py` 含 ydotool/xdotool 兜底）；隔离桌面按 socket 分流至 `zwlr_virtual_pointer_manager_v1`（`wayland/virtual_pointer.py`）。
- **剪贴板**：`ext_data_control_manager_v1`（`zwlr_data_control_manager_v1` 降级）；helper 的 `paste` 执行“读旧→写入→Ctrl+V→还原”。
- **启动与隔离**：`windowing/launcher.py` 默认注入 `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1`；`isolation/session.py` 支持 headless `labwc`/`sway`/`treeland`/`weston` 与 `bwrap` 沙箱。

## 5. Treeland 能力矩阵（Deepin 27 实机，81 个 live globals，2026-12-19）

### 5.1 已绑定使用

| 接口 | 用途 | 模块 |
| --- | --- | --- |
| `ext_image_copy_capture_v1` / `ext_output_image_capture_source_manager_v1` | 全屏/单窗帧采集（SHM + DMA-BUF） | `wayland/capture.py` |
| `ext_foreign_toplevel_list_v1` / `ext_foreign_toplevel_image_capture_source_manager_v1` | 按 toplevel 直采窗口帧 | `wayland/capture.py` |
| `zwp_linux_dmabuf_v1` + `libgbm` | 遮挡窗口后台抓帧 | `wayland/capture.py` |
| `treeland_foreign_toplevel_v3`（`zwlr_foreign_toplevel_v1` 降级） | 常驻窗口列表/状态/激活 | `wayland/session_monitor.py`、`toplevels.py` |
| `treeland_active_notify_v1` | 左键/滚轮/拖拽活动感知（`inputGap`） | `wayland/session_monitor.py` |
| `ext_idle_notifier_v1`（v2） | 键盘/鼠标移动/点击空闲感知（`inputGap`） | `wayland/session_monitor.py` |
| `treeland_keyboard_state_notify_v1` | Caps/Num Lock 状态 | `wayland/input_state.py` |
| `zwp_virtual_keyboard_v1` | 持久化虚拟键盘注入 | `wayland/virtual_keyboard.py` |
| `ext_data_control_v1`（`zwlr` 降级） | 原生剪贴板读写还原 | `wayland/clipboard.py` |
| `ext_workspace_v1` + `treeland_compositor_action_v1` | 虚拟工作区与安全合成器动作 | `wayland/workspaces.py` |
| `zxdg_output_v1` + `treeland_output_manager_v2`（+ uuid v1） | 多屏逻辑坐标/分数缩放/主屏 | `wayland/outputs.py` |
| `zwlr_virtual_pointer_v1`（仅隔离合成器） | 隔离桌面内指针注入 | `wayland/virtual_pointer.py` |

### 5.2 宿主已暴露、暂未使用（演进位）

| 接口 | 说明 |
| --- | --- |
| `zwlr_layer_shell_v1` + `treeland_dde_shell_manager_v2` | Linux animator 覆盖层（v1.9 规划） |
| `wp_security_context_manager_v1` | 未来 Wayland 原生沙箱上下文 |
| `treeland_capture_manager_v1` / `treeland_region_watch_manager_v1` / `xdg_activation_v1` / `xwindow_control` | 交互式截图、边缘监听、激活令牌、Xwayland 局部控制（按需评估） |

### 5.3 不可用 / 独占受限 / 禁用

| 接口 | 状态 | 原因 |
| --- | --- | --- |
| `zwp_virtual_pointer` | 不可用 | 宿主 Treeland 未暴露；指针只能走 `/dev/uinput` |
| `treeland_shortcut_manager_v3` | 独占受限 | 实机 `acquire()` 返回 `occupied`（被 DDE 占用），不可直连作急停 |
| `treeland_activation_token_manager_v1` | 特权独占 | 仅限 DDE ApplicationManager 单客户端绑定 |
| `zwp_pointer_constraints_v1` | 不可用 | 需自有 surface，helper 无 surface |
| `input-method-v2` / `ext_session_lock_v1` | 禁用 | 抢占 fcitx / 锁屏影响用户 |

> 矩阵核验首选 `deepin-computer-use --doctor` 与 `WaylandConnection.get_globals()`。

## 6. 护栏分布矩阵（现状，威胁细节见 [SECURITY.md](SECURITY.md)）

| 机制 | helper 壳 | MCP 壳 | cua 适配器 | 备注 |
| :--- | :---: | :---: | :---: | :--- |
| held-input 逆序释放 | ✅ | ❌ | ❌ | 急停与退出均触发 |
| `inputGap` 用户退让 | ✅（默认 0 关） | ❌ | ❌ | 组合 `ext_idle_notifier_v1` v2 + `treeland_active_notify_v1`（覆盖键盘/移动/左键/滚轮/拖拽） |
| 锁屏拒绝（`sessionLocked`） | ✅ | ❌ | ❌ | `org.freedesktop.login1` `LockedHint` + `SESSION_LOCKED` fail-closed |
| 双 Esc kill switch | ✅ | ❌ | ❌ | 只读被动监听 evdev，绝不 `grab()` |
| HITL 确认 / 审计日志 | ❌ | ✅ | ❌ | 默认均关闭，需显式开启 |
| 密码框屏蔽（AT-SPI） | 部分 | 部分 | ❌ | 写入/动作拦截未全量覆盖，见 `SECURITY.md` §6 限制 9 |
| `(pid, start_time)` 指纹 | ✅ | ❌ | ❌ | 防 PID 复用冒充 |
| `WINDOW_CHANGED` 竞态守卫 | ✅ | ❌ | ❌ | 含 `boundsSource` 可信分级 |
| 剪贴板粘贴后还原 | ✅ | ❌ | ❌ | MCP `set_clipboard` 不自动还原 |
| `doctor` 环境自检 | ❌ | ✅ | ❌ | helper 仅返回布尔能力 |

## 7. 已知架构缺口

1. **护栏未合核**：见 §6 矩阵；S3 合核（MCP 壳退化为 helper 协议翻译层）完成前，MCP 壳与 cua 适配器视为“无急停”形态。
2. **硬编码语义（部分已修）**：`sessionLocked` 已在 helper 壳接入 `org.freedesktop.login1` `LockedHint`；仍余 `requestPermission` 恒 `granted`、`permissionStatus` 伪装 `platform: "windows"`（`dsh_helper/server.py` `_handle_permission_status`）。
3. **helper 内存无淘汰**：`SnapshotStore`、`_apps`、`_window_good_bounds`、`_stable_window_ids` 缺 LRU/TTL 淘汰。
4. **错误码无枚举**：`HelperError.code` 与 schema `ErrorObject.code` 未固化 `x-error-codes`。
5. **窗口逻辑三处实现 & 监视器未共享**：`windowing/treeland.py`、`wayland/toplevels.py`、`dsh_helper/server.py` 各自维护逻辑；常驻 `WaylandSessionMonitor` 仅服务 helper 壳，MCP 壳每次短连接（S3 合核归一）。
6. **CI 无真实桌面**：仅 `ubuntu-latest` 无头单测，缺 Treeland 自动化回归。
7. **`CursorGuard` Wayland 坐标估计限制**：`restore_cursor`（`input/pointer.py`）无法读取真实光标坐标，依赖 `_last_cursor_x/y` 缓存（初值 `500, 500`），用户移鼠后开启可能导致光标回跳。
8. **MCP 壳是第二条动作/观测管线**：`server.py` / `tool_handlers.py` 直调协议客户端而非经 `protocol/dsh-helper.v1.json`，与 helper 各自维护护栏与窗口逻辑；S3 合核目标为让 MCP 壳只做协议翻译。
9. **MCP 树 bounds 未重定基**：`atspi/tree.py` 返回 AT-SPI SCREEN extents（GTK 实测为窗口相对坐标），而 helper 壳经 `resolve_window_bounds_with_source` 做了可信窗口原点重定基；MCP 壳坐标动作因此与 helper 壳不可比。方向：复用 helper 重定基，S3 合核归一（`E2E_TEST_PLAN.md` §8 ⑦）。
10. **helper AT-SPI 应用匹配依赖合成器上报 pid**：headless treeland 上报的窗口 pid 不可信，`getApp` 已有窗口标题回退，但 `getState` 的 AppRecord→AT-SPI 应用匹配仍按 pid，退化为 OCR 虚拟节点。方向：`dsh_helper` 增加按标题/名称的 AT-SPI 应用回退匹配，并在沙箱外复核 pid 上报（`E2E_TEST_PLAN.md` §8 ⑥）。
11. **helper 元素文本预览曾被 pygi 遮蔽**：`_element_text_preview()` 经 `get_text_iface().get_text()` 读文本，pygobject 3.48 下与废弃的 `Accessible.get_text` 同名冲突，异常被吞导致 `getState` 树不含 `value=`。已改为 `Atspi.Text.get_text(node, 0, -1)` 优先（v1.9.0，`E2E_TEST_PLAN.md` §8 ⑨）；同类调用点应统一走显式接口方法。

## 8. 模块索引

| 模块 | 职责 | 关键文件 |
| --- | --- | --- |
| `dsh_helper/` | NDJSON 协议服务、快照语义、输入编排 | `server.py`, `accessibility.py`, `apps.py`, `input_ops.py`, `errors.py` |
| `wayland/` | 原生协议客户端与长连接监视 | `capture.py`, `virtual_keyboard.py`, `session_monitor.py`, `outputs.py`, `toplevels.py`, `client.py`, `clipboard.py`, `virtual_pointer.py`, `workspaces.py`, `input_state.py` |
| `input/` | 输入注入与急停 | `pointer.py`, `keyboard.py`, `kill_switch.py`, `uinput_device.py` |
| `windowing/` | 应用启动与窗口管理 | `launcher.py`, `treeland.py`, `dde_dock.py` |
| `atspi/` | AT-SPI 树与语义动作（MCP 壳用） | `tree.py` |
| `vision/` | OCR / SoM / Grounding | `ocr.py`, `som.py`, `grounding.py` |
| `isolation/` | Headless 虚拟桌面与 `bwrap` | `session.py` |
| `adapters/` | `trycua/cua` 兼容适配器 | `cua_backend.py` |
| MCP 壳 | JSON-RPC 服务、工具表、HITL/审计 | `server.py`, `tool_handlers.py`, `tool_schemas.py`, `safety.py` |
| 横切 | 身份/密码角色、配置、诊断、基准 | `proc_identity.py`, `config.py`, `diagnostics.py`, `benchmark.py` |
| 协议与脚本 | 协议真源、一致性测试、启动/权限脚本 | `protocol/dsh-helper.v1.json`, `tests/test_protocol_spec.py`, `scripts/` |

> 关联文档：[PROJECT_CHARTER.md](PROJECT_CHARTER.md) · [SECURITY.md](SECURITY.md) · [EVOLUTION_ROADMAP.md](EVOLUTION_ROADMAP.md) · [CUA_ADAPTER.md](CUA_ADAPTER.md) · [WAYLAND_OPTIMIZATION_ANALYSIS.md](WAYLAND_OPTIMIZATION_ANALYSIS.md)（历史归档，部分结论已过时）· [CONTRIBUTING.md](../CONTRIBUTING.md)
