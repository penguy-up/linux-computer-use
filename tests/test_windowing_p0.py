"""Tests for P0 windowing enhancements: process_name enrichment and open_app."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

from deepin_computer_use.wayland import toplevels
from deepin_computer_use.windowing import launcher


def test_match_handle_falls_back_to_process_name():
    handles = {
        10: {
            "handle_id": 10,
            "pid": 1234,
            "process_name": "WeChatAppEx",
            "app_id": "",
            "title": "创座TRON",
            "identifier": 495,
            "states": ["activated"],
            "closed": False,
        }
    }
    assert toplevels._match_handle(handles, "WeChatAppEx") == 10
    assert toplevels._match_handle(handles, "wechatappex") == 10
    assert toplevels._match_handle(handles, "创座") == 10
    assert toplevels._match_handle(handles, "495") == 10


def test_open_app_focuses_existing_window(monkeypatch):
    focused = []
    win = {"identifier": 495, "app_id": "", "process_name": "WeChatAppEx", "title": "创座TRON"}
    monkeypatch.setattr(launcher, "list_windows", lambda: [win])
    monkeypatch.setattr(launcher, "focus_window", lambda target: focused.append(target) or True)

    res = launcher.open_app("WeChatAppEx")
    assert res["success"] is True
    assert res["action"] == "focused_existing"
    assert focused == ["创座TRON"]


def test_open_app_wakes_dock_app(monkeypatch):
    focused = []
    win = {"identifier": 463, "app_id": "wechat", "process_name": "wechat", "title": "微信"}
    monkeypatch.setattr(launcher, "list_windows", lambda: [] if not focused else [win])
    monkeypatch.setattr(launcher, "list_dock_apps", lambda: [{"app_id": "com.tencent.wechat"}])

    def fake_activate(app_id):
        focused.append(("dock", app_id))
        return True

    monkeypatch.setattr(launcher, "activate_dock_app", fake_activate)
    monkeypatch.setattr(launcher, "focus_window", lambda t: focused.append(("focus", t)) or True)
    monkeypatch.setattr(launcher.time, "sleep", lambda _: None)

    res = launcher.open_app("wechat", timeout_s=1.0)
    assert res["success"] is True
    assert res["action"] == "activated_dock"
    assert ("dock", "com.tencent.wechat") in focused


def test_resolve_desktop_broken_exec_falls_back_to_opt_apps(tmp_path, monkeypatch):
    desktop = tmp_path / "com.tencent.wechat.desktop"
    desktop.write_text(
        "[Desktop Entry]\nName=微信\nExec=/nonexistent/bin/wechat %U\nType=Application\n",
        encoding="utf-8",
    )
    opt_bin = tmp_path / "opt_wechat"
    opt_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    opt_bin.chmod(0o755)

    monkeypatch.setattr(launcher, "_iter_desktop_files", lambda: [desktop])
    real_isfile = os.path.isfile
    real_access = os.access

    def fake_isfile(p):
        if p == "/opt/apps/com.tencent.wechat/files/wechat":
            return True
        return real_isfile(p)

    def fake_access(p, mode):
        if p == "/opt/apps/com.tencent.wechat/files/wechat":
            return True
        return real_access(p, mode)

    monkeypatch.setattr(launcher.os.path, "isfile", fake_isfile)
    monkeypatch.setattr(launcher.os, "access", fake_access)

    cmd, stem = launcher._resolve_app_command("微信")
    assert cmd == ["/opt/apps/com.tencent.wechat/files/wechat"]
    assert stem == "com.tencent.wechat"


def test_resolve_am_app_prefers_visible_over_nodisplay(monkeypatch):
    monkeypatch.setattr(
        launcher,
        "_list_am_apps",
        lambda: [
            {
                "id": "com.tencent.wechat",
                "object_path": "/org/desktopspec/ApplicationManager1/com_2etencent_2ewechat",
                "names": ["微信", "WeChat"],
                "wm_class": "wechat",
                "no_display": True,
                "desktop_source_path": "/home/kylin/.local/share/applications/com.tencent.wechat.desktop",
            },
            {
                "id": "wechat",
                "object_path": "/org/desktopspec/ApplicationManager1/wechat",
                "names": ["微信", "WeChat"],
                "wm_class": "wechat",
                "no_display": False,
                "desktop_source_path": "/home/kylin/.local/share/applications/wechat.desktop",
            },
        ],
    )
    resolved = launcher._resolve_am_app("微信")
    assert resolved is not None
    assert resolved["id"] == "wechat"
    assert resolved["no_display"] is False


def test_open_app_launches_via_application_manager(monkeypatch):
    win = {"identifier": 500, "app_id": "wechat", "process_name": "wechat", "title": "微信"}
    state = {"launched": False}
    focused = []

    monkeypatch.setattr(launcher, "list_windows", lambda: [win] if state["launched"] else [])
    monkeypatch.setattr(launcher, "list_dock_apps", lambda: [])
    monkeypatch.setattr(
        launcher,
        "_resolve_am_app",
        lambda app: {
            "id": "wechat",
            "object_path": "/org/desktopspec/ApplicationManager1/wechat",
            "names": ["微信", "WeChat"],
            "wm_class": "wechat",
            "no_display": False,
        },
    )

    def fake_launch_am(app_info, args=None):
        state["launched"] = True
        return True

    monkeypatch.setattr(launcher, "_launch_via_am", fake_launch_am)
    monkeypatch.setattr(launcher, "focus_window", lambda t: focused.append(t) or True)

    res = launcher.open_app("微信", timeout_s=1.0)
    assert res["success"] is True
    assert res["action"] == "launched_am"
    assert res["app_id"] == "wechat"
    assert res["window"] == win
    assert focused == ["微信"]


def test_xdg_desktop_precedence_and_id_masking(tmp_path, monkeypatch):
    user_dir = tmp_path / "user_apps"
    sys_dir = tmp_path / "sys_apps"
    user_dir.mkdir()
    sys_dir.mkdir()

    # System has broken com.tencent.wechat.desktop
    (sys_dir / "com.tencent.wechat.desktop").write_text(
        "[Desktop Entry]\nName=微信\nExec=/nonexistent/wechat\nType=Application\n",
        encoding="utf-8",
    )
    # User masks com.tencent.wechat.desktop with NoDisplay=true and provides wechat.desktop
    (user_dir / "com.tencent.wechat.desktop").write_text(
        "[Desktop Entry]\nName=微信\nExec=/bin/true\nNoDisplay=true\nType=Application\n",
        encoding="utf-8",
    )
    (user_dir / "wechat.desktop").write_text(
        "[Desktop Entry]\nName=微信\nExec=/bin/echo %U\nType=Application\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(launcher, "_get_xdg_desktop_dirs", lambda: [user_dir, sys_dir])
    files = launcher._iter_desktop_files()
    assert [f.parent.name + "/" + f.name for f in files] == [
        "user_apps/com.tencent.wechat.desktop",
        "user_apps/wechat.desktop",
    ]
    cmd, stem = launcher._resolve_app_command("微信")
    assert cmd == ["/bin/echo"]
    assert stem == "wechat"


def test_parse_toplevel_events_outputs_and_parent():
    import struct
    from deepin_computer_use.wayland.client import pack_string

    mgr_id = 3
    events = [
        (mgr_id, 0, struct.pack("<I", 10)),
        (10, 2, pack_string("wechat")),
        (10, 3, struct.pack("<I", 101)),
        (10, 4, struct.pack("<I", 50)),  # output_enter eDP-1
        (10, 4, struct.pack("<I", 51)),  # output_enter HDMI-1
        (10, 5, struct.pack("<I", 50)),  # output_leave eDP-1
        (mgr_id, 0, struct.pack("<I", 11)),
        (11, 1, pack_string("Modal")),
        (11, 3, struct.pack("<I", 102)),
        (11, 9, struct.pack("<I", 10)),  # parent = handle 10
    ]
    parsed = toplevels.parse_toplevel_events(mgr_id, events, output_names={50: "eDP-1", 51: "HDMI-1"})
    assert parsed[10]["outputs"] == ["HDMI-1"]
    assert parsed[10]["parent_identifier"] is None
    assert parsed[11]["parent_identifier"] == 101


def test_get_desktop_geometry_prefers_primary_display():
    from deepin_computer_use.wayland.outputs import get_desktop_geometry

    displays = [
        {"name": "HDMI-1", "x": 0, "y": 0, "logical_width": 1920, "logical_height": 1080, "scale": 1.0, "is_primary": False},
        {"name": "eDP-1", "x": 1920, "y": 0, "logical_width": 1706, "logical_height": 1066, "scale": 1.5, "is_primary": True},
    ]
    geom = get_desktop_geometry(displays)
    assert geom["primary_output"] == "eDP-1"
    assert geom["primary_scale"] == 1.5


def test_doctor_report_dmabuf_warn_and_pass(monkeypatch):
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
        },
    )
    monkeypatch.setattr(capture, "is_window_copy_capture_safe", lambda: (True, "ok"))
    monkeypatch.setattr(outputs, "get_displays", lambda: [{"name": "eDP-1", "logical_width": 1706, "logical_height": 1066, "scale": 1.5, "is_primary": True}])

    monkeypatch.setattr(capture, "is_dmabuf_capture_available", lambda: (False, "no render node"))
    warn_rep = diagnostics.doctor_report()
    cap_chk = next(c for c in warn_rep["checks"] if "Background Window Capture" in c["component"])
    assert cap_chk["status"] == "WARN"
    assert "DMA-BUF" in cap_chk["detail"]

    monkeypatch.setattr(capture, "is_dmabuf_capture_available", lambda: (True, "/dev/dri/renderD128"))
    pass_rep = diagnostics.doctor_report()
    cap_chk2 = next(c for c in pass_rep["checks"] if "Background Window Capture" in c["component"])
    assert cap_chk2["status"] == "PASS"
    assert "/dev/dri/renderD128" in cap_chk2["detail"]


def test_poll_for_window_waits_for_metadata(monkeypatch):
    from deepin_computer_use.windowing import launcher

    snapshots = [
        [{"identifier": 1, "app_id": "org.deepin.dde.control-center", "title": "", "pid": None}],
        [{"identifier": 1, "app_id": "org.deepin.dde.control-center", "title": "控制中心", "pid": 1234}],
    ]
    calls = [0]
    focused = []

    def fake_list():
        idx = min(calls[0], len(snapshots) - 1)
        calls[0] += 1
        return snapshots[idx]

    monkeypatch.setattr(launcher, "list_windows", fake_list)
    monkeypatch.setattr(launcher, "_focus_matched_window", lambda w: focused.append(w))
    monkeypatch.setattr(launcher.time, "sleep", lambda _: None)

    win = launcher._poll_for_window(["org.deepin.dde.control-center"], timeout_s=3.0)
    assert win is not None
    assert win["title"] == "控制中心"
    assert win["pid"] == 1234
    assert calls[0] == 2
    assert len(focused) == 1
