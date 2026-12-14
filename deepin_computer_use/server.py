"""Model Context Protocol (MCP) Server for Deepin OS V25 (Treeland Wayland)."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
import traceback
from typing import Any, Dict, List, Optional

from . import __version__
from .atspi import (
    get_accessibility_tree,
    list_accessible_apps,
    perform_accessibility_action,
    set_element_value,
)
from .diagnostics import doctor_report, format_doctor_report
from .input import (
    copy_to_clipboard,
    get_clipboard,
    get_cursor_position,
    mouse_click,
    mouse_down,
    mouse_drag,
    mouse_move,
    mouse_scroll,
    mouse_up,
    press_key,
    release_all_buttons,
    type_text,
)
from .isolation import (
    create_isolated_desktop,
    launch_isolated_app,
    list_isolated_apps,
    list_isolated_desktops,
    resolve_desktop_socket,
    stop_isolated_app,
    stop_isolated_desktop,
)
from .safety import HITL_CONFIRMABLE_TOOLS, AuditLogger, evaluate_action_risk
from .screenshot import capture_screenshot, get_screen_size, map_image_to_logical, wait_for_screen_change
from .tool_handlers import TOOL_HANDLERS
from .tool_schemas import TOOL_GROUPS, TOOLS_DEFINITIONS, get_enabled_tools
from .vision import click_element, click_text, find_text_on_screen, get_som_mark, locate_element_on_screen, wait_for_text
from .wayland.input_state import get_keyboard_lock_state
from .wayland.outputs import get_desktop_geometry
from .wayland.workspaces import (
    SAFE_COMPOSITOR_ACTIONS,
    list_workspaces,
    switch_workspace,
    trigger_compositor_action,
)
from .windowing import (
    close_window,
    focus_window,
    get_active_window,
    list_windows,
    maximize_window,
    minimize_window,
    open_app,
    wait_for_window,
)

logger = logging.getLogger("deepin_computer_use")

SERVER_NAME = "deepin-computer-use"
SERVER_VERSION = __version__
PROTOCOL_VERSION = "2024-11-05"


class MCPServer:
    """Async MCP Server implementation over standard I/O."""

    def __init__(self):
        self.tool_definitions = get_enabled_tools()
        self.tools = {tool["name"]: tool for tool in self.tool_definitions}
        self.audit_logger = AuditLogger()

    async def handle_request(self, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params", {})

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {
                            "listChanged": False,
                        },
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": SERVER_VERSION,
                    },
                },
            }

        elif method and method.startswith("notifications/") and "id" not in request:
            return None

        elif method == "ping":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {},
            }

        elif method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": self.tool_definitions,
                },
            }

        elif method == "tools/call":
            tool_name = params.get("name")
            tool_args = params.get("arguments", {})

            if tool_name not in self.tools:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32601,
                        "message": f"Method not found: '{tool_name}'",
                    },
                }

            risk = evaluate_action_risk(tool_name, tool_args)
            if risk.get("needs_user_confirmation"):
                self.audit_logger.record(
                    tool_name,
                    tool_args,
                    is_error=False,
                    needs_confirmation=True,
                    result_summary=risk.get("reason", ""),
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(risk, ensure_ascii=False, indent=2),
                            }
                        ],
                        "isError": False,
                    },
                }

            t0 = time.monotonic()
            try:
                res = await self.execute_tool(tool_name, tool_args)
                dur_ms = (time.monotonic() - t0) * 1000.0
                content_items = res.get("content", [])
                text_parts = [c.get("text", "") for c in content_items if c.get("type") == "text"]
                img_item = next((c for c in content_items if c.get("type") == "image"), None)
                img_b64 = img_item.get("data") if img_item else None
                img_mime = img_item.get("mimeType") if img_item else None
                self.audit_logger.record(
                    tool_name,
                    tool_args,
                    is_error=bool(res.get("isError", False)),
                    duration_ms=dur_ms,
                    result_summary=" | ".join(text_parts),
                    image_b64=img_b64,
                    image_mime=img_mime,
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": res,
                }
            except Exception as e:
                dur_ms = (time.monotonic() - t0) * 1000.0
                self.audit_logger.record(
                    tool_name,
                    tool_args,
                    is_error=True,
                    duration_ms=dur_ms,
                    result_summary=str(e),
                )
                logger.error(f"Error executing tool '{tool_name}': {e}\n{traceback.format_exc()}")
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": f"Error executing {tool_name}: {e}",
                            }
                        ],
                        "isError": True,
                    },
                }

        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32601,
                    "message": f"Unhandled method: {method}",
                },
            }

    async def _append_wait_and_screenshot(
        self, content: List[Dict[str, Any]], args: Dict[str, Any]
    ) -> None:
        wait_ms = max(0, min(int(args.get("wait_ms", 0)), 10000))
        if wait_ms > 0:
            await asyncio.sleep(wait_ms / 1000.0)
        if bool(args.get("return_screenshot", False)):
            sock = self._resolve_socket(args)
            res = await asyncio.to_thread(
                capture_screenshot,
                max_width=int(args.get("screenshot_max_width", 1280)),
                max_height=int(args.get("screenshot_max_height", 800)),
                output_format=str(args.get("screenshot_format", "jpeg")),
                quality=int(args.get("screenshot_quality", 75)),
                include_cursor=True,
                **({"socket_path": sock} if sock else {}),
            )
            meta = {k: v for k, v in res.items() if k not in ("base64_data", "data_url")}
            content.extend([
                {
                    "type": "image",
                    "data": res["base64_data"],
                    "mimeType": res["mime_type"],
                },
                {
                    "type": "text",
                    "text": json.dumps(meta, indent=2),
                },
            ])

    @staticmethod
    def _resolve_socket(args: Dict[str, Any]) -> Optional[str]:
        if args.get("socket_path"):
            return str(args["socket_path"])
        if args.get("desktop_id"):
            return resolve_desktop_socket(str(args["desktop_id"]))
        return None

    @staticmethod
    def _resolve_coords(
        x: int,
        y: int,
        args: Dict[str, Any],
        socket_path: Optional[str] = None,
    ) -> tuple[int, int]:
        space = args.get("coordinate_space")
        if space == "image":
            return map_image_to_logical(x, y)
        if space == "normalized":
            w, h = get_screen_size(socket_path=socket_path) if socket_path else get_screen_size()
            cx = max(0.0, min(1000.0, float(x)))
            cy = max(0.0, min(1000.0, float(y)))
            return int(round(cx / 1000.0 * w)), int(round(cy / 1000.0 * h))
        return x, y

    async def execute_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the requested tool and format result in MCP Content format."""
        handler = TOOL_HANDLERS.get(name)
        if handler is None:
            raise ValueError(f"Unknown tool: '{name}'")
        return await handler(self, args, sys.modules[__name__])


async def run_stdio_server():
    """Run MCP server reading JSON-RPC lines from stdin and writing to stdout."""
    server = MCPServer()
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=16 * 1024 * 1024)
    protocol = asyncio.StreamReaderProtocol(reader)
    await loop.connect_read_pipe(lambda: protocol, sys.stdin)

    while True:
        line = await reader.readline()
        if not line:
            break

        line_str = line.decode("utf-8", errors="replace").strip()
        if not line_str:
            continue

        try:
            req = json.loads(line_str)
        except json.JSONDecodeError as e:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32700,
                    "message": f"Parse error: {e}",
                },
            }
            sys.stdout.write(json.dumps(err_resp) + "\n")
            sys.stdout.flush()
            continue

        if not isinstance(req, dict):
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32600,
                    "message": "Invalid Request: expected JSON object",
                },
            }
            sys.stdout.write(json.dumps(err_resp) + "\n")
            sys.stdout.flush()
            continue

        try:
            resp = await server.handle_request(req)
            if resp is not None:
                out = json.dumps(resp, ensure_ascii=False) + "\n"
                sys.stdout.write(out)
                sys.stdout.flush()
        except Exception as e:
            logger.error(f"Internal error handling request: {e}\n{traceback.format_exc()}")
            err_resp = {
                "jsonrpc": "2.0",
                "id": req.get("id"),
                "error": {
                    "code": -32603,
                    "message": f"Internal error: {e}",
                },
            }
            sys.stdout.write(json.dumps(err_resp) + "\n")
            sys.stdout.flush()
