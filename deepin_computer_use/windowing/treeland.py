"""Treeland Wayland toplevel window management."""

from __future__ import annotations

import os
import subprocess
import time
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

    def __init__(self, enabled: bool = True, socket_path: Optional[str] = None):
        self.enabled = enabled
        self.socket_path = socket_path
        self.orig_x: Optional[int] = None
        self.orig_y: Optional[int] = None

    def __enter__(self):
        if self.enabled:
            try:
                self.orig_app, self.orig_win = (
                    get_active_window(socket_path=self.socket_path)
                    if self.socket_path
                    else get_active_window()
                )
            except Exception:
                pass
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.enabled and (self.orig_app or self.orig_win):
            try:
                if self.orig_win:
                    ok = (
                        focus_window(self.orig_win, socket_path=self.socket_path)
                        if self.socket_path
                        else focus_window(self.orig_win)
                    )
                    if ok:
                        return
                if self.orig_app:
                    if self.socket_path:
                        focus_window(self.orig_app, socket_path=self.socket_path)
                    else:
                        focus_window(self.orig_app)
            except Exception:
                pass


def _resolve_window_info(target: str, socket_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Find matching window dict from list_windows by app_id, title, or process_name substring."""
    target_low = target.strip().lower()
    if not target_low:
        return None
    wins = list_windows(socket_path=socket_path) if socket_path else list_windows()
    for win in wins:
        if (
            target_low in (win.get("app_id") or "").lower()
            or target_low in (win.get("title") or "").lower()
            or target_low in (win.get("process_name") or "").lower()
            or (win.get("identifier") is not None and str(win.get("identifier")).lower() == target_low)
        ):
            return win
    return None


def _resolve_window(target: str, socket_path: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """Find matching (app_id, title) from list_windows by app_id or title substring."""
    win = _resolve_window_info(target, socket_path=socket_path)
    if win is None:
        return None, None
    return win["app_id"], win["title"]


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


def get_active_window(socket_path: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """Get (app_id, title) of the active window via Treeland v3 / wlr v1, falling back to AT-SPI."""
    try:
        active = get_active_toplevel(socket_path=socket_path) if socket_path else get_active_toplevel()
        if active is not None:
            return active
    except Exception:
        pass

    if socket_path is not None:
        return None, None

    try:
        from ..atspi.tree import get_active_window as atspi_get_active_window
        return atspi_get_active_window()
    except Exception:
        return None, None


def list_windows(socket_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """List all toplevel windows on the target Wayland compositor."""
    try:
        toplevels = list_toplevels(socket_path=socket_path) if socket_path else list_toplevels()
        if toplevels or socket_path is not None:
            return toplevels
    except Exception:
        pass

    windows: List[Dict[str, Any]] = []
    wlrctl = WLRCTL_BIN or "wlrctl"
    env = wayland_env(socket_path=socket_path) if socket_path else wayland_env()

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

    if socket_path is not None:
        return windows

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


def focus_window(target: str, socket_path: Optional[str] = None) -> bool:
    """Focus/activate a window by identifier, app_id, or title substring."""
    target_clean = str(target).strip()
    if not target_clean:
        return False

    try:
        ok = (
            perform_toplevel_action("focus", target_clean, socket_path=socket_path)
            if socket_path
            else perform_toplevel_action("focus", target_clean)
        )
        if ok:
            return True
    except Exception:
        pass

    wlrctl = WLRCTL_BIN or "wlrctl"
    env = wayland_env(socket_path=socket_path) if socket_path else wayland_env()

    # 1. First find window to get exact match
    matched_info = _resolve_window_info(target_clean, socket_path=socket_path)
    if matched_info is not None:
        matched_app_id = matched_info.get("app_id")
        matched_title = matched_info.get("title")
        is_minimized = bool(matched_info.get("minimized")) or ("minimized" in (matched_info.get("states") or []))
    else:
        matched_app_id, matched_title = None, None
        is_minimized = False

    # 2. Try wlrctl toplevel (unminimize first if minimized) then focus
    for selector in _build_selectors(target_clean, matched_app_id, matched_title):
        if is_minimized:
            try:
                subprocess.run(
                    [wlrctl, "toplevel", "unminimize", selector],
                    env=env,
                    capture_output=True,
                    timeout=2,
                )
            except Exception:
                pass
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

    if socket_path is not None:
        return False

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


def _run_toplevel_action(action: str, target: str, socket_path: Optional[str] = None) -> bool:
    """Run a toplevel action (close/maximize/minimize) via Treeland v3 / wlr v1 with wlrctl fallback."""
    target_clean = str(target).strip()
    if not target_clean:
        return False

    try:
        ok = (
            perform_toplevel_action(action, target_clean, socket_path=socket_path)
            if socket_path
            else perform_toplevel_action(action, target_clean)
        )
        if ok:
            return True
    except Exception:
        pass

    wlrctl = WLRCTL_BIN or "wlrctl"
    env = wayland_env(socket_path=socket_path) if socket_path else wayland_env()
    matched_app_id, matched_title = _resolve_window(target_clean, socket_path=socket_path)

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


def close_window(target: str, socket_path: Optional[str] = None) -> bool:
    """Close a window by app_id or title substring."""
    return _run_toplevel_action("close", target, socket_path=socket_path)


def maximize_window(target: str, socket_path: Optional[str] = None) -> bool:
    """Maximize a window by app_id or title substring."""
    return _run_toplevel_action("maximize", target, socket_path=socket_path)


def minimize_window(target: str, socket_path: Optional[str] = None) -> bool:
    """Minimize a window by app_id or title substring."""
    return _run_toplevel_action("minimize", target, socket_path=socket_path)


def unminimize_window(target: str, socket_path: Optional[str] = None) -> bool:
    """Unminimize (restore) a window by app_id or title substring."""
    return _run_toplevel_action("unminimize", target, socket_path=socket_path)


def wait_for_window(
    query: str,
    timeout_ms: int = 10000,
    poll_interval_ms: int = 250,
    socket_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Poll list_windows until a window matching `query` appears or timeout expires."""
    q_low = str(query).strip().lower()
    if not q_low:
        raise ValueError("wait_for_window requires a non-empty query")

    timeout_clamped = max(0, min(int(timeout_ms), 60000))
    poll_clamped = max(50, min(int(poll_interval_ms), 5000))

    t0 = time.monotonic()
    deadline = t0 + timeout_clamped / 1000.0

    while True:
        wins = list_windows(socket_path=socket_path) if socket_path else list_windows()
        for win in wins:
            haystacks = (
                str(win.get("app_id") or "").lower(),
                str(win.get("title") or "").lower(),
                str(win.get("identifier") or "").lower(),
                str(win.get("process_name") or "").lower(),
            )
            if any(q_low in h for h in haystacks):
                return {
                    "found": True,
                    "query": query,
                    "elapsed_ms": int((time.monotonic() - t0) * 1000),
                    "window": win,
                }

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {
                "found": False,
                "query": query,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
                "window": None,
            }
        time.sleep(min(poll_clamped / 1000.0, remaining))
