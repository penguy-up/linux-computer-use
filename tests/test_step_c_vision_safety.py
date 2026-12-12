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
