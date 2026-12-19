"""隔离组任务 T29/T32（docs/E2E_TEST_PLAN.md §3，本周只含这两项）。

断言由 harness 的 ``isolated_desktop`` 步骤完成（success 且 protocols 与
环境探针一致），本模块只编排步骤：

- T29：``isolated_desktop`` 建桌面（结果进 ctx.desktop），teardown
  ``stop_desktop`` 清理；
- T32：steps 内完成建桌面 + 停桌面（验证进程组与 socket 清理），
  teardown 留空（桌面已在步骤内停止）。

不定义 T30/T31/T33–T37（下周范围）。
"""

from . import register

register({
    "id": "T29",
    "group": "isolation",
    "title": "create_isolated_desktop（protocols 与探针一致）",
    "tiers": ["A", "B", "C"],
    "shells": ["mcp"],
    "requires": [],
    "steps": [
        {"step": "isolated_desktop", "backend": "auto"},
    ],
    "teardown": [
        {"step": "stop_desktop"},
    ],
})

register({
    "id": "T32",
    "group": "isolation",
    "title": "stop_isolated_desktop 清理（进程组与 socket）",
    "tiers": ["A", "B", "C"],
    "shells": ["mcp"],
    "requires": [],
    "steps": [
        {"step": "isolated_desktop", "backend": "auto"},
        {"step": "stop_desktop"},
    ],
    "teardown": [],
})