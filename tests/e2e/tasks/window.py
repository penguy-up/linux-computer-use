"""窗口组任务 T25–T28（docs/E2E_TEST_PLAN.md §3）。

只声明任务数据；步骤语义由 harness 的 DSL 解释器实现。注意：T28 的
``close`` 只出现在 steps 里，teardown 留空——close 后窗口已不存在，
teardown 里的 close 必须能容忍（DSL 约定 close 幂等），但把 close 移出
teardown 可避免把"关已关的窗"误记为打扰/错误。
"""

from . import register

register({
    "id": "T25",
    "group": "window",
    "title": "启动 + wait_for_window + 激活确认",
    "tiers": ["A", "B", "C"],
    "shells": ["helper", "mcp"],
    "requires": [],
    "fixture": "dialog",
    "steps": [
        {"step": "wait_window", "window": "{app}", "timeout_ms": 8000},
        {"step": "app", "query": "{app}"},
        {"step": "expect_active", "window": "{app}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    "id": "T26",
    "group": "window",
    "title": "focus_window → 活动窗口为目标",
    "tiers": ["A", "B", "C"],
    "shells": ["helper"],
    "requires": [],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "focus", "window": "{app}"},
        {"step": "expect_active", "window": "{app}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    # DSL 无"期望状态 minimized"步骤：最小化后以 screenshot 必然失败
    # （fail-closed 返回 WINDOW_MINIMIZED）作为最小化状态的观察手段，
    # 再 focus 恢复并确认重新激活。
    "id": "T27",
    "group": "window",
    "title": "最小化 → 聚焦自动恢复（以 WINDOW_MINIMIZED 观察最小化）",
    "tiers": ["A", "B", "C"],
    "shells": ["helper"],
    "requires": [],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "minimize", "window": "{app}"},
        {"step": "sleep", "ms": 500},
        {"step": "expect_error", "action": "screenshot", "code": "WINDOW_MINIMIZED", "window": "{app}"},
        {"step": "focus", "window": "{app}"},
        {"step": "expect_active", "window": "{app}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    "id": "T28",
    "group": "window",
    "title": "close_window → 窗口消失",
    "tiers": ["A", "B", "C"],
    "shells": ["helper", "mcp"],
    "requires": [],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "wait_window", "window": "{app}", "timeout_ms": 8000},
        {"step": "close", "window": "{app}"},
        {"step": "expect_window_gone", "window": "{app}", "timeout_ms": 5000},
    ],
    "teardown": [],
})