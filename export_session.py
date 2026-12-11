"""Export d'une session : étiquettes, fichiers par capteur, grille 30 Hz, exports Nordic et Label Studio.

Remplace align_30hz.py. Principes :
- les étiquettes viennent des marqueurs (protocole + opérateur), puis des
  annotations manuelles (annotations.json, par exemple issues de Label Studio)
  qui ont le dernier mot ;
- chaque capteur est étiqueté à SA fréquence d'origine (on ne rééchantillonne pas
  l'inertiel du bracelet pour entraîner le modèle Nordic) ;
- la grille 30 Hz reste disponible pour les essais de fusion multimodale, avec
  une tolérance adaptée à chaque capteur et l'écart temporel conservé.

Usage :
  python export_session.py dataset_projet/session_..._P01
  python export_session.py <session> --grid-hz 0          # sans grille
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

DEFAULT_MOVEMENT = "inactif"
DEFAULT_EVENT = "aucun"


# ----------------------------------------------------------------------------
# Lecture
# ----------------------------------------------------------------------------
def read_csv(path: Path) -> pd.DataFrame | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    df = pd.read_csv(path)
    return df if len(df) else None


def load_meta(session_dir: Path) -> dict[str, Any]:
    p = session_dir / "meta.json"
    if not p.exists():
        raise FileNotFoundError(f"meta.json introuvable dans {session_dir}")
    return json.loads(p.read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------
# Marqueurs -> segments et événements
# ----------------------------------------------------------------------------
def markers_to_labels(markers: pd.DataFrame, session_end_s: float | None = None
                      ) -> tuple[list[dict], list[dict], list[float], list[str]]:
    """Retourne (segments, événements, instants de synchronisation, avertissements)."""
    warnings: list[str] = []
    m = markers.copy()
    m["ref_id"] = pd.to_numeric(m["ref_id"], errors="coerce")
    cancelled = set(m.loc[m["kind"] == "cancel", "ref_id"].dropna().astype(int))
    m = m[(m["kind"] != "cancel") & (~m["marker_id"].isin(cancelled))].sort_values("t_s")

    segments: list[dict] = []
    events: list[dict] = []
    syncs: list[float] = []
    begins_by_id: dict[int, Any] = {}
    open_operator: dict[str, list] = {}

    for row in m.itertuples(index=False):
        label = "" if pd.isna(row.label) else str(row.label)
        if row.kind == "begin":
            if row.source == "protocol":
                begins_by_id[int(row.marker_id)] = row
            else:
                open_operator.setdefault(label, []).append(row)
        elif row.kind == "end":
            if row.source == "protocol":
                b = begins_by_id.pop(int(row.ref_id), None) if not pd.isna(row.ref_id) else None
                if b is None:
                    warnings.append(f"fin de protocole sans début (marqueur {row.marker_id})")
                    continue
                segments.append({"start_s": float(b.t_s), "end_s": float(row.t_s), "label": label,
                                 "column": "movement", "source": "protocole"})
            else:
                stack = open_operator.get(label)
                if not stack:
                    warnings.append(f"fin « {label} » sans début (marqueur {row.marker_id})")
                    continue
                b = stack.pop()
                segments.append({"start_s": float(b.t_s), "end_s": float(row.t_s), "label": label,
                                 "column": "movement", "source": "operateur"})
        elif row.kind == "event":
            events.append({"t_s": float(row.t_s), "label": label, "source": "operateur"})
        elif row.kind == "sync":
            syncs.append(float(row.t_s))

    end = session_end_s if session_end_s is not None else float(markers["t_s"].max())
    for label, stack in open_operator.items():
        for b in stack:
            warnings.append(f"segment « {label} » jamais fermé : fermé à la fin de session")
            segments.append({"start_s": float(b.t_s), "end_s": end, "label": label,
                             "column": "movement", "source": "operateur (ferme auto)"})
    for b in begins_by_id.values():
        warnings.append(f"étape « {b.label} » interrompue : fermée à la fin de session")
        segments.append({"start_s": float(b.t_s), "end_s": end, "label": str(b.label),
                         "column": "movement", "source": "protocole (interrompu)"})
    segments.sort(key=lambda s: s["start_s"])
    return segments, events, syncs, warnings


def _replaces_markers(path: Path) -> bool:
    """annotations.json écrit par la relecture : il remplace les étiquettes déduites des marqueurs."""
    try:
        return bool(json.loads(path.read_text(encoding="utf-8")).get("replace_markers"))
    except (OSError, ValueError):
        return False


def load_manual_annotations(path: Path, meta: dict[str, Any], video_t0_s: float | None
                            ) -> tuple[list[dict], list[dict]]:
    """annotations.json, temps exprimés selon "time_ref" :
    - "session" (défaut) : secondes depuis le début de session (start_s / end_s, t_s) ;
    - "video" : secondes depuis la première image de la vidéo (temps de Label Studio) ;
    - start_ms / end_ms : heure Unix en ms (format du premier prototype).
    Segment : {"start_s", "end_s", "movement"|"label", "event"?, "person_id"?}
    Événement : {"t_s", "label"}
    """
    if not path.exists():
        return [], []
    data = json.loads(path.read_text(encoding="utf-8"))
    ref = data.get("time_ref", "session")
    if ref == "video" and video_t0_s is None:
        raise ValueError("annotations en temps vidéo mais aucune vidéo horodatée dans la session")
    shift = video_t0_s if ref == "video" else 0.0
    t0_unix_ms = meta["clock"]["t0_unix_ms"]

    def to_s(seg: dict, key: str) -> float | None:
        if f"{key}_s" in seg:
            return float(seg[f"{key}_s"]) + shift
        if f"{key}_ms" in seg:
            return (float(seg[f"{key}_ms"]) - t0_unix_ms) / 1000.0
        return None

    segments, events = [], []
    for seg in data.get("segments", []):
        start, end = to_s(seg, "start"), to_s(seg, "end")
        if start is None or end is None:
            continue
        base = {"start_s": start, "end_s": end, "source": "manuel"}
        label = seg.get("movement") or seg.get("label")
        if label:
            segments.append({**base, "label": label, "column": "movement"})
        if seg.get("event"):
            segments.append({**base, "label": seg["event"], "column": "event"})
        if seg.get("person_id"):
            segments.append({**base, "label": seg["person_id"], "column": "person_id"})
    for ev in data.get("events", []):
        if "t_s" in ev:
            events.append({"t_s": float(ev["t_s"]) + shift, "label": ev["label"], "source": "manuel"})
    return segments, events


def label_times(t: np.ndarray, segments: list[dict], events: list[dict],
                event_window_s: float = 0.5, default_person: str | None = None) -> pd.DataFrame:
    """Étiquette chaque instant. Priorité croissante : protocole, puis segments
    libres de l'opérateur (activité imprévue), puis annotations manuelles."""
    out = pd.DataFrame({"movement": DEFAULT_MOVEMENT, "event": DEFAULT_EVENT,
                        "person_id": default_person}, index=range(len(t)))

    def rank(seg: dict) -> int:
        src = seg.get("source", "")
        return 2 if src == "manuel" else 1 if src.startswith("operateur") else 0

    order = sorted(segments, key=lambda s: (rank(s), s["start_s"]))
    for seg in order:
        mask = (t >= seg["start_s"]) & (t <= seg["end_s"])
        out.loc[mask, seg.get("column", "movement")] = seg["label"]
    for ev in events:
        mask = np.abs(t - ev["t_s"]) <= event_window_s
        out.loc[mask, "event"] = ev["label"]
    return out


# ----------------------------------------------------------------------------
# Horloge du bracelet
# ----------------------------------------------------------------------------
def fit_device_clock(t_host: np.ndarray, t_dev_us: np.ndarray) -> tuple[np.ndarray | None, dict]:
    """Recale l'horloge du bracelet sur celle du PC.

    Les horodatages de réception BLE ont de la gigue (paquets regroupés par
    intervalle de connexion). On ajuste une droite t_host = a·t_dev + b
    (a corrige la dérive), puis on la descend sur l'enveloppe basse : la
    latence minimale observée devient la référence.
    """
    ok = ~np.isnan(t_dev_us)
    if ok.sum() < 10:
        return None, {"fit": "impossible (pas d'horloge bracelet)"}
    td = t_dev_us[ok] / 1e6
    th = t_host[ok]
    if np.any(np.diff(td) < 0):
        return None, {"fit": "impossible : l'horloge du bracelet recule (redémarrage ?)"}
    a, b = np.polyfit(td, th, 1)
    resid = th - (a * td + b)
    b_low = b + float(np.min(resid))
    fitted = np.full(len(t_host), np.nan)
    fitted[ok] = a * td + b_low
    info = {"fit": "ok", "drift_ppm": round((a - 1.0) * 1e6, 2),
            "jitter_std_ms": round(float(np.std(resid)) * 1000, 3),
            "latency_above_min_mean_ms": round(float(np.mean(resid - resid.min())) * 1000, 3)}
    return fitted, info


# ----------------------------------------------------------------------------
# Grille de fusion
# ----------------------------------------------------------------------------
def median_period(t: np.ndarray) -> float | None:
    d = np.diff(np.sort(t))
    d = d[d > 0]
    return float(np.median(d)) if len(d) else None


def merge_on_grid(grid: pd.DataFrame, df: pd.DataFrame, prefix: str, time_col: str = "t_s") -> pd.DataFrame:
    """Plus proche voisin, tolérance = la moitié de la période du capteur :
    un même échantillon ne peut pas remplir plusieurs cases éloignées."""
    period = median_period(df[time_col].to_numpy())
    if period is None:
        return grid
    right = df.rename(columns={c: f"{prefix}_{c}" for c in df.columns})
    right[f"{prefix}_t"] = df[time_col].to_numpy()
    right = right.sort_values(f"{prefix}_t")
    merged = pd.merge_asof(grid.sort_values("t_s"), right, left_on="t_s", right_on=f"{prefix}_t",
                           direction="nearest", tolerance=period / 2)
    merged[f"{prefix}_dt_ms"] = (merged["t_s"] - merged[f"{prefix}_t"]).abs() * 1000
    return merged.drop(columns=[f"{prefix}_t"])


# ----------------------------------------------------------------------------
def export_session(session_dir: Path, grid_hz: float = 30.0, event_window_s: float = 0.5,
                   nordic_exclude: tuple[str, ...] = ("sync",)) -> dict[str, Any]:
    meta = load_meta(session_dir)
    out_dir = session_dir / "export"
    out_dir.mkdir(exist_ok=True)
    summary: dict[str, Any] = {"session_id": meta["session_id"], "files": [], "warnings": []}
    person = meta.get("subject_id")

    cam = read_csv(session_dir / "camera_timestamps.csv")
    radar_frames = read_csv(session_dir / "radar_frames.csv")
    radar_points = read_csv(session_dir / "radar_points.csv")
    imu = read_csv(session_dir / "bracelet_imu.csv")
    markers = read_csv(session_dir / "markers.csv")
    video_t0 = float(cam["t_s"].iloc[0]) if cam is not None else None
    summary["video_t0_s"] = video_t0

    # --- étiquettes
    segments, events, syncs = [], [], []
    if markers is not None:
        segments, events, syncs, warns = markers_to_labels(markers, meta.get("duration_s"))
        summary["warnings"] += warns
        if _replaces_markers(session_dir / "annotations.json"):
            segments, events = [], []   # étiquettes relues dans l'application : elles remplacent celles des marqueurs
    man_segments, man_events = load_manual_annotations(session_dir / "annotations.json", meta, video_t0)
    segments += man_segments
    events += man_events
    labels_doc = {"time_ref": "session", "video_t0_s": video_t0, "segments": segments,
                  "events": events, "sync_s": syncs}
    (out_dir / "labels.json").write_text(json.dumps(labels_doc, indent=2, ensure_ascii=False), encoding="utf-8")
    summary["files"].append("labels.json")
    summary["segments"] = len(segments)
    summary["events"] = len(events)
    summary["sync_markers"] = len(syncs)

    def write(df: pd.DataFrame, name: str) -> None:
        df.to_csv(out_dir / name, index=False)
        summary["files"].append(name)

    # --- bracelet, à sa fréquence d'origine
    if imu is not None:
        t_host = imu["t_s"].to_numpy(dtype=float)
        t_dev = pd.to_numeric(imu.get("t_dev_us"), errors="coerce").to_numpy(dtype=float) \
            if "t_dev_us" in imu else np.full(len(imu), np.nan)
        fitted, info = fit_device_clock(t_host, t_dev)
        summary["bracelet_clock"] = info
        imu["t_s_fit"] = fitted if fitted is not None else np.nan
        t_label = np.where(np.isnan(imu["t_s_fit"]), t_host, imu["t_s_fit"])
        imu = pd.concat([imu, label_times(t_label, segments, events, event_window_s, person)], axis=1)
        write(imu, "bracelet_labeled.csv")
        p = median_period(t_label)
        summary["bracelet_rate_hz"] = None if not p else round(1 / p, 2)

        cols = [c for c in ("ax", "ay", "az", "gx", "gy", "gz") if c in imu]
        nordic = imu.loc[~imu["movement"].isin(nordic_exclude), cols + ["movement"]].copy()
        nordic.insert(0, "timestamp_ms", np.round(t_label[nordic.index] * 1000).astype(np.int64))
        write(nordic.rename(columns={"movement": "label"}), "bracelet_nordic.csv")

        if video_t0 is not None:
            ls = imu[[c for c in cols + ["ppg_ir"] if c in imu]].copy()
            ls.insert(0, "time", t_label - video_t0)
            write(ls[ls["time"] >= 0], "labelstudio_bracelet.csv")

    # --- radar : une ligne par trame, avec des descripteurs simples des points
    radar_feat = None
    if radar_frames is not None:
        rf = radar_frames[radar_frames["parse_ok"] == 1].copy()
        rf["frame_number"] = rf["frame_number"].astype("int64")
        if radar_points is not None and len(rf):
            g = radar_points.groupby("frame_number")
            feats = pd.DataFrame({"x_mean": g["x_m"].mean(), "y_mean": g["y_m"].mean(),
                                  "z_mean": g["z_m"].mean(), "abs_v_mean": g["v_mps"].apply(lambda v: v.abs().mean())})
            rf = rf.merge(feats, left_on="frame_number", right_index=True, how="left")
        rf = rf.reset_index(drop=True)
        rf = pd.concat([rf, label_times(rf["t_s"].to_numpy(dtype=float), segments, events,
                                         event_window_s, person)], axis=1)
        write(rf, "radar_frames_labeled.csv")
        p = median_period(rf["t_s"].to_numpy(dtype=float))
        summary["radar_rate_hz"] = None if not p else round(1 / p, 2)
        radar_feat = rf.drop(columns=["movement", "event", "person_id", "raw_offset", "raw_length", "parse_ok"],
                             errors="ignore")

    # --- caméra : étiquette de chaque image (utile pour la pose et Label Studio)
    if cam is not None:
        cam = pd.concat([cam, label_times(cam["t_s"].to_numpy(dtype=float), segments, events,
                                          event_window_s, person)], axis=1)
        write(cam, "camera_frames_labeled.csv")
        p = median_period(cam["t_s"].to_numpy(dtype=float))
        summary["camera_rate_hz"] = None if not p else round(1 / p, 2)

    # --- grille de fusion
    if grid_hz and grid_hz > 0:
        end = meta.get("duration_s") or max(
            float(df["t_s"].max()) for df in (cam, radar_frames, imu) if df is not None)
        t = np.arange(0.0, end, 1.0 / grid_hz)
        grid = pd.DataFrame({"step_id": np.arange(len(t)), "t_s": t})
        if cam is not None:
            grid = merge_on_grid(grid, cam[["t_s", "video_frame"]], "cam")
        if radar_feat is not None:
            grid = merge_on_grid(grid, radar_feat, "radar")
        if imu is not None:
            keep = ["t_s"] + [c for c in ("seq", "ax", "ay", "az", "gx", "gy", "gz", "ppg_ir") if c in imu]
            br = imu[keep].copy()
            br["t_s"] = t_label
            grid = merge_on_grid(grid, br, "br")
        grid = grid.reset_index(drop=True)
        grid = pd.concat([grid, label_times(grid["t_s"].to_numpy(), segments, events,
                                            event_window_s, person)], axis=1)
        grid["session_id"] = meta["session_id"]
        name = f"aligned_{grid_hz:g}hz"
        grid.to_csv(out_dir / f"{name}.csv", index=False)
        summary["files"].append(f"{name}.csv")
        try:
            grid.to_parquet(out_dir / f"{name}.parquet", index=False)
            summary["files"].append(f"{name}.parquet")
        except ImportError:
            summary["warnings"].append("pyarrow absent : pas de fichier Parquet")

    summary["simulated_devices"] = [k for k, v in meta.get("devices", {}).items() if v.get("simulated")]
    if summary["simulated_devices"]:
        summary["warnings"].append(f"données SIMULÉES : {', '.join(summary['simulated_devices'])}")
    (out_dir / "export_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                                                 encoding="utf-8")
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description="Étiquette et exporte une session enregistrée.")
    p.add_argument("session_dir", type=Path)
    p.add_argument("--grid-hz", type=float, default=30.0, help="fréquence de la grille de fusion (0 = aucune)")
    p.add_argument("--event-window", type=float, default=0.5,
                   help="demi-largeur en s de la fenêtre étiquetée autour d'un événement ponctuel")
    p.add_argument("--nordic-exclude", default="sync",
                   help="étiquettes exclues de l'export Nordic, séparées par des virgules")
    a = p.parse_args()
    s = export_session(a.session_dir, a.grid_hz, a.event_window,
                       tuple(x for x in a.nordic_exclude.split(",") if x))
    print(json.dumps({k: s[k] for k in s if k != "files"}, indent=2, ensure_ascii=False))
    print("Fichiers :", ", ".join(s["files"]))


if __name__ == "__main__":
    main()
