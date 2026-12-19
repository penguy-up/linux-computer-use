"""Modular MCP tool handlers dispatched from MCPServer.execute_tool."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable, Dict, List

ToolHandler = Callable[[Any, Dict[str, Any], Any], Awaitable[Dict[str, Any]]]


async def handle_screenshot(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    max_w = int(args.get("max_width", 1920))
    max_h = int(args.get("max_height", 1080))
    scale = args.get("scale")
    if scale is not None:
        scale = float(scale)
    fmt = args.get("format", "png")
    quality = int(args.get("quality", 80))
    crop_rect = args.get("crop_rect")
    include_cursor = bool(args.get("include_cursor", False))
    window = args.get("window")
    output = args.get("output")
    align_logical = bool(args.get("align_logical", True))
    som = bool(args.get("som", False))
    som_sources = str(args.get("som_sources", "auto"))
    sock = server._resolve_socket(args)

    res = await asyncio.to_thread(
        deps.capture_screenshot,
        max_width=max_w,
        max_height=max_h,
        scale=scale,
        output_format=fmt,
        quality=quality,
        crop_rect=crop_rect,
        include_cursor=include_cursor,
        window=window,
        output=output,
        align_logical=align_logical,
        som=som,
        som_sources=som_sources,
        **({"socket_path": sock} if sock else {}),
    )
    data_b64 = res["base64_data"]
    mime_type = res["mime_type"]
    meta = {k: v for k, v in res.items() if k not in ("base64_data", "data_url")}

    return {
        "content": [
            {
                "type": "image",
                "data": data_b64,
                "mimeType": mime_type,
            },
            {
                "type": "text",
                "text": json.dumps(meta, indent=2),
            },
        ],
        "isError": False,
    }


async def handle_list_windows(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    windows = await asyncio.to_thread(deps.list_windows, **({"socket_path": sock} if sock else {}))
    return {
        "content": [{"type": "text", "text": json.dumps(windows, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_get_active_window(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    app, win = await asyncio.to_thread(deps.get_active_window, **({"socket_path": sock} if sock else {}))
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps({"active_app": app, "active_window": win}, ensure_ascii=False, indent=2),
            }
        ],
        "isError": False,
    }


async def handle_focus_window(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    target = args["target"]
    sock = server._resolve_socket(args)
    ok = await asyncio.to_thread(deps.focus_window, target, **({"socket_path": sock} if sock else {}))
    content: List[Dict[str, Any]] = [
        {"type": "text", "text": f"Focus window '{target}': {'Success' if ok else 'Failed'}"}
    ]
    if ok:
        await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": not ok,
    }


async def handle_open_app(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    app = args["app"]
    app_args = args.get("args")
    wait_for_window = bool(args.get("wait_for_window", True))
    timeout_s = float(args.get("timeout_s", 8.0))
    res = await asyncio.to_thread(deps.open_app, app, app_args, wait_for_window, timeout_s)
    return {
        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
        "isError": not res.get("success", False),
    }


async def handle_close_window(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    target = args["target"]
    sock = server._resolve_socket(args)
    ok = await asyncio.to_thread(deps.close_window, target, **({"socket_path": sock} if sock else {}))
    return {
        "content": [{"type": "text", "text": f"Close window '{target}': {'Success' if ok else 'Failed'}"}],
        "isError": not ok,
    }


async def handle_maximize_window(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    target = args["target"]
    sock = server._resolve_socket(args)
    ok = await asyncio.to_thread(deps.maximize_window, target, **({"socket_path": sock} if sock else {}))
    return {
        "content": [{"type": "text", "text": f"Maximize window '{target}': {'Success' if ok else 'Failed'}"}],
        "isError": not ok,
    }


async def handle_minimize_window(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    target = args["target"]
    sock = server._resolve_socket(args)
    ok = await asyncio.to_thread(deps.minimize_window, target, **({"socket_path": sock} if sock else {}))
    return {
        "content": [{"type": "text", "text": f"Minimize window '{target}': {'Success' if ok else 'Failed'}"}],
        "isError": not ok,
    }


async def handle_wait_for_window(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    res = await asyncio.to_thread(
        deps.wait_for_window,
        args["query"],
        int(args.get("timeout_ms", 10000)),
        int(args.get("poll_interval_ms", 250)),
        **({"socket_path": sock} if sock else {}),
    )
    content = [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]
    if bool(args.get("return_screenshot", False)):
        await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": not bool(res.get("found", False)),
    }


async def handle_wait_for_screen_change(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    res = await asyncio.to_thread(
        deps.wait_for_screen_change,
        int(args.get("timeout_ms", 5000)),
        int(args.get("poll_interval_ms", 250)),
        int(args.get("min_distance", 4)),
        int(args.get("settle_ms", 0)),
        args.get("window"),
        args.get("output"),
        args.get("crop_rect"),
        **({"socket_path": sock} if sock else {}),
    )
    content = [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]
    if bool(args.get("return_screenshot", False)):
        await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": not bool(res.get("changed", False)),
    }


async def handle_mouse_move(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    x, y = server._resolve_coords(int(args["x"]), int(args["y"]), args, socket_path=sock)
    await asyncio.to_thread(deps.mouse_move, x, y, **({"socket_path": sock} if sock else {}))
    return {
        "content": [{"type": "text", "text": f"Moved cursor to ({x}, {y})"}],
        "isError": False,
    }


async def handle_mouse_click(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    x = args.get("x")
    y = args.get("y")
    if x is not None and y is not None:
        x, y = server._resolve_coords(int(x), int(y), args, socket_path=sock)
    else:
        if x is not None:
            x = int(x)
        if y is not None:
            y = int(y)
    btn = args.get("button", "left")
    cnt = int(args.get("count", 1))
    restore_cursor = bool(args.get("restore_cursor", False))

    await asyncio.to_thread(
        deps.mouse_click, x, y, btn, cnt, restore_cursor, **({"socket_path": sock} if sock else {})
    )
    info = f"Clicked {btn} button {cnt} time(s)"
    if x is not None and y is not None:
        info += f" at ({x}, {y})"
    if restore_cursor:
        info += " [Cursor Guard: cursor restored]"
    content = [{"type": "text", "text": info}]
    await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": False,
    }


async def handle_mouse_down(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    btn = args.get("button", "left")
    sock = server._resolve_socket(args)
    await asyncio.to_thread(deps.mouse_down, btn, **({"socket_path": sock} if sock else {}))
    return {
        "content": [{"type": "text", "text": f"Mouse button '{btn}' down"}],
        "isError": False,
    }


async def handle_mouse_up(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    btn = args.get("button", "left")
    sock = server._resolve_socket(args)
    await asyncio.to_thread(deps.mouse_up, btn, **({"socket_path": sock} if sock else {}))
    return {
        "content": [{"type": "text", "text": f"Mouse button '{btn}' up"}],
        "isError": False,
    }


async def handle_release_all_buttons(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    released = await asyncio.to_thread(deps.release_all_buttons)
    info = f"Released buttons: {released}" if released else "All mouse buttons were already released"
    return {
        "content": [{"type": "text", "text": info}],
        "isError": False,
    }


async def handle_mouse_drag(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    sx, sy = server._resolve_coords(int(args["start_x"]), int(args["start_y"]), args, socket_path=sock)
    ex, ey = server._resolve_coords(int(args["end_x"]), int(args["end_y"]), args, socket_path=sock)
    btn = args.get("button", "left")
    restore_cursor = bool(args.get("restore_cursor", False))
    await asyncio.to_thread(
        deps.mouse_drag, sx, sy, ex, ey, btn, 10, 20, restore_cursor, **({"socket_path": sock} if sock else {})
    )
    info = f"Dragged from ({sx}, {sy}) to ({ex}, {ey})"
    if restore_cursor:
        info += " [Cursor Guard: cursor restored]"
    return {
        "content": [{"type": "text", "text": info}],
        "isError": False,
    }


async def handle_mouse_scroll(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    direction = args.get("direction", "down")
    amount = int(args.get("amount", 2))
    x = args.get("x")
    y = args.get("y")
    if x is not None and y is not None:
        x, y = server._resolve_coords(int(x), int(y), args, socket_path=sock)
    else:
        x = int(x) if x is not None else None
        y = int(y) if y is not None else None
    await asyncio.to_thread(deps.mouse_scroll, direction, amount, x, y, **({"socket_path": sock} if sock else {}))
    info = f"Scrolled {direction} by {amount} units"
    if x is not None and y is not None:
        info += f" at ({x}, {y})"
    content = [{"type": "text", "text": info}]
    await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": False,
    }


async def handle_press_key(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    combo = args["key_combo"]
    restore_focus = bool(args.get("restore_focus", False))
    sock = server._resolve_socket(args)
    ok = await asyncio.to_thread(deps.press_key, combo, restore_focus, **({"socket_path": sock} if sock else {}))
    info = f"Pressed key '{combo}'"
    if restore_focus:
        info += " [Focus Guard: window focus restored]"
    content = [{"type": "text", "text": info}]
    if ok:
        await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": not ok,
    }


async def handle_type_text(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    text = args["text"]
    delay = int(args.get("delay_ms", 10))
    method = args.get("method", "auto")
    app_name = args.get("app_name")
    element = args.get("element")
    restore_focus = bool(args.get("restore_focus", False))
    sock = server._resolve_socket(args)

    ok = await asyncio.to_thread(
        deps.type_text,
        text,
        delay,
        method,
        app_name,
        element,
        restore_focus,
        **({"socket_path": sock} if sock else {}),
    )
    info = f"Typed {len(text)} characters (method: {method})"
    if app_name and element:
        info += f" via AT-SPI into '{element}' in '{app_name}' (Non-disruptive)"
    if restore_focus:
        info += " [Focus Guard: focus restored]"
    content = [{"type": "text", "text": info}]
    if ok:
        await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": not ok,
    }


async def handle_get_clipboard(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    text = await asyncio.to_thread(
        deps.get_clipboard,
        **({"socket_path": sock} if sock else {}),
    )
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps({"text": text, "has_text": text is not None}, ensure_ascii=False, indent=2),
            }
        ],
        "isError": False,
    }


async def handle_set_clipboard(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    text = str(args["text"])
    sock = server._resolve_socket(args)
    ok = await asyncio.to_thread(
        deps.copy_to_clipboard,
        text,
        **({"socket_path": sock} if sock else {}),
    )
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps({"success": bool(ok), "length": len(text)}, ensure_ascii=False, indent=2),
            }
        ],
        "isError": not bool(ok),
    }


async def handle_batch_actions(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    actions = args.get("actions")
    if not isinstance(actions, list) or not actions:
        raise ValueError("batch_actions requires a non-empty 'actions' list")
    if len(actions) > 20:
        raise ValueError("batch_actions supports at most 20 actions per call")

    stop_on_error = bool(args.get("stop_on_error", True))
    delay_ms = max(0, min(int(args.get("default_delay_ms", 50)), 5000))

    validated_steps: List[tuple[str, Dict[str, Any]]] = []
    for idx, step in enumerate(actions):
        if not isinstance(step, dict):
            raise ValueError(f"Action step {idx} must be an object")
        step_tool = step.get("tool")
        if not isinstance(step_tool, str) or not step_tool.strip():
            raise ValueError(f"Action step {idx} requires a non-empty string 'tool'")
        step_tool = step_tool.strip()
        if step_tool == "batch_actions":
            raise ValueError("Nested 'batch_actions' is not allowed")
        if step_tool not in server.tools:
            raise ValueError(f"Unknown or disabled tool in step {idx}: '{step_tool}'")
        raw_step_args = step.get("arguments")
        if raw_step_args is not None and not isinstance(raw_step_args, dict):
            raise ValueError(f"Action step {idx} 'arguments' must be an object")
        step_args = dict(raw_step_args or {})
        if args.get("desktop_id") and "desktop_id" not in step_args:
            step_args["desktop_id"] = args["desktop_id"]
        if args.get("socket_path") and "socket_path" not in step_args:
            step_args["socket_path"] = args["socket_path"]
        validated_steps.append((step_tool, step_args))

    step_results: List[Dict[str, Any]] = []
    any_error = False
    total = len(validated_steps)

    for idx, (step_tool, step_args) in enumerate(validated_steps):
        try:
            res = await server.execute_tool(step_tool, step_args)
            is_err = bool(res.get("isError", False))
            text_parts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
            summary = " | ".join(text_parts)[:300]
        except Exception as exc:
            is_err = True
            summary = str(exc)[:300]
        step_results.append({
            "index": idx,
            "tool": step_tool,
            "isError": is_err,
            "summary": summary,
        })
        if is_err:
            any_error = True
            if stop_on_error:
                break
        if delay_ms > 0 and idx < total - 1 and step_tool != "wait":
            await asyncio.sleep(delay_ms / 1000.0)

    payload = {
        "total": total,
        "completed": len(step_results),
        "any_error": any_error,
        "results": step_results,
    }
    content = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]
    await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": any_error,
    }


async def handle_wait(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    ms = max(0, min(int(args.get("ms", 500)), 30000))
    if ms > 0:
        await asyncio.sleep(ms / 1000.0)
    content = [{"type": "text", "text": f"Waited {ms} ms"}]
    await server._append_wait_and_screenshot(content, {"return_screenshot": args.get("return_screenshot", False)})
    return {
        "content": content,
        "isError": False,
    }


async def handle_set_accessibility_text(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    app = args["app_name"]
    element = args["element"]
    text = args["text"]
    ok = await asyncio.to_thread(deps.set_element_value, app, element, text)
    return {
        "content": [
            {
                "type": "text",
                "text": f"Set accessibility text on '{element}' in '{app}': {'Success' if ok else 'Failed'}",
            }
        ],
        "isError": not ok,
    }


async def handle_get_cursor_position(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    x, y = await asyncio.to_thread(deps.get_cursor_position)
    return {
        "content": [{"type": "text", "text": json.dumps({"x": x, "y": y})}],
        "isError": False,
    }


async def handle_get_screen_size(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    w, h = await asyncio.to_thread(deps.get_screen_size, **({"socket_path": sock} if sock else {}))
    payload: Dict[str, Any] = {"width": w, "height": h}
    try:
        geom = await asyncio.to_thread(deps.get_desktop_geometry, **({"socket_path": sock} if sock else {}))
        if geom.get("displays"):
            payload.update({
                "physical_width": geom["physical_width"],
                "physical_height": geom["physical_height"],
                "primary_scale": geom["primary_scale"],
                "displays_count": len(geom["displays"]),
            })
    except Exception:
        pass
    return {
        "content": [{"type": "text", "text": json.dumps(payload)}],
        "isError": False,
    }


async def handle_list_displays(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    geom = await asyncio.to_thread(deps.get_desktop_geometry, **({"socket_path": sock} if sock else {}))
    return {
        "content": [{"type": "text", "text": json.dumps(geom, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_list_accessible_apps(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    apps = await asyncio.to_thread(deps.list_accessible_apps)
    return {
        "content": [{"type": "text", "text": json.dumps(apps, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_get_accessibility_tree(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    app = args.get("app_name")
    depth = int(args.get("max_depth", 4))
    nodes = int(args.get("max_nodes", 150))
    tree = await asyncio.to_thread(deps.get_accessibility_tree, app, depth, nodes)
    return {
        "content": [{"type": "text", "text": json.dumps(tree, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_perform_accessibility_action(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    app = args["app_name"]
    element = args["element"]
    action = args.get("action")
    ok = await asyncio.to_thread(deps.perform_accessibility_action, app, element, action)
    return {
        "content": [{"type": "text", "text": f"Performed action on '{element}': {'Success' if ok else 'Failed'}"}],
        "isError": not ok,
    }


async def handle_create_isolated_desktop(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    res = await asyncio.to_thread(
        deps.create_isolated_desktop,
        name=args.get("name"),
        backend=str(args.get("backend", "auto")),
        width=int(args.get("width", 1280)),
        height=int(args.get("height", 720)),
        scale=float(args.get("scale", 1.0)),
    )
    return {
        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
        "isError": not res.get("success", False),
    }


async def handle_list_isolated_desktops(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    desktops = await asyncio.to_thread(deps.list_isolated_desktops)
    return {
        "content": [{"type": "text", "text": json.dumps(desktops, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_stop_isolated_desktop(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    desktop_id = str(args["desktop_id"])
    ok = await asyncio.to_thread(deps.stop_isolated_desktop, desktop_id)
    return {
        "content": [{"type": "text", "text": f"Stop isolated desktop '{desktop_id}': {'Success' if ok else 'Failed'}"}],
        "isError": not ok,
    }


async def handle_launch_isolated_app(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    command = args["command"]
    app_id = args.get("app_id")
    display = args.get("isolated_display")
    extra_kwargs: Dict[str, Any] = {}
    if args.get("desktop_id") is not None:
        extra_kwargs["desktop_id"] = args.get("desktop_id")
    if args.get("create_desktop"):
        extra_kwargs["create_desktop"] = True
    if args.get("desktop_backend"):
        extra_kwargs["desktop_backend"] = str(args["desktop_backend"])
    if args.get("sandbox"):
        extra_kwargs["sandbox"] = True
    if "sandbox_share_net" in args:
        extra_kwargs["sandbox_share_net"] = bool(args["sandbox_share_net"])
    res = await asyncio.to_thread(deps.launch_isolated_app, command, app_id, display, **extra_kwargs)
    return {
        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
        "isError": not res.get("success", False),
    }


async def handle_list_isolated_apps(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    active_apps = await asyncio.to_thread(deps.list_isolated_apps)
    return {
        "content": [{"type": "text", "text": json.dumps(active_apps, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_stop_isolated_app(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    pid = int(args["pid"])
    ok = await asyncio.to_thread(deps.stop_isolated_app, pid)
    return {
        "content": [{"type": "text", "text": f"Stop isolated application {pid}: {'Success' if ok else 'Failed'}"}],
        "isError": not ok,
    }


async def handle_list_workspaces(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    ws = await asyncio.to_thread(deps.list_workspaces)
    return {
        "content": [{"type": "text", "text": json.dumps(ws, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_switch_workspace(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    target = str(args["target"])
    ok = await asyncio.to_thread(deps.switch_workspace, target)
    content = [{"type": "text", "text": f"Switch workspace '{target}': {'Success' if ok else 'Not found'}"}]
    if ok:
        await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": not ok,
    }


async def handle_compositor_action(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    action = str(args["action"])
    ok = await asyncio.to_thread(deps.trigger_compositor_action, action)
    content = [{"type": "text", "text": f"Triggered compositor action '{action}': {'Success' if ok else 'Failed'}"}]
    if ok:
        await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": not ok,
    }


async def handle_get_keyboard_state(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    ks = await asyncio.to_thread(deps.get_keyboard_lock_state)
    return {
        "content": [{"type": "text", "text": json.dumps(ks, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_find_text(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    extra: Dict[str, Any] = {}
    if bool(args.get("active_window_only", False)):
        extra["active_window_only"] = True
    if sock:
        extra["socket_path"] = sock
    matches = await asyncio.to_thread(
        deps.find_text_on_screen,
        args["query"],
        bool(args.get("exact", False)),
        bool(args.get("case_sensitive", False)),
        float(args.get("min_confidence", 0.5)),
        args.get("window"),
        args.get("crop_rect"),
        **extra,
    )
    return {
        "content": [{"type": "text", "text": json.dumps(matches, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_click_text(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    res = await asyncio.to_thread(
        deps.click_text,
        args["query"],
        str(args.get("button", "left")),
        int(args.get("count", 1)),
        bool(args.get("exact", False)),
        int(args.get("occurrence", 0)),
        float(args.get("min_confidence", 0.5)),
        args.get("crop_rect"),
        bool(args.get("restore_cursor", False)),
        **({"socket_path": sock} if sock else {}),
    )
    content = [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]
    if res.get("success"):
        await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": not res.get("success", False),
    }


async def handle_wait_for_text(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    extra: Dict[str, Any] = {}
    if bool(args.get("active_window_only", False)):
        extra["active_window_only"] = True
    if sock:
        extra["socket_path"] = sock
    res = await asyncio.to_thread(
        deps.wait_for_text,
        args["query"],
        float(args.get("timeout_s", 10.0)),
        float(args.get("poll_interval_s", 0.5)),
        bool(args.get("exact", False)),
        float(args.get("min_confidence", 0.5)),
        args.get("window"),
        args.get("crop_rect"),
        **extra,
    )
    content = [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]
    if res.get("found"):
        ss_args = {"return_screenshot": args.get("return_screenshot", False)}
        for k in ("desktop_id", "socket_path"):
            if k in args:
                ss_args[k] = args[k]
        await server._append_wait_and_screenshot(content, ss_args)
    return {
        "content": content,
        "isError": not res.get("found", False),
    }


async def handle_click_mark(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    mark_id = int(args["mark_id"])
    mark = deps.get_som_mark(mark_id)
    if mark is None:
        return {
            "content": [{"type": "text", "text": f"SoM mark #{mark_id} not found (call screenshot with som=true first)"}],
            "isError": True,
        }
    if mark.get("click_mark_supported") is False:
        return {
            "content": [{
                "type": "text",
                "text": (
                    f"SoM mark #{mark_id} uses window-local coordinates (window desktop offset unavailable), "
                    "so click_mark cannot target it safely. Call full-screen screenshot(som=true) or use click_text instead."
                ),
            }],
            "isError": True,
        }
    btn = str(args.get("button", "left"))
    cnt = int(args.get("count", 1))
    rc = bool(args.get("restore_cursor", False))
    await asyncio.to_thread(deps.mouse_click, mark["logical_center_x"], mark["logical_center_y"], btn, cnt, rc)
    content = [{"type": "text", "text": json.dumps({"success": True, "mark": mark}, ensure_ascii=False, indent=2)}]
    await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": False,
    }


async def handle_locate_element(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    matches = await asyncio.to_thread(
        deps.locate_element_on_screen,
        args["query"],
        args.get("window"),
        bool(args.get("active_window_only", False)),
        args.get("crop_rect"),
        **({"socket_path": sock} if sock else {}),
    )
    return {
        "content": [{"type": "text", "text": json.dumps(matches, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


async def handle_click_element(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    sock = server._resolve_socket(args)
    res = await asyncio.to_thread(
        deps.click_element,
        args["query"],
        str(args.get("button", "left")),
        int(args.get("count", 1)),
        int(args.get("occurrence", 0)),
        args.get("window"),
        bool(args.get("active_window_only", False)),
        args.get("crop_rect"),
        bool(args.get("restore_cursor", False)),
        **({"socket_path": sock} if sock else {}),
    )
    content = [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]
    if res.get("success"):
        await server._append_wait_and_screenshot(content, args)
    return {
        "content": content,
        "isError": not res.get("success", False),
    }


async def handle_doctor(server: Any, args: Dict[str, Any], deps: Any) -> Dict[str, Any]:
    rep = await asyncio.to_thread(deps.doctor_report)
    md = deps.format_doctor_report(rep)
    return {
        "content": [{"type": "text", "text": md}],
        "isError": False,
    }


TOOL_HANDLERS: Dict[str, ToolHandler] = {
    "screenshot": handle_screenshot,
    "list_windows": handle_list_windows,
    "get_active_window": handle_get_active_window,
    "focus_window": handle_focus_window,
    "open_app": handle_open_app,
    "close_window": handle_close_window,
    "maximize_window": handle_maximize_window,
    "minimize_window": handle_minimize_window,
    "wait_for_window": handle_wait_for_window,
    "wait_for_screen_change": handle_wait_for_screen_change,
    "mouse_move": handle_mouse_move,
    "mouse_click": handle_mouse_click,
    "mouse_down": handle_mouse_down,
    "mouse_up": handle_mouse_up,
    "release_all_buttons": handle_release_all_buttons,
    "mouse_drag": handle_mouse_drag,
    "mouse_scroll": handle_mouse_scroll,
    "press_key": handle_press_key,
    "type_text": handle_type_text,
    "get_clipboard": handle_get_clipboard,
    "set_clipboard": handle_set_clipboard,
    "batch_actions": handle_batch_actions,
    "wait": handle_wait,
    "set_accessibility_text": handle_set_accessibility_text,
    "get_cursor_position": handle_get_cursor_position,
    "get_screen_size": handle_get_screen_size,
    "list_displays": handle_list_displays,
    "list_accessible_apps": handle_list_accessible_apps,
    "get_accessibility_tree": handle_get_accessibility_tree,
    "perform_accessibility_action": handle_perform_accessibility_action,
    "create_isolated_desktop": handle_create_isolated_desktop,
    "list_isolated_desktops": handle_list_isolated_desktops,
    "stop_isolated_desktop": handle_stop_isolated_desktop,
    "launch_isolated_app": handle_launch_isolated_app,
    "list_isolated_apps": handle_list_isolated_apps,
    "stop_isolated_app": handle_stop_isolated_app,
    "list_workspaces": handle_list_workspaces,
    "switch_workspace": handle_switch_workspace,
    "compositor_action": handle_compositor_action,
    "get_keyboard_state": handle_get_keyboard_state,
    "find_text": handle_find_text,
    "click_text": handle_click_text,
    "wait_for_text": handle_wait_for_text,
    "click_mark": handle_click_mark,
    "locate_element": handle_locate_element,
    "click_element": handle_click_element,
    "doctor": handle_doctor,
}
