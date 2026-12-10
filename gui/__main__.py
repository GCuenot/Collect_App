"""Point d'entrée : python -m gui            (code d'acquisition Collect_App)
                    python -m gui --demo     (données inventées, sans matériel ni code d'acquisition)
"""
from __future__ import annotations

import argparse
import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from . import theme
from .window import MainWindow


def make_backend(demo: bool):
    if demo:
        from .demo_backend import DemoBackend
        return DemoBackend()
    from .collectapp_backend import CollectAppBackend
    return CollectAppBackend()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Interface graphique de Collect_App")
    p.add_argument("--demo", action="store_true", help="données inventées, sans matériel")
    args, qt_args = p.parse_known_args(argv)
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("Collect")
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(theme.QSS)
    win = MainWindow(make_backend(args.demo))
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
