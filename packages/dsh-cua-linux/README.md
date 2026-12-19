# dsh-deepin-cua

Native Linux (Deepin 25 / 27 Treeland Wayland + AT-SPI2) Computer Use Agent (CUA) provider for [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness).

面向 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 的 Linux（Deepin 25 / 27 Treeland Wayland + AT-SPI2）原生 Computer Use 插件。

## Features / 核心特性

- **Full `@deepseek-ai/dsh-cua` Integration**: Implements `installCua()` with `cua_run_code` persistent TypeScript objects, per-application authorization prompts, XDG icon resolution, and `computer-use` skill registration.
- **Background Window Capture**: Captures target windows in the background via Wayland `ext_image_copy_capture_manager_v1` / DMA-BUF without stealing focus.
- **AT-SPI2 Level 4 Non-Disruptive Control**: Supports app-level and window-level accessibility trees with `showDiff` incremental diffs, `invoke()`, `performAction()`, `setValue()`, and `selectText()`.
- **System Input, Kill Switch & Held-Input Safety**: Dispatches pointer events via `/dev/uinput` and keyboard events via `zwp_virtual_keyboard_manager_v1` (`sendKeyEvent` + `heldInputs` tracking with automatic reverse-order release on cancel/exit), global double-Esc emergency kill switch, and Wayland clipboard backup/restore for `paste()`.

## Requirements / 环境要求

- Linux Wayland desktop (Deepin 25 / 27 Treeland recommended)
- Python `>= 3.10` with `deepin-computer-use` (`Pillow`, `evdev`, `python3-gi`, `gir1.2-atspi-2.0`)
- DeepSeek Harness (`@deepseek-ai/dsh` `>= 0.3.0-rc.2`, verified on `0.3.0-rc.4`)

## Installation / 安装

### Option 1: One-Click Install from GitHub Release (Recommended / 推荐)

1. Install the Python runtime backend:

```bash
pip install "git+https://github.com/penguy-up/linux-computer-use.git"
# Recommended on Deepin/Debian for AT-SPI2 accessibility trees:
sudo apt install python3-gi gir1.2-atspi-2.0
```

2. Install the prebuilt plugin tarball via `dsh plugin add`:

```bash
dsh plugin add https://github.com/penguy-up/linux-computer-use/releases/latest/download/dsh-deepin-cua.tgz
```

3. Restart your DeepSeek Harness service/app, then open **Settings → Plugins → Computer Use** to verify system status.

### Option 2: Local Source Link (Development / 本地开发)

1. Clone the repository and link `packages/dsh-cua-linux` in your DSH profile `package.json`:

```json
{
  "dependencies": {
    "dsh-deepin-cua": "link:/path/to/linux-computer-use/packages/dsh-cua-linux"
  },
  "dsh": {
    "profile": {
      "bundles": [
        "dsh-deepin-cua"
      ]
    }
  }
}
```

2. Run `pnpm install --offline --no-frozen-lockfile` in the profile directory and restart DeepSeek Harness.

## Post-Install Setup & Diagnostics / 环境配置与体检

```bash
# Enable AT-SPI2 accessibility (recommended for Level 4 background control)
gsettings set org.gnome.desktop.interface toolkit-accessibility true

# Optional: grant /dev/uinput access for hardware absolute pointer.
# If installed via `dsh plugin add` (.tgz without cloning this repo), scripts/ is not present locally;
# either run the script from a cloned checkout or add your user to the `input` group and re-login:
#   sudo usermod -aG input "$USER"
./scripts/setup_permissions.sh

# Verify Wayland protocols, AT-SPI2, and permissions
deepin-computer-use --doctor
```

## Notes / 注意事项

- **4-Level Disruption**: Prefer Level 4 AT-SPI2 (`invoke`, `setValue`, `selectText`) before foreground activation (`app.activate()`) or system input (`useSystemInput: true`).
- **Minimized Windows**: On Treeland Wayland, minimized windows suspend frame composition and return `WINDOW_MINIMIZED` on `screenshot()`; call `window.show()` first if needed.
- **Cordis Bundle**: Declared via `dsh.bundle.patch` (`./cordis.patch.yml`), enabling `ui-cua` on Linux and mounting `cua-linux` (`dsh-deepin-cua`) with `agentPreset: ptc` and `offerSkill: true`.
