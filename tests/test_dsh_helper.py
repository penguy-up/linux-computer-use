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
