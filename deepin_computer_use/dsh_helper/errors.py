"""Structured error types for the DSH CUA native helper."""

from __future__ import annotations


class HelperError(Exception):
    """Machine-readable native error mapped directly to dsh-cua wire error frames."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
