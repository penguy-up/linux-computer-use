"""Test configuration and multi-arch executable discovery."""

from __future__ import annotations

from pathlib import Path

from deepin_computer_use import config


def test_find_executable_prefers_system_path(monkeypatch, tmp_path):
    fake_sys = tmp_path / "sys_bin" / "grim"
    fake_sys.parent.mkdir(parents=True)
    fake_sys.write_text("#!/bin/sh\n")
    fake_sys.chmod(0o755)

    monkeypatch.setattr(config.shutil, "which", lambda name: str(fake_sys) if name == "grim" else None)
    assert config.find_executable("grim") == str(fake_sys)


def test_find_executable_falls_back_to_standard_dirs(monkeypatch, tmp_path):
    fake_home = tmp_path / "home"
    local_bin = fake_home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    fake_grim = local_bin / "grim"
    fake_grim.write_text("#!/bin/sh\n")
    fake_grim.chmod(0o755)

    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(config.Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(
        config.os.path,
        "isfile",
        lambda p: Path(p) == fake_grim,
    )
    monkeypatch.setattr(config.os, "access", lambda p, mode: Path(p) == fake_grim)

    assert config.find_executable("grim") == str(fake_grim)


def test_find_executable_returns_none_when_absent_across_arches(monkeypatch):
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(config.os.path, "isfile", lambda p: False)
    assert config.find_executable("nonexistent-tool") is None
