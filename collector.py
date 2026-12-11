"""Collecte multimodale : caméra + radar IWR6843 + bracelet nRF54L15, horloge commune.

Exemples :
  # tout simulé, 20 s, pour tester sans matériel
  python collector.py --simulate all --duration 20 --protocol protocole_exemple.json --consent-ok

  # repérer les ports série du radar
  python collector.py --list-ports

  # session réelle
  python collector.py --subject-id P01 --consent-ok --protocol protocole_exemple.json ^
      --radar-cli COM3 --radar-data COM4 --radar-cfg config/profile_sans_range_profile.cfg ^
      --ble-name Bracelet54 --ble-uuid <uuid-de-la-caracteristique> --cam-index 0

Commandes clavier pendant la session : h puis Entrée.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from acq import __version__
from acq.common import BaseWorker, SessionClock
from acq.markers import HELP, MarkerLog, ProtocolRunner, console_loop, load_protocol

DEVICES = ("camera", "radar", "bracelet")


def _versions() -> dict[str, str | None]:
    out: dict[str, str | None] = {"python": platform.python_version(), "app": __version__}
    for mod in ("cv2", "numpy", "bleak", "serial"):
        try:
            m = __import__(mod)
            out[mod] = getattr(m, "__version__", "?")
        except ImportError:
            out[mod] = None
    return out


class Session:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", args.subject_id):
            raise SystemExit("--subject-id : identifiant pseudonymisé (lettres, chiffres, _ ou -), pas de nom réel")
        # Le protocole est lu avant de créer le dossier : un protocole invalide ne laisse rien derrière lui.
        try:
            self.protocol = load_protocol(args.protocol) if args.protocol else None
        except (OSError, ValueError) as exc:  # JSON illisible, fichier absent, étape invalide
            raise SystemExit(f"--protocol : {exc}")
        tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        self.session_id = f"session_{tag}_{args.subject_id}"
        self.dir = Path(args.out_dir) / self.session_id
        try:
            self.dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            raise SystemExit(f"La session {self.session_id} existe déjà (même participant, même seconde) : "
                             "attendez une seconde et relancez.")

        self.clock = SessionClock()
        self.stop_event = threading.Event()
        self.markers = MarkerLog(self.dir / "markers.csv", self.clock)
        self.runner: ProtocolRunner | None = None
        self.workers: list[BaseWorker] = self._make_workers()
        self._reported_errors: set[str] = set()
        self._silent: set[str] = set()
        self._since: dict[str, float] = {}
        self.t_end_s: float | None = None

    # ------------------------------------------------------------------
    def _make_workers(self) -> list[BaseWorker]:
        a = self.args
        sim = set(DEVICES) if "all" in a.simulate else set(a.simulate)
        enabled = [d for d in DEVICES if d not in a.disable]
        workers: list[BaseWorker] = []
        common = dict(session_dir=self.dir, clock=self.clock, stop_event=self.stop_event)
        if "camera" in enabled:
            from acq.camera import CameraWorker
            workers.append(CameraWorker(**common, simulate="camera" in sim, cam_index=a.cam_index,
                                        fps=a.cam_fps, width=a.cam_width, height=a.cam_height))
        if "radar" in enabled:
            from acq.radar import RadarWorker
            workers.append(RadarWorker(**common, simulate="radar" in sim, cli_port=a.radar_cli,
                                       data_port=a.radar_data,
                                       cfg_path=Path(a.radar_cfg) if a.radar_cfg else None))
        if "bracelet" in enabled:
            from acq.bracelet import BraceletWorker
            workers.append(BraceletWorker(**common, simulate="bracelet" in sim, name=a.ble_name,
                                          address=a.ble_addr, notify_uuid=a.ble_uuid, fmt=a.ble_format))
        return workers

    def status(self) -> str:
        t = self.clock.now_s()
        step = f" | étape : {self.runner.current}" if self.runner and self.runner.current else ""
        return f"[{t:7.1f} s] " + " | ".join(w.status_line() for w in self.workers) + step

    def request_stop(self) -> None:
        self.stop_event.set()

    # ------------------------------------------------------------------
    def write_meta(self, final: bool) -> None:
        a = self.args
        meta: dict[str, Any] = {
            "session_id": self.session_id,
            "subject_id": a.subject_id,
            "consent_confirmed": bool(a.consent_ok),
            "complete": final,
            "created_utc": datetime.fromtimestamp(self.clock.t0_unix_ns / 1e9, timezone.utc).isoformat(),
            "clock": {
                "type": "time.perf_counter_ns, secondes depuis le début de session (colonne t_s)",
                "t0_unix_ms": self.clock.t0_unix_ns / 1e6,
            },
            "duration_s": None if self.t_end_s is None else round(self.t_end_s, 6),
            "platform": platform.platform(),
            "versions": _versions(),
            "command_line": sys.argv,
            "devices": {w.stream: w.summary() for w in self.workers},
            "markers": self.markers.count,
            "protocol": self.protocol,
        }
        tmp = self.dir / "meta.json.tmp"
        tmp.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.dir / "meta.json")

    def run(self) -> None:
        a = self.args
        print(f"=== Session {self.session_id} ===\nDossier : {self.dir}")
        if not a.consent_ok:
            print("ATTENTION : consentement non confirmé (--consent-ok). La session est marquée comme telle.")
        simulated = [w.stream for w in self.workers if w.simulated]
        if simulated:
            print(f"ATTENTION : flux SIMULÉS : {', '.join(simulated)}")
        self.write_meta(final=False)
        self.markers.add("session", "session", "start")
        for w in self.workers:
            w.start()
        if self.protocol:
            self.runner = ProtocolRunner(self.protocol, self.markers, self.stop_event)
            self.runner.start()
        print(HELP)
        threading.Thread(target=console_loop, name="console", daemon=True,
                         args=(self.markers, self.runner, self.stop_event, self.status, self.request_stop)).start()

        last_status = time.monotonic()
        try:
            while not self.stop_event.is_set():
                time.sleep(0.2)
                for w in self.workers:
                    if w.status == "erreur" and w.stream not in self._reported_errors:
                        self._reported_errors.add(w.stream)
                        self.markers.add("session", "note", f"{w.stream}_erreur", note=w.error or "")
                        print(f"\n!!! {w.stream} en erreur : {w.error}\n!!! La session continue sans ce capteur. "
                              "Arrêtez (q) si ce capteur est indispensable.")
                self._check_silence()
                if a.duration and self.clock.now_s() >= a.duration:
                    print("\nDurée atteinte.")
                    break
                if time.monotonic() - last_status >= a.status_every:
                    print(self.status(), flush=True)
                    last_status = time.monotonic()
        except KeyboardInterrupt:
            print("\nCtrl+C reçu.")
        finally:
            self.stop()

    def _check_silence(self) -> None:
        """Alerte une fois quand un capteur en marche n'envoie plus rien (ports radar inversés, bracelet muet...)."""
        now = self.clock.now_s()
        for w in self.workers:
            if w.status not in ("acquisition", "simulation") or not w.is_alive():
                self._since.pop(w.stream, None)  # configuration, recherche, reconnexion... : pas d'alerte
                continue
            ref = max(w.last_t_s or 0.0, self._since.setdefault(w.stream, now))  # silence compté dès l'acquisition
            silent = now - ref > self.args.silence_s
            if silent and w.stream not in self._silent:
                self._silent.add(w.stream)
                self.markers.add("session", "note", f"{w.stream}_silence",
                                 note=f"aucune donnée depuis {self.args.silence_s:g} s")
                print(f"\n!!! {w.stream} : aucune donnée depuis {self.args.silence_s:g} s "
                      "(câble, ports radar inversés, appareil éteint ?)")
            elif not silent:
                self._silent.discard(w.stream)

    def stop(self) -> None:
        print("=== Arrêt : fermeture des fichiers... ===")
        # fin de session = moment de l'arrêt, pas après la fermeture des fichiers (qui peut prendre des secondes)
        self.t_end_s = self.clock.now_s()
        self.stop_event.set()
        if self.runner:
            self.runner.join(timeout=2.0)
        hung = []
        for w in self.workers:
            w.join(timeout=20.0)
            if w.is_alive():
                hung.append(w.stream)
                print(f"!!! {w.stream} ne s'est pas arrêté à temps : ses fichiers peuvent être incomplets.")
        self.markers.add("session", "session", "end", t_s=self.t_end_s)
        self.markers.close()
        self.write_meta(final=not hung)   # complete = false si un capteur n'a pas pu fermer ses fichiers
        print(self.status())
        print(f"=== Session enregistrée : {self.dir} ===")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Collecte multimodale caméra + radar + bracelet BLE.")
    p.add_argument("--out-dir", default="dataset_projet", help="dossier racine des sessions")
    p.add_argument("--subject-id", default="P00", help="identifiant pseudonymisé du participant (pas de nom)")
    p.add_argument("--consent-ok", action="store_true", help="confirme que le consentement a été recueilli")
    p.add_argument("--protocol", type=Path, help="fichier JSON du protocole (étapes et durées)")
    p.add_argument("--duration", type=float, default=None, help="arrêt automatique après N secondes")
    p.add_argument("--simulate", default="", help="capteurs simulés : camera,radar,bracelet ou all")
    p.add_argument("--disable", default="", help="capteurs désactivés : camera,radar,bracelet")
    p.add_argument("--status-every", type=float, default=10.0, help="affichage de l'état toutes les N s")
    p.add_argument("--silence-s", type=float, default=5.0, help="alerte si un capteur n'envoie rien depuis N secondes")
    p.add_argument("--list-ports", action="store_true", help="liste les ports série et sonde le port de commandes")
    g = p.add_argument_group("caméra")
    g.add_argument("--cam-index", type=int, default=0)
    g.add_argument("--cam-fps", type=float, default=30.0)
    g.add_argument("--cam-width", type=int)
    g.add_argument("--cam-height", type=int)
    g = p.add_argument_group("radar")
    g.add_argument("--radar-cli", help="port de commandes (115 200 bauds), ex. COM3")
    g.add_argument("--radar-data", help="port de données (921 600 bauds), ex. COM4")
    g.add_argument("--radar-cfg", help="fichier .cfg de TI envoyé au démarrage")
    g = p.add_argument_group("bracelet")
    g.add_argument("--ble-name", help="nom BLE du bracelet")
    g.add_argument("--ble-addr", help="adresse MAC (Windows, Linux) ou UUID (macOS)")
    g.add_argument("--ble-uuid", help="UUID de la caractéristique à notifications")
    g.add_argument("--ble-format", default="v1", choices=["v1", "legacy7f"], help="format des paquets")
    args = p.parse_args(argv)

    def split(v: str) -> list[str]:
        items = [x.strip() for x in v.split(",") if x.strip()]
        bad = [x for x in items if x not in DEVICES + ("all",)]
        if bad:
            p.error(f"capteur inconnu : {', '.join(bad)}")
        return items

    args.simulate = split(args.simulate)
    args.disable = split(args.disable)
    return args


def list_ports() -> None:
    from acq.radar import list_serial_ports, probe_cli_port
    ports = list_serial_ports()
    if not ports:
        print("Aucun port série détecté.")
        return
    for dev, desc in ports:
        opened = True
        try:
            reply = probe_cli_port(dev)
        except Exception as exc:  # noqa: BLE001
            reply, opened = f"(non ouvert : {exc})", False
        texty = opened and bool(reply) and sum(c.isprintable() or c in "\r\n" for c in reply) / len(reply) > 0.9
        verdict = "-> répond en texte : port de COMMANDES probable" if texty else ""
        print(f"{dev:12} {desc}\n             réponse à « version » : {reply[:120]!r} {verdict}")


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.list_ports:
        list_ports()
        return
    Session(args).run()


if __name__ == "__main__":
    main()
    # Tous les fichiers sont fermés. Le fil clavier peut encore attendre dans input() : sans cette sortie
    # directe, Python affiche « Fatal Python error » à la fermeture après un arrêt par --duration.
    sys.stdout.flush()
    os._exit(0)
