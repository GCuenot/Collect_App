"""Adaptateur entre l'interface et le code d'acquisition actuel (collector.py + acq/).

C'est le SEUL fichier de l'interface qui connaît collector.py et acq/. Si le
code d'acquisition change (ou si l'on adopte celui du groupe synchronisation),
c'est ce fichier qu'il faut réécrire ou remplacer ; le reste de gui/ ne bouge pas.

Il réutilise collector.Session pour créer le dossier, les capteurs, les marqueurs
et meta.json, mais remplace sa boucle console par des appels de l'interface.
"""
from __future__ import annotations

import re
import sys
import threading
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import collector  # noqa: E402
from acq.markers import ProtocolRunner, load_protocol  # noqa: E402

from .contract import (Backend, DeviceConfig, DeviceSpec, DeviceStatus, FieldSpec, Image,  # noqa: E402
                       Message, Points2D, ProtocolInfo, ProtocolStep, SessionConfig, SessionSummary,
                       Snapshot, StepStatus, TimeSeries, ViewData, ViewSpec)

LABELS = {"camera": "Caméra", "radar": "Radar IWR6843", "bracelet": "Bracelet nRF54L15"}
STARTING = {"demarrage", "configuration", "connexion", "recherche", "reconnexion", "init"}
LOSS_KEYS = ("lost_packets", "lost_frames", "dropped_frames")
STEP_RE = re.compile(r"Étape (\d+)/(\d+)")


class CollectAppBackend(Backend):
    name = "Collect_App"

    def __init__(self) -> None:
        self.session: collector.Session | None = None
        self._lock = threading.Lock()
        self._imu: deque = deque(maxlen=3000)          # (t, valeurs) du bracelet
        self._radar: deque = deque(maxlen=6)           # (t, tableau n×4) des dernières trames
        self._frame = None                             # dernière image caméra (BGR)
        self._messages: deque[Message] = deque(maxlen=500)
        self._rates: dict[str, tuple[float, int, float | None]] = {}
        self._reported_errors: set[str] = set()
        self._silent_seen: set[str] = set()
        self._step: tuple[int, int, float] | None = None   # (index, total, début)
        self._protocol: dict | None = None
        self._open: list[str] = []
        self._last_operator: tuple[str, str] | None = None

    # ------------------------------------------------------------------
    # Description
    # ------------------------------------------------------------------
    def device_specs(self) -> list[DeviceSpec]:
        return [
            DeviceSpec("camera", LABELS["camera"], "Vidéo de référence pour l'étiquetage", [
                FieldSpec("cam_index", "Index de la caméra", "int", 0, help="0 = première caméra du PC"),
                FieldSpec("cam_fps", "Images par seconde", "float", 30.0),
            ]),
            DeviceSpec("radar", LABELS["radar"], "Nuage de points 60 GHz, deux ports série", [
                FieldSpec("radar_cli", "Port de commandes", "port", placeholder="COM3",
                          help="Celui qui répond à « version » (bouton Détecter)"),
                FieldSpec("radar_data", "Port de données", "port", placeholder="COM4"),
                FieldSpec("radar_cfg", "Configuration TI", "file", str(ROOT / "config"),
                          file_filter="Configuration TI (*.cfg)"),
            ]),
            DeviceSpec("bracelet", LABELS["bracelet"], "Inertiel et PPG en Bluetooth", [
                FieldSpec("ble_name", "Nom Bluetooth", "text", placeholder="Bracelet54"),
                FieldSpec("ble_addr", "Adresse (facultatif)", "text", placeholder="AA:BB:CC:DD:EE:FF"),
                FieldSpec("ble_uuid", "UUID de la caractéristique", "text"),
                FieldSpec("ble_format", "Format des paquets", "choice", "v1", ["v1", "legacy7f"]),
            ]),
        ]

    def view_specs(self) -> list[ViewSpec]:
        return [
            ViewSpec("bracelet_acc", "timeseries", "Accélération", "bracelet", ["ax", "ay", "az"], "brut"),
            ViewSpec("bracelet_ppg", "timeseries", "PPG", "bracelet", ["ppg_ir"], "brut"),
            ViewSpec("camera", "image", "Caméra", "camera"),
            ViewSpec("radar", "points2d", "Radar, vue de dessus", "radar", x_range=(-3, 3), y_range=(0, 6),
                     x_label="x (m)", y_label="y (m)"),
        ]

    def load_protocol(self, path: str) -> ProtocolInfo:
        try:
            proto = load_protocol(Path(path))
        except (OSError, ValueError) as exc:
            raise ValueError(str(exc)) from exc
        steps = [ProtocolStep(s["label"], s.get("duration_s"), s.get("instruction", ""), s.get("kind", "segment"))
                 for s in proto["steps"]]
        schema = proto.get("label_schema", {})
        labels = {k: [v for v in schema.get(k, []) if v not in ("aucun", "inactif", "sync", "transition")]
                  for k in ("movement", "event")}
        return ProtocolInfo(proto.get("name", Path(path).stem), steps, labels)

    def serial_ports(self) -> list[tuple[str, str]]:
        try:
            from acq.radar import list_serial_ports
            return list_serial_ports()
        except Exception:  # noqa: BLE001 - pyserial absent, pilote manquant...
            return []

    def validate_subject_id(self, subject_id: str) -> str | None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", subject_id or ""):
            return "Pseudonyme attendu : lettres, chiffres, _ ou -, sans nom réel."
        return None

    # ------------------------------------------------------------------
    # Session
    # ------------------------------------------------------------------
    def _argv(self, cfg: SessionConfig) -> list[str]:
        argv = ["--subject-id", cfg.subject_id, "--out-dir", cfg.out_dir, "--status-every", "1e9"]
        if cfg.consent_ok:
            argv.append("--consent-ok")
        if cfg.protocol_path:
            argv += ["--protocol", cfg.protocol_path]
        disable, simulate = [], []
        for dev in collector.DEVICES:
            d = cfg.devices.get(dev, DeviceConfig())
            if not d.enabled:
                disable.append(dev)
                continue
            if d.simulate:
                simulate.append(dev)
            for key, value in d.options.items():
                if value not in (None, ""):
                    argv += [f"--{key.replace('_', '-')}", str(value)]
        if disable:
            argv += ["--disable", ",".join(disable)]
        if simulate:
            argv += ["--simulate", ",".join(simulate)]
        return argv

    def start(self, config: SessionConfig) -> None:
        if self.session is not None:
            raise ValueError("une session est déjà en cours")
        err = self.validate_subject_id(config.subject_id)
        if err:
            raise ValueError(err)
        if all(not d.enabled for d in config.devices.values()):
            raise ValueError("aucun capteur activé")
        try:
            args = collector.parse_args(self._argv(config))
            session = collector.Session(args)
        except SystemExit as exc:  # collector signale ses erreurs de configuration ainsi
            raise ValueError(str(exc) if str(exc) not in ("2", "None") else "réglages invalides") from None

        self._reset_buffers()
        for w in session.workers:
            w.listeners.append(self._on_sample)
        self.session = session
        self._protocol = session.protocol
        session.write_meta(final=False)
        session.markers.add("session", "session", "start")
        sim = [LABELS[w.stream] for w in session.workers if w.simulated]
        if sim:
            self._msg("warning", f"Données SIMULÉES : {', '.join(sim)}.")
        if not config.consent_ok:
            self._msg("warning", "Consentement non confirmé : la session est marquée comme telle.")
        for w in session.workers:
            w.start()
        if session.protocol:
            session.runner = ProtocolRunner(session.protocol, session.markers, session.stop_event,
                                            out=self._on_protocol_text)
            session.runner.start()
        self._msg("info", f"Session {session.session_id} démarrée.")

    def _reset_buffers(self) -> None:
        with self._lock:
            self._imu.clear()
            self._radar.clear()
            self._frame = None
        self._messages.clear()
        self._rates.clear()
        self._reported_errors.clear()
        self._silent_seen.clear()
        self._step = None
        self._open = []
        self._last_operator = None

    # --- réception des données (fils des capteurs) ---------------------
    def _on_sample(self, stream: str, t_s: float, values: Any) -> None:
        if stream == "bracelet":
            with self._lock:
                self._imu.append((t_s, values))
        elif stream == "radar":
            _frame_number, points = values
            arr = np.asarray(points, dtype=float).reshape(-1, 4)
            with self._lock:
                self._radar.append((t_s, arr))
        elif stream == "camera":
            self._frame = values[1]   # simple remplacement de référence : sûr entre fils

    def _on_protocol_text(self, text: str) -> None:
        text = text.strip()
        m = STEP_RE.search(text)
        if m and self.session:
            self._step = (int(m.group(1)), int(m.group(2)), self.session.clock.now_s())
        first_line = text.splitlines()[0].lstrip(">").strip() if text else ""
        if first_line:
            self._msg("info", first_line)

    def _msg(self, level: str, text: str) -> None:
        t = self.session.clock.now_s() if self.session else 0.0
        self._messages.append(Message(t, level, text))  # type: ignore[arg-type]

    # --- état -------------------------------------------------------------
    def _device_status(self, w, now: float) -> DeviceStatus:
        prev = self._rates.get(w.stream)
        rate = prev[2] if prev else None
        if prev is None or now - prev[0] >= 1.0:
            if prev is not None and now > prev[0]:
                rate = (w.count - prev[1]) / (now - prev[0])
            self._rates[w.stream] = (now, w.count, rate)
        losses = sum(int(w.extra.get(k, 0) or 0) for k in LOSS_KEYS)
        detail = (f"{rate:.1f} Hz" if rate is not None else "…") + f" · {losses} perte" + ("s" if losses > 1 else "")
        status = w.status
        if status == "erreur":
            return DeviceStatus(w.stream, LABELS[w.stream], "error", "erreur", rate, w.error)
        if status == "arrete":
            return DeviceStatus(w.stream, LABELS[w.stream], "stopped", f"{w.count} mesures", rate)
        if status in STARTING:
            return DeviceStatus(w.stream, LABELS[w.stream], "starting", status, rate)
        silent = w.stream in getattr(self.session, "_silent", set())
        if silent:
            return DeviceStatus(w.stream, LABELS[w.stream], "warning", "aucune donnée reçue", rate)
        state = "simulated" if w.simulated else "ok"
        return DeviceStatus(w.stream, LABELS[w.stream], state, detail, rate)

    def snapshot(self) -> Snapshot:
        s = self.session
        if s is None:
            return Snapshot(running=False)
        now = s.clock.now_s()
        # mêmes alertes que la boucle console de collector.py
        for w in s.workers:
            if w.status == "erreur" and w.stream not in self._reported_errors:
                self._reported_errors.add(w.stream)
                s.markers.add("session", "note", f"{w.stream}_erreur", note=w.error or "")
                self._msg("error", f"{LABELS[w.stream]} : {w.error}")
        if hasattr(s, "_check_silence"):
            s._check_silence()
            silent = set(getattr(s, "_silent", set()))
            for name in silent - self._silent_seen:
                self._msg("warning", f"{LABELS.get(name, name)} : aucune donnée depuis {s.args.silence_s:g} s.")
            self._silent_seen = silent

        devices = [self._device_status(w, now) for w in s.workers]
        enabled = {w.stream for w in s.workers}
        devices += [DeviceStatus(d, LABELS[d], "off", "désactivé") for d in collector.DEVICES if d not in enabled]

        step = None
        runner = s.runner
        if runner and self._step and runner.current and not runner.done and self._protocol:
            i, total, t0 = self._step
            spec = self._protocol["steps"][i - 1]
            nxt = self._protocol["steps"][i]["label"] if i < total else None
            step = StepStatus(i, total, spec["label"], spec.get("instruction", ""), spec.get("duration_s"),
                              now - t0, nxt)
        return Snapshot(True, now, s.session_id, str(s.dir), devices, step,
                        bool(runner and runner.done), list(self._open))

    def view_data(self, view_id: str) -> ViewData:
        if self.session is None:
            return None
        now = self.session.clock.now_s()
        if view_id in ("bracelet_acc", "bracelet_ppg"):
            with self._lock:
                rows = [(t, v) for t, v in self._imu if t >= now - 10.0]
            if not rows:
                return None
            t = np.fromiter((r[0] for r in rows), float, len(rows))
            vals = np.asarray([r[1] for r in rows], dtype=float)
            return TimeSeries(t, vals[:, 0:3] if view_id == "bracelet_acc" else vals[:, 6:7])
        if view_id == "radar":
            with self._lock:
                frames = list(self._radar)[-4:]
            if not frames:
                return None
            pts = np.vstack([f[1] for f in frames]) if frames else np.empty((0, 4))
            age = np.concatenate([np.full(len(f[1]), len(frames) - 1 - k) for k, f in enumerate(frames)])
            return Points2D(pts[:, 0], pts[:, 1], value=pts[:, 3], age=age)
        if view_id == "camera":
            frame = self._frame
            if frame is None:
                return None
            import cv2
            h, w = frame.shape[:2]
            scale = 480 / max(w, 1)
            if scale < 1:
                frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
            return Image(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        return None

    def take_messages(self) -> list[Message]:
        out = list(self._messages)
        self._messages.clear()
        return out

    # --- actions de l'opérateur ---------------------------------------------
    def add_marker(self, kind, label: str = "", note: str = "") -> None:
        s = self.session
        if s is None:
            return
        mid = s.markers.add("operator", kind, label, note=note)
        if kind == "begin":
            self._open.append(label)
        elif kind == "end" and label in self._open:
            self._open.remove(label)
        self._last_operator = (kind, label)
        names = {"sync": "synchronisation", "event": f"événement « {label} »", "begin": f"début « {label} »",
                 "end": f"fin « {label} »", "note": f"note : {note}"}
        self._msg("marker", f"Marqueur {mid} : {names.get(kind, kind)}")

    def cancel_last_marker(self) -> None:
        s = self.session
        if s is None:
            return
        target = s.markers.cancel_last_operator()
        if target is None:
            self._msg("info", "Rien à annuler.")
            return
        if self._last_operator and self._last_operator[0] == "begin" and self._last_operator[1] in self._open:
            self._open.remove(self._last_operator[1])
        self._last_operator = None
        self._msg("marker", f"Marqueur {target} annulé.")

    def next_step(self) -> None:
        if self.session and self.session.runner and self.session.runner.is_alive():
            self.session.runner.next_step.set()

    def stop(self) -> SessionSummary:
        s = self.session
        if s is None:
            raise ValueError("aucune session en cours")
        s.stop()  # attend les capteurs, ferme les fichiers, écrit meta.json
        devices = []
        warnings = []
        for w in s.workers:
            sm = w.summary()
            losses = sum(int(sm.get(k, 0) or 0) for k in LOSS_KEYS)
            state = "error" if w.status == "erreur" else "simulated" if w.simulated else "stopped"
            detail = f"{w.count} mesures · {losses} perte" + ("s" if losses > 1 else "")
            devices.append(DeviceStatus(w.stream, LABELS[w.stream], state, detail, None, w.error))
            if w.simulated:
                warnings.append(f"{LABELS[w.stream]} : données simulées.")
            if w.error:
                warnings.append(f"{LABELS[w.stream]} : {w.error}")
        summary = SessionSummary(s.session_id, str(s.dir), s.t_end_s or 0.0, devices, s.markers.count, warnings)
        self.session = None
        return summary

    def export(self, session_dir: str) -> dict[str, Any]:
        import export_session
        return export_session.export_session(Path(session_dir))
