# Deepin Computer Use 演进路线图（专注 Deepin OS V25 / 27 · Treeland，对齐并超越 macOS / Windows CUA）

本文档基于 Deepin OS V25（Treeland / `treeland-protocols`）实机验证与 DeepSeek Harness（`dsh` `0.3.0-rc.4`）原生集成实践，梳理已完成能力、真实差距与下一步演进规划。

**核心定位**：**「一核多壳 · 人机共存」**——专注于 Deepin OS V25 + Treeland 合成器，以纯 Python 原生协议驱动为统一内核（`deepin_computer_use`），对外同时输出 **MCP Server**、**DeepSeek Harness 原生 CUA 插件（`dsh-deepin-cua`）** 与 **`trycua/cua` 适配器** 三种形态；不硬拼 Wayland 架构禁止的“后台伪造鼠标”，而是以 **AT-SPI + RapidOCR 混合语义树** 与 **Headless 隔离虚拟桌面** 打造差异化护城河。

---

## 一、核心维度对比：Deepin 25 Treeland vs macOS / Windows CUA

| 维度 | 官方 macOS / Windows 能力 | 当前 `deepin-computer-use`（v1.8.4） | 当前状态与实机缺口 |
| :--- | :--- | :--- | :--- |
| **图像采集** | `ScreenCaptureKit` / WGC 后台单窗口采集 | 原生 `ext_image_copy_capture_v1`（SHM + `zwp_linux_dmabuf_v1` + `libgbm` 后台单窗抓帧，`grim -` 兜底） | **已追平**（注：Treeland 对最小化窗口暂停合成，需先 `show()` 或跑在 Headless 虚拟桌面） |
| **多屏 & HiDPI 坐标** | 原生逻辑 Point 坐标统一 | `zxdg_output_v1` + `treeland_output_manager_v2` 主屏识别 + `align_logical` 自动归一化 | **已追平** |
| **窗口与工作区** | `CGWindowList` / Win32 HWND | 常驻 `WaylandSessionMonitor`（`treeland_foreign_toplevel_v3` / `wlr_v1`）+ `identifier`/`handle_id` 稳定 `win-<n>` + `WINDOW_CHANGED` 校验 | **已追平**（缺口：普通非最大化窗口全局 `(x, y)` 仍依赖 AT-SPI） |
| **无障碍树与语义控制** | AX / UIA 树 + `showDiff` + `invoke` + `setValue` + `selectText` | AT-SPI2 快照生命周期、`showDiff`、`invoke`、`setValue`、`selectText` + 稀疏树自动 RapidOCR 虚拟节点（`VirtualOcrNode` + HiDPI 坐标换算） | **已追平并在自绘/Electron 场景补齐**（可选 `rapidocr-onnxruntime` 缺失时静默降级） |
| **输入注入与防撞车** | `CGEvent` / `SendInput` + `heldInputs` + `inputGap` 用户退让 | 持久化 `zwp_virtual_keyboard_v1`（`sendKeyEvent`）+ `ext_data_control_v1` + `/dev/uinput` + `heldInputs` 逆序释放 + `treeland_active_notify_v1` `inputGap` 防撞车与自激抑制 | **已追平**（注：Wayland 不支持后台定向假鼠标；`active_notify` 覆盖鼠标/滚轮/拖拽） |
| **后台无打扰与隔离** | `CGVirtualDisplay` 虚拟副屏 | **Headless 虚拟桌面（`create_isolated_desktop`）+ `bwrap` 沙箱**（`socket_path`/`desktop_id` 全链路隔离） | **架构领先**（缺口：尚未在 `dsh-deepin-cua` 中暴露一键隔离模式） |
| **视觉反馈与投屏** | `dsh-cua-animations`（钴蓝边框/指针波纹）+ `dsh-app-cast` 投屏 | 暂未实现 Linux 原生覆盖层进程 | **待补齐** |

---

## 二、已落地里程碑（v1.0 – v1.8.4）

- **v1.0 – v1.4（底层协议与零抢占底座）** ✅
  - `ext_image_copy_capture_v1` SHM 全屏 + DMA-BUF 后台单窗抓帧、`zxdg_output_v1` 多屏 HiDPI 归一化。
  - 持久化 `zwp_virtual_keyboard_v1`、`ext_data_control_v1`、`/dev/uinput` 绝对坐标指针、AT-SPI 2.0 语义控制与 Cursor/Focus Guard。
  - `RapidOCR`（含 64-bit dHash 感知哈希缓存）+ `SoM` + 可插拔 Grounding（OmniParser v2 / UI-TARS）。
  - Headless 虚拟桌面（`treeland` / `labwc` / `sway` / `weston`）+ `bwrap` 沙箱、`DCU_HITL_MODE` 安全护栏、`DCU_AUDIT_LOG` 回放、`trycua/cua` 适配器与 `py3-none-any` 多架构分发。
- **v1.5.0（原生剪贴板、智能同步与批处理）** ✅
  - 新增 `get_clipboard` / `set_clipboard`、`wait_for_window`、`wait_for_screen_change`（dHash + `settle_ms`）与 `batch_actions`。
- **v1.6.0（DeepSeek Harness 原生 CUA 插件 `dsh-deepin-cua`）** ✅
  - 新增 [packages/dsh-cua-linux/](../packages/dsh-cua-linux/README.md) Cordis 插件与常驻 Python Helper（`deepin_computer_use.dsh_helper`），完整实现 `@deepseek-ai/dsh-cua` 的 25 个 CUA 方法、应用授权与 XDG 图标、AT-SPI2 快照 `showDiff` / `selectText`、`sendKeyEvent` 与 `heldInputs` 逆序自动释放，支持独立 `.tgz` Release 安装。
- **v1.7.0（常驻 Wayland 监听、`inputGap` 防撞车与 RapidOCR 混合无障碍树）** ✅
  - **常驻 `WaylandSessionMonitor`**：单一长连接同时订阅 `treeland_foreign_toplevel_manager_v3`（含 `zwlr_foreign_toplevel_manager_v1` 降级）与 `treeland_active_notify_manager_v1`，配合 `identifier`/`handle_id` 稳定 `windowId` 映射、动态 `wl_output.name` 解析、断线指数退避重连及 `WINDOW_CHANGED` 校验。
  - **`inputGap` 防撞车与自激抑制**：`dsh_helper` 支持 `inputGapMs` / `userActivePolicy`（`wait` | `reject`）/ `inputGapWaitTimeoutMs`，并在指针注入前后设置抑制窗口过滤迟到去抖事件，避免连续操作自激。
  - **AT-SPI + RapidOCR 混合虚拟无障碍树**：当目标窗口未最小化且有效 AT-SPI 节点 `< 5` 个时，自动截取后台窗口帧运行 RapidOCR，按 HiDPI 比例换算为全局逻辑坐标的 `VirtualOcrNode`，无缝支持 `getState`、`showDiff`、`maxElements` 截断标记与 `click(elementId)`。
- **v1.7.1（`dsh v0.3.0-rc.3` 适配）** ✅
  - 新增 `engines.dsh`（`>=0.3.0-rc.2 <0.4.0-0`）官方兼容性声明并更新 `dshReleases`（支持 `0.3.0-rc.2` 与 `0.3.0-rc.3+`）；放宽 `@deepseek-ai/schemastery` peerDependencies 下界至 `>=3.18.0 <4.0.0` 以消除 `dsh-market` 宿主版本告警，并基于 `dsh 0.3.0-rc.3` 类型定义重新编译验证。
- **v1.8.0（安全隐私基线、协议真源与 `dsh 0.3.0-rc.4` 适配）** ✅
  - **DSH `0.3.0-rc.4` 适配**：在 `dsh-deepin-cua` 中声明兼容 `0.3.0-rc.4`，持续跟踪 `cua/operation-prepare`、`NativeOnlyOperations` 与 `cuaAnimationPreference`。
  - **AT-SPI 密码框硬屏蔽**：`atspi/tree.py`、`SnapshotStore` 与 `SoM` 对 `PASSWORD_TEXT` / `password text` 强制脱敏并跳过子节点；`perform_accessibility_action` 对密码控件直接拒绝触发。
  - **进程身份防复用绑定（`pid + start_time`）**：新增 `proc_identity.py` 解析 `/proc/<pid>/stat` 启动时间，覆盖 `WaylandSessionMonitor`、`apps.py`（含 `launch_app_record`）、`accessibility.py` 与 `server.py`。
  - **协议单一真源与五段耗时诊断**：新增 `protocol/dsh-helper.v1.json`（JSON Schema Draft 2020-12）+ 三端一致性校验测试，并在 `dsh_helper` 中独立上报 `capture` / `atspi` / `ocr` / `input` 阶段耗时；`safety.py` 英文高危点击词改为词边界匹配。
- **v1.8.1（`findApps` 兼容修复与无 `python3-gi` CI 兜底）** ✅
  - **`findApps` 兼容修复（`displayName`）**：`dsh_helper/apps.py` `find_apps` 补齐 `displayName` 字段，修复 `@deepseek-ai/dsh-cua` `AppsResult.parse` 的 `ZodError`。
  - **无 `python3-gi` CI 环境兜底**：`atspi/tree.py` 补齐 `Atspi = None` 占位，修复 `ubuntu-latest` 无 `gi` 环境下的 Release/CI 单测失败。
- **v1.8.2（窗口坐标可信源与焦点/坐标精修）** ✅
  - 窗口坐标可信源（AT-SPI frame 相对坐标识别 + 可信缓存 + 可疑时拒绝指针派发）、无障碍树按可信原点 rebase、OCR 合成剔除 SSD 标题栏并修正 y 映射、键盘/指针操作返回 `foregroundChanged`。
- **v1.8.3（滚轮语义修复、全局急停、方法级 Schema、基准测试与 CI 门禁）** ✅
  - **`treeland_active_notify_v1` 滚轮脉冲适配**：`session_monitor.py` 将 `wheel (reason=1)` 作为离散脉冲处理，不再置 `_user_active`，上下滚均刷新 `_last_user_activity_ts`，修复向上滚动后 `inputGap` 永久误判 `USER_ACTIVE` 的问题；`input_state.py` 同步标注 `pulse` 与 `direction`。
  - **全局急停热键（Kill Switch）**：新增只读被动监听模块 `input/kill_switch.py`（双按 `Esc` 触发，绝不独占 `grab()`），触发后立即中止活跃操作、逆序释放全部 `heldInputs` 并返回 `USER_ABORTED`（支持 `DCU_KILL_SWITCH=0` 关闭）。
  - **多屏异构 DPI 与脚本参数修复**：`accessibility.py` 按窗口所属 `outputs` 匹配显示缩放比；`scripts/dsh_cua_helper.sh` 的 `sg input` 分支补齐 `"$@"` 透传。
  - **方法级 Schema 校验与 `server.py` 调度拆解**：`protocol/dsh-helper.v1.json` 补齐 31 个方法的 `x-methods` 参数/返回值 Schema；`dsh_helper/server.py` 拆分为 31 个独立处理器方法与 dispatch 映射表；`tests/test_protocol_spec.py` 新增递归 Schema 契约校验。
  - **`--bench` 延迟基准与 CI 门禁补齐**：新增 `benchmark.py` 与 `--bench` / `--iterations` / `--bench-ocr` / `--bench-json` CLI 选项；`ci.yml` 补齐无 `gi` 校验、三端版本号一致性检查与 DSH 插件 JS 语法检查。
  - **`treeland_snap_target_v1` 协议实机评估**：实机审查 `/usr/share/treeland-protocols/treeland-snap-target-unstable-v1.xml` 确认其为单会话光标悬停快照提示协议（并发独占 `snap_busy`，仅上报光标下矩形且要求启动后冻结布局），不适合作为通用多窗口全局坐标轮询源；密码框写入 HITL 审批闭环顺延至 `v1.9.0`。
  - **Wayland 虚拟键盘稳定性修复**：`virtual_keyboard.py` 修复 Shift 组合字符（如 `*`、`$`、`|`、`"`）误触发与连续输入尾字符丢失问题（`modifiers(op=2)` + `roundtrip()` 同步、逐键刷新与尾缓冲）。
  - **OCR 缓存防脏读与单窗口 SoM 安全护栏**：`ocr.py` 默认关闭模糊 dHash 缓存（`perceptual_threshold=0`），输入操作成功后自动清理 OCR 缓存；`screenshot.py` / `som.py` / `tool_handlers.py` 支持单窗口 HiDPI 偏移映射与 `app_name` 过滤，无法获取桌面偏移（或带 `crop_rect`）时显式标记 `click_mark_supported=false` 并在 `click_mark` 中拦截防误点。
  - **Qt/DTK 无障碍覆盖与零干扰 E2E 冒烟**：`launcher.py` 启动新进程默认注入 `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1`（可用 `DCU_QT_ACCESSIBILITY=0` 关闭）；`atspi/tree.py` 补充 OCR/SoM 降级提示；`diagnostics.py` 增加 `Qt Accessibility` 检查项；新增无头隔离桌面回归脚本 `scripts/test_calculator_e2e.py`。
- **v1.8.4（DSH 插件更名为无作用域包 `dsh-deepin-cua`）** ✅
  - 为与 `dshmarket` 生态保持一致并区分于 npm 上已被占用的 X11 版 `dsh-cua-linux`，将 DSH 原生插件包名从 `@penguy-up/dsh-cua-linux` 切换为无作用域包 `dsh-deepin-cua`，同步更新 `cordis.patch.yml`、`release.yml`、协议描述与文档。

---

## 三、下一步演进规划（v1.9.0 → v2.0）

> 同步跟随 **DeepSeek Harness（`dsh`）** 官方版本节奏（当前已对齐 `dsh 0.3.0-rc.4`，持续跟踪 `@deepseek-ai/dsh-cua`、`cua/operation-prepare`、`NativeOnlyOperations` 与 `@deepseek-ai/dsh-cua-animations` `cuaAnimationPreference`）。

### 1. v1.9.0 · DSH 隔离桌面与视觉覆盖层
- **DSH 原生 Headless 隔离模式（Fail-Closed）**：在 `dsh-deepin-cua` 与 `dsh_helper` 中完整透出 `isolatedDesktop` 与 `isolatedDesktopBackend`，打通 `socket_path` 至采集、虚拟指针与非 AM 启动链，启动失败时 Fail-Closed 报错不回退宿主桌面。
- **Linux 版 `dsh-cua-animator`**：基于 `zwlr_layer_shell_v1`（overlay 层 + 空 `wl_region` 鼠标穿透）并结合 `treeland_dde_shell_manager_v2`（`always_on_top` / `skip_flag` / `set_accept_keyboard_focus(0)`）实现轻量化覆盖层进程，响应 `cuaAnimationPreference` 与 `cua/operation-prepare` 协议（还原钴蓝窗口边框与虚拟指针点击波纹，且禁止在密码框上方绘制）。

### 3. v2.0 · Rust 单一原生内核跃迁与零依赖 `dsh plugin add`
以 `v1.9` 定型的 `protocol/dsh-helper.v1.json` 与全量离线单测为行为真源和黑盒验收标准，采用**绞杀者模式（Strangler Fig）**从 Python 探索期平滑跃迁至「Rust 单一原生内核 + 极薄多端外壳」：
- **新建 `core/`（Rust workspace）**：
  - `core/protocol`：与 `protocol/dsh-helper.v1.json` 双向严格校验。
  - `core/traits`：抽象 Capture / AT-SPI / Input / Windowing / ProcIdentity 五大 OS Seam 与 Fakes 离线测试层。
  - `core/atspi`：基于 `zbus` 直连 AT-SPI（彻底移除 `python3-gi` 系统包依赖），内置密码屏蔽与 `(pid, start_time)` 绑定。
  - `core/wayland` & `core/input`：原生 `treeland-protocols` + `ext_image_copy_capture_v1` / `uinput`，并增加 `xdg-desktop-portal`（`ScreenCast` + PipeWire + `RemoteDesktop` + `GlobalShortcuts`）泛 Wayland 降级后端。
  - `core/cli`：产出单一原生二进制 `dcu`（`dcu dsh-helper` / `dcu mcp` / `dcu animator` / `dcu doctor`）。
- **纯 `dsh plugin add` 零依赖分发**：通过 GitHub Actions 自动产出 `linux-x64` / `linux-arm64` 预编译二进制并随 `dsh-deepin-cua` npm 包分发，普通 Deepin V25 用户无需安装 Python / `python3-gi` / `Pillow` / `evdev` 即可开箱即用；小众或未预编译架构（如 `loongarch64`）仍可优雅回退至 Python 后端。

---

## 四、版本命名与发布规范

### 1. 语义化版本规则（SemVer：`vMAJOR.MINOR.PATCH`）
- **`MAJOR`（大版本）**：架构级跃迁或不兼容协议变更（如 `v2.0.0` Rust 原生内核替换与 CLI 重构）。
- **`MINOR`（次版本）**：向后兼容的新特性或新集成能力（如 `v1.7.0` 常驻监听与 OCR 混合树、`v1.8.0` 密码硬屏蔽与协议真源、`v1.9.0` 隔离模式与覆盖层）。
- **`PATCH`（修订版）**：向后兼容的缺陷修复、坐标/焦点精修、小范围协议适配与依赖兼容（如 `v1.8.1`、`v1.8.2`、`v1.8.3`）。
- **预发布后缀**：仅在未定型验证阶段使用 `-alpha.N` / `-rc.N`（如 `v1.9.0-rc.1`）；正式 Release 与 npm 包必须使用三段式纯版本号。

### 2. 三端版本号单一真源
每次发版必须保证以下三处版本号完全一致（由 `.github/workflows/release.yml` 强制校验）：
1. `pyproject.toml` → `project.version`
2. `packages/dsh-cua-linux/package.json` → `version`
3. `deepin_computer_use/__init__.py` → `__version__`（`PackageNotFoundError` 兜底值）

同时，`docs/EVOLUTION_ROADMAP.md` 中“已落地里程碑”记录当前发布版本，“下一步演进规划”标题必须顺延至下一规划版本号，禁止与已完成版本重号。

### 3. Git 分支、提交与 Tag 规范
- **分支命名**：次版本特性分支使用 `feat/v<major>.<minor>`（如 `feat/v1.9`）；修订/修复或发版准备分支使用 `fix/v<major>.<minor>.<patch>` 或 `release/v<major>.<minor>.<patch>`（避免使用纯数字分支名如 `1.8.2`）。
- **提交信息（Conventional Commits）**：日常提交使用 `feat:` / `fix:` / `ci:` / `docs:` / `refactor:` / `test:`；发版提交统一格式为 `release: vX.Y.Z — <一句话核心变更>`。
- **Tag 与自动发布**：仅在 `main` 分支合并完成后打附注 Tag `vX.Y.Z`；推送 `v*` Tag 自动触发 `.github/workflows/release.yml` 构建 Python Wheel 与 `dsh-deepin-cua` tarball，并发布 GitHub Release 与 npm 包。

### 4. 发版前必检清单（Release Gate）
1. 常规环境全量单测通过：`pytest -v`。
2. 模拟无 `python3-gi` CI 环境全量单测通过：`python3 -c 'import sys; sys.modules["gi"] = None; import pytest; sys.exit(pytest.main(["-v"]))'`。
3. Shell 脚本语法检查通过：`bash -n scripts/run_server.sh scripts/setup_permissions.sh scripts/dsh_cua_helper.sh`。
4. 三端版本号一致，且 `packages/dsh-cua-linux/src/` 与 `packages/dsh-cua-linux/lib/` 编译产物已同步。
