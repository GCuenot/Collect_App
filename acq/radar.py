"""Radar TI IWR6843AOPEVM : configuration par le port de commandes, lecture du port de données.

Format des trames (démo « out-of-box » de TI, d'après le document TI
« Understanding the Out of Box Demo Data Output Frame ») :
- mot magique {0x0102, 0x0304, 0x0506, 0x0708}, soit les octets 02 01 04 03 06 05 08 07
  en petit-boutiste (hypothèse : processeur ARM petit-boutiste) ;
- en-tête : version, longueur totale du paquet, plateforme, numéro de trame,
  temps en cycles CPU, nombre d'objets détectés, nombre de TLV, numéro de sous-trame
  (8 entiers non signés de 32 bits) ;
- puis des blocs TLV : type (32 bits), longueur de la charge utile (32 bits, en-tête
  du TLV NON compris) ;
- TLV 1 = points détectés, 16 octets par point : x, y, z (m), vitesse radiale (m/s) en float32 ;
- TLV 7 = informations annexes, 4 octets par point : snr, bruit (uint16, valeurs brutes).
La longueur totale du paquet est un multiple de 32 octets (remplissage).

Tout ce qui arrive sur le port de données est AUSSI enregistré brut dans
radar_raw.bin : si le décodage se révèle faux, on peut le refaire après coup.
"""
from __future__ import annotations

import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .common import BaseWorker, CsvSink, SessionClock, fmt_t

MAGIC = b"\x02\x01\x04\x03\x06\x05\x08\x07"
HEADER_FMT = "<8sIIIIIIII"
HEADER_LEN = struct.calcsize(HEADER_FMT)  # 40 octets
TLV_HDR_FMT = "<II"
TLV_HDR_LEN = 8
TLV_DETECTED_POINTS = 1
TLV_SIDE_INFO = 7
POINT_FMT = "<ffff"
POINT_LEN = 16
SIDE_FMT = "<HH"
SIDE_LEN = 4

FRAMES_HEADER = ["t_s", "frame_number", "num_points", "num_tlvs", "time_cpu_cycles",
                 "raw_offset", "raw_length", "parse_ok"]
POINTS_HEADER = ["t_s", "frame_number", "x_m", "y_m", "z_m", "v_mps", "snr_raw", "noise_raw"]


@dataclass
class RadarFrame:
    frame_number: int
    num_detected: int
    num_tlvs: int
    time_cpu_cycles: int
    subframe: int
    total_len: int
    points: list[tuple[float, float, float, float]] = field(default_factory=list)
    side: list[tuple[int, int]] = field(default_factory=list)


def parse_frame(buf: bytes) -> RadarFrame:
    """Décode une trame complète (qui commence par le mot magique)."""
    if len(buf) < HEADER_LEN:
        raise ValueError("trame plus courte que l'en-tête")
    (magic, _version, total_len, _platform, frame_number, cpu_cycles,
     n_obj, n_tlv, subframe) = struct.unpack_from(HEADER_FMT, buf, 0)
    if magic != MAGIC:
        raise ValueError("mot magique absent")
    if total_len > len(buf):
        raise ValueError("trame incomplète")
    frame = RadarFrame(frame_number, n_obj, n_tlv, cpu_cycles, subframe, total_len)
    off = HEADER_LEN
    for _ in range(n_tlv):
        if off + TLV_HDR_LEN > total_len:
            raise ValueError("en-tête de TLV tronqué")
        tlv_type, length = struct.unpack_from(TLV_HDR_FMT, buf, off)
        off += TLV_HDR_LEN
        if off + length > total_len:
            raise ValueError(f"TLV {tlv_type} plus long que la trame")
        if tlv_type == TLV_DETECTED_POINTS:
            frame.points = [struct.unpack_from(POINT_FMT, buf, off + POINT_LEN * i)
                            for i in range(length // POINT_LEN)]
        elif tlv_type == TLV_SIDE_INFO:
            frame.side = [struct.unpack_from(SIDE_FMT, buf, off + SIDE_LEN * i)
                          for i in range(length // SIDE_LEN)]
        off += length
    return frame


def build_frame(frame_number: int, points: list[tuple[float, float, float, float]],
                side: list[tuple[int, int]] | None = None, cpu_cycles: int = 0) -> bytes:
    """Construit une trame au même format (simulation et tests)."""
    tlvs = b""
    n_tlv = 0
    if points:
        payload = b"".join(struct.pack(POINT_FMT, *p) for p in points)
        tlvs += struct.pack(TLV_HDR_FMT, TLV_DETECTED_POINTS, len(payload)) + payload
        n_tlv += 1
    if side:
        payload = b"".join(struct.pack(SIDE_FMT, *s) for s in side)
        tlvs += struct.pack(TLV_HDR_FMT, TLV_SIDE_INFO, len(payload)) + payload
        n_tlv += 1
    total = HEADER_LEN + len(tlvs)
    total += (-total) % 32  # remplissage à un multiple de 32 octets
    header = struct.pack(HEADER_FMT, MAGIC, 0x03050004, total, 0x6843, frame_number,
                         cpu_cycles, len(points), n_tlv, 0)
    return (header + tlvs).ljust(total, b"\x00")


class FrameAssembler:
    """Découpe le flux d'octets du port de données en trames complètes."""

    def __init__(self, max_frame_len: int = 256 * 1024) -> None:
        self.buf = bytearray()
        self.max_frame_len = max_frame_len
        self.skipped_bytes = 0

    def feed(self, data: bytes) -> list[bytes]:
        self.buf += data
        out: list[bytes] = []
        while True:
            i = self.buf.find(MAGIC)
            if i < 0:
                # garder la fin : le mot magique peut être coupé entre deux lectures
                keep = len(MAGIC) - 1
                if len(self.buf) > keep:
                    self.skipped_bytes += len(self.buf) - keep
                    del self.buf[:-keep]
                break
            if i > 0:
                self.skipped_bytes += i
                del self.buf[:i]
            if len(self.buf) < HEADER_LEN:
                break
            total_len = struct.unpack_from("<I", self.buf, 12)[0]
            if total_len < HEADER_LEN or total_len > self.max_frame_len:
                # faux mot magique ou en-tête corrompu : on avance d'un octet
                self.skipped_bytes += 1
                del self.buf[:1]
                continue
            if len(self.buf) < total_len:
                break
            out.append(bytes(self.buf[:total_len]))
            del self.buf[:total_len]
        return out


def read_cfg(path: Path) -> list[str]:
    """Lit un fichier .cfg de TI : ignore commentaires (%) et lignes vides."""
    lines = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line and not line.startswith("%"):
            lines.append(line)
    return lines


def list_serial_ports() -> list[tuple[str, str]]:
    from serial.tools import list_ports
    return [(p.device, p.description) for p in list_ports.comports()]


def probe_cli_port(port: str, baud: int = 115200, timeout_s: float = 1.0) -> str:
    """Envoie « version » : seul le port de commandes répond en texte."""
    import serial
    with serial.Serial(port, baud, timeout=0.1) as ser:
        ser.reset_input_buffer()
        ser.write(b"version\n")
        deadline = time.monotonic() + timeout_s
        resp = b""
        while time.monotonic() < deadline:
            resp += ser.read(ser.in_waiting or 1)
        return resp.decode("ascii", errors="replace").strip()


class RadarWorker(BaseWorker):
    stream = "radar"

    def __init__(self, session_dir: Path, clock: SessionClock, stop_event: threading.Event,
                 simulate: bool = False, cli_port: str | None = None, data_port: str | None = None,
                 cfg_path: Path | None = None, cli_baud: int = 115200, data_baud: int = 921600,
                 sim_rate_hz: float = 10.0) -> None:
        super().__init__(session_dir, clock, stop_event, simulate)
        self.cli_port = cli_port
        self.data_port = data_port
        self.cfg_path = cfg_path
        self.cli_baud = cli_baud
        self.data_baud = data_baud
        self.sim_rate_hz = sim_rate_hz
        self.assembler = FrameAssembler()
        self._raw = None
        self._frames: CsvSink | None = None
        self._points: CsvSink | None = None
        self._last_frame_number: int | None = None
        self.extra.update(parse_errors=0, lost_frames=0, skipped_bytes=0)

    # ------------------------------------------------------------------
    def _open_outputs(self) -> None:
        self._raw = open(self.session_dir / "radar_raw.bin", "wb")
        self._frames = CsvSink(self.session_dir / "radar_frames.csv", FRAMES_HEADER)
        self._points = CsvSink(self.session_dir / "radar_points.csv", POINTS_HEADER)

    def close(self) -> None:
        if self._raw and not self._raw.closed:
            self._raw.close()
        for sink in (self._frames, self._points):
            if sink:
                sink.close()
        self.extra["skipped_bytes"] = self.assembler.skipped_bytes

    def _handle_bytes(self, t_s: float, chunk: bytes) -> None:
        for raw in self.assembler.feed(chunk):
            self._handle_frame(t_s, raw)

    def _handle_frame(self, t_s: float, raw: bytes) -> None:
        assert self._raw and self._frames and self._points
        offset = self._raw.tell()
        self._raw.write(raw)
        try:
            fr = parse_frame(raw)
        except (ValueError, struct.error):
            self.bump("parse_errors")
            self._frames.write([fmt_t(t_s), "", "", "", "", offset, len(raw), 0])
            return
        if self._last_frame_number is not None:
            gap = fr.frame_number - self._last_frame_number - 1
            if gap > 0:
                self.bump("lost_frames", gap)
        self._last_frame_number = fr.frame_number
        self._frames.write([fmt_t(t_s), fr.frame_number, len(fr.points), fr.num_tlvs,
                            fr.time_cpu_cycles, offset, len(raw), 1])
        for i, (x, y, z, v) in enumerate(fr.points):
            snr, noise = fr.side[i] if i < len(fr.side) else ("", "")
            self._points.write([fmt_t(t_s), fr.frame_number, f"{x:.4f}", f"{y:.4f}", f"{z:.4f}",
                                f"{v:.4f}", snr, noise])
        self.emit(t_s, (fr.frame_number, fr.points))

    # ------------------------------------------------------------------
    def _send_cmd(self, cli, line: str, log, timeout_s: float = 1.0) -> str:
        cli.write((line + "\n").encode("ascii"))
        deadline = time.monotonic() + timeout_s
        resp = b""
        while time.monotonic() < deadline:
            resp += cli.read(cli.in_waiting or 1)
            if b"Done" in resp or b"rror" in resp or b"xception" in resp:
                break
        text = resp.decode("ascii", errors="replace").strip()
        log.write(f"> {line}\n{text}\n")
        log.flush()
        return text

    def run(self) -> None:
        if not (self.cli_port and self.data_port and self.cfg_path):
            raise RuntimeError("préciser --radar-cli, --radar-data et --radar-cfg (ou --simulate radar)")
        import serial

        cfg = read_cfg(Path(self.cfg_path))
        if not any(line.startswith("sensorStart") for line in cfg):
            cfg.append("sensorStart")
        # serial_for_url accepte aussi bien « COM4 » que « /dev/ttyUSB0 »
        cli = serial.serial_for_url(self.cli_port, self.cli_baud, timeout=0.1)
        try:
            data = serial.serial_for_url(self.data_port, self.data_baud, timeout=0.05)
        except Exception:
            cli.close()   # sinon le port reste pris jusqu'à la fermeture de l'interface
            raise
        log = open(self.session_dir / "radar_cli.log", "w", encoding="utf-8")
        try:
            self.status = "configuration"
            data.reset_input_buffer()
            for line in cfg:
                resp = self._send_cmd(cli, line, log)
                if "rror" in resp or "xception" in resp:  # « Exception » : la carte refuse sensorStart
                    raise RuntimeError(f"le radar a refusé « {line} » : {resp} (voir radar_cli.log)")
            self._open_outputs()
            self.status = "acquisition"
            while not self.stop_event.is_set():
                chunk = data.read(data.in_waiting or 1)
                if chunk:
                    self._handle_bytes(self.clock.now_s(), chunk)
        finally:
            try:
                self._send_cmd(cli, "sensorStop", log, timeout_s=0.5)
            except Exception:  # noqa: BLE001
                pass
            cli.close()
            data.close()
            log.close()

    def run_simulated(self) -> None:
        import math
        self._open_outputs()
        period = 1.0 / self.sim_rate_hz
        next_t = time.perf_counter()
        n = 0
        while not self.stop_event.is_set():
            next_t += period
            delay = next_t - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            # une personne qui va et vient à 1,5-2,5 m, plus un peu de bruit
            y = 2.0 + 0.5 * math.sin(2 * math.pi * 0.1 * n * period)
            pts = [(0.05 * k, y + 0.03 * k, 0.1 * (k - 2), 0.3 * math.cos(n * period)) for k in range(5)]
            frame = build_frame(n, pts, side=[(200 + k, 50) for k in range(5)], cpu_cycles=n * 1000)
            # découpage arbitraire pour exercer l'assembleur comme un vrai port série
            t_s = self.clock.now_s()
            self._handle_bytes(t_s, frame[:17])
            self._handle_bytes(t_s, frame[17:])
            n += 1
