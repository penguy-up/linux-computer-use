"""Treeland window management for Deepin."""

from .launcher import open_app
from .treeland import (
    FocusGuard,
    close_window,
    focus_window,
    get_active_window,
    list_windows,
    maximize_window,
    minimize_window,
    wait_for_window,
)

__all__ = [
    "FocusGuard",
    "open_app",
    "get_active_window",
    "list_windows",
    "focus_window",
    "close_window",
    "maximize_window",
    "minimize_window",
    "wait_for_window",
]
