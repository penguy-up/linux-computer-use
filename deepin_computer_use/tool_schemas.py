"""MCP tool JSON schemas and group-based filtering."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

from .safety import HITL_CONFIRMABLE_TOOLS
from .wayland.workspaces import SAFE_COMPOSITOR_ACTIONS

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
                    "enum": ["auto", "both", "all", "atspi", "ocr", "grounding"],
                    "description": "Which sources to include when `som=true` ('auto' skips OCR when AT-SPI already finds sufficient controls; 'all' includes AT-SPI, OCR, and pluggable visual grounding; default: 'auto').",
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
        "name": "wait_for_window",
        "description": "Poll until a window matching `query` (app_id, title, identifier, or process_name) appears or timeout expires.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Case-insensitive substring to match against app_id, title, identifier, or process_name."},
                "timeout_ms": {"type": "integer", "description": "Maximum wait time in ms (default: 10000, max: 60000)."},
                "poll_interval_ms": {"type": "integer", "description": "Polling interval in ms (default: 250)."},
                "return_screenshot": {"type": "boolean", "description": "If true, attach a fresh screenshot after waiting."},
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "wait_for_screen_change",
        "description": "Wait until the screen, window, or region visual dHash changes (and optionally settles) using zero-OCR perceptual hashing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "timeout_ms": {"type": "integer", "description": "Maximum wait time in ms (default: 5000, max: 60000)."},
                "poll_interval_ms": {"type": "integer", "description": "Polling interval in ms (default: 250)."},
                "min_distance": {"type": "integer", "description": "Minimum 64-bit dHash Hamming distance to count as a visual change (default: 4)."},
                "settle_ms": {"type": "integer", "description": "Optional stability duration in ms after change before returning (default: 0)."},
                "window": {"type": "string", "description": "Optional window app_id, title substring, or identifier."},
                "output": {"type": "string", "description": "Optional monitor output name."},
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
                "return_screenshot": {"type": "boolean", "description": "If true, attach a fresh screenshot after waiting."},
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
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
        "name": "get_clipboard",
        "description": "Read current UTF-8 text from the Wayland clipboard (ext_data_control_v1 / wl-paste).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
        },
    },
    {
        "name": "set_clipboard",
        "description": "Write UTF-8 text to the Wayland clipboard via persistent ext_data_control_v1 (or wl-copy/xclip fallback).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "UTF-8 text to publish to the clipboard."},
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["text"],
        },
    },
    {
        "name": "batch_actions",
        "description": "Execute a sequence of up to 20 MCP tool actions in one round-trip with optional delay, stop-on-error, and final screenshot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "actions": {
                    "type": "array",
                    "description": "Ordered list of action steps (max 20), each with `tool` and optional `arguments`.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "tool": {"type": "string", "description": "Target MCP tool name (cannot be 'batch_actions')."},
                            "arguments": {"type": "object", "description": "Arguments dictionary for the target tool."},
                        },
                        "required": ["tool"],
                    },
                },
                "stop_on_error": {"type": "boolean", "description": "Stop executing remaining steps if a step returns isError=true (default: true)."},
                "default_delay_ms": {"type": "integer", "description": "Delay in ms between steps (default: 50, max: 5000)."},
                "wait_ms": {"type": "integer", "description": "Optional delay in ms after the batch finishes."},
                "return_screenshot": {"type": "boolean", "description": "If true, attach a fresh screenshot after the batch completes."},
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID inherited by steps."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path inherited by steps."},
            },
            "required": ["actions"],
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
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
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
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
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
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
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
        "name": "locate_element",
        "description": "Locate a UI element or icon by natural-language description using the configured pluggable VisualGrounder (OmniParser v2 / UI-TARS).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language or icon description to locate (e.g. 'settings gear', 'search icon')."},
                "window": {"type": "string", "description": "Optional window app_id, title substring, or identifier."},
                "active_window_only": {"type": "boolean", "description": "If true and `window` is omitted, restrict grounding to the currently active window only (default: false)."},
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
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "click_element",
        "description": "Locate a UI element or icon via the configured pluggable VisualGrounder (OmniParser v2 / UI-TARS) and click its center.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language or icon description to locate and click."},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "description": "Mouse button (default: 'left')."},
                "count": {"type": "integer", "description": "Click count (default: 1)."},
                "occurrence": {"type": "integer", "description": "0-based match index to click (default: 0)."},
                "window": {"type": "string", "description": "Optional window app_id, title substring, or identifier."},
                "active_window_only": {"type": "boolean", "description": "If true and `window` is omitted, restrict grounding to the currently active window only (default: false)."},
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
                "desktop_id": {"type": "string", "description": "Optional isolated virtual desktop ID."},
                "socket_path": {"type": "string", "description": "Optional explicit Wayland socket path."},
            },
            "required": ["query"],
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

for _tool in TOOLS_DEFINITIONS:
    if _tool["name"] in HITL_CONFIRMABLE_TOOLS:
        _props = _tool["inputSchema"].setdefault("properties", {})
        _props["confirmed"] = {
            "type": "boolean",
            "description": "Set to true only after explicit user confirmation when HITL guard returns needs_user_confirmation=true.",
        }
        _props["confirmation_token"] = {
            "type": "string",
            "description": "One-time server-issued confirmation token returned when HITL guard sets needs_user_confirmation=true.",
        }

TOOL_GROUPS: Dict[str, Tuple[str, ...]] = {
    "capture": ("screenshot", "get_screen_size", "list_displays", "wait", "wait_for_screen_change", "doctor"),
    "input": (
        "mouse_move",
        "mouse_click",
        "mouse_down",
        "mouse_up",
        "release_all_buttons",
        "mouse_drag",
        "mouse_scroll",
        "press_key",
        "type_text",
        "get_clipboard",
        "set_clipboard",
        "batch_actions",
        "get_cursor_position",
        "get_keyboard_state",
    ),
    "windowing": (
        "list_windows",
        "get_active_window",
        "focus_window",
        "open_app",
        "close_window",
        "maximize_window",
        "minimize_window",
        "wait_for_window",
        "list_workspaces",
        "switch_workspace",
        "compositor_action",
    ),
    "vision": ("find_text", "click_text", "wait_for_text", "click_mark", "locate_element", "click_element"),
    "atspi": (
        "list_accessible_apps",
        "get_accessibility_tree",
        "set_accessibility_text",
        "perform_accessibility_action",
    ),
    "isolation": (
        "create_isolated_desktop",
        "list_isolated_desktops",
        "stop_isolated_desktop",
        "launch_isolated_app",
        "list_isolated_apps",
        "stop_isolated_app",
    ),
}


def _parse_group_names(raw: Optional[str]) -> set[str]:
    if not raw:
        return set()
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def get_enabled_tools(
    include_groups: Optional[str] = None,
    exclude_groups: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return filtered tool definitions based on DCU_TOOL_GROUPS / DCU_DISABLED_TOOL_GROUPS."""
    inc_raw = include_groups if include_groups is not None else os.environ.get("DCU_TOOL_GROUPS")
    exc_raw = exclude_groups if exclude_groups is not None else os.environ.get("DCU_DISABLED_TOOL_GROUPS")

    inc_groups = _parse_group_names(inc_raw)
    exc_groups = _parse_group_names(exc_raw)

    if not inc_groups and not exc_groups:
        return list(TOOLS_DEFINITIONS)

    if inc_groups:
        allowed_names: set[str] = set()
        for grp in inc_groups:
            allowed_names.update(TOOL_GROUPS.get(grp, ()))
    else:
        allowed_names = {t["name"] for t in TOOLS_DEFINITIONS}

    for grp in exc_groups:
        allowed_names.difference_update(TOOL_GROUPS.get(grp, ()))

    return [t for t in TOOLS_DEFINITIONS if t["name"] in allowed_names]
