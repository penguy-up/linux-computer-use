"""Model Context Protocol (MCP) Server for Deepin OS V25 (Treeland Wayland)."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
import traceback
from typing import Any, Callable, Coroutine, Dict, List, Optional

from . import __version__
from .atspi import (
    get_accessibility_tree,
    list_accessible_apps,
    perform_accessibility_action,
    set_element_value,
)
from .diagnostics import doctor_report, format_doctor_report
from .input import (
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
from .safety import AuditLogger, evaluate_action_risk
from .screenshot import capture_screenshot, get_screen_size, map_image_to_logical
from .vision import click_text, find_text_on_screen, get_som_mark, wait_for_text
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
)

logger = logging.getLogger("deepin_computer_use")

SERVER_NAME = "deepin-computer-use"
SERVER_VERSION = __version__
PROTOCOL_VERSION = "2024-11-05"


TOOLS_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "screenshot",
        "description": "Capture the Wayland screen and return a viewable, size-bounded image with coordinate metadata.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_width": {
                    "type": "integer",
                    "description": "Maximum width for the returned image (default: 1920).",
                },
                "max_height": {
                    "type": "integer",
                    "description": "Maximum height for the returned image (default: 1080).",
                },
                "scale": {
                    "type": "number",
                    "description": "Optional explicit scaling factor, e.g. 0.5 for half resolution.",
                },
                "format": {
                    "type": "string",
                    "enum": ["png", "jpeg"],
                    "description": "Image format ('png' or 'jpeg', default: 'png').",
                },
                "quality": {
                    "type": "integer",
                    "description": "JPEG quality from 1 to 95 (default: 80).",
                },
                "crop_rect": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "width": {"type": "integer"},
                        "height": {"type": "integer"},
                    },
                    "required": ["x", "y", "width", "height"],
                    "description": "Optional bounding box to crop before scaling.",
                },
                "include_cursor": {
                    "type": "boolean",
                    "description": "Whether to draw mouse cursor in screenshot (default: false).",
                },
                "window": {
                    "type": "string",
                    "description": "Optional window app_id, title substring, or identifier to capture in the background (even if occluded) via ext-image-copy-capture-v1.",
                },
                "output": {
                    "type": "string",
                    "description": "Optional display output name (e.g. 'eDP-1', 'DP-1') to capture.",
                },
                "align_logical": {
                    "type": "boolean",
                    "description": "Align full-screen image dimensions to logical desktop coordinates so image pixels match mouse coordinates 1:1 (default: true).",
                },
                "som": {
                    "type": "boolean",
                    "description": "If true, overlay numbered Set-of-Mark (SoM) bounding boxes from AT-SPI and local OCR onto the screenshot and include `som_marks` metadata (default: false).",
                },
                "som_sources": {
                    "type": "string",
                    "enum": ["auto", "both", "atspi", "ocr"],
                    "description": "Which sources to include when `som=true` ('auto' skips OCR when AT-SPI already finds sufficient controls; default: 'auto').",
                },
                "desktop_id": {
                    "type": "string",
                    "description": "Optional isolated virtual desktop ID (from create_isolated_desktop).",
                },
                "socket_path": {
                    "type": "string",
                    "description": "Optional explicit Wayland socket path.",
                },
            },
        },
    },
    {
        "name": "list_windows",
        "description": "List all active desktop windows on Treeland compositor with their app_id and titles.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
        },
    },
    {
        "name": "get_active_window",
        "description": "Get the application name and window title of the currently focused/active desktop window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
        },
    },
    {
        "name": "focus_window",
        "description": "Activate and bring a window to the front using stable identifier, app_id, process_name, or window title substring.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "The window identifier, app_id (e.g. 'google-chrome'), process_name, or title substring (e.g. 'Chrome').",
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "Optional delay in milliseconds after focusing before returning (default: 0, max: 10000).",
                },
                "return_screenshot": {
                    "type": "boolean",
                    "description": "If true, attach a fresh screenshot after focusing (and optional wait_ms).",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["target"],
        },
    },
    {
        "name": "open_app",
        "description": "Open, wake from tray/dock, or focus a desktop application by name, .desktop ID, or binary (equivalent to macOS 'open -a').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app": {
                    "type": "string",
                    "description": "Application name, .desktop ID, or binary (e.g. 'wechat', '微信', 'com.tencent.wechat', 'google-chrome').",
                },
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional command-line arguments when launching a new instance.",
                },
                "wait_for_window": {
                    "type": "boolean",
                    "description": "Whether to wait for and focus the application window (default: true).",
                },
                "timeout_s": {
                    "type": "number",
                    "description": "Maximum seconds to wait for the window to appear (default: 8.0).",
                },
            },
            "required": ["app"],
        },
    },
    {
        "name": "close_window",
        "description": "Close a window by stable identifier, app_id, or title substring.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "The window identifier, app_id, or title of the window to close.",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["target"],
        },
    },
    {
        "name": "maximize_window",
        "description": "Maximize a window by stable identifier, app_id, or title substring.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "The window identifier, app_id, or title."},
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["target"],
        },
    },
    {
        "name": "minimize_window",
        "description": "Minimize a window by stable identifier, app_id, or title substring.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "The window identifier, app_id, or title."},
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["target"],
        },
    },
    {
        "name": "mouse_move",
        "description": "Move the mouse cursor to absolute screen coordinates (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer", "description": "Target X coordinate in pixels."},
                "y": {"type": "integer", "description": "Target Y coordinate in pixels."},
                "coordinate_space": {
                    "type": "string",
                    "enum": ["logical", "image", "normalized"],
                    "description": "Coordinate space of (x, y): 'logical' (default), 'image' (from last screenshot), or 'normalized' (0..1000 relative to screen).",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "mouse_click",
        "description": "Click the mouse at current or specified coordinate. Prefer 'normalized' (0..1000) when estimating visual coordinates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer", "description": "Optional X coordinate to click."},
                "y": {"type": "integer", "description": "Optional Y coordinate to click."},
                "coordinate_space": {
                    "type": "string",
                    "enum": ["logical", "image", "normalized"],
                    "description": "Coordinate space of (x, y): 'logical' (default), 'image' (from last screenshot), or 'normalized' (0..1000 relative to screen).",
                },
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "description": "Mouse button to click (default: 'left').",
                },
                "count": {
                    "type": "integer",
                    "description": "Click count (1 for single, 2 for double, 3 for triple; default: 1).",
                },
                "restore_cursor": {
                    "type": "boolean",
                    "description": "If true, snap cursor back to its previous position immediately after clicking (Cursor Guard) to avoid hijacking user cursor.",
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "Optional delay in milliseconds after clicking (default: 0, max: 10000).",
                },
                "return_screenshot": {
                    "type": "boolean",
                    "description": "If true, attach a fresh screenshot after clicking (and optional wait_ms).",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
        },
    },
    {
        "name": "mouse_down",
        "description": "Press and hold a mouse button.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "description": "Mouse button to press down (default: 'left').",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
        },
    },
    {
        "name": "mouse_up",
        "description": "Release a previously held mouse button.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "description": "Mouse button to release (default: 'left').",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
        },
    },
    {
        "name": "release_all_buttons",
        "description": "Release all mouse buttons that are currently marked as held down (safety cleanup).",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "mouse_drag",
        "description": "Click, drag from (start_x, start_y) to (end_x, end_y), and release.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start_x": {"type": "integer", "description": "Start X coordinate."},
                "start_y": {"type": "integer", "description": "Start Y coordinate."},
                "end_x": {"type": "integer", "description": "End X coordinate."},
                "end_y": {"type": "integer", "description": "End Y coordinate."},
                "coordinate_space": {
                    "type": "string",
                    "enum": ["logical", "image", "normalized"],
                    "description": "Coordinate space of coordinates: 'logical' (default), 'image', or 'normalized' (0..1000).",
                },
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "description": "Button to drag with (default: 'left').",
                },
                "restore_cursor": {
                    "type": "boolean",
                    "description": "If true, snap cursor back to start coordinate after drag completes (Cursor Guard).",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["start_x", "start_y", "end_x", "end_y"],
        },
    },
    {
        "name": "mouse_scroll",
        "description": "Scroll mouse wheel vertically or horizontally, optionally at (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "direction": {
                    "type": "string",
                    "enum": ["up", "down", "left", "right"],
                    "description": "Scroll direction (default: 'down').",
                },
                "amount": {
                    "type": "integer",
                    "description": "Number of scroll steps/clicks (default: 2).",
                },
                "x": {"type": "integer", "description": "Optional X coordinate to move cursor before scrolling."},
                "y": {"type": "integer", "description": "Optional Y coordinate to move cursor before scrolling."},
                "coordinate_space": {
                    "type": "string",
                    "enum": ["logical", "image", "normalized"],
                    "description": "Coordinate space of (x, y): 'logical' (default), 'image', or 'normalized' (0..1000).",
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "Optional delay in milliseconds after scrolling (default: 0, max: 10000).",
                },
                "return_screenshot": {
                    "type": "boolean",
                    "description": "If true, attach a fresh screenshot after scrolling.",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
        },
    },
    {
        "name": "press_key",
        "description": "Press a key or key combination (e.g. 'Ctrl+F', 'Ctrl+C', 'Super', 'Alt+Tab', 'Return', 'Escape'). Prefer keyboard shortcuts after confirming target window focus.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "key_combo": {
                    "type": "string",
                    "description": "Key or combo, joined by '+'. E.g. 'ctrl+c', 'Return', 'alt+F4', 'super'.",
                },
                "restore_focus": {
                    "type": "boolean",
                    "description": "If true, restore active window focus back to user's window after pressing key (Focus Guard).",
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "Optional delay in milliseconds after pressing key (default: 0, max: 10000).",
                },
                "return_screenshot": {
                    "type": "boolean",
                    "description": "If true, attach a fresh screenshot after pressing key.",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["key_combo"],
        },
    },
    {
        "name": "type_text",
        "description": "Type literal text into the focused window or direct to an accessible element.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "The text to type."},
                "delay_ms": {
                    "type": "integer",
                    "description": "Inter-character delay in milliseconds (default: 10).",
                },
                "method": {
                    "type": "string",
                    "enum": ["auto", "atspi", "type", "clipboard"],
                    "description": "Typing method: 'auto' (default), 'atspi' (semantic direct injection without stealing focus), 'type' (keystroke emulation), or 'clipboard' (Ctrl+V).",
                },
                "app_name": {
                    "type": "string",
                    "description": "Optional application name for direct semantic AT-SPI typing without stealing focus.",
                },
                "element": {
                    "type": "string",
                    "description": "Optional element name, selector, or node ID for direct semantic AT-SPI typing.",
                },
                "restore_focus": {
                    "type": "boolean",
                    "description": "If true, restore active window focus back to user's window after typing (Focus Guard).",
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "Optional delay in milliseconds after typing (default: 0, max: 10000).",
                },
                "return_screenshot": {
                    "type": "boolean",
                    "description": "If true, attach a fresh screenshot after typing.",
                },
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["text"],
        },
    },
    {
        "name": "wait",
        "description": "Wait for a specified number of milliseconds (e.g. while UI animations or network requests settle), optionally returning a fresh screenshot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ms": {
                    "type": "integer",
                    "description": "Milliseconds to wait (default: 500, max: 30000).",
                },
                "return_screenshot": {
                    "type": "boolean",
                    "description": "If true, attach a fresh screenshot after waiting.",
                },
            },
        },
    },
    {
        "name": "set_accessibility_text",
        "description": "Set text directly on an editable element via AT-SPI accessibility bus. Completely non-disruptive: does NOT move physical mouse cursor and does NOT steal window focus.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app_name": {
                    "type": "string",
                    "description": "Application name on AT-SPI bus (e.g. 'deepin-editor', 'google-chrome').",
                },
                "element": {
                    "type": "string",
                    "description": "Element name, selector, or numeric node ID.",
                },
                "text": {
                    "type": "string",
                    "description": "Text value to set into the element.",
                },
            },
            "required": ["app_name", "element", "text"],
        },
    },
    {
        "name": "get_cursor_position",
        "description": "Get current mouse cursor coordinate (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "get_screen_size",
        "description": "Get logical and physical desktop dimensions and primary display scale.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
        },
    },
    {
        "name": "list_displays",
        "description": "List all active displays with logical/physical resolutions, positions, and HiDPI fractional scales.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
        },
    },
    {
        "name": "list_accessible_apps",
        "description": "List all applications registered on the Linux AT-SPI accessibility bus.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "get_accessibility_tree",
        "description": "Get accessibility node tree (widgets, buttons, labels, coordinates) for an app or whole desktop.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app_name": {
                    "type": "string",
                    "description": "Optional target application name (e.g. 'Chrome', 'Editor').",
                },
                "max_depth": {
                    "type": "integer",
                    "description": "Maximum tree depth to traverse (default: 4).",
                },
                "max_nodes": {
                    "type": "integer",
                    "description": "Maximum number of nodes to return (default: 150).",
                },
            },
        },
    },
    {
        "name": "perform_accessibility_action",
        "description": "Perform a semantic action (e.g. click, press) directly on an accessible element without moving the physical mouse or stealing window focus.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app_name": {"type": "string", "description": "Application name."},
                "element": {"type": "string", "description": "Element name, label, or node ID."},
                "action": {"type": "string", "description": "Action name (e.g. 'click', default: primary action)."},
            },
            "required": ["app_name", "element"],
        },
    },
    {
        "name": "create_isolated_desktop",
        "description": "Start a true headless Wayland virtual desktop with an isolated WAYLAND_DISPLAY and seat for zero-conflict background execution.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Optional desktop identifier name."},
                "backend": {
                    "type": "string",
                    "enum": ["auto", "labwc", "sway", "treeland", "weston"],
                    "description": "Headless compositor backend (default: 'auto').",
                },
                "width": {"type": "integer", "description": "Virtual output width in pixels (default: 1280)."},
                "height": {"type": "integer", "description": "Virtual output height in pixels (default: 720)."},
                "scale": {"type": "number", "description": "Virtual output scale (default: 1.0)."},
            },
        },
    },
    {
        "name": "list_isolated_desktops",
        "description": "List all active headless isolated Wayland virtual desktops.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "stop_isolated_desktop",
        "description": "Stop a running headless isolated virtual desktop by desktop_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "desktop_id": {"type": "string", "description": "The desktop_id returned by create_isolated_desktop."},
            },
            "required": ["desktop_id"],
        },
    },
    {
        "name": "launch_isolated_app",
        "description": "Launch an application in an isolated environment/display (optionally inside a headless virtual desktop and bubblewrap sandbox).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Shell command to run (e.g. 'google-chrome --new-window').",
                },
                "app_id": {
                    "type": "string",
                    "description": "Optional application identifier.",
                },
                "isolated_display": {
                    "type": "string",
                    "description": "Optional custom WAYLAND_DISPLAY socket.",
                },
                "desktop_id": {
                    "type": "string",
                    "description": "Optional isolated virtual desktop ID to run inside.",
                },
                "create_desktop": {
                    "type": "boolean",
                    "description": "If true and no desktop_id is provided, auto-create a dedicated headless virtual desktop.",
                },
                "desktop_backend": {
                    "type": "string",
                    "enum": ["auto", "labwc", "sway", "treeland", "weston"],
                    "description": "Compositor backend when create_desktop=true (default: 'auto').",
                },
                "sandbox": {
                    "type": "boolean",
                    "description": "If true, wrap process in bubblewrap (bwrap) PID/filesystem sandbox.",
                },
                "sandbox_share_net": {
                    "type": "boolean",
                    "description": "Allow network access inside bwrap sandbox (default: true).",
                },
            },
            "required": ["command"],
        },
    },
    {
        "name": "list_isolated_apps",
        "description": "List all active isolated applications running in background sandboxes.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "stop_isolated_app",
        "description": "Stop/terminate a running isolated application by PID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pid": {
                    "type": "integer",
                    "description": "Process ID of the isolated application to terminate.",
                },
            },
            "required": ["pid"],
        },
    },
    {
        "name": "list_workspaces",
        "description": "List virtual workspaces on Treeland compositor via ext_workspace_manager_v1.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "switch_workspace",
        "description": "Switch to a virtual workspace by name, id, 1-based index, or 'prev'/'next'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Workspace name, id, 1-based index (e.g. '1', '2'), or 'prev'/'next'.",
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "Optional delay in milliseconds after switching before returning (default: 0, max: 10000).",
                },
                "return_screenshot": {
                    "type": "boolean",
                    "description": "If true, attach a fresh screenshot after switching workspace.",
                },
            },
            "required": ["target"],
        },
    },
    {
        "name": "compositor_action",
        "description": "Trigger a safe Treeland compositor shell action (e.g. show_desktop, toggle_multitask_view, workspace_1..12, zoom_in/out/reset).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": sorted(SAFE_COMPOSITOR_ACTIONS.keys()),
                    "description": "Safe compositor action name to trigger.",
                },
                "wait_ms": {
                    "type": "integer",
                    "description": "Optional delay in milliseconds after action before returning (default: 0, max: 10000).",
                },
                "return_screenshot": {
                    "type": "boolean",
                    "description": "If true, attach a fresh screenshot after triggering the action.",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "get_keyboard_state",
        "description": "Get global Caps Lock and Num Lock state via Treeland keyboard state notify protocol.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "find_text",
        "description": "Locate text on screen (or inside a single window via `window` / `active_window_only=true` to avoid background window noise) using local RapidOCR.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Text to search for."},
                "exact": {"type": "boolean", "description": "Require exact text match (default: false)."},
                "case_sensitive": {"type": "boolean", "description": "Case-sensitive match (default: false)."},
                "min_confidence": {"type": "number", "description": "Minimum OCR confidence 0..1 (default: 0.5)."},
                "window": {"type": "string", "description": "Optional window app_id, title substring, or identifier."},
                "active_window_only": {"type": "boolean", "description": "If true and `window` is omitted, restrict OCR to the currently active window only (default: false)."},
                "crop_rect": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "width": {"type": "integer"},
                        "height": {"type": "integer"},
                    },
                    "required": ["x", "y", "width", "height"],
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "click_text",
        "description": "Find text on screen via local RapidOCR and click its center.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Text to locate and click."},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "description": "Mouse button (default: 'left')."},
                "count": {"type": "integer", "description": "Click count (default: 1)."},
                "exact": {"type": "boolean", "description": "Require exact text match (default: false)."},
                "occurrence": {"type": "integer", "description": "0-based match index to click (default: 0)."},
                "min_confidence": {"type": "number", "description": "Minimum OCR confidence 0..1 (default: 0.5)."},
                "crop_rect": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "width": {"type": "integer"},
                        "height": {"type": "integer"},
                    },
                    "required": ["x", "y", "width", "height"],
                },
                "restore_cursor": {"type": "boolean", "description": "Restore cursor after click (default: false)."},
                "wait_ms": {"type": "integer", "description": "Optional delay in ms after clicking."},
                "return_screenshot": {"type": "boolean", "description": "If true, attach a fresh screenshot after clicking."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "wait_for_text",
        "description": "Poll screen (or a single window) via local RapidOCR until target text appears or timeout expires. Prefer this over blind `wait` when waiting for UI loads.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Text to wait for."},
                "timeout_s": {"type": "number", "description": "Max seconds to wait (default: 10.0)."},
                "poll_interval_s": {"type": "number", "description": "Seconds between OCR polls (default: 0.5)."},
                "exact": {"type": "boolean", "description": "Require exact text match (default: false)."},
                "min_confidence": {"type": "number", "description": "Minimum OCR confidence 0..1 (default: 0.5)."},
                "window": {"type": "string", "description": "Optional window app_id, title substring, or identifier."},
                "active_window_only": {"type": "boolean", "description": "If true and `window` is omitted, restrict OCR polling to the currently active window only (default: false)."},
                "crop_rect": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "width": {"type": "integer"},
                        "height": {"type": "integer"},
                    },
                    "required": ["x", "y", "width", "height"],
                },
                "return_screenshot": {"type": "boolean", "description": "If true, attach a fresh screenshot when done."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "click_mark",
        "description": "Click a numbered Set-of-Mark (SoM) element from the most recent `screenshot(som=true)` call.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mark_id": {"type": "integer", "description": "1-based SoM mark ID from the last annotated screenshot."},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "description": "Mouse button (default: 'left')."},
                "count": {"type": "integer", "description": "Click count (default: 1)."},
                "restore_cursor": {"type": "boolean", "description": "Restore cursor after click (default: false)."},
                "wait_ms": {"type": "integer", "description": "Optional delay in ms after clicking."},
                "return_screenshot": {"type": "boolean", "description": "If true, attach a fresh screenshot after clicking."},
            },
            "required": ["mark_id"],
        },
    },
    {
        "name": "doctor",
        "description": "Run Deepin V25 Wayland (Treeland) integration health diagnostics.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


class MCPServer:
    """Async MCP Server implementation over standard I/O."""

    def __init__(self):
        self.tools = {tool["name"]: tool for tool in TOOLS_DEFINITIONS}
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
                    "tools": TOOLS_DEFINITIONS,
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
                img_b64 = next((c.get("data") for c in content_items if c.get("type") == "image"), None)
                self.audit_logger.record(
                    tool_name,
                    tool_args,
                    is_error=bool(res.get("isError", False)),
                    duration_ms=dur_ms,
                    result_summary=" | ".join(text_parts),
                    image_b64=img_b64,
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
        if name == "screenshot":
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
            sock = self._resolve_socket(args)

            res = await asyncio.to_thread(
                capture_screenshot,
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

        elif name == "list_windows":
            sock = self._resolve_socket(args)
            windows = await asyncio.to_thread(list_windows, **({"socket_path": sock} if sock else {}))
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(windows, ensure_ascii=False, indent=2),
                    }
                ],
                "isError": False,
            }

        elif name == "get_active_window":
            sock = self._resolve_socket(args)
            app, win = await asyncio.to_thread(get_active_window, **({"socket_path": sock} if sock else {}))
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"active_app": app, "active_window": win}, ensure_ascii=False, indent=2),
                    }
                ],
                "isError": False,
            }

        elif name == "focus_window":
            target = args["target"]
            sock = self._resolve_socket(args)
            ok = await asyncio.to_thread(focus_window, target, **({"socket_path": sock} if sock else {}))
            content: List[Dict[str, Any]] = [
                {"type": "text", "text": f"Focus window '{target}': {'Success' if ok else 'Failed'}"}
            ]
            if ok:
                await self._append_wait_and_screenshot(content, args)
            return {
                "content": content,
                "isError": not ok,
            }

        elif name == "open_app":
            app = args["app"]
            app_args = args.get("args")
            wait_for_window = bool(args.get("wait_for_window", True))
            timeout_s = float(args.get("timeout_s", 8.0))
            res = await asyncio.to_thread(open_app, app, app_args, wait_for_window, timeout_s)
            return {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                "isError": not res.get("success", False),
            }

        elif name == "close_window":
            target = args["target"]
            sock = self._resolve_socket(args)
            ok = await asyncio.to_thread(close_window, target, **({"socket_path": sock} if sock else {}))
            return {
                "content": [{"type": "text", "text": f"Close window '{target}': {'Success' if ok else 'Failed'}"}],
                "isError": not ok,
            }

        elif name == "maximize_window":
            target = args["target"]
            sock = self._resolve_socket(args)
            ok = await asyncio.to_thread(maximize_window, target, **({"socket_path": sock} if sock else {}))
            return {
                "content": [{"type": "text", "text": f"Maximize window '{target}': {'Success' if ok else 'Failed'}"}],
                "isError": not ok,
            }

        elif name == "minimize_window":
            target = args["target"]
            sock = self._resolve_socket(args)
            ok = await asyncio.to_thread(minimize_window, target, **({"socket_path": sock} if sock else {}))
            return {
                "content": [{"type": "text", "text": f"Minimize window '{target}': {'Success' if ok else 'Failed'}"}],
                "isError": not ok,
            }

        elif name == "mouse_move":
            sock = self._resolve_socket(args)
            x, y = self._resolve_coords(int(args["x"]), int(args["y"]), args, socket_path=sock)
            await asyncio.to_thread(mouse_move, x, y, **({"socket_path": sock} if sock else {}))
            return {
                "content": [{"type": "text", "text": f"Moved cursor to ({x}, {y})"}],
                "isError": False,
            }

        elif name == "mouse_click":
            sock = self._resolve_socket(args)
            x = args.get("x")
            y = args.get("y")
            if x is not None and y is not None:
                x, y = self._resolve_coords(int(x), int(y), args, socket_path=sock)
            else:
                if x is not None:
                    x = int(x)
                if y is not None:
                    y = int(y)
            btn = args.get("button", "left")
            cnt = int(args.get("count", 1))
            restore_cursor = bool(args.get("restore_cursor", False))

            await asyncio.to_thread(mouse_click, x, y, btn, cnt, restore_cursor, **({"socket_path": sock} if sock else {}))
            info = f"Clicked {btn} button {cnt} time(s)"
            if x is not None and y is not None:
                info += f" at ({x}, {y})"
            if restore_cursor:
                info += " [Cursor Guard: cursor restored]"
            content = [{"type": "text", "text": info}]
            await self._append_wait_and_screenshot(content, args)
            return {
                "content": content,
                "isError": False,
            }

        elif name == "mouse_down":
            btn = args.get("button", "left")
            sock = self._resolve_socket(args)
            await asyncio.to_thread(mouse_down, btn, **({"socket_path": sock} if sock else {}))
            return {
                "content": [{"type": "text", "text": f"Mouse button '{btn}' down"}],
                "isError": False,
            }

        elif name == "mouse_up":
            btn = args.get("button", "left")
            sock = self._resolve_socket(args)
            await asyncio.to_thread(mouse_up, btn, **({"socket_path": sock} if sock else {}))
            return {
                "content": [{"type": "text", "text": f"Mouse button '{btn}' up"}],
                "isError": False,
            }

        elif name == "release_all_buttons":
            released = await asyncio.to_thread(release_all_buttons)
            info = f"Released buttons: {released}" if released else "All mouse buttons were already released"
            return {
                "content": [{"type": "text", "text": info}],
                "isError": False,
            }

        elif name == "mouse_drag":
            sock = self._resolve_socket(args)
            sx, sy = self._resolve_coords(int(args["start_x"]), int(args["start_y"]), args, socket_path=sock)
            ex, ey = self._resolve_coords(int(args["end_x"]), int(args["end_y"]), args, socket_path=sock)
            btn = args.get("button", "left")
            restore_cursor = bool(args.get("restore_cursor", False))
            await asyncio.to_thread(mouse_drag, sx, sy, ex, ey, btn, 10, 20, restore_cursor, **({"socket_path": sock} if sock else {}))
            info = f"Dragged from ({sx}, {sy}) to ({ex}, {ey})"
            if restore_cursor:
                info += " [Cursor Guard: cursor restored]"
            return {
                "content": [{"type": "text", "text": info}],
                "isError": False,
            }

        elif name == "mouse_scroll":
            sock = self._resolve_socket(args)
            direction = args.get("direction", "down")
            amount = int(args.get("amount", 2))
            x = args.get("x")
            y = args.get("y")
            if x is not None and y is not None:
                x, y = self._resolve_coords(int(x), int(y), args, socket_path=sock)
            else:
                x = int(x) if x is not None else None
                y = int(y) if y is not None else None
            await asyncio.to_thread(mouse_scroll, direction, amount, x, y, **({"socket_path": sock} if sock else {}))
            info = f"Scrolled {direction} by {amount} units"
            if x is not None and y is not None:
                info += f" at ({x}, {y})"
            content = [{"type": "text", "text": info}]
            await self._append_wait_and_screenshot(content, args)
            return {
                "content": content,
                "isError": False,
            }

        elif name == "press_key":
            combo = args["key_combo"]
            restore_focus = bool(args.get("restore_focus", False))
            sock = self._resolve_socket(args)
            ok = await asyncio.to_thread(press_key, combo, restore_focus, **({"socket_path": sock} if sock else {}))
            info = f"Pressed key '{combo}'"
            if restore_focus:
                info += " [Focus Guard: window focus restored]"
            content = [{"type": "text", "text": info}]
            if ok:
                await self._append_wait_and_screenshot(content, args)
            return {
                "content": content,
                "isError": not ok,
            }

        elif name == "type_text":
            text = args["text"]
            delay = int(args.get("delay_ms", 10))
            method = args.get("method", "auto")
            app_name = args.get("app_name")
            element = args.get("element")
            restore_focus = bool(args.get("restore_focus", False))
            sock = self._resolve_socket(args)

            ok = await asyncio.to_thread(
                type_text,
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
                await self._append_wait_and_screenshot(content, args)
            return {
                "content": content,
                "isError": not ok,
            }

        elif name == "wait":
            ms = max(0, min(int(args.get("ms", 500)), 30000))
            if ms > 0:
                await asyncio.sleep(ms / 1000.0)
            content = [{"type": "text", "text": f"Waited {ms} ms"}]
            await self._append_wait_and_screenshot(content, {"return_screenshot": args.get("return_screenshot", False)})
            return {
                "content": content,
                "isError": False,
            }

        elif name == "set_accessibility_text":
            app = args["app_name"]
            element = args["element"]
            text = args["text"]
            ok = await asyncio.to_thread(set_element_value, app, element, text)
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"Set accessibility text on '{element}' in '{app}': {'Success' if ok else 'Failed'}",
                    }
                ],
                "isError": not ok,
            }

        elif name == "get_cursor_position":
            x, y = await asyncio.to_thread(get_cursor_position)
            return {
                "content": [{"type": "text", "text": json.dumps({"x": x, "y": y})}],
                "isError": False,
            }

        elif name == "get_screen_size":
            sock = self._resolve_socket(args)
            w, h = await asyncio.to_thread(get_screen_size, **({"socket_path": sock} if sock else {}))
            payload: Dict[str, Any] = {"width": w, "height": h}
            try:
                geom = await asyncio.to_thread(get_desktop_geometry, **({"socket_path": sock} if sock else {}))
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

        elif name == "list_displays":
            sock = self._resolve_socket(args)
            geom = await asyncio.to_thread(get_desktop_geometry, **({"socket_path": sock} if sock else {}))
            return {
                "content": [{"type": "text", "text": json.dumps(geom, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        elif name == "list_accessible_apps":
            apps = await asyncio.to_thread(list_accessible_apps)
            return {
                "content": [{"type": "text", "text": json.dumps(apps, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        elif name == "get_accessibility_tree":
            app = args.get("app_name")
            depth = int(args.get("max_depth", 4))
            nodes = int(args.get("max_nodes", 150))
            tree = await asyncio.to_thread(get_accessibility_tree, app, depth, nodes)
            return {
                "content": [{"type": "text", "text": json.dumps(tree, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        elif name == "perform_accessibility_action":
            app = args["app_name"]
            element = args["element"]
            action = args.get("action")
            ok = await asyncio.to_thread(perform_accessibility_action, app, element, action)
            return {
                "content": [{"type": "text", "text": f"Performed action on '{element}': {'Success' if ok else 'Failed'}"}],
                "isError": not ok,
            }

        elif name == "create_isolated_desktop":
            res = await asyncio.to_thread(
                create_isolated_desktop,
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

        elif name == "list_isolated_desktops":
            desktops = await asyncio.to_thread(list_isolated_desktops)
            return {
                "content": [{"type": "text", "text": json.dumps(desktops, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        elif name == "stop_isolated_desktop":
            desktop_id = str(args["desktop_id"])
            ok = await asyncio.to_thread(stop_isolated_desktop, desktop_id)
            return {
                "content": [{"type": "text", "text": f"Stop isolated desktop '{desktop_id}': {'Success' if ok else 'Failed'}"}],
                "isError": not ok,
            }

        elif name == "launch_isolated_app":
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
            res = await asyncio.to_thread(launch_isolated_app, command, app_id, display, **extra_kwargs)
            return {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                "isError": not res.get("success", False),
            }

        elif name == "list_isolated_apps":
            active_apps = await asyncio.to_thread(list_isolated_apps)
            return {
                "content": [{"type": "text", "text": json.dumps(active_apps, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        elif name == "stop_isolated_app":
            pid = int(args["pid"])
            ok = await asyncio.to_thread(stop_isolated_app, pid)
            return {
                "content": [{"type": "text", "text": f"Stop isolated application {pid}: {'Success' if ok else 'Failed'}"}],
                "isError": not ok,
            }

        elif name == "list_workspaces":
            ws = await asyncio.to_thread(list_workspaces)
            return {
                "content": [{"type": "text", "text": json.dumps(ws, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        elif name == "switch_workspace":
            target = str(args["target"])
            ok = await asyncio.to_thread(switch_workspace, target)
            content = [{"type": "text", "text": f"Switch workspace '{target}': {'Success' if ok else 'Not found'}"}]
            if ok:
                await self._append_wait_and_screenshot(content, args)
            return {
                "content": content,
                "isError": not ok,
            }

        elif name == "compositor_action":
            action = str(args["action"])
            ok = await asyncio.to_thread(trigger_compositor_action, action)
            content = [{"type": "text", "text": f"Triggered compositor action '{action}': {'Success' if ok else 'Failed'}"}]
            if ok:
                await self._append_wait_and_screenshot(content, args)
            return {
                "content": content,
                "isError": not ok,
            }

        elif name == "get_keyboard_state":
            ks = await asyncio.to_thread(get_keyboard_lock_state)
            return {
                "content": [{"type": "text", "text": json.dumps(ks, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        elif name == "find_text":
            extra = {"active_window_only": True} if bool(args.get("active_window_only", False)) else {}
            matches = await asyncio.to_thread(
                find_text_on_screen,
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

        elif name == "click_text":
            res = await asyncio.to_thread(
                click_text,
                args["query"],
                str(args.get("button", "left")),
                int(args.get("count", 1)),
                bool(args.get("exact", False)),
                int(args.get("occurrence", 0)),
                float(args.get("min_confidence", 0.5)),
                args.get("crop_rect"),
                bool(args.get("restore_cursor", False)),
            )
            content = [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]
            if res.get("success"):
                await self._append_wait_and_screenshot(content, args)
            return {
                "content": content,
                "isError": not res.get("success", False),
            }

        elif name == "wait_for_text":
            extra = {"active_window_only": True} if bool(args.get("active_window_only", False)) else {}
            res = await asyncio.to_thread(
                wait_for_text,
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
                await self._append_wait_and_screenshot(content, {"return_screenshot": args.get("return_screenshot", False)})
            return {
                "content": content,
                "isError": not res.get("found", False),
            }

        elif name == "click_mark":
            mark_id = int(args["mark_id"])
            mark = get_som_mark(mark_id)
            if mark is None:
                return {
                    "content": [{"type": "text", "text": f"SoM mark #{mark_id} not found (call screenshot with som=true first)"}],
                    "isError": True,
                }
            btn = str(args.get("button", "left"))
            cnt = int(args.get("count", 1))
            rc = bool(args.get("restore_cursor", False))
            await asyncio.to_thread(mouse_click, mark["logical_center_x"], mark["logical_center_y"], btn, cnt, rc)
            content = [{"type": "text", "text": json.dumps({"success": True, "mark": mark}, ensure_ascii=False, indent=2)}]
            await self._append_wait_and_screenshot(content, args)
            return {
                "content": content,
                "isError": False,
            }

        elif name == "doctor":
            rep = await asyncio.to_thread(doctor_report)
            md = format_doctor_report(rep)
            return {
                "content": [{"type": "text", "text": md}],
                "isError": False,
            }

        raise ValueError(f"Unknown tool: '{name}'")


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
