"""Live integration tests running inside an isolated headless Wayland desktop."""

from __future__ import annotations

import asyncio
import base64
import json

import pytest

from deepin_computer_use.input import mouse_move, press_key
from deepin_computer_use.isolation import (
    create_isolated_desktop,
    detect_headless_compositors,
    list_isolated_desktops,
    stop_isolated_desktop,
)
from deepin_computer_use.screenshot import capture_screenshot, get_screen_size
from deepin_computer_use.server import MCPServer
from deepin_computer_use.windowing import list_windows

pytestmark = pytest.mark.integration


def _require_headless_compositor():
    info = detect_headless_compositors()
    if not info.get("preferred_backend"):
        pytest.skip("No headless Wayland compositor available on this host")


def test_headless_desktop_capture_and_input_e2e():
    _require_headless_compositor()

    res = create_isolated_desktop(name="pytest-headless", width=1280, height=720)
    assert res.get("success") is True, f"Failed to create headless desktop: {res}"
    desktop_id = res["desktop_id"]
    socket_path = res["socket_path"]

    try:
        active_ids = {d["desktop_id"] for d in list_isolated_desktops()}
        assert desktop_id in active_ids

        w, h = get_screen_size(socket_path=socket_path)
        assert w > 0 and h > 0

        shot = capture_screenshot(
            socket_path=socket_path,
            output_format="jpeg",
            max_width=640,
            max_height=360,
        )
        assert shot["mime_type"] == "image/jpeg"
        assert shot["width"] > 0 and shot["height"] > 0
        raw = base64.b64decode(shot["base64_data"])
        assert raw.startswith(b"\xff\xd8\xff")

        windows = list_windows(socket_path=socket_path)
        assert isinstance(windows, list)

        assert press_key("Escape", socket_path=socket_path) is True

        if res.get("backend") in ("labwc", "sway"):
            assert mouse_move(100, 100, socket_path=socket_path) is True
        else:
            # Treeland does not advertise zwlr_virtual_pointer_manager_v1; verify strict isolation never leaks to host /dev/uinput
            with pytest.raises(RuntimeError, match="zwlr_virtual_pointer_manager_v1"):
                mouse_move(100, 100, socket_path=socket_path)
    finally:
        assert stop_isolated_desktop(desktop_id) is True

    remaining_ids = {d["desktop_id"] for d in list_isolated_desktops()}
    assert desktop_id not in remaining_ids


def test_mcp_server_isolated_desktop_e2e():
    _require_headless_compositor()

    server = MCPServer()
    created = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "create_isolated_desktop",
                "arguments": {"name": "pytest-mcp-headless", "width": 1280, "height": 720},
            },
        })
    )
    assert not created["result"]["isError"]
    info = json.loads(created["result"]["content"][0]["text"])
    assert info["success"] is True
    desktop_id = info["desktop_id"]

    try:
        size_resp = asyncio.run(
            server.handle_request({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "get_screen_size", "arguments": {"desktop_id": desktop_id}},
            })
        )
        assert not size_resp["result"]["isError"]
        size_data = json.loads(size_resp["result"]["content"][0]["text"])
        assert size_data["width"] > 0 and size_data["height"] > 0

        shot_resp = asyncio.run(
            server.handle_request({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "screenshot",
                    "arguments": {"desktop_id": desktop_id, "format": "jpeg"},
                },
            })
        )
        assert not shot_resp["result"]["isError"]
        assert shot_resp["result"]["content"][0]["type"] == "image"
        assert shot_resp["result"]["content"][0]["mimeType"] == "image/jpeg"
    finally:
        stop_resp = asyncio.run(
            server.handle_request({
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "stop_isolated_desktop", "arguments": {"desktop_id": desktop_id}},
            })
        )
        assert not stop_resp["result"]["isError"]
