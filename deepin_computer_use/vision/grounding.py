"""Pluggable visual grounding interface for icon/UI element localization (OmniParser v2 / UI-TARS)."""

from __future__ import annotations

import base64
import io
import json
import os
import re
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image


def _image_to_png_b64(image: Image.Image) -> str:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _bbox_to_pixels(coords: List[float], img_w: int, img_h: int) -> Tuple[int, int, int, int]:
    x1, y1, x2, y2 = [float(c) for c in coords[:4]]
    if max(abs(x1), abs(y1), abs(x2), abs(y2)) <= 1.0:
        px1, py1, px2, py2 = x1 * img_w, y1 * img_h, x2 * img_w, y2 * img_h
    elif max(abs(x1), abs(y1), abs(x2), abs(y2)) <= 1000.0 and (img_w > 1000 or img_h > 1000):
        px1, py1, px2, py2 = x1 / 1000.0 * img_w, y1 / 1000.0 * img_h, x2 / 1000.0 * img_w, y2 / 1000.0 * img_h
    else:
        px1, py1, px2, py2 = x1, y1, x2, y2
    ix1 = max(0, min(img_w - 1, int(round(min(px1, px2)))))
    iy1 = max(0, min(img_h - 1, int(round(min(py1, py2)))))
    ix2 = max(ix1 + 1, min(img_w, int(round(max(px1, px2)))))
    iy2 = max(iy1 + 1, min(img_h, int(round(max(py1, py2)))))
    return ix1, iy1, max(1, ix2 - ix1), max(1, iy2 - iy1)


def _point_to_box(x: float, y: float, img_w: int, img_h: int, box_size: int = 24) -> Tuple[int, int, int, int]:
    if max(abs(x), abs(y)) <= 1.0:
        cx, cy = x * img_w, y * img_h
    elif max(abs(x), abs(y)) <= 1000.0:
        cx, cy = x / 1000.0 * img_w, y / 1000.0 * img_h
    else:
        cx, cy = x, y
    half = box_size // 2
    ix = max(0, min(img_w - 1, int(round(cx)) - half))
    iy = max(0, min(img_h - 1, int(round(cy)) - half))
    return ix, iy, min(box_size, img_w - ix), min(box_size, img_h - iy)


def parse_grounding_response(text: str, img_w: int, img_h: int) -> List[Dict[str, Any]]:
    """Parse bounding boxes or point coordinates from a VLM/grounding model response."""
    raw = (text or "").strip()
    if not raw:
        return []

    results: List[Dict[str, Any]] = []

    # 1. Try JSON payload first
    try:
        data = json.loads(raw)
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            if "bbox" in item and isinstance(item["bbox"], (list, tuple)) and len(item["bbox"]) >= 4:
                x, y, w, h = _bbox_to_pixels(list(item["bbox"]), img_w, img_h)
                results.append({
                    "label": str(item.get("label", "")),
                    "role": str(item.get("role", "element")),
                    "x": x,
                    "y": y,
                    "width": w,
                    "height": h,
                    "confidence": float(item.get("confidence", 0.9)),
                    "source": "uitars",
                })
            elif "x" in item and "y" in item:
                x, y, w, h = _point_to_box(float(item["x"]), float(item["y"]), img_w, img_h)
                results.append({
                    "label": str(item.get("label", "")),
                    "role": str(item.get("role", "element")),
                    "x": x,
                    "y": y,
                    "width": w,
                    "height": h,
                    "confidence": float(item.get("confidence", 0.9)),
                    "source": "uitars",
                })
        if results:
            return results
    except Exception:
        pass

    # 2. Try [x1, y1, x2, y2] bbox pattern
    bbox_matches = re.findall(
        r"\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]",
        raw,
    )
    for m in bbox_matches:
        x, y, w, h = _bbox_to_pixels([float(v) for v in m], img_w, img_h)
        results.append({
            "label": "",
            "role": "element",
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "confidence": 0.9,
            "source": "uitars",
        })
    if results:
        return results

    # 3. Try (x, y) / start_box='(x,y)' / point=(x, y)
    point_matches = re.findall(
        r"\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)",
        raw,
    )
    for px_s, py_s in point_matches:
        x, y, w, h = _point_to_box(float(px_s), float(py_s), img_w, img_h)
        results.append({
            "label": "",
            "role": "element",
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "confidence": 0.9,
            "source": "uitars",
        })
    return results


class VisualGrounder:
    """Base interface for pluggable GUI visual grounding backends."""

    name: str = "custom"

    def detect_elements(self, image: Image.Image) -> List[Dict[str, Any]]:
        """Return detected UI elements in image pixel coordinates."""
        return []

    def locate(self, image: Image.Image, query: str) -> List[Dict[str, Any]]:
        """Locate elements matching a natural-language or icon query."""
        q_low = (query or "").strip().lower()
        if not q_low:
            return []
        return [
            el for el in self.detect_elements(image)
            if q_low in str(el.get("label", "")).lower()
        ]


class OmniParserGrounder(VisualGrounder):
    """Client for OmniParser v2 REST endpoint (`POST /parse/`)."""

    name = "omniparser"

    def __init__(self, endpoint_url: str, timeout_s: float = 15.0):
        self.endpoint_url = endpoint_url.strip()
        self.timeout_s = float(timeout_s)

    def detect_elements(self, image: Image.Image) -> List[Dict[str, Any]]:
        img_w, img_h = image.size
        payload = json.dumps({"base64_image": _image_to_png_b64(image)}).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        raw_items = data.get("parsed_content_list") or data.get("elements") or []
        out: List[Dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            bbox = item.get("bbox")
            if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
                continue
            x, y, w, h = _bbox_to_pixels(list(bbox), img_w, img_h)
            out.append({
                "label": str(item.get("content") or item.get("label") or "").strip(),
                "role": str(item.get("type") or item.get("role") or "icon"),
                "x": x,
                "y": y,
                "width": w,
                "height": h,
                "confidence": round(float(item.get("confidence", 0.9)), 4),
                "source": self.name,
            })
        return out


class UITarsGrounder(VisualGrounder):
    """Client for OpenAI-compatible UI-TARS vision grounding endpoint."""

    name = "uitars"

    def __init__(
        self,
        endpoint_url: str,
        model: str = "ui-tars",
        api_key: Optional[str] = None,
        timeout_s: float = 20.0,
    ):
        self.endpoint_url = endpoint_url.strip()
        self.model = model
        self.api_key = api_key
        self.timeout_s = float(timeout_s)

    def locate(self, image: Image.Image, query: str) -> List[Dict[str, Any]]:
        img_w, img_h = image.size
        data_url = f"data:image/png;base64,{_image_to_png_b64(image)}"
        body = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": data_url}},
                        {"type": "text", "text": f"Locate the UI element: {query}. Return coordinates."},
                    ],
                }
            ],
            "temperature": 0.0,
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        req = urllib.request.Request(
            self.endpoint_url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        choices = data.get("choices") or []
        text = ""
        if choices:
            text = str((choices[0].get("message") or {}).get("content") or "")
        matches = parse_grounding_response(text, img_w, img_h)
        for m in matches:
            if not m.get("label"):
                m["label"] = query
            m["source"] = self.name
        return matches


_registered_grounder: Optional[VisualGrounder] = None


def register_grounder(grounder: Optional[VisualGrounder]) -> None:
    """Register a custom VisualGrounder instance."""
    global _registered_grounder
    _registered_grounder = grounder


def clear_grounder() -> None:
    """Clear any explicitly registered VisualGrounder."""
    global _registered_grounder
    _registered_grounder = None


def get_grounder() -> Optional[VisualGrounder]:
    """Return the registered VisualGrounder or build one from DCU_GROUNDING_* env vars."""
    if _registered_grounder is not None:
        return _registered_grounder

    backend = (os.environ.get("DCU_GROUNDING_BACKEND") or "").strip().lower()
    url = (os.environ.get("DCU_GROUNDING_URL") or "").strip()
    if not backend or not url:
        return None

    if backend == "omniparser":
        return OmniParserGrounder(endpoint_url=url)
    if backend in ("uitars", "ui-tars"):
        model = (os.environ.get("DCU_GROUNDING_MODEL") or "ui-tars").strip()
        api_key = os.environ.get("DCU_GROUNDING_API_KEY")
        return UITarsGrounder(endpoint_url=url, model=model, api_key=api_key)
    return None


def is_grounding_available() -> Tuple[bool, str]:
    """Check whether a pluggable visual grounder is configured."""
    g = get_grounder()
    if g is None:
        return False, "No visual grounder configured (set DCU_GROUNDING_BACKEND and DCU_GROUNDING_URL)"
    return True, f"{g.name} ready"


def locate_element_on_screen(
    query: str,
    window: Optional[str] = None,
    active_window_only: bool = False,
    crop_rect: Optional[Dict[str, int]] = None,
    socket_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Locate UI elements on screen via the active VisualGrounder and map to logical coordinates."""
    grounder = get_grounder()
    if grounder is None:
        raise RuntimeError(
            "No visual grounder configured. Call register_grounder(...) or set "
            "DCU_GROUNDING_BACKEND ('omniparser' | 'uitars') and DCU_GROUNDING_URL."
        )

    from ..screenshot import capture_screenshot

    target_window = window
    if target_window is None and active_window_only:
        try:
            from ..windowing import get_active_window
            app, title = get_active_window(**({"socket_path": socket_path} if socket_path else {}))
            target_window = title or app
        except Exception:
            target_window = None

    cap = capture_screenshot(
        max_width=1920,
        max_height=1080,
        output_format="png",
        crop_rect=crop_rect,
        include_cursor=False,
        window=target_window,
        align_logical=True,
        **({"socket_path": socket_path} if socket_path else {}),
    )
    img_bytes = base64.b64decode(cap["base64_data"])
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")

    scale_x = float(cap.get("logical_scale_x", cap.get("scale_x", 1.0)))
    scale_y = float(cap.get("logical_scale_y", cap.get("scale_y", 1.0)))
    offset_x = float(cap.get("offset_x", 0.0))
    offset_y = float(cap.get("offset_y", 0.0))

    raw_matches = grounder.locate(img, query)
    mapped: List[Dict[str, Any]] = []
    for m in raw_matches:
        lx = int(round(offset_x + m["x"] * scale_x))
        ly = int(round(offset_y + m["y"] * scale_y))
        lw = max(1, int(round(m["width"] * scale_x)))
        lh = max(1, int(round(m["height"] * scale_y)))
        mapped.append({
            "label": m.get("label", query),
            "role": m.get("role", "element"),
            "confidence": m.get("confidence", 0.9),
            "source": m.get("source", grounder.name),
            "x": lx,
            "y": ly,
            "width": lw,
            "height": lh,
            "center_x": lx + lw // 2,
            "center_y": ly + lh // 2,
        })
    return mapped


def click_element(
    query: str,
    button: str = "left",
    count: int = 1,
    occurrence: int = 0,
    window: Optional[str] = None,
    active_window_only: bool = False,
    crop_rect: Optional[Dict[str, int]] = None,
    restore_cursor: bool = False,
    socket_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Locate a UI element via the active VisualGrounder and click its center."""
    matches = locate_element_on_screen(
        query,
        window=window,
        active_window_only=active_window_only,
        crop_rect=crop_rect,
        socket_path=socket_path,
    )
    if not matches:
        return {"success": False, "error": f"Element matching '{query}' not found", "matches": []}

    idx = max(0, min(int(occurrence), len(matches) - 1))
    target = matches[idx]
    from ..input import mouse_click

    mouse_click(
        target["center_x"],
        target["center_y"],
        button=button,
        count=count,
        restore_cursor=restore_cursor,
        **({"socket_path": socket_path} if socket_path else {}),
    )
    return {
        "success": True,
        "matched": target,
        "total_matches": len(matches),
    }
