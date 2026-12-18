"""Fake-COM-Port und Fake-Capture für Tests ohne Hardware."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PIL import Image

from crashcart_mediator.capture import Capture
from crashcart_mediator.errors import MediatorError
from crashcart_mediator.protocol import (
    CMD_GET_INFO,
    CMD_KB_GENERAL,
    CMD_MS_ABS,
    CMD_MS_REL,
    Ch9329ProtocolError,
    checksum,
    encode_frame,
    parse_frame,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def fixture_image(name: str) -> Image.Image:
    return Image.open(FIXTURES / name).convert("RGB")


class FakeCh9329ComPort:
    """Simuliert die Firmware am COM-Port inklusive Antwortrahmen."""

    def __init__(self, usb_ready: bool = True):
        self.usb_ready = usb_ready
        self.received_frames: list[bytes] = []
        self.parsed_commands: list[tuple[int, bytes]] = []
        self.keyboard_reports: list[bytes] = []
        self.abs_reports: list[bytes] = []
        self.rel_reports: list[bytes] = []
        self._response = bytearray()
        self._noise = bytearray()
        self.fail_when: Callable[[int, bytes], bool] | None = None
        self.e6_when: Callable[[int, bytes], bool] | None = None
        self.closed = False

    def inject_line_noise(self, data: bytes) -> None:
        """Störbytes, die mit der Antwort auf den nächsten Befehl eintreffen."""
        self._noise.extend(data)

    def inject_stale_input(self, data: bytes) -> None:
        """Bytes, die schon vor dem nächsten Befehl im Empfangspuffer liegen."""
        self._response.extend(data)

    def discard_input(self) -> None:
        self._response.clear()

    def write(self, data: bytes) -> None:
        raw = bytes(data)
        self.received_frames.append(raw)
        self._response.extend(self._noise)
        self._noise.clear()
        frame = parse_frame(raw)
        cmd, payload = frame.cmd, frame.data
        if self.fail_when is not None and self.fail_when(cmd, payload):
            raise Ch9329ProtocolError("injizierter Transportfehler")
        self.parsed_commands.append((cmd, payload))
        if self.e6_when is not None and self.e6_when(cmd, payload):
            self._response.extend(encode_frame(cmd | 0xC0, bytes([0xE6])))
            return
        if cmd == CMD_GET_INFO:
            info = bytes([
                0x31,
                0x01 if self.usb_ready else 0x00,
                0x00,
                0x00,
                0, 0, 0, 0,
            ])
            self._response.extend(encode_frame(0x81, info))
            return
        if not self.usb_ready and cmd in (CMD_KB_GENERAL, CMD_MS_ABS, CMD_MS_REL):
            self._response.extend(encode_frame(cmd | 0xC0, bytes([0xE6])))
            return
        if cmd == CMD_KB_GENERAL:
            if len(payload) != 8 or payload[1] != 0:
                self._response.extend(encode_frame(cmd | 0xC0, bytes([0xE5])))
                return
            self.keyboard_reports.append(payload)
            self._response.extend(encode_frame(cmd | 0x80, bytes([0x00])))
            return
        if cmd == CMD_MS_ABS:
            if len(payload) != 7 or payload[0] != 0x02:
                self._response.extend(encode_frame(cmd | 0xC0, bytes([0xE5])))
                return
            self.abs_reports.append(payload)
            self._response.extend(encode_frame(cmd | 0x80, bytes([0x00])))
            return
        if cmd == CMD_MS_REL:
            if len(payload) != 5 or payload[0] != 0x01:
                self._response.extend(encode_frame(cmd | 0xC0, bytes([0xE5])))
                return
            self.rel_reports.append(payload)
            self._response.extend(encode_frame(cmd | 0x80, bytes([0x00])))
            return
        self._response.extend(encode_frame(cmd | 0xC0, bytes([0xE3])))

    def read(self, size: int) -> bytes:
        if not self._response:
            return b""
        chunk = bytes(self._response[:size])
        del self._response[:size]
        return chunk

    def close(self) -> None:
        self.closed = True


class FakeCapture:
    def __init__(self, frames: list[Image.Image] | None = None, repeat_last: bool = True):
        self.frames = list(frames or [])
        self.repeat_last = repeat_last
        self.current: Image.Image | None = self.frames[-1] if (self.frames and repeat_last) else None
        self.calls = 0
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def set(self, image: Image.Image) -> None:
        self.current = image

    def fetch(self, timeout: float = 3.0) -> Image.Image:
        self.calls += 1
        if self.frames:
            image = self.frames.pop(0)
            if self.repeat_last:
                self.current = image
            return image
        if self.current is not None:
            return self.current
        raise MediatorError("keine Frames", "hardware")


def make_daemon_mediator(tmpdir: str | Path, frames: list[Image.Image] | None = None, usb_ready: bool = True):
    from crashcart_mediator.mediator import Mediator
    from crashcart_mediator.serial_port import Ch9329Client

    port = FakeCh9329ComPort(usb_ready=usb_ready)
    client = Ch9329Client(port)
    capture = FakeCapture(frames)
    mediator = Mediator(client, capture, tmpdir)
    return mediator, port, capture
