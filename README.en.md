# Deepin Computer Use MCP Server

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Deepin](https://img.shields.io/badge/Deepin%20OS-V25.3.0%20Wayland-0078d7.svg)](https://www.deepin.org/)
[![Compositor](https://img.shields.io/badge/Compositor-Treeland%20(wlroots)-success.svg)](https://github.com/linuxdeepin/treeland)
[![Version](https://img.shields.io/badge/version-v1.6.0-green.svg)](pyproject.toml)

[简体中文](README.md) | English

A production-ready [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server implementing **Computer Use** specifically tailored for **Deepin OS V25.3.0** running the **Treeland** Wayland compositor.

Inspired by [ilysenko/codex-desktop-linux](https://github.com/ilysenko/codex-desktop-linux) and deeply integrated with [linuxdeepin/treeland](https://github.com/linuxdeepin/treeland). Now features complete **Non-Disruptive Mode** designed so agents do not compete with or hijack the user's active keyboard focus or physical mouse cursor.

---

## Features

- **⚡ Native Wayland Screencopy & Background Window Capture**: Uses `ext_image_copy_capture_manager_v1` (SHM output capture + `zwp_linux_dmabuf_v1` & `libgbm` occluded-safe background per-window capture) with `grim -` stdout pipe fallback. Supports downscaling, cropping, JPEG/PNG format selection, and payload size bounds.
- **🪟 Treeland v3 Window, Workspace & HiDPI Management**: Native integration with `treeland_foreign_toplevel_manager_v3` (`pid`, `identifier`, `outputs`, `parent_identifier`, `states`), `treeland_output_manager_v2` primary display detection, `zxdg_output_manager_v1` fractional-scale normalization, `ext_workspace_manager_v1` virtual workspaces, and `treeland_compositor_action_v1` safe actions.
- **🔍 Local OCR + Set-of-Mark (SoM) + Pluggable Grounding**: Optional `rapidocr-onnxruntime` (`pip install -e ".[ocr]"`) powers `find_text`, `click_text`, and `wait_for_text` with `active_window_only` scoping and a 64-bit perceptual dHash frame cache; `screenshot(som=true)` overlays numbered AT-SPI + OCR marks for `click_mark`; and `DCU_GROUNDING_BACKEND` (`omniparser` | `uitars`) + `DCU_GROUNDING_URL` enable pluggable icon grounding.
- **📐 Normalized Coordinates & Action Screenshot Return**: Coordinate tools support `coordinate_space="normalized"` (`0–1000` mapped to host or isolated display dimensions), and action tools support `return_screenshot=true` for lightweight JPEG feedback.
- **🛡️ Non-Disruptive Mode (Zero-Hijack)**:
  - **AT-SPI Direct Semantic Input & Actions**: Directly inject text via `set_accessibility_text` or trigger semantic button clicks via `perform_accessibility_action` over D-Bus **without moving the physical mouse cursor or stealing active keyboard focus**.
  - **Cursor Guard**: Mouse clicks and drags accept `restore_cursor: true`, instantly snapping the physical mouse cursor back to where the user had it within milliseconds.
  - **Focus Guard**: Keyboard input and typing accept `restore_focus: true`, returning active window focus back to the user's active application after typing.
  - **Headless Virtual Desktop & `bwrap` Sandbox**: Built-in `create_isolated_desktop`, `list_isolated_desktops`, `stop_isolated_desktop` (supporting Headless Treeland, `labwc`, `sway`, `weston`), and `launch_isolated_app(sandbox=True)` provide end-to-end `desktop_id` / `socket_path` isolation without disturbing the primary desktop.
- **🔒 HITL Safety Guard & Audit Trail**: Configurable `DCU_HITL_MODE` (`off` / `confirm` / `strict`) gates high-risk actions (`needs_user_confirmation=true`, re-invokable with `confirmed=true`), paired with `DCU_AUDIT_LOG` JSONL recording and `DCU_AUDIT_KEYFRAMES=1` keyframe snapshots.
- **🔌 `trycua/cua` Compatible Adapter**: Zero-dependency `DeepinCuaInterface` / `DeepinCuaComputer` (see [docs/CUA_ADAPTER.md](docs/CUA_ADAPTER.md)) supporting both the primary desktop and isolated virtual desktops.
- **⌨️ Persistent Wayland Virtual Keyboard & Native Clipboard**: Pure-Python persistent `zwp_virtual_keyboard_manager_v1` (zero-fork with Shift warmup) and `ext_data_control_manager_v1` clipboard (sub-ms UTF-8 paste & restore), plus `treeland_keyboard_state_notify_v1` Caps/Num Lock detection and `wtype`/`wl-copy` fallbacks.
- **🖱️ Precision Mouse & Pointer Control**: Supports `/dev/uinput` absolute direct pointer mapping to desktop logical resolution, with fallbacks to `ydotool` and XWayland `xdotool`.
- **♿ AT-SPI Accessibility Tree**: Direct Python AT-SPI 2.0 integration to inspect running application widget hierarchies, retrieve UI element bounds, active focused window (`get_active_window`), and trigger semantic UI actions.
- **🩺 Built-in Doctor Diagnostics**: CLI and MCP tool to report environment readiness across OS version, Treeland compositor status, Wayland protocols, input permissions, and accessibility bus.
- **📦 Pure-Python Multi-Arch Packaging (`x86_64` / `arm64` / `loongarch64`)**: Powered by native Python Wayland protocol bindings with zero bundled platform ELF binaries (`py3-none-any`); optional distro CLI fallbacks (`grim`, `wl-clipboard`) can be installed via `apt`.

---

## Architecture Overview

```
+-------------------------------------------------------+
|              MCP Client (Claude, Codex, AGY)          |
+-------------------------------------------------------+
                           |
                     JSON-RPC (stdio)
                           v
+-------------------------------------------------------+
|             deepin-computer-use MCP Server            |
|  [Non-Disruptive: CursorGuard, FocusGuard, Isolation] |
+-------------------------------------------------------+
   |             |               |                  |
   v             v               v                  v
Screenshot   Windowing       Input Engine       AT-SPI Tree
(grim)       (wlrctl)        (wtype / uinput)   (gi.Atspi)
   |             |               |                  |
   +-------------+---------------+------------------+
                 |
                 v
   Deepin 25 Treeland Wayland Compositor & Linux Kernel
```

---

## Supported MCP Tools

| Tool Name | Description |
| :--- | :--- |
| `screenshot` | Capture screen, specific display (`output`), or background window (`window`) with scale, format, quality, crop rect, cursor overlay, and `som=true` Set-of-Mark annotation. |
| `open_app` | Open, wake from tray/dock, or focus a desktop application (macOS `open -a` equivalent). |
| `list_windows` | Enumerate all running Wayland and XWayland toplevel windows on Treeland (with `app_id`, title, `pid`, `identifier`, `outputs`, `parent_identifier`, and live states). |
| `get_active_window` | Get current active application and window title. |
| `focus_window` | Bring a window to front and activate focus by `identifier`, `app_id`, or title. |
| `close_window` | Request closing a window by `identifier`, `app_id`, or title. |
| `maximize_window` | Maximize a window. |
| `minimize_window` | Minimize a window. |
| `wait_for_window` | Poll until a window matching `app_id`, title, `identifier`, or process name appears. |
| `list_workspaces` | List virtual workspaces via `ext_workspace_manager_v1`. |
| `switch_workspace` | Switch workspace by name, id, 1-based index, or `prev`/`next`. |
| `compositor_action` | Trigger a safe Treeland compositor action (`show_desktop`, `toggle_multitask_view`, `workspace_1..12`, `zoom_in/out/reset`). |
| `mouse_move` | Move cursor to absolute logical `(x, y)` coordinate. |
| `mouse_click` | Click at `(x, y)` (supports `restore_cursor` for Cursor Guard). |
| `mouse_down` / `mouse_up` | Press and release mouse buttons. |
| `release_all_buttons` | Release any mouse buttons currently held down. |
| `mouse_drag` | Drag with mouse from start coordinate to end coordinate (supports `restore_cursor`). |
| `mouse_scroll` | Scroll vertical or horizontal mouse wheel. |
| `press_key` | Send key or hotkey combo (supports `restore_focus` for Focus Guard). |
| `type_text` | Type literal string (supports semantic `app_name`/`element` and `restore_focus`). |
| `get_clipboard` | Read current UTF-8 text from the Wayland clipboard. |
| `set_clipboard` | Write UTF-8 text to the Wayland clipboard (supports `DCU_AUDIT_REDACT_TEXT=1` redaction). |
| `batch_actions` | Execute up to 20 MCP tool actions sequentially in one round-trip with HITL pre-flight checks. |
| `get_keyboard_state` | Query global Caps Lock and Num Lock state. |
| `find_text` | Locate text on screen or inside a window via local RapidOCR and return logical coordinates. |
| `click_text` | Locate text via local RapidOCR and click its center. |
| `wait_for_text` | Poll until target text appears on screen or in a window. |
| `click_mark` | Click a numbered Set-of-Mark element from the last `screenshot(som=true)`. |
| `locate_element` | Locate a UI element or icon by natural-language description via pluggable VisualGrounder (OmniParser v2 / UI-TARS). |
| `click_element` | Locate a UI element or icon via pluggable VisualGrounder and click its center. |
| `wait` | Wait for specified milliseconds (optionally returning a screenshot). |
| `wait_for_screen_change` | Wait for screen, window, or region visual dHash changes (with optional `settle_ms` stability). |
| `set_accessibility_text` | **[Non-Disruptive]** Set text directly via AT-SPI without stealing focus or moving cursor. |
| `perform_accessibility_action`| **[Non-Disruptive]** Trigger semantic action (click, toggle) via AT-SPI without moving mouse. |
| `create_isolated_desktop` | Start an isolated Headless Wayland virtual desktop (`treeland`, `labwc`, `sway`, `weston`). |
| `list_isolated_desktops` | List active isolated virtual desktops with their `desktop_id` and `socket_path`. |
| `stop_isolated_desktop` | Stop and clean up an isolated virtual desktop session. |
| `launch_isolated_app` | Launch an application in an isolated environment or virtual desktop (with optional `bwrap` sandbox). |
| `list_isolated_apps` | List running isolated applications. |
| `stop_isolated_app` | Terminate an isolated application by PID. |
| `get_cursor_position`| Retrieve current cursor coordinate. |
| `get_screen_size` | Get logical and physical desktop dimensions and primary display scale. |
| `list_displays` | List all active displays with logical/physical resolutions, positions, and HiDPI fractional scales. |
| `list_accessible_apps`| List all applications active on Linux AT-SPI accessibility bus. |
| `get_accessibility_tree`| Extract full or application-specific UI widget hierarchy and bounds. |
| `doctor` | Output full diagnostics report on Treeland and system integration. |

---

## Installation

### Prerequisites

- **OS**: Deepin OS V25 (Treeland Wayland compositor)
- **Python**: `>= 3.10`
- **System packages (optional)**:
  - For AT-SPI accessibility tree & zero-hijack semantic input: `sudo apt install python3-gi gir1.2-atspi-2.0`
  - Legacy CLI fallbacks (usually not needed): `sudo apt install grim wl-clipboard`

### Option 1: From Source (Recommended for full AT-SPI + `run_server.sh`)

```bash
git clone https://github.com/penguy-up/linux-computer-use.git
cd linux-computer-use

# Core install (Pillow + evdev only)
pip install -e .

# Or with local RapidOCR support (recommended for find_text / click_text / wait_for_text)
pip install -e ".[ocr]"
```

### Option 2: Direct `pip` Install from GitHub

Installs the `deepin-computer-use` CLI entrypoint:

```bash
pip install "git+https://github.com/penguy-up/linux-computer-use.git"
# With local OCR:
# pip install "deepin-computer-use[ocr] @ git+https://github.com/penguy-up/linux-computer-use.git"
```

### Option 3: Zero-Clone with `uvx`

```bash
uvx --from git+https://github.com/penguy-up/linux-computer-use.git deepin-computer-use --doctor
```

> **Note**: `uvx` runs inside an isolated virtual environment without system `python3-gi`, so AT-SPI tools gracefully degrade while screenshots, windowing, input, and OCR work normally. For full AT-SPI support and automatic `sg input` group switching, use **Option 1** with `scripts/run_server.sh`.

---

## Post-Install Configuration

### 1. Verify Desktop Session Environment

In your target desktop terminal, inspect your session variables:

```bash
echo "WAYLAND_DISPLAY=$WAYLAND_DISPLAY DISPLAY=$DISPLAY XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"
```

On Deepin V25 Treeland, defaults are typically `WAYLAND_DISPLAY=treeland.socket`, `DISPLAY=:1`, and `XDG_RUNTIME_DIR=/run/user/$(id -u)`. If your session uses a different socket (e.g. `wayland-0`), pass that value in your MCP client `env`.

### 2. Enable AT-SPI Accessibility (Optional, Recommended)

For zero-hijack semantic tools (`get_accessibility_tree`, `set_accessibility_text`, `perform_accessibility_action`), ensure toolkit accessibility is enabled:

```bash
gsettings set org.gnome.desktop.interface toolkit-accessibility true
```

### 3. Configure `/dev/uinput` Pointer Permissions (Optional)

Keyboard input, window management, screenshot capture, and AT-SPI tree inspection require **no root permissions**. To enable the kernel-level `/dev/uinput` absolute pointer, run the one-time setup script:

```bash
./scripts/setup_permissions.sh
```

> **Note**: `scripts/run_server.sh` automatically switches into the `input` group via `sg input` (no re-login needed). If you launch via the `deepin-computer-use` CLI or `uvx`, log out and back in once after running the script so your desktop session picks up the `input` group.

### 4. Diagnostics & Screenshot Verification

```bash
deepin-computer-use --doctor
# Or from source: python3 -m deepin_computer_use --doctor

deepin-computer-use --screenshot screenshot.png
```

### 5. Configure MCP Clients

#### A. Claude Desktop / Antigravity / Codex / Cursor (`mcpServers`)

- **Option 1 (From source with `run_server.sh`, recommended)**: handles `input` group and Wayland defaults automatically:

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

- **Option 2 (`pip` CLI or `uvx`)**: if installed via `pip`, set `"command": "deepin-computer-use"`. For zero-clone `uvx`:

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

- **Option 1: Native Computer Use Plugin (`@penguy-up/dsh-cua-linux`, recommended)**

  Plugs directly into `@deepseek-ai/dsh-cua` to enable the native CUA experience on Linux (Deepin 25 / Treeland Wayland + AT-SPI2): persistent `cua_run_code` objects, per-application authorization prompts, Wayland background window capture, AT-SPI2 Level 4 non-disruptive semantic actions, and `heldInputs` tracking with automatic release on cancellation/exit.

  Add the package to your DSH profile (e.g. `~/.dsh/profiles/web/package.json`) under `dependencies` and `dsh.profile.bundles`:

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

  Then run `pnpm install --offline --no-frozen-lockfile` in the profile directory and restart DSH (`~/.dsh/restart.sh`). See [packages/dsh-cua-linux/README.md](packages/dsh-cua-linux/README.md) for details.

- **Option 2: MCP Server (`stdio`)**
  - **UI Setup**: Open **Connectors → Add MCP Server**, switch connection type to **Local Command (`stdio`)**, and set:
    - **Name**: `deepin_cua`
    - **Command**: `/path/to/linux-computer-use/scripts/run_server.sh` (or `deepin-computer-use`)
    - **Args**: *(empty)*
    - **Env** (optional): `WAYLAND_DISPLAY=treeland.socket`, `DISPLAY=:1`, `DCU_HITL_MODE=confirm`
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

---

## HITL Safety Guard, Audit Log & Optional Env Config

Enable human-in-the-loop confirmation, JSONL + keyframe audit logging, pluggable visual grounding, and tool-group filtering via environment variables:

```bash
export DCU_HITL_MODE=confirm          # off (default) | confirm (destructive hotkeys/commands/payment keywords) | strict (also gates closing windows & stopping isolated sessions)
export DCU_HITL_REQUIRE_TOKEN=1       # Optional: require one-time server-issued confirmation_token
export DCU_AUDIT_LOG=/tmp/dcu-audit.jsonl
export DCU_AUDIT_KEYFRAMES=1          # Optional: save returned screenshot keyframes under keyframes/
export DCU_AUDIT_REDACT_TEXT=1        # Optional: redact text payloads in type_text / set_accessibility_text logs
export DCU_GROUNDING_BACKEND=uitars   # Optional: omniparser | uitars
export DCU_GROUNDING_URL=http://127.0.0.1:8001/v1/chat/completions
export DCU_TOOL_GROUPS=capture,input,windowing,vision  # Optional: restrict exposed MCP tool groups

# Export audit log & keyframes as a self-contained HTML replay report
python3 -m deepin_computer_use --export-audit /tmp/dcu-audit.jsonl --output /tmp/replay.html
```

---

## Running Tests

```bash
pytest -v
```

---

## License

Licensed under the [Apache-2.0 License](LICENSE).
