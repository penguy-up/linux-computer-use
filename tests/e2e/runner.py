#!/usr/bin/env python3
"""真机 E2E harness runner（docs/E2E_TEST_PLAN.md §2 口径、§4 架构）。

流程：host 探针 → （isolated 模式）create_isolated_desktop → 桌面探针 →
以桌面 env spawn helper/MCP 两个 stdio 驱动 → T00 合成记录 → 逐任务逐壳：
requires 门控（SKIP_ENV）→ shells 门控（SKIP_SHELL）→ fixture 拉起 →
sentinel.before → steps → sentinel.after → teardown（总是执行）→ JSONL 记录。

结果四态 + SKIP_SHELL；首次尝试定成败，不重试。
退出码：0 正常；1 有 ERROR 或探针/桌面失败；2 成功率低于 --min-success；3 用法错误。

用法示例（仓库根目录）：

    python3 tests/e2e/runner.py --tier B --desktop isolated --shell both \\
        --smoke --json --runtime-dir tests/e2e/out/runtime
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if __package__ in (None, ""):
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))

from deepin_computer_use.isolation import create_isolated_desktop, stop_isolated_desktop

from tests.e2e import envprobe, report, sentinel, steps, tasks as e2e_tasks
from tests.e2e.drivers.base import Driver, DriverError
from tests.e2e.drivers.helper import HelperDriver
from tests.e2e.drivers.mcp import McpDriver

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = "tests/e2e/out/e2e-results.jsonl"
_STATUS_ORDER = {"ERROR": 0, "FAIL": 1, "SKIP_ENV": 2, "SKIP_SHELL": 3, "PASS": 4}


def _ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="tests/e2e/runner.py",
        description="真机 E2E harness：探针 → 隔离桌面 → 双壳任务 → JSONL + Markdown 报告",
    )
    p.add_argument("--tier", choices=["A", "B", "C"], default="B", help="运行层（§1 分层承载）")
    p.add_argument("--desktop", choices=["isolated", "host"], default="isolated",
                   help="isolated=自建 headless 桌面；host=当前会话（会打扰用户）")
    p.add_argument("--shell", choices=["helper", "mcp", "both"], default="both",
                   help="被测壳；窗口管理/OCR 步骤始终优先 MCP")
    p.add_argument("--smoke", action="store_true", help="只跑 tasks.SMOKE 冒烟集")
    p.add_argument("--only", default="", help="逗号分隔任务 id，如 T01,T05")
    p.add_argument("--json", action="store_true", help="结束时打印一行 JSON 汇总")
    p.add_argument("--out", default=DEFAULT_OUT, help="JSONL 结果文件路径")
    p.add_argument("--min-success", type=float, default=0.0,
                   help="成功率下限（PASS/(PASS+FAIL)），低于则退出码 2")
    p.add_argument("--runtime-dir", default="",
                   help="isolated 模式下临时指向的 XDG_RUNTIME_DIR（自动 mkdir 0700）")
    p.add_argument("--backend", default="auto",
                   choices=["auto", "labwc", "sway", "treeland", "weston"],
                   help="隔离桌面 headless 合成器后端")
    p.add_argument("--dialog-toolkit", default="",
                   choices=["", "auto", "qt", "gtk"],
                   help="强制 dialog 别名的 toolkit（默认取 env DCU_E2E_DIALOG_TOOLKIT，否则 auto=按 PyQt5 可导性）")
    return p


def _select_tasks(args: argparse.Namespace) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    if args.smoke:
        pool = [e2e_tasks.BY_ID[i] for i in e2e_tasks.SMOKE if i in e2e_tasks.BY_ID]
    else:
        pool = list(e2e_tasks.TASKS)
    if not args.only:
        return pool, None
    ids = [x.strip() for x in args.only.split(",") if x.strip()]
    # T00 是 runner 合成的探针记录（不注册进 BY_ID），允许出现在 --only 中
    unknown = [i for i in ids if i != "T00" and i not in e2e_tasks.BY_ID]
    if unknown:
        return [], "unknown task id(s): " + ", ".join(unknown)
    wanted = {i for i in ids if i != "T00"}
    if args.smoke:
        return [t for t in pool if t["id"] in wanted], None
    return [e2e_tasks.BY_ID[i] for i in ids if i != "T00"], None


def _build_driver_env(desk: Optional[Dict[str, Any]]) -> Dict[str, str]:
    env = dict(os.environ)
    if desk:
        env["XDG_RUNTIME_DIR"] = str(desk.get("runtime_dir") or env.get("XDG_RUNTIME_DIR") or "")
        env["WAYLAND_DISPLAY"] = str(desk.get("wayland_display") or "")
    old = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), old]) if old else str(REPO_ROOT)
    # AT-SPI / 会话总线透传：DBUS_SESSION_BUS_ADDRESS 继承自 os.environ
    return env


def _start_drivers(shells: List[str], env: Dict[str, str]) -> Tuple[Dict[str, Driver], List[str]]:
    drivers: Dict[str, Driver] = {}
    errors: List[str] = []
    for shell in shells:
        drv: Driver = HelperDriver() if shell == "helper" else McpDriver()
        try:
            drv.start(env)
            drivers[shell] = drv
        except Exception as exc:
            errors.append(shell + " driver start failed: " + str(exc)[:200])
            try:
                drv.stop()
            except Exception:
                pass
    return drivers, errors


def _kill_fixture(proc: Any) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, 15)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            os.killpg(proc.pid, 9)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _record(
    task: Dict[str, Any],
    tier: str,
    shell: str,
    status: str,
    reason: str,
    elapsed_ms: float,
    latencies: Dict[str, List[float]],
    disturbances: List[Dict[str, Any]],
    env: Dict[str, Any],
    fixture: str = "",
) -> Dict[str, Any]:
    return {
        "id": task.get("id", "?"),
        "title": task.get("title", ""),
        "group": task.get("group", ""),
        "tier": tier,
        "shell": shell,
        "status": status,
        "reason": reason,
        "elapsed_ms": round(elapsed_ms, 1),
        "latencies": latencies,
        "disturbances": disturbances,
        "warnings": [],
        "env": env,
        "ts": _ts(),
        "fixture": fixture,
    }


def _run_one(
    task: Dict[str, Any],
    shell: str,
    drivers: Dict[str, Driver],
    caps: Dict[str, bool],
    env_probe: Dict[str, Any],
    args: argparse.Namespace,
    desk: Optional[Dict[str, Any]],
    socket_path: Optional[str],
    geometry: Dict[str, Any],
    driver_env: Dict[str, str],
    fixtures_mod: Any,
) -> Dict[str, Any]:
    env_small = {
        "caps": caps,
        "desktop": args.desktop,
        "backend": (desk or {}).get("backend"),
        "compositor": env_probe.get("compositor"),
        "kernel": env_probe.get("kernel"),
        "wayland_display": (desk or {}).get("wayland_display") or env_probe.get("wayland_display"),
    }

    # ── 能力门控 ─────────────────────────────────────────────────
    missing = envprobe.missing_requires(task.get("requires") or [], caps)
    if missing:
        return _record(task, args.tier, shell, "SKIP_ENV",
                       "missing caps: " + ", ".join(missing), 0.0, {}, [], env_small,
                       str(task.get("fixture") or ""))
    if shell not in (task.get("shells") or []):
        return _record(task, args.tier, shell, "SKIP_SHELL",
                       "task declares shells=" + json.dumps(task.get("shells") or []), 0.0,
                       {}, [], env_small, str(task.get("fixture") or ""))
    primary = drivers.get(shell)
    if primary is None:
        return _record(task, args.tier, shell, "ERROR",
                       shell + " driver not available in this run", 0.0, {}, [], env_small,
                       str(task.get("fixture") or ""))

    token = steps.make_token()
    ctx = steps.Ctx(
        token=token,
        drivers=dict(drivers),
        primary=primary,
        tier=args.tier,
        shell=shell,
        env={"caps": caps},
        geometry=geometry,
        desktop=dict(desk) if desk else None,
        desktop_env=driver_env,
        desktop_owner="runner" if desk else "none",
        fixtures_mod=fixtures_mod,
        repo_root=str(REPO_ROOT),
    )

    # ── fixture 生命周期（先拉起，再开始哨兵基线）────────────────
    proc = None
    fixture_name = str(task.get("fixture") or "")
    if fixture_name:
        try:
            proc = steps.launch_fixture(ctx, fixture_name, extra_args=list(task.get("fixture_args") or []))
        except steps.StepFailure as exc:
            return _record(task, args.tier, shell, "ERROR", exc.detail, 0.0, {}, [], env_small,
                           fixture_name)
        deadline = time.monotonic() + 1.0
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        rc = proc.poll()
        if rc is not None:
            _kill_fixture(proc)
            if rc == 3:
                return _record(task, args.tier, shell, "SKIP_ENV",
                               "fixture toolkit missing (exit code 3)", 0.0, {}, [], env_small,
                               fixture_name)
            return _record(task, args.tier, shell, "ERROR",
                           "fixture exited rc=" + str(rc) + " within 1s", 0.0, {}, [], env_small,
                           fixture_name)

    sent = sentinel.HostSentinel(socket_path=socket_path, ignore_apps=[ctx.app_name] if ctx.app_name else [])
    ctx.env["_sentinel"] = sent
    sent.before()

    # ── 步骤执行（首次尝试定成败）────────────────────────────────
    t0 = time.monotonic()
    status, reason = "PASS", ""
    fail_code: Optional[str] = None
    try:
        steps.run_steps(ctx, task.get("steps") or [])
    except steps.StepFailure as exc:
        status, reason = "FAIL", exc.detail
        fail_code = exc.code
    except DriverError as exc:
        status, reason = "FAIL", "driver error[" + str(exc.code) + "]: " + str(exc.message)[:250]
        fail_code = exc.code
    except Exception as exc:  # 基础设施异常 → ERROR
        status, reason = "ERROR", type(exc).__name__ + ": " + str(exc)[:250]
    elapsed_ms = (time.monotonic() - t0) * 1000.0

    # 防御性：本壳不支持的步骤（协议能力差异）记 SKIP_SHELL 而非 FAIL
    if status == "FAIL" and fail_code == "UNSUPPORTED":
        status, reason = "SKIP_SHELL", "unsupported on " + shell + (": " + reason[:180] if reason else "")

    if status != "ERROR" and not primary.alive():
        status, reason = "ERROR", shell + " driver process exited during task"

    # ── teardown（总是执行）与哨兵 ───────────────────────────────
    teardown_warnings = steps.run_teardown(ctx, task.get("teardown") or [])
    try:
        disturbances = sent.after()
    except Exception as exc:
        disturbances = []
        sent.warnings.append("sentinel after() error: " + str(exc))
    _kill_fixture(proc)

    # 哨兵/teardown warning 只进 warnings 列表，不污染结果 reason（尤其 PASS 时）
    warnings = list(ctx.results.get("warnings") or []) + teardown_warnings + list(sent.warnings)

    rec = _record(
        task, args.tier, shell, status, reason, elapsed_ms,
        {k: v for k, v in (ctx.results.get("latencies") or {}).items()},
        disturbances, env_small, fixture_name,
    )
    rec["warnings"] = warnings
    return rec


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    out_path = Path(args.out).expanduser()
    if not out_path.is_absolute():
        out_path = Path.cwd() / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report_path = out_path.parent / "REPORT.md"

    pool, sel_err = _select_tasks(args)
    if sel_err:
        print("usage error: " + sel_err, file=sys.stderr)
        return 3
    only_ids = {x.strip() for x in (args.only or "").split(",") if x.strip()}
    if not pool and "T00" not in only_ids:
        # T00 是 runner 合成的探针记录，允许 --only T00 单独运行（只输出 T00）
        print("usage error: no tasks selected (registered="
              + str(len(e2e_tasks.TASKS)) + ")", file=sys.stderr)
        return 3
    shells = ["helper", "mcp"] if args.shell == "both" else [args.shell]

    try:
        import tests.e2e.fixtures as fixtures_mod
    except Exception:
        fixtures_mod = None

    # dialog 别名 toolkit 强制：--dialog-toolkit > env DCU_E2E_DIALOG_TOOLKIT > auto
    dialog_toolkit = args.dialog_toolkit or os.environ.get("DCU_E2E_DIALOG_TOOLKIT", "").strip().lower() or "auto"
    if dialog_toolkit not in ("auto", "qt", "gtk"):
        print("usage error: invalid dialog toolkit: " + dialog_toolkit, file=sys.stderr)
        return 3
    dialog_kind: Optional[str] = None
    if fixtures_mod is not None:
        try:
            # auto 口径：resolve("dialog") 按 PyQt5 可导性选择（返回 qt_dialog/gtk_dialog，
            # 不会是 "dialog" 本身）；非 auto 时直接强制，忽略可导性（fixture 缺 toolkit
            # 会在 1s 内以退出码 3 退出 → 相关任务 SKIP_ENV）。
            base_fixture = fixtures_mod.resolve("dialog")
            if dialog_toolkit != "auto":
                base_fixture = "qt_dialog" if dialog_toolkit == "qt" else "gtk_dialog"
            info = (getattr(fixtures_mod, "FIXTURES", {}) or {}).get(base_fixture) or {}
            dialog_kind = str(info.get("toolkit") or ("qt" if base_fixture.startswith("qt") else "gtk"))
            # 任务声明用别名 "dialog" 时改写为实际 fixture（副本，不动注册表）
            pool = [dict(t) for t in pool]
            for t in pool:
                if t.get("fixture") == "dialog":
                    t["fixture"] = base_fixture
        except Exception:
            dialog_kind = None

    # ── 探针 ─────────────────────────────────────────────────────
    probe_t0 = time.monotonic()
    host = envprobe.host_probe()
    probe_error: Optional[str] = None

    desk: Optional[Dict[str, Any]] = None
    if args.desktop == "isolated":
        if args.runtime_dir:
            rp = Path(args.runtime_dir).expanduser().resolve()
            rp.mkdir(parents=True, exist_ok=True)
            os.chmod(rp, 0o700)
            os.environ["XDG_RUNTIME_DIR"] = str(rp)
        try:
            res = create_isolated_desktop(
                name="dcu-e2e-runner-" + str(os.getpid()),
                backend=args.backend,
                width=1280,
                height=720,
            )
        except Exception as exc:
            res = {"success": False, "error": repr(exc)}
        if not res.get("success"):
            probe_error = "isolated desktop: " + str(res.get("error") or res)
        else:
            desk = res

    socket_path = (desk or {}).get("socket_path")
    dprobe = envprobe.desktop_probe(socket_path)
    if dprobe.get("error"):
        probe_error = (probe_error + "; " if probe_error else "") + "desktop probe: " + str(dprobe["error"])
    geometry = envprobe.desktop_geometry(socket_path)

    # ── 驱动 ─────────────────────────────────────────────────────
    driver_env = _build_driver_env(desk)
    # fixture 诊断：stderr 落盘 + 只开 Qt a11y 日志类（经 fixture_env 传给 fixture）
    driver_env["DCU_E2E_FIXTURE_LOG_DIR"] = str(out_path.parent)
    # Qt 诊断日志类可经 env 覆盖（如 CI 设 qt.accessibility*=true;qt.dbus.integration=true）
    driver_env["QT_LOGGING_RULES"] = (
        os.environ.get("DCU_E2E_QT_LOGGING_RULES", "").strip()
        or "qt.accessibility*=true"
    )
    drivers, driver_errors = _start_drivers(shells, driver_env)
    if driver_errors:
        probe_error = (probe_error + "; " if probe_error else "") + "; ".join(driver_errors)
    if not drivers:
        fatal = True
    else:
        fatal = False

    caps = envprobe.synth_caps(
        host,
        dprobe,
        args.desktop,
        mcp_loaded=("mcp" in drivers),
    )
    probe_elapsed = (time.monotonic() - probe_t0) * 1000.0

    fingerprint = {
        "tier": args.tier,
        "desktop": args.desktop,
        "backend": (desk or {}).get("backend"),
        "caps": caps,
        "kernel": host.get("kernel"),
        "python": host.get("python"),
        "compositor": host.get("compositor"),
        "wayland_display": (desk or {}).get("wayland_display") or host.get("wayland_display"),
        "xdg_runtime_dir": os.environ.get("XDG_RUNTIME_DIR", ""),
        "doctor_status": (host.get("doctor") or {}).get("status"),
        "ocr_reason": host.get("ocr_reason"),
        "drm": host.get("drm"),
        "globals_hash": dprobe.get("globals_hash"),
        "globals_count": dprobe.get("globals_count"),
        "interfaces": dprobe.get("interfaces"),
        "geometry": {
            k: geometry.get(k)
            for k in ("logical_width", "logical_height", "physical_width", "physical_height", "primary_scale")
        },
        "dialog_toolkit": dialog_kind,
        "tasks_registered": len(e2e_tasks.TASKS),
    }

    records: List[Dict[str, Any]] = []
    t00_status = "PASS" if (not fatal and not probe_error) else "ERROR"
    records.append(_record(
        {"id": "T00", "title": "环境探针 + 能力矩阵", "group": "probe"},
        args.tier, "", t00_status,
        ("caps=" + json.dumps(caps) + " a11y_enabled=" + str(dprobe.get("a11y_enabled"))
         + " dialog_toolkit=" + str(dialog_kind))
        if t00_status == "PASS" else str(probe_error),
        probe_elapsed, {}, [], fingerprint,
    ))

    jsonl = open(out_path, "w", encoding="utf-8")
    try:
        def _emit(rec: Dict[str, Any]) -> None:
            jsonl.write(json.dumps(rec, ensure_ascii=False) + "\n")
            jsonl.flush()

        _emit(records[0])
        if t00_status == "ERROR" and fatal:
            print("probe/driver fatal: " + str(probe_error), file=sys.stderr)
        else:
            for task in sorted(pool, key=lambda t: t["id"]):
                for shell in shells:
                    rec = _run_one(
                        task, shell, drivers, caps, host, args, desk, socket_path,
                        geometry, driver_env, fixtures_mod,
                    )
                    records.append(rec)
                    _emit(rec)
    finally:
        jsonl.close()
        for drv in drivers.values():
            try:
                drv.stop()
            except Exception:
                pass
        if desk:
            try:
                stop_isolated_desktop(str(desk.get("desktop_id")))
            except Exception:
                pass

    summary = report.summarize(records)
    has_error = t00_status == "ERROR" or any(r.get("status") == "ERROR" for r in records)
    exit_code = 0
    if has_error:
        exit_code = 1
    elif summary["success_rate"] < args.min_success:
        exit_code = 2

    report.write_report(records, str(report_path), meta={
        "tier": args.tier,
        "desktop": args.desktop,
        "shell": args.shell,
        "results_path": str(out_path),
        "probe_error": probe_error,
        "notes": [
            "helper 协议 v1 的 screenshot/listWindows 为 window-scoped：全屏截图仅 MCP 壳可测。",
            "MCP 树 text 字段由 atspi/tree.py Text 接口预览提供（密码节点强制空串）；值回读断言双壳可测。",
        ],
    })

    if args.json:
        summary_out = dict(summary)
        summary_out["exit_code"] = exit_code
        summary_out["results"] = str(out_path)
        summary_out["report"] = str(report_path)
        print(json.dumps(summary_out, ensure_ascii=False))
    else:
        print(
            "E2E done: rate=" + summary["success_rate_str"]
            + " pass=" + str(summary["pass"]) + " fail=" + str(summary["fail"])
            + " skip_env=" + str(summary["skip_env"]) + " skip_shell=" + str(summary["skip_shell"])
            + " error=" + str(summary["error"])
            + " -> " + str(out_path) + " / " + str(report_path)
        )
    return exit_code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
