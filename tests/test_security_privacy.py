"""Unit tests for AT-SPI password field hard-masking and (pid, start_time) process binding."""

from __future__ import annotations

import io
from unittest.mock import MagicMock, patch

import pytest

from PIL import Image

from deepin_computer_use.atspi.tree import _node_to_dict, perform_accessibility_action
from deepin_computer_use.dsh_helper.accessibility import SnapshotStore
from deepin_computer_use.dsh_helper.apps import AppRecord, launch_app_record
from deepin_computer_use.dsh_helper.errors import HelperError
from deepin_computer_use.dsh_helper.server import CuaHelperServer
from deepin_computer_use.proc_identity import (
    is_password_role,
    is_session_locked,
    matches_process_identity,
    read_process_start_time,
)
from deepin_computer_use.safety import evaluate_action_risk
from deepin_computer_use.vision.som import INTERACTIVE_ROLES, _flatten_atspi_nodes


class TestProcIdentity:
    def _write_stat(self, tmp_path, pid: int, comm: str, starttime: int) -> None:
        pdir = tmp_path / str(pid)
        pdir.mkdir(parents=True, exist_ok=True)
        # Fields 4..21 (18 fields) after field 3 (state), before field 22 (starttime)
        mid = " ".join(["0"] * 18)
        (pdir / "stat").write_text(f"{pid} ({comm}) S {mid} {starttime} 0 0\n", encoding="utf-8")

    def test_read_process_start_time_variants(self, tmp_path):
        self._write_stat(tmp_path, 101, "python3", 123456)
        self._write_stat(tmp_path, 102, "Web Content", 654321)
        self._write_stat(tmp_path, 103, "foo (bar) baz", 999888)

        assert read_process_start_time(101, proc_root=str(tmp_path)) == 123456
        assert read_process_start_time(102, proc_root=str(tmp_path)) == 654321
        assert read_process_start_time(103, proc_root=str(tmp_path)) == 999888
        assert read_process_start_time(9999, proc_root=str(tmp_path)) is None
        assert read_process_start_time(None, proc_root=str(tmp_path)) is None
        assert read_process_start_time(-1, proc_root=str(tmp_path)) is None
        assert read_process_start_time(True, proc_root=str(tmp_path)) is None  # type: ignore[arg-type]

    def test_matches_process_identity_and_reuse(self, tmp_path):
        self._write_stat(tmp_path, 200, "app", 5000)
        assert matches_process_identity(200, 5000, proc_root=str(tmp_path)) is True
        assert matches_process_identity(200, 5001, proc_root=str(tmp_path)) is False
        assert matches_process_identity(200, None, proc_root=str(tmp_path)) is True
        assert matches_process_identity(201, 5000, proc_root=str(tmp_path)) is False

    def test_cua_helper_server_rejects_reused_pid(self):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        rec = AppRecord(
            app_handle="app-1",
            id="id-1",
            identity="demo",
            name="Demo",
            bundle_id="org.demo",
            running=True,
            pid=4321,
            app_id="org.demo",
            executable_path="/usr/bin/demo",
            icon_path=None,
            pid_start_time=1000,
        )
        srv._apps["app-1"] = rec

        with patch("deepin_computer_use.dsh_helper.server.matches_process_identity", return_value=False):
            with pytest.raises(HelperError) as exc:
                srv._resolve_window(rec, "win-1")
            assert exc.value.code == "WINDOW_CHANGED"


class TestPasswordMasking:
    def _make_password_node(self, role_name: str = "password text"):
        child = MagicMock()
        child.get_role_name.return_value = "text"
        child.get_name.return_value = "secret-child"

        pw = MagicMock()
        pw.get_role_name.return_value = role_name
        pw.get_name.return_value = "Password"
        pw.get_description.return_value = "secret-desc"
        pw.get_child_count.return_value = 1
        pw.get_child_at_index.return_value = child
        pw.get_component_iface.return_value = None
        pw.get_action_iface.return_value = None
        pw.get_state_set.return_value = None
        pw.get_text_iface.side_effect = AssertionError("get_text_iface must not be called on password field")
        pw.get_value_iface.side_effect = AssertionError("get_value_iface must not be called on password field")
        return pw

    def test_is_password_role(self):
        assert is_password_role("password text") is True
        assert is_password_role("PASSWORD_TEXT") is True
        assert is_password_role("password-text") is True
        assert is_password_role("text") is False

    def test_atspi_tree_redacts_password_and_skips_children(self):
        pw = self._make_password_node()
        out = _node_to_dict(pw, current_depth=0, max_depth=4, node_counter=[0], max_nodes=50)
        assert out is not None
        assert out["is_password"] is True
        assert out["description"] == ""
        assert out["actions"] == []
        assert out["children"] == []

    def test_snapshot_store_redacts_and_blocks_select_text(self):
        pw = self._make_password_node()
        root = MagicMock()
        root.get_role_name.return_value = "frame"
        root.get_name.return_value = "Login"
        root.get_child_count.return_value = 1
        root.get_child_at_index.return_value = pw
        root.get_text_iface.return_value = None
        root.get_value_iface.return_value = None
        root.get_editable_text_iface.return_value = None
        root.get_action_iface.return_value = None
        root.get_state_set.return_value = None

        store = SnapshotStore()
        with patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=root), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_window", return_value=root
        ):
            res = store.read_state(
                app_handle="app-1",
                pid=100,
                app_id="login",
                app_name="Login",
                windows_result=[],
                window_id="win-1",
                window_title="Login",
            )
            assert "[redacted]" in res["tree"]
            assert "secret-child" not in res["tree"]

            with pytest.raises(HelperError) as exc:
                store.select_text("app-1", res["snapshotId"], "e2", "abc")
            assert exc.value.code == "UNSUPPORTED_ACTION"

    def test_som_excludes_password_role(self):
        assert "password text" not in INTERACTIVE_ROLES
        tree = {
            "role": "frame",
            "bounds": {"x": 0, "y": 0, "width": 500, "height": 500},
            "actions": [],
            "children": [
                {
                    "role": "password text",
                    "name": "Pass",
                    "is_password": True,
                    "bounds": {"x": 10, "y": 10, "width": 100, "height": 30},
                    "actions": ["click"],
                    "children": [
                        {
                            "role": "push button",
                            "name": "Reveal",
                            "bounds": {"x": 90, "y": 10, "width": 20, "height": 20},
                            "actions": ["click"],
                            "children": [],
                        }
                    ],
                },
                {
                    "role": "push button",
                    "name": "OK",
                    "bounds": {"x": 10, "y": 60, "width": 80, "height": 30},
                    "actions": ["click"],
                    "children": [],
                },
            ],
        }
        out = []
        _flatten_atspi_nodes(tree, out)
        assert [n["name"] for n in out] == ["OK"]

    def test_launch_app_record_populates_pid_start_time(self, tmp_path):
        exe = tmp_path / "demo-app"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        rec_new = AppRecord(
            app_handle="a1",
            id="id1",
            identity="demo",
            name="demo-app",
            bundle_id=None,
            running=False,
            pid=None,
            app_id="demo-app",
            executable_path=str(exe),
            icon_path=None,
        )
        fake_proc = MagicMock(pid=777)
        with patch("deepin_computer_use.dsh_helper.apps.subprocess.Popen", return_value=fake_proc), patch(
            "deepin_computer_use.dsh_helper.apps.list_windows",
            return_value=[{"pid": 777, "process_start_time": 424242, "app_id": "demo-app", "process_name": "demo-app"}],
        ):
            launch_app_record(rec_new)
        assert rec_new.pid == 777
        assert rec_new.pid_start_time == 424242

        rec_match = AppRecord(
            app_handle="a2",
            id="id2",
            identity="demo2",
            name="demo-app",
            bundle_id=None,
            running=False,
            pid=None,
            app_id="demo-app",
            executable_path=str(exe),
            icon_path=None,
        )
        fake_proc2 = MagicMock(pid=888)
        with patch("deepin_computer_use.dsh_helper.apps.subprocess.Popen", return_value=fake_proc2), patch(
            "deepin_computer_use.dsh_helper.apps.list_windows",
            return_value=[{"pid": 999, "process_start_time": 989898, "app_id": "demo-app", "process_name": "demo-app"}],
        ):
            launch_app_record(rec_match)
        assert rec_match.pid == 999
        assert rec_match.pid_start_time == 989898

    def test_launch_app_record_popen_binds_pid_start_time_without_window(self, tmp_path):
        exe = tmp_path / "bg-daemon"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        rec_bg = AppRecord(
            app_handle="a-bg",
            id="id-bg",
            identity="bg-daemon",
            name="bg-daemon",
            bundle_id=None,
            running=False,
            pid=None,
            app_id="bg-daemon",
            executable_path=str(exe),
            icon_path=None,
        )
        fake_proc = MagicMock(pid=12345)
        with patch("deepin_computer_use.dsh_helper.apps.subprocess.Popen", return_value=fake_proc), patch(
            "deepin_computer_use.dsh_helper.apps.read_process_start_time", return_value=555666
        ) as mock_st, patch(
            "deepin_computer_use.dsh_helper.apps.list_windows", return_value=[]
        ), patch("deepin_computer_use.dsh_helper.apps.time.monotonic", side_effect=[0.0, 10.0]):
            launch_app_record(rec_bg)
        mock_st.assert_called_once_with(12345)
        assert rec_bg.pid == 12345
        assert rec_bg.pid_start_time == 555666

    def test_perform_accessibility_action_blocks_password_node(self):
        pw = self._make_password_node()
        act = MagicMock()
        act.get_n_actions.return_value = 1
        act.get_action_name.return_value = "click"
        pw.get_action_iface.return_value = act

        app = MagicMock()
        app.get_name.return_value = "DemoApp"
        desktop = MagicMock()
        desktop.get_child_count.return_value = 1
        desktop.get_child_at_index.return_value = app

        with patch("deepin_computer_use.atspi.tree.HAVE_ATSPI", True), patch(
            "deepin_computer_use.atspi.tree.Atspi", create=True
        ) as mock_atspi, patch(
            "deepin_computer_use.atspi.tree._find_node_by_selector", return_value=pw
        ):
            mock_atspi.get_desktop.return_value = desktop
            assert perform_accessibility_action("DemoApp", "Password") is False
            act.do_action.assert_not_called()

    def test_safety_click_keyword_word_boundary(self):
        safe = evaluate_action_risk("click_text", {"query": "Display Settings"}, mode="confirm")
        assert safe["needs_user_confirmation"] is False

        risky_en = evaluate_action_risk("click_text", {"query": "Pay Now"}, mode="confirm")
        assert risky_en["needs_user_confirmation"] is True

        risky_cjk = evaluate_action_risk("click_text", {"query": "确认支付"}, mode="confirm")
        assert risky_cjk["needs_user_confirmation"] is True

    def test_snapshot_store_records_separate_atspi_and_ocr_timings(self):
        store = SnapshotStore()
        img = Image.new("RGBA", (200, 100), (255, 255, 255, 255))
        boxes = [{"text": "Hello", "confidence": 0.95, "x": 10, "y": 10, "width": 40, "height": 20}]
        timings = {}
        with patch("deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None), patch(
            "deepin_computer_use.vision.ocr.is_ocr_available", return_value=(True, "ok")
        ), patch("deepin_computer_use.vision.ocr.extract_text_boxes", return_value=boxes):
            store.read_state(
                app_handle="app-1",
                pid=100,
                app_id="demo",
                app_name="Demo",
                windows_result=[],
                window_id="win-1",
                window_title="Demo",
                window_bounds={"x": 0.0, "y": 0.0, "width": 200.0, "height": 100.0},
                capture_window_fn=lambda: img,
                timings_out=timings,
            )
        assert "atspi_ms" in timings and timings["atspi_ms"] >= 0.0
        assert "ocr_ms" in timings and timings["ocr_ms"] >= 0.0


class TestSessionLocked:
    def test_is_session_locked_busctl_and_loginctl_fallback(self, monkeypatch):
        from types import SimpleNamespace

        with patch(
            "deepin_computer_use.proc_identity.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="b true\n", stderr=""),
        ):
            assert is_session_locked() is True

        with patch(
            "deepin_computer_use.proc_identity.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="b false\n", stderr=""),
        ):
            assert is_session_locked() is False

        monkeypatch.setenv("XDG_SESSION_ID", "2")
        with patch(
            "deepin_computer_use.proc_identity.subprocess.run",
            side_effect=[
                FileNotFoundError("no busctl"),
                SimpleNamespace(returncode=0, stdout="yes\n", stderr=""),
            ],
        ):
            assert is_session_locked() is True

        with patch(
            "deepin_computer_use.proc_identity.subprocess.run",
            side_effect=[
                FileNotFoundError("no busctl"),
                SimpleNamespace(returncode=0, stdout="no\n", stderr=""),
            ],
        ):
            assert is_session_locked() is False

        with patch(
            "deepin_computer_use.proc_identity.subprocess.run",
            side_effect=FileNotFoundError("missing"),
        ):
            assert is_session_locked() is False

    def test_helper_reports_session_locked_and_blocks_input(self):
        srv = CuaHelperServer(stdin=io.StringIO(), stdout=io.StringIO(), enable_monitor=False)
        with patch("deepin_computer_use.dsh_helper.server.is_session_locked", return_value=True):
            caps = srv._handle_get_capabilities("r1", {}, False)
            perm = srv._handle_permission_status("r2", {}, False)
            assert caps["sessionLocked"] is True
            assert perm["sessionLocked"] is True

            with pytest.raises(HelperError) as exc:
                srv._wait_for_input_gap()
            assert exc.value.code == "SESSION_LOCKED"
