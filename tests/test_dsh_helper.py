"""Unit tests for deepin_computer_use.dsh_helper and WaylandVirtualKeyboard.send_key_event."""

from __future__ import annotations

import io
import json
import re
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from deepin_computer_use.dsh_helper.accessibility import SnapshotStore
from deepin_computer_use.dsh_helper.apps import (
    AppRecord,
    DesktopCatalogEntry,
    find_apps,
    format_get_app_result,
    icon_file_to_data_uri,
    resolve_app,
)
from deepin_computer_use.dsh_helper.errors import HelperError
from deepin_computer_use.dsh_helper.input_ops import HeldInputTracker
from deepin_computer_use.dsh_helper.server import CuaHelperServer
from deepin_computer_use.wayland.virtual_keyboard import WaylandVirtualKeyboard


class TestVirtualKeyboardSendKeyEvent:
    def test_modifier_and_regular_key_events(self):
        vk = WaylandVirtualKeyboard()
        mock_conn = MagicMock()
        vk._conn = mock_conn
        vk._vk_id = 42

        assert vk.send_key_event("ctrl", True) is True
        assert vk._depressed_mods == 4
        assert vk.send_key_event("a", True) is True
        assert vk.send_key_event("a", False) is True
        assert vk.send_key_event("ctrl", False) is True
        assert vk._depressed_mods == 0
        assert mock_conn.roundtrip.call_count == 4


class TestAppsAndIcons:
    def test_icon_file_to_data_uri_png(self, tmp_path):
        icon_path = tmp_path / "test_app.png"
        Image.new("RGBA", (128, 128), (10, 120, 240, 255)).save(icon_path, format="PNG")
        uri = icon_file_to_data_uri(str(icon_path))
        assert uri is not None
        assert re.match(r"^data:image/png;base64,[A-Za-z0-9+/]+={0,2}$", uri)
        assert len(uri) <= 65_536

    def test_resolve_app_authorization_shape(self, tmp_path):
        exe = tmp_path / "my-tool"
        exe.write_text("#!/bin/sh\necho hi\n")
        exe.chmod(0o755)
        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.apps._running_apps", return_value=[]
        ):
            rec = resolve_app(str(exe), "app-abc123")
            payload = format_get_app_result(rec)
            assert payload["appHandle"] == "app-abc123"
            assert re.match(r"^[a-f0-9]{64}$", payload["authorization"]["id"])
            assert "cua.id" not in payload["authorization"].get("attributes", {})

    def test_find_apps_includes_display_name_for_running_and_installed(self):
        running = [
            {
                "id": "org.demo.running",
                "identity": "pid:123:org.demo.running",
                "name": "Demo Running",
                "bundleId": "org.demo.running",
                "isRunning": True,
                "pid": 123,
            }
        ]
        catalog = [
            DesktopCatalogEntry(desktop_id="org.demo.installed", name="Demo Installed"),
        ]
        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=catalog), patch(
            "deepin_computer_use.dsh_helper.apps._running_apps", return_value=running
        ):
            all_rows = find_apps(None)
            assert len(all_rows) == 2
            for row in all_rows:
                assert row["displayName"] == row["name"]
                assert row["id"]
                assert row["identity"]
                assert isinstance(row["isRunning"], bool)
            assert all_rows[0]["pid"] == 123
            assert "pid" not in all_rows[1]

            filtered = find_apps("demo")
            assert len(filtered) == 2
            assert all(r["displayName"] == r["name"] for r in filtered)


class TestAccessibilitySnapshots:
    def _make_fake_tree(self, text_value="hello world hello"):
        btn = MagicMock()
        btn.get_role_name.return_value = "push button"
        btn.get_name.return_value = "Submit"
        btn.get_child_count.return_value = 0
        btn.get_text_iface.return_value = None
        btn.get_value_iface.return_value = None
        btn.get_editable_text_iface.return_value = None
        btn.get_state_set.return_value = None
        act = MagicMock()
        act.get_n_actions.return_value = 1
        act.get_action_name.return_value = "click"
        act.do_action.return_value = True
        btn.get_action_iface.return_value = act

        txt_node = MagicMock()
        txt_node.get_role_name.return_value = "text"
        txt_node.get_name.return_value = "Editor"
        txt_node.get_child_count.return_value = 0
        txt_node.get_value_iface.return_value = None
        txt_node.get_action_iface.return_value = None
        txt_node.get_state_set.return_value = None
        txt_iface = MagicMock()
        txt_iface.get_character_count.return_value = len(text_value)
        txt_iface.get_text.return_value = text_value
        txt_iface.get_n_selections.return_value = 0
        txt_iface.add_selection.return_value = True
        txt_iface.set_caret_offset.return_value = True
        txt_node.get_text_iface.return_value = txt_iface

        root = MagicMock()
        root.get_role_name.return_value = "frame"
        root.get_name.return_value = "Main Window"
        root.get_child_count.return_value = 2
        root.get_child_at_index.side_effect = [btn, txt_node]
        root.get_text_iface.return_value = None
        root.get_value_iface.return_value = None
        root.get_editable_text_iface.return_value = None
        root.get_action_iface.return_value = None
        root.get_state_set.return_value = None
        return root, btn, txt_node, txt_iface

    def test_snapshot_diff_invoke_and_select_text(self):
        root, btn, txt_node, txt_iface = self._make_fake_tree("alpha beta alpha")
        store = SnapshotStore()

        with patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=root):
            s1 = store.read_state("h1", 123, "demo", "Demo", [])
            assert "[e2] push button" in s1["tree"]
            assert store.invoke("h1", s1["snapshotId"], "e2") == {"dispatched": True}

            # Ambiguous text fails without prefix/suffix
            with pytest.raises(HelperError) as exc_ambig:
                store.select_text("h1", s1["snapshotId"], "e3", "alpha")
            assert exc_ambig.value.code == "AMBIGUOUS_TEXT"

            # Disambiguated with prefix
            res = store.select_text("h1", s1["snapshotId"], "e3", "alpha", prefix="beta ", selection_type="cursor_before")
            assert res == {"dispatched": True}
            txt_iface.set_caret_offset.assert_called_with(11)

            # Second read invalidates first snapshot and supports show_diff
            root.get_child_at_index.side_effect = [btn, txt_node]
            s2 = store.read_state("h1", 123, "demo", "Demo", [], show_diff=True)
            with pytest.raises(HelperError) as exc_stale:
                store.invoke("h1", s1["snapshotId"], "e2")
            assert exc_stale.value.code == "STALE_SNAPSHOT"
            assert isinstance(s2["tree"], str)

    def test_read_state_rebases_frame_relative_extents(self):
        # Qt under Wayland reports the window root at frame-relative (0, 24);
        # tree bounds and element centers must rebase onto trusted window origin.
        root, btn, txt_node, _txt_iface = self._make_fake_tree()

        def _attach_extents(node, x, y, width, height):
            comp = MagicMock()
            comp.get_extents.return_value = SimpleNamespace(x=x, y=y, width=width, height=height)
            node.get_component_iface.return_value = comp

        _attach_extents(root, 0, 24, 900, 400)
        _attach_extents(btn, 50, 124, 100, 50)
        _attach_extents(txt_node, 60, 200, 80, 30)

        store = SnapshotStore()
        window_bounds = {"x": 403.0, "y": 335.0, "width": 900.0, "height": 400.0}
        fake_atspi = SimpleNamespace(CoordType=SimpleNamespace(SCREEN=0))
        with patch("deepin_computer_use.dsh_helper.accessibility.Atspi", fake_atspi), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=root
        ), patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_window", return_value=root):
            res = store.read_state(
                "h9",
                123,
                "demo",
                "Demo",
                [],
                window_id="w1",
                window_title="Main Window",
                window_bounds=window_bounds,
                details=True,
            )
            # rebase = (403 - 0, 335 - 24) = (403, 311)
            assert "bounds=(403,335,900x400)" in res["tree"]
            assert "bounds=(453,435,100x50)" in res["tree"]
            assert store.get_element_center("h9", res["snapshotId"], "e2", window_bounds=window_bounds) == (503.0, 460.0)

    def test_get_element_center_recomputes_rebase_on_coordinate_mode_flip(self):
        # Mode flip 1: global during getState -> frame-relative during click
        root, btn, _txt_node, _txt_iface = self._make_fake_tree()

        def _set_extents(node, x, y, width, height):
            comp = MagicMock()
            comp.get_extents.return_value = SimpleNamespace(x=x, y=y, width=width, height=height)
            node.get_component_iface.return_value = comp

        _set_extents(root, 403, 335, 900, 400)
        _set_extents(btn, 453, 435, 100, 50)
        window_bounds = {"x": 403.0, "y": 335.0, "width": 900.0, "height": 400.0}
        fake_atspi = SimpleNamespace(CoordType=SimpleNamespace(SCREEN=0))
        store = SnapshotStore()

        with patch("deepin_computer_use.dsh_helper.accessibility.Atspi", fake_atspi), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=root
        ), patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_window", return_value=root):
            res = store.read_state(
                "h10", 123, "demo", "Demo", [], window_id="w1", window_title="Main Window", window_bounds=window_bounds
            )
            _set_extents(root, 0, 24, 900, 400)
            _set_extents(btn, 50, 124, 100, 50)
            assert store.get_element_center("h10", res["snapshotId"], "e2", window_bounds=window_bounds) == (503.0, 460.0)

        # Mode flip 2: frame-relative during getState -> global during click (no double offset)
        root2, btn2, _txt2, _ti2 = self._make_fake_tree()
        _set_extents(root2, 0, 24, 900, 400)
        _set_extents(btn2, 50, 124, 100, 50)
        with patch("deepin_computer_use.dsh_helper.accessibility.Atspi", fake_atspi), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=root2
        ), patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_window", return_value=root2):
            res2 = store.read_state(
                "h11", 123, "demo", "Demo", [], window_id="w1", window_title="Main Window", window_bounds=window_bounds
            )
            _set_extents(root2, 403, 335, 900, 400)
            _set_extents(btn2, 453, 435, 100, 50)
            assert store.get_element_center("h11", res2["snapshotId"], "e2", window_bounds=window_bounds) == (503.0, 460.0)


class TestHeldInputTracker:
    def test_reverse_order_release(self):
        tracker = HeldInputTracker()
        tracker.record_key("h1", "shift", "system")
        tracker.record_mouse("h1", "w1", "left", "system")
        calls = []

        with patch("deepin_computer_use.dsh_helper.input_ops.send_key_event", side_effect=lambda k, d: calls.append(("key", k, d)) or True), patch(
            "deepin_computer_use.dsh_helper.input_ops.mouse_up", side_effect=lambda b: calls.append(("mouse", b)) or True
        ):
            released = tracker.release_all()
        assert calls == [("mouse", "left"), ("key", "shift", "up")]
        assert len(released) == 2
        assert tracker.list_held() == []


class TestServerProtocol:
    def test_capabilities_permission_status_and_prepare_dispatch(self):
        req1 = json.dumps({"id": "1", "method": "getCapabilities", "params": {}})
        req2 = json.dumps({"id": "2", "method": "permissionStatus", "params": {}})
        req3 = json.dumps({"id": "3", "method": "getActionSchema", "params": {"action": "SetValue"}})
        stdin = io.StringIO(f"{req1}\n{req2}\n{req3}\n")
        stdout = io.StringIO()

        srv = CuaHelperServer(stdin=stdin, stdout=stdout)
        assert srv.serve() == 0

        frames = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
        assert len(frames) == 3
        assert frames[0]["id"] == "1"
        assert frames[0]["result"]["platform"] == "linux"
        assert frames[1]["id"] == "2"
        assert frames[1]["result"]["platform"] == "windows"
        assert frames[2]["id"] == "3"
        assert frames[2]["result"]["type"] == "object"

    def test_screenshot_success_and_minimized_error(self, tmp_path):
        exe = tmp_path / "demo-app"
        exe.write_text("#!/bin/sh\necho hi\n")
        exe.chmod(0o755)
        fake_win = {
            "id": 1,
            "identifier": 999,
            "pid": 4321,
            "process_name": "demo-app",
            "app_id": "demo-app",
            "title": "Demo Window",
            "states": [],
            "minimized": False,
        }
        fake_img = Image.new("RGBA", (320, 240), (20, 40, 60, 255))

        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.apps._running_apps", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds",
            return_value={"x": 0.0, "y": 0.0, "width": 320.0, "height": 240.0},
        ), patch("deepin_computer_use.dsh_helper.server.capture_window_image", return_value=(fake_img, {})):
            req_app = json.dumps({"id": "a1", "method": "getApp", "params": {"selector": str(exe)}})
            srv = CuaHelperServer(stdin=io.StringIO(req_app + "\n"), stdout=io.StringIO())
            assert srv.serve() == 0
            app_handle = json.loads(srv._stdout.getvalue().splitlines()[0])["result"]["appHandle"]

            wins = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)
            wid = wins[0]["windowId"]
            shot = srv._handle_request("s1", "screenshot", {"appHandle": app_handle, "windowId": wid}, False)
            assert shot["mimeType"] == "image/png"
            assert shot["pixelWidth"] == 320
            assert shot["pixelHeight"] == 240
            assert shot["coordinateSpace"] == "window-pixels"
            assert "\n" not in shot["data"]

            fake_win["minimized"] = True
            fake_win["states"] = ["minimized"]
            # Simulate real Treeland behavior: ext-image-copy-capture-v1 still returns the
            # last cached frame for a minimized window. Guard must reject BEFORE capturing.
            with patch(
                "deepin_computer_use.dsh_helper.server.capture_window_image",
                return_value=(fake_img, {}),
            ) as mock_cap, pytest.raises(HelperError) as exc_min:
                srv._handle_request("s2", "screenshot", {"appHandle": app_handle, "windowId": wid}, False)
            assert exc_min.value.code == "WINDOW_MINIMIZED"
            mock_cap.assert_not_called()

    def test_stable_window_id_when_first_window_closes(self, tmp_path):
        exe = tmp_path / "multi-app"
        exe.write_text("#!/bin/sh\necho hi\n")
        exe.chmod(0o755)
        win1 = {"id": 1, "handle_id": 10, "identifier": 501, "pid": 4321, "app_id": "multi-app", "title": "Win 1", "states": []}
        win2 = {"id": 2, "handle_id": 11, "identifier": 502, "pid": 4321, "app_id": "multi-app", "title": "Win 2", "states": []}

        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.apps._running_apps", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value={"x": 0.0, "y": 0.0, "width": 300.0, "height": 200.0}):
            app_handle = srv._handle_request("a1", "getApp", {"selector": str(exe)}, False)["appHandle"]
            with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[win1, win2]):
                w_before = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)
                assert [w["windowId"] for w in w_before] == ["win-1", "win-2"]
            with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[win2]):
                w_after = srv._handle_request("w2", "listWindows", {"appHandle": app_handle}, False)
                assert [w["windowId"] for w in w_after] == ["win-2"]

    def test_window_changed_on_resize_and_prepare_local_pointer(self, tmp_path):
        exe = tmp_path / "calc-app"
        exe.write_text("#!/bin/sh\necho hi\n")
        exe.chmod(0o755)
        fake_win = {"id": 1, "handle_id": 20, "identifier": 777, "pid": 4321, "app_id": "calc-app", "title": "Calc", "states": []}
        bounds = {"x": 100.0, "y": 50.0, "width": 400.0, "height": 300.0}
        fake_img = Image.new("RGBA", (400, 300), (10, 20, 30, 255))

        stdout = io.StringIO()
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=stdout, enable_monitor=False)
        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.apps._running_apps", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", side_effect=lambda *a, **k: dict(bounds)
        ), patch("deepin_computer_use.dsh_helper.server.capture_window_image", return_value=(fake_img, {})), patch(
            "deepin_computer_use.dsh_helper.server.get_active_window", return_value=("calc-app", "Calc")
        ):
            app_handle = srv._handle_request("a1", "getApp", {"selector": str(exe)}, False)["appHandle"]
            wid = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)[0]["windowId"]
            srv._handle_request("s1", "screenshot", {"appHandle": app_handle, "windowId": wid}, False)

            # Translation only (moved window) does NOT trigger WINDOW_CHANGED and maps new global coords
            bounds["x"] = 200.0
            bounds["y"] = 80.0
            with patch("deepin_computer_use.dsh_helper.server.do_click", return_value={"dispatched": True}) as mock_click:
                srv._handle_request("c1", "click", {"appHandle": app_handle, "windowId": wid, "x": 10, "y": 20}, False)
                mock_click.assert_called_once()
                assert mock_click.call_args.args[:2] == (210, 100)

            # Resize triggers WINDOW_CHANGED
            bounds["width"] = 500.0
            with pytest.raises(HelperError) as exc_resize:
                srv._handle_request("c2", "click", {"appHandle": app_handle, "windowId": wid, "x": 10, "y": 20}, False)
            assert exc_resize.value.code == "WINDOW_CHANGED"

            # elementId click emits local pointer coordinates in prepare frame
            srv._dispatch_event.set()
            with patch.object(srv._snapshots, "get_element_center", return_value=(250.0, 130.0)), patch(
                "deepin_computer_use.dsh_helper.server.do_click", return_value={"dispatched": True}
            ), patch.object(srv._dispatch_event, "clear"):
                srv._dispatch_event.set()
                srv._handle_request(
                    "c3",
                    "click",
                    {"appHandle": app_handle, "windowId": wid, "snapshotId": "snap-1", "elementId": "e1"},
                    True,
                )
            frames = [json.loads(l) for l in stdout.getvalue().splitlines() if l.strip()]
            prep_frames = [f for f in frames if f.get("type") == "prepare"]
            assert len(prep_frames) == 1
            assert prep_frames[0]["pointer"]["x"] == 50.0
            assert prep_frames[0]["pointer"]["y"] == 50.0

    def test_window_changed_during_prepare_wait(self, tmp_path):
        exe = tmp_path / "wait-app"
        exe.write_text("#!/bin/sh\necho hi\n")
        exe.chmod(0o755)
        fake_win = {"id": 1, "handle_id": 30, "identifier": 888, "pid": 4321, "app_id": "wait-app", "title": "Wait", "states": []}
        bounds = {"x": 10.0, "y": 20.0, "width": 400.0, "height": 300.0}

        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.apps._running_apps", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", side_effect=lambda *a, **k: dict(bounds)
        ):
            app_handle = srv._handle_request("a1", "getApp", {"selector": str(exe)}, False)["appHandle"]
            wid = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)[0]["windowId"]

            def _move_window(*_args, **_kwargs):
                bounds["x"] = 99.0

            with patch.object(srv, "_wait_for_prepare_dispatch", side_effect=_move_window), pytest.raises(
                HelperError
            ) as exc_moved:
                srv._handle_request("c1", "click", {"appHandle": app_handle, "windowId": wid, "x": 10, "y": 20}, True)
            assert exc_moved.value.code == "WINDOW_CHANGED"


class TestInputGapAndOcrFallback:
    def _setup_app_and_window(self, tmp_path, srv, exe_name="gap-app"):
        exe = tmp_path / exe_name
        exe.write_text("#!/bin/sh\necho hi\n")
        exe.chmod(0o755)
        fake_win = {"id": 1, "handle_id": 40, "identifier": 901, "pid": 4321, "app_id": exe_name, "title": "Gap", "states": ["activated"]}
        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.apps._running_apps", return_value=[]
        ):
            app_handle = srv._handle_request("a1", "getApp", {"selector": str(exe)}, False)["appHandle"]
        return app_handle, fake_win

    def test_input_gap_reject_wait_timeout_and_cancel(self, tmp_path):
        mon = MagicMock()
        mon.is_connected = True
        mon.has_active_notify = True

        # 1. reject policy
        mon.get_activity_state.return_value = {"supported": True, "active": True, "dragging": False, "idle_ms": 0.0, "source": "mouse"}
        srv_rej = CuaHelperServer(
            stdin=io.StringIO(),
            stdout=io.StringIO(),
            session_monitor=mon,
            enable_monitor=False,
            input_gap_ms=500,
            user_active_policy="reject",
        )
        app_handle, fake_win = self._setup_app_and_window(tmp_path, srv_rej, "rej-app")
        mon.list_windows.return_value = [fake_win]
        with patch("deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value={"x": 0.0, "y": 0.0, "width": 400.0, "height": 300.0}):
            wid = srv_rej._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)[0]["windowId"]
            with pytest.raises(HelperError) as exc_act:
                srv_rej._handle_request("c1", "click", {"appHandle": app_handle, "windowId": wid, "x": 10, "y": 10}, False)
            assert exc_act.value.code == "USER_ACTIVE"

        # 2. wait policy -> transitions from active to idle, then succeeds and marks agent input
        states = iter([
            {"supported": True, "active": True, "dragging": False, "idle_ms": 0.0, "source": "mouse"},
            {"supported": True, "active": False, "dragging": False, "idle_ms": 600.0, "source": "mouse"},
        ])
        mon.get_activity_state.side_effect = lambda: next(states)
        srv_wait = CuaHelperServer(
            stdin=io.StringIO(),
            stdout=io.StringIO(),
            session_monitor=mon,
            enable_monitor=False,
            input_gap_ms=500,
            user_active_policy="wait",
            input_gap_wait_timeout_ms=1000,
        )
        app_h2, fake_win2 = self._setup_app_and_window(tmp_path, srv_wait, "wait-gap-app")
        mon.list_windows.return_value = [fake_win2]
        with patch("deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value={"x": 0.0, "y": 0.0, "width": 400.0, "height": 300.0}), patch(
            "deepin_computer_use.dsh_helper.server.do_click", return_value={"dispatched": True}
        ):
            wid2 = srv_wait._handle_request("w2", "listWindows", {"appHandle": app_h2}, False)[0]["windowId"]
            res = srv_wait._handle_request("c2", "click", {"appHandle": app_h2, "windowId": wid2, "x": 10, "y": 10}, False)
            assert res == {"dispatched": True, "foregroundChanged": False}
            assert mon.mark_agent_input.call_count >= 2

        # 3. wait timeout -> USER_ACTIVE
        mon.get_activity_state.side_effect = None
        mon.get_activity_state.return_value = {"supported": True, "active": True, "dragging": False, "idle_ms": 0.0, "source": "mouse"}
        srv_to = CuaHelperServer(
            stdin=io.StringIO(),
            stdout=io.StringIO(),
            session_monitor=mon,
            enable_monitor=False,
            input_gap_ms=500,
            user_active_policy="wait",
            input_gap_wait_timeout_ms=120,
        )
        app_h3, fake_win3 = self._setup_app_and_window(tmp_path, srv_to, "to-app")
        mon.list_windows.return_value = [fake_win3]
        with patch("deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value={"x": 0.0, "y": 0.0, "width": 400.0, "height": 300.0}):
            wid3 = srv_to._handle_request("w3", "listWindows", {"appHandle": app_h3}, False)[0]["windowId"]
            with pytest.raises(HelperError) as exc_to:
                srv_to._handle_request("c3", "click", {"appHandle": app_h3, "windowId": wid3, "x": 10, "y": 10}, False)
            assert exc_to.value.code == "USER_ACTIVE"

        # 4. cancel during wait -> NATIVE_CANCELLED
        srv_to._cancel_event.set()
        with pytest.raises(HelperError) as exc_can:
            srv_to._wait_for_input_gap()
        assert exc_can.value.code == "NATIVE_CANCELLED"

    def test_ocr_virtual_tree_hidpi_and_actions(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app_and_window(tmp_path, srv, "electron-app")
        # 2x HiDPI: logical 400x300 at (100, 50), screenshot 800x600
        bounds = {"x": 100.0, "y": 50.0, "width": 400.0, "height": 300.0}
        hidpi_img = Image.new("RGBA", (800, 600), (255, 255, 255, 255))
        ocr_boxes = [
            {"text": "Sign In", "confidence": 0.96, "x": 200, "y": 100, "width": 120, "height": 40},
        ]

        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value=bounds
        ), patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None), patch(
            "deepin_computer_use.dsh_helper.server.capture_window_image", return_value=(hidpi_img, {})
        ), patch("deepin_computer_use.vision.ocr.is_ocr_available", return_value=(True, "ok")), patch(
            "deepin_computer_use.vision.ocr.extract_text_boxes", return_value=ocr_boxes
        ), patch("deepin_computer_use.dsh_helper.server.get_active_window", return_value=("electron-app", "Gap")):
            wid = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)[0]["windowId"]
            st = srv._handle_request("g1", "getState", {"appHandle": app_handle, "windowId": wid, "details": True}, False)
            assert 'ocr text "Sign In"' in st["tree"]
            assert st.get("hasUnreadableElements") is None

            # Logical x = 100 + (200 + 60) * 0.5 = 230, y = 50 + (100 + 20) * 0.5 = 110
            with patch("deepin_computer_use.dsh_helper.server.do_click", return_value={"dispatched": True}) as mock_click:
                srv._handle_request(
                    "c1",
                    "click",
                    {"appHandle": app_handle, "windowId": wid, "snapshotId": st["snapshotId"], "elementId": "e1"},
                    False,
                )
                assert mock_click.call_args.args[:2] == (230, 110)

            assert srv._handle_request("la1", "listActions", {"appHandle": app_handle, "snapshotId": st["snapshotId"], "elementId": "e1"}, False) == []
            assert srv._handle_request("inv1", "invoke", {"appHandle": app_handle, "snapshotId": st["snapshotId"], "elementId": "e1"}, False) == {"dispatched": False, "foregroundChanged": False}
            assert srv._handle_request("sv1", "setValue", {"appHandle": app_handle, "snapshotId": st["snapshotId"], "elementId": "e1", "value": "x"}, False) == {"dispatched": False, "foregroundChanged": False}
            with pytest.raises(HelperError) as exc_sel:
                srv._handle_request("sel1", "selectText", {"appHandle": app_handle, "snapshotId": st["snapshotId"], "elementId": "e1", "text": "Sign"}, False)
            assert exc_sel.value.code == "UNSUPPORTED_ACTION"

            # Second read with showDiff=True works cleanly
            st2 = srv._handle_request("g2", "getState", {"appHandle": app_handle, "windowId": wid, "showDiff": True, "details": True}, False)
            assert "No accessibility tree changes" in st2["tree"]

            # Minimized window skips OCR
            fake_win["minimized"] = True
            fake_win["states"] = ["minimized"]
            with patch("deepin_computer_use.dsh_helper.server.capture_window_image") as mock_cap:
                st_min = srv._handle_request("g3", "getState", {"appHandle": app_handle, "windowId": wid}, False)
                mock_cap.assert_not_called()
                assert "ocr text" not in st_min["tree"]

        # Missing RapidOCR degrades silently
        fake_win["minimized"] = False
        fake_win["states"] = ["activated"]
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value=bounds
        ), patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None), patch(
            "deepin_computer_use.vision.ocr.is_ocr_available", return_value=(False, "missing")
        ):
            st_no_ocr = srv._handle_request("g4", "getState", {"appHandle": app_handle, "windowId": wid}, False)
            assert st_no_ocr.get("hasUnreadableElements") is True

        # OCR elements exceeding maxElements sets truncated=True
        many_boxes = [
            {"text": f"Btn{i}", "confidence": 0.95, "x": 10 * i, "y": 10, "width": 20, "height": 10}
            for i in range(4)
        ]
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value=bounds
        ), patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None), patch(
            "deepin_computer_use.dsh_helper.server.capture_window_image", return_value=(hidpi_img, {})
        ), patch("deepin_computer_use.vision.ocr.is_ocr_available", return_value=(True, "ok")), patch(
            "deepin_computer_use.vision.ocr.extract_text_boxes", return_value=many_boxes
        ):
            st_trunc = srv._handle_request("g5", "getState", {"appHandle": app_handle, "windowId": wid, "maxElements": 2}, False)
            assert st_trunc["truncated"] is True


class TestWindowBoundsTrustCache:
    """Frame-relative AT-SPI bounds fall back to trusted cached bounds (v1.8.2)."""

    GOOD = {"x": 403.0, "y": 335.0, "width": 900.0, "height": 400.0}
    SUSPECT = {"x": 0.0, "y": 24.0, "width": 900.0, "height": 400.0}
    SUSPECT_RESIZED = {"x": 0.0, "y": 24.0, "width": 1000.0, "height": 500.0}

    def _setup_app(self, tmp_path, srv, exe_name):
        exe = tmp_path / exe_name
        exe.write_text("#!/bin/sh\necho hi\n")
        exe.chmod(0o755)
        fake_win = {"id": 1, "handle_id": 70, "identifier": 912, "pid": 4321, "app_id": exe_name, "title": "Trust", "states": []}
        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.apps._running_apps", return_value=[]
        ):
            app_handle = srv._handle_request("a1", "getApp", {"selector": str(exe)}, False)["appHandle"]
        return app_handle, fake_win

    def _list_windows(self, srv, app_handle, fake_win, bounds):
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", side_effect=lambda *a, **k: dict(bounds)
        ):
            return srv._handle_request("w", "listWindows", {"appHandle": app_handle}, False)

    def test_suspect_bounds_fall_back_to_cached(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "cache-app")
        wins = self._list_windows(srv, app_handle, fake_win, self.GOOD)
        assert wins[0]["bounds"] == self.GOOD
        assert wins[0]["boundsSource"] == "atspi"
        wins2 = self._list_windows(srv, app_handle, fake_win, self.SUSPECT)
        assert wins2[0]["bounds"] == self.GOOD
        assert wins2[0]["boundsSource"] == "cached"

    def test_suspect_bounds_with_size_change_are_reported(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "resize-app")
        wins = self._list_windows(srv, app_handle, fake_win, self.GOOD)
        assert wins[0]["boundsSource"] == "atspi"
        wins2 = self._list_windows(srv, app_handle, fake_win, self.SUSPECT_RESIZED)
        assert wins2[0]["bounds"] == self.SUSPECT_RESIZED
        assert wins2[0]["boundsSource"] == "atspi-suspect"

    def test_origin_bounds_are_not_suspect(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "origin-app")
        origin = {"x": 0.0, "y": 0.0, "width": 300.0, "height": 200.0}
        wins = self._list_windows(srv, app_handle, fake_win, origin)
        assert wins[0]["bounds"] == origin
        assert wins[0]["boundsSource"] == "atspi"

    def test_suspect_bounds_block_click_without_cache(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "nocache-app")
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", side_effect=lambda *a, **k: dict(self.SUSPECT)
        ), patch("deepin_computer_use.dsh_helper.server.get_displays", return_value=[]):
            wins = srv._handle_request("w", "listWindows", {"appHandle": app_handle}, False)
            assert wins[0]["boundsSource"] == "atspi-suspect"
            wid = wins[0]["windowId"]
            with patch("deepin_computer_use.dsh_helper.server.do_click", return_value={"dispatched": True}) as mock_click, pytest.raises(
                HelperError
            ) as exc:
                srv._handle_request("c1", "click", {"appHandle": app_handle, "windowId": wid, "x": 10, "y": 20}, False)
        assert exc.value.code == "WINDOW_CHANGED"
        mock_click.assert_not_called()

    def test_maximized_top_dock_bounds_are_trusted(self, tmp_path):
        # A maximized window under a top dock legitimately sits at (0, ~48), inside the
        # frame-relative y range; it must stay trusted instead of blocking all clicks.
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "max-app")
        fake_win["states"] = ["maximized"]
        maximized_bounds = {"x": 0.0, "y": 48.0, "width": 1707.0, "height": 1022.0}
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", side_effect=lambda *a, **k: dict(maximized_bounds)
        ), patch("deepin_computer_use.dsh_helper.server.get_active_window", return_value=("max-app", "Max")):
            wins = srv._handle_request("w", "listWindows", {"appHandle": app_handle}, False)
            assert wins[0]["bounds"] == maximized_bounds
            assert wins[0]["boundsSource"] == "atspi"
            wid = wins[0]["windowId"]
            with patch("deepin_computer_use.dsh_helper.server.do_click", return_value={"dispatched": True}) as mock_click:
                res = srv._handle_request("c1", "click", {"appHandle": app_handle, "windowId": wid, "x": 10, "y": 20}, False)
        assert res["foregroundChanged"] is False
        mock_click.assert_called_once()
        assert mock_click.call_args.args[:2] == (10, 68)

    def test_fallback_bounds_source_not_atspi_and_does_not_poison_cache(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "fallback-app")
        geom = {"origin_x": 0, "origin_y": 0, "logical_width": 1920, "logical_height": 1080}

        # 1. No AT-SPI -> desktop fallback is not labeled "atspi" and does not poison cache
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.accessibility._safe_desktop_geometry", return_value=geom
        ), patch("deepin_computer_use.dsh_helper.accessibility.get_displays", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None
        ):
            wins = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)
            assert wins[0]["boundsSource"] == "desktop"
            wid = wins[0]["windowId"]
            assert srv._window_good_bounds == {}

        # 2. Good AT-SPI bounds are cached; later transient AT-SPI loss keeps cached bounds
        fake_atspi = SimpleNamespace(CoordType=SimpleNamespace(SCREEN=0))
        comp = MagicMock()
        comp.get_extents.return_value = SimpleNamespace(x=403, y=335, width=900, height=400)
        atspi_win = MagicMock()
        atspi_win.get_component_iface.return_value = comp
        with patch("deepin_computer_use.dsh_helper.accessibility.Atspi", fake_atspi), patch(
            "deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]
        ), patch("deepin_computer_use.dsh_helper.accessibility._safe_desktop_geometry", return_value=geom), patch(
            "deepin_computer_use.dsh_helper.accessibility.get_displays", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=atspi_win), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_window", return_value=atspi_win
        ):
            wins_good = srv._handle_request("w2", "listWindows", {"appHandle": app_handle}, False)
            assert wins_good[0]["bounds"] == self.GOOD
            assert wins_good[0]["boundsSource"] == "atspi"

        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.accessibility._safe_desktop_geometry", return_value=geom
        ), patch("deepin_computer_use.dsh_helper.accessibility.get_displays", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None
        ):
            wins_cached = srv._handle_request("w3", "listWindows", {"appHandle": app_handle}, False)
            assert wins_cached[0]["bounds"] == self.GOOD
            assert wins_cached[0]["boundsSource"] == "cached"

            # 3. With pixel-size changed and no AT-SPI, stale cache is evicted -> "pixel-size"
            srv._window_pixel_sizes[wid] = (1000, 500)
            wins_px = srv._handle_request("w4", "listWindows", {"appHandle": app_handle}, False)
            assert wins_px[0]["boundsSource"] == "pixel-size"
            assert wins_px[0]["bounds"]["width"] == 1000.0

    def test_suspect_resize_evicts_stale_good_bounds(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "evict-app")
        self._list_windows(srv, app_handle, fake_win, self.GOOD)
        wins_resized = self._list_windows(srv, app_handle, fake_win, self.SUSPECT_RESIZED)
        assert wins_resized[0]["boundsSource"] == "atspi-suspect"
        # Returning to original size while still suspect must NOT resurrect stale pre-resize cache
        wins_back = self._list_windows(srv, app_handle, fake_win, self.SUSPECT)
        assert wins_back[0]["boundsSource"] == "atspi-suspect"

    def test_left_half_tiled_and_fullscreen_bounds_are_trusted(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "tile-app")
        displays = [{"x": 0, "y": 0, "logical_width": 1920, "logical_height": 1080}]
        tiled = {"x": 0.0, "y": 40.0, "width": 960.0, "height": 1040.0}
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value=tiled
        ), patch("deepin_computer_use.dsh_helper.server.get_displays", return_value=displays):
            wins_tiled = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)
            assert wins_tiled[0]["boundsSource"] == "atspi"

        fake_win_fs = {**fake_win, "identifier": 999, "states": ["fullscreen"]}
        fs_bounds = {"x": 0.0, "y": 24.0, "width": 1920.0, "height": 1080.0}
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win_fs]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value=fs_bounds
        ), patch("deepin_computer_use.dsh_helper.server.get_displays", return_value=[]):
            wins_fs = srv._handle_request("w2", "listWindows", {"appHandle": app_handle}, False)
            assert wins_fs[0]["boundsSource"] == "atspi"

    def test_screenshot_fallback_rejects_suspect_bounds_but_direct_capture_succeeds(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "shot-suspect")
        fake_img = Image.new("RGBA", (900, 400), (1, 2, 3, 255))
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", side_effect=lambda *a, **k: dict(self.SUSPECT)
        ), patch("deepin_computer_use.dsh_helper.server.get_displays", return_value=[]):
            wid = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)[0]["windowId"]
            with patch("deepin_computer_use.dsh_helper.server.capture_window_image", return_value=(fake_img, {})):
                ok = srv._handle_request("s1", "screenshot", {"appHandle": app_handle, "windowId": wid}, False)
                assert ok["pixelWidth"] == 900
            with patch(
                "deepin_computer_use.dsh_helper.server.capture_window_image", side_effect=RuntimeError("no window capture")
            ), patch("deepin_computer_use.dsh_helper.server.capture_output_image") as mock_out, pytest.raises(HelperError) as exc:
                srv._handle_request("s2", "screenshot", {"appHandle": app_handle, "windowId": wid}, False)
            assert exc.value.code == "WINDOW_CHANGED"
            mock_out.assert_not_called()

    def test_element_id_click_without_window_id_validates_snapshot_window(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "elem-app")
        fake_atspi = SimpleNamespace(CoordType=SimpleNamespace(SCREEN=0))

        def _make_atspi_pair(rx, ry, bx, by):
            root = MagicMock()
            root.get_role_name.return_value = "frame"
            root.get_name.return_value = "Trust"
            root.get_text_iface.return_value = None
            root.get_value_iface.return_value = None
            root.get_editable_text_iface.return_value = None
            root.get_action_iface.return_value = None
            root.get_state_set.return_value = None
            rcomp = MagicMock()
            rcomp.get_extents.return_value = SimpleNamespace(x=rx, y=ry, width=900, height=400)
            root.get_component_iface.return_value = rcomp

            btn = MagicMock()
            btn.get_role_name.return_value = "push button"
            btn.get_name.return_value = "OK"
            btn.get_child_count.return_value = 0
            btn.get_text_iface.return_value = None
            btn.get_value_iface.return_value = None
            btn.get_editable_text_iface.return_value = None
            btn.get_action_iface.return_value = None
            btn.get_state_set.return_value = None
            bcomp = MagicMock()
            bcomp.get_extents.return_value = SimpleNamespace(x=bx, y=by, width=100, height=50)
            btn.get_component_iface.return_value = bcomp

            root.get_child_count.return_value = 1
            root.get_child_at_index.side_effect = lambda idx: btn if idx == 0 else None
            return root

        # 1. Suspect bounds block elementId click even when windowId is omitted
        root_sus = _make_atspi_pair(0, 24, 50, 124)
        with patch("deepin_computer_use.dsh_helper.accessibility.Atspi", fake_atspi), patch(
            "deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]
        ), patch("deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value=dict(self.SUSPECT)), patch(
            "deepin_computer_use.dsh_helper.server.get_displays", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=root_sus), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_window", return_value=root_sus
        ):
            wid = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)[0]["windowId"]
            st = srv._handle_request("g1", "getState", {"appHandle": app_handle, "windowId": wid}, False)
            with patch("deepin_computer_use.dsh_helper.server.do_click") as mock_click, pytest.raises(HelperError) as exc:
                srv._handle_request(
                    "c1", "click", {"appHandle": app_handle, "snapshotId": st["snapshotId"], "elementId": "e2"}, False
                )
            assert exc.value.code == "WINDOW_CHANGED"
            mock_click.assert_not_called()

        # 2. When window moves from (403,335) to (503,435), elementId click without windowId uses live win_bounds
        root_mv = _make_atspi_pair(0, 24, 50, 124)
        moved_bounds = {"x": 503.0, "y": 435.0, "width": 900.0, "height": 400.0}
        with patch("deepin_computer_use.dsh_helper.accessibility.Atspi", fake_atspi), patch(
            "deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]
        ), patch("deepin_computer_use.dsh_helper.server.resolve_window_bounds", side_effect=[dict(self.GOOD), moved_bounds]), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=root_mv
        ), patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_window", return_value=root_mv), patch(
            "deepin_computer_use.dsh_helper.server.get_active_window", return_value=("elem-app", "Trust")
        ), patch("deepin_computer_use.dsh_helper.server.do_click", return_value={"dispatched": True}) as mock_click:
            st2 = srv._handle_request("g2", "getState", {"appHandle": app_handle, "windowId": wid}, False)
            srv._handle_request(
                "c2", "click", {"appHandle": app_handle, "snapshotId": st2["snapshotId"], "elementId": "e2"}, False
            )
            assert mock_click.call_args.args[:2] == (603, 560)


class TestOcrVirtualNodes:
    def test_title_bar_boxes_skipped_and_y_mapping_fixed(self):
        store = SnapshotStore()
        elements: dict = {}
        lines: list = []
        counter = [0]
        bounds = {"x": 100.0, "y": 50.0, "width": 400.0, "height": 300.0}
        # 800x672 physical -> logical 400x336: 36 logical px of SSD title bar on top
        img = Image.new("RGBA", (800, 672), (255, 255, 255, 255))
        boxes = [
            {"text": "Close", "confidence": 0.9, "x": 700, "y": 10, "width": 60, "height": 28},
            {"text": "Hello", "confidence": 0.9, "x": 100, "y": 200, "width": 120, "height": 40},
        ]

        with patch("deepin_computer_use.vision.ocr.is_ocr_available", return_value=(True, "ok")), patch(
            "deepin_computer_use.vision.ocr.extract_text_boxes", return_value=boxes
        ):
            truncated = store._append_ocr_virtual_nodes(
                elements=elements,
                lines=lines,
                counter=counter,
                window_bounds=bounds,
                capture_window_fn=lambda: img,
                details=True,
                max_elements=10,
            )

        assert truncated is False
        # scale_x = 0.5, title_bar_h = 336 - 300 = 36; "Close" (ly=-31) is skipped,
        # "Hello" keeps local_y = 200*0.5 - 36 = 64 instead of the old scale_y squash.
        assert len(elements) == 1
        node = elements["e1"]
        assert node.local_x == pytest.approx(50.0)
        assert node.local_y == pytest.approx(64.0)
        assert any("skipped 1 title-bar (decoration) boxes" in ln for ln in lines)
        assert counter[0] == 1

    def test_portrait_window_with_desktop_fallback_retains_upper_half_boxes(self):
        store = SnapshotStore()
        elements: dict = {}
        lines: list = []
        counter = [0]
        bounds = {"x": 0.0, "y": 0.0, "width": 1920.0, "height": 1080.0}
        img = Image.new("RGBA", (800, 1000), (255, 255, 255, 255))
        boxes = [
            {"text": "TopMenu", "confidence": 0.95, "x": 40, "y": 50, "width": 100, "height": 40},
        ]

        with patch("deepin_computer_use.vision.ocr.is_ocr_available", return_value=(True, "ok")), patch(
            "deepin_computer_use.vision.ocr.extract_text_boxes", return_value=boxes
        ):
            store._append_ocr_virtual_nodes(
                elements=elements,
                lines=lines,
                counter=counter,
                window_bounds=bounds,
                capture_window_fn=lambda: img,
                details=False,
                max_elements=10,
                window_bounds_source="desktop",
            )

        assert len(elements) == 1
        assert elements["e1"].text == "TopMenu"
        assert elements["e1"].local_y == pytest.approx(50.0 * (1080.0 / 1000.0))

    def test_straddling_box_center_filter_and_clamp(self):
        store = SnapshotStore()
        elements: dict = {}
        lines: list = []
        counter = [0]
        bounds = {"x": 100.0, "y": 50.0, "width": 400.0, "height": 300.0}
        # scale_x = 0.5, title_bar_h = 36
        img = Image.new("RGBA", (800, 672), (255, 255, 255, 255))
        boxes = [
            {"text": "MostlyTitle", "confidence": 0.9, "x": 10, "y": 30, "width": 60, "height": 40},  # ly=-21, lh=20 -> center -11 (skip)
            {"text": "MostlyClient", "confidence": 0.9, "x": 10, "y": 60, "width": 60, "height": 40},  # ly=-6, lh=20 -> center +4 (clamp)
        ]

        with patch("deepin_computer_use.vision.ocr.is_ocr_available", return_value=(True, "ok")), patch(
            "deepin_computer_use.vision.ocr.extract_text_boxes", return_value=boxes
        ):
            store._append_ocr_virtual_nodes(
                elements=elements,
                lines=lines,
                counter=counter,
                window_bounds=bounds,
                capture_window_fn=lambda: img,
                details=False,
                max_elements=10,
                window_bounds_source="atspi",
            )

        assert len(elements) == 1
        assert elements["e1"].text == "MostlyClient"
        assert elements["e1"].local_y == pytest.approx(0.0)
        assert elements["e1"].height == pytest.approx(14.0)


class TestForegroundChangedReporting:
    def _setup_app(self, tmp_path, srv, exe_name):
        exe = tmp_path / exe_name
        exe.write_text("#!/bin/sh\necho hi\n")
        exe.chmod(0o755)
        fake_win = {"id": 1, "handle_id": 80, "identifier": 913, "pid": 4321, "app_id": exe_name, "title": "Kbd", "states": ["activated"]}
        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.apps._running_apps", return_value=[]
        ):
            app_handle = srv._handle_request("a1", "getApp", {"selector": str(exe)}, False)["appHandle"]
        return app_handle, fake_win

    def test_press_key_reports_foreground_changed(self, tmp_path):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        app_handle, _fake_win = self._setup_app(tmp_path, srv, "kbd-app")
        with patch("deepin_computer_use.dsh_helper.server.do_press_key", return_value={"dispatched": True}), patch(
            "deepin_computer_use.dsh_helper.server.get_active_window", return_value=("kbd-app", "Kbd")
        ):
            with patch.object(srv, "_ensure_window_focus_for_keyboard", return_value=True):
                res = srv._handle_request("k1", "pressKey", {"appHandle": app_handle, "key": "Return"}, False)
            assert res == {"dispatched": True, "foregroundChanged": True}
            with patch.object(srv, "_ensure_window_focus_for_keyboard", return_value=False):
                res2 = srv._handle_request("k2", "pressKey", {"appHandle": app_handle, "key": "Return"}, False)
            assert res2 == {"dispatched": True, "foregroundChanged": False}

    def test_foreground_changed_ignores_title_change_and_detects_same_title_switch(self, tmp_path):
        mon = MagicMock()
        mon.is_connected = True
        mon.has_active_notify = False
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), session_monitor=mon, enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "tok-app")

        # 1. Title mutation on the same identifier must NOT report foregroundChanged=True
        win_initial = {**fake_win, "title": "Doc 1", "activated": True}
        win_renamed = {**fake_win, "title": "Doc 1 *", "activated": True}
        current_wins = [win_initial]
        mon.list_windows.side_effect = lambda: list(current_wins)

        def _click_renames(*_a, **_k):
            current_wins[:] = [win_renamed]
            return {"dispatched": True}

        with patch("deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value={"x": 0.0, "y": 0.0, "width": 400.0, "height": 300.0}), patch(
            "deepin_computer_use.dsh_helper.server.do_click", side_effect=_click_renames
        ):
            wid = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)[0]["windowId"]
            res = srv._handle_request("c1", "click", {"appHandle": app_handle, "windowId": wid, "x": 10, "y": 10}, False)
        assert res["foregroundChanged"] is False

        # 2. Same app_id + title across two distinct identifiers MUST report foregroundChanged=True
        win_a = {**fake_win, "identifier": 913, "title": "Untitled", "activated": True}
        win_b = {**fake_win, "identifier": 914, "handle_id": 81, "title": "Untitled", "activated": True}
        current_wins[:] = [win_a]

        def _click_switches(*_a, **_k):
            current_wins[:] = [win_b]
            return {"dispatched": True}

        with patch("deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value={"x": 0.0, "y": 0.0, "width": 400.0, "height": 300.0}), patch(
            "deepin_computer_use.dsh_helper.server.do_click", side_effect=_click_switches
        ):
            res2 = srv._handle_request("c2", "click", {"appHandle": app_handle, "windowId": wid, "x": 10, "y": 10}, False)
        assert res2["foregroundChanged"] is True

    def test_press_key_detects_action_caused_foreground_change_and_toggle_mouse(self, tmp_path):
        mon = MagicMock()
        mon.is_connected = True
        mon.has_active_notify = False
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), session_monitor=mon, enable_monitor=False)
        app_handle, fake_win = self._setup_app(tmp_path, srv, "key-fg-app")
        win_other = {**fake_win, "identifier": 999, "handle_id": 99, "app_id": "other", "title": "Other", "activated": True}

        current_wins = [fake_win]
        mon.list_windows.side_effect = lambda: list(current_wins)

        def _press_switches(*_a, **_k):
            current_wins[:] = [win_other]
            return {"dispatched": True}

        with patch("deepin_computer_use.dsh_helper.server.do_press_key", side_effect=_press_switches):
            res = srv._handle_request("k1", "pressKey", {"appHandle": app_handle, "key": "Tab", "modifiers": ["alt"]}, False)
        assert res == {"dispatched": True, "foregroundChanged": True}

        current_wins[:] = [fake_win]
        with patch("deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value={"x": 0.0, "y": 0.0, "width": 400.0, "height": 300.0}), patch(
            "deepin_computer_use.dsh_helper.server.mouse_down"
        ), patch("deepin_computer_use.dsh_helper.server.mouse_up"):
            wid = srv._handle_request("w1", "listWindows", {"appHandle": app_handle}, False)[0]["windowId"]
            tm = srv._handle_request(
                "tm1",
                "toggleMouse",
                {"appHandle": app_handle, "windowId": wid, "mouseButton": "left", "direction": "down"},
                False,
            )
            assert tm == {"dispatched": True, "foregroundChanged": False}

    def test_app_level_keyboard_keeps_second_active_window(self):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        rec = AppRecord(
            app_handle="app-dual-2",
            id="id-dual-2",
            identity="dual2",
            name="Dual2",
            bundle_id="org.dual2",
            running=True,
            pid=4321,
            app_id="org.dual2",
            executable_path="/usr/bin/dual2",
            icon_path=None,
        )
        srv._apps[rec.app_handle] = rec
        win1 = {"id": 1, "handle_id": 90, "identifier": 921, "pid": 4321, "app_id": "org.dual2", "title": "One", "states": []}
        win2 = {"id": 2, "handle_id": 91, "identifier": 922, "pid": 4321, "app_id": "org.dual2", "title": "Two", "states": ["activated"]}
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[win1, win2]), patch(
            "deepin_computer_use.dsh_helper.server.focus_window", return_value=True
        ) as mock_focus:
            focused = srv._ensure_window_focus_for_keyboard(rec, None)
        assert focused is False
        mock_focus.assert_not_called()


def test_resolve_window_bounds_uses_matching_display_scale_for_multi_monitor():
    from deepin_computer_use.dsh_helper.accessibility import resolve_window_bounds_with_source

    displays = [
        {"name": "eDP-1", "x": 0, "y": 0, "logical_width": 1920, "logical_height": 1080, "scale": 2.0, "primary": True},
        {"name": "HDMI-A-1", "x": 1920, "y": 0, "logical_width": 2560, "logical_height": 1440, "scale": 1.0, "primary": False},
    ]
    with patch("deepin_computer_use.dsh_helper.accessibility.get_displays", return_value=displays), patch(
        "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None
    ):
        bounds_hdmi, src_hdmi = resolve_window_bounds_with_source(
            {"pid": 1, "app_id": "demo", "title": "Win", "outputs": ["HDMI-A-1"]},
            cached_pixel_size=(800, 600),
        )
        bounds_edp, src_edp = resolve_window_bounds_with_source(
            {"pid": 1, "app_id": "demo", "title": "Win", "outputs": ["eDP-1"]},
            cached_pixel_size=(800, 600),
        )

    assert src_hdmi == "pixel-size"
    assert bounds_hdmi["width"] == 800.0 and bounds_hdmi["height"] == 600.0
    assert src_edp == "pixel-size"
    assert bounds_edp["width"] == 400.0 and bounds_edp["height"] == 300.0

    def test_focus_check_matches_requested_window_not_first(self):
        # Regression: `break` must stay inside the window_id loop, otherwise only the
        # first window is inspected and the helper may focus the wrong window.
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        rec = AppRecord(
            app_handle="app-dual",
            id="id-dual",
            identity="dual",
            name="Dual",
            bundle_id="org.dual",
            running=True,
            pid=4321,
            app_id="org.dual",
            executable_path="/usr/bin/dual",
            icon_path=None,
        )
        srv._apps[rec.app_handle] = rec
        win1 = {"id": 1, "handle_id": 90, "identifier": 921, "pid": 4321, "app_id": "org.dual", "title": "Dual One", "states": []}
        win2 = {"id": 2, "handle_id": 91, "identifier": 922, "pid": 4321, "app_id": "org.dual", "title": "Dual Two", "states": ["activated"], "activated": True}
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[win1, win2]), patch(
            "deepin_computer_use.dsh_helper.server.focus_window", return_value=True
        ) as mock_focus:
            wins = srv._handle_request("w1", "listWindows", {"appHandle": "app-dual"}, False)
            wid2 = wins[1]["windowId"]
            focused = srv._ensure_window_focus_for_keyboard(rec, wid2)
        assert focused is False
        mock_focus.assert_not_called()


def test_resolve_window_bounds_uses_matching_display_scale_for_multi_monitor():
    from deepin_computer_use.dsh_helper.accessibility import resolve_window_bounds_with_source

    displays = [
        {"name": "eDP-1", "x": 0, "y": 0, "logical_width": 1920, "logical_height": 1080, "scale": 2.0, "primary": True},
        {"name": "HDMI-A-1", "x": 1920, "y": 0, "logical_width": 2560, "logical_height": 1440, "scale": 1.0, "primary": False},
    ]
    with patch("deepin_computer_use.dsh_helper.accessibility.get_displays", return_value=displays), patch(
        "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None
    ):
        bounds_hdmi, src_hdmi = resolve_window_bounds_with_source(
            {"pid": 1, "app_id": "demo", "title": "Win", "outputs": ["HDMI-A-1"]},
            cached_pixel_size=(800, 600),
        )
        bounds_edp, src_edp = resolve_window_bounds_with_source(
            {"pid": 1, "app_id": "demo", "title": "Win", "outputs": ["eDP-1"]},
            cached_pixel_size=(800, 600),
        )

    assert src_hdmi == "pixel-size"
    assert bounds_hdmi["width"] == 800.0 and bounds_hdmi["height"] == 600.0
    assert src_edp == "pixel-size"
    assert bounds_edp["width"] == 400.0 and bounds_edp["height"] == 300.0


class TestMinimizedWindowGuardsAndLaunchEnv:
    """Regression tests for minimized guards, activate/show foregroundChanged, and Qt AT-SPI launch env."""

    @staticmethod
    def _make_server_and_app():
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        rec = AppRecord(
            app_handle="app-min",
            id="id-min",
            identity="min-app",
            name="MinApp",
            bundle_id="org.demo.min",
            running=True,
            pid=5555,
            app_id="org.demo.min",
            executable_path="/usr/bin/min-app",
            icon_path=None,
        )
        srv._apps[rec.app_handle] = rec
        return srv, rec

    def test_pointer_ops_reject_minimized_window_and_toggle_up_allowed(self):
        srv, _ = self._make_server_and_app()
        min_win = {
            "id": 1,
            "handle_id": 1,
            "identifier": 1001,
            "pid": 5555,
            "app_id": "org.demo.min",
            "title": "Min Window",
            "states": ["minimized"],
            "minimized": True,
        }
        bounds = {"x": 0.0, "y": 0.0, "width": 800.0, "height": 600.0}
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[min_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds", return_value=(bounds, "desktop")
        ), patch("deepin_computer_use.dsh_helper.server.do_click") as mock_click, patch(
            "deepin_computer_use.dsh_helper.server.mouse_up"
        ) as mock_up:
            wins = srv._handle_request("w1", "listWindows", {"appHandle": "app-min"}, False)
            wid = wins[0]["windowId"]
            assert wins[0]["isOnScreen"] is False

            for method, params in [
                ("click", {"appHandle": "app-min", "windowId": wid, "x": 10, "y": 10}),
                ("mouseMove", {"appHandle": "app-min", "windowId": wid, "x": 10, "y": 10}),
                ("drag", {"appHandle": "app-min", "windowId": wid, "fromX": 10, "fromY": 10, "toX": 50, "toY": 50}),
                ("scroll", {"appHandle": "app-min", "windowId": wid, "x": 10, "y": 10, "deltaLinesX": 0, "deltaLinesY": -3}),
                ("toggleMouse", {"appHandle": "app-min", "windowId": wid, "mouseButton": "left", "direction": "down"}),
            ]:
                with pytest.raises(HelperError) as exc:
                    srv._handle_request("m1", method, params, False)
                assert exc.value.code == "WINDOW_MINIMIZED", f"{method} should reject minimized window"

            # Releasing a held button must remain allowed even if minimized.
            res_up = srv._handle_request(
                "u1",
                "toggleMouse",
                {"appHandle": "app-min", "windowId": wid, "mouseButton": "left", "direction": "up"},
                False,
            )
            assert res_up["dispatched"] is True
            mock_up.assert_called_once_with("left")
            mock_click.assert_not_called()

    def test_element_click_without_window_id_rejects_when_all_windows_minimized(self):
        srv, _ = self._make_server_and_app()
        min_win = {
            "id": 1,
            "handle_id": 1,
            "identifier": 1002,
            "pid": 5555,
            "app_id": "org.demo.min",
            "title": "Min Window",
            "states": ["minimized"],
            "minimized": True,
        }
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[min_win]), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None
        ):
            st = srv._handle_request("g1", "getState", {"appHandle": "app-min"}, False)
            with pytest.raises(HelperError) as exc:
                srv._handle_request(
                    "c1",
                    "click",
                    {"appHandle": "app-min", "snapshotId": st["snapshotId"], "elementId": "e1"},
                    False,
                )
            assert exc.value.code == "WINDOW_MINIMIZED"

    def test_activate_on_minimized_window_reports_real_foreground_change(self):
        srv, _ = self._make_server_and_app()
        min_win = {
            "id": 1,
            "handle_id": 1,
            "identifier": 1003,
            "pid": 5555,
            "app_id": "org.demo.min",
            "title": "Min Window",
            "states": ["minimized"],
            "minimized": True,
            "activated": False,
        }
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[min_win]), patch(
            "deepin_computer_use.dsh_helper.server.focus_window", return_value=True
        ) as mock_focus, patch.object(
            srv, "_get_active_window_token", side_effect=[("none",), ("ident", 1003)]
        ):
            res = srv._handle_request("act1", "activate", {"appHandle": "app-min"}, False)
        mock_focus.assert_called_once_with("Min Window")
        assert res["dispatched"] is True
        assert res["foregroundChanged"] is True

        # If focus_window returns True but active window did NOT change, foregroundChanged must be False.
        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[min_win]), patch(
            "deepin_computer_use.dsh_helper.server.focus_window", return_value=True
        ), patch.object(
            srv, "_get_active_window_token", return_value=("none",)
        ), patch.object(
            srv, "_detect_foreground_changed", return_value=False
        ):
            res2 = srv._handle_request("act2", "activate", {"appHandle": "app-min"}, False)
        assert res2["dispatched"] is True
        assert res2["foregroundChanged"] is False

    def test_launch_app_record_sets_qt_atspi_env(self):
        import os
        from deepin_computer_use.dsh_helper.apps import launch_app_record

        rec = AppRecord(
            app_handle="app-qt",
            id="id-qt",
            identity="qt-app",
            name="QtApp",
            bundle_id=None,
            running=False,
            pid=None,
            app_id="qt-app",
            executable_path="/bin/true",
            icon_path=None,
        )
        fake_proc = MagicMock(pid=9999)
        with patch("deepin_computer_use.dsh_helper.apps.subprocess.Popen", return_value=fake_proc) as mock_popen, patch(
            "deepin_computer_use.dsh_helper.apps.list_windows",
            return_value=[{"pid": 9999, "app_id": "qt-app", "process_name": "qt-app"}],
        ), patch("deepin_computer_use.dsh_helper.apps.read_process_start_time", return_value=123), patch.dict(
            os.environ, {"DCU_QT_ACCESSIBILITY": "1"}, clear=False
        ):
            os.environ.pop("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", None)
            os.environ.pop("QT_ACCESSIBILITY", None)
            launch_app_record(rec)
        env_passed = mock_popen.call_args.kwargs["env"]
        assert env_passed["QT_LINUX_ACCESSIBILITY_ALWAYS_ON"] == "1"
        assert env_passed["QT_ACCESSIBILITY"] == "1"

    def test_launch_app_record_injects_qt_atspi_env_for_ll_cli(self):
        import os
        from deepin_computer_use.dsh_helper.apps import launch_app_record

        rec = AppRecord(
            app_handle="app-ll",
            id="id-ll",
            identity="desktop:deepin-calculator",
            name="Deepin Calculator",
            bundle_id="deepin-calculator",
            running=False,
            pid=None,
            app_id="deepin-calculator",
            executable_path="/usr/bin/ll-cli",
            icon_path=None,
            desktop_id="deepin-calculator",
        )
        fake_proc = MagicMock(pid=9998)
        with patch(
            "deepin_computer_use.dsh_helper.apps._resolve_app_command",
            return_value=(["/usr/bin/ll-cli", "run", "org.deepin.calculator", "--", "deepin-calculator"], "deepin-calculator"),
        ), patch("deepin_computer_use.dsh_helper.apps.subprocess.Popen", return_value=fake_proc) as mock_popen, patch(
            "deepin_computer_use.dsh_helper.apps.list_windows",
            return_value=[{"pid": 9998, "app_id": "deepin-calculator", "process_name": "deepin-calculat"}],
        ), patch("deepin_computer_use.dsh_helper.apps.read_process_start_time", return_value=456), patch.dict(
            os.environ, {"DCU_QT_ACCESSIBILITY": "1"}, clear=False
        ):
            os.environ.pop("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", None)
            os.environ.pop("QT_ACCESSIBILITY", None)
            launch_app_record(rec)
        cmd_passed = mock_popen.call_args.args[0]
        assert cmd_passed == [
            "/usr/bin/ll-cli",
            "run",
            "--env",
            "QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1",
            "--env",
            "QT_ACCESSIBILITY=1",
            "org.deepin.calculator",
            "--",
            "deepin-calculator",
        ]


class TestLaunchContractLocalizedSearchAndSemanticFocus:
    def test_launch_app_returns_dispatched_and_foreground_changed(self):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        rec = AppRecord(
            app_handle="app-launch",
            id="id-launch",
            identity="desktop:demo",
            name="Demo",
            bundle_id="org.demo",
            running=False,
            pid=None,
            app_id="demo",
            executable_path="/usr/bin/demo",
            icon_path=None,
        )
        srv._apps["app-launch"] = rec
        with patch(
            "deepin_computer_use.dsh_helper.server.launch_app_record",
            return_value={"dispatched": True, "appHandle": "app-launch", "name": "Demo", "running": True},
        ), patch.object(srv, "_get_active_window_token", return_value=("old", "Old")), patch.object(
            srv, "_detect_foreground_changed", return_value=True
        ):
            res = srv._handle_request("l1", "launchApp", {"appHandle": "app-launch"}, False)
        assert res["dispatched"] is True
        assert res["running"] is True
        assert res["foregroundChanged"] is True

    def test_ghost_launch_raises_launch_failed(self):
        from deepin_computer_use.dsh_helper.apps import launch_app_record

        rec_am = AppRecord(
            app_handle="app-ghost-am",
            id="id-ghost-am",
            identity="desktop:ghost",
            name="Ghost",
            bundle_id="ghost",
            running=False,
            pid=None,
            app_id="ghost",
            executable_path=None,
            icon_path=None,
            desktop_id="ghost",
            am_info={"id": "ghost"},
        )
        with patch("deepin_computer_use.dsh_helper.apps._launch_via_am", return_value=True), patch(
            "deepin_computer_use.dsh_helper.apps._resolve_app_command", return_value=(None, None)
        ), patch("deepin_computer_use.dsh_helper.apps._resolve_linglong_app_id", return_value=None), patch(
            "deepin_computer_use.dsh_helper.apps.list_windows", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.apps.time.monotonic", side_effect=[0.0, 10.0]):
            with pytest.raises(HelperError) as exc:
                launch_app_record(rec_am)
            assert exc.value.code == "LAUNCH_FAILED"

        dead_proc = MagicMock(pid=5555)
        dead_proc.poll.return_value = 1
        rec_dead = AppRecord(
            app_handle="app-ghost-popen",
            id="id-ghost-popen",
            identity="desktop:dead",
            name="Dead",
            bundle_id="dead",
            running=False,
            pid=None,
            app_id="dead",
            executable_path=None,
            icon_path=None,
            desktop_id="dead",
        )
        with patch(
            "deepin_computer_use.dsh_helper.apps._resolve_app_command", return_value=(["/bin/false"], "dead")
        ), patch("deepin_computer_use.dsh_helper.apps.subprocess.Popen", return_value=dead_proc), patch(
            "deepin_computer_use.dsh_helper.apps.list_windows", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.apps.read_process_start_time", return_value=111):
            with pytest.raises(HelperError) as exc2:
                launch_app_record(rec_dead)
            assert exc2.value.code == "LAUNCH_FAILED"

    def test_find_and_resolve_apps_match_localized_chinese_name(self, tmp_path):
        from deepin_computer_use.dsh_helper.apps import find_apps, resolve_app

        desktop_file = tmp_path / "deepin-calculator.desktop"
        desktop_file.write_text(
            "[Desktop Entry]\n"
            "Name=Deepin Calculator\n"
            "Name[zh_CN]=计算器\n"
            "Exec=deepin-calculator\n"
            "Type=Application\n",
            encoding="utf-8",
        )
        with patch("deepin_computer_use.dsh_helper.apps._iter_desktop_files", return_value=[desktop_file]), patch(
            "deepin_computer_use.dsh_helper.apps._list_am_apps", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.apps.list_windows", return_value=[]):
            found = find_apps("计算器")
            assert len(found) == 1
            assert found[0]["id"] == "deepin-calculator"
            assert found[0]["displayName"] == "Deepin Calculator"

            resolved = resolve_app("计算器", "app-calc")
            assert resolved.desktop_id == "deepin-calculator"

    def test_semantic_handlers_report_foreground_changed(self):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        with patch.object(srv._snapshots, "invoke", return_value={"dispatched": True}), patch.object(
            srv._snapshots, "perform_action", return_value={"dispatched": True}
        ), patch.object(srv._snapshots, "set_value", return_value={"dispatched": True}), patch.object(
            srv._snapshots, "select_text", return_value={"dispatched": True}
        ), patch.object(srv, "_get_active_window_token", return_value=("a", "A")), patch.object(
            srv, "_detect_foreground_changed", return_value=False
        ) as mock_fg:
            for req_id, method, extra in [
                ("i1", "invoke", {}),
                ("p1", "performAction", {"action": "click"}),
                ("v1", "setValue", {"value": "x"}),
                ("s1", "selectText", {"text": "x"}),
            ]:
                params = {"appHandle": "a1", "snapshotId": "sn1", "elementId": "e1", **extra}
                res = srv._handle_request(req_id, method, params, False)
                assert res["dispatched"] is True
                assert res["foregroundChanged"] is False
            assert mock_fg.call_count == 4
