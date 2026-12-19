"""观测组任务 T01–T09（docs/E2E_TEST_PLAN.md §3；本周范围，不含 T03）。

成功谓词内嵌于步骤：尺寸断言在 screenshot(expect_logical)（几何来自
envprobe.desktop_geometry）、体积断言在 screenshot(max_bytes)、树断言在
tree(min_nodes/roles)、OCR 断言在 find_text(in_bounds_of) /
wait_for_text / wait_for_screen_change / virtual_ocr_nodes。
"""

from . import register

register({
    # helper 协议 v1 的 screenshot 为 window-scoped（要求 appHandle+windowId），
    # 协议没有全屏截图方法 → 本任务仅 MCP 壳。
    "id": "T01",
    "group": "observation",
    "title": "全屏截图 PNG：尺寸=逻辑分辨率且坐标口径一致",
    "tiers": ["A", "B", "C"],
    "shells": ["mcp"],
    "requires": [],
    "steps": [
        {"step": "screenshot", "format": "png", "expect_logical": True},
    ],
    "teardown": [],
})

register({
    "id": "T02",
    "group": "observation",
    "title": "全屏截图 JPEG 体积上限（质量阶梯生效）",
    "tiers": ["A", "B", "C"],
    "shells": ["mcp"],
    "requires": [],
    "steps": [
        {"step": "screenshot", "format": "jpeg", "max_bytes": 200000},
    ],
    "teardown": [],
})

register({
    "id": "T04",
    "group": "observation",
    "title": "最小化窗口截图 fail-closed（WINDOW_MINIMIZED）",
    "tiers": ["A", "B", "C"],
    "shells": ["helper", "mcp"],
    "requires": [],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "minimize", "window": "{app}"},
        {"step": "expect_error", "action": "screenshot", "code": "WINDOW_MINIMIZED", "window": "{app}"},
    ],
    "teardown": [
        {"step": "focus", "window": "{app}"},
    ],
})

register({
    # 下限 6 而非 8：GTK dialog 实测 AT-SPI 树为 7 节点；8 是按 Qt 估的
    # （Qt 版还带 Slider/List 两个控件，节点更多）。
    "id": "T05",
    "group": "observation",
    "title": "AT-SPI 树：≥6 节点，含 text/button/label/password 角色",
    "tiers": ["A", "B", "C"],
    "shells": ["helper", "mcp"],
    "requires": ["atspi"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {
            "step": "tree",
            "min_nodes": 6,
            "roles": ["text", "push button", "label", "password text"],
        },
    ],
    "teardown": [],
})

register({
    "id": "T06",
    "group": "observation",
    "title": "稀疏树 OCR 虚拟节点（剔除标题栏）",
    "tiers": ["A", "B", "C"],
    "shells": ["helper"],
    "requires": ["atspi", "ocr"],
    "fixture": "sparse_canvas",
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "sleep", "ms": 1500},
        {"step": "virtual_ocr_nodes", "min": 1},
    ],
    "teardown": [],
})

register({
    "id": "T07",
    "group": "observation",
    "title": "find_text：坐标落在目标控件 bounds 内",
    "tiers": ["A", "B", "C"],
    "shells": ["mcp"],
    "requires": ["ocr"],
    "fixture": "dialog",
    "steps": [
        {"step": "app", "query": "{app}"},
        {
            "step": "find_text",
            "text": "{token}",
            "in_bounds_of": {"role": "text", "name": "NameField"},
        },
    ],
    "teardown": [],
})

register({
    "id": "T08",
    "group": "observation",
    "title": "wait_for_text 延迟渲染（fixture 1s 后绘制）",
    "tiers": ["A", "B", "C"],
    "shells": ["mcp"],
    "requires": ["ocr"],
    "fixture": "sparse_canvas",
    "fixture_args": ["--delay-ms", "1000"],
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "wait_for_text", "text": "{token}", "timeout_ms": 6000},
    ],
    "teardown": [],
})

register({
    # runner 固定先做 1s fixture 存活观察，wait 起点约在 launch+1.6s；
    # 不延迟首绘时 phase1/phase2 都落在 wait 开始前 → 检测不到变化（实测）。
    # 与 T08 同口径：--delay-ms 把首绘触发挪进 wait 窗口，谓词本身不变。
    "id": "T09",
    "group": "observation",
    "title": "wait_for_screen_change：触发后超时内返回",
    "tiers": ["A", "B", "C"],
    "shells": ["mcp"],
    "requires": ["ocr"],
    "fixture": "sparse_canvas",
    "fixture_args": ["--delay-ms", "2000"],
    "steps": [
        {"step": "app", "query": "{app}"},
        {"step": "sleep", "ms": 500},
        {"step": "wait_for_screen_change", "timeout_ms": 6000},
    ],
    "teardown": [],
})
