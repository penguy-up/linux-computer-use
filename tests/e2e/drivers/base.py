"""驱动公共接口（docs/E2E_TEST_PLAN.md §4）。

``Driver`` 是 runner/steps 与两条 stdio 传输（helper NDJSON / MCP JSON-RPC）
之间的唯一抽象。所有方法同步阻塞；``timeout_ms`` 为该次调用的上限，实现必须
遵守（底层协议超时映射为 ``DriverError(code="TIMEOUT")``）。

Node 约定（两个驱动输出一致）：

``{"id": str, "role": str, "name": str, "text": str|None, "is_password": bool,
"bounds": {"x","y","w","h"}|None, "actions": [str], "snapshot": str,
"virtual": bool}``

- helper：role 为 AT-SPI 角色名小写（"text"、"push button"、"password text"…），
  OCR 兜底节点 role 为 "ocr text" 且 ``virtual=True``；``text`` 取自树渲染的
  ``value="…"`` 预览；密码节点 ``text=""``、``is_password=True``。
- MCP：``get_accessibility_tree`` 节点（``id`` 为整数）；``text`` 来自
  atspi/tree.py 的 Text 接口预览（截断 200 字符；密码节点强制 ``""``）。
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple


class DriverError(Exception):
    """驱动调用失败。

    ``code``：helper 为协议 ErrorObject.code；MCP 为从 isError 文本中提取的
    大写错误码（提取不到为 None）。``raw`` 保留原始帧/结果以便诊断。
    """

    def __init__(self, message: str, code: Optional[str] = None, raw: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.raw = raw


def unsupported(op: str, driver: str) -> DriverError:
    return DriverError(f"{driver} driver does not support {op}", code="UNSUPPORTED")


class Driver:
    """stdio 驱动基类；子类必须真实拉起交付物进程，不做进程内 mock。"""

    name = "base"

    def __init__(self) -> None:
        self.proc: Any = None
        # runner 注入的隔离桌面信息（create_isolated_desktop 返回的 dict），
        # MCP 驱动据此透传 desktop_id/socket_path。
        self.desktop: Optional[Dict[str, Any]] = None

    # ── 生命周期 ─────────────────────────────────────────────────────
    def start(self, env: Dict[str, str]) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # ── 应用与树 ─────────────────────────────────────────────────────
    def find_app(self, query: str, timeout_ms: int = 5000) -> Dict[str, Any]:
        raise NotImplementedError

    def tree(self, app: Optional[Dict[str, Any]], timeout_ms: int = 8000) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def set_value(self, app: Optional[Dict[str, Any]], node: Dict[str, Any], value: Any) -> Any:
        raise NotImplementedError

    def invoke(self, app: Optional[Dict[str, Any]], node: Dict[str, Any]) -> Any:
        raise NotImplementedError

    def select_text(self, app: Optional[Dict[str, Any]], node: Dict[str, Any], text: str) -> Any:
        raise NotImplementedError

    def screenshot(
        self,
        app: Optional[Dict[str, Any]] = None,
        window: Optional[str] = None,
        fmt: str = "png",
        max_bytes: Optional[int] = None,
        som: bool = False,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    # ── 键盘 / 粘贴 ──────────────────────────────────────────────────
    def type_text(self, app: Optional[Dict[str, Any]], text: str) -> Any:
        raise NotImplementedError

    def paste(self, app: Optional[Dict[str, Any]], text: str) -> Any:
        raise NotImplementedError

    def press_key(
        self, app: Optional[Dict[str, Any]], key: str, modifiers: Optional[List[str]] = None
    ) -> Any:
        raise NotImplementedError

    # ── 窗口 ─────────────────────────────────────────────────────────
    def list_windows(self) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def active_window(self) -> Optional[Tuple[str, str]]:
        raise NotImplementedError

    def focus_window(self, target: str) -> Any:
        raise NotImplementedError

    def minimize_window(self, target: str) -> Any:
        raise unsupported("minimize_window", self.name)

    def close_window(self, target: str) -> Any:
        raise unsupported("close_window", self.name)

    # ── OCR / 视觉（helper 协议 v1 无此能力）────────────────────────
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

    # ── 隔离桌面（runner 自建，不依赖驱动）──────────────────────────
    def create_isolated_desktop(
        self, backend: str = "auto", width: int = 1280, height: int = 720
    ) -> Dict[str, Any]:
        raise unsupported("create_isolated_desktop", self.name)

    def stop_isolated_desktop(self, desktop_id: str) -> Any:
        raise unsupported("stop_isolated_desktop", self.name)

    # ── 共享轮询实现 ─────────────────────────────────────────────────
    @staticmethod
    def _window_matches(w: Dict[str, Any], query: str) -> bool:
        q = (query or "").strip().lower()
        if not q:
            return False
        hay = " ".join(
            str(w.get(k) or "")
            for k in ("app_id", "title", "appName", "identifier", "process_name", "windowId")
        ).lower()
        return q in hay

    def wait_for_window(self, query: str, timeout_ms: int = 5000) -> Optional[Dict[str, Any]]:
        """默认实现：轮询 ``list_windows``；MCP 驱动用原生 wait_for_window 覆盖。"""
        deadline = time.monotonic() + max(0.2, timeout_ms / 1000.0)
        while True:
            if not self.alive():
                raise DriverError(f"{self.name} driver exited", code="DRIVER_EXITED")
            try:
                for w in self.list_windows():
                    if self._window_matches(w, query):
                        return w
            except DriverError as exc:
                if exc.code == "DRIVER_EXITED":
                    raise
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.25)
