"""Unit tests for deepin_computer_use.dsh_helper and WaylandVirtualKeyboard.send_key_event."""

from __future__ import annotations

import io
import json
import re
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from deepin_computer_use.dsh_helper.accessibility import SnapshotStore
from deepin_computer_use.dsh_helper.apps import (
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
            with patch(
                "deepin_computer_use.dsh_helper.server.capture_window_image",
                side_effect=TimeoutError("timed out"),
            ), pytest.raises(HelperError) as exc_min:
                srv._handle_request("s2", "screenshot", {"appHandle": app_handle, "windowId": wid}, False)
            assert exc_min.value.code == "WINDOW_MINIMIZED"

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
        ), patch("deepin_computer_use.dsh_helper.server.capture_window_image", return_value=(fake_img, {})):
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
            assert res == {"dispatched": True}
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
        ):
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
            assert srv._handle_request("inv1", "invoke", {"appHandle": app_handle, "snapshotId": st["snapshotId"], "elementId": "e1"}, False) == {"dispatched": False}
            assert srv._handle_request("sv1", "setValue", {"appHandle": app_handle, "snapshotId": st["snapshotId"], "elementId": "e1", "value": "x"}, False) == {"dispatched": False}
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
