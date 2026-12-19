"""helper NDJSON stdio 驱动（协议 protocol/dsh-helper.v1.json）。

真实进程：python -m deepin_computer_use.dsh_helper（CuaHelperServer.serve）。
发送 {"id", "method", "params"} 行；按 "id" 收 {"id","result"} / {"id","error"}；
无 id 的帧（diagnostic/prepare）记录或忽略。

已知协议约束（与计划书假设的差异，已如实适配）：

- screenshot 必须带 appHandle + windowId（window-scoped），协议没有全屏截图
  方法 → 无 app/window 的截图请求抛 UNSUPPORTED；
- listWindows 同样要求 appHandle → 全局窗口列表通过 listApps+listWindows 合并；
- minimize/close 无对应方法 → UNSUPPORTED；
- getState 返回 tree 为文本渲染（details=true 才带 bounds），本驱动负责解析为
  Node 列表。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from .base import Driver, DriverError, unsupported

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

_NAME_RE = re.compile(r'^"((?:[^"\\]|\\.)*)"')
_VALUE_RE = re.compile(r' value="((?:[^"\\]|\\.)*)"')
_ACTIONS_RE = re.compile(r" actions=\[([^\]]*)\]")
_BOUNDS_RE = re.compile(r" bounds=\((-?\d+),(-?\d+),(\d+)x(\d+)\)")
_ESCAPES = {"n": "\n", '"': '"', "\\": "\\"}


def _unescape(s: str) -> str:
    if "\\" not in s:
        return s
    out: List[str] = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s) and s[i + 1] in _ESCAPES:
            out.append(_ESCAPES[s[i + 1]])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _parse_tree_text(text: str, snapshot_id: str) -> List[Dict[str, Any]]:
    """解析 helper getState 返回的树渲染文本为 Node 列表。

    行格式：[eN] role "name" value="…" states=[…] actions=[…] bounds=(x,y,WxH)；
    密码节点为 … [redacted]；"# RapidOCR virtual elements" 之后的元素是 OCR
    兜底虚拟节点（role "ocr text"）。
    """
    nodes: List[Dict[str, Any]] = []
    virtual = False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if "virtual elements" in line:
                virtual = True
            continue
        m = re.match(r"^\[(e\d+)\]\s+(.*)$", line)
        if not m:
            continue
        eid, rest = m.group(1), m.group(2)
        # 元数据标记一定以 " value= / states= / actions= / bounds= / [redacted]"
        # 开头；name/value 内的引号已被渲染端转义，因此首次出现即为顶层标记。
        cut = len(rest)
        for marker in (' value="', " states=[", " actions=[", " bounds=(", " [redacted]"):
            idx = rest.find(marker)
            if idx != -1:
                cut = min(cut, idx)
        head, tail = rest[:cut], rest[cut:]
        if '"' in head:
            qi = head.index('"')
            role = head[:qi].strip()
            nm = _NAME_RE.match(head[qi:])
            name = _unescape(nm.group(1)) if nm else ""
        else:
            role = head.strip()
            name = ""
        is_password = "[redacted]" in tail
        text_val: Optional[str] = None
        vm = _VALUE_RE.search(tail)
        if vm:
            text_val = _unescape(vm.group(1))
        if is_password:
            text_val = ""
        actions: List[str] = []
        am = _ACTIONS_RE.search(tail)
        if am and am.group(1).strip():
            actions = [a.strip() for a in am.group(1).split(",") if a.strip()]
        bounds: Optional[Dict[str, int]] = None
        bm = _BOUNDS_RE.search(tail)
        if bm:
            bounds = {
                "x": int(bm.group(1)),
                "y": int(bm.group(2)),
                "w": int(bm.group(3)),
                "h": int(bm.group(4)),
            }
        nodes.append(
            {
                "id": eid,
                "role": role.lower(),
                "name": name,
                "text": text_val,
                "is_password": is_password,
                "bounds": bounds,
                "actions": actions,
                "snapshot": snapshot_id,
                "virtual": virtual,
            }
        )
    return nodes


class HelperDriver(Driver):
    """CuaHelperServer 的同步 NDJSON 客户端。"""

    name = "helper"

    def __init__(self) -> None:
        super().__init__()
        self._stdin: Any = None
        self._lock = threading.Lock()
        self._next_id = 0
        self._replies: Dict[str, Any] = {}
        self._frames: List[Dict[str, Any]] = []  # diagnostic/prepare 帧（诊断用）
        self._reader: Optional[threading.Thread] = None

    # ── 生命周期 ─────────────────────────────────────────────────────
    def start(self, env: Dict[str, str]) -> None:
        child_env = dict(env)
        old = child_env.get("PYTHONPATH")
        child_env["PYTHONPATH"] = os.pathsep.join([_REPO_ROOT, old]) if old else _REPO_ROOT
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "deepin_computer_use.dsh_helper"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=child_env,
            cwd=_REPO_ROOT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self._stdin = self.proc.stdin
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        # 就绪探测（服务端要拉起 Wayland monitor / kill switch，首次较慢）
        self._request("getCapabilities", {}, timeout_ms=20000)

    def stop(self) -> None:
        try:
            if self._stdin is not None:
                try:
                    self._stdin.close()
                except Exception:
                    pass
        finally:
            if self.proc is not None and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                    self.proc.wait(timeout=5)
                except Exception:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass

    def _read_loop(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for raw in self.proc.stdout:
            line = raw.strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except Exception:
                continue
            if not isinstance(frame, dict):
                continue
            fid = frame.get("id")
            if fid is None:
                self._frames.append(frame)
                continue
            self._replies[str(fid)] = frame

    def _send(self, method: str, params: Dict[str, Any]) -> str:
        if not self.alive():
            raise DriverError("helper process exited", code="DRIVER_EXITED")
        with self._lock:
            self._next_id += 1
            rid = str(self._next_id)
            frame = {"id": rid, "method": method, "params": params}
            assert self._stdin is not None
            try:
                self._stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
                self._stdin.flush()
            except (BrokenPipeError, ValueError, OSError) as exc:
                raise DriverError("helper write failed: " + str(exc), code="DRIVER_EXITED") from exc
        return rid

    def _request(self, method: str, params: Dict[str, Any], timeout_ms: int = 5000) -> Any:
        rid = self._send(method, params)
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while True:
            if rid in self._replies:
                frame = self._replies.pop(rid)
                if "error" in frame:
                    err = frame.get("error") or {}
                    raise DriverError(
                        str(err.get("message") or err),
                        code=(str(err.get("code")) if err.get("code") else None),
                        raw=frame,
                    )
                return frame.get("result")
            if self.proc is not None and self.proc.poll() is not None:
                raise DriverError(
                    "helper process exited rc=" + str(self.proc.poll()) + " while waiting " + method,
                    code="DRIVER_EXITED",
                )
            if time.monotonic() >= deadline:
                raise DriverError(
                    "helper " + method + " timed out after " + str(timeout_ms) + "ms",
                    code="TIMEOUT",
                )
            time.sleep(0.01)

    # ── 应用与树 ─────────────────────────────────────────────────────
    def _pid_for(self, query: str) -> Optional[int]:
        try:
            rows = self._request("findApps", {"query": query}, timeout_ms=3000)
        except DriverError:
            return None
        q = query.strip().lower()
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            hay = {
                str(row.get("id") or "").lower(),
                str(row.get("bundleId") or "").lower(),
                str(row.get("name") or "").lower(),
                str(row.get("displayName") or "").lower(),
            }
            if q in hay and isinstance(row.get("pid"), int):
                return int(row["pid"])
        return None

    def find_app(self, query: str, timeout_ms: int = 5000) -> Dict[str, Any]:
        deadline = time.monotonic() + max(0.2, timeout_ms / 1000.0)
        last: Optional[DriverError] = None
        while True:
            try:
                res = self._request("getApp", {"selector": query}, timeout_ms=3000)
                handle = str(res.get("appHandle") or "")
                if not handle:
                    raise DriverError(
                        "getApp(" + repr(query) + ") returned no appHandle", code="APP_NOT_FOUND"
                    )
                app = {"handle": handle, "name": str(res.get("name") or query), "pid": self._pid_for(query)}
                return app
            except DriverError as exc:
                if exc.code in ("TIMEOUT", "DRIVER_EXITED", "AMBIGUOUS_APP"):
                    raise
                # 协议事实：getApp 只匹配运行应用的 id/bundleId/name 与 .desktop 目录，
                # 不匹配窗口标题；GTK fixture 在 treeland 下窗口 app_id 可能退化为
                # 进程名（如 python3.12），此时按窗口标题回退定位。
                by_title = self._find_app_by_title(query)
                if by_title is not None:
                    return by_title
                last = exc
            if time.monotonic() >= deadline:
                raise DriverError(
                    "app " + repr(query) + " not found within " + str(timeout_ms) + "ms: " + str(last),
                    code="APP_NOT_FOUND",
                )
            time.sleep(0.2)

    def _find_app_by_title(self, query: str) -> Optional[Dict[str, Any]]:
        """按窗口标题子串定位：遍历运行应用 → listWindows 匹配标题 → 按 PID 选中。

        resolve_app 支持十进制 PID 选择器（apps.resolve_app 第 2 步），据此拿到
        准确的 appHandle 而不触发隐式 launch。
        """
        q = query.strip().lower()
        if not q:
            return None
        try:
            apps = self._request("listApps", {}, timeout_ms=4000)
        except DriverError:
            return None
        for row in apps or []:
            if not isinstance(row, dict) or not row.get("isRunning", False):
                continue
            identity = str(row.get("identity") or row.get("id") or "")
            if not identity:
                continue
            try:
                detail = self._request("getApp", {"selector": identity}, timeout_ms=3000)
                wins = self._request(
                    "listWindows", {"appHandle": detail.get("appHandle")}, timeout_ms=4000
                )
            except DriverError:
                continue
            for w in wins or []:
                if isinstance(w, dict) and q in str(w.get("title") or "").lower():
                    handle = str(detail.get("appHandle") or "")
                    if not handle:
                        return None
                    pid = row.get("pid") if isinstance(row.get("pid"), int) else None
                    return {"handle": handle, "name": q, "pid": pid}
        return None

    def get_state(
        self,
        app: Optional[Dict[str, Any]],
        window_id: Optional[str] = None,
        timeout_ms: int = 10000,
    ) -> Dict[str, Any]:
        if not app:
            raise DriverError("helper getState requires an app handle", code="UNSUPPORTED")
        params: Dict[str, Any] = {
            "appHandle": app["handle"],
            "details": True,
            "maxElements": 2000,
            "maxDepth": 25,
        }
        if window_id:
            params["windowId"] = window_id
        return self._request("getState", params, timeout_ms=timeout_ms)

    def tree(self, app: Optional[Dict[str, Any]], timeout_ms: int = 10000) -> List[Dict[str, Any]]:
        res = self.get_state(app, timeout_ms=timeout_ms)
        return _parse_tree_text(str(res.get("tree") or ""), str(res.get("snapshotId") or ""))

    @staticmethod
    def _require_snapshot(app: Optional[Dict[str, Any]], node: Dict[str, Any]) -> Tuple[str, str]:
        if not app:
            raise DriverError("helper semantic action requires an app handle", code="UNSUPPORTED")
        snap = str(node.get("snapshot") or "")
        if not snap:
            raise DriverError("node has no snapshotId; run tree/find first", code="STALE_SNAPSHOT")
        return str(app["handle"]), snap

    def set_value(self, app: Optional[Dict[str, Any]], node: Dict[str, Any], value: Any) -> Any:
        handle, snap = self._require_snapshot(app, node)
        return self._request(
            "setValue",
            {"appHandle": handle, "snapshotId": snap, "elementId": node["id"], "value": value},
        )

    def invoke(self, app: Optional[Dict[str, Any]], node: Dict[str, Any]) -> Any:
        handle, snap = self._require_snapshot(app, node)
        return self._request(
            "invoke", {"appHandle": handle, "snapshotId": snap, "elementId": node["id"]}
        )

    def select_text(self, app: Optional[Dict[str, Any]], node: Dict[str, Any], text: str) -> Any:
        handle, snap = self._require_snapshot(app, node)
        return self._request(
            "selectText",
            {"appHandle": handle, "snapshotId": snap, "elementId": node["id"], "text": text},
        )

    # ── 截图（window-scoped）────────────────────────────────────────
    def _resolve_window_id(
        self, app: Optional[Dict[str, Any]], window: Optional[str], timeout_ms: int
    ) -> Optional[str]:
        state = self.get_state(app, timeout_ms=timeout_ms)
        wins = [w for w in (state.get("windows") or []) if isinstance(w, dict)]
        if window:
            q = str(window).lower()
            for w in wins:
                title = str(w.get("title") or "").lower()
                wid = str(w.get("windowId") or "").lower()
                if q in title or q == wid:
                    return str(w.get("windowId"))
        focused = state.get("focusedWindowId")
        if focused:
            return str(focused)
        if wins:
            return str(wins[0].get("windowId"))
        return None

    def screenshot(
        self,
        app: Optional[Dict[str, Any]] = None,
        window: Optional[str] = None,
        fmt: str = "png",
        max_bytes: Optional[int] = None,
        som: bool = False,
    ) -> Dict[str, Any]:
        if fmt and str(fmt).lower() != "png":
            raise DriverError(
                "helper protocol screenshot supports only png (got " + str(fmt) + ")",
                code="UNSUPPORTED",
            )
        if som:
            raise DriverError("helper protocol screenshot has no SoM support", code="UNSUPPORTED")
        if not app and not window:
            raise DriverError(
                "helper screenshot is window-scoped (appHandle+windowId required); "
                "full-screen capture is MCP-only",
                code="UNSUPPORTED",
            )
        target = app
        if target is None:
            target = self.find_app(str(window), timeout_ms=5000)
        wid = self._resolve_window_id(target, window, timeout_ms=10000)
        if not wid:
            raise DriverError(
                "no window to capture for " + repr(target.get("name")), code="WINDOW_NOT_FOUND"
            )
        import base64

        res = self._request(
            "screenshot", {"appHandle": target["handle"], "windowId": wid}, timeout_ms=20000
        )
        data = str(res.get("data") or "")
        raw = base64.b64decode(data)
        return {
            "width": int(res.get("pixelWidth") or 0),
            "height": int(res.get("pixelHeight") or 0),
            "bytes": len(raw),
            "coordinates_match_logical": None,
            "marks": [],
            "data": data,
            "mime_type": str(res.get("mimeType") or "image/png"),
            "windowId": res.get("windowId"),
        }

    # ── 键盘 / 粘贴 ──────────────────────────────────────────────────
    @staticmethod
    def _need_app(app: Optional[Dict[str, Any]]) -> str:
        if not app or not app.get("handle"):
            raise DriverError("helper input methods require an app handle", code="UNSUPPORTED")
        return str(app["handle"])

    def type_text(self, app: Optional[Dict[str, Any]], text: str) -> Any:
        return self._request("typeText", {"appHandle": self._need_app(app), "text": text})

    def paste(self, app: Optional[Dict[str, Any]], text: str) -> Any:
        return self._request("paste", {"appHandle": self._need_app(app), "text": text})

    def press_key(
        self, app: Optional[Dict[str, Any]], key: str, modifiers: Optional[List[str]] = None
    ) -> Any:
        return self._request(
            "pressKey",
            {"appHandle": self._need_app(app), "key": key, "modifiers": list(modifiers or [])},
        )

    # ── 窗口 ─────────────────────────────────────────────────────────
    def list_windows(self) -> List[Dict[str, Any]]:
        try:
            apps = self._request("listApps", {}, timeout_ms=5000)
        except DriverError:
            return []
        out: List[Dict[str, Any]] = []
        for row in apps or []:
            if not isinstance(row, dict) or not row.get("isRunning", False):
                continue
            identity = str(row.get("identity") or row.get("id") or "")
            if not identity:
                continue
            try:
                detail = self._request("getApp", {"selector": identity}, timeout_ms=3000)
            except DriverError:
                continue
            handle = str(detail.get("appHandle") or "")
            if not handle:
                continue
            try:
                wins = self._request("listWindows", {"appHandle": handle}, timeout_ms=5000)
            except DriverError:
                continue
            for w in wins or []:
                if isinstance(w, dict):
                    merged = dict(w)
                    merged.setdefault("appName", str(row.get("name") or ""))
                    out.append(merged)
        return out

    def active_window(self) -> Optional[Tuple[str, str]]:
        try:
            apps = self._request("listApps", {}, timeout_ms=5000)
        except DriverError:
            return None
        for row in apps or []:
            if not isinstance(row, dict) or not row.get("isRunning", False):
                continue
            identity = str(row.get("identity") or row.get("id") or "")
            if not identity:
                continue
            try:
                detail = self._request("getApp", {"selector": identity}, timeout_ms=3000)
                state = self._request(
                    "getState",
                    {"appHandle": detail.get("appHandle"), "maxElements": 1, "maxDepth": 1},
                    timeout_ms=5000,
                )
            except DriverError:
                continue
            focused = state.get("focusedWindowId")
            if not focused:
                continue
            for w in state.get("windows") or []:
                if isinstance(w, dict) and str(w.get("windowId")) == str(focused):
                    return (
                        str(row.get("name") or state.get("appHandle") or ""),
                        str(w.get("title") or ""),
                    )
        return None

    def focus_window(self, target: str) -> Any:
        try:
            app = self.find_app(target, timeout_ms=3000)
        except DriverError as exc:
            raise unsupported("focus_window(" + repr(target) + ")", self.name) from exc
        return self._request("activate", {"appHandle": app["handle"]}, timeout_ms=5000)

    # UNSUPPORTED 契约面（窗口最小化/关闭、OCR、点击、隔离桌面）
    def minimize_window(self, target: str) -> Any:
        raise unsupported("minimize_window", self.name)

    def close_window(self, target: str) -> Any:
        raise unsupported("close_window", self.name)

    def find_text(self, text: str, window: Optional[str] = None) -> List[Dict[str, Any]]:
        raise unsupported("find_text", self.name)

    def wait_for_text(
        self, text: str, timeout_ms: int = 5000, window: Optional[str] = None
    ) -> Dict[str, Any]:
        raise unsupported("wait_for_text", self.name)

    def wait_for_screen_change(self, timeout_ms: int = 5000) -> Dict[str, Any]:
        raise unsupported("wait_for_screen_change", self.name)

    def click_text(self, text: str, window: Optional[str] = None) -> Any:
        raise unsupported("click_text", self.name)

    def click_mark(self, mark_id: int, window: Optional[str] = None) -> Any:
        raise unsupported("click_mark", self.name)

    def create_isolated_desktop(
        self, backend: str = "auto", width: int = 1280, height: int = 720
    ) -> Dict[str, Any]:
        raise unsupported("create_isolated_desktop", self.name)

    def stop_isolated_desktop(self, desktop_id: str) -> Any:
        raise unsupported("stop_isolated_desktop", self.name)


__all__ = ["HelperDriver", "_parse_tree_text", "_unescape"]
