"""Treeland Wayland toplevel window management."""

from __future__ import annotations

import os
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from ..config import WLRCTL_BIN, wayland_env
from ..wayland.toplevels import (
    get_active_toplevel,
    list_toplevels,
    perform_toplevel_action,
)
from .dde_dock import activate_dock_app


class FocusGuard:
    """Context manager to preserve and restore user active window focus around automated actions.
    
    When enabled, records which application/window is currently focused before executing an
    action, and automatically re-focuses it upon exit.
    """

    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.orig_app: Optional[str] = None
        self.orig_win: Optional[str] = None

    def __enter__(self):
        if self.enabled:
            try:
                self.orig_app, self.orig_win = get_active_window()
            except Exception:
                pass
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.enabled and (self.orig_app or self.orig_win):
            try:
                if self.orig_win and focus_window(self.orig_win):
                    return
                if self.orig_app:
                    focus_window(self.orig_app)
            except Exception:
                pass


def _resolve_window(target: str) -> Tuple[Optional[str], Optional[str]]:
    """Find matching (app_id, title) from list_windows by app_id or title substring."""
    target_low = target.strip().lower()
    if not target_low:
        return None, None
    for win in list_windows():
        if (
            target_low in win["app_id"].lower()
            or target_low in win["title"].lower()
            or target_low in (win.get("process_name") or "").lower()
        ):
            return win["app_id"], win["title"]
    return None, None


def _build_selectors(target_clean: str, matched_app_id: Optional[str], matched_title: Optional[str]) -> List[str]:
    """Build ordered wlrctl selector candidates."""
    candidates: List[str] = []
    if matched_app_id:
        candidates.append(f"app_id:{matched_app_id}")
    if matched_title:
        candidates.append(f"title:{matched_title}")
    candidates.append(f"app_id:{target_clean}")
    candidates.append(f"title:{target_clean}")
    # Deduplicate while preserving order
    return list(dict.fromkeys(candidates))


def get_active_window() -> Tuple[Optional[str], Optional[str]]:
    """Get (app_id, title) of the active window via Treeland v3, falling back to AT-SPI."""
    try:
        active = get_active_toplevel()
        if active is not None:
            return active
    except Exception:
        pass

    try:
        from ..atspi.tree import get_active_window as atspi_get_active_window
        return atspi_get_active_window()
    except Exception:
        return None, None


def list_windows() -> List[Dict[str, Any]]:
    """List all toplevel windows on Treeland compositor."""
    try:
        toplevels = list_toplevels()
        if toplevels:
            return toplevels
    except Exception:
        pass

    windows: List[Dict[str, Any]] = []
    wlrctl = WLRCTL_BIN or "wlrctl"
    env = wayland_env()

    try:
        res = subprocess.run(
            [wlrctl, "toplevel", "list"],
            env=env,
            capture_output=True,
            text=True,
            timeout=3,
        )
        if res.returncode == 0:
            for idx, line in enumerate(res.stdout.splitlines()):
                line = line.strip()
                if not line:
                    continue
                if ": " in line:
                    app_id, title = line.split(": ", 1)
                else:
                    app_id, title = line, ""
                windows.append({
                    "id": idx + 1,
                    "app_id": app_id.strip(),
                    "title": title.strip(),
                    "backend": "treeland",
                })
            return windows
    except Exception:
        pass

    # Fallback: wmctrl -l
    try:
        res = subprocess.run(["wmctrl", "-l", "-x"], env=wayland_env(), capture_output=True, text=True, timeout=2)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                parts = line.split(maxsplit=4)
                if len(parts) >= 5:
                    wid, desk, wm_class, client, title = parts
                    windows.append({
                        "id": wid,
                        "app_id": wm_class.split(".")[0],
                        "title": title.strip(),
                        "backend": "xwayland",
                    })
    except Exception:
        pass

    return windows


def focus_window(target: str) -> bool:
    """Focus/activate a window by identifier, app_id, or title substring."""
    target_clean = str(target).strip()
    if not target_clean:
        return False

    try:
        if perform_toplevel_action("focus", target_clean):
            return True
    except Exception:
        pass

    wlrctl = WLRCTL_BIN or "wlrctl"
    env = wayland_env()

    # 1. First find window to get exact match
    matched_app_id, matched_title = _resolve_window(target_clean)

    # 2. Try wlrctl toplevel focus
    for selector in _build_selectors(target_clean, matched_app_id, matched_title):
        try:
            res = subprocess.run(
                [wlrctl, "toplevel", "focus", selector],
                env=env,
                capture_output=True,
                timeout=2,
            )
            if res.returncode == 0:
                return True
        except Exception:
            pass

    # 3. Try DDE Dock activate fallback
    if matched_app_id and activate_dock_app(matched_app_id):
        return True

    # 4. Fallback to wmctrl -a
    try:
        res = subprocess.run(["wmctrl", "-a", target_clean], env=env, capture_output=True, timeout=2)
        if res.returncode == 0:
            return True
    except Exception:
        pass

    return False


def _run_toplevel_action(action: str, target: str) -> bool:
    """Run a toplevel action (close/maximize/minimize) via Treeland v3 with wlrctl fallback."""
    target_clean = str(target).strip()
    if not target_clean:
        return False

    try:
        if perform_toplevel_action(action, target_clean):
            return True
    except Exception:
        pass

    wlrctl = WLRCTL_BIN or "wlrctl"
    env = wayland_env()
    matched_app_id, matched_title = _resolve_window(target_clean)

    for selector in _build_selectors(target_clean, matched_app_id, matched_title):
        try:
            res = subprocess.run(
                [wlrctl, "toplevel", action, selector],
                env=env,
                capture_output=True,
                timeout=2,
            )
            if res.returncode == 0:
                return True
        except Exception:
            pass
    return False


def close_window(target: str) -> bool:
    """Close a window by app_id or title substring."""
    return _run_toplevel_action("close", target)


def maximize_window(target: str) -> bool:
    """Maximize a window by app_id or title substring."""
    return _run_toplevel_action("maximize", target)


def minimize_window(target: str) -> bool:
    """Minimize a window by app_id or title substring."""
    return _run_toplevel_action("minimize", target)
