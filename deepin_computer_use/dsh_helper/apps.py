"""Application discovery, identity hashing, XDG icon resolution, and launching."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image

from ..proc_identity import read_process_start_time
from ..windowing.launcher import (
    _inject_ll_cli_env,
    _iter_desktop_files,
    _launch_env,
    _launch_via_am,
    _list_am_apps,
    _parse_desktop_entry,
    _resolve_app_command,
    _resolve_broken_exec,
    _strip_field_codes,
)
from ..windowing.treeland import list_windows
from .errors import HelperError

_ICON_THEMES = ("bloom", "hicolor", "Adwaita", "breeze", "Papirus")
_ICON_SIZES = ("48x48", "64x64", "32x32", "128x128", "256x256", "scalable")
_MAX_ICON_DATA_URI_LEN = 65_536


@dataclass
class DesktopCatalogEntry:
    desktop_id: str
    name: str
    generic_name: str = ""
    wm_class: str = ""
    exec_path: Optional[str] = None
    icon_name: Optional[str] = None
    icon_path: Optional[str] = None
    no_display: bool = False
    am_info: Optional[Dict[str, Any]] = None
    aliases: List[str] = field(default_factory=list)


@dataclass
class AppRecord:
    app_handle: str
    id: str
    identity: str
    name: str
    bundle_id: Optional[str]
    running: bool
    pid: Optional[int]
    app_id: Optional[str]
    executable_path: Optional[str]
    icon_path: Optional[str]
    desktop_id: Optional[str] = None
    am_info: Optional[Dict[str, Any]] = None
    attributes: Dict[str, List[str]] = field(default_factory=dict)
    pid_start_time: Optional[int] = None


def _icon_search_roots() -> List[Path]:
    roots: List[Path] = []
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    roots.append(data_home / "icons")
    raw_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    for entry in raw_dirs.split(":"):
        entry = entry.strip()
        if entry:
            roots.append(Path(entry) / "icons")
    roots.append(Path("/usr/share/pixmaps"))
    return roots


def resolve_icon_path(icon_spec: Optional[str]) -> Optional[str]:
    """Resolve an XDG icon name or path to an existing file path."""
    if not icon_spec:
        return None
    spec = icon_spec.strip()
    if not spec:
        return None

    if os.path.isabs(spec):
        return spec if os.path.isfile(spec) else None

    exts = (".png", ".svg", ".xpm", ".jpg", ".jpeg")
    roots = _icon_search_roots()

    for root in roots:
        if not root.is_dir():
            continue
        if root.name == "pixmaps":
            for ext in exts:
                cand = root / f"{spec}{ext}"
                if cand.is_file():
                    return str(cand)
            cand = root / spec
            if cand.is_file():
                return str(cand)
            continue

        for theme in _ICON_THEMES:
            theme_dir = root / theme
            if not theme_dir.is_dir():
                continue
            for size in _ICON_SIZES:
                apps_dir = theme_dir / size / "apps"
                if not apps_dir.is_dir():
                    continue
                for ext in exts:
                    cand = apps_dir / f"{spec}{ext}"
                    if cand.is_file():
                        return str(cand)
    return None


def icon_file_to_data_uri(path_str: Optional[str]) -> Optional[str]:
    """Convert an icon file (PNG/JPG/XPM/SVG) to a bounded <=48x48 PNG data URI."""
    if not path_str or not os.path.isfile(path_str):
        return None

    raw_bytes: Optional[bytes] = None
    low = path_str.lower()
    if low.endswith(".svg") or low.endswith(".svgz"):
        rsvg = shutil.which("rsvg-convert")
        if rsvg:
            try:
                res = subprocess.run(
                    [rsvg, "-w", "48", "-h", "48", path_str],
                    capture_output=True,
                    timeout=2,
                )
                if res.returncode == 0 and res.stdout:
                    raw_bytes = res.stdout
            except Exception:
                raw_bytes = None
        if raw_bytes is None:
            return None
    else:
        try:
            with Image.open(path_str) as img:
                rgba = img.convert("RGBA")
                rgba.thumbnail((48, 48), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                rgba.save(buf, format="PNG", optimize=True)
                raw_bytes = buf.getvalue()
        except Exception:
            return None

    if not raw_bytes:
        return None
    encoded = base64.b64encode(raw_bytes).decode("ascii")
    uri = f"data:image/png;base64,{encoded}"
    if len(uri) > _MAX_ICON_DATA_URI_LEN:
        return None
    return uri


def application_icons(paths: List[str]) -> Dict[str, str]:
    """Batch-resolve icon paths or specs to PNG data URIs."""
    result: Dict[str, str] = {}
    for item in paths:
        if not item:
            continue
        resolved = resolve_icon_path(item)
        uri = icon_file_to_data_uri(resolved)
        if uri:
            result[item] = uri
    return result


def _read_proc_exe(pid: Optional[int]) -> Optional[str]:
    if not pid or pid <= 0:
        return None
    try:
        target = os.readlink(f"/proc/{pid}/exe")
        if target and os.path.isfile(target):
            return target
    except OSError:
        pass
    return None


def _build_desktop_catalog() -> List[DesktopCatalogEntry]:
    entries: List[DesktopCatalogEntry] = []
    seen_ids: set[str] = set()

    for path in _iter_desktop_files():
        raw = _parse_desktop_entry(path)
        if not raw:
            continue
        desktop_id = path.stem
        seen_ids.add(desktop_id.lower())
        exec_line = raw.get("Exec", "")
        exec_path: Optional[str] = None
        if exec_line:
            try:
                tokens = _strip_field_codes(shlex.split(exec_line))
                if tokens:
                    exec_path = _resolve_broken_exec(tokens[0], desktop_id) or tokens[0]
            except ValueError:
                pass
        icon_name = raw.get("Icon") or None
        aliases: List[str] = []
        seen_alias: set[str] = set()
        for k, v in raw.items():
            if k == "GenericName" or k.startswith("Name[") or k.startswith("GenericName["):
                s = v.strip()
                if s and s.lower() not in seen_alias:
                    seen_alias.add(s.lower())
                    aliases.append(s)
        entries.append(
            DesktopCatalogEntry(
                desktop_id=desktop_id,
                name=raw.get("Name") or desktop_id,
                generic_name=raw.get("GenericName") or "",
                wm_class=raw.get("StartupWMClass") or "",
                exec_path=exec_path,
                icon_name=icon_name,
                icon_path=resolve_icon_path(icon_name),
                no_display=raw.get("NoDisplay", "").lower() == "true",
                aliases=aliases,
            )
        )

    for am in _list_am_apps():
        am_id = am.get("id") or ""
        if not am_id or am_id.lower() in seen_ids:
            continue
        seen_ids.add(am_id.lower())
        names = [n.strip() for n in (am.get("names") or []) if isinstance(n, str) and n.strip()]
        entries.append(
            DesktopCatalogEntry(
                desktop_id=am_id,
                name=names[0] if names else am_id,
                wm_class=am.get("wm_class") or "",
                no_display=bool(am.get("no_display", False)),
                am_info=am,
                aliases=names,
            )
        )
    return entries


def _match_catalog(
    catalog: List[DesktopCatalogEntry],
    app_id: Optional[str],
    process_name: Optional[str],
    exec_path: Optional[str],
) -> Optional[DesktopCatalogEntry]:
    candidates = [x.lower() for x in (app_id, process_name) if x]
    exec_base = os.path.basename(exec_path).lower() if exec_path else None
    if exec_base:
        candidates.append(exec_base)

    for entry in catalog:
        did = entry.desktop_id.lower()
        wm = entry.wm_class.lower()
        ebase = os.path.basename(entry.exec_path).lower() if entry.exec_path else ""
        for cand in candidates:
            if cand and (cand == did or cand == wm or (ebase and cand == ebase)):
                return entry
    for entry in catalog:
        did = entry.desktop_id.lower()
        for cand in candidates:
            if cand and did.endswith(f".{cand}"):
                return entry
    return None


def _compute_auth_id(canonical_key: str) -> str:
    return hashlib.sha256(canonical_key.encode("utf-8")).hexdigest()


def _running_apps(catalog: List[DesktopCatalogEntry]) -> List[Dict[str, Any]]:
    windows = list_windows()
    grouped: Dict[tuple[str, Optional[int]], Dict[str, Any]] = {}
    for w in windows:
        app_id = (w.get("app_id") or "").strip()
        proc_name = (w.get("process_name") or "").strip()
        pid = w.get("pid")
        key_id = app_id or proc_name or f"pid-{pid}"
        gkey = (key_id.lower(), pid if isinstance(pid, int) and pid > 0 else None)
        if gkey in grouped:
            continue
        exec_path = _read_proc_exe(pid if isinstance(pid, int) else None)
        cat = _match_catalog(catalog, app_id, proc_name, exec_path)
        display_name = (cat.name if cat else None) or app_id or proc_name or f"PID {pid}"
        canonical_id = (cat.desktop_id if cat else None) or app_id or proc_name or str(pid)
        identity = f"pid:{pid}:{canonical_id}" if isinstance(pid, int) and pid > 0 else f"app:{canonical_id}"
        row: Dict[str, Any] = {
            "id": canonical_id,
            "identity": identity,
            "name": display_name,
            "bundleId": (cat.desktop_id if cat else None) or (app_id or None),
            "isRunning": True,
        }
        if isinstance(pid, int) and pid > 0:
            row["pid"] = pid
        if row["bundleId"] is None:
            row.pop("bundleId", None)
        grouped[gkey] = row
    return list(grouped.values())


def list_apps() -> List[Dict[str, Any]]:
    """List currently running desktop applications in NativeAppsResult format."""
    catalog = _build_desktop_catalog()
    return _running_apps(catalog)


def find_apps(query: Optional[str], max_app_matches: int = 100) -> List[Dict[str, Any]]:
    """Discover running and installed applications."""
    if query is not None and query != "" and not query.strip():
        raise HelperError("INVALID_ARGUMENT", "Search query must not be whitespace-only")

    catalog = _build_desktop_catalog()
    running = _running_apps(catalog)
    running_ids = {r["id"].lower() for r in running}
    running_bundles = {str(r.get("bundleId") or "").lower() for r in running}

    all_rows: List[Dict[str, Any]] = []
    row_aliases: List[List[str]] = []
    for r in running:
        cat = _match_catalog(catalog, r.get("bundleId") or r.get("id"), r.get("id"), None)
        all_rows.append({**r, "displayName": r["name"]})
        row_aliases.append(list(cat.aliases) if cat else [])

    for entry in catalog:
        if entry.no_display:
            continue
        did_low = entry.desktop_id.lower()
        if did_low in running_ids or did_low in running_bundles:
            continue
        all_rows.append(
            {
                "id": entry.desktop_id,
                "identity": f"desktop:{entry.desktop_id}",
                "name": entry.name,
                "displayName": entry.name,
                "bundleId": entry.desktop_id,
                "isRunning": False,
            }
        )
        row_aliases.append(list(entry.aliases))

    if query is None or query == "":
        return all_rows

    q_low = query.strip().lower()
    matched: List[Dict[str, Any]] = []
    for row, aliases in zip(all_rows, row_aliases):
        haystack = " ".join(
            [
                str(row.get("id") or ""),
                str(row.get("name") or ""),
                str(row.get("bundleId") or ""),
                *aliases,
            ]
        ).lower()
        if q_low in haystack:
            matched.append(row)
            if len(matched) > max_app_matches:
                raise HelperError(
                    "TOO_MANY_MATCHES",
                    f"Query '{query}' matched more than {max_app_matches} applications; refine your search",
                )
    return matched


def resolve_app(selector: str, handle_id: str) -> AppRecord:
    """Resolve an application selector into an AppRecord with authorization metadata."""
    sel = (selector or "").strip()
    if not sel:
        raise HelperError("INVALID_ARGUMENT", "App selector must not be empty")

    catalog = _build_desktop_catalog()
    running = _running_apps(catalog)

    # 1. Exact identity match (from listApps / findApps)
    for row in running:
        if row.get("identity") == sel:
            return _build_app_record(row, catalog, handle_id)

    # 2. Decimal PID selector
    if sel.isdigit():
        pid_val = int(sel)
        pid_matches = [r for r in running if r.get("pid") == pid_val]
        if len(pid_matches) == 1:
            return _build_app_record(pid_matches[0], catalog, handle_id)
        if len(pid_matches) > 1:
            raise HelperError("AMBIGUOUS_APP", f"Multiple entries share PID {pid_val}")

    # 3. Exact running id / bundleId / name match
    sel_low = sel.lower()
    exact_running = [
        r
        for r in running
        if r["id"].lower() == sel_low
        or str(r.get("bundleId") or "").lower() == sel_low
        or r["name"].lower() == sel_low
    ]
    if len(exact_running) == 1:
        return _build_app_record(exact_running[0], catalog, handle_id)
    if len(exact_running) > 1:
        # Prefer distinct PIDs ambiguity error so caller uses identity or pid
        pids = {r.get("pid") for r in exact_running}
        if len(pids) > 1:
            raise HelperError(
                "AMBIGUOUS_APP",
                f"Multiple running instances match '{selector}'; pass identity or String(pid)",
            )
        return _build_app_record(exact_running[0], catalog, handle_id)

    # 4. Stopped app in desktop catalog (by identity "desktop:...", id, exact/localized name, or exec path)
    desktop_matches: List[DesktopCatalogEntry] = []
    for entry in catalog:
        if sel == f"desktop:{entry.desktop_id}" or entry.desktop_id.lower() == sel_low:
            desktop_matches.append(entry)
        elif not entry.no_display and (
            entry.name.lower() == sel_low or any(a.lower() == sel_low for a in entry.aliases)
        ):
            desktop_matches.append(entry)
        elif os.path.isabs(sel) and entry.exec_path and os.path.abspath(entry.exec_path) == os.path.abspath(sel):
            desktop_matches.append(entry)

    if len(desktop_matches) == 1:
        entry = desktop_matches[0]
        row = {
            "id": entry.desktop_id,
            "identity": f"desktop:{entry.desktop_id}",
            "name": entry.name,
            "bundleId": entry.desktop_id,
            "isRunning": False,
        }
        return _build_app_record(row, catalog, handle_id, matched_entry=entry)
    if len(desktop_matches) > 1:
        raise HelperError("AMBIGUOUS_APP", f"Multiple installed applications match '{selector}'")

    # 5. Absolute executable path not in .desktop catalog
    if os.path.isabs(sel) and os.path.isfile(sel) and os.access(sel, os.X_OK):
        name = os.path.basename(sel)
        row = {
            "id": name,
            "identity": f"exec:{sel}",
            "name": name,
            "isRunning": False,
        }
        return AppRecord(
            app_handle=handle_id,
            id=_compute_auth_id(f"linux:exec:{sel}"),
            identity=row["identity"],
            name=name,
            bundle_id=None,
            running=False,
            pid=None,
            app_id=name,
            executable_path=sel,
            icon_path=None,
            attributes={"linux.executable": [sel]},
        )

    raise HelperError("APP_NOT_FOUND", f"Application '{selector}' not found")


def _build_app_record(
    row: Dict[str, Any],
    catalog: List[DesktopCatalogEntry],
    handle_id: str,
    matched_entry: Optional[DesktopCatalogEntry] = None,
) -> AppRecord:
    pid = row.get("pid") if isinstance(row.get("pid"), int) else None
    pid_start_time = read_process_start_time(pid) if pid else None
    exec_path = _read_proc_exe(pid) if pid else None
    cat = matched_entry or _match_catalog(catalog, row.get("bundleId") or row.get("id"), row.get("id"), exec_path)
    if not exec_path and cat and cat.exec_path:
        exec_path = cat.exec_path
    icon_path = cat.icon_path if cat else None
    if not icon_path:
        icon_path = resolve_icon_path(row.get("bundleId") or row.get("id"))

    desktop_id = cat.desktop_id if cat else row.get("bundleId")
    canonical = (
        f"linux:desktop:{desktop_id}"
        if desktop_id
        else (f"linux:exec:{exec_path}" if exec_path else f"linux:appid:{row['id']}")
    )
    attrs: Dict[str, List[str]] = {}
    if desktop_id:
        attrs["linux.desktopId"] = [desktop_id]
    if row.get("bundleId"):
        attrs["linux.appId"] = [str(row["bundleId"])]
    if exec_path:
        attrs["linux.executable"] = [exec_path]

    return AppRecord(
        app_handle=handle_id,
        id=_compute_auth_id(canonical),
        identity=str(row.get("identity") or row["id"]),
        name=str(row["name"]),
        bundle_id=desktop_id,
        running=bool(row.get("isRunning", False)),
        pid=pid,
        app_id=str(row.get("bundleId") or row["id"]),
        executable_path=exec_path,
        icon_path=icon_path,
        desktop_id=desktop_id,
        am_info=cat.am_info if cat else None,
        attributes=attrs,
        pid_start_time=pid_start_time,
    )


def format_get_app_result(record: AppRecord) -> Dict[str, Any]:
    """Format an AppRecord for the getApp wire reply (with authorization & icon)."""
    auth: Dict[str, Any] = {
        "id": record.id,
        "name": record.name,
    }
    if record.executable_path:
        auth["executablePath"] = record.executable_path
    if record.icon_path:
        auth["iconPath"] = record.icon_path
    if record.attributes:
        auth["attributes"] = record.attributes

    result: Dict[str, Any] = {
        "appHandle": record.app_handle,
        "name": record.name,
        "running": record.running,
        "authorization": auth,
    }
    if record.bundle_id:
        result["bundleId"] = record.bundle_id
    icon_uri = icon_file_to_data_uri(record.icon_path)
    if icon_uri:
        result["applicationIcon"] = icon_uri
    return result


def _resolve_linglong_app_id(selector: Optional[str]) -> Optional[str]:
    """Find a matching Linglong package ID via `ll-cli list` if installed."""
    if not selector or not shutil.which("ll-cli"):
        return None
    sel_low = selector.strip().lower()
    if not sel_low:
        return None
    try:
        res = subprocess.run(["ll-cli", "list"], capture_output=True, text=True, timeout=3)
        if res.returncode != 0 or not res.stdout:
            return None
    except Exception:
        return None
    for line in res.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        pkg_id, pkg_name = parts[0].strip(), parts[1].strip()
        if sel_low == pkg_id.lower() or sel_low == pkg_name.lower():
            return pkg_id
    return None


def launch_app_record(record: AppRecord) -> Dict[str, Any]:
    """Launch an application instance and verify it starts (fail-closed)."""
    new_pid: Optional[int] = None
    proc: Optional[subprocess.Popen[bytes]] = None
    targets = [x.lower() for x in (record.app_id, record.desktop_id, record.name) if x]

    def _poll_for_window(timeout_s: float, watch_proc: Optional[subprocess.Popen[bytes]] = None) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            for w in list_windows():
                if new_pid and w.get("pid") == new_pid:
                    record.running = True
                    record.pid = new_pid
                    record.pid_start_time = w.get("process_start_time") or read_process_start_time(new_pid)
                    return True
                aid = (w.get("app_id") or "").lower()
                pname = (w.get("process_name") or "").lower()
                if any(
                    t == aid
                    or t == pname
                    or (aid and t.endswith(f".{aid}"))
                    or (pname and t.endswith(f".{pname}"))
                    for t in targets
                ):
                    record.running = True
                    if isinstance(w.get("pid"), int):
                        record.pid = w["pid"]
                        record.pid_start_time = w.get("process_start_time") or read_process_start_time(w["pid"])
                    return True
            if watch_proc is not None and isinstance(watch_proc.poll(), int):
                return False
            time.sleep(0.25)
        return record.running

    if record.am_info and _launch_via_am(record.am_info):
        _poll_for_window(3.0)

    if not record.running:
        cmd: Optional[List[str]] = None
        if record.desktop_id:
            cmd, _ = _resolve_app_command(record.desktop_id)
        if not cmd and record.executable_path and os.path.isfile(record.executable_path):
            cmd = [record.executable_path]
        if not cmd:
            ll_id = _resolve_linglong_app_id(record.desktop_id or record.app_id or record.name)
            if ll_id:
                cmd = ["ll-cli", "run", ll_id]
        if not cmd:
            raise HelperError("LAUNCH_FAILED", f"Cannot resolve launch command for '{record.name}'")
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
        new_pid = proc.pid
        record.pid = new_pid
        record.pid_start_time = read_process_start_time(new_pid)
        _poll_for_window(5.0, watch_proc=proc)

    if not record.running:
        if proc is not None and not isinstance(proc.poll(), int):
            record.running = True
        else:
            raise HelperError(
                "LAUNCH_FAILED",
                f"Application '{record.name}' did not start (no running process or window detected)",
            )

    res: Dict[str, Any] = {
        "dispatched": True,
        "appHandle": record.app_handle,
        "name": record.name,
        "running": True,
    }
    if record.bundle_id:
        res["bundleId"] = record.bundle_id
    return res
