"""Pure-Python Wayland wire-protocol client and Treeland protocol bindings."""

from .capture import capture_output_image, capture_window_image, decode_shm_buffer
from .client import WaylandConnection, WaylandProtocolError, probe_protocols
from .clipboard import close_clipboard_owner, read_clipboard_text, write_clipboard_text
from .input_state import get_keyboard_lock_state, observe_seat_activity
from .outputs import (
    get_desktop_geometry,
    get_displays,
    logical_to_uinput,
    parse_wlr_randr_output,
)
from .toplevels import (
    get_active_toplevel,
    list_toplevels,
    perform_toplevel_action,
)
from .virtual_keyboard import close_virtual_keyboard, get_virtual_keyboard
from .workspaces import (
    SAFE_COMPOSITOR_ACTIONS,
    list_workspaces,
    switch_workspace,
    trigger_compositor_action,
)

__all__ = [
    "WaylandConnection",
    "WaylandProtocolError",
    "probe_protocols",
    "get_displays",
    "get_desktop_geometry",
    "logical_to_uinput",
    "parse_wlr_randr_output",
    "list_toplevels",
    "get_active_toplevel",
    "perform_toplevel_action",
    "capture_window_image",
    "capture_output_image",
    "decode_shm_buffer",
    "SAFE_COMPOSITOR_ACTIONS",
    "list_workspaces",
    "switch_workspace",
    "trigger_compositor_action",
    "get_keyboard_lock_state",
    "observe_seat_activity",
    "read_clipboard_text",
    "write_clipboard_text",
    "close_clipboard_owner",
    "get_virtual_keyboard",
    "close_virtual_keyboard",
]
