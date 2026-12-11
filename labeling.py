"""Cœur de l'étiquetage (sans interface) : charger les étiquettes d'une session, les modifier
avec annuler/rétablir, les vérifier, les enregistrer, et lire les données des capteurs.

Les étiquettes modifiées sont enregistrées dans `annotations.json` (temps de session) avec
`"replace_markers": true` : l'export les utilise alors à la place de celles déduites de
`markers.csv`, ce qui permet de supprimer ou de déplacer un segment posé par le protocole.
"""
from __future__ import annotations

import copy
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from export_session import (_replaces_markers, fit_device_clock, load_manual_annotations, load_meta, markers_to_labels,
                            read_csv)

MIN_SEGMENT_S = 0.3
DEFAULT_CLASSES = ["debout", "marcher", "courir", "assis", "chute_simulee", "desequilibre"]


class LabelDoc:
    """Segments {start_s, end_s, label} et événements {t_s, label}, avec historique."""

    def __init__(self, segments: list[dict], events: list[dict], other: list[dict] | None = None,
                 duration_s: float = 0.0) -> None:
        self.segments = sorted(({"start_s": float(s["start_s"]), "end_s": float(s["end_s"]),
                                 "label": str(s["label"])} for s in segments), key=lambda s: s["start_s"])
        self.events = sorted(({"t_s": float(e["t_s"]), "label": str(e["label"])} for e in events),
                             key=lambda e: e["t_s"])
        self.other = other or []          # segments d'autres colonnes (event, person_id), conservés tels quels
        self.duration_s = duration_s
        self.dirty = False
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []

    # --- historique -----------------------------------------------------------
    def _snap(self) -> tuple:
        return copy.deepcopy(self.segments), copy.deepcopy(self.events)

    def _commit(self, before: tuple) -> None:
        self.segments.sort(key=lambda s: s["start_s"])
        self.events.sort(key=lambda e: e["t_s"])
        self._undo.append(before)
        del self._undo[:-200]
        self._redo.clear()
        self.dirty = True

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snap())
        self.segments, self.events = self._undo.pop()
        self.dirty = True
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snap())
        self.segments, self.events = self._redo.pop()
        self.dirty = True
        return True

    # --- segments ---------------------------------------------------------------
    def add_segment(self, start: float, end: float, label: str) -> None:
        start, end = sorted((float(start), float(end)))
        if end - start < 1e-3:
            raise ValueError("segment vide")
        b = self._snap()
        self.segments.append({"start_s": start, "end_s": end, "label": label})
        self._commit(b)

    def set_segment(self, i: int, start: float | None = None, end: float | None = None,
                    label: str | None = None) -> None:
        s = self.segments[i]
        new = (s["start_s"] if start is None else float(start), s["end_s"] if end is None else float(end),
               s["label"] if label is None else label)
        if new == (s["start_s"], s["end_s"], s["label"]):
            return   # un clic sur un bloc sans le déplacer ne doit pas compter comme une modification
        b = self._snap()
        if start is not None:
            s["start_s"] = float(start)
        if end is not None:
            s["end_s"] = float(end)
        if label is not None:
            s["label"] = label
        if s["end_s"] < s["start_s"]:
            s["start_s"], s["end_s"] = s["end_s"], s["start_s"]
        self._commit(b)

    def split_segment(self, i: int, t: float) -> None:
        s = self.segments[i]
        if not s["start_s"] + 0.05 < t < s["end_s"] - 0.05:
            raise ValueError("le point de coupe doit être à l'intérieur du segment")
        b = self._snap()
        self.segments.append({"start_s": float(t), "end_s": s["end_s"], "label": s["label"]})
        s["end_s"] = float(t)
        self._commit(b)

    def delete_segment(self, i: int) -> None:
        b = self._snap()
        del self.segments[i]
        self._commit(b)

    def segment_at(self, t: float) -> int | None:
        """Le segment qui contient t (le dernier commencé s'ils se chevauchent)."""
        hit = [i for i, s in enumerate(self.segments) if s["start_s"] <= t <= s["end_s"]]
        return hit[-1] if hit else None

    # --- événements ---------------------------------------------------------------
    def add_event(self, t: float, label: str) -> None:
        b = self._snap()
        self.events.append({"t_s": float(t), "label": label})
        self._commit(b)

    def set_event(self, i: int, t: float | None = None, label: str | None = None) -> None:
        b = self._snap()
        if t is not None:
            self.events[i]["t_s"] = float(t)
        if label is not None:
            self.events[i]["label"] = label
        self._commit(b)

    def delete_event(self, i: int) -> None:
        b = self._snap()
        del self.events[i]
        self._commit(b)

    def event_near(self, t: float, tol_s: float = 0.5) -> int | None:
        if not self.events:
            return None
        i = int(np.argmin([abs(e["t_s"] - t) for e in self.events]))
        return i if abs(self.events[i]["t_s"] - t) <= tol_s else None

    # --- classes et contrôles -----------------------------------------------------
    def labels(self, extra: list[str] = ()) -> list[str]:
        seen: list[str] = []
        for lab in [*extra, *(s["label"] for s in self.segments), *(e["label"] for e in self.events)]:
            if lab and lab not in seen:
                seen.append(lab)
        return seen

    def check(self) -> list[str]:
        out: list[str] = []
        segs = self.segments
        widest = None   # le segment qui s'étend le plus loin parmi ceux déjà vus
        for b in segs:
            a = widest
            if a is not None and a["end_s"] > b["start_s"] + 1e-6:
                out.append(f"« {a['label']} » ({a['start_s']:.1f}-{a['end_s']:.1f} s) chevauche "
                           f"« {b['label']} » ({b['start_s']:.1f}-{b['end_s']:.1f} s) : le plus récent l'emporte")
            if widest is None or b["end_s"] > widest["end_s"]:
                widest = b
        for s in segs:
            if s["end_s"] - s["start_s"] < MIN_SEGMENT_S:
                out.append(f"« {s['label']} » à {s['start_s']:.1f} s dure moins de {MIN_SEGMENT_S:g} s")
            if self.duration_s and (s["start_s"] < 0 or s["end_s"] > self.duration_s + 1):
                out.append(f"« {s['label']} » dépasse la session ({self.duration_s:.1f} s)")
        for e in self.events:
            if self.duration_s and not 0 <= e["t_s"] <= self.duration_s + 1:
                out.append(f"événement « {e['label']} » à {e['t_s']:.1f} s hors de la session")
        return out

    def durations(self) -> dict[str, float]:
        """Temps étiqueté par classe, en secondes, tel que l'export l'appliquera (chevauchements résolus)."""
        out: dict[str, float] = {}
        for s in flatten(self.segments):
            out[s["label"]] = out.get(s["label"], 0.0) + s["end_s"] - s["start_s"]
        return out

    def boundaries(self) -> list[float]:
        """Débuts et fins de segments et instants d'événements, triés : pour sauter de l'un à l'autre."""
        ts = {round(x, 3) for s in self.segments for x in (s["start_s"], s["end_s"])}
        ts |= {round(e["t_s"], 3) for e in self.events}
        return sorted(ts)

    # --- enregistrement ---------------------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        segs = [{"start_s": round(s["start_s"], 3), "end_s": round(s["end_s"], 3), "movement": s["label"]}
                for s in self.segments]
        segs += [{"start_s": round(o["start_s"], 3), "end_s": round(o["end_s"], 3), o["column"]: o["label"]}
                 for o in self.other]
        evs = [{"t_s": round(e["t_s"], 3), "label": e["label"]} for e in self.events]
        return {"time_ref": "session", "replace_markers": True, "segments": segs, "events": evs}

    def save(self, session_dir: Path) -> Path:
        path = Path(session_dir) / "annotations.json"
        if path.exists() and not path.with_suffix(".json.bak").exists():
            shutil.copy2(path, path.with_suffix(".json.bak"))   # garde la version d'origine
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.to_json(), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        self.dirty = False
        return path


def _rank(seg: dict) -> int:
    """Même priorité que label_times à l'export : protocole < opérateur < manuel."""
    src = seg.get("source", "")
    return 2 if src == "manuel" else 1 if src.startswith("operateur") else 0


def flatten(segments: list[dict]) -> list[dict]:
    """Applique les segments dans l'ordre de priorité de l'export (le suivant recouvre le précédent)
    et rend une liste sans chevauchement qui donne exactement les mêmes étiquettes."""
    out: list[dict] = []
    for s in sorted(segments, key=lambda s: (_rank(s), s["start_s"])):
        a, b = s["start_s"], s["end_s"]
        kept: list[dict] = []
        for o in out:
            if o["end_s"] <= a or o["start_s"] >= b:
                kept.append(o)
                continue
            if o["start_s"] < a:
                kept.append({**o, "end_s": a})
            if o["end_s"] > b:
                kept.append({**o, "start_s": b})
        kept.append(dict(s))
        out = [o for o in kept if o["end_s"] - o["start_s"] > 1e-6]
    return sorted(out, key=lambda s: s["start_s"])


def replaces_markers(session_dir: Path) -> bool:
    return _replaces_markers(Path(session_dir) / "annotations.json")


def load_doc(session_dir: Path) -> tuple[LabelDoc, list[str]]:
    """Étiquettes de départ : annotations.json s'il remplace les marqueurs, sinon marqueurs + annotations."""
    session_dir = Path(session_dir)
    meta = load_meta(session_dir)
    warns: list[str] = []
    cam = read_csv(session_dir / "camera_timestamps.csv")
    video_t0 = float(cam["t_s"].iloc[0]) if cam is not None and len(cam) else None
    segments: list[dict] = []
    events: list[dict] = []
    if not replaces_markers(session_dir):
        markers = read_csv(session_dir / "markers.csv")
        if markers is not None:
            segments, events, _, warns = markers_to_labels(markers, meta.get("duration_s"))
    man_s, man_e = load_manual_annotations(session_dir / "annotations.json", meta, video_t0)
    segments += man_s
    events += man_e
    main = [s for s in segments if s.get("column", "movement") == "movement"]
    other = [s for s in segments if s.get("column", "movement") != "movement"]
    if not replaces_markers(session_dir):
        # marqueurs et annotations ont des priorités différentes ; une fois enregistrés, tout devient « manuel » :
        # on résout donc les chevauchements maintenant pour que l'export donne les mêmes étiquettes qu'avant.
        main = flatten(main)
    return LabelDoc(main, events, other, float(meta.get("duration_s") or 0.0)), warns


# ----------------------------------------------------------------------------
# Données des capteurs, pour la relecture
# ----------------------------------------------------------------------------
@dataclass
class SessionData:
    session_dir: Path
    meta: dict
    duration_s: float
    imu_t: np.ndarray = field(default_factory=lambda: np.empty(0))
    imu: dict[str, np.ndarray] = field(default_factory=dict)       # canal -> valeurs
    radar_t: np.ndarray = field(default_factory=lambda: np.empty(0))
    radar_xyv: np.ndarray = field(default_factory=lambda: np.empty((0, 3)))
    cam_t: np.ndarray = field(default_factory=lambda: np.empty(0))
    cam_frame: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=int))
    video: Path | None = None
    _cap: Any = None
    _pos: int = -1            # index de la prochaine image que read() rendra
    _last: tuple = (-1, None)  # (index, image) de la dernière image lue

    def radar_at(self, t: float, window_s: float = 0.3) -> np.ndarray:
        """Points radar vus dans les `window_s` secondes qui précèdent t : tableau n×3 (x, y, vitesse)."""
        if len(self.radar_t) == 0:
            return np.empty((0, 3))
        lo, hi = np.searchsorted(self.radar_t, [t - window_s, t], side="right")
        return self.radar_xyv[lo:hi]

    def frame_at(self, t: float):
        """Image BGR de la vidéo la plus proche de t, ou None."""
        if self.video is None or len(self.cam_t) == 0:
            return None
        import cv2
        if self._cap is None:
            self._cap = cv2.VideoCapture(str(self.video))
        i = int(np.clip(np.searchsorted(self.cam_t, t), 0, len(self.cam_t) - 1))
        if i > 0 and abs(self.cam_t[i - 1] - t) < abs(self.cam_t[i] - t):
            i -= 1
        target = int(self.cam_frame[i])
        if target == self._last[0]:
            return self._last[1]
        if target != self._pos:   # un saut : se repositionner (lent) ; en lecture continue on lit à la suite
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, target)
        ok, frame = self._cap.read()
        self._pos = target + 1 if ok else -1
        self._last = (target, frame) if ok else (-1, None)
        return frame if ok else None

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None
        self._pos, self._last = -1, (-1, None)


def load_data(session_dir: Path) -> SessionData:
    session_dir = Path(session_dir)
    meta = load_meta(session_dir)
    data = SessionData(session_dir, meta, float(meta.get("duration_s") or 0.0))
    imu = read_csv(session_dir / "bracelet_imu.csv")
    if imu is not None and len(imu):
        t_host = imu["t_s"].to_numpy(dtype=float)
        t_dev = pd.to_numeric(imu["t_dev_us"], errors="coerce").to_numpy(dtype=float) \
            if "t_dev_us" in imu else np.full(len(imu), np.nan)
        fitted, _ = fit_device_clock(t_host, t_dev)
        data.imu_t = t_host if fitted is None else np.where(np.isnan(fitted), t_host, fitted)  # comme l'export
        data.imu = {c: imu[c].to_numpy(dtype=float) for c in ("ax", "ay", "az", "gx", "gy", "gz", "ppg_ir") if c in imu}
    pts = read_csv(session_dir / "radar_points.csv")
    if pts is not None and len(pts):
        pts = pts.sort_values("t_s")
        data.radar_t = pts["t_s"].to_numpy(dtype=float)
        data.radar_xyv = pts[["x_m", "y_m", "v_mps"]].to_numpy(dtype=float)
    cam = read_csv(session_dir / "camera_timestamps.csv")
    video = session_dir / "camera.mp4"
    if cam is not None and len(cam) and video.exists():
        data.cam_t = cam["t_s"].to_numpy(dtype=float)
        data.cam_frame = cam["video_frame"].to_numpy(dtype=int)
        data.video = video
    ends = [a[-1] for a in (data.imu_t, data.radar_t, data.cam_t) if len(a)]
    if not data.duration_s and ends:
        data.duration_s = float(max(ends))
    return data
