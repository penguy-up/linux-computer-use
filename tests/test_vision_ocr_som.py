"""Tests for Phase 4: Local RapidOCR text localization and Set-of-Mark (SoM) grounding."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from types import SimpleNamespace

from PIL import Image

from deepin_computer_use import screenshot
from deepin_computer_use.server import MCPServer
from deepin_computer_use.vision import ocr, som


def _png_b64(width: int = 400, height: int = 300) -> str:
    img = Image.new("RGB", (width, height), color=(240, 240, 240))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_extract_text_boxes_downscales_and_filters(monkeypatch):
    def fake_engine(arr, use_cls=False):
        # Image is 3200x1600 -> downscaled to 1600x800 (2x scale)
        assert arr.shape[1] == 1600 and arr.shape[0] == 800
        return [
            ([[10, 20], [110, 20], [110, 40], [10, 40]], "发送", 0.96),
            ([[10, 60], [50, 60], [50, 80], [10, 80]], "noise", 0.25),
        ], [0.1]

    monkeypatch.setattr(ocr, "_get_ocr_engine", lambda: fake_engine)
    big_img = Image.new("RGB", (3200, 1600), color=(255, 255, 255))
    boxes = ocr.extract_text_boxes(big_img, min_confidence=0.5, max_side=1600)
    assert len(boxes) == 1
    b = boxes[0]
    assert b["text"] == "发送"
    assert (b["x"], b["y"], b["width"], b["height"]) == (20, 40, 200, 40)
    assert (b["center_x"], b["center_y"]) == (120, 60)


def test_find_click_and_wait_for_text(monkeypatch):
    fake_b64 = _png_b64(400, 300)
    monkeypatch.setattr(
        screenshot,
        "capture_screenshot",
        lambda **kwargs: {
            "base64_data": fake_b64,
            "offset_x": 100,
            "offset_y": 200,
            "logical_scale_x": 1.5,
            "logical_scale_y": 1.5,
            "capture_backend": "ext_image_copy_capture_v1",
        },
    )
    monkeypatch.setattr(
        ocr,
        "extract_text_boxes",
        lambda img, min_confidence=0.5: [
            {"text": "搜索", "confidence": 0.99, "x": 20, "y": 40, "width": 40, "height": 20, "center_x": 40, "center_y": 50},
            {"text": "搜索历史", "confidence": 0.91, "x": 20, "y": 80, "width": 80, "height": 20, "center_x": 60, "center_y": 90},
        ],
    )

    matches = ocr.find_text_on_screen("搜索")
    assert len(matches) == 2
    assert matches[0]["exact"] is True
    # x = 100 + 20*1.5 = 130, y = 200 + 40*1.5 = 260, w = 60, h = 30 -> center (160, 275)
    assert (matches[0]["center_x"], matches[0]["center_y"]) == (160, 275)

    clicked = []
    monkeypatch.setattr(
        "deepin_computer_use.input.mouse_click",
        lambda x, y, button="left", count=1, restore_cursor=False: clicked.append((x, y, button, count)) or True,
    )
    cres = ocr.click_text("搜索", button="left", count=1)
    assert cres["success"] is True
    assert clicked == [(160, 275, "left", 1)]

    miss = ocr.click_text("不存在")
    assert miss["success"] is False

    # wait_for_text immediate hit
    w_hit = ocr.wait_for_text("搜索", timeout_s=0.5, poll_interval_s=0.1)
    assert w_hit["found"] is True

    # wait_for_text timeout
    monkeypatch.setattr(ocr, "find_text_on_screen", lambda **kwargs: [])
    w_miss = ocr.wait_for_text("永远不会出现", timeout_s=0.15, poll_interval_s=0.05)
    assert w_miss["found"] is False


def test_som_collect_dedup_and_annotate(monkeypatch):
    monkeypatch.setattr(
        "deepin_computer_use.atspi.get_accessibility_tree",
        lambda **kwargs: [
            {
                "role": "application",
                "name": "app",
                "children": [
                    {
                        "role": "push button",
                        "name": "确定",
                        "actions": ["click"],
                        "bounds": {"x": 150, "y": 150, "width": 120, "height": 45},
                        "children": [],
                    }
                ],
            }
        ],
    )
    monkeypatch.setattr(som, "is_ocr_available", lambda: (True, "ok"))
    # OCR box 1 overlaps AT-SPI button at (100, 100, 80, 30) after /1.5 -> should be deduplicated;
    # OCR box 2 at (20, 20, 60, 24) is unique -> kept.
    monkeypatch.setattr(
        som,
        "extract_text_boxes",
        lambda img, min_confidence=0.55: [
            {"text": "确定", "confidence": 0.99, "x": 100, "y": 100, "width": 80, "height": 30, "center_x": 140, "center_y": 115},
            {"text": "公众号", "confidence": 0.98, "x": 20, "y": 20, "width": 60, "height": 24, "center_x": 50, "center_y": 32},
        ],
    )

    img = Image.new("RGB", (400, 300), color=(255, 255, 255))
    marks = som.collect_som_marks(
        img,
        {"scale_x": 1.0, "scale_y": 1.0, "offset_x": 0.0, "offset_y": 0.0, "display_scale": 1.5},
    )
    assert len(marks) == 2
    assert marks[0]["source"] == "ocr" and marks[0]["label"] == "公众号"
    assert marks[1]["source"] == "atspi" and marks[1]["label"] == "确定"
    assert som.get_som_mark(2)["logical_center_x"] == 140

    annotated = som.annotate_som_image(img, marks)
    assert annotated.size == img.size
    assert annotated.tobytes() != img.tobytes()


def test_screenshot_som_and_mcp_vision_tools(monkeypatch):
    png_bytes = base64.b64decode(_png_b64(400, 300))
    monkeypatch.setattr(screenshot, "get_displays", lambda: [])
    monkeypatch.setattr(screenshot, "capture_screenshot_raw", lambda **kwargs: (png_bytes, "image/png", 400, 300))
    monkeypatch.setattr(
        "deepin_computer_use.vision.som.collect_som_marks",
        lambda img, mapping, **kwargs: [
            {
                "id": 1,
                "source": "ocr",
                "label": "设置",
                "role": "text",
                "x": 10,
                "y": 10,
                "width": 40,
                "height": 20,
                "logical_center_x": 30,
                "logical_center_y": 20,
            }
        ],
    )

    res = screenshot.capture_screenshot(som=True, output_format="png")
    assert len(res["som_marks"]) == 1
    assert res["som_marks"][0]["label"] == "设置"

    monkeypatch.setattr("deepin_computer_use.server.find_text_on_screen", lambda *a, **kw: [{"text": "设置", "center_x": 30, "center_y": 20}])
    monkeypatch.setattr("deepin_computer_use.server.click_text", lambda *a, **kw: {"success": True, "matched": {"text": "设置"}})
    monkeypatch.setattr("deepin_computer_use.server.wait_for_text", lambda *a, **kw: {"found": True, "elapsed_s": 0.1, "matches": []})
    monkeypatch.setattr("deepin_computer_use.server.get_som_mark", lambda mid: {"id": 1, "logical_center_x": 30, "logical_center_y": 20} if mid == 1 else None)
    clicked = []
    monkeypatch.setattr("deepin_computer_use.server.mouse_click", lambda x, y, b, c, rc: clicked.append((x, y)) or True)

    server = MCPServer()
    tlist = asyncio.run(server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}))
    tnames = {t["name"] for t in tlist["result"]["tools"]}
    assert {"find_text", "click_text", "wait_for_text", "click_mark"} <= tnames

    r1 = asyncio.run(server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "find_text", "arguments": {"query": "设置"}}}))
    assert not r1["result"]["isError"]

    r2 = asyncio.run(server.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "click_text", "arguments": {"query": "设置"}}}))
    assert not r2["result"]["isError"]

    r3 = asyncio.run(server.handle_request({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "wait_for_text", "arguments": {"query": "设置"}}}))
    assert not r3["result"]["isError"]

    r4 = asyncio.run(server.handle_request({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "click_mark", "arguments": {"mark_id": 1}}}))
    assert not r4["result"]["isError"]
    assert clicked == [(30, 20)]


def test_ocr_frame_cache_hit_and_clear(monkeypatch):
    ocr.clear_ocr_cache()
    calls = [0]

    def fake_engine(arr, use_cls=False):
        calls[0] += 1
        return [([[5, 5], [45, 5], [45, 25], [5, 25]], "确定", 0.98)], [0.1]

    monkeypatch.setattr(ocr, "_get_ocr_engine", lambda: fake_engine)
    img = Image.new("RGB", (200, 100), color=(250, 250, 250))

    b1 = ocr.extract_text_boxes(img)
    b2 = ocr.extract_text_boxes(img)
    assert calls[0] == 1
    assert b1 == b2

    ocr.clear_ocr_cache()
    b3 = ocr.extract_text_boxes(img)
    assert calls[0] == 2
    assert b3 == b1


def test_som_auto_ocr_threshold_skips_when_atspi_sufficient(monkeypatch):
    atspi_nodes = [
        {
            "role": "application",
            "name": "app",
            "children": [
                {
                    "role": "push button",
                    "name": "Btn1",
                    "actions": ["click"],
                    "bounds": {"x": 10, "y": 10, "width": 50, "height": 20},
                    "children": [],
                },
                {
                    "role": "push button",
                    "name": "Btn2",
                    "actions": ["click"],
                    "bounds": {"x": 80, "y": 10, "width": 50, "height": 20},
                    "children": [],
                },
            ],
        }
    ]
    monkeypatch.setattr("deepin_computer_use.atspi.get_accessibility_tree", lambda **kwargs: atspi_nodes)
    monkeypatch.setattr(som, "is_ocr_available", lambda: (True, "ok"))

    ocr_called = [0]

    def fake_ocr(img, min_confidence=0.55):
        ocr_called[0] += 1
        return [{"text": "Extra", "confidence": 0.9, "x": 10, "y": 50, "width": 40, "height": 20, "center_x": 30, "center_y": 60}]

    monkeypatch.setattr(som, "extract_text_boxes", fake_ocr)
    img = Image.new("RGB", (400, 300), color=(255, 255, 255))

    # threshold=2 -> AT-SPI has 2 nodes -> OCR skipped
    marks_skip = som.collect_som_marks(img, {"scale_x": 1.0, "scale_y": 1.0}, auto_ocr_threshold=2)
    assert ocr_called[0] == 0
    assert len(marks_skip) == 2

    # threshold=3 -> AT-SPI has 2 < 3 -> OCR invoked
    marks_run = som.collect_som_marks(img, {"scale_x": 1.0, "scale_y": 1.0}, auto_ocr_threshold=3)
    assert ocr_called[0] == 1
    assert len(marks_run) == 3
