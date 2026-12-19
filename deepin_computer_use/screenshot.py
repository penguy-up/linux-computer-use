"""Screenshot capture engine for Deepin OS V25 (Treeland Wayland)."""

from __future__ import annotations

import base64
import io
import os
import re
import subprocess
import tempfile
import time
from typing import Any, Dict, Optional, Tuple

from PIL import Image

from .config import (
    DEFAULT_JPEG_QUALITY,
    DEFAULT_MAX_HEIGHT,
    DEFAULT_MAX_WIDTH,
    DEFAULT_SCREENSHOT_FORMAT,
    GRIM_BIN,
    MAX_PAYLOAD_BYTES,
    WLRCTL_BIN,
    wayland_env,
)
from .atspi import find_window_bounds
from .wayland.capture import capture_output_image, capture_window_image, is_window_copy_capture_safe
from .wayland.outputs import get_desktop_geometry, get_displays

# Global screen size cache to avoid expensive full-screen captures
_screen_size_cache: Optional[Tuple[int, int]] = None

# Last full-screen / crop screenshot coordinate mapping (image px -> logical px)
_last_screenshot_mapping: Optional[Dict[str, Any]] = None


def get_last_screenshot_mapping() -> Optional[Dict[str, Any]]:
    """Return the coordinate mapping from the most recent desktop screenshot."""
    return dict(_last_screenshot_mapping) if _last_screenshot_mapping is not None else None


def map_image_to_logical(x: int, y: int) -> Tuple[int, int]:
    """Map image pixel coordinates from the last screenshot to logical desktop coordinates."""
    if not _last_screenshot_mapping:
        return int(x), int(y)
    scale_x = float(_last_screenshot_mapping.get("scale_x", 1.0))
    scale_y = float(_last_screenshot_mapping.get("scale_y", 1.0))
    offset_x = float(_last_screenshot_mapping.get("offset_x", 0.0))
    offset_y = float(_last_screenshot_mapping.get("offset_y", 0.0))
    return int(round(offset_x + x * scale_x)), int(round(offset_y + y * scale_y))


def get_screen_size(
    force_refresh: bool = False,
    socket_path: Optional[str] = None,
) -> Tuple[int, int]:
    """Get logical desktop dimensions using Wayland output geometry, wlrctl, or grim."""
    global _screen_size_cache
    if socket_path is None and _screen_size_cache is not None and not force_refresh:
        return _screen_size_cache

    # 1. Native Wayland wl_output + zxdg_output_manager_v1 (supports multi-monitor & HiDPI)
    try:
        displays = get_displays(socket_path=socket_path) if socket_path else get_displays()
        if displays:
            geom = get_desktop_geometry(displays)
            size = (geom["logical_width"], geom["logical_height"])
            if socket_path is None:
                _screen_size_cache = size
            return size
    except Exception:
        pass

    env = wayland_env(socket_path=socket_path) if socket_path else wayland_env()

    # 2. Fast probe: wlrctl output list (0 disk I/O, sub-10ms)
    wlrctl = WLRCTL_BIN or "wlrctl"
    try:
        res = subprocess.run([wlrctl, "output", "list"], env=env, capture_output=True, text=True, timeout=2)
        if res.returncode == 0 and res.stdout:
            for line in res.stdout.splitlines():
                m = re.search(r"\((\d+)x(\d+)", line)
                if m:
                    size = (int(m.group(1)), int(m.group(2)))
                    if socket_path is None:
                        _screen_size_cache = size
                    return size
    except Exception:
        pass

    # 3. Probe using grim stdout pipe (zero disk I/O)
    try:
        cmd = [GRIM_BIN or "grim", "-"]
        res = subprocess.run(cmd, env=env, capture_output=True, timeout=4)
        if res.returncode == 0 and res.stdout:
            with Image.open(io.BytesIO(res.stdout)) as img:
                w, h = img.size
            if socket_path is None:
                _screen_size_cache = (w, h)
            return (w, h)
    except Exception:
        pass

    # 4. Fallback standard resolution
    if socket_path is None:
        _screen_size_cache = (1920, 1080)
        return _screen_size_cache
    return (1920, 1080)


def capture_screenshot_raw(
    geometry: Optional[str] = None,
    include_cursor: bool = False,
    output_format: str = "png",
    quality: int = DEFAULT_JPEG_QUALITY,
    socket_path: Optional[str] = None,
) -> Tuple[bytes, str, int, int]:
    """Capture raw screenshot bytes via native ext_image_copy_capture_v1, grim stdout pipe, or DDE fallback.

    Returns: (image_bytes, mime_type, original_width, original_height)
    """
    global _screen_size_cache
    env = wayland_env(socket_path=socket_path) if socket_path else wayland_env()

    grim = GRIM_BIN or "grim"
    is_jpeg = output_format.lower() in ("jpeg", "jpg")
    suffix = ".jpg" if is_jpeg else ".png"
    mime_type = "image/jpeg" if is_jpeg else "image/png"

    # 0. Prefer native Wayland ext_image_copy_capture_v1 when capturing the full output
    if geometry is None:
        try:
            native_res = capture_output_image(include_cursor=include_cursor, socket_path=socket_path)
            img = native_res[0] if isinstance(native_res, tuple) else native_res
            w, h = img.size
            buf = io.BytesIO()
            if is_jpeg:
                img.convert("RGB").save(buf, format="JPEG", quality=quality)
            else:
                img.save(buf, format="PNG")
            if socket_path is None:
                _screen_size_cache = (w, h)
            return buf.getvalue(), mime_type, w, h
        except Exception:
            pass

    # 1. Try grim '-' stdout pipe first (zero disk I/O)
    try:
        cmd = [grim]
        if include_cursor:
            cmd.append("-c")
        if geometry:
            cmd.extend(["-g", geometry])
        if is_jpeg:
            cmd.extend(["-t", "jpeg", "-q", str(quality)])
        else:
            cmd.extend(["-t", "png"])
        cmd.append("-")

        res = subprocess.run(cmd, env=env, capture_output=True, timeout=5)
        if res.returncode == 0 and res.stdout:
            data = res.stdout
            with Image.open(io.BytesIO(data)) as img:
                w, h = img.size
            if geometry is None and socket_path is None:
                _screen_size_cache = (w, h)
            return data, mime_type, w, h
    except Exception:
        pass

    if socket_path is not None:
        raise RuntimeError(f"Failed to capture screenshot on isolated socket '{socket_path}' using grim")

    # 2. Fallback: Deepin Screen Recorder CLI (requires file path)
    temp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
            temp_path = tf.name
        dsr_cmd = ["deepin-screen-recorder", "-f", "-s", temp_path, "-n"]
        subprocess.run(dsr_cmd, env=env, capture_output=True, timeout=8)
        if os.path.exists(temp_path) and os.path.getsize(temp_path) > 0:
            with Image.open(temp_path) as img:
                w, h = img.size
            with open(temp_path, "rb") as f:
                data = f.read()
            if geometry is None and socket_path is None:
                _screen_size_cache = (w, h)
            return data, mime_type, w, h
    except Exception:
        pass
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass

    raise RuntimeError("Failed to capture screenshot using grim and deepin-screen-recorder")


def capture_screenshot(
    max_width: Optional[int] = DEFAULT_MAX_WIDTH,
    max_height: Optional[int] = DEFAULT_MAX_HEIGHT,
    scale: Optional[float] = None,
    output_format: str = DEFAULT_SCREENSHOT_FORMAT,
    quality: int = DEFAULT_JPEG_QUALITY,
    crop_rect: Optional[Dict[str, int]] = None,
    include_cursor: bool = False,
    max_bytes: int = MAX_PAYLOAD_BYTES,
    window: Optional[str] = None,
    output: Optional[str] = None,
    align_logical: bool = True,
    allow_unsafe_capture: bool = False,
    som: bool = False,
    som_sources: str = "auto",
    socket_path: Optional[str] = None,
    encode_image: bool = True,
) -> Dict[str, Any]:
    """Capture, process, downscale/compress, and encode screenshot as MCP payload.

    Supports:
    - Background per-window capture via `window` (ext-image-copy-capture-v1)
    - Specific monitor capture via `output` (ext-image-copy-capture-v1)
    - Zero-disk full-screen or `crop_rect` capture via `grim -`
    - Aligning full-screen output size to logical desktop coordinates (`align_logical=True`)
    """
    global _last_screenshot_mapping
    extra_meta: Dict[str, Any] = {}
    img: Optional[Image.Image] = None
    raw_bytes_len = 0
    logical_w: Optional[int] = None
    logical_h: Optional[int] = None
    origin_x = 0
    origin_y = 0

    if window is not None and str(window).strip():
        safe, safe_reason = is_window_copy_capture_safe()
        fallback_reason: Optional[str] = None
        if safe or allow_unsafe_capture:
            try:
                img, wmeta = (
                    capture_window_image(window, include_cursor=include_cursor, socket_path=socket_path)
                    if socket_path
                    else capture_window_image(window, include_cursor=include_cursor)
                )
                raw_bytes_len = img.width * img.height * (4 if img.mode == "RGBA" else 3)
                extra_meta.update({
                    "capture_backend": wmeta.get("capture_backend", "ext_image_copy_capture_v1"),
                    "window_app_id": wmeta.get("window_app_id", ""),
                    "window_title": wmeta.get("window_title", ""),
                    "window_identifier": wmeta.get("window_identifier", ""),
                })
                if wmeta.get("buffer_type"):
                    extra_meta["buffer_type"] = wmeta["buffer_type"]
            except Exception as exc:
                img = None
                fallback_reason = str(exc)
        else:
            img = None
            fallback_reason = safe_reason

        if img is None:
            raw_bytes, _mime, _orig_w, _orig_h = (
                capture_screenshot_raw(
                    geometry=None,
                    include_cursor=include_cursor,
                    output_format="png",
                    quality=quality,
                    socket_path=socket_path,
                )
                if socket_path
                else capture_screenshot_raw(
                    geometry=None,
                    include_cursor=include_cursor,
                    output_format="png",
                    quality=quality,
                )
            )
            full_img = Image.open(io.BytesIO(raw_bytes))
            raw_bytes_len = len(raw_bytes)
            display_scale = 1.0
            geom_origin_x = 0
            geom_origin_y = 0
            geom_logical_w: Optional[int] = None
            geom_logical_h: Optional[int] = None
            try:
                displays = get_displays(socket_path=socket_path) if socket_path else get_displays()
                if displays:
                    geom = get_desktop_geometry(displays)
                    display_scale = float(geom.get("primary_scale") or 1.0)
                    geom_origin_x = int(geom.get("origin_x", 0))
                    geom_origin_y = int(geom.get("origin_y", 0))
                    geom_logical_w = int(geom["logical_width"])
                    geom_logical_h = int(geom["logical_height"])
            except Exception:
                pass

            win_info = find_window_bounds(str(window))
            bounds = win_info.get("bounds") if win_info else None
            if bounds and bounds.get("width", 0) > 0 and bounds.get("height", 0) > 0:
                bx = int(bounds["x"])
                by = int(bounds["y"])
                bw = int(bounds["width"])
                bh = int(bounds["height"])
                x0 = max(0, min(full_img.width - 1, bx))
                y0 = max(0, min(full_img.height - 1, by))
                x1 = max(x0 + 1, min(full_img.width, bx + bw))
                y1 = max(y0 + 1, min(full_img.height, by + bh))
                img = full_img.crop((x0, y0, x1, y1))
                origin_x = int(round(x0 / display_scale))
                origin_y = int(round(y0 / display_scale))
                logical_w = max(1, int(round((x1 - x0) / display_scale)))
                logical_h = max(1, int(round((y1 - y0) / display_scale)))
                extra_meta.update({
                    "capture_backend": "grim_window_crop",
                    "window_app_id": win_info.get("app_name", ""),
                    "window_title": win_info.get("window_title", ""),
                    "fallback_reason": fallback_reason,
                })
            else:
                img = full_img
                origin_x = geom_origin_x
                origin_y = geom_origin_y
                logical_w = geom_logical_w
                logical_h = geom_logical_h
                extra_meta.update({
                    "capture_backend": "grim_pipe_fallback",
                    "fallback_reason": fallback_reason,
                })

        if crop_rect:
            cx = max(0, int(crop_rect.get("x", 0)))
            cy = max(0, int(crop_rect.get("y", 0)))
            cw = max(1, int(crop_rect.get("width", img.width)))
            ch = max(1, int(crop_rect.get("height", img.height)))
            img = img.crop((cx, cy, min(img.width, cx + cw), min(img.height, cy + ch)))
    elif output is not None and str(output).strip():
        try:
            img, ometa = (
                capture_output_image(output_name=output, include_cursor=include_cursor, timeout=1.5, socket_path=socket_path)
                if socket_path
                else capture_output_image(output_name=output, include_cursor=include_cursor, timeout=1.5)
            )
            raw_bytes_len = img.width * img.height * (4 if img.mode == "RGBA" else 3)
            extra_meta.update({
                "capture_backend": ometa.get("capture_backend", "ext_image_copy_capture_v1"),
                "output_name": ometa.get("output_name", output),
            })
        except Exception:
            img = None
            raw_bytes, _mime, _orig_w, _orig_h = (
                capture_screenshot_raw(
                    geometry=None,
                    include_cursor=include_cursor,
                    output_format="png",
                    quality=quality,
                    socket_path=socket_path,
                )
                if socket_path
                else capture_screenshot_raw(
                    geometry=None,
                    include_cursor=include_cursor,
                    output_format="png",
                    quality=quality,
                )
            )
            raw_bytes_len = len(raw_bytes)
            img = Image.open(io.BytesIO(raw_bytes))
            extra_meta.update({"capture_backend": "grim_pipe", "output_name": output})
        if crop_rect:
            cx = max(0, int(crop_rect.get("x", 0)))
            cy = max(0, int(crop_rect.get("y", 0)))
            cw = max(1, int(crop_rect.get("width", img.width)))
            ch = max(1, int(crop_rect.get("height", img.height)))
            img = img.crop((cx, cy, min(img.width, cx + cw), min(img.height, cy + ch)))
    else:
        displays = []
        if crop_rect is None:
            try:
                displays = get_displays(socket_path=socket_path) if socket_path else get_displays()
            except Exception:
                displays = []

        if crop_rect is None and len(displays) == 1:
            try:
                img, ometa = (
                    capture_output_image(
                        output_name=displays[0].get("name") or None,
                        include_cursor=include_cursor,
                        timeout=1.5,
                        socket_path=socket_path,
                    )
                    if socket_path
                    else capture_output_image(
                        output_name=displays[0].get("name") or None,
                        include_cursor=include_cursor,
                        timeout=1.5,
                    )
                )
                raw_bytes_len = img.width * img.height * (4 if img.mode == "RGBA" else 3)
                extra_meta["capture_backend"] = ometa.get("capture_backend", "ext_image_copy_capture_v1")
                if ometa.get("output_name"):
                    extra_meta["output_name"] = ometa["output_name"]
                if ometa.get("buffer_type"):
                    extra_meta["buffer_type"] = ometa["buffer_type"]
            except Exception:
                img = None

        if img is None:
            geometry = None
            if crop_rect:
                cx = crop_rect.get("x", 0)
                cy = crop_rect.get("y", 0)
                cw = crop_rect.get("width", 100)
                ch = crop_rect.get("height", 100)
                geometry = f"{cx},{cy} {cw}x{ch}"

            raw_bytes, _mime, _orig_w, _orig_h = (
                capture_screenshot_raw(
                    geometry=geometry,
                    include_cursor=include_cursor,
                    output_format="png",
                    quality=quality,
                    socket_path=socket_path,
                )
                if socket_path
                else capture_screenshot_raw(
                    geometry=geometry,
                    include_cursor=include_cursor,
                    output_format="png",
                    quality=quality,
                )
            )
            raw_bytes_len = len(raw_bytes)
            img = Image.open(io.BytesIO(raw_bytes))
            extra_meta["capture_backend"] = "grim_pipe"

        if crop_rect is None:
            try:
                if not displays:
                    displays = get_displays(socket_path=socket_path) if socket_path else get_displays()
                if displays:
                    geom = get_desktop_geometry(displays)
                    logical_w = int(geom["logical_width"])
                    logical_h = int(geom["logical_height"])
                    origin_x = int(geom.get("origin_x", 0))
                    origin_y = int(geom.get("origin_y", 0))
                    extra_meta.update({
                        "logical_width": logical_w,
                        "logical_height": logical_h,
                        "display_scale": geom["primary_scale"],
                    })
            except Exception:
                pass

    coord_w, coord_h = img.size

    # Calculate target dimensions
    target_w = coord_w
    target_h = coord_h

    if (
        align_logical
        and window is None
        and output is None
        and crop_rect is None
        and scale is None
        and logical_w is not None
        and logical_h is not None
        and logical_w > 0
        and logical_h > 0
    ):
        target_w = logical_w
        target_h = logical_h
    elif scale is not None and scale > 0:
        target_w = max(1, int(round(coord_w * scale)))
        target_h = max(1, int(round(coord_h * scale)))

    if max_width is not None and target_w > max_width:
        ratio = max_width / float(target_w)
        target_w = max_width
        target_h = max(1, int(round(target_h * ratio)))

    if max_height is not None and target_h > max_height:
        ratio = max_height / float(target_h)
        target_h = max_height
        target_w = max(1, int(round(target_w * ratio)))

    is_resized = (target_w != coord_w) or (target_h != coord_h)
    if is_resized:
        img = img.resize((target_w, target_h), Image.Resampling.LANCZOS)

    is_window_fallback = extra_meta.get("capture_backend") in ("grim_window_crop", "grim_pipe_fallback")
    offset_x = int(crop_rect.get("x", 0)) if crop_rect else origin_x
    offset_y = int(crop_rect.get("y", 0)) if crop_rect else origin_y
    som_click_mark_supported = True
    som_coord_space = "logical"
    if window is not None and not is_window_fallback:
        logical_scale_x = 1.0
        logical_scale_y = 1.0
        if som:
            som_click_mark_supported = False
            som_coord_space = "window_local"
            if socket_path is None and crop_rect is None:
                try:
                    win_info = find_window_bounds(str(window))
                    bounds = win_info.get("bounds") if win_info else None
                    if bounds and bounds.get("width", 0) > 0 and bounds.get("height", 0) > 0:
                        d_scale = float(extra_meta.get("display_scale") or 1.0)
                        if d_scale <= 0:
                            d_scale = 1.0
                        if d_scale == 1.0:
                            try:
                                displays = get_displays()
                                if displays:
                                    d_scale = float(get_desktop_geometry(displays).get("primary_scale") or 1.0)
                            except Exception:
                                pass
                        extra_meta["display_scale"] = d_scale
                        offset_x = int(round(float(bounds["x"]) / d_scale))
                        offset_y = int(round(float(bounds["y"]) / d_scale))
                        if target_w > 0 and target_h > 0:
                            logical_scale_x = round((float(bounds["width"]) / d_scale) / float(target_w), 6)
                            logical_scale_y = round((float(bounds["height"]) / d_scale) / float(target_h), 6)
                        som_click_mark_supported = True
                        som_coord_space = "logical"
                except Exception:
                    pass
    elif logical_w is not None and logical_h is not None and logical_w > 0 and logical_h > 0 and target_w > 0 and target_h > 0:
        logical_scale_x = round(logical_w / float(target_w), 6)
        logical_scale_y = round(logical_h / float(target_h), 6)
    else:
        logical_scale_x = round(coord_w / float(target_w), 6) if target_w > 0 else 1.0
        logical_scale_y = round(coord_h / float(target_h), 6) if target_h > 0 else 1.0

    if som:
        try:
            from .vision.som import annotate_som_image, collect_som_marks

            som_mapping = {
                "scale_x": logical_scale_x,
                "scale_y": logical_scale_y,
                "offset_x": offset_x,
                "offset_y": offset_y,
                "display_scale": extra_meta.get("display_scale", 1.0),
            }
            src_mode = (som_sources or "auto").strip().lower()
            marks = collect_som_marks(
                img,
                som_mapping,
                include_atspi=(src_mode in ("auto", "both", "all", "atspi")),
                include_ocr=(src_mode in ("auto", "both", "all", "ocr")),
                app_name=(extra_meta.get("window_app_id") or str(window)) if window is not None else None,
                auto_ocr_threshold=8 if src_mode == "auto" else None,
                include_grounding=(src_mode in ("all", "grounding")),
                click_mark_supported=som_click_mark_supported,
                coordinate_space=som_coord_space,
            )
            img = annotate_som_image(img, marks)
            extra_meta["click_mark_supported"] = som_click_mark_supported
            extra_meta["som_marks"] = [
                {
                    "id": m["id"],
                    "source": m["source"],
                    "label": m["label"],
                    "role": m["role"],
                    "x": m["logical_center_x"],
                    "y": m["logical_center_y"],
                    "click_mark_supported": m.get("click_mark_supported", som_click_mark_supported),
                    "coordinate_space": m.get("coordinate_space", som_coord_space),
                }
                for m in marks
            ]
        except Exception as som_exc:
            extra_meta["som_error"] = str(som_exc)

    # Determine encoding format
    fmt = output_format.lower()
    if fmt in ("jpg", "jpeg"):
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        target_mime = "image/jpeg"
        save_format = "JPEG"
    else:
        target_mime = "image/png"
        save_format = "PNG"

    current_quality = quality
    if not encode_image:
        save_format = "PNG"
        target_mime = "image/png"
        final_bytes = b""
        b64_data = ""
        extra_meta["pil_image"] = img
    else:
        # Encode with byte-size bound enforcement
        buf = io.BytesIO()
        if save_format == "JPEG":
            img.save(buf, format="JPEG", quality=current_quality, optimize=True)
        else:
            if img.mode not in ("RGB", "RGBA", "L", "LA"):
                img = img.convert("RGB")
            img.save(buf, format="PNG", optimize=True)

        while buf.tell() > max_bytes and save_format == "JPEG" and current_quality > 30:
            current_quality -= 10
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=current_quality, optimize=True)

        if buf.tell() > max_bytes and save_format == "PNG":
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            buf = io.BytesIO()
            save_format = "JPEG"
            target_mime = "image/jpeg"
            current_quality = 70
            img.save(buf, format="JPEG", quality=current_quality, optimize=True)

        final_bytes = buf.getvalue()
        b64_data = base64.b64encode(final_bytes).decode("ascii")
    effective_scale = (target_w / float(coord_w)) if coord_w > 0 else 1.0

    coordinates_match_logical = (
        (window is None or is_window_fallback)
        and offset_x == 0
        and offset_y == 0
        and abs(logical_scale_x - 1.0) < 1e-4
        and abs(logical_scale_y - 1.0) < 1e-4
    )

    if window is None or is_window_fallback:
        _last_screenshot_mapping = {
            "image_width": target_w,
            "image_height": target_h,
            "logical_width": logical_w or coord_w,
            "logical_height": logical_h or coord_h,
            "scale_x": logical_scale_x,
            "scale_y": logical_scale_y,
            "offset_x": offset_x,
            "offset_y": offset_y,
        }

    result = {
        "mime_type": target_mime,
        "data_url": f"data:{target_mime};base64,{b64_data}",
        "base64_data": b64_data,
        "width": target_w,
        "height": target_h,
        "coordinate_width": coord_w,
        "coordinate_height": coord_h,
        "scale": round(effective_scale, 4),
        "logical_scale_x": logical_scale_x,
        "logical_scale_y": logical_scale_y,
        "offset_x": offset_x,
        "offset_y": offset_y,
        "coordinates_match_logical": coordinates_match_logical,
        "resized": is_resized,
        "bytes": len(final_bytes),
        "original_bytes": raw_bytes_len,
        "format": save_format.lower(),
        "quality": current_quality if save_format == "JPEG" else None,
        "timestamp": time.time(),
    }
    result.update(extra_meta)
    return result


def wait_for_screen_change(
    timeout_ms: int = 5000,
    poll_interval_ms: int = 250,
    min_distance: int = 4,
    settle_ms: int = 0,
    window: Optional[str] = None,
    output: Optional[str] = None,
    crop_rect: Optional[Dict[str, int]] = None,
    socket_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Wait until screen/window/region visual dHash changes (and optionally settles)."""
    from .vision.ocr import compute_frame_dhash, hamming_distance

    timeout_clamped = max(0, min(int(timeout_ms), 60000))
    poll_clamped = max(50, min(int(poll_interval_ms), 5000))
    min_dist_clamped = max(1, min(int(min_distance), 64))
    settle_clamped = max(0, min(int(settle_ms), 10000))

    def _grab_dhash() -> int:
        res = capture_screenshot(
            max_width=640,
            max_height=360,
            output_format="jpeg",
            quality=60,
            include_cursor=False,
            window=window,
            output=output,
            crop_rect=crop_rect,
            **({"socket_path": socket_path} if socket_path else {}),
        )
        raw = base64.b64decode(res["base64_data"])
        with Image.open(io.BytesIO(raw)) as frame_img:
            return compute_frame_dhash(frame_img)

    global _last_screenshot_mapping
    prev_mapping = dict(_last_screenshot_mapping)

    t0 = time.monotonic()
    deadline = t0 + timeout_clamped / 1000.0
    changed = False
    settled = False
    peak_distance = 0
    frames_checked = 0

    try:
        base_hash = _grab_dhash()
        prev_hash = base_hash
        frames_checked = 1
        stable_since: Optional[float] = None

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(poll_clamped / 1000.0, remaining))

            cur_hash = _grab_dhash()
            frames_checked += 1
            now = time.monotonic()
            dist = hamming_distance(base_hash, cur_hash)
            peak_distance = max(peak_distance, dist)

            if not changed and dist >= min_dist_clamped:
                changed = True
                if settle_clamped <= 0:
                    settled = True
                    break
                stable_since = now
                prev_hash = cur_hash
                continue

            if changed and settle_clamped > 0:
                step_dist = hamming_distance(prev_hash, cur_hash)
                if step_dist < min_dist_clamped:
                    if stable_since is None:
                        stable_since = now
                    if (now - stable_since) * 1000.0 >= settle_clamped:
                        settled = True
                        break
                else:
                    stable_since = now
                prev_hash = cur_hash
    finally:
        _last_screenshot_mapping = prev_mapping

    return {
        "changed": changed,
        "settled": settled,
        "distance": peak_distance,
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
        "frames_checked": frames_checked,
    }
