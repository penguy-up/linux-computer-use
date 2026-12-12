"""Isolated virtual desktop and sandboxed app management."""

from .session import (
    build_bwrap_command,
    create_isolated_desktop,
    detect_headless_compositors,
    launch_isolated_app,
    list_isolated_apps,
    list_isolated_desktops,
    resolve_desktop_socket,
    stop_isolated_app,
    stop_isolated_desktop,
)

__all__ = [
    "build_bwrap_command",
    "create_isolated_desktop",
    "detect_headless_compositors",
    "launch_isolated_app",
    "list_isolated_apps",
    "list_isolated_desktops",
    "resolve_desktop_socket",
    "stop_isolated_app",
    "stop_isolated_desktop",
]
