"""Pure-Python Wayland clipboard over ext_data_control_v1 (with zwlr_data_control_v1 fallback)."""

from __future__ import annotations

import atexit
import os
import select
import socket
import struct
import threading
from typing import Dict, List, Optional

from .client import WaylandConnection, pack_string, unpack_string

TEXT_MIME_TYPES = (
    "text/plain;charset=utf-8",
    "UTF8_STRING",
    "text/plain",
)


def _bind_data_control_manager(conn: WaylandConnection) -> Optional[int]:
    mgr = conn.bind("ext_data_control_manager_v1", max_version=1)
    if mgr is not None:
        return mgr
    return conn.bind("zwlr_data_control_manager_v1", max_version=2)


def read_clipboard_text(socket_path: Optional[str] = None, timeout: float = 1.5) -> Optional[str]:
    """Read current UTF-8 text selection from Wayland clipboard via ext_data_control_v1."""
    with WaylandConnection(socket_path=socket_path, timeout=timeout) as conn:
        mgr_id = _bind_data_control_manager(conn)
        seat_id = conn.bind("wl_seat", max_version=1)
        if mgr_id is None or seat_id is None:
            raise RuntimeError("ext_data_control_manager_v1 / wl_seat not available")

        dev_id = conn.alloc_id()
        # get_data_device(id, seat) op=1
        conn.send_msg(mgr_id, 1, struct.pack("<II", dev_id, seat_id))
        events = conn.roundtrip(timeout=timeout)

        offers: Dict[int, List[str]] = {}
        sel_offer: Optional[int] = None
        for oid, op, payload in events:
            if oid == dev_id and op == 0 and len(payload) >= 4:  # data_offer(new_id)
                (offer_id,) = struct.unpack_from("<I", payload, 0)
                offers[offer_id] = []
            elif oid in offers and op == 0:  # offer(mime_type)
                mime, _ = unpack_string(payload, 0)
                offers[oid].append(mime)
            elif oid == dev_id and op == 1 and len(payload) >= 4:  # selection(object|null)
                (sel_id,) = struct.unpack_from("<I", payload, 0)
                sel_offer = sel_id if sel_id != 0 else None

        if sel_offer is None:
            return None

        mimes = offers.get(sel_offer, [])
        chosen_mime = next((m for m in TEXT_MIME_TYPES if m in mimes), None)
        if chosen_mime is None:
            return None

        r_fd, w_fd = os.pipe()
        try:
            # offer.receive(mime_type, fd) op=0
            conn.send_msg(sel_offer, 0, pack_string(chosen_mime), fds=[w_fd])
            os.close(w_fd)
            w_fd = -1
            conn.roundtrip(timeout=timeout)

            chunks: List[bytes] = []
            while select.select([r_fd], [], [], min(timeout, 0.8))[0]:
                chunk = os.read(r_fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks).decode("utf-8", errors="replace")
        finally:
            if w_fd >= 0:
                try:
                    os.close(w_fd)
                except OSError:
                    pass
            try:
                os.close(r_fd)
            except OSError:
                pass


class WaylandClipboardOwner:
    """Persistent Wayland clipboard owner serving ext_data_control_source_v1.send events."""

    def __init__(self, socket_path: Optional[str] = None):
        self.socket_path = socket_path
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._conn: Optional[WaylandConnection] = None
        self._mgr_id: Optional[int] = None
        self._dev_id: Optional[int] = None
        self._sources: Dict[int, bytes] = {}
        self._thread: Optional[threading.Thread] = None

    def _ensure_connected(self) -> None:
        if self._conn is not None:
            return
        conn = WaylandConnection(socket_path=self.socket_path, timeout=2.0).connect()
        mgr_id = _bind_data_control_manager(conn)
        seat_id = conn.bind("wl_seat", max_version=1)
        if mgr_id is None or seat_id is None:
            conn.close()
            raise RuntimeError("ext_data_control_manager_v1 / wl_seat not available")

        dev_id = conn.alloc_id()
        conn.send_msg(mgr_id, 1, struct.pack("<II", dev_id, seat_id))
        conn.roundtrip()

        self._conn = conn
        self._mgr_id = mgr_id
        self._dev_id = dev_id
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve_loop, name="dcu-wl-clipboard", daemon=True)
        self._thread.start()

    def _dispatch_events(self, events: List[tuple[int, int, bytes]]) -> None:
        assert self._conn is not None
        for oid, op, payload in events:
            if oid not in self._sources:
                continue
            if op == 0:  # send(mime_type, fd)
                fd = self._conn.pop_received_fd()
                if fd is not None:
                    data = self._sources.get(oid, b"")
                    try:
                        view = memoryview(data)
                        while view:
                            written = os.write(fd, view)
                            view = view[written:]
                    except OSError:
                        pass
                    finally:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
            elif op == 1:  # cancelled
                self._sources.pop(oid, None)
                try:
                    self._conn.send_msg(oid, 1)  # source.destroy op=1
                except Exception:
                    pass

    def _serve_loop(self) -> None:
        while not self._stop.is_set():
            conn = self._conn
            if conn is None or conn._sock is None:
                break
            try:
                readable, _, _ = select.select([conn._sock], [], [], 0.05)
            except (OSError, ValueError):
                break
            if not readable:
                continue
            with self._lock:
                if self._conn is None or self._conn._sock is None:
                    break
                try:
                    evts = self._conn.read_events(lambda _o, _op, _p: True, timeout=0.05)
                    self._dispatch_events(evts)
                except socket.timeout:
                    pass
                except Exception:
                    self._reset_locked()
                    break

    def _reset_locked(self) -> None:
        self._stop.set()
        if self._conn is not None:
            self._conn.close()
            self._conn = None
        self._mgr_id = None
        self._dev_id = None
        self._sources.clear()

    def set_text(self, text: str) -> bool:
        """Publish UTF-8 text to the Wayland clipboard selection."""
        payload_bytes = text.encode("utf-8")
        with self._lock:
            self._ensure_connected()
            assert self._conn is not None and self._mgr_id is not None and self._dev_id is not None

            src_id = self._conn.alloc_id()
            # create_data_source(id) op=0
            self._conn.send_msg(self._mgr_id, 0, struct.pack("<I", src_id))
            for mime in TEXT_MIME_TYPES:
                # source.offer(mime_type) op=0
                self._conn.send_msg(src_id, 0, pack_string(mime))
            # device.set_selection(source) op=0
            self._conn.send_msg(self._dev_id, 0, struct.pack("<I", src_id))
            self._sources[src_id] = payload_bytes

            evts = self._conn.roundtrip(timeout=1.5)
            self._dispatch_events(evts)
            return True

    def close(self) -> None:
        with self._lock:
            self._reset_locked()


_clipboard_owners: Dict[Optional[str], WaylandClipboardOwner] = {}
_clipboard_owner_lock = threading.Lock()


def write_clipboard_text(text: str, socket_path: Optional[str] = None) -> bool:
    """Write UTF-8 text to Wayland clipboard via persistent ext_data_control_v1 owner."""
    try:
        with _clipboard_owner_lock:
            owner = _clipboard_owners.get(socket_path)
            if owner is None:
                owner = WaylandClipboardOwner(socket_path=socket_path)
                _clipboard_owners[socket_path] = owner
            return owner.set_text(text)
    except Exception:
        with _clipboard_owner_lock:
            owner = _clipboard_owners.pop(socket_path, None)
            if owner is not None:
                owner.close()
        return False


def close_clipboard_owner(socket_path: Optional[str] = None) -> None:
    """Shut down cached Wayland clipboard owner(s)."""
    with _clipboard_owner_lock:
        if socket_path is not None:
            owner = _clipboard_owners.pop(socket_path, None)
            if owner is not None:
                owner.close()
        else:
            for owner in _clipboard_owners.values():
                owner.close()
            _clipboard_owners.clear()


atexit.register(close_clipboard_owner)
