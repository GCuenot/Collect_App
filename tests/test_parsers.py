"""Tests sans matériel : décodage radar et bracelet."""
import struct
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from acq.bracelet import BraceletWorker, decode_legacy7f, decode_v1, encode_v1  # noqa: E402
from acq.common import SessionClock  # noqa: E402
from acq.radar import HEADER_LEN, FrameAssembler, build_frame, parse_frame  # noqa: E402


# --- radar ------------------------------------------------------------------
def test_radar_header_is_40_bytes():
    assert HEADER_LEN == 40


def test_radar_roundtrip_and_padding():
    pts = [(0.1, 1.5, -0.2, 0.3), (0.0, 2.0, 0.1, -0.5)]
    raw = build_frame(42, pts, side=[(120, 40), (90, 35)])
    assert len(raw) % 32 == 0
    fr = parse_frame(raw)
    assert fr.frame_number == 42
    assert len(fr.points) == 2
    assert fr.points[0] == pytest.approx(pts[0])
    assert fr.side == [(120, 40), (90, 35)]


def test_radar_assembler_handles_junk_and_split_chunks():
    f1 = build_frame(1, [(0, 1, 0, 0)])
    f2 = build_frame(2, [(0, 2, 0, 0)] * 3)
    stream = b"\xff\x00junk" + f1 + f2 + f1[:10]
    asm = FrameAssembler()
    out = []
    for i in range(0, len(stream), 7):  # morceaux de 7 octets, comme un port série
        out += asm.feed(stream[i:i + 7])
    assert [parse_frame(f).frame_number for f in out] == [1, 2]
    assert asm.skipped_bytes == 6
    assert len(asm.buf) == 10  # début de la trame suivante gardé en attente


def test_radar_truncated_tlv_is_rejected():
    raw = bytearray(build_frame(3, [(0, 1, 0, 0)]))
    struct.pack_into("<I", raw, HEADER_LEN + 4, 10_000)  # longueur de TLV aberrante
    with pytest.raises(ValueError):
        parse_frame(bytes(raw))


# --- bracelet ---------------------------------------------------------------
def test_bracelet_v1_roundtrip():
    samples = [(1, -2, 16000, 5, -5, 0, 51000), (3, -4, 16010, 6, -6, 1, 51010)]
    pkt = encode_v1(seq=7, t_dev_us=1_000_000, dt_us=33_333, samples=samples)
    assert len(pkt) == 10 + 2 * 16
    seq, out = decode_v1(pkt)
    assert seq == 7
    assert out[0] == (1_000_000, samples[0])
    assert out[1] == (1_033_333, samples[1])


def test_bracelet_rejects_bad_sizes():
    with pytest.raises(ValueError):
        decode_v1(encode_v1(1, 0, 33_333, [(0,) * 6 + (0,)])[:-1])
    with pytest.raises(ValueError):
        decode_legacy7f(b"\x00" * 27)


def test_bracelet_counts_lost_packets_and_never_invents_values(tmp_path):
    w = BraceletWorker(tmp_path, SessionClock(), threading.Event(), simulate=True)
    w._open_outputs()
    s = (0, 0, 16000, 0, 0, 0, 50000)
    for seq in (0, 1, 4, 5):  # 2 et 3 perdus
        w.on_payload(0.1 * seq, encode_v1(seq, seq * 33_333, 33_333, [s]))
    w.on_payload(0.6, b"\x01\x02")  # paquet illisible
    w.close()
    assert w.extra["lost_packets"] == 2
    assert w.extra["decode_errors"] == 1
    imu_rows = (tmp_path / "bracelet_imu.csv").read_text().strip().splitlines()
    raw_rows = (tmp_path / "bracelet_raw.csv").read_text().strip().splitlines()
    assert len(imu_rows) == 1 + 4  # en-tête + 4 échantillons, rien d'inventé
    assert len(raw_rows) == 1 + 5  # le paquet illisible est quand même gardé brut


def test_bracelet_tdev_unwrap(tmp_path):
    w = BraceletWorker(tmp_path, SessionClock(), threading.Event(), simulate=True)
    assert w._unwrap_tdev(2**32 - 10) == 2**32 - 10
    assert w._unwrap_tdev(5) == 2**32 + 5
