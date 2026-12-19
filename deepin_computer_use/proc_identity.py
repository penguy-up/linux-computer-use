"""Process identity verification (/proc/<pid>/stat start_time) and password role detection."""

from __future__ import annotations

import os
import subprocess
from typing import Any, Optional


def read_process_start_time(pid: Optional[int], proc_root: str = "/proc") -> Optional[int]:
    """Read field 22 (starttime in clock ticks) from /proc/<pid>/stat to guard against PID reuse."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    stat_path = os.path.join(proc_root, str(pid), "stat")
    try:
        with open(stat_path, "r", encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    except OSError:
        return None

    # Field 2 (comm) is enclosed in parentheses and may contain spaces or nested parens.
    rparen = raw.rfind(")")
    if rparen < 0:
        return None
    rest = raw[rparen + 1 :].strip().split()
    # After "(comm)", rest[0] is field 3 (state), so field 22 (starttime) is index 19.
    if len(rest) <= 19:
        return None
    try:
        return int(rest[19])
    except ValueError:
        return None


def matches_process_identity(
    pid: Optional[int],
    expected_start_time: Optional[int],
    proc_root: str = "/proc",
) -> bool:
    """Verify that pid still belongs to the process instance with expected_start_time."""
    if expected_start_time is None:
        return True
    actual = read_process_start_time(pid, proc_root=proc_root)
    return actual == expected_start_time


def is_password_role(role: Optional[str], accessible: Any = None) -> bool:
    """Return True if an accessibility node represents a password/secret input field."""
    norm = (role or "").strip().lower().replace("_", " ").replace("-", " ")
    if norm in ("password text", "password"):
        return True
    if accessible is not None:
        try:
            import gi

            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi

            if accessible.get_role() == Atspi.Role.PASSWORD_TEXT:
                return True
        except Exception:
            pass
    return False


def is_session_locked(timeout_s: float = 0.5) -> bool:
    """Query org.freedesktop.login1 LockedHint to detect whether the desktop session is locked."""
    try:
        res = subprocess.run(
            [
                "busctl",
                "--system",
                "get-property",
                "org.freedesktop.login1",
                "/org/freedesktop/login1/session/auto",
                "org.freedesktop.login1.Session",
                "LockedHint",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if res.returncode == 0:
            val = (res.stdout or "").strip().lower()
            if val == "b true":
                return True
            if val == "b false":
                return False
    except Exception:
        pass

    session_id = os.environ.get("XDG_SESSION_ID", "").strip()
    if session_id:
        try:
            res = subprocess.run(
                ["loginctl", "show-session", session_id, "-p", "LockedHint", "--value"],
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            if res.returncode == 0:
                val = (res.stdout or "").strip().lower()
                if val == "yes":
                    return True
                if val == "no":
                    return False
        except Exception:
            pass

    return False
