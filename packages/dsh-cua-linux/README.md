# @penguy-up/dsh-cua-linux

Native Linux (Deepin 25 / Treeland Wayland + AT-SPI2) Computer Use Agent (CUA) provider for [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness).

面向 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 的 Linux（Deepin 25 / Treeland Wayland + AT-SPI2）原生 Computer Use 插件。

## Features / 核心特性

- **Full `@deepseek-ai/dsh-cua` Integration**: Implements `installCua()` with `cua_run_code` persistent TypeScript objects, per-application authorization prompts, XDG icon resolution, and `computer-use` skill registration.
- **Background Window Capture**: Captures target windows in the background via Wayland `ext_image_copy_capture_manager_v1` / DMA-BUF without stealing focus.
- **AT-SPI2 Level 4 Non-Disruptive Control**: Supports app-level and window-level accessibility trees with `showDiff` incremental diffs, `invoke()`, `performAction()`, `setValue()`, and `selectText()`.
- **System Input & Held-Input Safety**: Dispatches pointer events via `/dev/uinput` and keyboard events via `zwp_virtual_keyboard_manager_v1` (`sendKeyEvent` + `heldInputs` tracking with automatic reverse-order release on cancel/exit), plus Wayland clipboard backup/restore for `paste()`.

## Requirements / 环境要求

- Linux Wayland desktop (Deepin 25 / Treeland recommended)
- Python >= 3.10 with `python3 -m deepin_computer_use.dsh_helper` dependencies (`Pillow`, `evdev`, `python3-gi`, `gir1.2-atspi-2.0`)
- DeepSeek Harness (`@deepseek-ai/dsh` `>= 0.3.0-rc.2`)

## Installation / 安装

1. Clone this repository and ensure `scripts/dsh_cua_helper.sh` is executable:

```bash
git clone https://github.com/penguy-up/linux-computer-use.git
```

2. Link `@penguy-up/dsh-cua-linux` into your DSH profile (e.g. `~/.dsh/profiles/web/package.json`):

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

3. Install and restart DSH:

```bash
cd ~/.dsh/profiles/web && pnpm install --offline --no-frozen-lockfile
~/.dsh/restart.sh
```

## Cordis Bundle

Declared via `dsh.bundle.patch` (`./cordis.patch.yml`), which enables `ui-cua` on Linux and mounts `cua-linux` (`@penguy-up/dsh-cua-linux`) with `agentPreset: ptc` and `offerSkill: true`.
