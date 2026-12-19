# 安全策略

> **English summary.** Security fixes apply only to the latest `v1.8.x` minor line (currently `v1.8.5`). Do **not** open public issues for vulnerabilities — use GitHub **private vulnerability reporting** (Security → Report a vulnerability) on `penguy-up/linux-computer-use`, including version, Deepin/Treeland environment, reproduction steps, and impact. Target response: acknowledge within **3 business days**, fix or mitigate within **90 days**, then coordinated disclosure.

## 1. 适用范围与默认姿态

覆盖 `deepin_computer_use`（MCP Server、`dsh_helper`、`trycua/cua` 适配器）、`packages/dsh-cua-linux/`、`protocol/dsh-helper.v1.json` 与 `scripts/`。仅支持最新 `v1.8.x` 安全修复。

| 护栏 | helper 壳 | MCP 壳 | cua 适配器 | 默认开关 |
| :--- | :---: | :---: | :---: | :--- |
| 双 Esc 急停 | ✅ | ❌ | ❌ | 开（`DCU_KILL_SWITCH` 可关） |
| `inputGap` 退让（`ext_idle_notifier_v1` v2 + `active_notify`） | ✅（默认 0 关） | ❌ | ❌ | **关**（`DCU_INPUT_GAP_MS=0`） |
| 锁屏拒绝（`sessionLocked` / `logind`） | ✅ | ❌ | ❌ | **开**（`SESSION_LOCKED` fail-closed） |
| held-input 释放 | ✅ | ❌ | ❌ | 始终生效 |
| HITL / 审计 | ❌ | ✅ | ❌ | **关**（需显式开启） |
| 密码框屏蔽（AT-SPI） | 部分 | 部分 | ❌ | 始终生效（写入/动作缺口见 §6 限制 9） |
| 调用方鉴权 | ❌ | ❌ | ❌ | 依赖 OS 同用户边界 |

## 2. 威胁模型

- **资产**：屏幕像素（截图/关键帧）、AT-SPI/OCR 文本、用户键盘事件流（`/dev/input`）、剪贴板内容、隔离桌面可触及的用户文件（未启用 `bwrap` 时不隔离文件系统）。
- **攻击面**：同用户本地进程可无鉴权拉起 stdio helper/MCP；提示注入诱导高危操作；PID 复用冒充旧 `appHandle`；`set_clipboard` 敏感残留；派生进程继承用户权限；审计 JSONL 与关键帧明文落盘。
- **信任边界**：`DSH 宿主 ↔ dsh_helper / MCP`（同用户本地 stdio，无应用层鉴权）→ `内核` → `OS 边界`（Wayland socket、`/dev/uinput`、`/dev/input`、AT-SPI D-Bus、DRM、`bwrap`）。
- **超出范围（Out of scope）**：root/内核恶意软件、物理访问、恶意合成器、DSH 宿主自身被攻破、同用户恶意进程。

## 3. 权限清单

新增任何协议 global、设备节点或 D-Bus 服务须先登记本表。

| 权限 | 用途 | 位置 |
| :--- | :--- | :--- |
| `/dev/uinput` 写（`input` 组） | 绝对坐标指针注入 | `input/uinput_device.py`、`scripts/setup_permissions.sh`、`scripts/dsh_cua_helper.sh`、`scripts/run_server.sh` |
| `/dev/input/*` 读（`input` 组） | 双 Esc 急停被动监听 | `input/kill_switch.py` |
| AT-SPI D-Bus | 语义树与控件动作 | `atspi/tree.py`、`proc_identity.py` |
| Wayland socket（`WAYLAND_DISPLAY`） | 采集、窗口、键盘、剪贴板、活动通知 | `config.py`、`wayland/` |
| DRM render node（`/dev/dri/*`） | DMA-BUF 后台单窗抓帧 | `wayland/capture.py` |
| `bwrap` + 用户命名空间 | 隔离应用沙箱 | `isolation/session.py` |
| Headless 合成器二进制 | 隔离虚拟桌面 | `isolation/session.py` |
| Deepin ApplicationManager1 D-Bus | 按应用名/`.desktop` 启动 | `windowing/launcher.py` |
| `org.freedesktop.login1` 系统 D-Bus（只读） | 读取会话 `LockedHint` 判断锁屏 | `proc_identity.py`（`busctl` / `loginctl`） |

## 4. 已实现的保证（按壳分布见 §1 与 `ARCHITECTURE.md` §6）

1. **AT-SPI 密码框屏蔽**：`proc_identity.py` `is_password_role()` 识别 `PASSWORD_TEXT`。helper 树文本 `[redacted]`、跳过子树、拦截 `selectText`；MCP 标 `is_password`、拦截 `perform_accessibility_action`、SoM 排除密码节点。
2. **`(pid, start_time)` 进程指纹**：`proc_identity.py` 解析 `/proc/<pid>/stat` 启动时间，helper 窗口解析不匹配即报 `WINDOW_CHANGED`。
3. **held-input 逆序释放**：`dsh_helper/input_ops.py` `HeldInputTracker` 逆序释放按键/鼠标；急停与退出均触发。
4. **双 Esc 急停**：`input/kill_switch.py` 只读被动监听（绝不 `grab()`），0.45s 内双 Esc 中止请求、释放 held-input 并返回 `USER_ABORTED`。
5. **`inputGap` 用户退让（默认关闭）**：`DCU_INPUT_GAP_MS` 默认 `0`；设 `>0` 后组合 `ext_idle_notifier_v1` v2（键盘/鼠标移动/点击，忽略 idle inhibitor）与 `treeland_active_notify_v1`（左键按住/滚轮脉冲/拖拽），注入前打抑制窗防自激。
6. **HITL 钩子与可选 token**：`safety.py` 支持 `off`/`confirm`/`strict`（默认 `off`）与 `DCU_HITL_REQUIRE_TOKEN=1`（当前仅 MCP `tools/call` 接入）。
7. **审计日志与脱敏**：`safety.py` `AuditLogger` 输出 JSONL、可选关键帧与 HTML 回放；`DCU_AUDIT_REDACT_TEXT=1` 脱敏输入/剪贴板文本。
8. **`paste` 剪贴板还原**：`dsh_helper/input_ops.py` 粘贴后恢复原剪贴板内容。
9. **坐标可信分级与 `WINDOW_CHANGED`**：`atspi-suspect` 拒绝指针派发；操作前复核窗口位置与尺寸。
10. **采集安全阀**：`wayland/capture.py` `is_window_copy_capture_safe()` 拦截 Treeland `< 0.12.4` 已知 UAF 崩溃。
11. **隔离桌面与 `bwrap`**：`isolation/session.py` 提供 `desktop_id`/`socket_path` 隔离与可选 `bwrap` 沙箱。
12. **锁屏探测与拒绝（helper 壳）**：`proc_identity.py` `is_session_locked()` 通过 `org.freedesktop.login1` `LockedHint` 查询锁屏状态，helper 返回真实 `sessionLocked` 并在输入前以 `SESSION_LOCKED` fail-closed 拒绝派发。

离线单测：`tests/test_security_privacy.py`、`tests/test_kill_switch.py`、`tests/test_nondisruptive.py`、`tests/test_protocol_spec.py`。

## 5. 安全环境变量速查

| 变量 | 默认 | 作用 |
| :--- | :--- | :--- |
| `DCU_KILL_SWITCH` | `1`（开） | 设 `0` 关闭双 Esc 急停 |
| `DCU_INPUT_GAP_MS` | `0`（关） | 用户活跃退让最小空闲毫秒数（`>0` 启用） |
| `DCU_HITL_MODE` | `off` | `off` / `confirm` / `strict`（仅 MCP） |
| `DCU_HITL_REQUIRE_TOKEN` | 未设 | 强制一次性确认 token（仅 MCP） |
| `DCU_AUDIT_LOG` / `DCU_AUDIT_KEYFRAMES` / `DCU_AUDIT_REDACT_TEXT` | 未设 / 关 / 关 | JSONL 审计路径 / 关键帧 / 文本脱敏（仅 MCP） |
| `DEEPIN_CU_ALLOW_UNSAFE_WINDOW_CAPTURE` | 关 | 豁免旧版 Treeland 采集崩溃守卫 |
| `DCU_QT_ACCESSIBILITY` | `1`（开） | 设 `0` 不注入 Qt AT-SPI 环境变量 |
| `DCU_TOOL_GROUPS` / `DCU_DISABLED_TOOL_GROUPS` | 全暴露 | MCP 工具分组裁剪 |

## 6. 已知限制

1. **`sg input` 权限面过宽**：切入 `input` 组后进程可读全部 `/dev/input/*`。**两阶段修复**：短期 udev 单独放行 `/dev/uinput` 写并丢弃补充组；长期对接 DDE 快捷键 D-Bus（`org.deepin.dde.Keybinding1` / `GlobalShortcutsProvider1`）或 `xdg-desktop-portal` `GlobalShortcuts`，移除旁听（`treeland_shortcut_manager_v3` 已被 DDE 占用；宪章 §3.4 U3，指针目标态 U1）。
2. **HITL 默认关闭且可自确认**：默认 `off`；未开 token 时 `confirmed=true` 即放行；开启 token 后仍经同一 agent 中转，无法区分“人确认”与“agent 自确认”。方向：v1.9 翻转默认为 `confirm` + 宿主人机确认通道。
3. **审计默认关、无哈希链、默认不脱敏**：需显式开启；关键帧为未脱敏整幅截图。方向：v1.9 默认开启；v1.10 前向哈希链；默认脱敏。
4. **锁屏守卫仅 helper 壳生效**：helper 已接入 `org.freedesktop.login1` `LockedHint` 并 fail-closed 拒绝；MCP 壳与 cua 适配器待随 S3 合核补齐（见限制 6）。
5. **`requestPermission` 恒 `granted`、`permissionStatus` 伪装 `platform="windows"`**：兼容上游 `@deepseek-ai/dsh-cua` 强校验所致。方向：真实探测 + 推上游增加 `linux` 枚举。
6. **三壳护栏不对等**：helper 无 HITL/审计；MCP 无急停/`inputGap`/held-input/竞态守卫；cua 适配器两者皆无。方向：S3 合核——MCP 壳退化为 `dsh-helper.v1.json` 翻译层，护栏只在 helper 管线实现（`ARCHITECTURE.md` §7）。
7. **像素层无脱敏**：截图与 OCR 处理原始像素，密码明文显示瞬间会被捕获。方向：与 AT-SPI 密码框坐标联动遮蔽。
8. **无调用方鉴权**：stdio 协议无凭据，依赖同用户 OS 边界。
9. **AT-SPI 密码框写入/动作未全量拦截**：helper 未拦 `invoke`/`performAction`/`setValue`（仅拦 `selectText` 与读脱敏）；MCP 未在 `set_element_value`/`set_accessibility_text` 全路径拦截（仅拦 `perform_accessibility_action`）。方向：v1.9 在内核管线统一拦截（`PROJECT_CHARTER.md` S2）。

## 7. 安全开发规则

1. 护栏只在内核实现，三壳对等。
2. 禁止新增硬编码能力/权限/锁屏语义或平台伪装。
3. 协议变更先改 `protocol/dsh-helper.v1.json`，并通过 `tests/test_protocol_spec.py`。
4. 日志/审计不得输出击键明文或密码。
5. 新增 OS 权限必须先登记本文件 §3。
6. 发版须通过双环境单测（常规 + 无 `python3-gi`）与三端版本一致校验。

## 8. 漏洞报告

- **渠道**：GitHub 私密漏洞报告（**Security → Report a vulnerability**），勿在公开 issue/PR 披露。
- **内容**：版本/commit、Deepin/Treeland 版本、复现步骤、影响与脱敏日志。
- **时效**：3 个工作日确认，90 天内修复或缓解，修复后协调公开披露。
- **界定**：越过信任边界的数据暴露/注入或 §4 保证被绕过算漏洞；§6 已登记限制、无真机缺陷及 root/物理攻击不算。

## 修订记录

- `v1.0`（v1.8.4 文档建设）：建立威胁模型、权限清单、11 项保证与 8 项限制。
- `v1.1`（2026-12-19 梳理）：精简篇幅与行号锚点；修正 `inputGap` 默认关闭现状；补录限制 9（密码框写入/动作未全拦）；更新限制 1 两阶段去 `sg input` 与限制 4 `logind` 路径。
- `v1.2`（v1.8.5）：落地 `ext_idle_notifier_v1` v2 与 `org.freedesktop.login1` `LockedHint` 锁屏拒绝（helper 壳），同步登记只读权限与保证 12。
- `v1.3`（审查落稿，v1.8.5 后）：护栏方向由“下沉内核”改为“S3 合核”；登记 v1.9 安全默认翻转（HITL `confirm`、审计默认开、`inputGap` 默认 300 ms）；限制 1 挂接宪章 §3.4 U3/U1。
