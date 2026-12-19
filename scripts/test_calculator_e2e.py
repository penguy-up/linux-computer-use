#!/usr/bin/env python3
"""Zero-conflict headless isolated-desktop E2E smoke test using deepin-calculator.

Runs inside a dedicated headless Treeland Wayland virtual desktop so it never
steals focus, pointer, or keyboard from the user's active desktop session.
"""

from __future__ import annotations

import json
import sys
import time

from deepin_computer_use.input.keyboard import press_key, type_text
from deepin_computer_use.isolation.session import (
    create_isolated_desktop,
    launch_isolated_app,
    stop_isolated_desktop,
)
from deepin_computer_use.screenshot import capture_screenshot
from deepin_computer_use.vision.ocr import clear_ocr_cache, extract_text_boxes
from deepin_computer_use.wayland.capture import capture_output_image
from deepin_computer_use.windowing.launcher import _resolve_app_command
from deepin_computer_use.windowing.treeland import focus_window, list_windows


def main() -> int:
    desk = create_isolated_desktop(backend="treeland", width=1280, height=720, name="cua-calc-e2e")
    desktop_id = desk["desktop_id"]
    socket_path = desk["socket_path"]
    print(f"[1/5] Isolated desktop ready: id={desktop_id}, protocols={json.dumps(desk.get('protocols', {}))}")

    try:
        protos = desk.get("protocols") or {}
        assert protos.get("virtual_keyboard"), "zwp_virtual_keyboard_v1 missing in isolated desktop"
        assert protos.get("image_copy_capture") or protos.get("screencopy"), "capture protocol missing"

        cmd, _ = _resolve_app_command("deepin-calculator")
        if not cmd:
            raise RuntimeError("Could not resolve deepin-calculator launch command")
        launch_isolated_app(command=" ".join(cmd), desktop_id=desktop_id, sandbox=False)
        time.sleep(2.0)

        wins = list_windows(socket_path=socket_path)
        assert any("calculat" in (w.get("app_id") or "").lower() for w in wins), f"Calculator window not found: {wins}"
        focus_window("deepin-calculator", socket_path=socket_path)
        time.sleep(0.4)
        print("[2/5] Calculator launched and focused inside isolated desktop")

        press_key("Escape", socket_path=socket_path)
        time.sleep(0.15)
        type_text("37*24", delay_ms=10, method="type", socket_path=socket_path)
        press_key("Return", socket_path=socket_path)
        time.sleep(0.4)
        print("[3/5] Typed '37*24' + Return via virtual keyboard")

        clear_ocr_cache()
        img, _ = capture_output_image(socket_path=socket_path, timeout=2.0)
        boxes = extract_text_boxes(img)
        hits = [b["text"] for b in boxes if "888" in b["text"]]
        assert hits, f"Expected '888' in OCR output, got: {[b['text'] for b in boxes]}"
        print(f"[4/5] OCR verified calculation result: {hits}")

        shot = capture_screenshot(window="deepin-calculator", som=True, som_sources="ocr", socket_path=socket_path)
        marks = shot.get("som_marks", [])
        assert marks, "Expected non-empty som_marks for single-window SoM capture"
        assert shot.get("click_mark_supported") is False, "Expected click_mark_supported=False without desktop offset"
        assert marks[0].get("coordinate_space") == "window_local"
        print(f"[5/5] Single-window SoM verified: {len(marks)} marks, click_mark_supported={shot.get('click_mark_supported')}")
        return 0
    finally:
        stop_isolated_desktop(desktop_id)


if __name__ == "__main__":
    sys.exit(main())
