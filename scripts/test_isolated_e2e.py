#!/usr/bin/env python3
"""Zero-interference real-world E2E regression suite for deepin-computer-use.

Runs every real application strictly inside a headless isolated Wayland virtual
desktop (via `create_isolated_desktop`) and enforces hard assertions that the
user's host desktop windows and clipboard remain untouched throughout.

Usage:
    python3 scripts/test_isolated_e2e.py
    python3 scripts/test_isolated_e2e.py --backend auto --url https://www.bing.com
    python3 scripts/test_isolated_e2e.py --skip-chrome --json
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from deepin_computer_use.input import mouse_click
from deepin_computer_use.input.keyboard import press_key, type_text
from deepin_computer_use.isolation.session import (
    create_isolated_desktop,
    launch_isolated_app,
    list_isolated_apps,
    list_isolated_desktops,
    stop_isolated_app,
    stop_isolated_desktop,
)
from deepin_computer_use.screenshot import capture_screenshot
from deepin_computer_use.vision.ocr import wait_for_text
from deepin_computer_use.wayland.clipboard import read_clipboard_text, write_clipboard_text
from deepin_computer_use.wayland.outputs import get_desktop_geometry, get_displays
from deepin_computer_use.windowing.treeland import (
    focus_window,
    get_active_window,
    list_windows,
    maximize_window,
)


def _window_sig(win: Dict[str, Any]) -> tuple[Any, str]:
    return (win.get("pid"), str(win.get("app_id") or ""))


def _wait_iso_window(
    socket_path: str,
    query: str,
    timeout_s: float = 10.0,
) -> Optional[Dict[str, Any]]:
    q = query.lower()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        for w in list_windows(socket_path=socket_path):
            hay = " ".join(
                str(w.get(k) or "") for k in ("app_id", "process_name", "title")
            ).lower()
            if q in hay:
                return w
        time.sleep(0.25)
    return None


def _run_suite(args: argparse.Namespace) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    launched_pids: set[int] = set()
    chrome_profile_dir: Optional[str] = None
    desktop_id: Optional[str] = None
    socket_path: Optional[str] = None

    host_windows_baseline = list_windows()
    host_active_baseline = get_active_window()
    host_clip_baseline = read_clipboard_text()
    baseline_sigs = {_window_sig(w) for w in host_windows_baseline}

    def record(name: str, ok: bool, detail: str, elapsed_ms: float) -> None:
        results.append({
            "scenario": name,
            "status": "PASS" if ok else "FAIL",
            "elapsed_ms": round(elapsed_ms, 1),
            "detail": detail,
        })
        if not args.json:
            badge = "PASS" if ok else "FAIL"
            print(f"[{badge}] {name} ({elapsed_ms:.0f}ms) - {detail}")

    def check_host_unchanged(stage: str) -> None:
        cur_wins = list_windows()
        cur_clip = read_clipboard_text()
        leaked = [
            w for w in cur_wins
            if (
                w.get("pid") in launched_pids
                or (
                    _window_sig(w) not in baseline_sigs
                    and str(w.get("app_id") or "").lower() in ("deepin-terminal", "google-chrome")
                )
            )
        ]
        if leaked:
            raise AssertionError(
                f"Host desktop leak detected at '{stage}': "
                f"{[{'pid': w.get('pid'), 'app_id': w.get('app_id'), 'title': w.get('title')} for w in leaked]}"
            )
        if cur_clip != host_clip_baseline:
            raise AssertionError(
                f"Host clipboard modified at '{stage}': expected {host_clip_baseline!r}, got {cur_clip!r}"
            )

    try:
        # 1. Isolated desktop & display geometry
        t0 = time.monotonic()
        desk = create_isolated_desktop(
            name=f"cua-e2e-{os.getpid()}",
            backend=args.backend,
            width=1280,
            height=720,
        )
        if not desk.get("success"):
            record("isolated_desktop_create", False, str(desk.get("error") or desk), (time.monotonic() - t0) * 1000)
            return _build_report(results, host_windows_baseline, host_active_baseline, False)
        desktop_id = desk["desktop_id"]
        socket_path = desk["socket_path"]
        protocols = desk.get("protocols") or {}

        displays = get_displays(socket_path=socket_path)
        geom = get_desktop_geometry(displays)
        assert geom["logical_width"] == 1280 and geom["logical_height"] == 720, f"Unexpected geometry: {geom}"
        record(
            "isolated_desktop_create",
            True,
            f"backend={desk.get('backend')} {geom['logical_width']}x{geom['logical_height']} "
            f"vptr={protocols.get('virtual_pointer')} vkbd={protocols.get('virtual_keyboard')}",
            (time.monotonic() - t0) * 1000,
        )

        # 2. Clipboard isolation
        t0 = time.monotonic()
        iso_marker = "ISO_E2E_剪贴板_2026!@#"
        assert write_clipboard_text(iso_marker, socket_path=socket_path), "write_clipboard_text failed"
        got_iso = read_clipboard_text(socket_path=socket_path)
        assert got_iso == iso_marker, f"Isolated clipboard mismatch: {got_iso!r}"
        check_host_unchanged("clipboard_isolation")
        record("clipboard_isolation", True, "isolated read/write exact match; host clipboard untouched", (time.monotonic() - t0) * 1000)

        # 3. Real deepin-terminal (D-Bus isolation regression + typing + OCR wait_for_text)
        t0 = time.monotonic()
        term_res = launch_isolated_app("deepin-terminal", app_id="deepin-terminal", desktop_id=desktop_id)
        assert term_res.get("success"), f"deepin-terminal launch failed: {term_res}"
        term_pid = int(term_res["pid"])
        launched_pids.add(term_pid)
        try:
            term_win = _wait_iso_window(socket_path, "deepin-terminal", timeout_s=6.0)
            assert term_win is not None, "deepin-terminal window did not appear inside isolated desktop"
            check_host_unchanged("deepin-terminal")
            focus_window("deepin-terminal", socket_path=socket_path)
            maximize_window("deepin-terminal", socket_path=socket_path)
            time.sleep(0.3)

            token = "CUA_ISO_TOKEN_42"
            assert type_text(f"echo {token}", method="type", socket_path=socket_path)
            assert press_key("Return", socket_path=socket_path)
            wait_res = wait_for_text(token, timeout_s=6.0, poll_interval_s=0.4, socket_path=socket_path)
            assert wait_res.get("found"), f"OCR wait_for_text did not find '{token}': {wait_res}"
            hit = wait_res["matches"][0]
            assert hit.get("coordinate_space") == "screen_logical", f"Unexpected coordinate_space: {hit}"
            record(
                "isolated_terminal_dbus_and_ocr",
                True,
                f"pid={term_pid} zero_host_leak ocr_hit={hit.get('confidence')} space={hit.get('coordinate_space')}",
                (time.monotonic() - t0) * 1000,
            )
        finally:
            stop_isolated_app(term_pid, stop_desktop=False)
            launched_pids.discard(term_pid)

        # 4. Real Google Chrome (Chromium/Ozone-Wayland modifier fix + screenshot)
        chrome_bin = shutil.which("google-chrome")
        if args.skip_chrome or not chrome_bin:
            skip_reason = "skipped by --skip-chrome" if args.skip_chrome else "google-chrome not installed"
            record("isolated_chrome_modifiers", True, f"SKIP ({skip_reason})", 0.0)
        else:
            t0 = time.monotonic()
            chrome_profile_dir = tempfile.mkdtemp(prefix="cua-e2e-chrome-")
            expected_host = (urlparse(args.url).hostname or args.url).lower()
            if expected_host.startswith("www."):
                expected_host = expected_host[4:]
            chrome_cmd = " ".join([
                shlex.quote(chrome_bin),
                f"--user-data-dir={shlex.quote(chrome_profile_dir)}",
                "--no-first-run",
                "--no-default-browser-check",
                "--ozone-platform=wayland",
                "--window-size=1280,720",
                shlex.quote(args.url),
            ])
            chrome_res = launch_isolated_app(chrome_cmd, app_id="google-chrome", desktop_id=desktop_id)
            assert chrome_res.get("success"), f"google-chrome launch failed: {chrome_res}"
            chrome_pid = int(chrome_res["pid"])
            launched_pids.add(chrome_pid)
            try:
                chrome_win = _wait_iso_window(socket_path, "chrome", timeout_s=15.0)
                assert chrome_win is not None, "google-chrome window did not appear inside isolated desktop"
                check_host_unchanged("google-chrome")
                focus_window("google-chrome", socket_path=socket_path)
                maximize_window("google-chrome", socket_path=socket_path)
                time.sleep(1.0)

                assert write_clipboard_text("BEFORE_CHROME_COPY", socket_path=socket_path)
                assert press_key("ctrl+l", socket_path=socket_path)
                time.sleep(0.15)
                assert press_key("ctrl+c", socket_path=socket_path)
                time.sleep(0.2)
                copied_url = (read_clipboard_text(socket_path=socket_path) or "").strip()
                assert expected_host in copied_url.lower(), (
                    f"Ctrl+L/Ctrl+C failed on isolated Chrome: expected '{expected_host}' in {copied_url!r}"
                )

                shot = capture_screenshot(
                    output_format="jpeg",
                    max_width=1280,
                    max_height=720,
                    socket_path=socket_path,
                )
                assert shot.get("bytes", 0) > 5000, f"Screenshot unexpectedly small: {shot.get('bytes')}"
                assert shot.get("coordinates_match_logical") is True
                check_host_unchanged("google-chrome-after-copy")
                record(
                    "isolated_chrome_modifiers",
                    True,
                    f"pid={chrome_pid} copied_url={copied_url!r} shot_bytes={shot.get('bytes')}",
                    (time.monotonic() - t0) * 1000,
                )
            finally:
                stop_isolated_app(chrome_pid, stop_desktop=False)
                launched_pids.discard(chrome_pid)

        # 5. Isolated pointer behavior (fail-closed if unsupported, click if supported)
        t0 = time.monotonic()
        if not protocols.get("virtual_pointer"):
            try:
                mouse_click(640, 360, socket_path=socket_path)
                raise AssertionError("Expected mouse_click to fail-closed when virtual_pointer is unavailable")
            except RuntimeError as exc:
                assert "zwlr_virtual_pointer_manager_v1" in str(exc), f"Unexpected error: {exc}"
                record(
                    "isolated_pointer_policy",
                    True,
                    "fail-closed verified (no host uinput fallback)",
                    (time.monotonic() - t0) * 1000,
                )
        else:
            assert mouse_click(640, 360, socket_path=socket_path) is True
            record(
                "isolated_pointer_policy",
                True,
                "native zwlr_virtual_pointer_manager_v1 click succeeded",
                (time.monotonic() - t0) * 1000,
            )

        check_host_unchanged("pre_teardown")
    except Exception as exc:
        record("suite_error", False, f"{type(exc).__name__}: {exc}", 0.0)
    finally:
        if desktop_id:
            stop_isolated_desktop(desktop_id)
        if chrome_profile_dir:
            shutil.rmtree(chrome_profile_dir, ignore_errors=True)

    leftover_desktops = list_isolated_desktops()
    leftover_apps = list_isolated_apps()
    teardown_ok = not leftover_desktops and not leftover_apps
    try:
        check_host_unchanged("post_teardown")
    except Exception as exc:
        teardown_ok = False
        record("host_zero_interference", False, str(exc), 0.0)
    else:
        record(
            "teardown_and_zero_interference",
            teardown_ok,
            f"leftover_desktops={len(leftover_desktops)} leftover_apps={len(leftover_apps)}",
            0.0,
        )

    all_ok = all(r["status"] == "PASS" for r in results) and teardown_ok
    return _build_report(results, host_windows_baseline, host_active_baseline, all_ok)


def _build_report(
    results: List[Dict[str, Any]],
    host_windows_baseline: List[Dict[str, Any]],
    host_active_baseline: Any,
    all_ok: bool,
) -> Dict[str, Any]:
    return {
        "success": all_ok,
        "host_windows_baseline": len(host_windows_baseline),
        "host_active_baseline": host_active_baseline,
        "passed": sum(1 for r in results if r["status"] == "PASS"),
        "failed": sum(1 for r in results if r["status"] == "FAIL"),
        "scenarios": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-interference isolated-desktop E2E regression suite.")
    parser.add_argument("--backend", default="auto", choices=["auto", "labwc", "sway", "treeland", "weston"])
    parser.add_argument("--url", default="https://www.bing.com", help="Real URL to open in isolated Chrome.")
    parser.add_argument("--skip-chrome", action="store_true", help="Skip the isolated Google Chrome scenario.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON report.")
    args = parser.parse_args()

    report = _run_suite(args)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if report["success"] else "FAIL"
        print(f"\nSummary: {status} ({report['passed']} passed, {report['failed']} failed)")
    return 0 if report["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
