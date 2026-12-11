"""Écran de relecture : voir la vidéo, le radar et le bracelet sur une même ligne de temps,
poser, déplacer, couper et supprimer des étiquettes. La logique est dans labeling.py."""
from __future__ import annotations

import time
import zlib
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QFileDialog, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QScrollArea, QVBoxLayout, QWidget)

import export_session
import labeling
from labeling import LabelDoc, SessionData

from . import theme
from .pages import _button
from .widgets import Card, _style_plot, label

PALETTE = ["#6d8cff", "#2ec4b6", "#f2b84b", "#a58bff", "#ff8a5c", "#5ad17f", "#f06a9b", "#5aa9ff"]
SPEEDS = (0.25, 0.5, 1.0, 2.0)


def class_color(name: str) -> str:
    return PALETTE[zlib.crc32(name.encode("utf-8")) % len(PALETTE)]


def _t(t: float) -> str:
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


class ReviewPage(QWidget):
    back = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.setFocusPolicy(Qt.StrongFocus)
        self.dir: Path | None = None
        self.doc: LabelDoc | None = None
        self.data: SessionData | None = None
        self.t = 0.0
        self.mark_in: float | None = None
        self.active_class = ""
        self.speed = 1.0
        self._play_mono = 0.0
        self._items: list = []          # (graphique, élément) des étiquettes, recréés à chaque modification
        self._cursors: list[pg.InfiniteLine] = []
        self._class_names: list[str] = []
        self._extra_classes: list[str] = list(labeling.DEFAULT_CLASSES)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 16)
        root.setSpacing(10)
        root.addLayout(self._top_bar())
        body = QHBoxLayout()
        body.setSpacing(14)
        body.addLayout(self._left_column(), 1)
        body.addWidget(self._side_panel())
        root.addLayout(body, 1)
        self.status = label("", "Small", wrap=True)
        root.addWidget(self.status)
        self._shortcuts()
        self.timer = QTimer(self, interval=40, timeout=self._tick)

    # ------------------------------------------------------------------ construction
    def _top_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.addWidget(label("Relire et étiqueter", "Title"))
        self.title = label("", "Muted")
        bar.addWidget(self.title)
        bar.addStretch(1)
        self.dirty_label = label("", "Small")
        bar.addWidget(self.dirty_label)
        for text, slot in (("Ouvrir une session…", self.choose_session), ("Enregistrer", self.save),
                           ("Exporter", self.export), ("Retour", self.leave)):
            b = _button(text, "Primary" if text == "Enregistrer" else None)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(slot)
            bar.addWidget(b)
        return bar

    def _left_column(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.video = QLabel("Pas de vidéo")
        self.video.setAlignment(Qt.AlignCenter)
        self.video.setMinimumSize(300, 200)
        self.video.setObjectName("Card")
        top.addWidget(self.video, 1)
        radar = Card("Radar, vue de dessus", "Points des 0,3 s qui précèdent le curseur")
        self.radar = pg.PlotWidget()
        _style_plot(self.radar)
        self.radar.setMouseEnabled(x=False, y=False)
        self.radar.setXRange(-3, 3, padding=0.02)
        self.radar.setYRange(0, 6, padding=0.04)
        self.radar.plot([0], [0], pen=None, symbol="t1", symbolSize=12, symbolBrush=theme.device_color("radar", 1))
        self.scatter = pg.ScatterPlotItem(size=7, pen=None)
        self.radar.addItem(self.scatter)
        radar.body.addWidget(self.radar, 1)
        radar.setMinimumWidth(260)
        top.addWidget(radar, 1)
        col.addLayout(top, 2)

        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground(theme.SURFACE)
        self.p_acc = self.glw.addPlot(row=0, col=0)
        self.p_ppg = self.glw.addPlot(row=1, col=0)
        self.lane = self.glw.addPlot(row=2, col=0)
        for p, name in ((self.p_acc, "Accél."), (self.p_ppg, "PPG"), (self.lane, "Étiquettes")):
            p.showGrid(x=True, y=True, alpha=0.12)
            p.setMouseEnabled(x=True, y=False)
            p.setMenuEnabled(False)
            p.hideButtons()
            p.setLabel("left", name)
            for side in ("left", "bottom"):
                p.getAxis(side).setPen(pg.mkPen(theme.BORDER))
                p.getAxis(side).setTextPen(pg.mkPen(theme.MUTED))
            p.getAxis("left").setWidth(95)
        self.p_ppg.setXLink(self.p_acc)
        self.lane.setXLink(self.p_acc)
        self.p_acc.hideAxis("bottom")
        self.p_ppg.hideAxis("bottom")
        self.lane.setYRange(0, 1, padding=0)
        self.lane.setLabel("bottom", "temps de session (s)")
        self.glw.ci.layout.setRowStretchFactor(0, 3)
        self.glw.ci.layout.setRowStretchFactor(1, 2)
        self.glw.ci.layout.setRowStretchFactor(2, 2)
        for p in (self.p_acc, self.p_ppg, self.lane):
            line = pg.InfiniteLine(angle=90, movable=True, pen=pg.mkPen("#ffffff", width=2))
            line.sigPositionChanged.connect(self._cursor_dragged)
            p.addItem(line, ignoreBounds=True)
            self._cursors.append(line)
        self.glw.scene().sigMouseClicked.connect(self._clicked)
        self.glw.setMinimumHeight(300)
        col.addWidget(self.glw, 3)

        ctl = QHBoxLayout()
        self.play_btn = _button("▶ Lecture")
        self.play_btn.setFocusPolicy(Qt.NoFocus)
        self.play_btn.clicked.connect(self.toggle_play)
        ctl.addWidget(self.play_btn)
        self.speed_btn = _button("×1")
        self.speed_btn.setFocusPolicy(Qt.NoFocus)
        self.speed_btn.setToolTip("Vitesse de lecture")
        self.speed_btn.clicked.connect(self.cycle_speed)
        ctl.addWidget(self.speed_btn)
        self.time_label = label("00:00.0 / 00:00.0", "Clock")
        ctl.addWidget(self.time_label)
        ctl.addStretch(1)
        self.current_label = label("", "Muted")
        ctl.addWidget(self.current_label)
        col.addLayout(ctl)
        return col

    def _side_panel(self) -> QWidget:
        side = QWidget()
        side.setFixedWidth(320)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        classes = Card("Classes", "Cliquer (ou touches 1 à 9) pour choisir la classe à poser")
        self.class_list = QListWidget()
        self.class_list.setFocusPolicy(Qt.NoFocus)
        self.class_list.itemClicked.connect(lambda it: self._select_class(it.data(Qt.UserRole)))
        self.class_list.setMaximumHeight(110)
        classes.body.addWidget(self.class_list)
        add = _button("+ Nouvelle classe…")
        add.setFocusPolicy(Qt.NoFocus)
        add.clicked.connect(self.new_class)
        classes.body.addWidget(add)
        lay.addWidget(classes)

        acts = Card("Étiqueter")
        grid = QGridLayout()
        grid.setSpacing(6)
        for n, (text, key, slot, tip) in enumerate((
                ("Début", "I", self.set_in, "Marque le début d'un segment au curseur"),
                ("Fin : créer", "O", self.set_out, "Crée le segment entre le début et le curseur, avec la classe choisie"),
                ("Couper", "S", self.split, "Coupe le segment sous le curseur en deux"),
                ("Changer classe", "R", self.relabel, "Donne la classe choisie au segment sous le curseur"),
                ("+ Événement", "E", self.add_event, "Événement ponctuel au curseur, avec la classe choisie"),
                ("Suppr. seg.", "Del", self.delete_segment, "Supprime le segment sous le curseur"),
                ("Suppr. évén.", "⇧Del", self.delete_event, "Supprime l'événement le plus proche"),
                ("Annuler", "Ctrl+Z", self.undo, "Annule la dernière modification"),
                ("Rétablir", "Ctrl+Y", self.redo, "Rétablit la modification annulée"))):
            btn = _button(f"{text} [{key}]", None, tip)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setMinimumHeight(32)
            btn.clicked.connect(slot)
            grid.addWidget(btn, n // 2, n % 2)
        acts.body.addLayout(grid)
        lay.addWidget(acts)

        segs = Card("Segments")
        self.seg_list = QListWidget()
        self.seg_list.setFocusPolicy(Qt.NoFocus)
        self.seg_list.itemClicked.connect(lambda it: self.seek(it.data(Qt.UserRole)))
        segs.body.addWidget(self.seg_list, 1)
        lay.addWidget(segs, 1)

        self.checks = Card("Contrôles")
        self.checks_label = label("", "Small", wrap=True)
        self.checks_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        scroll = QScrollArea()   # la liste des problèmes peut être longue : elle défile au lieu d'écraser le reste
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(self.checks_label)
        scroll.setMaximumHeight(130)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.checks.body.addWidget(scroll)
        lay.addWidget(self.checks)
        return side

    def _shortcuts(self) -> None:
        def sc(key, slot):
            s = QShortcut(QKeySequence(key), self)
            s.setContext(Qt.WidgetWithChildrenShortcut)
            s.activated.connect(slot)
        sc("Space", self.toggle_play)
        sc("Left", lambda: self.seek(self.t - 0.1))
        sc("Right", lambda: self.seek(self.t + 0.1))
        sc("Shift+Left", lambda: self.seek(self.t - 1))
        sc("Shift+Right", lambda: self.seek(self.t + 1))
        sc("Ctrl+Left", lambda: self.jump(-1))
        sc("Ctrl+Right", lambda: self.jump(+1))
        sc("I", self.set_in)
        sc("O", self.set_out)
        sc("S", self.split)
        sc("R", self.relabel)
        sc("E", self.add_event)
        sc("Delete", self.delete_segment)
        sc("Shift+Delete", self.delete_event)
        sc("Ctrl+Z", self.undo)
        sc("Ctrl+Y", self.redo)
        sc("Ctrl+Shift+Z", self.redo)
        sc("Ctrl+S", self.save)
        for n in range(1, 10):
            sc(str(n), lambda n=n: self._select_class_index(n - 1))

    # ------------------------------------------------------------------ ouverture
    def choose_session(self) -> None:
        if not self.confirm_leave():
            return
        start = str(self.dir.parent) if self.dir else str(Path.cwd())
        d = QFileDialog.getExistingDirectory(self, "Dossier d'une session", start)
        if d:
            self.open_session(d)

    def open_session(self, path: str | Path) -> bool:
        path = Path(path)
        try:
            doc, warns = labeling.load_doc(path)
            data = labeling.load_data(path)
        except (OSError, ValueError, KeyError) as exc:
            self.status.setText(f"Impossible d'ouvrir cette session : {exc}")
            return False
        self.timer.stop()
        if self.data:
            self.data.close()
        self.dir, self.doc, self.data = path, doc, data
        self.t, self.mark_in = 0.0, None
        self.title.setText(f"· {path.name}")
        self.play_btn.setText("▶ Lecture")
        self.video.clear()
        if data.video is None:
            self.video.setText("Pas de vidéo dans cette session")
        self._plot_signals()
        self.p_acc.setXRange(0, max(data.duration_s, 1.0), padding=0.01)
        self.active_class = ""
        self._refresh_all()
        self.seek(0.0)
        self.setFocus()   # pour que les raccourcis répondent tout de suite
        msg = f"{len(doc.segments)} segments, {len(doc.events)} événements."
        if warns:
            msg += " Avertissements : " + " ; ".join(warns)
        self.status.setText(msg)
        return True

    def _plot_signals(self) -> None:
        d = self.data
        self._items = [(p, it) for p, it in self._items if p is self.lane]
        for p, cur in ((self.p_acc, self._cursors[0]), (self.p_ppg, self._cursors[1])):
            p.clear()
            p.addItem(cur, ignoreBounds=True)
        for i, ch in enumerate(("ax", "ay", "az")):
            if ch in d.imu:
                c = self.p_acc.plot(d.imu_t, d.imu[ch], pen=pg.mkPen(theme.CHANNEL_COLORS[i], width=1))
                c.setDownsampling(auto=True, method="peak")
                c.setClipToView(True)
        if "ppg_ir" in d.imu:
            c = self.p_ppg.plot(d.imu_t, d.imu["ppg_ir"], pen=pg.mkPen(theme.device_color("bracelet", 2), width=1))
            c.setDownsampling(auto=True, method="peak")
            c.setClipToView(True)

    # ------------------------------------------------------------------ affichage des étiquettes
    def _refresh_all(self) -> None:
        self._rebuild_lane()
        self._rebuild_lists()
        self._update_checks()

    def _rebuild_lane(self) -> None:
        for plot, it in self._items:
            plot.removeItem(it)
        self._items.clear()
        if not self.doc:
            return
        for i, s in enumerate(self.doc.segments):
            col = QColor(class_color(s["label"]))
            col.setAlpha(90)
            r = pg.LinearRegionItem(values=(s["start_s"], s["end_s"]), brush=col,
                                    pen=pg.mkPen(class_color(s["label"]), width=2), movable=True)
            r.setZValue(5)
            r.sigRegionChangeFinished.connect(lambda r=r, i=i: self._region_moved(i, r))
            self.lane.addItem(r)
            txt = pg.TextItem(s["label"], color=theme.TEXT, anchor=(0, 0))
            txt.setPos(s["start_s"], 0.98)
            self.lane.addItem(txt)
            self._items += [(self.lane, r), (self.lane, txt)]
            for plot in (self.p_acc, self.p_ppg):   # rappel discret derrière les courbes du bracelet
                bg = QColor(class_color(s["label"]))
                bg.setAlpha(35)
                band = pg.LinearRegionItem(values=(s["start_s"], s["end_s"]), brush=bg, pen=pg.mkPen(None),
                                           movable=False)
                band.setZValue(-10)
                plot.addItem(band, ignoreBounds=True)
                self._items.append((plot, band))
        for i, e in enumerate(self.doc.events):
            line = pg.InfiniteLine(pos=e["t_s"], angle=90, movable=True,
                                   pen=pg.mkPen(theme.DANGER, width=2),
                                   label=e["label"], labelOpts={"position": 0.12, "color": theme.DANGER})
            line.setZValue(6)
            line.sigPositionChangeFinished.connect(lambda ln=line, i=i: self._event_moved(i, ln))
            self.lane.addItem(line)
            self._items.append((self.lane, line))

    def _rebuild_lists(self) -> None:
        self.seg_list.clear()
        for s in self.doc.segments:
            it = QListWidgetItem(f"{_t(s['start_s'])} → {_t(s['end_s'])}   {s['label']}")
            it.setData(Qt.UserRole, s["start_s"])
            it.setForeground(QColor(class_color(s["label"])))
            self.seg_list.addItem(it)
        for e in self.doc.events:
            it = QListWidgetItem(f"{_t(e['t_s'])}   ● {e['label']}")
            it.setData(Qt.UserRole, e["t_s"])
            it.setForeground(QColor(theme.DANGER))
            self.seg_list.addItem(it)
        self.class_list.clear()
        self._class_names = self.doc.labels(self._extra_classes)
        for i, name in enumerate(self._class_names):
            it = QListWidgetItem(f"{i + 1 if i < 9 else ' '}  {name}")
            it.setData(Qt.UserRole, name)
            it.setForeground(QColor(class_color(name)))
            self.class_list.addItem(it)
        if self.active_class not in self._class_names:
            self.active_class = self._class_names[0] if self._class_names else ""
        self._select_class(self.active_class)
        self.dirty_label.setText("● modifications non enregistrées" if self.doc.dirty else "")

    def _update_checks(self) -> None:
        issues = self.doc.check()
        text = "\n".join("• " + x for x in issues) if issues else "Aucun problème détecté."
        dur = sorted(self.doc.durations().items(), key=lambda kv: -kv[1])
        if dur:
            text += "\n\nDurées : " + " · ".join(f"{k} {v:.1f} s" for k, v in dur)
        self.checks_label.setText(text)

    # ------------------------------------------------------------------ curseur et lecture
    def seek(self, t: float) -> None:
        if not self.data:
            return
        self.t = float(np.clip(t, 0.0, max(self.data.duration_s, 0.0)))
        self._play_mono = time.monotonic()
        for c in self._cursors:
            c.blockSignals(True)
            c.setValue(self.t)
            c.blockSignals(False)
        self._update_views()

    def jump(self, direction: int) -> None:
        """Va à la borne de segment ou à l'événement suivant (+1) ou précédent (-1)."""
        if not self.doc:
            return
        b = self.doc.boundaries()
        nxt = [x for x in b if x > self.t + 1e-3] if direction > 0 else [x for x in b if x < self.t - 1e-3]
        if nxt:
            self.seek(nxt[0] if direction > 0 else nxt[-1])

    def _cursor_dragged(self, line) -> None:
        self.seek(line.value())

    def _clicked(self, ev) -> None:
        if ev.button() != Qt.LeftButton or ev.double() or not self.data:
            return
        for p in (self.p_acc, self.p_ppg, self.lane):
            if p.sceneBoundingRect().contains(ev.scenePos()):
                self.seek(p.vb.mapSceneToView(ev.scenePos()).x())
                return

    def toggle_play(self) -> None:
        if not self.data:
            return
        if self.timer.isActive():
            self.timer.stop()
            self.play_btn.setText("▶ Lecture")
        else:
            if self.t >= self.data.duration_s:
                self.seek(0.0)
            self._play_mono = time.monotonic()
            self.timer.start()
            self.play_btn.setText("⏸ Pause")

    def cycle_speed(self) -> None:
        self.speed = SPEEDS[(SPEEDS.index(self.speed) + 1) % len(SPEEDS)]
        self.speed_btn.setText(f"×{self.speed:g}")

    def _tick(self) -> None:
        t = self.t + (time.monotonic() - self._play_mono) * self.speed
        if t >= self.data.duration_s:
            self.toggle_play()
            t = self.data.duration_s
        self.seek(t)

    def _update_views(self) -> None:
        d = self.data
        self.time_label.setText(f"{_t(self.t)} / {_t(d.duration_s)}")
        pts = d.radar_at(self.t)
        if len(pts):
            brushes = [pg.mkBrush("#5aa9ff" if v < -0.05 else "#ff8a5c" if v > 0.05 else theme.MUTED)
                       for v in pts[:, 2]]
            self.scatter.setData(x=pts[:, 0], y=pts[:, 1], brush=brushes)
        else:
            self.scatter.setData([], [])
        frame = d.frame_at(self.t)
        if frame is not None:
            import cv2
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888)
            self.video.setPixmap(QPixmap.fromImage(img).scaled(
                self.video.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        i = self.doc.segment_at(self.t)
        e = self.doc.event_near(self.t, 0.3)
        parts = []
        if i is not None:
            s = self.doc.segments[i]
            parts.append(f"segment « {s['label']} » {_t(s['start_s'])} → {_t(s['end_s'])}")
        if e is not None:
            parts.append(f"événement « {self.doc.events[e]['label']} »")
        if self.mark_in is not None:
            parts.append(f"début posé à {_t(self.mark_in)}")
        self.current_label.setText(" · ".join(parts) or "aucune étiquette ici")

    # ------------------------------------------------------------------ actions
    def _select_class(self, name: str) -> None:
        self.active_class = name
        for i in range(self.class_list.count()):
            it = self.class_list.item(i)
            if it.data(Qt.UserRole) == name:
                self.class_list.setCurrentItem(it)

    def _select_class_index(self, i: int) -> None:
        if self.doc and i < len(self._class_names):
            self._select_class(self._class_names[i])

    def new_class(self) -> None:
        name, ok = QInputDialog.getText(self, "Nouvelle classe", "Nom de la classe :")
        name = name.strip().replace(" ", "_")
        if ok and name:
            if name not in self._extra_classes:
                self._extra_classes.append(name)
            self.active_class = name
            if self.doc:
                self._rebuild_lists()

    def _changed(self, msg: str = "") -> None:
        # reconstruit après le traitement du signal en cours : on ne supprime pas un élément pendant son propre événement
        QTimer.singleShot(0, self._after_change)
        if msg:
            self.status.setText(msg)

    def _after_change(self) -> None:
        self._refresh_all()
        self._update_views()

    def _guard(self, fn, *args, **kw) -> bool:
        if not self.doc:
            return False
        try:
            fn(*args, **kw)
        except (ValueError, IndexError) as exc:
            self.status.setText(str(exc))
            return False
        return True

    def _region_moved(self, i: int, r: pg.LinearRegionItem) -> None:
        a, b = r.getRegion()
        if self._guard(self.doc.set_segment, i, start=a, end=b):
            self._changed()

    def _event_moved(self, i: int, line) -> None:
        if self._guard(self.doc.set_event, i, t=line.value()):
            self._changed()

    def set_in(self) -> None:
        if self.doc:
            self.mark_in = self.t
            self._update_views()
            self.status.setText(f"Début posé à {_t(self.t)} : déplacez le curseur puis « Fin ici » (O).")

    def set_out(self) -> None:
        if not self.doc or self.mark_in is None:
            self.status.setText("Posez d'abord un début (I).")
            return
        if not self.active_class:
            self.status.setText("Choisissez une classe.")
            return
        a, b = sorted((self.mark_in, self.t))
        if self._guard(self.doc.add_segment, a, b, self.active_class):
            self.mark_in = None
            self._changed(f"Segment « {self.active_class} » {_t(a)} → {_t(b)}.")

    def split(self) -> None:
        i = self.doc.segment_at(self.t) if self.doc else None
        if i is None:
            self.status.setText("Aucun segment sous le curseur.")
        elif self._guard(self.doc.split_segment, i, self.t):
            self._changed(f"Segment coupé à {_t(self.t)}.")

    def relabel(self) -> None:
        i = self.doc.segment_at(self.t) if self.doc else None
        if i is None or not self.active_class:
            self.status.setText("Placez le curseur dans un segment et choisissez une classe.")
        elif self._guard(self.doc.set_segment, i, label=self.active_class):
            self._changed(f"Segment passé en « {self.active_class} ».")

    def add_event(self) -> None:
        if self.doc and self.active_class and self._guard(self.doc.add_event, self.t, self.active_class):
            self._changed(f"Événement « {self.active_class} » à {_t(self.t)}.")

    def delete_segment(self) -> None:
        i = self.doc.segment_at(self.t) if self.doc else None
        if i is None:
            self.status.setText("Aucun segment sous le curseur.")
        elif self._guard(self.doc.delete_segment, i):
            self._changed("Segment supprimé.")

    def delete_event(self) -> None:
        i = self.doc.event_near(self.t, 1.0) if self.doc else None
        if i is None:
            self.status.setText("Aucun événement à moins d'une seconde.")
        elif self._guard(self.doc.delete_event, i):
            self._changed("Événement supprimé.")

    def undo(self) -> None:
        if self.doc and self.doc.undo():
            self._changed("Annulé.")

    def redo(self) -> None:
        if self.doc and self.doc.redo():
            self._changed("Rétabli.")

    # ------------------------------------------------------------------ enregistrement, export, sortie
    def save(self) -> bool:
        if not self.doc:
            return False
        try:
            path = self.doc.save(self.dir)
        except OSError as exc:
            self.status.setText(f"Enregistrement impossible : {exc}")
            return False
        self.dirty_label.setText("")
        self.status.setText(f"Enregistré : {path.name}. Il remplace les étiquettes des marqueurs à l'export.")
        return True

    def export(self) -> None:
        if not self.doc or (self.doc.dirty and not self.save()):
            return
        self.setCursor(Qt.WaitCursor)
        try:
            res = export_session.export_session(self.dir)
        except Exception as exc:  # noqa: BLE001 - on montre n'importe quelle erreur d'export à l'utilisateur
            self.status.setText(f"Export impossible : {exc}")
            return
        finally:
            self.unsetCursor()
        text = f"Export terminé : {len(res['files'])} fichiers dans export/."
        if res["warnings"]:
            text += " Avertissements : " + " ; ".join(res["warnings"])
        self.status.setText(text)

    def confirm_leave(self) -> bool:
        """True si l'on peut quitter cette session (rien à perdre, ou l'utilisateur a choisi)."""
        if not self.doc or not self.doc.dirty:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Modifications non enregistrées")
        box.setText("Enregistrer les modifications des étiquettes ?")
        save = box.addButton("Enregistrer", QMessageBox.AcceptRole)
        drop = box.addButton("Abandonner", QMessageBox.DestructiveRole)
        box.addButton("Annuler", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is save:
            return self.save()
        return box.clickedButton() is drop

    def leave(self) -> None:
        if self.confirm_leave():
            self.timer.stop()
            if self.data:
                self.data.close()
            self.doc = self.data = self.dir = None   # rien ne reste en mémoire : pas de seconde question plus tard
            self.title.setText("")
            self.dirty_label.setText("")
            self.back.emit()
