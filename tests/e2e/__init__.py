"""真机 E2E harness（docs/E2E_TEST_PLAN.md §2/§4）。

包结构：

- ``runner.py``   任务调度 / fixture 生命周期 / JSONL 与报告；
- ``steps.py``    步骤 DSL 与任务上下文（Ctx）；
- ``drivers/``    helper（NDJSON）与 MCP（JSON-RPC）两条 stdio 驱动；
- ``envprobe.py`` 宿主 / 隔离桌面探针与能力合成；
- ``sentinel.py`` 宿主哨兵（推广 scripts/test_isolated_e2e.py）；
- ``report.py``   Markdown 报告与汇总；
- ``tasks/``      声明式任务集（observation/semantic/keyboard/window/isolation）；
- ``fixtures/``   fixture 应用（另一实现者维护）；
- ``custom/``     需自定义逻辑的任务（后续周）。
"""
