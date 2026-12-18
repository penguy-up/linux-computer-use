"""Tests for Phase 2 (P1) Treeland protocols: workspaces, compositor actions, keyboard/activity state."""

from __future__ import annotations

import asyncio
import json
import struct
from types import SimpleNamespace

import pytest

from deepin_computer_use.server import MCPServer
from deepin_computer_use.wayland import input_state, workspaces
from deepin_computer_use.wayland.client import pack_string


def test_parse_workspace_events_filters_removed():
    mgr_id = 4
    events = [
        (mgr_id, 1, struct.pack("<I", 10)),
        (10, 0, pack_string("uuid-0")),
        (10, 1, pack_string("workspace-0")),
        (10, 2, struct.pack("<II", 4, 0)),
        (10, 3, struct.pack("<I", 1)),  # active
        (10, 4, struct.pack("<I", 1)),  # can_activate
        (mgr_id, 1, struct.pack("<I", 11)),
        (11, 0, pack_string("uuid-1")),
        (11, 1, pack_string("workspace-1")),
        (11, 2, struct.pack("<II", 4, 1)),
        (11, 3, struct.pack("<I", 0)),
        (11, 4, struct.pack("<I", 1)),
        (mgr_id, 1, struct.pack("<I", 12)),
        (12, 1, pack_string("temp")),
        (12, 5, b""),  # removed
    ]
    parsed = workspaces.parse_workspace_events(mgr_id, events)
    assert set(parsed.keys()) == {10, 11}
    assert parsed[10]["active"] is True
    assert parsed[10]["coordinates"] == [0]
    assert parsed[10]["can_activate"] is True
    assert parsed[11]["active"] is False
    assert parsed[11]["coordinates"] == [1]


def test_trigger_compositor_action_rejects_unsafe():
    with pytest.raises(ValueError, match="Unsupported or unsafe"):
        workspaces.trigger_compositor_action("lockscreen")
    with pytest.raises(ValueError, match="Unsupported or unsafe"):
        workspaces.trigger_compositor_action("shutdown_menu")
    with pytest.raises(ValueError, match="Unsupported or unsafe"):
        workspaces.trigger_compositor_action("nonexistent_action")


def test_parse_keyboard_state_and_activity_events():
    watcher_id = 5
    kevents = [
        (watcher_id, 0, struct.pack("<II", input_state.MODIFIER_CAPS_LOCK, 0)),
        (watcher_id, 0, struct.pack("<II", input_state.MODIFIER_NUM_LOCK, 1)),
        (99, 0, struct.pack("<II", input_state.MODIFIER_CAPS_LOCK, 1)),  # wrong oid
    ]
    ks = input_state.parse_keyboard_state_events(watcher_id, kevents)
    assert ks == {"caps_lock": False, "num_lock": True}

    notifier_id = 7
    aevents = [
        (notifier_id, 0, struct.pack("<II", 0, 1)),  # mouse active
        (notifier_id, 0, struct.pack("<II", 1, 0)),  # wheel negative/inactive
        (notifier_id, 1, struct.pack("<I", 0)),  # drag started
        (notifier_id, 1, struct.pack("<I", 1)),  # drag dropped
    ]
    parsed = input_state.parse_activity_events(notifier_id, aevents)
    assert parsed == [
        {"type": "activity", "source": "mouse", "state": "active"},
        {"type": "activity", "source": "wheel", "state": "inactive", "pulse": True, "direction": "down"},
        {"type": "drag", "state": "started"},
        {"type": "drag", "state": "dropped"},
    ]


def test_mcp_p1_tools_list_and_calls(monkeypatch):
    monkeypatch.setattr(
        "deepin_computer_use.server.list_workspaces",
        lambda: [{"index": 1, "id": "u0", "name": "workspace-0", "active": True}],
    )
    monkeypatch.setattr("deepin_computer_use.server.switch_workspace", lambda target: target == "2")
    monkeypatch.setattr("deepin_computer_use.server.trigger_compositor_action", lambda act: act == "show_desktop")
    monkeypatch.setattr(
        "deepin_computer_use.server.get_keyboard_lock_state",
        lambda: {"caps_lock": False, "num_lock": True, "backend": "treeland_keyboard_state_notify_v1"},
    )

    server = MCPServer()
    list_resp = asyncio.run(server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}))
    names = {t["name"] for t in list_resp["result"]["tools"]}
    assert {"list_workspaces", "switch_workspace", "compositor_action", "get_keyboard_state"} <= names

    r_ws = asyncio.run(
        server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_workspaces", "arguments": {}}})
    )
    assert not r_ws["result"]["isError"]
    assert json.loads(r_ws["result"]["content"][0]["text"])[0]["name"] == "workspace-0"

    r_sw = asyncio.run(
        server.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "switch_workspace", "arguments": {"target": "2"}}})
    )
    assert not r_sw["result"]["isError"]

    r_act = asyncio.run(
        server.handle_request({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "compositor_action", "arguments": {"action": "show_desktop"}}})
    )
    assert not r_act["result"]["isError"]

    r_ks = asyncio.run(
        server.handle_request({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_keyboard_state", "arguments": {}}})
    )
    assert not r_ks["result"]["isError"]
    assert json.loads(r_ks["result"]["content"][0]["text"])["num_lock"] is True


def test_doctor_report_caps_lock_warn_and_pass(monkeypatch):
    from deepin_computer_use import diagnostics
    from deepin_computer_use.wayland import capture, client, outputs

    monkeypatch.setattr(diagnostics.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(diagnostics.os, "access", lambda *a: True)
    monkeypatch.setattr("deepin_computer_use.atspi.list_accessible_apps", lambda: ["wechat"])
    monkeypatch.setattr(
        client,
        "probe_protocols",
        lambda: {
            "ext_image_copy_capture_manager_v1": 1,
            "zwp_linux_dmabuf_v1": 4,
            "treeland_foreign_toplevel_manager_v3": 2,
            "zxdg_output_manager_v1": 3,
            "ext_workspace_manager_v1": 1,
            "treeland_compositor_action_v1": 1,
            "treeland_keyboard_state_notify_manager_v1": 1,
        },
    )
    monkeypatch.setattr(capture, "is_window_copy_capture_safe", lambda: (True, "ok"))
    monkeypatch.setattr(capture, "is_dmabuf_capture_available", lambda: (True, "/dev/dri/renderD128"))
    monkeypatch.setattr(outputs, "get_displays", lambda: [{"name": "eDP-1", "logical_width": 1706, "logical_height": 1066, "scale": 1.5, "is_primary": True}])
    monkeypatch.setattr(workspaces, "list_workspaces", lambda: [{"name": "workspace-0", "active": True}])

    monkeypatch.setattr(input_state, "get_keyboard_lock_state", lambda: {"caps_lock": True, "num_lock": False})
    rep_warn = diagnostics.doctor_report()
    k_chk = next(c for c in rep_warn["checks"] if "Keyboard Lock State" in c["component"])
    assert k_chk["status"] == "WARN"
    assert "Caps Lock: ON" in k_chk["detail"]

    monkeypatch.setattr(input_state, "get_keyboard_lock_state", lambda: {"caps_lock": False, "num_lock": True})
    rep_pass = diagnostics.doctor_report()
    k_chk2 = next(c for c in rep_pass["checks"] if "Keyboard Lock State" in c["component"])
    assert k_chk2["status"] == "PASS"
    assert "Caps Lock: OFF" in k_chk2["detail"]
