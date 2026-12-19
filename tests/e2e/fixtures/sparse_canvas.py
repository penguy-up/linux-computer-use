"""E2E fixture：稀疏画布（docs/E2E_TEST_PLAN.md §3 的 sparse_canvas）。

画布上没有 AT-SPI 语义角色的文本，只能靠 OCR/像素路径观测，用于
T06–T09（虚拟 OCR 节点 / find_text / wait_for_text / wait_for_screen_change）：

- ``--delay-ms N``（默认 0）之后才首绘：画布中心绘制 token（字号 28）；
- 首绘约 1000 ms 后再在下方绘制第二行 "phase2" 并重绘，
  为 ``wait_for_screen_change`` 提供两阶段画面变化。

PyQt5 可用则走 Qt（QPainter.drawText），否则 GTK3（Gtk.DrawingArea +
cairo show_text），两实现语义一致。app 名 / 窗口标题均为 dcu-e2e-canvas；
不向 stdout 打印任何内容；两套工具箱都不可用时 ``sys.exit(3)``。
"""

from __future__ import annotations

import argparse
import secrets
import sys


def _random_token() -> str:
    return secrets.token_hex(4)


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="E2E fixture: sparse canvas without a11y roles (silent on stdout)"
    )
    parser.add_argument("--token", default=_random_token())
    parser.add_argument("--lifetime-s", type=int, default=120)
    parser.add_argument("--delay-ms", type=int, default=0, help="首绘延迟（毫秒）")
    args, _unknown = parser.parse_known_args(argv)
    return args


def _run_qt(args):
    """PyQt5 实现：QWidget + paintEvent 两阶段绘制。"""
    try:
        from PyQt5.QtCore import Qt, QTimer
        from PyQt5.QtGui import QFont, QPainter
        from PyQt5.QtWidgets import QApplication, QWidget
    except Exception as exc:
        raise _FixtureUnavailable(f"PyQt5 unusable: {exc!r}") from exc

    app = QApplication([])
    app.setApplicationName("dcu-e2e-canvas")

    class _Canvas(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self._phase = 0  # 0=空白 → 1=首绘 token → 2=追加 phase2

            self.setWindowTitle("dcu-e2e-canvas")
            self.resize(480, 360)

        def _go_phase1(self) -> None:
            self._phase = max(self._phase, 1)
            # 首绘（下一次事件循环重绘）后约 1000 ms 进入 phase2。
            QTimer.singleShot(1000, self._go_phase2)
            self.update()

        def _go_phase2(self) -> None:
            self._phase = max(self._phase, 2)
            self.update()

        def paintEvent(self, _event) -> None:  # noqa: N802 (Qt 命名)
            painter = QPainter(self)
            painter.fillRect(self.rect(), Qt.white)
            painter.setPen(Qt.black)
            painter.setFont(QFont("Sans", 28))
            if self._phase >= 1:
                upper = self.rect().adjusted(0, -20, 0, -20)
                painter.drawText(upper, Qt.AlignCenter, args.token)
            if self._phase >= 2:
                lower = self.rect().adjusted(0, 20, 0, 20)
                painter.drawText(lower, Qt.AlignCenter, "phase2")
            painter.end()

    window = _Canvas()
    if args.lifetime_s > 0:
        QTimer.singleShot(args.lifetime_s * 1000, app.quit)
    window.show()
    QTimer.singleShot(max(0, args.delay_ms), window._go_phase1)
    sys.exit(app.exec_())


def _run_gtk(args):
    """GTK3 实现：Gtk.DrawingArea + cairo show_text 两阶段绘制。"""
    try:
        import cairo  # noqa: F401 (确认 pycairo 可用)
        import gi
        # 先钉版本再 import，避免无版本导入拉起 Gdk 4.0 与 Gtk 3.0 冲突。
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
    except Exception as exc:
        raise _FixtureUnavailable(f"GTK3 unusable: {exc!r}") from exc

    GLib.set_prgname("dcu-e2e-canvas")
    GLib.set_application_name("dcu-e2e-canvas")
    Gdk.set_program_class("dcu-e2e-canvas")

    window = Gtk.Window(title="dcu-e2e-canvas")
    window.set_default_size(480, 360)
    window.connect("destroy", Gtk.main_quit)

    area = Gtk.DrawingArea()
    window.add(area)
    state = {"phase": 0}

    def _draw_centered(context, cx: float, cy: float, text: str) -> None:
        _xb, _yb, width, height, _xa, _ya = context.text_extents(text)
        context.move_to(cx - width / 2.0, cy + height / 2.0)
        context.show_text(text)

    def _on_draw(_widget, context):
        alloc = area.get_allocation()
        context.set_source_rgb(1.0, 1.0, 1.0)
        context.paint()
        context.set_source_rgb(0.0, 0.0, 0.0)
        context.select_font_face(
            "sans", cairo.FontSlant.NORMAL, cairo.FontWeight.NORMAL
        )
        context.set_font_size(28)
        if state["phase"] >= 1:
            _draw_centered(context, alloc.width / 2.0, alloc.height / 2.0 - 20, args.token)
        if state["phase"] >= 2:
            _draw_centered(context, alloc.width / 2.0, alloc.height / 2.0 + 20, "phase2")
        return False

    def _go_phase1():
        state["phase"] = max(state["phase"], 1)
        GLib.timeout_add(1000, _go_phase2)
        area.queue_draw()
        return False  # one-shot timeout

    def _go_phase2():
        state["phase"] = max(state["phase"], 2)
        area.queue_draw()
        return False

    area.connect("draw", _on_draw)
    if args.lifetime_s > 0:
        GLib.timeout_add_seconds(args.lifetime_s, Gtk.main_quit)
    window.show_all()
    GLib.timeout_add(max(0, args.delay_ms), _go_phase1)
    Gtk.main()


class _FixtureUnavailable(Exception):
    """两套工具箱均不可用，统一映射为 exit 3。"""


def main() -> None:
    args = _parse_args()
    try:
        try:
            _run_qt(args)
        except _FixtureUnavailable:
            _run_gtk(args)
    except _FixtureUnavailable as exc:
        print(
            f"sparse_canvas fixture requires PyQt5 or GTK3 (python3-gi + pycairo): {exc}",
            file=sys.stderr,
        )
        sys.exit(3)


if __name__ == "__main__":
    main()