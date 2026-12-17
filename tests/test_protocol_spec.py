"""Protocol contract tests validating Python helper and TS plugin against protocol/dsh-helper.v1.json."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

from deepin_computer_use.dsh_helper.apps import AppRecord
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


def _validate_envelope_frame(frame: Dict[str, Any], schema: Dict[str, Any]) -> None:
    defs = schema["$defs"]
    if frame.get("type") == "diagnostic":
        d_def = defs["DiagnosticFrame"]
        allowed = set(d_def["properties"].keys())
        required = set(d_def["required"])
        assert set(frame.keys()).issubset(allowed), f"Unexpected diagnostic keys: {set(frame.keys()) - allowed}"
        assert required.issubset(frame.keys()), f"Missing diagnostic keys: {required - set(frame.keys())}"
        stages = d_def["properties"]["stage"]["enum"]
        assert frame["stage"] in stages, f"Unexpected stage: {frame['stage']}"
        assert isinstance(frame["elapsedMs"], (int, float)) and frame["elapsedMs"] >= 0
        return

    if frame.get("type") == "prepare":
        p_def = defs["PrepareFrame"]
        allowed = set(p_def["properties"].keys())
        required = set(p_def["required"])
        assert set(frame.keys()).issubset(allowed)
        assert required.issubset(frame.keys())
        assert isinstance(frame["wait"], bool)
        return

    if "error" in frame:
        e_def = defs["ErrorFrame"]
        assert set(frame.keys()) == set(e_def["required"])
        err = frame["error"]
        assert set(err.keys()) == set(defs["ErrorObject"]["required"])
        assert isinstance(err["code"], str) and len(err["code"]) >= 1
        assert isinstance(err["message"], str)
        return

    r_def = defs["ResponseFrame"]
    assert set(frame.keys()) == set(r_def["required"]), f"Invalid response keys: {frame.keys()}"
    assert isinstance(frame["id"], str)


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
        ):
            assert key in schema["$defs"]
            assert schema["$defs"][key].get("additionalProperties") is False

        schema_methods = schema["x-public-methods"]
        ts_methods = _extract_ts_methods()
        assert schema_methods == _ALL_METHODS
        assert set(ts_methods) == set(schema_methods)
        assert len(ts_methods) == len(schema_methods) == 25
        assert len(schema["x-native-only-methods"]) == 6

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

        assert frames[0]["id"] == "r1" and frames[0]["result"]["platform"] == "linux"
        assert frames[1]["id"] == "r2" and "captureAvailable" in frames[1]["result"]
        assert frames[2]["id"] == "r3" and frames[2]["result"] == []
        assert frames[3]["id"] == "r4" and frames[3]["error"]["code"] == "UNSUPPORTED_METHOD"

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
