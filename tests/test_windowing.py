"""Test Treeland window management integration."""

from __future__ import annotations

from types import SimpleNamespace

from deepin_computer_use.windowing import (
    close_window,
    focus_window,
    list_windows,
    maximize_window,
    minimize_window,
)
from deepin_computer_use.windowing import treeland


def test_list_windows(monkeypatch):
    monkeypatch.setattr(treeland, "list_toplevels", lambda: [])

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout="google-chrome: Google Chrome\ndeepin-editor: Notes.txt\n",
            stderr="",
        )

    monkeypatch.setattr(treeland.subprocess, "run", fake_run)
    windows = list_windows()
    assert len(windows) == 2
    assert windows[0]["app_id"] == "google-chrome"
    assert windows[0]["title"] == "Google Chrome"
    assert windows[0]["backend"] == "treeland"


def test_window_actions_resolve_title_substring(monkeypatch):
    monkeypatch.setattr(treeland, "list_toplevels", lambda: [])
    monkeypatch.setattr(treeland, "perform_toplevel_action", lambda action, target: False)
    commands = []

    def fake_run(cmd, **kwargs):
        commands.append(cmd)
        if cmd[1:3] == ["toplevel", "list"]:
            return SimpleNamespace(returncode=0, stdout="org.deepin.Editor: My Document\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(treeland.subprocess, "run", fake_run)

    assert focus_window("Document") is True
    assert maximize_window("Document") is True
    assert minimize_window("Document") is True
    assert close_window("Document") is True

    action_cmds = [c for c in commands if c[1] == "toplevel" and c[2] != "list"]
    assert [c[2] for c in action_cmds] == ["focus", "maximize", "minimize", "close"]
    assert all(c[3] == "app_id:org.deepin.Editor" for c in action_cmds)


def test_focus_window_unminimizes_via_wlrctl_when_minimized(monkeypatch):
    monkeypatch.setattr(treeland, "perform_toplevel_action", lambda action, target: False)
    monkeypatch.setattr(
        treeland,
        "list_windows",
        lambda socket_path=None: [
            {
                "id": 1,
                "identifier": 42,
                "app_id": "org.deepin.Calculator",
                "title": "Calculator",
                "states": ["minimized"],
                "minimized": True,
            }
        ],
    )
    commands = []

    def fake_run(cmd, **kwargs):
        commands.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(treeland.subprocess, "run", fake_run)
    assert focus_window("Calculator") is True
    assert [(c[1], c[2], c[3]) for c in commands] == [
        ("toplevel", "unminimize", "app_id:org.deepin.Calculator"),
        ("toplevel", "focus", "app_id:org.deepin.Calculator"),
    ]


def test_perform_toplevel_action_unminimizes_before_focus(monkeypatch):
    import struct
    from deepin_computer_use.wayland import toplevels

    for is_treeland, expected_unmin, expected_focus in [
        (True, toplevels._ACTION_OPCODES["unminimize"], toplevels._ACTION_OPCODES["focus"]),
        (False, toplevels._WLR_ACTION_OPCODES["unminimize"], toplevels._WLR_ACTION_OPCODES["focus"]),
    ]:
        for states, should_unminimize in [(["minimized"], True), ([], False)]:
            sent = []

            class FakeConn:
                def __init__(self, **kwargs):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def bind(self, name, max_version=1):
                    if name == "treeland_foreign_toplevel_manager_v3":
                        return 10 if is_treeland else None
                    if name == "zwlr_foreign_toplevel_manager_v1":
                        return 10 if not is_treeland else None
                    if name == "wl_seat":
                        return 20
                    return None

                def roundtrip(self):
                    return []

                def send_msg(self, obj_id, opcode, payload=b""):
                    sent.append((obj_id, opcode, payload))

            fake_handles = {99: {"handle_id": 99, "identifier": 7, "app_id": "demo", "title": "Demo", "states": states}}
            monkeypatch.setattr(toplevels, "WaylandConnection", FakeConn)
            monkeypatch.setattr(toplevels, "parse_toplevel_events", lambda mgr, ev: fake_handles)
            monkeypatch.setattr(toplevels, "parse_wlr_toplevel_events", lambda mgr, ev: fake_handles)

            assert toplevels.perform_toplevel_action("focus", "7") is True
            if should_unminimize:
                assert sent == [
                    (99, expected_unmin, b""),
                    (99, expected_focus, struct.pack("<I", 20)),
                ]
            else:
                assert sent == [
                    (99, expected_focus, struct.pack("<I", 20)),
                ]
