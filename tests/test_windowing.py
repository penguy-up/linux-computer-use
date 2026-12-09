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
