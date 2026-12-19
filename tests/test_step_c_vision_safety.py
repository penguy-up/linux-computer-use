"""Tests for Step C: Perceptual dHash OCR cache, HITL guard, and JSONL audit logger."""

from __future__ import annotations

import asyncio
import base64
import json

from PIL import Image, ImageDraw

from deepin_computer_use.safety import AuditLogger, evaluate_action_risk, load_audit_log
from deepin_computer_use.server import MCPServer
from deepin_computer_use.vision import clear_ocr_cache, compute_frame_dhash, extract_text_boxes, hamming_distance


def test_ocr_perceptual_dhash_cache_hits_on_cursor_blink(monkeypatch):
    clear_ocr_cache()
    calls = []

    def fake_engine(arr, use_cls=False):
        calls.append(arr.shape)
        return [[[[10, 10], [110, 10], [110, 30], [10, 30]], "Hello", 0.99]], [0.01]

    monkeypatch.setattr("deepin_computer_use.vision.ocr._get_ocr_engine", lambda: fake_engine)

    # Frame 1: white canvas with dark header bar
    img1 = Image.new("RGB", (640, 480), "white")
    d1 = ImageDraw.Draw(img1)
    d1.rectangle([0, 0, 640, 40], fill="navy")

    # Frame 2: identical except tiny 2x14 blinking cursor in text area
    img2 = img1.copy()
    d2 = ImageDraw.Draw(img2)
    d2.rectangle([300, 200, 302, 214], fill="black")

    assert hamming_distance(compute_frame_dhash(img1), compute_frame_dhash(img2)) <= 2

    b1 = extract_text_boxes(img1, perceptual_threshold=2)
    b2 = extract_text_boxes(img2, perceptual_threshold=2)
    assert len(calls) == 1
    assert b1 == b2

    # With perceptual_threshold=0, exact hash misses and engine is called again
    b3 = extract_text_boxes(img2, perceptual_threshold=0)
    assert len(calls) == 2
    assert b3 == b1

    # Completely different image (vertical split + blocks) misses perceptual cache
    img3 = Image.new("RGB", (640, 480), "black")
    d3 = ImageDraw.Draw(img3)
    d3.rectangle([0, 0, 320, 480], fill="white")
    d3.rectangle([100, 100, 500, 300], fill="gray")
    extract_text_boxes(img3, perceptual_threshold=2)
    assert len(calls) == 3


def test_hitl_evaluate_action_risk_modes():
    # Default 'off' mode allows everything
    assert evaluate_action_risk("press_key", {"key_combo": "Alt+F4"}, mode="off")["needs_user_confirmation"] is False

    # 'confirm' mode catches destructive actions
    r1 = evaluate_action_risk("press_key", {"key_combo": "Alt+F4"}, mode="confirm")
    assert r1["needs_user_confirmation"] is True
    assert r1["risk_level"] == "high"

    r2 = evaluate_action_risk("type_text", {"text": "sudo rm -rf /tmp/foo"}, mode="confirm")
    assert r2["needs_user_confirmation"] is True

    r3 = evaluate_action_risk("click_text", {"query": "确认支付"}, mode="confirm")
    assert r3["needs_user_confirmation"] is True

    # confirmed=True bypasses
    assert evaluate_action_risk("click_text", {"query": "确认支付", "confirmed": True}, mode="confirm")["needs_user_confirmation"] is False

    # close_window allowed in 'confirm', blocked in 'strict'
    assert evaluate_action_risk("close_window", {"target": "calc"}, mode="confirm")["needs_user_confirmation"] is False
    assert evaluate_action_risk("close_window", {"target": "calc"}, mode="strict")["needs_user_confirmation"] is True


def test_mcp_server_hitl_and_audit_log(monkeypatch, tmp_path):
    log_file = tmp_path / "audit.jsonl"
    monkeypatch.setenv("DCU_HITL_MODE", "confirm")
    monkeypatch.setenv("DCU_AUDIT_LOG", str(log_file))
    monkeypatch.setenv("DCU_AUDIT_KEYFRAMES", "1")

    pressed = []
    monkeypatch.setattr("deepin_computer_use.server.press_key", lambda combo, *a, **kw: pressed.append(combo) or True)
    monkeypatch.setattr(
        "deepin_computer_use.server.capture_screenshot",
        lambda **kw: {
            "base64_data": base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii"),
            "mime_type": "image/png",
            "width": 100,
            "height": 100,
        },
    )

    server = MCPServer()

    # 1. Blocked by HITL without confirmed=True
    r1 = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "press_key", "arguments": {"key_combo": "Alt+F4"}},
        })
    )
    assert not r1["result"]["isError"]
    payload1 = json.loads(r1["result"]["content"][0]["text"])
    assert payload1["needs_user_confirmation"] is True
    assert pressed == []

    # 2. Allowed when confirmed=True
    r2 = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "press_key", "arguments": {"key_combo": "Alt+F4", "confirmed": True}},
        })
    )
    assert not r2["result"]["isError"]
    assert pressed == ["Alt+F4"]

    # 3. Screenshot saves keyframe PNG and redacts sensitive args
    r3 = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "screenshot", "arguments": {"api_token": "secret-123"}},
        })
    )
    assert not r3["result"]["isError"]

    entries = load_audit_log(str(log_file))
    assert len(entries) == 3
    assert entries[0]["needs_confirmation"] is True
    assert entries[1]["needs_confirmation"] is False
    assert entries[2]["args"]["api_token"] == "***REDACTED***"
    assert "keyframe_path" in entries[2]
    assert (tmp_path / "keyframes" / "00003_screenshot.png").exists()


def test_normalized_coords_and_lightweight_return_screenshot(monkeypatch):
    monkeypatch.setenv("DCU_HITL_MODE", "off")
    clicks = []
    shots = []

    monkeypatch.setattr(
        "deepin_computer_use.server.get_screen_size",
        lambda socket_path=None: (1706, 1066) if socket_path is None else (1280, 720),
    )
    monkeypatch.setattr(
        "deepin_computer_use.server.mouse_click",
        lambda x, y, btn, cnt, rc, **kw: clicks.append((x, y, kw.get("socket_path"))) or True,
    )
    monkeypatch.setattr(
        "deepin_computer_use.server.capture_screenshot",
        lambda **kw: (
            shots.append(kw)
            or {
                "base64_data": base64.b64encode(b"\xff\xd8\xff").decode("ascii"),
                "mime_type": "image/jpeg",
                "width": 1280,
                "height": 800,
            }
        ),
    )

    server = MCPServer()

    # Normalized (500, 500) on 1706x1066 -> (853, 533)
    resp = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "mouse_click",
                "arguments": {
                    "x": 500,
                    "y": 500,
                    "coordinate_space": "normalized",
                    "wait_ms": 0,
                    "return_screenshot": True,
                },
            },
        })
    )
    assert not resp["result"]["isError"]
    assert clicks[0] == (853, 533, None)
    assert shots[0]["max_width"] == 1280
    assert shots[0]["max_height"] == 800
    assert shots[0]["output_format"] == "jpeg"
    assert shots[0]["quality"] == 75

    # Clamped normalized (1500, -10) on isolated 1280x720 -> (1280, 0)
    resp_iso = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "mouse_click",
                "arguments": {
                    "x": 1500,
                    "y": -10,
                    "coordinate_space": "normalized",
                    "socket_path": "/tmp/iso/wayland-0",
                },
            },
        })
    )
    assert not resp_iso["result"]["isError"]
    assert clicks[1] == (1280, 0, "/tmp/iso/wayland-0")


def test_find_text_active_window_only(monkeypatch):
    from deepin_computer_use.vision import ocr

    captured_windows = []
    fake_img = Image.new("RGB", (200, 100), "white")
    import io
    buf = io.BytesIO()
    fake_img.save(buf, format="PNG")
    fake_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    monkeypatch.setattr("deepin_computer_use.windowing.get_active_window", lambda: ("wechat", "微信"))
    monkeypatch.setattr(
        "deepin_computer_use.screenshot.capture_screenshot",
        lambda **kw: (
            captured_windows.append(kw.get("window"))
            or {
                "base64_data": fake_b64,
                "offset_x": 0,
                "offset_y": 0,
                "logical_scale_x": 1.0,
                "logical_scale_y": 1.0,
                "capture_backend": "ext_image_copy_capture_v1",
            }
        ),
    )
    monkeypatch.setattr(
        ocr,
        "extract_text_boxes",
        lambda img, min_confidence=0.5: [{"text": "文件传输助手", "confidence": 0.99, "x": 10, "y": 10, "width": 80, "height": 20}],
    )

    matches = ocr.find_text_on_screen("文件传输助手", active_window_only=True)
    assert captured_windows == ["微信"]
    assert len(matches) == 1
    assert matches[0]["text"] == "文件传输助手"


def test_virtual_keyboard_modifier_uppercase_does_not_add_shift(monkeypatch):
    import struct
    from deepin_computer_use.wayland import virtual_keyboard

    sent = []

    class FakeConn:
        def __init__(self, socket_path=None, timeout=2.0):
            self._next = 10

        def connect(self):
            return self

        def bind(self, iface, max_version=1):
            return 2 if iface == "wl_seat" else 3

        def alloc_id(self):
            self._next += 1
            return self._next

        def send_msg(self, oid, op, payload=b"", fds=None):
            sent.append((oid, op, payload))

        def roundtrip(self):
            return []

        def close(self):
            pass

    monkeypatch.setattr(virtual_keyboard, "WaylandConnection", FakeConn)
    vk = virtual_keyboard.WaylandVirtualKeyboard()

    # Ctrl+F -> only ctrl bit (4), NOT ctrl|shift (5)
    sent.clear()
    assert vk.press_key_combo(["ctrl"], "F") is True
    mod_events = [struct.unpack_from("<IIII", p, 0)[0] for _o, op, p in sent if op == 2]
    assert mod_events[0] == virtual_keyboard.MODIFIER_BITS["ctrl"]

    # Ctrl+Shift+F -> ctrl|shift (5)
    sent.clear()
    assert vk.press_key_combo(["ctrl", "shift"], "F") is True
    mod_events = [struct.unpack_from("<IIII", p, 0)[0] for _o, op, p in sent if op == 2]
    assert mod_events[0] == (virtual_keyboard.MODIFIER_BITS["ctrl"] | virtual_keyboard.MODIFIER_BITS["shift"])

    # Standalone 'F' -> shift (1)
    sent.clear()
    assert vk.press_key_combo([], "F") is True
    mod_events = [struct.unpack_from("<IIII", p, 0)[0] for _o, op, p in sent if op == 2]
    assert mod_events[0] == virtual_keyboard.MODIFIER_BITS["shift"]


def _make_fake_vk(monkeypatch):
    import struct
    from deepin_computer_use.wayland import virtual_keyboard

    events = []

    class FakeConn:
        def __init__(self, socket_path=None, timeout=2.0):
            self._next = 10

        def connect(self):
            return self

        def bind(self, iface, max_version=1):
            return 2 if iface == "wl_seat" else 3

        def alloc_id(self):
            self._next += 1
            return self._next

        def send_msg(self, oid, op, payload=b"", fds=None):
            if oid >= 11:
                if op == 1 and len(payload) == 12:
                    _ts, code, state = struct.unpack_from("<III", payload, 0)
                    events.append(("key", code, state))
                elif op == 2 and len(payload) == 16:
                    mask = struct.unpack_from("<IIII", payload, 0)[0]
                    events.append(("mod", mask))

        def roundtrip(self):
            events.append(("roundtrip",))
            return []

        def close(self):
            pass

    monkeypatch.setattr(virtual_keyboard, "WaylandConnection", FakeConn)
    vk = virtual_keyboard.WaylandVirtualKeyboard()
    vk._ensure_connected()
    events.clear()
    return virtual_keyboard, vk, events


def test_virtual_keyboard_type_ascii_sends_shift_key_and_modifiers_for_symbols(monkeypatch):
    virtual_keyboard, vk, events = _make_fake_vk(monkeypatch)

    assert vk.type_ascii("*24", delay_ms=0) is True
    assert events == [
        ("mod", virtual_keyboard.MODIFIER_BITS["shift"]),
        ("roundtrip",),
        ("key", 9, 1),
        ("roundtrip",),
        ("key", 9, 0),
        ("roundtrip",),
        ("mod", 0),
        ("roundtrip",),
        ("key", 3, 1),
        ("roundtrip",),
        ("key", 3, 0),
        ("roundtrip",),
        ("key", 5, 1),
        ("roundtrip",),
        ("key", 5, 0),
        ("roundtrip",),
    ]


def test_virtual_keyboard_press_key_combo_sends_symmetric_modifier_keys(monkeypatch):
    virtual_keyboard, vk, events = _make_fake_vk(monkeypatch)

    assert vk.press_key_combo(["ctrl"], "c") is True
    assert events == [
        ("key", 29, 1),
        ("mod", virtual_keyboard.MODIFIER_BITS["ctrl"]),
        ("roundtrip",),
        ("key", 46, 1),
        ("roundtrip",),
        ("key", 46, 0),
        ("key", 29, 0),
        ("mod", 0),
        ("roundtrip",),
    ]


def test_hitl_confirmable_tools_declare_confirmed_schema():
    from deepin_computer_use.safety import HITL_CONFIRMABLE_TOOLS
    from deepin_computer_use.server import TOOLS_DEFINITIONS

    by_name = {t["name"]: t for t in TOOLS_DEFINITIONS}
    for name in HITL_CONFIRMABLE_TOOLS:
        assert name in by_name
        props = by_name[name]["inputSchema"].get("properties", {})
        assert "confirmed" in props
        assert props["confirmed"]["type"] == "boolean"


def test_audit_logger_keyframe_extension_matches_mime(tmp_path):
    log_file = tmp_path / "audit.jsonl"
    logger = AuditLogger(log_path=str(log_file), save_keyframes=True)

    jpeg_b64 = base64.b64encode(b"\xff\xd8\xff\xe0").decode("ascii")
    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")

    e1 = logger.record("mouse_click", {"x": 10, "y": 20}, image_b64=jpeg_b64, image_mime="image/jpeg")
    e2 = logger.record("screenshot", {}, image_b64=png_b64, image_mime="image/png")
    e3 = logger.record("wait", {}, image_b64=jpeg_b64)

    assert e1 is not None and e1["keyframe_path"].endswith("00001_mouse_click.jpg")
    assert e2 is not None and e2["keyframe_path"].endswith("00002_screenshot.png")
    assert e3 is not None and e3["keyframe_path"].endswith("00003_wait.jpg")
    assert (tmp_path / "keyframes" / "00001_mouse_click.jpg").exists()
    assert (tmp_path / "keyframes" / "00002_screenshot.png").exists()
    assert (tmp_path / "keyframes" / "00003_wait.jpg").exists()


def test_mcp_server_return_screenshot_saves_jpg_keyframe(monkeypatch, tmp_path):
    log_file = tmp_path / "audit.jsonl"
    monkeypatch.setenv("DCU_HITL_MODE", "off")
    monkeypatch.setenv("DCU_AUDIT_LOG", str(log_file))
    monkeypatch.setenv("DCU_AUDIT_KEYFRAMES", "1")

    monkeypatch.setattr("deepin_computer_use.server.mouse_click", lambda *a, **kw: True)
    monkeypatch.setattr(
        "deepin_computer_use.server.capture_screenshot",
        lambda **kw: {
            "base64_data": base64.b64encode(b"\xff\xd8\xff\xe0").decode("ascii"),
            "mime_type": "image/jpeg",
            "width": 1280,
            "height": 800,
        },
    )

    server = MCPServer()
    resp = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "mouse_click",
                "arguments": {"x": 100, "y": 200, "wait_ms": 0, "return_screenshot": True},
            },
        })
    )
    assert not resp["result"]["isError"]
    entries = load_audit_log(str(log_file))
    assert len(entries) == 1
    assert entries[0]["keyframe_path"].endswith("00001_mouse_click.jpg")
    assert (tmp_path / "keyframes" / "00001_mouse_click.jpg").exists()


def test_hitl_one_time_confirmation_token_and_strict_require_token(monkeypatch):
    from deepin_computer_use.safety import clear_confirmation_tokens

    clear_confirmation_tokens()
    monkeypatch.setenv("DCU_HITL_REQUIRE_TOKEN", "1")

    r1 = evaluate_action_risk("press_key", {"key_combo": "Alt+F4"}, mode="confirm")
    assert r1["needs_user_confirmation"] is True
    token = r1["confirmation_token"]
    assert isinstance(token, str) and len(token) > 10

    # Bare confirmed=True is rejected when DCU_HITL_REQUIRE_TOKEN=1
    r_bare = evaluate_action_risk("press_key", {"key_combo": "Alt+F4", "confirmed": True}, mode="confirm")
    assert r_bare["needs_user_confirmation"] is True

    # Token bound to different args is rejected
    r_mismatch = evaluate_action_risk("press_key", {"key_combo": "Super+L", "confirmation_token": token}, mode="confirm")
    assert r_mismatch["needs_user_confirmation"] is True

    # Token with matching args succeeds once
    r_ok = evaluate_action_risk("press_key", {"key_combo": "Alt+F4", "confirmation_token": token}, mode="confirm")
    assert r_ok["needs_user_confirmation"] is False

    # Replaying the same one-time token is rejected
    r_replay = evaluate_action_risk("press_key", {"key_combo": "Alt+F4", "confirmation_token": token}, mode="confirm")
    assert r_replay["needs_user_confirmation"] is True


def test_audit_logger_redact_text_env(monkeypatch, tmp_path):
    log_file = tmp_path / "audit.jsonl"
    monkeypatch.setenv("DCU_AUDIT_LOG", str(log_file))
    monkeypatch.setenv("DCU_AUDIT_REDACT_TEXT", "1")

    logger = AuditLogger()
    e1 = logger.record("type_text", {"text": "my-secret-password", "method": "auto"})
    e2 = logger.record("set_accessibility_text", {"app_name": "app", "element": "pw", "text": "123456"})
    assert e1["args"]["text"] == "***REDACTED_TEXT(len=18)***"
    assert e2["args"]["text"] == "***REDACTED_TEXT(len=6)***"


def test_export_audit_html_with_embedded_keyframes_and_escaping(tmp_path):
    from deepin_computer_use.safety import export_audit_html

    log_file = tmp_path / "audit.jsonl"
    logger = AuditLogger(log_path=str(log_file), save_keyframes=True)
    jpeg_b64 = base64.b64encode(b"\xff\xd8\xff\xe0").decode("ascii")
    logger.record("screenshot", {}, duration_ms=12.5, result_summary="ok", image_b64=jpeg_b64, image_mime="image/jpeg")
    logger.record("type_text", {"text": "<script>alert(1)</script>"}, is_error=True, duration_ms=3.0, result_summary="<b>err</b>")

    out_html = export_audit_html(str(log_file))
    assert out_html == f"{log_file}.html"
    content = (tmp_path / "audit.jsonl.html").read_text(encoding="utf-8")
    assert "data:image/jpeg;base64," in content
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in content
    assert "<script>alert(1)</script>" not in content
    assert "Events: <strong>2</strong>" in content
    assert "Errors: <strong>1</strong>" in content
