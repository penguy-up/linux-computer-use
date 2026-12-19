"""Global read-only emergency kill switch monitor (double Esc via evdev)."""

from __future__ import annotations

import os
import select
import threading
import time
from typing import Any, Callable, List, Optional

try:
    import evdev
    from evdev import ecodes as _ecodes

    HAVE_EVDEV = True
    _EV_KEY = _ecodes.EV_KEY
    _KEY_ESC = _ecodes.KEY_ESC
except Exception:
    evdev = None  # type: ignore[assignment]
    HAVE_EVDEV = False
    _EV_KEY = 1
    _KEY_ESC = 1


class DoubleEscDetector:
    """Detects two Esc key-down events within a configurable time window."""

    def __init__(
        self,
        window_s: float = 0.45,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._window_s = max(0.05, float(window_s))
        self._clock = clock
        self._last_esc_ts: Optional[float] = None

    def feed(self, key_code: int, value: int) -> bool:
        """Process a key event; return True when double-Esc triggers."""
        # Only react to key-down (value == 1) for KEY_ESC (code == 1).
        # Ignore key-up (0) and auto-repeat (2).
        if key_code != _KEY_ESC or value != 1:
            return False
        now = self._clock()
        if self._last_esc_ts is not None and (now - self._last_esc_ts) <= self._window_s:
            self._last_esc_ts = None
            return True
        self._last_esc_ts = now
        return False

    def reset(self) -> None:
        self._last_esc_ts = None


class KillSwitchMonitor:
    """Passive, read-only evdev listener that fires on_trigger on double-Esc."""

    def __init__(
        self,
        on_trigger: Callable[[], None],
        window_s: float = 0.45,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._on_trigger = on_trigger
        self._detector = DoubleEscDetector(window_s=window_s, clock=clock)
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._devices: List[Any] = []
        self._wake_r: Optional[int] = None
        self._wake_w: Optional[int] = None

    def _close_pipes(self) -> None:
        for attr in ("_wake_r", "_wake_w"):
            fd = getattr(self, attr, None)
            if fd is not None:
                setattr(self, attr, None)
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _close_devices(self) -> None:
        for dev in self._devices:
            try:
                dev.close()
            except Exception:
                pass
        self._devices.clear()

    def _wake_loop(self) -> None:
        w = self._wake_w
        if w is not None:
            try:
                os.write(w, b"\x01")
            except OSError:
                pass

    def start(self) -> bool:
        """Open readable keyboard devices (never grab) and start monitor thread."""
        if self._thread is not None and self._thread.is_alive():
            return True
        if not HAVE_EVDEV or evdev is None:
            return False

        devices: List[Any] = []
        try:
            paths = evdev.list_devices()
        except Exception:
            return False

        for path in paths:
            dev = None
            try:
                dev = evdev.InputDevice(path)
                caps = dev.capabilities(verbose=False)
                keys = caps.get(_EV_KEY, [])
                if _KEY_ESC in keys:
                    devices.append(dev)
                    dev = None
            except Exception:
                pass
            finally:
                if dev is not None:
                    try:
                        dev.close()
                    except Exception:
                        pass

        if not devices:
            return False

        self._devices = devices
        self._stop_event.clear()
        self._detector.reset()
        self._close_pipes()
        r_fd, w_fd = os.pipe()
        os.set_blocking(r_fd, False)
        os.set_blocking(w_fd, False)
        self._wake_r = r_fd
        self._wake_w = w_fd
        self._thread = threading.Thread(target=self._run_loop, name="KillSwitchMonitor", daemon=True)
        self._thread.start()
        return True

    def _run_loop(self) -> None:
        try:
            while not self._stop_event.is_set() and self._devices:
                fd_map = {}
                for dev in list(self._devices):
                    try:
                        fd_map[dev.fd] = dev
                    except Exception:
                        pass
                if not fd_map:
                    break
                watch = list(fd_map.keys())
                if self._wake_r is not None:
                    watch.append(self._wake_r)
                try:
                    readable, _, _ = select.select(watch, [], [], 1.0)
                except Exception:
                    break

                if self._wake_r is not None and self._wake_r in readable:
                    try:
                        os.read(self._wake_r, 1024)
                    except OSError:
                        pass
                if self._stop_event.is_set():
                    break

                for fd in readable:
                    dev = fd_map.get(fd)
                    if dev is None:
                        continue
                    try:
                        for event in dev.read():
                            if event.type == _EV_KEY and self._detector.feed(event.code, event.value):
                                try:
                                    self._on_trigger()
                                except Exception:
                                    pass
                    except BlockingIOError:
                        continue
                    except OSError:
                        try:
                            self._devices.remove(dev)
                            dev.close()
                        except Exception:
                            pass
        finally:
            self._close_devices()

    def stop(self, timeout_s: float = 1.0) -> None:
        """Stop the kill switch listener and release all file descriptors."""
        self._stop_event.set()
        self._wake_loop()
        th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=max(0.1, float(timeout_s)))
        self._thread = None
        self._close_devices()
        self._close_pipes()
