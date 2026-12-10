"""Briques visuelles réutilisables : cartes, état d'un capteur, vues en direct, déroulé du protocole."""
from __future__ import annotations

import re

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from . import theme
from .contract import DeviceStatus, Image, Message, Points2D, StepStatus, TimeSeries, ViewData, ViewSpec

pg.setConfigOptions(antialias=True, background=theme.SURFACE, foreground=theme.MUTED)


def label(text: str = "", name: str | None = None, wrap: bool = False) -> QLabel:
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


class Card(QFrame):
    """Panneau arrondi avec un titre facultatif."""

    def __init__(self, title: str | None = None, subtitle: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 16)
        self.body.setSpacing(10)
        if title:
            head = QHBoxLayout()
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(label(title, "H2"))
            if subtitle:
                col.addWidget(label(subtitle, "Small", wrap=True))
            head.addLayout(col, 1)
            self.head = head
            self.body.addLayout(head)


class KeyButton(QPushButton):
    """Bouton avec son raccourci clavier affiché à droite."""

    def __init__(self, text: str, key: str, tip: str = "") -> None:
        super().__init__()
        self.setObjectName("Marker")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(40)
        if tip:
            self.setToolTip(tip)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 10, 0)
        name, kbd = label(text), label(key, "Kbd")
        for part in (name, kbd):
            part.setAttribute(Qt.WA_TransparentForMouseEvents)
        kbd.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        lay.addWidget(name, 0, Qt.AlignVCenter)
        lay.addStretch(1)
        lay.addWidget(kbd, 0, Qt.AlignVCenter)


class Dot(QLabel):
    def __init__(self, color: str, size: int = 10) -> None:
        super().__init__()
        self._size = size
        self.setFixedSize(size, size)
        self.set_color(color)

    def set_color(self, color: str) -> None:
        self.setStyleSheet(f"background:{color}; border-radius:{self._size // 2}px;")


class DeviceCard(QFrame):
    """État d'un capteur : nom, pastille d'état, débit et pertes."""

    def __init__(self, device_id: str, name: str, index: int = 0) -> None:
        super().__init__()
        self.setObjectName("Card")
        color = theme.device_color(device_id, index)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 14, 0)
        lay.setSpacing(12)
        bar = QFrame()
        bar.setFixedWidth(4)
        bar.setStyleSheet(f"background:{color}; border-top-left-radius:12px; border-bottom-left-radius:12px;")
        lay.addWidget(bar)
        col = QVBoxLayout()
        col.setContentsMargins(0, 10, 0, 10)
        col.setSpacing(4)
        self.name = label(name, "H2")
        row = QHBoxLayout()
        row.setSpacing(6)
        self.dot = Dot(theme.STATE_COLORS["starting"], 8)
        self.state = label("…", "Small")
        row.addWidget(self.dot)
        row.addWidget(self.state)
        row.addStretch(1)
        self.detail = label("", "Muted")
        col.addWidget(self.name)
        col.addLayout(row)
        col.addWidget(self.detail)
        lay.addLayout(col, 1)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def update_status(self, st: DeviceStatus) -> None:
        color = theme.STATE_COLORS.get(st.state, theme.MUTED)
        self.dot.set_color(color)
        self.state.setText(theme.STATE_LABELS.get(st.state, st.state))
        self.state.setStyleSheet(f"color:{color};")
        text = st.error if st.state == "error" and st.error else st.detail
        text = re.sub(r"^\w+(Error|Exception): ", "", text or "")  # « RuntimeError: » n'aide pas l'opérateur
        self.detail.setText(_elide(text, 46))
        self.setToolTip(st.error or st.detail)


def _elide(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


# ----------------------------------------------------------------------------
# Vues en direct
# ----------------------------------------------------------------------------
class ViewPanel(Card):
    """Carte qui contient une vue ; la couleur du titre rappelle le capteur."""

    def __init__(self, spec: ViewSpec, index: int) -> None:
        super().__init__()
        self.spec = spec
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(Dot(theme.device_color(spec.device, index), 8))
        head.addWidget(label(spec.title, "H2"))
        head.addStretch(1)
        if spec.unit:
            head.addWidget(label(spec.unit, "Small"))
        self.body.setContentsMargins(14, 12, 14, 12)
        self.body.addLayout(head)

    def update_data(self, data: ViewData, now: float) -> None:  # pragma: no cover - surchargée
        raise NotImplementedError


def _style_plot(p: pg.PlotWidget) -> None:
    p.setMenuEnabled(False)
    p.hideButtons()
    p.showGrid(x=True, y=True, alpha=0.12)
    for side in ("left", "bottom"):
        ax = p.getAxis(side)
        ax.setPen(pg.mkPen(theme.BORDER))
        ax.setTextPen(pg.mkPen(theme.MUTED))


class TimeSeriesPanel(ViewPanel):
    def __init__(self, spec: ViewSpec, index: int) -> None:
        super().__init__(spec, index)
        self.plot = pg.PlotWidget()
        _style_plot(self.plot)
        self.plot.setMouseEnabled(x=False, y=False)
        self.plot.setXRange(-spec.window_s, 0, padding=0)
        self.plot.setLabel("bottom", "s")
        self.curves = []
        legend = QHBoxLayout()
        legend.setSpacing(12)
        legend.addStretch(1)
        one = len(spec.channels) == 1
        for i, ch in enumerate(spec.channels):
            color = theme.device_color(spec.device, index) if one else theme.CHANNEL_COLORS[i % 6]
            self.curves.append(self.plot.plot(pen=pg.mkPen(color, width=1.6)))
            if not one:
                item = QHBoxLayout()
                item.setSpacing(4)
                item.addWidget(Dot(color, 8))
                item.addWidget(label(ch, "Small"))
                legend.addLayout(item)
        self.body.addWidget(self.plot, 1)
        if not one:
            self.body.addLayout(legend)
        self.empty = label("En attente de données…", "Small")
        self.empty.setAlignment(Qt.AlignCenter)
        self.body.addWidget(self.empty)

    def update_data(self, data: ViewData, now: float) -> None:
        if not isinstance(data, TimeSeries) or len(data.t) == 0:
            for c in self.curves:
                c.setData([], [])
            self.empty.show()
            return
        self.empty.hide()
        x = data.t - now
        for i, c in enumerate(self.curves):
            if i < data.values.shape[1]:
                c.setData(x, data.values[:, i])


class PointsPanel(ViewPanel):
    """Vue de dessus du radar : le radar est en bas au centre, la grille est au mètre."""

    def __init__(self, spec: ViewSpec, index: int) -> None:
        super().__init__(spec, index)
        self.plot = pg.PlotWidget()
        _style_plot(self.plot)
        self.plot.setMouseEnabled(x=False, y=False)
        xr = spec.x_range or (-3, 3)
        yr = spec.y_range or (0, 6)
        self.plot.setXRange(*xr, padding=0.02)
        self.plot.setYRange(*yr, padding=0.04)
        self.plot.showGrid(x=True, y=True, alpha=0.15)
        if spec.x_label:
            self.plot.setLabel("bottom", spec.x_label)
        if spec.y_label:
            self.plot.setLabel("left", spec.y_label)
        # le radar, en bas au centre
        self.plot.plot([0], [0], pen=None, symbol="t1", symbolSize=12,
                       symbolBrush=theme.device_color(spec.device, index), symbolPen=None)
        self.scatter = pg.ScatterPlotItem(size=7, pen=None)
        self.plot.addItem(self.scatter)
        key = QHBoxLayout()
        key.setSpacing(12)
        key.addStretch(1)
        for color, text in (("#5aa9ff", "s'approche"), ("#ff8a5c", "s'éloigne"), (theme.MUTED, "immobile")):
            item = QHBoxLayout()
            item.setSpacing(4)
            item.addWidget(Dot(color, 8))
            item.addWidget(label(text, "Small"))
            key.addLayout(item)
        self.body.addWidget(self.plot, 1)
        self.body.addLayout(key)

    def update_data(self, data: ViewData, now: float) -> None:
        if not isinstance(data, Points2D) or len(data.x) == 0:
            self.scatter.setData([], [])
            return
        n = len(data.x)
        v = data.value if data.value is not None else np.zeros(n)
        age = data.age if data.age is not None else np.zeros(n)
        brushes = []
        for vi, ai in zip(v, age):
            base = "#5aa9ff" if vi < -0.05 else "#ff8a5c" if vi > 0.05 else theme.MUTED
            c = QColor(base)
            c.setAlphaF(max(0.15, 1.0 - 0.28 * float(ai)))
            brushes.append(pg.mkBrush(c))
        self.scatter.setData(x=data.x, y=data.y, brush=brushes)


class ImagePanel(ViewPanel):
    def __init__(self, spec: ViewSpec, index: int) -> None:
        super().__init__(spec, index)
        self.view = QLabel("En attente d'images…")
        self.view.setObjectName("Small")
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumSize(160, 120)
        self.view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.view.setStyleSheet(f"background:{theme.BG}; border-radius:8px;")
        self.body.addWidget(self.view, 1)
        self._pix: QPixmap | None = None

    def update_data(self, data: ViewData, now: float) -> None:
        if not isinstance(data, Image):
            return
        rgb = np.ascontiguousarray(data.rgb)
        h, w = rgb.shape[:2]
        img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
        self._pix = QPixmap.fromImage(img)
        self._rescale()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._rescale()

    def _rescale(self) -> None:
        if self._pix is not None:
            self.view.setPixmap(self._pix.scaled(self.view.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))


PANELS = {"timeseries": TimeSeriesPanel, "points2d": PointsPanel, "image": ImagePanel}


# ----------------------------------------------------------------------------
# Protocole et journal
# ----------------------------------------------------------------------------
class StepCard(Card):
    """Étape en cours : nom, consigne, temps restant, étape suivante."""

    next_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        top = QHBoxLayout()
        self.counter = label("PROTOCOLE", "Small")
        top.addWidget(self.counter)
        top.addStretch(1)
        self.remaining = label("", "Muted")
        top.addWidget(self.remaining)
        self.body.addLayout(top)
        self.step = label("Aucun protocole", "StepLabel")
        self.instruction = label("Les marqueurs restent disponibles.", "Muted", wrap=True)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1000)
        self.progress.setFixedHeight(8)
        self.next = label("", "Small")
        self.body.addWidget(self.step)
        self.body.addWidget(self.instruction)
        self.body.addStretch(1)
        self.body.addWidget(self.progress)
        self.body.addWidget(self.next)

    def update_step(self, step: StepStatus | None, done: bool) -> None:
        if step is None:
            self.counter.setText("PROTOCOLE")
            self.step.setText("Protocole terminé" if done else "Aucun protocole")
            self.instruction.setText("Arrêtez l'enregistrement quand vous voulez." if done
                                     else "Les marqueurs restent disponibles.")
            self.remaining.setText("")
            self.progress.setValue(1000 if done else 0)
            self.next.setText("")
            return
        self.counter.setText(f"ÉTAPE {step.index} / {step.total}")
        self.step.setText(step.label)
        self.instruction.setText(step.instruction)
        if step.duration_s:
            left = max(0.0, step.duration_s - step.elapsed_s)
            self.remaining.setText(f"{left:4.0f} s restantes")
            self.progress.setValue(int(1000 * min(1.0, step.elapsed_s / step.duration_s)))
        else:
            self.remaining.setText("étape manuelle : N pour continuer")
            self.progress.setValue(0)
        self.next.setText(f"Ensuite : {step.next_label}" if step.next_label else "Dernière étape")


class Journal(QListWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setSelectionMode(QListWidget.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWordWrap(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def add(self, msg: Message) -> None:
        item = QListWidgetItem(f"{_clock(msg.t_s)}   {msg.text}")
        item.setForeground(QColor(theme.LEVEL_COLORS.get(msg.level, theme.MUTED)
                                  if msg.level != "info" else theme.TEXT))
        self.addItem(item)
        if self.count() > 400:
            self.takeItem(0)
        self.scrollToBottom()


def _clock(t: float) -> str:
    t = max(0, int(t))
    return f"{t // 60:02d}:{t % 60:02d}"


def clock_text(t: float) -> str:
    t = max(0, int(t))
    h, rem = divmod(t, 3600)
    return f"{h:d}:{rem // 60:02d}:{rem % 60:02d}" if h else f"{rem // 60:02d}:{rem % 60:02d}"


class Spacer(QWidget):
    def __init__(self, w: int = 0, h: int = 0) -> None:
        super().__init__()
        self.setFixedSize(w, h)
