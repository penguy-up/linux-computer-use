"""Persistent Wayland monitor for toplevel windows and seat activity notifications."""

from __future__ import annotations

import os
import select
import struct
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..proc_identity import read_process_start_time
from .client import WaylandConnection, unpack_string, unpack_uint_array
from .input_state import _ACTIVITY_SOURCES
from .toplevels import STATE_NAMES, _read_process_name


class WaylandSessionMonitor:
    """Maintains a single persistent Wayland connection for toplevels and active_notify."""

    def __init__(
        self,
        socket_path: Optional[str] = None,
        clock: Callable[[], float] = time.monotonic,
        idle_timeout_ms: int = 250,
    ) -> None:
        self._socket_path = socket_path
        self._clock = clock
        self._idle_timeout_ms = max(50, int(idle_timeout_ms))
        self._lock = threading.RLock()

        self._handles: Dict[int, Dict[str, Any]] = {}
        self._output_names: Dict[int, str] = {}
        self._backend: Optional[str] = None
        self._mgr_id: Optional[int] = None
        self._active_notifier_id: Optional[int] = None
        self._idle_notifier_id: Optional[int] = None

        self._connected: bool = False
        self._has_active_notify: bool = False
        self._has_idle_notify: bool = False
        self._user_input_idle: bool = True

        self._user_active: bool = False
        self._user_dragging: bool = False
        self._last_user_activity_ts: Optional[float] = None
        self._last_activity_source: Optional[str] = None
        self._suppress_until: float = 0.0

        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._wake_r: Optional[int] = None
        self._wake_w: Optional[int] = None
        self._conn: Optional[WaylandConnection] = None

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def has_idle_notify(self) -> bool:
        with self._lock:
            return self._has_idle_notify

    @property
    def has_active_notify(self) -> bool:
        with self._lock:
            return self._has_active_notify or self._has_idle_notify

    def _wake_loop(self) -> None:
        w = self._wake_w
        if w is not None:
            try:
                os.write(w, b"\x01")
            except OSError:
                pass

    def _close_pipes(self) -> None:
        for fd_attr in ("_wake_r", "_wake_w"):
            fd = getattr(self, fd_attr, None)
            if fd is not None:
                setattr(self, fd_attr, None)
                try:
                    os.close(fd)
                except OSError:
                    pass

    def start(self, timeout_s: float = 1.5) -> bool:
        """Start the background monitor thread and wait briefly for initial sync."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._connected
            self._stop_event.clear()
            self._ready_event.clear()
            self._close_pipes()
            r_fd, w_fd = os.pipe()
            os.set_blocking(r_fd, False)
            os.set_blocking(w_fd, False)
            self._wake_r = r_fd
            self._wake_w = w_fd
            self._thread = threading.Thread(target=self._run_loop, name="WaylandSessionMonitor", daemon=True)
            self._thread.start()

        self._ready_event.wait(timeout=max(0.05, float(timeout_s)))
        return self.is_connected

    def stop(self, timeout_s: float = 2.0) -> None:
        """Signal the monitor thread to exit and clean up resources."""
        self._stop_event.set()
        self._wake_loop()
        th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=max(0.1, float(timeout_s)))
        self._thread = None
        with self._lock:
            self._connected = False
            self._has_active_notify = False
            self._has_idle_notify = False
            self._idle_notifier_id = None
            self._user_input_idle = True
            self._user_active = False
            self._user_dragging = False
            self._handles.clear()
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
        self._close_pipes()

    def _apply_event(
        self,
        oid: int,
        op: int,
        payload: bytes,
        conn: Optional[WaylandConnection] = None,
    ) -> None:
        """Process a single Wayland wire event under lock."""
        with self._lock:
            if oid in self._output_names and op == 4:  # wl_output.name
                name, _ = unpack_string(payload, 0)
                if name:
                    self._output_names[oid] = name
                return

            if self._active_notifier_id is not None and oid == self._active_notifier_id:
                now = self._clock()
                if now < self._suppress_until:
                    return
                if op == 0 and len(payload) >= 8:  # activity_changed(reason, state)
                    reason, state = struct.unpack_from("<II", payload, 0)
                    if reason == 1:  # wheel is a discrete per-event pulse, not a persistent state
                        self._last_user_activity_ts = now
                        self._last_activity_source = _ACTIVITY_SOURCES.get(reason, f"unknown({reason})")
                    else:
                        was_active = self._user_active
                        self._user_active = state == 1
                        if state == 1 or was_active:
                            self._last_user_activity_ts = now
                            self._last_activity_source = _ACTIVITY_SOURCES.get(reason, f"unknown({reason})")
                elif op == 1 and len(payload) >= 4:  # drag_changed(state)
                    (state,) = struct.unpack_from("<I", payload, 0)
                    was_dragging = self._user_dragging
                    self._user_dragging = state == 0
                    if state == 0 or was_dragging:
                        self._last_user_activity_ts = now
                return

            if self._idle_notifier_id is not None and oid == self._idle_notifier_id:
                now = self._clock()
                if now < self._suppress_until:
                    return
                if op == 0:  # idled
                    self._user_input_idle = True
                elif op == 1:  # resumed
                    self._user_input_idle = False
                    self._last_user_activity_ts = now
                    self._last_activity_source = "input_idle"
                return

            if self._backend == "treeland_v3":
                if oid == self._mgr_id and op == 0 and len(payload) >= 4:
                    (hid,) = struct.unpack_from("<I", payload, 0)
                    self._handles[hid] = {
                        "handle_id": hid,
                        "pid": None,
                        "process_start_time": None,
                        "process_name": "",
                        "title": "",
                        "app_id": "",
                        "identifier": None,
                        "output_oids": [],
                        "parent_handle_id": None,
                        "parent_identifier": None,
                        "states": [],
                        "closed": False,
                    }
                elif oid in self._handles:
                    h = self._handles[oid]
                    if op == 0 and len(payload) >= 4:  # pid(uint)
                        (h["pid"],) = struct.unpack_from("<I", payload, 0)
                        h["process_name"] = _read_process_name(h["pid"])
                        h["process_start_time"] = read_process_start_time(h["pid"])
                    elif op == 1:  # title(string)
                        h["title"], _ = unpack_string(payload, 0)
                    elif op == 2:  # app_id(string)
                        h["app_id"], _ = unpack_string(payload, 0)
                    elif op == 3 and len(payload) >= 4:  # identifier(uint)
                        (h["identifier"],) = struct.unpack_from("<I", payload, 0)
                    elif op == 4 and len(payload) >= 4:  # output_enter(object)
                        (out_oid,) = struct.unpack_from("<I", payload, 0)
                        if out_oid not in h["output_oids"]:
                            h["output_oids"].append(out_oid)
                    elif op == 5 and len(payload) >= 4:  # output_leave(object)
                        (out_oid,) = struct.unpack_from("<I", payload, 0)
                        if out_oid in h["output_oids"]:
                            h["output_oids"].remove(out_oid)
                    elif op == 6:  # state(array of uint32)
                        raw_states, _ = unpack_uint_array(payload, 0)
                        h["states"] = [STATE_NAMES[s] for s in raw_states if s in STATE_NAMES]
                    elif op == 8:  # closed
                        self._handles.pop(oid, None)
                        if conn is not None:
                            try:
                                conn.send_msg(oid, 0)
                            except Exception:
                                pass
                    elif op == 9 and len(payload) >= 4:  # parent(object, allow-null)
                        (parent_oid,) = struct.unpack_from("<I", payload, 0)
                        h["parent_handle_id"] = parent_oid if parent_oid != 0 else None
                return

            if self._backend == "wlr_foreign_toplevel_v1":
                if oid == self._mgr_id and op == 0 and len(payload) >= 4:
                    (hid,) = struct.unpack_from("<I", payload, 0)
                    self._handles[hid] = {
                        "handle_id": hid,
                        "pid": None,
                        "process_start_time": None,
                        "process_name": "",
                        "title": "",
                        "app_id": "",
                        "identifier": None,
                        "output_oids": [],
                        "parent_handle_id": None,
                        "parent_identifier": None,
                        "states": [],
                        "closed": False,
                    }
                elif oid in self._handles:
                    h = self._handles[oid]
                    if op == 0:  # title(string)
                        h["title"], _ = unpack_string(payload, 0)
                    elif op == 1:  # app_id(string)
                        h["app_id"], _ = unpack_string(payload, 0)
                    elif op == 2 and len(payload) >= 4:  # output_enter(object)
                        (out_oid,) = struct.unpack_from("<I", payload, 0)
                        if out_oid not in h["output_oids"]:
                            h["output_oids"].append(out_oid)
                    elif op == 3 and len(payload) >= 4:  # output_leave(object)
                        (out_oid,) = struct.unpack_from("<I", payload, 0)
                        if out_oid in h["output_oids"]:
                            h["output_oids"].remove(out_oid)
                    elif op == 4:  # state(array of uint32)
                        raw_states, _ = unpack_uint_array(payload, 0)
                        h["states"] = [STATE_NAMES[s] for s in raw_states if s in STATE_NAMES]
                    elif op == 6:  # closed
                        self._handles.pop(oid, None)
                        if conn is not None:
                            try:
                                conn.send_msg(oid, 8)
                            except Exception:
                                pass
                    elif op == 7 and len(payload) >= 4:  # parent(object, allow-null)
                        (parent_oid,) = struct.unpack_from("<I", payload, 0)
                        h["parent_handle_id"] = parent_oid if parent_oid != 0 else None

    def _run_loop(self) -> None:
        backoff = 0.5
        while not self._stop_event.is_set():
            conn: Optional[WaylandConnection] = None
            try:
                conn = WaylandConnection(socket_path=self._socket_path, timeout=2.0)
                conn.connect()
                globals_map = conn.get_globals()

                output_names: Dict[int, str] = {}
                for idx in range(len(globals_map.get("wl_output", []))):
                    out_id = conn.bind("wl_output", max_version=4, index=idx)
                    if out_id is not None:
                        output_names[out_id] = f"output-{idx}"

                backend = "treeland_v3"
                mgr_id = conn.bind("treeland_foreign_toplevel_manager_v3", max_version=2)
                if mgr_id is None:
                    mgr_id = conn.bind("zwlr_foreign_toplevel_manager_v1", max_version=3)
                    backend = "wlr_foreign_toplevel_v1"
                if mgr_id is None:
                    raise RuntimeError("No foreign toplevel manager advertised")

                notifier_id: Optional[int] = None
                has_active_notify = False
                idle_notifier_id: Optional[int] = None
                has_idle_notify = False
                seat_id: Optional[int] = None
                if "treeland_active_notify_manager_v1" in globals_map or "ext_idle_notifier_v1" in globals_map:
                    seat_id = conn.bind("wl_seat", max_version=1)

                act_mgr = conn.bind("treeland_active_notify_manager_v1", max_version=1)
                if act_mgr is not None and seat_id is not None:
                    notifier_id = conn.alloc_id()
                    conn.send_msg(act_mgr, 1, struct.pack("<II", notifier_id, seat_id))
                    has_active_notify = True

                idle_entries = globals_map.get("ext_idle_notifier_v1", [])
                if idle_entries and seat_id is not None:
                    idle_ver = min(2, int(idle_entries[0][1]))
                    idle_mgr = conn.bind("ext_idle_notifier_v1", max_version=idle_ver)
                    if idle_mgr is not None:
                        idle_notifier_id = conn.alloc_id()
                        idle_op = 2 if idle_ver >= 2 else 1
                        conn.send_msg(
                            idle_mgr,
                            idle_op,
                            struct.pack("<III", idle_notifier_id, self._idle_timeout_ms, seat_id),
                        )
                        has_idle_notify = True

                with self._lock:
                    self._conn = conn
                    self._handles.clear()
                    self._output_names = output_names
                    self._backend = backend
                    self._mgr_id = mgr_id
                    self._active_notifier_id = notifier_id
                    self._has_active_notify = has_active_notify
                    self._idle_notifier_id = idle_notifier_id
                    self._has_idle_notify = has_idle_notify
                    self._user_input_idle = True

                init_events = conn.roundtrip()
                for oid, op, payload in init_events:
                    self._apply_event(oid, op, payload, conn=conn)

                with self._lock:
                    self._connected = True
                self._ready_event.set()
                backoff = 0.5

                sock = conn._sock
                while not self._stop_event.is_set() and sock is not None:
                    wake_r = self._wake_r
                    watch_fds = [sock] + ([wake_r] if wake_r is not None else [])
                    readable, _, _ = select.select(watch_fds, [], [], 1.0)
                    if wake_r is not None and wake_r in readable:
                        try:
                            os.read(wake_r, 1024)
                        except OSError:
                            pass
                    if self._stop_event.is_set():
                        break
                    if sock in readable:
                        evts = conn.drain_available()
                        if evts is None:
                            break
                        for oid, op, payload in evts:
                            self._apply_event(oid, op, payload, conn=conn)
            except Exception:
                self._ready_event.set()
            finally:
                with self._lock:
                    self._connected = False
                    self._has_active_notify = False
                    self._has_idle_notify = False
                    self._idle_notifier_id = None
                    self._user_input_idle = True
                    self._handles.clear()
                    self._conn = None
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass

            if self._stop_event.is_set():
                break
            self._stop_event.wait(timeout=backoff)
            backoff = min(5.0, backoff * 2.0)

    def list_windows(self) -> Optional[List[Dict[str, Any]]]:
        """Return current toplevel list, or None if monitor is not connected."""
        with self._lock:
            if not self._connected:
                return None
            windows: List[Dict[str, Any]] = []
            for idx, h in enumerate(self._handles.values()):
                phid = h.get("parent_handle_id")
                parent_ident = self._handles[phid].get("identifier") if phid and phid in self._handles else None
                states = list(h["states"])
                windows.append({
                    "id": idx + 1,
                    "handle_id": h["handle_id"],
                    "identifier": h["identifier"],
                    "pid": h["pid"],
                    "process_start_time": h.get("process_start_time") or read_process_start_time(h["pid"]),
                    "process_name": h.get("process_name") or _read_process_name(h["pid"]),
                    "app_id": h["app_id"],
                    "title": h["title"],
                    "outputs": [self._output_names.get(oid, str(oid)) for oid in h.get("output_oids", [])],
                    "parent_identifier": parent_ident,
                    "states": states,
                    "activated": "activated" in states,
                    "maximized": "maximized" in states,
                    "minimized": "minimized" in states,
                    "fullscreen": "fullscreen" in states,
                    "backend": self._backend or "treeland_v3",
                })
            return windows

    def get_active_window(self) -> Optional[Tuple[str, str]]:
        """Return (app_id, title) of the activated window, or None if unavailable."""
        wins = self.list_windows()
        if not wins:
            return None
        for win in wins:
            if win.get("activated"):
                return win.get("app_id", ""), win.get("title", "")
        return None

    def mark_agent_input(self, duration_s: float = 0.25) -> None:
        """Suppress active_notify self-triggers for duration_s seconds."""
        with self._lock:
            until = self._clock() + max(0.0, float(duration_s))
            if until > self._suppress_until:
                self._suppress_until = until

    def get_activity_state(self) -> Dict[str, Any]:
        """Return current user activity and idle timing snapshot."""
        with self._lock:
            now = self._clock()
            idle_ms: Optional[float] = None
            if self._last_user_activity_ts is not None:
                idle_ms = max(0.0, (now - self._last_user_activity_ts) * 1000.0)
            return {
                "supported": self._has_active_notify or self._has_idle_notify,
                "idle_notify_supported": self._has_idle_notify,
                "active": self._user_active or (self._has_idle_notify and not self._user_input_idle),
                "dragging": self._user_dragging,
                "last_activity_ts": self._last_user_activity_ts,
                "idle_ms": idle_ms,
                "source": self._last_activity_source,
            }
