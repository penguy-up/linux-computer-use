"""HITL sensitive-action guard and JSONL + keyframe audit logger."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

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

_HIGH_RISK_CLICK_CJK_KEYWORDS = (
    "支付",
    "付款",
    "确认支付",
    "删除",
    "永久删除",
    "注销",
)
_HIGH_RISK_CLICK_ASCII_RE = re.compile(r"\b(pay|purchase|checkout|delete)\b", re.IGNORECASE)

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
    "click_element",
    "close_window",
    "stop_isolated_app",
    "stop_isolated_desktop",
    "batch_actions",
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


class _ConfirmationTokenStore:
    """Thread-safe one-time confirmation token store bound to tool name + args fingerprint."""

    def __init__(self, ttl_s: float = 300.0):
        self._ttl_s = ttl_s
        self._lock = threading.Lock()
        self._tokens: Dict[str, Tuple[str, float]] = {}

    @staticmethod
    def _fingerprint(tool_name: str, args: Dict[str, Any]) -> str:
        clean_args = {
            k: v for k, v in (args or {}).items()
            if k not in ("confirmed", "confirmation_token")
        }
        payload = json.dumps({"tool": tool_name, "args": clean_args}, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _prune_locked(self, now: float) -> None:
        expired = [tok for tok, (_fp, exp) in self._tokens.items() if exp <= now]
        for tok in expired:
            self._tokens.pop(tok, None)

    def issue(self, tool_name: str, args: Dict[str, Any]) -> str:
        now = time.monotonic()
        fp = self._fingerprint(tool_name, args)
        token = secrets.token_urlsafe(16)
        with self._lock:
            self._prune_locked(now)
            self._tokens[token] = (fp, now + self._ttl_s)
        return token

    def consume(self, token: str, tool_name: str, args: Dict[str, Any]) -> bool:
        now = time.monotonic()
        fp = self._fingerprint(tool_name, args)
        with self._lock:
            self._prune_locked(now)
            rec = self._tokens.get(token)
            if rec is None:
                return False
            expected_fp, exp = rec
            if exp <= now or expected_fp != fp:
                return False
            self._tokens.pop(token, None)
            return True

    def clear(self) -> None:
        with self._lock:
            self._tokens.clear()


_token_store = _ConfirmationTokenStore()


def clear_confirmation_tokens() -> None:
    """Clear all pending one-time HITL confirmation tokens."""
    _token_store.clear()


def _confirm_response(tool_name: str, reason: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    token = _token_store.issue(tool_name, args or {})
    return {
        "needs_user_confirmation": True,
        "risk_level": "high",
        "tool": tool_name,
        "reason": reason,
        "confirmation_token": token,
        "suggested_action": (
            "Ask the user for confirmation, then re-invoke with confirmation_token "
            "(or confirmed=true when DCU_HITL_REQUIRE_TOKEN is not 1)."
        ),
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

    tok = args.get("confirmation_token")
    if tok:
        if _token_store.consume(str(tok), tool_name, args):
            return {"needs_user_confirmation": False}
        return _confirm_response(tool_name, "Invalid, expired, or already-used confirmation_token", args)

    if bool(args.get("confirmed", False)):
        if os.environ.get("DCU_HITL_REQUIRE_TOKEN", "") == "1":
            return _confirm_response(
                tool_name,
                "DCU_HITL_REQUIRE_TOKEN=1 requires a server-issued confirmation_token",
                args,
            )
        return {"needs_user_confirmation": False}

    if tool_name == "press_key":
        norm = _normalize_combo(args.get("key_combo", ""))
        if norm in _HIGH_RISK_KEY_COMBOS:
            return _confirm_response(tool_name, f"High-risk key combination: {norm}", args)

    elif tool_name in ("type_text", "set_accessibility_text"):
        text = str(args.get("text", ""))
        m = _DESTRUCTIVE_SHELL_RE.search(text)
        if m:
            return _confirm_response(tool_name, f"Destructive/privileged text pattern detected: '{m.group(0)}'", args)

    elif tool_name == "launch_isolated_app":
        cmd = str(args.get("command", ""))
        m = _DESTRUCTIVE_SHELL_RE.search(cmd)
        if m:
            return _confirm_response(tool_name, f"Destructive/privileged command pattern detected: '{m.group(0)}'", args)

    elif tool_name in ("click_text", "click_element"):
        query = str(args.get("query", ""))
        q_low = query.lower()
        for kw in _HIGH_RISK_CLICK_CJK_KEYWORDS:
            if kw in q_low:
                return _confirm_response(tool_name, f"High-risk UI target keyword '{kw}' in query '{query}'", args)
        m = _HIGH_RISK_CLICK_ASCII_RE.search(query)
        if m:
            return _confirm_response(tool_name, f"High-risk UI target keyword '{m.group(1)}' in query '{query}'", args)

    if tool_name == "batch_actions":
        actions = args.get("actions") or []
        if isinstance(actions, list):
            for idx, step in enumerate(actions):
                if not isinstance(step, dict):
                    continue
                step_tool = str(step.get("tool", ""))
                if step_tool == "batch_actions":
                    continue
                raw_step_args = step.get("arguments")
                step_args = (
                    {k: v for k, v in raw_step_args.items() if k not in ("confirmed", "confirmation_token")}
                    if isinstance(raw_step_args, dict)
                    else {}
                )
                step_risk = evaluate_action_risk(step_tool, step_args, mode=effective_mode)
                if step_risk.get("needs_user_confirmation"):
                    return _confirm_response(
                        "batch_actions",
                        f"Step {idx} ({step_tool}): {step_risk.get('reason', '')}",
                        args,
                    )

    if effective_mode == "strict" and tool_name in _STRICT_ONLY_TOOLS:
        return _confirm_response(tool_name, f"Strict HITL mode requires confirmation for '{tool_name}'", args)

    return {"needs_user_confirmation": False}


def _redact_args(args: Dict[str, Any], tool_name: str = "", redact_text: bool = False) -> Dict[str, Any]:
    redacted: Dict[str, Any] = {}
    for k, v in args.items():
        k_low = str(k).lower()
        if any(s in k_low for s in _SENSITIVE_ARG_KEYS):
            redacted[k] = "***REDACTED***"
        elif redact_text and tool_name in ("type_text", "set_accessibility_text", "set_clipboard") and k_low == "text":
            redacted[k] = f"***REDACTED_TEXT(len={len(str(v))})***"
        elif tool_name == "batch_actions" and k_low == "actions" and isinstance(v, list):
            redacted_actions: List[Any] = []
            for item in v:
                if isinstance(item, dict):
                    new_item = dict(item)
                    if isinstance(item.get("arguments"), dict):
                        new_item["arguments"] = _redact_args(
                            item["arguments"],
                            tool_name=str(item.get("tool", "")),
                            redact_text=redact_text,
                        )
                    redacted_actions.append(new_item)
                else:
                    redacted_actions.append(item)
            redacted[k] = redacted_actions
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
        redact_text: Optional[bool] = None,
    ):
        self._explicit_log_path = log_path
        self._explicit_keyframes = save_keyframes
        self._explicit_redact_text = redact_text
        self._lock = threading.Lock()
        self._seq = 0

    def _resolve_log_path(self) -> Optional[str]:
        path = self._explicit_log_path if self._explicit_log_path is not None else os.environ.get("DCU_AUDIT_LOG")
        return path.strip() if path and path.strip() else None

    def _resolve_keyframes(self) -> bool:
        if self._explicit_keyframes is not None:
            return bool(self._explicit_keyframes)
        return os.environ.get("DCU_AUDIT_KEYFRAMES", "") == "1"

    def _resolve_redact_text(self) -> bool:
        if self._explicit_redact_text is not None:
            return bool(self._explicit_redact_text)
        return os.environ.get("DCU_AUDIT_REDACT_TEXT", "") == "1"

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
                "args": _redact_args(args, tool_name=tool_name, redact_text=self._resolve_redact_text()),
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


def _mime_for_path(path: str) -> str:
    low = path.lower()
    if low.endswith(".jpg") or low.endswith(".jpeg"):
        return "image/jpeg"
    if low.endswith(".webp"):
        return "image/webp"
    return "image/png"


def export_audit_html(
    log_path: str,
    output_html: Optional[str] = None,
    embed_images: bool = True,
) -> str:
    """Export a JSONL audit log (and optional keyframes) to a self-contained HTML replay report."""
    entries = load_audit_log(log_path)
    out_path = output_html or f"{log_path}.html"

    total = len(entries)
    errors = sum(1 for e in entries if e.get("is_error"))
    confirms = sum(1 for e in entries if e.get("needs_confirmation"))
    total_ms = round(sum(float(e.get("duration_ms", 0.0)) for e in entries), 2)

    cards: List[str] = []
    for e in entries:
        seq = html.escape(str(e.get("seq", "")))
        tool = html.escape(str(e.get("tool", "")))
        ts = html.escape(str(e.get("timestamp", "")))
        dur = html.escape(str(e.get("duration_ms", 0.0)))
        args_json = html.escape(json.dumps(e.get("args", {}), ensure_ascii=False, indent=2))
        summary = html.escape(str(e.get("result_summary", "")))

        if e.get("is_error"):
            badge_cls, badge_txt = "badge-err", "ERROR"
        elif e.get("needs_confirmation"):
            badge_cls, badge_txt = "badge-hitl", "HITL"
        else:
            badge_cls, badge_txt = "badge-ok", "OK"

        img_html = ""
        kf_path = e.get("keyframe_path")
        if kf_path and os.path.exists(str(kf_path)):
            kf_str = str(kf_path)
            if embed_images:
                with open(kf_str, "rb") as kf:
                    b64 = base64.b64encode(kf.read()).decode("ascii")
                mime = _mime_for_path(kf_str)
                src = f"data:{mime};base64,{b64}"
            else:
                src = html.escape(os.path.relpath(kf_str, os.path.dirname(os.path.abspath(out_path))))
            img_html = f'<div class="kf"><img src="{src}" alt="Keyframe #{seq}"/></div>'

        cards.append(
            f'<div class="card">'
            f'<div class="hdr"><span class="seq">#{seq}</span> '
            f'<span class="tool">{tool}</span> '
            f'<span class="badge {badge_cls}">{badge_txt}</span> '
            f'<span class="meta">ts={ts} | {dur} ms</span></div>'
            f'<pre class="args">{args_json}</pre>'
            + (f'<div class="summary">{summary}</div>' if summary else "")
            + img_html
            + "</div>"
        )

    doc = (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\"/>\n"
        f"<title>DCU Audit Replay — {html.escape(os.path.basename(log_path))}</title>\n"
        "<style>"
        "body{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;margin:24px;}"
        ".stats{display:flex;gap:16px;margin-bottom:20px;flex-wrap:wrap;}"
        ".stat{background:#1e293b;padding:10px 16px;border-radius:8px;font-size:14px;}"
        ".card{background:#1e293b;border:1px solid #334155;border-radius:10px;padding:14px;margin-bottom:14px;}"
        ".hdr{display:flex;align-items:center;gap:10px;margin-bottom:8px;flex-wrap:wrap;}"
        ".seq{color:#94a3b8;font-weight:600;}.tool{font-weight:700;color:#38bdf8;}"
        ".badge{padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;}"
        ".badge-ok{background:#065f46;color:#6ee7b7;}.badge-hitl{background:#78350f;color:#fcd34d;}"
        ".badge-err{background:#7f1d1d;color:#fca5a5;}.meta{color:#94a3b8;font-size:12px;margin-left:auto;}"
        ".args{background:#0f172a;padding:10px;border-radius:6px;overflow-x:auto;font-size:12px;}"
        ".summary{margin-top:8px;font-size:13px;color:#cbd5e1;white-space:pre-wrap;}"
        ".kf img{margin-top:10px;max-width:100%;border-radius:6px;border:1px solid #475569;}"
        "</style>\n</head>\n<body>\n"
        f"<h1>Deepin Computer Use Audit Replay</h1>\n"
        f'<div class="stats">'
        f'<div class="stat">Events: <strong>{total}</strong></div>'
        f'<div class="stat">HITL Gates: <strong>{confirms}</strong></div>'
        f'<div class="stat">Errors: <strong>{errors}</strong></div>'
        f'<div class="stat">Total Duration: <strong>{total_ms} ms</strong></div>'
        f"</div>\n"
        + "\n".join(cards)
        + "\n</body>\n</html>\n"
    )

    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)
    return out_path
