"""Bracelet nRF54L15 en Bluetooth LE (bleak).

Chaque notification reçue est :
1. horodatée à la réception sur l'horloge de session ;
2. enregistrée BRUTE en hexadécimal (bracelet_raw.csv), pour pouvoir la redécoder ;
3. décodée selon le format choisi (--ble-format) dans bracelet_imu.csv.
Une notification qu'on ne sait pas décoder est comptée, jamais remplacée par
des valeurs inventées.

Format « v1 » proposé au binôme Nordic (petit-boutiste) :
  en-tête 10 octets : version (u8 = 1), n échantillons (u8), numéro de paquet (u16),
                      t_dev du 1er échantillon en µs (u32), période d'échantillonnage en µs (u16)
  puis n × 16 octets : ax, ay, az, gx, gy, gz (int16, valeurs brutes du LSM6DSOX),
                       ppg_ir (u32, valeur brute du MAX30101)
Le numéro de paquet permet de compter les pertes ; t_dev permet de recaler
l'horloge du bracelet sur celle du PC après coup.
Un paquet de plus de 20 octets suppose une MTU négociée supérieure à 23 :
la valeur obtenue est notée dans meta.json (mtu_size).

Format « legacy7f » : celui du premier prototype, 7 float32 (ax..gz, ppg_ir),
sans compteur ni horloge du bracelet.

Windows : bleak exige un fil en mode MTA. Il tourne ici dans son propre fil
avec sa propre boucle asyncio, séparé de toute interface graphique.
"""
from __future__ import annotations

import asyncio
import struct
import threading
import time
from pathlib import Path
from typing import Callable

from .common import BaseWorker, CsvSink, SessionClock, fmt_t

V1_HEADER_FMT = "<BBHIH"
V1_HEADER_LEN = struct.calcsize(V1_HEADER_FMT)  # 10
V1_SAMPLE_FMT = "<hhhhhhI"
V1_SAMPLE_LEN = struct.calcsize(V1_SAMPLE_FMT)  # 16
LEGACY_FMT = "<7f"
LEGACY_LEN = struct.calcsize(LEGACY_FMT)  # 28

IMU_HEADER = ["t_s", "seq", "k", "t_dev_us", "ax", "ay", "az", "gx", "gy", "gz", "ppg_ir"]

Sample = tuple[int | None, tuple]  # (t_dev_us, valeurs)


def encode_v1(seq: int, t_dev_us: int, dt_us: int, samples: list[tuple[int, int, int, int, int, int, int]]) -> bytes:
    """Construit un paquet v1 (simulation, tests, référence pour le firmware)."""
    out = struct.pack(V1_HEADER_FMT, 1, len(samples), seq & 0xFFFF, t_dev_us & 0xFFFFFFFF, dt_us)
    return out + b"".join(struct.pack(V1_SAMPLE_FMT, *s) for s in samples)


def decode_v1(data: bytes) -> tuple[int, list[Sample]]:
    if len(data) < V1_HEADER_LEN:
        raise ValueError("paquet plus court que l'en-tête v1")
    version, n, seq, t_dev, dt = struct.unpack_from(V1_HEADER_FMT, data, 0)
    if version != 1:
        raise ValueError(f"version de paquet inattendue : {version}")
    if len(data) != V1_HEADER_LEN + n * V1_SAMPLE_LEN:
        raise ValueError(f"taille {len(data)} incohérente avec {n} échantillons")
    samples = []
    for k in range(n):
        vals = struct.unpack_from(V1_SAMPLE_FMT, data, V1_HEADER_LEN + k * V1_SAMPLE_LEN)
        samples.append(((t_dev + k * dt) & 0xFFFFFFFF, vals))
    return seq, samples


def decode_legacy7f(data: bytes) -> tuple[None, list[Sample]]:
    if len(data) != LEGACY_LEN:
        raise ValueError(f"paquet de {len(data)} octets, 28 attendus")
    return None, [(None, struct.unpack(LEGACY_FMT, data))]


DECODERS: dict[str, Callable[[bytes], tuple[int | None, list[Sample]]]] = {
    "v1": decode_v1,
    "legacy7f": decode_legacy7f,
}


class BraceletWorker(BaseWorker):
    stream = "bracelet"

    def __init__(self, session_dir: Path, clock: SessionClock, stop_event: threading.Event,
                 simulate: bool = False, name: str | None = None, address: str | None = None,
                 notify_uuid: str | None = None, fmt: str = "v1", sim_rate_hz: float = 30.0) -> None:
        super().__init__(session_dir, clock, stop_event, simulate)
        if fmt not in DECODERS:
            raise ValueError(f"format inconnu : {fmt} (choix : {', '.join(DECODERS)})")
        self.name = name
        self.address = address
        self.notify_uuid = notify_uuid
        self.fmt = fmt
        self.decode = DECODERS[fmt]
        self.sim_rate_hz = sim_rate_hz
        self._raw: CsvSink | None = None
        self._imu: CsvSink | None = None
        self._events: CsvSink | None = None
        self._last_seq: int | None = None
        self._tdev_last: int | None = None
        self._tdev_offset = 0
        self.extra.update(format=fmt, packets=0, decode_errors=0, lost_packets=0,
                          duplicate_packets=0, reconnections=0, mtu_size=None)

    # ------------------------------------------------------------------
    def _open_outputs(self) -> None:
        self._raw = CsvSink(self.session_dir / "bracelet_raw.csv", ["t_s", "payload_hex"])
        self._imu = CsvSink(self.session_dir / "bracelet_imu.csv", IMU_HEADER)
        self._events = CsvSink(self.session_dir / "bracelet_events.csv", ["t_s", "event", "detail"])

    def close(self) -> None:
        for sink in (self._raw, self._imu, self._events):
            if sink:
                sink.close()

    def _event(self, event: str, detail: str = "") -> None:
        if self._events:
            self._events.write([fmt_t(self.clock.now_s()), event, detail])

    def _unwrap_tdev(self, t_dev: int) -> int:
        """t_dev est sur 32 bits en µs : il reboucle toutes les ~71 min."""
        if self._tdev_last is not None and t_dev < self._tdev_last and self._tdev_last - t_dev > 2**31:
            self._tdev_offset += 2**32
        self._tdev_last = t_dev
        return t_dev + self._tdev_offset

    def on_payload(self, t_s: float, data: bytes) -> None:
        assert self._raw and self._imu
        self.bump("packets")
        self._raw.write([fmt_t(t_s), data.hex()])
        try:
            seq, samples = self.decode(data)
        except (ValueError, struct.error):
            self.bump("decode_errors")
            return
        if seq is not None:
            if self._last_seq is not None:
                d = (seq - self._last_seq) % 65536
                if d == 0:
                    self.bump("duplicate_packets")
                elif d > 1:
                    self.bump("lost_packets", d - 1)
            self._last_seq = seq
        for k, (t_dev, vals) in enumerate(samples):
            t_dev_u = "" if t_dev is None else self._unwrap_tdev(t_dev)
            row = [fmt_t(t_s), "" if seq is None else seq, k, t_dev_u]
            row += [f"{v:.6g}" if isinstance(v, float) else v for v in vals]
            self._imu.write(row)
            self.emit(t_s, vals)

    # ------------------------------------------------------------------
    def run(self) -> None:
        try:
            from bleak import BleakClient, BleakScanner
        except ImportError as exc:
            raise RuntimeError("bleak n'est pas installé (pip install bleak)") from exc
        if not self.notify_uuid or not (self.name or self.address):
            raise RuntimeError("préciser --ble-uuid et --ble-name ou --ble-addr (ou --simulate bracelet)")
        self._open_outputs()
        asyncio.run(self._ble_main(BleakClient, BleakScanner))

    async def _ble_main(self, BleakClient, BleakScanner, max_failures: int = 3) -> None:  # noqa: N803
        # Sans aucune donnée reçue, des échecs répétés (UUID faux, appareil refusant la connexion...) sont une
        # erreur de réglage : on la remonte. Après une première réception, on réessaie sans fin (coupure passagère).
        ever_acquired = False
        failures = 0
        last_error = ""
        while not self.stop_event.is_set():
            target = self.address
            if not target:
                self.status = "recherche"
                target = await BleakScanner.find_device_by_name(self.name, timeout=5.0)
                if target is None:
                    self._event("introuvable", str(self.name))
                    await asyncio.sleep(1.0)
                    continue
            disconnected = asyncio.Event()
            loop = asyncio.get_running_loop()

            def on_disconnect(_client) -> None:
                loop.call_soon_threadsafe(disconnected.set)

            def on_notify(_sender, data: bytearray) -> None:
                self.on_payload(self.clock.now_s(), bytes(data))

            try:
                self.status = "connexion"
                async with BleakClient(target, disconnected_callback=on_disconnect) as client:
                    mtu = getattr(client, "mtu_size", None)
                    self.extra["mtu_size"] = mtu
                    self._event("connecte", f"mtu={mtu}")
                    await client.start_notify(self.notify_uuid, on_notify)
                    self.status = "acquisition"
                    ever_acquired = True
                    while not self.stop_event.is_set() and not disconnected.is_set():
                        await asyncio.sleep(0.1)
                    if not disconnected.is_set():
                        try:
                            await client.stop_notify(self.notify_uuid)
                        except Exception:  # noqa: BLE001
                            pass
            except Exception as exc:  # noqa: BLE001
                last_error = f"{type(exc).__name__}: {exc}"
                self._event("erreur", last_error)
                failures += 1
                if not ever_acquired and failures >= max_failures:
                    raise RuntimeError(f"connexion au bracelet impossible ({failures} essais) : {last_error} "
                                       "— vérifier l'UUID de la caractéristique et que le bracelet est libre")
            if not self.stop_event.is_set():
                self.bump("reconnections")
                self._event("deconnecte", "nouvelle tentative dans 1 s")
                self.status = "reconnexion"
                await asyncio.sleep(1.0)

    def run_simulated(self) -> None:
        import math
        self._open_outputs()
        period = 1.0 / self.sim_rate_hz
        dt_us = int(round(period * 1e6))
        next_t = time.perf_counter()
        n = 0
        self._event("connecte", "simulation")
        while not self.stop_event.is_set():
            next_t += period
            delay = next_t - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            ph = 2 * math.pi * 1.5 * n * period
            sample = (int(800 * math.sin(ph)), int(1600 * math.cos(ph)), 16000 + int(300 * math.sin(2 * ph)),
                      12, -25, 0, 50000 + int(1200 * math.sin(2 * math.pi * 1.2 * n * period)))
            if self.fmt == "v1":
                payload = encode_v1(n, n * dt_us, dt_us, [sample])
            else:
                payload = struct.pack(LEGACY_FMT, *(float(v) for v in sample))
            self.on_payload(self.clock.now_s(), payload)
            n += 1
