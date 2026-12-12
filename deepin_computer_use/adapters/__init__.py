"""Ecosystem adapters (trycua/cua compatible backend, etc.)."""

from .cua_backend import DeepinCuaComputer, DeepinCuaInterface

__all__ = [
    "DeepinCuaComputer",
    "DeepinCuaInterface",
]
