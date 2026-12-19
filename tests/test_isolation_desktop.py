"""Tests for Step A: Headless isolated virtual desktop, bwrap sandbox, and virtual pointer."""

from __future__ import annotations

import asyncio
import json
import os
import struct
from types import SimpleNamespace

import pytest

from deepin_computer_use import config, diagnostics, screenshot
from deepin_computer_use.input import keyboard, pointer
from deepin_computer_use.isolation import (
    build_bwrap_command,
    create_isolated_desktop,
    detect_headless_compositors,
    launch_isolated_app,
    list_isolated_apps,
    list_isolated_desktops,
    resolve_desktop_socket,
    session,
    stop_isolated_app,
    stop_isolated_desktop,
)
from deepin_computer_use.server import MCPServer
from deepin_computer_use.wayland import toplevels, virtual_keyboard, virtual_pointer
from deepin_computer_use.wayland.client import pack_string
from deepin_computer_use.windowing import treeland


@pytest.fixture(autouse=True)
def clean_isolation_registries():
    yield
    for pid in list(session._ISOLATED_APPS.keys()):
        try:
            stop_isolated_app(pid, timeout=1.0)
        except Exception:
            session._ISOLATED_APPS.pop(pid, None)
    for did in list(session._ISOLATED_DESKTOPS.keys()):
        try:
            stop_isolated_desktop(did, timeout=1.0)
        except Exception:
            session._ISOLATED_DESKTOPS.pop(did, None)
    virtual_pointer.close_virtual_pointer()
    virtual_keyboard.close_virtual_keyboard()


def test_wayland_env_socket_path():
    abs_env = config.wayland_env("/tmp/dcu-vdesk-abc/wayland-0")
    assert abs_env["XDG_RUNTIME_DIR"] == "/tmp/dcu-vdesk-abc"
    assert abs_env["WAYLAND_DISPLAY"] == "wayland-0"
    assert "DISPLAY" not in abs_env

    rel_env = config.wayland_env("wayland-9")
    assert rel_env["WAYLAND_DISPLAY"] == "wayland-9"
    assert "DISPLAY" not in rel_env

    default_env = config.wayland_env()
    assert default_env["WAYLAND_DISPLAY"] == config.WAYLAND_DISPLAY


def test_detect_headless_compositors(monkeypatch):
    fake_bins = {"treeland": "/usr/bin/treeland", "labwc": "/usr/bin/labwc", "bwrap": "/usr/bin/bwrap"}
    monkeypatch.setattr(session, "find_executable", lambda name: fake_bins.get(name))

    res = detect_headless_compositors()
    assert res["preferred_backend"] == "labwc"
    assert set(res["available"]) == {"labwc", "treeland"}
    assert res["bwrap_available"] is True
    assert res["bwrap_path"] == "/usr/bin/bwrap"


def test_build_bwrap_command(monkeypatch, tmp_path):
    monkeypatch.setattr(session, "find_executable", lambda name: "/usr/bin/bwrap" if name == "bwrap" else None)
    wdir = tmp_path / "work"
    wdir.mkdir()

    cmd = build_bwrap_command(
        ["python3", "-c", "print(1)"],
        runtime_dir="/tmp/rt",
        wayland_display="wayland-0",
        share_net=False,
        writable_dirs=[str(wdir)],
    )
    assert cmd[0] == "/usr/bin/bwrap"
    assert "--unshare-net" in cmd
    assert "--unshare-pid" in cmd
    assert "--unsetenv" in cmd
    assert "DISPLAY" in cmd
    assert "--bind" in cmd
    assert str(wdir) in cmd
    assert cmd[-4:] == ["--", "python3", "-c", "print(1)"]


def test_isolated_desktop_lifecycle(monkeypatch):
    class FakeProc:
        def __init__(self):
            self.pid = 424242
            self._rc = None

        def poll(self):
            return self._rc

        def terminate(self):
            self._rc = 0

        def wait(self, timeout=None):
            self._rc = 0
            return 0

        def kill(self):
            self._rc = -9

    monkeypatch.setattr(
        session,
        "detect_headless_compositors",
        lambda: {
            "available": ["treeland"],
            "paths": {"treeland": "/usr/bin/treeland"},
            "preferred_backend": "treeland",
            "bwrap_available": True,
            "bwrap_path": "/usr/bin/bwrap",
        },
    )

    def fake_popen(cmd, env=None, **kwargs):
        sock = os.path.join(env["XDG_RUNTIME_DIR"], "wayland-0")
        with open(sock, "w", encoding="utf-8") as f:
            f.write("")
        return FakeProc()

    monkeypatch.setattr(session.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        session,
        "probe_protocols",
        lambda socket_path=None, timeout=1.0: {
            "wl_output": 4,
            "ext_image_copy_capture_manager_v1": 1,
            "zwp_virtual_keyboard_manager_v1": 1,
            "treeland_foreign_toplevel_manager_v3": 2,
            "ext_data_control_manager_v1": 1,
        },
    )

    res = create_isolated_desktop(name="test-desk", backend="treeland", width=1280, height=720)
    assert res["success"] is True
    assert res["desktop_id"] == "test-desk"
    assert res["protocols"]["virtual_keyboard"] is True
    assert res["protocols"]["virtual_pointer"] is False
    assert "zwlr_virtual_pointer_manager_v1" in res["note"]
    rt_dir = res["runtime_dir"]
    assert os.path.isdir(rt_dir)

    assert resolve_desktop_socket("test-desk") == res["socket_path"]
    desktops = list_isolated_desktops()
    assert [d["desktop_id"] for d in desktops] == ["test-desk"]

    assert stop_isolated_desktop("test-desk") is True
    assert list_isolated_desktops() == []
    assert not os.path.exists(rt_dir)


def test_launch_isolated_app_with_desktop_and_sandbox(monkeypatch):
    monkeypatch.setattr(
        session,
        "create_isolated_desktop",
        lambda backend="auto": {
            "success": True,
            "desktop_id": "auto-vdesk",
            "runtime_dir": "/tmp/fake-rt",
            "wayland_display": "wayland-0",
            "socket_path": "/tmp/fake-rt/wayland-0",
        },
    )
    stopped_desktops = []
    monkeypatch.setattr(session, "stop_isolated_desktop", lambda did, timeout=3.0: stopped_desktops.append(did) or True)
    monkeypatch.setattr(session, "find_executable", lambda name: "/usr/bin/bwrap" if name == "bwrap" else None)

    class FakeDesktopProc:
        def poll(self):
            return None

    session._ISOLATED_DESKTOPS["auto-vdesk"] = {
        "desktop_id": "auto-vdesk",
        "runtime_dir": "/tmp/fake-rt",
        "wayland_display": "wayland-0",
        "socket_path": "/tmp/fake-rt/wayland-0",
        "process": FakeDesktopProc(),
    }

    launched = {}

    class FakeAppProc:
        pid = 515151

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    def fake_popen(args, env=None, **kwargs):
        launched["args"] = args
        launched["env"] = env
        return FakeAppProc()

    monkeypatch.setattr(session.subprocess, "Popen", fake_popen)

    res = launch_isolated_app(
        "echo hello",
        app_id="echo-test",
        create_desktop=True,
        sandbox=True,
        sandbox_share_net=False,
    )
    assert res["success"] is True
    assert res["desktop_id"] == "auto-vdesk"
    assert res["socket_path"] == "/tmp/fake-rt/wayland-0"
    assert res["sandboxed"] is True
    assert launched["args"][0] == "/usr/bin/bwrap"
    assert "--unshare-net" in launched["args"]
    assert "--unsetenv" in launched["args"]
    assert "DBUS_SESSION_BUS_ADDRESS" in launched["args"]
    assert "XAUTHORITY" in launched["args"]
    assert "DISPLAY" not in launched["env"]
    assert "XAUTHORITY" not in launched["env"]
    assert "DBUS_SESSION_BUS_ADDRESS" not in launched["env"]
    assert launched["env"]["QT_QPA_PLATFORM"] == "wayland"
    assert launched["env"]["GDK_BACKEND"] == "wayland"
    assert launched["env"]["XDG_SESSION_TYPE"] == "wayland"
    assert launched["env"]["ELECTRON_OZONE_PLATFORM_HINT"] == "wayland"
    assert launched["env"]["WAYLAND_DISPLAY"] == "wayland-0"

    assert stop_isolated_app(515151) is True
    assert stopped_desktops == ["auto-vdesk"]


def test_launch_isolated_app_detects_premature_exit(monkeypatch, tmp_path):
    rt_dir = str(tmp_path / "rt")
    os.makedirs(rt_dir, exist_ok=True)
    stopped_desktops = []
    monkeypatch.setattr(session, "stop_isolated_desktop", lambda did, timeout=3.0: stopped_desktops.append(did) or True)

    class FakeDesktopProc:
        def poll(self):
            return None

    session._ISOLATED_DESKTOPS["premature-desk"] = {
        "desktop_id": "premature-desk",
        "runtime_dir": rt_dir,
        "wayland_display": "wayland-0",
        "socket_path": os.path.join(rt_dir, "wayland-0"),
        "process": FakeDesktopProc(),
    }

    class DeadProc:
        pid = 626262

        def poll(self):
            return 1

    def fake_popen(args, env=None, stderr=None, **kwargs):
        if stderr is not None and hasattr(stderr, "write"):
            stderr.write(b"Failed to connect to display\n")
            stderr.flush()
        return DeadProc()

    monkeypatch.setattr(session.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        session,
        "create_isolated_desktop",
        lambda backend="auto": {
            "success": True,
            "desktop_id": "premature-desk",
            "runtime_dir": rt_dir,
            "wayland_display": "wayland-0",
            "socket_path": os.path.join(rt_dir, "wayland-0"),
        },
    )

    try:
        res = launch_isolated_app("bad-app", create_desktop=True, startup_check_s=0.0)
        assert res["success"] is False
        assert res["exit_code"] == 1
        assert "Failed to connect to display" in res["stderr"]
        assert 626262 not in session._ISOLATED_APPS
        assert stopped_desktops == ["premature-desk"]
    finally:
        session._ISOLATED_DESKTOPS.pop("premature-desk", None)


def test_virtual_pointer_wire_messages_and_strict_isolation(monkeypatch):
    sent = []

    class FakeConn:
        def __init__(self, socket_path=None, timeout=2.0):
            self.socket_path = socket_path
            self._next = 10

        def connect(self):
            return self

        def bind(self, iface, max_version=1):
            return 2 if iface == "wl_seat" else 3 if iface == "zwlr_virtual_pointer_manager_v1" else None

        def alloc_id(self):
            self._next += 1
            return self._next

        def send_msg(self, oid, op, payload=b"", fds=None):
            sent.append((oid, op, payload))

        def roundtrip(self):
            return []

        def close(self):
            pass

    monkeypatch.setattr(virtual_pointer, "WaylandConnection", FakeConn)
    vp = virtual_pointer.get_virtual_pointer("/tmp/dcu-vdesk/wayland-0")
    vp.move_to(320, 240, 1280, 720)
    vp.click("left", count=1)
    vp.scroll(steps=2, horizontal=False)

    ops = [op for _oid, op, _p in sent]
    assert 0 in ops  # create_virtual_pointer
    assert 1 in ops  # motion_absolute
    assert 2 in ops  # button
    assert 3 in ops  # axis
    assert 4 in ops  # frame
    assert 5 in ops  # axis_source
    assert 7 in ops  # axis_discrete

    # Strict isolation: when socket_path is set, mouse_move must NEVER fall back to uinput
    uinput_called = []
    monkeypatch.setattr(pointer, "get_uinput_pointer", lambda **kw: uinput_called.append(True))

    class MissingVP:
        def move_to(self, x, y, xe, ye):
            raise RuntimeError("zwlr_virtual_pointer_manager_v1 not advertised")

    monkeypatch.setattr(pointer, "get_virtual_pointer", lambda socket_path=None: MissingVP())
    with pytest.raises(RuntimeError, match="zwlr_virtual_pointer_manager_v1"):
        pointer.mouse_move(10, 20, socket_path="/tmp/other/wayland-0")
    assert uinput_called == []


def test_parse_wlr_toplevel_events():
    mgr_id = 5
    hid = 10
    events = [
        (mgr_id, 0, struct.pack("<I", hid)),  # toplevel(new_id)
        (hid, 0, pack_string("Isolated Terminal")),  # title
        (hid, 1, pack_string("org.deepin.terminal")),  # app_id
        (hid, 4, struct.pack("<II", 4, 2)),  # state: [activated]
    ]
    parsed = toplevels.parse_wlr_toplevel_events(mgr_id, events)
    assert hid in parsed
    assert parsed[hid]["title"] == "Isolated Terminal"
    assert parsed[hid]["app_id"] == "org.deepin.terminal"
    assert parsed[hid]["states"] == ["activated"]


def test_mcp_isolated_desktop_tools(monkeypatch):
    monkeypatch.setattr(
        "deepin_computer_use.server.create_isolated_desktop",
        lambda **kw: {"success": True, "desktop_id": "vdesk-1", "socket_path": "/tmp/vdesk-1/wayland-0"},
    )
    monkeypatch.setattr(
        "deepin_computer_use.server.list_isolated_desktops",
        lambda: [{"desktop_id": "vdesk-1", "status": "running"}],
    )
    monkeypatch.setattr("deepin_computer_use.server.stop_isolated_desktop", lambda did: did == "vdesk-1")
    monkeypatch.setattr(
        "deepin_computer_use.server.resolve_desktop_socket",
        lambda did: "/tmp/vdesk-1/wayland-0" if did == "vdesk-1" else None,
    )
    captured_sockets = []
    monkeypatch.setattr(
        "deepin_computer_use.server.list_windows",
        lambda socket_path=None: captured_sockets.append(socket_path) or [{"title": "Win1"}],
    )

    server = MCPServer()
    tools_resp = asyncio.run(server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}))
    tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
    assert "create_isolated_desktop" in tool_names
    assert "list_isolated_desktops" in tool_names
    assert "stop_isolated_desktop" in tool_names

    c_resp = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "create_isolated_desktop", "arguments": {"backend": "treeland"}},
        })
    )
    assert not c_resp["result"]["isError"]
    assert json.loads(c_resp["result"]["content"][0]["text"])["desktop_id"] == "vdesk-1"

    w_resp = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_windows", "arguments": {"desktop_id": "vdesk-1"}},
        })
    )
    assert not w_resp["result"]["isError"]
    assert captured_sockets == ["/tmp/vdesk-1/wayland-0"]

    s_resp = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "stop_isolated_desktop", "arguments": {"desktop_id": "vdesk-1"}},
        })
    )
    assert not s_resp["result"]["isError"]


def test_doctor_includes_isolated_desktop_check(monkeypatch):
    monkeypatch.setattr(diagnostics.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(diagnostics, "WTYPE_BIN", "/usr/bin/wtype")
    monkeypatch.setattr(diagnostics, "GRIM_BIN", "/usr/bin/grim")
    monkeypatch.setattr(diagnostics, "WLRCTL_BIN", "/usr/bin/wlrctl")
    monkeypatch.setattr("deepin_computer_use.atspi.list_accessible_apps", lambda: [])

    rep = diagnostics.doctor_report()
    names = [c["component"] for c in rep["checks"]]
    assert "Isolated Virtual Desktop (Headless Wayland + bwrap)" in names
