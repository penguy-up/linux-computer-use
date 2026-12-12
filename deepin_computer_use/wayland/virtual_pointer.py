"""Persistent pure-Python Wayland virtual pointer over zwlr_virtual_pointer_manager_v1."""

from __future__ import annotations

import atexit
import struct
import threading
import time
from typing import Dict, Optional

from .client import WaylandConnection

# Linux input event button codes (linux/input-event-codes.h)
BTN_LEFT = 0x110
BTN_RIGHT = 0x111
BTN_MIDDLE = 0x112

_BUTTON_CODES: Dict[str, int] = {
    "left": BTN_LEFT,
    "right": BTN_RIGHT,
    "middle": BTN_MIDDLE,
}

# wl_pointer.button_state
_BTN_RELEASED = 0
_BTN_PRESSED = 1

# wl_pointer.axis
_AXIS_VERTICAL = 0
_AXIS_HORIZONTAL = 1

# wl_pointer.axis_source
_AXIS_SOURCE_WHEEL = 0


def _wl_fixed(value: float) -> int:
    """Convert a float into a Wayland 24.8 signed fixed-point integer."""
    return int(round(value * 256.0))


class WaylandVirtualPointer:
    """Persistent Wayland virtual pointer using zwlr_virtual_pointer_manager_v1."""

    def __init__(self, socket_path: Optional[str] = None):
        self.socket_path = socket_path
        self._lock = threading.Lock()
        self._conn: Optional[WaylandConnection] = None
        self._mgr_id: Optional[int] = None
        self._vp_id: Optional[int] = None
        self._ts_base = time.monotonic()

    def _ts_ms(self) -> int:
        return int((time.monotonic() - self._ts_base) * 1000) & 0xFFFFFFFF

    def _ensure_connected(self) -> None:
        if self._conn is not None and self._vp_id is not None:
            return
        conn = WaylandConnection(socket_path=self.socket_path, timeout=2.0).connect()
        seat_id = conn.bind("wl_seat", max_version=1)
        mgr_id = conn.bind("zwlr_virtual_pointer_manager_v1", max_version=2)
        if seat_id is None or mgr_id is None:
            conn.close()
            raise RuntimeError(
                "zwlr_virtual_pointer_manager_v1 not advertised on this Wayland compositor "
                "(use labwc or sway for isolated virtual pointer support)"
            )

        vp_id = conn.alloc_id()
        # create_virtual_pointer(seat, id) op=0
        conn.send_msg(mgr_id, 0, struct.pack("<II", seat_id, vp_id))
        conn.roundtrip()

        self._conn = conn
        self._mgr_id = mgr_id
        self._vp_id = vp_id

    def _reset(self) -> None:
        if self._conn is not None:
            try:
                if self._vp_id is not None:
                    # zwlr_virtual_pointer_v1.destroy op=8
                    self._conn.send_msg(self._vp_id, 8)
                if self._mgr_id is not None:
                    # zwlr_virtual_pointer_manager_v1.destroy op=1
                    self._conn.send_msg(self._mgr_id, 1)
            except Exception:
                pass
            self._conn.close()
        self._conn = None
        self._mgr_id = None
        self._vp_id = None

    def move_to(self, x: int, y: int, x_extent: int, y_extent: int) -> None:
        """Move pointer to absolute coordinates (x, y) within [0..x_extent, 0..y_extent]."""
        xe = max(1, int(x_extent))
        ye = max(1, int(y_extent))
        cx = max(0, min(xe, int(x)))
        cy = max(0, min(ye, int(y)))
        with self._lock:
            self._ensure_connected()
            assert self._conn is not None and self._vp_id is not None
            ts = self._ts_ms()
            # motion_absolute(time, x, y, x_extent, y_extent) op=1
            self._conn.send_msg(self._vp_id, 1, struct.pack("<IIIII", ts, cx, cy, xe, ye))
            # frame() op=4
            self._conn.send_msg(self._vp_id, 4)
            self._conn.roundtrip()

    def button_down(self, button: str = "left") -> None:
        """Press and hold a mouse button."""
        code = _BUTTON_CODES.get(button.lower())
        if code is None:
            raise ValueError(f"Unsupported mouse button: {button}")
        with self._lock:
            self._ensure_connected()
            assert self._conn is not None and self._vp_id is not None
            ts = self._ts_ms()
            # button(time, button, state) op=2
            self._conn.send_msg(self._vp_id, 2, struct.pack("<III", ts, code, _BTN_PRESSED))
            self._conn.send_msg(self._vp_id, 4)
            self._conn.roundtrip()

    def button_up(self, button: str = "left") -> None:
        """Release a mouse button."""
        code = _BUTTON_CODES.get(button.lower())
        if code is None:
            raise ValueError(f"Unsupported mouse button: {button}")
        with self._lock:
            self._ensure_connected()
            assert self._conn is not None and self._vp_id is not None
            ts = self._ts_ms()
            # button(time, button, state) op=2
            self._conn.send_msg(self._vp_id, 2, struct.pack("<III", ts, code, _BTN_RELEASED))
            self._conn.send_msg(self._vp_id, 4)
            self._conn.roundtrip()

    def click(self, button: str = "left", count: int = 1) -> None:
        """Click a mouse button `count` times."""
        code = _BUTTON_CODES.get(button.lower())
        if code is None:
            raise ValueError(f"Unsupported mouse button: {button}")
        with self._lock:
            self._ensure_connected()
            assert self._conn is not None and self._vp_id is not None
            for i in range(max(1, int(count))):
                ts = self._ts_ms()
                self._conn.send_msg(self._vp_id, 2, struct.pack("<III", ts, code, _BTN_PRESSED))
                self._conn.send_msg(self._vp_id, 4)
                self._conn.send_msg(self._vp_id, 2, struct.pack("<III", (ts + 10) & 0xFFFFFFFF, code, _BTN_RELEASED))
                self._conn.send_msg(self._vp_id, 4)
                if i + 1 < count:
                    time.sleep(0.05)
            self._conn.roundtrip()

    def scroll(self, steps: int = 1, horizontal: bool = False) -> None:
        """Scroll wheel by `steps` (positive=up/left, negative=down/right)."""
        axis = _AXIS_HORIZONTAL if horizontal else _AXIS_VERTICAL
        # Wayland axis value: negative scrolls up/left, positive scrolls down/right
        discrete = -int(steps)
        value_fixed = _wl_fixed(discrete * 15.0)
        with self._lock:
            self._ensure_connected()
            assert self._conn is not None and self._vp_id is not None
            ts = self._ts_ms()
            # axis_source(wheel=0) op=5
            self._conn.send_msg(self._vp_id, 5, struct.pack("<I", _AXIS_SOURCE_WHEEL))
            # axis(time, axis, value) op=3
            self._conn.send_msg(self._vp_id, 3, struct.pack("<IIi", ts, axis, value_fixed))
            # axis_discrete(time, axis, value, discrete) op=7
            self._conn.send_msg(self._vp_id, 7, struct.pack("<IIii", ts, axis, value_fixed, discrete))
            # frame() op=4
            self._conn.send_msg(self._vp_id, 4)
            self._conn.roundtrip()

    def close(self) -> None:
        with self._lock:
            self._reset()


_vp_instances: Dict[Optional[str], WaylandVirtualPointer] = {}
_vp_lock = threading.Lock()


def get_virtual_pointer(socket_path: Optional[str] = None) -> WaylandVirtualPointer:
    """Get or create a per-socket WaylandVirtualPointer instance."""
    with _vp_lock:
        inst = _vp_instances.get(socket_path)
        if inst is None:
            inst = WaylandVirtualPointer(socket_path=socket_path)
            _vp_instances[socket_path] = inst
        return inst


def close_virtual_pointer(socket_path: Optional[str] = None) -> None:
    """Shut down cached WaylandVirtualPointer instance(s)."""
    with _vp_lock:
        if socket_path is not None:
            inst = _vp_instances.pop(socket_path, None)
            if inst is not None:
                inst.close()
        else:
            for inst in _vp_instances.values():
                inst.close()
            _vp_instances.clear()


atexit.register(close_virtual_pointer)
