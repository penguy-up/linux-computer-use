"""Native Wayland ext-image-copy-capture-v1 window and output capture."""

from __future__ import annotations

import ctypes
import glob
import mmap
import os
import re
import struct
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from .client import WaylandConnection, unpack_string
from .toplevels import list_toplevels

_treeland_version_cache: Optional[Tuple[int, int, int]] = None
_treeland_version_checked: bool = False


def parse_version_tuple(version_str: str) -> Optional[Tuple[int, int, int]]:
    """Parse a package version string (e.g. '0.12.2' or '1:0.12.4-1') into (major, minor, patch)."""
    s = (version_str or "").strip()
    if not s:
        return None
    if ":" in s:
        s = s.split(":", 1)[1]
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", s)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def get_treeland_version(force_refresh: bool = False) -> Optional[Tuple[int, int, int]]:
    """Query and cache the installed Treeland compositor version via dpkg-query."""
    global _treeland_version_cache, _treeland_version_checked
    if _treeland_version_checked and not force_refresh:
        return _treeland_version_cache

    _treeland_version_checked = True
    try:
        res = subprocess.run(
            ["dpkg-query", "-W", "-f=${Version}", "treeland"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if res.returncode == 0 and res.stdout:
            _treeland_version_cache = parse_version_tuple(res.stdout)
        else:
            _treeland_version_cache = None
    except Exception:
        _treeland_version_cache = None
    return _treeland_version_cache


def is_window_copy_capture_safe() -> Tuple[bool, str]:
    """Return whether ext-image-copy-capture-v1 window capture is safe on this Treeland version."""
    if os.environ.get("DEEPIN_CU_ALLOW_UNSAFE_WINDOW_CAPTURE", "").strip().lower() in ("1", "true", "yes"):
        return True, "overridden by DEEPIN_CU_ALLOW_UNSAFE_WINDOW_CAPTURE"

    ver = get_treeland_version()
    if ver is not None and ver < (0, 12, 4):
        return (
            False,
            f"Treeland {ver[0]}.{ver[1]}.{ver[2]} has a known ext-image-copy-capture-v1 compositor UAF crash (fixed after 0.12.3)",
        )
    return True, "ok"

# wl_shm / DRM fourcc formats
SHM_FORMAT_ARGB8888 = 0
SHM_FORMAT_XRGB8888 = 1
SHM_FORMAT_ABGR8888 = 0x34324241
SHM_FORMAT_XBGR8888 = 0x34324258

DRM_FORMAT_ARGB8888 = 0x34325241  # AR24
DRM_FORMAT_XRGB8888 = 0x34325258  # XR24
DRM_FORMAT_ABGR8888 = 0x34324241  # AB24
DRM_FORMAT_XBGR8888 = 0x34324258  # XB24

DRM_FORMAT_MOD_LINEAR = 0
DRM_FORMAT_MOD_INVALID = 0x00FFFFFFFFFFFFFF

_GBM_BO_USE_RENDERING = 1 << 2
_GBM_BO_USE_LINEAR = 1 << 4
_GBM_BO_TRANSFER_READ = 1 << 0

_libgbm_cache: Optional[ctypes.CDLL] = None
_libgbm_checked: bool = False

_PREFERRED_SHM_FORMATS = (
    SHM_FORMAT_ARGB8888,
    SHM_FORMAT_XRGB8888,
    SHM_FORMAT_ABGR8888,
    SHM_FORMAT_XBGR8888,
)

_PREFERRED_DRM_FORMATS = (
    DRM_FORMAT_ARGB8888,
    DRM_FORMAT_XRGB8888,
    DRM_FORMAT_ABGR8888,
    DRM_FORMAT_XBGR8888,
)

_SHM_FORMAT_MODES = {
    SHM_FORMAT_ARGB8888: ("RGBA", "BGRA"),
    SHM_FORMAT_XRGB8888: ("RGB", "BGRX"),
    DRM_FORMAT_ARGB8888: ("RGBA", "BGRA"),
    DRM_FORMAT_XRGB8888: ("RGB", "BGRX"),
    SHM_FORMAT_ABGR8888: ("RGBA", "RGBA"),
    SHM_FORMAT_XBGR8888: ("RGB", "RGBX"),
}


def _load_libgbm() -> Optional[ctypes.CDLL]:
    """Load and configure libgbm.so.1 ctypes bindings (cached)."""
    global _libgbm_cache, _libgbm_checked
    if _libgbm_checked:
        return _libgbm_cache
    _libgbm_checked = True
    try:
        gbm = ctypes.CDLL("libgbm.so.1")
        gbm.gbm_create_device.argtypes = [ctypes.c_int]
        gbm.gbm_create_device.restype = ctypes.c_void_p
        gbm.gbm_device_destroy.argtypes = [ctypes.c_void_p]
        gbm.gbm_device_destroy.restype = None
        gbm.gbm_bo_create.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
        ]
        gbm.gbm_bo_create.restype = ctypes.c_void_p
        gbm.gbm_bo_create_with_modifiers.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.c_uint,
        ]
        gbm.gbm_bo_create_with_modifiers.restype = ctypes.c_void_p
        gbm.gbm_bo_get_fd.argtypes = [ctypes.c_void_p]
        gbm.gbm_bo_get_fd.restype = ctypes.c_int
        gbm.gbm_bo_get_stride.argtypes = [ctypes.c_void_p]
        gbm.gbm_bo_get_stride.restype = ctypes.c_uint32
        gbm.gbm_bo_get_offset.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gbm.gbm_bo_get_offset.restype = ctypes.c_uint32
        gbm.gbm_bo_get_modifier.argtypes = [ctypes.c_void_p]
        gbm.gbm_bo_get_modifier.restype = ctypes.c_uint64
        gbm.gbm_bo_map.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        gbm.gbm_bo_map.restype = ctypes.c_void_p
        gbm.gbm_bo_unmap.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gbm.gbm_bo_unmap.restype = None
        gbm.gbm_bo_destroy.argtypes = [ctypes.c_void_p]
        gbm.gbm_bo_destroy.restype = None
        _libgbm_cache = gbm
    except Exception:
        _libgbm_cache = None
    return _libgbm_cache


def _resolve_drm_device_path(dev_t: Optional[int] = None) -> Optional[str]:
    """Find a readable/writable /dev/dri node matching dev_t, or the first render node."""
    candidates = sorted(glob.glob("/dev/dri/renderD*")) + sorted(glob.glob("/dev/dri/card*"))
    if dev_t is not None:
        for path in candidates:
            try:
                if os.stat(path).st_rdev == dev_t and os.access(path, os.R_OK | os.W_OK):
                    return path
            except OSError:
                continue
    for path in sorted(glob.glob("/dev/dri/renderD*")):
        if os.access(path, os.R_OK | os.W_OK):
            return path
    return None


def is_dmabuf_capture_available() -> Tuple[bool, str]:
    """Check whether libgbm and a writable DRM render node are available for DMA-BUF capture."""
    if _load_libgbm() is None:
        return False, "libgbm.so.1 not available"
    drm_path = _resolve_drm_device_path()
    if not drm_path:
        return False, "no readable/writable /dev/dri/renderD* node"
    return True, drm_path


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


def _pick_dmabuf_format(available: Dict[int, List[int]]) -> Tuple[int, List[int]]:
    """Select a supported DRM fourcc and preferred linear modifiers."""
    for fmt in _PREFERRED_DRM_FORMATS:
        if fmt not in available:
            continue
        mods = available[fmt]
        if DRM_FORMAT_MOD_LINEAR in mods:
            return fmt, [DRM_FORMAT_MOD_LINEAR]
        if not mods or DRM_FORMAT_MOD_INVALID in mods:
            return fmt, [DRM_FORMAT_MOD_LINEAR]
    raise RuntimeError(
        "No supported linear DMA-BUF format advertised: "
        + str({hex(k): [hex(m) for m in v] for k, v in available.items()})
    )


def _capture_from_session(
    conn: WaylandConnection,
    shm_id: Optional[int],
    sess_id: int,
    timeout: float = 3.0,
    dmabuf_id: Optional[int] = None,
) -> Tuple[Image.Image, Dict[str, Any]]:
    """Negotiate buffer constraints on an ext_image_copy_capture_session_v1 and capture 1 frame."""
    init_events = conn.read_events(
        lambda oid, op, _p: oid == sess_id and op in (4, 5),
        timeout=timeout,
    )

    width = 0
    height = 0
    shm_formats: List[int] = []
    dmabuf_device: Optional[int] = None
    dmabuf_formats: Dict[int, List[int]] = {}
    stopped = False

    def _parse_session_event(op: int, payload: bytes, target_dmabuf: Dict[int, List[int]]) -> None:
        nonlocal width, height, dmabuf_device, stopped
        if op == 0 and len(payload) >= 8:  # buffer_size
            width, height = struct.unpack_from("<II", payload, 0)
        elif op == 1 and len(payload) >= 4:  # shm_format
            (fmt,) = struct.unpack_from("<I", payload, 0)
            shm_formats.append(fmt)
        elif op == 2 and len(payload) >= 4:  # dmabuf_device(array)
            (arr_len,) = struct.unpack_from("<I", payload, 0)
            if arr_len >= 8 and len(payload) >= 12:
                (dmabuf_device,) = struct.unpack_from("<Q", payload, 4)
            elif arr_len >= 4 and len(payload) >= 8:
                (dmabuf_device,) = struct.unpack_from("<I", payload, 4)
        elif op == 3 and len(payload) >= 8:  # dmabuf_format(format, modifiers_array)
            fmt, arr_len = struct.unpack_from("<II", payload, 0)
            cnt = min(arr_len // 8, max(0, (len(payload) - 8) // 8))
            mods = list(struct.unpack_from(f"<{cnt}Q", payload, 8)) if cnt > 0 else []
            target_dmabuf[fmt] = mods
        elif op == 5:  # stopped
            stopped = True

    for oid, op, payload in init_events:
        if oid != sess_id:
            continue
        if op == 1 and len(payload) >= 4:
            (fmt,) = struct.unpack_from("<I", payload, 0)
            shm_formats.append(fmt)
        else:
            _parse_session_event(op, payload, dmabuf_formats)

    if stopped:
        raise RuntimeError("Capture session stopped before initial constraints")
    if width <= 0 or height <= 0 or (not shm_formats and not dmabuf_formats):
        raise RuntimeError(f"Invalid capture session constraints: {width}x{height}, formats={shm_formats}")

    for _attempt in range(3):
        if width <= 0 or height <= 0 or width > 32768 or height > 32768:
            raise RuntimeError(f"Capture buffer dimensions out of range: {width}x{height}")

        if shm_formats and shm_id is not None:
            fmt = _pick_shm_format(shm_formats)
            stride = width * 4
            size = stride * height
            if size <= 0 or size > 0x7FFFFFFF:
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
                ready_received = False
                new_shm_formats: List[int] = []
                new_dmabuf_formats: Dict[int, List[int]] = {}

                for oid, op, payload in frame_events:
                    if oid == sess_id:
                        if op == 1 and len(payload) >= 4:
                            (nf,) = struct.unpack_from("<I", payload, 0)
                            new_shm_formats.append(nf)
                        else:
                            _parse_session_event(op, payload, new_dmabuf_formats)
                    elif oid == frame_id:
                        if op == 0 and len(payload) >= 4:  # transform
                            (transform,) = struct.unpack_from("<I", payload, 0)
                        elif op == 3:  # ready
                            ready_received = True
                        elif op == 4 and len(payload) >= 4:  # failed
                            (failed_reason,) = struct.unpack_from("<I", payload, 0)

                if new_shm_formats:
                    shm_formats = new_shm_formats
                if new_dmabuf_formats:
                    dmabuf_formats = new_dmabuf_formats

                if failed_reason is not None:
                    if failed_reason == 1 and not stopped and width > 0 and height > 0:
                        # buffer_constraints changed (e.g. fractional scale); retry with updated size
                        continue
                    raise RuntimeError(f"ext_image_copy_capture_frame_v1 failed with reason={failed_reason}")

                if not ready_received:
                    raise RuntimeError(
                        "ext_image_copy_capture_frame_v1 ended before ready event (compositor disconnected or timed out)"
                    )

                mm = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ)
                img = decode_shm_buffer(mm, width, height, stride, fmt, transform=transform)
                return img, {
                    "physical_width": img.width,
                    "physical_height": img.height,
                    "shm_format": fmt,
                    "buffer_type": "shm",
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
        elif dmabuf_formats and dmabuf_id is not None:
            gbm = _load_libgbm()
            if gbm is None:
                raise RuntimeError("DMA-BUF capture requires libgbm.so.1")
            drm_path = _resolve_drm_device_path(dmabuf_device)
            if not drm_path:
                raise RuntimeError("No readable/writable /dev/dri/renderD* device available for DMA-BUF capture")

            fmt, pref_mods = _pick_dmabuf_format(dmabuf_formats)
            drm_fd: Optional[int] = None
            gbm_dev: Optional[int] = None
            bo: Optional[int] = None
            bo_fd: Optional[int] = None
            map_data = ctypes.c_void_p(None)
            mapped = False
            params_id: Optional[int] = None
            buf_id: Optional[int] = None
            frame_id: Optional[int] = None

            try:
                drm_fd = os.open(drm_path, os.O_RDWR | os.O_CLOEXEC)
                gbm_dev = gbm.gbm_create_device(drm_fd)
                if not gbm_dev:
                    raise RuntimeError(f"gbm_create_device failed on {drm_path}")

                mods_arr = (ctypes.c_uint64 * len(pref_mods))(*pref_mods)
                bo = gbm.gbm_bo_create_with_modifiers(gbm_dev, width, height, fmt, mods_arr, len(pref_mods))
                if not bo:
                    bo = gbm.gbm_bo_create(
                        gbm_dev,
                        width,
                        height,
                        fmt,
                        _GBM_BO_USE_RENDERING | _GBM_BO_USE_LINEAR,
                    )
                if not bo:
                    raise RuntimeError(f"Failed to allocate linear GBM BO ({width}x{height}, fmt=0x{fmt:x})")

                bo_fd = gbm.gbm_bo_get_fd(bo)
                if bo_fd < 0:
                    raise RuntimeError("gbm_bo_get_fd failed")
                stride = int(gbm.gbm_bo_get_stride(bo))
                offset = int(gbm.gbm_bo_get_offset(bo, 0))
                mod = int(gbm.gbm_bo_get_modifier(bo))

                params_id = conn.alloc_id()
                # zwp_linux_dmabuf_v1.create_params(params_id) op=1
                conn.send_msg(dmabuf_id, 1, struct.pack("<I", params_id))
                # zwp_linux_buffer_params_v1.add(fd, plane_idx, offset, stride, modifier_hi, modifier_lo) op=1
                conn.send_msg(
                    params_id,
                    1,
                    struct.pack("<IIIII", 0, offset, stride, (mod >> 32) & 0xFFFFFFFF, mod & 0xFFFFFFFF),
                    fds=[bo_fd],
                )
                buf_id = conn.alloc_id()
                # zwp_linux_buffer_params_v1.create_immed(buffer_id, width, height, format, flags) op=3
                conn.send_msg(params_id, 3, struct.pack("<IiiII", buf_id, width, height, fmt, 0))
                # zwp_linux_buffer_params_v1.destroy() op=0
                conn.send_msg(params_id, 0)
                params_id = None

                frame_id = conn.alloc_id()
                conn.send_msg(sess_id, 0, struct.pack("<I", frame_id))
                conn.send_msg(frame_id, 1, struct.pack("<I", buf_id))
                conn.send_msg(frame_id, 2, struct.pack("<iiii", 0, 0, width, height))
                conn.send_msg(frame_id, 3)

                frame_events = conn.read_events(
                    lambda oid, op, _p: oid == frame_id and op in (3, 4),
                    timeout=timeout,
                )

                transform = 0
                failed_reason: Optional[int] = None
                ready_received = False
                new_shm_formats = []
                new_dmabuf_formats = {}

                for oid, op, payload in frame_events:
                    if oid == sess_id:
                        if op == 1 and len(payload) >= 4:
                            (nf,) = struct.unpack_from("<I", payload, 0)
                            new_shm_formats.append(nf)
                        else:
                            _parse_session_event(op, payload, new_dmabuf_formats)
                    elif oid == frame_id:
                        if op == 0 and len(payload) >= 4:
                            (transform,) = struct.unpack_from("<I", payload, 0)
                        elif op == 3:
                            ready_received = True
                        elif op == 4 and len(payload) >= 4:
                            (failed_reason,) = struct.unpack_from("<I", payload, 0)

                if new_shm_formats:
                    shm_formats = new_shm_formats
                if new_dmabuf_formats:
                    dmabuf_formats = new_dmabuf_formats

                if failed_reason is not None:
                    if failed_reason == 1 and not stopped and width > 0 and height > 0:
                        continue
                    raise RuntimeError(f"ext_image_copy_capture_frame_v1 failed with reason={failed_reason}")

                if not ready_received:
                    raise RuntimeError(
                        "ext_image_copy_capture_frame_v1 ended before ready event (compositor disconnected or timed out)"
                    )

                map_stride = ctypes.c_uint32(0)
                ptr = gbm.gbm_bo_map(
                    bo,
                    0,
                    0,
                    width,
                    height,
                    _GBM_BO_TRANSFER_READ,
                    ctypes.byref(map_stride),
                    ctypes.byref(map_data),
                )
                if not ptr:
                    raise RuntimeError("gbm_bo_map failed")
                mapped = True

                raw = ctypes.string_at(ptr, map_stride.value * height)
                img = decode_shm_buffer(raw, width, height, map_stride.value, fmt, transform=transform)
                return img, {
                    "physical_width": img.width,
                    "physical_height": img.height,
                    "drm_format": fmt,
                    "buffer_type": "dmabuf",
                    "transform": transform,
                }
            finally:
                if mapped and bo is not None:
                    try:
                        gbm.gbm_bo_unmap(bo, map_data)
                    except Exception:
                        pass
                if bo_fd is not None and bo_fd >= 0:
                    try:
                        os.close(bo_fd)
                    except OSError:
                        pass
                if bo is not None:
                    try:
                        gbm.gbm_bo_destroy(bo)
                    except Exception:
                        pass
                if gbm_dev is not None:
                    try:
                        gbm.gbm_device_destroy(gbm_dev)
                    except Exception:
                        pass
                if drm_fd is not None and drm_fd >= 0:
                    try:
                        os.close(drm_fd)
                    except OSError:
                        pass
                for obj_id, destroy_op in ((frame_id, 0), (buf_id, 0), (params_id, 0)):
                    if obj_id is not None:
                        try:
                            conn.send_msg(obj_id, destroy_op)
                        except Exception:
                            pass
        else:
            raise RuntimeError("No compatible shm or dmabuf buffer manager available for capture session")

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
        dmabuf_id = conn.bind("zwp_linux_dmabuf_v1", max_version=4)

        if None in (list_id, src_mgr_id, cap_mgr_id) or (shm_id is None and dmabuf_id is None):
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
            img, meta = _capture_from_session(conn, shm_id, sess_id, timeout=timeout, dmabuf_id=dmabuf_id)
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
        dmabuf_id = conn.bind("zwp_linux_dmabuf_v1", max_version=4)
        if None in (src_mgr_id, cap_mgr_id) or (shm_id is None and dmabuf_id is None):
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
            img, meta = _capture_from_session(conn, shm_id, sess_id, timeout=timeout, dmabuf_id=dmabuf_id)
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
