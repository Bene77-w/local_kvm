"""Capture-Stick-Zugriff über einen dauerhaft laufenden ustreamer."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Protocol

from PIL import Image

from .errors import MediatorError, NoSignalError
from .lifetime import die_with_parent

DEFAULT_CAPTURE_DEVICE = "/dev/v4l/by-id/usb-MACROSILICON_USB_Video-video-index0"
DEFAULT_USTREAMER = "ustreamer"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080


class Capture(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def fetch(self, timeout: float = 3.0) -> Image.Image: ...


class UstreamerCapture:
    """Hält den MS2109 über ustreamer offen und holt Snapshots per HTTP."""

    def __init__(
        self,
        device: str | None = None,
        binary: str | None = None,
        host: str = DEFAULT_HOST,
        port: int | None = None,
        startup_timeout: float = 5.0,
    ):
        self.device = device or os.environ.get("CRASHCART_CAPTURE_DEVICE", DEFAULT_CAPTURE_DEVICE)
        self.binary = binary or os.environ.get("CRASHCART_USTREAMER", DEFAULT_USTREAMER)
        self.host = host
        self.port = int(port or os.environ.get("CRASHCART_USTREAMER_PORT", DEFAULT_PORT))
        self.startup_timeout = startup_timeout
        self._process: subprocess.Popen[bytes] | None = None

    @property
    def snapshot_url(self) -> str:
        return f"http://{self.host}:{self.port}/snapshot"

    def command(self) -> list[str]:
        return [
            self.binary,
            f"--device={self.device}",
            "--format=MJPEG",
            "--resolution=1920x1080",
            "--desired-fps=30",
            f"--host={self.host}",
            f"--port={self.port}",
        ]

    def start(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        if not Path(self.device).exists():
            raise MediatorError(f"Capture-Gerät nicht gefunden: {self.device}", "hardware")
        if not os.access(self.device, os.R_OK | os.W_OK):
            raise MediatorError(f"Capture-Gerät nicht lesbar/schreibbar: {self.device}", "hardware")
        resolved = shutil.which(self.binary) if not os.path.isabs(self.binary) else self.binary
        if not resolved or not Path(resolved).exists():
            raise MediatorError(f"ustreamer nicht gefunden: {self.binary}", "hardware")
        try:
            process = subprocess.Popen(
                [resolved, *self.command()[1:]],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                preexec_fn=die_with_parent,
            )
        except OSError as exc:
            raise MediatorError(f"ustreamer-Start fehlgeschlagen: {exc}", "hardware") from exc
        self._process = process

        deadline = time.monotonic() + self.startup_timeout
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                self.stop()
                raise MediatorError(
                    f"ustreamer wurde beendet (Exit-Code {process.returncode})",
                    "hardware",
                )
            try:
                # Auch ein Offline-Bild zählt: fehlendes HDMI-Signal ist kein Hardwaredefekt.
                raw, _online = self._snapshot_bytes(0.5)
                Image.open(io.BytesIO(raw)).verify()
            except Exception as exc:  # noqa: BLE001 - Startphase: Retry bis Timeout
                if process.poll() is not None:
                    self.stop()
                    raise MediatorError(
                        f"ustreamer wurde beendet (Exit-Code {process.returncode}): {exc}",
                        "hardware",
                    ) from exc
                last_error = exc
                time.sleep(0.1)
                continue
            if process.poll() is not None:
                self.stop()
                raise MediatorError(
                    f"ustreamer wurde beendet (Exit-Code {process.returncode})",
                    "hardware",
                )
            return
        self.stop()
        raise MediatorError(f"Capture-Stick liefert kein Bild: {last_error}", "hardware")

    def stop(self) -> None:
        process = self._process
        self._process = None
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1.0)

    def _snapshot_bytes(self, timeout: float) -> tuple[bytes, bool]:
        """Liefert JPEG-Daten und ob ustreamer ein echtes Eingangssignal meldet."""
        try:
            with urllib.request.urlopen(self.snapshot_url, timeout=max(0.1, timeout)) as response:
                headers = response.headers
                data = response.read()
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise MediatorError(f"kein Snapshot von ustreamer: {exc}", "hardware") from exc
        online = headers.get("X-UStreamer-Online")
        if online is None:
            raise MediatorError(
                f"Snapshot auf {self.snapshot_url} stammt nicht von ustreamer", "hardware"
            )
        if not data:
            raise MediatorError("ustreamer lieferte leeren Snapshot", "hardware")
        return data, online.strip().lower() == "true"

    def fetch(self, timeout: float = 3.0) -> Image.Image:
        if self._process is None or self._process.poll() is not None:
            raise MediatorError("ustreamer läuft nicht", "hardware")
        raw, online = self._snapshot_bytes(timeout)
        if not online:
            raise NoSignalError("ustreamer meldet kein Eingangssignal (offline)")
        try:
            image = Image.open(io.BytesIO(raw)).convert("RGB")
            image.load()
        except Exception as exc:  # noqa: BLE001 - kaputte JPEG-Frames abfangen
            raise MediatorError(f"Snapshot ist kein gültiges Bild: {exc}", "hardware") from exc
        return image
