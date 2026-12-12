"""Multi-monitor and HiDPI fractional-scale output geometry for Wayland."""

from __future__ import annotations

import re
import struct
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from ..config import wayland_env
from .client import WaylandConnection, unpack_string


def _compute_scale(
    phys_w: int,
    phys_h: int,
    log_w: int,
    log_h: int,
    transform: int = 0,
    int_scale: int = 1,
) -> float:
    """Compute effective fractional scale from physical and logical dimensions."""
    eff_phys_w = phys_h if transform in (1, 3, 5, 7) else phys_w
    if eff_phys_w > 0 and log_w > 0:
        return round(eff_phys_w / float(log_w), 4)
    return float(max(1, int_scale))


def parse_wlr_randr_output(text: str) -> List[Dict[str, Any]]:
    """Parse `wlr-randr` text output into a list of enabled display dicts."""
    displays: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    in_modes = False

    def _flush() -> None:
        if current is None:
            return
        if not current.get("enabled", True):
            return
        phys_w = current.get("physical_width", 0)
        phys_h = current.get("physical_height", 0)
        scale = current.get("scale", 1.0) or 1.0
        log_w = current.get("logical_width") or (int(round(phys_w / scale)) if phys_w > 0 else 0)
        log_h = current.get("logical_height") or (int(round(phys_h / scale)) if phys_h > 0 else 0)
        if phys_w > 0 or log_w > 0:
            displays.append({
                "name": current["name"],
                "description": current.get("description", ""),
                "x": current.get("x", 0),
                "y": current.get("y", 0),
                "logical_width": log_w,
                "logical_height": log_h,
                "physical_width": phys_w,
                "physical_height": phys_h,
                "scale": round(float(scale), 4),
                "transform": current.get("transform", 0),
                "refresh_hz": current.get("refresh_hz", 0.0),
            })

    for line in text.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            _flush()
            in_modes = False
            parts = line.split(None, 1)
            name = parts[0]
            desc = parts[1].strip().strip('"') if len(parts) > 1 else ""
            current = {
                "name": name,
                "description": desc,
                "enabled": True,
                "x": 0,
                "y": 0,
                "scale": 1.0,
                "transform": 0,
                "physical_width": 0,
                "physical_height": 0,
                "refresh_hz": 0.0,
            }
            continue

        if current is None:
            continue

        stripped = line.strip()
        if stripped.startswith("Enabled:"):
            current["enabled"] = stripped.split(":", 1)[1].strip().lower() == "yes"
            in_modes = False
        elif stripped.startswith("Modes:"):
            in_modes = True
        elif stripped.startswith("Position:"):
            in_modes = False
            m = re.search(r"(-?\d+)\s*,\s*(-?\d+)", stripped)
            if m:
                current["x"] = int(m.group(1))
                current["y"] = int(m.group(2))
        elif stripped.startswith("Scale:"):
            in_modes = False
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)", stripped)
            if m:
                current["scale"] = float(m.group(1))
        elif in_modes and ("current" in stripped or current["physical_width"] == 0):
            m = re.search(r"(\d+)x(\d+)\s+px,\s*([0-9.]+)\s+Hz", stripped)
            if m and ("current" in stripped or "preferred" in stripped or current["physical_width"] == 0):
                current["physical_width"] = int(m.group(1))
                current["physical_height"] = int(m.group(2))
                current["refresh_hz"] = float(m.group(3))

    _flush()
    return displays


def _get_displays_via_wayland(socket_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Query display geometry via wl_output + zxdg_output_manager_v1."""
    with WaylandConnection(socket_path=socket_path, timeout=2.0) as conn:
        globals_map = conn.get_globals()
        wl_outputs = globals_map.get("wl_output", [])
        if not wl_outputs:
            return []

        xdg_mgr_id = conn.bind("zxdg_output_manager_v1", max_version=3)
        tl_out_mgr_id = conn.bind("treeland_output_manager_v2", max_version=1)
        tl_uuid_mgr_id = conn.bind("treeland_output_uuid_manager_v1", max_version=1)
        out_records: Dict[int, Dict[str, Any]] = {}
        xdg_to_out: Dict[int, int] = {}
        uuid_to_out: Dict[int, int] = {}
        primary_uuid = ""

        for idx in range(len(wl_outputs)):
            out_id = conn.bind("wl_output", max_version=4, index=idx)
            if out_id is None:
                continue
            out_records[out_id] = {
                "name": f"output-{idx}",
                "description": "",
                "uuid": "",
                "x": 0,
                "y": 0,
                "logical_width": 0,
                "logical_height": 0,
                "physical_width": 0,
                "physical_height": 0,
                "int_scale": 1,
                "transform": 0,
                "refresh_hz": 0.0,
            }
            if xdg_mgr_id is not None:
                xdg_id = conn.alloc_id()
                # zxdg_output_manager_v1.get_xdg_output(id, output) op=1
                conn.send_msg(xdg_mgr_id, 1, struct.pack("<II", xdg_id, out_id))
                xdg_to_out[xdg_id] = out_id
            if tl_uuid_mgr_id is not None:
                uuid_id = conn.alloc_id()
                # treeland_output_uuid_manager_v1.get_uuid(id, output) op=1
                conn.send_msg(tl_uuid_mgr_id, 1, struct.pack("<II", uuid_id, out_id))
                uuid_to_out[uuid_id] = out_id

        events = conn.roundtrip()
        for oid, op, payload in events:
            if tl_out_mgr_id is not None and oid == tl_out_mgr_id and op == 0:  # primary_output
                primary_uuid, _ = unpack_string(payload, 0)
            elif oid in uuid_to_out and op == 0:  # uuid
                u, _ = unpack_string(payload, 0)
                if u:
                    out_records[uuid_to_out[oid]]["uuid"] = u
            elif oid in out_records:
                rec = out_records[oid]
                if op == 0 and len(payload) >= 20:  # geometry
                    # x, y, phys_w, phys_h, subpixel, make(s), model(s), transform(i)
                    _, off = unpack_string(payload, 20)
                    _, off = unpack_string(payload, off)
                    if off + 4 <= len(payload):
                        (transform,) = struct.unpack_from("<i", payload, off)
                        rec["transform"] = transform
                elif op == 1 and len(payload) >= 16:  # mode
                    flags, w, h, refresh = struct.unpack_from("<Iiii", payload, 0)
                    if (flags & 1) or rec["physical_width"] == 0:
                        rec["physical_width"] = w
                        rec["physical_height"] = h
                        rec["refresh_hz"] = round(refresh / 1000.0, 2) if refresh > 0 else 0.0
                elif op == 3 and len(payload) >= 4:  # scale
                    (scale,) = struct.unpack_from("<i", payload, 0)
                    rec["int_scale"] = max(1, scale)
                elif op == 4:  # name
                    name, _ = unpack_string(payload, 0)
                    if name:
                        rec["name"] = name
                elif op == 5:  # description
                    desc, _ = unpack_string(payload, 0)
                    if desc:
                        rec["description"] = desc
            elif oid in xdg_to_out:
                rec = out_records[xdg_to_out[oid]]
                if op == 0 and len(payload) >= 8:  # logical_position
                    lx, ly = struct.unpack_from("<ii", payload, 0)
                    rec["x"] = lx
                    rec["y"] = ly
                elif op == 1 and len(payload) >= 8:  # logical_size
                    lw, lh = struct.unpack_from("<ii", payload, 0)
                    rec["logical_width"] = lw
                    rec["logical_height"] = lh
                elif op == 3:  # name
                    name, _ = unpack_string(payload, 0)
                    if name:
                        rec["name"] = name
                elif op == 4:  # description
                    desc, _ = unpack_string(payload, 0)
                    if desc:
                        rec["description"] = desc

    displays: List[Dict[str, Any]] = []
    for rec in out_records.values():
        phys_w = rec["physical_width"]
        phys_h = rec["physical_height"]
        int_scale = rec["int_scale"]
        transform = rec["transform"]
        log_w = rec["logical_width"] or (
            int(round((phys_h if transform in (1, 3, 5, 7) else phys_w) / float(int_scale)))
            if phys_w > 0
            else 0
        )
        log_h = rec["logical_height"] or (
            int(round((phys_w if transform in (1, 3, 5, 7) else phys_h) / float(int_scale)))
            if phys_h > 0
            else 0
        )
        scale = _compute_scale(phys_w, phys_h, log_w, log_h, transform, int_scale)
        displays.append({
            "name": rec["name"],
            "description": rec["description"],
            "uuid": rec["uuid"],
            "is_primary": bool(primary_uuid and rec["uuid"] == primary_uuid),
            "x": rec["x"],
            "y": rec["y"],
            "logical_width": log_w,
            "logical_height": log_h,
            "physical_width": phys_w,
            "physical_height": phys_h,
            "scale": scale,
            "transform": transform,
            "refresh_hz": rec["refresh_hz"],
        })
    if displays and not any(d["is_primary"] for d in displays):
        displays[0]["is_primary"] = True
    return displays


def get_displays(socket_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return active Wayland displays with logical/physical sizes and fractional scales."""
    try:
        displays = _get_displays_via_wayland(socket_path=socket_path)
        if displays:
            return displays
    except Exception:
        pass

    try:
        res = subprocess.run(
            ["wlr-randr"],
            env=wayland_env(socket_path=socket_path) if socket_path else wayland_env(),
            capture_output=True,
            text=True,
            timeout=2,
        )
        if res.returncode == 0 and res.stdout:
            return parse_wlr_randr_output(res.stdout)
    except Exception:
        pass

    return []


def get_desktop_geometry(
    displays: Optional[List[Dict[str, Any]]] = None,
    socket_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute combined multi-monitor logical bounding box and display metadata."""
    if displays is None:
        displays = get_displays(socket_path=socket_path)

    valid = [d for d in displays if d.get("logical_width", 0) > 0 and d.get("logical_height", 0) > 0]
    if not valid:
        return {
            "origin_x": 0,
            "origin_y": 0,
            "logical_width": 1920,
            "logical_height": 1080,
            "physical_width": 1920,
            "physical_height": 1080,
            "primary_scale": 1.0,
            "displays": displays,
        }

    min_x = min(d["x"] for d in valid)
    min_y = min(d["y"] for d in valid)
    max_x = max(d["x"] + d["logical_width"] for d in valid)
    max_y = max(d["y"] + d["logical_height"] for d in valid)

    phys_max_x = max(
        d["x"] + (d.get("physical_width") or d["logical_width"]) for d in valid
    )
    phys_max_y = max(
        d["y"] + (d.get("physical_height") or d["logical_height"]) for d in valid
    )

    primary_display = next((d for d in valid if d.get("is_primary")), valid[0])

    return {
        "origin_x": min_x,
        "origin_y": min_y,
        "logical_width": max(1, max_x - min_x),
        "logical_height": max(1, max_y - min_y),
        "physical_width": max(1, phys_max_x - min_x),
        "physical_height": max(1, phys_max_y - min_y),
        "primary_scale": primary_display.get("scale", 1.0),
        "primary_output": primary_display.get("name", ""),
        "displays": valid,
    }


def logical_to_uinput(x: int, y: int, geom: Dict[str, Any]) -> Tuple[int, int]:
    """Translate desktop logical coordinates into clamped [0..W, 0..H] UInput coordinates."""
    ox = int(geom.get("origin_x", 0))
    oy = int(geom.get("origin_y", 0))
    w = max(1, int(geom.get("logical_width", 1920)))
    h = max(1, int(geom.get("logical_height", 1080)))
    ux = max(0, min(w, int(x) - ox))
    uy = max(0, min(h, int(y) - oy))
    return ux, uy
