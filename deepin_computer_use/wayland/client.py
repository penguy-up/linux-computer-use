"""Pure-Python Wayland wire-protocol client over AF_UNIX sockets."""

from __future__ import annotations

import os
import socket
import struct
from typing import Callable, Dict, List, Optional, Tuple

from ..config import WAYLAND_DISPLAY, XDG_RUNTIME_DIR


class WaylandProtocolError(RuntimeError):
    """Raised when the Wayland compositor emits a wl_display.error event."""

    def __init__(self, obj_id: int, code: int, message: str):
        self.obj_id = obj_id
        self.code = code
        self.protocol_message = message
        super().__init__(f"wl_display.error(obj={obj_id}, code={code}): {message}")


def pack_string(s: str) -> bytes:
    """Pack a Wayland string argument (uint32 length including NUL, padded to 4 bytes)."""
    raw = s.encode("utf-8") + b"\x00"
    pad = (-len(raw)) & 3
    return struct.pack("<I", len(raw)) + raw + (b"\x00" * pad)


def unpack_string(payload: bytes, offset: int = 0) -> Tuple[str, int]:
    """Unpack a Wayland string argument, returning (string, next_offset)."""
    if offset + 4 > len(payload):
        return "", len(payload)
    (str_len,) = struct.unpack_from("<I", payload, offset)
    offset += 4
    if str_len == 0:
        return "", offset
    raw_end = min(len(payload), offset + str_len)
    s = payload[offset:raw_end].rstrip(b"\x00").decode("utf-8", errors="replace")
    padded = (str_len + 3) & ~3
    return s, min(len(payload), offset + padded)


def unpack_uint_array(payload: bytes, offset: int = 0) -> Tuple[List[int], int]:
    """Unpack a Wayland wl_array of uint32 values, returning (values, next_offset)."""
    if offset + 4 > len(payload):
        return [], len(payload)
    (byte_len,) = struct.unpack_from("<I", payload, offset)
    offset += 4
    count = byte_len // 4
    end = min(len(payload), offset + count * 4)
    actual_count = (end - offset) // 4
    vals = list(struct.unpack_from(f"<{actual_count}I", payload, offset)) if actual_count > 0 else []
    padded = (byte_len + 3) & ~3
    return vals, min(len(payload), offset + padded)


def resolve_wayland_socket_path() -> str:
    """Resolve the active Wayland display socket path."""
    display = os.environ.get("WAYLAND_DISPLAY") or WAYLAND_DISPLAY
    if os.path.isabs(display):
        return display
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or XDG_RUNTIME_DIR
    return os.path.join(runtime_dir, display)


class WaylandConnection:
    """Minimal synchronous Wayland wire-protocol connection with SCM_RIGHTS FD support."""

    def __init__(self, socket_path: Optional[str] = None, timeout: float = 2.0):
        self.socket_path = socket_path or resolve_wayland_socket_path()
        self.timeout = timeout
        self._sock: Optional[socket.socket] = None
        self._buf = b""
        self._recv_fds: List[int] = []
        self._next_id = 2  # 1 is always wl_display
        self._registry_id: Optional[int] = None
        self._globals: Optional[Dict[str, List[Tuple[int, int]]]] = None

    def connect(self) -> "WaylandConnection":
        if self._sock is not None:
            return self
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.socket_path)
        self._sock = sock
        return self

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        for fd in self._recv_fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self._recv_fds.clear()

    def pop_received_fd(self) -> Optional[int]:
        """Pop the oldest file descriptor received via SCM_RIGHTS, or None."""
        if not self._recv_fds:
            return None
        return self._recv_fds.pop(0)

    def __enter__(self) -> "WaylandConnection":
        return self.connect()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def alloc_id(self) -> int:
        """Allocate the next strictly sequential client object ID."""
        oid = self._next_id
        self._next_id += 1
        return oid

    def send_msg(
        self,
        obj_id: int,
        opcode: int,
        payload: bytes = b"",
        fds: Optional[List[int]] = None,
    ) -> None:
        """Send a Wayland wire message, optionally passing file descriptors via SCM_RIGHTS."""
        if self._sock is None:
            raise RuntimeError("WaylandConnection is not connected")
        size = 8 + len(payload)
        header = struct.pack("<II", obj_id, (size << 16) | (opcode & 0xFFFF))
        data = header + payload
        if fds:
            cmsg = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack(f"<{len(fds)}i", *fds))]
            self._sock.sendmsg([data], cmsg)
        else:
            self._sock.sendall(data)

    def read_events(
        self,
        stop_fn: Callable[[int, int, bytes], bool],
        timeout: Optional[float] = None,
    ) -> List[Tuple[int, int, bytes]]:
        """Read Wayland events until stop_fn(oid, op, payload) returns True."""
        if self._sock is None:
            raise RuntimeError("WaylandConnection is not connected")
        if timeout is not None:
            self._sock.settimeout(timeout)

        events: List[Tuple[int, int, bytes]] = []
        while True:
            while len(self._buf) >= 8:
                oid, size_op = struct.unpack_from("<II", self._buf, 0)
                size = size_op >> 16
                op = size_op & 0xFFFF
                if size < 8:
                    raise RuntimeError(f"Invalid Wayland message size: {size}")
                if len(self._buf) < size:
                    break
                payload = self._buf[8:size]
                self._buf = self._buf[size:]

                # wl_display.error (oid=1, op=0)
                if oid == 1 and op == 0:
                    err_obj, code = struct.unpack_from("<II", payload, 0)
                    msg, _ = unpack_string(payload, 8)
                    raise WaylandProtocolError(err_obj, code, msg)

                # wl_display.delete_id (oid=1, op=1)
                if oid == 1 and op == 1:
                    continue

                events.append((oid, op, payload))
                if stop_fn(oid, op, payload):
                    return events

            if hasattr(self._sock, "recvmsg"):
                chunk, ancdata, _flags, _addr = self._sock.recvmsg(65536, socket.CMSG_SPACE(64 * 4))
                for cmsg_level, cmsg_type, cmsg_data in ancdata:
                    if cmsg_level == socket.SOL_SOCKET and cmsg_type == socket.SCM_RIGHTS:
                        usable = len(cmsg_data) - (len(cmsg_data) % 4)
                        if usable > 0:
                            self._recv_fds.extend(struct.unpack(f"<{usable // 4}i", cmsg_data[:usable]))
            else:
                chunk = self._sock.recv(65536)
            if not chunk:
                return events
            self._buf += chunk

    def _pop_buffered_events(self) -> List[Tuple[int, int, bytes]]:
        """Unpack all complete Wayland events currently buffered in self._buf."""
        events: List[Tuple[int, int, bytes]] = []
        while len(self._buf) >= 8:
            oid, size_op = struct.unpack_from("<II", self._buf, 0)
            size = size_op >> 16
            op = size_op & 0xFFFF
            if size < 8:
                raise RuntimeError(f"Invalid Wayland message size: {size}")
            if len(self._buf) < size:
                break
            payload = self._buf[8:size]
            self._buf = self._buf[size:]

            # wl_display.error (oid=1, op=0)
            if oid == 1 and op == 0:
                err_obj, code = struct.unpack_from("<II", payload, 0)
                msg, _ = unpack_string(payload, 8)
                raise WaylandProtocolError(err_obj, code, msg)

            # wl_display.delete_id (oid=1, op=1)
            if oid == 1 and op == 1:
                continue

            events.append((oid, op, payload))
        return events

    def drain_available(self) -> Optional[List[Tuple[int, int, bytes]]]:
        """Perform a single non-blocking read and return buffered events, or None on EOF."""
        if self._sock is None:
            raise RuntimeError("WaylandConnection is not connected")

        chunk = b""
        eof = False
        self._sock.setblocking(False)
        try:
            try:
                if hasattr(self._sock, "recvmsg"):
                    chunk, ancdata, _flags, _addr = self._sock.recvmsg(65536, socket.CMSG_SPACE(64 * 4))
                    for cmsg_level, cmsg_type, cmsg_data in ancdata:
                        if cmsg_level == socket.SOL_SOCKET and cmsg_type == socket.SCM_RIGHTS:
                            usable = len(cmsg_data) - (len(cmsg_data) % 4)
                            if usable > 0:
                                self._recv_fds.extend(struct.unpack(f"<{usable // 4}i", cmsg_data[:usable]))
                else:
                    chunk = self._sock.recv(65536)
                if not chunk:
                    eof = True
            except (BlockingIOError, socket.timeout):
                chunk = b""
        finally:
            self._sock.settimeout(self.timeout)

        if chunk:
            self._buf += chunk
        events = self._pop_buffered_events()
        if eof and not events:
            return None
        return events

    def roundtrip(self, timeout: Optional[float] = None) -> List[Tuple[int, int, bytes]]:
        """Perform wl_display.sync and return all events received before wl_callback.done."""
        sync_id = self.alloc_id()
        self.send_msg(1, 0, struct.pack("<I", sync_id))
        evts = self.read_events(lambda oid, op, _p: oid == sync_id and op == 0, timeout=timeout)
        return [e for e in evts if e[0] != sync_id]

    def get_globals(self) -> Dict[str, List[Tuple[int, int]]]:
        """Bind wl_registry (if needed) and return {interface: [(name, version), ...]}."""
        if self._globals is not None:
            return self._globals

        reg_id = self.alloc_id()
        self._registry_id = reg_id
        # wl_display.get_registry (op=1)
        self.send_msg(1, 1, struct.pack("<I", reg_id))
        evts = self.roundtrip()

        globals_map: Dict[str, List[Tuple[int, int]]] = {}
        for oid, op, payload in evts:
            if oid == reg_id and op == 0:  # wl_registry.global
                (name,) = struct.unpack_from("<I", payload, 0)
                iface, next_off = unpack_string(payload, 4)
                (version,) = struct.unpack_from("<I", payload, next_off)
                globals_map.setdefault(iface, []).append((name, version))

        self._globals = globals_map
        return globals_map

    def bind(self, interface: str, max_version: int = 1, index: int = 0) -> Optional[int]:
        """Bind a global interface by name and return its new client object ID, or None."""
        globals_map = self.get_globals()
        entries = globals_map.get(interface)
        if not entries or index >= len(entries):
            return None
        gname, gver = entries[index]
        ver = min(gver, max_version)
        oid = self.alloc_id()
        payload = struct.pack("<I", gname) + pack_string(interface) + struct.pack("<II", ver, oid)
        # wl_registry.bind (op=0)
        self.send_msg(self._registry_id, 0, payload)
        return oid


def probe_protocols(socket_path: Optional[str] = None, timeout: float = 1.5) -> Dict[str, int]:
    """Connect to Wayland and return {interface: max_advertised_version}."""
    with WaylandConnection(socket_path=socket_path, timeout=timeout) as conn:
        globals_map = conn.get_globals()
        return {iface: max(v for _, v in entries) for iface, entries in globals_map.items()}
