"""Test input event parsing, pointer logic, and keyboard injection."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from deepin_computer_use.input import keyboard, pointer


@pytest.fixture(autouse=True)
def reset_pointer_state(monkeypatch):
    monkeypatch.setattr(pointer, "_uinput_pointer", None)
    monkeypatch.setattr(pointer, "_last_cursor_x", 500)
    monkeypatch.setattr(pointer, "_last_cursor_y", 500)
    monkeypatch.setattr(pointer, "_held_buttons", set())
    monkeypatch.setattr(keyboard, "_keyboard_warmed_up", True)


class FakeUInputPointer:
    def __init__(self, width=1920, height=1080):
        self.width = width
        self.height = height
        self.moves = []
        self.downs = []
        self.ups = []
        self.clicks = []
        self.fail_move_after = None

    def move_to(self, x, y):
        if self.fail_move_after is not None and len(self.moves) >= self.fail_move_after:
            raise RuntimeError("move failed")
        self.moves.append((x, y))

    def button_down(self, button="left"):
        self.downs.append(button)

    def button_up(self, button="left"):
        self.ups.append(button)

    def click(self, button="left", count=1):
        self.clicks.append((button, count))

    def close(self):
        pass


def test_normalize_key():
    assert keyboard.normalize_key("enter") == "Return"
    assert keyboard.normalize_key("esc") == "Escape"
    assert keyboard.normalize_key("pageup") == "Prior"
    assert keyboard.normalize_key("f5") == "F5"
    assert keyboard.normalize_key("plus") == "plus"
    assert keyboard.normalize_key("minus") == "minus"
    assert keyboard.normalize_key("a") == "a"


def test_parse_key_combo():
    mods, key = keyboard.parse_key_combo("Ctrl+C")
    assert mods == ["ctrl"]
    assert key == "C"

    mods, key = keyboard.parse_key_combo("Ctrl+Alt+Delete")
    assert mods == ["ctrl", "alt"]
    assert key == "Delete"

    mods, key = keyboard.parse_key_combo("Ctrl+plus")
    assert mods == ["ctrl"]
    assert key == "plus"

    mods, key = keyboard.parse_key_combo("Super")
    assert key == "logo"


def test_get_uinput_pointer_uses_screen_size(monkeypatch):
    created = []

    def fake_uinput(width, height):
        inst = FakeUInputPointer(width=width, height=height)
        created.append(inst)
        return inst

    monkeypatch.setattr(pointer, "UInputPointer", fake_uinput)
    monkeypatch.setattr("deepin_computer_use.wayland.outputs.get_desktop_geometry", lambda: (_ for _ in ()).throw(RuntimeError("no wayland")))
    monkeypatch.setattr("deepin_computer_use.screenshot.get_screen_size", lambda: (3840, 2160))

    ptr = pointer.get_uinput_pointer()
    assert ptr is not None
    assert (ptr.width, ptr.height) == (3840, 2160)


def test_pointer_movement_and_failure_does_not_update_position(monkeypatch):
    fake_ptr = FakeUInputPointer()
    monkeypatch.setattr(pointer, "_uinput_pointer", fake_ptr)

    pointer.mouse_move(450, 650)
    assert pointer.get_cursor_position() == (450, 650)

    # Now make all backends fail
    monkeypatch.setattr(pointer, "_uinput_pointer", None)
    monkeypatch.setattr(pointer, "get_uinput_pointer", lambda **kwargs: None)
    monkeypatch.setattr(pointer, "_find_ydotool_socket", lambda: None)
    monkeypatch.setattr(pointer, "XDOTOOL_BIN", None)

    with pytest.raises(RuntimeError):
        pointer.mouse_move(10, 20)

    # Last tracked position must remain unchanged
    assert pointer.get_cursor_position() == (450, 650)


def test_button_tracking_and_release_all(monkeypatch):
    fake_ptr = FakeUInputPointer()
    monkeypatch.setattr(pointer, "_uinput_pointer", fake_ptr)

    pointer.release_all_buttons()
    assert len(pointer.get_held_buttons()) == 0

    pointer.mouse_down("left")
    assert "left" in pointer.get_held_buttons()
    pointer.mouse_up("left")
    assert "left" not in pointer.get_held_buttons()

    pointer.mouse_down("right")
    assert "right" in pointer.get_held_buttons()
    released = pointer.release_all_buttons()
    assert "right" in released
    assert len(pointer.get_held_buttons()) == 0


def test_mouse_drag_releases_button_on_mid_drag_failure(monkeypatch):
    fake_ptr = FakeUInputPointer()
    fake_ptr.fail_move_after = 2
    monkeypatch.setattr(pointer, "_uinput_pointer", fake_ptr)
    monkeypatch.setattr(pointer, "_find_ydotool_socket", lambda: None)
    monkeypatch.setattr(pointer, "XDOTOOL_BIN", None)

    with pytest.raises(RuntimeError, match="no working mouse injection backend"):
        pointer.mouse_drag(10, 10, 100, 100, button="left", steps=5, delay_ms=0)

    assert "left" in fake_ptr.downs
    assert "left" in fake_ptr.ups
    assert len(pointer.get_held_buttons()) == 0


def test_is_non_ascii_or_complex():
    assert not keyboard.is_non_ascii_or_complex("abc123")
    assert keyboard.is_non_ascii_or_complex("中文输入")
    assert keyboard.is_non_ascii_or_complex("line1\nline2")


def test_copy_to_clipboard_uses_devnull(monkeypatch):
    recorded = {}

    def fake_run(cmd, **kwargs):
        recorded["cmd"] = cmd
        recorded["kwargs"] = kwargs
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(keyboard, "write_clipboard_text", lambda text: False)
    monkeypatch.setattr(keyboard.subprocess, "run", fake_run)
    assert keyboard.copy_to_clipboard("hello") is True
    assert recorded["kwargs"]["stdout"] == subprocess.DEVNULL
    assert recorded["kwargs"]["stderr"] == subprocess.DEVNULL
    assert "capture_output" not in recorded["kwargs"]


def test_type_text_atspi_requires_app_and_element():
    with pytest.raises(ValueError, match="app_name"):
        keyboard.type_text("hello", method="atspi")


def test_type_text_clipboard_saves_and_restores_clipboard(monkeypatch):
    copied_values = []

    monkeypatch.setattr(keyboard, "_read_clipboard", lambda: "previous-clip")
    monkeypatch.setattr(keyboard, "copy_to_clipboard", lambda text: copied_values.append(text) or True)
    monkeypatch.setattr(keyboard, "press_key", lambda combo: True)
    monkeypatch.setattr(keyboard.time, "sleep", lambda _: None)

    assert keyboard.type_text("你好世界", method="clipboard") is True
    assert copied_values == ["你好世界", "previous-clip"]


def test_mouse_scroll_with_coordinates_moves_first(monkeypatch):
    events = []

    class ScrollFakePtr(FakeUInputPointer):
        def move_to(self, x, y):
            events.append(("move", x, y))
            super().move_to(x, y)

        def scroll(self, steps=0, horizontal=False):
            events.append(("scroll", steps, horizontal))

    fake_ptr = ScrollFakePtr()
    monkeypatch.setattr(pointer, "_uinput_pointer", fake_ptr)
    monkeypatch.setattr(pointer.time, "sleep", lambda _: None)

    assert pointer.mouse_scroll(direction="down", amount=3, x=300, y=400) is True
    assert events == [("move", 300, 400), ("scroll", -3, False)]


def test_virtual_keyboard_press_key_combo_sends_modifier_key_events():
    import struct
    from unittest.mock import MagicMock
    from deepin_computer_use.wayland.virtual_keyboard import WaylandVirtualKeyboard

    vk = WaylandVirtualKeyboard()
    sent = []
    fake_conn = MagicMock()
    fake_conn.send_msg.side_effect = lambda oid, op, payload=b"": sent.append((op, payload))
    fake_conn.roundtrip.return_value = []
    vk._conn = fake_conn
    vk._vk_id = 7
    vk._ensure_connected = lambda: None

    assert vk.press_key_combo(["ctrl"], "v") is True

    key_events = [(struct.unpack_from("<III", p, 0)[1], struct.unpack_from("<III", p, 0)[2]) for op, p in sent if op == 1]
    mod_events = [struct.unpack_from("<IIII", p, 0)[0] for op, p in sent if op == 2]
    # Ctrl (29) down, v (47) down, v (47) up, Ctrl (29) up
    assert key_events == [(29, 1), (47, 1), (47, 0), (29, 0)]
    assert mod_events == [4, 0]
