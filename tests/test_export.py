"""Tests de l'étiquetage et de la grille de fusion."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from export_session import (fit_device_clock, label_times, markers_to_labels,  # noqa: E402
                            merge_on_grid)


def _markers(rows):
    return pd.DataFrame(rows, columns=["t_s", "marker_id", "source", "kind", "label", "ref_id", "note"])


def test_protocol_and_operator_segments_with_cancel():
    m = _markers([
        (0.0, 1, "session", "session", "start", "", ""),
        (1.0, 2, "protocol", "begin", "marcher", "", ""),
        (2.0, 3, "operator", "sync", "sync", "", ""),
        (3.0, 4, "operator", "event", "desequilibre", "", ""),
        (3.5, 5, "operator", "event", "erreur", "", ""),
        (3.6, 6, "operator", "cancel", "", 5, ""),
        (6.0, 7, "protocol", "end", "marcher", 2, ""),
        (7.0, 8, "operator", "begin", "courir", "", ""),
        (9.0, 9, "operator", "end", "courir", "", ""),
    ])
    segs, events, syncs, warns = markers_to_labels(m, session_end_s=10.0)
    assert [(s["label"], s["start_s"], s["end_s"]) for s in segs] == [("marcher", 1.0, 6.0), ("courir", 7.0, 9.0)]
    assert [e["label"] for e in events] == ["desequilibre"]  # l'événement annulé a disparu
    assert syncs == [2.0]
    assert warns == []


def test_unclosed_segment_is_closed_and_reported():
    m = _markers([(1.0, 1, "operator", "begin", "marcher", "", "")])
    segs, _, _, warns = markers_to_labels(m, session_end_s=5.0)
    assert segs[0]["end_s"] == 5.0
    assert warns


def test_manual_segments_override_automatic():
    t = np.array([0.5, 1.5, 2.5, 3.5])
    segs = [{"start_s": 1.0, "end_s": 4.0, "label": "marcher", "column": "movement", "source": "protocole"},
            {"start_s": 2.0, "end_s": 3.0, "label": "escaliers", "column": "movement", "source": "manuel"}]
    out = label_times(t, segs, [{"t_s": 3.4, "label": "desequilibre"}], event_window_s=0.2)
    assert list(out["movement"]) == ["inactif", "marcher", "escaliers", "marcher"]
    assert list(out["event"]) == ["aucun", "aucun", "aucun", "desequilibre"]


def test_grid_tolerance_avoids_reusing_samples():
    grid = pd.DataFrame({"t_s": np.arange(0, 1.0, 1 / 30)})
    radar = pd.DataFrame({"t_s": np.arange(0, 1.0, 0.1), "n": range(10)})  # 10 Hz
    out = merge_on_grid(grid, radar, "radar")
    filled = out["radar_n"].notna()
    # tolérance = 50 ms : chaque trame radar ne peut couvrir que les cases à moins de 50 ms
    assert out.loc[filled, "radar_dt_ms"].max() <= 50.0 + 1e-6
    assert filled.sum() >= 25


def test_device_clock_fit_removes_ble_jitter_and_drift():
    rng = np.random.default_rng(0)
    # 10 min à 30 Hz : sur 1 min, 50 ppm (3 ms) se perdent dans 30 ms de gigue
    t_dev_us = np.arange(0, 600_000_000, 33_333).astype(float)
    true_host = 5.0 + (t_dev_us / 1e6) * (1 + 50e-6)  # dérive de 50 ppm
    host = true_host + 0.010 + rng.uniform(0, 0.030, len(t_dev_us))  # latence 10 ms + gigue 0-30 ms
    fitted, info = fit_device_clock(host, t_dev_us)
    assert info["fit"] == "ok"
    assert abs(info["drift_ppm"] - 50) < 5
    err = fitted - (true_host + 0.010)
    assert np.max(np.abs(err)) < 0.002  # moins de 2 ms d'erreur, contre 30 ms de gigue brute
