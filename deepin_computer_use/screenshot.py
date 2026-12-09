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
from .wayland.capture import capture_output_image, capture_window_image
from .wayland.outputs import get_desktop_geometry, get_displays

# Global screen size cache to avoid expensive full-screen captures
_screen_size_cache: Optional[Tuple[int, int]] = None


def get_screen_size(force_refresh: bool = False) -> Tuple[int, int]:
    """Get logical desktop dimensions using Wayland output geometry, wlrctl, or grim."""
    global _screen_size_cache
    if _screen_size_cache is not None and not force_refresh:
        return _screen_size_cache

    # 1. Native Wayland wl_output + zxdg_output_manager_v1 (supports multi-monitor & HiDPI)
    try:
        displays = get_displays()
        if displays:
            geom = get_desktop_geometry(displays)
            _screen_size_cache = (geom["logical_width"], geom["logical_height"])
            return _screen_size_cache
    except Exception:
        pass

    env = wayland_env()

    # 2. Fast probe: wlrctl output list (0 disk I/O, sub-10ms)
    wlrctl = WLRCTL_BIN or "wlrctl"
    try:
        res = subprocess.run([wlrctl, "output", "list"], env=env, capture_output=True, text=True, timeout=2)
        if res.returncode == 0 and res.stdout:
            for line in res.stdout.splitlines():
                m = re.search(r"\((\d+)x(\d+)", line)
                if m:
                    _screen_size_cache = (int(m.group(1)), int(m.group(2)))
                    return _screen_size_cache
    except Exception:
        pass

    # 3. Probe using grim stdout pipe (zero disk I/O)
    try:
        cmd = [GRIM_BIN or "grim", "-"]
        res = subprocess.run(cmd, env=env, capture_output=True, timeout=4)
        if res.returncode == 0 and res.stdout:
            with Image.open(io.BytesIO(res.stdout)) as img:
                w, h = img.size
            _screen_size_cache = (w, h)
            return _screen_size_cache
    except Exception:
        pass

    # 4. Fallback standard resolution
    _screen_size_cache = (1920, 1080)
    return _screen_size_cache


def capture_screenshot_raw(
    geometry: Optional[str] = None,
    include_cursor: bool = False,
    output_format: str = "png",
    quality: int = DEFAULT_JPEG_QUALITY,
) -> Tuple[bytes, str, int, int]:
    """Capture raw screenshot bytes using grim stdout pipe (zero disk I/O) or DDE fallback.

    Returns: (image_bytes, mime_type, original_width, original_height)
    """
    global _screen_size_cache
    env = wayland_env()

    grim = GRIM_BIN or "grim"
    is_jpeg = output_format.lower() in ("jpeg", "jpg")
    suffix = ".jpg" if is_jpeg else ".png"
    mime_type = "image/jpeg" if is_jpeg else "image/png"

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
            if geometry is None:
                _screen_size_cache = (w, h)
            return data, mime_type, w, h
    except Exception:
        pass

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
            if geometry is None:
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
) -> Dict[str, Any]:
    """Capture, process, downscale/compress, and encode screenshot as MCP payload.

    Supports:
    - Background per-window capture via `window` (ext-image-copy-capture-v1)
    - Specific monitor capture via `output` (ext-image-copy-capture-v1)
    - Zero-disk full-screen or `crop_rect` capture via `grim -`
    """
    extra_meta: Dict[str, Any] = {}
    img: Optional[Image.Image] = None
    raw_bytes_len = 0

    if window is not None and str(window).strip():
        img, wmeta = capture_window_image(window, include_cursor=include_cursor)
        raw_bytes_len = img.width * img.height * (4 if img.mode == "RGBA" else 3)
        extra_meta.update({
            "capture_backend": wmeta.get("capture_backend", "ext_image_copy_capture_v1"),
            "window_app_id": wmeta.get("window_app_id", ""),
            "window_title": wmeta.get("window_title", ""),
            "window_identifier": wmeta.get("window_identifier", ""),
        })
        if crop_rect:
            cx = max(0, int(crop_rect.get("x", 0)))
            cy = max(0, int(crop_rect.get("y", 0)))
            cw = max(1, int(crop_rect.get("width", img.width)))
            ch = max(1, int(crop_rect.get("height", img.height)))
            img = img.crop((cx, cy, min(img.width, cx + cw), min(img.height, cy + ch)))
    elif output is not None and str(output).strip():
        try:
            img, ometa = capture_output_image(output_name=output, include_cursor=include_cursor, timeout=1.5)
            raw_bytes_len = img.width * img.height * (4 if img.mode == "RGBA" else 3)
            extra_meta.update({
                "capture_backend": ometa.get("capture_backend", "ext_image_copy_capture_v1"),
                "output_name": ometa.get("output_name", output),
            })
        except Exception:
            img = None
            raw_bytes, _mime, _orig_w, _orig_h = capture_screenshot_raw(
                geometry=None,
                include_cursor=include_cursor,
                output_format="png",
                quality=quality,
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
        geometry = None
        if crop_rect:
            cx = crop_rect.get("x", 0)
            cy = crop_rect.get("y", 0)
            cw = crop_rect.get("width", 100)
            ch = crop_rect.get("height", 100)
            geometry = f"{cx},{cy} {cw}x{ch}"

        raw_bytes, _mime, _orig_w, _orig_h = capture_screenshot_raw(
            geometry=geometry,
            include_cursor=include_cursor,
            output_format="png",
            quality=quality,
        )
        raw_bytes_len = len(raw_bytes)
        img = Image.open(io.BytesIO(raw_bytes))
        extra_meta["capture_backend"] = "grim_pipe"
        if crop_rect is None:
            try:
                displays = get_displays()
                if displays:
                    geom = get_desktop_geometry(displays)
                    extra_meta.update({
                        "logical_width": geom["logical_width"],
                        "logical_height": geom["logical_height"],
                        "display_scale": geom["primary_scale"],
                    })
            except Exception:
                pass

    coord_w, coord_h = img.size

    # Calculate target dimensions
    target_w = coord_w
    target_h = coord_h

    if scale is not None and scale > 0:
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

    # Encode with byte-size bound enforcement
    current_quality = quality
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

    result = {
        "mime_type": target_mime,
        "data_url": f"data:{target_mime};base64,{b64_data}",
        "base64_data": b64_data,
        "width": target_w,
        "height": target_h,
        "coordinate_width": coord_w,
        "coordinate_height": coord_h,
        "scale": round(effective_scale, 4),
        "resized": is_resized,
        "bytes": len(final_bytes),
        "original_bytes": raw_bytes_len,
        "format": save_format.lower(),
        "quality": current_quality if save_format == "JPEG" else None,
        "timestamp": time.time(),
    }
    result.update(extra_meta)
    return result
