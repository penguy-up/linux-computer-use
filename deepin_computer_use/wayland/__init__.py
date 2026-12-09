"""Pure-Python Wayland wire-protocol client and Treeland protocol bindings."""

from .capture import capture_output_image, capture_window_image, decode_shm_buffer
from .client import WaylandConnection, WaylandProtocolError, probe_protocols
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
]
