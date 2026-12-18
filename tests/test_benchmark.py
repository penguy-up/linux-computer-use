"""Unit tests for latency benchmark module and CLI --bench."""

from __future__ import annotations

from unittest.mock import patch

from PIL import Image

from deepin_computer_use.benchmark import compute_percentiles, format_benchmark_report, run_benchmark


class TestComputePercentiles:
    def test_empty_and_single_sample(self):
        assert compute_percentiles([]) == {"count": 0, "min_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
        assert compute_percentiles([12.345]) == {"count": 1, "min_ms": 12.35, "p50_ms": 12.35, "p95_ms": 12.35, "max_ms": 12.35}

    def test_multiple_samples_sorted_and_interpolated(self):
        res = compute_percentiles([50.0, 10.0, 30.0, 20.0, 40.0])
        assert res["count"] == 5
        assert res["min_ms"] == 10.0
        assert res["p50_ms"] == 30.0
        assert res["p95_ms"] == 48.0
        assert res["max_ms"] == 50.0


class TestRunBenchmark:
    def test_run_benchmark_skips_unavailable_stages_gracefully(self):
        img = Image.new("RGB", (64, 64), color=(0, 0, 0))
        import io

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png_bytes = buf.getvalue()

        with patch("deepin_computer_use.benchmark.capture_screenshot_raw", return_value=(png_bytes, "png", 64, 64)), patch(
            "deepin_computer_use.benchmark.list_windows", return_value=[{"id": 1}]
        ), patch("deepin_computer_use.benchmark.HAVE_ATSPI", False), patch(
            "deepin_computer_use.benchmark.is_ocr_available", return_value=(False, "missing rapidocr")
        ):
            report = run_benchmark(iterations=2, include_ocr=True)

        assert report["iterations"] == 2
        assert report["stages"]["capture"]["status"] == "ok"
        assert report["stages"]["capture"]["count"] == 2
        assert report["stages"]["windowing"]["status"] == "ok"
        assert report["stages"]["atspi"]["status"] == "skipped"
        assert report["stages"]["ocr"]["status"] == "skipped"
        assert report["stages"]["total"]["status"] == "ok"

        text = format_benchmark_report(report)
        assert "capture" in text
        assert "total" in text
        assert "p50 (ms)" in text
