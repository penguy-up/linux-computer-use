"""Unit tests for pure-Python Wayland wire protocol, outputs, toplevels, and capture."""

from __future__ import annotations

import struct

import pytest

from deepin_computer_use.wayland import capture, client, outputs, toplevels


def _pack_msg(oid: int, op: int, payload: bytes = b"") -> bytes:
    size = 8 + len(payload)
    return struct.pack("<II", oid, (size << 16) | op) + payload


def test_pack_and_unpack_string_and_uint_array():
    packed = client.pack_string("treeland")
    assert len(packed) == 16  # 4 + 9 + 3 padding
    s, next_off = client.unpack_string(packed, 0)
    assert s == "treeland"
    assert next_off == 16

    arr_bytes = struct.pack("<IIII", 12, 0, 2, 3)
    vals, arr_off = client.unpack_uint_array(arr_bytes, 0)
    assert vals == [0, 2, 3]
    assert arr_off == 16


def test_wayland_connection_error_handling():
    class FakeSock:
        def __init__(self, chunks):
            self._chunks = list(chunks)

        def settimeout(self, t):
            pass

        def recv(self, n):
            return self._chunks.pop(0) if self._chunks else b""

        def close(self):
            pass

    err_payload = struct.pack("<II", 5, 1) + client.pack_string("bad arg")
    conn = client.WaylandConnection("/tmp/nonexistent.sock")
    conn._sock = FakeSock([_pack_msg(1, 0, err_payload)])

    with pytest.raises(client.WaylandProtocolError) as exc_info:
        conn.read_events(lambda oid, op, p: False)
    assert exc_info.value.obj_id == 5
    assert exc_info.value.code == 1
    assert "bad arg" in str(exc_info.value)


def test_outputs_geometry_scaling_and_uinput_mapping():
    displays = [
        {
            "name": "DP-1",
            "x": -1920,
            "y": 0,
            "logical_width": 1920,
            "logical_height": 1080,
            "physical_width": 1920,
            "physical_height": 1080,
            "scale": 1.0,
        },
        {
            "name": "eDP-1",
            "x": 0,
            "y": 0,
            "logical_width": 1706,
            "logical_height": 1066,
            "physical_width": 2560,
            "physical_height": 1600,
            "scale": round(2560 / 1706.0, 4),
        },
    ]
    geom = outputs.get_desktop_geometry(displays)
    assert geom["origin_x"] == -1920
    assert geom["origin_y"] == 0
    assert geom["logical_width"] == 1920 + 1706
    assert geom["logical_height"] == 1080

    # Negative-origin display coordinate maps cleanly into [0..W, 0..H]
    ux, uy = outputs.logical_to_uinput(-960, 540, geom)
    assert (ux, uy) == (960, 540)

    # Clamping beyond bounds
    assert outputs.logical_to_uinput(-5000, -100, geom) == (0, 0)
    assert outputs.logical_to_uinput(99999, 99999, geom) == (geom["logical_width"], geom["logical_height"])


def test_parse_wlr_randr_output():
    sample = """\
eDP-1 "Built-in Screen"
  Enabled: yes
  Modes:
    2560x1600 px, 60.000000 Hz (preferred, current)
  Position: 0,0
  Scale: 1.500000
HDMI-A-1 "External"
  Enabled: no
"""
    parsed = outputs.parse_wlr_randr_output(sample)
    assert len(parsed) == 1
    d = parsed[0]
    assert d["name"] == "eDP-1"
    assert d["physical_width"] == 2560
    assert d["physical_height"] == 1600
    assert d["scale"] == 1.5
    assert d["logical_width"] == 1707
    assert d["logical_height"] == 1067


def test_parse_toplevel_events_and_matching():
    mgr_id = 5
    events = [
        (mgr_id, 0, struct.pack("<I", 10)),
        (10, 0, struct.pack("<I", 1234)),
        (10, 1, client.pack_string("WeChat")),
        (10, 2, client.pack_string("wechat")),
        (10, 3, struct.pack("<I", 42)),
        (10, 6, struct.pack("<III", 8, 0, 2)),  # maximized + activated
        (mgr_id, 0, struct.pack("<I", 11)),
        (11, 0, struct.pack("<I", 5678)),
        (11, 1, client.pack_string("Closed App")),
        (11, 2, client.pack_string("closed")),
        (11, 3, struct.pack("<I", 99)),
        (11, 8, b""),  # closed
    ]
    handles = toplevels.parse_toplevel_events(mgr_id, events)
    assert list(handles.keys()) == [10]
    assert handles[10]["identifier"] == 42
    assert handles[10]["pid"] == 1234
    assert "activated" in handles[10]["states"]
    assert "maximized" in handles[10]["states"]

    assert toplevels._match_handle(handles, 42) == 10
    assert toplevels._match_handle(handles, "42") == 10
    assert toplevels._match_handle(handles, "wechat") == 10
    assert toplevels._match_handle(handles, "WeChat") == 10
    assert toplevels._match_handle(handles, "missing") is None


def test_decode_shm_buffer_formats_and_transform():
    # 2x1 ARGB8888 (little-endian BGRA): pixel0=(R=255,G=0,B=0,A=255), pixel1=(R=0,G=255,B=0,A=255)
    raw_bgra = bytes([0, 0, 255, 255, 0, 255, 0, 255])
    img = capture.decode_shm_buffer(raw_bgra, 2, 1, 8, capture.SHM_FORMAT_ARGB8888, transform=0)
    assert img.size == (2, 1)
    assert img.getpixel((0, 0))[:3] == (255, 0, 0)
    assert img.getpixel((1, 0))[:3] == (0, 255, 0)

    # 90-degree rotation swaps dimensions
    img_rot = capture.decode_shm_buffer(raw_bgra, 2, 1, 8, capture.SHM_FORMAT_XRGB8888, transform=1)
    assert img_rot.size == (1, 2)

    # ABGR8888 (RGBA byte order)
    raw_rgba = bytes([10, 20, 30, 255, 40, 50, 60, 255])
    img_abgr = capture.decode_shm_buffer(raw_rgba, 2, 1, 8, capture.SHM_FORMAT_ABGR8888, transform=0)
    assert img_abgr.getpixel((0, 0))[:3] == (10, 20, 30)
