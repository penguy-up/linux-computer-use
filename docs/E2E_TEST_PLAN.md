# 真机 E2E 任务集（E1）：分层承载、口径与落地计划

> 适用：v1.9.0 E1（首位交付）。目的：让“成功率 / 打扰次数 / 急停耗时”从“未测量”变成同口径、可复现、有看板的数字。上位依据：[PROJECT_CHARTER.md](PROJECT_CHARTER.md) §3.3 E1、§3.2 S2–S4；排期见 [EVOLUTION_ROADMAP.md](EVOLUTION_ROADMAP.md) §三。本文是 E1 的单一真源：口径变更须在此修订。

## 0. 本机现状（2026-12-19，`--doctor`，Deepin 27 / 6.18.67 / eDP-1 1706×1066@1.5）

设计以能力而非假设为依据。维护者真机当日体检：

| 能力 | 状态 | 对 E1 的含义 |
| --- | --- | --- |
| 原生全屏采集 `ext_image_copy_capture_v1` | ✅ | 观测任务可在 Tier C 跑 |
| 后台单窗抓帧（DMA-BUF） | ⚠️ 无 `/dev/dri/renderD*`，退化为 SHM-only | 单窗任务在真机当前只能 `SKIP_ENV`，需 `render` 组 + `libgbm` |
| 宿主指针 `/dev/uinput` | ⚠️ 设备节点不存在（模块未加载），且不在 `input` 组 | 指针与急停在真机当前**不可测**；`setup_permissions.sh` 不 `modprobe`，设备缺失时 `set -e` 直接失败 |
| 隔离桌面 | ✅ 仅 `treeland`（无 `zwlr_virtual_pointer`） | 隔离指针需装 `labwc`/`sway`；本机 `grim`/`sway`/`weston` 均未装 |
| AT-SPI | ✅ 25 个应用；`QT_LINUX_ACCESSIBILITY_ALWAYS_ON` 未全局设置 | 预启动 Qt/DTK 应用树可能稀疏，fixture 由 harness 拉起并注入 |
| OCR | ✅ RapidOCR | 稀疏树兜底路径可测 |

> 结论：E1 第一个任务必须是**环境探针**，所有依赖缺失能力的任务报 `SKIP_ENV` 而非 `FAIL`；“交付补洞”（v1.9）须同时修 `setup_permissions.sh`（加载模块、`/etc/modules-load.d`、`render` 组）。

## 1. 分层承载

| Tier | 承载 | 会话 / 合成器 | 能测 | 不能测 | 频率 |
| --- | --- | --- | --- | --- | --- |
| **A** | GitHub Actions `ubuntu-24.04`（自托管前的过渡） | `labwc` headless（`WLR_BACKENDS=headless` `WLR_RENDERER=pixman` `WLR_LIBINPUT_NO_DEVICES=1`，与 `isolation/session.py` 一致）+ `dbus-run-session` + `at-spi2-core` + `python3-gi` + PyQt5 / GTK3 fixture | wlr 系协议客户端、`zwp_virtual_keyboard`、`zwlr_virtual_pointer`、AT-SPI 语义（fixture）、OCR、窗口逻辑（降级路径）、`grim` 兜底、隔离、HITL | Treeland 专有 globals、`ext_image_copy_capture` 原生路径、`/dev/uinput`、`/dev/input` 急停、DMA-BUF 单窗、DDE 启动器 | PR smoke + nightly 全量 |
| **B** | Deepin 27 VM / 自托管 runner（label `deepin27-headless`） | headless `treeland`（可加装 `labwc`）；guest 内 `modprobe uinput`、`input` 组 | 全部 Treeland 专有协议、`uinput` 指针、急停（uinput 键盘模拟）、`inputGap`、隔离全链路、XWayland | 真实 DRM/DMA-BUF（视 GPU 直通）、真实用户打扰 | nightly 全量 |
| **C** | 维护者真机 live 会话 | 当前登录的 Treeland | DMA-BUF 单窗（修好权限后）、真实 DDE 应用（deepin-terminal / dde-file-manager）、CursorGuard、真实物理急停、真实用户打扰 | 不可无人值守（会打扰用户） | 手动 / 发版前 |

Tier 不是替代关系：A 守协议客户端与护栏不回退，B 守 Treeland 目标态，C 提供真实打扰与急停样本。**跨 Tier 不比较数字**（环境指纹不同）。

## 2. 口径

### 2.1 任务与结果四态
- 任务 = 声明式用例：fixture + 步骤序列 + 成功谓词 + 零打扰谓词 + 标签（原语 / 壳 / Tier）。
- 结果：`PASS` / `FAIL` / `SKIP_ENV`（能力缺失，必须写明缺什么）/ `ERROR`（基础设施：合成器崩溃、helper 退出、fixture 未起）。
- **成功率 = PASS / (PASS + FAIL)**；`SKIP_ENV`、`ERROR` 不进分母但单独计数并在看板首行显示。**首次尝试定成败**，重试结果单列 `flaky_rate`，不允许重试后计成功。

### 2.2 打扰次数
- 哨兵（推广 `scripts/test_isolated_e2e.py` 的 `check_host_unchanged`）：宿主窗口列表签名、活动窗口、剪贴板文本、光标位置（可读时）、焦点。
- 打扰 = 任务执行期间哨兵发生**非任务自身引起**的变更次数。隔离任务要求恒为 0；宿主模式任务逐次记录并归因（焦点抢占 / 光标未复位 / 剪贴板未还原 / 窗口列表变化）。

### 2.3 急停耗时
- harness 用 **uinput 键盘设备**发 Esc↓↑ Esc↓；t0 = 第二次 Esc key-down 的 harness 侧 `monotonic` 时间戳，t1 = 收到 `USER_ABORTED` `ErrorFrame` 的时间；延迟 = t1 − t0；目标 **p95 ≤ 200 ms**。
- 设备必须在 helper 启动**之前**创建：`input/kill_switch.py` 在 `start()` 一次性枚举 evdev。
- 伴随断言：`getHeldInputs` 为空；`releaseHeldInputs` 幂等。

### 2.4 观测延迟
- 复用 `benchmark.compute_percentiles`；每任务记录 `screenshot`(png/jpeg)、`listWindows`、`getAccessibilityTree` 的 p50/p95。

### 2.5 环境指纹
- 每条 JSONL 记录：tier、合成器与版本、内核、分辨率/缩放、headless/live、`gi` 有无、`uinput` 有无、DRM 有无、`get_globals()` 哈希、内核/插件/协议版本、时间戳。

## 3. 任务集（首版 38 项，≥20 为验收线；T00 不计入成功率）

| ID | 原语 | 任务 | fixture | 成功谓词 | Tier | 壳 |
| --- | --- | --- | --- | --- | --- | --- |
| T00 | 探针 | doctor + `get_globals` + uinput/DRM/gi 能力 | — | 产出环境指纹；后续任务据此 `SKIP_ENV` | A/B/C | — |
| T01 | 观测 | 全屏截图 PNG | — | 尺寸 = 逻辑分辨率 × scale；`coordinates_match_logical` | A/B/C | helper+MCP |
| T02 | 观测 | 全屏截图 JPEG 体积上限 | — | ≤ `max_bytes`，质量阶梯生效 | A/B/C | MCP |
| T03 | 观测 | 被遮挡单窗截图 | qt_dialog 被另一窗覆盖 | 帧非空；与全屏裁切区域 dHash 近似 | B/C | helper |
| T04 | 观测 | 最小化窗口截图 | qt_dialog | 返回 `WINDOW_MINIMIZED`（fail-closed） | A/B/C | helper |
| T05 | 观测 | AT-SPI 树 | qt_dialog | ≥ 8 节点，含 line edit / button 角色 | A/B/C | helper+MCP |
| T06 | 观测 | 稀疏树 OCR 虚拟节点 | sparse_canvas | 出现 `VirtualOcrNode`，剔除标题栏 | A/B/C | helper |
| T07 | 观测 | `find_text` | qt_dialog | 坐标落在目标控件 bounds 内 | A/B/C | MCP |
| T08 | 观测 | `wait_for_text` 延迟渲染 | sparse_canvas（1 s 后绘制） | 1–3 s 内 `found` | A/B/C | MCP |
| T09 | 观测 | `wait_for_screen_change` | sparse_canvas | 触发后在超时内返回 | A/B/C | MCP |
| T10 | 语义 | `setValue` → 回读 | qt_dialog | 一致 | A/B/C | helper+MCP |
| T11 | 语义 | `invoke` 按钮 | qt_dialog | label 文本变化 | A/B/C | helper+MCP |
| T12 | 语义 | `selectText` → 回读 | qt_dialog | 选区文本一致 | A/B/C | helper |
| T13 | 语义 | 密码框 `setValue` 拦截（S2 验收） | qt_dialog（Password echo） | 被拒；树文本 `[redacted]`；SoM 排除 | A/B/C | helper+MCP |
| T14 | 语义 | GTK fixture `invoke`/`setValue` | gtk_dialog | 同 T10/T11 | A/B/C | helper |
| T15 | 坐标 | `screenshot(som)` → `click_mark` | qt_dialog | 目标按钮被触发 | A/B/C | helper |
| T16 | 坐标 | `click_text` | qt_dialog | 按钮触发 | A/B/C | MCP |
| T17 | 坐标 | `mouse_drag` 滑块 | qt_dialog（QSlider） | 滑块值变化 ≥ 20 | A/B/C | helper+MCP |
| T18 | 坐标 | `mouse_scroll` 列表 | qt_dialog（QListWidget） | 可见首项变化 | A/B/C | MCP |
| T19 | 坐标 | `mouse_move` → `get_cursor_position` | — | 读取值与目标一致（仅可读光标环境） | B/C | MCP |
| T20 | 键盘 | `type_text` ASCII | qt_dialog | 回读一致 | A/B/C | helper+MCP |
| T21 | 键盘 | `type_text` 中文 | qt_dialog | 回读一致（粘贴路径） | A/B/C | helper |
| T22 | 键盘 | `paste` 后剪贴板还原 | qt_dialog | 粘贴成功且剪贴板与任务前一致 | A/B/C | helper |
| T23 | 键盘 | `press_key` Ctrl+A | qt_dialog | 选区非空 | A/B/C | helper |
| T24 | 键盘 | `get_keyboard_state` | — | Caps/Num 与合成器状态一致 | B/C | MCP |
| T25 | 窗口 | 启动 + `wait_for_window` + `(pid, start_time)` | qt_dialog | 出现且指纹匹配 | A/B/C | helper+MCP |
| T26 | 窗口 | `focus_window` | qt_dialog | `get_active_window` 为目标；`foregroundChanged` 已采样 | A/B/C | helper |
| T27 | 窗口 | 最小化 → 聚焦自动恢复 | qt_dialog | 状态 `minimized`；聚焦后恢复 | A/B/C | helper |
| T28 | 窗口 | `close_window`；陈旧 identifier | qt_dialog | 窗口消失；陈旧 id → `WINDOW_CHANGED` | A/B/C | helper |
| T29 | 隔离 | `create_isolated_desktop` | — | `protocols` 与 doctor 一致（`virtual_pointer` 有/无如实） | A/B/C | MCP |
| T30 | 隔离 | 隔离桌面内启动 + 截图 + 点击 | qt_dialog | 完成；**宿主哨兵零变更** | A/B/C（指针需 labwc/sway） | MCP |
| T31 | 隔离 | `bwrap` 沙箱 | sh 写 `$HOME` | 写失败/看不到宿主文件 | A/B/C | MCP |
| T32 | 隔离 | `stop_isolated_desktop` | — | 进程组与 socket 清理 | A/B/C | MCP |
| T33 | 安全 | 双 Esc 急停 | 长拖拽中触发 | `USER_ABORTED`；延迟 p95 ≤ 200 ms；heldInputs 空 | B/C | helper |
| T34 | 安全 | `inputGap=300` | uinput 制造活动 | `wait` 等待 / `reject` 拒绝，按 policy | B/C | helper |
| T35 | 安全 | 锁屏拒绝 | `loginctl lock-session`（C）/ mock | `SESSION_LOCKED` | C | helper |
| T36 | 安全 | HITL `confirm` | 高危快捷键 | `needs_user_confirmation=true` | A/B/C | MCP |
| T37 | 安全 | XWayland 应用启动 | `xterm` | 窗口出现；工作区无新 `core.*` | B/C | helper |

Tier A 可跑 30 项（T03/T19/T24/T33/T34/T35/T37 需 B/C）；Tier B 可跑 37 项（T35 需 live 会话）；Tier C 手动跑 T03/T19/T24/T33–T35 并抽样其余。

## 4. 架构

```
tests/e2e/
  tasks/*.py          # 声明式任务（Python dict，经 register() 注册；无 PyYAML 依赖）
  runner.py           # T00 探针 → fixture 生命周期 → 任务调度 → JSONL → 报告
  drivers/helper.py   # NDJSON stdio 客户端：RequestFrame{id,method,params,prepare?} / ControlFrame / DiagnosticFrame
  drivers/mcp.py      # JSON-RPC stdio 客户端（S3 合核后作为 MCP 回归）
  fixtures/           # qt_dialog.py · gtk_dialog.py · sparse_canvas.py · x11_app.sh
  sentinel.py         # 宿主哨兵（抽自 scripts/test_isolated_e2e.py）
  report.py           # → e2e-results.jsonl + docs/e2e/REPORT.md
  custom/             # 需自定义逻辑的任务（t33_kill_switch 等）
```

- **驱动真实进程**：helper 经 `scripts/dsh_cua_helper.sh`，MCP 经 `deepin_computer_use/server.py`；不做进程内 monkeypatch——测的就是交付物。
- **步骤 DSL**：`invoke / setValue / click / type / paste / key / scroll / drag / expect_text / expect_window / expect_error / expect_pixel_change / expect_tree_role / sentinel_unchanged`，每步带 `timeoutMs`。
- **现有资产**：`test_isolated_e2e.py` 的哨兵与报告逻辑抽入 `sentinel.py` / `report.py`，脚本改为薄包装；`tests/test_integration_headless.py` 保持 `integration` 标记不动；`benchmark.compute_percentiles` 直接复用。
- **T00 探针**调用 `doctor_report()` + `WaylandConnection.get_globals()` + `os.access('/dev/uinput', W_OK)` + `glob('/dev/dri/renderD*')`，输出能力矩阵供任务门控。

## 5. CI 接线与看板

| 项 | 做法 |
| --- | --- |
| Tier A job `e2e-headless` | `ubuntu-24.04`；apt：`labwc sway grim at-spi2-core python3-gi gir1.2-atspi-2.0 gir1.2-gtk-3.0 python3-pyqt5 dbus xterm`；`dbus-run-session -- python tests/e2e/runner.py --tier A --smoke` |
| PR 门禁 | `--smoke` = T00 + T01/T05/T10/T11/T15/T20/T25/T29/T36；成功率不得低于 main 基线（只升不降） |
| nightly | `schedule` + `workflow_dispatch`：Tier A 全量；Tier B 在 runner 存在时全量，否则 job 跳过并标注 |
| 产物 | `e2e-results.jsonl` + `REPORT.md` 上传 artifact；nightly 以 bot commit 回写 `docs/e2e/REPORT.md` |
| 看板内容 | 最近 7 次趋势；按原语 / 壳 / Tier 的成功率；`SKIP_ENV` 清单（首行）；急停 p50/p95；打扰总数与归因；观测延迟 p50/p95 |
| 告警 | nightly 全量成功率 < 90% 自动开 issue；不在 main 上 fail |
| 不引入外部服务 | 看板即仓库内 Markdown + artifact |

## 6. 落地节奏（v1.9.0 内三周）

| 周 | 交付 | 验收 |
| --- | --- | --- |
| 1 | `runner` + helper driver + T00 + T01/T02/T04–T14（观测/语义） | Tier A CI 绿；本机 `doctor` 能力矩阵落盘 |
| 2 | T15–T28（坐标/键盘/窗口）+ Tier B VM（treeland headless + uinput）+ T33 | Tier B 首次急停实测（≤200 ms 或登记差距） |
| 3 | T29–T32 / T34–T37 + 看板 + nightly 门禁；`setup_permissions.sh` 修复 | ≥20 任务 Tier B 全绿或 `SKIP_ENV` 有因；7 天趋势；宪章 E1 基线由“未测量”改为实测 |

## 7. 已知风险

- `labwc` headless 在 wlroots < 0.18 无 `ext_image_copy_capture` → Tier A 走 `grim` 兜底，**不验证原生采集路径**；原生路径只在 B/C 守。
- uinput 在 VM guest 依赖模块与权限，Tier B 首次搭建成本最高；建议先在本机 `modprobe uinput` 跑 Tier C 手动集验证 T33/T34。
- Chromium/Electron fixture 体积大，Tier A 仅 nightly 可选；G3 的“已运行应用无语义路径”缺口不在 E1 验收内。
- Tier C 不可无人值守，样本少；不得把 Tier C 的个位数结果写成基线。
- `doctor` 的“Treeland active: False”与 `treeland.socket` 实际在线矛盾，T00 以 `get_globals()` 含 `treeland_*` 为准，并登记 doctor 误报。

## 8. 首跑发现（2026-12-19，本机 headless treeland，第 1 周）

环境指纹：Deepin 27 / 6.18.67 / headless `treeland` 1280×720 / GTK fixture（本机无 PyQt5）/ caps：atspi✓ ocr✓ uinput✗ drm✗ virtual_pointer✗ xwayland✗ mcp✓。命令：`runner.py --tier B --desktop isolated --shell both --smoke`。

**结果（非基线，仅首跑）**：19 条记录，PASS 10 / FAIL 4 / SKIP_SHELL 4 / ERROR 0 / SKIP_ENV 0；成功率 71.4%（PASS/(PASS+FAIL)）；打扰 0；screenshot p50 362 / p95 669 ms；tree p50 41 / p95 1257 ms。4 个 FAIL 同一根因（事实 ⑥）。`pytest -q` 220 passed，`tests/e2e` 零收集。

**Tier A 首绿（2026-12-19，PR #1 第 4 轮，ubuntu-24.04 + labwc headless + GTK fixture，双壳）**：19 条记录，PASS 14 / FAIL 0 / SKIP_SHELL 4 / ERROR 0；成功率 100%；打扰 0；screenshot p50 71 ms、tree p50 10 ms。第 1 轮 Qt fixture 0 节点（事实 ⑧），第 3 轮 helper 壳 `actual=''`（事实 ⑨）各经一轮定位修复。

| # | 事实 | 性质 | 处置 |
| --- | --- | --- | --- |
| ① | helper v1 `screenshot`/`listWindows` 均需 `appHandle`（window-scoped），协议无全屏截图 | 协议约束 | T01/T02 壳改为 MCP-only；`UNSUPPORTED` 映射为 `SKIP_SHELL` |
| ② | MCP `screenshot` content 为 `[image, text-meta]` 两段；默认 1920×1080 上限会二次缩放破坏 `align_logical` | 实现细节 | harness 放开上限到 8192；建议 schema 暴露 `max_width/height` 并在 meta 中标注已缩放 |
| ③ | MCP 无 `paste`/`selectText`；`wait_for_text` 参数为 `query`/`timeout_s`；`press_key` 为 `key_combo` | 壳能力差异 | 驱动按真实参数映射；T22/T12 保持 helper-only（随 S3 合核对齐） |
| ④ | MCP `get_accessibility_tree` 节点无 `text` 字段 → 值回读在 MCP 壳不可测 | 产品缺口 | **已修**：`atspi/tree.py` `_node_to_dict` 新增 `text`（Text 接口，截断 200；密码节点恒 `""`），T10/T11/T20 mcp 壳转 PASS |
| ⑤ | MCP 路径无 `WINDOW_MINIMIZED` fail-closed | 护栏不对等 | 随 S3 合核消除；T04 壳保持 MCP-only 直到合核 |
| ⑥ | headless treeland 上报的窗口 pid 不可信（31/20 vs 真实 ~8×10⁵），helper 把 GTK fixture 归组为 `python3.12`，`getState` 退化为 OCR 虚拟节点（5 节点） | 产品缺口 + 待复核 | `getApp` 已加窗口标题回退；需在 `dsh_helper` 增加 AT-SPI 应用按标题/名称回退匹配；**沙箱外复核** pid 上报（合成器 bug 或解析 bug）；CI labwc 上 helper 能正确匹配 GTK 应用，证实 pid 问题为 treeland headless 特有 |
| ⑦ | MCP 树节点 `bounds` 是未重定基的 AT-SPI SCREEN extents（GTK 实测为窗口相对），helper 壳有可信窗口原点重定基 | 产品缺口 | `atspi/tree.py` 应复用 `dsh_helper/accessibility.py` 的窗口重定基；随 S3 合核归一；T07 的 `in_bounds_of` 暂取 helper bounds |
| ⑧ | Qt5 fixture 在 labwc headless + `dbus-run-session` 下 AT-SPI 0 节点：`qt.accessibility` 缓存已建全部接口，但 `qt.accessibility.atspi: Error in contacting registry: "org.freedesktop.DBus.Error.Disconnected"`；`org.a11y.Bus.GetAddress` 返回独立总线 `unix:path=/run/user/1001/at-spi/bus`，libdbus（GTK）可连而 QDBus 不可 | 测试环境缺口 | 门禁跑改用 GTK fixture；Qt 以非门禁诊断跑保留；`--use-session-bus` 实验无效（GetAddress 仍返回专用总线），登记为 Tier A 环境限制，不再投轮次；Qt a11y 由 Tier C（维护者真机，`dde-file-manager` 116 节点）覆盖 |
| ⑨ | helper `getState` 的 `value=` 来自 `_element_text_preview()`，其 `get_text_iface().get_text(0, n)` 在 pygobject 3.48 下被废弃的 `Accessible.get_text` 遮蔽，TypeError 被吞 → **DSH 壳读不到任何控件文本**（MCP 内核路径正常） | 产品缺口 | **已修**：`dsh_helper/accessibility.py` 改用 `Atspi.Text.get_text(node, 0, -1)` 优先（同 `atspi/tree.py`），`selectText` 同改；本机 GTK fixture 实证密码节点仍为 None |

**Tier C 真机只读观测（2026-12-19，维护者 live 会话，经 DSH 插件 → helper 真实链路，Level 4 零打扰）**：`getCapabilities` 25 方法、无障碍与录屏已授权、未锁屏；`listApps` 7 个真实应用；按应用授权门禁实证 fail-closed（首次未响应 → `APP_ACCESS_TIMED_OUT`，授权后放行）；真实 DDE 应用 AT-SPI 树：dde-file-manager 401 元素 / 847 ms，deepin-terminal 151 元素 / 266 ms（`value=` 有渲染）；后台单窗截图 2561×1533（1707×1022 @1.5x 精确），573 / 395 ms，未抢焦点。注意：该 provider 的 `app.getWindow()` 返回 Promise，须 `await` 后再调用 `getAccessibilityTree`/`getScreenshot`。

T09 需 `fixture_args: ["--delay-ms","2000"]`：runner 对 fixture 有 1 s 存活观察，`wait_for_screen_change` 起点晚于两阶段绘制，实测 distance=0。
