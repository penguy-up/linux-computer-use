# Deepin Computer Use (Linux Wayland / Treeland CUA Runtime)

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![CI](https://github.com/penguy-up/linux-computer-use/actions/workflows/ci.yml/badge.svg)](https://github.com/penguy-up/linux-computer-use/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/penguy-up/linux-computer-use?color=green)](https://github.com/penguy-up/linux-computer-use/releases)
[![Deepin](https://img.shields.io/badge/Deepin%20OS-V25%20%2F%2027%20Wayland-0078d7.svg)](https://www.deepin.org/)
[![Compositor](https://img.shields.io/badge/Compositor-Treeland%20(wlroots)-success.svg)](https://github.com/linuxdeepin/treeland)

[简体中文](README.md) | English

A native **Deepin OS V25 / 27 (Treeland Wayland)** **Computer Use** runtime for any agent host — architected around **"One Core, Multiple Surfaces · Human-Agent Coexistence"**.

Implemented in pure Python (`py3-none-any`, zero bundled native binaries) over native Wayland/Treeland protocols and AT-SPI2, it is designed so AI agents never hijack the user's physical mouse or keyboard focus, serving two primary integration paths plus one optional adapter:

- **🔌 [Native DeepSeek Harness CUA Plugin](packages/dsh-cua-linux/README.md)** (`dsh-deepin-cua`, **recommended for DSH**): Plugs directly into `@deepseek-ai/dsh-cua` for persistent `cua_run_code` objects, per-application authorization prompts, Wayland background window capture, AT-SPI2 Level 4 semantic actions, and `heldInputs` auto-release.
- **🧰 Standard MCP Server** (`deepin-computer-use`, **recommended for Antigravity App & other MCP clients**): 47 tools compatible with Antigravity, Claude Desktop, Cursor, Codex, and DeepSeek Harness.
- **🧩 `trycua/cua` Adapter**: Zero-dependency `DeepinCuaInterface` / `DeepinCuaComputer` (see [docs/CUA_ADAPTER.md](docs/CUA_ADAPTER.md)).

```mermaid
flowchart LR
  DSH["DeepSeek Harness<br/>(dsh-deepin-cua)"] --> Helper["dsh_helper<br/>(NDJSON stdio)"]
  MCP["MCP Clients<br/>(Claude / Cursor / Antigravity / DSH)"] --> Server["MCP Server<br/>(deepin-computer-use)"]
  CUA["trycua/cua<br/>(DeepinCuaInterface)"] --> Core
  Helper --> Core["deepin_computer_use Runtime"]
  Server --> Core
  Core --> Wayland["Treeland Wayland<br/>ext_image_copy_capture / toplevel_v3 / virtual_keyboard / data_control"]
  Core --> ATSPI["AT-SPI 2.0 + /dev/uinput<br/>Semantic Control + Absolute Pointer"]
  Core --> Vision["RapidOCR + SoM + Grounding<br/>Local Text Location / Set-of-Mark"]
  Core --> Iso["Headless Virtual Desktop + bwrap<br/>Fully Isolated Background Execution"]
```

---

## Quick Start

### Option A: Native DeepSeek Harness CUA Plugin (Recommended)

1. **Install the Python runtime backend** (`python3 >= 3.10`):

```bash
pip install "git+https://github.com/penguy-up/linux-computer-use.git"
# Recommended on Deepin/Debian for AT-SPI2 accessibility trees:
sudo apt install python3-gi gir1.2-atspi-2.0
```

2. **Install the prebuilt DSH plugin** from [GitHub Releases](https://github.com/penguy-up/linux-computer-use/releases):

```bash
dsh plugin add https://github.com/penguy-up/linux-computer-use/releases/latest/download/dsh-deepin-cua.tgz
```

3. **Restart your DeepSeek Harness service/app**, then manage permissions under **Settings → Plugins → Computer Use** and use `cua` / `cua_run_code` in sessions. See [packages/dsh-cua-linux/README.md](packages/dsh-cua-linux/README.md).

---

### Option B: Standard MCP Server

#### 1. Installation

```bash
# Option 1: From source (recommended for AT-SPI & scripts/run_server.sh group switching)
git clone https://github.com/penguy-up/linux-computer-use.git
cd linux-computer-use
pip install -e ".[ocr]"   # or base install: pip install -e .

# Option 2: Global pip install
pip install "deepin-computer-use[ocr] @ git+https://github.com/penguy-up/linux-computer-use.git"

# Option 3: Zero-clone uvx (isolated venv excludes system python3-gi; AT-SPI degrades gracefully)
uvx --from git+https://github.com/penguy-up/linux-computer-use.git deepin-computer-use --doctor
```

#### 2. Configure MCP Clients

<details>
<summary>Expand: Claude Desktop / Antigravity / Codex / Cursor / DeepSeek Harness MCP Config</summary>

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

> If installed via `pip`, set `"command": "deepin-computer-use"`. For `uvx`, set `"command": "uvx"` and `"args": ["--from", "git+https://github.com/penguy-up/linux-computer-use.git", "deepin-computer-use"]`.

- **DeepSeek Harness (`dsh` MCP)**
  - **UI**: **Connectors → Add MCP Server → Local Command (`stdio`)**, command `/path/to/linux-computer-use/scripts/run_server.sh` (or `deepin-computer-use`), optional env `WAYLAND_DISPLAY=treeland.socket`, `DISPLAY=:1`, `DCU_HITL_MODE=confirm`.
  - **Config File (`cordis.patch.yml`)**:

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

## Key Features

- **⚡ Native Wayland Capture & Background Window Screenshots**: Uses `ext_image_copy_capture_manager_v1` (SHM output + `zwp_linux_dmabuf_v1` + `libgbm` for **occluded background window capture**) with `grim -` fallback, scaling, cropping, and JPEG/PNG byte-budget compression.
- **🪟 Treeland v3 Window, Workspace & Multi-Monitor HiDPI**: Native `treeland_foreign_toplevel_manager_v3` (`pid`/`identifier`/`outputs`/`parent_identifier`/`states`), `treeland_output_manager_v2` primary display detection, `zxdg_output_manager_v1` fractional scaling normalization, `ext_workspace_manager_v1` workspaces, and `treeland_compositor_action_v1`.
- **🔍 Local OCR + Set-of-Mark (SoM) + Pluggable Visual Grounding**: Optional `rapidocr-onnxruntime` (`pip install -e ".[ocr]"`) powers `find_text`, `click_text`, `wait_for_text`, and 64-bit dHash frame caching; `screenshot(som=true)` merges AT-SPI and OCR into numbered boxes for `click_mark`; `DCU_GROUNDING_BACKEND` (`omniparser` / `uitars`) + `DCU_GROUNDING_URL` enable natural-language icon grounding.
- **📐 Normalized Coordinates & Action Echo**: Supports `coordinate_space="normalized"` (`0–1000` mapped to logical desktop/virtual screen) and `return_screenshot=true` on action tools.
- **🛡️ Non-Disruptive Mode**:
  - **AT-SPI Semantic Control**: `set_accessibility_text` and `perform_accessibility_action` operate over D-Bus without moving the physical mouse or stealing keyboard focus.
  - **Cursor Guard & Focus Guard**: `restore_cursor` and `restore_focus` snap the pointer and active window back immediately after transient actions.
  - **Headless Virtual Desktop & `bwrap` Sandbox**: `create_isolated_desktop` (`treeland`, `labwc`, `sway`, `weston`) and `launch_isolated_app(sandbox=True)` provide full `desktop_id` / `socket_path` isolation.
- **🔒 HITL Safety Guard & Audit Replay**: `DCU_HITL_MODE` (`off` / `confirm` / `strict`), `DCU_AUDIT_LOG` JSONL logs, and `DCU_AUDIT_KEYFRAMES=1` HTML replay export.
- **🔐 Security & Privacy Baseline (v1.8.0)**: Hard-masks AT-SPI `PASSWORD_TEXT` fields (redacted snapshots, skipped children, excluded from SoM, and blocked in `perform_accessibility_action`), enforces `(pid, /proc/<pid>/stat start_time)` process identity binding against PID reuse, and locks the DSH NDJSON contract with `protocol/dsh-helper.v1.json`.
- **⌨️ Persistent Wayland Virtual Keyboard, Clipboard & Absolute Pointer**: Zero-fork `zwp_virtual_keyboard_manager_v1` (with `sendKeyEvent`) and `ext_data_control_manager_v1` clipboard backup/restore, paired with `/dev/uinput` absolute pointer across `x86_64`, `arm64`, and `loongarch64`.

---

## Supported MCP Tools (47)

<details>
<summary>Expand full MCP tool reference</summary>

| Tool Name | Description |
| :--- | :--- |
| `screenshot` | Capture screen, specific display (`output`), or background window (`window`) with scaling, crop, format, cursor, and `som=true`. |
| `open_app` | Open, wake from tray/dock, or focus an application by name, `.desktop` ID, or binary. |
| `list_windows` | List active Wayland/XWayland windows (`app_id`, `title`, `pid`, `identifier`, `outputs`, `parent_identifier`, `states`). |
| `get_active_window` | Get currently focused application name and window title. |
| `focus_window` / `close_window` / `maximize_window` / `minimize_window` | Control windows by `identifier`, `app_id`, or title substring. |
| `wait_for_window` | Poll until a window matching `app_id`, title, `identifier`, or process name appears. |
| `list_workspaces` / `switch_workspace` | List and switch virtual workspaces via `ext_workspace_manager_v1`. |
| `compositor_action` | Trigger safe Treeland compositor actions (`show_desktop`, `toggle_multitask_view`, `workspace_1..12`, `zoom_in/out/reset`). |
| `mouse_move` / `mouse_click` / `mouse_down` / `mouse_up` / `release_all_buttons` / `mouse_drag` / `mouse_scroll` | Absolute logical pointer control with optional `restore_cursor` Cursor Guard. |
| `press_key` / `type_text` | Keyboard shortcuts and text input (supports AT-SPI semantic `app_name`+`element`, clipboard Unicode paste, and `restore_focus`). |
| `get_clipboard` / `set_clipboard` | Read/write Wayland UTF-8 clipboard via `ext_data_control_v1`. |
| `batch_actions` | Execute up to 20 sequential actions in one round-trip with `stop_on_error` and HITL preflight. |
| `get_keyboard_state` | Query global Caps Lock and Num Lock states. |
| `find_text` / `click_text` / `wait_for_text` | Local RapidOCR text search, click, and polling. |
| `click_mark` | Click numbered SoM element from `screenshot(som=true)`. |
| `locate_element` / `click_element` | Locate/click UI controls via OmniParser v2 / UI-TARS grounding. |
| `wait` / `wait_for_screen_change` | Timed wait and 64-bit dHash perceptual screen-change sync (`settle_ms`). |
| `set_accessibility_text` / `perform_accessibility_action` | **Non-disruptive** AT-SPI2 semantic text injection and widget action without cursor/focus hijack. |
| `get_cursor_position` / `get_screen_size` / `list_displays` | Query pointer position and multi-monitor HiDPI logical/physical geometry. |
| `list_accessible_apps` / `get_accessibility_tree` | Enumerate AT-SPI2 apps and extract bounded UI trees with bounds. |
| `create_isolated_desktop` / `list_isolated_desktops` / `stop_isolated_desktop` | Manage Headless Wayland virtual desktops. |
| `launch_isolated_app` / `list_isolated_apps` / `stop_isolated_app` | Launch and manage `bwrap`-sandboxed apps inside isolated environments. |
| `doctor` | Run system, Wayland protocol, permissions, and AT-SPI2 health diagnostics. |

</details>

---

## System & Permission Setup

1. **Verify Wayland session env vars** (Deepin OS V25 / 27 Treeland defaults: `WAYLAND_DISPLAY=treeland.socket`, `DISPLAY=:1`, `XDG_RUNTIME_DIR=/run/user/$(id -u)`):

```bash
echo "WAYLAND_DISPLAY=$WAYLAND_DISPLAY DISPLAY=$DISPLAY XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"
```

2. **Enable AT-SPI2 accessibility** (optional, recommended for non-disruptive control):

```bash
gsettings set org.gnome.desktop.interface toolkit-accessibility true
```

3. **Configure `/dev/uinput` pointer permissions** (optional; keyboard, windowing, capture, and AT-SPI work without root):

```bash
./scripts/setup_permissions.sh
```

> `scripts/run_server.sh` and `scripts/dsh_cua_helper.sh` automatically switch into the `input` group via `sg input`. If using `deepin-computer-use` directly, log out and back in after running `setup_permissions.sh`.

4. **Verify health and capture**:

```bash
deepin-computer-use --doctor
deepin-computer-use --screenshot screenshot.png
```

---

## HITL Safety Guard, Audit Log & Optional Config

> **Current Security Posture (v1.8.5)**: `DCU_HITL_MODE` and `DCU_AUDIT_LOG` default to off and currently apply only to the **MCP shell**; double-Esc kill switch, lock-screen refusal (`SESSION_LOCKED`), and `heldInputs` release currently apply only to the **DSH helper shell**; `DCU_INPUT_GAP_MS` defaults to `0` (opt-in). Unifying all shells onto the helper protocol (S3 "core merge": the MCP shell becomes a thin translator over `dsh-helper.v1.json`) for 3-shell guardrail parity is scheduled on the roadmap; see [docs/SECURITY.md](docs/SECURITY.md) for the full threat model and known limitations.

```bash
export DCU_HITL_MODE=confirm          # off (default) | confirm | strict
export DCU_HITL_REQUIRE_TOKEN=1       # Require server-issued one-time confirmation_token
export DCU_AUDIT_LOG=/tmp/dcu-audit.jsonl
export DCU_AUDIT_KEYFRAMES=1          # Save keyframe images for screenshot-returning calls
export DCU_AUDIT_REDACT_TEXT=1        # Redact typed text in audit logs
export DCU_GROUNDING_BACKEND=uitars   # omniparser | uitars
export DCU_GROUNDING_URL=http://127.0.0.1:8001/v1/chat/completions
export DCU_TOOL_GROUPS=capture,input,windowing,vision

# Export single-file HTML replay report
python3 -m deepin_computer_use --export-audit /tmp/dcu-audit.jsonl --output /tmp/replay.html
```

---

## Troubleshooting

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| Pointer clicks fail with `/dev/uinput` permission denied | Process lacks `input` group | Run `./scripts/setup_permissions.sh` and use `scripts/run_server.sh` or re-login. |
| `get_accessibility_tree` is empty or minimal | Accessibility disabled or Electron/custom-drawn app | Run `gsettings set org.gnome.desktop.interface toolkit-accessibility true`; use `find_text` / `screenshot(som=true)` for custom UIs. |
| Background `screenshot` reports `WINDOW_MINIMIZED` | Treeland suspends frame composition for minimized windows | Call `focus_window` / `window.show()` first, or run inside `create_isolated_desktop`. |
| Wayland socket not found | Client `env` does not match active session | Check `echo $WAYLAND_DISPLAY` and update `env` accordingly. |

---

## Project Docs

- [Project Charter](docs/PROJECT_CHARTER.md): background, requirements, goals, non-goals & metrics.
- [Architecture Overview](docs/ARCHITECTURE.md): one-core-multi-shell architecture & protocol design.
- [Security Policy](docs/SECURITY.md): safety guardrails & privacy baseline.
- [Contributing & Release Guide](CONTRIBUTING.md): dev environment, tests, commits & release rules.
- [Evolution Roadmap](docs/EVOLUTION_ROADMAP.md): landed milestones & next steps.
- [trycua Adapter](docs/CUA_ADAPTER.md): trycua/cua adapter usage.
- Run unit tests:

```bash
pytest -v
```

## License

Licensed under the [Apache-2.0 License](LICENSE).
