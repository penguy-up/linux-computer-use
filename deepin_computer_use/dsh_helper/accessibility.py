"""AT-SPI2 snapshot management, tree diffing, semantic actions, and window bounds."""

from __future__ import annotations

import difflib
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    HAVE_ATSPI = True
except Exception:
    Atspi = None  # type: ignore[assignment]
    HAVE_ATSPI = False

from ..proc_identity import is_password_role, matches_process_identity
from ..wayland.outputs import get_desktop_geometry, get_displays
from .errors import HelperError

# Upper bound (logical px) for compositor SSD title-bar height (shared by
# frame-relative AT-SPI bounds detection and OCR title-bar deduction).
MAX_SSD_TITLE_BAR_HEIGHT = 64.0


@dataclass(frozen=True)
class VirtualOcrNode:
    """Synthetic accessibility element backed by RapidOCR text detection."""

    text: str
    confidence: float
    x: float
    y: float
    width: float
    height: float
    local_x: float
    local_y: float
    role: str = "ocr text"

    @property
    def center(self) -> Tuple[float, float]:
        return (self.x + self.width / 2.0, self.y + self.height / 2.0)


@dataclass
class Snapshot:
    snapshot_id: str
    window_id: Optional[str]
    elements: Dict[str, Any] = field(default_factory=dict)
    lines: List[str] = field(default_factory=list)
    rebase_offset: Tuple[float, float] = (0.0, 0.0)
    root_node: Any = None


def _safe_desktop_geometry() -> Dict[str, int]:
    try:
        displays = get_displays()
        if displays:
            return get_desktop_geometry(displays)
    except Exception:
        pass
    return {"origin_x": 0, "origin_y": 0, "logical_width": 1920, "logical_height": 1080}


def _find_atspi_app(
    pid: Optional[int],
    app_id: Optional[str],
    name: Optional[str],
    pid_start_time: Optional[int] = None,
) -> Optional[Any]:
    if not HAVE_ATSPI:
        return None
    try:
        desktop = Atspi.get_desktop(0)
        count = desktop.get_child_count()
        candidates = [x.lower() for x in (app_id, name) if x]
        fallback = None
        for i in range(count):
            app = desktop.get_child_at_index(i)
            if not app:
                continue
            if pid:
                try:
                    if app.get_process_id() == pid and matches_process_identity(pid, pid_start_time):
                        return app
                except Exception:
                    pass
            aname = (app.get_name() or "").lower()
            if aname and any(c == aname for c in candidates):
                return app
            if fallback is None and aname and any(c in aname or aname in c for c in candidates):
                fallback = app
        return fallback
    except Exception:
        return None


def _find_atspi_window(atspi_app: Any, title: Optional[str]) -> Optional[Any]:
    if atspi_app is None:
        return None
    try:
        count = atspi_app.get_child_count()
        if count <= 0:
            return None
        t_low = (title or "").strip().lower()
        best_exact: Optional[Tuple[int, Any]] = None
        best_sub: Optional[Tuple[int, Any]] = None
        best_any: Optional[Tuple[int, Any]] = None
        for j in range(count):
            win = atspi_app.get_child_at_index(j)
            if not win:
                continue
            area = 0
            try:
                comp = win.get_component_iface()
                if comp:
                    r = comp.get_extents(Atspi.CoordType.SCREEN)
                    if r.width > 0 and r.height > 0:
                        area = int(r.width) * int(r.height)
            except Exception:
                pass
            if best_any is None or area > best_any[0]:
                best_any = (area, win)
            wname = (win.get_name() or "").strip().lower()
            if t_low and wname == t_low:
                if best_exact is None or area > best_exact[0]:
                    best_exact = (area, win)
            elif t_low and wname and (t_low in wname or wname in t_low):
                if best_sub is None or area > best_sub[0]:
                    best_sub = (area, win)
        if best_exact is not None:
            return best_exact[1]
        if best_sub is not None:
            return best_sub[1]
        return best_any[1] if best_any is not None else None
    except Exception:
        return None


def _resolve_window_scale(win_info: Dict[str, Any]) -> float:
    """Resolve the logical display scale for a window from its outputs, falling back to primary/first display."""
    try:
        displays = get_displays()
    except Exception:
        return 1.0
    if not displays:
        return 1.0

    raw_outputs = win_info.get("outputs") or []
    win_outputs = {str(o).strip().lower() for o in raw_outputs if o}
    if win_outputs:
        for d in displays:
            dname = str(d.get("name") or "").strip().lower()
            if dname and dname in win_outputs:
                return float(d.get("scale", 1.0) or 1.0)

    for d in displays:
        if d.get("primary"):
            return float(d.get("scale", 1.0) or 1.0)

    return float(displays[0].get("scale", 1.0) or 1.0)


def resolve_window_bounds_with_source(
    win_info: Dict[str, Any],
    app_name: Optional[str] = None,
    cached_pixel_size: Optional[Tuple[int, int]] = None,
    pid_start_time: Optional[int] = None,
) -> Tuple[Dict[str, float], str]:
    """Resolve global logical window bounds {x, y, width, height} and its source."""
    geom = _safe_desktop_geometry()
    scale = _resolve_window_scale(win_info)

    atspi_app = _find_atspi_app(
        win_info.get("pid") if isinstance(win_info.get("pid"), int) else None,
        win_info.get("app_id"),
        app_name,
        pid_start_time=pid_start_time,
    )
    atspi_win = _find_atspi_window(atspi_app, win_info.get("title"))
    if atspi_win is not None:
        try:
            comp = atspi_win.get_component_iface()
            if comp:
                rect = comp.get_extents(Atspi.CoordType.SCREEN)
                if rect.width > 0 and rect.height > 0:
                    return (
                        {
                            "x": float(rect.x),
                            "y": float(rect.y),
                            "width": float(rect.width),
                            "height": float(rect.height),
                        },
                        "atspi",
                    )
        except Exception:
            pass

    if cached_pixel_size and cached_pixel_size[0] > 0 and cached_pixel_size[1] > 0:
        w_log = max(1.0, cached_pixel_size[0] / scale)
        h_log = max(1.0, cached_pixel_size[1] / scale)
        return (
            {
                "x": float(geom.get("origin_x", 0)),
                "y": float(geom.get("origin_y", 0)),
                "width": w_log,
                "height": h_log,
            },
            "pixel-size",
        )

    return (
        {
            "x": float(geom.get("origin_x", 0)),
            "y": float(geom.get("origin_y", 0)),
            "width": float(geom.get("logical_width", 1280)),
            "height": float(geom.get("logical_height", 720)),
        },
        "desktop",
    )


def resolve_window_bounds(
    win_info: Dict[str, Any],
    app_name: Optional[str] = None,
    cached_pixel_size: Optional[Tuple[int, int]] = None,
    pid_start_time: Optional[int] = None,
    return_source: bool = False,
) -> Any:
    """Resolve global logical window bounds {x, y, width, height}."""
    bounds, source = resolve_window_bounds_with_source(
        win_info,
        app_name=app_name,
        cached_pixel_size=cached_pixel_size,
        pid_start_time=pid_start_time,
    )
    if return_source:
        return bounds, source
    return bounds


def _element_actions(node: Any) -> List[str]:
    actions: List[str] = []
    try:
        act = node.get_action_iface()
        if act:
            for idx in range(act.get_n_actions()):
                name = act.get_action_name(idx)
                if name:
                    actions.append(name)
    except Exception:
        pass
    try:
        if node.get_editable_text_iface() is not None or node.get_value_iface() is not None:
            if "SetValue" not in actions:
                actions.append("SetValue")
    except Exception:
        pass
    return actions


def _element_text_preview(node: Any) -> Optional[str]:
    try:
        if is_password_role(node.get_role_name(), node):
            return None
    except Exception:
        pass
    try:
        if node.get_text_iface() is not None:
            try:
                val = Atspi.Text.get_text(node, 0, -1)  # bypass pygi name shadowing
            except Exception:
                txt = node.get_text_iface()
                n = txt.get_character_count()
                val = txt.get_text(0, min(n, 200)) if n > 0 else None
            if val:
                return str(val)[:200].replace("\n", "\\n")
    except Exception:
        pass
    try:
        val = node.get_value_iface()
        if val:
            return str(val.get_current_value())
    except Exception:
        pass
    return None


def _element_states(node: Any) -> List[str]:
    states: List[str] = []
    if not HAVE_ATSPI:
        return states
    try:
        ss = node.get_state_set()
        if ss:
            for s in ("focused", "active", "checked", "selected", "expanded", "editable", "sensitive", "showing"):
                st = getattr(Atspi.StateType, s.upper(), None)
                if st is not None and ss.contains(st):
                    states.append(s)
    except Exception:
        pass
    return states


class SnapshotStore:
    """Maintains one active accessibility snapshot per appHandle."""

    def __init__(self) -> None:
        self._current: Dict[str, Snapshot] = {}
        self._last_lines: Dict[Tuple[str, Optional[str]], List[str]] = {}

    def read_state(
        self,
        app_handle: str,
        pid: Optional[int],
        app_id: Optional[str],
        app_name: str,
        windows_result: List[Dict[str, Any]],
        window_id: Optional[str] = None,
        window_title: Optional[str] = None,
        focused_window_id: Optional[str] = None,
        include_menus: bool = False,
        details: bool = False,
        show_diff: bool = False,
        max_elements: int = 500,
        max_depth: int = 12,
        ocr_fallback: bool = True,
        ocr_min_atspi_nodes: int = 5,
        window_bounds: Optional[Dict[str, float]] = None,
        window_bounds_source: Optional[str] = None,
        window_minimized: bool = False,
        capture_window_fn: Optional[Callable[[], Any]] = None,
        pid_start_time: Optional[int] = None,
        timings_out: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        t_atspi = time.monotonic()
        snap_id = f"snap-{uuid.uuid4().hex[:12]}"
        elements: Dict[str, Any] = {}
        lines: List[str] = []
        truncated = False
        unreadable = False
        counter = [0]
        meaningful_atspi = [0]
        root_node: Any = None

        atspi_app = _find_atspi_app(pid, app_id, app_name, pid_start_time=pid_start_time)
        if atspi_app is None:
            unreadable = True
            lines.append(
                f"# Accessibility tree unavailable for {app_name} (AT-SPI app not registered; "
                "Qt/DTK apps require QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 or QT_ACCESSIBILITY=1 at launch)"
            )
            rebase: Tuple[float, float] = (0.0, 0.0)
        else:
            root = _find_atspi_window(atspi_app, window_title) if window_id is not None else atspi_app
            if root is None:
                unreadable = True
                lines.append(f"# Window {window_id} has no accessible root")
                rebase = (0.0, 0.0)
            else:
                if window_id is not None:
                    root_node = root
                # Window-level reads only: AT-SPI SCREEN extents may be frame-relative
                # under Wayland, so rebase them onto the trusted window bounds origin.
                rebase = (0.0, 0.0)
                if window_id is not None and window_bounds:
                    try:
                        root_comp = root.get_component_iface()
                        if root_comp:
                            rr = root_comp.get_extents(Atspi.CoordType.SCREEN)
                            if rr.width > 0 and rr.height > 0:
                                rebase = (
                                    float(window_bounds["x"]) - float(rr.x),
                                    float(window_bounds["y"]) - float(rr.y),
                                )
                    except Exception:
                        rebase = (0.0, 0.0)

                def visit(node: Any, depth: int) -> None:
                    nonlocal truncated, unreadable
                    if counter[0] >= max_elements:
                        truncated = True
                        return
                    try:
                        role = node.get_role_name() or "unknown"
                    except Exception:
                        unreadable = True
                        return
                    if not include_menus and depth > 0 and role in ("menu", "menu item", "check menu item", "radio menu item"):
                        if role == "menu":
                            counter[0] += 1
                            eid = f"e{counter[0]}"
                            elements[eid] = node
                            nm = (node.get_name() or "").replace('"', '\\"')
                            lines.append(f'{"  " * depth}[{eid}] {role} "{nm}" (collapsed)')
                            if nm:
                                meaningful_atspi[0] += 1
                            return

                    counter[0] += 1
                    eid = f"e{counter[0]}"
                    elements[eid] = node

                    name = (node.get_name() or "").replace('"', '\\"')
                    parts = [f'{"  " * depth}[{eid}] {role}']
                    if name:
                        parts.append(f'"{name}"')
                    if is_password_role(role, node):
                        parts.append("[redacted]")
                        lines.append(" ".join(parts))
                        meaningful_atspi[0] += 1
                        return
                    preview = _element_text_preview(node)
                    if preview is not None:
                        parts.append(f'value="{preview}"')
                    states = _element_states(node)
                    if states:
                        parts.append(f"states=[{','.join(states)}]")
                    actions = _element_actions(node)
                    if actions:
                        parts.append(f"actions=[{','.join(actions)}]")
                    if name or preview is not None or actions:
                        meaningful_atspi[0] += 1
                    if details:
                        try:
                            comp = node.get_component_iface()
                            if comp:
                                r = comp.get_extents(Atspi.CoordType.SCREEN)
                                parts.append(
                                    f"bounds=({int(round(r.x + rebase[0]))},{int(round(r.y + rebase[1]))},{r.width}x{r.height})"
                                )
                        except Exception:
                            pass
                    lines.append(" ".join(parts))

                    if depth >= max_depth:
                        try:
                            if node.get_child_count() > 0:
                                truncated = True
                        except Exception:
                            pass
                        return

                    try:
                        n_children = node.get_child_count()
                    except Exception:
                        unreadable = True
                        return
                    for idx in range(n_children):
                        if counter[0] >= max_elements:
                            truncated = True
                            break
                        try:
                            child = node.get_child_at_index(idx)
                        except Exception:
                            unreadable = True
                            continue
                        if child is not None:
                            visit(child, depth + 1)

                visit(root, 0)

        if timings_out is not None:
            timings_out["atspi_ms"] = (time.monotonic() - t_atspi) * 1000.0

        if (
            ocr_fallback
            and not window_minimized
            and capture_window_fn is not None
            and window_bounds is not None
            and window_bounds.get("width", 0) > 0
            and window_bounds.get("height", 0) > 0
            and meaningful_atspi[0] < ocr_min_atspi_nodes
            and counter[0] < max_elements
        ):
            t_ocr = time.monotonic()
            ocr_truncated = self._append_ocr_virtual_nodes(
                elements=elements,
                lines=lines,
                counter=counter,
                window_bounds=window_bounds,
                capture_window_fn=capture_window_fn,
                details=details,
                max_elements=max_elements,
                window_bounds_source=window_bounds_source,
            )
            if timings_out is not None:
                timings_out["ocr_ms"] = (time.monotonic() - t_ocr) * 1000.0
            if ocr_truncated:
                truncated = True
            if any(isinstance(v, VirtualOcrNode) for v in elements.values()):
                unreadable = False

        snap = Snapshot(
            snapshot_id=snap_id,
            window_id=window_id,
            elements=elements,
            lines=lines,
            rebase_offset=rebase,
            root_node=root_node,
        )
        self._current[app_handle] = snap

        diff_key = (app_handle, window_id)
        prev_lines = self._last_lines.get(diff_key)
        if show_diff and prev_lines is not None:
            diff_lines = list(
                difflib.unified_diff(
                    prev_lines,
                    lines,
                    fromfile="previous",
                    tofile="current",
                    lineterm="",
                    n=1,
                )
            )
            tree_text = "\n".join(diff_lines) if diff_lines else "# No accessibility tree changes"
        else:
            tree_text = "\n".join(lines)
        self._last_lines[diff_key] = lines

        result: Dict[str, Any] = {
            "appHandle": app_handle,
            "windowId": window_id,
            "focusedWindowId": focused_window_id,
            "snapshotId": snap_id,
            "tree": tree_text,
            "windows": windows_result,
            "truncated": truncated,
        }
        if unreadable:
            result["hasUnreadableElements"] = True
        return result

    def _append_ocr_virtual_nodes(
        self,
        elements: Dict[str, Any],
        lines: List[str],
        counter: List[int],
        window_bounds: Dict[str, float],
        capture_window_fn: Callable[[], Any],
        details: bool,
        max_elements: int,
        window_bounds_source: Optional[str] = None,
    ) -> bool:
        try:
            from ..vision.ocr import extract_text_boxes, is_ocr_available
        except Exception:
            return False

        ok, _reason = is_ocr_available()
        if not ok:
            return False

        try:
            img = capture_window_fn()
        except Exception:
            return False
        if img is None:
            return False
        try:
            img_w, img_h = img.size
        except Exception:
            return False
        if img_w <= 0 or img_h <= 0:
            return False

        try:
            boxes = extract_text_boxes(img, min_confidence=0.5)
        except Exception:
            return False
        if not boxes:
            return False

        scale_x = float(window_bounds["width"]) / float(img_w)
        scale_y = float(window_bounds["height"]) / float(img_h)
        img_h_logical = img_h * scale_x
        raw_title_bar_h = img_h_logical - float(window_bounds["height"])
        trusted_for_title_bar = window_bounds_source in (None, "atspi", "cached")
        if trusted_for_title_bar and 0.0 < raw_title_bar_h <= MAX_SSD_TITLE_BAR_HEIGHT:
            eff_scale_y = scale_x
            title_bar_h = raw_title_bar_h
        else:
            eff_scale_y = scale_y
            title_bar_h = 0.0
        wx = float(window_bounds.get("x", 0.0))
        wy = float(window_bounds.get("y", 0.0))

        boxes_sorted = sorted(
            boxes,
            key=lambda b: (round(b["y"] * eff_scale_y / 24.0), round(b["x"] * scale_x / 16.0), str(b.get("text", ""))),
        )

        ocr_truncated = False
        lines.append("# RapidOCR virtual elements (AT-SPI unavailable or sparse; click by elementId supported)")
        # Map boxes to window-logical space first: boxes whose center falls inside the
        # SSD title bar are skipped without consuming max_elements quota.
        mapped = []
        skipped_title_bar = 0
        for b in boxes_sorted:
            lx = float(b["x"]) * scale_x
            lw = max(1.0, float(b["width"]) * scale_x)
            ly = float(b["y"]) * eff_scale_y - title_bar_h
            lh = max(1.0, float(b["height"]) * eff_scale_y)
            if ly + lh / 2.0 <= 0:
                skipped_title_bar += 1
                continue
            if ly < 0:
                lh = max(1.0, lh + ly)
                ly = 0.0
            mapped.append((b, lx, ly, lw, lh))

        if skipped_title_bar > 0:
            lines.append(f"# skipped {skipped_title_bar} title-bar (decoration) boxes")

        for b, lx, ly, lw, lh in mapped:
            if counter[0] >= max_elements:
                ocr_truncated = True
                break
            counter[0] += 1
            eid = f"e{counter[0]}"
            gx = wx + lx
            gy = wy + ly
            text = str(b.get("text") or "").strip()
            conf = float(b.get("confidence") or 0.0)
            vnode = VirtualOcrNode(
                text=text,
                confidence=conf,
                x=gx,
                y=gy,
                width=lw,
                height=lh,
                local_x=lx,
                local_y=ly,
            )
            elements[eid] = vnode
            safe_text = text.replace('"', '\\"')
            parts = [f'  [{eid}] {vnode.role} "{safe_text}"']
            if details:
                parts.append(f"bounds=({int(round(gx))},{int(round(gy))},{int(round(lw))}x{int(round(lh))})")
            lines.append(" ".join(parts))
        return ocr_truncated

    def _get_snapshot(self, app_handle: str, snapshot_id: str) -> Snapshot:
        snap = self._current.get(app_handle)
        if snap is None or snap.snapshot_id != snapshot_id:
            raise HelperError(
                "STALE_SNAPSHOT",
                "Accessibility snapshot is missing or stale; call getAccessibilityTree again",
            )
        return snap

    def _get_element(self, app_handle: str, snapshot_id: str, element_id: str) -> Any:
        snap = self._get_snapshot(app_handle, snapshot_id)
        node = snap.elements.get(element_id)
        if node is None:
            raise HelperError("ELEMENT_NOT_FOUND", f"Element '{element_id}' not found in snapshot '{snapshot_id}'")
        return node

    def list_actions(self, app_handle: str, snapshot_id: str, element_id: str) -> List[str]:
        node = self._get_element(app_handle, snapshot_id, element_id)
        if isinstance(node, VirtualOcrNode):
            return []
        return _element_actions(node)

    def get_action_schema(self, action: str) -> Dict[str, Any]:
        if action == "SetValue":
            return {
                "type": "object",
                "properties": {"argument": {"type": ["string", "number"]}},
                "required": ["argument"],
                "additionalProperties": False,
            }
        return {
            "type": "object",
            "properties": {"argument": {"type": "null"}},
            "required": [],
            "additionalProperties": False,
        }

    def invoke(self, app_handle: str, snapshot_id: str, element_id: str) -> Dict[str, Any]:
        node = self._get_element(app_handle, snapshot_id, element_id)
        if isinstance(node, VirtualOcrNode):
            return {"dispatched": False}
        try:
            act = node.get_action_iface()
            if not act or act.get_n_actions() == 0:
                return {"dispatched": False}
            n = act.get_n_actions()
            preferred = ("click", "press", "activate", "toggle", "open")
            for pref in preferred:
                for idx in range(n):
                    if (act.get_action_name(idx) or "").lower() == pref:
                        return {"dispatched": bool(act.do_action(idx))}
            return {"dispatched": bool(act.do_action(0))}
        except Exception as exc:
            raise HelperError("ACTION_FAILED", f"Failed to invoke element '{element_id}': {exc}") from exc

    def perform_action(
        self, app_handle: str, snapshot_id: str, element_id: str, action: str, argument: Any = None
    ) -> Dict[str, Any]:
        if action == "SetValue":
            return self.set_value(app_handle, snapshot_id, element_id, argument)
        node = self._get_element(app_handle, snapshot_id, element_id)
        if isinstance(node, VirtualOcrNode):
            return {"dispatched": False}
        try:
            act = node.get_action_iface()
            if not act:
                return {"dispatched": False}
            for idx in range(act.get_n_actions()):
                if (act.get_action_name(idx) or "") == action:
                    return {"dispatched": bool(act.do_action(idx))}
            return {"dispatched": False}
        except Exception as exc:
            raise HelperError("ACTION_FAILED", f"Failed action '{action}' on '{element_id}': {exc}") from exc

    def set_value(self, app_handle: str, snapshot_id: str, element_id: str, value: Any) -> Dict[str, Any]:
        node = self._get_element(app_handle, snapshot_id, element_id)
        if isinstance(node, VirtualOcrNode):
            return {"dispatched": False}
        try:
            ed = node.get_editable_text_iface()
            if ed is not None:
                text_val = "" if value is None else str(value)
                try:
                    res = ed.set_text_contents(text_val)
                    if res or res is None:
                        return {"dispatched": True}
                except Exception:
                    pass
                ed.delete_text(0, -1)
                res = ed.insert_text(0, text_val, len(text_val.encode("utf-8")))
                return {"dispatched": bool(res or res is None)}
        except Exception:
            pass
        try:
            val_iface = node.get_value_iface()
            if val_iface is not None and isinstance(value, (int, float)):
                val_iface.set_current_value(float(value))
                return {"dispatched": True}
        except Exception:
            pass
        return {"dispatched": False}

    def select_text(
        self,
        app_handle: str,
        snapshot_id: str,
        element_id: str,
        text: str,
        prefix: Optional[str] = None,
        suffix: Optional[str] = None,
        selection_type: str = "text",
    ) -> Dict[str, Any]:
        node = self._get_element(app_handle, snapshot_id, element_id)
        if isinstance(node, VirtualOcrNode):
            raise HelperError(
                "UNSUPPORTED_ACTION",
                f"Element '{element_id}' is a virtual OCR element and does not expose AT-SPI Text",
            )
        try:
            role_name = node.get_role_name()
        except Exception:
            role_name = None
        if is_password_role(role_name, node):
            raise HelperError(
                "UNSUPPORTED_ACTION",
                f"Element '{element_id}' is a password field; reading or selecting text is blocked",
            )
        try:
            txt_iface = node.get_text_iface()
        except Exception:
            txt_iface = None
        if txt_iface is None:
            raise HelperError("UNSUPPORTED_ACTION", f"Element '{element_id}' does not expose AT-SPI Text")

        try:
            full = Atspi.Text.get_text(node, 0, -1) or ""  # bypass pygi name shadowing
        except Exception:
            full = txt_iface.get_text(0, -1) or ""
        pattern = f"{prefix or ''}{text}{suffix or ''}"
        matches: List[Tuple[int, int]] = []
        start = 0
        while True:
            idx = full.find(pattern, start)
            if idx < 0:
                break
            t_start = idx + len(prefix or "")
            t_end = t_start + len(text)
            matches.append((t_start, t_end))
            start = idx + 1

        if not matches:
            raise HelperError("TEXT_NOT_FOUND", f"Text {text!r} not found in element '{element_id}'")
        if len(matches) > 1:
            raise HelperError(
                "AMBIGUOUS_TEXT",
                f"Text {text!r} matched {len(matches)} times; provide prefix or suffix to disambiguate",
            )

        sel_start, sel_end = matches[0]
        if selection_type == "cursor_before":
            ok = bool(txt_iface.set_caret_offset(sel_start))
            return {"dispatched": ok}
        if selection_type == "cursor_after":
            ok = bool(txt_iface.set_caret_offset(sel_end))
            return {"dispatched": ok}

        n_sel = txt_iface.get_n_selections()
        if n_sel > 0:
            ok = bool(txt_iface.set_selection(0, sel_start, sel_end))
        else:
            ok = bool(txt_iface.add_selection(sel_start, sel_end))
        return {"dispatched": ok}

    def get_snapshot_window_id(self, app_handle: str, snapshot_id: str) -> Optional[str]:
        return self._get_snapshot(app_handle, snapshot_id).window_id

    def get_element_center(
        self,
        app_handle: str,
        snapshot_id: str,
        element_id: str,
        window_bounds: Optional[Dict[str, float]] = None,
    ) -> Tuple[float, float]:
        snap = self._get_snapshot(app_handle, snapshot_id)
        node = snap.elements.get(element_id)
        if node is None:
            raise HelperError("ELEMENT_NOT_FOUND", f"Element '{element_id}' not found in snapshot '{snapshot_id}'")
        if isinstance(node, VirtualOcrNode):
            if window_bounds is not None:
                return (
                    float(window_bounds["x"]) + node.local_x + node.width / 2.0,
                    float(window_bounds["y"]) + node.local_y + node.height / 2.0,
                )
            return node.center
        try:
            comp = node.get_component_iface()
            if comp:
                r = comp.get_extents(Atspi.CoordType.SCREEN)
                if r.width > 0 and r.height > 0:
                    rx, ry = snap.rebase_offset
                    if window_bounds is not None and snap.root_node is not None:
                        try:
                            root_comp = snap.root_node.get_component_iface()
                            if root_comp:
                                rr = root_comp.get_extents(Atspi.CoordType.SCREEN)
                                if rr.width > 0 and rr.height > 0:
                                    rx = float(window_bounds["x"]) - float(rr.x)
                                    ry = float(window_bounds["y"]) - float(rr.y)
                        except Exception:
                            pass
                    return float(r.x + rx + r.width / 2.0), float(r.y + ry + r.height / 2.0)
        except Exception as exc:
            raise HelperError("ELEMENT_NOT_VISIBLE", f"Cannot read bounds for '{element_id}': {exc}") from exc
        raise HelperError("ELEMENT_NOT_VISIBLE", f"Element '{element_id}' has no visible bounds")
