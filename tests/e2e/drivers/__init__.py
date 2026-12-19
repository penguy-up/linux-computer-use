"""stdio 驱动层：base 接口 + helper（NDJSON）/ mcp（JSON-RPC）两个实现。"""

from .base import Driver, DriverError, unsupported
from .helper import HelperDriver
from .mcp import McpDriver

__all__ = ["Driver", "DriverError", "unsupported", "HelperDriver", "McpDriver"]
