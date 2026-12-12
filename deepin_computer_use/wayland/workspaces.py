"""Wayland ext-workspace-v1 and treeland-compositor-action-v1 integration."""

from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

from .client import WaylandConnection, unpack_string, unpack_uint_array

SAFE_COMPOSITOR_ACTIONS: Dict[str, int] = {
    "workspace_1": 1,
    "workspace_2": 2,
    "workspace_3": 3,
    "workspace_4": 4,
    "workspace_5": 5,
    "workspace_6": 6,
    "workspace_7": 7,
    "workspace_8": 8,
    "workspace_9": 9,
    "workspace_10": 10,
    "workspace_11": 11,
    "workspace_12": 12,
    "prev_workspace": 13,
    "next_workspace": 14,
    "show_desktop": 15,
    "open_multitask_view": 16,
    "close_multitask_view": 17,
    "toggle_multitask_view": 18,
    "zoom_in": 19,
    "zoom_out": 20,
    "zoom_reset": 21,
}

STATE_ACTIVE = 1
STATE_URGENT = 2
STATE_HIDDEN = 4

CAP_ACTIVATE = 1
CAP_DEACTIVATE = 2
CAP_REMOVE = 4
CAP_ASSIGN = 8


def parse_workspace_events(
    mgr_id: int,
    events: List[Tuple[int, int, bytes]],
) -> Dict[int, Dict[str, Any]]:
    """Parse ext_workspace_manager_v1 and ext_workspace_handle_v1 events."""
    handles: Dict[int, Dict[str, Any]] = {}
    for oid, op, payload in events:
        if oid == mgr_id and op == 1 and len(payload) >= 4:  # workspace(new_id)
            (wid,) = struct.unpack_from("<I", payload, 0)
            handles[wid] = {
                "handle_id": wid,
                "id": "",
                "name": "",
                "coordinates": [],
                "active": False,
                "urgent": False,
                "hidden": False,
                "capabilities": 0,
                "can_activate": False,
                "removed": False,
            }
        elif oid in handles:
            h = handles[oid]
            if op == 0:  # id(string)
                h["id"], _ = unpack_string(payload, 0)
            elif op == 1:  # name(string)
                h["name"], _ = unpack_string(payload, 0)
            elif op == 2:  # coordinates(array)
                coords, _ = unpack_uint_array(payload, 0)
                h["coordinates"] = coords
            elif op == 3 and len(payload) >= 4:  # state(uint)
                (state_mask,) = struct.unpack_from("<I", payload, 0)
                h["active"] = bool(state_mask & STATE_ACTIVE)
                h["urgent"] = bool(state_mask & STATE_URGENT)
                h["hidden"] = bool(state_mask & STATE_HIDDEN)
            elif op == 4 and len(payload) >= 4:  # capabilities(uint)
                (cap_mask,) = struct.unpack_from("<I", payload, 0)
                h["capabilities"] = cap_mask
                h["can_activate"] = bool(cap_mask & CAP_ACTIVATE)
            elif op == 5:  # removed
                h["removed"] = True

    return {hid: h for hid, h in handles.items() if not h["removed"]}


def list_workspaces(socket_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """List virtual workspaces via ext_workspace_manager_v1."""
    with WaylandConnection(socket_path=socket_path, timeout=2.0) as conn:
        mgr_id = conn.bind("ext_workspace_manager_v1", max_version=1)
        if mgr_id is None:
            raise RuntimeError("ext_workspace_manager_v1 not advertised")

        events = conn.roundtrip()
        handles = parse_workspace_events(mgr_id, events)

    ordered = sorted(
        handles.values(),
        key=lambda h: (h["coordinates"] if h["coordinates"] else [h["handle_id"]], h["name"]),
    )

    workspaces: List[Dict[str, Any]] = []
    for idx, h in enumerate(ordered, start=1):
        workspaces.append({
            "index": idx,
            "id": h["id"],
            "name": h["name"],
            "coordinates": h["coordinates"],
            "active": h["active"],
            "urgent": h["urgent"],
            "hidden": h["hidden"],
            "can_activate": h["can_activate"],
        })
    return workspaces


def trigger_compositor_action(action: str, socket_path: Optional[str] = None) -> bool:
    """Trigger a safe compositor action via treeland_compositor_action_v1."""
    key = (action or "").strip().lower()
    if key not in SAFE_COMPOSITOR_ACTIONS:
        allowed = ", ".join(sorted(SAFE_COMPOSITOR_ACTIONS.keys()))
        raise ValueError(f"Unsupported or unsafe compositor action '{action}'. Allowed: {allowed}")

    code = SAFE_COMPOSITOR_ACTIONS[key]
    with WaylandConnection(socket_path=socket_path, timeout=2.0) as conn:
        act_id = conn.bind("treeland_compositor_action_v1", max_version=1)
        if act_id is None:
            raise RuntimeError("treeland_compositor_action_v1 not advertised")
        # treeland_compositor_action_v1.trigger(action) op=1
        conn.send_msg(act_id, 1, struct.pack("<I", code))
        conn.roundtrip()
        # treeland_compositor_action_v1.destroy() op=0
        conn.send_msg(act_id, 0)
        return True


def _match_workspace_handle(handles: Dict[int, Dict[str, Any]], target: str | int) -> Optional[int]:
    """Resolve workspace target by exact id/name, 1-based index, or substring."""
    ordered = sorted(
        handles.values(),
        key=lambda h: (h["coordinates"] if h["coordinates"] else [h["handle_id"]], h["name"]),
    )
    target_str = str(target).strip()
    target_low = target_str.lower()
    if not target_low:
        return None

    # 1. Exact id or name
    for h in ordered:
        if h["id"].lower() == target_low or h["name"].lower() == target_low:
            return h["handle_id"]

    # 2. 1-based integer index or "workspace-<n>"
    idx_num: Optional[int] = None
    if target_str.isdigit():
        idx_num = int(target_str)
    elif target_low.startswith("workspace-") and target_low[len("workspace-"):].isdigit():
        idx_num = int(target_low[len("workspace-"):]) + 1
    elif target_low.startswith("workspace_") and target_low[len("workspace_"):].isdigit():
        idx_num = int(target_low[len("workspace_"):])

    if idx_num is not None and 1 <= idx_num <= len(ordered):
        return ordered[idx_num - 1]["handle_id"]

    # 3. Substring match on name
    for h in ordered:
        if target_low in h["name"].lower():
            return h["handle_id"]

    return None


def switch_workspace(target: str | int, socket_path: Optional[str] = None) -> bool:
    """Switch active workspace by name, id, 1-based index, or 'prev'/'next'."""
    target_str = str(target).strip()
    target_low = target_str.lower()

    if target_low in ("prev", "previous", "prev_workspace"):
        return trigger_compositor_action("prev_workspace", socket_path=socket_path)
    if target_low in ("next", "next_workspace"):
        return trigger_compositor_action("next_workspace", socket_path=socket_path)

    with WaylandConnection(socket_path=socket_path, timeout=2.0) as conn:
        mgr_id = conn.bind("ext_workspace_manager_v1", max_version=1)
        if mgr_id is not None:
            events = conn.roundtrip()
            handles = parse_workspace_events(mgr_id, events)
            hid = _match_workspace_handle(handles, target)
            if hid is None:
                return False
            # ext_workspace_handle_v1.activate() op=1
            conn.send_msg(hid, 1)
            # ext_workspace_manager_v1.commit() op=0
            conn.send_msg(mgr_id, 0)
            conn.roundtrip()
            return True

    if target_str.isdigit():
        idx = int(target_str)
        if 1 <= idx <= 12:
            return trigger_compositor_action(f"workspace_{idx}", socket_path=socket_path)

    raise RuntimeError("ext_workspace_manager_v1 not advertised")
