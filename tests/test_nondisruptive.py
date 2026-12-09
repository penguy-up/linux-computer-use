"""Test non-disruptive Computer Use features (CursorGuard, FocusGuard, AT-SPI, Isolation, Doctor)."""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from deepin_computer_use import diagnostics
from deepin_computer_use.atspi import tree
from deepin_computer_use.input import pointer
from deepin_computer_use.isolation import launch_isolated_app, list_isolated_apps, session, stop_isolated_app
from deepin_computer_use.server import MCPServer
from deepin_computer_use.windowing import treeland


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    monkeypatch.setattr(pointer, "_uinput_pointer", None)
    monkeypatch.setattr(pointer, "_last_cursor_x", 500)
    monkeypatch.setattr(pointer, "_last_cursor_y", 500)
    monkeypatch.setattr(tree, "_last_tree_nodes", {})


def test_cursor_guard(monkeypatch):
    moves = []

    def fake_move(x, y):
        moves.append((x, y))
        monkeypatch.setattr(pointer, "_last_cursor_x", x)
        monkeypatch.setattr(pointer, "_last_cursor_y", y)
        return True

    monkeypatch.setattr(pointer, "mouse_move", fake_move)
    monkeypatch.setattr(pointer, "get_cursor_position", lambda: (pointer._last_cursor_x, pointer._last_cursor_y))
    monkeypatch.setattr(pointer.time, "sleep", lambda _: None)

    fake_move(100, 200)
    with pointer.CursorGuard(enabled=True):
        fake_move(800, 900)
        assert pointer.get_cursor_position() == (800, 900)

    assert pointer.get_cursor_position() == (100, 200)


def test_mouse_click_restore_cursor(monkeypatch):
    class FakePtr:
        def move_to(self, x, y):
            pass

        def click(self, button="left", count=1):
            pass

    monkeypatch.setattr(pointer, "get_uinput_pointer", lambda **kwargs: FakePtr())
    monkeypatch.setattr(pointer, "_last_cursor_x", 150)
    monkeypatch.setattr(pointer, "_last_cursor_y", 250)
    monkeypatch.setattr(pointer.time, "sleep", lambda _: None)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(pointer, "XDOTOOL_BIN", None)

    pointer.mouse_click(600, 700, button="left", restore_cursor=True)
    assert pointer.get_cursor_position() == (150, 250)


def test_focus_guard_prefers_window_title(monkeypatch):
    focused = []
    monkeypatch.setattr(treeland, "get_active_toplevel", lambda: None)
    monkeypatch.setattr("deepin_computer_use.atspi.tree.get_active_window", lambda: ("chrome", "My Specific Tab"))
    monkeypatch.setattr(treeland, "focus_window", lambda target: focused.append(target) or True)

    with treeland.FocusGuard(enabled=True):
        pass

    assert focused == ["My Specific Tab"]


def test_focus_guard_falls_back_to_app(monkeypatch):
    focused = []
    monkeypatch.setattr(treeland, "get_active_toplevel", lambda: None)
    monkeypatch.setattr("deepin_computer_use.atspi.tree.get_active_window", lambda: ("chrome", "Missing Tab"))
    monkeypatch.setattr(
        treeland,
        "focus_window",
        lambda target: (focused.append(target) or (target == "chrome")),
    )

    with treeland.FocusGuard(enabled=True):
        pass

    assert focused == ["Missing Tab", "chrome"]


def test_isolated_app_lifecycle():
    res = launch_isolated_app("sleep 10", app_id="test-sleep")
    assert res["success"] is True
    pid = res["pid"]
    assert pid > 0

    active = list_isolated_apps()
    assert pid in [app["pid"] for app in active]

    assert stop_isolated_app(pid) is True


def test_stop_isolated_app_rejects_untracked_pid(monkeypatch):
    called = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: called.append((pid, sig)))
    assert stop_isolated_app(999999) is False
    assert called == []


def test_launch_isolated_app_handles_invalid_command():
    res_quote = launch_isolated_app('echo "unterminated')
    assert res_quote["success"] is False

    res_empty = launch_isolated_app("   ")
    assert res_empty["success"] is False


def test_atspi_utf8_byte_length_and_bounded_tree(monkeypatch):
    inserted = []

    class FakeEditable:
        def set_text_contents(self, val):
            raise RuntimeError("not supported")

        def delete_text(self, start, end):
            pass

        def insert_text(self, pos, val, length):
            inserted.append((pos, val, length))
            return True

    class FakeNode:
        def __init__(self, name, role="text", children=None, editable=None):
            self._name = name
            self._role = role
            self._children = children or []
            self._editable = editable

        def get_name(self):
            return self._name

        def get_role_name(self):
            return self._role

        def get_description(self):
            return ""

        def get_child_count(self):
            return len(self._children)

        def get_child_at_index(self, idx):
            return self._children[idx]

        def get_component_iface(self):
            return None

        def get_action_iface(self):
            return None

        def get_state_set(self):
            return None

        def get_editable_text_iface(self):
            return self._editable

    target_input = FakeNode("InputBox", "text", editable=FakeEditable())
    deep_child = FakeNode("DeepChild", "label")
    branch = FakeNode("Branch", "panel", children=[deep_child])
    app = FakeNode("TestApp", "application", children=[branch, target_input])
    desktop = FakeNode("Desktop", "desktop", children=[app])

    fake_atspi = SimpleNamespace(get_desktop=lambda idx: desktop)
    monkeypatch.setattr(tree, "HAVE_ATSPI", True)
    monkeypatch.setattr(tree, "Atspi", fake_atspi, raising=False)

    # Extract tree with max_depth=1 so DeepChild is excluded from tree
    res = tree.get_accessibility_tree("TestApp", max_depth=1, max_nodes=50)
    assert res["app"] == "TestApp"
    # Node IDs: 1=TestApp, 2=Branch, 3=InputBox
    input_id = res["tree"]["children"][1]["id"]
    assert input_id == 3

    # Setting text by cached node ID 3 must hit target_input even though Branch had an unvisited child
    assert tree.set_element_value("TestApp", str(input_id), "你好") is True
    assert inserted == [(0, "你好", len("你好".encode("utf-8")))]
    assert inserted[0][2] == 6

    # _find_node_by_selector must respect max_nodes
    assert tree._find_node_by_selector(app, "InputBox", max_nodes=2) is None


def test_doctor_does_not_send_return_key(monkeypatch):
    invoked = []

    def fake_run(cmd, **kwargs):
        invoked.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(diagnostics.subprocess, "run", fake_run)
    monkeypatch.setattr(diagnostics, "WTYPE_BIN", "/usr/bin/wtype")
    monkeypatch.setattr(diagnostics, "GRIM_BIN", "/usr/bin/grim")
    monkeypatch.setattr(diagnostics, "WLRCTL_BIN", "/usr/bin/wlrctl")
    monkeypatch.setattr("deepin_computer_use.atspi.list_accessible_apps", lambda: [])

    diagnostics.doctor_report()
    wtype_cmds = [c for c in invoked if c[0] == "/usr/bin/wtype"]
    assert len(wtype_cmds) == 1
    assert "Return" not in wtype_cmds[0]


def test_mcp_new_tools_listed():
    server = MCPServer()
    req = {
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/list",
        "params": {},
    }
    resp = asyncio.run(server.handle_request(req))
    assert resp is not None
    tools = resp["result"]["tools"]
    tool_names = [t["name"] for t in tools]

    assert "set_accessibility_text" in tool_names
    assert "get_active_window" in tool_names
    assert "launch_isolated_app" in tool_names
    assert "list_isolated_apps" in tool_names
    assert "stop_isolated_app" in tool_names


def test_mcp_get_active_window_call(monkeypatch):
    monkeypatch.setattr("deepin_computer_use.server.get_active_window", lambda: ("TestApp", "TestWindow"))
    server = MCPServer()
    req = {
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {
            "name": "get_active_window",
            "arguments": {},
        },
    }
    resp = asyncio.run(server.handle_request(req))
    assert resp is not None
    assert not resp["result"]["isError"]
    data = json.loads(resp["result"]["content"][0]["text"])
    assert data == {"active_app": "TestApp", "active_window": "TestWindow"}


def test_mcp_isolated_app_tools():
    server = MCPServer()
    launch_req = {
        "jsonrpc": "2.0",
        "id": 12,
        "method": "tools/call",
        "params": {
            "name": "launch_isolated_app",
            "arguments": {"command": "sleep 10", "app_id": "test-mcp-sleep"},
        },
    }
    resp = asyncio.run(server.handle_request(launch_req))
    assert resp is not None
    assert not resp["result"]["isError"]
    res_data = json.loads(resp["result"]["content"][0]["text"])
    pid = res_data["pid"]

    list_req = {
        "jsonrpc": "2.0",
        "id": 13,
        "method": "tools/call",
        "params": {
            "name": "list_isolated_apps",
            "arguments": {},
        },
    }
    list_resp = asyncio.run(server.handle_request(list_req))
    assert list_resp is not None
    assert str(pid) in list_resp["result"]["content"][0]["text"]

    stop_req = {
        "jsonrpc": "2.0",
        "id": 14,
        "method": "tools/call",
        "params": {
            "name": "stop_isolated_app",
            "arguments": {"pid": pid},
        },
    }
    stop_resp = asyncio.run(server.handle_request(stop_req))
    assert stop_resp is not None
    assert not stop_resp["result"]["isError"]
