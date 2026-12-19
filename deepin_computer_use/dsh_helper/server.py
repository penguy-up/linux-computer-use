"""Persistent JSONL stdio server implementing the @deepseek-ai/dsh-cua native protocol."""

from __future__ import annotations

import base64
import io
import json
import os
import queue
import sys
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..config import wayland_env
from ..input.keyboard import send_key_event
from ..input.kill_switch import KillSwitchMonitor
from ..input.pointer import mouse_down, mouse_up
from ..proc_identity import is_session_locked, matches_process_identity, read_process_start_time
from ..screenshot import capture_screenshot_raw
from ..wayland.capture import capture_output_image, capture_window_image, is_window_copy_capture_safe
from ..wayland.outputs import get_displays
from ..wayland.session_monitor import WaylandSessionMonitor
from ..wayland.toplevels import list_toplevels
from ..windowing.treeland import focus_window, get_active_window, list_windows
from .accessibility import HAVE_ATSPI, MAX_SSD_TITLE_BAR_HEIGHT, SnapshotStore, resolve_window_bounds
from .apps import (
    AppRecord,
    application_icons,
    find_apps,
    format_get_app_result,
    launch_app_record,
    list_apps,
    resolve_app,
)
from .errors import HelperError
from .input_ops import (
    HeldInputTracker,
    do_click,
    do_drag,
    do_mouse_move,
    do_paste,
    do_press_key,
    do_scroll,
    do_type_text,
    to_global_coords,
)

_INPUT_METHODS = frozenset({
    "mouseMove",
    "click",
    "toggleMouse",
    "drag",
    "scroll",
    "typeText",
    "paste",
    "pressKey",
    "sendKeyEvent",
})

_ALL_METHODS = [
    "getCapabilities",
    "listApps",
    "findApps",
    "getApp",
    "launchApp",
    "activate",
    "show",
    "listWindows",
    "getState",
    "listActions",
    "getActionSchema",
    "performAction",
    "invoke",
    "toggleMouse",
    "mouseMove",
    "click",
    "setValue",
    "selectText",
    "typeText",
    "paste",
    "pressKey",
    "sendKeyEvent",
    "scroll",
    "drag",
    "screenshot",
]


class CuaHelperServer:
    """Thread-safe NDJSON stdio server for dsh-cua-linux."""

    def __init__(
        self,
        stdin: Any = None,
        stdout: Any = None,
        session_monitor: Optional[WaylandSessionMonitor] = None,
        enable_monitor: bool = True,
        input_gap_ms: Optional[int] = None,
        user_active_policy: Optional[str] = None,
        input_gap_wait_timeout_ms: Optional[int] = None,
        ocr_fallback: Optional[bool] = None,
        enable_kill_switch: Optional[bool] = None,
    ) -> None:
        self._stdin = stdin or sys.stdin
        self._stdout = stdout or sys.stdout
        self._write_lock = threading.Lock()
        self._apps: Dict[str, AppRecord] = {}
        self._snapshots = SnapshotStore()
        self._held = HeldInputTracker()
        self._window_pixel_sizes: Dict[str, Tuple[int, int]] = {}
        self._window_good_bounds: Dict[Tuple[str, Optional[int]], Dict[str, float]] = {}
        self._last_screenshot_bounds: Dict[str, Dict[str, float]] = {}
        self._stable_window_ids: Dict[Tuple[Any, ...], str] = {}
        self._window_seq: int = 0
        self._monitor: Optional[WaylandSessionMonitor] = session_monitor
        self._enable_monitor = enable_monitor
        self._owns_monitor = False

        if input_gap_ms is None:
            try:
                input_gap_ms = max(0, int(os.environ.get("DCU_INPUT_GAP_MS", "0")))
            except ValueError:
                input_gap_ms = 0
        self._input_gap_ms = max(0, int(input_gap_ms))

        raw_policy = (user_active_policy or os.environ.get("DCU_USER_ACTIVE_POLICY", "wait")).strip().lower()
        self._user_active_policy = raw_policy if raw_policy in ("wait", "reject") else "wait"

        if input_gap_wait_timeout_ms is None:
            try:
                input_gap_wait_timeout_ms = max(100, int(os.environ.get("DCU_INPUT_GAP_WAIT_TIMEOUT_MS", "3000")))
            except ValueError:
                input_gap_wait_timeout_ms = 3000
        self._input_gap_wait_timeout_ms = max(100, int(input_gap_wait_timeout_ms))

        if ocr_fallback is None:
            ocr_env = os.environ.get("DCU_OCR_FALLBACK", "1").strip().lower()
            ocr_fallback = ocr_env not in ("0", "false", "no", "off")
        self._ocr_fallback = bool(ocr_fallback)

        self._req_queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        self._state_lock = threading.Lock()
        self._active_id: Optional[str] = None
        self._cancel_event = threading.Event()
        self._dispatch_event = threading.Event()
        self._kill_switch_triggered = threading.Event()

        if enable_kill_switch is None:
            ks_env = os.environ.get("DCU_KILL_SWITCH", "1").strip().lower()
            enable_kill_switch = bool(enable_monitor) and ks_env not in ("0", "false", "no", "off")
        self._enable_kill_switch = bool(enable_kill_switch)
        self._kill_switch: Optional[KillSwitchMonitor] = None

        self._handlers: Dict[str, Callable[[str, Dict[str, Any], bool], Any]] = {
            "getCapabilities": self._handle_get_capabilities,
            "permissionStatus": self._handle_permission_status,
            "requestPermission": self._handle_request_permission,
            "openPermissionSettings": self._handle_open_permission_settings,
            "applicationIcons": self._handle_application_icons,
            "getHeldInputs": self._handle_get_held_inputs,
            "releaseHeldInputs": self._handle_release_held_inputs,
            "listApps": self._handle_list_apps,
            "findApps": self._handle_find_apps,
            "getApp": self._handle_get_app,
            "launchApp": self._handle_launch_app,
            "activate": self._handle_activate,
            "show": self._handle_show,
            "listWindows": self._handle_list_windows,
            "getState": self._handle_get_state,
            "listActions": self._handle_list_actions,
            "getActionSchema": self._handle_get_action_schema,
            "invoke": self._handle_invoke,
            "performAction": self._handle_perform_action,
            "setValue": self._handle_set_value,
            "selectText": self._handle_select_text,
            "screenshot": self._handle_screenshot,
            "mouseMove": self._handle_mouse_move,
            "click": self._handle_click,
            "toggleMouse": self._handle_toggle_mouse,
            "drag": self._handle_drag,
            "scroll": self._handle_scroll,
            "typeText": self._handle_type_text,
            "paste": self._handle_paste,
            "pressKey": self._handle_press_key,
            "sendKeyEvent": self._handle_send_key_event,
        }

    def _on_kill_switch(self) -> None:
        """Abort any active request and release all held inputs on global double-Esc."""
        self._kill_switch_triggered.set()
        self._cancel_event.set()
        self._dispatch_event.set()
        try:
            self._held.release_all()
        except Exception:
            pass
        sys.stderr.write("[dsh-cua-linux] global kill switch triggered (double Esc); aborting active operation\n")
        sys.stderr.flush()

    def _emit(self, payload: Dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._write_lock:
            self._stdout.write(line)
            self._stdout.flush()

    def _emit_diagnostic(self, request_id: str, stage: str, elapsed_ms: float, error_code: Optional[str] = None) -> None:
        msg: Dict[str, Any] = {
            "type": "diagnostic",
            "requestId": request_id,
            "stage": stage,
            "elapsedMs": max(0.0, round(elapsed_ms, 2)),
        }
        if error_code:
            msg["errorCode"] = error_code
        self._emit(msg)

    def _wait_for_prepare_dispatch(
        self,
        request_id: str,
        prepare_requested: bool,
        pointer: Optional[Dict[str, Any]],
        timeout_s: float = 2.0,
    ) -> None:
        if not prepare_requested:
            return
        self._dispatch_event.clear()
        frame: Dict[str, Any] = {
            "type": "prepare",
            "requestId": request_id,
            "wait": pointer is not None,
        }
        if pointer is not None:
            frame["pointer"] = pointer
        self._emit(frame)
        if pointer is None:
            return
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self._cancel_event.is_set():
                raise HelperError("NATIVE_CANCELLED", "Operation cancelled during prepare wait")
            if self._dispatch_event.wait(timeout=0.05):
                return

    def _get_app_record(self, app_handle: str) -> AppRecord:
        rec = self._apps.get(app_handle)
        if rec is None:
            raise HelperError("APP_NOT_FOUND", f"Unknown appHandle '{app_handle}'; call getApp first")
        return rec

    def _mark_agent_input(self, duration_s: float = 0.25) -> None:
        if self._monitor is not None:
            self._monitor.mark_agent_input(duration_s)

    def _assert_session_unlocked(self) -> None:
        if is_session_locked():
            raise HelperError("SESSION_LOCKED", "Desktop session is locked; refusing input dispatch")

    def _wait_for_input_gap(self) -> None:
        self._assert_session_unlocked()
        if self._input_gap_ms <= 0:
            return
        if self._monitor is None or not self._monitor.is_connected or not self._monitor.has_active_notify:
            return
        deadline = time.monotonic() + (self._input_gap_wait_timeout_ms / 1000.0)
        while True:
            if self._cancel_event.is_set():
                raise HelperError("NATIVE_CANCELLED", "Operation cancelled while waiting for user input gap")
            st = self._monitor.get_activity_state()
            idle_ms = st.get("idle_ms")
            if not st.get("active") and not st.get("dragging") and (idle_ms is None or idle_ms >= self._input_gap_ms):
                return
            if self._user_active_policy == "reject":
                raise HelperError(
                    "USER_ACTIVE",
                    f"User is actively using {st.get('source') or 'input'}; yielding to human user",
                )
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise HelperError(
                    "USER_ACTIVE",
                    f"Timed out waiting {self._input_gap_wait_timeout_ms}ms for user input gap",
                )
            self._cancel_event.wait(timeout=min(0.05, rem))

    def _list_all_windows(self) -> List[Dict[str, Any]]:
        if self._monitor is not None and self._monitor.is_connected:
            wins = self._monitor.list_windows()
            if wins is not None:
                return wins
        return list_windows()

    def _get_active_window_token(self) -> Tuple[Any, ...]:
        if self._monitor is not None and self._monitor.is_connected:
            wins = self._monitor.list_windows()
            if isinstance(wins, list):
                for w in wins:
                    if self._is_window_activated(w):
                        ident = w.get("identifier")
                        if isinstance(ident, int) and not isinstance(ident, bool):
                            return ("ident", ident)
                        hid = w.get("handle_id")
                        if isinstance(hid, int) and not isinstance(hid, bool):
                            return ("handle", hid)
                        return ("pair", w.get("app_id") or "", w.get("title") or "")
                return ("none",)
        app_id, title = get_active_window()
        if app_id is None and title is None:
            return ("none",)
        return ("pair", app_id or "", title or "")

    def _detect_foreground_changed(self, before_token: Tuple[Any, ...], settle_s: float = 0.05) -> bool:
        if self._get_active_window_token() != before_token:
            return True
        if settle_s <= 0:
            return False
        if self._monitor is not None and self._monitor.is_connected:
            deadline = time.monotonic() + settle_s
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                time.sleep(min(0.01, rem))
                if self._get_active_window_token() != before_token:
                    return True
        time.sleep(settle_s)
        return self._get_active_window_token() != before_token

    def _match_app_windows(self, rec: AppRecord) -> List[Dict[str, Any]]:
        all_wins = self._list_all_windows()
        matched: List[Dict[str, Any]] = []
        targets = {x.lower() for x in (rec.app_id, rec.desktop_id, rec.bundle_id, rec.name) if x}
        for w in all_wins:
            if rec.pid and w.get("pid") == rec.pid:
                if rec.pid_start_time is not None:
                    w_st = w.get("process_start_time")
                    if w_st is None:
                        w_st = read_process_start_time(w.get("pid"))
                    if w_st is not None and w_st != rec.pid_start_time:
                        continue
                matched.append(w)
                continue
            aid = (w.get("app_id") or "").lower()
            pname = (w.get("process_name") or "").lower()
            if (aid and aid in targets) or (pname and pname in targets):
                matched.append(w)
                continue
            if rec.desktop_id:
                did_low = rec.desktop_id.lower()
                if aid and (did_low.endswith(f".{aid}") or aid.endswith(f".{did_low}")):
                    matched.append(w)
        return matched

    def _assign_stable_window_ids(self, raw_windows: List[Dict[str, Any]]) -> List[Tuple[str, Dict[str, Any]]]:
        """Assign stable windowId values across Treeland Wayland connections."""
        seen_counts: Dict[Tuple[Optional[int], str], int] = {}
        assigned: List[Tuple[str, Dict[str, Any]]] = []
        for w in raw_windows:
            ident = w.get("identifier")
            hid = w.get("handle_id")
            if isinstance(ident, int) and not isinstance(ident, bool):
                full_key: Tuple[Any, ...] = ("ident", ident)
            elif isinstance(hid, int) and not isinstance(hid, bool):
                full_key = ("handle", hid)
            else:
                pid = w.get("pid") if isinstance(w.get("pid"), int) else None
                aid = str(w.get("app_id") or w.get("process_name") or "")
                base_key = (pid, aid)
                occ = seen_counts.get(base_key, 0)
                seen_counts[base_key] = occ + 1
                full_key = ("occ", pid, aid, occ)
            wid = self._stable_window_ids.get(full_key)
            if wid is None:
                self._window_seq += 1
                wid = f"win-{self._window_seq}"
                self._stable_window_ids[full_key] = wid
            assigned.append((wid, w))
        return assigned

    def _format_windows(self, rec: AppRecord, raw_windows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for wid, w in self._assign_stable_window_ids(raw_windows):
            bounds, source = self._resolve_window_bounds_cached(rec, wid, w)
            minimized = self._is_window_minimized(w)
            out.append(
                {
                    "windowId": wid,
                    "appName": rec.name,
                    "title": str(w.get("title") or ""),
                    "bounds": bounds,
                    "boundsSource": source,
                    "isOnScreen": not minimized,
                    "onCurrentSpace": True,
                }
            )
        return out

    @staticmethod
    def _bounds_size_changed(a: Dict[str, float], b: Dict[str, float], tol: float = 1.0) -> bool:
        return abs(a["width"] - b["width"]) > tol or abs(a["height"] - b["height"]) > tol

    @staticmethod
    def _bounds_pos_changed(a: Dict[str, float], b: Dict[str, float], tol: float = 1.0) -> bool:
        return abs(a["x"] - b["x"]) > tol or abs(a["y"] - b["y"]) > tol

    @staticmethod
    def _is_window_activated(w: Dict[str, Any]) -> bool:
        return bool(w.get("activated")) or ("activated" in (w.get("states") or []))

    @staticmethod
    def _is_window_minimized(w: Dict[str, Any]) -> bool:
        return bool(w.get("minimized")) or ("minimized" in (w.get("states") or []))

    @staticmethod
    def _is_window_maximized_or_fullscreen(w: Dict[str, Any]) -> bool:
        states = w.get("states") or []
        return (
            bool(w.get("maximized"))
            or bool(w.get("fullscreen"))
            or ("maximized" in states)
            or ("fullscreen" in states)
        )

    @staticmethod
    def _looks_docked_or_tiled(bounds: Dict[str, float]) -> bool:
        try:
            displays = get_displays()
        except Exception:
            return False
        if not displays:
            return False
        for d in displays:
            dw = float(d.get("logical_width") or 0)
            dh = float(d.get("logical_height") or 0)
            if dw <= 0 or dh <= 0:
                continue
            dx = float(d.get("x") or 0)
            dy = float(d.get("y") or 0)
            if (
                abs(bounds["x"] - dx) <= 1.0
                and bounds["y"] > dy
                and abs((bounds["y"] + bounds["height"]) - (dy + dh)) <= 4.0
                and (abs(bounds["width"] - dw) <= 8.0 or abs(bounds["width"] * 2.0 - dw) <= 8.0)
            ):
                return True
        return False

    @staticmethod
    def _looks_frame_relative(bounds: Dict[str, float]) -> bool:
        """True when AT-SPI SCREEN extents look like frame-relative coordinates."""
        return bounds["x"] == 0 and 0 < bounds["y"] <= MAX_SSD_TITLE_BAR_HEIGHT

    def _resolve_window_bounds_cached(
        self, rec: AppRecord, wid: str, w: Dict[str, Any]
    ) -> Tuple[Dict[str, float], str]:
        """Resolve bounds, falling back to the last trusted bounds when AT-SPI is unavailable or frame-relative."""
        resolved = resolve_window_bounds(
            w,
            app_name=rec.name,
            cached_pixel_size=self._window_pixel_sizes.get(wid),
            pid_start_time=rec.pid_start_time,
            return_source=True,
        )
        if isinstance(resolved, tuple) and len(resolved) == 2:
            bounds, raw_source = resolved
        else:
            bounds, raw_source = resolved, "atspi"

        cache_key = (wid, rec.pid_start_time)
        if raw_source != "atspi":
            cached = self._window_good_bounds.get(cache_key)
            if cached is not None:
                if raw_source == "pixel-size" and self._bounds_size_changed(cached, bounds):
                    self._window_good_bounds.pop(cache_key, None)
                    return bounds, raw_source
                return dict(cached), "cached"
            return bounds, raw_source

        # Maximized/fullscreen or edge-docked/tiled windows may legitimately sit at x=0
        # with a small top-bar offset y; only floating windows at (0, <=64) are suspect.
        suspect = (
            self._looks_frame_relative(bounds)
            and not self._is_window_maximized_or_fullscreen(w)
            and not self._looks_docked_or_tiled(bounds)
        )
        if not suspect:
            self._window_good_bounds[cache_key] = dict(bounds)
            return bounds, "atspi"
        cached = self._window_good_bounds.get(cache_key)
        if cached is not None and not self._bounds_size_changed(cached, bounds):
            return dict(cached), "cached"
        if cached is not None:
            self._window_good_bounds.pop(cache_key, None)
        return bounds, "atspi-suspect"

    def _check_screenshot_bounds(self, wid: str, cur_bounds: Dict[str, float]) -> None:
        shot_bounds = self._last_screenshot_bounds.get(wid)
        if shot_bounds is not None and self._bounds_size_changed(shot_bounds, cur_bounds):
            self._last_screenshot_bounds.pop(wid, None)
            raise HelperError(
                "WINDOW_CHANGED",
                f"Window '{wid}' resized since last screenshot; take a new screenshot",
            )

    def _verify_window_for_pointer(
        self,
        rec: AppRecord,
        wid: str,
        expected_bounds: Dict[str, float],
        check_pos: bool = False,
    ) -> Tuple[Dict[str, Any], Dict[str, float]]:
        try:
            raw_win, cur_bounds = self._resolve_window_for_pointer(rec, wid)
        except HelperError as exc:
            if exc.code == "WINDOW_NOT_FOUND":
                self._last_screenshot_bounds.pop(wid, None)
                raise HelperError("WINDOW_CHANGED", f"Window '{wid}' was closed or is no longer available") from exc
            raise
        if self._bounds_size_changed(expected_bounds, cur_bounds) or (
            check_pos and self._bounds_pos_changed(expected_bounds, cur_bounds)
        ):
            self._last_screenshot_bounds.pop(wid, None)
            raise HelperError(
                "WINDOW_CHANGED",
                f"Window '{wid}' moved or resized; observe fresh state or take a new screenshot",
            )
        return raw_win, cur_bounds

    def _local_pointer_for_window(
        self,
        bounds: Dict[str, float],
        gx: float,
        gy: float,
        gesture: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        lx = gx - bounds["x"]
        ly = gy - bounds["y"]
        if 0.0 <= lx <= bounds["width"] and 0.0 <= ly <= bounds["height"]:
            return {"x": round(lx, 2), "y": round(ly, 2), "gesture": gesture}
        return None

    def _resolve_window(self, rec: AppRecord, window_id: str) -> Tuple[Dict[str, Any], Dict[str, float], str]:
        if rec.pid and rec.pid_start_time is not None and not matches_process_identity(rec.pid, rec.pid_start_time):
            raise HelperError(
                "WINDOW_CHANGED",
                f"Process {rec.pid} exited or PID was reused; re-acquire app handle",
            )
        raw_wins = self._match_app_windows(rec)
        for wid, w in self._assign_stable_window_ids(raw_wins):
            if wid == window_id:
                bounds, source = self._resolve_window_bounds_cached(rec, wid, w)
                return w, bounds, source
        raise HelperError("WINDOW_NOT_FOUND", f"Window '{window_id}' not found for '{rec.name}'")

    def _resolve_window_for_pointer(self, rec: AppRecord, window_id: str) -> Tuple[Dict[str, Any], Dict[str, float]]:
        raw_win, bounds, source = self._resolve_window(rec, window_id)
        if self._is_window_minimized(raw_win):
            raise HelperError(
                "WINDOW_MINIMIZED",
                f"Window '{window_id}' is minimized (not on screen); call window.show() before pointer input",
            )
        if source == "atspi-suspect":
            raise HelperError(
                "WINDOW_CHANGED",
                f"Window '{window_id}' global position is unreliable (AT-SPI reported frame-relative bounds and no trusted bounds are cached); move or maximize the window, re-observe, and retry",
            )
        return raw_win, bounds

    @staticmethod
    def _focus_target_window(target: Dict[str, Any], fallback: str = "") -> bool:
        """Focus a toplevel using stable cross-connection selectors (title/app_id/process_name)."""
        candidates: List[str] = []
        for raw in (target.get("title"), target.get("app_id"), target.get("process_name"), fallback):
            s = str(raw or "").strip()
            if s and s not in candidates:
                candidates.append(s)
        for sel in candidates:
            if focus_window(sel):
                return True
        return False

    def _ensure_window_focus_for_keyboard(self, rec: AppRecord, window_id: Optional[str]) -> bool:
        raw_wins = self._match_app_windows(rec)
        if not raw_wins:
            return False
        assigned = self._assign_stable_window_ids(raw_wins)
        target = None
        if window_id:
            for wid, w in assigned:
                if wid == window_id:
                    target = w
                    break
        if target is None:
            if window_id is None and any(self._is_window_activated(w) for w in raw_wins):
                return False
            target = raw_wins[0]
        if self._is_window_activated(target):
            return False
        before_tok = self._get_active_window_token()
        if not self._focus_target_window(target, fallback=rec.name):
            return False
        return self._detect_foreground_changed(before_tok, settle_s=0.05)

    def _handle_request(self, req_id: str, method: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        handler = self._handlers.get(method)
        if handler is None:
            raise HelperError("UNSUPPORTED_METHOD", f"Unsupported CUA method: {method}")
        return handler(req_id, params, prepare_flag)

    # ── Native & Capabilities Handlers ────────────────────────────────────

    def _handle_get_capabilities(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        screen_ok = bool(is_window_copy_capture_safe() or get_displays())
        return {
            "platform": "linux",
            "permissions": {"accessibility": HAVE_ATSPI, "screenRecording": screen_ok},
            "appLevelAccessibility": True,
            "systemInput": True,
            "keyboard": ["app", "window"],
            "sessionLocked": is_session_locked(),
            "methods": list(_ALL_METHODS),
            "coordinateSpace": "screenshot-pixels",
            "browser": False,
        }

    def _handle_permission_status(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        screen_ok = bool(is_window_copy_capture_safe() or get_displays())
        return {
            # @deepseek-ai/dsh-cua@0.3.0-rc.4 (lib/index.js systemPermissions) still validates z.discriminatedUnion("platform", ["darwin", "windows"])
            "platform": "windows",
            "sessionLocked": is_session_locked(),
            "captureAvailable": screen_ok,
            "elevated": os.geteuid() == 0,
            "helper": {
                "name": "dsh-cua-linux-helper",
                "path": os.path.abspath(__file__),
            },
        }

    def _handle_request_permission(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        return {"granted": True}

    def _handle_open_permission_settings(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        return {"opened": False}

    def _handle_application_icons(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        paths = params.get("paths") or []
        return application_icons([str(p) for p in paths])

    def _handle_get_held_inputs(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        return self._held.list_held()

    def _handle_release_held_inputs(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        return self._held.release_all()

    # ── Application & Window Management Handlers ──────────────────────────

    def _handle_list_apps(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        return list_apps()

    def _handle_find_apps(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        return find_apps(params.get("query"), int(params.get("maxAppMatches", 100)))

    def _handle_get_app(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        handle_id = f"app-{uuid.uuid4().hex[:12]}"
        rec = resolve_app(str(params.get("selector") or ""), handle_id)
        self._apps[handle_id] = rec
        return format_get_app_result(rec)

    def _handle_launch_app(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        before_tok = self._get_active_window_token()
        res = launch_app_record(rec)
        res["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.05)
        return res

    def _handle_activate(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        raw_wins = self._match_app_windows(rec)
        if not raw_wins:
            return {"dispatched": False, "foregroundChanged": False}
        already_front = any(
            self._is_window_activated(w) and not self._is_window_minimized(w) for w in raw_wins
        )
        assigned = self._assign_stable_window_ids(raw_wins)
        wid, target = assigned[0]
        if already_front:
            return {
                "dispatched": False,
                "foregroundChanged": False,
                "windowId": wid,
            }
        before_tok = self._get_active_window_token()
        ok = self._focus_target_window(target, fallback=rec.name)
        fg_changed = self._detect_foreground_changed(before_tok, settle_s=0.05) if ok else False
        return {
            "dispatched": bool(ok),
            "foregroundChanged": fg_changed,
            "windowId": wid,
        }

    def _handle_show(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        raw_wins = self._match_app_windows(rec)
        if not raw_wins:
            return {"dispatched": False, "windowId": None, "foregroundChanged": False}
        assigned = self._assign_stable_window_ids(raw_wins)
        req_wid = params.get("windowId")
        wid, target = assigned[0]
        if req_wid:
            for cand_wid, w in assigned:
                if cand_wid == req_wid:
                    wid, target = cand_wid, w
                    break
        before_tok = self._get_active_window_token()
        ok = self._focus_target_window(target, fallback=rec.name)
        fg_changed = self._detect_foreground_changed(before_tok, settle_s=0.05) if ok else False
        return {
            "dispatched": bool(ok),
            "windowId": wid,
            "foregroundChanged": fg_changed,
        }

    def _handle_list_windows(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        raw_wins = self._match_app_windows(rec)
        return self._format_windows(rec, raw_wins)

    # ── Accessibility & Screenshot Handlers ───────────────────────────────

    def _handle_get_state(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        raw_wins = self._match_app_windows(rec)
        assigned = self._assign_stable_window_ids(raw_wins)
        win_results = self._format_windows(rec, raw_wins)
        req_wid = params.get("windowId")
        focused_wid: Optional[str] = None
        target_title: Optional[str] = None
        for wid, w in assigned:
            if self._is_window_activated(w):
                focused_wid = wid
            if req_wid and wid == req_wid:
                target_title = str(w.get("title") or "")
        if req_wid and not any(w["windowId"] == req_wid for w in win_results):
            raise HelperError("WINDOW_NOT_FOUND", f"Window '{req_wid}' not found for '{rec.name}'")

        target_raw_win: Optional[Dict[str, Any]] = None
        target_win_res: Optional[Dict[str, Any]] = None
        lookup_wid = req_wid or focused_wid or (win_results[0]["windowId"] if win_results else None)
        if lookup_wid:
            for wid, w in assigned:
                if wid == lookup_wid:
                    target_raw_win = w
                    break
            for wr in win_results:
                if wr["windowId"] == lookup_wid:
                    target_win_res = wr
                    break

        def _capture_for_ocr() -> Any:
            if target_raw_win is None:
                return None
            t_name = str(target_raw_win.get("title") or target_raw_win.get("app_id") or "")
            if not t_name:
                return None
            try:
                img, _meta = capture_window_image(t_name, include_cursor=False)
                return img
            except Exception:
                return None

        timings: Dict[str, float] = {}
        res = self._snapshots.read_state(
            app_handle=rec.app_handle,
            pid=rec.pid,
            app_id=rec.app_id,
            app_name=rec.name,
            windows_result=win_results,
            window_id=req_wid,
            window_title=target_title,
            focused_window_id=focused_wid,
            include_menus=bool(params.get("includeMenus", False)),
            details=bool(params.get("details", False)),
            show_diff=bool(params.get("showDiff", False)),
            max_elements=int(params.get("maxElements", 500)),
            max_depth=int(params.get("maxDepth", 12)),
            ocr_fallback=self._ocr_fallback,
            window_bounds=target_win_res["bounds"] if target_win_res else None,
            window_bounds_source=target_win_res.get("boundsSource") if target_win_res else None,
            window_minimized=not bool(target_win_res.get("isOnScreen", True)) if target_win_res else False,
            capture_window_fn=_capture_for_ocr if target_raw_win is not None else None,
            pid_start_time=rec.pid_start_time,
            timings_out=timings,
        )
        self._emit_diagnostic(req_id, "atspi", timings.get("atspi_ms", 0.0))
        if "ocr_ms" in timings:
            self._emit_diagnostic(req_id, "ocr", timings["ocr_ms"])
        return res

    def _handle_list_actions(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        return self._snapshots.list_actions(
            str(params["appHandle"]), str(params["snapshotId"]), str(params["elementId"])
        )

    def _handle_get_action_schema(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        return self._snapshots.get_action_schema(str(params["action"]))

    def _handle_invoke(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        before_tok = self._get_active_window_token()
        res = self._snapshots.invoke(
            str(params["appHandle"]), str(params["snapshotId"]), str(params["elementId"])
        )
        res["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.05)
        return res

    def _handle_perform_action(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        before_tok = self._get_active_window_token()
        res = self._snapshots.perform_action(
            str(params["appHandle"]),
            str(params["snapshotId"]),
            str(params["elementId"]),
            str(params["action"]),
            params.get("argument"),
        )
        res["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.05)
        return res

    def _handle_set_value(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        before_tok = self._get_active_window_token()
        res = self._snapshots.set_value(
            str(params["appHandle"]), str(params["snapshotId"]), str(params["elementId"]), params.get("value")
        )
        res["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.05)
        return res

    def _handle_select_text(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        before_tok = self._get_active_window_token()
        res = self._snapshots.select_text(
            str(params["appHandle"]),
            str(params["snapshotId"]),
            str(params["elementId"]),
            str(params["text"]),
            prefix=params.get("prefix"),
            suffix=params.get("suffix"),
            selection_type=str(params.get("selectionType") or "text"),
        )
        res["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.05)
        return res

    def _handle_screenshot(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        t0 = time.monotonic()
        rec = self._get_app_record(str(params["appHandle"]))
        wid = str(params["windowId"])
        raw_win, bounds, _bounds_source = self._resolve_window(rec, wid)
        if self._is_window_minimized(raw_win):
            raise HelperError(
                "WINDOW_MINIMIZED",
                f"Window '{wid}' is minimized; call window.show() before screenshot",
            )

        img = None
        target_win = str(raw_win.get("title") or raw_win.get("app_id") or "")
        capture_err: Optional[Exception] = None
        if target_win:
            try:
                img, _meta = capture_window_image(target_win, include_cursor=False)
            except Exception as exc:
                img = None
                capture_err = exc

        if img is None:
            if _bounds_source == "atspi-suspect":
                raise HelperError(
                    "WINDOW_CHANGED",
                    f"Direct window capture failed and window '{wid}' global position is unreliable (AT-SPI reported frame-relative bounds); cannot safely crop output screenshot",
                )
            # Fallback: native Wayland output capture (or grim/dde) cropped to window bounds
            try:
                full_img, _meta = capture_output_image(include_cursor=False)
                fw, fh = full_img.size
                x0 = max(0, int(round(bounds["x"])))
                y0 = max(0, int(round(bounds["y"])))
                x1 = min(fw, int(round(bounds["x"] + bounds["width"])))
                y1 = min(fh, int(round(bounds["y"] + bounds["height"])))
                img = full_img.crop((x0, y0, x1, y1)) if (x1 > x0 and y1 > y0) else full_img.copy()
            except Exception:
                try:
                    raw_bytes, _, fw, fh = capture_screenshot_raw(output_format="png")
                    from PIL import Image

                    with Image.open(io.BytesIO(raw_bytes)) as full_img:
                        x0 = max(0, int(round(bounds["x"])))
                        y0 = max(0, int(round(bounds["y"])))
                        x1 = min(fw, int(round(bounds["x"] + bounds["width"])))
                        y1 = min(fh, int(round(bounds["y"] + bounds["height"])))
                        img = full_img.crop((x0, y0, x1, y1)) if (x1 > x0 and y1 > y0) else full_img.copy()
                except Exception as exc:
                    raise HelperError(
                        "CAPTURE_UNAVAILABLE",
                        f"Screenshot capture failed: {capture_err or exc}",
                    ) from exc

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png_bytes = buf.getvalue()
        pw, ph = img.size
        self._window_pixel_sizes[wid] = (pw, ph)
        self._last_screenshot_bounds[wid] = dict(bounds)
        self._emit_diagnostic(req_id, "capture", (time.monotonic() - t0) * 1000.0)
        return {
            "mimeType": "image/png",
            "data": base64.b64encode(png_bytes).decode("ascii"),
            "pixelWidth": int(pw),
            "pixelHeight": int(ph),
            "windowId": wid,
            "bounds": bounds,
            "coordinateSpace": "window-pixels",
        }

    # ── Pointer & Keyboard Input Handlers ─────────────────────────────────

    def _handle_mouse_move(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        if "elementId" in params:
            snap_id = str(params["snapshotId"])
            elem_id = str(params["elementId"])
            wid = params.get("windowId") or self._snapshots.get_snapshot_window_id(rec.app_handle, snap_id)
            pointer = None
            win_bounds: Optional[Dict[str, float]] = None
            if wid:
                _, win_bounds = self._resolve_window_for_pointer(rec, str(wid))
            else:
                raw_wins = self._match_app_windows(rec)
                if raw_wins and all(self._is_window_minimized(w) for w in raw_wins):
                    raise HelperError(
                        "WINDOW_MINIMIZED",
                        f"All windows for '{rec.name}' are minimized; call window.show() before pointer input",
                    )
            gx_f, gy_f = self._snapshots.get_element_center(
                rec.app_handle, snap_id, elem_id, window_bounds=win_bounds
            )
            gx, gy = int(round(gx_f)), int(round(gy_f))
            if win_bounds is not None:
                pointer = self._local_pointer_for_window(win_bounds, gx_f, gy_f, {"kind": "move"})
            self._wait_for_prepare_dispatch(req_id, prepare_flag, pointer)
            if prepare_flag:
                self._wait_for_input_gap()
                if wid and win_bounds is not None:
                    _, win_bounds = self._verify_window_for_pointer(rec, str(wid), win_bounds, check_pos=True)
            before_tok = self._get_active_window_token()
            self._mark_agent_input(0.25)
            try:
                result = do_mouse_move(gx, gy)
            finally:
                self._mark_agent_input(0.2)
            result["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.0)
            return result
        wid = str(params["windowId"])
        _, bounds = self._resolve_window_for_pointer(rec, wid)
        self._check_screenshot_bounds(wid, bounds)
        lx, ly = float(params["x"]), float(params["y"])
        self._wait_for_prepare_dispatch(req_id, prepare_flag, {"x": lx, "y": ly, "gesture": {"kind": "move"}})
        if prepare_flag:
            self._wait_for_input_gap()
            _, bounds = self._verify_window_for_pointer(rec, wid, bounds, check_pos=True)
        gx, gy = to_global_coords(bounds, lx, ly)
        before_tok = self._get_active_window_token()
        self._mark_agent_input(0.25)
        try:
            result = do_mouse_move(gx, gy)
        finally:
            self._mark_agent_input(0.2)
        result["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.0)
        return result

    def _handle_click(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        button = str(params.get("mouseButton") or "left")
        count = int(params.get("clickCount") or 1)
        mods = list(params.get("modifiers") or [])
        hold_ms = params.get("holdMs")
        suppress_s = max(0.25, (hold_ms or 0) / 1000.0 + 0.25)
        if "elementId" in params:
            snap_id = str(params["snapshotId"])
            elem_id = str(params["elementId"])
            wid = params.get("windowId") or self._snapshots.get_snapshot_window_id(rec.app_handle, snap_id)
            pointer = None
            win_bounds = None
            if wid:
                _, win_bounds = self._resolve_window_for_pointer(rec, str(wid))
            else:
                raw_wins = self._match_app_windows(rec)
                if raw_wins and all(self._is_window_minimized(w) for w in raw_wins):
                    raise HelperError(
                        "WINDOW_MINIMIZED",
                        f"All windows for '{rec.name}' are minimized; call window.show() before pointer input",
                    )
            gx_f, gy_f = self._snapshots.get_element_center(
                rec.app_handle, snap_id, elem_id, window_bounds=win_bounds
            )
            gx, gy = int(round(gx_f)), int(round(gy_f))
            if win_bounds is not None:
                pointer = self._local_pointer_for_window(
                    win_bounds,
                    gx_f,
                    gy_f,
                    {"kind": "click", "count": count, "holdMs": int(hold_ms or 0)},
                )
            self._wait_for_prepare_dispatch(req_id, prepare_flag, pointer)
            if prepare_flag:
                self._wait_for_input_gap()
                if wid and win_bounds is not None:
                    _, win_bounds = self._verify_window_for_pointer(rec, str(wid), win_bounds, check_pos=True)
            before_tok = self._get_active_window_token()
            self._mark_agent_input(suppress_s)
            try:
                result = do_click(gx, gy, button=button, count=count, modifiers=mods, hold_ms=hold_ms, cancel_event=self._cancel_event)
            finally:
                self._mark_agent_input(0.2)
            result["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.05)
            return result
        wid = str(params["windowId"])
        _, bounds = self._resolve_window_for_pointer(rec, wid)
        self._check_screenshot_bounds(wid, bounds)
        lx, ly = float(params["x"]), float(params["y"])
        self._wait_for_prepare_dispatch(
            req_id,
            prepare_flag,
            {"x": lx, "y": ly, "gesture": {"kind": "click", "count": count, "holdMs": int(hold_ms or 0)}},
        )
        if prepare_flag:
            self._wait_for_input_gap()
            _, bounds = self._verify_window_for_pointer(rec, wid, bounds, check_pos=True)
        gx, gy = to_global_coords(bounds, lx, ly)
        before_tok = self._get_active_window_token()
        self._mark_agent_input(suppress_s)
        try:
            result = do_click(gx, gy, button=button, count=count, modifiers=mods, hold_ms=hold_ms, cancel_event=self._cancel_event)
        finally:
            self._mark_agent_input(0.2)
        result["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.05)
        return result

    def _handle_toggle_mouse(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        wid = str(params["windowId"])
        raw_win, _, _bounds_source = self._resolve_window(rec, wid)
        button = str(params["mouseButton"])
        direction = str(params["direction"])
        if direction == "down" and self._is_window_minimized(raw_win):
            raise HelperError(
                "WINDOW_MINIMIZED",
                f"Window '{wid}' is minimized (not on screen); call window.show() before pointer input",
            )
        mode = "system" if params.get("useSystemInput") else "window"
        before_tok = self._get_active_window_token()
        self._mark_agent_input(0.25)
        try:
            if direction == "down":
                mouse_down(button)
                self._held.record_mouse(rec.app_handle, wid, button, mode)
            else:
                mouse_up(button)
                self._held.remove_mouse(wid, button)
        finally:
            self._mark_agent_input(0.2)
        return {
            "dispatched": True,
            "foregroundChanged": self._detect_foreground_changed(
                before_tok, settle_s=0.05 if direction == "down" else 0.0
            ),
        }

    def _handle_drag(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        wid = str(params["windowId"])
        _, bounds = self._resolve_window_for_pointer(rec, wid)
        self._check_screenshot_bounds(wid, bounds)
        fx, fy = float(params["fromX"]), float(params["fromY"])
        tx, ty = float(params["toX"]), float(params["toY"])
        dur = int(params.get("durationMs", 400))
        steps = int(params.get("steps", 20))
        self._wait_for_prepare_dispatch(
            req_id,
            prepare_flag,
            {"x": fx, "y": fy, "gesture": {"kind": "drag", "toX": tx, "toY": ty, "durationMs": dur}},
        )
        if prepare_flag:
            self._wait_for_input_gap()
            _, bounds = self._verify_window_for_pointer(rec, wid, bounds, check_pos=True)
        fgx, fgy = to_global_coords(bounds, fx, fy)
        tgx, tgy = to_global_coords(bounds, tx, ty)
        before_tok = self._get_active_window_token()
        self._mark_agent_input(max(0.3, dur / 1000.0 + 0.3))
        try:
            result = do_drag(
                fgx,
                fgy,
                tgx,
                tgy,
                button=str(params.get("mouseButton") or "left"),
                modifiers=list(params.get("modifiers") or []),
                duration_ms=dur,
                steps=steps,
                cancel_event=self._cancel_event,
            )
        finally:
            self._mark_agent_input(0.2)
        result["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.05)
        return result

    def _handle_scroll(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        wid = str(params["windowId"])
        _, bounds = self._resolve_window_for_pointer(rec, wid)
        self._check_screenshot_bounds(wid, bounds)
        lx, ly = float(params["x"]), float(params["y"])
        self._wait_for_prepare_dispatch(req_id, prepare_flag, {"x": lx, "y": ly, "gesture": {"kind": "move"}})
        if prepare_flag:
            self._wait_for_input_gap()
            _, bounds = self._verify_window_for_pointer(rec, wid, bounds, check_pos=True)
        gx, gy = to_global_coords(bounds, lx, ly)
        before_tok = self._get_active_window_token()
        self._mark_agent_input(0.25)
        try:
            result = do_scroll(gx, gy, int(params["deltaLinesX"]), int(params["deltaLinesY"]))
        finally:
            self._mark_agent_input(0.2)
        result["foregroundChanged"] = self._detect_foreground_changed(before_tok, settle_s=0.0)
        return result

    def _handle_type_text(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        self._wait_for_prepare_dispatch(req_id, prepare_flag, None)
        before_tok = self._get_active_window_token()
        focused = self._ensure_window_focus_for_keyboard(rec, params.get("windowId"))
        result = do_type_text(str(params.get("text") or ""))
        result["foregroundChanged"] = focused or self._detect_foreground_changed(before_tok, settle_s=0.0)
        return result

    def _handle_paste(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        self._wait_for_prepare_dispatch(req_id, prepare_flag, None)
        before_tok = self._get_active_window_token()
        focused = self._ensure_window_focus_for_keyboard(rec, params.get("windowId"))
        result = do_paste(str(params.get("text") or ""), int(params.get("maxClipboardBytes", 1_048_576)))
        result["foregroundChanged"] = focused or self._detect_foreground_changed(before_tok, settle_s=0.0)
        return result

    def _handle_press_key(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        self._wait_for_prepare_dispatch(req_id, prepare_flag, None)
        before_tok = self._get_active_window_token()
        focused = self._ensure_window_focus_for_keyboard(rec, params.get("windowId"))
        result = do_press_key(str(params["key"]), list(params.get("modifiers") or []))
        result["foregroundChanged"] = focused or self._detect_foreground_changed(before_tok, settle_s=0.03)
        return result

    def _handle_send_key_event(self, req_id: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        rec = self._get_app_record(str(params["appHandle"]))
        self._wait_for_input_gap()
        self._wait_for_prepare_dispatch(req_id, prepare_flag, None)
        before_tok = self._get_active_window_token()
        focused = self._ensure_window_focus_for_keyboard(rec, params.get("windowId"))
        key = str(params["key"])
        direction = str(params["direction"])
        wid = params.get("windowId")
        mode = "system" if params.get("useSystemInput") else "window"
        send_key_event(key, direction)
        if direction == "down":
            self._held.record_key(rec.app_handle, key, mode, window_id=wid)
        else:
            self._held.remove_key(rec.app_handle, key)
        return {
            "dispatched": True,
            "foregroundChanged": focused or self._detect_foreground_changed(before_tok, settle_s=0.0),
        }

    def _worker_loop(self) -> None:
        while True:
            frame = self._req_queue.get()
            if frame is None:
                break
            req_id = str(frame.get("id") or "")
            method = str(frame.get("method") or "")
            params = frame.get("params") or {}
            prepare_flag = bool(frame.get("prepare", False))

            with self._state_lock:
                self._active_id = req_id
                self._cancel_event.clear()
                self._dispatch_event.clear()
                self._kill_switch_triggered.clear()

            t_req = time.monotonic()
            try:
                result = self._handle_request(req_id, method, params, prepare_flag)
                if self._kill_switch_triggered.is_set() and method in _INPUT_METHODS:
                    raise HelperError("USER_ABORTED", "Operation aborted by global kill switch (double Esc)")
                if method in _INPUT_METHODS:
                    self._emit_diagnostic(req_id, "input", (time.monotonic() - t_req) * 1000.0)
                self._emit({"id": req_id, "result": result})
            except HelperError as exc:
                err_code = exc.code
                err_msg = exc.message
                if self._kill_switch_triggered.is_set() and exc.code in ("CANCELLED", "NATIVE_CANCELLED"):
                    err_code = "USER_ABORTED"
                    err_msg = "Operation aborted by global kill switch (double Esc)"
                if method in _INPUT_METHODS:
                    self._emit_diagnostic(req_id, "input", (time.monotonic() - t_req) * 1000.0, error_code=err_code)
                self._emit({"id": req_id, "error": {"code": err_code, "message": err_msg}})
            except Exception as exc:
                if method in _INPUT_METHODS:
                    self._emit_diagnostic(
                        req_id, "input", (time.monotonic() - t_req) * 1000.0, error_code="INTERNAL_ERROR"
                    )
                self._emit({"id": req_id, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}})
            finally:
                with self._state_lock:
                    self._active_id = None

    def serve(self) -> int:
        # Ensure wayland env defaults are populated for child/Wayland calls
        os.environ.update(wayland_env())
        if self._enable_monitor and self._monitor is None:
            self._monitor = WaylandSessionMonitor()
            self._owns_monitor = True
            self._monitor.start(timeout_s=1.0)
        if self._enable_kill_switch and self._kill_switch is None:
            self._kill_switch = KillSwitchMonitor(self._on_kill_switch)
            self._kill_switch.start()
        worker = threading.Thread(target=self._worker_loop, daemon=True)
        worker.start()

        try:
            for raw_line in self._stdin:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception as exc:
                    sys.stderr.write(f"[dsh-cua-linux] invalid JSON frame: {exc}\n")
                    sys.stderr.flush()
                    continue

                msg_type = msg.get("type")
                if msg_type == "cancel":
                    with self._state_lock:
                        if self._active_id == msg.get("id"):
                            self._cancel_event.set()
                            self._dispatch_event.set()
                    continue
                if msg_type == "dispatch":
                    with self._state_lock:
                        if self._active_id == msg.get("id"):
                            self._dispatch_event.set()
                    continue

                self._req_queue.put(msg)
        finally:
            self._req_queue.put(None)
            worker.join(timeout=5.0)
            self._held.release_all()
            if self._kill_switch is not None:
                self._kill_switch.stop()
            if self._owns_monitor and self._monitor is not None:
                self._monitor.stop()
        return 0
