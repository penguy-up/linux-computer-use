"""System integration diagnostics and health check (Doctor) for Deepin OS V25."""

from __future__ import annotations

import os
import platform
import subprocess
from typing import Any, Dict, List

from .config import (
    DISPLAY,
    GRIM_BIN,
    WAYLAND_DISPLAY,
    WLRCTL_BIN,
    WTYPE_BIN,
    XDOTOOL_BIN,
    XDG_RUNTIME_DIR,
    wayland_env,
)


def doctor_report() -> Dict[str, Any]:
    """Run full system integration readiness check for Deepin Computer Use."""
    checks: List[Dict[str, Any]] = []

    # 1. OS Release
    os_name = "Unknown"
    os_version = "Unknown"
    if os.path.exists("/etc/os-release"):
        with open("/etc/os-release", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("PRETTY_NAME="):
                    os_name = line.split("=", 1)[1].strip().strip('"')
                elif line.startswith("VERSION="):
                    os_version = line.split("=", 1)[1].strip().strip('"')

    is_deepin = "deepin" in os_name.lower() or "deepin" in os_version.lower()
    checks.append({
        "component": "Operating System",
        "status": "PASS" if is_deepin else "WARN",
        "detail": f"{os_name} (Kernel {platform.release()})",
    })

    # 2. Wayland & Compositor
    treeland_running = False
    try:
        ps_res = subprocess.run(["ps", "-ef"], capture_output=True, text=True, timeout=2)
        treeland_running = "treeland" in ps_res.stdout
    except Exception:
        pass

    checks.append({
        "component": "Compositor (Treeland)",
        "status": "PASS" if treeland_running else "WARN",
        "detail": f"Treeland active: {treeland_running}, WAYLAND_DISPLAY={WAYLAND_DISPLAY}",
    })

    env = wayland_env()

    protos: Dict[str, int] = {}
    proto_probe_error: str | None = None
    try:
        from .wayland.client import probe_protocols

        protos = probe_protocols()
    except Exception as p_exc:
        proto_probe_error = str(p_exc)

    # 3. Screencopy / Grim
    grim_ok = False
    grim_detail = "grim not found"
    if GRIM_BIN:
        try:
            res = subprocess.run([GRIM_BIN, "-h"], capture_output=True, timeout=2)
            if res.returncode in (0, 1):
                grim_ok = True
                grim_detail = f"Found at {GRIM_BIN}"
        except Exception as e:
            grim_detail = f"Error: {e}"

    has_native_cap = "ext_image_copy_capture_manager_v1" in protos
    if grim_ok:
        cap_status, cap_detail = "PASS", grim_detail
    elif has_native_cap:
        cap_status = "PASS"
        cap_detail = "Native ext_image_copy_capture_v1 ready (optional grim fallback not installed)"
    else:
        cap_status, cap_detail = "FAIL", grim_detail

    checks.append({
        "component": "Screenshot (zwlr_screencopy)",
        "status": cap_status,
        "detail": cap_detail,
    })

    # 4. Window Management (wlrctl)
    wlrctl_ok = False
    wlrctl_detail = "wlrctl not found"
    if WLRCTL_BIN:
        try:
            res = subprocess.run([WLRCTL_BIN, "toplevel", "list"], env=env, capture_output=True, text=True, timeout=3)
            if res.returncode == 0:
                count = len(res.stdout.splitlines())
                wlrctl_ok = True
                wlrctl_detail = f"Found at {WLRCTL_BIN} (Detected {count} toplevel windows)"
        except Exception as e:
            wlrctl_detail = f"Error: {e}"

    has_native_tl = ("treeland_foreign_toplevel_manager_v3" in protos) or (
        "zwlr_foreign_toplevel_manager_v1" in protos
    )
    if wlrctl_ok:
        tl_status, tl_detail = "PASS", wlrctl_detail
    elif has_native_tl:
        tl_status = "PASS"
        tl_detail = "Native Wayland toplevel protocol ready (optional wlrctl fallback not installed)"
    else:
        tl_status, tl_detail = "FAIL", wlrctl_detail

    checks.append({
        "component": "Window Management (zwlr_foreign_toplevel)",
        "status": tl_status,
        "detail": tl_detail,
    })

    # 5. Virtual Keyboard (wtype)
    wtype_ok = False
    wtype_detail = "wtype not found"
    if WTYPE_BIN:
        try:
            res = subprocess.run([WTYPE_BIN, "-M", "shift", "-m", "shift"], env=env, capture_output=True, timeout=2)
            if res.returncode == 0:
                wtype_ok = True
                wtype_detail = f"Found at {WTYPE_BIN} (Wayland virtual keyboard operational)"
        except Exception as e:
            wtype_detail = f"Error: {e}"

    has_native_vk = "zwp_virtual_keyboard_manager_v1" in protos
    if wtype_ok:
        vk_status, vk_detail = "PASS", wtype_detail
    elif has_native_vk:
        vk_status = "PASS"
        vk_detail = "Native zwp_virtual_keyboard_v1 ready (optional wtype fallback not installed)"
    else:
        vk_status, vk_detail = "FAIL", wtype_detail

    checks.append({
        "component": "Keyboard Input (zwp_virtual_keyboard)",
        "status": vk_status,
        "detail": vk_detail,
    })

    # 6. Pointer / UInput
    uinput_ok = os.access("/dev/uinput", os.W_OK)
    uinput_detail = "Writable" if uinput_ok else "Not writable without root permissions"
    checks.append({
        "component": "Mouse Pointer (/dev/uinput)",
        "status": "PASS" if uinput_ok else "WARN",
        "detail": uinput_detail,
        "recommendation": (
            "Run `scripts/setup_permissions.sh` or `sudo usermod -aG input $USER` to enable direct hardware pointer."
            if not uinput_ok
            else "Direct absolute pointer fully enabled."
        ),
    })

    # 7. AT-SPI Accessibility Bus
    atspi_ok = False
    atspi_detail = "Not available"
    try:
        from .atspi import list_accessible_apps
        apps = list_accessible_apps()
        atspi_ok = len(apps) > 0
        atspi_detail = f"Connected ({len(apps)} accessible applications found)"
    except Exception as e:
        atspi_detail = f"Error: {e}"

    checks.append({
        "component": "Accessibility (AT-SPI 2.0)",
        "status": "PASS" if atspi_ok else "WARN",
        "detail": atspi_detail,
    })

    # 7a. Qt / DTK Accessibility Env
    qt_a11y = os.environ.get("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "").strip()
    checks.append({
        "component": "Qt Accessibility (QT_LINUX_ACCESSIBILITY_ALWAYS_ON)",
        "status": "PASS" if qt_a11y == "1" else "INFO",
        "detail": (
            "Enabled globally (QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1)"
            if qt_a11y == "1"
            else "Not set globally; pre-launched Qt/DTK apps may omit AT-SPI trees (open_app injects it for new launches)"
        ),
        "recommendation": (
            "Already enabled."
            if qt_a11y == "1"
            else "Export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 in session if AT-SPI access to pre-launched Qt apps is needed, or use OCR/SoM fallback."
        ),
    })

    # 7b. Local OCR Engine (RapidOCR)
    try:
        from .vision.ocr import is_ocr_available

        ocr_ok, ocr_detail = is_ocr_available()
        ocr_check: Dict[str, Any] = {
            "component": "Local OCR Engine (RapidOCR)",
            "status": "PASS" if ocr_ok else "WARN",
            "detail": ocr_detail,
        }
        if not ocr_ok:
            ocr_check["recommendation"] = "Install optional OCR extras (`pip install rapidocr-onnxruntime numpy`) for find_text/click_text/SoM."
        checks.append(ocr_check)
    except Exception as e:
        checks.append({
            "component": "Local OCR Engine (RapidOCR)",
            "status": "WARN",
            "detail": f"Check failed: {e}",
        })

    # 8. Native Treeland / Wayland Protocols
    try:
        if proto_probe_error is not None:
            raise RuntimeError(proto_probe_error)
        from .wayland.capture import is_dmabuf_capture_available, is_window_copy_capture_safe
        from .wayland.outputs import get_displays

        has_copy = "ext_image_copy_capture_manager_v1" in protos
        has_dmabuf_proto = "zwp_linux_dmabuf_v1" in protos
        has_tl_v3 = "treeland_foreign_toplevel_manager_v3" in protos
        has_xdg_out = "zxdg_output_manager_v1" in protos

        if has_copy:
            copy_safe, copy_reason = is_window_copy_capture_safe()
            dmabuf_ok, dmabuf_detail = is_dmabuf_capture_available()
            if not copy_safe:
                copy_check: Dict[str, Any] = {
                    "component": "Background Window Capture (ext_image_copy_capture_v1)",
                    "status": "WARN",
                    "detail": f"v{protos['ext_image_copy_capture_manager_v1']} advertised, but disabled by safety guard ({copy_reason})",
                    "recommendation": "Auto-falling back to safe grim window crop. Upgrade Treeland to >= 0.12.4.",
                }
            elif has_dmabuf_proto and dmabuf_ok:
                copy_check = {
                    "component": "Background Window Capture (ext_image_copy_capture_v1)",
                    "status": "PASS",
                    "detail": f"v{protos['ext_image_copy_capture_manager_v1']} ready (SHM + DMA-BUF via {dmabuf_detail})",
                }
            else:
                missing_reason = (
                    "zwp_linux_dmabuf_v1 not advertised"
                    if not has_dmabuf_proto
                    else dmabuf_detail
                )
                copy_check = {
                    "component": "Background Window Capture (ext_image_copy_capture_v1)",
                    "status": "WARN",
                    "detail": (
                        f"v{protos['ext_image_copy_capture_manager_v1']} SHM-only; "
                        f"window capture on Treeland >= 0.12.4 requires DMA-BUF ({missing_reason})"
                    ),
                    "recommendation": "Ensure libgbm.so.1 is installed and user is in the 'render' group for /dev/dri/renderD*.",
                }
            checks.append(copy_check)
        else:
            checks.append({
                "component": "Background Window Capture (ext_image_copy_capture_v1)",
                "status": "WARN",
                "detail": "Not advertised (falling back to grim)",
            })
        checks.append({
            "component": "Treeland Toplevel v3 (treeland_foreign_toplevel_manager_v3)",
            "status": "PASS" if has_tl_v3 else "WARN",
            "detail": (
                f"v{protos['treeland_foreign_toplevel_manager_v3']} ready"
                if has_tl_v3
                else "Not advertised (falling back to wlrctl)"
            ),
        })
        displays = get_displays()
        if displays:
            disp_summary = ", ".join(
                f"{d['name']}{' [primary]' if d.get('is_primary') else ''} "
                f"({d['logical_width']}x{d['logical_height']}@{d['scale']}x)"
                for d in displays
            )
            checks.append({
                "component": "Display Geometry & HiDPI (zxdg_output_v1)",
                "status": "PASS" if has_xdg_out else "WARN",
                "detail": disp_summary,
            })

        # Workspaces & Compositor Actions
        has_ws = "ext_workspace_manager_v1" in protos
        has_act = "treeland_compositor_action_v1" in protos
        if has_ws:
            try:
                from .wayland.workspaces import list_workspaces

                ws_list = list_workspaces()
                active_ws = next((w["name"] for w in ws_list if w.get("active")), "none")
                ws_detail = f"{len(ws_list)} workspaces (active: {active_ws})"
                if has_act:
                    ws_detail += ", compositor actions ready"
                checks.append({
                    "component": "Workspaces & Compositor Actions (ext_workspace_v1)",
                    "status": "PASS",
                    "detail": ws_detail,
                })
            except Exception as ws_exc:
                checks.append({
                    "component": "Workspaces & Compositor Actions (ext_workspace_v1)",
                    "status": "WARN",
                    "detail": f"Advertised but query failed: {ws_exc}",
                })
        else:
            checks.append({
                "component": "Workspaces & Compositor Actions (ext_workspace_v1)",
                "status": "WARN",
                "detail": "Not advertised",
            })

        # Keyboard Lock State (Caps Lock / Num Lock)
        if "treeland_keyboard_state_notify_manager_v1" in protos:
            try:
                from .wayland.input_state import get_keyboard_lock_state

                ks = get_keyboard_lock_state()
                caps = ks.get("caps_lock")
                num = ks.get("num_lock")
                caps_str = "ON" if caps else ("OFF" if caps is False else "UNKNOWN")
                num_str = "ON" if num else ("OFF" if num is False else "UNKNOWN")
                k_check: Dict[str, Any] = {
                    "component": "Keyboard Lock State (treeland_keyboard_state_notify_v1)",
                    "status": "WARN" if caps else "PASS",
                    "detail": f"Caps Lock: {caps_str}, Num Lock: {num_str}",
                }
                if caps:
                    k_check["recommendation"] = "Caps Lock is ON; ASCII key injection may produce inverted case."
                checks.append(k_check)
            except Exception as ks_exc:
                checks.append({
                    "component": "Keyboard Lock State (treeland_keyboard_state_notify_v1)",
                    "status": "WARN",
                    "detail": f"Advertised but query failed: {ks_exc}",
                })

        has_vk = "zwp_virtual_keyboard_manager_v1" in protos
        has_dc = "ext_data_control_manager_v1" in protos or "zwlr_data_control_manager_v1" in protos
        checks.append({
            "component": "Native Input & Clipboard (virtual_keyboard / ext_data_control)",
            "status": "PASS" if (has_vk and has_dc) else "WARN",
            "detail": (
                f"virtual_keyboard={'ready' if has_vk else 'missing'}, "
                f"data_control={'ext_v1' if 'ext_data_control_manager_v1' in protos else ('zwlr_v2' if 'zwlr_data_control_manager_v1' in protos else 'missing')}"
            ),
        })
    except Exception as e:
        checks.append({
            "component": "Native Wayland Protocols",
            "status": "WARN",
            "detail": f"Probe skipped/failed: {e}",
        })

    # 9. Isolated Virtual Desktop & Sandbox
    try:
        from .isolation.session import detect_headless_compositors

        iso = detect_headless_compositors()
        avail = iso.get("available", [])
        bwrap_ok = bool(iso.get("bwrap_available"))
        iso_check: Dict[str, Any] = {
            "component": "Isolated Virtual Desktop (Headless Wayland + bwrap)",
            "status": "PASS" if avail else "WARN",
            "detail": (
                f"compositors={avail or ['none']} (preferred={iso.get('preferred_backend')}), "
                f"bwrap={'ready' if bwrap_ok else 'missing'}"
            ),
        }
        if not avail:
            iso_check["recommendation"] = "Install labwc, sway, or weston for isolated headless virtual desktops."
        elif iso.get("preferred_backend") == "treeland":
            iso_check["recommendation"] = (
                "Headless treeland supports keyboard, capture, clipboard, and window management, "
                "but lacks zwlr_virtual_pointer_manager_v1; install 'labwc' or 'sway' for full "
                "isolated mouse pointer support."
            )
        checks.append(iso_check)
    except Exception as iso_exc:
        checks.append({
            "component": "Isolated Virtual Desktop (Headless Wayland + bwrap)",
            "status": "WARN",
            "detail": f"Check failed: {iso_exc}",
        })

    # 10. Pluggable Visual Grounding (OmniParser v2 / UI-TARS)
    try:
        from .vision.grounding import is_grounding_available

        g_ok, g_detail = is_grounding_available()
        checks.append({
            "component": "Pluggable Visual Grounding (OmniParser / UI-TARS)",
            "status": "PASS" if g_ok else "INFO",
            "detail": g_detail if g_ok else f"Optional — {g_detail}",
        })
    except Exception as g_exc:
        checks.append({
            "component": "Pluggable Visual Grounding (OmniParser / UI-TARS)",
            "status": "INFO",
            "detail": f"Optional — probe failed: {g_exc}",
        })

    # Overall Status
    failures = [c for c in checks if c["status"] == "FAIL"]
    warnings = [c for c in checks if c["status"] == "WARN"]

    if failures:
        overall = "UNHEALTHY"
    elif warnings:
        overall = "READY_WITH_WARNINGS"
    else:
        overall = "HEALTHY"

    return {
        "status": overall,
        "checks": checks,
        "wayland_display": WAYLAND_DISPLAY,
        "display": DISPLAY,
        "runtime_dir": XDG_RUNTIME_DIR,
    }


def format_doctor_report(report: Dict[str, Any]) -> str:
    """Format doctor report into readable Markdown."""
    lines = [
        f"# Deepin Computer Use Diagnostics (Status: {report['status']})",
        "",
        f"- **WAYLAND_DISPLAY**: `{report['wayland_display']}`",
        f"- **DISPLAY**: `{report['display']}`",
        f"- **XDG_RUNTIME_DIR**: `{report['runtime_dir']}`",
        "",
        "## Component Checks",
        "",
        "| Component | Status | Details |",
        "| :--- | :---: | :--- |",
    ]
    for c in report["checks"]:
        icon = (
            "✅ PASS" if c["status"] == "PASS"
            else ("ℹ️ INFO" if c["status"] == "INFO"
            else ("⚠️ WARN" if c["status"] == "WARN" else "❌ FAIL"))
        )
        rec = f" <br>*Note: {c['recommendation']}*" if "recommendation" in c else ""
        lines.append(f"| {c['component']} | {icon} | {c['detail']}{rec} |")

    return "\n".join(lines)
