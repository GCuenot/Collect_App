"""Étiquetage : modifications avec annuler/rétablir, contrôles, enregistrement, relecture des capteurs, export."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collector  # noqa: E402
from export_session import export_session  # noqa: E402
from labeling import LabelDoc, load_data, load_doc  # noqa: E402

PROTO = {"steps": [{"label": "sync", "kind": "sync", "duration_s": 1, "instruction": ""},
                   {"label": "marcher", "duration_s": 1.5, "instruction": ""}]}


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    root = tmp_path_factory.mktemp("lab")
    proto = root / "proto.json"
    proto.write_text(json.dumps(PROTO))
    collector.main(["--simulate", "all", "--duration", "3", "--out-dir", str(root), "--protocol", str(proto),
                    "--subject-id", "P01", "--consent-ok"])
    return next(root.glob("session_*"))


def test_edit_undo_redo():
    d = LabelDoc([{"start_s": 0, "end_s": 4, "label": "marcher"}], [])
    d.add_segment(5, 8, "courir")
    d.split_segment(0, 2.0)
    assert [(s["start_s"], s["end_s"]) for s in d.segments] == [(0, 2.0), (2.0, 4), (5, 8)]
    d.set_segment(1, label="debout", end=4.5)
    d.delete_segment(2)
    assert d.dirty and len(d.segments) == 2
    for _ in range(4):
        assert d.undo()
    assert d.segments == [{"start_s": 0.0, "end_s": 4.0, "label": "marcher"}]
    assert not d.undo()
    assert d.redo() and len(d.segments) == 2


def test_segment_at_and_events():
    d = LabelDoc([{"start_s": 0, "end_s": 4, "label": "a"}, {"start_s": 4, "end_s": 6, "label": "b"}], [])
    assert d.segment_at(1) == 0 and d.segment_at(5) == 1 and d.segment_at(9) is None
    d.add_event(3.0, "chute")
    d.set_event(0, t=3.4)
    assert d.event_near(3.2) == 0 and d.event_near(8) is None
    d.delete_event(0)
    assert d.events == []


def test_invalid_edits_rejected():
    d = LabelDoc([{"start_s": 0, "end_s": 4, "label": "a"}], [])
    with pytest.raises(ValueError):
        d.split_segment(0, 4.0)
    with pytest.raises(ValueError):
        d.add_segment(2, 2, "x")


def test_check_reports_overlap_short_and_outside():
    d = LabelDoc([{"start_s": 0, "end_s": 5, "label": "a"}, {"start_s": 4, "end_s": 4.1, "label": "b"},
                  {"start_s": 8, "end_s": 20, "label": "c"}], [{"t_s": 99, "label": "e"}], duration_s=10)
    text = "\n".join(d.check())
    assert "chevauche" in text and "moins de" in text and "dépasse la session" in text and "hors de la session" in text
    assert LabelDoc([{"start_s": 0, "end_s": 5, "label": "a"}], [], duration_s=10).check() == []


def test_load_from_markers_then_save_and_export_uses_edits(session):
    doc, _ = load_doc(session)
    assert [s["label"] for s in doc.segments] == ["sync", "marcher"]
    doc.delete_segment(0)                                   # on retire « sync » posé par le protocole
    doc.add_segment(0.5, 1.0, "assis")
    doc.add_event(2.0, "chute")
    path = doc.save(session)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["replace_markers"] is True and saved["time_ref"] == "session"
    reloaded, _ = load_doc(session)
    assert [s["label"] for s in reloaded.segments] == ["assis", "marcher"] and not reloaded.dirty
    export_session(session)
    cam = pd.read_csv(session / "export" / "camera_frames_labeled.csv")
    assert "sync" not in set(cam["movement"]) and "assis" in set(cam["movement"])   # le segment supprimé a disparu
    assert "chute" in set(cam["event"])


def test_save_keeps_a_backup_of_the_original_file(tmp_path):
    (tmp_path / "meta.json").write_text("{}")
    (tmp_path / "annotations.json").write_text('{"segments": []}')
    LabelDoc([], []).save(tmp_path)
    assert (tmp_path / "annotations.json.bak").read_text() == '{"segments": []}'


def test_load_data_and_lookups(session):
    data = load_data(session)
    assert data.duration_s > 2 and len(data.imu_t) > 10 and len(data.radar_t) > 3 and len(data.cam_t) > 10
    assert {"ax", "ay", "az", "ppg_ir"} <= set(data.imu)
    mid = data.duration_s / 2
    assert data.radar_at(mid, 5).shape[1] == 3
    frame = data.frame_at(mid)
    assert frame is not None and frame.ndim == 3
    data.close()


def test_flatten_keeps_export_priority():
    from labeling import flatten
    segs = [{"start_s": 9, "end_s": 15, "label": "marcher", "source": "protocole"},
            {"start_s": 5, "end_s": 12, "label": "escaliers", "source": "manuel"}]
    out = [(s["label"], s["start_s"], s["end_s"]) for s in flatten(segs)]
    assert out == [("escaliers", 5, 12), ("marcher", 12, 15)]   # le manuel l'emporte, comme à l'export


def test_check_overlap_not_adjacent_durations_boundaries_and_noop_edit():
    d = LabelDoc([{"start_s": 0, "end_s": 10, "label": "a"}, {"start_s": 2, "end_s": 3, "label": "b"},
                  {"start_s": 5, "end_s": 6, "label": "c"}], [{"t_s": 7, "label": "e"}])
    assert sum("chevauche « c »" in x for x in d.check()) == 1
    assert d.durations() == {"a": 8.0, "b": 1.0, "c": 1.0}
    assert d.boundaries() == [0, 2, 3, 5, 6, 7, 10]
    d.set_segment(0, start=0, end=10)
    assert not d.dirty and not d.undo()


def test_frame_at_sequential_and_cached(session):
    data = load_data(session)
    a = data.frame_at(1.0)
    assert data.frame_at(1.0) is a                      # même image : pas de nouvelle lecture
    nxt = data.cam_t[np.searchsorted(data.cam_t, 1.0) + 2]
    assert data.frame_at(float(nxt)) is not None
    data.close()
