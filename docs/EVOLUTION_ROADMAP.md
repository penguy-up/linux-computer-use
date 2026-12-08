# Deepin Computer Use 演进路线图（对标 macOS Computer Use）

本文档基于 Deepin OS V25（Treeland Wayland 合成器）上的实机运行验证，对标成熟的 macOS Computer Use 方案（`ScreenCaptureKit` + `AXUIElement` + `CGEvent` + `CGVirtualDisplay`），梳理当前项目的能力差距与后续三阶段演进方向。

---

## 一、核心维度对比：macOS Computer Use vs 当前项目

| 维度 | macOS Computer Use | 当前 `deepin-computer-use` (v1.1.0) | 核心差距 |
| :--- | :--- | :--- | :--- |
| **图像采集** | `ScreenCaptureKit`（GPU 硬件加速、支持**按窗口独立截屏**，窗口被遮挡也能抓） | `grim` 子进程（`zwlr_screencopy`），仅整屏/矩形裁剪 + 临时文件 + Pillow 重编码 | 无法抓取后台被遮挡窗口；每次截屏有子进程与编解码开销 |
| **UI 语义树** | `AXUIElement` 生态统一，支持**按坐标反查元素**与丰富属性 | AT-SPI 2.0（GTK/Qt 较好，但微信、小程序、部分 Electron/XWayland 缺失严重） | 国产桌面高频应用（微信/WPS/钉钉）存在大量 AT-SPI 盲区 |
| **输入注入** | `CGEvent` 原生逻辑坐标，原生 Unicode 文本输入（不污染剪贴板），支持直接读取真实鼠标位置，免 root | `/dev/uinput`（需 `input` 组权限）+ `wtype` + `wl-copy`/`Ctrl+V` 粘贴 | Wayland 安全模型下无法获取用户真实光标位置（`CursorGuard` 只能恢复 Agent 自身坐标）；多屏与分数缩放未适配 |
| **后台无打扰** | 支持虚拟副屏（`CGVirtualDisplay`）+ 后台窗口截屏 | `launch_isolated_app` 目前仅脱离进程会话，仍运行在主桌面 | 缺少真正的隔离虚拟显示与独立输入 seat，高并发下仍与用户争抢键鼠焦点 |
| **安全与审计** | 系统级 TCC 授权 + 常见 HITL 人工确认、敏感操作拦截 | 已堵住任意 PID 终止漏洞，但缺少命令白名单、敏感页面拦截与操作回放 | 面向生产/企业场景仍缺少风控护栏与可观测性 |

---

## 二、后续演进方向

### 阶段一（P0 · 短期）：打磨现有链路至工业级稳定与低延迟

1. **零落盘截屏 + 持久化连接（降延迟）**
   - 截屏改为 `grim -` 直接走 `stdout` 内存管道，消除临时文件磁盘 I/O。
   - 用常驻轻量 helper 或 Python Wayland 绑定替代每次操作 fork `wlrctl` / `wtype` / `grim`，将单步交互延迟从百毫秒级压低至 `< 50ms`。
2. **多显示器与 HiDPI（分数缩放）坐标系归一化**
   - 接入 `wlr-randr` / `xdg-output` 获取各屏幕逻辑几何与缩放因子 `scale`。
   - 统一截图坐标、AT-SPI 坐标与 UInput 绝对坐标三套映射关系，解决多屏与 `125%` / `150%` 缩放下的点击偏移。
3. **面向 VLM 的视觉增强（SoM & 窗口自动裁剪）**
   - `screenshot` 增加可选的 **Set-of-Mark（SoM）** 模式：将 AT-SPI 可交互节点自动绘制编号框叠加到截图上，模型直接报编号即可点击，显著降低纯坐标点击误差。
   - 增加 `screenshot(window=...)` 按目标窗口自动裁剪，减少无关像素与模型 Token 消耗。

---

### 阶段二（P1 · 中期）：补齐 macOS 级核心体验，发挥 Linux/Wayland 架构优势

1. **真正的无打扰虚拟桌面（核心差异化方向）**
   - Linux/Wayland 相比 macOS 最大的底层优势是**可编程的合成器生态**。
   - 升级 `launch_isolated_app`：内置拉起 headless Wayland 合成器（如 `cage` / `weston --backend=headless` / Treeland headless output），为 Agent 分配**独立的 `WAYLAND_DISPLAY` + 独立虚拟 seat（独立光标、键盘与剪贴板）**。
   - 效果：用户在主桌面正常办公，Agent 在独立虚拟屏中运行微信、浏览器或自动化任务，实现**100% 物理零冲突**。
2. **窗口级后台截屏（对标 `ScreenCaptureKit`）**
   - 接入 `xdg-desktop-portal` ScreenCast（PipeWire）或 Wayland 新标准 `ext-image-copy-capture-v1` / Treeland 窗口捕获接口，实现「无需置顶、不遮挡用户」的后台单窗口抓帧。
3. **混合 UI 定位引擎（AT-SPI + 本地轻量 OCR）**
   - 针对微信、小程序、游戏/Canvas 等无障碍树缺失的场景，提供可选本地轻量 OCR（如 RapidOCR / PaddleOCR ONNX），暴露统一的 `find_text` / `click_text` 语义工具。
   - 形成 **`AT-SPI 语义优先 → 本地 OCR 兜底 → 视觉模型坐标`** 的三级定位体系。

---

### 阶段三（P2 · 长期）：Treeland 深度协同、安全护栏与生态化

1. **与 Treeland / DDE 合成器深度协同**
   - 推动或对接 Treeland 私有扩展协议，补齐通用 Wayland 缺失的 3 项关键能力：
     - 查询全局真实光标坐标（让 `CursorGuard` 真正恢复用户物理鼠标）。
     - 按窗口 ID 直接发送事件与查询精确窗口几何坐标（替代按 `app_id` / 标题模糊匹配）。
     - 输入法 / 文本注入协议（`zwp_text_input` / IME 直连），彻底摆脱剪贴板粘贴输入中文的限制。
2. **安全策略、人机协同（HITL）与审计回放**
   - 为 `launch_isolated_app` 增加可执行路径白名单或 `bubblewrap`（`bwrap`）沙箱隔离。
   - 增加高危动作策略钩子：检测到支付、登录、密码框或删除确认时自动返回 `needs_user_confirmation` 暂停等待人工接管。
   - 内置轻量级操作审计日志（JSONL + 关键帧截图），支持任务失败后回放排障。
3. **多架构与通用 Linux Wayland 兼容**
   - 移除仓库内嵌的 x86-64 预编译二进制，改为标准打包依赖 + CI 构建多架构发行包（`x86_64`、`arm64`、`loongarch64`），契合国产桌面生态。
   - 将合成器适配层抽象为可插拔后端（`Treeland` / `wlroots (Sway/Hyprland)` / `KWin` / `Mutter`），从 Deepin 专属工具演进为通用 Linux Wayland Computer Use 基础设施。

---

## 三、推荐的近期落地优先级

如果优先追求最高投入产出比，建议按以下顺序推进：

1. **P0 优先**：`grim -` 零落盘截屏 + 多屏/分数缩放坐标校准 + 本地轻量 OCR `click_text`（直接提升微信、小程序等真实中文应用的操作成功率）。
2. **P1 重点**：基于 Headless Wayland 的独立虚拟屏与独立 seat，建立超越 macOS 的真·后台无打扰能力。
