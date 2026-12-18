#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

export PYTHONPATH="$REPO_DIR${PYTHONPATH:+:$PYTHONPATH}"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-treeland.socket}"
export DISPLAY="${DISPLAY:-:1}"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export PYTHONUNBUFFERED=1

if [ ! -w /dev/uinput ] && getent group input >/dev/null 2>&1; then
    if id -nG "$USER" 2>/dev/null | grep -qw input; then
        if [ "$#" -gt 0 ]; then
            printf -v _dcu_args '%q ' "$@"
            exec sg input -c "python3 -m deepin_computer_use.dsh_helper ${_dcu_args}"
        fi
        exec sg input -c "python3 -m deepin_computer_use.dsh_helper"
    fi
fi

exec python3 -m deepin_computer_use.dsh_helper "$@"
