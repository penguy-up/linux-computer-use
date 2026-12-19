"""E2E fixture：PyQt5 语义对话框（docs/E2E_TEST_PLAN.md §3 的 qt_dialog）。

控件清单与 AT-SPI 名（setAccessibleName/setObjectName 双写）：

- QLineEdit ``NameField``      → role ``text``，初值 = token
- QLineEdit ``SecretField``    → role ``password text``（EchoMode.Password）
- QPushButton ``ChangeButton`` → role ``push button``，文本 "Change label"
- QLabel ``StatusLabel``      → role ``label``，"status:initial"；
  点击 ChangeButton 后 → "status:changed:<token>"
- QSlider ``Slider``           → role ``slider``，0–100 水平，初值 20
- QListWidget ``List``         → role ``list``，30 项 item-00..item-29

运行约定：不向 stdout 打印任何内容；``--lifetime-s`` 到时 QApplication.quit；
PyQt5 不可导入时 ``sys.exit(3)`` 并向 stderr 说明。
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys


def _random_token() -> str:
    return secrets.token_hex(4)  # 每任务 8 位 hex


def main() -> None:
    parser = argparse.ArgumentParser(
        description="E2E fixture: Qt semantic dialog (silent on stdout)"
    )
    parser.add_argument("--token", default=_random_token(), help="注入对话框初值与变更标记")
    parser.add_argument(
        "--lifetime-s",
        type=int,
        default=120,
        help="到时自动退出，兜底防 fixture 泄漏",
    )
    parser.add_argument(
        "--delay-ms",
        type=int,
        default=0,
        help="仅为与 sparse_canvas 的 CLI 对齐；对话框任务忽略",
    )
    args, _unknown = parser.parse_known_args()

    try:
        from PyQt5.QtCore import Qt, QTimer
        from PyQt5.QtWidgets import (
            QApplication,
            QLabel,
            QLineEdit,
            QListWidget,
            QPushButton,
            QSlider,
            QVBoxLayout,
            QWidget,
        )
    except Exception as exc:  # ImportError 及 Qt 插件损坏等所有导入期失败
        print(
            f"qt_dialog fixture requires a working PyQt5 (python3-pyqt5): {exc!r}",
            file=sys.stderr,
        )
        sys.exit(3)

    # 隔离桌面里没有全局 a11y 开关时仍暴露 AT-SPI 树（仅本进程生效）。
    os.environ.setdefault("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "1")

    app = QApplication([])
    app.setApplicationName("dcu-e2e-qt")

    window = QWidget()
    window.setWindowTitle("dcu-e2e-qt")
    window.resize(480, 360)
    layout = QVBoxLayout(window)

    name_field = QLineEdit(args.token)
    name_field.setAccessibleName("NameField")
    name_field.setObjectName("NameField")
    layout.addWidget(name_field)

    secret_field = QLineEdit()
    secret_field.setEchoMode(QLineEdit.Password)
    secret_field.setAccessibleName("SecretField")
    secret_field.setObjectName("SecretField")
    layout.addWidget(secret_field)

    change_button = QPushButton("Change label")
    change_button.setAccessibleName("ChangeButton")
    change_button.setObjectName("ChangeButton")
    layout.addWidget(change_button)

    status_label = QLabel("status:initial")
    status_label.setAccessibleName("StatusLabel")
    status_label.setObjectName("StatusLabel")
    layout.addWidget(status_label)

    def _on_change() -> None:
        status_label.setText("status:changed:" + args.token)

    change_button.clicked.connect(_on_change)

    slider = QSlider(Qt.Horizontal)
    slider.setRange(0, 100)
    slider.setValue(20)
    slider.setAccessibleName("Slider")
    slider.setObjectName("Slider")
    layout.addWidget(slider)

    list_widget = QListWidget()
    for index in range(30):
        list_widget.addItem("item-%02d" % index)
    list_widget.setAccessibleName("List")
    list_widget.setObjectName("List")
    layout.addWidget(list_widget)

    if args.lifetime_s > 0:
        QTimer.singleShot(args.lifetime_s * 1000, app.quit)

    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()