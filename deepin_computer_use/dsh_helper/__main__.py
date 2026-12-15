"""CLI entrypoint for `python3 -m deepin_computer_use.dsh_helper`."""

from __future__ import annotations

import sys

from .server import CuaHelperServer


def main() -> int:
    server = CuaHelperServer()
    return server.serve()


if __name__ == "__main__":
    raise SystemExit(main())
