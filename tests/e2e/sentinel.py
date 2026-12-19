"""宿主哨兵（推广 scripts/test_isolated_e2e.py 的 check_host_unchanged）。

口径（docs/E2E_TEST_PLAN.md §2.2 + 集成实测修订）：
- 快照 = 窗口列表签名（identifier/app_id/title/pid 排序元组，忽略 fixture 自身
  窗口：app_id 或 title 含任务 app 名的都算）+ 活动窗口 (app_id, title) +
  剪贴板文本；
- fixture 相关的活动窗口切换（fixture ↔ 其它/None，两个方向）不算打扰；
- 任何一项采集失败只记 warning，该分量本轮不参与比较，绝不算打扰；
- after() 若因桌面已被 stop 等原因整体采集失败，跳过比较；
- 隔离模式下哨兵观测的是隔离桌面自身（socket_path 指向桌面）——这是预期。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from deepin_computer_use.wayland.clipboard import read_clipboard_text
from deepin_computer_use.windowing import get_active_window, list_windows


def _norm_clip(v: Optional[str]) -> str:
    return "" if v is None else str(v)


class HostSentinel:
    """任务前后的宿主状态哨兵。"""

    def __init__(self, socket_path: Optional[str] = None, ignore_apps: Iterable[str] = ()) -> None:
        self.socket_path = socket_path
        # 子串匹配：GTK fixture 的窗口 app_id 可能退化为进程名，但 title 是任务 app 名
        self.ignore_apps = [str(a).lower() for a in (ignore_apps or ()) if a]
        self.warnings: List[str] = []
        self._before: Optional[Dict[str, Any]] = None
        self._last_diff: List[Dict[str, Any]] = []

    # ── 采集 ─────────────────────────────────────────────────────────
    def _is_fixture_window(self, app_id: str, title: str) -> bool:
        hay = (app_id + " " + title).lower()
        return any(a and a in hay for a in self.ignore_apps)

    def _windows(self) -> Optional[tuple]:
        """窗口签名；采集失败返回 None（记 warning，不算打扰）。"""
        try:
            wins = list_windows(socket_path=self.socket_path) if self.socket_path else list_windows()
        except Exception as exc:
            self.warnings.append("sentinel list_windows failed: " + str(exc))
            return None
        rows = []
        for w in wins or []:
            if not isinstance(w, dict):
                continue
            app_id = str(w.get("app_id") or "").lower()
            title = str(w.get("title") or "")
            if self._is_fixture_window(app_id, title):
                continue  # 任务自身 fixture 的窗口不算打扰
            ident = w.get("identifier")
            if ident is None:
                ident = w.get("id")
            rows.append((str(ident or ""), app_id, title, w.get("pid")))
        return tuple(sorted(rows))

    def _active(self) -> Optional[tuple]:
        """活动窗口 (app_id, title)；采集失败返回 None。"""
        try:
            app, title = (
                get_active_window(socket_path=self.socket_path)
                if self.socket_path
                else get_active_window()
            )
        except Exception as exc:
            self.warnings.append("sentinel get_active_window failed: " + str(exc))
            return None
        if app is None and title is None:
            return None
        return (str(app or ""), str(title or ""))

    def _clipboard(self) -> Optional[str]:
        try:
            text = (
                read_clipboard_text(socket_path=self.socket_path)
                if self.socket_path
                else read_clipboard_text()
            )
        except Exception as exc:
            self.warnings.append("sentinel read_clipboard_text failed: " + str(exc))
            return None
        return _norm_clip(text)

    def snapshot(self) -> Dict[str, Any]:
        """返回 {"windows": (sig|None, ok), "active": ..., "clipboard": ...}。

        ok=False 表示该分量本轮不可信（采集失败），比较时跳过。
        """
        wins = self._windows()
        active = self._active()
        clip = self._clipboard()
        return {
            "windows": (wins, wins is not None),
            "active": (active, True),
            "clipboard": (clip, True),
        }

    # ── 基线与对比 ───────────────────────────────────────────────────
    def before(self) -> Dict[str, Any]:
        self._before = self.snapshot()
        return self._before

    @staticmethod
    def _active_is_fixture(active: Optional[tuple], ignore: List[str]) -> bool:
        if not active:
            return False
        hay = (str(active[0]) + " " + str(active[1])).lower()
        return any(a and a in hay for a in ignore)

    def diff(self) -> List[Dict[str, Any]]:
        """与 before 基线对比，返回打扰列表（不更新基线）。

        - 任一分量 before/after 只要有一侧采集失败 → 该分量跳过；
        - active 在「fixture ↔ 其它/None」之间切换不算打扰。
        """
        if self._before is None:
            self.warnings.append("sentinel diff called before before(); treating current as baseline")
            self._before = self.snapshot()
        try:
            after = self.snapshot()
        except Exception as exc:
            self.warnings.append("sentinel after-snapshot failed, skipping compare: " + str(exc))
            self._last_diff = []
            return []

        disturbances: List[Dict[str, Any]] = []
        b, a = self._before, after

        bw, bw_ok = b["windows"]
        aw, aw_ok = a["windows"]
        if bw_ok and aw_ok and bw != aw:
            disturbances.append(
                {
                    "kind": "windows",
                    "before": [list(r) for r in bw],
                    "after": [list(r) for r in aw],
                }
            )
        elif not (bw_ok and aw_ok):
            self.warnings.append("sentinel windows unavailable ("
                                 + "before_ok=" + str(bw_ok) + " after_ok=" + str(aw_ok)
                                 + "); skipped compare")

        ba, ba_ok = b["active"]
        aa, aa_ok = a["active"]
        if ba_ok and aa_ok and ba != aa:
            if self._active_is_fixture(ba, self.ignore_apps) or self._active_is_fixture(aa, self.ignore_apps):
                pass  # fixture ↔ 其它/None 的焦点切换不算打扰
            else:
                disturbances.append(
                    {"kind": "active", "before": ba, "after": aa}
                )

        bc, bc_ok = b["clipboard"]
        ac, ac_ok = a["clipboard"]
        if bc_ok and ac_ok and bc != ac:
            disturbances.append(
                {
                    "kind": "clipboard",
                    "before": (bc or "")[:120],
                    "after": (ac or "")[:120],
                }
            )

        self._last_diff = disturbances
        return disturbances

    def after(self) -> List[Dict[str, Any]]:
        """任务结束：diff 一次（供 runner 记录 disturbances 字段）。

        桌面已被任务 stop（T32）等场景下采集会失败 → 跳过比较，仅记 warning。
        """
        try:
            return self.diff()
        except Exception as exc:  # 防御：哨兵异常不影响任务结果
            self.warnings.append("sentinel after() failed: " + str(exc))
            return []


__all__ = ["HostSentinel"]
