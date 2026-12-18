"""Serielle CH9329-Anbindung über den COM-Port des ESP32-S3."""

from __future__ import annotations

import glob
import os
import time
from typing import Protocol

from .errors import MediatorError
from .protocol import (
    CMD_GET_INFO,
    CMD_KB_GENERAL,
    CMD_MS_ABS,
    CMD_MS_REL,
    Ch9329ProtocolError,
    Info,
    abs_mouse_payload,
    encode_frame,
    keyboard_report,
    parse_info,
    rel_mouse_payload,
    response_data,
)

DEFAULT_BAUD_RATE = 9600
DEFAULT_TIMEOUT = 0.6


class SerialTransport(Protocol):
    def write(self, data: bytes) -> None: ...
    def read(self, size: int) -> bytes: ...
    def close(self) -> None: ...


def resolve_serial_port(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    env_port = os.environ.get("CRASHCART_SERIAL_PORT")
    if env_port:
        return env_port
    candidates = sorted(glob.glob("/dev/serial/by-id/usb-1a86_*"))
    if candidates:
        return candidates[0]
    return "/dev/ttyACM0"


class PyserialTransport:
    """Hält den COM-Port dauerhaft offen; DTR/RTS bleiben auf Standard (High)."""

    def __init__(self, port: str | None = None, baud_rate: int = DEFAULT_BAUD_RATE):
        self.port = resolve_serial_port(port)
        self.baud_rate = baud_rate
        try:
            import serial  # lazy: Tests gegen Fake-COM brauchen pyserial nicht
        except ImportError as exc:
            raise MediatorError(
                "pyserial fehlt (z. B. in einer venv mit requirements.txt installieren)",
                "hardware",
            ) from exc
        try:
            self._serial = serial.Serial(
                self.port,
                baudrate=baud_rate,
                timeout=0.05,
                write_timeout=0.5,
                exclusive=True,
            )
        except (serial.SerialException, OSError) as exc:
            raise MediatorError(f"COM-Port {self.port} nicht verfügbar: {exc}", "hardware") from exc

    def write(self, data: bytes) -> None:
        self._serial.write(data)
        self._serial.flush()

    def read(self, size: int) -> bytes:
        return self._serial.read(size)

    def close(self) -> None:
        self._serial.close()


class Ch9329Client:
    def __init__(self, transport: SerialTransport, timeout: float = DEFAULT_TIMEOUT):
        self.transport = transport
        self.timeout = timeout

    def _read_frame(self, deadline: float) -> bytes:
        raw = bytearray()
        while time.monotonic() < deadline:
            chunk = self.transport.read(1)
            if not chunk:
                continue
            raw.extend(chunk)
            if len(raw) >= 2 and raw[0] != 0x57:
                raise Ch9329ProtocolError(f"ungültiger Antwortanfang: {raw[:2].hex(' ')}")
            if len(raw) >= 2 and raw[1] != 0xAB:
                raise Ch9329ProtocolError(f"ungültiger Antwortanfang: {raw[:2].hex(' ')}")
            if len(raw) >= 5 and len(raw) >= 6 + raw[4]:
                return bytes(raw)
        raise Ch9329ProtocolError("keine oder unvollständige Antwort auf CH9329-Befehl")

    def exchange(self, cmd: int, data: bytes = b"", timeout: float | None = None) -> bytes:
        wait = self.timeout if timeout is None else timeout
        try:
            self.transport.write(encode_frame(cmd, data))
            deadline = time.monotonic() + wait
            raw = self._read_frame(deadline)
            return response_data(raw, cmd)
        except (OSError, Ch9329ProtocolError) as exc:
            if isinstance(exc, Ch9329ProtocolError):
                raise
            raise Ch9329ProtocolError(f"Serieller Fehler: {exc}") from exc

    def get_info(self) -> Info:
        return parse_info(self.exchange(CMD_GET_INFO))

    def keyboard(self, modifiers: int, keycodes: list[int] | tuple[int, ...]) -> None:
        self.exchange(CMD_KB_GENERAL, keyboard_report(modifiers, keycodes))

    def abs_mouse(self, buttons: int, x: int, y: int, wheel: int = 0) -> None:
        self.exchange(CMD_MS_ABS, abs_mouse_payload(buttons, x, y, wheel))

    def rel_mouse(self, buttons: int, dx: int, dy: int, wheel: int = 0) -> None:
        self.exchange(CMD_MS_REL, rel_mouse_payload(buttons, dx, dy, wheel))

    def close(self) -> None:
        self.transport.close()


def open_serial_client(port: str | None = None) -> Ch9329Client:
    return Ch9329Client(PyserialTransport(port))
