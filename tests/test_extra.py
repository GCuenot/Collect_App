"""Tests sans matériel du plan de tests (A08 à A17) : clavier, protocole, radar sur faux port, caméra simulée, exports, session simulée."""
import csv
import json
import struct
import sys
import threading
import time
from pathlib import Path

import cv2
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collector  # noqa: E402
from acq.bracelet import BraceletWorker, encode_v1  # noqa: E402
from acq.camera import CameraWorker  # noqa: E402
from acq.common import SessionClock  # noqa: E402
from acq.markers import MarkerLog, ProtocolRunner, handle_command, load_protocol  # noqa: E402
from acq.radar import HEADER_LEN, RadarWorker, build_frame  # noqa: E402
from export_session import export_session, load_manual_annotations  # noqa: E402


def _rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# --- A08 : commandes clavier ---------------------------------------------------
def test_keyboard_commands_write_the_right_markers(tmp_path):
    log = MarkerLog(tmp_path / "markers.csv", SessionClock())
    out: list[str] = []
    stopped = []
    for line in ("s", "e desequilibre", "b escaliers", "f escaliers", "m une note", "u", "u", "q", "zzz", "e"):
        handle_command(line, log, None, lambda: "etat", lambda: stopped.append(1), out.append)
    log.close()
    rows = _rows(tmp_path / "markers.csv")
    got = [(r["source"], r["kind"], r["label"]) for r in rows]
    assert got == [("operator", "sync", "sync"), ("operator", "event", "desequilibre"),
                   ("operator", "begin", "escaliers"), ("operator", "end", "escaliers"),
                   ("operator", "note", ""), ("operator", "cancel", "")]
    assert rows[4]["note"] == "une note"
    assert rows[5]["ref_id"] == "5"  # le « u » désigne la note, dernier marqueur opérateur
    assert any("rien à annuler" in o for o in out)  # deuxième u
    assert stopped == [1]
    assert sum("commande inconnue" in o for o in out) == 2  # « zzz » et « e » sans label


# --- A09 : protocole invalide ----------------------------------------------------
@pytest.mark.parametrize("step, msg", [
    ({"duration_s": 5}, "label"),
    ({"label": "x", "duration_s": -3}, "duration_s"),
    ({"label": "x", "kind": "inconnu"}, "kind"),
])
def test_invalid_protocol_is_rejected(tmp_path, step, msg):
    p = tmp_path / "p.json"
    p.write_text(json.dumps({"steps": [step]}), encoding="utf-8")
    with pytest.raises(ValueError, match=msg):
        load_protocol(p)


# --- A10 : déroulé du protocole -----------------------------------------------------
def test_protocol_runner_timing_manual_step_and_skip(tmp_path):
    log = MarkerLog(tmp_path / "markers.csv", SessionClock())
    proto = {"steps": [{"label": "a", "kind": "segment", "duration_s": 0.6, "instruction": ""},
                       {"label": "b", "kind": "pause", "duration_s": None, "instruction": ""},
                       {"label": "c", "kind": "segment", "duration_s": 5, "instruction": ""}]}
    runner = ProtocolRunner(proto, log, threading.Event(), out=lambda s: None)
    runner.start()
    time.sleep(1.2)  # « a » terminée, « b » attend n
    assert runner.current == "b"
    runner.next_step.set()
    time.sleep(0.5)  # « c » minutée de 5 s
    assert runner.current == "c"
    runner.next_step.set()  # n raccourcit l'étape minutée
    runner.join(timeout=3)
    log.close()
    t = {(r["label"], r["kind"]): float(r["t_s"]) for r in _rows(tmp_path / "markers.csv")}
    assert t[("a", "end")] - t[("a", "begin")] == pytest.approx(0.6, abs=0.3)
    assert t[("c", "end")] - t[("c", "begin")] < 1.5
    assert runner.done


# --- A11 : paquets en double et rebouclage ------------------------------------------
def test_bracelet_duplicate_and_seq_wrap(tmp_path):
    w = BraceletWorker(tmp_path, SessionClock(), threading.Event(), simulate=True)
    w._open_outputs()
    s = (0, 0, 16000, 0, 0, 0, 50000)
    for i, seq in enumerate((65534, 65535, 0, 1, 1)):
        w.on_payload(0.1 * i, encode_v1(seq, i * 33_333, 33_333, [s]))
    w.close()
    assert w.extra["lost_packets"] == 0
    assert w.extra["duplicate_packets"] == 1


# --- A12 et A03 (variante Windows) : radar sur faux ports série ---------------------
class FakeCli:
    def __init__(self, error_on=None):
        self.error_on, self.lines, self.buf = error_on, [], b""

    @property
    def in_waiting(self):
        return len(self.buf)

    def write(self, data):
        line = data.decode().strip()
        self.lines.append(line)
        self.buf += b"\r\nError\r\n" if line == self.error_on else b"\r\nDone\r\nmmwDemo:/>"

    def read(self, n=1):
        out, self.buf = self.buf[:n], self.buf[n:]
        if not out:
            time.sleep(0.005)
        return out

    def close(self):
        pass


class FakeData(FakeCli):
    def __init__(self, stream=b""):
        super().__init__()
        self.buf = stream

    def reset_input_buffer(self):
        pass


def _run_radar(tmp_path, monkeypatch, cfg_text, stream, error_on=None, wait_count=0):
    import serial
    cli, data = FakeCli(error_on), FakeData(stream)
    monkeypatch.setattr(serial, "serial_for_url", lambda url, baud, **kw: cli if baud == 115200 else data)
    cfg = tmp_path / "t.cfg"
    cfg.write_text(cfg_text)
    stop = threading.Event()
    w = RadarWorker(tmp_path, SessionClock(), stop, cli_port="x", data_port="y", cfg_path=cfg)
    w.start()
    t0 = time.monotonic()
    while time.monotonic() - t0 < 5 and w.count < wait_count:
        time.sleep(0.02)
    time.sleep(0.3)
    stop.set()
    w.join(timeout=5)
    return w, cli


def test_radar_fake_serial_losses_bad_frames_and_sensorstart(tmp_path, monkeypatch):
    bad = bytearray(build_frame(5, [(0, 1, 0, 0)]))
    struct.pack_into("<I", bad, HEADER_LEN + 4, 10_000)  # TLV aberrant : trame illisible
    stream = b"".join([build_frame(0, [(0, 1, 0, 0)]), build_frame(1, [(0, 1, 0, 0)]),
                       build_frame(4, [(0, 1, 0, 0)]), bytes(bad)])
    w, cli = _run_radar(tmp_path, monkeypatch, "sensorStop\nframeCfg 0 1 16 0 100 1 0\n", stream, wait_count=3)
    assert w.status == "arrete", w.error
    assert cli.lines[-2:] == ["sensorStart", "sensorStop"]  # sensorStart ajouté, sensorStop à la fin
    assert w.extra["lost_frames"] == 2
    assert w.extra["parse_errors"] == 1
    assert [r["parse_ok"] for r in _rows(tmp_path / "radar_frames.csv")] == ["1", "1", "1", "0"]
    assert "Done" in (tmp_path / "radar_cli.log").read_text()


def test_radar_error_reply_stops_the_radar(tmp_path, monkeypatch):
    w, cli = _run_radar(tmp_path, monkeypatch, "sensorStop\nmauvaiseCommande 1\nsensorStart\n",
                        build_frame(0, [(0, 1, 0, 0)]), error_on="mauvaiseCommande 1")
    assert w.status == "erreur"
    assert "mauvaiseCommande" in w.error
    assert "sensorStart" not in cli.lines
    assert w.count == 0


# --- A13 : caméra simulée ------------------------------------------------------------
def _count_video_frames(path: Path) -> int:
    cap, n = cv2.VideoCapture(str(path)), 0
    while cap.read()[0]:
        n += 1
    cap.release()
    return n


def test_simulated_camera_frames_match_timestamps(tmp_path):
    stop = threading.Event()
    w = CameraWorker(tmp_path, SessionClock(), stop, simulate=True, fps=30)
    w.start()
    time.sleep(1.5)
    stop.set()
    w.join(timeout=10)
    rows = _rows(tmp_path / "camera_timestamps.csv")
    assert w.status == "arrete", w.error
    assert len(rows) == w.extra["video_frames_written"] > 20
    assert _count_video_frames(tmp_path / "camera.mp4") == len(rows)
    assert w.extra["dropped_frames"] == 0


def test_camera_counts_dropped_frames_when_encoder_is_slow(tmp_path, monkeypatch):
    import acq.camera as cam
    real = cv2.VideoWriter

    class SlowWriter:
        def __init__(self, *a):
            self._w = real(*a)

        def isOpened(self):
            return self._w.isOpened()

        def write(self, img):
            time.sleep(0.15)
            self._w.write(img)

        def release(self):
            self._w.release()

    monkeypatch.setattr(cam.cv2, "VideoWriter", SlowWriter)
    stop = threading.Event()
    w = CameraWorker(tmp_path, SessionClock(), stop, simulate=True, fps=30, queue_size=2)
    w.start()
    time.sleep(1.5)
    stop.set()
    w.join(timeout=20)
    assert w.extra["dropped_frames"] > 0
    assert len(_rows(tmp_path / "camera_timestamps.csv")) + w.extra["dropped_frames"] == w.extra["captured_frames"]


# --- A14 : annotations manuelles --------------------------------------------------
def test_manual_annotations_time_refs_agree(tmp_path):
    t0_ms = 1_800_000_000_000.0
    meta = {"clock": {"t0_unix_ms": t0_ms}}
    p = tmp_path / "annotations.json"

    def load(doc):
        p.write_text(json.dumps(doc))
        segs, _ = load_manual_annotations(p, meta, 2.0)  # première image de la vidéo à t = 2 s
        return segs[0]["start_s"], segs[0]["end_s"]

    video = load({"time_ref": "video", "segments": [{"start_s": 1, "end_s": 2, "movement": "x"}]})
    session = load({"time_ref": "session", "segments": [{"start_s": 3, "end_s": 4, "movement": "x"}]})
    unix = load({"segments": [{"start_ms": t0_ms + 3000, "end_ms": t0_ms + 4000, "movement": "x"}]})
    assert video == session == unix == (3.0, 4.0)


# --- A15, A16, A17 : session simulée de bout en bout, puis export --------------------
PROTO = {"steps": [{"label": "sync", "kind": "sync", "duration_s": 1, "instruction": ""},
                   {"label": "marcher", "duration_s": 1.5, "instruction": ""}]}


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    root = tmp_path_factory.mktemp("sessions")
    proto = root / "proto.json"
    proto.write_text(json.dumps(PROTO))
    base = ["--simulate", "all", "--duration", "3", "--out-dir", str(root), "--protocol", str(proto)]
    out = {}
    for name, extra in (("full", ["--subject-id", "P01", "--consent-ok"]),
                        ("nocam", ["--subject-id", "P02", "--disable", "camera"]),  # sans consentement
                        ("norad", ["--subject-id", "P03", "--consent-ok", "--disable", "radar"])):
        before = set(root.glob("session_*"))
        collector.main(base + extra)
        out[name] = (set(root.glob("session_*")) - before).pop()
    return out


def test_end_to_end_simulated_session_files_and_meta(sessions):
    d = sessions["full"]
    for f in ("meta.json", "markers.csv", "camera.mp4", "camera_timestamps.csv", "radar_raw.bin", "radar_frames.csv",
              "radar_points.csv", "bracelet_raw.csv", "bracelet_imu.csv", "bracelet_events.csv"):
        assert (d / f).stat().st_size > 0, f
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert meta["complete"] is True and meta["consent_confirmed"] is True
    assert all(v["simulated"] for v in meta["devices"].values())  # G11 : flux simulés signalés
    s = export_session(d)
    assert sorted(s["simulated_devices"]) == ["bracelet", "camera", "radar"]
    assert any("SIMULÉ" in w for w in s["warnings"])
    for f in ("labels.json", "bracelet_labeled.csv", "radar_frames_labeled.csv", "camera_frames_labeled.csv",
              "bracelet_nordic.csv", "labelstudio_bracelet.csv", "aligned_30hz.csv", "export_summary.json"):
        assert (d / "export" / f).stat().st_size > 0, f
    assert s["bracelet_rate_hz"] == pytest.approx(30, abs=3)
    assert export_session(d)["files"] == s["files"]  # H09 : deux exports, mêmes fichiers
    assert len(pd.read_csv(d / "export" / "aligned_30hz.csv")) > 80


def test_nordic_export_without_sync_in_ms_and_radar_features(sessions):
    d = sessions["full"]
    export_session(d)
    nordic = pd.read_csv(d / "export" / "bracelet_nordic.csv")
    assert len(nordic) > 0 and "sync" not in set(nordic["label"]) and "marcher" in set(nordic["label"])
    assert nordic["timestamp_ms"].dtype.kind == "i" and nordic["timestamp_ms"].max() < 10_000
    radar = pd.read_csv(d / "export" / "radar_frames_labeled.csv")
    assert {"x_mean", "y_mean", "z_mean", "abs_v_mean"} <= set(radar.columns)
    export_session(d, nordic_exclude=("sync", "marcher"))  # H12
    assert "marcher" not in set(pd.read_csv(d / "export" / "bracelet_nordic.csv")["label"])


def test_export_without_camera_or_radar_and_missing_consent(sessions):
    nocam, norad = sessions["nocam"], sessions["norad"]
    assert not (nocam / "camera.mp4").exists() and not (norad / "radar_frames.csv").exists()
    export_session(nocam)
    export_session(norad)
    assert not (nocam / "export" / "camera_frames_labeled.csv").exists()
    assert not (norad / "export" / "radar_frames_labeled.csv").exists()
    meta = json.loads((nocam / "meta.json").read_text(encoding="utf-8"))
    assert meta["consent_confirmed"] is False  # A16 : consentement absent noté


def test_command_line_rejects_bad_input(tmp_path):
    with pytest.raises(SystemExit):
        collector.parse_args(["--simulate", "radarr"])
    with pytest.raises(SystemExit):
        collector.Session(collector.parse_args(["--subject-id", "Jean Dupont", "--out-dir", str(tmp_path)]))
    assert list(tmp_path.iterdir()) == []  # aucun dossier créé pour un identifiant refusé


def test_invalid_protocol_creates_no_session_folder(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{pas du json", encoding="utf-8")
    out = tmp_path / "out"
    with pytest.raises(SystemExit, match="--protocol"):
        collector.Session(collector.parse_args(["--protocol", str(bad), "--out-dir", str(out)]))
    assert not out.exists() or list(out.iterdir()) == []


def test_same_second_session_gives_a_clear_message(tmp_path):
    args = collector.parse_args(["--subject-id", "PX", "--out-dir", str(tmp_path)])
    for _ in range(5):  # la seconde peut changer entre deux essais : on réessaie jusqu'à la collision
        try:
            collector.Session(args)
        except SystemExit as exc:
            assert "existe déjà" in str(exc)
            return
    pytest.fail("aucune collision en 5 essais")
