"""Les trois écrans : préparation, acquisition, bilan."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QGridLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

from . import theme
from .contract import (Backend, DeviceConfig, DeviceSpec, FieldSpec, ProtocolInfo, SessionConfig,
                       SessionSummary, Snapshot)
from .widgets import PANELS, Card, DeviceCard, Dot, Journal, KeyButton, StepCard, label

SETTINGS = QSettings("ISEN", "CollectApp")


def _page() -> QWidget:
    w = QWidget()
    w.setObjectName("Page")
    return w


def _button(text: str, name: str | None = None, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


# ============================================================================
# 1. Préparation
# ============================================================================
class CameraPreview(QDialog):
    """Image en direct d'une caméra, pour vérifier que l'index choisi est le bon."""

    def __init__(self, index: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Aperçu de la caméra {index}")
        self._index, self._cap = index, None
        self.view = QLabel("Ouverture de la caméra…")
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumSize(640, 360)
        lay = QVBoxLayout(self)
        lay.addWidget(self.view)
        close = _button("Fermer")
        close.clicked.connect(self.accept)
        lay.addWidget(close, 0, Qt.AlignRight)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        QTimer.singleShot(50, self._open)  # laisse la fenêtre s'afficher avant l'ouverture, parfois lente

    def _open(self) -> None:
        try:
            import cv2
            self._cv2 = cv2
            self._cap = cv2.VideoCapture(self._index)  # même appel que l'acquisition
        except ImportError:
            self.view.setText("OpenCV n'est pas installé.")
            return
        if self._cap.isOpened():
            self._timer.start(33)
        else:
            self.view.setText(f"Impossible d'ouvrir la caméra {self._index}.\n"
                              "Essayez un autre index, ou fermez le programme qui l'utilise.")

    def _tick(self) -> None:
        ok, frame = self._cap.read()
        if not ok:
            return
        rgb = self._cv2.cvtColor(frame, self._cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888)
        self.view.setPixmap(QPixmap.fromImage(img).scaled(640, 480, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def done(self, r: int) -> None:
        self._timer.stop()
        if self._cap is not None:
            self._cap.release()
        super().done(r)


class FieldInput(QWidget):
    """Un champ du formulaire, construit à partir d'un FieldSpec."""

    def __init__(self, spec: FieldSpec, backend: Backend, settings_key: str) -> None:
        super().__init__()
        self.spec = spec
        self.key = settings_key
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        saved = SETTINGS.value(self.key)
        value = saved if saved not in (None, "") else spec.default
        if spec.kind == "int":
            self.w = QSpinBox()
            self.w.setRange(0, 99)
            self.w.setValue(int(value or 0))
        elif spec.kind == "float":
            self.w = QDoubleSpinBox()
            self.w.setRange(0, 1000)
            self.w.setDecimals(1)
            self.w.setValue(float(value or 0))
        elif spec.kind == "choice":
            self.w = QComboBox()
            self.w.addItems(spec.choices)
            if value in spec.choices:
                self.w.setCurrentText(value)
        elif spec.kind == "port":
            self.w = QComboBox()
            self.w.setEditable(True)
            self.w.lineEdit().setPlaceholderText(spec.placeholder)
            self._fill_ports(backend)
            self.w.setCurrentText(str(value or ""))
            refresh = _button("↻", "Ghost", "Rechercher les ports série")
            refresh.setFixedWidth(30)
            refresh.clicked.connect(lambda: self._fill_ports(backend, keep=True))
        else:
            self.w = QLineEdit(str(value or ""))
            self.w.setPlaceholderText(spec.placeholder)
        lay.addWidget(self.w, 1)
        if spec.kind == "port":
            lay.addWidget(refresh)
        if spec.kind == "file":
            browse = _button("Parcourir…")
            browse.clicked.connect(self._browse)
            lay.addWidget(browse)
        if spec.key == "cam_index":
            preview = _button("Aperçu", None, "Voir l'image de cette caméra")
            preview.clicked.connect(lambda: CameraPreview(self.w.value(), self).exec())
            lay.addWidget(preview)
        if spec.help:
            self.setToolTip(spec.help)

    def _fill_ports(self, backend: Backend, keep: bool = False) -> None:
        current = self.w.currentText()
        self.w.clear()
        for dev, desc in backend.serial_ports():
            self.w.addItem(dev)
            self.w.setItemData(self.w.count() - 1, desc, Qt.ToolTipRole)
        if keep:
            self.w.setCurrentText(current)

    def _browse(self) -> None:
        start = self.value() or str(Path.cwd())
        path, _ = QFileDialog.getOpenFileName(self, self.spec.label, start, self.spec.file_filter or "Tous (*)")
        if path:
            self.w.setText(path)

    def value(self):
        if isinstance(self.w, (QSpinBox, QDoubleSpinBox)):
            return self.w.value()
        if isinstance(self.w, QComboBox):
            return self.w.currentText().strip()
        return self.w.text().strip()

    def save(self) -> None:
        SETTINGS.setValue(self.key, self.value())


class DeviceForm(Card):
    """Réglages d'un capteur : activé, simulé, champs propres au capteur."""

    def __init__(self, spec: DeviceSpec, index: int, backend: Backend) -> None:
        super().__init__()
        self.spec = spec
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(Dot(theme.device_color(spec.id, index), 10))
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label(spec.label, "H2"))
        if spec.description:
            col.addWidget(label(spec.description, "Small"))
        head.addLayout(col, 1)
        self.simulate = QCheckBox("Simulé")
        self.simulate.setToolTip("Données inventées, marquées comme telles dans la session")
        self.simulate.setVisible(spec.can_simulate)
        self.enabled = QCheckBox("Activé")
        self.enabled.setChecked(SETTINGS.value(f"dev/{spec.id}/enabled", "true") == "true")
        self.simulate.setChecked(SETTINGS.value(f"dev/{spec.id}/simulate", "false") == "true")
        head.addWidget(self.simulate)
        head.addWidget(self.enabled)
        self.body.addLayout(head)

        self.form = QWidget()
        grid = QGridLayout(self.form)
        grid.setContentsMargins(20, 2, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.inputs: list[FieldInput] = []
        for r, f in enumerate(spec.fields):
            inp = FieldInput(f, backend, f"dev/{spec.id}/{f.key}")
            grid.addWidget(label(f.label, "Muted"), r, 0)
            grid.addWidget(inp, r, 1)
            self.inputs.append(inp)
        grid.setColumnStretch(1, 1)
        self.body.addWidget(self.form)
        self.enabled.toggled.connect(self._sync)
        self.simulate.toggled.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        on = self.enabled.isChecked()
        self.simulate.setEnabled(on)
        self.form.setVisible(on and not self.simulate.isChecked())

    def config(self) -> DeviceConfig:
        return DeviceConfig(self.enabled.isChecked(), self.simulate.isChecked(),
                            {i.spec.key: i.value() for i in self.inputs})

    def save(self) -> None:
        SETTINGS.setValue(f"dev/{self.spec.id}/enabled", "true" if self.enabled.isChecked() else "false")
        SETTINGS.setValue(f"dev/{self.spec.id}/simulate", "true" if self.simulate.isChecked() else "false")
        for i in self.inputs:
            i.save()


class SetupPage(QWidget):
    start_requested = Signal(object)   # SessionConfig
    review_requested = Signal()

    def __init__(self, backend: Backend) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.backend = backend
        self.protocol: ProtocolInfo | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = _page()
        scroll.setWidget(inner)
        outer.addWidget(scroll)

        root = QHBoxLayout(inner)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(20)

        # --- colonne gauche : participant et protocole
        left = QVBoxLayout()
        left.setSpacing(16)
        intro = QVBoxLayout()
        intro.setSpacing(4)
        intro.addWidget(label("Préparer la session", "Title"))
        intro.addWidget(label("Renseignez le participant, choisissez le protocole, vérifiez les capteurs.", "Muted"))
        review = _button("Relire et étiqueter une session déjà enregistrée…", None,
                         "Voir vidéo, radar et bracelet sur une ligne de temps et corriger les étiquettes")
        review.clicked.connect(lambda: self.review_requested.emit())
        intro.addWidget(review, 0, Qt.AlignLeft)
        left.addLayout(intro)

        who = Card("Participant", "Pseudonyme uniquement : aucun nom réel dans les données.")
        self.subject = QLineEdit(SETTINGS.value("subject", "P01"))
        self.subject.setPlaceholderText("P01")
        self.subject_err = label("", "Error")
        self.consent = QCheckBox("Le consentement écrit a été recueilli")
        out_row = QHBoxLayout()
        self.out_dir = QLineEdit(SETTINGS.value("out_dir", str(Path.cwd() / "dataset_projet")))
        browse = _button("Parcourir…")
        browse.clicked.connect(self._browse_out)
        out_row.addWidget(self.out_dir, 1)
        out_row.addWidget(browse)
        who.body.addWidget(label("Pseudonyme", "Muted"))
        who.body.addWidget(self.subject)
        who.body.addWidget(self.subject_err)
        who.body.addWidget(self.consent)
        who.body.addWidget(label("Dossier des sessions", "Muted"))
        who.body.addLayout(out_row)
        left.addWidget(who)

        proto = Card("Protocole", "Étapes minutées qui posent les bornes d'étiquetage.")
        p_row = QHBoxLayout()
        self.proto_path = QLineEdit(SETTINGS.value("protocol", ""))
        self.proto_path.setPlaceholderText("Aucun : marqueurs manuels seulement")
        self.proto_path.editingFinished.connect(self._load_protocol)
        p_browse = _button("Choisir…")
        p_browse.clicked.connect(self._browse_protocol)
        p_clear = _button("✕", "Ghost", "Sans protocole")
        p_clear.clicked.connect(lambda: (self.proto_path.clear(), self._load_protocol()))
        p_row.addWidget(self.proto_path, 1)
        p_row.addWidget(p_browse)
        p_row.addWidget(p_clear)
        proto.body.addLayout(p_row)
        self.proto_err = label("", "Error", wrap=True)
        self.steps_box = QVBoxLayout()
        self.steps_box.setSpacing(6)
        proto.body.addWidget(self.proto_err)
        proto.body.addLayout(self.steps_box)
        left.addWidget(proto)
        left.addStretch(1)

        # --- colonne droite : capteurs
        right = QVBoxLayout()
        right.setSpacing(12)
        right.addWidget(label("Capteurs", "H2"))
        self.devices = [DeviceForm(s, i, backend) for i, s in enumerate(backend.device_specs())]
        for d in self.devices:
            right.addWidget(d)
        right.addStretch(1)
        bottom = QHBoxLayout()
        self.error = label("", "Error", wrap=True)
        self.start_btn = _button("Démarrer la session", "Primary")
        self.start_btn.setMinimumWidth(200)
        self.start_btn.clicked.connect(self._start)
        bottom.addWidget(self.error, 1)
        bottom.addWidget(self.start_btn)
        right.addLayout(bottom)

        root.addLayout(left, 5)
        root.addLayout(right, 6)

        self.subject.textChanged.connect(self._validate)
        self._validate()
        self._load_protocol()

    # ------------------------------------------------------------------
    def _browse_out(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier des sessions", self.out_dir.text())
        if d:
            self.out_dir.setText(d)

    def _browse_protocol(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Protocole", self.proto_path.text() or str(Path.cwd()),
                                              "Protocole (*.json)")
        if path:
            self.proto_path.setText(path)
            self._load_protocol()

    def _load_protocol(self) -> None:
        while self.steps_box.count():
            item = self.steps_box.takeAt(0)
            if (wd := item.widget()):
                wd.setParent(None)  # disparaît tout de suite, sinon il reste affiché sous le nouveau
                wd.deleteLater()
        self.protocol = None
        self.proto_err.setText("")
        path = self.proto_path.text().strip()
        if not path:
            return
        try:
            self.protocol = self.backend.load_protocol(path)
        except ValueError as exc:
            self.proto_err.setText(str(exc))
            return
        for i, s in enumerate(self.protocol.steps, 1):
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(label(f"{i:>2}", "Small"))
            lay.addWidget(label(s.label), 1)
            lay.addWidget(label(f"{s.duration_s:g} s" if s.duration_s else "manuel", "Small"))
            row.setToolTip(s.instruction)
            self.steps_box.addWidget(row)
        total = self.protocol.total_s
        manual = sum(1 for s in self.protocol.steps if not s.duration_s)
        extra = f" + {manual} étape(s) manuelle(s)" if manual else ""
        self.steps_box.addWidget(label(f"{len(self.protocol.steps)} étapes · {total / 60:.1f} min{extra}", "Muted"))

    def _validate(self) -> bool:
        err = self.backend.validate_subject_id(self.subject.text().strip())
        self.subject.setProperty("invalid", bool(err))
        self.subject.style().unpolish(self.subject)
        self.subject.style().polish(self.subject)
        self.subject_err.setText(err or "")
        self.subject_err.setVisible(bool(err))
        self.start_btn.setEnabled(not err)
        return not err

    def _start(self) -> None:
        if not self._validate():
            return
        if self.proto_path.text().strip() and self.protocol is None:
            self.error.setText("Le protocole choisi est invalide.")
            return
        cfg = SessionConfig(self.subject.text().strip(), self.consent.isChecked(), self.out_dir.text().strip(),
                            self.proto_path.text().strip() or None, {d.spec.id: d.config() for d in self.devices})
        if not cfg.consent_ok:
            ans = QMessageBox.question(self, "Consentement",
                                       "Le consentement n'est pas confirmé. Démarrer quand même ?\n"
                                       "La session sera marquée comme telle.")
            if ans != QMessageBox.Yes:
                return
        SETTINGS.setValue("subject", cfg.subject_id)
        SETTINGS.setValue("out_dir", cfg.out_dir)
        SETTINGS.setValue("protocol", cfg.protocol_path or "")
        for d in self.devices:
            d.save()
        self.error.setText("")
        self.start_requested.emit(cfg)

    def show_error(self, text: str) -> None:
        self.error.setText(text)

    def labels(self) -> dict[str, list[str]]:
        defaults = self.backend.default_labels()
        if self.protocol:
            return {k: self.protocol.labels.get(k) or defaults.get(k, []) for k in ("movement", "event")}
        return defaults


# ============================================================================
# 2. Acquisition
# ============================================================================
class MarkerPanel(Card):
    """Boutons de marqueurs ; chaque bouton a son raccourci clavier."""

    def __init__(self, backend: Backend) -> None:
        super().__init__("Marqueurs")
        self.backend = backend
        self.labels: dict[str, list[str]] = {}
        grid = QGridLayout()
        grid.setSpacing(8)
        self.sync = KeyButton("Synchronisation", "S", "Au moment du geste de synchronisation")
        self.event = KeyButton("Événement…", "E", "Événement ponctuel : déséquilibre, chute simulée…")
        self.next = KeyButton("Étape suivante", "N", "Termine l'étape en cours")
        self.undo = KeyButton("Annuler", "Ctrl+Z", "Annule le dernier marqueur (sans l'effacer)")
        grid.addWidget(self.sync, 0, 0)
        grid.addWidget(self.event, 0, 1)
        grid.addWidget(self.next, 1, 0)
        grid.addWidget(self.undo, 1, 1)
        self.body.addLayout(grid)

        seg = QHBoxLayout()
        seg.setSpacing(8)
        self.segment = QComboBox()
        self.segment.setEditable(True)
        self.segment.lineEdit().setPlaceholderText("activité imprévue, ex. escaliers")
        self.begin = KeyButton("Début", "B", "Début d'un segment libre")
        self.end = KeyButton("Fin", "F", "Fin du segment libre")
        for b in (self.begin, self.end):
            b.setMinimumWidth(96)
        seg.addWidget(self.segment, 1)
        seg.addWidget(self.begin)
        seg.addWidget(self.end)
        self.body.addWidget(label("Segment libre", "Small"))
        self.body.addLayout(seg)
        self.open_label = label("", "Small")
        self.body.addWidget(self.open_label)

        self.sync.clicked.connect(lambda: backend.add_marker("sync", "sync"))
        self.event.clicked.connect(self.ask_event)
        self.next.clicked.connect(backend.next_step)
        self.undo.clicked.connect(backend.cancel_last_marker)
        self.begin.clicked.connect(lambda: self._segment("begin"))
        self.end.clicked.connect(lambda: self._segment("end"))

    def set_labels(self, labels: dict[str, list[str]]) -> None:
        self.labels = labels
        self.segment.clear()
        self.segment.addItems(labels.get("movement", []))
        self.segment.setCurrentText("")

    def ask_event(self) -> None:
        menu = QMenu(self)
        for name in self.labels.get("event", []):
            menu.addAction(name, lambda n=name: self.backend.add_marker("event", n))
        if menu.actions():
            menu.addSeparator()
        menu.addAction("Autre…", self._other_event)
        menu.exec(self.event.mapToGlobal(self.event.rect().bottomLeft()))

    def _other_event(self) -> None:
        text, ok = QInputDialog.getText(self, "Événement", "Nom de l'événement :")
        if ok and text.strip():
            self.backend.add_marker("event", text.strip().replace(" ", "_"))

    def _segment(self, kind: str) -> None:
        name = self.segment.currentText().strip().replace(" ", "_")
        if not name:
            self.segment.setFocus()
            return
        self.backend.add_marker(kind, name)

    def update_open(self, open_segments: list[str]) -> None:
        self.open_label.setText("Segment ouvert : " + ", ".join(open_segments) if open_segments else "")


class LivePage(QWidget):
    def __init__(self, backend: Backend) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.backend = backend
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        self.device_row = QHBoxLayout()
        self.device_row.setSpacing(12)
        self.device_cards: dict[str, DeviceCard] = {}
        for i, spec in enumerate(backend.device_specs()):
            card = DeviceCard(spec.id, spec.label, i)
            self.device_cards[spec.id] = card
            self.device_row.addWidget(card)
        root.addLayout(self.device_row)

        # vues : séries temporelles à gauche, image et nuage de points à droite
        views = QHBoxLayout()
        views.setSpacing(14)
        left, right = QVBoxLayout(), QVBoxLayout()
        left.setSpacing(14)
        right.setSpacing(14)
        self.panels = []
        dev_index = {s.id: i for i, s in enumerate(backend.device_specs())}
        for spec in backend.view_specs():
            panel = PANELS[spec.kind](spec, dev_index.get(spec.device, 0))
            self.panels.append(panel)
            if spec.kind == "timeseries":
                left.addWidget(panel, 1)
            else:
                right.addWidget(panel, 1)
        views.addLayout(left, 3)
        views.addLayout(right, 2)
        root.addLayout(views, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(14)
        self.step = StepCard()
        self.markers = MarkerPanel(backend)
        journal_card = Card("Journal")
        self.journal = Journal()
        journal_card.body.addWidget(self.journal, 1)
        bottom.addWidget(self.step, 4)
        bottom.addWidget(self.markers, 4)
        bottom.addWidget(journal_card, 3)
        root.addLayout(bottom)

        # raccourcis clavier (inactifs quand on tape dans un champ)
        for key, fn in (("S", lambda: backend.add_marker("sync", "sync")),
                        ("E", self.markers.ask_event),
                        ("B", lambda: self.markers._segment("begin")),
                        ("F", lambda: self.markers._segment("end")),
                        ("N", backend.next_step),
                        ("Ctrl+Z", backend.cancel_last_marker)):
            QShortcut(QKeySequence(key), self, activated=fn)

    def reset(self, labels: dict[str, list[str]]) -> None:
        self.journal.clear()
        self.markers.set_labels(labels)
        self.step.update_step(None, False)

    def refresh_views(self, now: float) -> None:
        for p in self.panels:
            p.update_data(self.backend.view_data(p.spec.id), now)

    def refresh_state(self, snap: Snapshot) -> None:
        for st in snap.devices:
            card = self.device_cards.get(st.id)
            if card:
                card.update_status(st)
        self.step.update_step(snap.step, snap.protocol_done)
        self.markers.update_open(snap.open_segments)
        for msg in self.backend.take_messages():
            self.journal.add(msg)


# ============================================================================
# 3. Bilan
# ============================================================================
class SummaryPage(QWidget):
    new_session = Signal()
    review_requested = Signal(str)   # dossier de la session à relire

    def __init__(self, backend: Backend) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.backend = backend
        self.summary: SessionSummary | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)
        self.title = label("Session enregistrée", "Title")
        self.subtitle = label("", "Muted", wrap=True)
        self.subtitle.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.title)
        root.addWidget(self.subtitle)
        self.cards_row = QHBoxLayout()
        self.cards_row.setSpacing(12)
        root.addLayout(self.cards_row)
        self.notes = Card("Points d'attention")
        self.notes_box = QVBoxLayout()
        self.notes.body.addLayout(self.notes_box)
        root.addWidget(self.notes)
        self.export_card = Card("Export", "Étiquettes par capteur, fichiers pour Nordic et Label Studio.")
        self.export_result = label("", "Muted", wrap=True)
        self.export_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.export_card.body.addWidget(self.export_result)
        root.addWidget(self.export_card)
        root.addStretch(1)
        actions = QHBoxLayout()
        self.open_btn = _button("Ouvrir le dossier")
        self.export_btn = _button("Exporter et étiqueter")
        self.new_btn = _button("Nouvelle session", "Primary")
        self.review_btn = _button("Relire et étiqueter", None, "Ouvre la session sur une ligne de temps")
        self.review_btn.clicked.connect(lambda: self.summary and self.review_requested.emit(self.summary.session_dir))
        actions.addWidget(self.open_btn)
        actions.addWidget(self.review_btn)
        actions.addWidget(self.export_btn)
        actions.addStretch(1)
        actions.addWidget(self.new_btn)
        root.addLayout(actions)
        self.open_btn.clicked.connect(self._open_folder)
        self.export_btn.clicked.connect(self._export)
        self.new_btn.clicked.connect(self.new_session.emit)

    def show_summary(self, s: SessionSummary) -> None:
        from .widgets import clock_text
        self.summary = s
        self.title.setText("Session enregistrée")
        self.subtitle.setText(f"{s.session_id} · {clock_text(s.duration_s)} · {s.markers} marqueurs\n{s.session_dir}")
        while self.cards_row.count():
            item = self.cards_row.takeAt(0)
            if (wd := item.widget()):
                wd.setParent(None)  # disparaît tout de suite, sinon il reste affiché sous le nouveau
                wd.deleteLater()
        for i, d in enumerate(s.devices):
            card = DeviceCard(d.id, d.label, i)
            card.update_status(d)
            self.cards_row.addWidget(card)
        while self.notes_box.count():
            item = self.notes_box.takeAt(0)
            if (wd := item.widget()):
                wd.setParent(None)  # disparaît tout de suite, sinon il reste affiché sous le nouveau
                wd.deleteLater()
        for w in s.warnings or ["Aucun problème signalé."]:
            self.notes_box.addWidget(label(("•  " + w) if s.warnings else w, "Muted", wrap=True))
        self.export_result.setText("Pas encore exporté.")
        self.export_btn.setEnabled(True)

    def _open_folder(self) -> None:
        if not self.summary or not Path(self.summary.session_dir).exists():
            QMessageBox.information(self, "Dossier", "Le dossier de session n'existe pas (session de démonstration ?).")
            return
        path = self.summary.session_dir
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

    def _export(self) -> None:
        if not self.summary:
            return
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = self.backend.export(self.summary.session_dir)
        except NotImplementedError as exc:
            self.export_result.setText(str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - montrer l'erreur à l'opérateur
            self.export_result.setText(f"Échec de l'export : {exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        files = res.get("files", [])
        warns = res.get("warnings", [])
        text = f"{len(files)} fichiers dans export/ : " + ", ".join(files) if files else "Aucun fichier produit."
        if warns:
            text += "\n" + "\n".join("•  " + w for w in warns)
        self.export_result.setText(text)
        self.export_btn.setEnabled(False)
