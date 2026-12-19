"""真机 E2E fixture 注册表与启动器（docs/E2E_TEST_PLAN.md §3/§4）。

fixture 是带 AT-SPI 语义（或刻意稀疏）的对话框/画布应用：runner 在目标
合成器会话内通过 :func:`launch` 拉起它们，任务 DSL 用 ``{app}`` 占位符
引用其应用名。对 harness 的契约只有三个函数：

- ``resolve(name)``：别名解析（"dialog" → PyQt5 可导入则 "qt_dialog"，
  否则 "gtk_dialog"）；其余名字原样返回。
- ``app_name(name)``：fixture 名（含别名）→ 应用名。
- ``launch(name, token, env, extra_args=None)``：在 ``env`` 描述的会话里
  拉起 fixture 进程（独立会话、输出静默），返回 ``subprocess.Popen``。

本模块只新建文件，不修改任何既有文件；runner/driver 由 harness 实现者维护。
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from typing import Dict, List, Optional

# fixture 名 → 模块 / 应用名 / 工具箱。app 名同时作为 Wayland app_id、
# 窗口标题与 AT-SPI 应用名，保证三种窗口指纹口径一致。
# sparse_canvas 在 PyQt5 可用时走 Qt，否则 GTK3，故 toolkit 仅是首选口径。
FIXTURES: Dict[str, Dict[str, str]] = {
    "qt_dialog": {
        "module": "tests.e2e.fixtures.qt_dialog",
        "app": "dcu-e2e-qt",
        "toolkit": "qt",
    },
    "gtk_dialog": {
        "module": "tests.e2e.fixtures.gtk_dialog",
        "app": "dcu-e2e-gtk",
        "toolkit": "gtk",
    },
    "sparse_canvas": {
        "module": "tests.e2e.fixtures.sparse_canvas",
        "app": "dcu-e2e-canvas",
        "toolkit": "qt",
    },
}

# 仓库根目录：保证 ``python -m tests.e2e.fixtures.<mod>`` 不依赖 runner 的 cwd。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def resolve(name: str) -> str:
    """解析 fixture 别名；已知别名之外的名字原样返回。"""
    if name == "dialog":
        if importlib.util.find_spec("PyQt5") is not None:
            return "qt_dialog"
        return "gtk_dialog"
    return name


def app_name(name: str) -> str:
    """fixture 名（含别名）→ 应用名，即任务 DSL 的 ``{app}`` 取值。

    未知名字抛 ``KeyError``（fail-fast，便于 runner 归因为 ERROR）。
    """
    return FIXTURES[resolve(name)]["app"]


def launch(
    name: str,
    token: str,
    env: Dict[str, str],
    extra_args: Optional[List[str]] = None,
) -> subprocess.Popen:
    """在 ``env`` 描述的合成器会话里拉起 fixture，返回 Popen。

    - ``start_new_session=True``：进程组独立，teardown 可整组 terminate；
    - stdout → DEVNULL：fixture 不向 stdout 打印任何内容，静默本身就是
      口径的一部分（stdin 同样关闭，避免抢占组合键）；
    - stderr：``env["DCU_E2E_FIXTURE_LOG_DIR"]`` 非空时写
      ``<dir>/fixture-<name>-<token>.stderr.log``（Qt a11y 诊断用），
      未设置则 DEVNULL（维持原有静默口径）；
    - ``PYTHONPATH`` 注入仓库根并 ``cwd=`` 仓库根：模块路径统一为
      ``tests.e2e.fixtures.<mod>``，与 runner 从任何目录启动解耦。
    """
    spec = FIXTURES[resolve(name)]
    child_env = dict(env)
    old_path = child_env.get("PYTHONPATH")
    child_env["PYTHONPATH"] = (
        os.pathsep.join([_REPO_ROOT, old_path]) if old_path else _REPO_ROOT
    )
    cmd = [sys.executable, "-m", spec["module"], "--token", token]
    cmd.extend(extra_args or [])
    log_dir = (child_env.get("DCU_E2E_FIXTURE_LOG_DIR") or "").strip()
    err_target = subprocess.DEVNULL
    err_handle = None
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
        err_path = os.path.join(log_dir, "fixture-" + name + "-" + token + ".stderr.log")
        err_handle = open(err_path, "wb")
        err_target = err_handle
    try:
        return subprocess.Popen(
            cmd,
            env=child_env,
            cwd=_REPO_ROOT,
            stdout=subprocess.DEVNULL,
            stderr=err_target,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    finally:
        # Popen 已 dup 出子进程侧 fd；父进程侧句柄用完即关，避免 fd 泄漏
        if err_handle is not None:
            err_handle.close()
