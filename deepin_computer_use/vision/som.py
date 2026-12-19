"""Set-of-Mark (SoM) visual grounding combining AT-SPI interactive nodes and local OCR."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PIL import Image, ImageDraw, ImageFont

from ..proc_identity import is_password_role
from .ocr import extract_text_boxes, is_ocr_available

INTERACTIVE_ROLES = frozenset({
    "push button",
    "toggle button",
    "menu item",
    "check box",
    "radio button",
    "text",
    "entry",
    "link",
    "page tab",
    "combo box",
    "list item",
    "icon",
    "tree item",
    "spin button",
    "slider",
    "menu",
})

_last_som_marks: Dict[int, Dict[str, Any]] = {}


def get_last_som_marks() -> Dict[int, Dict[str, Any]]:
    """Return a copy of the most recent SoM mark_id -> metadata mapping."""
    return dict(_last_som_marks)


def get_som_mark(mark_id: int) -> Optional[Dict[str, Any]]:
    """Look up a specific SoM mark by its 1-based ID."""
    return _last_som_marks.get(int(mark_id))


def _box_iou(a: Dict[str, int], b: Dict[str, int]) -> float:
    ax1, ay1 = a["x"], a["y"]
    ax2, ay2 = ax1 + a["width"], ay1 + a["height"]
    bx1, by1 = b["x"], b["y"]
    bx2, by2 = bx1 + b["width"], by1 + b["height"]

    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max(1, a["width"] * a["height"])
    area_b = max(1, b["width"] * b["height"])
    return inter / float(area_a + area_b - inter)


def _flatten_atspi_nodes(node: Dict[str, Any], out: List[Dict[str, Any]]) -> None:
    if not isinstance(node, dict):
        return
    role = (node.get("role") or "").lower()
    if node.get("is_password") or is_password_role(role):
        return
    actions = node.get("actions") or []
    bounds = node.get("bounds")
    if bounds and bounds.get("width", 0) > 2 and bounds.get("height", 0) > 2:
        if role in INTERACTIVE_ROLES or len(actions) > 0:
            out.append(node)
    for child in node.get("children") or []:
        _flatten_atspi_nodes(child, out)


def collect_som_marks(
    image: Image.Image,
    mapping: Dict[str, Any],
    include_atspi: bool = True,
    include_ocr: bool = True,
    app_name: Optional[str] = None,
    max_marks: int = 80,
    auto_ocr_threshold: Optional[int] = None,
    include_grounding: bool = False,
    click_mark_supported: bool = True,
    coordinate_space: str = "logical",
) -> List[Dict[str, Any]]:
    """Collect and deduplicate interactive UI marks from AT-SPI and local OCR."""
    global _last_som_marks

    img_w, img_h = image.size
    scale_x = max(1e-6, float(mapping.get("scale_x", 1.0)))
    scale_y = max(1e-6, float(mapping.get("scale_y", 1.0)))
    offset_x = float(mapping.get("offset_x", 0.0))
    offset_y = float(mapping.get("offset_y", 0.0))
    display_scale = max(1e-6, float(mapping.get("display_scale", 1.0)))

    candidates: List[Dict[str, Any]] = []

    if include_atspi:
        try:
            from ..atspi import get_accessibility_tree

            tree = get_accessibility_tree(app_name=app_name, max_depth=6, max_nodes=200)
            raw_nodes: List[Dict[str, Any]] = []
            for root in tree or []:
                _flatten_atspi_nodes(root, raw_nodes)

            for node in raw_nodes:
                b = node["bounds"]
                # AT-SPI SCREEN coordinates are in physical screen pixels; convert to logical first
                log_x = float(b["x"]) / display_scale
                log_y = float(b["y"]) / display_scale
                log_w = float(b["width"]) / display_scale
                log_h = float(b["height"]) / display_scale

                ix = int(round((log_x - offset_x) / scale_x))
                iy = int(round((log_y - offset_y) / scale_y))
                iw = max(1, int(round(log_w / scale_x)))
                ih = max(1, int(round(log_h / scale_y)))

                if ix + iw <= 0 or iy + ih <= 0 or ix >= img_w or iy >= img_h:
                    continue
                if iw > img_w * 0.9 and ih > img_h * 0.9:
                    continue

                x0 = max(0, ix)
                y0 = max(0, iy)
                x1 = min(img_w, ix + iw)
                y1 = min(img_h, iy + ih)
                candidates.append({
                    "source": "atspi",
                    "label": (node.get("name") or node.get("description") or "").strip(),
                    "role": node.get("role", ""),
                    "x": x0,
                    "y": y0,
                    "width": max(1, x1 - x0),
                    "height": max(1, y1 - y0),
                })
        except Exception:
            pass

    should_run_ocr = include_ocr and is_ocr_available()[0]
    if should_run_ocr and auto_ocr_threshold is not None and include_atspi:
        if len(candidates) >= auto_ocr_threshold:
            should_run_ocr = False

    if should_run_ocr:
        try:
            ocr_boxes = extract_text_boxes(image, min_confidence=0.55)
            for ob in ocr_boxes:
                cand = {
                    "source": "ocr",
                    "label": ob["text"],
                    "role": "text",
                    "x": ob["x"],
                    "y": ob["y"],
                    "width": ob["width"],
                    "height": ob["height"],
                }
                if any(_box_iou(cand, existing) > 0.55 for existing in candidates):
                    continue
                candidates.append(cand)
        except Exception:
            pass

    if include_grounding:
        try:
            from .grounding import get_grounder

            grounder = get_grounder()
            if grounder is not None:
                for gb in grounder.detect_elements(image):
                    cand = {
                        "source": "grounding",
                        "label": str(gb.get("label") or "").strip(),
                        "role": str(gb.get("role") or "icon"),
                        "x": int(gb["x"]),
                        "y": int(gb["y"]),
                        "width": max(1, int(gb["width"])),
                        "height": max(1, int(gb["height"])),
                    }
                    if any(_box_iou(cand, existing) > 0.55 for existing in candidates):
                        continue
                    candidates.append(cand)
        except Exception:
            pass

    candidates.sort(key=lambda c: (c["y"] // 16, c["x"]))
    marks: List[Dict[str, Any]] = []
    new_map: Dict[int, Dict[str, Any]] = {}

    for idx, c in enumerate(candidates[:max_marks], start=1):
        cx = c["x"] + c["width"] // 2
        cy = c["y"] + c["height"] // 2
        lcx = int(round(offset_x + cx * scale_x))
        lcy = int(round(offset_y + cy * scale_y))
        entry = {
            "id": idx,
            "source": c["source"],
            "label": c["label"],
            "role": c["role"],
            "x": c["x"],
            "y": c["y"],
            "width": c["width"],
            "height": c["height"],
            "logical_center_x": lcx,
            "logical_center_y": lcy,
            "click_mark_supported": bool(click_mark_supported),
            "coordinate_space": coordinate_space,
        }
        marks.append(entry)
        new_map[idx] = entry

    _last_som_marks = new_map
    return marks


def annotate_som_image(image: Image.Image, marks: List[Dict[str, Any]]) -> Image.Image:
    """Draw numbered Set-of-Mark bounding boxes and pill badges onto a copy of image."""
    annotated = image.copy()
    if annotated.mode not in ("RGB", "RGBA"):
        annotated = annotated.convert("RGB")
    draw = ImageDraw.Draw(annotated)
    font = ImageFont.load_default()

    for m in marks:
        x0, y0 = int(m["x"]), int(m["y"])
        x1, y1 = x0 + int(m["width"]), y0 + int(m["height"])
        src = m.get("source")
        if src == "atspi":
            color = (0, 180, 255)
        elif src == "grounding":
            color = (60, 200, 90)
        else:
            color = (255, 110, 40)
        draw.rectangle([x0, y0, x1, y1], outline=color, width=2)

        tag = str(m["id"])
        try:
            tb = draw.textbbox((0, 0), tag, font=font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
        except Exception:
            tw, th = len(tag) * 6, 10

        pad = 2
        bx0 = max(0, x0)
        by0 = max(0, y0 - th - pad * 2) if y0 >= th + pad * 2 else y0
        bx1 = bx0 + tw + pad * 2
        by1 = by0 + th + pad * 2
        draw.rectangle([bx0, by0, bx1, by1], fill=color)
        draw.text((bx0 + pad, by0 + pad), tag, fill=(255, 255, 255), font=font)

    return annotated
