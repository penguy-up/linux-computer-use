"""Deepin OS V25 (Treeland Wayland) Computer Use MCP Server."""

from importlib.metadata import PackageNotFoundError, version as _pkg_version

try:
    __version__ = _pkg_version("deepin-computer-use")
except PackageNotFoundError:
    __version__ = "1.9.0-rc1"

__author__ = "penguy-up"
