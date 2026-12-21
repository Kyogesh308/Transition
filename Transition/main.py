"""Transition — combine videos with transitions. Run:  python main.py"""
import os
import sys

BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))  # works when frozen too
sys.path.insert(0, BASE)

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow

ICON_PATH = os.path.join(BASE, "assets", "transition.ico")


def main() -> int:
    if sys.platform == "win32":  # make the taskbar use our icon rather than python.exe's
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Transition.VideoJoiner.1")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("Transition")
    icon = QIcon(ICON_PATH)
    app.setWindowIcon(icon)
    win = MainWindow()
    win.setWindowIcon(icon)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
