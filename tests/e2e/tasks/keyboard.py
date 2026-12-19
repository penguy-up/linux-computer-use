"""键盘组任务 T20–T23（docs/E2E_TEST_PLAN.md §3）。

只声明任务数据；步骤语义由 harness 的 DSL 解释器实现。键盘任务全部以
NameField 回读为成功谓词：先 ``set_value`` 清空/铺底，再注入输入。
"""

from . import register

register({
    "id": "T20",
    "group": "keyboard",
    "title": "type_text ASCII → 回读一致",
    "tiers": ["A", "B", "C"],
    "shells": ["helper", "mcp"],
    "requires": ["atspi"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "set_value", "role": "text", "name": "NameField", "value": ""},
        {"step": "type_text", "text": "hello-{token}"},
        {"step": "expect_value", "role": "text", "name": "NameField", "equals": "hello-{token}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    "id": "T21",
    "group": "keyboard",
    "title": "type_text 中文 → 回读一致（粘贴路径）",
    "tiers": ["A", "B", "C"],
    "shells": ["helper"],
    "requires": ["atspi"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "set_value", "role": "text", "name": "NameField", "value": ""},
        {"step": "type_text", "text": "中文测试{token}"},
        {"step": "expect_value", "role": "text", "name": "NameField", "equals": "中文测试{token}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    "id": "T22",
    "group": "keyboard",
    "title": "paste 粘贴 → 回读一致",
    "tiers": ["A", "B", "C"],
    "shells": ["helper"],
    "requires": ["atspi"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "set_value", "role": "text", "name": "NameField", "value": "before"},
        {"step": "paste", "text": "pasted-{token}"},
        {"step": "expect_value", "role": "text", "name": "NameField", "equals": "pasted-{token}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    # DSL 无"读取选区"步骤，无法直接断言"选区非空"；以 Ctrl+A 全选 +
    # BackSpace 后回读为空来验证组合键生效。
    "id": "T23",
    "group": "keyboard",
    "title": "press_key Ctrl+A（无选区读取步骤：Ctrl+A + BackSpace 清空验证）",
    "tiers": ["A", "B", "C"],
    "shells": ["helper"],
    "requires": ["atspi"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "set_value", "role": "text", "name": "NameField", "value": "abcdef"},
        {"step": "press_key", "key": "ctrl+a"},
        {"step": "press_key", "key": "BackSpace"},
        {"step": "expect_value", "role": "text", "name": "NameField", "equals": ""},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})