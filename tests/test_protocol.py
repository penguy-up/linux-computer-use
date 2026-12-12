"""Test standard MCP JSON-RPC protocol handling."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from unittest.mock import MagicMock

from deepin_computer_use import __version__
from deepin_computer_use.server import MCPServer, SERVER_VERSION, run_stdio_server


def test_initialize_handshake():
    server = MCPServer()
    init_request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "1.0.0"},
        },
    }
    resp = asyncio.run(server.handle_request(init_request))
    assert resp is not None
    assert resp["id"] == 1
    assert "result" in resp
    assert resp["result"]["serverInfo"]["name"] == "deepin-computer-use"
    assert resp["result"]["serverInfo"]["version"] == __version__ == SERVER_VERSION
    assert "tools" in resp["result"]["capabilities"]


def test_notifications_return_none():
    server = MCPServer()
    resp = asyncio.run(server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))
    assert resp is None


def test_tools_list():
    server = MCPServer()
    req = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/list",
        "params": {},
    }
    resp = asyncio.run(server.handle_request(req))
    assert resp is not None
    tools = resp["result"]["tools"]
    tool_names = [t["name"] for t in tools]
    assert "screenshot" in tool_names
    assert "list_windows" in tool_names
    assert "list_displays" in tool_names
    assert "focus_window" in tool_names
    assert "press_key" in tool_names
    assert "type_text" in tool_names
    assert "mouse_click" in tool_names
    assert "open_app" in tool_names
    assert "wait" in tool_names
    assert "release_all_buttons" in tool_names
    assert "doctor" in tool_names


def test_screenshot_call(monkeypatch):
    fake_b64 = base64.b64encode(b"fake-png-bytes").decode("ascii")
    fake_result = {
        "mime_type": "image/png",
        "data_url": f"data:image/png;base64,{fake_b64}",
        "base64_data": fake_b64,
        "width": 800,
        "height": 600,
        "coordinate_width": 1920,
        "coordinate_height": 1080,
        "scale": 0.4167,
        "resized": True,
        "bytes": 14,
        "original_bytes": 100,
        "format": "png",
        "quality": None,
        "timestamp": 1234.5,
    }
    captured_kwargs = {}

    def fake_capture(**kwargs):
        captured_kwargs.update(kwargs)
        return fake_result

    monkeypatch.setattr("deepin_computer_use.server.capture_screenshot", fake_capture)

    server = MCPServer()
    req = {
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {
            "name": "screenshot",
            "arguments": {"max_width": 800, "max_height": 600, "format": "png", "window": "wechat", "output": "eDP-1"},
        },
    }
    resp = asyncio.run(server.handle_request(req))
    assert resp is not None
    assert not resp["result"]["isError"]
    assert captured_kwargs["output_format"] == "png"
    assert captured_kwargs["window"] == "wechat"
    assert captured_kwargs["output"] == "eDP-1"

    content = resp["result"]["content"]
    assert content[0]["type"] == "image"
    assert content[0]["data"] == fake_b64
    assert content[0]["mimeType"] == "image/png"

    meta = json.loads(content[1]["text"])
    assert meta["width"] == 800
    assert "base64_data" not in meta
    assert "data_url" not in meta


def test_list_displays_call(monkeypatch):
    monkeypatch.setattr(
        "deepin_computer_use.server.get_desktop_geometry",
        lambda: {
            "origin_x": 0,
            "origin_y": 0,
            "logical_width": 1706,
            "logical_height": 1066,
            "physical_width": 2560,
            "physical_height": 1600,
            "primary_scale": 1.5,
            "displays": [{"name": "eDP-1"}],
        },
    )
    server = MCPServer()
    req = {
        "jsonrpc": "2.0",
        "id": 6,
        "method": "tools/call",
        "params": {"name": "list_displays", "arguments": {}},
    }
    resp = asyncio.run(server.handle_request(req))
    assert resp is not None
    assert not resp["result"]["isError"]
    data = json.loads(resp["result"]["content"][0]["text"])
    assert data["primary_scale"] == 1.5
    assert data["displays"][0]["name"] == "eDP-1"


def test_doctor_call(monkeypatch):
    monkeypatch.setattr(
        "deepin_computer_use.server.doctor_report",
        lambda: {
            "status": "HEALTHY",
            "checks": [{"component": "Test", "status": "PASS", "detail": "ok"}],
            "wayland_display": "treeland.socket",
            "display": ":1",
            "runtime_dir": "/run/user/1000",
        },
    )
    server = MCPServer()
    req = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "doctor",
            "arguments": {},
        },
    }
    resp = asyncio.run(server.handle_request(req))
    assert resp is not None
    assert not resp["result"]["isError"]
    content = resp["result"]["content"][0]["text"]
    assert "Deepin Computer Use Diagnostics" in content


def test_release_all_buttons_call(monkeypatch):
    monkeypatch.setattr("deepin_computer_use.server.release_all_buttons", lambda: [])
    server = MCPServer()
    req = {
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {
            "name": "release_all_buttons",
            "arguments": {},
        },
    }
    resp = asyncio.run(server.handle_request(req))
    assert resp is not None
    assert not resp["result"]["isError"]
    assert "released" in resp["result"]["content"][0]["text"].lower()


def test_stdio_server_error_codes(monkeypatch):
    lines = [
        b"{bad json\n",
        b"[1, 2, 3]\n",
        b'{"jsonrpc": "2.0", "id": 99, "method": "boom"}\n',
        b"",
    ]

    class FakeReader:
        def __init__(self, limit=None):
            self.limit = limit
            self.idx = 0

        async def readline(self):
            item = lines[self.idx]
            self.idx += 1
            return item

    created_readers = []

    def fake_stream_reader(limit=65536):
        r = FakeReader(limit=limit)
        created_readers.append(r)
        return r

    async def fake_connect_read_pipe(factory, pipe):
        return None, None

    async def boom_handle(self, req):
        raise RuntimeError("unexpected failure")

    out_buf = io.StringIO()
    monkeypatch.setattr(asyncio, "StreamReader", fake_stream_reader)
    monkeypatch.setattr(asyncio, "StreamReaderProtocol", lambda r: object())
    monkeypatch.setattr(MCPServer, "handle_request", boom_handle)
    monkeypatch.setattr("deepin_computer_use.server.sys.stdout", out_buf)

    async def run():
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "connect_read_pipe", fake_connect_read_pipe)
        await run_stdio_server()

    asyncio.run(run())
    assert created_readers[0].limit >= 16 * 1024 * 1024

    responses = [json.loads(line) for line in out_buf.getvalue().splitlines()]
    assert responses[0]["error"]["code"] == -32700
    assert responses[0]["id"] is None
    assert responses[1]["error"]["code"] == -32600
    assert responses[1]["id"] is None
    assert responses[2]["error"]["code"] == -32603
    assert responses[2]["id"] == 99


def test_wait_and_open_app_and_click_with_image_coords(monkeypatch):
    monkeypatch.setattr("deepin_computer_use.server.map_image_to_logical", lambda x, y: (x * 2, y * 2))
    clicked = []
    monkeypatch.setattr("deepin_computer_use.server.mouse_click", lambda x, y, btn, cnt, rc: clicked.append((x, y, btn, cnt, rc)) or True)
    fake_b64 = base64.b64encode(b"shot").decode("ascii")
    monkeypatch.setattr(
        "deepin_computer_use.server.capture_screenshot",
        lambda **kwargs: {
            "mime_type": "image/png",
            "data_url": f"data:image/png;base64,{fake_b64}",
            "base64_data": fake_b64,
            "width": 1706,
            "height": 1066,
            "coordinate_width": 2560,
            "coordinate_height": 1600,
            "scale": 0.6664,
            "resized": True,
            "bytes": 4,
            "original_bytes": 10,
            "format": "png",
            "quality": None,
            "timestamp": 1.0,
        },
    )
    monkeypatch.setattr(
        "deepin_computer_use.server.open_app",
        lambda app, args=None, wait_for_window=True, timeout_s=8.0: {
            "success": True,
            "action": "launched",
            "app": app,
        },
    )

    server = MCPServer()

    # mouse_click with coordinate_space="image" and return_screenshot=True
    click_resp = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "mouse_click",
                "arguments": {"x": 100, "y": 200, "coordinate_space": "image", "wait_ms": 0, "return_screenshot": True},
            },
        })
    )
    assert not click_resp["result"]["isError"]
    assert clicked == [(200, 400, "left", 1, False)]
    assert len(click_resp["result"]["content"]) == 3
    assert click_resp["result"]["content"][1]["type"] == "image"

    # wait tool
    wait_resp = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "wait", "arguments": {"ms": 0, "return_screenshot": True}},
        })
    )
    assert not wait_resp["result"]["isError"]
    assert wait_resp["result"]["content"][1]["type"] == "image"

    # open_app tool
    open_resp = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {"name": "open_app", "arguments": {"app": "wechat"}},
        })
    )
    assert not open_resp["result"]["isError"]
    assert json.loads(open_resp["result"]["content"][0]["text"])["action"] == "launched"
