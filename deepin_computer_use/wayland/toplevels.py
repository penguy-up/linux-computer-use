"""Treeland foreign toplevel manager v3 integration."""

from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

from .client import WaylandConnection, unpack_string, unpack_uint_array

STATE_NAMES = {
    0: "maximized",
    1: "minimized",
    2: "activated",
    3: "fullscreen",
    4: "attention",
}

_ACTION_OPCODES = {
    "maximize": 1,
    "unmaximize": 2,
    "minimize": 3,
    "unminimize": 4,
    "fullscreen": 5,
    "unfullscreen": 6,
    "focus": 7,
    "activate": 7,
    "close": 8,
}


def parse_toplevel_events(
    mgr_id: int,
    events: List[Tuple[int, int, bytes]],
) -> Dict[int, Dict[str, Any]]:
    """Parse treeland_foreign_toplevel_manager_v3 and handle events into handle_id -> info."""
    handles: Dict[int, Dict[str, Any]] = {}
    for oid, op, payload in events:
        if oid == mgr_id and op == 0 and len(payload) >= 4:  # toplevel(new_id)
            (hid,) = struct.unpack_from("<I", payload, 0)
            handles[hid] = {
                "handle_id": hid,
                "pid": None,
                "title": "",
                "app_id": "",
                "identifier": None,
                "states": [],
                "closed": False,
            }
        elif oid in handles:
            h = handles[oid]
            if op == 0 and len(payload) >= 4:  # pid(uint)
                (h["pid"],) = struct.unpack_from("<I", payload, 0)
            elif op == 1:  # title(string)
                h["title"], _ = unpack_string(payload, 0)
            elif op == 2:  # app_id(string)
                h["app_id"], _ = unpack_string(payload, 0)
            elif op == 3 and len(payload) >= 4:  # identifier(uint)
                (h["identifier"],) = struct.unpack_from("<I", payload, 0)
            elif op == 6:  # state(array of uint32)
                raw_states, _ = unpack_uint_array(payload, 0)
                h["states"] = [STATE_NAMES[s] for s in raw_states if s in STATE_NAMES]
            elif op == 8:  # closed
                h["closed"] = True
    return {hid: h for hid, h in handles.items() if not h["closed"]}


def _match_handle(handles: Dict[int, Dict[str, Any]], target: str | int) -> Optional[int]:
    """Resolve target (identifier, exact app_id/title, or substring) to a handle object ID."""
    if isinstance(target, int) or (isinstance(target, str) and target.strip().isdigit()):
        target_ident = int(target)
        for hid, h in handles.items():
            if h.get("identifier") == target_ident:
                return hid

    target_low = str(target).strip().lower()
    if not target_low:
        return None

    # Exact app_id
    for hid, h in handles.items():
        if (h.get("app_id") or "").lower() == target_low:
            return hid

    # Exact title
    for hid, h in handles.items():
        if (h.get("title") or "").lower() == target_low:
            return hid

    # Substring match
    for hid, h in handles.items():
        if target_low in (h.get("app_id") or "").lower() or target_low in (h.get("title") or "").lower():
            return hid

    return None


def list_toplevels(socket_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """List mapped toplevel windows using treeland_foreign_toplevel_manager_v3."""
    with WaylandConnection(socket_path=socket_path, timeout=2.0) as conn:
        mgr_id = conn.bind("treeland_foreign_toplevel_manager_v3", max_version=2)
        if mgr_id is None:
            raise RuntimeError("treeland_foreign_toplevel_manager_v3 not advertised")

        events = conn.roundtrip()
        handles = parse_toplevel_events(mgr_id, events)

    windows: List[Dict[str, Any]] = []
    for idx, h in enumerate(handles.values()):
        states = h["states"]
        windows.append({
            "id": idx + 1,
            "identifier": h["identifier"],
            "pid": h["pid"],
            "app_id": h["app_id"],
            "title": h["title"],
            "states": states,
            "activated": "activated" in states,
            "maximized": "maximized" in states,
            "minimized": "minimized" in states,
            "fullscreen": "fullscreen" in states,
            "backend": "treeland_v3",
        })
    return windows


def get_active_toplevel(socket_path: Optional[str] = None) -> Optional[Tuple[str, str]]:
    """Return (app_id, title) of the currently activated window from Treeland."""
    for win in list_toplevels(socket_path=socket_path):
        if win.get("activated"):
            return win.get("app_id", ""), win.get("title", "")
    return None


def perform_toplevel_action(
    action: str,
    target: str | int,
    socket_path: Optional[str] = None,
) -> bool:
    """Perform a window action (focus/close/maximize/minimize/fullscreen) via Treeland v3."""
    act = action.lower().strip()
    if act not in _ACTION_OPCODES:
        raise ValueError(f"Unsupported toplevel action: {action}")

    with WaylandConnection(socket_path=socket_path, timeout=2.0) as conn:
        mgr_id = conn.bind("treeland_foreign_toplevel_manager_v3", max_version=2)
        if mgr_id is None:
            raise RuntimeError("treeland_foreign_toplevel_manager_v3 not advertised")

        seat_id: Optional[int] = None
        if act in ("focus", "activate"):
            seat_id = conn.bind("wl_seat", max_version=1)
            if seat_id is None:
                return False

        events = conn.roundtrip()
        handles = parse_toplevel_events(mgr_id, events)
        hid = _match_handle(handles, target)
        if hid is None:
            return False

        opcode = _ACTION_OPCODES[act]
        if act in ("focus", "activate"):
            conn.send_msg(hid, opcode, struct.pack("<I", seat_id))
        elif act == "fullscreen":
            # output=0 (null -> compositor choice)
            conn.send_msg(hid, opcode, struct.pack("<I", 0))
        else:
            conn.send_msg(hid, opcode)

        conn.roundtrip()
        return True
