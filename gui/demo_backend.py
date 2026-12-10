"""Backend de démonstration : données inventées, aucune dépendance au code d'acquisition.

Il sert à développer et montrer l'interface sans matériel ni code
d'acquisition. Les données sont calculées à la demande à partir de l'heure :
aucun fil d'exécution, rien à arrêter.
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

import numpy as np

from .contract import (Backend, DeviceSpec, DeviceStatus, FieldSpec, Image, Message, Points2D,
                       ProtocolInfo, ProtocolStep, SessionConfig, SessionSummary, Snapshot,
                       StepStatus, TimeSeries, ViewData, ViewSpec)

DEFAULT_STEPS = [
    ProtocolStep("sync", 8, "Trois tapes du poignet sur la cuisse, face aux capteurs.", "sync"),
    ProtocolStep("debout", 15, "Restez debout immobile, bras le long du corps."),
    ProtocolStep("marcher", 30, "Marchez à allure normale devant les capteurs."),
    ProtocolStep("courir", 20, "Courez sur place, face aux capteurs."),
    ProtocolStep("transition", None, "Pause libre. Passez à la suite quand le participant est prêt.", "pause"),
    ProtocolStep("sync", 8, "Même geste de synchronisation qu'au début.", "sync"),
]
AMPLITUDE = {"debout": 0.05, "marcher": 0.6, "courir": 1.4, "sync": 0.9}


class DemoBackend(Backend):
    name = "démo"

    def __init__(self) -> None:
        self._running = False
        self._t0 = 0.0
        self._steps: list[ProtocolStep] = []
        self._step_i = 0
        self._step_t0 = 0.0
        self._messages: list[Message] = []
        self._markers = 0
        self._last_operator: tuple[str, str] | None = None
        self._open: list[str] = []
        self._session_id: str | None = None
        self._dir: str | None = None
        self._enabled: dict[str, bool] = {}

    # --- description --------------------------------------------------------
    def device_specs(self) -> list[DeviceSpec]:
        return [
            DeviceSpec("camera", "Caméra", "Vidéo de référence pour l'étiquetage",
                       [FieldSpec("cam_index", "Index de la caméra", "int", 0)]),
            DeviceSpec("radar", "Radar IWR6843", "Nuage de points 60 GHz",
                       [FieldSpec("radar_cli", "Port de commandes", "port", placeholder="COM3"),
                        FieldSpec("radar_data", "Port de données", "port", placeholder="COM4"),
                        FieldSpec("radar_cfg", "Configuration", "file", file_filter="Config TI (*.cfg)")]),
            DeviceSpec("bracelet", "Bracelet nRF54L15", "Inertiel et PPG en Bluetooth",
                       [FieldSpec("ble_name", "Nom Bluetooth", "text", placeholder="Bracelet54"),
                        FieldSpec("ble_uuid", "UUID de la caractéristique", "text"),
                        FieldSpec("ble_format", "Format des paquets", "choice", "v1", ["v1", "legacy7f"])]),
        ]

    def view_specs(self) -> list[ViewSpec]:
        return [
            ViewSpec("bracelet_acc", "timeseries", "Accélération", "bracelet", ["ax", "ay", "az"], "g"),
            ViewSpec("bracelet_ppg", "timeseries", "PPG", "bracelet", ["ppg"], "u.a."),
            ViewSpec("camera", "image", "Caméra", "camera"),
            ViewSpec("radar", "points2d", "Radar, vue de dessus", "radar", x_range=(-3, 3), y_range=(0, 6),
                     x_label="x (m)", y_label="distance (m)"),
        ]

    def load_protocol(self, path: str) -> ProtocolInfo:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            steps = [ProtocolStep(s["label"], s.get("duration_s"), s.get("instruction", ""), s.get("kind", "segment"))
                     for s in data["steps"]]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"protocole illisible : {exc}") from exc
        if not steps:
            raise ValueError("le protocole ne contient aucune étape")
        schema = data.get("label_schema", {})
        labels = {k: [v for v in schema.get(k, []) if v not in ("aucun", "inactif")] for k in ("movement", "event")}
        return ProtocolInfo(data.get("name", Path(path).stem), steps, labels)

    def validate_subject_id(self, subject_id: str) -> str | None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", subject_id or ""):
            return "Pseudonyme attendu : lettres, chiffres, _ ou -, sans nom réel."
        return None

    # --- session --------------------------------------------------------------
    def start(self, config: SessionConfig) -> None:
        err = self.validate_subject_id(config.subject_id)
        if err:
            raise ValueError(err)
        self._steps = self.load_protocol(config.protocol_path).steps if config.protocol_path else list(DEFAULT_STEPS)
        self._enabled = {k: d.enabled for k, d in config.devices.items()}
        self._t0 = time.monotonic()
        self._step_i, self._step_t0 = 0, 0.0
        self._running = True
        self._markers = 0
        self._open = []
        self._session_id = f"session_demo_{time.strftime('%Y%m%d_%H%M%S')}_{config.subject_id}"
        self._dir = str(Path(config.out_dir) / self._session_id)
        self._messages = [Message(0.0, "warning", "Mode démo : toutes les données sont inventées."),
                          Message(0.0, "info", f"Étape 1/{len(self._steps)} : {self._steps[0].label}")]

    def _now(self) -> float:
        return time.monotonic() - self._t0 if self._running else 0.0

    def _advance(self) -> None:
        now = self._now()
        while self._step_i < len(self._steps):
            step = self._steps[self._step_i]
            if step.duration_s is None or now - self._step_t0 < step.duration_s:
                return
            self._go_next(self._step_t0 + step.duration_s)

    def _go_next(self, t: float) -> None:
        self._step_i += 1
        self._step_t0 = t
        if self._step_i < len(self._steps):
            s = self._steps[self._step_i]
            self._messages.append(Message(t, "info", f"Étape {self._step_i + 1}/{len(self._steps)} : {s.label}"))
        else:
            self._messages.append(Message(t, "info", "Protocole terminé."))

    def _current_label(self) -> str:
        return self._steps[self._step_i].label if self._running and self._step_i < len(self._steps) else "debout"

    def snapshot(self) -> Snapshot:
        if not self._running:
            return Snapshot(running=False)
        self._advance()
        now = self._now()
        step = None
        if self._step_i < len(self._steps):
            s = self._steps[self._step_i]
            nxt = self._steps[self._step_i + 1].label if self._step_i + 1 < len(self._steps) else None
            step = StepStatus(self._step_i + 1, len(self._steps), s.label, s.instruction, s.duration_s,
                              now - self._step_t0, nxt)
        jitter = 0.2 * math.sin(now / 3)
        devices = []
        for spec, rate in (("camera", 30.0), ("radar", 10.0), ("bracelet", 30.0)):
            label = {"camera": "Caméra", "radar": "Radar IWR6843", "bracelet": "Bracelet nRF54L15"}[spec]
            if not self._enabled.get(spec, True):
                devices.append(DeviceStatus(spec, label, "off", "désactivé"))
            else:
                r = rate + jitter
                devices.append(DeviceStatus(spec, label, "simulated", f"{r:.1f} Hz · 0 perte", r))
        return Snapshot(True, now, self._session_id, self._dir, devices, step,
                        self._step_i >= len(self._steps), list(self._open))

    def view_data(self, view_id: str) -> ViewData:
        if not self._running:
            return None
        now = self._now()
        amp = AMPLITUDE.get(self._current_label(), 0.2)
        if view_id in ("bracelet_acc", "bracelet_ppg"):
            t = np.arange(max(0.0, now - 10.0), now, 1 / 30)
            if view_id == "bracelet_acc":
                f = 2.0 if amp > 1 else 1.0
                v = np.column_stack([amp * np.sin(2 * np.pi * f * t),
                                     0.6 * amp * np.cos(2 * np.pi * f * t),
                                     1.0 + 0.3 * amp * np.sin(4 * np.pi * f * t)])
            else:
                v = (np.sin(2 * np.pi * 1.2 * t) ** 3 + 0.1 * np.sin(2 * np.pi * 0.25 * t))[:, None]
            return TimeSeries(t, v)
        if view_id == "radar":
            rng = np.random.default_rng(int(now * 10))
            cx, cy = 0.8 * math.sin(now / 4), 2.5 + 1.2 * math.sin(now / 6)
            n = 18
            return Points2D(cx + 0.25 * rng.standard_normal(n), cy + 0.2 * rng.standard_normal(n),
                            value=amp * rng.standard_normal(n), age=rng.integers(0, 4, n))
        if view_id == "camera":
            h, w = 240, 320
            yy, xx = np.mgrid[0:h, 0:w]
            img = np.zeros((h, w, 3), np.uint8)
            img[..., 0] = 28 + (xx / w * 30).astype(np.uint8)
            img[..., 1] = 32 + (yy / h * 30).astype(np.uint8)
            img[..., 2] = 48
            cx = int(w / 2 + 90 * math.sin(now / 4))
            mask = (xx - cx) ** 2 / 30 ** 2 + (yy - 130) ** 2 / 70 ** 2 < 1
            img[mask] = (230, 160, 70)
            return Image(img)
        return None

    def take_messages(self) -> list[Message]:
        out, self._messages = self._messages, []
        return out

    def add_marker(self, kind, label: str = "", note: str = "") -> None:
        if not self._running:
            return
        self._markers += 1
        if kind == "begin":
            self._open.append(label)
        elif kind == "end" and label in self._open:
            self._open.remove(label)
        self._last_operator = (kind, label)
        names = {"sync": "synchronisation", "event": f"événement « {label} »", "begin": f"début « {label} »",
                 "end": f"fin « {label} »", "note": f"note : {note}"}
        self._messages.append(Message(self._now(), "marker", f"Marqueur {self._markers} : {names.get(kind, kind)}"))

    def cancel_last_marker(self) -> None:
        if not self._last_operator:
            self._messages.append(Message(self._now(), "info", "Rien à annuler."))
            return
        kind, label = self._last_operator
        if kind == "begin" and label in self._open:
            self._open.remove(label)
        self._last_operator = None
        self._messages.append(Message(self._now(), "marker", "Dernier marqueur annulé."))

    def next_step(self) -> None:
        if self._running and self._step_i < len(self._steps):
            self._go_next(self._now())

    def stop(self) -> SessionSummary:
        snap = self.snapshot()
        self._running = False
        devices = [DeviceStatus(d.id, d.label, "stopped" if d.state != "off" else "off",
                                "données inventées" if d.state != "off" else "désactivé") for d in snap.devices]
        return SessionSummary(snap.session_id or "", snap.session_dir or "", snap.t_s, devices, self._markers,
                              ["Session de démonstration : aucun fichier n'a été écrit."])

    def export(self, session_dir: str) -> dict:
        return {"files": [], "warnings": ["Démo : rien à exporter."]}
