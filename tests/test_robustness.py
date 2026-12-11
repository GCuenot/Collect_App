"""Corrections issues de la revue : fin de session, ports radar, échecs de connexion du bracelet."""
import asyncio
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collector  # noqa: E402
from acq.bracelet import BraceletWorker  # noqa: E402
from acq.common import SessionClock  # noqa: E402
from acq.radar import RadarWorker  # noqa: E402


def test_duration_is_stop_time_not_after_closing_files(tmp_path):
    collector.main(["--simulate", "all", "--duration", "2", "--out-dir", str(tmp_path), "--subject-id", "P01",
                    "--consent-ok", "--status-every", "100"])
    meta = json.loads(next(tmp_path.glob("session_*/meta.json")).read_text(encoding="utf-8"))
    assert meta["complete"] is True
    assert 2.0 <= meta["duration_s"] < 2.6   # arrêt demandé à 2 s ; la fermeture des fichiers ne compte pas


def test_radar_releases_command_port_when_data_port_fails(tmp_path, monkeypatch):
    serial = pytest.importorskip("serial")
    opened = []

    class FakePort:
        closed = False

        def close(self):
            self.closed = True

    def fake_open(url, *a, **k):
        if url == "BAD":
            raise serial.SerialException("port occupé")
        opened.append(FakePort())
        return opened[-1]

    monkeypatch.setattr(serial, "serial_for_url", fake_open)
    cfg = tmp_path / "c.cfg"
    cfg.write_text("sensorStop\n")
    w = RadarWorker(tmp_path, SessionClock(), threading.Event(), cli_port="COM3", data_port="BAD", cfg_path=cfg)
    with pytest.raises(serial.SerialException):
        w.run()
    assert opened and opened[0].closed


def test_bracelet_reports_error_after_repeated_failures_without_data(tmp_path, monkeypatch):
    class FailingClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def start_notify(self, *a):
            raise ValueError("caractéristique introuvable")

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    w = BraceletWorker(tmp_path, SessionClock(), threading.Event(), address="AA", notify_uuid="bad-uuid")
    w._open_outputs()
    with pytest.raises(RuntimeError, match="UUID"):
        asyncio.run(w._ble_main(FailingClient, None))
    w.close()
    assert (tmp_path / "bracelet_events.csv").read_text(encoding="utf-8").count("caractéristique introuvable") == 3
