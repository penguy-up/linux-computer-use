"""Test screenshot capturing and payload processing."""

from __future__ import annotations

import base64
import io
import os
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image

from deepin_computer_use import screenshot


@pytest.fixture(autouse=True)
def reset_screen_cache(monkeypatch):
    monkeypatch.setattr(screenshot, "_screen_size_cache", None)


def _make_png_bytes(width: int = 1920, height: int = 1080) -> bytes:
    img = Image.new("RGB", (width, height), color=(12, 34, 56))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_get_screen_size_via_wlrctl_and_caching(monkeypatch):
    calls = []
    monkeypatch.setattr(screenshot, "get_displays", lambda: [])

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="DP-1: 2560x1440 (2560x1440)\n", stderr="")

    monkeypatch.setattr(screenshot.subprocess, "run", fake_run)

    w, h = screenshot.get_screen_size()
    assert (w, h) == (2560, 1440)
    assert len(calls) == 1

    # Cached call should not invoke subprocess again
    w2, h2 = screenshot.get_screen_size()
    assert (w2, h2) == (2560, 1440)
    assert len(calls) == 1

    # Force refresh invokes subprocess again
    w3, h3 = screenshot.get_screen_size(force_refresh=True)
    assert (w3, h3) == (2560, 1440)
    assert len(calls) == 2


def test_get_screen_size_fallback_uses_zero_temp_files(monkeypatch):
    created_paths = []
    real_ntf = screenshot.tempfile.NamedTemporaryFile

    def tracking_ntf(*args, **kwargs):
        tf = real_ntf(*args, **kwargs)
        created_paths.append(tf.name)
        return tf

    def fake_run(cmd, **kwargs):
        if "wlrctl" in cmd[0]:
            return SimpleNamespace(returncode=1, stdout="", stderr="")
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(screenshot, "get_displays", lambda: [])
    monkeypatch.setattr(screenshot.tempfile, "NamedTemporaryFile", tracking_ntf)
    monkeypatch.setattr(screenshot.subprocess, "run", fake_run)

    w, h = screenshot.get_screen_size()
    assert (w, h) == (1920, 1080)
    assert len(created_paths) == 0


def test_capture_screenshot_raw_uses_grim_stdout_pipe_with_zero_temp_files(monkeypatch):
    created_paths = []
    real_ntf = screenshot.tempfile.NamedTemporaryFile
    png_bytes = _make_png_bytes(1280, 720)

    def tracking_ntf(*args, **kwargs):
        tf = real_ntf(*args, **kwargs)
        created_paths.append(tf.name)
        return tf

    def fake_run(cmd, **kwargs):
        assert cmd[-1] == "-"
        return SimpleNamespace(returncode=0, stdout=png_bytes, stderr=b"")

    monkeypatch.setattr(screenshot.tempfile, "NamedTemporaryFile", tracking_ntf)
    monkeypatch.setattr(screenshot.subprocess, "run", fake_run)

    data, mime, w, h = screenshot.capture_screenshot_raw()
    assert mime == "image/png"
    assert (w, h) == (1280, 720)
    assert data == png_bytes
    assert len(created_paths) == 0


def test_capture_screenshot_raw_dsr_fallback_cleans_temp_file(monkeypatch):
    created_paths = []
    real_ntf = screenshot.tempfile.NamedTemporaryFile
    png_bytes = _make_png_bytes(800, 600)

    def tracking_ntf(*args, **kwargs):
        tf = real_ntf(*args, **kwargs)
        created_paths.append(tf.name)
        return tf

    def fake_run(cmd, **kwargs):
        if "deepin-screen-recorder" in cmd[0]:
            out_path = cmd[cmd.index("-s") + 1]
            with open(out_path, "wb") as f:
                f.write(png_bytes)
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"grim failed")

    monkeypatch.setattr(screenshot.tempfile, "NamedTemporaryFile", tracking_ntf)
    monkeypatch.setattr(screenshot.subprocess, "run", fake_run)

    data, mime, w, h = screenshot.capture_screenshot_raw()
    assert (w, h) == (800, 600)
    assert data == png_bytes
    assert len(created_paths) == 1
    assert not os.path.exists(created_paths[0])


def test_capture_screenshot_dimensions_and_rescaling(monkeypatch):
    png_bytes = _make_png_bytes(1920, 1080)
    monkeypatch.setattr(screenshot, "get_displays", lambda: [])
    monkeypatch.setattr(
        screenshot,
        "capture_screenshot_raw",
        lambda **kwargs: (png_bytes, "image/png", 1920, 1080),
    )

    res = screenshot.capture_screenshot(max_width=800, max_height=600, output_format="png")
    assert res["width"] <= 800
    assert res["height"] <= 600
    assert res["coordinate_width"] == 1920
    assert res["coordinate_height"] == 1080
    assert res["format"] == "png"
    assert res["mime_type"] == "image/png"
    assert res["bytes"] > 0

    raw = base64.b64decode(res["base64_data"])
    with Image.open(io.BytesIO(raw)) as img:
        assert img.size == (res["width"], res["height"])


def test_capture_screenshot_jpeg_compression(monkeypatch):
    png_bytes = _make_png_bytes(1280, 720)
    monkeypatch.setattr(screenshot, "get_displays", lambda: [])
    monkeypatch.setattr(
        screenshot,
        "capture_screenshot_raw",
        lambda **kwargs: (png_bytes, "image/png", 1280, 720),
    )

    res = screenshot.capture_screenshot(max_width=640, max_height=480, output_format="jpeg", quality=60)
    assert res["format"] == "jpeg"
    assert res["mime_type"] == "image/jpeg"
    assert res["quality"] <= 60


def test_capture_screenshot_window_and_output(monkeypatch):
    fake_img = Image.new("RGB", (640, 480), color=(20, 40, 60))
    monkeypatch.setattr(
        screenshot,
        "capture_window_image",
        lambda win, include_cursor=False: (
            fake_img.copy(),
            {
                "capture_backend": "ext_image_copy_capture_v1",
                "window_app_id": "wechat",
                "window_title": "WeChat",
                "window_identifier": "abc123",
            },
        ),
    )
    res = screenshot.capture_screenshot(window="wechat")
    assert res["capture_backend"] == "ext_image_copy_capture_v1"
    assert res["window_app_id"] == "wechat"
    assert res["width"] == 640
    assert res["height"] == 480

    monkeypatch.setattr(
        screenshot,
        "capture_output_image",
        lambda output_name=None, include_cursor=False, **kwargs: (
            fake_img.copy(),
            {"capture_backend": "ext_image_copy_capture_v1", "output_name": output_name or "eDP-1"},
        ),
    )
    res_out = screenshot.capture_screenshot(output="eDP-1")
    assert res_out["output_name"] == "eDP-1"
    assert res_out["capture_backend"] == "ext_image_copy_capture_v1"


def test_capture_screenshot_cropping(monkeypatch):
    seen = {}

    def fake_raw(**kwargs):
        seen.update(kwargs)
        return (_make_png_bytes(200, 150), "image/png", 200, 150)

    monkeypatch.setattr(screenshot, "capture_screenshot_raw", fake_raw)

    crop = {"x": 50, "y": 50, "width": 200, "height": 150}
    res = screenshot.capture_screenshot(crop_rect=crop, output_format="png")
    assert seen["geometry"] == "50,50 200x150"
    assert res["width"] == 200
    assert res["height"] == 150
