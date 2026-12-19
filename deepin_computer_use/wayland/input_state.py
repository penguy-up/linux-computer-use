"""Treeland keyboard lock state and seat activity notification protocols."""

from __future__ import annotations

import socket
import struct
import time
from typing import Any, Dict, List, Optional, Tuple

from .client import WaylandConnection

MODIFIER_CAPS_LOCK = 1
MODIFIER_NUM_LOCK = 2

FLAG_LOCKED = 1
FLAG_UNLOCKED = 2

_ACTIVITY_SOURCES = {
    0: "mouse",
    1: "wheel",
}

_ACTIVITY_STATES = {
    0: "inactive",
    1: "active",
}

_DRAG_STATES = {
    0: "started",
    1: "dropped",
    2: "cancelled",
}


def parse_keyboard_state_events(
    watcher_id: int,
    events: List[Tuple[int, int, bytes]],
) -> Dict[str, Optional[bool]]:
    """Parse current_state / state_changed events from treeland_keyboard_state_watcher_v1."""
    caps_lock: Optional[bool] = None
    num_lock: Optional[bool] = None

    for oid, op, payload in events:
        if oid != watcher_id or op not in (0, 1) or len(payload) < 8:
            continue
        modifier, state = struct.unpack_from("<II", payload, 0)
        locked = state == 1
        if modifier == MODIFIER_CAPS_LOCK:
            caps_lock = locked
        elif modifier == MODIFIER_NUM_LOCK:
            num_lock = locked

    return {
        "caps_lock": caps_lock,
        "num_lock": num_lock,
    }


def get_keyboard_lock_state(socket_path: Optional[str] = None) -> Dict[str, Any]:
    """Query global Caps Lock and Num Lock state via treeland_keyboard_state_notify_manager_v1."""
    with WaylandConnection(socket_path=socket_path, timeout=2.0) as conn:
        mgr_id = conn.bind("treeland_keyboard_state_notify_manager_v1", max_version=1)
        if mgr_id is None:
            raise RuntimeError("treeland_keyboard_state_notify_manager_v1 not advertised")

        watcher_id = conn.alloc_id()
        # get_keyboard_state_watcher(id, seat=0 for all seats) op=1
        conn.send_msg(mgr_id, 1, struct.pack("<II", watcher_id, 0))
        # set_modifiers(caps_lock | num_lock) op=1
        conn.send_msg(watcher_id, 1, struct.pack("<I", MODIFIER_CAPS_LOCK | MODIFIER_NUM_LOCK))
        # set_flags(locked | unlocked) op=2
        conn.send_msg(watcher_id, 2, struct.pack("<I", FLAG_LOCKED | FLAG_UNLOCKED))
        # apply() op=3
        conn.send_msg(watcher_id, 3)

        events = conn.roundtrip()
        parsed = parse_keyboard_state_events(watcher_id, events)

        try:
            conn.send_msg(watcher_id, 0)  # destroy watcher
            conn.send_msg(mgr_id, 0)  # destroy manager
        except Exception:
            pass

    return {
        "caps_lock": parsed["caps_lock"],
        "num_lock": parsed["num_lock"],
        "backend": "treeland_keyboard_state_notify_v1",
    }


def parse_activity_events(
    notifier_id: int,
    events: List[Tuple[int, int, bytes]],
) -> List[Dict[str, Any]]:
    """Parse activity_changed and drag_changed events from treeland_active_notify_v1."""
    parsed: List[Dict[str, Any]] = []
    for oid, op, payload in events:
        if oid != notifier_id:
            continue
        if op == 0 and len(payload) >= 8:  # activity_changed(reason, state)
            reason, state = struct.unpack_from("<II", payload, 0)
            entry: Dict[str, Any] = {
                "type": "activity",
                "source": _ACTIVITY_SOURCES.get(reason, f"unknown({reason})"),
                "state": _ACTIVITY_STATES.get(state, f"unknown({state})"),
            }
            if reason == 1:
                entry["pulse"] = True
                entry["direction"] = "up" if state == 1 else "down"
            parsed.append(entry)
        elif op == 1 and len(payload) >= 4:  # drag_changed(state)
            (state,) = struct.unpack_from("<I", payload, 0)
            parsed.append({
                "type": "drag",
                "state": _DRAG_STATES.get(state, f"unknown({state})"),
            })
    return parsed


def observe_seat_activity(
    duration_s: float = 0.5,
    socket_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Observe seat mouse/wheel/drag activity for up to duration_s seconds."""
    dur = max(0.05, float(duration_s))
    with WaylandConnection(socket_path=socket_path, timeout=dur) as conn:
        mgr_id = conn.bind("treeland_active_notify_manager_v1", max_version=1)
        if mgr_id is None:
            raise RuntimeError("treeland_active_notify_manager_v1 not advertised")
        seat_id = conn.bind("wl_seat", max_version=1)
        if seat_id is None:
            raise RuntimeError("wl_seat not advertised")

        notifier_id = conn.alloc_id()
        # get_active_notify(id, seat) op=1
        conn.send_msg(mgr_id, 1, struct.pack("<II", notifier_id, seat_id))

        collected: List[Tuple[int, int, bytes]] = []
        deadline = time.monotonic() + dur
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            try:
                evts = conn.read_events(lambda _o, _op, _p: False, timeout=rem)
                collected.extend(evts)
                if not evts:
                    break
            except socket.timeout:
                break

        try:
            conn.send_msg(notifier_id, 0)  # destroy notifier
            conn.send_msg(mgr_id, 0)  # destroy manager
        except Exception:
            pass

    return parse_activity_events(notifier_id, collected)
