"""Zero-dependency trycua/cua compatible backend adapter for Deepin OS V25 (Treeland)."""

from __future__ import annotations

import asyncio
import base64
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from ..atspi import get_accessibility_tree
from ..input import (
    copy_to_clipboard,
    get_clipboard,
    get_cursor_position,
    mouse_click,
    mouse_down,
    mouse_drag,
    mouse_move,
    mouse_scroll,
    mouse_up,
    press_key,
    type_text,
)
from ..isolation import (
    create_isolated_desktop,
    launch_isolated_app,
    resolve_desktop_socket,
    stop_isolated_desktop,
)
from ..screenshot import capture_screenshot, get_screen_size
from ..vision import click_text, find_text_on_screen, get_som_mark
from ..wayland.clipboard import read_clipboard_text
from ..windowing import close_window, focus_window, get_active_window, list_windows


class DeepinCuaInterface:
    """Async computer interface compatible with trycua/cua's `computer.interface` contract."""

    def __init__(
        self,
        socket_path: Optional[str] = None,
        desktop_id: Optional[str] = None,
    ):
        self.socket_path = socket_path
        self.desktop_id = desktop_id
        self.last_screenshot_meta: Optional[Dict[str, Any]] = None

    @property
    def effective_socket_path(self) -> Optional[str]:
        """Resolve the active Wayland socket path (explicit socket, desktop_id, or host None)."""
        if self.socket_path:
            return self.socket_path
        if self.desktop_id:
            return resolve_desktop_socket(self.desktop_id)
        return None

    def _sock_kw(self) -> Dict[str, Any]:
        sock = self.effective_socket_path
        return {"socket_path": sock} if sock else {}

    # ------------------------------------------------------------------
    # Screen & perception
    # ------------------------------------------------------------------

    async def screenshot(
        self,
        *,
        boxes: bool = False,
        som: bool = False,
        som_sources: str = "auto",
        window: Optional[str] = None,
        output_format: str = "png",
    ) -> bytes:
        """Capture desktop (or window) screenshot and return raw image bytes."""
        res = await asyncio.to_thread(
            capture_screenshot,
            output_format=output_format,
            window=window,
            som=bool(som or boxes),
            som_sources=som_sources,
            **self._sock_kw(),
        )
        self.last_screenshot_meta = {
            k: v for k, v in res.items() if k not in ("base64_data", "data_url")
        }
        return base64.b64decode(res["base64_data"])

    async def screenshot_base64(self, **kwargs: Any) -> str:
        """Capture screenshot and return base64-encoded string."""
        raw = await self.screenshot(**kwargs)
        return base64.b64encode(raw).decode("ascii")

    async def get_screen_size(self) -> Dict[str, int]:
        """Return logical screen dimensions as `{'width': w, 'height': h}`."""
        w, h = await asyncio.to_thread(get_screen_size, **self._sock_kw())
        return {"width": int(w), "height": int(h)}

    async def get_dimensions(self) -> Tuple[int, int]:
        """Return logical screen dimensions as `(width, height)`."""
        w, h = await asyncio.to_thread(get_screen_size, **self._sock_kw())
        return int(w), int(h)

    async def get_environment(self) -> str:
        """Return OS environment identifier."""
        return "linux"

    async def get_cursor_position(self) -> Dict[str, int]:
        """Return current tracked cursor position as `{'x': x, 'y': y}`."""
        x, y = await asyncio.to_thread(get_cursor_position)
        return {"x": int(x), "y": int(y)}

    async def to_screen_coordinates(self, x: float, y: float) -> Tuple[float, float]:
        """Map screenshot pixel coordinates to logical desktop coordinates."""
        meta = self.last_screenshot_meta or {}
        sx = float(meta.get("logical_scale_x", 1.0))
        sy = float(meta.get("logical_scale_y", 1.0))
        ox = float(meta.get("offset_x", 0.0))
        oy = float(meta.get("offset_y", 0.0))
        return (ox + x * sx, oy + y * sy)

    async def to_screenshot_coordinates(self, x: float, y: float) -> Tuple[float, float]:
        """Map logical desktop coordinates to screenshot pixel coordinates."""
        meta = self.last_screenshot_meta or {}
        sx = float(meta.get("logical_scale_x", 1.0)) or 1.0
        sy = float(meta.get("logical_scale_y", 1.0)) or 1.0
        ox = float(meta.get("offset_x", 0.0))
        oy = float(meta.get("offset_y", 0.0))
        return ((x - ox) / sx, (y - oy) / sy)

    # ------------------------------------------------------------------
    # Mouse
    # ------------------------------------------------------------------

    async def left_click(self, x: Optional[int] = None, y: Optional[int] = None) -> None:
        await asyncio.to_thread(
            mouse_click,
            int(x) if x is not None else None,
            int(y) if y is not None else None,
            "left",
            1,
            False,
            **self._sock_kw(),
        )

    async def right_click(self, x: Optional[int] = None, y: Optional[int] = None) -> None:
        await asyncio.to_thread(
            mouse_click,
            int(x) if x is not None else None,
            int(y) if y is not None else None,
            "right",
            1,
            False,
            **self._sock_kw(),
        )

    async def middle_click(self, x: Optional[int] = None, y: Optional[int] = None) -> None:
        await asyncio.to_thread(
            mouse_click,
            int(x) if x is not None else None,
            int(y) if y is not None else None,
            "middle",
            1,
            False,
            **self._sock_kw(),
        )

    async def double_click(self, x: Optional[int] = None, y: Optional[int] = None) -> None:
        await asyncio.to_thread(
            mouse_click,
            int(x) if x is not None else None,
            int(y) if y is not None else None,
            "left",
            2,
            False,
            **self._sock_kw(),
        )

    async def click(self, x: int, y: int, button: str = "left") -> None:
        await asyncio.to_thread(
            mouse_click, int(x), int(y), button, 1, False, **self._sock_kw()
        )

    async def move_cursor(self, x: int, y: int) -> None:
        await asyncio.to_thread(mouse_move, int(x), int(y), **self._sock_kw())

    async def move(self, x: int, y: int) -> None:
        await self.move_cursor(x, y)

    async def mouse_down(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
    ) -> None:
        if x is not None and y is not None:
            await self.move_cursor(x, y)
        await asyncio.to_thread(mouse_down, button, **self._sock_kw())

    async def mouse_up(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
    ) -> None:
        if x is not None and y is not None:
            await self.move_cursor(x, y)
        await asyncio.to_thread(mouse_up, button, **self._sock_kw())

    async def drag_to(
        self,
        x: int,
        y: int,
        button: str = "left",
        duration: float = 0.5,
    ) -> None:
        sx, sy = await asyncio.to_thread(get_cursor_position)
        steps = max(2, int(round(max(0.05, float(duration)) / 0.02)))
        delay_ms = max(1, int(round((float(duration) * 1000.0) / steps)))
        await asyncio.to_thread(
            mouse_drag,
            int(sx),
            int(sy),
            int(x),
            int(y),
            button,
            steps,
            delay_ms,
            False,
            **self._sock_kw(),
        )

    async def drag(
        self,
        path: Sequence[Tuple[int, int]],
        button: str = "left",
        duration: float = 0.5,
    ) -> None:
        if len(path) < 2:
            raise ValueError("drag path requires at least 2 points [(x0, y0), (x1, y1)]")
        sx, sy = path[0]
        ex, ey = path[-1]
        steps = max(2, int(round(max(0.05, float(duration)) / 0.02)))
        delay_ms = max(1, int(round((float(duration) * 1000.0) / steps)))
        await asyncio.to_thread(
            mouse_drag,
            int(sx),
            int(sy),
            int(ex),
            int(ey),
            button,
            steps,
            delay_ms,
            False,
            **self._sock_kw(),
        )

    async def scroll(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        scroll_x: int = 0,
        scroll_y: int = 0,
    ) -> None:
        sock_kw = self._sock_kw()
        if scroll_y != 0:
            direction = "up" if scroll_y > 0 else "down"
            await asyncio.to_thread(
                mouse_scroll,
                direction,
                abs(int(scroll_y)),
                int(x) if x is not None else None,
                int(y) if y is not None else None,
                **sock_kw,
            )
        if scroll_x != 0:
            direction = "left" if scroll_x < 0 else "right"
            await asyncio.to_thread(
                mouse_scroll,
                direction,
                abs(int(scroll_x)),
                int(x) if x is not None else None,
                int(y) if y is not None else None,
                **sock_kw,
            )

    async def scroll_down(self, clicks: int = 1) -> None:
        await asyncio.to_thread(mouse_scroll, "down", abs(int(clicks)), None, None, **self._sock_kw())

    async def scroll_up(self, clicks: int = 1) -> None:
        await asyncio.to_thread(mouse_scroll, "up", abs(int(clicks)), None, None, **self._sock_kw())

    # ------------------------------------------------------------------
    # Keyboard & clipboard
    # ------------------------------------------------------------------

    async def type_text(self, text: str, delay_ms: int = 10) -> None:
        await asyncio.to_thread(type_text, text, delay_ms, **self._sock_kw())

    async def type(self, text: str, delay_ms: int = 10) -> None:
        await self.type_text(text, delay_ms=delay_ms)

    async def press_key(self, key: str) -> None:
        await asyncio.to_thread(press_key, key, **self._sock_kw())

    async def hotkey(self, *keys: str) -> None:
        combo = "+".join(str(k).strip() for k in keys if str(k).strip())
        if not combo:
            raise ValueError("hotkey requires at least one key")
        await asyncio.to_thread(press_key, combo, **self._sock_kw())

    async def keypress(self, keys: Union[str, Sequence[str]]) -> None:
        if isinstance(keys, str):
            await self.press_key(keys)
        else:
            await self.hotkey(*keys)

    async def copy_to_clipboard(self) -> str:
        """Read current UTF-8 text from Wayland clipboard."""
        val = await asyncio.to_thread(read_clipboard_text, **self._sock_kw())
        return val or ""

    async def set_clipboard(self, text: str) -> None:
        """Write UTF-8 text to Wayland clipboard."""
        await asyncio.to_thread(copy_to_clipboard, text, **self._sock_kw())

    async def get_clipboard(self) -> Optional[str]:
        """Read current UTF-8 text from Wayland clipboard (or None if empty/unavailable)."""
        return await asyncio.to_thread(get_clipboard, **self._sock_kw())

    async def wait(self, ms: int = 1000) -> None:
        await asyncio.sleep(max(0, int(ms)) / 1000.0)

    # ------------------------------------------------------------------
    # Windowing, AT-SPI & Vision extensions
    # ------------------------------------------------------------------

    async def list_windows(self) -> List[Dict[str, Any]]:
        return await asyncio.to_thread(list_windows, **self._sock_kw())

    async def get_active_window(self) -> Tuple[Optional[str], Optional[str]]:
        return await asyncio.to_thread(get_active_window, **self._sock_kw())

    async def focus_window(self, target: str) -> bool:
        return await asyncio.to_thread(focus_window, target, **self._sock_kw())

    async def close_window(self, target: str) -> bool:
        return await asyncio.to_thread(close_window, target, **self._sock_kw())

    async def get_accessibility_tree(
        self,
        app_name: Optional[str] = None,
        max_depth: int = 4,
        max_nodes: int = 150,
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(get_accessibility_tree, app_name, max_depth, max_nodes)

    async def find_text(self, query: str, **kwargs: Any) -> List[Dict[str, Any]]:
        return await asyncio.to_thread(find_text_on_screen, query, **kwargs)

    async def click_text(self, query: str, **kwargs: Any) -> Dict[str, Any]:
        return await asyncio.to_thread(click_text, query, **kwargs)

    async def click_mark(self, mark_id: int, button: str = "left", count: int = 1) -> Dict[str, Any]:
        mark = get_som_mark(int(mark_id))
        if mark is None:
            raise KeyError(f"SoM mark #{mark_id} not found (call screenshot(som=True) first)")
        await asyncio.to_thread(
            mouse_click,
            int(mark["logical_center_x"]),
            int(mark["logical_center_y"]),
            button,
            count,
            False,
            **self._sock_kw(),
        )
        return {"success": True, "mark": mark}


class DeepinCuaComputer:
    """Drop-in `Computer`-style lifecycle wrapper for Deepin / Treeland (host or isolated)."""

    def __init__(
        self,
        *,
        isolated: bool = False,
        desktop_id: Optional[str] = None,
        socket_path: Optional[str] = None,
        backend: str = "auto",
        width: int = 1280,
        height: int = 720,
        name: Optional[str] = None,
    ):
        self.os_type = "linux"
        self.isolated = bool(isolated)
        self.desktop_id = desktop_id
        self.socket_path = socket_path
        self.backend = backend
        self.width = int(width)
        self.height = int(height)
        self.name = name
        self._owns_desktop = False
        self.interface = DeepinCuaInterface(socket_path=socket_path, desktop_id=desktop_id)

    async def run(self) -> "DeepinCuaComputer":
        """Initialize the computer session (creating an isolated desktop if `isolated=True`)."""
        if self.isolated and not self.desktop_id and not self.socket_path:
            res = await asyncio.to_thread(
                create_isolated_desktop,
                name=self.name,
                backend=self.backend,
                width=self.width,
                height=self.height,
            )
            if not res.get("success"):
                raise RuntimeError(res.get("error", "Failed to create isolated desktop"))
            self.desktop_id = res["desktop_id"]
            self.socket_path = res["socket_path"]
            self._owns_desktop = True
            self.interface.desktop_id = self.desktop_id
            self.interface.socket_path = self.socket_path
        return self

    async def stop(self) -> None:
        """Tear down any isolated virtual desktop created by this instance."""
        if self._owns_desktop and self.desktop_id:
            await asyncio.to_thread(stop_isolated_desktop, self.desktop_id)
            self._owns_desktop = False
            self.desktop_id = None
            self.socket_path = None
            self.interface.desktop_id = None
            self.interface.socket_path = None

    async def launch_app(
        self,
        command: str,
        *,
        sandbox: bool = False,
        sandbox_share_net: bool = True,
        app_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Launch an application inside this computer's desktop session."""
        kwargs: Dict[str, Any] = {
            "app_id": app_id,
            "sandbox": sandbox,
            "sandbox_share_net": sandbox_share_net,
        }
        if self.desktop_id:
            kwargs["desktop_id"] = self.desktop_id
        elif self.socket_path:
            kwargs["isolated_display"] = self.socket_path
        return await asyncio.to_thread(launch_isolated_app, command, **kwargs)

    async def __aenter__(self) -> "DeepinCuaComputer":
        return await self.run()

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.stop()
