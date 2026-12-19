# `trycua/cua` 兼容后端适配器（Deepin OS V25 / 27 · Treeland）

`deepin_computer_use.adapters.cua_backend` 提供了一层零外部依赖的异步适配器（`DeepinCuaComputer` / `DeepinCuaInterface`），将本项目的 Wayland 原生截屏、键鼠注入、剪贴板、窗口管理与 OCR/SoM 能力对齐到 `trycua/cua` 的 `computer.interface` 调用规范。

## 特点
- **零侵入、无强依赖**：不依赖安装 `cua` 包，直接提供与 `computer.interface` 一致的异步方法签名。
- **双模式运行**：
  - **主桌面模式**（`isolated=False`，默认）：直连当前 Treeland 会话（`WAYLAND_DISPLAY=treeland.socket`）。
  - **真·后台虚拟桌面模式**（`isolated=True`）：自动拉起独立 Headless Wayland 合成器，人与 Agent 100% 物理键鼠零冲突；支持配合 `bwrap` 沙箱启动应用。

## 快速上手

### 1. 直连主桌面（Treeland）

```python
import asyncio
from deepin_computer_use.adapters import DeepinCuaComputer

async def main():
    async with DeepinCuaComputer() as computer:
        w, h = await computer.interface.get_dimensions()
        png_bytes = await computer.interface.screenshot()
        print(f"Screen: {w}x{h}, PNG bytes: {len(png_bytes)}")

        await computer.interface.left_click(500, 300)
        await computer.interface.type_text("你好 Deepin")
        await computer.interface.hotkey("ctrl", "a")

asyncio.run(main())
```

### 2. 独立 Headless 虚拟桌面 + `bwrap` 沙箱

```python
import asyncio
from deepin_computer_use.adapters import DeepinCuaComputer

async def main():
    async with DeepinCuaComputer(isolated=True, backend="auto") as computer:
        await computer.launch_app("deepin-calculator", sandbox=True)
        await computer.interface.wait(800)

        png_bytes = await computer.interface.screenshot(som=True)
        marks = computer.interface.last_screenshot_meta.get("som_marks", [])
        print(f"Captured {len(png_bytes)} bytes, SoM marks: {len(marks)}")

        await computer.interface.press_key("Escape")

asyncio.run(main())
```

> **提示**：在 Deepin OS V25 / 27 默认仅安装 `treeland` 时，Headless 虚拟桌面支持截屏、虚拟键盘、剪贴板与窗口管理；如需在虚拟桌面内注入虚拟鼠标事件（`zwlr_virtual_pointer_manager_v1`），安装 `labwc` 或 `sway` 即可（`sudo apt install labwc`）。

## 已对齐接口清单

| 类别 | 方法 |
| :--- | :--- |
| **屏幕与坐标** | `screenshot()`, `screenshot_base64()`, `get_screen_size()`, `get_dimensions()`, `get_environment()`, `get_cursor_position()`, `to_screen_coordinates()`, `to_screenshot_coordinates()` |
| **鼠标** | `left_click()`, `right_click()`, `middle_click()`, `double_click()`, `click()`, `move_cursor()`, `move()`, `mouse_down()`, `mouse_up()`, `drag_to()`, `drag()`, `scroll()`, `scroll_down()`, `scroll_up()` |
| **键盘与剪贴板** | `type_text()`, `type()`, `press_key()`, `hotkey()`, `keypress()`, `copy_to_clipboard()`, `set_clipboard()`, `wait()` |
| **窗口与视觉扩展** | `list_windows()`, `get_active_window()`, `focus_window()`, `close_window()`, `get_accessibility_tree()`, `find_text()`, `click_text()`, `click_mark()` |
