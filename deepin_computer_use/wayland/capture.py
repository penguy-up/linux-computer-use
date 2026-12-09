"""Native Wayland ext-image-copy-capture-v1 window and output capture."""

from __future__ import annotations

import mmap
import os
import struct
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from .client import WaylandConnection, unpack_string
from .toplevels import list_toplevels

# wl_shm / DRM fourcc formats
SHM_FORMAT_ARGB8888 = 0
SHM_FORMAT_XRGB8888 = 1
SHM_FORMAT_ABGR8888 = 0x34324241
SHM_FORMAT_XBGR8888 = 0x34324258

_PREFERRED_SHM_FORMATS = (
    SHM_FORMAT_ARGB8888,
    SHM_FORMAT_XRGB8888,
    SHM_FORMAT_ABGR8888,
    SHM_FORMAT_XBGR8888,
)

_SHM_FORMAT_MODES = {
    SHM_FORMAT_ARGB8888: ("RGBA", "BGRA"),
    SHM_FORMAT_XRGB8888: ("RGB", "BGRX"),
    SHM_FORMAT_ABGR8888: ("RGBA", "RGBA"),
    SHM_FORMAT_XBGR8888: ("RGB", "RGBX"),
}


def decode_shm_buffer(
    raw: bytes | mmap.mmap,
    width: int,
    height: int,
    stride: int,
    shm_format: int,
    transform: int = 0,
) -> Image.Image:
    """Decode a wl_shm pixel buffer into a PIL Image, applying any wl_output.transform."""
    if shm_format not in _SHM_FORMAT_MODES:
        raise ValueError(f"Unsupported wl_shm format: 0x{shm_format:x}")

    pil_mode, raw_mode = _SHM_FORMAT_MODES[shm_format]
    img = Image.frombuffer(pil_mode, (width, height), raw, "raw", raw_mode, stride, 1).copy()
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")

    if transform == 1:
        img = img.transpose(Image.Transpose.ROTATE_90)
    elif transform == 2:
        img = img.transpose(Image.Transpose.ROTATE_180)
    elif transform == 3:
        img = img.transpose(Image.Transpose.ROTATE_270)
    elif transform == 4:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    elif transform == 5:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(Image.Transpose.ROTATE_90)
    elif transform == 6:
        img = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    elif transform == 7:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT).transpose(Image.Transpose.ROTATE_270)

    return img


def _pick_shm_format(available: List[int]) -> int:
    for fmt in _PREFERRED_SHM_FORMATS:
        if fmt in available:
            return fmt
    raise RuntimeError(f"No supported wl_shm format advertised: {[hex(f) for f in available]}")


def _capture_from_session(
    conn: WaylandConnection,
    shm_id: int,
    sess_id: int,
    timeout: float = 3.0,
) -> Tuple[Image.Image, Dict[str, Any]]:
    """Negotiate buffer constraints on an ext_image_copy_capture_session_v1 and capture 1 frame."""
    init_events = conn.read_events(
        lambda oid, op, _p: oid == sess_id and op in (4, 5),
        timeout=timeout,
    )

    width = 0
    height = 0
    shm_formats: List[int] = []
    stopped = False

    for oid, op, payload in init_events:
        if oid != sess_id:
            continue
        if op == 0 and len(payload) >= 8:  # buffer_size
            width, height = struct.unpack_from("<II", payload, 0)
        elif op == 1 and len(payload) >= 4:  # shm_format
            (fmt,) = struct.unpack_from("<I", payload, 0)
            shm_formats.append(fmt)
        elif op == 5:  # stopped
            stopped = True

    if stopped:
        raise RuntimeError("Capture session stopped before initial constraints")
    if width <= 0 or height <= 0 or not shm_formats:
        raise RuntimeError(f"Invalid capture session constraints: {width}x{height}, formats={shm_formats}")

    for _attempt in range(3):
        fmt = _pick_shm_format(shm_formats)
        stride = width * 4
        size = stride * height
        if size <= 0 or size > 0x7FFFFFFF or width > 32768 or height > 32768:
            raise RuntimeError(f"Capture buffer dimensions out of range: {width}x{height}")
        fd = os.memfd_create("dcu_capture")
        mm: Optional[mmap.mmap] = None
        pool_id: Optional[int] = None
        buf_id: Optional[int] = None
        frame_id: Optional[int] = None

        try:
            os.ftruncate(fd, size)
            pool_id = conn.alloc_id()
            # wl_shm.create_pool(id, fd, size) op=0
            conn.send_msg(shm_id, 0, struct.pack("<Ii", pool_id, size), fds=[fd])

            buf_id = conn.alloc_id()
            # wl_shm_pool.create_buffer(id, offset, width, height, stride, format) op=0
            conn.send_msg(pool_id, 0, struct.pack("<IiiiiI", buf_id, 0, width, height, stride, fmt))

            frame_id = conn.alloc_id()
            # session.create_frame(frame) op=0
            conn.send_msg(sess_id, 0, struct.pack("<I", frame_id))
            # frame.attach_buffer(buffer) op=1
            conn.send_msg(frame_id, 1, struct.pack("<I", buf_id))
            # frame.damage_buffer(x, y, width, height) op=2
            conn.send_msg(frame_id, 2, struct.pack("<iiii", 0, 0, width, height))
            # frame.capture() op=3
            conn.send_msg(frame_id, 3)

            frame_events = conn.read_events(
                lambda oid, op, _p: oid == frame_id and op in (3, 4),
                timeout=timeout,
            )

            transform = 0
            failed_reason: Optional[int] = None
            new_shm_formats: List[int] = []

            for oid, op, payload in frame_events:
                if oid == sess_id:
                    if op == 0 and len(payload) >= 8:
                        width, height = struct.unpack_from("<II", payload, 0)
                    elif op == 1 and len(payload) >= 4:
                        (nf,) = struct.unpack_from("<I", payload, 0)
                        new_shm_formats.append(nf)
                    elif op == 5:
                        stopped = True
                elif oid == frame_id:
                    if op == 0 and len(payload) >= 4:  # transform
                        (transform,) = struct.unpack_from("<I", payload, 0)
                    elif op == 4 and len(payload) >= 4:  # failed
                        (failed_reason,) = struct.unpack_from("<I", payload, 0)

            if new_shm_formats:
                shm_formats = new_shm_formats

            if failed_reason is not None:
                if failed_reason == 1 and not stopped and width > 0 and height > 0:
                    # buffer_constraints changed (e.g. fractional scale); retry with updated size
                    continue
                raise RuntimeError(f"ext_image_copy_capture_frame_v1 failed with reason={failed_reason}")

            mm = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ)
            img = decode_shm_buffer(mm, width, height, stride, fmt, transform=transform)
            return img, {
                "physical_width": img.width,
                "physical_height": img.height,
                "shm_format": fmt,
                "transform": transform,
            }
        finally:
            if mm is not None:
                try:
                    mm.close()
                except Exception:
                    pass
            try:
                os.close(fd)
            except OSError:
                pass
            for obj_id, destroy_op in ((frame_id, 0), (buf_id, 0), (pool_id, 1)):
                if obj_id is not None:
                    try:
                        conn.send_msg(obj_id, destroy_op)
                    except Exception:
                        pass

    raise RuntimeError("Exceeded retries while negotiating ext_image_copy_capture_v1 buffer constraints")


def _match_ext_toplevel(
    handles: Dict[int, Dict[str, Any]],
    target: str | int,
    resolved_app_id: Optional[str] = None,
    resolved_title: Optional[str] = None,
) -> Optional[Tuple[int, Dict[str, Any]]]:
    """Match an ext_foreign_toplevel_handle_v1 by identifier, app_id, or title."""
    target_str = str(target).strip()
    target_low = target_str.lower()

    # 1. Exact ext identifier match
    for hid, info in handles.items():
        if info.get("identifier") == target_str:
            return hid, info

    # 2. If Treeland v3 numeric identifier resolved to app_id/title, match both first
    if resolved_app_id is not None or resolved_title is not None:
        for hid, info in handles.items():
            if info.get("app_id") == resolved_app_id and info.get("title") == resolved_title:
                return hid, info

    if not target_low:
        return None

    # 3. Exact app_id
    for hid, info in handles.items():
        if (info.get("app_id") or "").lower() == target_low:
            return hid, info

    # 4. Exact title
    for hid, info in handles.items():
        if (info.get("title") or "").lower() == target_low:
            return hid, info

    # 5. Substring match
    for hid, info in handles.items():
        if target_low in (info.get("app_id") or "").lower() or target_low in (info.get("title") or "").lower():
            return hid, info

    return None


def capture_window_image(
    window: str | int,
    include_cursor: bool = False,
    timeout: float = 3.0,
    socket_path: Optional[str] = None,
) -> Tuple[Image.Image, Dict[str, Any]]:
    """Capture a single window in the background using ext-image-copy-capture-v1."""
    resolved_app_id: Optional[str] = None
    resolved_title: Optional[str] = None
    if isinstance(window, int) or (isinstance(window, str) and window.strip().isdigit()):
        try:
            target_ident = int(window)
            for w in list_toplevels(socket_path=socket_path):
                if w.get("identifier") == target_ident:
                    resolved_app_id = w.get("app_id")
                    resolved_title = w.get("title")
                    break
        except Exception:
            pass

    with WaylandConnection(socket_path=socket_path, timeout=timeout) as conn:
        list_id = conn.bind("ext_foreign_toplevel_list_v1", max_version=1)
        src_mgr_id = conn.bind("ext_foreign_toplevel_image_capture_source_manager_v1", max_version=1)
        cap_mgr_id = conn.bind("ext_image_copy_capture_manager_v1", max_version=1)
        shm_id = conn.bind("wl_shm", max_version=1)

        if None in (list_id, src_mgr_id, cap_mgr_id, shm_id):
            raise RuntimeError("Required ext-image-copy-capture-v1 / ext-foreign-toplevel protocols are not available")

        events = conn.roundtrip(timeout=timeout)
        handles: Dict[int, Dict[str, Any]] = {}
        for oid, op, payload in events:
            if oid == list_id and op == 0 and len(payload) >= 4:
                (hid,) = struct.unpack_from("<I", payload, 0)
                handles[hid] = {"title": "", "app_id": "", "identifier": "", "closed": False}
            elif oid in handles:
                h = handles[oid]
                if op == 0:
                    h["closed"] = True
                elif op == 2:
                    h["title"], _ = unpack_string(payload, 0)
                elif op == 3:
                    h["app_id"], _ = unpack_string(payload, 0)
                elif op == 4:
                    h["identifier"], _ = unpack_string(payload, 0)

        active_handles = {hid: h for hid, h in handles.items() if not h["closed"]}
        matched = _match_ext_toplevel(active_handles, window, resolved_app_id, resolved_title)
        if matched is None:
            raise RuntimeError(f"Window '{window}' not found on Wayland toplevel list")

        target_hid, target_info = matched
        src_id = conn.alloc_id()
        # ext_foreign_toplevel_image_capture_source_manager_v1.create_source(source, toplevel_handle) op=0
        conn.send_msg(src_mgr_id, 0, struct.pack("<II", src_id, target_hid))

        sess_id = conn.alloc_id()
        options = 1 if include_cursor else 0
        # ext_image_copy_capture_manager_v1.create_session(session, source, options) op=0
        conn.send_msg(cap_mgr_id, 0, struct.pack("<III", sess_id, src_id, options))

        try:
            img, meta = _capture_from_session(conn, shm_id, sess_id, timeout=timeout)
        finally:
            try:
                conn.send_msg(sess_id, 1)  # ext_image_copy_capture_session_v1.destroy op=1
                conn.send_msg(src_id, 0)   # ext_image_capture_source_v1.destroy op=0
            except Exception:
                pass

        meta.update({
            "capture_backend": "ext_image_copy_capture_v1",
            "window_app_id": target_info.get("app_id", ""),
            "window_title": target_info.get("title", ""),
            "window_identifier": target_info.get("identifier", ""),
        })
        return img, meta


def capture_output_image(
    output_name: Optional[str] = None,
    include_cursor: bool = False,
    timeout: float = 3.0,
    socket_path: Optional[str] = None,
) -> Tuple[Image.Image, Dict[str, Any]]:
    """Capture a specific (or primary) Wayland output using ext-image-copy-capture-v1."""
    with WaylandConnection(socket_path=socket_path, timeout=timeout) as conn:
        globals_map = conn.get_globals()
        wl_outputs = globals_map.get("wl_output", [])
        if not wl_outputs:
            raise RuntimeError("No wl_output globals available")

        src_mgr_id = conn.bind("ext_output_image_capture_source_manager_v1", max_version=1)
        cap_mgr_id = conn.bind("ext_image_copy_capture_manager_v1", max_version=1)
        shm_id = conn.bind("wl_shm", max_version=1)
        if None in (src_mgr_id, cap_mgr_id, shm_id):
            raise RuntimeError("Required ext-output-image-capture protocols are not available")

        xdg_mgr_id = conn.bind("zxdg_output_manager_v1", max_version=3)
        out_names: Dict[int, str] = {}
        xdg_to_out: Dict[int, int] = {}

        for idx in range(len(wl_outputs)):
            out_id = conn.bind("wl_output", max_version=4, index=idx)
            if out_id is None:
                continue
            out_names[out_id] = f"output-{idx}"
            if xdg_mgr_id is not None:
                xdg_id = conn.alloc_id()
                conn.send_msg(xdg_mgr_id, 1, struct.pack("<II", xdg_id, out_id))
                xdg_to_out[xdg_id] = out_id

        events = conn.roundtrip(timeout=timeout)
        for oid, op, payload in events:
            if oid in out_names and op == 4:
                name, _ = unpack_string(payload, 0)
                if name:
                    out_names[oid] = name
            elif oid in xdg_to_out and op == 3:
                name, _ = unpack_string(payload, 0)
                if name:
                    out_names[xdg_to_out[oid]] = name

        target_out_id: Optional[int] = None
        if output_name:
            low = output_name.strip().lower()
            for oid, name in out_names.items():
                if name.lower() == low or low in name.lower():
                    target_out_id = oid
                    break
            if target_out_id is None:
                raise RuntimeError(f"Output '{output_name}' not found (available: {list(out_names.values())})")
        else:
            target_out_id = next(iter(out_names))

        src_id = conn.alloc_id()
        # ext_output_image_capture_source_manager_v1.create_source(source, output) op=0
        conn.send_msg(src_mgr_id, 0, struct.pack("<II", src_id, target_out_id))

        sess_id = conn.alloc_id()
        options = 1 if include_cursor else 0
        conn.send_msg(cap_mgr_id, 0, struct.pack("<III", sess_id, src_id, options))

        try:
            img, meta = _capture_from_session(conn, shm_id, sess_id, timeout=timeout)
        finally:
            try:
                conn.send_msg(sess_id, 1)
                conn.send_msg(src_id, 0)
            except Exception:
                pass

        meta.update({
            "capture_backend": "ext_image_copy_capture_v1",
            "output_name": out_names.get(target_out_id, ""),
        })
        return img, meta
