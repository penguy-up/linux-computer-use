# 真机 E2E harness（tests/e2e）

实现 docs/E2E_TEST_PLAN.md §2（口径）与 §4（架构）的核心：runner、步骤 DSL、
helper/MCP 两条 stdio 驱动、环境探针、宿主哨兵、报告与观测任务（T01–T09，
T03 不在本周范围）。任务数据与 DSL 语义分属 tasks/*.py（声明）与 steps.py
（解释器），双方以步骤名与参数键为契约。

## 目录

    tests/e2e/
      runner.py        # 调度：探针 → 桌面 → 驱动 → 任务×壳 → JSONL/报告
      steps.py         # 步骤 DSL 解释器 + Ctx + 角色归一 + 占位符
      envprobe.py      # host_probe / desktop_probe / synth_caps / 几何
      sentinel.py      # 宿主哨兵（窗口签名/活动窗口/剪贴板 → disturbance 归因）
      report.py        # 汇总 + Markdown（SKIP 清单首行、p50/p95）
      drivers/base.py  # Driver 抽象与 Node 约定
      drivers/helper.py   # NDJSON 协议客户端（python -m deepin_computer_use.dsh_helper）
      drivers/mcp.py      # JSON-RPC 客户端（python -m deepin_computer_use）
      tasks/__init__.py   # TASKS/BY_ID/register/SMOKE + 容错导入
      tasks/observation.py# T01 T02 T04 T05 T06 T07 T08 T09
      fixtures/           # fixture 应用（独立实现者维护）
      custom/             # 需自定义逻辑的任务（后续周）
      out/                # 运行产物（e2e-results.jsonl / REPORT.md / runtime）

## 用法（仓库根目录）

    # 冒烟（Tier B，隔离桌面，双壳）
    python3 tests/e2e/runner.py --tier B --desktop isolated --shell both --smoke --json \
        --runtime-dir tests/e2e/out/runtime

    # 只跑观测任务的截图组
    python3 tests/e2e/runner.py --tier B --desktop isolated --shell both --only T00,T01,T02

    # host 模式（当前登录会话，会打扰用户，不可无人值守）
    python3 tests/e2e/runner.py --tier C --desktop host --shell both --only T05

退出码：0 正常；1 有 ERROR 或探针/桌面失败；2 成功率 < --min-success；3 用法错误。
结果：--out（默认 tests/e2e/out/e2e-results.jsonl）逐行一条记录；REPORT.md 写在同目录。

## 口径（§2）

- 四态 PASS / FAIL / SKIP_ENV（注明缺什么）/ ERROR（基础设施），外加 SKIP_SHELL；
- 成功率 = PASS / (PASS + FAIL)，T00 与 SKIP 不进分母；首次尝试定成败，不重试；
- 打扰 = 哨兵变更（windows/active/clipboard），逐条归因记录在 disturbances；
- 延迟 p50/p95 复用 benchmark.compute_percentiles（screenshot / tree / list_windows）。

## 任务声明契约（tasks/*.py）

    register({
      "id": "T10", "group": "semantic", "title": "...",
      "tiers": ["A","B","C"], "shells": ["helper","mcp"],
      "requires": ["atspi"],          # ⊂ caps 键集，见 envprobe._CAP_KEYS
      "fixture": "dialog",            # 可选；别名由 fixtures.resolve 解析
      "fixture_args": ["--delay-ms", "1000"],  # 可选，透传 fixtures.launch
      "steps": [...], "teardown": [...],
    })

步骤编码支持 {"step": name, ...args}、{"op": name, ...args}、{name: {...args}}。
占位符：{token} = 每任务 8 位 hex；{app} = fixture 应用名。

角色匹配做了归一（fixtures 实测口径）：比较前 lower+strip，且
button ≡ push button、entry ≡ text、password ≡ password text。

## 步骤 DSL（steps.py）

app / tree / find / set_value / invoke / select_text / expect_value /
expect_text / expect_redacted / expect_blocked / expect_error / screenshot /
type_text / paste / press_key / find_text / wait_for_text /
wait_for_screen_change / virtual_ocr_nodes / minimize / focus / close /
wait_window / expect_active / expect_window_gone / sentinel_unchanged / sleep /
isolated_desktop / isolated_launch / stop_desktop。

约定：窗口管理（minimize/close/focus/wait_window/expect_active/
expect_window_gone）、OCR 三步（find_text/wait_for_text/wait_for_screen_change）
与 click_* 一律优先 MCP 驱动——即使任务 shells=["helper"]；runner 未加载 MCP
（--shell helper）时该步抛 StepFailure(step, "needs mcp driver")。teardown 总是
执行，失败只记 warning，不影响任务结果。

## 与计划书假设不符的协议事实（已如实适配）

1. helper 协议 v1 的 screenshot 与 listWindows 都要求 appHandle（window-scoped），
   协议没有全屏截图方法 → 全屏截图（T01/T02）仅 MCP 壳可测；helper 壳无
   app/window 的截图请求抛 UNSUPPORTED。全局窗口列表由 listApps+listWindows 合并。
2. helper 没有 minimize/close/OCR/点击/隔离桌面对应方法 → DriverError(code=
   "UNSUPPORTED")；get_active_window 通过 listApps+getState(focusedWindowId) 扫描。
3. MCP screenshot 的 content 是 [image, text-meta] 两段（不是 content[0].text
   的 JSON）；isError 时错误码从文本提取（如 WINDOW_MINIMIZED）。
4. MCP get_accessibility_tree 节点字段是 id（整数）；text 字段由
   atspi/tree.py 的 Text 接口预览提供（截断 200 字符，密码节点强制空串、
   不触碰 Text/Value 接口）→ expect_value/expect_text 双壳可测。
5. MCP 无 paste 工具 → 以 type_text(method=clipboard)（Ctrl+V）等价实现；
   MCP 无 selectText 工具 → mcp.select_text 抛 UNSUPPORTED。
6. MCP wait_for_text 的参数是 timeout_s（秒）、query；press_key 是 key_combo
   单串（modifiers 以 + 拼接）；find_text/wait_for_text 的参数是 query 而非 text。
7. MCP screenshot 默认 max_width/max_height=1920/1080 会把大于该尺寸的全屏图
   二次缩放，破坏 align_logical 口径 → harness 全屏时放开到 8192。
8. MCP screenshot 对最小化窗口没有 WINDOW_MINIMIZED 防护（那是 helper 专属
   fail-closed 路径）→ T04 在 MCP 壳如实 FAIL/ERROR，属预期口径差异。

## 已知边界

- T04 的窗口步骤依赖 MCP；--shell helper 时该任务 FAIL（needs mcp driver），
  这是契约行为而非缺陷。
- 隔离模式下哨兵观测的是隔离桌面自身（socket_path 指向桌面），零打扰口径
  以隔离桌面内为准；host 模式才观测真实宿主。
- uinput/急停/坐标点击组任务（T15–T19/T33–T37）不在本周交付范围。
