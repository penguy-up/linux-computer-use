#!/usr/bin/env bash
set -euo pipefail

# Setup permissions for /dev/uinput on Deepin OS.
# Enables direct hardware absolute mouse and pointer simulation, and grants
# access to DRM render nodes when present (otherwise background single-window
# capture falls back to SHM-only).

echo "=== Configuring /dev/uinput permissions for user $(whoami) ==="

USER="${USER:-$(id -un)}"

# 1. Ensure the uinput kernel module is loaded.
if [[ ! -e /dev/uinput ]]; then
  echo "/dev/uinput not found; trying to load the uinput module..."
  sudo modprobe uinput || true
fi
if [[ ! -e /dev/uinput ]]; then
  echo "错误：内核无 uinput 模块（no uinput module in this kernel），无法继续。" >&2
  exit 1
fi

# 2. Persist module auto-load across reboots.
echo "Ensuring uinput loads at boot via /etc/modules-load.d/uinput.conf..."
echo uinput | sudo tee /etc/modules-load.d/uinput.conf >/dev/null

# 3. udev rule for /dev/uinput.
RULE_PATH="/etc/udev/rules.d/99-uinput.rules"
echo "Creating udev rule: $RULE_PATH"
sudo bash -c "cat << 'EOF' > $RULE_PATH
KERNEL==\"uinput\", GROUP=\"input\", MODE=\"0660\"
EOF"
echo "Reloading udev rules..."
sudo udevadm control --reload-rules
sudo udevadm trigger

# 4. Add the user to the input group (idempotent).
if ! id -nG "$USER" | grep -qw input; then
  echo "Adding user $USER to group input..."
  sudo usermod -aG input "$USER"
fi

# 5. DRM render nodes (optional): GPU-accelerated capture path.
shopt -s nullglob
render_nodes=(/dev/dri/renderD*)
shopt -u nullglob
if ((${#render_nodes[@]} > 0)); then
  if getent group render >/dev/null 2>&1; then
    echo "Creating udev rule for DRM render nodes: /etc/udev/rules.d/99-dcu-render.rules"
    echo 'KERNEL=="renderD*", GROUP="render", MODE="0660"' | sudo tee /etc/udev/rules.d/99-dcu-render.rules >/dev/null
    sudo udevadm control --reload-rules
    sudo udevadm trigger
    if ! id -nG "$USER" | grep -qw render; then
      echo "Adding user $USER to group render..."
      sudo usermod -aG render "$USER"
    fi
  else
    echo "警告：发现 DRM render 节点但系统无 render 组，跳过 render 规则。" >&2
  fi
else
  echo "提示：未发现 DRM render 节点，后台单窗抓帧将退化为 SHM-only。"
fi

# 6. Apply permissions for the current session (device existence already guaranteed above).
echo "Setting permissions on /dev/uinput for current session..."
sudo chgrp input /dev/uinput
sudo chmod 660 /dev/uinput

echo "=== Permission setup complete! ==="
echo "Note: 请重新登录，组权限才会在所有 shell 中永久生效（log out and back in）。"
