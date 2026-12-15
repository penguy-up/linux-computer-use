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
from typing import Any, Dict, List, Optional, Tuple

from ..config import wayland_env
from ..input.keyboard import send_key_event
from ..input.pointer import mouse_down, mouse_up
from ..screenshot import capture_screenshot_raw
from ..wayland.capture import capture_output_image, capture_window_image, is_window_copy_capture_safe
from ..wayland.outputs import get_displays
from ..wayland.toplevels import list_toplevels
from ..windowing.treeland import focus_window, get_active_window, list_windows
from .accessibility import HAVE_ATSPI, SnapshotStore, resolve_window_bounds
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

    def __init__(self, stdin: Any = None, stdout: Any = None) -> None:
        self._stdin = stdin or sys.stdin
        self._stdout = stdout or sys.stdout
        self._write_lock = threading.Lock()
        self._apps: Dict[str, AppRecord] = {}
        self._snapshots = SnapshotStore()
        self._held = HeldInputTracker()
        self._window_pixel_sizes: Dict[str, Tuple[int, int]] = {}
        self._last_screenshot_bounds: Dict[str, Dict[str, float]] = {}
        self._stable_window_ids: Dict[Tuple[Optional[int], str, int], str] = {}
        self._window_seq: int = 0

        self._req_queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        self._state_lock = threading.Lock()
        self._active_id: Optional[str] = None
        self._cancel_event = threading.Event()
        self._dispatch_event = threading.Event()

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

    def _match_app_windows(self, rec: AppRecord) -> List[Dict[str, Any]]:
        all_wins = list_windows()
        matched: List[Dict[str, Any]] = []
        targets = {x.lower() for x in (rec.app_id, rec.desktop_id, rec.bundle_id, rec.name) if x}
        for w in all_wins:
            if rec.pid and w.get("pid") == rec.pid:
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
            pid = w.get("pid") if isinstance(w.get("pid"), int) else None
            aid = str(w.get("app_id") or w.get("process_name") or "")
            base_key = (pid, aid)
            occ = seen_counts.get(base_key, 0)
            seen_counts[base_key] = occ + 1
            full_key = (pid, aid, occ)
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
            bounds = resolve_window_bounds(
                w,
                app_name=rec.name,
                cached_pixel_size=self._window_pixel_sizes.get(wid),
            )
            states = w.get("states") or []
            minimized = bool(w.get("minimized")) or ("minimized" in states)
            out.append(
                {
                    "windowId": wid,
                    "appName": rec.name,
                    "title": str(w.get("title") or ""),
                    "bounds": bounds,
                    "isOnScreen": not minimized,
                    "onCurrentSpace": True,
                }
            )
        return out

    def _resolve_window(self, rec: AppRecord, window_id: str) -> Tuple[Dict[str, Any], Dict[str, float]]:
        raw_wins = self._match_app_windows(rec)
        for wid, w in self._assign_stable_window_ids(raw_wins):
            if wid == window_id:
                bounds = resolve_window_bounds(
                    w,
                    app_name=rec.name,
                    cached_pixel_size=self._window_pixel_sizes.get(wid),
                )
                return w, bounds
        raise HelperError("WINDOW_NOT_FOUND", f"Window '{window_id}' not found for '{rec.name}'")

    def _ensure_window_focus_for_keyboard(self, rec: AppRecord, window_id: Optional[str]) -> None:
        raw_wins = self._match_app_windows(rec)
        if not raw_wins:
            return
        assigned = self._assign_stable_window_ids(raw_wins)
        target = None
        if window_id:
            for wid, w in assigned:
                if wid == window_id:
                    target = w
                    break
        if target is None:
            target = raw_wins[0]
        if target.get("activated"):
            return
        focus_target = str(target.get("identifier") or target.get("app_id") or target.get("title") or "")
        if focus_target:
            focus_window(focus_target)
            time.sleep(0.05)

    def _handle_request(self, req_id: str, method: str, params: Dict[str, Any], prepare_flag: bool) -> Any:
        if method == "getCapabilities":
            screen_ok = bool(is_window_copy_capture_safe() or get_displays())
            return {
                "platform": "linux",
                "permissions": {"accessibility": HAVE_ATSPI, "screenRecording": screen_ok},
                "appLevelAccessibility": True,
                "systemInput": True,
                "keyboard": ["app", "window"],
                "sessionLocked": False,
                "methods": list(_ALL_METHODS),
                "coordinateSpace": "screenshot-pixels",
                "browser": False,
            }

        if method == "permissionStatus":
            screen_ok = bool(is_window_copy_capture_safe() or get_displays())
            return {
                # dsh-cua/src/access.ts strictly validates 'darwin' | 'windows' in permissionStatus
                "platform": "windows",
                "sessionLocked": False,
                "captureAvailable": screen_ok,
                "elevated": os.geteuid() == 0,
                "helper": {
                    "name": "dsh-cua-linux-helper",
                    "path": os.path.abspath(__file__),
                },
            }

        if method == "requestPermission":
            return {"granted": True}

        if method == "openPermissionSettings":
            return {"opened": False}

        if method == "applicationIcons":
            paths = params.get("paths") or []
            return application_icons([str(p) for p in paths])

        if method == "getHeldInputs":
            return self._held.list_held()

        if method == "releaseHeldInputs":
            return self._held.release_all()

        if method == "listApps":
            return list_apps()

        if method == "findApps":
            return find_apps(params.get("query"), int(params.get("maxAppMatches", 100)))

        if method == "getApp":
            handle_id = f"app-{uuid.uuid4().hex[:12]}"
            rec = resolve_app(str(params.get("selector") or ""), handle_id)
            self._apps[handle_id] = rec
            return format_get_app_result(rec)

        if method == "launchApp":
            rec = self._get_app_record(str(params["appHandle"]))
            return launch_app_record(rec)

        if method == "activate":
            rec = self._get_app_record(str(params["appHandle"]))
            raw_wins = self._match_app_windows(rec)
            if not raw_wins:
                return {"dispatched": False, "foregroundChanged": False}
            already_front = any(bool(w.get("activated")) for w in raw_wins)
            assigned = self._assign_stable_window_ids(raw_wins)
            wid, target = assigned[0]
            ok = focus_window(str(target.get("identifier") or target.get("app_id") or rec.name))
            return {
                "dispatched": bool(ok) and not already_front,
                "foregroundChanged": bool(ok) and not already_front,
                "windowId": wid,
            }

        if method == "show":
            rec = self._get_app_record(str(params["appHandle"]))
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
            before_app, before_title = get_active_window()
            ok = focus_window(str(target.get("identifier") or target.get("app_id") or rec.name))
            after_app, after_title = get_active_window()
            fg_changed = (before_app, before_title) != (after_app, after_title)
            return {
                "dispatched": bool(ok),
                "windowId": wid,
                "foregroundChanged": fg_changed,
            }

        if method == "listWindows":
            rec = self._get_app_record(str(params["appHandle"]))
            raw_wins = self._match_app_windows(rec)
            return self._format_windows(rec, raw_wins)

        if method == "getState":
            rec = self._get_app_record(str(params["appHandle"]))
            raw_wins = self._match_app_windows(rec)
            assigned = self._assign_stable_window_ids(raw_wins)
            win_results = self._format_windows(rec, raw_wins)
            req_wid = params.get("windowId")
            focused_wid: Optional[str] = None
            target_title: Optional[str] = None
            for wid, w in assigned:
                if w.get("activated"):
                    focused_wid = wid
                if req_wid and wid == req_wid:
                    target_title = str(w.get("title") or "")
            if req_wid and not any(w["windowId"] == req_wid for w in win_results):
                raise HelperError("WINDOW_NOT_FOUND", f"Window '{req_wid}' not found for '{rec.name}'")
            return self._snapshots.read_state(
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
            )

        if method == "listActions":
            return self._snapshots.list_actions(
                str(params["appHandle"]), str(params["snapshotId"]), str(params["elementId"])
            )

        if method == "getActionSchema":
            return self._snapshots.get_action_schema(str(params["action"]))

        if method == "invoke":
            return self._snapshots.invoke(
                str(params["appHandle"]), str(params["snapshotId"]), str(params["elementId"])
            )

        if method == "performAction":
            return self._snapshots.perform_action(
                str(params["appHandle"]),
                str(params["snapshotId"]),
                str(params["elementId"]),
                str(params["action"]),
                params.get("argument"),
            )

        if method == "setValue":
            return self._snapshots.set_value(
                str(params["appHandle"]), str(params["snapshotId"]), str(params["elementId"]), params.get("value")
            )

        if method == "selectText":
            return self._snapshots.select_text(
                str(params["appHandle"]),
                str(params["snapshotId"]),
                str(params["elementId"]),
                str(params["text"]),
                prefix=params.get("prefix"),
                suffix=params.get("suffix"),
                selection_type=str(params.get("selectionType") or "text"),
            )

        if method == "screenshot":
            t0 = time.monotonic()
            rec = self._get_app_record(str(params["appHandle"]))
            wid = str(params["windowId"])
            raw_win, bounds = self._resolve_window(rec, wid)
            self._emit_diagnostic(req_id, "helper.capture.start", 0.0)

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
                states = raw_win.get("states") or []
                is_minimized = bool(raw_win.get("minimized")) or ("minimized" in states)
                if is_minimized:
                    raise HelperError(
                        "WINDOW_MINIMIZED",
                        f"Window '{wid}' is minimized; call window.show() before screenshot",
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
            self._emit_diagnostic(req_id, "helper.capture.done", (time.monotonic() - t0) * 1000.0)
            return {
                "mimeType": "image/png",
                "data": base64.b64encode(png_bytes).decode("ascii"),
                "pixelWidth": int(pw),
                "pixelHeight": int(ph),
                "windowId": wid,
                "bounds": bounds,
                "coordinateSpace": "window-pixels",
            }

        if method == "mouseMove":
            rec = self._get_app_record(str(params["appHandle"]))
            if "elementId" in params:
                gx_f, gy_f = self._snapshots.get_element_center(
                    rec.app_handle, str(params["snapshotId"]), str(params["elementId"])
                )
                gx, gy = int(round(gx_f)), int(round(gy_f))
                wid = params.get("windowId")
                pointer = {"x": gx, "y": gy, "gesture": {"kind": "move"}} if wid else None
                self._wait_for_prepare_dispatch(req_id, prepare_flag, pointer)
                return do_mouse_move(gx, gy)
            wid = str(params["windowId"])
            _, bounds = self._resolve_window(rec, wid)
            lx, ly = float(params["x"]), float(params["y"])
            self._wait_for_prepare_dispatch(req_id, prepare_flag, {"x": lx, "y": ly, "gesture": {"kind": "move"}})
            gx, gy = to_global_coords(bounds, lx, ly)
            return do_mouse_move(gx, gy)

        if method == "click":
            rec = self._get_app_record(str(params["appHandle"]))
            button = str(params.get("mouseButton") or "left")
            count = int(params.get("clickCount") or 1)
            mods = list(params.get("modifiers") or [])
            hold_ms = params.get("holdMs")
            if "elementId" in params:
                gx_f, gy_f = self._snapshots.get_element_center(
                    rec.app_handle, str(params["snapshotId"]), str(params["elementId"])
                )
                gx, gy = int(round(gx_f)), int(round(gy_f))
                wid = params.get("windowId")
                pointer = (
                    {"x": gx, "y": gy, "gesture": {"kind": "click", "count": count, "holdMs": int(hold_ms or 0)}}
                    if wid
                    else None
                )
                self._wait_for_prepare_dispatch(req_id, prepare_flag, pointer)
                return do_click(gx, gy, button=button, count=count, modifiers=mods, hold_ms=hold_ms, cancel_event=self._cancel_event)
            wid = str(params["windowId"])
            _, bounds = self._resolve_window(rec, wid)
            lx, ly = float(params["x"]), float(params["y"])
            self._wait_for_prepare_dispatch(
                req_id,
                prepare_flag,
                {"x": lx, "y": ly, "gesture": {"kind": "click", "count": count, "holdMs": int(hold_ms or 0)}},
            )
            gx, gy = to_global_coords(bounds, lx, ly)
            return do_click(gx, gy, button=button, count=count, modifiers=mods, hold_ms=hold_ms, cancel_event=self._cancel_event)

        if method == "toggleMouse":
            rec = self._get_app_record(str(params["appHandle"]))
            wid = str(params["windowId"])
            self._resolve_window(rec, wid)
            button = str(params["mouseButton"])
            direction = str(params["direction"])
            mode = "system" if params.get("useSystemInput") else "window"
            if direction == "down":
                mouse_down(button)
                self._held.record_mouse(rec.app_handle, wid, button, mode)
            else:
                mouse_up(button)
                self._held.remove_mouse(wid, button)
            return {"dispatched": True}

        if method == "drag":
            rec = self._get_app_record(str(params["appHandle"]))
            wid = str(params["windowId"])
            _, bounds = self._resolve_window(rec, wid)
            fx, fy = float(params["fromX"]), float(params["fromY"])
            tx, ty = float(params["toX"]), float(params["toY"])
            dur = int(params.get("durationMs", 400))
            steps = int(params.get("steps", 20))
            self._wait_for_prepare_dispatch(
                req_id,
                prepare_flag,
                {"x": fx, "y": fy, "gesture": {"kind": "drag", "toX": tx, "toY": ty, "durationMs": dur}},
            )
            fgx, fgy = to_global_coords(bounds, fx, fy)
            tgx, tgy = to_global_coords(bounds, tx, ty)
            return do_drag(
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

        if method == "scroll":
            rec = self._get_app_record(str(params["appHandle"]))
            wid = str(params["windowId"])
            _, bounds = self._resolve_window(rec, wid)
            lx, ly = float(params["x"]), float(params["y"])
            self._wait_for_prepare_dispatch(req_id, prepare_flag, {"x": lx, "y": ly, "gesture": {"kind": "move"}})
            gx, gy = to_global_coords(bounds, lx, ly)
            return do_scroll(gx, gy, int(params["deltaLinesX"]), int(params["deltaLinesY"]))

        if method == "typeText":
            rec = self._get_app_record(str(params["appHandle"]))
            self._wait_for_prepare_dispatch(req_id, prepare_flag, None)
            self._ensure_window_focus_for_keyboard(rec, params.get("windowId"))
            return do_type_text(str(params.get("text") or ""))

        if method == "paste":
            rec = self._get_app_record(str(params["appHandle"]))
            self._wait_for_prepare_dispatch(req_id, prepare_flag, None)
            self._ensure_window_focus_for_keyboard(rec, params.get("windowId"))
            return do_paste(str(params.get("text") or ""), int(params.get("maxClipboardBytes", 1_048_576)))

        if method == "pressKey":
            rec = self._get_app_record(str(params["appHandle"]))
            self._wait_for_prepare_dispatch(req_id, prepare_flag, None)
            self._ensure_window_focus_for_keyboard(rec, params.get("windowId"))
            return do_press_key(str(params["key"]), list(params.get("modifiers") or []))

        if method == "sendKeyEvent":
            rec = self._get_app_record(str(params["appHandle"]))
            self._wait_for_prepare_dispatch(req_id, prepare_flag, None)
            self._ensure_window_focus_for_keyboard(rec, params.get("windowId"))
            key = str(params["key"])
            direction = str(params["direction"])
            wid = params.get("windowId")
            mode = "system" if params.get("useSystemInput") else "window"
            send_key_event(key, direction)
            if direction == "down":
                self._held.record_key(rec.app_handle, key, mode, window_id=wid)
            else:
                self._held.remove_key(rec.app_handle, key)
            return {"dispatched": True}

        raise HelperError("UNSUPPORTED_METHOD", f"Unsupported CUA method: {method}")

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

            try:
                result = self._handle_request(req_id, method, params, prepare_flag)
                self._emit({"id": req_id, "result": result})
            except HelperError as exc:
                self._emit({"id": req_id, "error": {"code": exc.code, "message": exc.message}})
            except Exception as exc:
                self._emit({"id": req_id, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}})
            finally:
                with self._state_lock:
                    self._active_id = None

    def serve(self) -> int:
        # Ensure wayland env defaults are populated for child/Wayland calls
        os.environ.update(wayland_env())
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
        return 0
