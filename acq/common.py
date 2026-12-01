"""Briques communes : horloge de session, écriture CSV, classe de base des capteurs."""
from __future__ import annotations

import csv
import threading
import time
from pathlib import Path
from typing import Any, Callable


class SessionClock:
    """Horloge unique de la session.

    On utilise time.perf_counter_ns(), qui est monotone : elle ne recule jamais.
    time.time() est l'horloge murale ; Windows peut la recaler (synchronisation
    NTP) en pleine session, ce qui créerait des sauts dans les horodatages.

    Tous les flux sont horodatés en secondes depuis le début de la session
    (colonne t_s). L'heure murale du début est gardée dans meta.json pour
    pouvoir reconvertir si besoin.
    """

    def __init__(self) -> None:
        self.t0_ns = time.perf_counter_ns()
        self.t0_unix_ns = time.time_ns()

    def now_s(self) -> float:
        return (time.perf_counter_ns() - self.t0_ns) / 1e9

    def to_unix_ms(self, t_s: float) -> float:
        return self.t0_unix_ns / 1e6 + t_s * 1000.0


class CsvSink:
    """Écrit un CSV ligne par ligne, protégé par un verrou, vidé sur disque chaque seconde.

    Le vidage régulier limite la perte à environ une seconde en cas de plantage.
    """

    def __init__(self, path: Path, header: list[str], flush_every_s: float = 1.0) -> None:
        self.path = path
        self.flush_every_s = flush_every_s
        self._f = open(path, "w", newline="", encoding="utf-8")
        self._w = csv.writer(self._f)
        self._w.writerow(header)
        self._lock = threading.Lock()
        self._last_flush = time.monotonic()
        self.rows = 0

    def write(self, row: list[Any]) -> None:
        with self._lock:
            if self._f.closed:
                return
            self._w.writerow(row)
            self.rows += 1
            now = time.monotonic()
            if now - self._last_flush >= self.flush_every_s:
                self._f.flush()
                self._last_flush = now

    def close(self) -> None:
        with self._lock:
            if not self._f.closed:
                self._f.flush()
                self._f.close()


def fmt_t(t_s: float) -> str:
    """Horodatage en secondes, à la microseconde."""
    return f"{t_s:.6f}"


class BaseWorker:
    """Un capteur = un fil d'exécution qui lit l'appareil et écrit ses fichiers.

    Deux modes, choisis explicitement au lancement :
    - réel : si l'appareil est absent, le capteur passe en état « erreur »
      et la session le signale ; il ne bascule JAMAIS seul en simulation ;
    - simulation : données synthétiques, marquées comme telles dans meta.json.

    Les écouteurs (listeners) reçoivent chaque échantillon : c'est le point
    d'accroche prévu pour l'interface graphique (courbes en direct).
    """

    stream = "base"

    def __init__(self, session_dir: Path, clock: SessionClock, stop_event: threading.Event,
                 simulate: bool = False) -> None:
        self.session_dir = session_dir
        self.clock = clock
        self.stop_event = stop_event
        self.simulated = simulate
        self.status = "init"
        self.error: str | None = None
        self.count = 0
        self.last_t_s: float | None = None
        self.extra: dict[str, Any] = {}
        self.listeners: list[Callable[[str, float, Any], None]] = []
        self._thread: threading.Thread | None = None

    # --- cycle de vie -----------------------------------------------------
    def start(self) -> None:
        # Fil non « daemon » : on attend sa fin pour fermer proprement les fichiers
        # (une vidéo MP4 non refermée est illisible).
        self._thread = threading.Thread(target=self._run_wrapper, name=self.stream, daemon=False)
        self._thread.start()

    def _run_wrapper(self) -> None:
        self.status = "simulation" if self.simulated else "demarrage"
        try:
            if self.simulated:
                self.run_simulated()
            else:
                self.run()
            if self.status != "erreur":
                self.status = "arrete"
        except Exception as exc:  # noqa: BLE001 - on veut tout remonter à l'opérateur
            self.status = "erreur"
            self.error = f"{type(exc).__name__}: {exc}"
            print(f"\n[{self.stream}] ERREUR : {self.error}", flush=True)
        finally:
            try:
                self.close()
            except Exception as exc:  # noqa: BLE001
                print(f"\n[{self.stream}] Erreur à la fermeture : {exc}", flush=True)

    def join(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # --- à implémenter ----------------------------------------------------
    def run(self) -> None:
        raise NotImplementedError

    def run_simulated(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        """Ferme les fichiers ; appelé dans tous les cas en fin de fil."""

    # --- utilitaires ------------------------------------------------------
    def emit(self, t_s: float, values: Any) -> None:
        self.count += 1
        self.last_t_s = t_s
        for cb in list(self.listeners):
            try:
                cb(self.stream, t_s, values)
            except Exception:  # noqa: BLE001 - un écouteur ne doit pas bloquer l'acquisition
                pass

    def bump(self, key: str, n: int = 1) -> None:
        self.extra[key] = self.extra.get(key, 0) + n

    def summary(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "simulated": self.simulated,
            "count": self.count,
            "last_t_s": None if self.last_t_s is None else round(self.last_t_s, 6),
            "error": self.error,
            **self.extra,
        }

    def status_line(self) -> str:
        flag = " (SIMULÉ)" if self.simulated else ""
        return f"{self.stream}: {self.status}{flag}, {self.count}"
