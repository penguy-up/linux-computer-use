"""HITL sensitive-action guard and JSONL + keyframe audit logger."""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

_HIGH_RISK_KEY_COMBOS = {
    "alt+f4",
    "ctrl+alt+delete",
    "ctrl+alt+del",
    "super+l",
    "ctrl+shift+delete",
    "ctrl+shift+del",
}

_DESTRUCTIVE_SHELL_RE = re.compile(
    r"(\brm\s+-[rRfF]*[rR]|\bsudo\b|\bmkfs\b|\bdd\s+if=|\bchmod\s+777\b|\bshutdown\b|\breboot\b|\bpasswd\b)",
    re.IGNORECASE,
)

_HIGH_RISK_CLICK_KEYWORDS = (
    "支付",
    "付款",
    "确认支付",
    "删除",
    "永久删除",
    "注销",
    "pay",
    "purchase",
    "checkout",
    "delete",
)

_STRICT_ONLY_TOOLS = {
    "close_window",
    "stop_isolated_app",
    "stop_isolated_desktop",
}

HITL_CONFIRMABLE_TOOLS = (
    "press_key",
    "type_text",
    "set_accessibility_text",
    "launch_isolated_app",
    "click_text",
    "close_window",
    "stop_isolated_app",
    "stop_isolated_desktop",
)

_SENSITIVE_ARG_KEYS = ("password", "token", "secret", "passwd", "api_key")


def get_hitl_mode() -> str:
    """Return configured HITL guard mode: 'off' (default), 'confirm', or 'strict'."""
    raw = (os.environ.get("DCU_HITL_MODE") or "off").strip().lower()
    if raw in ("confirm", "strict"):
        return raw
    return "off"


def _normalize_combo(combo: str) -> str:
    parts = [p.strip().lower() for p in str(combo or "").split("+") if p.strip()]
    return "+".join(parts)


def _confirm_response(tool_name: str, reason: str) -> Dict[str, Any]:
    return {
        "needs_user_confirmation": True,
        "risk_level": "high",
        "tool": tool_name,
        "reason": reason,
        "suggested_action": "Ask the user for confirmation, then re-invoke with confirmed=true.",
    }


def evaluate_action_risk(
    tool_name: str,
    args: Dict[str, Any],
    mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluate whether a tool invocation requires human-in-the-loop confirmation."""
    effective_mode = (mode or get_hitl_mode()).strip().lower()
    if effective_mode not in ("confirm", "strict"):
        return {"needs_user_confirmation": False}

    if bool(args.get("confirmed", False)):
        return {"needs_user_confirmation": False}

    if tool_name == "press_key":
        norm = _normalize_combo(args.get("key_combo", ""))
        if norm in _HIGH_RISK_KEY_COMBOS:
            return _confirm_response(tool_name, f"High-risk key combination: {norm}")

    elif tool_name in ("type_text", "set_accessibility_text"):
        text = str(args.get("text", ""))
        m = _DESTRUCTIVE_SHELL_RE.search(text)
        if m:
            return _confirm_response(tool_name, f"Destructive/privileged text pattern detected: '{m.group(0)}'")

    elif tool_name == "launch_isolated_app":
        cmd = str(args.get("command", ""))
        m = _DESTRUCTIVE_SHELL_RE.search(cmd)
        if m:
            return _confirm_response(tool_name, f"Destructive/privileged command pattern detected: '{m.group(0)}'")

    elif tool_name == "click_text":
        query = str(args.get("query", ""))
        q_low = query.lower()
        for kw in _HIGH_RISK_CLICK_KEYWORDS:
            if kw in q_low:
                return _confirm_response(tool_name, f"High-risk UI target keyword '{kw}' in query '{query}'")

    if effective_mode == "strict" and tool_name in _STRICT_ONLY_TOOLS:
        return _confirm_response(tool_name, f"Strict HITL mode requires confirmation for '{tool_name}'")

    return {"needs_user_confirmation": False}


def _redact_args(args: Dict[str, Any]) -> Dict[str, Any]:
    redacted: Dict[str, Any] = {}
    for k, v in args.items():
        k_low = str(k).lower()
        if any(s in k_low for s in _SENSITIVE_ARG_KEYS):
            redacted[k] = "***REDACTED***"
        else:
            redacted[k] = v
    return redacted


def _keyframe_extension(image_mime: Optional[str], raw_bytes: bytes) -> str:
    """Resolve keyframe file extension from MIME type with magic-byte fallback."""
    mime = (image_mime or "").strip().lower()
    if mime in ("image/jpeg", "image/jpg"):
        return ".jpg"
    if mime == "image/webp":
        return ".webp"
    if mime == "image/png":
        return ".png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if raw_bytes.startswith(b"RIFF") and raw_bytes[8:12] == b"WEBP":
        return ".webp"
    return ".png"


class AuditLogger:
    """Thread-safe JSONL + optional keyframe audit logger."""

    def __init__(
        self,
        log_path: Optional[str] = None,
        save_keyframes: Optional[bool] = None,
    ):
        self._explicit_log_path = log_path
        self._explicit_keyframes = save_keyframes
        self._lock = threading.Lock()
        self._seq = 0

    def _resolve_log_path(self) -> Optional[str]:
        path = self._explicit_log_path if self._explicit_log_path is not None else os.environ.get("DCU_AUDIT_LOG")
        return path.strip() if path and path.strip() else None

    def _resolve_keyframes(self) -> bool:
        if self._explicit_keyframes is not None:
            return bool(self._explicit_keyframes)
        return os.environ.get("DCU_AUDIT_KEYFRAMES", "") == "1"

    def record(
        self,
        tool_name: str,
        args: Dict[str, Any],
        *,
        is_error: bool = False,
        duration_ms: float = 0.0,
        needs_confirmation: bool = False,
        result_summary: str = "",
        image_b64: Optional[str] = None,
        image_mime: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Append one audit record to the JSONL file (no-op if no log path configured)."""
        log_path = self._resolve_log_path()
        if not log_path:
            return None

        with self._lock:
            self._seq += 1
            seq = self._seq
            keyframe_path: Optional[str] = None
            if image_b64 and self._resolve_keyframes():
                kf_dir = os.path.join(os.path.dirname(os.path.abspath(log_path)), "keyframes")
                os.makedirs(kf_dir, exist_ok=True)
                safe_tool = re.sub(r"[^a-zA-Z0-9_-]+", "_", tool_name)
                try:
                    raw_bytes = base64.b64decode(image_b64)
                    ext = _keyframe_extension(image_mime, raw_bytes)
                    keyframe_path = os.path.join(kf_dir, f"{seq:05d}_{safe_tool}{ext}")
                    with open(keyframe_path, "wb") as kf:
                        kf.write(raw_bytes)
                except Exception:
                    keyframe_path = None

            entry: Dict[str, Any] = {
                "seq": seq,
                "timestamp": round(time.time(), 3),
                "tool": tool_name,
                "args": _redact_args(args),
                "is_error": bool(is_error),
                "needs_confirmation": bool(needs_confirmation),
                "duration_ms": round(float(duration_ms), 2),
                "result_summary": result_summary[:240],
            }
            if keyframe_path:
                entry["keyframe_path"] = keyframe_path

            parent = os.path.dirname(os.path.abspath(log_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return entry


def load_audit_log(log_path: str) -> List[Dict[str, Any]]:
    """Read a JSONL audit log file back into a list of event dicts."""
    if not os.path.exists(log_path):
        return []
    entries: List[Dict[str, Any]] = []
    with open(log_path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s:
                entries.append(json.loads(s))
    return entries
