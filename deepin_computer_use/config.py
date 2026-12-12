"""Configuration and environment detection for Deepin Computer Use."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path

# Base directories
PACKAGE_ROOT = Path(__file__).parent.resolve()
PROJECT_ROOT = PACKAGE_ROOT.parent.resolve()
BUNDLED_BIN_DIR = PROJECT_ROOT / "bin"
VENDOR_DIR = PACKAGE_ROOT / "vendor"

# Add vendor directory to sys.path if present
import sys
if VENDOR_DIR.exists() and str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))


def find_executable(name: str) -> str | None:
    """Find executable by checking system PATH and standard dirs first, then bundled bin on x86_64."""
    # 1. Check system PATH (native distro packages always win)
    system_path = shutil.which(name)
    if system_path:
        return system_path

    # 2. Check common user / system directories
    user_local_bin = str(Path.home() / ".local" / "bin" / name)
    for fallback in [f"/usr/bin/{name}", f"/usr/local/bin/{name}", user_local_bin]:
        if os.path.isfile(fallback) and os.access(fallback, os.X_OK):
            return fallback

    # 3. Check bundled bin dir only on x86_64 (bin/ contains x86-64 ELFs)
    if platform.machine().lower() in ("x86_64", "amd64"):
        bundled_path = BUNDLED_BIN_DIR / name
        if bundled_path.is_file() and os.access(bundled_path, os.X_OK):
            return str(bundled_path)

    return None


# Environment variables
WAYLAND_DISPLAY = os.environ.get("WAYLAND_DISPLAY", "treeland.socket")
XDG_RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
DISPLAY = os.environ.get("DISPLAY", ":1")


def wayland_env(socket_path: str | None = None) -> dict[str, str]:
    """Return a copy of os.environ with Wayland/X11 display variables populated."""
    env = dict(os.environ)
    if socket_path:
        if os.path.isabs(socket_path):
            env["XDG_RUNTIME_DIR"] = os.path.dirname(socket_path)
            env["WAYLAND_DISPLAY"] = os.path.basename(socket_path)
        else:
            env["XDG_RUNTIME_DIR"] = XDG_RUNTIME_DIR
            env["WAYLAND_DISPLAY"] = socket_path
        env.pop("DISPLAY", None)
        return env

    env["WAYLAND_DISPLAY"] = WAYLAND_DISPLAY
    env["XDG_RUNTIME_DIR"] = XDG_RUNTIME_DIR
    env["DISPLAY"] = DISPLAY
    return env

# Binaries
GRIM_BIN = find_executable("grim")
WLRCTL_BIN = find_executable("wlrctl")
WTYPE_BIN = find_executable("wtype")
WL_COPY_BIN = find_executable("wl-copy")
XDOTOOL_BIN = find_executable("xdotool")

# Default image / screenshot constraints
DEFAULT_MAX_WIDTH = 1920
DEFAULT_MAX_HEIGHT = 1080
DEFAULT_JPEG_QUALITY = 80
DEFAULT_SCREENSHOT_FORMAT = "png"
MAX_PAYLOAD_BYTES = 4 * 1024 * 1024  # 4 MB
