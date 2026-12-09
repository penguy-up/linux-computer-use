"""Treeland window management for Deepin."""

from .treeland import (
    FocusGuard,
    close_window,
    focus_window,
    get_active_window,
    list_windows,
    maximize_window,
    minimize_window,
)

__all__ = [
    "FocusGuard",
    "get_active_window",
    "list_windows",
    "focus_window",
    "close_window",
    "maximize_window",
    "minimize_window",
]
