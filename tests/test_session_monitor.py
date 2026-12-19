"""Unit tests for WaylandConnection.drain_available and WaylandSessionMonitor."""

from __future__ import annotations

import struct
from unittest.mock import MagicMock

from deepin_computer_use.wayland.client import WaylandConnection, pack_string
from deepin_computer_use.wayland.session_monitor import WaylandSessionMonitor


def _wl_msg(oid: int, op: int, payload: bytes = b"") -> bytes:
    size = 8 + len(payload)
    return struct.pack("<II", oid, (size << 16) | (op & 0xFFFF)) + payload


class TestDrainAvailable:
    def test_drain_unpacks_fragmented_and_multiple_events(self):
        conn = WaylandConnection()
        sock = MagicMock(spec=["setblocking", "settimeout", "recv", "close"])
        msg1 = _wl_msg(10, 1, pack_string("Title"))
        msg2 = _wl_msg(10, 2, pack_string("demo.app"))
        combined = msg1 + msg2
        split = len(msg1) + 3

        sock.recv.side_effect = [combined[:split], combined[split:]]
        conn._sock = sock

        ev1 = conn.drain_available()
        assert ev1 is not None
        assert len(ev1) == 1
        assert ev1[0][0] == 10 and ev1[0][1] == 1

        ev2 = conn.drain_available()
        assert ev2 is not None
        assert len(ev2) == 1
        assert ev2[0][0] == 10 and ev2[0][1] == 2

    def test_drain_handles_blocking_and_eof(self):
        conn = WaylandConnection()
        sock = MagicMock(spec=["setblocking", "settimeout", "recv", "close"])
        sock.recv.side_effect = [BlockingIOError(), b""]
        conn._sock = sock

        assert conn.drain_available() == []
        assert conn.drain_available() is None


class TestWaylandSessionMonitorEvents:
    def test_treeland_v3_and_output_name_lifecycle(self):
        mon = WaylandSessionMonitor()
        mon._connected = True
        mon._backend = "treeland_v3"
        mon._mgr_id = 5
        mon._output_names = {7: "output-0"}

        # wl_output.name (op=4)
        mon._apply_event(7, 4, pack_string("DP-1"))
        # manager.toplevel(new_id=20)
        mon._apply_event(5, 0, struct.pack("<I", 20))
        # title, app_id, identifier, output_enter, state(activated=2)
        mon._apply_event(20, 1, pack_string("Main Editor"))
        mon._apply_event(20, 2, pack_string("code"))
        mon._apply_event(20, 3, struct.pack("<I", 1001))
        mon._apply_event(20, 4, struct.pack("<I", 7))
        mon._apply_event(20, 6, struct.pack("<II", 4, 2))

        wins = mon.list_windows()
        assert wins is not None and len(wins) == 1
        assert wins[0]["identifier"] == 1001
        assert wins[0]["handle_id"] == 20
        assert wins[0]["title"] == "Main Editor"
        assert wins[0]["outputs"] == ["DP-1"]
        assert wins[0]["activated"] is True
        assert mon.get_active_window() == ("code", "Main Editor")

        # closed (op=8) removes handle and sends destroy (op=0)
        fake_conn = MagicMock()
        mon._apply_event(20, 8, b"", conn=fake_conn)
        assert mon.list_windows() == []
        fake_conn.send_msg.assert_called_once_with(20, 0)

    def test_wlr_v1_events(self):
        mon = WaylandSessionMonitor()
        mon._connected = True
        mon._backend = "wlr_foreign_toplevel_v1"
        mon._mgr_id = 6

        mon._apply_event(6, 0, struct.pack("<I", 30))
        mon._apply_event(30, 0, pack_string("Terminal"))
        mon._apply_event(30, 1, pack_string("org.kde.konsole"))
        mon._apply_event(30, 4, struct.pack("<II", 4, 0))  # maximized=0

        wins = mon.list_windows()
        assert wins is not None and len(wins) == 1
        assert wins[0]["maximized"] is True
        assert wins[0]["backend"] == "wlr_foreign_toplevel_v1"

        fake_conn = MagicMock()
        mon._apply_event(30, 6, b"", conn=fake_conn)
        assert mon.list_windows() == []
        fake_conn.send_msg.assert_called_once_with(30, 8)

    def test_active_notify_and_agent_suppression(self):
        now = [100.0]
        mon = WaylandSessionMonitor(clock=lambda: now[0])
        mon._connected = True
        mon._has_active_notify = True
        mon._active_notifier_id = 12

        # Mouse active
        mon._apply_event(12, 0, struct.pack("<II", 0, 1))
        st = mon.get_activity_state()
        assert st["supported"] is True
        assert st["active"] is True
        assert st["source"] == "mouse"
        assert st["idle_ms"] == 0.0

        # Agent input suppresses events for 0.25s
        now[0] = 101.0
        mon.mark_agent_input(0.25)
        mon._apply_event(12, 0, struct.pack("<II", 1, 1))  # wheel active, suppressed
        st2 = mon.get_activity_state()
        assert st2["source"] == "mouse"
        assert st2["last_activity_ts"] == 100.0

        # After suppress window, drag_changed(started=0) is recorded
        now[0] = 101.5
        mon._apply_event(12, 1, struct.pack("<I", 0))
        st3 = mon.get_activity_state()
        assert st3["dragging"] is True
        assert st3["last_activity_ts"] == 101.5

        # stop() resets active/dragging state to avoid stale USER_ACTIVE
        mon.stop()
        st4 = mon.get_activity_state()
        assert st4["active"] is False
        assert st4["dragging"] is False

        # Late inactive / drag_dropped after suppressed agent input must not refresh timestamp
        mon._last_user_activity_ts = 50.0
        now[0] = 200.0
        mon.mark_agent_input(0.25)
        mon._apply_event(12, 0, struct.pack("<II", 0, 1))  # suppressed active
        now[0] = 200.5
        mon._apply_event(12, 0, struct.pack("<II", 0, 0))  # late inactive while _user_active was False
        mon._apply_event(12, 1, struct.pack("<I", 1))      # late drag_dropped while _user_dragging was False
        assert mon.get_activity_state()["last_activity_ts"] == 50.0

    def test_wheel_events_are_discrete_pulses_and_never_stick_active(self):
        now = [10.0]
        mon = WaylandSessionMonitor(clock=lambda: now[0])
        mon._connected = True
        mon._has_active_notify = True
        mon._active_notifier_id = 12

        # Positive wheel angle delta (reason=1, state=1) must NOT set active=True
        mon._apply_event(12, 0, struct.pack("<II", 1, 1))
        st1 = mon.get_activity_state()
        assert st1["active"] is False
        assert st1["source"] == "wheel"
        assert st1["last_activity_ts"] == 10.0

        # Consecutive positive wheel event refreshes timestamp without sticking active
        now[0] = 11.25
        mon._apply_event(12, 0, struct.pack("<II", 1, 1))
        st2 = mon.get_activity_state()
        assert st2["active"] is False
        assert st2["last_activity_ts"] == 11.25

        # Negative wheel angle delta (reason=1, state=0) also refreshes timestamp
        now[0] = 12.5
        mon._apply_event(12, 0, struct.pack("<II", 1, 0))
        st3 = mon.get_activity_state()
        assert st3["active"] is False
        assert st3["source"] == "wheel"
        assert st3["last_activity_ts"] == 12.5

    def test_output_enter_before_wl_output_name_resolves_dynamically(self):
        mon = WaylandSessionMonitor()
        mon._connected = True
        mon._backend = "treeland_v3"
        mon._mgr_id = 5
        mon._output_names = {7: "output-0"}

        mon._apply_event(5, 0, struct.pack("<I", 21))
        mon._apply_event(21, 4, struct.pack("<I", 7))  # output_enter arrives first
        mon._apply_event(7, 4, pack_string("DP-1"))   # wl_output.name arrives later

        wins = mon.list_windows()
        assert wins is not None and wins[0]["outputs"] == ["DP-1"]

    def test_ext_idle_notifier_resumed_idled_and_suppression(self):
        now = [100.0]
        mon = WaylandSessionMonitor(clock=lambda: now[0], idle_timeout_ms=250)
        mon._connected = True
        mon._has_active_notify = False
        mon._has_idle_notify = True
        mon._idle_notifier_id = 42
        mon._user_input_idle = True

        assert mon.has_active_notify is True
        st0 = mon.get_activity_state()
        assert st0["supported"] is True
        assert st0["idle_notify_supported"] is True
        assert st0["active"] is False

        mon._apply_event(42, 1, b"")  # resumed
        st1 = mon.get_activity_state()
        assert st1["active"] is True
        assert st1["source"] == "input_idle"
        assert st1["last_activity_ts"] == 100.0

        now[0] = 100.5
        mon._apply_event(42, 0, b"")  # idled
        st2 = mon.get_activity_state()
        assert st2["active"] is False
        assert st2["idle_ms"] == 500.0

        now[0] = 200.0
        mon.mark_agent_input(0.3)
        mon._apply_event(42, 1, b"")  # suppressed
        st3 = mon.get_activity_state()
        assert st3["active"] is False
        assert st3["last_activity_ts"] == 100.0
