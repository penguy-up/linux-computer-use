"""E2E harness 冒烟测试（integration 标记，默认 pytest 排除）。

pyproject.toml 的 addopts 为 "-m 'not integration'"，因此本文件默认不参与
收集执行；CI/手动用  pytest -m integration  显式触发。断言口径：

- runner 退出码 ∈ {0, 2}（0=达标，2=成功率不达标；1/3 都算基础设施或用法错误）；
- 不允许出现 status=="ERROR" 的记录（探针/驱动/fixture 拉起都应正常）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

_REPO_ROOT = Path(__file__).resolve().parents[1]
_RUNNER = _REPO_ROOT / "tests" / "e2e" / "runner.py"


def test_smoke_isolated(tmp_path: Path) -> None:
    out_path = tmp_path / "e2e-results.jsonl"
    proc = subprocess.run(
        [
            sys.executable,
            str(_RUNNER),
            "--tier", "B",
            "--desktop", "isolated",
            "--shell", "both",
            "--smoke",
            "--json",
            "--out", str(out_path),
            "--runtime-dir", str(tmp_path / "runtime"),
        ],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert proc.returncode in (0, 2), (
        "runner exit=" + str(proc.returncode) + " stdout=" + proc.stdout[-800:]
        + " stderr=" + proc.stderr[-800:]
    )
    # 最后一行是 JSON 汇总
    lines = [x for x in proc.stdout.strip().splitlines() if x.strip()]
    assert lines, "runner printed no summary"
    summary = json.loads(lines[-1])
    assert summary.get("error", 0) == 0, "records contain ERROR: " + json.dumps(summary)[:400]

    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            assert rec.get("status") != "ERROR", (
                "record " + str(rec.get("id")) + "/" + str(rec.get("shell"))
                + " is ERROR: " + str(rec.get("reason"))[:300]
            )
