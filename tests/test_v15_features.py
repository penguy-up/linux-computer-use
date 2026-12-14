"""Tests for v1.5.0 features: clipboard MCP tools, smart sync primitives, and batch_actions."""

from __future__ import annotations

import asyncio
import base64
import io
import json

import pytest
from PIL import Image, ImageDraw

from deepin_computer_use.safety import clear_confirmation_tokens, load_audit_log
from deepin_computer_use.server import MCPServer


def _png_b64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_clipboard_mcp_tools_and_cua_adapter(monkeypatch):
    state = {"text": "initial"}

    monkeypatch.setattr(
        "deepin_computer_use.server.get_clipboard",
        lambda socket_path=None: state["text"],
    )

    def fake_copy(text: str, socket_path: str | None = None) -> bool:
        state["text"] = text
        return True

    monkeypatch.setattr("deepin_computer_use.server.copy_to_clipboard", fake_copy)
    monkeypatch.setattr("deepin_computer_use.adapters.cua_backend.get_clipboard", lambda socket_path=None: state["text"])
    monkeypatch.setattr("deepin_computer_use.adapters.cua_backend.copy_to_clipboard", fake_copy)

    server = MCPServer()

    r_set = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "set_clipboard", "arguments": {"text": "hello deepin"}},
        })
    )
    assert not r_set["result"]["isError"]
    assert json.loads(r_set["result"]["content"][0]["text"]) == {"success": True, "length": 12}

    r_get = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "get_clipboard", "arguments": {}},
        })
    )
    assert not r_get["result"]["isError"]
    assert json.loads(r_get["result"]["content"][0]["text"]) == {"text": "hello deepin", "has_text": True}

    from deepin_computer_use.adapters.cua_backend import DeepinCuaInterface

    iface = DeepinCuaInterface()
    assert asyncio.run(iface.get_clipboard()) == "hello deepin"
    asyncio.run(iface.set_clipboard("from cua"))
    assert asyncio.run(iface.get_clipboard()) == "from cua"


def test_clipboard_audit_redaction(monkeypatch, tmp_path):
    audit_path = tmp_path / "audit.jsonl"
    monkeypatch.setenv("DCU_AUDIT_LOG", str(audit_path))
    monkeypatch.setenv("DCU_AUDIT_REDACT_TEXT", "1")
    monkeypatch.setattr("deepin_computer_use.server.copy_to_clipboard", lambda text, socket_path=None: True)

    server = MCPServer()
    res = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "set_clipboard", "arguments": {"text": "top-secret-value"}},
        })
    )
    assert not res["result"]["isError"]
    entries = load_audit_log(str(audit_path))
    assert len(entries) == 1
    assert entries[0]["args"]["text"] == "***REDACTED_TEXT(len=16)***"


def test_wait_for_window_match_timeout_and_socket_forwarding(monkeypatch):
    from deepin_computer_use.windowing.treeland import wait_for_window

    calls = []

    def fake_list_windows(socket_path=None):
        calls.append(socket_path)
        if len(calls) < 2:
            return [{"app_id": "dde-dock", "title": "Dock"}]
        return [
            {"app_id": "dde-dock", "title": "Dock"},
            {"app_id": "org.deepin.calculator", "title": "Calculator", "identifier": "win-42"},
        ]

    monkeypatch.setattr("deepin_computer_use.windowing.treeland.list_windows", fake_list_windows)
    monkeypatch.setattr("deepin_computer_use.windowing.treeland.time.sleep", lambda _s: None)

    hit = wait_for_window("calculator", timeout_ms=2000, poll_interval_ms=50, socket_path="/tmp/wl-iso")
    assert hit["found"] is True
    assert hit["window"]["identifier"] == "win-42"
    assert calls == ["/tmp/wl-iso", "/tmp/wl-iso"]

    monkeypatch.setattr("deepin_computer_use.windowing.treeland.list_windows", lambda socket_path=None: [])
    miss = wait_for_window("nonexistent", timeout_ms=60, poll_interval_ms=50)
    assert miss["found"] is False
    assert miss["window"] is None


def test_wait_for_window_mcp_handler(monkeypatch):
    monkeypatch.setattr(
        "deepin_computer_use.server.wait_for_window",
        lambda query, timeout_ms=10000, poll_interval_ms=250, socket_path=None: {
            "found": True,
            "query": query,
            "elapsed_ms": 12,
            "window": {"app_id": "gedit", "title": "Notes"},
        },
    )
    server = MCPServer()
    res = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "wait_for_window", "arguments": {"query": "Notes"}},
        })
    )
    assert not res["result"]["isError"]
    payload = json.loads(res["result"]["content"][0]["text"])
    assert payload["found"] is True
    assert payload["window"]["app_id"] == "gedit"


def test_wait_for_screen_change_static_and_settle(monkeypatch):
    from deepin_computer_use.screenshot import wait_for_screen_change

    img_a = Image.new("RGB", (160, 100), "white")
    img_b = Image.new("RGB", (160, 100), "white")
    draw = ImageDraw.Draw(img_b)
    draw.rectangle([10, 10, 140, 80], fill="black")
    draw.line([0, 0, 159, 99], fill="red", width=6)

    b64_a = _png_b64(img_a)
    b64_b = _png_b64(img_b)

    monkeypatch.setattr("deepin_computer_use.screenshot.time.sleep", lambda _s: None)

    # Static frames -> timeout
    monkeypatch.setattr(
        "deepin_computer_use.screenshot.capture_screenshot",
        lambda **kw: {"base64_data": b64_a, "mime_type": "image/png"},
    )
    t_now = [0.0]

    def fake_mono_static():
        t_now[0] += 0.05
        return t_now[0]

    monkeypatch.setattr("deepin_computer_use.screenshot.time.monotonic", fake_mono_static)
    res_static = wait_for_screen_change(timeout_ms=150, poll_interval_ms=50, min_distance=4)
    assert res_static["changed"] is False
    assert res_static["settled"] is False
    assert res_static["distance"] == 0

    # Change + settle_ms
    frames = [b64_a, b64_b, b64_b, b64_b]
    idx = [0]

    def fake_capture_seq(**kw):
        pos = min(idx[0], len(frames) - 1)
        idx[0] += 1
        return {"base64_data": frames[pos], "mime_type": "image/png"}

    t_seq = [0.0]

    def fake_mono_seq():
        t_seq[0] += 0.1
        return t_seq[0]

    monkeypatch.setattr("deepin_computer_use.screenshot.capture_screenshot", fake_capture_seq)
    monkeypatch.setattr("deepin_computer_use.screenshot.time.monotonic", fake_mono_seq)
    res_settle = wait_for_screen_change(timeout_ms=2000, poll_interval_ms=50, min_distance=4, settle_ms=150)
    assert res_settle["changed"] is True
    assert res_settle["settled"] is True
    assert res_settle["distance"] >= 4
    assert res_settle["frames_checked"] >= 3


def test_wait_for_screen_change_mcp_handler(monkeypatch):
    monkeypatch.setattr(
        "deepin_computer_use.server.wait_for_screen_change",
        lambda *a, **kw: {"changed": True, "settled": True, "distance": 18, "elapsed_ms": 55, "frames_checked": 2},
    )
    server = MCPServer()
    res = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "wait_for_screen_change", "arguments": {"timeout_ms": 1000}},
        })
    )
    assert not res["result"]["isError"]
    payload = json.loads(res["result"]["content"][0]["text"])
    assert payload["changed"] is True
    assert payload["distance"] == 18


def test_batch_actions_execution_inheritance_and_stop_on_error(monkeypatch):
    seen = []

    monkeypatch.setattr("deepin_computer_use.server.resolve_desktop_socket", lambda did: f"/tmp/{did}.sock")
    monkeypatch.setattr(
        "deepin_computer_use.server.mouse_click",
        lambda x, y, button="left", count=1, restore_cursor=False, socket_path=None: seen.append(
            ("click", x, y, socket_path)
        ),
    )
    monkeypatch.setattr(
        "deepin_computer_use.server.type_text",
        lambda text, delay_ms=10, method="auto", app_name=None, element=None, restore_focus=False, socket_path=None: (
            seen.append(("type", text, socket_path)) or (text != "FAIL")
        ),
    )
    monkeypatch.setattr(
        "deepin_computer_use.server.press_key",
        lambda combo, restore_focus=False, socket_path=None: seen.append(("key", combo, socket_path)) or True,
    )

    server = MCPServer()
    res = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "batch_actions",
                "arguments": {
                    "desktop_id": "iso-1",
                    "default_delay_ms": 0,
                    "actions": [
                        {"tool": "mouse_click", "arguments": {"x": 10, "y": 20}},
                        {"tool": "type_text", "arguments": {"text": "hello"}},
                        {"tool": "press_key", "arguments": {"key_combo": "Return"}},
                    ],
                },
            },
        })
    )
    assert not res["result"]["isError"]
    payload = json.loads(res["result"]["content"][0]["text"])
    assert payload["total"] == 3
    assert payload["completed"] == 3
    assert payload["any_error"] is False
    assert seen == [
        ("click", 10, 20, "/tmp/iso-1.sock"),
        ("type", "hello", "/tmp/iso-1.sock"),
        ("key", "Return", "/tmp/iso-1.sock"),
    ]

    # stop_on_error=True stops after failing step
    seen.clear()
    res_stop = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "batch_actions",
                "arguments": {
                    "default_delay_ms": 0,
                    "stop_on_error": True,
                    "actions": [
                        {"tool": "type_text", "arguments": {"text": "FAIL"}},
                        {"tool": "press_key", "arguments": {"key_combo": "Return"}},
                    ],
                },
            },
        })
    )
    assert res_stop["result"]["isError"] is True
    p_stop = json.loads(res_stop["result"]["content"][0]["text"])
    assert p_stop["completed"] == 1
    assert p_stop["any_error"] is True

    # stop_on_error=False continues past failing step
    res_cont = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "batch_actions",
                "arguments": {
                    "default_delay_ms": 0,
                    "stop_on_error": False,
                    "actions": [
                        {"tool": "type_text", "arguments": {"text": "FAIL"}},
                        {"tool": "press_key", "arguments": {"key_combo": "Return"}},
                    ],
                },
            },
        })
    )
    assert res_cont["result"]["isError"] is True
    p_cont = json.loads(res_cont["result"]["content"][0]["text"])
    assert p_cont["completed"] == 2
    assert p_cont["results"][0]["isError"] is True
    assert p_cont["results"][1]["isError"] is False


def test_batch_actions_validation_hitl_and_audit_redaction(monkeypatch, tmp_path):
    clear_confirmation_tokens()
    audit_path = tmp_path / "batch_audit.jsonl"
    monkeypatch.setenv("DCU_AUDIT_LOG", str(audit_path))
    monkeypatch.setenv("DCU_AUDIT_REDACT_TEXT", "1")
    monkeypatch.setenv("DCU_HITL_MODE", "confirm")
    monkeypatch.setenv("DCU_HITL_REQUIRE_TOKEN", "1")
    monkeypatch.setattr("deepin_computer_use.server.press_key", lambda *a, **kw: True)
    monkeypatch.setattr("deepin_computer_use.server.type_text", lambda *a, **kw: True)

    server = MCPServer()

    # Nested batch_actions rejected
    r_nested = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "batch_actions",
                "arguments": {"actions": [{"tool": "batch_actions", "arguments": {}}]},
            },
        })
    )
    assert r_nested["result"]["isError"] is True
    assert "Nested" in r_nested["result"]["content"][0]["text"]

    # Disabled tool group rejected
    monkeypatch.setenv("DCU_TOOL_GROUPS", "input")
    server_filtered = MCPServer()
    r_disabled = asyncio.run(
        server_filtered.handle_request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "batch_actions",
                "arguments": {"actions": [{"tool": "screenshot", "arguments": {}}]},
            },
        })
    )
    assert r_disabled["result"]["isError"] is True
    assert "Unknown or disabled tool" in r_disabled["result"]["content"][0]["text"]
    monkeypatch.delenv("DCU_TOOL_GROUPS", raising=False)

    # Pre-flight HITL blocks batch containing high-risk step before any step runs
    batch_args = {
        "default_delay_ms": 0,
        "actions": [
            {"tool": "type_text", "arguments": {"text": "my-secret-pw"}},
            {"tool": "press_key", "arguments": {"key_combo": "Alt+F4"}},
        ],
    }
    r_hitl = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "batch_actions", "arguments": batch_args},
        })
    )
    hitl_payload = json.loads(r_hitl["result"]["content"][0]["text"])
    assert hitl_payload["needs_user_confirmation"] is True
    assert "Step 1 (press_key)" in hitl_payload["reason"]
    tok = hitl_payload["confirmation_token"]

    # Replay with server-issued confirmation_token succeeds and redacts nested text in audit log
    r_ok = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "batch_actions",
                "arguments": {**batch_args, "confirmation_token": tok},
            },
        })
    )
    assert not r_ok["result"]["isError"]

    entries = load_audit_log(str(audit_path))
    executed_entry = [e for e in entries if not e.get("needs_confirmation") and not e.get("is_error")][-1]
    assert executed_entry["args"]["actions"][0]["arguments"]["text"] == "***REDACTED_TEXT(len=12)***"


def test_wait_for_screen_change_preserves_screenshot_mapping(monkeypatch):
    import deepin_computer_use.screenshot as sc

    original_mapping = {
        "scale_x": 1.5,
        "scale_y": 1.5,
        "offset_x": 100,
        "offset_y": 200,
        "display_scale": 1.5,
    }
    monkeypatch.setattr(sc, "_last_screenshot_mapping", dict(original_mapping))

    img = Image.new("RGB", (160, 100), "white")
    b64 = _png_b64(img)

    def fake_capture(**kw):
        sc._last_screenshot_mapping = {
            "scale_x": 3.0,
            "scale_y": 3.0,
            "offset_x": 0,
            "offset_y": 0,
            "display_scale": 1.0,
        }
        return {"base64_data": b64, "mime_type": "image/png"}

    monkeypatch.setattr(sc, "capture_screenshot", fake_capture)
    monkeypatch.setattr(sc.time, "sleep", lambda _s: None)

    res = sc.wait_for_screen_change(timeout_ms=0, poll_interval_ms=50)
    assert res["changed"] is False
    assert sc._last_screenshot_mapping == original_mapping


def test_batch_actions_catches_step_exceptions_and_no_hitl_recursion(monkeypatch):
    from deepin_computer_use.safety import evaluate_action_risk

    # Self-referential / deeply nested batch_actions must not recurse in evaluate_action_risk
    risk = evaluate_action_risk(
        "batch_actions",
        {"actions": [{"tool": "batch_actions", "arguments": {"actions": [{"tool": "press_key", "arguments": {"key_combo": "Alt+F4"}}]}}]},
        mode="confirm",
    )
    assert risk["needs_user_confirmation"] is False

    # Step exception is caught and honors stop_on_error
    def fake_click(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr("deepin_computer_use.server.mouse_click", fake_click)
    monkeypatch.setattr("deepin_computer_use.server.press_key", lambda *a, **kw: True)

    server = MCPServer()
    r_stop = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "batch_actions",
                "arguments": {
                    "default_delay_ms": 0,
                    "stop_on_error": True,
                    "actions": [
                        {"tool": "mouse_click", "arguments": {"x": 10, "y": 10}},
                        {"tool": "press_key", "arguments": {"key_combo": "Return"}},
                    ],
                },
            },
        })
    )
    assert r_stop["result"]["isError"] is True
    p_stop = json.loads(r_stop["result"]["content"][0]["text"])
    assert p_stop["completed"] == 1
    assert "boom" in p_stop["results"][0]["summary"]

    r_cont = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "batch_actions",
                "arguments": {
                    "default_delay_ms": 0,
                    "stop_on_error": False,
                    "actions": [
                        {"tool": "mouse_click", "arguments": {"x": 10, "y": 10}},
                        {"tool": "press_key", "arguments": {"key_combo": "Return"}},
                    ],
                },
            },
        })
    )
    assert r_cont["result"]["isError"] is True
    p_cont = json.loads(r_cont["result"]["content"][0]["text"])
    assert p_cont["completed"] == 2
    assert p_cont["results"][0]["isError"] is True
    assert p_cont["results"][1]["isError"] is False
