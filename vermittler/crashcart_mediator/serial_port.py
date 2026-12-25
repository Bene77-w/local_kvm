"""Serielle CH9329-Anbindung über den COM-Port des ESP32-S3."""

from __future__ import annotations

import glob
import os
import termios
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Protocol

from .errors import MediatorError
from .protocol import (
    CMD_GET_INFO,
    CMD_KB_GENERAL,
    CMD_MS_ABS,
    CMD_MS_REL,
    HEADER,
    Ch9329ProtocolError,
    Info,
    abs_mouse_payload,
    checksum,
    encode_frame,
    keyboard_report,
    parse_info,
    rel_mouse_payload,
    response_data,
)

DEFAULT_BAUD_RATE = 115200  # muss zu UART_BAUD_RATE der Firmware passen
DEFAULT_TIMEOUT = 0.6


class SerialTransport(Protocol):
    def write(self, data: bytes) -> None: ...
    def read(self, size: int) -> bytes: ...
    def discard_input(self) -> None: ...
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
    """Hält den COM-Port offen; DTR/RTS bleiben auf Standard (High).

    Ein abgezogenes Kabel macht den offenen Deskriptor dauerhaft unbrauchbar. Der
    betroffene Befehl scheitert dann mit OSError, der nächste öffnet den Port neu.
    """

    def __init__(self, port: str | None = None, baud_rate: int = DEFAULT_BAUD_RATE):
        # Einmal auflösen: ohne Kabel fehlt der by-id-Pfad, und der Ersatzpfad
        # /dev/ttyACM0 könnte dann ein fremdes Gerät sein.
        self.port = resolve_serial_port(port)
        self.baud_rate = baud_rate
        self._serial: Any = self._open()

    def _open(self) -> Any:
        try:
            import serial  # lazy: Tests gegen Fake-COM brauchen pyserial nicht
        except ImportError as exc:
            raise MediatorError(
                "pyserial fehlt (z. B. in einer venv mit requirements.txt installieren)",
                "hardware",
            ) from exc
        try:
            return serial.Serial(
                self.port,
                baudrate=self.baud_rate,
                timeout=0.05,
                write_timeout=0.5,
                exclusive=True,
            )
        except (OSError, termios.error) as exc:
            raise MediatorError(f"COM-Port {self.port} nicht verfügbar: {exc}", "hardware") from exc

    @contextmanager
    def _connected(self) -> Iterator[Any]:
        if self._serial is None:
            self._serial = self._open()
        try:
            yield self._serial
        except (OSError, termios.error) as exc:  # termios.error ist kein OSError
            self.close()
            raise OSError(
                f"Verbindung zu {self.port} verloren, der nächste Befehl öffnet sie neu: {exc}"
            ) from exc

    def write(self, data: bytes) -> None:
        with self._connected() as port:
            port.write(data)
            port.flush()

    def read(self, size: int) -> bytes:
        with self._connected() as port:
            return port.read(size)

    def discard_input(self) -> None:
        with self._connected() as port:
            port.reset_input_buffer()

    def close(self) -> None:
        port, self._serial = self._serial, None
        if port is not None:
            try:
                port.close()
            except OSError:
                pass  # Gerät ist schon weg


class Ch9329Client:
    def __init__(self, transport: SerialTransport, timeout: float = DEFAULT_TIMEOUT):
        self.transport = transport
        self.timeout = timeout

    def _read_response(self, request_cmd: int, deadline: float) -> bytes:
        """Liest bis zur Deadline die Antwort auf request_cmd.

        Störbytes, Frames mit falscher Prüfsumme und verspätete Antworten auf
        frühere Befehle werden übersprungen, damit ein einzelnes Störbyte den
        Antworttakt nicht dauerhaft verschiebt.
        """
        expected_cmds = {request_cmd | 0x80, request_cmd | 0xC0}
        buffer = bytearray()
        while time.monotonic() < deadline:
            chunk = self.transport.read(1)
            if not chunk:
                continue
            buffer.extend(chunk)
            while True:
                start = buffer.find(HEADER)
                if start < 0:
                    # Ein einzelnes 0x57 am Ende kann der Anfang des Headers sein.
                    keep = 1 if buffer.endswith(HEADER[:1]) else 0
                    del buffer[: len(buffer) - keep]
                    break
                del buffer[:start]
                if len(buffer) < 5 or len(buffer) < 6 + buffer[4]:
                    break
                total = 6 + buffer[4]
                frame = bytes(buffer[:total])
                if checksum(frame[:-1]) != frame[-1]:
                    del buffer[:1]  # beschädigt: ab dem nächsten Byte neu suchen
                    continue
                del buffer[:total]
                if frame[3] in expected_cmds:
                    return frame
        raise Ch9329ProtocolError("keine oder unvollständige Antwort auf CH9329-Befehl")

    def exchange(self, cmd: int, data: bytes = b"", timeout: float | None = None) -> bytes:
        wait = self.timeout if timeout is None else timeout
        try:
            # Was vor dem Befehl im Puffer liegt, gehört zu keinem offenen Befehl;
            # eine späte Antwort mit gleichem cmd würde sonst als Bestätigung gelten.
            self.transport.discard_input()
            self.transport.write(encode_frame(cmd, data))
            raw = self._read_response(cmd, time.monotonic() + wait)
            return response_data(raw, cmd)
        except OSError as exc:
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
