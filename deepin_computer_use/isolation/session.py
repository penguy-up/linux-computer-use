"""Isolated virtual desktop and sandboxed application session management."""

from __future__ import annotations

import atexit
import logging
import os
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional

from ..config import find_executable
from ..wayland.client import probe_protocols

logger = logging.getLogger("deepin_computer_use.isolation")

# In-memory registry of isolated processes: pid -> dict
_ISOLATED_APPS: Dict[int, Dict[str, Any]] = {}

# In-memory registry of isolated headless Wayland desktops: desktop_id -> dict
_ISOLATED_DESKTOPS: Dict[str, Dict[str, Any]] = {}

_HEADLESS_CANDIDATES = ("labwc", "sway", "treeland", "weston", "cage")
_PREFERRED_ORDER = ("labwc", "sway", "treeland", "weston")


def detect_headless_compositors() -> Dict[str, Any]:
    """Detect available headless Wayland compositors and bubblewrap on this system."""
    paths: Dict[str, Optional[str]] = {}
    available: List[str] = []
    for name in _HEADLESS_CANDIDATES:
        p = find_executable(name)
        paths[name] = p
        if p:
            available.append(name)

    preferred = next((c for c in _PREFERRED_ORDER if c in available), None)
    bwrap_path = find_executable("bwrap")
    return {
        "available": available,
        "paths": paths,
        "preferred_backend": preferred,
        "bwrap_available": bool(bwrap_path),
        "bwrap_path": bwrap_path,
    }


def build_bwrap_command(
    args: List[str],
    runtime_dir: str,
    wayland_display: str,
    share_net: bool = True,
    writable_dirs: Optional[List[str]] = None,
) -> List[str]:
    """Wrap a command argument list in a bubblewrap (bwrap) sandbox."""
    bwrap = find_executable("bwrap")
    if not bwrap:
        raise RuntimeError("bwrap (bubblewrap) executable not found")
    if not args:
        raise ValueError("Cannot wrap empty command in bwrap")

    cmd = [
        bwrap,
        "--die-with-parent",
        "--unshare-pid",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--bind",
        runtime_dir,
        runtime_dir,
        "--share-net" if share_net else "--unshare-net",
        "--setenv",
        "XDG_RUNTIME_DIR",
        runtime_dir,
        "--setenv",
        "WAYLAND_DISPLAY",
        wayland_display,
        "--unsetenv",
        "DISPLAY",
    ]
    for wdir in writable_dirs or []:
        if wdir and os.path.exists(wdir):
            cmd.extend(["--bind", wdir, wdir])
    cmd.append("--")
    cmd.extend(args)
    return cmd


def _build_compositor_launch(
    backend: str,
    binary: str,
    runtime_dir: str,
    width: int,
    height: int,
) -> tuple[List[str], Dict[str, str]]:
    """Build compositor command and environment for headless startup."""
    env = dict(os.environ)
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DISPLAY", None)
    env["XDG_RUNTIME_DIR"] = runtime_dir

    if backend in ("treeland", "labwc", "sway"):
        env["WLR_BACKENDS"] = "headless"
        env["WLR_LIBINPUT_NO_DEVICES"] = "1"
        env["WLR_HEADLESS_OUTPUTS"] = "1"
        env["WLR_RENDERER"] = "pixman"

    if backend == "treeland":
        env["QT_QPA_PLATFORM"] = "offscreen"
        return [binary, "--console-log"], env
    if backend == "labwc":
        cfg_dir = os.path.join(runtime_dir, "labwc-cfg")
        os.makedirs(cfg_dir, exist_ok=True)
        return [binary, "-C", cfg_dir], env
    if backend == "sway":
        return [binary, "-c", "/dev/null"], env
    if backend == "weston":
        return [
            binary,
            "--backend=headless",
            "--socket=wayland-0",
            f"--width={int(width)}",
            f"--height={int(height)}",
            "--idle-time=0",
        ], env

    raise ValueError(f"Unsupported headless compositor backend: {backend}")


def _find_wayland_socket(runtime_dir: str) -> Optional[str]:
    """Return the first Wayland socket path inside runtime_dir, if present."""
    try:
        entries = sorted(os.listdir(runtime_dir))
    except OSError:
        return None
    for name in entries:
        if name.startswith("wayland-") and not name.endswith(".lock"):
            return os.path.join(runtime_dir, name)
    return None


def _terminate_proc(proc: subprocess.Popen, timeout: float = 3.0) -> None:
    """Gracefully terminate a subprocess, escalating to SIGKILL if needed."""
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=1.0)
    except Exception:
        pass


def create_isolated_desktop(
    name: Optional[str] = None,
    backend: str = "auto",
    width: int = 1280,
    height: int = 720,
    scale: float = 1.0,
    startup_timeout: float = 6.0,
) -> Dict[str, Any]:
    """Start a headless Wayland compositor with an isolated WAYLAND_DISPLAY and seat."""
    detected = detect_headless_compositors()
    chosen_backend = detected["preferred_backend"] if backend == "auto" else backend
    if not chosen_backend:
        return {
            "success": False,
            "error": "No headless Wayland compositor available (install labwc, sway, weston, or treeland).",
        }
    binary = detected["paths"].get(chosen_backend)
    if not binary:
        return {
            "success": False,
            "error": f"Requested headless backend '{chosen_backend}' is not installed.",
        }

    desktop_id = name or f"vdesk-{uuid.uuid4().hex[:8]}"
    if desktop_id in _ISOLATED_DESKTOPS:
        existing = _ISOLATED_DESKTOPS[desktop_id]
        if existing["process"].poll() is None:
            return {
                "success": False,
                "error": f"Isolated desktop '{desktop_id}' already exists and is running.",
            }
        _ISOLATED_DESKTOPS.pop(desktop_id, None)

    runtime_dir = tempfile.mkdtemp(prefix="dcu-vdesk-")
    os.chmod(runtime_dir, 0o700)

    try:
        cmd, env = _build_compositor_launch(chosen_backend, binary, runtime_dir, width, height)
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as exc:
        shutil.rmtree(runtime_dir, ignore_errors=True)
        return {"success": False, "error": str(exc)}

    deadline = time.monotonic() + max(1.0, float(startup_timeout))
    socket_path: Optional[str] = None
    protos: Dict[str, int] = {}
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            shutil.rmtree(runtime_dir, ignore_errors=True)
            return {
                "success": False,
                "error": f"Compositor '{chosen_backend}' exited prematurely with code {proc.returncode}.",
            }
        cand = _find_wayland_socket(runtime_dir)
        if cand:
            try:
                protos = probe_protocols(socket_path=cand, timeout=1.0)
                if protos and "wl_output" in protos:
                    socket_path = cand
                    break
            except Exception:
                pass
        time.sleep(0.1)

    if not socket_path:
        _terminate_proc(proc, timeout=2.0)
        shutil.rmtree(runtime_dir, ignore_errors=True)
        return {
            "success": False,
            "error": f"Timed out waiting for '{chosen_backend}' Wayland socket in {runtime_dir}.",
        }

    wayland_display = os.path.basename(socket_path)
    proto_caps = {
        "virtual_pointer": "zwlr_virtual_pointer_manager_v1" in protos,
        "virtual_keyboard": "zwp_virtual_keyboard_manager_v1" in protos,
        "screencopy": "zwlr_screencopy_manager_v1" in protos,
        "image_copy_capture": "ext_image_copy_capture_manager_v1" in protos,
        "foreign_toplevel": (
            "treeland_foreign_toplevel_manager_v3" in protos
            or "zwlr_foreign_toplevel_manager_v1" in protos
        ),
        "data_control": (
            "ext_data_control_manager_v1" in protos
            or "zwlr_data_control_manager_v1" in protos
        ),
    }

    info: Dict[str, Any] = {
        "desktop_id": desktop_id,
        "name": desktop_id,
        "backend": chosen_backend,
        "pid": proc.pid,
        "runtime_dir": runtime_dir,
        "wayland_display": wayland_display,
        "socket_path": socket_path,
        "width": int(width),
        "height": int(height),
        "scale": float(scale),
        "protocols": proto_caps,
        "start_time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "process": proc,
    }
    _ISOLATED_DESKTOPS[desktop_id] = info

    return {
        "success": True,
        "desktop_id": desktop_id,
        "name": desktop_id,
        "backend": chosen_backend,
        "pid": proc.pid,
        "runtime_dir": runtime_dir,
        "wayland_display": wayland_display,
        "socket_path": socket_path,
        "width": int(width),
        "height": int(height),
        "protocols": proto_caps,
        "status": "running",
    }


def list_isolated_desktops() -> List[Dict[str, Any]]:
    """List all active headless isolated Wayland desktops."""
    active: List[Dict[str, Any]] = []
    dead: List[str] = []
    for desktop_id, info in _ISOLATED_DESKTOPS.items():
        proc: subprocess.Popen = info.get("process")
        if proc and proc.poll() is None:
            active.append({
                "desktop_id": desktop_id,
                "name": info.get("name", desktop_id),
                "backend": info.get("backend"),
                "pid": info.get("pid"),
                "runtime_dir": info.get("runtime_dir"),
                "wayland_display": info.get("wayland_display"),
                "socket_path": info.get("socket_path"),
                "width": info.get("width"),
                "height": info.get("height"),
                "protocols": info.get("protocols", {}),
                "start_time": info.get("start_time"),
                "status": "running",
            })
        else:
            dead.append(desktop_id)

    for did in dead:
        info = _ISOLATED_DESKTOPS.pop(did, None)
        if info and info.get("runtime_dir"):
            shutil.rmtree(info["runtime_dir"], ignore_errors=True)

    return active


def resolve_desktop_socket(desktop_id_or_socket: Optional[str]) -> Optional[str]:
    """Resolve a desktop_id or socket_path into an active Wayland socket_path."""
    if not desktop_id_or_socket:
        return None
    val = str(desktop_id_or_socket).strip()
    if not val:
        return None
    info = _ISOLATED_DESKTOPS.get(val)
    if info is not None:
        proc: subprocess.Popen = info.get("process")
        if proc and proc.poll() is None:
            return info.get("socket_path")
        raise RuntimeError(f"Isolated desktop '{val}' is no longer running")
    return val


def _close_cached_wayland_clients(socket_path: Optional[str]) -> None:
    if not socket_path:
        return
    try:
        from ..wayland.virtual_keyboard import close_virtual_keyboard
        close_virtual_keyboard(socket_path=socket_path)
    except Exception:
        pass
    try:
        from ..wayland.virtual_pointer import close_virtual_pointer
        close_virtual_pointer(socket_path=socket_path)
    except Exception:
        pass
    try:
        from ..wayland.clipboard import close_clipboard_owner
        close_clipboard_owner(socket_path=socket_path)
    except Exception:
        pass


def stop_isolated_desktop(desktop_id: str, timeout: float = 3.0) -> bool:
    """Stop a headless isolated desktop, its apps, cached Wayland clients, and temp dir."""
    info = _ISOLATED_DESKTOPS.pop(desktop_id, None)
    if not info:
        logger.warning(f"Refusing to stop untracked isolated desktop '{desktop_id}'")
        return False

    # Terminate any isolated apps bound to this desktop
    bound_pids = [
        pid for pid, app in list(_ISOLATED_APPS.items()) if app.get("desktop_id") == desktop_id
    ]
    for pid in bound_pids:
        stop_isolated_app(pid, timeout=timeout, stop_desktop=False)

    _close_cached_wayland_clients(info.get("socket_path"))

    proc: Optional[subprocess.Popen] = info.get("process")
    if proc is not None:
        _terminate_proc(proc, timeout=timeout)

    runtime_dir = info.get("runtime_dir")
    if runtime_dir:
        shutil.rmtree(runtime_dir, ignore_errors=True)
    return True


def _cleanup_all_desktops() -> None:
    for did in list(_ISOLATED_DESKTOPS.keys()):
        try:
            stop_isolated_desktop(did, timeout=1.5)
        except Exception:
            pass


atexit.register(_cleanup_all_desktops)


def list_isolated_apps() -> List[Dict[str, Any]]:
    """List all active isolated/sandboxed applications started through this module."""
    active = []
    dead = []
    for pid, info in _ISOLATED_APPS.items():
        proc: subprocess.Popen = info.get("process")
        if proc and proc.poll() is None:
            active.append({
                "pid": pid,
                "command": info["command"],
                "app_id": info.get("app_id"),
                "display": info.get("display"),
                "desktop_id": info.get("desktop_id"),
                "socket_path": info.get("socket_path"),
                "sandboxed": info.get("sandboxed", False),
                "start_time": info.get("start_time"),
                "status": "running",
            })
        else:
            dead.append(pid)

    for pid in dead:
        _ISOLATED_APPS.pop(pid, None)

    return active


def launch_isolated_app(
    command: str,
    app_id: Optional[str] = None,
    isolated_display: Optional[str] = None,
    extra_env: Optional[Dict[str, str]] = None,
    desktop_id: Optional[str] = None,
    create_desktop: bool = False,
    desktop_backend: str = "auto",
    sandbox: bool = False,
    sandbox_share_net: bool = True,
    sandbox_writable_dirs: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Launch an application in a detached session, optionally inside an isolated desktop and bwrap sandbox."""
    try:
        args = shlex.split(command)
    except Exception as e:
        logger.error(f"Failed to parse isolated app command '{command}': {e}")
        return {"success": False, "error": str(e)}

    if not args:
        return {"success": False, "error": "Empty command"}

    auto_created_desktop_id: Optional[str] = None
    target_socket_path: Optional[str] = None
    target_runtime_dir: Optional[str] = None

    if create_desktop and not desktop_id and not isolated_display:
        desk = create_isolated_desktop(backend=desktop_backend)
        if not desk.get("success"):
            return desk
        desktop_id = desk["desktop_id"]
        auto_created_desktop_id = desktop_id

    env = dict(os.environ)
    if desktop_id:
        desk_info = _ISOLATED_DESKTOPS.get(desktop_id)
        if not desk_info or desk_info["process"].poll() is not None:
            return {"success": False, "error": f"Isolated desktop '{desktop_id}' is not running"}
        target_runtime_dir = desk_info["runtime_dir"]
        target_socket_path = desk_info["socket_path"]
        env["XDG_RUNTIME_DIR"] = target_runtime_dir
        env["WAYLAND_DISPLAY"] = desk_info["wayland_display"]
        env.pop("DISPLAY", None)
    elif isolated_display:
        if os.path.isabs(isolated_display):
            target_runtime_dir = os.path.dirname(isolated_display)
            target_socket_path = isolated_display
            env["XDG_RUNTIME_DIR"] = target_runtime_dir
            env["WAYLAND_DISPLAY"] = os.path.basename(isolated_display)
            env.pop("DISPLAY", None)
        else:
            env["WAYLAND_DISPLAY"] = isolated_display

    if extra_env:
        env.update(extra_env)

    launch_args = args
    if sandbox:
        rt_dir = target_runtime_dir or env.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        wl_disp = env.get("WAYLAND_DISPLAY", "wayland-0")
        try:
            launch_args = build_bwrap_command(
                args,
                runtime_dir=rt_dir,
                wayland_display=wl_disp,
                share_net=sandbox_share_net,
                writable_dirs=sandbox_writable_dirs,
            )
        except Exception as e:
            if auto_created_desktop_id:
                stop_isolated_desktop(auto_created_desktop_id)
            return {"success": False, "error": str(e)}

    try:
        proc = subprocess.Popen(
            launch_args,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as e:
        logger.error(f"Failed to launch isolated app '{command}': {e}")
        if auto_created_desktop_id:
            stop_isolated_desktop(auto_created_desktop_id)
        return {
            "success": False,
            "error": str(e),
        }

    info = {
        "pid": proc.pid,
        "command": command,
        "app_id": app_id or args[0],
        "display": env.get("WAYLAND_DISPLAY", ""),
        "desktop_id": desktop_id,
        "auto_created_desktop_id": auto_created_desktop_id,
        "socket_path": target_socket_path,
        "sandboxed": bool(sandbox),
        "start_time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "process": proc,
    }
    _ISOLATED_APPS[proc.pid] = info

    return {
        "success": True,
        "pid": proc.pid,
        "command": command,
        "display": info["display"],
        "desktop_id": desktop_id,
        "socket_path": target_socket_path,
        "sandboxed": bool(sandbox),
        "status": "started",
    }


def stop_isolated_app(pid: int, timeout: float = 3.0, stop_desktop: bool = True) -> bool:
    """Terminate an isolated application by PID (only PIDs launched by this module)."""
    info = _ISOLATED_APPS.get(pid)
    if not info:
        logger.warning(f"Refusing to terminate untracked PID {pid}")
        return False

    proc: Optional[subprocess.Popen] = info.get("process")
    if proc is not None:
        try:
            _terminate_proc(proc, timeout=timeout)
            _ISOLATED_APPS.pop(pid, None)
            auto_did = info.get("auto_created_desktop_id")
            if stop_desktop and auto_did:
                stop_isolated_desktop(auto_did, timeout=timeout)
            return True
        except Exception as e:
            logger.error(f"Error terminating isolated app {pid}: {e}")
            return False

    return False
