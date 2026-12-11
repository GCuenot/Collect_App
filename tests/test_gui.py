"""Tests de l'interface : le contrat sur les deux backends, puis la fenêtre hors écran."""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gui.contract import (Backend, DeviceConfig, Image, Points2D, SessionConfig,  # noqa: E402
                          SessionSummary, Snapshot, TimeSeries)
from gui.demo_backend import DemoBackend  # noqa: E402

PROTOCOL = str(Path(__file__).resolve().parents[1] / "protocole_exemple.json")


def _config(tmp_path, simulate=True) -> SessionConfig:
    return SessionConfig("T01", True, str(tmp_path), PROTOCOL,
                         {d: DeviceConfig(True, simulate) for d in ("camera", "radar", "bracelet")})


def _wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def _backends():
    out = [DemoBackend]
    try:
        from gui.collectapp_backend import CollectAppBackend
        out.append(CollectAppBackend)
    except ImportError:  # dépendances d'acquisition absentes
        pass
    return out


@pytest.mark.parametrize("cls", _backends(), ids=lambda c: c.__name__)
def test_backend_respects_contract(cls, tmp_path):
    b: Backend = cls()
    specs = b.device_specs()
    assert {s.id for s in specs} >= {"camera", "radar", "bracelet"}
    views = b.view_specs()
    assert {v.kind for v in views} == {"timeseries", "points2d", "image"}
    assert b.validate_subject_id("Jean Dupont")
    assert b.validate_subject_id("P01") is None
    proto = b.load_protocol(PROTOCOL)
    assert proto.steps and proto.steps[0].label == "sync"
    with pytest.raises(ValueError):
        b.load_protocol(str(tmp_path / "absent.json"))
    assert b.snapshot().running is False

    b.start(_config(tmp_path))
    try:
        assert _wait_for(lambda: all(isinstance(b.view_data(v.id), (TimeSeries, Points2D, Image)) for v in views))
        snap = b.snapshot()
        assert isinstance(snap, Snapshot) and snap.running
        assert {d.id for d in snap.devices} == {"camera", "radar", "bracelet"}
        assert all(d.state == "simulated" for d in snap.devices)
        assert _wait_for(lambda: b.snapshot().step is not None)
        assert b.snapshot().step.label == "sync"
        b.add_marker("sync", "sync")
        b.add_marker("begin", "escaliers")
        assert b.snapshot().open_segments == ["escaliers"]
        b.cancel_last_marker()
        assert b.snapshot().open_segments == []
        b.next_step()
        assert _wait_for(lambda: b.snapshot().step is not None and b.snapshot().step.index == 2)
        texts = [m.text for m in b.take_messages()]
        assert any("synchronisation" in t for t in texts)
        assert b.take_messages() == []
    finally:
        summary = b.stop()
    assert isinstance(summary, SessionSummary)
    assert summary.markers >= 2
    assert b.snapshot().running is False


def test_collectapp_writes_markers_and_reports_errors(tmp_path):
    pytest.importorskip("cv2")
    from gui.collectapp_backend import CollectAppBackend
    b = CollectAppBackend()
    cfg = _config(tmp_path)
    cfg.devices["camera"] = DeviceConfig(enabled=False)
    cfg.devices["radar"] = DeviceConfig(True, False, {"radar_cli": "", "radar_data": ""})  # réel, mal réglé
    b.start(cfg)
    try:
        assert _wait_for(lambda: any(d.state == "error" for d in b.snapshot().devices))
        states = {d.id: d.state for d in b.snapshot().devices}
        assert states["camera"] == "off" and states["radar"] == "error"
        assert any(m.level == "error" for m in b.take_messages())
        b.add_marker("event", "desequilibre")
    finally:
        summary = b.stop()
    markers = (Path(summary.session_dir) / "markers.csv").read_text(encoding="utf-8")
    assert "desequilibre" in markers and "radar_erreur" in markers


def test_collectapp_rejects_bad_config(tmp_path):
    pytest.importorskip("cv2")
    from gui.collectapp_backend import CollectAppBackend
    b = CollectAppBackend()
    with pytest.raises(ValueError):
        b.start(SessionConfig("Jean Dupont", True, str(tmp_path)))
    with pytest.raises(ValueError):
        b.start(SessionConfig("T01", True, str(tmp_path), None,
                              {d: DeviceConfig(enabled=False) for d in ("camera", "radar", "bracelet")}))
    assert list(tmp_path.iterdir()) == []  # aucun dossier de session laissé derrière


def test_gui_independent_of_acquisition_code():
    """Seul l'adaptateur a le droit d'importer collector ou acq."""
    gui_dir = Path(__file__).resolve().parents[1] / "gui"
    for f in gui_dir.glob("*.py"):
        if f.name == "collectapp_backend.py":
            continue
        text = f.read_text(encoding="utf-8")
        assert "import collector" not in text and "from acq" not in text and "import acq" not in text, f.name


def test_window_runs_offscreen(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    pytest.importorskip("pyqtgraph")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from gui import theme
    from gui.window import MainWindow
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.QSS)
    # réglages isolés dans un fichier temporaire : ne jamais toucher à ceux de l'utilisateur
    from gui import pages
    monkeypatch.setattr(pages, "SETTINGS", QSettings(str(tmp_path / "reglages.ini"), QSettings.IniFormat))
    w = MainWindow(DemoBackend())
    w.show()
    w.setup.out_dir.setText(str(tmp_path))
    w.setup.consent.setChecked(True)
    w.setup._start()
    assert w.stack.currentWidget() is w.live
    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert w.live.journal.count() > 0
    w.stop_session()
    assert w.stack.currentWidget() is w.summary
    w.summary.new_session.emit()
    assert w.stack.currentWidget() is w.setup
    w.close()
