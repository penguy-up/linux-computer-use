# Deepin Computer Use（Linux Wayland / Treeland CUA 底座）

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![CI](https://github.com/penguy-up/linux-computer-use/actions/workflows/ci.yml/badge.svg)](https://github.com/penguy-up/linux-computer-use/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/penguy-up/linux-computer-use?color=green)](https://github.com/penguy-up/linux-computer-use/releases)
[![Deepin](https://img.shields.io/badge/Deepin%20OS-V25%20%2F%2027%20Wayland-0078d7.svg)](https://www.deepin.org/)
[![Compositor](https://img.shields.io/badge/Compositor-Treeland%20(wlroots)-success.svg)](https://github.com/linuxdeepin/treeland)

简体中文 | [English](README.en.md)

面向任意 Agent 宿主的 **Deepin OS V25 / 27（Treeland Wayland 合成器）** 原生 **Computer Use 底座**——架构上采用「一核多壳 · 人机共存」。

本项目采用纯 Python 原生实现 Wayland / Treeland 协议与 AT-SPI2 语义控制（`py3-none-any`，免编译二进制），针对 Agent 自动化中**“不与用户争抢物理鼠标与键盘焦点”**的核心需求提供隔离并发、人机共存与安全护栏，并对外并列服务两大主力入口与一个可选桥接层：

- **🔌 [DeepSeek Harness 原生 CUA 插件](packages/dsh-cua-linux/README.md)**（`dsh-deepin-cua`，**DSH 推荐方式**）：直接对接 `@deepseek-ai/dsh-cua`，开箱解锁 `cua_run_code` 持久化对象、按应用授权弹窗、Wayland 后台单窗抓帧、AT-SPI2 Level 4 语义操作与 `heldInputs` 异常自动释放。
- **🧰 标准 MCP Server**（`deepin-computer-use`，**Antigravity App 等客户端推荐方式**）：47 个开箱即用工具，兼容 Antigravity、Claude Desktop、Cursor、Codex 与 DeepSeek Harness。
- **🧩 `trycua/cua` 兼容适配器**：零依赖 `DeepinCuaInterface` / `DeepinCuaComputer`（详见 [docs/CUA_ADAPTER.md](docs/CUA_ADAPTER.md)）。

```mermaid
flowchart LR
  DSH["DeepSeek Harness<br/>(dsh-deepin-cua)"] --> Helper["dsh_helper<br/>(NDJSON stdio)"]
  MCP["MCP Clients<br/>(Claude / Cursor / Antigravity / DSH)"] --> Server["MCP Server<br/>(deepin-computer-use)"]
  CUA["trycua/cua<br/>(DeepinCuaInterface)"] --> Core
  Helper --> Core["deepin_computer_use 运行时"]
  Server --> Core
  Core --> Wayland["Treeland Wayland<br/>ext_image_copy_capture / toplevel_v3 / virtual_keyboard / data_control"]
  Core --> ATSPI["AT-SPI 2.0 + /dev/uinput<br/>语义直达 + 绝对坐标指针"]
  Core --> Vision["RapidOCR + SoM + Grounding<br/>本地文字定位 / 编号标注"]
  Core --> Iso["Headless 虚拟桌面 + bwrap<br/>完全绝缘后台执行"]
```

---

## 快速开始

### 方式 A：DeepSeek Harness 原生 CUA 插件（推荐）

1. **安装 Python 运行时后端**（确保 `python3 >= 3.10`）：

```bash
pip install "git+https://github.com/penguy-up/linux-computer-use.git"
# 如需 AT-SPI 语义树（推荐，Deepin/Debian 系统）：
sudo apt install python3-gi gir1.2-atspi-2.0
```

2. **一键安装 DSH 插件**（从 [GitHub Releases](https://github.com/penguy-up/linux-computer-use/releases) 获取预构建 `.tgz`）：

```bash
dsh plugin add https://github.com/penguy-up/linux-computer-use/releases/latest/download/dsh-deepin-cua.tgz
```

3. **重启 DeepSeek Harness 服务/应用**后，即可在 **设置 → 插件 → 自动电脑操作** 中管理权限，并在对话中使用原生 `cua` / `cua_run_code`。详见 [packages/dsh-cua-linux/README.md](packages/dsh-cua-linux/README.md)。

---

### 方式 B：通用 MCP 服务接入

#### 1. 安装（三选一）

```bash
# 方式 1：源码安装（推荐，完整支持 AT-SPI 与 scripts/run_server.sh 自动切组）
git clone https://github.com/penguy-up/linux-computer-use.git
cd linux-computer-use
pip install -e ".[ocr]"   # 或基础安装: pip install -e .

# 方式 2：pip 全局命令
pip install "deepin-computer-use[ocr] @ git+https://github.com/penguy-up/linux-computer-use.git"

# 方式 3：uvx 零克隆体验（隔离环境不含系统 python3-gi，AT-SPI 自动优雅降级）
uvx --from git+https://github.com/penguy-up/linux-computer-use.git deepin-computer-use --doctor
```

#### 2. 配置客户端

<details>
<summary>点击展开：Claude Desktop / Antigravity / Codex / Cursor / DeepSeek Harness MCP 配置</summary>

- **Claude Desktop / Antigravity / Codex / Cursor (`mcpServers`)**

```json
{
  "mcpServers": {
    "deepin-computer-use": {
      "command": "/path/to/linux-computer-use/scripts/run_server.sh",
      "args": [],
      "env": {
        "WAYLAND_DISPLAY": "treeland.socket",
        "DISPLAY": ":1"
      }
    }
  }
}
```

> 若通过 `pip` 安装，可将 `"command"` 改为 `"deepin-computer-use"`；若使用 `uvx`，可设 `"command": "uvx"`、`"args": ["--from", "git+https://github.com/penguy-up/linux-computer-use.git", "deepin-computer-use"]`。

- **DeepSeek Harness (`dsh` MCP 接入)**
  - **图形界面**：**连接器 → 添加 MCP 服务器 → 本地命令**，命令填 `/path/to/linux-computer-use/scripts/run_server.sh`（或 `deepin-computer-use`），环境变量可选 `WAYLAND_DISPLAY=treeland.socket`、`DISPLAY=:1`、`DCU_HITL_MODE=confirm`。
  - **配置文件（`cordis.patch.yml`）**：

```yaml
- insert:
  - id: mcp-deepin-computer-use
    name: '@deepseek-ai/dsh-mcp-client'
    config:
      serverName: deepin_cua
      transport: stdio
      command: /path/to/linux-computer-use/scripts/run_server.sh
      args: []
      env:
        WAYLAND_DISPLAY: treeland.socket
        DISPLAY: ':1'
      toolCallTimeoutMs: 60000
```

</details>

---

## 核心特性

- **⚡ Wayland 原生高效截图 & 后台单窗口捕获**：支持 `ext_image_copy_capture_manager_v1`（SHM 全屏输出 + `zwp_linux_dmabuf_v1` + `libgbm` **后台被遮挡单窗口抓帧**），并保留 `grim -` 内存管道自动降级；支持等比缩放、区域裁切、JPEG/PNG 压缩及体积控制。
- **🪟 Treeland v3 窗口、工作区与多屏 HiDPI 管理**：原生集成 `treeland_foreign_toplevel_manager_v3`（含 `pid`/`identifier`/`outputs`/`parent_identifier`/`states`）、`treeland_output_manager_v2` 主屏识别、`zxdg_output_manager_v1` 分数缩放归一化、`ext_workspace_manager_v1` 虚拟工作区管理及 `treeland_compositor_action_v1` 安全合成器动作。
- **🔍 本地 OCR + Set-of-Mark (SoM) + 可插拔视觉 Grounding**：可选集成 `rapidocr-onnxruntime`（`pip install -e ".[ocr]"`）提供 `find_text`、`click_text`、`wait_for_text`，支持 `active_window_only` 后台窗口定向 OCR 与 64-bit 感知哈希（dHash）帧缓存；`screenshot(som=true)` 自动融合 AT-SPI 与 OCR 绘制编号框并配合 `click_mark` 精确点击；并通过 `DCU_GROUNDING_BACKEND`（`omniparser` / `uitars`）+ `DCU_GROUNDING_URL` 支持纯图标定位。
- **📐 归一化坐标与轻量动作回传**：坐标工具支持 `coordinate_space="normalized"`（`0–1000` 空间自动映射至目标桌面/虚拟屏逻辑分辨率），动作工具支持 `return_screenshot=true` 以轻量 JPEG 实时回传画面。
- **🛡️ 零抢占 / 不扰民模式 (Non-Disruptive Mode)**：
  - **AT-SPI 纯语义输入与点击**：通过 `set_accessibility_text` 与 `perform_accessibility_action`，直接经由 D-Bus 接口在后台向目标控件写入文本或触发动作，**完全不移动物理鼠标，不抢夺键盘焦点**。
  - **光标保护与焦点保护**：物理点击/拖拽支持 `restore_cursor` 瞬态复位；击键/输入支持 `restore_focus` 自动恢复原焦点窗口。
  - **Headless 虚拟桌面与 `bwrap` 沙箱**：提供 `create_isolated_desktop` / `launch_isolated_app(sandbox=True)`（支持 Treeland Headless、`labwc`、`sway`、`weston`），实现 `desktop_id` / `socket_path` 全链路隔离，彻底与宿主桌面绝缘。
- **🔒 HITL 安全护栏与审计回放**：支持 `DCU_HITL_MODE`（`off` / `confirm` / `strict`）高危操作确认钩子（`needs_user_confirmation=true`），以及 `DCU_AUDIT_LOG` JSONL 日志与 `DCU_AUDIT_KEYFRAMES=1` 关键帧 HTML 回放报告。
- **🔐 隐私与协议安全基线（v1.8.0）**：AT-SPI 密码框（`PASSWORD_TEXT`）硬屏蔽脱敏与子树跳过、SoM 排除与 `perform_accessibility_action` 拦截；基于 `(pid, /proc/<pid>/stat start_time)` 的进程指纹防复用绑定；以及 `protocol/dsh-helper.v1.json` 协议单一真源与五段耗时诊断打点。
- **⌨️ 持久化 Wayland 虚拟键盘、原生剪贴板与绝对坐标指针**：纯 Python 持久化连接 `zwp_virtual_keyboard_manager_v1`（零 fork + 首键丢失预热 + 独立 `sendKeyEvent`）与 `ext_data_control_manager_v1`（毫秒级中文粘贴与剪贴板自动还原），配合 `/dev/uinput` 绝对坐标指针设备，支持 `x86_64` / `arm64` / `loongarch64` 多架构零编译分发。

---

## 支持的 MCP Tools（47 个）

<details>
<summary>点击展开完整 MCP 工具清单（截图 / 窗口 / 键鼠 / 视觉 OCR / 无障碍 / 隔离虚拟桌面 / 诊断）</summary>

| 工具名称 | 描述 |
| :--- | :--- |
| `screenshot` | 截取屏幕、指定显示器（`output`）或后台单窗口（`window`）画面，支持缩放、格式（png/jpeg）、压缩质量、矩形裁切、光标显示及 `som=true` 编号标注。 |
| `open_app` | 按应用名、`.desktop` ID 或二进制唤醒/启动应用（等效 macOS `open -a`）。 |
| `list_windows` | 列出当前桌面所有活动的 Wayland 与 XWayland 顶层窗口（含 `app_id`、标题、`pid`、`identifier`、`outputs`、`parent_identifier` 与实时状态）。 |
| `get_active_window` | 获取当前正在前台聚焦/激活的应用名称与窗口标题。 |
| `focus_window` | 通过 `identifier`、`app_id` 或标题关键词聚焦并激活目标窗口。 |
| `close_window` | 通过 `identifier`、`app_id` 或标题关闭指定窗口。 |
| `maximize_window` | 最大化指定窗口。 |
| `minimize_window` | 最小化指定窗口。 |
| `wait_for_window` | 轮询等待匹配 `app_id`、标题、`identifier` 或进程名的窗口出现。 |
| `list_workspaces` | 通过 `ext_workspace_manager_v1` 列出虚拟工作区及激活状态。 |
| `switch_workspace` | 按名称、ID、序号或 `prev`/`next` 切换虚拟工作区。 |
| `compositor_action` | 触发安全的 Treeland 合成器动作（如 `show_desktop`、`toggle_multitask_view`、`workspace_1..12`、`zoom_in/out/reset`）。 |
| `mouse_move` | 移动光标至绝对逻辑坐标 `(x, y)`。 |
| `mouse_click` | 在指定坐标点击鼠标（支持左键/右键/中键，支持 `restore_cursor` 光标自动复位防抢占）。 |
| `mouse_down` / `mouse_up` | 按下与释放鼠标按键。 |
| `release_all_buttons` | 释放所有当前处于按住状态的鼠标按键。 |
| `mouse_drag` | 从起始坐标平滑拖拽至结束坐标（支持 `restore_cursor` 光标自动复位）。 |
| `mouse_scroll` | 滚动鼠标滚轮（垂直方向或水平方向）。 |
| `press_key` | 发送单个按键或组合快捷键（支持 `restore_focus` 自动恢复用户焦点）。 |
| `type_text` | 向输入框输入文本（支持直接传入 `app_name` 与 `element` 走 AT-SPI 语义输入，或设置 `restore_focus` 恢复焦点）。 |
| `get_clipboard` | 读取当前 Wayland 剪贴板 UTF-8 文本内容。 |
| `set_clipboard` | 向 Wayland 剪贴板写入 UTF-8 文本（支持 `DCU_AUDIT_REDACT_TEXT=1` 脱敏）。 |
| `batch_actions` | 在单次请求中顺序执行最多 20 个动作，支持步骤间延迟、遇错即停及 HITL 预检。 |
| `get_keyboard_state` | 查询全局 Caps Lock 与 Num Lock 锁定状态。 |
| `find_text` | 基于本地 RapidOCR 在全屏或后台窗口中查找文字并返回逻辑坐标。 |
| `click_text` | 基于本地 RapidOCR 定位文字并点击中心坐标。 |
| `wait_for_text` | 轮询等待目标文字出现在屏幕或指定窗口中。 |
| `click_mark` | 点击最近一次 `screenshot(som=true)` 返回的编号元素 `mark_id`。 |
| `locate_element` | 通过可插拔视觉 Grounding（OmniParser v2 / UI-TARS）按自然语言或图标描述定位控件坐标。 |
| `click_element` | 通过可插拔视觉 Grounding 定位图标或控件并点击中心坐标。 |
| `wait` | 等待指定毫秒数（可选附带截图）。 |
| `wait_for_screen_change` | 基于 64-bit dHash 感知哈希等待屏幕/窗口/区域画面变化（可选 `settle_ms` 稳定等待）。 |
| `set_accessibility_text` | **【零扰民】** 直接通过 AT-SPI 向控件注入文本，**不移动光标、不切走焦点**。 |
| `perform_accessibility_action` | **【零扰民】** 直接通过 AT-SPI 触发控件语义动作（点击、展开等），**无需鼠标光标参与**。 |
| `get_cursor_position` | 获取当前鼠标光标所在坐标。 |
| `get_screen_size` | 获取逻辑与物理桌面分辨率、主屏缩放因子及显示器数量。 |
| `list_displays` | 列出所有活动显示器的逻辑/物理分辨率、位置偏移及 HiDPI 分数缩放因子。 |
| `list_accessible_apps` | 列出在 AT-SPI 辅助功能总线上注册的所有应用程序。 |
| `get_accessibility_tree` | 提取全局或指定应用的 UI 控件层次结构与边界框。 |
| `create_isolated_desktop` | 启动独立的 Headless Wayland 虚拟桌面（支持 `treeland`、`labwc`、`sway`、`weston`）。 |
| `list_isolated_desktops` | 列出当前活跃的隔离虚拟桌面及其 `desktop_id` 与 `socket_path`。 |
| `stop_isolated_desktop` | 停止并清理指定的隔离虚拟桌面会话。 |
| `launch_isolated_app` | 在独立隔离环境或虚拟桌面中拉起应用（支持 `bwrap` 沙箱），不与宿主桌面冲突。 |
| `list_isolated_apps` | 列出所有正在运行的隔离应用实例。 |
| `stop_isolated_app` | 终止指定的隔离应用。 |
| `doctor` | 输出系统与 Treeland 环境的健康度诊断报告。 |

</details>

---

## 系统环境与权限配置

1. **确认桌面会话环境变量**（Deepin OS V25 / 27 Treeland 默认通常为 `WAYLAND_DISPLAY=treeland.socket`、`DISPLAY=:1`、`XDG_RUNTIME_DIR=/run/user/$(id -u)`）：

```bash
echo "WAYLAND_DISPLAY=$WAYLAND_DISPLAY DISPLAY=$DISPLAY XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"
```

2. **开启 AT-SPI 无障碍支持**（可选，推荐——启用零抢占语义控制）：

```bash
gsettings set org.gnome.desktop.interface toolkit-accessibility true
```

3. **配置 `/dev/uinput` 硬件鼠标指针权限**（可选；键盘、窗口、截屏与 AT-SPI 无需额外权限）：

```bash
./scripts/setup_permissions.sh
```

> 使用 `scripts/run_server.sh` 或 `scripts/dsh_cua_helper.sh` 会自动通过 `sg input` 切入 `input` 组；若直接通过全局命令 `deepin-computer-use` 启动，请在运行脚本后注销并重新登录以加载 `input` 组权限。

4. **环境体检与截图验证**：

```bash
deepin-computer-use --doctor
deepin-computer-use --screenshot test.png
```

---

## HITL 安全护栏、审计日志与可选配置

> **当前安全姿态提示（v1.8.5）**：`DCU_HITL_MODE` 与 `DCU_AUDIT_LOG` 默认关闭且当前仅在 **MCP 壳**生效；双 Esc 急停、锁屏拒绝（`SESSION_LOCKED`）与 `heldInputs` 释放当前仅在 **DSH helper 壳**生效；`DCU_INPUT_GAP_MS` 默认为 `0`（关闭，需显式配置）。护栏正在按路线图合核（S3：MCP 壳退化为 helper 协议翻译层）以实现三壳对等，完整威胁模型与限制请见 [docs/SECURITY.md](docs/SECURITY.md)。

```bash
export DCU_HITL_MODE=confirm          # off (默认) | confirm (高危快捷键/破坏性命令/支付删除关键词) | strict (额外拦截关闭窗口与停止隔离会话)
export DCU_HITL_REQUIRE_TOKEN=1       # 可选：强制要求服务端签发的一次性 confirmation_token（防注入）
export DCU_AUDIT_LOG=/tmp/dcu-audit.jsonl
export DCU_AUDIT_KEYFRAMES=1          # 可选：保存每次含截图工具返回的关键帧图像至 keyframes/
export DCU_AUDIT_REDACT_TEXT=1        # 可选：对 type_text / set_accessibility_text 的文本内容脱敏
export DCU_GROUNDING_BACKEND=uitars   # 可选：omniparser | uitars
export DCU_GROUNDING_URL=http://127.0.0.1:8001/v1/chat/completions
export DCU_TOOL_GROUPS=capture,input,windowing,vision  # 可选：按分组裁剪暴露给 MCP 客户端的工具集

# 一键导出审计日志与关键帧为单文件 HTML 回放报告
python3 -m deepin_computer_use --export-audit /tmp/dcu-audit.jsonl --output /tmp/replay.html
```

---

## 常见问题排查

| 现象 | 原因 | 解决方法 |
| :--- | :--- | :--- |
| 鼠标点击无响应或报 `/dev/uinput` 权限不足 | 当前进程未加入 `input` 用户组 | 运行 `./scripts/setup_permissions.sh`，并使用 `scripts/run_server.sh` 或重新登录桌面。 |
| `get_accessibility_tree` 返回空或节点极少 | 系统未开启无障碍或目标为 Electron/自绘应用 | 执行 `gsettings set org.gnome.desktop.interface toolkit-accessibility true`；自绘应用可结合 `find_text` / `screenshot(som=true)`。 |
| 后台 `screenshot` 提示 `WINDOW_MINIMIZED` | Treeland 对最小化窗口暂停合成帧 | 先调用 `focus_window` / `window.show()` 恢复窗口，或使用 `create_isolated_desktop` 在虚拟桌面中运行。 |
| 找不到 Wayland socket | 客户端环境变量与当前桌面会话不一致 | 检查终端 `echo $WAYLAND_DISPLAY` 并在配置 `env` 中对齐。 |

---

## 项目文档

- [项目宪章](docs/PROJECT_CHARTER.md)：背景、需求、目标、负面清单与指标。
- [架构总览](docs/ARCHITECTURE.md)：一核多壳架构与协议设计。
- [安全策略](docs/SECURITY.md)：安全护栏与隐私基线。
- [贡献与发布规范](CONTRIBUTING.md)：开发环境、测试、提交与发版规范。
- [演进路线图](docs/EVOLUTION_ROADMAP.md)：已完成里程碑与下一步规划。
- [trycua 适配器](docs/CUA_ADAPTER.md)：trycua/cua 适配器使用说明。
- 运行单元测试：

```bash
pytest -v
```

## 开源协议

本项目采用 [Apache-2.0 License](LICENSE) 协议开源。
