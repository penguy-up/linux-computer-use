"""声明式任务集注册表（docs/E2E_TEST_PLAN.md §2.1、§3）。

任务 = 声明式用例：fixture + 步骤序列 + 成功谓词（内嵌于步骤）+ 标签
（tiers / shells / requires）。本模块只提供注册表与容错导入——具体任务在
子模块（observation/semantic/keyboard/window/isolation）里通过 register()
注册；未落盘的子模块静默跳过，便于分周交付。
"""

from __future__ import annotations

import importlib
from typing import Any, Dict, List

TASKS: List[Dict[str, Any]] = []
BY_ID: Dict[str, Dict[str, Any]] = {}

# PR smoke 集（§5 门禁：T00 + 观测/语义/键盘/窗口/隔离各取代表）
SMOKE = ["T00", "T01", "T02", "T05", "T10", "T11", "T20", "T25", "T29", "T32"]

_VALID_REQUIRES = frozenset(
    {
        "atspi",
        "ocr",
        "uinput",
        "drm",
        "virtual_pointer",
        "xwayland",
        "live_session",
        "mcp_driver",
    }
)


def register(task: Dict[str, Any]) -> Dict[str, Any]:
    """注册一个任务；id 重复抛 ValueError（fail-fast，防双注册）。"""
    tid = task.get("id")
    if not tid or not isinstance(tid, str):
        raise ValueError("task missing string id: " + repr(task))
    if tid in BY_ID:
        raise ValueError("duplicate task id: " + tid)
    for req in task.get("requires") or []:
        if req not in _VALID_REQUIRES:
            raise ValueError("task " + tid + " has unknown requires entry: " + repr(req))
    BY_ID[tid] = task
    TASKS.append(task)
    return task


# 容错导入：任务子模块按周交付，缺谁的只跳过谁。
for _m in ("observation", "semantic", "keyboard", "window", "isolation"):
    try:
        importlib.import_module(__name__ + "." + _m)
    except ImportError:
        pass

__all__ = ["TASKS", "BY_ID", "register", "SMOKE"]
