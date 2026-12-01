"""Caméra : vidéo MP4 + horodatage de chaque image.

L'horodatage est pris à la sortie de cap.read(), sur l'horloge de session.
OpenCV ne fournit pas d'horodatage fiable pour une caméra en direct ; il reste
une latence inconnue (capteur, USB, tampon du pilote), à mesurer avec le geste
de synchronisation.

La lecture et l'encodage sont dans deux fils séparés, reliés par une file :
si l'encodage prend du retard, la capture continue et les images en trop
sont comptées comme perdues au lieu de ralentir la capture.
"""
from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .common import BaseWorker, CsvSink, SessionClock, fmt_t

TIMESTAMP_HEADER = ["video_frame", "capture_index", "t_s"]


class CameraWorker(BaseWorker):
    stream = "camera"

    def __init__(self, session_dir: Path, clock: SessionClock, stop_event: threading.Event,
                 simulate: bool = False, cam_index: int = 0, fps: float = 30.0,
                 width: int | None = None, height: int | None = None,
                 queue_size: int = 120) -> None:
        super().__init__(session_dir, clock, stop_event, simulate)
        self.cam_index = cam_index
        self.fps = fps
        self.width = width
        self.height = height
        self.queue_size = queue_size
        self.video_path = session_dir / "camera.mp4"
        self.ts_path = session_dir / "camera_timestamps.csv"
        self.extra.update(dropped_frames=0)

    # ------------------------------------------------------------------
    def run(self) -> None:
        cap = cv2.VideoCapture(self.cam_index)
        if not cap.isOpened():
            raise RuntimeError(
                f"caméra {self.cam_index} introuvable (pour tester sans caméra : --simulate camera)")
        try:
            cap.set(cv2.CAP_PROP_FPS, self.fps)
            if self.width:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            if self.height:
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            self.extra["fps_reported_by_driver"] = cap.get(cv2.CAP_PROP_FPS)
            self._record(cap.read)
        finally:
            cap.release()

    def run_simulated(self) -> None:
        w, h = self.width or 320, self.height or 240
        period = 1.0 / self.fps
        next_t = time.perf_counter()
        n = 0

        def fake_read() -> tuple[bool, np.ndarray]:
            nonlocal next_t, n
            next_t += period
            delay = next_t - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            img = np.zeros((h, w, 3), dtype=np.uint8)
            x = int((n * 4) % max(1, w - 40))
            cv2.rectangle(img, (x, h // 2 - 20), (x + 40, h // 2 + 20), (0, 200, 255), -1)
            cv2.putText(img, f"SIMULATION {n}", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
            n += 1
            return True, img

        self._record(fake_read)

    # ------------------------------------------------------------------
    def _record(self, read: Callable[[], tuple[bool, np.ndarray]]) -> None:
        ok, frame = read()
        if not ok:
            raise RuntimeError("la caméra ne renvoie aucune image")
        t_first = self.clock.now_s()
        h, w = frame.shape[:2]
        self.extra.update(width=w, height=h)

        writer = cv2.VideoWriter(str(self.video_path), cv2.VideoWriter_fourcc(*"mp4v"), float(self.fps), (w, h))
        if not writer.isOpened():
            raise RuntimeError(f"impossible de créer {self.video_path.name}")
        sink = CsvSink(self.ts_path, TIMESTAMP_HEADER)
        frames: queue.Queue = queue.Queue(maxsize=self.queue_size)

        def encoder() -> None:
            video_idx = 0
            while True:
                item = frames.get()
                if item is None:
                    break
                cap_idx, t_s, img = item
                writer.write(img)
                sink.write([video_idx, cap_idx, fmt_t(t_s)])
                video_idx += 1
            self.extra["video_frames_written"] = video_idx

        enc = threading.Thread(target=encoder, name="camera-encoder", daemon=False)
        enc.start()
        self.status = "simulation" if self.simulated else "acquisition"
        cap_idx = 0
        last_ok = time.monotonic()
        pending: tuple | None = (cap_idx, t_first, frame)
        try:
            while True:
                if pending is not None:
                    try:
                        frames.put_nowait(pending)
                    except queue.Full:
                        self.bump("dropped_frames")
                    self.emit(pending[1], (pending[0], pending[2]))
                    pending = None
                if self.stop_event.is_set():
                    break
                ok, frame = read()
                t_s = self.clock.now_s()
                if not ok:
                    if time.monotonic() - last_ok > 2.0:
                        raise RuntimeError("la caméra ne renvoie plus d'images depuis 2 s (déconnectée ?)")
                    time.sleep(0.005)
                    continue
                last_ok = time.monotonic()
                cap_idx += 1
                pending = (cap_idx, t_s, frame)
        finally:
            frames.put(None)
            enc.join()
            writer.release()
            sink.close()
            self.extra["captured_frames"] = cap_idx + 1
