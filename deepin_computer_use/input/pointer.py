"""Unified mouse pointer controller with UInput and CLI fallback."""

from __future__ import annotations

import atexit
import os
import subprocess
import time
from typing import Optional, Tuple

from ..config import XDOTOOL_BIN, wayland_env
from ..wayland.virtual_pointer import get_virtual_pointer
from .uinput_device import UInputPointer

# Global singleton instance for pointer device
_uinput_pointer: Optional[UInputPointer] = None
_last_cursor_x: int = 500
_last_cursor_y: int = 500
_held_buttons: set[str] = set()


class CursorGuard:
    """Context manager to preserve and restore cursor position around automated actions.

    On Wayland, tracked coordinates reflect the server's last moved position; when enabled,
    records that position before an action (click, drag, etc.) and restores it upon exit.
    """

    def __init__(self, enabled: bool = True, socket_path: Optional[str] = None):
        self.enabled = enabled
        self.socket_path = socket_path
        self.orig_x: Optional[int] = None
        self.orig_y: Optional[int] = None

    def __enter__(self):
        if self.enabled:
            try:
                self.orig_x, self.orig_y = get_cursor_position()
            except Exception:
                pass
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.enabled and self.orig_x is not None and self.orig_y is not None:
            try:
                time.sleep(0.01)
                if self.socket_path:
                    mouse_move(self.orig_x, self.orig_y, socket_path=self.socket_path)
                else:
                    mouse_move(self.orig_x, self.orig_y)
            except Exception:
                pass


def get_held_buttons() -> set[str]:
    """Return a copy of currently held mouse buttons."""
    return set(_held_buttons)


def release_all_buttons() -> list[str]:
    """Release any mouse buttons currently marked as held down."""
    global _held_buttons
    released = []
    for btn in list(_held_buttons):
        try:
            mouse_up(btn)
            released.append(btn)
        except Exception:
            _held_buttons.discard(btn)
    return released


def _cleanup_uinput() -> None:
    """Close the global UInput pointer device on process exit."""
    global _uinput_pointer
    if _uinput_pointer is not None:
        try:
            _uinput_pointer.close()
        except Exception:
            pass
        _uinput_pointer = None


atexit.register(_cleanup_uinput)


def _find_ydotool_socket() -> Optional[str]:
    """Locate an active ydotool socket for the current user."""
    candidates = [
        os.environ.get("YDOTOOL_SOCKET"),
        "/tmp/.ydotool_socket",
        f"/run/user/{os.getuid()}/.ydotool_socket",
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def get_uinput_pointer(width: Optional[int] = None, height: Optional[int] = None) -> Optional[UInputPointer]:
    """Get or lazily initialize the UInput pointer device using logical multi-monitor geometry."""
    global _uinput_pointer
    if _uinput_pointer is None:
        origin_x = 0
        origin_y = 0
        if width is None or height is None:
            try:
                from ..wayland.outputs import get_desktop_geometry
                geom = get_desktop_geometry()
                w = geom["logical_width"]
                h = geom["logical_height"]
                origin_x = geom["origin_x"]
                origin_y = geom["origin_y"]
            except Exception:
                try:
                    from ..screenshot import get_screen_size
                    w, h = get_screen_size()
                except Exception:
                    w, h = 1920, 1080
            width = width or w
            height = height or h
        try:
            if origin_x or origin_y:
                _uinput_pointer = UInputPointer(width=width, height=height, origin_x=origin_x, origin_y=origin_y)
            else:
                _uinput_pointer = UInputPointer(width=width, height=height)
        except Exception:
            _uinput_pointer = None
    return _uinput_pointer


def _get_isolated_extent(
    socket_path: str,
    screen_width: Optional[int] = None,
    screen_height: Optional[int] = None,
) -> Tuple[int, int]:
    """Resolve (width, height) extent for an isolated Wayland desktop."""
    if screen_width and screen_height:
        return int(screen_width), int(screen_height)
    try:
        from ..wayland.outputs import get_desktop_geometry
        geom = get_desktop_geometry(socket_path=socket_path)
        return int(geom.get("logical_width", 1280)), int(geom.get("logical_height", 720))
    except Exception:
        return int(screen_width or 1280), int(screen_height or 720)


def mouse_move(
    x: int,
    y: int,
    screen_width: Optional[int] = None,
    screen_height: Optional[int] = None,
    socket_path: Optional[str] = None,
) -> bool:
    """Move cursor to (x, y) coordinates."""
    global _last_cursor_x, _last_cursor_y

    if socket_path is not None:
        xe, ye = _get_isolated_extent(socket_path, screen_width, screen_height)
        get_virtual_pointer(socket_path=socket_path).move_to(x, y, xe, ye)
        _last_cursor_x = x
        _last_cursor_y = y
        return True

    # 1. Try uinput absolute pointer
    ptr = get_uinput_pointer(width=screen_width, height=screen_height)
    if ptr:
        try:
            ptr.move_to(x, y)
            _last_cursor_x = x
            _last_cursor_y = y
            return True
        except Exception:
            pass

    # 2. Try ydotool if socket available
    ydotool_sock = _find_ydotool_socket()
    if ydotool_sock:
        try:
            env = dict(os.environ)
            env["YDOTOOL_SOCKET"] = ydotool_sock
            res = subprocess.run(["ydotool", "mousemove", "--absolute", str(x), str(y)], env=env, capture_output=True, timeout=2)
            if res.returncode == 0:
                _last_cursor_x = x
                _last_cursor_y = y
                return True
        except Exception:
            pass

    # 3. Fallback to xdotool
    if XDOTOOL_BIN:
        try:
            res = subprocess.run([XDOTOOL_BIN, "mousemove", str(x), str(y)], env=wayland_env(), capture_output=True, timeout=2)
            if res.returncode == 0:
                _last_cursor_x = x
                _last_cursor_y = y
                return True
        except Exception:
            pass

    raise RuntimeError(f"Failed to move mouse to ({x}, {y}): no working mouse injection backend available")


def mouse_down(button: str = "left", socket_path: Optional[str] = None) -> bool:
    """Press down a mouse button."""
    global _held_buttons
    if socket_path is not None:
        get_virtual_pointer(socket_path=socket_path).button_down(button)
        _held_buttons.add(button)
        return True
    ptr = get_uinput_pointer()
    if ptr:
        try:
            ptr.button_down(button)
            _held_buttons.add(button)
            return True
        except Exception:
            pass

    # Fallback to xdotool
    if XDOTOOL_BIN:
        btn_num = "1" if button == "left" else "3" if button == "right" else "2"
        try:
            res = subprocess.run([XDOTOOL_BIN, "mousedown", btn_num], env=wayland_env(), capture_output=True, timeout=2)
            if res.returncode == 0:
                _held_buttons.add(button)
                return True
        except Exception:
            pass

    raise RuntimeError(f"Failed to press mouse button '{button}': no working mouse injection backend available")


def mouse_up(button: str = "left", socket_path: Optional[str] = None) -> bool:
    """Release a mouse button."""
    global _held_buttons
    if socket_path is not None:
        get_virtual_pointer(socket_path=socket_path).button_up(button)
        _held_buttons.discard(button)
        return True
    ptr = get_uinput_pointer()
    if ptr:
        try:
            ptr.button_up(button)
            _held_buttons.discard(button)
            return True
        except Exception:
            pass

    if XDOTOOL_BIN:
        btn_num = "1" if button == "left" else "3" if button == "right" else "2"
        try:
            res = subprocess.run([XDOTOOL_BIN, "mouseup", btn_num], env=wayland_env(), capture_output=True, timeout=2)
            if res.returncode == 0:
                _held_buttons.discard(button)
                return True
        except Exception:
            pass

    raise RuntimeError(f"Failed to release mouse button '{button}': no working mouse injection backend available")


def _invalidate_ocr_cache() -> None:
    try:
        from ..vision.ocr import clear_ocr_cache
        clear_ocr_cache()
    except Exception:
        pass


def mouse_click(
    x: Optional[int] = None,
    y: Optional[int] = None,
    button: str = "left",
    count: int = 1,
    restore_cursor: bool = False,
    socket_path: Optional[str] = None,
) -> bool:
    """Move (optionally) and click the mouse button.
    
    Args:
        x: Optional target X coordinate.
        y: Optional target Y coordinate.
        button: Mouse button ('left', 'right', 'middle').
        count: Number of clicks (1 for single, 2 for double, 3 for triple).
        restore_cursor: If True, snap cursor back to original position after clicking (Cursor Guard).
        socket_path: Optional isolated Wayland socket path (never falls back to host uinput).
    """
    guard = CursorGuard(restore_cursor, socket_path=socket_path) if socket_path else CursorGuard(restore_cursor)
    with guard:
        if x is not None and y is not None:
            if socket_path:
                mouse_move(x, y, socket_path=socket_path)
            else:
                mouse_move(x, y)
            time.sleep(0.05)

        if socket_path is not None:
            get_virtual_pointer(socket_path=socket_path).click(button=button, count=count)
            _invalidate_ocr_cache()
            return True

        ptr = get_uinput_pointer()
        if ptr:
            try:
                ptr.click(button=button, count=count)
                _invalidate_ocr_cache()
                return True
            except Exception:
                pass

        # Try ydotool click
        ydotool_sock = _find_ydotool_socket()
        if ydotool_sock:
            btn_hex = "0x110" if button == "left" else "0x111" if button == "right" else "0x112"
            try:
                env = dict(os.environ)
                env["YDOTOOL_SOCKET"] = ydotool_sock
                res = subprocess.run(["ydotool", "click", "--repeat", str(count), btn_hex], env=env, capture_output=True, timeout=2)
                if res.returncode == 0:
                    _invalidate_ocr_cache()
                    return True
            except Exception:
                pass

        # Fallback to xdotool
        if XDOTOOL_BIN:
            btn_num = "1" if button == "left" else "3" if button == "right" else "2"
            try:
                res = subprocess.run([XDOTOOL_BIN, "click", "--repeat", str(count), btn_num], env=wayland_env(), capture_output=True, timeout=2)
                if res.returncode == 0:
                    _invalidate_ocr_cache()
                    return True
            except Exception:
                pass

        raise RuntimeError(f"Failed to click mouse button '{button}': no working mouse injection backend available")


def mouse_drag(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    button: str = "left",
    steps: int = 10,
    delay_ms: int = 20,
    restore_cursor: bool = False,
    socket_path: Optional[str] = None,
) -> bool:
    """Drag from (start_x, start_y) to (end_x, end_y).
    
    Args:
        start_x: Drag start X coordinate.
        start_y: Drag start Y coordinate.
        end_x: Drag destination X coordinate.
        end_y: Drag destination Y coordinate.
        button: Mouse button to hold during drag.
        steps: Number of intermediate interpolation steps.
        delay_ms: Milliseconds delay between steps.
        restore_cursor: If True, snap cursor back to start coordinate after drag completes.
        socket_path: Optional isolated Wayland socket path.
    """
    guard = CursorGuard(restore_cursor, socket_path=socket_path) if socket_path else CursorGuard(restore_cursor)
    with guard:
        if socket_path:
            mouse_move(start_x, start_y, socket_path=socket_path)
        else:
            mouse_move(start_x, start_y)
        time.sleep(0.05)
        if socket_path:
            mouse_down(button, socket_path=socket_path)
        else:
            mouse_down(button)
        try:
            time.sleep(0.05)

            for i in range(1, steps + 1):
                cur_x = int(start_x + (end_x - start_x) * (i / float(steps)))
                cur_y = int(start_y + (end_y - start_y) * (i / float(steps)))
                if socket_path:
                    mouse_move(cur_x, cur_y, socket_path=socket_path)
                else:
                    mouse_move(cur_x, cur_y)
                time.sleep(delay_ms / 1000.0)

            time.sleep(0.05)
        finally:
            if socket_path:
                mouse_up(button, socket_path=socket_path)
            else:
                mouse_up(button)
        return True


def mouse_scroll(
    direction: str = "down",
    amount: int = 2,
    x: Optional[int] = None,
    y: Optional[int] = None,
    socket_path: Optional[str] = None,
) -> bool:
    """Scroll wheel in given direction ('up', 'down', 'left', 'right'), optionally moving to (x, y) first."""
    if x is not None and y is not None:
        if socket_path:
            mouse_move(x, y, socket_path=socket_path)
        else:
            mouse_move(x, y)
        time.sleep(0.03)

    d = direction.lower()
    steps = amount if d in ("up", "left") else -amount
    horizontal = d in ("left", "right")

    if socket_path is not None:
        get_virtual_pointer(socket_path=socket_path).scroll(steps=steps, horizontal=horizontal)
        return True

    ptr = get_uinput_pointer()
    if ptr:
        try:
            ptr.scroll(steps=steps, horizontal=horizontal)
            return True
        except Exception:
            pass

    # Fallback to xdotool
    if XDOTOOL_BIN:
        btn = "4" if d == "up" else "5" if d == "down" else "6" if d == "left" else "7"
        try:
            res = subprocess.run([XDOTOOL_BIN, "click", "--repeat", str(abs(amount)), btn], env=wayland_env(), capture_output=True, timeout=2)
            if res.returncode == 0:
                return True
        except Exception:
            pass

    raise RuntimeError(f"Failed to scroll mouse {direction}: no working mouse injection backend available")


def get_cursor_position() -> Tuple[int, int]:
    """Return the current cursor coordinate (x, y).

    On Wayland, returns the server's tracked last-moved position.
    """
    # In Wayland environments driven via uinput, _last_cursor_x/_last_cursor_y is the
    # authoritative tracked absolute position, as xdotool on XWayland only reports
    # locations when the cursor intersects an XWayland window.
    if not os.environ.get("WAYLAND_DISPLAY") and XDOTOOL_BIN:
        try:
            res = subprocess.run([XDOTOOL_BIN, "getmouselocation"], env=wayland_env(), capture_output=True, text=True, timeout=1)
            if res.returncode == 0:
                # format: x:200 y:300 screen:0 window:123
                parts = res.stdout.strip().split()
                x = int(parts[0].split(":")[1])
                y = int(parts[1].split(":")[1])
                return x, y
        except Exception:
            pass
    return _last_cursor_x, _last_cursor_y
