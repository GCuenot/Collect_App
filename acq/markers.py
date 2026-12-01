"""Marqueurs de l'opérateur et déroulé du protocole d'acquisition.

Tout marqueur est écrit dans markers.csv sur l'horloge de session :
- le protocole pose automatiquement un « begin » et un « end » par étape :
  ce sont les bornes d'étiquetage de premier niveau ;
- l'opérateur ajoute au clavier le geste de synchronisation, les événements
  ponctuels (chute simulée, déséquilibre) et des segments libres ;
- un marqueur erroné ne s'efface pas : on pose un marqueur « cancel » qui
  le désigne, ce qui garde la trace de ce qui s'est passé.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .common import CsvSink, SessionClock, fmt_t

MARKER_HEADER = ["t_s", "marker_id", "source", "kind", "label", "ref_id", "note"]
KINDS = {"begin", "end", "event", "sync", "cancel", "note", "session"}
STEP_KINDS = {"segment", "sync", "pause"}


class MarkerLog:
    def __init__(self, path: Path, clock: SessionClock) -> None:
        self.clock = clock
        self._sink = CsvSink(path, MARKER_HEADER, flush_every_s=0.0)  # vidé à chaque marqueur
        self._lock = threading.Lock()
        self._next_id = 1
        self._last_operator_id: int | None = None
        self.count = 0

    def add(self, source: str, kind: str, label: str = "", ref_id: int | str = "",
            note: str = "", t_s: float | None = None) -> int:
        if kind not in KINDS:
            raise ValueError(f"type de marqueur inconnu : {kind}")
        with self._lock:
            mid = self._next_id
            self._next_id += 1
            t = self.clock.now_s() if t_s is None else t_s
            self._sink.write([fmt_t(t), mid, source, kind, label, ref_id, note])
            if source == "operator" and kind != "cancel":
                self._last_operator_id = mid
            self.count += 1
            return mid

    def cancel_last_operator(self) -> int | None:
        with self._lock:
            target = self._last_operator_id
            self._last_operator_id = None
        if target is None:
            return None
        self.add("operator", "cancel", ref_id=target, note="annulation")
        return target

    def close(self) -> None:
        self._sink.close()


def load_protocol(path: Path) -> dict[str, Any]:
    """Charge et vérifie un protocole JSON (voir protocole_exemple.json)."""
    proto = json.loads(Path(path).read_text(encoding="utf-8"))
    steps = proto.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("le protocole doit contenir une liste « steps » non vide")
    for i, step in enumerate(steps, 1):
        if not step.get("label"):
            raise ValueError(f"étape {i} : « label » manquant")
        kind = step.setdefault("kind", "segment")
        if kind not in STEP_KINDS:
            raise ValueError(f"étape {i} : kind doit valoir {sorted(STEP_KINDS)}")
        dur = step.get("duration_s")
        if dur is not None and (not isinstance(dur, (int, float)) or dur <= 0):
            raise ValueError(f"étape {i} : duration_s doit être un nombre positif ou null")
        step.setdefault("instruction", "")
    return proto


class ProtocolRunner(threading.Thread):
    """Déroule les étapes : annonce, compte à rebours, marqueurs begin/end."""

    def __init__(self, protocol: dict[str, Any], markers: MarkerLog, stop_event: threading.Event,
                 out: Callable[[str], None] = print) -> None:
        super().__init__(name="protocol", daemon=True)
        self.protocol = protocol
        self.markers = markers
        self.stop_event = stop_event
        self.out = out
        self.next_step = threading.Event()
        self.current: str | None = None
        self.done = False

    def run(self) -> None:
        steps = self.protocol["steps"]
        for i, step in enumerate(steps, 1):
            if self.stop_event.is_set():
                break
            label, dur = step["label"], step.get("duration_s")
            self.current = label
            how = f"{dur:g} s" if dur else "manuel : tapez n puis Entrée pour passer à la suite"
            self.out(f"\n>>> Étape {i}/{len(steps)} : {label} ({how})\n    {step['instruction']}")
            self.next_step.clear()
            begin_id = self.markers.add("protocol", "begin", label, note=f"etape {i} ({step['kind']})")
            if dur:
                warned = dur <= 10
                deadline = time.monotonic() + float(dur)
                while not self.stop_event.is_set() and not self.next_step.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    if not warned and remaining <= 10:
                        self.out(f"    ... fin de « {label} » dans 10 s")
                        warned = True
                    self.next_step.wait(timeout=min(0.2, remaining))
            else:
                while not self.stop_event.is_set() and not self.next_step.is_set():
                    self.next_step.wait(timeout=0.2)
            self.markers.add("protocol", "end", label, ref_id=begin_id)
        self.current = None
        self.done = True
        if not self.stop_event.is_set():
            self.out("\n>>> Protocole terminé. Tapez q puis Entrée (ou Ctrl+C) pour arrêter l'enregistrement.")


HELP = """Commandes (taper puis Entrée) :
  s             geste de synchronisation (au moment du geste)
  e <label>     événement ponctuel, ex. : e desequilibre
  b <label>     début d'un segment libre      f <label>   fin de ce segment
  m <texte>     note libre
  n             étape suivante du protocole
  u             annuler le dernier marqueur opérateur
  st            état des capteurs
  q             arrêter la session
  h             aide"""


def handle_command(line: str, markers: MarkerLog, runner: ProtocolRunner | None,
                   status: Callable[[], str], request_stop: Callable[[], None],
                   out: Callable[[str], None] = print) -> None:
    """Interprète une commande clavier. Séparée de la boucle pour être testable."""
    line = line.strip()
    if not line:
        return
    cmd, _, arg = line.partition(" ")
    cmd, arg = cmd.lower(), arg.strip()
    if cmd == "s":
        mid = markers.add("operator", "sync", "sync")
        out(f"    [marqueur {mid}] synchronisation")
    elif cmd == "e" and arg:
        mid = markers.add("operator", "event", arg)
        out(f"    [marqueur {mid}] événement « {arg} »")
    elif cmd == "b" and arg:
        mid = markers.add("operator", "begin", arg)
        out(f"    [marqueur {mid}] début « {arg} »")
    elif cmd == "f" and arg:
        mid = markers.add("operator", "end", arg)
        out(f"    [marqueur {mid}] fin « {arg} »")
    elif cmd == "m" and arg:
        mid = markers.add("operator", "note", "", note=arg)
        out(f"    [marqueur {mid}] note")
    elif cmd == "n":
        if runner and runner.is_alive():
            runner.next_step.set()
        else:
            out("    aucun protocole en cours")
    elif cmd == "u":
        target = markers.cancel_last_operator()
        out("    rien à annuler" if target is None else f"    marqueur {target} annulé")
    elif cmd == "st":
        out(status())
    elif cmd == "q":
        request_stop()
    elif cmd in ("h", "?", "help", "aide"):
        out(HELP)
    else:
        out("    commande inconnue (h pour l'aide)")


def console_loop(markers: MarkerLog, runner: ProtocolRunner | None, stop_event: threading.Event,
                 status: Callable[[], str], request_stop: Callable[[], None]) -> None:
    """Lit le clavier jusqu'à l'arrêt. Tourne dans un fil « daemon » (input() est bloquant)."""
    while not stop_event.is_set():
        try:
            line = input()
        except (EOFError, OSError):
            return  # pas de clavier (lancement automatisé) : la session continue
        if stop_event.is_set():
            return
        try:
            handle_command(line, markers, runner, status, request_stop)
        except Exception as exc:  # noqa: BLE001
            print(f"    erreur : {exc}")
