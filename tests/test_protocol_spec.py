"""Protocol contract tests validating Python helper and TS plugin against protocol/dsh-helper.v1.json."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

from PIL import Image

from deepin_computer_use.dsh_helper.apps import AppRecord, DesktopCatalogEntry
from deepin_computer_use.dsh_helper.server import _ALL_METHODS, CuaHelperServer

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "protocol" / "dsh-helper.v1.json"
TS_INDEX_PATH = ROOT / "packages" / "dsh-cua-linux" / "src" / "index.ts"


def _load_schema() -> Dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _extract_ts_methods() -> List[str]:
    text = TS_INDEX_PATH.read_text(encoding="utf-8")
    m = re.search(r"methods:\s*\[(.*?)\]", text, flags=re.DOTALL)
    assert m is not None, "Could not locate CAPABILITIES.methods in packages/dsh-cua-linux/src/index.ts"
    return re.findall(r"'([^']+)'", m.group(1))


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _validate_schema(value: Any, node: Dict[str, Any], defs: Dict[str, Any], path: str = "$") -> None:
    if "$ref" in node:
        ref = node["$ref"]
        assert ref.startswith("#/$defs/"), f"Unsupported $ref at {path}: {ref}"
        target = defs[ref[len("#/$defs/"):]]
        _validate_schema(value, target, defs, path=path)
        return

    if "oneOf" in node:
        errs: List[str] = []
        matches = 0
        for sub in node["oneOf"]:
            try:
                _validate_schema(value, sub, defs, path=path)
                matches += 1
            except AssertionError as exc:
                errs.append(str(exc))
        assert matches == 1, f"{path}: expected 1 oneOf match, got {matches}: {errs}"
        return

    if "anyOf" in node:
        for sub in node["anyOf"]:
            try:
                _validate_schema(value, sub, defs, path=path)
                return
            except AssertionError:
                pass
        raise AssertionError(f"{path}: failed all anyOf variants")

    if "const" in node:
        assert value == node["const"], f"{path}: expected const {node['const']!r}, got {value!r}"

    if "enum" in node:
        assert value in node["enum"], f"{path}: expected one of {node['enum']!r}, got {value!r}"

    if "type" in node:
        expected_types = node["type"] if isinstance(node["type"], list) else [node["type"]]
        assert any(_matches_type(value, t) for t in expected_types), (
            f"{path}: expected type {expected_types}, got {type(value).__name__} ({value!r})"
        )

    if isinstance(value, str) and "minLength" in node:
        assert len(value) >= node["minLength"], f"{path}: string shorter than {node['minLength']}"

    if isinstance(value, (int, float)) and not isinstance(value, bool) and "minimum" in node:
        assert value >= node["minimum"], f"{path}: {value} < minimum {node['minimum']}"

    if isinstance(value, dict):
        props = node.get("properties") or {}
        for req_key in node.get("required") or []:
            assert req_key in value, f"{path}: missing required key {req_key!r}"
        if node.get("additionalProperties") is False:
            extra = set(value.keys()) - set(props.keys())
            assert not extra, f"{path}: unexpected keys {sorted(extra)}"
        for k, sub in props.items():
            if k in value:
                _validate_schema(value[k], sub, defs, path=f"{path}.{k}")

    if isinstance(value, list) and "items" in node:
        for idx, item in enumerate(value):
            _validate_schema(item, node["items"], defs, path=f"{path}[{idx}]")


def _validate_envelope_frame(frame: Dict[str, Any], schema: Dict[str, Any]) -> None:
    defs = schema["$defs"]
    if frame.get("type") == "diagnostic":
        _validate_schema(frame, defs["DiagnosticFrame"], defs, path="$.diagnostic")
        return
    if frame.get("type") == "prepare":
        _validate_schema(frame, defs["PrepareFrame"], defs, path="$.prepare")
        return
    if "error" in frame:
        _validate_schema(frame, defs["ErrorFrame"], defs, path="$.error")
        return
    _validate_schema(frame, defs["ResponseFrame"], defs, path="$.response")


class TestProtocolSpec:
    def test_schema_structure_and_method_parity(self):
        schema = _load_schema()
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        for key in (
            "RequestFrame",
            "ControlFrame",
            "ResponseFrame",
            "ErrorFrame",
            "PrepareFrame",
            "DiagnosticFrame",
            "WindowBoundsSource",
            "WindowInfo",
            "FindAppSummary",
            "StateResult",
            "ScreenshotResult",
        ):
            assert key in schema["$defs"]

        schema_methods = schema["x-public-methods"]
        native_methods = schema["x-native-only-methods"]
        ts_methods = _extract_ts_methods()
        assert schema_methods == _ALL_METHODS
        assert set(ts_methods) == set(schema_methods)
        assert len(ts_methods) == len(schema_methods) == 25
        assert len(native_methods) == 6

        x_methods = schema["x-methods"]
        assert set(x_methods.keys()) == set(schema_methods) | set(native_methods)
        assert len(x_methods) == 31
        for m_name, m_spec in x_methods.items():
            assert "params" in m_spec and "result" in m_spec, f"Missing params/result in x-methods.{m_name}"

    def test_server_stdout_frames_conform_to_schema(self):
        schema = _load_schema()
        requests = [
            {"id": "r1", "method": "getCapabilities", "params": {}},
            {"id": "r2", "method": "permissionStatus", "params": {}},
            {"id": "r3", "method": "getHeldInputs", "params": {}},
            {"id": "r4", "method": "nonExistentMethod", "params": {}},
        ]
        stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        stdout = io.StringIO()
        srv = CuaHelperServer(stdin=stdin, stdout=stdout, enable_monitor=False)
        rc = srv.serve()
        assert rc == 0

        lines = [ln for ln in stdout.getvalue().splitlines() if ln.strip()]
        assert len(lines) == 4
        frames = [json.loads(ln) for ln in lines]
        for fr in frames:
            _validate_envelope_frame(fr, schema)

        _validate_schema(frames[0]["result"], schema["x-methods"]["getCapabilities"]["result"], schema["$defs"])
        _validate_schema(frames[1]["result"], schema["x-methods"]["permissionStatus"]["result"], schema["$defs"])
        _validate_schema(frames[2]["result"], schema["x-methods"]["getHeldInputs"]["result"], schema["$defs"])
        assert frames[3]["id"] == "r4" and frames[3]["error"]["code"] == "UNSUPPORTED_METHOD"

    def test_method_level_results_conform_to_schema(self):
        schema = _load_schema()
        defs = schema["$defs"]
        x_methods = schema["x-methods"]

        requests = [
            {"id": "m1", "method": "findApps", "params": {"query": "demo"}},
            {"id": "m2", "method": "listApps", "params": {}},
            {"id": "m3", "method": "getApp", "params": {"selector": "Demo"}},
            {"id": "m4", "method": "listWindows", "params": {"appHandle": "app-1"}},
            {"id": "m5", "method": "getState", "params": {"appHandle": "app-1"}},
            {"id": "m6", "method": "screenshot", "params": {"appHandle": "app-1", "windowId": "win-1"}},
            {"id": "m7", "method": "click", "params": {"appHandle": "app-1", "windowId": "win-1", "x": 20, "y": 20}},
            {"id": "m8", "method": "typeText", "params": {"appHandle": "app-1", "text": "hi"}},
            {"id": "m9", "method": "sendKeyEvent", "params": {"appHandle": "app-1", "key": "Shift_L", "direction": "down"}},
            {"id": "m10", "method": "getHeldInputs", "params": {}},
            {"id": "m11", "method": "releaseHeldInputs", "params": {}},
            {"id": "m12", "method": "requestPermission", "params": {}},
            {"id": "m13", "method": "openPermissionSettings", "params": {}},
            {"id": "m14", "method": "getActionSchema", "params": {"action": "click"}},
        ]
        stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        stdout = io.StringIO()
        srv = CuaHelperServer(stdin=stdin, stdout=stdout, enable_monitor=False, ocr_fallback=False)
        srv._apps["app-1"] = AppRecord(
            app_handle="app-1",
            id="id-1",
            identity="demo",
            name="Demo",
            bundle_id="org.demo",
            running=True,
            pid=100,
            app_id="org.demo",
            executable_path="/usr/bin/demo",
            icon_path=None,
        )

        fake_win = {
            "id": 1,
            "handle_id": 10,
            "identifier": 101,
            "pid": 100,
            "app_id": "org.demo",
            "process_name": "demo",
            "title": "Demo Window",
            "states": ["activated"],
            "activated": True,
            "minimized": False,
        }
        fake_catalog = [
            DesktopCatalogEntry(
                desktop_id="org.demo",
                name="Demo",
                wm_class="org.demo",
                exec_path="/usr/bin/demo",
                icon_name="demo",
                no_display=False,
            )
        ]
        fake_img = Image.new("RGB", (200, 120), color=(255, 255, 255))

        with patch("deepin_computer_use.dsh_helper.apps._build_desktop_catalog", return_value=fake_catalog), patch(
            "deepin_computer_use.dsh_helper.apps.list_windows", return_value=[fake_win]
        ), patch("deepin_computer_use.dsh_helper.apps.resolve_app", return_value=srv._apps["app-1"]), patch(
            "deepin_computer_use.dsh_helper.server.resolve_app", return_value=srv._apps["app-1"]
        ), patch(
            "deepin_computer_use.dsh_helper.server.list_windows", return_value=[fake_win]
        ), patch(
            "deepin_computer_use.dsh_helper.server.resolve_window_bounds",
            return_value=({"x": 100.0, "y": 100.0, "width": 200.0, "height": 120.0}, "atspi"),
        ), patch(
            "deepin_computer_use.dsh_helper.server.capture_window_image",
            return_value=(fake_img, {"backend": "mock"}),
        ), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None
        ), patch(
            "deepin_computer_use.dsh_helper.server.do_click", return_value={"dispatched": True}
        ), patch(
            "deepin_computer_use.dsh_helper.server.do_type_text", return_value={"dispatched": True}
        ), patch(
            "deepin_computer_use.dsh_helper.server.send_key_event", return_value=True
        ), patch(
            "deepin_computer_use.dsh_helper.server.get_active_window", return_value=("org.demo", "Demo Window")
        ), patch(
            "deepin_computer_use.dsh_helper.server.focus_window", return_value=True
        ):
            rc = srv.serve()
            assert rc == 0

        frames = [json.loads(ln) for ln in stdout.getvalue().splitlines() if ln.strip()]
        req_map = {r["id"]: r["method"] for r in requests}
        replies = {fr["id"]: fr for fr in frames if "id" in fr}
        assert len(replies) == len(requests)

        for fr in frames:
            _validate_envelope_frame(fr, schema)

        for req_id, method in req_map.items():
            rep = replies[req_id]
            assert "result" in rep, f"{method} returned error: {rep}"
            _validate_schema(rep["result"], x_methods[method]["result"], defs, path=f"$.{method}.result")

    def test_diagnostic_frames_on_success_and_input_error(self):
        schema = _load_schema()
        requests = [
            {"id": "d1", "method": "getState", "params": {"appHandle": "app-1"}},
            {"id": "d2", "method": "click", "params": {"appHandle": "missing-app", "windowId": "win-1", "x": 10, "y": 10}},
        ]
        stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        stdout = io.StringIO()
        srv = CuaHelperServer(stdin=stdin, stdout=stdout, enable_monitor=False)
        srv._apps["app-1"] = AppRecord(
            app_handle="app-1",
            id="id-1",
            identity="demo",
            name="Demo",
            bundle_id="org.demo",
            running=True,
            pid=100,
            app_id="org.demo",
            executable_path="/usr/bin/demo",
            icon_path=None,
        )

        with patch("deepin_computer_use.dsh_helper.server.list_windows", return_value=[]), patch(
            "deepin_computer_use.dsh_helper.accessibility._find_atspi_app", return_value=None
        ):
            rc = srv.serve()
            assert rc == 0

        frames = [json.loads(ln) for ln in stdout.getvalue().splitlines() if ln.strip()]
        for fr in frames:
            _validate_envelope_frame(fr, schema)

        diags = [fr for fr in frames if fr.get("type") == "diagnostic"]
        assert len(diags) == 2
        assert diags[0]["requestId"] == "d1" and diags[0]["stage"] == "atspi" and "errorCode" not in diags[0]
        assert diags[1]["requestId"] == "d2" and diags[1]["stage"] == "input" and diags[1]["errorCode"] == "APP_NOT_FOUND"
        # Diagnostic frames must precede their corresponding reply/error frame
        assert frames.index(diags[0]) < next(i for i, f in enumerate(frames) if f.get("id") == "d1")
        assert frames.index(diags[1]) < next(i for i, f in enumerate(frames) if f.get("id") == "d2")
