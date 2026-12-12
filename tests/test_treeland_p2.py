"""Tests for Phase 3: native Wayland clipboard, virtual keyboard, and SCM_RIGHTS FD passing."""

from __future__ import annotations

import os
import socket
import struct
from types import SimpleNamespace

from deepin_computer_use.input import keyboard
from deepin_computer_use.wayland import client, clipboard, virtual_keyboard


def test_wayland_connection_receives_scm_rights_fd():
    s_srv, s_cli = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    r_fd, w_fd = os.pipe()
    try:
        conn = client.WaylandConnection()
        conn._sock = s_cli

        # Send a dummy Wayland event (oid=5, op=0, payload=b"") with w_fd via SCM_RIGHTS
        header = struct.pack("<II", 5, (8 << 16) | 0)
        cmsg = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("<i", w_fd))]
        s_srv.sendmsg([header], cmsg)
        os.close(w_fd)
        w_fd = -1

        evts = conn.read_events(lambda oid, op, _p: oid == 5 and op == 0, timeout=1.0)
        assert len(evts) == 1
        got_fd = conn.pop_received_fd()
        assert got_fd is not None
        os.write(got_fd, b"ok")
        os.close(got_fd)
        assert os.read(r_fd, 2) == b"ok"
        assert conn.pop_received_fd() is None
        conn._sock = None
    finally:
        if w_fd >= 0:
            os.close(w_fd)
        os.close(r_fd)
        s_srv.close()
        s_cli.close()


def test_virtual_keyboard_keycode_mapping():
    assert virtual_keyboard.resolve_key_to_evdev("a") == (30, False)
    assert virtual_keyboard.resolve_key_to_evdev("A") == (30, True)
    assert virtual_keyboard.resolve_key_to_evdev("Return") == (28, False)
    assert virtual_keyboard.resolve_key_to_evdev("F5") == (63, False)
    assert virtual_keyboard.resolve_key_to_evdev("plus") == (13, True)
    assert virtual_keyboard.resolve_key_to_evdev("你") is None


def test_keyboard_prefers_native_and_falls_back_to_wtype(monkeypatch):
    calls = []

    class FakeVK:
        def __init__(self, succeed: bool):
            self.succeed = succeed

        def press_key_combo(self, modifiers, key):
            calls.append(("vk_combo", modifiers, key))
            return self.succeed

        def type_ascii(self, text, delay_ms=0):
            calls.append(("vk_type", text, delay_ms))
            return self.succeed

    monkeypatch.setattr(keyboard, "_keyboard_warmed_up", True)
    monkeypatch.setattr(keyboard, "get_virtual_keyboard", lambda: FakeVK(True))
    monkeypatch.setattr(
        keyboard.subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not invoke wtype")),
    )

    assert keyboard.press_key("Ctrl+C") is True
    assert keyboard.type_text("hello", method="type") is True
    assert calls == [
        ("vk_combo", ["ctrl"], "C"),
        ("vk_type", "hello", 10),
    ]

    # Now make native return False -> falls back to wtype
    calls.clear()
    monkeypatch.setattr(keyboard, "get_virtual_keyboard", lambda: FakeVK(False))
    monkeypatch.setattr(
        keyboard.subprocess,
        "run",
        lambda cmd, **kw: calls.append(("subprocess", cmd[0])) or SimpleNamespace(returncode=0),
    )

    assert keyboard.press_key("Ctrl+C") is True
    assert keyboard.type_text("hello", method="type") is True
    assert len(calls) == 4
    assert calls[0] == ("vk_combo", ["ctrl"], "C")
    assert calls[1][0] == "subprocess"
    assert calls[2] == ("vk_type", "hello", 10)
    assert calls[3][0] == "subprocess"


def test_clipboard_fallback_when_wayland_unavailable(monkeypatch):
    monkeypatch.setattr(
        clipboard,
        "WaylandConnection",
        lambda *a, **kw: (_ for _ in ()).throw(OSError("no wayland socket")),
    )
    assert clipboard.write_clipboard_text("abc") is False
