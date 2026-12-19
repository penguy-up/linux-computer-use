"""Desktop application launcher and window activator (equivalent to macOS `open -a`)."""

from __future__ import annotations

import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import wayland_env
from .dde_dock import activate_dock_app, list_dock_apps
from .treeland import focus_window, list_windows

_FIELD_CODE_RE = re.compile(r"^%[fFuUdDnNickvm]$")


def _get_xdg_desktop_dirs() -> List[Path]:
    """Return .desktop search directories in strict XDG Desktop Entry precedence order."""
    dirs: List[Path] = []
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    dirs.append(data_home / "applications")

    raw_data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    for entry in raw_data_dirs.split(":"):
        entry = entry.strip()
        if entry:
            dirs.append(Path(entry) / "applications")

    dirs.append(Path("/var/lib/linglong/entries/share/applications"))
    for p in sorted(glob.glob("/opt/apps/*/entries/applications")):
        dirs.append(Path(p))
    return dirs


def _iter_desktop_files() -> List[Path]:
    """Return .desktop files deduplicated by desktop ID (filename), keeping highest XDG precedence."""
    seen_ids: set[str] = set()
    files: List[Path] = []
    for d in _get_xdg_desktop_dirs():
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.desktop")):
            if p.name not in seen_ids:
                seen_ids.add(p.name)
                files.append(p)
    return files


def _parse_desktop_entry(path: Path) -> Dict[str, str]:
    """Parse key=value pairs from the [Desktop Entry] section of a .desktop file."""
    data: Dict[str, str] = {}
    in_entry = False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    in_entry = line == "[Desktop Entry]"
                    continue
                if not in_entry or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key not in data:
                    data[key] = val.strip()
    except OSError:
        return {}
    return data


def _strip_field_codes(tokens: List[str]) -> List[str]:
    """Strip freedesktop %u/%U/%f/%F/... placeholders from parsed Exec tokens."""
    return [tok for tok in tokens if not _FIELD_CODE_RE.match(tok)]


def _resolve_broken_exec(executable: str, desktop_stem: str) -> Optional[str]:
    """Resolve missing Exec binary (e.g. /usr/bin/wechat -> /opt/apps/com.tencent.wechat/files/wechat)."""
    if os.path.isabs(executable):
        if os.path.isfile(executable) and os.access(executable, os.X_OK):
            return executable
    else:
        found = shutil.which(executable)
        if found:
            return found

    base = os.path.basename(executable)
    candidates = [
        f"/opt/apps/{desktop_stem}/files/{base}",
        str(Path.home() / ".local" / "bin" / base),
    ]
    for cand in candidates:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand

    which_base = shutil.which(base)
    if which_base:
        return which_base
    return None


def _list_am_apps() -> List[Dict[str, Any]]:
    """Query Deepin org.desktopspec.ApplicationManager1 for all registered applications."""
    try:
        res = subprocess.run(
            [
                "busctl",
                "--user",
                "--json=short",
                "call",
                "org.desktopspec.ApplicationManager1",
                "/org/desktopspec/ApplicationManager1",
                "org.desktopspec.DBus.ObjectManager",
                "GetManagedObjects",
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if res.returncode != 0 or not res.stdout:
            return []
        payload = json.loads(res.stdout)
        objects = payload.get("data", [{}])[0]
    except Exception:
        return []

    apps: List[Dict[str, Any]] = []
    for obj_path, ifaces in objects.items():
        app_props = ifaces.get("org.desktopspec.ApplicationManager1.Application")
        if not isinstance(app_props, dict):
            continue

        def _prop(name: str, default: Any = "") -> Any:
            val = app_props.get(name)
            return val.get("data", default) if isinstance(val, dict) else default

        names: List[str] = []
        for field in ("Name", "GenericName"):
            mapping = _prop(field, {})
            if isinstance(mapping, dict):
                for v in mapping.values():
                    if isinstance(v, str) and v.strip() and v.strip() not in names:
                        names.append(v.strip())

        apps.append({
            "id": str(_prop("ID", "")),
            "object_path": obj_path,
            "names": names,
            "wm_class": str(_prop("StartupWMClass", "")),
            "no_display": bool(_prop("NoDisplay", False)),
            "desktop_source_path": str(_prop("DesktopSourcePath", "")),
        })
    return apps


def _resolve_am_app(app_name: str) -> Optional[Dict[str, Any]]:
    """Find the best ApplicationManager1 entry matching app_name, preferring visible entries."""
    target_low = app_name.strip().lower()
    if not target_low:
        return None

    best_visible: Optional[Tuple[int, Dict[str, Any]]] = None
    best_hidden_exact: Optional[Dict[str, Any]] = None

    for info in _list_am_apps():
        app_id_low = info.get("id", "").lower()
        wm_low = info.get("wm_class", "").lower()
        names_low = [n.lower() for n in info.get("names", [])]

        score = 0
        if target_low == app_id_low or target_low == wm_low or target_low in names_low:
            score = 3
        elif app_id_low.endswith(f".{target_low}"):
            score = 2
        elif any(target_low in field for field in [app_id_low, wm_low, *names_low] if field):
            score = 1

        if score == 0:
            continue

        if info.get("no_display"):
            if target_low == app_id_low and best_hidden_exact is None:
                best_hidden_exact = info
        else:
            if best_visible is None or score > best_visible[0]:
                best_visible = (score, info)
                if score == 3:
                    break

    if best_visible is not None:
        return best_visible[1]
    return best_hidden_exact


def _launch_via_am(app_info: Dict[str, Any], args: Optional[List[str]] = None) -> bool:
    """Launch an application via `dde-am` CLI or ApplicationManager1 DBus Launch."""
    env = wayland_env()
    dde_am = shutil.which("dde-am")
    if dde_am:
        cmd = [dde_am, app_info["id"]]
        if args:
            cmd.append("--")
            cmd.extend(str(a) for a in args)
        try:
            res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                return True
        except Exception:
            pass

    obj_path = app_info.get("object_path")
    if not obj_path:
        return False
    extra_args = [str(a) for a in (args or [])]
    busctl_cmd = [
        "busctl",
        "--user",
        "call",
        "org.desktopspec.ApplicationManager1",
        obj_path,
        "org.desktopspec.ApplicationManager1.Application",
        "Launch",
        "sasa{sv}",
        "",
        str(len(extra_args)),
        *extra_args,
        "0",
    ]
    try:
        res = subprocess.run(busctl_cmd, env=env, capture_output=True, text=True, timeout=5)
        return res.returncode == 0
    except Exception:
        return False


def _resolve_app_command(app_name: str) -> Tuple[Optional[List[str]], Optional[str]]:
    """Fallback resolver: scan XDG .desktop files (respecting precedence & masking) or PATH."""
    target_low = app_name.strip().lower()
    if not target_low:
        return None, None

    best_match: Optional[Tuple[int, Path, Dict[str, str]]] = None
    for path in _iter_desktop_files():
        entry = _parse_desktop_entry(path)
        if not entry or entry.get("NoDisplay", "").lower() == "true":
            continue
        exec_line = entry.get("Exec", "")
        if not exec_line:
            continue

        stem_low = path.stem.lower()
        name_low = entry.get("Name", "").lower()
        generic_low = entry.get("GenericName", "").lower()
        wm_low = entry.get("StartupWMClass", "").lower()

        score = 0
        if target_low in (stem_low, name_low, generic_low, wm_low):
            score = 3
        elif stem_low.endswith(f".{target_low}"):
            score = 2
        elif any(target_low in field for field in (stem_low, name_low, generic_low, wm_low) if field):
            score = 1

        if score > 0 and (best_match is None or score > best_match[0]):
            best_match = (score, path, entry)
            if score == 3:
                break

    if best_match is not None:
        _, path, entry = best_match
        try:
            tokens = _strip_field_codes(shlex.split(entry["Exec"]))
        except ValueError:
            tokens = []
        if tokens:
            resolved_bin = _resolve_broken_exec(tokens[0], path.stem)
            if resolved_bin:
                tokens[0] = resolved_bin
                return tokens, path.stem

    direct = _resolve_broken_exec(app_name, app_name)
    if direct:
        return [direct], None

    for p in sorted(glob.glob(f"/opt/apps/*{target_low}*/files/*")):
        if os.path.isfile(p) and os.access(p, os.X_OK) and target_low in os.path.basename(p).lower():
            return [p], Path(p).parts[3] if len(Path(p).parts) > 3 else None

    return None, None


def _match_window(windows: List[Dict[str, Any]], queries: List[str], pid: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Find the best matching window by PID, exact app_id/process_name/title, or substring."""
    if pid is not None:
        for w in windows:
            if w.get("pid") == pid:
                return w

    clean_queries = [q.strip().lower() for q in queries if q and q.strip()]
    for q in clean_queries:
        for w in windows:
            if (w.get("app_id") or "").lower() == q or (w.get("process_name") or "").lower() == q:
                return w
    for q in clean_queries:
        for w in windows:
            if (w.get("title") or "").lower() == q:
                return w
    for q in clean_queries:
        for w in windows:
            if (
                q in (w.get("app_id") or "").lower()
                or q in (w.get("process_name") or "").lower()
                or q in (w.get("title") or "").lower()
            ):
                return w
    return None


def _focus_matched_window(win: Dict[str, Any]) -> None:
    target = str(win.get("title") or win.get("app_id") or win.get("process_name") or win.get("identifier") or "")
    if target:
        focus_window(target)


def _inject_ll_cli_env(cmd: List[str], env: Dict[str, str]) -> List[str]:
    """Forward Qt AT-SPI env vars via `--env` when launching Linglong (`ll-cli run`) apps."""
    if len(cmd) < 3 or os.path.basename(cmd[0]) != "ll-cli" or cmd[1] != "run":
        return cmd
    pre_sep = cmd[: cmd.index("--")] if "--" in cmd else cmd
    extra: List[str] = []
    for key in ("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "QT_ACCESSIBILITY"):
        val = env.get(key)
        if val and not any(tok.startswith(f"{key}=") for tok in pre_sep):
            extra.extend(["--env", f"{key}={val}"])
    if not extra:
        return cmd
    return [cmd[0], cmd[1], *extra, *cmd[2:]]


def _launch_env() -> Dict[str, str]:
    """Build environment for newly launched GUI apps, enabling Qt AT-SPI by default."""
    env = wayland_env()
    qt_flag = os.environ.get("DCU_QT_ACCESSIBILITY", "1").strip().lower()
    if qt_flag not in ("0", "false", "no"):
        env.setdefault("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "1")
        env.setdefault("QT_ACCESSIBILITY", "1")
    return env


def _poll_for_window(queries: List[str], timeout_s: float, pid: Optional[int] = None) -> Optional[Dict[str, Any]]:
    deadline = time.monotonic() + max(0.3, float(timeout_s))
    fallback_win: Optional[Dict[str, Any]] = None
    ready_deadline: Optional[float] = None
    while time.monotonic() < deadline:
        win = _match_window(list_windows(), queries, pid=pid)
        if win is not None:
            has_meta = bool((win.get("title") or "").strip()) or win.get("pid") is not None
            if has_meta:
                _focus_matched_window(win)
                return win
            if fallback_win is None:
                fallback_win = win
                ready_deadline = min(deadline, time.monotonic() + 1.0)
            elif ready_deadline is not None and time.monotonic() >= ready_deadline:
                _focus_matched_window(win)
                return win
        elif fallback_win is not None and ready_deadline is not None and time.monotonic() >= ready_deadline:
            break
        time.sleep(0.3)
    if fallback_win is not None:
        _focus_matched_window(fallback_win)
    return fallback_win


def open_app(
    app: str,
    args: Optional[List[str]] = None,
    wait_for_window: bool = True,
    timeout_s: float = 8.0,
) -> Dict[str, Any]:
    """Open, wake from tray/dock, or focus a desktop application (macOS `open -a` equivalent)."""
    app_clean = (app or "").strip()
    if not app_clean:
        return {"success": False, "error": "Empty app name"}

    # 1. Already mapped window -> focus immediately
    existing = _match_window(list_windows(), [app_clean])
    if existing is not None:
        _focus_matched_window(existing)
        return {
            "success": True,
            "action": "focused_existing",
            "window": existing,
        }

    # 2. Registered on DDE Dock (covers apps minimized to tray)
    app_low = app_clean.lower()
    for dock_item in list_dock_apps():
        dock_id = dock_item.get("app_id", "")
        if dock_id and (dock_id.lower() == app_low or app_low in dock_id.lower()):
            if activate_dock_app(dock_id):
                win = _poll_for_window([app_clean, dock_id], min(float(timeout_s), 3.0)) if wait_for_window else None
                return {
                    "success": True,
                    "action": "activated_dock",
                    "app_id": dock_id,
                    "window": win,
                }

    # 3. Deepin ApplicationManager1 (authoritative desktop launcher: dde-am)
    am_app = _resolve_am_app(app_clean)
    if am_app is not None and _launch_via_am(am_app, args=args):
        queries = [app_clean, am_app.get("id", ""), am_app.get("wm_class", ""), *am_app.get("names", [])]
        win = _poll_for_window(queries, timeout_s) if wait_for_window else None
        return {
            "success": True,
            "action": "launched_am" if (win is not None or not wait_for_window) else "launched_am_no_window_yet",
            "app_id": am_app.get("id"),
            "window": win,
        }

    # 4. Fallback: XDG .desktop / binary resolution in a detached session
    cmd, desktop_stem = _resolve_app_command(app_clean)
    if not cmd:
        return {
            "success": False,
            "error": f"Could not resolve application '{app_clean}'",
        }

    if args:
        cmd = [*cmd, *[str(a) for a in args]]

    launch_env = _launch_env()
    cmd = _inject_ll_cli_env(cmd, launch_env)

    proc = subprocess.Popen(
        cmd,
        env=launch_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )

    queries = [app_clean, os.path.basename(cmd[0])]
    if desktop_stem:
        queries.append(desktop_stem)

    if wait_for_window:
        win = _poll_for_window(queries, timeout_s, pid=proc.pid)
        if win is not None:
            return {
                "success": True,
                "action": "launched",
                "pid": proc.pid,
                "command": cmd,
                "window": win,
            }

    return {
        "success": True,
        "action": "launched_no_window_yet",
        "pid": proc.pid,
        "command": cmd,
        "window": None,
    }
