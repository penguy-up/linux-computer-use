"""Tests for Step B: trycua/cua compatible backend adapter (zero-dependency)."""

from __future__ import annotations

import asyncio
import base64

import pytest

from deepin_computer_use.adapters import DeepinCuaComputer, DeepinCuaInterface
from deepin_computer_use.adapters import cua_backend


def test_cua_interface_host_and_isolated_routing(monkeypatch):
    calls = []

    fake_png = b"\x89PNG\r\n\x1a\nfake"
    fake_b64 = base64.b64encode(fake_png).decode("ascii")

    monkeypatch.setattr(
        cua_backend,
        "capture_screenshot",
        lambda **kw: (
            calls.append(("screenshot", kw))
            or {
                "base64_data": fake_b64,
                "mime_type": "image/png",
                "width": 1280,
                "height": 720,
                "logical_scale_x": 1.5,
                "logical_scale_y": 1.5,
                "offset_x": 10,
                "offset_y": 20,
            }
        ),
    )
    monkeypatch.setattr(
        cua_backend,
        "get_screen_size",
        lambda **kw: calls.append(("get_screen_size", kw)) or (1920, 1080),
    )
    monkeypatch.setattr(cua_backend, "get_cursor_position", lambda: (100, 200))
    monkeypatch.setattr(
        cua_backend,
        "mouse_click",
        lambda *a, **kw: calls.append(("mouse_click", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "mouse_move",
        lambda *a, **kw: calls.append(("mouse_move", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "mouse_down",
        lambda *a, **kw: calls.append(("mouse_down", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "mouse_up",
        lambda *a, **kw: calls.append(("mouse_up", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "mouse_drag",
        lambda *a, **kw: calls.append(("mouse_drag", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "mouse_scroll",
        lambda *a, **kw: calls.append(("mouse_scroll", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "type_text",
        lambda *a, **kw: calls.append(("type_text", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "press_key",
        lambda *a, **kw: calls.append(("press_key", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "read_clipboard_text",
        lambda **kw: calls.append(("read_clipboard", kw)) or "clip-val",
    )
    monkeypatch.setattr(
        cua_backend,
        "copy_to_clipboard",
        lambda *a, **kw: calls.append(("copy_to_clipboard", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "list_windows",
        lambda **kw: calls.append(("list_windows", kw)) or [{"title": "W"}],
    )
    monkeypatch.setattr(
        cua_backend,
        "get_active_window",
        lambda **kw: calls.append(("get_active_window", kw)) or ("app", "W"),
    )
    monkeypatch.setattr(
        cua_backend,
        "focus_window",
        lambda *a, **kw: calls.append(("focus_window", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "close_window",
        lambda *a, **kw: calls.append(("close_window", a, kw)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "get_som_mark",
        lambda mid: {"id": mid, "logical_center_x": 400, "logical_center_y": 300} if mid == 3 else None,
    )

    async def _run():
        # 1. Host mode (socket_path=None)
        host_iface = DeepinCuaInterface()
        raw = await host_iface.screenshot(boxes=True)
        assert raw == fake_png
        assert await host_iface.get_environment() == "linux"
        assert await host_iface.get_screen_size() == {"width": 1920, "height": 1080}
        assert await host_iface.get_dimensions() == (1920, 1080)
        assert await host_iface.get_cursor_position() == {"x": 100, "y": 200}
        assert await host_iface.to_screen_coordinates(100, 100) == (160.0, 170.0)
        assert await host_iface.to_screenshot_coordinates(160.0, 170.0) == (100.0, 100.0)

        # 2. Isolated mode (socket_path set)
        calls.clear()
        iso_sock = "/tmp/dcu-vdesk-test/wayland-0"
        iso = DeepinCuaInterface(socket_path=iso_sock)
        await iso.left_click(10, 20)
        await iso.right_click(30, 40)
        await iso.double_click(50, 60)
        await iso.middle_click()
        await iso.move_cursor(70, 80)
        await iso.mouse_down(15, 25, button="left")
        await iso.mouse_up(15, 25, button="left")
        await iso.drag_to(200, 300, duration=0.1)
        await iso.drag([(10, 10), (90, 90)], duration=0.1)
        await iso.scroll(50, 50, scroll_x=-2, scroll_y=3)
        await iso.scroll_down(2)
        await iso.scroll_up(1)
        await iso.type_text("hello")
        await iso.hotkey("ctrl", "c")
        await iso.keypress(["alt", "Tab"])
        assert await iso.copy_to_clipboard() == "clip-val"
        await iso.set_clipboard("new-val")
        assert await iso.list_windows() == [{"title": "W"}]
        assert await iso.get_active_window() == ("app", "W")
        assert await iso.focus_window("W") is True
        assert await iso.close_window("W") is True
        res = await iso.click_mark(3)
        assert res["success"] is True

        with pytest.raises(KeyError):
            await iso.click_mark(999)

        # Verify isolated calls all propagated socket_path
        iso_calls = [c for c in calls if c[0] != "get_cursor_position"]
        assert len(iso_calls) > 0
        assert all(c[-1].get("socket_path") == iso_sock for c in iso_calls)

    asyncio.run(_run())


def test_cua_computer_lifecycle(monkeypatch):
    events = []

    monkeypatch.setattr(
        cua_backend,
        "create_isolated_desktop",
        lambda **kw: (
            events.append(("create", kw))
            or {"success": True, "desktop_id": "cua-vdesk", "socket_path": "/tmp/cua-vdesk/wayland-0"}
        ),
    )
    monkeypatch.setattr(
        cua_backend,
        "stop_isolated_desktop",
        lambda did: events.append(("stop", did)) or True,
    )
    monkeypatch.setattr(
        cua_backend,
        "launch_isolated_app",
        lambda cmd, **kw: events.append(("launch", cmd, kw)) or {"success": True, "pid": 1234},
    )

    async def _run():
        # Host mode: neither creates nor stops desktop
        async with DeepinCuaComputer(isolated=False) as host_comp:
            assert host_comp.os_type == "linux"
            assert host_comp.interface.effective_socket_path is None
        assert events == []

        # Isolated mode: creates on enter, launches inside desktop, stops on exit
        async with DeepinCuaComputer(isolated=True, backend="treeland", width=1280, height=720) as iso_comp:
            assert iso_comp.desktop_id == "cua-vdesk"
            assert iso_comp.interface.socket_path == "/tmp/cua-vdesk/wayland-0"
            res = await iso_comp.launch_app("sleep 1", sandbox=True)
            assert res["success"] is True

        assert events[0][0] == "create"
        assert events[1] == ("launch", "sleep 1", {"app_id": None, "sandbox": True, "sandbox_share_net": True, "desktop_id": "cua-vdesk"})
        assert events[2] == ("stop", "cua-vdesk")

    asyncio.run(_run())
