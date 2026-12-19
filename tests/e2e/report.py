"""报告与汇总（docs/E2E_TEST_PLAN.md §2.1、§5）。

口径：
- 成功率 = PASS / (PASS + FAIL)（T00 探针与各 SKIP 不进分母，单独计数）；
- SKIP_ENV 清单放报告首行（缺什么必须写明）；
- 延迟 p50/p95 复用 deepin_computer_use.benchmark.compute_percentiles。
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from deepin_computer_use.benchmark import compute_percentiles


def _fmt_rate(passed: int, failed: int) -> str:
    if passed + failed == 0:
        return "0.0%"
    return str(round(100.0 * passed / (passed + failed), 1)) + "%"


def summarize(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按口径汇总四态、成功率与延迟分布。"""
    scored = [r for r in records if r.get("id") != "T00" and r.get("shell")]
    passed = sum(1 for r in scored if r.get("status") == "PASS")
    failed = sum(1 for r in scored if r.get("status") == "FAIL")
    error = sum(1 for r in records if r.get("status") == "ERROR")
    skip_env = [r for r in records if r.get("status") == "SKIP_ENV"]
    skip_shell = [r for r in records if r.get("status") == "SKIP_SHELL"]
    t00 = next((r for r in records if r.get("id") == "T00"), None)

    lat_all: Dict[str, List[float]] = {}
    for r in records:
        for key, samples in (r.get("latencies") or {}).items():
            lat_all.setdefault(key, []).extend(float(s) for s in samples or [])
    latencies = {key: compute_percentiles(v) for key, v in sorted(lat_all.items())}

    disturbances_total = sum(len(r.get("disturbances") or []) for r in records)

    rate = round(passed / (passed + failed), 4) if (passed + failed) else 0.0
    return {
        "total_records": len(records),
        "pass": passed,
        "fail": failed,
        "error": error,
        "skip_env": len(skip_env),
        "skip_shell": len(skip_shell),
        "success_rate": rate,
        "success_rate_str": _fmt_rate(passed, failed),
        "disturbances": disturbances_total,
        "latencies": latencies,
        "t00_status": (t00 or {}).get("status"),
        "skip_env_list": [r.get("id") + "(" + str(r.get("shell")) + ")" for r in skip_env],
        "skip_shell_list": [r.get("id") + "(" + str(r.get("shell")) + ")" for r in skip_shell],
    }


def _skip_first_line(summary: Dict[str, Any]) -> str:
    """报告首行：SKIP 清单（缺什么写明）。"""
    parts: List[str] = []
    if summary["skip_env_list"]:
        parts.append("SKIP_ENV: " + ", ".join(summary["skip_env_list"]))
    if summary["skip_shell_list"]:
        parts.append("SKIP_SHELL: " + ", ".join(summary["skip_shell_list"]))
    if not parts:
        return "SKIP: none"
    return " | ".join(parts)


def render_markdown(records: List[Dict[str, Any]], meta: Optional[Dict[str, Any]] = None) -> str:
    """渲染 Markdown 报告文本（首行为 SKIP 清单）。"""
    meta = meta or {}
    s = summarize(records)
    lines: List[str] = []
    lines.append("# E2E 报告（" + str(meta.get("tier", "?")) + " / "
                 + str(meta.get("desktop", "?")) + " / shell="
                 + str(meta.get("shell", "?")) + "）")
    lines.append("")
    lines.append(_skip_first_line(s))
    lines.append("")
    lines.append(
        "- 成功率：**" + s["success_rate_str"] + "**（PASS " + str(s["pass"])
        + " / FAIL " + str(s["fail"]) + "；SKIP_ENV " + str(s["skip_env"])
        + "，SKIP_SHELL " + str(s["skip_shell"]) + "，ERROR " + str(s["error"])
        + "，T00=" + str(s["t00_status"]) + "）"
    )
    lines.append("- 打扰（哨兵变更总数）：" + str(s["disturbances"]))
    lines.append("- 运行：ts=" + str(meta.get("ts") or time.strftime("%Y-%m-%d %H:%M:%S"))
                 + "，结果文件=" + str(meta.get("results_path", "-")))
    if meta.get("probe_error"):
        lines.append("- 探针/桌面错误：" + str(meta["probe_error"]))
    lines.append("")

    if s["latencies"]:
        lines.append("## 观测延迟（compute_percentiles）")
        lines.append("")
        lines.append("| 原语 | count | p50(ms) | p95(ms) | max(ms) |")
        lines.append("| --- | --- | --- | --- | --- |")
        for key, pct in s["latencies"].items():
            lines.append(
                "| " + key + " | " + str(pct.get("count", 0)) + " | " + str(pct.get("p50_ms"))
                + " | " + str(pct.get("p95_ms")) + " | " + str(pct.get("max_ms")) + " |"
            )
        lines.append("")

    lines.append("## 任务结果")
    lines.append("")
    lines.append("| id | group | tier | shell | fixture | 状态 | 耗时(ms) | 说明 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for r in records:
        reason = str(r.get("reason") or "").replace("|", "/").replace("\n", " ")[:160]
        lines.append(
            "| " + str(r.get("id")) + " | " + str(r.get("group")) + " | " + str(r.get("tier"))
            + " | " + str(r.get("shell")) + " | " + str(r.get("fixture") or "-")
            + " | " + str(r.get("status")) + " | " + str(r.get("elapsed_ms"))
            + " | " + reason + " |"
        )
    lines.append("")

    drows = [r for r in records if r.get("disturbances")]
    if drows:
        lines.append("## 打扰归因")
        lines.append("")
        for r in drows:
            for d in r.get("disturbances") or []:
                lines.append(
                    "- " + str(r.get("id")) + "/" + str(r.get("shell")) + ": kind="
                    + str((d or {}).get("kind"))
                    + " before=" + json.dumps((d or {}).get("before"), ensure_ascii=False)[:120]
                    + " after=" + json.dumps((d or {}).get("after"), ensure_ascii=False)[:120]
                )
        lines.append("")

    if meta.get("notes"):
        lines.append("## 备注")
        lines.append("")
        for note in meta["notes"]:
            lines.append("- " + str(note))
        lines.append("")
    return "\n".join(lines)


def write_report(
    records: List[Dict[str, Any]],
    report_path: str,
    meta: Optional[Dict[str, Any]] = None,
) -> str:
    text = render_markdown(records, meta)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    return text


__all__ = ["summarize", "render_markdown", "write_report"]
