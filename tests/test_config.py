"""Test configuration and executable discovery."""

from __future__ import annotations

import os
from pathlib import Path

from deepin_computer_use import config


def test_find_executable_prefers_system_path(monkeypatch, tmp_path):
    fake_sys = tmp_path / "sys_bin" / "grim"
    fake_sys.parent.mkdir(parents=True)
    fake_sys.write_text("#!/bin/sh\n")
    fake_sys.chmod(0o755)

    monkeypatch.setattr(config.shutil, "which", lambda name: str(fake_sys) if name == "grim" else None)
    assert config.find_executable("grim") == str(fake_sys)


def test_find_executable_skips_bundled_on_non_x86_64(monkeypatch, tmp_path):
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(config.os.path, "isfile", lambda p: False)
    monkeypatch.setattr(config.platform, "machine", lambda: "aarch64")

    # Even if BUNDLED_BIN_DIR/grim exists, aarch64 must not pick x86-64 binary
    assert config.find_executable("grim") is None


def test_find_executable_uses_bundled_on_x86_64(monkeypatch, tmp_path):
    bundled_dir = tmp_path / "bin"
    bundled_dir.mkdir()
    bundled_grim = bundled_dir / "grim"
    bundled_grim.write_text("#!/bin/sh\n")
    bundled_grim.chmod(0o755)

    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    monkeypatch.setattr(config.os.path, "isfile", lambda p: False)
    monkeypatch.setattr(config, "BUNDLED_BIN_DIR", bundled_dir)
    monkeypatch.setattr(config.platform, "machine", lambda: "x86_64")

    assert config.find_executable("grim") == str(bundled_grim)
