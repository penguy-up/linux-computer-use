"""Latency benchmark suite for capture, windowing, AT-SPI, and OCR stages."""

from __future__ import annotations

import base64
import io
import math
import time
from typing import Any, Dict, List

from .atspi import get_accessibility_tree
from .atspi.tree import HAVE_ATSPI
from .screenshot import capture_screenshot_raw
from .vision.ocr import extract_text_boxes, is_ocr_available
from .windowing import list_windows


def compute_percentiles(samples_ms: List[float]) -> Dict[str, float]:
    """Compute min, p50, p95, and max (in ms) from a list of timing samples."""
    if not samples_ms:
        return {"count": 0, "min_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
    ordered = sorted(float(x) for x in samples_ms)
    n = len(ordered)

    def _pct(p: float) -> float:
        if n == 1:
            return ordered[0]
        rank = (p / 100.0) * (n - 1)
        lo = int(math.floor(rank))
        hi = int(math.ceil(rank))
        if lo == hi:
            return ordered[lo]
        frac = rank - lo
        return ordered[lo] + (ordered[hi] - ordered[lo]) * frac

    return {
        "count": n,
        "min_ms": round(ordered[0], 2),
        "p50_ms": round(_pct(50.0), 2),
        "p95_ms": round(_pct(95.0), 2),
        "max_ms": round(ordered[-1], 2),
    }


def _stage_summary(samples: List[float], status: str, reason: str = "") -> Dict[str, Any]:
    out: Dict[str, Any] = {"status": status, **compute_percentiles(samples)}
    if reason:
        out["reason"] = reason
    return out


def run_benchmark(iterations: int = 5, include_ocr: bool = False) -> Dict[str, Any]:
    """Run an end-to-end latency benchmark over capture, windowing, AT-SPI, and optional OCR."""
    iters = max(1, int(iterations))
    cap_samples: List[float] = []
    win_samples: List[float] = []
    atspi_samples: List[float] = []
    ocr_samples: List[float] = []
    total_samples: List[float] = []

    cap_reason = ""
    win_reason = ""
    atspi_reason = "" if HAVE_ATSPI else "python3-gi/Atspi unavailable"
    ocr_ok, ocr_avail_reason = is_ocr_available() if include_ocr else (False, "disabled (--bench-ocr not set)")
    ocr_reason = "" if ocr_ok else ocr_avail_reason

    for _ in range(iters):
        iter_total = 0.0
        last_img_bytes: bytes = b""

        t0 = time.monotonic()
        try:
            res = capture_screenshot_raw(output_format="png")
            raw_b64 = res[0] if isinstance(res, tuple) else b""
            if isinstance(raw_b64, str):
                last_img_bytes = base64.b64decode(raw_b64)
            elif isinstance(raw_b64, (bytes, bytearray)):
                last_img_bytes = bytes(raw_b64)
            dt = (time.monotonic() - t0) * 1000.0
            cap_samples.append(dt)
            iter_total += dt
        except Exception as exc:
            if not cap_reason:
                cap_reason = str(exc)

        t0 = time.monotonic()
        try:
            list_windows()
            dt = (time.monotonic() - t0) * 1000.0
            win_samples.append(dt)
            iter_total += dt
        except Exception as exc:
            if not win_reason:
                win_reason = str(exc)

        if HAVE_ATSPI:
            t0 = time.monotonic()
            try:
                get_accessibility_tree(max_depth=4)
                dt = (time.monotonic() - t0) * 1000.0
                atspi_samples.append(dt)
                iter_total += dt
            except Exception as exc:
                if not atspi_reason:
                    atspi_reason = str(exc)

        if include_ocr and ocr_ok and last_img_bytes:
            t0 = time.monotonic()
            try:
                from PIL import Image

                with Image.open(io.BytesIO(last_img_bytes)) as img:
                    extract_text_boxes(img, min_confidence=0.5)
                dt = (time.monotonic() - t0) * 1000.0
                ocr_samples.append(dt)
                iter_total += dt
            except Exception as exc:
                if not ocr_reason:
                    ocr_reason = str(exc)

        total_samples.append(iter_total)

    stages = {
        "capture": _stage_summary(cap_samples, "ok" if cap_samples else "skipped", cap_reason),
        "windowing": _stage_summary(win_samples, "ok" if win_samples else "skipped", win_reason),
        "atspi": _stage_summary(atspi_samples, "ok" if atspi_samples else "skipped", atspi_reason),
        "ocr": _stage_summary(ocr_samples, "ok" if ocr_samples else "skipped", ocr_reason),
        "total": _stage_summary(total_samples, "ok" if total_samples else "skipped"),
    }
    return {
        "iterations": iters,
        "include_ocr": bool(include_ocr),
        "stages": stages,
    }


def format_benchmark_report(report: Dict[str, Any]) -> str:
    """Format a run_benchmark() result into a human-readable table."""
    lines = [
        f"Deepin Computer Use Latency Benchmark (iterations={report.get('iterations', 0)}, include_ocr={report.get('include_ocr', False)})",
        f"{'Stage':<12} {'Status':<9} {'Count':>5} {'p50 (ms)':>10} {'p95 (ms)':>10} {'max (ms)':>10}  Notes",
        "-" * 78,
    ]
    stages = report.get("stages") or {}
    for name in ("capture", "windowing", "atspi", "ocr", "total"):
        st = stages.get(name)
        if not st:
            continue
        status = st.get("status", "skipped")
        count = int(st.get("count", 0))
        note = st.get("reason", "")
        if count > 0:
            lines.append(
                f"{name:<12} {status:<9} {count:>5} {st['p50_ms']:>10.2f} {st['p95_ms']:>10.2f} {st['max_ms']:>10.2f}  {note}"
            )
        else:
            lines.append(f"{name:<12} {status:<9} {count:>5} {'-':>10} {'-':>10} {'-':>10}  {note}")
    return "\n".join(lines)
