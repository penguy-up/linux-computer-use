"""Local OCR engine powered by RapidOCR (ONNXRuntime) for text localization and clicking."""

from __future__ import annotations

import base64
from collections import OrderedDict
import hashlib
import importlib.util
import io
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

_ocr_engine: Any = None
_ocr_lock = threading.Lock()
# Cache key: (frame_sig, max_side, round(min_confidence, 3))
# Cache value: (dhash, (orig_w, orig_h), boxes)
_ocr_cache: OrderedDict[Tuple[bytes, int, float], Tuple[int, Tuple[int, int], List[Dict[str, Any]]]] = OrderedDict()
_ocr_cache_lock = threading.Lock()
_OCR_CACHE_MAX_ITEMS = 8


def compute_frame_dhash(image: Image.Image) -> int:
    """Compute a 64-bit difference hash (dHash) for fast perceptual frame comparison."""
    small = image.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    get_data = getattr(small, "get_flattened_data", small.getdata)
    pixels = list(get_data())
    bits = 0
    bit_idx = 0
    for y in range(8):
        row = y * 9
        for x in range(8):
            if pixels[row + x] > pixels[row + x + 1]:
                bits |= 1 << bit_idx
            bit_idx += 1
    return bits


def hamming_distance(a: int, b: int) -> int:
    """Return Hamming distance between two 64-bit integer hashes."""
    return (a ^ b).bit_count()


def clear_ocr_cache() -> None:
    """Clear the in-memory OCR frame cache."""
    with _ocr_cache_lock:
        _ocr_cache.clear()


def is_ocr_available() -> Tuple[bool, str]:
    """Return whether rapidocr_onnxruntime and numpy are installed and importable."""
    if importlib.util.find_spec("rapidocr_onnxruntime") is None:
        return False, "rapidocr-onnxruntime not installed"
    if importlib.util.find_spec("numpy") is None:
        return False, "numpy not installed"
    return True, "rapidocr_onnxruntime ready"


def _get_ocr_engine() -> Any:
    """Lazily initialize and cache the singleton RapidOCR engine."""
    global _ocr_engine
    if _ocr_engine is not None:
        return _ocr_engine

    with _ocr_lock:
        if _ocr_engine is not None:
            return _ocr_engine
        ok, reason = is_ocr_available()
        if not ok:
            raise RuntimeError(f"Local OCR unavailable: {reason}")
        from rapidocr_onnxruntime import RapidOCR

        threads = min(4, os.cpu_count() or 4)
        try:
            _ocr_engine = RapidOCR(
                use_cls=False,
                det_limit_side_len=736,
                intra_op_num_threads=threads,
            )
        except TypeError:
            _ocr_engine = RapidOCR()
        return _ocr_engine


def extract_text_boxes(
    image: Image.Image,
    min_confidence: float = 0.5,
    max_side: int = 1280,
    perceptual_threshold: int = 0,
) -> List[Dict[str, Any]]:
    """Run local OCR on a PIL Image and return text boxes in image pixel coordinates."""
    import numpy as np

    orig_w, orig_h = image.size
    if orig_w <= 0 or orig_h <= 0:
        return []

    work_img = image.convert("RGB") if image.mode != "RGB" else image
    inv_scale_x = 1.0
    inv_scale_y = 1.0

    longest = max(orig_w, orig_h)
    if max_side > 0 and longest > max_side:
        ratio = max_side / float(longest)
        new_w = max(1, int(round(orig_w * ratio)))
        new_h = max(1, int(round(orig_h * ratio)))
        work_img = work_img.resize((new_w, new_h), Image.Resampling.BILINEAR)
        inv_scale_x = orig_w / float(new_w)
        inv_scale_y = orig_h / float(new_h)

    conf_key = round(float(min_confidence), 3)
    frame_sig = hashlib.blake2b(work_img.tobytes(), digest_size=16).digest()
    cache_key = (frame_sig, max_side, conf_key)
    frame_dhash = compute_frame_dhash(work_img)
    orig_size = (orig_w, orig_h)

    with _ocr_cache_lock:
        cached = _ocr_cache.get(cache_key)
        if cached is not None:
            _ocr_cache.move_to_end(cache_key)
            return [dict(b) for b in cached[2]]

        if perceptual_threshold > 0:
            for c_key, (c_dhash, c_size, c_boxes) in reversed(list(_ocr_cache.items())):
                if c_key[1] == max_side and c_key[2] == conf_key and c_size == orig_size:
                    if hamming_distance(frame_dhash, c_dhash) <= perceptual_threshold:
                        _ocr_cache.move_to_end(c_key)
                        return [dict(b) for b in c_boxes]

    engine = _get_ocr_engine()
    arr = np.array(work_img)
    try:
        raw_result, _elapse = engine(arr, use_cls=False)
    except TypeError:
        raw_result, _elapse = engine(arr)

    boxes: List[Dict[str, Any]] = []
    for item in raw_result or []:
        if not item or len(item) < 3:
            continue
        poly, text, score = item[0], str(item[1] or "").strip(), float(item[2])
        if not text or score < min_confidence:
            continue
        xs = [float(pt[0]) * inv_scale_x for pt in poly]
        ys = [float(pt[1]) * inv_scale_y for pt in poly]
        x0 = max(0, int(round(min(xs))))
        y0 = max(0, int(round(min(ys))))
        x1 = min(orig_w, int(round(max(xs))))
        y1 = min(orig_h, int(round(max(ys))))
        w = max(1, x1 - x0)
        h = max(1, y1 - y0)
        boxes.append({
            "text": text,
            "confidence": round(score, 4),
            "x": x0,
            "y": y0,
            "width": w,
            "height": h,
            "center_x": x0 + w // 2,
            "center_y": y0 + h // 2,
        })

    boxes.sort(key=lambda b: (b["y"] // 16, b["x"]))
    with _ocr_cache_lock:
        _ocr_cache[cache_key] = (frame_dhash, orig_size, [dict(b) for b in boxes])
        while len(_ocr_cache) > _OCR_CACHE_MAX_ITEMS:
            _ocr_cache.popitem(last=False)
    return boxes


def _resolve_active_window_target(socket_path: Optional[str] = None) -> Optional[str]:
    """Resolve the currently active window title or app_id for single-window capture."""
    try:
        from ..windowing import get_active_window

        app_id, title = get_active_window(socket_path=socket_path) if socket_path else get_active_window()
        if title and str(title).strip():
            return str(title).strip()
        if app_id and str(app_id).strip():
            return str(app_id).strip()
    except Exception:
        pass
    return None


def find_text_on_screen(
    query: str,
    exact: bool = False,
    case_sensitive: bool = False,
    min_confidence: float = 0.5,
    window: Optional[str] = None,
    crop_rect: Optional[Dict[str, int]] = None,
    active_window_only: bool = False,
    socket_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Locate text on screen (or inside a window/crop_rect) and return logical coordinates."""
    q = (query or "").strip()
    if not q:
        raise ValueError("query must not be empty")

    target_window = window
    if target_window is None and active_window_only:
        target_window = _resolve_active_window_target(socket_path=socket_path)

    import inspect
    from ..screenshot import capture_screenshot

    cap_kwargs: Dict[str, Any] = {
        "max_width": None,
        "max_height": None,
        "output_format": "png",
        "window": target_window,
        "crop_rect": crop_rect,
        "align_logical": True,
    }
    if socket_path:
        cap_kwargs["socket_path"] = socket_path
    try:
        if "encode_image" in inspect.signature(capture_screenshot).parameters:
            cap_kwargs["encode_image"] = False
    except (TypeError, ValueError):
        pass

    shot = capture_screenshot(**cap_kwargs)
    pil_img = shot.get("pil_image")
    if pil_img is not None:
        boxes = extract_text_boxes(pil_img, min_confidence=min_confidence)
    else:
        img_bytes = base64.b64decode(shot["base64_data"])
        with Image.open(io.BytesIO(img_bytes)) as img:
            boxes = extract_text_boxes(img, min_confidence=min_confidence)

    offset_x = float(shot.get("offset_x", 0))
    offset_y = float(shot.get("offset_y", 0))
    scale_x = float(shot.get("logical_scale_x", 1.0))
    scale_y = float(shot.get("logical_scale_y", 1.0))
    backend = shot.get("capture_backend", "")
    coord_space = (
        "window_local"
        if (target_window is not None and backend not in ("grim_window_crop", "grim_pipe_fallback"))
        else "screen_logical"
    )

    q_cmp = q if case_sensitive else q.lower()
    matches: List[Dict[str, Any]] = []

    for b in boxes:
        t_cmp = b["text"] if case_sensitive else b["text"].lower()
        is_exact = t_cmp == q_cmp
        is_hit = is_exact if exact else (q_cmp in t_cmp)
        if not is_hit:
            continue

        lx = int(round(offset_x + b["x"] * scale_x))
        ly = int(round(offset_y + b["y"] * scale_y))
        lw = max(1, int(round(b["width"] * scale_x)))
        lh = max(1, int(round(b["height"] * scale_y)))
        matches.append({
            "text": b["text"],
            "confidence": b["confidence"],
            "exact": is_exact,
            "x": lx,
            "y": ly,
            "width": lw,
            "height": lh,
            "center_x": lx + lw // 2,
            "center_y": ly + lh // 2,
            "image_bounds": {
                "x": b["x"],
                "y": b["y"],
                "width": b["width"],
                "height": b["height"],
            },
            "coordinate_space": coord_space,
            "capture_backend": backend,
        })

    matches.sort(key=lambda m: (not m["exact"], -m["confidence"], m["y"], m["x"]))
    return matches


def click_text(
    query: str,
    button: str = "left",
    count: int = 1,
    exact: bool = False,
    occurrence: int = 0,
    min_confidence: float = 0.5,
    crop_rect: Optional[Dict[str, int]] = None,
    restore_cursor: bool = False,
    socket_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Find text on screen via local OCR and click its center."""
    from ..input import mouse_click

    sock_kw = {"socket_path": socket_path} if socket_path else {}
    matches = find_text_on_screen(
        query=query,
        exact=exact,
        min_confidence=min_confidence,
        crop_rect=crop_rect,
        **sock_kw,
    )
    if not matches or occurrence < 0 or occurrence >= len(matches):
        return {
            "success": False,
            "error": f"Text '{query}' not found (matches={len(matches)}, occurrence={occurrence})",
            "total_matches": len(matches),
        }

    target = matches[occurrence]
    mouse_click(
        target["center_x"],
        target["center_y"],
        button=button,
        count=count,
        restore_cursor=restore_cursor,
        **sock_kw,
    )
    return {
        "success": True,
        "matched": target,
        "total_matches": len(matches),
    }


def wait_for_text(
    query: str,
    timeout_s: float = 10.0,
    poll_interval_s: float = 0.5,
    exact: bool = False,
    min_confidence: float = 0.5,
    window: Optional[str] = None,
    crop_rect: Optional[Dict[str, int]] = None,
    active_window_only: bool = False,
    socket_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Poll until target text appears on screen or timeout_s expires."""
    t0 = time.monotonic()
    deadline = t0 + max(0.1, float(timeout_s))
    interval = max(0.1, float(poll_interval_s))
    sock_kw = {"socket_path": socket_path} if socket_path else {}

    while True:
        extra = {"active_window_only": True} if active_window_only else {}
        matches = find_text_on_screen(
            query=query,
            exact=exact,
            min_confidence=min_confidence,
            window=window,
            crop_rect=crop_rect,
            **extra,
            **sock_kw,
        )
        if matches:
            return {
                "found": True,
                "elapsed_s": round(time.monotonic() - t0, 3),
                "matches": matches,
            }
        rem = deadline - time.monotonic()
        if rem <= 0:
            return {
                "found": False,
                "elapsed_s": round(time.monotonic() - t0, 3),
                "matches": [],
            }
        time.sleep(min(interval, rem))
