"""宿主 / 隔离桌面环境探针与能力合成（docs/E2E_TEST_PLAN.md §2.5、§4 T00）。

caps 键集（任务 requires 的全集）：
{"atspi","ocr","uinput","drm","virtual_pointer","xwayland","live_session","mcp_driver"}
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import platform
import subprocess
from typing import Any, Dict, List, Optional

from deepin_computer_use.diagnostics import doctor_report
from deepin_computer_use.vision.ocr import is_ocr_available
from deepin_computer_use.wayland.client import WaylandConnection

_CAP_KEYS = (
    "atspi",
    "ocr",
    "uinput",
    "drm",
    "virtual_pointer",
    "xwayland",
    "live_session",
    "mcp_driver",
)


def _atspi_importable() -> bool:
    """gi+Atspi 可导入即认为 AT-SPI 语义路径可用。

    注意版本钉扎：Deepin 27 同时存在 GTK4，无版本 import 会连带加载 Gdk 4.0；
    此处只 require Atspi，不 import Atk/Gtk。
    """
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # noqa: F401

        return True
    except Exception:
        return False


def _a11y_bus_enabled():
    """读会话总线上 org.a11y.Bus.IsEnabled（纯诊断，不参与 caps / 判定）。

    全程 try/except：读不到返回 (None, 异常摘要)，摘要由调用方追加进 warnings。
    不 import Atk/Gtk（Deepin 同时存在 GTK4，无版本 import 会冲突）。

    兼容两种 at-spi2 布局：旧版 IsEnabled 在 org.a11y.Bus 接口（走缓存属性），
    新版挪到 org.a11y.Status 接口（回退显式 Properties.Get）。
    """
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        proxy = Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
            "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", None)
        val = proxy.get_cached_property("IsEnabled")
        if val is None:
            # 新版 at-spi2：IsEnabled 属性挂在 org.a11y.Status 接口上
            val = proxy.get_connection().call_sync(
                "org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties",
                "Get", GLib.Variant("(ss)", ("org.a11y.Status", "IsEnabled")),
                GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, -1, None)[0]
            # PyGObject 对 boxed v 变体可能已自动解包成 Python 值
            while isinstance(val, GLib.Variant):
                val = val.unpack()
        elif isinstance(val, GLib.Variant):
            val = val.unpack()
        return bool(val), None
    except Exception as exc:
        return None, "a11y bus probe error: " + str(exc)


def _detect_compositor() -> str:
    """尽力而为：在进程表里找已知合成器名。"""
    names = ("treeland", "labwc", "sway", "weston", "mutter", "kwin_wayland")
    try:
        res = subprocess.run(["ps", "-eo", "comm="], capture_output=True, text=True, timeout=3)
        comms = {c.strip().lower() for c in res.stdout.splitlines()}
    except Exception:
        return ""
    for n in names:
        if n in comms:
            return n
    return ""


def host_probe() -> Dict[str, Any]:
    """宿主侧体检：doctor 摘要、gi/Atspi、OCR、uinput、DRM、Wayland 会话、内核。"""
    ocr_ok, ocr_reason = False, "not probed"
    try:
        ocr_ok, ocr_reason = is_ocr_available()
    except Exception as exc:
        ocr_reason = "probe error: " + str(exc)

    doctor: Dict[str, Any]
    try:
        rep = doctor_report()
        doctor = {
            "status": rep.get("status"),
            "checks": [
                {"component": c.get("component"), "status": c.get("status")}
                for c in (rep.get("checks") or [])
            ],
        }
    except Exception as exc:
        doctor = {"status": "UNAVAILABLE", "error": str(exc), "checks": []}

    drm_nodes = sorted(glob.glob("/dev/dri/renderD*"))
    wayland_display = os.environ.get("WAYLAND_DISPLAY") or ""

    return {
        "kernel": platform.release(),
        "python": platform.python_version(),
        "compositor": _detect_compositor(),
        "wayland_display": wayland_display,
        "xdg_runtime_dir": os.environ.get("XDG_RUNTIME_DIR") or "",
        "atspi": _atspi_importable(),
        "ocr": bool(ocr_ok),
        "ocr_reason": str(ocr_reason),
        "uinput": os.access("/dev/uinput", os.W_OK),
        "drm": drm_nodes,
        "doctor": doctor,
    }


def desktop_probe(socket_path: Optional[str] = None) -> Dict[str, Any]:
    """桌面侧体检：get_globals() 哈希 + 协议 caps；附 a11y 总线诊断。

    返回 dict 含 a11y_enabled（True/False/None）与 warnings（探针异常摘要），
    仅诊断用，不影响 caps 与任何 PASS/FAIL 判定。
    """
    a11y_enabled, a11y_warn = _a11y_bus_enabled()
    out: Dict[str, Any] = {
        "socket_path": socket_path or "",
        "globals_hash": "",
        "globals_count": 0,
        "interfaces": [],
        "error": None,
        "caps": {},
        "a11y_enabled": a11y_enabled,
        "warnings": [a11y_warn] if a11y_warn else [],
    }
    try:
        with WaylandConnection(socket_path=socket_path, timeout=4.0) as conn:
            globals_map = conn.get_globals()
    except Exception as exc:
        out["error"] = str(exc)
        return out
    interfaces = sorted(globals_map.keys())
    fingerprint = json.dumps(
        {i: sorted(globals_map[i]) for i in interfaces}, ensure_ascii=False, sort_keys=True
    )
    iface_set = set(interfaces)
    caps = {
        "virtual_pointer": "zwlr_virtual_pointer_manager_v1" in iface_set,
        "virtual_keyboard": "zwp_virtual_keyboard_manager_v1" in iface_set,
        "screencopy": "zwlr_screencopy_manager_v1" in iface_set,
        "image_copy_capture": "ext_image_copy_capture_manager_v1" in iface_set,
        "foreign_toplevel": bool(
            iface_set & {"treeland_foreign_toplevel_manager_v3", "zwlr_foreign_toplevel_manager_v1"}
        ),
        "data_control": bool(
            iface_set & {"ext_data_control_manager_v1", "zwlr_data_control_manager_v1"}
        ),
        # XWayland 代理相关的 global（如 xwayland* / wl_ 之外的辅助协议），如实探测
        "xwayland": any("xwayland" in i.lower() for i in interfaces),
    }
    out["globals_hash"] = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:16]
    out["globals_count"] = len(interfaces)
    out["interfaces"] = interfaces
    out["caps"] = caps
    return out


def desktop_geometry(socket_path: Optional[str] = None) -> Dict[str, Any]:
    """逻辑几何（T01 断言口径）：get_displays + get_desktop_geometry。"""
    try:
        from deepin_computer_use.wayland.outputs import get_desktop_geometry, get_displays

        displays = get_displays(socket_path=socket_path) if socket_path else get_displays()
        return dict(get_desktop_geometry(displays))
    except Exception as exc:
        return {"error": str(exc), "logical_width": 0, "logical_height": 0}


def synth_caps(
    host: Dict[str, Any],
    desktop: Dict[str, Any],
    desktop_mode: str,
    mcp_loaded: bool,
) -> Dict[str, bool]:
    """合成 caps：宿主能力 + 隔离桌面协议 + 运行参数。"""
    dcaps = desktop.get("caps") or {}
    caps: Dict[str, bool] = {
        "atspi": bool(host.get("atspi")),
        "ocr": bool(host.get("ocr")),
        "uinput": bool(host.get("uinput")),
        "drm": bool(host.get("drm")),
        "virtual_pointer": bool(dcaps.get("virtual_pointer")),
        "xwayland": bool(dcaps.get("xwayland")),
        # live 会话 = host 模式且宿主 WAYLAND_DISPLAY 存在
        "live_session": (desktop_mode == "host") and bool(host.get("wayland_display")),
        "mcp_driver": bool(mcp_loaded),
    }
    return {k: bool(caps.get(k)) for k in _CAP_KEYS}


def missing_requires(requires: List[str], caps: Dict[str, bool]) -> List[str]:
    """返回 requires 中缺失的能力名（SKIP_ENV reason 用）。"""
    return [r for r in (requires or []) if not caps.get(r, False)]


__all__ = [
    "host_probe",
    "desktop_probe",
    "desktop_geometry",
    "synth_caps",
    "missing_requires",
    "_CAP_KEYS",
]
