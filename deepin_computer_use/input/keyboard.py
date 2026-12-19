"""Keyboard event injection for Deepin OS V25 (Treeland Wayland)."""

from __future__ import annotations

import os
import subprocess
import time
from typing import List, Optional

from ..config import (
    WL_COPY_BIN,
    WLRCTL_BIN,
    WTYPE_BIN,
    XDOTOOL_BIN,
    wayland_env,
)
from ..wayland.clipboard import read_clipboard_text, write_clipboard_text
from ..wayland.virtual_keyboard import get_virtual_keyboard

# Canonical modifier normalization
MODIFIERS_MAP = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "option": "alt",
    "shift": "shift",
    "super": "logo",
    "meta": "logo",
    "win": "logo",
    "cmd": "logo",
    "command": "logo",
    "logo": "logo",
}

# Special key normalization to XKB keysym names accepted by wtype / xkbcommon
SPECIAL_KEYS_MAP = {
    "enter": "Return",
    "return": "Return",
    "escape": "Escape",
    "esc": "Escape",
    "tab": "Tab",
    "backspace": "BackSpace",
    "delete": "Delete",
    "del": "Delete",
    "space": "space",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "page_up": "Prior",
    "pagedown": "Next",
    "page_down": "Next",
    "prior": "Prior",
    "next": "Next",
    "arrowleft": "Left",
    "left": "Left",
    "arrowright": "Right",
    "right": "Right",
    "arrowup": "Up",
    "up": "Up",
    "arrowdown": "Down",
    "down": "Down",
    "capslock": "Caps_Lock",
    "insert": "Insert",
    "printscreen": "Print",
    "print": "Print",
    "plus": "plus",
    "minus": "minus",
}


def normalize_key(key: str) -> str:
    """Normalize user-supplied key name to XKB keysym name."""
    k = key.strip()
    low = k.lower()
    if low in SPECIAL_KEYS_MAP:
        return SPECIAL_KEYS_MAP[low]
    if low.startswith("f") and len(low) in (2, 3) and low[1:].isdigit():
        return f"F{low[1:]}"
    # Single alphanumeric character
    if len(k) == 1:
        return k
    return k


def parse_key_combo(combo_str: str) -> tuple[List[str], str]:
    """Parse a combo like 'Ctrl+Shift+T' into ([modifiers], key)."""
    parts = [p.strip() for p in combo_str.split("+") if p.strip()]
    if not parts:
        raise ValueError("Empty key combination")

    modifiers: List[str] = []
    key = ""

    if len(parts) == 1:
        part = parts[0]
        low = part.lower()
        if low in MODIFIERS_MAP:
            return [], MODIFIERS_MAP[low]
        return [], normalize_key(part)

    for i, part in enumerate(parts):
        low = part.lower()
        if low in MODIFIERS_MAP and i < len(parts) - 1:
            mod_name = MODIFIERS_MAP[low]
            if mod_name not in modifiers:
                modifiers.append(mod_name)
        else:
            key = normalize_key(part)

    if not key and modifiers:
        # User might just want to press a modifier, e.g. "Super"
        key = modifiers.pop()

    return modifiers, key


# Flag to absorb the first-event loss seen on fresh wlroots seats
_keyboard_warmed_up: bool = False


def _warmup_virtual_keyboard() -> None:
    """Send a harmless Shift tap to absorb first-event loss on wlroots seats."""
    global _keyboard_warmed_up
    if _keyboard_warmed_up:
        return

    wtype = WTYPE_BIN or "wtype"
    if wtype:
        env = wayland_env()
        try:
            subprocess.run([wtype, "-M", "shift", "-m", "shift"], env=env, capture_output=True, timeout=1)
            _keyboard_warmed_up = True
        except Exception:
            pass


def _read_clipboard(socket_path: Optional[str] = None) -> Optional[str]:
    """Best-effort read of current UTF-8 Wayland clipboard contents (native first, wl-paste fallback)."""
    try:
        return read_clipboard_text(socket_path=socket_path) if socket_path else read_clipboard_text()
    except Exception:
        pass
    try:
        env = wayland_env(socket_path=socket_path) if socket_path else wayland_env()
        res = subprocess.run(
            ["wl-paste", "--no-newline"],
            env=env,
            capture_output=True,
            timeout=1,
        )
        if res.returncode == 0:
            return res.stdout.decode("utf-8")
    except Exception:
        pass
    return None


def get_clipboard(socket_path: Optional[str] = None) -> Optional[str]:
    """Read current UTF-8 text from Wayland clipboard."""
    return _read_clipboard(socket_path=socket_path)


def copy_to_clipboard(text: str, socket_path: Optional[str] = None) -> bool:
    """Copy text to Wayland clipboard via native ext_data_control_v1 (or wl-copy / xclip fallback)."""
    try:
        ok = write_clipboard_text(text, socket_path=socket_path) if socket_path else write_clipboard_text(text)
        if ok:
            return True
    except Exception:
        pass

    env = wayland_env(socket_path=socket_path) if socket_path else wayland_env()

    wl_copy = WL_COPY_BIN or "wl-copy"
    try:
        # Do not use capture_output=True: wl-copy forks a daemon holding stdout/stderr
        res = subprocess.run(
            [wl_copy],
            input=text.encode("utf-8"),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        if res.returncode == 0:
            return True
    except Exception:
        pass

    if socket_path is not None:
        return False

    try:
        res = subprocess.run(
            ["xclip", "-selection", "clipboard"],
            input=text.encode("utf-8"),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        if res.returncode == 0:
            return True
    except Exception:
        pass

    return False


def _invalidate_ocr_cache() -> None:
    try:
        from ..vision.ocr import clear_ocr_cache
        clear_ocr_cache()
    except Exception:
        pass


def is_non_ascii_or_complex(text: str) -> bool:
    """Check whether text contains non-ASCII characters (e.g. Chinese, emojis) or newlines."""
    return any(ord(c) >= 128 or c in "\n\r\t" for c in text)


def type_text(
    text: str,
    delay_ms: int = 10,
    method: str = "auto",
    app_name: Optional[str] = None,
    element: Optional[str] = None,
    restore_focus: bool = False,
    socket_path: Optional[str] = None,
) -> bool:
    """Type literal text using semantic AT-SPI, Wayland virtual keyboard, or clipboard paste.
    
    Args:
        text: The string to type.
        delay_ms: Delay in ms between keystrokes when using keyboard typing emulation.
        method: "auto" (default), "atspi", "type", or "clipboard".
        app_name: Optional application name for non-disruptive AT-SPI semantic typing.
        element: Optional accessible element selector for non-disruptive AT-SPI semantic typing.
        restore_focus: If True, snap active window focus back to user's window after typing.
        socket_path: Optional isolated Wayland socket path.
    """
    if not text:
        return True

    if method == "atspi" and not (app_name and element):
        raise ValueError("method='atspi' requires both 'app_name' and 'element'")

    # 1. Semantic AT-SPI non-disruptive path (host desktop only)
    if socket_path is None and app_name and element:
        try:
            from ..atspi.tree import set_element_value
            if set_element_value(app_name, element, text):
                _invalidate_ocr_cache()
                return True
        except Exception:
            pass
        if method == "atspi":
            raise RuntimeError(f"Failed to set text via AT-SPI on element '{element}' in '{app_name}'")

    from ..windowing.treeland import FocusGuard
    guard = FocusGuard(restore_focus, socket_path=socket_path) if socket_path else FocusGuard(restore_focus)
    with guard:
        env = wayland_env(socket_path=socket_path) if socket_path else wayland_env()

        use_clipboard = False
        if method == "clipboard":
            use_clipboard = True
        elif method == "auto":
            # Fast path for Chinese, complex unicode, or longer texts
            if is_non_ascii_or_complex(text) or len(text) > 15:
                use_clipboard = True

        if use_clipboard:
            prev_clip = _read_clipboard(socket_path=socket_path) if socket_path else _read_clipboard()
            copied = copy_to_clipboard(text, socket_path=socket_path) if socket_path else copy_to_clipboard(text)
            if copied:
                try:
                    time.sleep(0.02)
                    if socket_path:
                        press_key("ctrl+v", socket_path=socket_path)
                    else:
                        press_key("ctrl+v")
                    return True
                except Exception:
                    pass
                finally:
                    if prev_clip is not None:
                        time.sleep(0.05)
                        if socket_path:
                            copy_to_clipboard(prev_clip, socket_path=socket_path)
                        else:
                            copy_to_clipboard(prev_clip)
            if method == "clipboard":
                raise RuntimeError("Failed to inject text via clipboard paste")

        # Prefer persistent native Wayland virtual keyboard (zero fork)
        try:
            vk = get_virtual_keyboard(socket_path=socket_path) if socket_path else get_virtual_keyboard()
            if vk.type_ascii(text, delay_ms=delay_ms):
                _invalidate_ocr_cache()
                return True
        except Exception:
            pass

        if socket_path is None:
            _warmup_virtual_keyboard()

        # Fallback: wtype
        wtype = WTYPE_BIN or "wtype"
        if wtype:
            try:
                cmd = [wtype]
                if delay_ms > 0:
                    cmd.extend(["-s", str(delay_ms)])
                cmd.extend(["--", text])
                res = subprocess.run(cmd, env=env, capture_output=True, timeout=10)
                if res.returncode == 0:
                    _invalidate_ocr_cache()
                    return True
            except Exception:
                pass

        # Fallback: wlrctl keyboard type
        wlrctl = WLRCTL_BIN or "wlrctl"
        if wlrctl:
            try:
                cmd = [wlrctl, "keyboard", "type", text]
                res = subprocess.run(cmd, env=env, capture_output=True, timeout=10)
                if res.returncode == 0:
                    _invalidate_ocr_cache()
                    return True
            except Exception:
                pass

        if socket_path is None:
            # Fallback: xdotool type (for XWayland active windows)
            xdotool = XDOTOOL_BIN or "xdotool"
            if xdotool:
                try:
                    cmd = [xdotool, "type", "--delay", str(delay_ms), text]
                    res = subprocess.run(cmd, env=env, capture_output=True, timeout=10)
                    if res.returncode == 0:
                        _invalidate_ocr_cache()
                        return True
                except Exception:
                    pass

    raise RuntimeError("Failed to type text: no working Wayland virtual keyboard, AT-SPI, or clipboard found")


def press_key(key_combo: str, restore_focus: bool = False, socket_path: Optional[str] = None) -> bool:
    """Press a key or key combination (e.g. 'Ctrl+C', 'Super', 'Return').
    
    Args:
        key_combo: The key combination string.
        restore_focus: If True, snap window focus back to user's active window after key press.
        socket_path: Optional isolated Wayland socket path.
    """
    from ..windowing.treeland import FocusGuard

    guard = FocusGuard(restore_focus, socket_path=socket_path) if socket_path else FocusGuard(restore_focus)
    with guard:
        modifiers, key = parse_key_combo(key_combo)

        # Prefer persistent native Wayland virtual keyboard (zero fork)
        try:
            vk = get_virtual_keyboard(socket_path=socket_path) if socket_path else get_virtual_keyboard()
            if vk.press_key_combo(modifiers, key):
                _invalidate_ocr_cache()
                return True
        except Exception:
            pass

        if socket_path is None:
            _warmup_virtual_keyboard()
        env = wayland_env(socket_path=socket_path) if socket_path else wayland_env()

        # Fallback: wtype with modifier flags
        wtype = WTYPE_BIN or "wtype"
        if wtype:
            cmd = [wtype]
            for m in modifiers:
                cmd.extend(["-M", m])
            if key:
                cmd.extend(["-k", key])
            for m in reversed(modifiers):
                cmd.extend(["-m", m])

            try:
                res = subprocess.run(cmd, env=env, capture_output=True, timeout=5)
                if res.returncode == 0:
                    _invalidate_ocr_cache()
                    return True
            except Exception:
                pass

        if socket_path is None:
            # Fallback: xdotool key
            xdotool = XDOTOOL_BIN or "xdotool"
            if xdotool:
                try:
                    x_mods = []
                    for m in modifiers:
                        if m == "logo":
                            x_mods.append("Super")
                        elif m == "ctrl":
                            x_mods.append("ctrl")
                        elif m == "alt":
                            x_mods.append("alt")
                        elif m == "shift":
                            x_mods.append("shift")
                    chord = "+".join(x_mods + [key]) if x_mods else key
                    res = subprocess.run([xdotool, "key", chord], env=env, capture_output=True, timeout=5)
                    if res.returncode == 0:
                        _invalidate_ocr_cache()
                        return True
                except Exception:
                    pass

    raise RuntimeError(f"Failed to press key combination: {key_combo}")


def send_key_event(
    key: str,
    direction: str,
    restore_focus: bool = False,
    socket_path: Optional[str] = None,
) -> bool:
    """Send a single key-down or key-up event via the persistent Wayland virtual keyboard."""
    if direction not in ("down", "up"):
        raise ValueError(f"Invalid key direction: {direction!r}")
    from ..windowing.treeland import FocusGuard

    guard = FocusGuard(restore_focus, socket_path=socket_path) if socket_path else FocusGuard(restore_focus)
    with guard:
        norm = MODIFIERS_MAP.get(key.strip().lower(), normalize_key(key))
        vk = get_virtual_keyboard(socket_path=socket_path) if socket_path else get_virtual_keyboard()
        if vk.send_key_event(norm, pressed=(direction == "down")):
            return True
    raise RuntimeError(f"Failed to send key event: {key} ({direction})")
