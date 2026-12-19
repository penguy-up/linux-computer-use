"""Unit tests for global kill switch (DoubleEscDetector, KillSwitchMonitor, CuaHelperServer)."""

from __future__ import annotations

import io
import json
import threading
import time
from unittest.mock import patch

from deepin_computer_use.dsh_helper.apps import AppRecord
from deepin_computer_use.dsh_helper.server import CuaHelperServer
from deepin_computer_use.input.kill_switch import DoubleEscDetector, KillSwitchMonitor


class TestDoubleEscDetector:
    def test_triggers_only_on_two_esc_downs_within_window(self):
        now = [10.0]
        det = DoubleEscDetector(window_s=0.45, clock=lambda: now[0])

        # Key-up (0) and repeat (2) must be ignored
        assert det.feed(1, 0) is False
        assert det.feed(1, 2) is False
        # Non-ESC key must be ignored
        assert det.feed(28, 1) is False

        # First ESC down
        assert det.feed(1, 1) is False
        # Key-up & repeat in between must not trigger
        now[0] = 10.1
        assert det.feed(1, 0) is False
        assert det.feed(1, 2) is False

        # Second ESC down within window triggers
        now[0] = 10.35
        assert det.feed(1, 1) is True

        # State resets after trigger; third press does not immediately re-trigger
        now[0] = 10.40
        assert det.feed(1, 1) is False

    def test_expired_window_does_not_trigger(self):
        now = [1.0]
        det = DoubleEscDetector(window_s=0.3, clock=lambda: now[0])
        assert det.feed(1, 1) is False
        now[0] = 1.5
        assert det.feed(1, 1) is False


class TestKillSwitchMonitor:
    def test_start_returns_false_when_no_devices_or_evdev_missing(self):
        mon = KillSwitchMonitor(on_trigger=lambda: None)
        with patch("deepin_computer_use.input.kill_switch.HAVE_EVDEV", False):
            assert mon.start() is False
        with patch("deepin_computer_use.input.kill_switch.evdev") as mock_evdev:
            mock_evdev.list_devices.return_value = []
            assert mon.start() is False
        mon.stop()


class TestServerKillSwitchIntegration:
    def test_kill_switch_aborts_active_click_and_releases_held_inputs(self):
        requests = [
            {"id": "k1", "method": "click", "params": {"appHandle": "app-1", "windowId": "win-1", "x": 10, "y": 10, "holdMs": 2000}},
        ]
        stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        stdout = io.StringIO()
        srv = CuaHelperServer(stdin=stdin, stdout=stdout, enable_monitor=False, enable_kill_switch=False)
        srv._apps["app-1"] = AppRecord(
            app_handle="app-1",
            id="id-1",
            identity="demo",
            name="Demo",
            bundle_id="org.demo",
            running=True,
            pid=100,
            app_id="org.demo",
            executable_path="/usr/bin/demo",
            icon_path=None,
        )
        srv._held.record_key("app-1", "Control_L", "window", window_id="win-1")

        fake_win = {
            "id": 1,
            "handle_id": 10,
            "identifier": 101,
            "pid": 100,
            "app_id": "org.demo",
            "process_name": "demo",
            "title": "Demo Window",
            "states": ["activated"],
            "activated": True,
            "minimized": False,
        }

        def _blocking_click(*args, **kwargs):
            cancel_ev = kwargs.get("cancel_event")
            srv._on_kill_switch()
            assert cancel_ev is not None and cancel_ev.is_set()
            from deepin_computer_use.dsh_helper.errors import HelperError

            raise HelperError("NATIVE_CANCELLED", "Click cancelled while holding button")

        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds",
            return_value=({"x": 0.0, "y": 0.0, "width": 800.0, "height": 600.0}, "atspi"),
        ), patch("deepin_computer_use.dsh_helper.server.do_click", side_effect=_blocking_click), patch(
            "deepin_computer_use.dsh_helper.input_ops.send_key_event", return_value=True
        ):
            rc = srv.serve()
            assert rc == 0

        frames = [json.loads(ln) for ln in stdout.getvalue().splitlines() if ln.strip()]
        err_frames = [fr for fr in frames if "error" in fr]
        assert len(err_frames) == 1
        assert err_frames[0]["id"] == "k1"
        assert err_frames[0]["error"]["code"] == "USER_ABORTED"
        assert srv._held.list_held() == []
