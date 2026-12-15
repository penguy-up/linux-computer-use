"""Input execution, held-input lifecycle tracking, and coordinate mapping."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from ..input.keyboard import (
    _read_clipboard,
    copy_to_clipboard,
    press_key,
    send_key_event,
    type_text,
)
from ..input.pointer import mouse_down, mouse_move, mouse_scroll, mouse_up
from ..wayland.outputs import get_desktop_geometry, get_displays
from .errors import HelperError


def _clamp_global(gx: float, gy: float) -> Tuple[int, int]:
    try:
        displays = get_displays()
        if displays:
            geom = get_desktop_geometry(displays)
            ox = int(geom.get("origin_x", 0))
            oy = int(geom.get("origin_y", 0))
            lw = int(geom.get("logical_width", 1920))
            lh = int(geom.get("logical_height", 1080))
            cx = max(ox, min(int(round(gx)), ox + lw - 1))
            cy = max(oy, min(int(round(gy)), oy + lh - 1))
            return cx, cy
    except Exception:
        pass
    return max(0, int(round(gx))), max(0, int(round(gy)))


class HeldInputTracker:
    """Tracks connection-owned held keys and mouse buttons in dispatch order."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: List[Dict[str, Any]] = []

    def record_key(self, app_handle: str, key: str, mode: str, window_id: Optional[str] = None) -> None:
        entry: Dict[str, Any] = {
            "kind": "key",
            "appHandle": app_handle,
            "key": key,
            "mode": mode,
        }
        if window_id is not None:
            entry["windowId"] = window_id
        with self._lock:
            # Replace existing entry for same key/scope to avoid duplicates
            self._entries = [
                e for e in self._entries if not (e["kind"] == "key" and e["key"] == key and e["appHandle"] == app_handle)
            ]
            self._entries.append(entry)

    def remove_key(self, app_handle: str, key: str) -> None:
        with self._lock:
            self._entries = [
                e for e in self._entries if not (e["kind"] == "key" and e["key"] == key and e["appHandle"] == app_handle)
            ]

    def record_mouse(self, app_handle: str, window_id: str, button: str, mode: str) -> None:
        entry = {
            "kind": "mouse",
            "appHandle": app_handle,
            "windowId": window_id,
            "button": button,
            "mode": mode,
        }
        with self._lock:
            self._entries = [
                e
                for e in self._entries
                if not (e["kind"] == "mouse" and e["button"] == button and e["windowId"] == window_id)
            ]
            self._entries.append(entry)

    def remove_mouse(self, window_id: str, button: str) -> None:
        with self._lock:
            self._entries = [
                e
                for e in self._entries
                if not (e["kind"] == "mouse" and e["button"] == button and e["windowId"] == window_id)
            ]

    def list_held(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(e) for e in self._entries]

    def release_all(self) -> List[Dict[str, Any]]:
        with self._lock:
            pending = list(reversed(self._entries))
            self._entries.clear()

        released: List[Dict[str, Any]] = []
        for entry in pending:
            try:
                if entry["kind"] == "key":
                    send_key_event(entry["key"], "up")
                elif entry["kind"] == "mouse":
                    mouse_up(entry["button"])
                released.append(entry)
            except Exception:
                pass
        return list(reversed(released))


def to_global_coords(bounds: Dict[str, float], local_x: float, local_y: float) -> Tuple[int, int]:
    gx = float(bounds.get("x", 0.0)) + float(local_x)
    gy = float(bounds.get("y", 0.0)) + float(local_y)
    return _clamp_global(gx, gy)


def _press_modifiers(modifiers: List[str]) -> List[str]:
    pressed: List[str] = []
    for mod in modifiers:
        send_key_event(mod, "down")
        pressed.append(mod)
    return pressed


def _release_modifiers(modifiers: List[str]) -> None:
    for mod in reversed(modifiers):
        try:
            send_key_event(mod, "up")
        except Exception:
            pass


def do_mouse_move(gx: int, gy: int) -> Dict[str, Any]:
    mouse_move(gx, gy)
    return {
        "dispatched": True,
        "hoverRoute": "system-pointer",
        "systemPointerMoved": True,
    }


def do_click(
    gx: int,
    gy: int,
    button: str = "left",
    count: int = 1,
    modifiers: Optional[List[str]] = None,
    hold_ms: Optional[int] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    mods = list(modifiers or [])
    pressed_mods: List[str] = []
    try:
        mouse_move(gx, gy)
        time.sleep(0.02)
        if mods:
            pressed_mods = _press_modifiers(mods)
            time.sleep(0.01)

        hold_sec = (hold_ms or 0) / 1000.0
        for i in range(count):
            if cancel_event and cancel_event.is_set():
                raise HelperError("NATIVE_CANCELLED", "Click cancelled before press")
            mouse_down(button)
            try:
                if hold_sec > 0:
                    deadline = time.monotonic() + hold_sec
                    while time.monotonic() < deadline:
                        if cancel_event and cancel_event.is_set():
                            raise HelperError("NATIVE_CANCELLED", "Click cancelled while holding button")
                        time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
                else:
                    time.sleep(0.02)
            finally:
                mouse_up(button)
            if i + 1 < count:
                time.sleep(0.04)
        return {"dispatched": True}
    finally:
        if pressed_mods:
            _release_modifiers(pressed_mods)


def do_drag(
    from_gx: int,
    from_gy: int,
    to_gx: int,
    to_gy: int,
    button: str = "left",
    modifiers: Optional[List[str]] = None,
    duration_ms: int = 400,
    steps: int = 20,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    mods = list(modifiers or [])
    pressed_mods: List[str] = []
    steps = max(1, int(steps))
    step_delay = max(0.005, (duration_ms / 1000.0) / steps)

    try:
        mouse_move(from_gx, from_gy)
        time.sleep(0.02)
        if mods:
            pressed_mods = _press_modifiers(mods)
            time.sleep(0.01)
        mouse_down(button)
        try:
            time.sleep(0.02)
            for idx in range(1, steps + 1):
                if cancel_event and cancel_event.is_set():
                    raise HelperError("NATIVE_CANCELLED", "Drag cancelled")
                cx = int(round(from_gx + (to_gx - from_gx) * (idx / float(steps))))
                cy = int(round(from_gy + (to_gy - from_gy) * (idx / float(steps))))
                mouse_move(cx, cy)
                time.sleep(step_delay)
            time.sleep(0.02)
        finally:
            mouse_up(button)
        return {"dispatched": True}
    finally:
        if pressed_mods:
            _release_modifiers(pressed_mods)


def do_scroll(gx: int, gy: int, delta_x: int, delta_y: int) -> Dict[str, Any]:
    mouse_move(gx, gy)
    time.sleep(0.02)
    # CUA convention: positive deltaLinesY reveals content above (scroll up),
    # positive deltaLinesX reveals content left (scroll left).
    if delta_y != 0:
        mouse_scroll(direction="up" if delta_y > 0 else "down", amount=abs(int(delta_y)))
    if delta_x != 0:
        mouse_scroll(direction="left" if delta_x > 0 else "right", amount=abs(int(delta_x)))
    return {"dispatched": True}


def do_type_text(text: str) -> Dict[str, Any]:
    if not text:
        return {"dispatched": True}
    ok = type_text(text, delay_ms=5, method="auto")
    return {"dispatched": bool(ok)}


def do_paste(text: str, max_clipboard_bytes: int = 1_048_576) -> Dict[str, Any]:
    raw_len = len(text.encode("utf-8"))
    if raw_len > max_clipboard_bytes:
        raise HelperError("INVALID_ARGUMENT", f"Paste payload ({raw_len} bytes) exceeds maxClipboardBytes ({max_clipboard_bytes})")
    prev = _read_clipboard()
    if not copy_to_clipboard(text):
        raise HelperError("PASTE_NOT_CONSUMED", "Failed to write text to Wayland clipboard")
    try:
        time.sleep(0.02)
        press_key("ctrl+v")
        time.sleep(0.05)
        return {"dispatched": True}
    finally:
        if prev is not None:
            try:
                cur = _read_clipboard()
                if cur == text:
                    copy_to_clipboard(prev)
            except Exception:
                pass


def do_press_key(key: str, modifiers: Optional[List[str]] = None) -> Dict[str, Any]:
    mods = [m.strip().lower() for m in (modifiers or []) if m and m.strip()]
    combo = "+".join([*mods, key]) if mods else key
    ok = press_key(combo)
    return {"dispatched": bool(ok)}
