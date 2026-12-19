"""AT-SPI2 accessibility integration for Deepin Linux desktop."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ..proc_identity import is_password_role

try:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    HAVE_ATSPI = True
except Exception:
    Atspi = None  # type: ignore[assignment]
    HAVE_ATSPI = False

# Cache of node_id -> AtspiAccessible from the most recent get_accessibility_tree call
_last_tree_nodes: Dict[int, Any] = {}


def list_accessible_apps() -> List[Dict[str, Any]]:
    """List accessible applications on current desktop."""
    if not HAVE_ATSPI:
        return []

    apps: List[Dict[str, Any]] = []
    try:
        desktop = Atspi.get_desktop(0)
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if app:
                name = app.get_name() or "Unnamed"
                apps.append({
                    "index": i,
                    "name": name,
                    "role": app.get_role_name(),
                    "windows_count": app.get_child_count(),
                })
    except Exception:
        pass
    return apps


def get_active_window() -> Tuple[Optional[str], Optional[str]]:
    """Return the name of the currently active/focused application and window title.
    
    Returns:
        (app_name, window_title) or (None, None) if undetectable.
    """
    if not HAVE_ATSPI:
        return None, None

    try:
        desktop = Atspi.get_desktop(0)
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if not app:
                continue
            app_name = app.get_name() or ""
            for j in range(app.get_child_count()):
                win = app.get_child_at_index(j)
                if not win:
                    continue
                try:
                    state_set = win.get_state_set()
                    if state_set and (
                        state_set.contains(Atspi.StateType.ACTIVE)
                        or state_set.contains(Atspi.StateType.FOCUSED)
                    ):
                        return app_name, win.get_name() or ""
                except Exception:
                    continue
    except Exception:
        pass
    return None, None


def find_window_bounds(target: str) -> Optional[Dict[str, Any]]:
    """Find physical/screen bounding box of a window via AT-SPI2 by title or app name."""
    target_low = (target or "").strip().lower()
    if not HAVE_ATSPI or not target_low:
        return None

    exact_match: Optional[Dict[str, Any]] = None
    sub_match: Optional[Dict[str, Any]] = None

    try:
        desktop = Atspi.get_desktop(0)
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if not app:
                continue
            app_name = app.get_name() or ""
            app_low = app_name.lower()
            for j in range(app.get_child_count()):
                win = app.get_child_at_index(j)
                if not win:
                    continue
                win_title = win.get_name() or ""
                title_low = win_title.lower()

                is_exact = (title_low == target_low) or (app_low == target_low)
                is_sub = (target_low in title_low) or (target_low in app_low)
                if not is_exact and not is_sub:
                    continue

                try:
                    comp = win.get_component_iface()
                    if not comp:
                        continue
                    rect = comp.get_extents(Atspi.CoordType.SCREEN)
                    if rect.width <= 0 or rect.height <= 0:
                        continue
                    info = {
                        "app_name": app_name,
                        "window_title": win_title,
                        "bounds": {
                            "x": int(rect.x),
                            "y": int(rect.y),
                            "width": int(rect.width),
                            "height": int(rect.height),
                        },
                    }
                    if is_exact:
                        exact_match = info
                        break
                    if sub_match is None:
                        sub_match = info
                except Exception:
                    continue
            if exact_match is not None:
                break
    except Exception:
        pass

    return exact_match or sub_match


def _node_to_dict(
    accessible: Any,
    current_depth: int,
    max_depth: int,
    node_counter: List[int],
    max_nodes: int,
) -> Optional[Dict[str, Any]]:
    """Recursively convert AtspiAccessible into clean JSON-serializable dict."""
    if node_counter[0] >= max_nodes:
        return None

    node_counter[0] += 1
    node_id = node_counter[0]
    _last_tree_nodes[node_id] = accessible

    name = accessible.get_name() or ""
    role = accessible.get_role_name() or ""
    desc = accessible.get_description() or ""

    # Get bounding coordinates
    bounds = None
    try:
        comp = accessible.get_component_iface()
        if comp:
            rect = comp.get_extents(Atspi.CoordType.SCREEN)
            bounds = {
                "x": rect.x,
                "y": rect.y,
                "width": rect.width,
                "height": rect.height,
            }
    except Exception:
        pass

    if is_password_role(role, accessible):
        # 密码节点：text 强制为空字符串，且绝不触碰 Text/Value 接口（S2 隐私口径，
        # 与 helper 壳 [redacted] 语义对齐）
        return {
            "id": node_id,
            "name": name,
            "role": role,
            "description": "",
            "text": "",
            "bounds": bounds,
            "actions": [],
            "states": [],
            "is_password": True,
            "children": [],
        }

    # Text 内容预览（非密码）：实现 Text 接口时读全文并截断，读不到则缺省。
    # pygi 注意：Accessible.get_text() 是 deprecated 的 1 参便捷方法，会遮蔽
    # Text 接口方法，故显式走 Atspi.Text.get_text(accessible, start, end)。
    text: Optional[str] = None
    try:
        txt = accessible.get_text_iface()
        if txt:
            try:
                val = Atspi.Text.get_text(accessible, 0, -1)
            except Exception:
                val = txt.get_text(0, -1)
            if isinstance(val, str):
                text = val[:200]
    except Exception:
        text = None

    # Get available actions
    actions: List[str] = []
    try:
        act = accessible.get_action_iface()
        if act:
            for a_idx in range(act.get_n_actions()):
                act_name = act.get_action_name(a_idx)
                if act_name:
                    actions.append(act_name)
    except Exception:
        pass

    # States
    states: List[str] = []
    try:
        state_set = accessible.get_state_set()
        if state_set:
            # Common useful states
            for s in ("focused", "visible", "showing", "enabled", "focusable", "checked", "selectable", "active"):
                state_enum = getattr(Atspi.StateType, s.upper(), None)
                if state_enum is not None and state_set.contains(state_enum):
                    states.append(s)
    except Exception:
        pass

    children: List[Dict[str, Any]] = []
    if current_depth < max_depth and node_counter[0] < max_nodes:
        child_count = accessible.get_child_count()
        for i in range(child_count):
            child = accessible.get_child_at_index(i)
            if child:
                child_dict = _node_to_dict(child, current_depth + 1, max_depth, node_counter, max_nodes)
                if child_dict:
                    children.append(child_dict)

    return {
        "id": node_id,
        "name": name,
        "role": role,
        "description": desc,
        "text": text,
        "bounds": bounds,
        "actions": actions,
        "states": states,
        "children": children,
    }


def get_accessibility_tree(
    app_name: Optional[str] = None,
    max_depth: int = 4,
    max_nodes: int = 150,
) -> Dict[str, Any]:
    """Extract accessibility tree for target application or whole desktop."""
    if not HAVE_ATSPI:
        return {"error": "AT-SPI 2.0 is not available in Python environment"}

    _last_tree_nodes.clear()
    desktop = Atspi.get_desktop(0)
    counter = [0]

    if app_name:
        target_app = None
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if app and app_name.lower() in (app.get_name() or "").lower():
                target_app = app
                break

        if not target_app:
            return {
                "error": f"Application '{app_name}' not found in accessibility bus",
                "hint": (
                    "Qt/DTK applications may require QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 to expose AT-SPI nodes. "
                    "Use OCR/SoM fallback tools instead."
                ),
                "fallback_tools": [
                    "screenshot(som=true, som_sources='ocr')",
                    "find_text",
                    "click_text",
                ],
            }

        tree = _node_to_dict(target_app, 0, max_depth, counter, max_nodes)
        return {
            "app": target_app.get_name(),
            "nodes_extracted": counter[0],
            "tree": tree,
        }

    # Full desktop tree
    app_trees = []
    for i in range(desktop.get_child_count()):
        if counter[0] >= max_nodes:
            break
        app = desktop.get_child_at_index(i)
        if app:
            app_tree = _node_to_dict(app, 0, max_depth, counter, max_nodes)
            if app_tree:
                app_trees.append(app_tree)

    return {
        "desktop": desktop.get_name(),
        "nodes_extracted": counter[0],
        "apps": app_trees,
    }


def _find_node_by_selector(
    accessible: Any,
    selector: str | int,
    counter: Optional[List[int]] = None,
    current_depth: int = 0,
    max_depth: int = 12,
    max_nodes: int = 2000,
) -> Optional[Any]:
    """Locate an AtspiAccessible by node ID, element name, role, or description."""
    is_root_call = counter is None and current_depth == 0
    if counter is None:
        counter = [0]

    # 1. Match by numeric node ID
    target_id: Optional[int] = None
    if isinstance(selector, int):
        target_id = selector
    elif isinstance(selector, str) and selector.isdigit():
        target_id = int(selector)

    if is_root_call and target_id is not None and target_id in _last_tree_nodes:
        return _last_tree_nodes[target_id]

    if counter[0] >= max_nodes:
        return None

    counter[0] += 1
    current_id = counter[0]

    if target_id is not None and current_id == target_id:
        return accessible

    # 2. Match by name or role string
    if isinstance(selector, str) and target_id is None:
        sel_lower = selector.strip().lower()
        node_name = (accessible.get_name() or "").lower()
        node_role = (accessible.get_role_name() or "").lower()
        node_desc = (accessible.get_description() or "").lower()

        # Exact match
        if sel_lower in (node_name, node_role, node_desc):
            return accessible

        # Prefix "role:" match e.g. "role:push button"
        if sel_lower.startswith("role:") and node_role == sel_lower[5:].strip():
            return accessible

        # Substring match in name
        if node_name and sel_lower in node_name:
            return accessible

    # Recursively check children within depth and node bounds
    if current_depth < max_depth and counter[0] < max_nodes:
        for i in range(accessible.get_child_count()):
            if counter[0] >= max_nodes:
                break
            child = accessible.get_child_at_index(i)
            if child:
                found = _find_node_by_selector(
                    child,
                    selector,
                    counter,
                    current_depth + 1,
                    max_depth,
                    max_nodes,
                )
                if found:
                    return found

    return None


def perform_accessibility_action(
    app_name: str,
    element_selector: str,
    action_name: Optional[str] = None,
) -> bool:
    """Perform accessibility action (e.g. click, press, toggle) on a named element.
    
    This is completely non-disruptive: it communicates directly via D-Bus and does NOT
    move the physical mouse cursor or steal input focus.
    """
    if not HAVE_ATSPI:
        return False

    desktop = Atspi.get_desktop(0)
    target_app = None
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app and app_name.lower() in (app.get_name() or "").lower():
            target_app = app
            break

    if not target_app:
        return False

    node = _find_node_by_selector(target_app, element_selector)
    if not node:
        return False
    try:
        if is_password_role(node.get_role_name() or "", node):
            return False
    except Exception:
        return False

    try:
        act = node.get_action_iface()
        if not act:
            return False

        n_actions = act.get_n_actions()
        if n_actions == 0:
            return False

        # If action_name specified, match it
        if action_name:
            for a_idx in range(n_actions):
                if action_name.lower() in act.get_action_name(a_idx).lower():
                    return bool(act.do_action(a_idx))
        # Default to primary action (index 0)
        return bool(act.do_action(0))
    except Exception:
        return False


def set_element_value(
    app_name: str,
    element_selector: str,
    value: str,
) -> bool:
    """Set text value or numeric value on accessible element directly via AT-SPI.
    
    This is non-disruptive: it writes text directly to the accessible text widget
    without activating the window, without typing via virtual keyboard, and without
    hijacking user keyboard focus.
    """
    if not HAVE_ATSPI:
        return False

    desktop = Atspi.get_desktop(0)
    target_app = None
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app and app_name.lower() in (app.get_name() or "").lower():
            target_app = app
            break

    if not target_app:
        return False

    node = _find_node_by_selector(target_app, element_selector)
    if not node:
        return False

    # 1. Try editable text interface
    try:
        txt = node.get_editable_text_iface()
        if txt:
            try:
                res = txt.set_text_contents(value)
                if res or res is None:
                    return True
            except Exception:
                pass

            # Alternative: delete existing text and insert
            try:
                txt.delete_text(0, -1)
                res = txt.insert_text(0, value, len(value.encode("utf-8")))
                return bool(res or res is None)
            except Exception:
                pass
    except Exception:
        pass

    # 2. Try numeric/range value interface
    try:
        val = node.get_value_iface()
        if val:
            val.set_current_value(float(value))
            return True
    except Exception:
        pass

    return False
