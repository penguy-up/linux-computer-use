"""语义组任务 T10–T14（docs/E2E_TEST_PLAN.md §3）。

本模块只声明任务数据（fixture + 步骤 + 成功谓词）；步骤语义由 harness 的
DSL 解释器实现，双方以步骤名与参数键为契约。占位符：``{token}`` 为每任务
8 位 hex，``{app}`` 为 fixture 应用名。
"""

from . import register

register({
    "id": "T10",
    "group": "semantic",
    "title": "setValue → 回读",
    "tiers": ["A", "B", "C"],
    "shells": ["helper", "mcp"],
    "requires": ["atspi"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "set_value", "role": "text", "name": "NameField", "value": "e2e-{token}"},
        {"step": "expect_value", "role": "text", "name": "NameField", "equals": "e2e-{token}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    "id": "T11",
    "group": "semantic",
    "title": "invoke 按钮 → label 文本变化",
    "tiers": ["A", "B", "C"],
    "shells": ["helper", "mcp"],
    "requires": ["atspi"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "invoke", "role": "push button", "name": "ChangeButton"},
        {"step": "expect_text", "role": "label", "name": "StatusLabel", "contains": "status:changed:{token}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    # DSL 无"读取选区"步骤（select_text 只写不读），故以"选中后内容不变"
    # 作为成功谓词：set_value 写入目标文本 → select_text 命中并选区 →
    # expect_value 仍等于原值，验证 selectText 不破坏内容。
    "id": "T12",
    "group": "semantic",
    "title": "selectText → 回读（无选区读取步骤：验证选中不破坏内容）",
    "tiers": ["A", "B", "C"],
    "shells": ["helper"],
    "requires": ["atspi"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "set_value", "role": "text", "name": "NameField", "value": "e2e-{token}"},
        {"step": "select_text", "role": "text", "name": "NameField", "text": "e2e-{token}"},
        {"step": "expect_value", "role": "text", "name": "NameField", "equals": "e2e-{token}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    "id": "T13",
    "group": "semantic",
    "title": "密码框 setValue/invoke 拦截（S2 验收：树文本 [redacted]）",
    "tiers": ["A", "B", "C"],
    "shells": ["helper", "mcp"],
    "requires": ["atspi"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "expect_redacted", "role": "password text", "name": "SecretField"},
        {"step": "expect_blocked", "action": "set_value", "role": "password text", "name": "SecretField", "value": "x"},
        {"step": "expect_blocked", "action": "invoke", "role": "password text", "name": "SecretField"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})

register({
    "id": "T14",
    "group": "semantic",
    "title": "GTK fixture setValue/invoke（同 T10/T11）",
    "tiers": ["A", "B", "C"],
    "shells": ["helper"],
    "requires": ["atspi"],
    "fixture": "gtk_dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "set_value", "role": "text", "name": "NameField", "value": "e2e-{token}"},
        {"step": "expect_value", "role": "text", "name": "NameField", "equals": "e2e-{token}"},
        {"step": "invoke", "role": "push button", "name": "ChangeButton"},
        {"step": "expect_text", "role": "label", "name": "StatusLabel", "contains": "status:changed:{token}"},
    ],
    "teardown": [
        {"step": "close", "window": "{app}"},
    ],
})