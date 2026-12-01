"""Radar complet sur de faux ports série (pseudo-terminaux, Linux et macOS seulement)."""
import os
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from acq.common import SessionClock  # noqa: E402
from acq.radar import RadarWorker, build_frame  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="pseudo-terminaux indisponibles sous Windows")


def test_radar_worker_on_fake_serial_ports(tmp_path):
    cli_master, cli_slave = os.openpty()
    data_master, data_slave = os.openpty()
    cfg = tmp_path / "test.cfg"
    cfg.write_text("% commentaire\nsensorStop\nframeCfg 0 1 16 0 100 1 0\nsensorStart\n")
    stop = threading.Event()
    received: list[str] = []

    def fake_radar():
        buf = b""
        started = False
        n = 0
        while not stop.is_set():
            try:
                chunk = os.read(cli_master, 256) if not started else b""
            except OSError:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                received.append(line.decode())
                os.write(cli_master, line + b"\r\nDone\r\nmmwDemo:/>")
                if line.startswith(b"sensorStart"):
                    started = True
            if started:
                os.write(data_master, build_frame(n, [(0.0, 1.0 + n, 0.0, 0.1)], side=[(100, 20)]))
                n += 1
                time.sleep(0.05)

    radar_thread = threading.Thread(target=fake_radar, daemon=True)
    radar_thread.start()
    w = RadarWorker(tmp_path, SessionClock(), stop, cli_port=os.ttyname(cli_slave),
                    data_port=os.ttyname(data_slave), cfg_path=cfg)
    w.start()
    time.sleep(1.0)
    stop.set()
    w.join(timeout=5)
    assert w.status == "arrete", w.error
    assert received[:3] == ["sensorStop", "frameCfg 0 1 16 0 100 1 0", "sensorStart"]
    assert w.count >= 5
    assert w.extra["parse_errors"] == 0
    assert w.extra["lost_frames"] == 0
    assert (tmp_path / "radar_raw.bin").stat().st_size > 0
    assert "Done" in (tmp_path / "radar_cli.log").read_text()
