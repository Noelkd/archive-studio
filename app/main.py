"""main.py - launch Archive Studio.

Run:  tools\\venv\\Scripts\\pythonw.exe tools\\app\\main.py
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from archive_studio import bridge as br
from archive_studio.main_window import APP_NAME, MainWindow, make_icon

STYLE = """
QWidget { font-family: 'Segoe UI'; font-size: 9.5pt; color: #e4e4e4; }
QMainWindow, QDialog { background: #1b1b1b; }
QToolTip { background: #2a2a2a; color: #eee; border: 1px solid #444; padding: 4px; }
QPushButton { background: #2c2c2c; border: 1px solid #3d3d3d; border-radius: 4px; padding: 5px 12px; }
QPushButton:hover { background: #383838; border-color: #555; }
QPushButton:pressed { background: #222; }
QPushButton:disabled { color: #6a6a6a; background: #242424; }
QPushButton:checked { background: #3a3222; border-color: #c98a1e; color: #e0a030; }
QPushButton#primary { background: #c98a1e; color: #141414; font-weight: 600; border: none; }
QPushButton#primary:hover { background: #e0a030; }
QPushButton#danger { background: #4a2222; border-color: #6a2e2e; }
QPushButton#danger:hover { background: #633030; }
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #151515; border: 1px solid #3a3a3a; border-radius: 3px; padding: 4px 6px;
    selection-background-color: #c98a1e; selection-color: #111;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QDoubleSpinBox:focus { border-color: #c98a1e; }
QComboBox::drop-down { border: none; width: 20px; }
QComboBox QAbstractItemView { background: #222; border: 1px solid #444; selection-background-color: #c98a1e; selection-color: #111; }
QTableWidget, QTableView { background: #141414; alternate-background-color: #181818; gridline-color: #262626;
    border: 1px solid #303030; selection-background-color: #3a3222; selection-color: #f0e6d0; }
QHeaderView::section { background: #242424; color: #b9b9b9; border: none; border-right: 1px solid #303030;
    border-bottom: 1px solid #303030; padding: 5px 6px; font-weight: 600; }
QTableWidget::item, QListWidget::item { padding: 4px 4px; }
QListWidget { background: #141414; border: 1px solid #303030; }
QListWidget::item:selected { background: #3a3222; color: #f6ead2; }
QListWidget#nav { background: #151515; border: none; border-right: 1px solid #2c2c2c; padding-top: 6px; font-size: 10pt; }
QListWidget#nav::item { padding: 11px 8px; border-left: 3px solid transparent; color: #cfcfcf; }
QListWidget#nav::item:hover { background: #1f1f1f; }
QListWidget#nav::item:selected { background: #241f14; border-left: 3px solid #e0a030; color: #e0a030; font-weight: 600; }
QGroupBox { border: 1px solid #303030; border-radius: 4px; margin-top: 8px; padding-top: 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #c9a45a; }
QDockWidget { color: #999; font-weight: 600; }
QDockWidget::title { background: #181818; padding: 5px; border-top: 1px solid #2c2c2c; }
QStatusBar { background: #151515; border-top: 1px solid #2c2c2c; }
QStatusBar::item { border: none; }
QProgressBar { border: 1px solid #3a3a3a; border-radius: 3px; background: #151515; height: 14px; }
QProgressBar::chunk { background: #c98a1e; border-radius: 2px; }
QScrollBar:vertical { background: #141414; width: 11px; margin: 0; }
QScrollBar::handle:vertical { background: #3a3a3a; min-height: 24px; border-radius: 5px; }
QScrollBar::handle:vertical:hover { background: #555; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar:horizontal { background: #141414; height: 11px; }
QScrollBar::handle:horizontal { background: #3a3a3a; min-width: 24px; border-radius: 5px; }
QSplitter::handle { background: #262626; width: 3px; }
QCheckBox { spacing: 6px; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #555; border-radius: 2px; background: #151515; }
QCheckBox::indicator:checked { background: #c98a1e; border-color: #c98a1e; }
QLabel { background: transparent; }
"""


def dark_palette() -> QPalette:
    p = QPalette()
    p.setColor(QPalette.Window, QColor("#1b1b1b"))
    p.setColor(QPalette.WindowText, QColor("#e4e4e4"))
    p.setColor(QPalette.Base, QColor("#141414"))
    p.setColor(QPalette.AlternateBase, QColor("#181818"))
    p.setColor(QPalette.ToolTipBase, QColor("#2a2a2a"))
    p.setColor(QPalette.ToolTipText, QColor("#eeeeee"))
    p.setColor(QPalette.Text, QColor("#e4e4e4"))
    p.setColor(QPalette.Button, QColor("#2c2c2c"))
    p.setColor(QPalette.ButtonText, QColor("#e4e4e4"))
    p.setColor(QPalette.BrightText, QColor("#ff5555"))
    p.setColor(QPalette.Link, QColor("#e0a030"))
    p.setColor(QPalette.Highlight, QColor("#c98a1e"))
    p.setColor(QPalette.HighlightedText, QColor("#111111"))
    p.setColor(QPalette.PlaceholderText, QColor("#777777"))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor("#6a6a6a"))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#6a6a6a"))
    return p


def main() -> int:
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia.*=false;qt.ffmpeg.*=false")
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("ArchiveStudio")
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setFont(QFont("Segoe UI", 9))
    app.setStyleSheet(STYLE)
    app.setWindowIcon(make_icon())
    win = MainWindow()
    win.show()
    if br.settings()["reopen_last"]:                 # Settings → Behaviour & Paths
        last = br.last_target()
        if last:
            win.open_target(last["root"], last.get("single"))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
