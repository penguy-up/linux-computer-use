"""步骤 DSL 与任务上下文（docs/E2E_TEST_PLAN.md §4）。

步骤编码（两种形态等价）：

- {"op": "screenshot", "format": "png", "expect_logical": true}
- {"screenshot": {"format": "png", "expect_logical": true}}

所有步骤 str 值先做占位符展开：{token} → ctx.token（每任务随机 8 位 hex）、
{app} → ctx.app_name。默认 timeout_ms=5000；失败抛 StepFailure(step, detail)。

角色匹配归一（fixtures 实测口径）：比较前 lower+strip，且
button ≡ push button、entry ≡ text、password ≡ password text。

窗口管理（minimize/close/focus/wait_window/expect_active/expect_window_gone）、
OCR 三步（find_text/wait_for_text/wait_for_screen_change）与 click_* 优先走
MCP 驱动（即使任务 shells=["helper"]）；runner 未加载 MCP 时该步抛
StepFailure(step, "needs mcp driver")。
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional

from .drivers.base import Driver, DriverError

DEFAULT_TIMEOUT_MS = 5000

# 每任务随机 token / 别名解析在 runner 里完成；{app} 的实际取值是拉起 fixture 的
# 应用名（qt_dialog→dcu-e2e-qt, gtk_dialog→dcu-e2e-gtk, sparse_canvas→dcu-e2e-canvas）。

_ROLE_ALIASES = (
    {"button", "push button"},
    {"text", "entry"},
    {"password", "password text"},
)


def norm_role(role: str) -> str:
    return str(role or "").strip().lower()


def roles_match(a: str, b: str) -> bool:
    na, nb = norm_role(a), norm_role(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    for group in _ROLE_ALIASES:
        if na in group and nb in group:
            return True
    return False


class StepFailure(Exception):
    """步骤失败；runner 记为 FAIL（首次尝试定成败，不重试）。

    ``code``：包装 DriverError 时保留其协议错误码（如 UNSUPPORTED），
    runner 据此把 "本壳不支持" 映射为 SKIP_SHELL 而非 FAIL。
    """

    def __init__(self, step: Dict[str, Any], detail: str, code: Optional[str] = None) -> None:
        super().__init__(detail)
        self.step = step
        self.detail = detail
        self.code = code


class Ctx:
    """单任务单壳的运行上下文。"""

    def __init__(
        self,
        token: str,
        drivers: Dict[str, Optional[Driver]],
        primary: Driver,
        tier: str,
        shell: str,
        env: Dict[str, Any],
        geometry: Optional[Dict[str, Any]] = None,
        desktop: Optional[Dict[str, Any]] = None,
        desktop_env: Optional[Dict[str, str]] = None,
        desktop_owner: str = "none",
        fixtures_mod: Any = None,
        repo_root: str = "",
    ) -> None:
        self.token = token
        self.app: Optional[Dict[str, Any]] = None
        self.app_name = ""
        self.nodes: List[Dict[str, Any]] = []
        self.node: Optional[Dict[str, Any]] = None
        self.shot: Optional[Dict[str, Any]] = None
        self.ocr: List[Dict[str, Any]] = []
        self.ocr_virtual_count = 0
        self.desktop = desktop
        self.desktop_id: Optional[str] = None  # 任务经 MCP 自建的隔离桌面 id
        self.desktop_owner = desktop_owner
        self.desktop_env = desktop_env or {}
        self.drivers = drivers
        self.primary = primary
        self.tier = tier
        self.shell = shell
        self.env = env
        self.geometry = geometry or {}
        self.fixtures_mod = fixtures_mod
        self.repo_root = repo_root
        self.fixture_procs: List[Any] = []
        self.teardown_hooks: List[Callable[[], None]] = []
        self.results: Dict[str, Any] = {"latencies": {}, "disturbances": [], "warnings": []}

    @property
    def mcp(self) -> Optional[Driver]:
        return self.drivers.get("mcp")


# ── 占位符 ───────────────────────────────────────────────────────────
def expand(value: Any, ctx: Ctx) -> Any:
    if isinstance(value, str):
        out = value
        if "{token}" in out:
            out = out.replace("{token}", ctx.token)
        if "{app}" in out:
            out = out.replace("{app}", ctx.app_name or (ctx.app or {}).get("name", ""))
        return out
    if isinstance(value, dict):
        return {k: expand(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, ctx) for v in value]
    return value


def _timed(ctx: Ctx, key: str, fn: Callable[[], Any]) -> Any:
    t0 = time.monotonic()
    res = fn()
    ctx.results["latencies"].setdefault(key, []).append(round((time.monotonic() - t0) * 1000.0, 2))
    return res


# ── 步骤内工具 ───────────────────────────────────────────────────────
def _refresh_nodes(ctx: Ctx, timeout_ms: int) -> List[Dict[str, Any]]:
    ctx.nodes = _timed(ctx, "tree", lambda: ctx.primary.tree(ctx.app, timeout_ms=timeout_ms))
    return ctx.nodes


def _find_node(
    ctx: Ctx, role: Optional[str], name: Optional[str], nodes: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    pool = nodes if nodes is not None else ctx.nodes
    role_n = norm_role(role) if role else None
    name_n = (name or "").strip().lower() if name else None
    exact = []
    fuzzy = []
    for n in pool:
        if role_n is not None and not roles_match(n.get("role", ""), role_n):
            continue
        node_name = str(n.get("name") or "").strip().lower()
        if name_n is None:
            exact.append(n)
        elif node_name == name_n:
            exact.append(n)
        elif name_n and name_n in node_name:
            fuzzy.append(n)
    if exact:
        return exact[0]
    if fuzzy:
        return fuzzy[0]
    raise StepFailure(
        {"op": "find"},
        "element not found: role=" + repr(role) + " name=" + repr(name)
        + " (tree has " + str(len(pool)) + " nodes)",
    )


def _need_mcp(ctx: Ctx, op: str) -> Driver:
    drv = ctx.drivers.get("mcp")
    if drv is None:
        raise StepFailure({"op": op}, "needs mcp driver")
    return drv


def _step_timeout(step: Dict[str, Any], args: Dict[str, Any], default: int = DEFAULT_TIMEOUT_MS) -> int:
    v = step.get("timeout_ms", args.get("timeout_ms", default))
    try:
        return max(200, int(v))
    except Exception:
        return default


# ── 步骤实现 ─────────────────────────────────────────────────────────
def _st_app(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    query = expand(args.get("query", "{app}"), ctx)
    deadline = time.monotonic() + timeout_ms / 1000.0
    last_err: Optional[Exception] = None
    while True:
        try:
            ctx.app = ctx.primary.find_app(query, timeout_ms=2000)
            break
        except DriverError as exc:
            last_err = exc
            if ctx.primary.alive() is False:
                raise StepFailure(step, "driver process exited during app lookup: " + str(exc))
        if time.monotonic() >= deadline:
            raise StepFailure(step, "app not found within " + str(timeout_ms) + "ms: " + str(last_err))
        time.sleep(0.25)
    ctx.app_name = str((ctx.app or {}).get("name") or query)


def _st_tree(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    nodes = _refresh_nodes(ctx, timeout_ms)
    min_nodes = int(args.get("min_nodes", 0) or 0)
    if len(nodes) < min_nodes:
        raise StepFailure(
            step,
            "tree has " + str(len(nodes)) + " nodes, expected >= " + str(min_nodes),
        )
    roles = args.get("roles") or []
    present = {norm_role(n.get("role", "")) for n in nodes}
    missing = []
    for r in roles:
        if not any(roles_match(r, p) for p in present):
            missing.append(str(r))
    if missing:
        raise StepFailure(step, "roles missing from tree: " + ", ".join(missing))


def _st_find(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    _refresh_nodes(ctx, timeout_ms)
    ctx.node = _find_node(ctx, args.get("role"), args.get("name"))


def _st_set_value(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    _refresh_nodes(ctx, timeout_ms)
    node = _find_node(ctx, args.get("role"), args.get("name"))
    ctx.primary.set_value(ctx.app, node, expand(args.get("value"), ctx))
    ctx.node = node


def _st_invoke(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    _refresh_nodes(ctx, timeout_ms)
    node = _find_node(ctx, args.get("role"), args.get("name"))
    ctx.primary.invoke(ctx.app, node)
    ctx.node = node


def _st_select_text(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    _refresh_nodes(ctx, timeout_ms)
    node = _find_node(ctx, args.get("role"), args.get("name"))
    ctx.primary.select_text(ctx.app, node, expand(args.get("text", ""), ctx))
    ctx.node = node


def _expect_compare(actual: Any, args: Dict[str, Any], step: Dict[str, Any], ctx: Ctx) -> None:
    actual_s = "" if actual is None else str(actual)
    checks = [
        ("equals", lambda a, e: a == e),
        ("contains", lambda a, e: e in a),
        ("not_equals", lambda a, e: a != e),
    ]
    applied = False
    for key, fn in checks:
        if key in args:
            applied = True
            expected = str(expand(args[key], ctx))
            if not fn(actual_s, expected):
                raise StepFailure(
                    step,
                    key + " failed: actual=" + repr(actual_s[:200]) + " expected=" + repr(expected[:200]),
                )
    if not applied:
        raise StepFailure(step, "expect_value/expect_text needs equals/contains/not_equals")


def _st_expect_value(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    nodes = _refresh_nodes(ctx, timeout_ms)
    node = _find_node(ctx, args.get("role"), args.get("name"), nodes)
    # text 字段：helper 取自 value="…" 预览；MCP 取自 atspi/tree.py 的 Text 接口
    # （密码节点强制 ""，语义与 helper [redacted] 对齐）
    _expect_compare(node.get("text"), args, step, ctx)


def _st_expect_redacted(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    nodes = _refresh_nodes(ctx, timeout_ms)
    node = _find_node(ctx, args.get("role"), args.get("name"), nodes)
    text = "" if node.get("text") is None else str(node.get("text"))
    if not node.get("is_password") or text not in ("", "[redacted]"):
        raise StepFailure(
            step,
            "expected redacted password field (is_password="
            + repr(bool(node.get("is_password")))
            + " text=" + repr(text[:60]) + ")",
        )


def _perform_action(
    ctx: Ctx, action: str, args: Dict[str, Any], timeout_ms: int
) -> Any:
    """expect_blocked / expect_error 共用：按 args 执行一个动作。"""
    driver = ctx.primary
    if action == "screenshot":
        return driver.screenshot(
            app=ctx.app,
            window=expand(args.get("window"), ctx) if args.get("window") else None,
            fmt=str(args.get("format", "png")),
        )
    if action in ("set_value", "invoke", "select_text"):
        nodes = ctx.nodes or _refresh_nodes(ctx, timeout_ms)
        node = _find_node(ctx, args.get("role"), args.get("name"), nodes)
        if action == "set_value":
            return driver.set_value(ctx.app, node, expand(args.get("value"), ctx))
        if action == "invoke":
            return driver.invoke(ctx.app, node)
        return driver.select_text(ctx.app, node, expand(args.get("text", ""), ctx))
    if action == "type_text":
        return driver.type_text(ctx.app, expand(args.get("text", ""), ctx))
    if action == "press_key":
        return driver.press_key(ctx.app, str(args.get("key", "")), list(args.get("modifiers") or []))
    if action == "click_text":
        return _need_mcp(ctx, "expect_error/click_text").click_text(
            expand(args.get("text", ""), ctx),
            window=expand(args.get("window"), ctx) if args.get("window") else None,
        )
    raise StepFailure({"op": action}, "unknown action for expect_blocked/expect_error: " + action)


def _st_expect_blocked(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    action = str(args.get("action") or "")
    try:
        _perform_action(ctx, action, args, timeout_ms)
    except DriverError:
        return  # 动作被拒 = 通过
    except StepFailure:
        return  # 元素缺失等按驱动层失败同样视为被拒
    raise StepFailure(step, "action " + repr(action) + " unexpectedly succeeded (expected blocked)")


def _st_expect_error(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    action = str(args.get("action") or "")
    expected_code = str(args.get("code") or "")
    try:
        _perform_action(ctx, action, args, timeout_ms)
    except DriverError as exc:
        actual = exc.code
        if expected_code and actual != expected_code:
            raise StepFailure(
                step,
                "expected code " + expected_code + " but got " + repr(actual)
                + ": " + str(exc.message)[:200],
            )
        return
    raise StepFailure(
        step,
        "expected error " + (expected_code and (expected_code + " ") or "")
        + "from action " + repr(action) + " but it succeeded",
    )


def _st_screenshot(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    fmt = str(args.get("format", "png"))
    shot = _timed(
        ctx,
        "screenshot",
        lambda: ctx.primary.screenshot(
            app=ctx.app,
            window=expand(args.get("window"), ctx) if args.get("window") else None,
            fmt=fmt,
            max_bytes=args.get("max_bytes"),
            som=bool(args.get("som", False)),
        ),
    )
    ctx.shot = shot
    if args.get("expect_logical"):
        geom = ctx.geometry or {}
        lw = int(geom.get("logical_width") or 0)
        lh = int(geom.get("logical_height") or 0)
        if lw <= 0 or lh <= 0:
            raise StepFailure(step, "expect_logical requires desktop geometry probe: " + repr(geom))
        w, h = int(shot.get("width") or 0), int(shot.get("height") or 0)
        if w != lw or h != lh:
            raise StepFailure(
                step,
                "screenshot size " + str(w) + "x" + str(h) + " != logical " + str(lw) + "x" + str(lh),
            )
        cml = shot.get("coordinates_match_logical")
        if cml is False:
            raise StepFailure(step, "coordinates_match_logical is False for full-screen shot")
    max_bytes = args.get("max_bytes")
    if max_bytes is not None:
        actual = int(shot.get("bytes") or 0)
        if actual > int(max_bytes):
            raise StepFailure(
                step,
                "screenshot bytes " + str(actual) + " > max_bytes " + str(int(max_bytes)),
            )


def _st_type_text(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    ctx.primary.type_text(ctx.app, expand(args.get("text", ""), ctx))


def _st_paste(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    ctx.primary.paste(ctx.app, expand(args.get("text", ""), ctx))


def _st_press_key(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    ctx.primary.press_key(ctx.app, str(args.get("key", "")), list(args.get("modifiers") or []))


def _st_find_text(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    drv = _need_mcp(ctx, "find_text")
    text = expand(args.get("text", ""), ctx)
    matches = drv.find_text(text, window=expand(args.get("window"), ctx) if args.get("window") else None)
    if not matches:
        raise StepFailure(step, "find_text: no OCR match for " + repr(text))
    ctx.ocr = matches
    target = args.get("in_bounds_of") or {}
    if target:
        bounds, bounds_src = _bounds_for_target(ctx, target, timeout_ms)
        if not bounds:
            raise StepFailure(step, "in_bounds_of node has no bounds (details unavailable)")
        tol = 4
        hit = None
        for m in matches:
            x, y = int(m.get("x", -10**9)), int(m.get("y", -10**9))
            w, h = int(m.get("width", 0)), int(m.get("height", 0))
            bx, by, bw, bh = int(bounds["x"]), int(bounds["y"]), int(bounds["w"]), int(bounds["h"])
            if (
                x + tol >= bx
                and y + tol >= by
                and x + w - tol <= bx + bw + tol
                and y + h - tol <= by + bh + tol
            ):
                hit = m
                break
        if hit is None:
            raise StepFailure(
                step,
                "OCR match not inside bounds of "
                + repr(target)
                + " (source=" + bounds_src + ")"
                + " bounds=" + json.dumps(bounds)
                + " matches=" + json.dumps(matches[:2], ensure_ascii=False)[:300],
            )


def _bounds_for_target(
    ctx: Ctx, target: Dict[str, Any], timeout_ms: int
) -> Any:
    """in_bounds_of 的 bounds 来源。

    helper 的 getState bounds 是按可信窗口 bounds 重定基后的全局逻辑坐标
    （交付物自身的 frame-relative 缓解）；MCP get_accessibility_tree 的原始
    SCREEN extents 在本机实测为窗口相对坐标，不可直接与屏幕逻辑坐标比较。
    故：helper 驱动可用时优先取 helper 树 bounds，否则退回 primary 树。
    """
    helper_drv = ctx.drivers.get("helper")
    if helper_drv is not None and ctx.app_name:
        try:
            happ = helper_drv.find_app(ctx.app_name, timeout_ms=3000)
            hnodes = helper_drv.tree(happ, timeout_ms=8000)
            node = _find_node(ctx, target.get("role"), target.get("name"), hnodes)
            if node.get("bounds"):
                return node.get("bounds"), "helper"
        except StepFailure:
            pass
        except DriverError:
            pass
    if not ctx.nodes:
        _refresh_nodes(ctx, timeout_ms)
    node = _find_node(ctx, target.get("role"), target.get("name"))
    return node.get("bounds"), "primary"


def _st_wait_for_text(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    drv = _need_mcp(ctx, "wait_for_text")
    text = expand(args.get("text", ""), ctx)
    wait_ms = int(args.get("timeout_ms", timeout_ms))
    res = drv.wait_for_text(
        text,
        wait_ms,
        window=expand(args.get("window"), ctx) if args.get("window") else None,
    )
    if not res.get("found"):
        raise StepFailure(step, "wait_for_text: " + repr(text) + " not found within " + str(wait_ms) + "ms")
    ctx.ocr = [m for m in (res.get("matches") or []) if isinstance(m, dict)]


def _st_wait_for_screen_change(
    ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int
) -> None:
    drv = _need_mcp(ctx, "wait_for_screen_change")
    wait_ms = int(args.get("timeout_ms", timeout_ms))
    res = drv.wait_for_screen_change(wait_ms)
    if not res.get("changed", True):
        raise StepFailure(step, "wait_for_screen_change: no visual change within " + str(wait_ms) + "ms")


def _st_virtual_ocr_nodes(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    nodes = _refresh_nodes(ctx, timeout_ms)
    count = sum(1 for n in nodes if n.get("virtual"))
    ctx.ocr_virtual_count = count
    min_nodes = int(args.get("min", 1))
    if count < min_nodes:
        raise StepFailure(
            step,
            "virtual OCR nodes " + str(count) + " < min " + str(min_nodes),
        )


# ── 窗口管理（契约：一律优先 MCP；未加载 MCP 即 needs mcp driver）────
def _st_minimize(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    _need_mcp(ctx, "minimize").minimize_window(expand(args.get("window", "{app}"), ctx))


def _st_focus(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    _need_mcp(ctx, "focus").focus_window(expand(args.get("window", "{app}"), ctx))


def _st_close(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    _need_mcp(ctx, "close").close_window(expand(args.get("window", "{app}"), ctx))


def _st_wait_window(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    drv = _need_mcp(ctx, "wait_window")
    query = expand(args.get("window", "{app}"), ctx)
    wait_ms = int(args.get("timeout_ms", timeout_ms))
    found = drv.wait_for_window(query, wait_ms)
    if not found:
        raise StepFailure(step, "window " + repr(query) + " not found within " + str(wait_ms) + "ms")


def _st_expect_active(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    drv = _need_mcp(ctx, "expect_active")
    query = expand(args.get("window", "{app}"), ctx)
    deadline = time.monotonic() + timeout_ms / 1000.0
    last = None
    while True:
        last = drv.active_window()
        if last is not None:
            app_id, title = str(last[0] or ""), str(last[1] or "")
            q = query.strip().lower()
            if q and (q in app_id.lower() or q in title.lower()):
                return
        if time.monotonic() >= deadline:
            raise StepFailure(
                step, "active window " + repr(last) + " does not match " + repr(query)
            )
        time.sleep(0.25)


def _st_expect_window_gone(
    ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int
) -> None:
    drv = _need_mcp(ctx, "expect_window_gone")
    query = expand(args.get("window", "{app}"), ctx)
    deadline = time.monotonic() + int(args.get("timeout_ms", timeout_ms)) / 1000.0
    while True:
        wins = _timed(ctx, "list_windows", drv.list_windows)
        if not any(drv._window_matches(w, query) for w in wins):
            return
        if time.monotonic() >= deadline:
            raise StepFailure(step, "window " + repr(query) + " still present after timeout")
        time.sleep(0.25)


def _st_sentinel_unchanged(
    ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int
) -> None:
    sentinel = ctx.env.get("_sentinel") if isinstance(ctx.env, dict) else None
    if sentinel is None:
        raise StepFailure(step, "no sentinel attached to ctx")
    disturbances = sentinel.diff()
    if disturbances:
        raise StepFailure(step, "host changed: " + json.dumps(disturbances, ensure_ascii=False)[:400])


def _st_sleep(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    ms = max(0, min(int(args.get("ms", 0) or 0), 30000))
    time.sleep(ms / 1000.0)


# ── 隔离桌面（任务自建第二个桌面；与 runner 承载 fixture 的桌面分开）──
def _st_isolated_desktop(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    """任务自己的隔离桌面。

    优先经 MCP 驱动创建：隔离桌面注册表是 MCP server 进程内的
    _ISOLATED_DESKTOPS，runner 进程内 create 的桌面对该进程 "untracked"，
    之后 MCP 的 stop/launch 工具都碰不到它（实测报错）。无 MCP 驱动时才
    回退进程内 create/stop（成对使用，同属本进程注册表）。
    """
    if ctx.desktop_id:
        return  # 本任务已建，幂等
    width = int(args.get("width", 1280))
    height = int(args.get("height", 720))
    backend = str(args.get("backend", "auto"))
    mcp_drv = ctx.drivers.get("mcp")
    if mcp_drv is not None:
        res = mcp_drv.create_isolated_desktop(backend=backend, width=width, height=height)
        if not res.get("success"):
            raise StepFailure(
                step,
                "create_isolated_desktop(mcp) failed: " + str(res.get("error") or res),
            )
        ctx.desktop_id = str(res.get("desktop_id") or "")
        ctx.desktop = res  # 含 runtime_dir/socket_path/wayland_display，供 isolated_launch 用
        ctx.desktop_owner = "task"
        return
    # 回退：进程内注册表，成对建/停
    from deepin_computer_use.isolation import create_isolated_desktop

    res = create_isolated_desktop(
        name="dcu-e2e-" + ctx.token,
        backend=backend,
        width=width,
        height=height,
    )
    if not res.get("success"):
        raise StepFailure(step, "create_isolated_desktop failed: " + str(res.get("error") or res))
    ctx.desktop = res
    ctx.desktop_id = str(res.get("desktop_id") or "")
    ctx.desktop_owner = "task"


def _st_isolated_launch(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    if not ctx.desktop or not ctx.desktop_id:
        raise StepFailure(step, "isolated_launch requires ctx.desktop (run isolated_desktop first)")
    fixture = expand(args.get("fixture", "dialog"), ctx)
    _launch_fixture_process(ctx, fixture, extra_args=list(args.get("fixture_args") or []))
    query = ctx.app_name or fixture
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        try:
            ctx.app = ctx.primary.find_app(query, timeout_ms=2000)
            ctx.app_name = str((ctx.app or {}).get("name") or query)
            return
        except DriverError as exc:
            if time.monotonic() >= deadline:
                raise StepFailure(step, "isolated fixture app not found: " + str(exc))
        time.sleep(0.25)


def _st_stop_desktop(ctx: Ctx, step: Dict[str, Any], args: Dict[str, Any], timeout_ms: int) -> None:
    if not ctx.desktop_id:
        raise StepFailure(step, "no task-owned isolated desktop to stop")
    mcp_drv = ctx.drivers.get("mcp")
    if mcp_drv is not None:
        mcp_drv.stop_isolated_desktop(ctx.desktop_id)
    else:
        # 与进程内 create 成对回退（同属本进程注册表）
        from deepin_computer_use.isolation import stop_isolated_desktop

        ok = stop_isolated_desktop(ctx.desktop_id)
        if not ok:
            raise StepFailure(step, "stop_isolated_desktop reported failure")
    ctx.desktop = None
    ctx.desktop_id = None
    ctx.desktop_owner = "none"


# ── fixture 拉起（runner 与 isolated_launch 共用）───────────────────
def fixture_env(base_env: Dict[str, str], repo_root: str) -> Dict[str, str]:
    env = dict(base_env)
    env.update(
        {
            "QT_QPA_PLATFORM": "wayland",
            "GDK_BACKEND": "wayland",
            "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
            "GTK_MODULES": "gail:atk-bridge",
            "NO_AT_BRIDGE": "0",
            "GSETTINGS_BACKEND": "memory",
        }
    )
    old = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join([repo_root, old]) if old else repo_root
    return env


def _launch_fixture_process(ctx: Ctx, fixture: str, extra_args: Optional[List[str]] = None) -> Any:
    """拉起 fixture：优先复用 fixtures.launch（已处理 PYTHONPATH/cwd/静默）。"""
    name = fixture
    app = fixture
    fm = ctx.fixtures_mod
    if fm is not None:
        try:
            name = fm.resolve(fixture)
            app = fm.app_name(name)
        except Exception as exc:
            raise StepFailure({"op": "fixture"}, "unknown fixture " + repr(fixture) + ": " + str(exc))
    env = fixture_env(ctx.desktop_env or {}, ctx.repo_root)
    token = ctx.token
    proc = None
    if fm is not None and hasattr(fm, "launch"):
        proc = fm.launch(name, token, env, extra_args)
    else:  # 兜底：fixtures 包尚未落地
        mod = "tests.e2e.fixtures." + name
        cmd = [sys.executable, "-m", mod, "--token", token] + list(extra_args or [])
        child_env = dict(env)
        old = child_env.get("PYTHONPATH")
        child_env["PYTHONPATH"] = os.pathsep.join([ctx.repo_root, old]) if old else ctx.repo_root
        proc = subprocess.Popen(
            cmd,
            env=child_env,
            cwd=ctx.repo_root or None,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    ctx.app_name = app
    ctx.fixture_procs.append(proc)
    return proc


# ── 分发 ─────────────────────────────────────────────────────────────
HANDLERS: Dict[str, Callable[[Ctx, Dict[str, Any], Dict[str, Any], int], None]] = {
    "app": _st_app,
    "tree": _st_tree,
    "find": _st_find,
    "set_value": _st_set_value,
    "invoke": _st_invoke,
    "select_text": _st_select_text,
    "expect_value": _st_expect_value,
    "expect_text": _st_expect_value,
    "expect_redacted": _st_expect_redacted,
    "expect_blocked": _st_expect_blocked,
    "expect_error": _st_expect_error,
    "screenshot": _st_screenshot,
    "type_text": _st_type_text,
    "paste": _st_paste,
    "press_key": _st_press_key,
    "find_text": _st_find_text,
    "wait_for_text": _st_wait_for_text,
    "wait_for_screen_change": _st_wait_for_screen_change,
    "virtual_ocr_nodes": _st_virtual_ocr_nodes,
    "minimize": _st_minimize,
    "focus": _st_focus,
    "close": _st_close,
    "wait_window": _st_wait_window,
    "expect_active": _st_expect_active,
    "expect_window_gone": _st_expect_window_gone,
    "sentinel_unchanged": _st_sentinel_unchanged,
    "sleep": _st_sleep,
    "isolated_desktop": _st_isolated_desktop,
    "isolated_launch": _st_isolated_launch,
    "stop_desktop": _st_stop_desktop,
}

EXPECTED_STEP_OPS = {
    # 窗口/OCR/click_* 在 helper 壳无 MCP 时报 needs mcp driver
    "click_text",
    "click_mark",
}


def normalize_step(step: Dict[str, Any]) -> Any:
    """支持三种编码：{"op": name, ...args}、{"step": name, ...args}、{name: {...args}}。"""
    for key in ("op", "step"):
        if key in step and isinstance(step[key], str):
            # timeout_ms 保留在 args 中：wait_window / expect_window_gone / sleep 等
            # 以参数形式读取自己的等待时长
            return str(step[key]), {k: v for k, v in step.items() if k not in ("op", "step")}
    for key, val in step.items():
        if isinstance(val, dict):
            return str(key), dict(val)
    raise StepFailure(step, "cannot parse step encoding: " + json.dumps(step, ensure_ascii=False)[:200])


def run_step(ctx: Ctx, step: Dict[str, Any]) -> None:
    op, args = normalize_step(step)
    timeout_ms = _step_timeout(step, args)
    handler = HANDLERS.get(op)
    if handler is None:
        raise StepFailure(step, "unknown step op: " + repr(op))
    try:
        handler(ctx, step, args, timeout_ms)
    except DriverError as exc:
        raise StepFailure(
            step,
            "driver error" + ("[" + str(exc.code) + "]" if exc.code else "")
            + ": " + str(exc.message)[:300],
        ) from exc


def run_steps(ctx: Ctx, steps: List[Dict[str, Any]]) -> None:
    for step in steps or []:
        run_step(ctx, step)


def run_teardown(ctx: Ctx, steps: List[Dict[str, Any]]) -> List[str]:
    """teardown 总是执行；失败只记 warning，不影响任务结果。"""
    warnings: List[str] = []
    for step in steps or []:
        try:
            run_step(ctx, step)
        except StepFailure as exc:
            warnings.append("teardown step failed: " + exc.detail)
        except DriverError as exc:
            warnings.append("teardown driver error: " + str(exc.message)[:200])
        except Exception as exc:
            warnings.append("teardown error: " + repr(exc))
    for hook in ctx.teardown_hooks:
        try:
            hook()
        except Exception as exc:
            warnings.append("teardown hook failed: " + repr(exc))
    return warnings


def make_token() -> str:
    return secrets.token_hex(4)  # 8 位 hex


# runner 使用的公开别名（fixture 拉起对 runner 与 isolated_launch 共用）
launch_fixture = _launch_fixture_process

__all__ = [
    "StepFailure",
    "Ctx",
    "expand",
    "roles_match",
    "norm_role",
    "run_step",
    "run_steps",
    "run_teardown",
    "make_token",
    "fixture_env",
    "launch_fixture",
    "normalize_step",
    "HANDLERS",
    "EXPECTED_STEP_OPS",
    "DEFAULT_TIMEOUT_MS",
]
