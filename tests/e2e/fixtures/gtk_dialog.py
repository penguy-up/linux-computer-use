"""E2E fixture：GTK3 语义对话框（docs/E2E_TEST_PLAN.md §3 的 gtk_dialog）。

AT-SPI 名通过 ``Atk.Object.set_name(widget.get_accessible(), name)`` 设置
（同时 ``widget.set_name(name)`` 供 GTK 内部查找/CSS）：

- GtkEntry ``NameField``   → role ``text``，初值 = token
- GtkEntry ``SecretField`` → role ``password text``（set_visibility(False)）
- GtkButton ``ChangeButton`` → role ``push button``，label "Change label"
- GtkLabel ``StatusLabel`` → role ``label``，"status:initial"；点击后
  → "status:changed:<token>"（set_text 后重设 Atk 名，防止被回填为文本）

运行约定：不向 stdout 打印；``--lifetime-s`` 到时 GLib 超时退出；
GTK3（python3-gi / gir1.2-gtk-3.0）不可用时 ``sys.exit(3)`` 并 stderr 说明。
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys


def _random_token() -> str:
    return secrets.token_hex(4)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="E2E fixture: GTK3 semantic dialog (silent on stdout)"
    )
    parser.add_argument("--token", default=_random_token(), help="注入对话框初值与变更标记")
    parser.add_argument(
        "--lifetime-s", type=int, default=120, help="到时自动退出，兜底防 fixture 泄漏"
    )
    parser.add_argument(
        "--delay-ms", type=int, default=0,
        help="仅为与 sparse_canvas 的 CLI 对齐；对话框任务忽略",
    )
    args, _unknown = parser.parse_known_args()

    try:
        import gi
    except Exception as exc:
        print(
            f"gtk_dialog fixture requires python3-gi: {exc!r}",
            file=sys.stderr,
        )
        sys.exit(3)
    try:
        # 必须先钉住版本再 import：否则 Atk 无版本导入会把 Gdk 4.0 带进
        # 已加载仓库，与 Gtk 3.0 冲突（Deepin 27 同时装了 GTK4）。
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("Atk", "1.0")
        from gi.repository import Atk, Gdk, GLib, Gtk
    except Exception as exc:
        print(
            f"gtk_dialog fixture requires GTK3 typelib (gir1.2-gtk-3.0): {exc!r}",
            file=sys.stderr,
        )
        sys.exit(3)

    # 隔离桌面无 gsettings 可用时仍加载可达性桥（仅在未显式设置时兜底）。
    os.environ.setdefault("GTK_MODULES", "gail:atk-bridge")

    # Wayland app_id / AT-SPI 应用名 / WM_CLASS 三口径统一为 dcu-e2e-gtk。
    GLib.set_prgname("dcu-e2e-gtk")
    GLib.set_application_name("dcu-e2e-gtk")
    Gdk.set_program_class("dcu-e2e-gtk")

    def _set_a11y(widget: Gtk.Widget, name: str) -> None:
        widget.set_name(name)
        Atk.Object.set_name(widget.get_accessible(), name)

    window = Gtk.Window()
    window.set_title("dcu-e2e-gtk")
    window.set_default_size(480, 360)
    window.connect("destroy", Gtk.main_quit)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    window.add(box)

    name_entry = Gtk.Entry()
    name_entry.set_text(args.token)
    _set_a11y(name_entry, "NameField")
    box.pack_start(name_entry, False, False, 0)

    secret_entry = Gtk.Entry()
    secret_entry.set_visibility(False)
    _set_a11y(secret_entry, "SecretField")
    box.pack_start(secret_entry, False, False, 0)

    change_button = Gtk.Button(label="Change label")
    _set_a11y(change_button, "ChangeButton")
    box.pack_start(change_button, False, False, 0)

    status_label = Gtk.Label(label="status:initial")
    _set_a11y(status_label, "StatusLabel")
    box.pack_start(status_label, False, False, 0)

    def _on_clicked(_button: Gtk.Button) -> None:
        # set_text 可能令 accessible 名称回填为文本；重设一次保证
        # find(role="label", name="StatusLabel") 在变更后仍可定位。
        status_label.set_text("status:changed:" + args.token)
        _set_a11y(status_label, "StatusLabel")

    change_button.connect("clicked", _on_clicked)

    if args.lifetime_s > 0:
        GLib.timeout_add_seconds(args.lifetime_s, Gtk.main_quit)

    window.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()