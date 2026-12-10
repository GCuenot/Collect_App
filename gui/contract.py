"""Contrat entre l'interface graphique et le code d'acquisition.

L'interface ne connaît QUE ce fichier. Elle ne sait rien des capteurs, des
ports série, du Bluetooth ni des formats de fichiers : elle affiche ce que le
backend lui décrit et lui transmet les actions de l'opérateur.

Pour brancher un autre code d'acquisition (par exemple celui du groupe
synchronisation), il suffit d'écrire une classe qui hérite de `Backend` et
implémente ses méthodes. Aucune ligne de l'interface n'a à changer.

Règles :
- aucune méthode ne doit bloquer plus de quelques millisecondes : l'interface
  les appelle depuis son fil principal, 10 à 30 fois par seconde ;
- le backend ne doit pas importer Qt ;
- les erreurs de configuration remontent en ValueError avec un message lisible.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

# ----------------------------------------------------------------------------
# Description des capteurs et de leurs réglages (pour construire le formulaire)
# ----------------------------------------------------------------------------
FieldKind = Literal["text", "int", "float", "choice", "port", "file"]


@dataclass
class FieldSpec:
    """Un réglage d'un capteur, affiché dans le formulaire de préparation."""
    key: str
    label: str
    kind: FieldKind = "text"
    default: Any = None
    choices: list[str] = field(default_factory=list)   # pour kind = "choice"
    placeholder: str = ""
    file_filter: str = ""                               # pour kind = "file", ex. "Config TI (*.cfg)"
    help: str = ""


@dataclass
class DeviceSpec:
    id: str                     # identifiant interne, ex. "radar"
    label: str                  # nom affiché, ex. "Radar IWR6843"
    description: str = ""
    fields: list[FieldSpec] = field(default_factory=list)
    can_simulate: bool = True


# ----------------------------------------------------------------------------
# Vues en direct (ce que l'interface sait dessiner)
# ----------------------------------------------------------------------------
ViewKind = Literal["timeseries", "points2d", "image"]


@dataclass
class ViewSpec:
    id: str
    kind: ViewKind
    title: str
    device: str                 # capteur d'origine (sert à la couleur)
    channels: list[str] = field(default_factory=list)  # timeseries : noms des courbes
    unit: str = ""
    window_s: float = 10.0      # timeseries : largeur de la fenêtre affichée
    x_range: tuple[float, float] | None = None          # points2d : bornes fixes
    y_range: tuple[float, float] | None = None
    x_label: str = ""
    y_label: str = ""


@dataclass
class TimeSeries:
    t: np.ndarray               # secondes, forme (n,)
    values: np.ndarray          # forme (n, len(channels))


@dataclass
class Points2D:
    x: np.ndarray
    y: np.ndarray
    value: np.ndarray | None = None   # couleur des points (ex. vitesse), optionnel
    age: np.ndarray | None = None     # 0 = trame la plus récente ; sert à estomper les anciennes


@dataclass
class Image:
    rgb: np.ndarray             # uint8, forme (h, w, 3), en RVB


ViewData = TimeSeries | Points2D | Image | None


# ----------------------------------------------------------------------------
# Session
# ----------------------------------------------------------------------------
@dataclass
class DeviceConfig:
    enabled: bool = True
    simulate: bool = False
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class SessionConfig:
    subject_id: str
    consent_ok: bool
    out_dir: str
    protocol_path: str | None = None
    devices: dict[str, DeviceConfig] = field(default_factory=dict)


@dataclass
class ProtocolStep:
    label: str
    duration_s: float | None    # None = étape manuelle
    instruction: str = ""
    kind: str = "segment"


@dataclass
class ProtocolInfo:
    name: str
    steps: list[ProtocolStep]
    labels: dict[str, list[str]] = field(default_factory=dict)  # ex. {"movement": [...], "event": [...]}

    @property
    def total_s(self) -> float:
        return sum(s.duration_s or 0.0 for s in self.steps)


DeviceState = Literal["off", "starting", "ok", "simulated", "warning", "error", "stopped"]


@dataclass
class DeviceStatus:
    id: str
    label: str
    state: DeviceState
    detail: str = ""            # ligne courte : « 29,8 Hz · 0 perte »
    rate_hz: float | None = None
    error: str | None = None


@dataclass
class StepStatus:
    index: int                  # à partir de 1
    total: int
    label: str
    instruction: str
    duration_s: float | None
    elapsed_s: float
    next_label: str | None = None


@dataclass
class Snapshot:
    running: bool
    t_s: float = 0.0
    session_id: str | None = None
    session_dir: str | None = None
    devices: list[DeviceStatus] = field(default_factory=list)
    step: StepStatus | None = None
    protocol_done: bool = False
    open_segments: list[str] = field(default_factory=list)


@dataclass
class Message:
    t_s: float
    level: Literal["info", "marker", "warning", "error"]
    text: str


@dataclass
class SessionSummary:
    session_id: str
    session_dir: str
    duration_s: float
    devices: list[DeviceStatus]
    markers: int
    warnings: list[str] = field(default_factory=list)


MarkerKind = Literal["sync", "event", "begin", "end", "note"]


class Backend(ABC):
    """Ce que l'interface attend d'un code d'acquisition."""

    name: str = "backend"

    # --- avant la session -------------------------------------------------
    @abstractmethod
    def device_specs(self) -> list[DeviceSpec]: ...

    @abstractmethod
    def view_specs(self) -> list[ViewSpec]: ...

    @abstractmethod
    def load_protocol(self, path: str) -> ProtocolInfo:
        """Lit et vérifie un protocole ; ValueError si invalide."""

    def default_labels(self) -> dict[str, list[str]]:
        return {"movement": ["marcher", "courir", "debout", "escaliers"],
                "event": ["desequilibre", "chute_simulee"]}

    def serial_ports(self) -> list[tuple[str, str]]:
        """Ports série disponibles (périphérique, description). Facultatif."""
        return []

    def validate_subject_id(self, subject_id: str) -> str | None:
        """Renvoie un message d'erreur, ou None si l'identifiant convient."""
        return None

    # --- pendant la session -----------------------------------------------
    @abstractmethod
    def start(self, config: SessionConfig) -> None: ...

    @abstractmethod
    def stop(self) -> SessionSummary: ...

    @abstractmethod
    def snapshot(self) -> Snapshot: ...

    @abstractmethod
    def view_data(self, view_id: str) -> ViewData: ...

    @abstractmethod
    def take_messages(self) -> list[Message]:
        """Messages apparus depuis le dernier appel (vide la file)."""

    @abstractmethod
    def add_marker(self, kind: MarkerKind, label: str = "", note: str = "") -> None: ...

    @abstractmethod
    def cancel_last_marker(self) -> None: ...

    @abstractmethod
    def next_step(self) -> None: ...

    # --- après la session ---------------------------------------------------
    def export(self, session_dir: str) -> dict[str, Any]:
        """Lance l'étiquetage et les exports. Facultatif."""
        raise NotImplementedError("export non disponible avec ce backend")
