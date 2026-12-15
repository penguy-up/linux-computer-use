# Deepin Computer Use MCP 服务

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Deepin](https://img.shields.io/badge/Deepin%20OS-V25.3.0%20Wayland-0078d7.svg)](https://www.deepin.org/)
[![Compositor](https://img.shields.io/badge/Compositor-Treeland%20(wlroots)-success.svg)](https://github.com/linuxdeepin/treeland)
[![Version](https://img.shields.io/badge/version-v1.6.0-green.svg)](pyproject.toml)

简体中文 | [English](README.en.md)

专门针对 **Deepin OS V25.3.0** 及其 **Treeland** Wayland 合成器深度定制的 [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) **Computer Use（计算机交互操作）** 服务。

本项目借鉴了 [ilysenko/codex-desktop-linux](https://github.com/ilysenko/codex-desktop-linux) 的整体架构理念，与 [linuxdeepin/treeland](https://github.com/linuxdeepin/treeland) 的 Wayland 原生协议完成深度集成，并针对 Agent 自动化交互中**“不与用户争抢物理鼠标与键盘焦点”**的核心需求提供了完整的原生防抢占与语义直达方案。

---

## 核心特性

- **⚡ Wayland 原生高效截图 & 后台单窗口捕获**：支持 `ext_image_copy_capture_manager_v1`（SHM 全屏输出 + `zwp_linux_dmabuf_v1` + `libgbm` **后台被遮挡单窗口抓帧**），并保留 `grim -` 内存管道自动降级；支持等比缩放、区域裁切、JPEG/PNG 压缩及体积控制。
- **🪟 Treeland v3 窗口、工作区与多屏 HiDPI 管理**：原生集成 `treeland_foreign_toplevel_manager_v3`（含 `pid`/`identifier`/`outputs`/`parent_identifier`/`states`）、`treeland_output_manager_v2` 主屏识别、`zxdg_output_manager_v1` 分数缩放归一化、`ext_workspace_manager_v1` 虚拟工作区管理及 `treeland_compositor_action_v1` 安全合成器动作。
- **🔍 本地 OCR + Set-of-Mark (SoM) + 可插拔视觉 Grounding**：可选集成 `rapidocr-onnxruntime`（`pip install -e ".[ocr]"`）提供 `find_text`、`click_text`、`wait_for_text`，支持 `active_window_only` 后台窗口定向 OCR 与 64-bit 感知哈希（dHash）帧缓存；`screenshot(som=true)` 自动融合 AT-SPI 与 OCR 绘制编号框并配合 `click_mark` 精确点击；并通过 `DCU_GROUNDING_BACKEND`（`omniparser` / `uitars`）+ `DCU_GROUNDING_URL` 支持纯图标定位。
- **📐 归一化坐标与轻量动作回传**：坐标工具支持 `coordinate_space="normalized"`（`0–1000` 空间自动映射至目标桌面/虚拟屏逻辑分辨率），动作工具支持 `return_screenshot=true` 以轻量 JPEG 实时回传画面。
- **🛡️ 零抢占 / 不扰民模式 (Non-Disruptive Mode)**：
  - **AT-SPI 纯语义输入与点击**：通过 `set_accessibility_text` 与 `perform_accessibility_action`，直接经由 D-Bus 接口在后台向目标控件写入文本或触发动作，**完全不移动物理鼠标，不抢夺键盘焦点**。
  - **光标保护机制 (Cursor Guard)**：物理点击与拖拽支持 `restore_cursor` 参数，在毫秒级瞬态动作完成后瞬间将物理鼠标指针复原回原坐标，绝不打乱用户当前鼠标轨迹。
  - **焦点保护机制 (Focus Guard)**：击键与文本输入支持 `restore_focus` 参数，操作完成后自动将桌面焦点切回用户原本正在输入的窗口。
  - **Headless 虚拟桌面与 `bwrap` 沙箱**：提供 `create_isolated_desktop` / `list_isolated_desktops` / `stop_isolated_desktop`（支持 Treeland Headless、`labwc`、`sway`、`weston`）与 `launch_isolated_app(sandbox=True)`，实现 `desktop_id` / `socket_path` 全链路隔离，彻底与当前宿主桌面绝缘。
- **🔒 HITL 安全护栏与审计回放**：支持 `DCU_HITL_MODE`（`off` / `confirm` / `strict`）高危操作确认钩子（需确认时返回 `needs_user_confirmation=true`，经用户确认后带 `confirmed=true` 重放），以及 `DCU_AUDIT_LOG` JSONL 操作日志与 `DCU_AUDIT_KEYFRAMES=1` 关键帧落盘回放。
- **🔌 兼容 `trycua/cua` 生态适配器**：内置零依赖 `DeepinCuaInterface` / `DeepinCuaComputer`（详见 [docs/CUA_ADAPTER.md](docs/CUA_ADAPTER.md)），支持直连主桌面或指向隔离虚拟桌面。
- **⌨️ 持久化 Wayland 虚拟键盘与原生剪贴板**：纯 Python 持久化连接 `zwp_virtual_keyboard_manager_v1`（零 fork + 首键丢失预热）与 `ext_data_control_manager_v1`（毫秒级中文粘贴与剪贴板自动还原），支持 `treeland_keyboard_state_notify_v1`（Caps/Num Lock 状态感知），并保留 `wtype` / `wl-copy` 回退。
- **🖱️ 高精度鼠标与指针控制**：支持基于 `/dev/uinput` 的绝对坐标指针设备，将逻辑桌面像素精确映射到屏幕，并具备 `ydotool` 与 XWayland `xdotool` 回退机制。
- **♿ AT-SPI 无障碍组件树提取**：集成 Linux AT-SPI 2.0，可遍历当前系统及目标应用的 UI 控件树、获取控件边界坐标、获取当前前台激活窗口（`get_active_window`）。
- **🩺 自带 Doctor 系统诊断**：提供 CLI 和 MCP 工具级别的自检报告，覆盖操作系统、Treeland 合成器、Wayland 协议可用性、权限状态和辅助功能总线。
- **📦 纯 Python 多架构分发（`x86_64` / `arm64` / `loongarch64`）**：全链路采用原生 Python Wayland 协议，不捆绑平台预编译二进制（`py3-none-any`）；如需旧版命令行兜底，可通过 `apt install grim wl-clipboard` 按需安装。

---

## 支持的 MCP Tools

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

---

## 安装说明

### 环境要求

- **操作系统**：Deepin OS V25（Treeland Wayland 合成器）
- **Python**：`>= 3.10`
- **系统依赖（可选）**：
  - AT-SPI 无障碍树与纯语义输入依赖系统 GI 绑定：`sudo apt install python3-gi gir1.2-atspi-2.0`
  - 旧版命令行兜底（通常无需安装）：`sudo apt install grim wl-clipboard`

### 方式一：源码安装（推荐，完整支持 AT-SPI 与 `run_server.sh`）

```bash
git clone https://github.com/penguy-up/linux-computer-use.git
cd linux-computer-use

# 基础安装（仅 Pillow + evdev）
pip install -e .

# 或含本地 RapidOCR 引擎（推荐，启用 find_text / click_text / wait_for_text）
pip install -e ".[ocr]"
```

### 方式二：通过 `pip` 直接从 GitHub 安装

安装后可直接使用全局命令 `deepin-computer-use` 启动：

```bash
pip install "git+https://github.com/penguy-up/linux-computer-use.git"
# 如需本地 OCR：
# pip install "deepin-computer-use[ocr] @ git+https://github.com/penguy-up/linux-computer-use.git"
```

### 方式三：使用 `uvx` 零克隆直接运行

```bash
uvx --from git+https://github.com/penguy-up/linux-computer-use.git deepin-computer-use --doctor
```

> **提示**：`uvx` 会在隔离的虚拟环境中运行，不包含系统级 `python3-gi`（AT-SPI 语义树会优雅降级为不可用，其余截图、窗口、键鼠与 OCR 能力均正常可用）。如需完整 AT-SPI 与 `sg input` 自动切组，推荐使用**方式一**并配合 `scripts/run_server.sh`。

---

## 安装后配置

### 1. 确认桌面会话环境变量

在目标桌面会话终端中确认以下变量：

```bash
echo "WAYLAND_DISPLAY=$WAYLAND_DISPLAY DISPLAY=$DISPLAY XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"
```

Deepin V25 Treeland 默认通常为 `WAYLAND_DISPLAY=treeland.socket`、`DISPLAY=:1`、`XDG_RUNTIME_DIR=/run/user/$(id -u)`。若您的环境不同（如 `wayland-0`），请在下方 MCP 客户端 `env` 中按实际值填写。

### 2. 开启 AT-SPI 无障碍支持（可选，推荐）

如需使用 `get_accessibility_tree`、`set_accessibility_text`、`perform_accessibility_action` 等零抢占语义控制能力，确保系统辅助功能已开启：

```bash
gsettings set org.gnome.desktop.interface toolkit-accessibility true
```

### 3. 配置 `/dev/uinput` 硬件鼠标指针权限（可选）

键盘输入、窗口控制、截屏捕获和 AT-SPI 辅助功能树提取**完全无需 root 权限**即可直接工作。如需启用内核级 `/dev/uinput` 绝对坐标模拟指针，运行一次权限配置脚本：

```bash
./scripts/setup_permissions.sh
```

> **提示**：使用 `scripts/run_server.sh` 启动时会自动通过 `sg input` 切入 `input` 组（立即生效）；若通过 `deepin-computer-use` 全局命令或 `uvx` 启动，请在运行上述脚本后注销并重新登录桌面会话以加载 `input` 用户组权限。

### 4. 环境体检与截图验证

```bash
deepin-computer-use --doctor
# 或源码目录内：python3 -m deepin_computer_use --doctor

deepin-computer-use --screenshot test.png
```

### 5. 配置 MCP 客户端

#### A. Claude Desktop / Antigravity / Codex / Cursor (`mcpServers`)

- **方式 1（源码目录，`run_server.sh` 推荐）**：自动处理 `input` 用户组与 Wayland 默认环境变量：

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

- **方式 2（`pip` 全局命令或 `uvx`）**：若已通过 `pip install` 安装，可将 `command` 直接设为 `"deepin-computer-use"`；若使用 `uvx` 零克隆启动，可设为：

```json
{
  "mcpServers": {
    "deepin-computer-use": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/penguy-up/linux-computer-use.git",
        "deepin-computer-use"
      ],
      "env": {
        "WAYLAND_DISPLAY": "treeland.socket",
        "DISPLAY": ":1"
      }
    }
  }
}
```

#### B. DeepSeek Harness (`dsh`)

- **方式一：原生 Computer Use 插件（`@penguy-up/dsh-cua-linux`，推荐）**

  直接对接 `@deepseek-ai/dsh-cua` 原生管道，在 Linux（Deepin 25 / Treeland Wayland + AT-SPI2）上启用与 macOS/Windows 一致的原生 CUA 体验（`cua_run_code` 持久化对象、按应用授权弹窗、Wayland 后台单窗口抓帧、AT-SPI2 Level 4 零打扰语义操作、`heldInputs` 跨回合按键追踪与异常自动释放）。

  在目标 DSH Profile（如 `~/.dsh/profiles/web/package.json`）中添加依赖并加入 `dsh.profile.bundles`：

  ```json
  {
    "dependencies": {
      "@penguy-up/dsh-cua-linux": "link:/path/to/linux-computer-use/packages/dsh-cua-linux"
    },
    "dsh": {
      "profile": {
        "bundles": [
          "@penguy-up/dsh-cua-linux"
        ]
      }
    }
  }
  ```

  执行 `pnpm install --offline --no-frozen-lockfile` 并运行 `~/.dsh/restart.sh` 重启即可生效。详见 [packages/dsh-cua-linux/README.md](packages/dsh-cua-linux/README.md)。

- **方式二：MCP 服务接入**
  - **图形界面配置**：进入 **连接器 → 添加 MCP 服务器**，将连接方式切换为 **「本地命令」**，填写：
    - **名称**：`deepin_cua`
    - **命令**：`/path/to/linux-computer-use/scripts/run_server.sh`（或 `deepin-computer-use`）
    - **参数**：留空
    - **环境变量**（可选）：`WAYLAND_DISPLAY=treeland.socket`、`DISPLAY=:1`、`DCU_HITL_MODE=confirm`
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

---

## HITL 安全护栏、审计日志与可选配置

可通过环境变量启用敏感操作人工确认（Human-in-the-Loop）、全链路审计回放、可插拔视觉 Grounding 与工具分组裁剪：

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

## 运行单元测试

```bash
pytest -v
```

---

## 开源协议

本项目采用 [Apache-2.0 License](LICENSE) 协议开源。
