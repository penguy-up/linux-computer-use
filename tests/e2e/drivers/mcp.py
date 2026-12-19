"""MCP JSON-RPC stdio 驱动（deepin_computer_use/server.py run_stdio_server）。

真实进程：python -m deepin_computer_use（默认进入 stdio MCP server）。
握手顺序：initialize → notifications/initialized（无 id、无回包）→ tools/call。

结果解析：handler 返回 {"content": [...], "isError": bool}；大多数工具的
content[0] 是 text JSON，但 screenshot 是 [image, text-meta] 两段 —— 本驱动
对两种形态都做了适配。isError=true 时从文本中提取大写错误码（如
WINDOW_MINIMIZED），提取不到则 code=None。

tree 节点：get_accessibility_tree 的 "id" 为整数（AT-SPI 侧按数字 selector
命中 _last_tree_nodes）；"text" 来自 atspi/tree.py 的 Text 接口预览（截断
200 字符；密码节点强制 ""，不触碰 Text/Value 接口）。
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from .base import Driver, DriverError

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

_CODE_RE = re.compile(r"\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b")


def _extract_code(text: str) -> Optional[str]:
    m = _CODE_RE.search(text or "")
    return m.group(1) if m else None


class McpDriver(Driver):
    """deepin-computer-use MCP server 的同步 JSON-RPC 客户端。"""

    name = "mcp"

    def __init__(self) -> None:
        super().__init__()
        self._stdin: Any = None
        self._lock = threading.Lock()
        self._next_id = 0
        self._replies: Dict[str, Any] = {}
        self._reader: Optional[threading.Thread] = None
        self._tree_seq = 0

    # ── 生命周期 ─────────────────────────────────────────────────────
    def start(self, env: Dict[str, str]) -> None:
        child_env = dict(env)
        old = child_env.get("PYTHONPATH")
        child_env["PYTHONPATH"] = os.pathsep.join([_REPO_ROOT, old]) if old else _REPO_ROOT
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "deepin_computer_use"],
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
        self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "dcu-e2e-harness", "version": "0"},
            },
            timeout_ms=20000,
        )
        self._notify("notifications/initialized", {})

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
                continue
            self._replies[str(fid)] = frame

    def _notify(self, method: str, params: Dict[str, Any]) -> None:
        if not self.alive():
            raise DriverError("mcp process exited", code="DRIVER_EXITED")
        frame = {"jsonrpc": "2.0", "method": method, "params": params}
        with self._lock:
            assert self._stdin is not None
            try:
                self._stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
                self._stdin.flush()
            except (BrokenPipeError, ValueError, OSError) as exc:
                raise DriverError("mcp write failed: " + str(exc), code="DRIVER_EXITED") from exc

    def _request(self, method: str, params: Dict[str, Any], timeout_ms: int = 8000) -> Any:
        if not self.alive():
            raise DriverError("mcp process exited", code="DRIVER_EXITED")
        with self._lock:
            self._next_id += 1
            rid = str(self._next_id)
            frame = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
            assert self._stdin is not None
            try:
                self._stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
                self._stdin.flush()
            except (BrokenPipeError, ValueError, OSError) as exc:
                raise DriverError("mcp write failed: " + str(exc), code="DRIVER_EXITED") from exc
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while True:
            if rid in self._replies:
                resp = self._replies.pop(rid)
                if "error" in resp:
                    err = resp.get("error") or {}
                    raise DriverError(
                        str(err.get("message") or err),
                        code=_extract_code(str(err.get("message") or "")),
                        raw=resp,
                    )
                return resp.get("result")
            if self.proc is not None and self.proc.poll() is not None:
                raise DriverError(
                    "mcp process exited rc=" + str(self.proc.poll()) + " while waiting " + method,
                    code="DRIVER_EXITED",
                )
            if time.monotonic() >= deadline:
                raise DriverError(
                    "mcp " + method + " timed out after " + str(timeout_ms) + "ms",
                    code="TIMEOUT",
                )
            time.sleep(0.01)

    # ── tools/call 封装 ──────────────────────────────────────────────
    def _call_tool(self, tool: str, arguments: Dict[str, Any], timeout_ms: int = 10000) -> Dict[str, Any]:
        res = self._request("tools/call", {"name": tool, "arguments": arguments}, timeout_ms=timeout_ms)
        if not isinstance(res, dict):
            raise DriverError("mcp tools/call(" + tool + ") returned non-dict result", raw=res)
        if res.get("isError"):
            text = "\n".join(
                str(c.get("text") or "") for c in (res.get("content") or []) if isinstance(c, dict)
            )
            raise DriverError(text or ("tool " + tool + " failed"), code=_extract_code(text), raw=res)
        return res

    @staticmethod
    def _texts(res: Dict[str, Any]) -> List[str]:
        return [
            str(c.get("text") or "")
            for c in (res.get("content") or [])
            if isinstance(c, dict) and c.get("type") == "text"
        ]

    @staticmethod
    def _image(res: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        for c in res.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "image":
                return c
        return None

    def _json_text(self, res: Dict[str, Any]) -> Any:
        for text in self._texts(res):
            stripped = text.strip()
            if not stripped:
                continue
            try:
                return json.loads(stripped)
            except Exception:
                continue
        return None

    def _sock_args(self) -> Dict[str, Any]:
        """隔离桌面透传：desktop_id 优先（server 端 resolve_desktop_socket）。"""
        desk = self.desktop or {}
        if desk.get("desktop_id"):
            return {"desktop_id": str(desk["desktop_id"])}
        if desk.get("socket_path"):
            return {"socket_path": str(desk["socket_path"])}
        return {}

    # ── 应用与树 ─────────────────────────────────────────────────────
    def find_app(self, query: str, timeout_ms: int = 5000) -> Dict[str, Any]:
        # MCP 没有 getApp/findApps 工具：用 list_windows 匹配 app_id/title，
        # 应用名即任务契约的 {app}（fixture 的 Wayland app_id / AT-SPI 名）。
        deadline = time.monotonic() + max(0.2, timeout_ms / 1000.0)
        last_windows: List[Dict[str, Any]] = []
        while True:
            last_windows = self.list_windows()
            q = query.strip().lower()
            for w in last_windows:
                hay = {
                    str(w.get("app_id") or "").lower(),
                    str(w.get("title") or "").lower(),
                    str(w.get("process_name") or "").lower(),
                }
                if q in hay or (q and any(q in x for x in hay)):
                    return {
                        "handle": str(w.get("identifier") or w.get("id") or q),
                        "name": str(w.get("app_id") or query),
                        "pid": w.get("pid") if isinstance(w.get("pid"), int) else None,
                    }
            if time.monotonic() >= deadline:
                raise DriverError(
                    "app " + repr(query) + " not found within " + str(timeout_ms) + "ms; "
                    "windows=" + json.dumps(last_windows[:5], ensure_ascii=False),
                    code="APP_NOT_FOUND",
                )
            time.sleep(0.25)

    def tree(self, app: Optional[Dict[str, Any]], timeout_ms: int = 15000) -> List[Dict[str, Any]]:
        args: Dict[str, Any] = {"max_depth": 12, "max_nodes": 600}
        if app:
            args["app_name"] = str(app.get("name") or "")
        res = self._call_tool("get_accessibility_tree", args, timeout_ms=timeout_ms)
        payload = self._json_text(res)
        self._tree_seq += 1
        snapshot = "mcp-tree-" + str(self._tree_seq)
        nodes: List[Dict[str, Any]] = []

        def walk(d: Dict[str, Any]) -> None:
            if not isinstance(d, dict):
                return
            bounds_raw = d.get("bounds") or {}
            nodes.append(
                {
                    "id": str(d.get("id")),
                    "role": str(d.get("role") or "").lower(),
                    "name": str(d.get("name") or ""),
                    "text": (None if d.get("text") is None else str(d.get("text"))),
                    "is_password": bool(d.get("is_password", False)),
                    "bounds": {
                        "x": int(bounds_raw.get("x", 0)),
                        "y": int(bounds_raw.get("y", 0)),
                        "w": int(bounds_raw.get("width", 0)),
                        "h": int(bounds_raw.get("height", 0)),
                    }
                    if bounds_raw.get("width") or bounds_raw.get("height")
                    else None,
                    "actions": [str(a) for a in (d.get("actions") or [])],
                    "snapshot": snapshot,
                    "virtual": False,
                }
            )
            for child in d.get("children") or []:
                walk(child)

        if isinstance(payload, dict):
            root = payload.get("tree")
            if isinstance(root, dict):
                walk(root)
            for app_tree in payload.get("apps") or []:
                walk(app_tree)
        return nodes

    @staticmethod
    def _element_selector(node: Dict[str, Any]) -> str:
        # AT-SPI 侧 _find_node_by_selector 优先按数字 node id 命中 _last_tree_nodes
        return str(node.get("id") or "")

    def set_value(self, app: Optional[Dict[str, Any]], node: Dict[str, Any], value: Any) -> Any:
        if not app:
            raise DriverError("mcp set_value requires app context", code="UNSUPPORTED")
        res = self._call_tool(
            "set_accessibility_text",
            {"app_name": app["name"], "element": self._element_selector(node), "text": str(value)},
        )
        return {"ok": True, "text": "\n".join(self._texts(res))}

    def invoke(self, app: Optional[Dict[str, Any]], node: Dict[str, Any]) -> Any:
        if not app:
            raise DriverError("mcp invoke requires app context", code="UNSUPPORTED")
        args: Dict[str, Any] = {"app_name": app["name"], "element": self._element_selector(node)}
        if node.get("actions"):
            args["action"] = str(node["actions"][0])
        res = self._call_tool("perform_accessibility_action", args)
        return {"ok": True, "text": "\n".join(self._texts(res))}

    def select_text(self, app: Optional[Dict[str, Any]], node: Dict[str, Any], text: str) -> Any:
        raise DriverError(
            "mcp has no selectText tool (helper-shell only per task contract)", code="UNSUPPORTED"
        )

    # ── 截图 ─────────────────────────────────────────────────────────
    def screenshot(
        self,
        app: Optional[Dict[str, Any]] = None,
        window: Optional[str] = None,
        fmt: str = "png",
        max_bytes: Optional[int] = None,
        som: bool = False,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "format": "jpeg" if str(fmt).lower() == "jpeg" else "png",
            # 全屏时放开默认 1920x1080 上限，保证 align_logical 尺寸不被二次缩放
            "max_width": 8192,
            "max_height": 8192,
        }
        if som:
            args["som"] = True
        target_window = window
        if target_window is None and app:
            target_window = str(app.get("name") or "")
        if target_window:
            args["window"] = target_window
        args.update(self._sock_args())
        res = self._call_tool("screenshot", args, timeout_ms=20000)
        img = self._image(res)
        meta: Dict[str, Any] = {}
        for text in self._texts(res):
            try:
                meta = json.loads(text)
                break
            except Exception:
                continue
        data = str((img or {}).get("data") or "")
        raw = base64.b64decode(data) if data else b""
        return {
            "width": int(meta.get("width") or 0),
            "height": int(meta.get("height") or 0),
            "bytes": int(meta.get("bytes") or len(raw)),
            "coordinates_match_logical": meta.get("coordinates_match_logical"),
            "marks": list(meta.get("som_marks") or []),
            "data": data,
            "mime_type": str((img or {}).get("mimeType") or meta.get("mime_type") or ""),
            "meta": meta,
        }

    # ── 键盘 / 粘贴 ──────────────────────────────────────────────────
    def type_text(self, app: Optional[Dict[str, Any]], text: str) -> Any:
        return self._call_tool("type_text", {"text": text}, timeout_ms=15000)

    def paste(self, app: Optional[Dict[str, Any]], text: str) -> Any:
        # MCP 无 paste 工具：等价路径为 type_text(method=clipboard)（Ctrl+V 注入）
        return self._call_tool(
            "type_text", {"text": text, "method": "clipboard"}, timeout_ms=15000
        )

    def press_key(
        self, app: Optional[Dict[str, Any]], key: str, modifiers: Optional[List[str]] = None
    ) -> Any:
        combo = "+".join([*(modifiers or []), key])
        return self._call_tool("press_key", {"key_combo": combo})

    # ── 窗口 ─────────────────────────────────────────────────────────
    def list_windows(self) -> List[Dict[str, Any]]:
        res = self._call_tool("list_windows", dict(self._sock_args()))
        payload = self._json_text(res)
        return [w for w in payload or [] if isinstance(w, dict)]

    def active_window(self) -> Optional[Tuple[str, str]]:
        res = self._call_tool("get_active_window", dict(self._sock_args()))
        payload = self._json_text(res) or {}
        app = payload.get("active_app")
        title = payload.get("active_window")
        if app is None and title is None:
            return None
        return (str(app or ""), str(title or ""))

    def focus_window(self, target: str) -> Any:
        return self._call_tool("focus_window", dict({"target": target}, **self._sock_args()))

    def minimize_window(self, target: str) -> Any:
        return self._call_tool("minimize_window", dict({"target": target}, **self._sock_args()))

    def close_window(self, target: str) -> Any:
        return self._call_tool("close_window", dict({"target": target}, **self._sock_args()))

    def wait_for_window(self, query: str, timeout_ms: int = 5000) -> Optional[Dict[str, Any]]:
        try:
            res = self._call_tool(
                "wait_for_window",
                dict({"query": query, "timeout_ms": int(timeout_ms)}, **self._sock_args()),
                timeout_ms=timeout_ms + 3000,
            )
        except DriverError:
            return None
        payload = self._json_text(res) or {}
        if payload.get("found"):
            return payload.get("window") if isinstance(payload.get("window"), dict) else {"found": True}
        return None

    # ── OCR / 视觉 ───────────────────────────────────────────────────
    def find_text(self, text: str, window: Optional[str] = None) -> List[Dict[str, Any]]:
        args: Dict[str, Any] = {"query": text}
        if window:
            args["window"] = window
        args.update(self._sock_args())
        res = self._call_tool("find_text", args, timeout_ms=30000)
        payload = self._json_text(res)
        return [m for m in payload or [] if isinstance(m, dict)]

    def wait_for_text(
        self, text: str, timeout_ms: int = 5000, window: Optional[str] = None
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {"query": text, "timeout_s": round(max(0.3, timeout_ms / 1000.0), 2)}
        if window:
            args["window"] = window
        args.update(self._sock_args())
        res = self._call_tool("wait_for_text", args, timeout_ms=timeout_ms + 5000)
        payload = self._json_text(res)
        return payload if isinstance(payload, dict) else {}

    def wait_for_screen_change(self, timeout_ms: int = 5000) -> Dict[str, Any]:
        res = self._call_tool(
            "wait_for_screen_change",
            dict({"timeout_ms": int(timeout_ms)}, **self._sock_args()),
            timeout_ms=timeout_ms + 5000,
        )
        payload = self._json_text(res)
        return payload if isinstance(payload, dict) else {}

    def click_text(self, text: str, window: Optional[str] = None) -> Any:
        args: Dict[str, Any] = {"query": text}
        if window:
            args["window"] = window
        args.update(self._sock_args())
        return self._call_tool("click_text", args, timeout_ms=30000)

    def click_mark(self, mark_id: int, window: Optional[str] = None) -> Any:
        args: Dict[str, Any] = {"mark_id": int(mark_id)}
        if window:
            args["window"] = window
        return self._call_tool("click_mark", args, timeout_ms=15000)

    # ── 隔离桌面 ─────────────────────────────────────────────────────
    def create_isolated_desktop(
        self, backend: str = "auto", width: int = 1280, height: int = 720
    ) -> Dict[str, Any]:
        res = self._call_tool(
            "create_isolated_desktop",
            {"backend": backend, "width": int(width), "height": int(height)},
            timeout_ms=30000,
        )
        payload = self._json_text(res)
        return payload if isinstance(payload, dict) else {}

    def stop_isolated_desktop(self, desktop_id: str) -> Any:
        return self._call_tool("stop_isolated_desktop", {"desktop_id": str(desktop_id)})


__all__ = ["McpDriver", "_extract_code"]
