"""Tests for pluggable visual grounding (OmniParser v2 / UI-TARS) and SoM integration."""

from __future__ import annotations

import base64
import io
import json

import pytest
from PIL import Image

from deepin_computer_use.vision import (
    OmniParserGrounder,
    UITarsGrounder,
    VisualGrounder,
    annotate_som_image,
    clear_grounder,
    collect_som_marks,
    get_grounder,
    is_grounding_available,
    locate_element_on_screen,
    parse_grounding_response,
    register_grounder,
)


class _FakeHTTPResp:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_parse_grounding_response_formats():
    # 1. Normalized [0..1] bbox
    b1 = parse_grounding_response("[0.1, 0.2, 0.3, 0.4]", 1000, 500)
    assert len(b1) == 1
    assert (b1[0]["x"], b1[0]["y"], b1[0]["width"], b1[0]["height"]) == (100, 100, 200, 100)

    # 2. Normalized 0..1000 point in start_box
    b2 = parse_grounding_response("click(start_box='(500, 500)')", 1000, 800)
    assert len(b2) == 1
    assert b2[0]["x"] + b2[0]["width"] // 2 == 500
    assert b2[0]["y"] + b2[0]["height"] // 2 == 400

    # 3. JSON point
    b3 = parse_grounding_response('{"x": 250, "y": 500, "label": "settings"}', 1000, 800)
    assert len(b3) == 1
    assert b3[0]["label"] == "settings"
    assert b3[0]["x"] + b3[0]["width"] // 2 == 250
    assert b3[0]["y"] + b3[0]["height"] // 2 == 400


def test_omniparser_grounder_detect_and_locate(monkeypatch):
    img = Image.new("RGB", (800, 600), "white")
    fake_payload = {
        "parsed_content_list": [
            {"type": "icon", "content": "Settings Gear", "bbox": [0.1, 0.1, 0.2, 0.2], "confidence": 0.95},
            {"type": "icon", "content": "Trash", "bbox": [0.8, 0.8, 0.9, 0.9], "confidence": 0.88},
        ]
    }
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=15.0: _FakeHTTPResp(fake_payload))

    g = OmniParserGrounder("http://localhost:8000/parse/")
    elems = g.detect_elements(img)
    assert len(elems) == 2
    assert elems[0]["source"] == "omniparser"
    assert (elems[0]["x"], elems[0]["y"], elems[0]["width"], elems[0]["height"]) == (80, 60, 80, 60)

    matches = g.locate(img, "settings")
    assert len(matches) == 1
    assert matches[0]["label"] == "Settings Gear"


def test_uitars_grounder_locate(monkeypatch):
    img = Image.new("RGB", (1000, 800), "white")
    fake_payload = {
        "choices": [{"message": {"content": "Action: click(start_box='(500, 250)')"}}]
    }
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=20.0: _FakeHTTPResp(fake_payload))

    g = UITarsGrounder("http://localhost:8001/v1/chat/completions", api_key="test-key")
    matches = g.locate(img, "search icon")
    assert len(matches) == 1
    assert matches[0]["source"] == "uitars"
    assert matches[0]["label"] == "search icon"
    assert matches[0]["x"] + matches[0]["width"] // 2 == 500
    assert matches[0]["y"] + matches[0]["height"] // 2 == 200


def test_grounder_registry_and_env_config(monkeypatch):
    clear_grounder()
    monkeypatch.delenv("DCU_GROUNDING_BACKEND", raising=False)
    monkeypatch.delenv("DCU_GROUNDING_URL", raising=False)
    assert get_grounder() is None
    assert is_grounding_available()[0] is False

    monkeypatch.setenv("DCU_GROUNDING_BACKEND", "omniparser")
    monkeypatch.setenv("DCU_GROUNDING_URL", "http://127.0.0.1:9000/parse")
    g = get_grounder()
    assert isinstance(g, OmniParserGrounder)
    assert is_grounding_available() == (True, "omniparser ready")

    class _Custom(VisualGrounder):
        name = "custom-test"

    register_grounder(_Custom())
    assert get_grounder().name == "custom-test"
    clear_grounder()


def test_locate_element_on_screen_maps_logical_coords(monkeypatch):
    clear_grounder()
    img = Image.new("RGB", (400, 200), "white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    monkeypatch.setattr(
        "deepin_computer_use.screenshot.capture_screenshot",
        lambda **kw: {
            "base64_data": b64,
            "logical_scale_x": 2.0,
            "logical_scale_y": 2.0,
            "offset_x": 100,
            "offset_y": 50,
        },
    )

    class _DummyGrounder(VisualGrounder):
        name = "dummy"

        def detect_elements(self, image):
            return [{"label": "Play Icon", "role": "icon", "x": 10, "y": 20, "width": 30, "height": 40, "confidence": 0.99}]

    register_grounder(_DummyGrounder())
    try:
        res = locate_element_on_screen("play")
        assert len(res) == 1
        assert (res[0]["x"], res[0]["y"], res[0]["width"], res[0]["height"]) == (120, 90, 60, 80)
        assert (res[0]["center_x"], res[0]["center_y"]) == (150, 130)
    finally:
        clear_grounder()

    with pytest.raises(RuntimeError, match="No visual grounder configured"):
        locate_element_on_screen("play")


def test_som_merges_and_annotates_grounding_marks(monkeypatch):
    clear_grounder()
    img = Image.new("RGB", (400, 300), "white")
    monkeypatch.setattr("deepin_computer_use.vision.som.is_ocr_available", lambda: (False, "disabled"))

    class _DummyGrounder(VisualGrounder):
        name = "dummy"

        def detect_elements(self, image):
            return [
                {"label": "Settings", "role": "icon", "x": 20, "y": 20, "width": 32, "height": 32, "confidence": 0.95},
            ]

    register_grounder(_DummyGrounder())
    try:
        marks = collect_som_marks(
            img,
            {"scale_x": 1.0, "scale_y": 1.0, "offset_x": 0, "offset_y": 0, "display_scale": 1.0},
            include_atspi=False,
            include_ocr=False,
            include_grounding=True,
        )
        assert len(marks) == 1
        assert marks[0]["source"] == "grounding"
        assert marks[0]["label"] == "Settings"
        annotated = annotate_som_image(img, marks)
        assert annotated.size == (400, 300)
    finally:
        clear_grounder()
