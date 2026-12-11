"""Fenêtre principale : bandeau, enchaînement des trois écrans, minuteries de rafraîchissement."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QMessageBox, QStackedWidget, QVBoxLayout, QWidget

from . import theme
from .contract import Backend, SessionConfig
from .pages import LivePage, SetupPage, SummaryPage, _button
from .review import ReviewPage
from .widgets import Dot, clock_text, label

VIEW_MS = 50      # vues en direct : 20 images par seconde
STATE_MS = 250    # état des capteurs, protocole, journal : 4 fois par seconde


class MainWindow(QMainWindow):
    def __init__(self, backend: Backend) -> None:
        super().__init__()
        self.backend = backend
        self.setWindowTitle("Collect – acquisition multimodale")
        self.resize(1440, 900)
        self.setMinimumSize(1100, 720)

        central = QWidget()
        central.setObjectName("Page")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._header())

        self.stack = QStackedWidget()
        self.setup = SetupPage(backend)
        self.live = LivePage(backend)
        self.summary = SummaryPage(backend)
        self.review = ReviewPage()
        for page in (self.setup, self.live, self.summary, self.review):
            self.stack.addWidget(page)
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.setup.start_requested.connect(self.start_session)
        self.summary.new_session.connect(self.show_setup)
        self.setup.review_requested.connect(lambda: self.show_review(None))
        self.summary.review_requested.connect(self.show_review)
        self.review.back.connect(self.show_setup)

        self.view_timer = QTimer(self, interval=VIEW_MS, timeout=self._tick_views)
        self.state_timer = QTimer(self, interval=STATE_MS, timeout=self._tick_state)
        self._snap_t, self._snap_mono = 0.0, time.monotonic()
        self._set_mode("setup")

    def _header(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("Header")
        bar.setFixedHeight(64)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(24, 0, 20, 0)
        lay.setSpacing(12)
        lay.addWidget(label("Collect", "Title"))
        self.backend_label = label(f"· {self.backend.name}", "Muted")
        lay.addWidget(self.backend_label)
        lay.addSpacing(24)
        self.session_label = label("", "Small")
        lay.addWidget(self.session_label)
        lay.addStretch(1)
        self.rec_dot = Dot(theme.DANGER, 12)
        self.rec_text = label("ENREGISTREMENT", "Small")
        self.rec_text.setStyleSheet(f"color:{theme.DANGER}; font-weight:600; letter-spacing:1px;")
        self.clock = label("00:00", "Clock")
        lay.addWidget(self.rec_dot)
        lay.addWidget(self.rec_text)
        lay.addSpacing(8)
        lay.addWidget(self.clock)
        lay.addSpacing(16)
        self.stop_btn = _button("Arrêter", "Danger")
        self.stop_btn.clicked.connect(self.confirm_stop)
        lay.addWidget(self.stop_btn)
        return bar

    def _set_mode(self, mode: str) -> None:
        live = mode == "live"
        for w in (self.rec_dot, self.rec_text, self.clock, self.stop_btn):
            w.setVisible(live)
        if not live:
            self.session_label.setText("")
        self.stack.setCurrentWidget({"setup": self.setup, "live": self.live, "summary": self.summary,
                                           "review": self.review}[mode])

    # --- enchaînement ---------------------------------------------------------
    def start_session(self, cfg: SessionConfig) -> None:
        self.setCursor(Qt.WaitCursor)
        try:
            self.backend.start(cfg)
        except ValueError as exc:
            self.setup.show_error(str(exc))
            return
        finally:
            self.unsetCursor()
        self.live.reset(self.setup.labels())
        self._set_mode("live")
        self.live.setFocus()
        self._tick_state()
        self.view_timer.start()
        self.state_timer.start()

    def confirm_stop(self) -> None:
        ans = QMessageBox.question(self, "Arrêter la session",
                                   "Arrêter l'enregistrement et fermer les fichiers ?")
        if ans == QMessageBox.Yes:
            self.stop_session()

    def stop_session(self) -> None:
        self.view_timer.stop()
        self.state_timer.stop()
        self.setCursor(Qt.WaitCursor)
        try:
            summary = self.backend.stop()
        finally:
            self.unsetCursor()
        self.summary.show_summary(summary)
        self._set_mode("summary")

    def show_setup(self) -> None:
        self._set_mode("setup")

    def show_review(self, session_dir: str | None) -> None:
        self._set_mode("review")
        if session_dir:
            self.review.open_session(session_dir)
        else:
            self.review.choose_session()

    # --- rafraîchissement -------------------------------------------------------
    def _tick_views(self) -> None:
        # temps de session extrapolé depuis le dernier état, pour ne pas interroger le backend 20 fois par seconde
        now = self._snap_t + (time.monotonic() - self._snap_mono)
        self.live.refresh_views(now)

    def _tick_state(self) -> None:
        snap = self.backend.snapshot()
        if not snap.running:
            return
        self._snap_t, self._snap_mono = snap.t_s, time.monotonic()
        self.clock.setText(clock_text(snap.t_s))
        self.session_label.setText(snap.session_id or "")
        blink = int(snap.t_s * 2) % 2 == 0
        self.rec_dot.set_color(theme.DANGER if blink else theme.SURFACE_2)
        self.live.refresh_state(snap)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.stack.currentWidget() is self.live:
            ans = QMessageBox.question(self, "Quitter", "Une session est en cours. L'arrêter et quitter ?")
            if ans != QMessageBox.Yes:
                event.ignore()
                return
            self.stop_session()
        if self.stack.currentWidget() is self.review and not self.review.confirm_leave():
            event.ignore()
            return
        event.accept()
