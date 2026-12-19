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


def test_capture_screenshot_raw_prefers_native_wayland_capture(monkeypatch):
    from PIL import Image

    img = Image.new("RGBA", (640, 360), (10, 20, 30, 255))

    def fail_subprocess(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called when native capture succeeds")

    monkeypatch.setattr(screenshot, "capture_output_image", lambda **kwargs: (img, {"capture_backend": "ext"}))
    monkeypatch.setattr(screenshot.subprocess, "run", fail_subprocess)

    data, mime, w, h = screenshot.capture_screenshot_raw(output_format="jpeg", quality=80)
    assert mime == "image/jpeg"
    assert (w, h) == (640, 360)
    assert data[:2] == b"\xff\xd8"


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

    def no_wayland(**kwargs):
        raise RuntimeError("no wayland")

    monkeypatch.setattr(screenshot, "capture_output_image", no_wayland)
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

    def no_wayland(**kwargs):
        raise RuntimeError("no wayland")

    monkeypatch.setattr(screenshot, "capture_output_image", no_wayland)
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
    monkeypatch.setattr(screenshot, "is_window_copy_capture_safe", lambda: (True, "ok"))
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


def test_capture_screenshot_align_logical_and_coord_mapping(monkeypatch):
    png_bytes = _make_png_bytes(2560, 1600)
    monkeypatch.setattr(screenshot, "_last_screenshot_mapping", None)
    monkeypatch.setattr(screenshot, "get_displays", lambda: [{"name": "eDP-1"}])
    monkeypatch.setattr(
        screenshot,
        "capture_output_image",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("fallback to grim")),
    )
    monkeypatch.setattr(
        screenshot,
        "get_desktop_geometry",
        lambda displays: {
            "origin_x": 0,
            "origin_y": 0,
            "logical_width": 1706,
            "logical_height": 1066,
            "physical_width": 2560,
            "physical_height": 1600,
            "primary_scale": 1.5006,
            "displays": displays,
        },
    )
    monkeypatch.setattr(
        screenshot,
        "capture_screenshot_raw",
        lambda **kwargs: (png_bytes, "image/png", 2560, 1600),
    )

    res = screenshot.capture_screenshot(output_format="png")
    assert res["width"] == 1706
    assert res["height"] == 1066
    assert res["coordinates_match_logical"] is True
    assert res["logical_scale_x"] == 1.0
    assert res["logical_scale_y"] == 1.0
    assert screenshot.map_image_to_logical(757, 1038) == (757, 1038)

    # With explicit downscaling, map_image_to_logical maps back to logical desktop coords
    res_half = screenshot.capture_screenshot(max_width=853, max_height=533, output_format="png")
    assert res_half["width"] == 853
    assert res_half["coordinates_match_logical"] is False
    assert screenshot.map_image_to_logical(400, 300) == (800, 600)


def test_capture_from_session_raises_on_eof_before_ready():
    import struct
    import pytest
    from deepin_computer_use.wayland import capture

    class FakeConn:
        def __init__(self):
            self._next = 100
            self._calls = 0

        def alloc_id(self):
            self._next += 1
            return self._next

        def send_msg(self, obj_id, opcode, payload=b"", fds=None):
            pass

        def read_events(self, stop_fn, timeout=None):
            self._calls += 1
            if self._calls == 1:
                # Initial constraints: buffer_size(10x10), shm_format(ARGB8888=0), done(op=4)
                return [
                    (10, 0, struct.pack("<II", 10, 10)),
                    (10, 1, struct.pack("<I", 0)),
                    (10, 4, b""),
                ]
            # Simulate compositor disconnect / EOF without ready or failed event
            return []

    with pytest.raises(RuntimeError, match="before ready"):
        capture._capture_from_session(FakeConn(), shm_id=2, sess_id=10, timeout=1.0)


def test_parse_version_tuple_and_safety_guard(monkeypatch):
    from deepin_computer_use.wayland import capture

    assert capture.parse_version_tuple("0.12.2") == (0, 12, 2)
    assert capture.parse_version_tuple("0.12.3-1") == (0, 12, 3)
    assert capture.parse_version_tuple("1:0.12.4+git") == (0, 12, 4)
    assert capture.parse_version_tuple("invalid") is None

    monkeypatch.delenv("DEEPIN_CU_ALLOW_UNSAFE_WINDOW_CAPTURE", raising=False)
    monkeypatch.setattr(capture, "get_treeland_version", lambda force_refresh=False: (0, 12, 2))
    safe, reason = capture.is_window_copy_capture_safe()
    assert safe is False
    assert "0.12.2" in reason

    monkeypatch.setattr(capture, "get_treeland_version", lambda force_refresh=False: (0, 12, 4))
    safe, _ = capture.is_window_copy_capture_safe()
    assert safe is True

    monkeypatch.setenv("DEEPIN_CU_ALLOW_UNSAFE_WINDOW_CAPTURE", "1")
    monkeypatch.setattr(capture, "get_treeland_version", lambda force_refresh=False: (0, 12, 2))
    safe, _ = capture.is_window_copy_capture_safe()
    assert safe is True


def test_capture_screenshot_window_safe_fallback_crops_and_maps(monkeypatch):
    full_png = _make_png_bytes(2560, 1600)
    monkeypatch.setattr(screenshot, "_last_screenshot_mapping", None)
    monkeypatch.setattr(
        screenshot,
        "is_window_copy_capture_safe",
        lambda: (False, "Treeland 0.12.2 guard"),
    )
    monkeypatch.setattr(
        screenshot,
        "capture_window_image",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not call ext capture")),
    )
    monkeypatch.setattr(
        screenshot,
        "capture_screenshot_raw",
        lambda **kwargs: (full_png, "image/png", 2560, 1600),
    )
    monkeypatch.setattr(screenshot, "get_displays", lambda: [{"name": "eDP-1"}])
    monkeypatch.setattr(
        screenshot,
        "get_desktop_geometry",
        lambda displays: {
            "origin_x": 0,
            "origin_y": 0,
            "logical_width": 1706,
            "logical_height": 1066,
            "physical_width": 2560,
            "physical_height": 1600,
            "primary_scale": 1.5,
            "displays": displays,
        },
    )
    monkeypatch.setattr(
        screenshot,
        "find_window_bounds",
        lambda target: {
            "app_name": "WeChatAppEx",
            "window_title": "创座TRON",
            "bounds": {"x": 1074, "y": 378, "width": 410, "height": 776},
        },
    )

    res = screenshot.capture_screenshot(window="创座TRON")
    assert res["capture_backend"] == "grim_window_crop"
    assert res["width"] == 410
    assert res["height"] == 776
    assert res["window_title"] == "创座TRON"
    assert "Treeland 0.12.2" in res["fallback_reason"]
    # (0, 0) in cropped window image maps to logical origin (1074/1.5, 378/1.5) = (716, 252)
    assert screenshot.map_image_to_logical(0, 0) == (716, 252)


def test_capture_screenshot_window_dmabuf_error_falls_back(monkeypatch):
    full_png = _make_png_bytes(1920, 1080)
    monkeypatch.setattr(screenshot, "_last_screenshot_mapping", None)
    monkeypatch.setattr(screenshot, "is_window_copy_capture_safe", lambda: (True, "ok"))
    monkeypatch.setattr(
        screenshot,
        "capture_window_image",
        lambda *a, **kw: (_ for _ in ()).throw(
            RuntimeError("Invalid capture session constraints: 410x776, formats=[]")
        ),
    )
    monkeypatch.setattr(
        screenshot,
        "capture_screenshot_raw",
        lambda **kwargs: (full_png, "image/png", 1920, 1080),
    )
    monkeypatch.setattr(screenshot, "get_displays", lambda: [])
    monkeypatch.setattr(
        screenshot,
        "find_window_bounds",
        lambda target: {
            "app_name": "WeChatAppEx",
            "window_title": "创座TRON",
            "bounds": {"x": 100, "y": 200, "width": 400, "height": 600},
        },
    )

    res = screenshot.capture_screenshot(window="创座TRON")
    assert res["capture_backend"] == "grim_window_crop"
    assert res["width"] == 400
    assert res["height"] == 600
    assert "formats=[]" in res["fallback_reason"]


def test_decode_shm_buffer_drm_formats():
    from deepin_computer_use.wayland import capture

    raw = bytes([10, 20, 30, 255] * 4)  # 2x2 BGRA
    img_argb = capture.decode_shm_buffer(raw, 2, 2, 8, capture.DRM_FORMAT_ARGB8888)
    assert img_argb.size == (2, 2)
    assert img_argb.getpixel((0, 0)) == (30, 20, 10, 255)

    img_xrgb = capture.decode_shm_buffer(raw, 2, 2, 8, capture.DRM_FORMAT_XRGB8888)
    assert img_xrgb.size == (2, 2)
    assert img_xrgb.getpixel((0, 0)) == (30, 20, 10)


def test_capture_from_session_dmabuf_path(monkeypatch):
    import ctypes
    import struct
    from deepin_computer_use.wayland import capture

    class FakeConn:
        def __init__(self):
            self._next = 200
            self._calls = 0

        def alloc_id(self):
            self._next += 1
            return self._next

        def send_msg(self, obj_id, opcode, payload=b"", fds=None):
            pass

        def read_events(self, stop_fn, timeout=None):
            self._calls += 1
            if self._calls == 1:
                return [
                    (10, 0, struct.pack("<II", 2, 2)),  # buffer_size
                    (10, 2, struct.pack("<IQ", 8, 0xE280)),  # dmabuf_device
                    (10, 3, struct.pack("<IIQ", capture.DRM_FORMAT_ARGB8888, 8, capture.DRM_FORMAT_MOD_LINEAR)),
                    (10, 4, b""),  # done
                ]
            return [
                (203, 0, struct.pack("<I", 0)),  # transform
                (203, 3, b""),  # ready
            ]

    pixel_buf = (ctypes.c_ubyte * 16)(*([10, 20, 30, 255] * 4))

    class FakeGBM:
        def gbm_create_device(self, fd):
            return 111

        def gbm_device_destroy(self, dev):
            pass

        def gbm_bo_create_with_modifiers(self, dev, w, h, fmt, mods, count):
            return 222

        def gbm_bo_get_fd(self, bo):
            return os.memfd_create("fake_dmabuf_test")

        def gbm_bo_get_stride(self, bo):
            return 8

        def gbm_bo_get_offset(self, bo, plane):
            return 0

        def gbm_bo_get_modifier(self, bo):
            return 0

        def gbm_bo_map(self, bo, x, y, w, h, flags, stride_ref, data_ref):
            stride_ref._obj.value = 8
            return ctypes.addressof(pixel_buf)

        def gbm_bo_unmap(self, bo, map_data):
            pass

        def gbm_bo_destroy(self, bo):
            pass

    monkeypatch.setattr(capture, "_load_libgbm", lambda: FakeGBM())
    monkeypatch.setattr(capture, "_resolve_drm_device_path", lambda dev_t=None: "/dev/null")

    img, meta = capture._capture_from_session(FakeConn(), shm_id=2, sess_id=10, timeout=1.0, dmabuf_id=5)
    assert img.size == (2, 2)
    assert img.getpixel((0, 0)) == (30, 20, 10, 255)
    assert meta["buffer_type"] == "dmabuf"
    assert meta["drm_format"] == capture.DRM_FORMAT_ARGB8888


def test_fullscreen_screenshot_prefers_native_output_capture(monkeypatch):
    fake_img = Image.new("RGB", (2560, 1600), color=(1, 2, 3))
    monkeypatch.setattr(screenshot, "_last_screenshot_mapping", None)
    monkeypatch.setattr(screenshot, "get_displays", lambda: [{"name": "eDP-1", "is_primary": True}])
    monkeypatch.setattr(
        screenshot,
        "get_desktop_geometry",
        lambda displays: {
            "origin_x": 0,
            "origin_y": 0,
            "logical_width": 1706,
            "logical_height": 1066,
            "physical_width": 2560,
            "physical_height": 1600,
            "primary_scale": 1.5006,
            "primary_output": "eDP-1",
            "displays": displays,
        },
    )
    monkeypatch.setattr(
        screenshot,
        "capture_output_image",
        lambda output_name=None, include_cursor=False, **kwargs: (
            fake_img.copy(),
            {
                "capture_backend": "ext_image_copy_capture_v1",
                "output_name": output_name or "eDP-1",
                "buffer_type": "shm",
            },
        ),
    )
    monkeypatch.setattr(
        screenshot,
        "capture_screenshot_raw",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("should not fall back to grim")),
    )

    res = screenshot.capture_screenshot(output_format="png")
    assert res["capture_backend"] == "ext_image_copy_capture_v1"
    assert res["buffer_type"] == "shm"
    assert res["output_name"] == "eDP-1"
    assert res["width"] == 1706
    assert res["height"] == 1066
    assert res["coordinates_match_logical"] is True
