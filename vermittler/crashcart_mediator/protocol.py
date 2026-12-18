"""CH9329-UART-Protokoll: Frames bauen, prüfen und Antworten auswerten."""

from __future__ import annotations

from dataclasses import dataclass

HEADER = b"\x57\xab"
DEFAULT_ADDR = 0x00
MAX_DATA = 64

CMD_GET_INFO = 0x01
CMD_KB_GENERAL = 0x02
CMD_KB_MEDIA = 0x03
CMD_MS_ABS = 0x04
CMD_MS_REL = 0x05
CMD_GET_PARA_CFG = 0x08
CMD_SET_PARA_CFG = 0x09
CMD_GET_USB_STRING = 0x0A
CMD_SET_USB_STRING = 0x0B
CMD_SET_DEFAULT_CFG = 0x0C
CMD_RESET = 0x0F

STATUS_OK = 0x00
STATUS_NAMES = {
    0xE1: "Timeout beim Empfang",
    0xE2: "falscher Header",
    0xE3: "unbekannter Befehl",
    0xE4: "Prüfsumme falsch",
    0xE5: "Parameterfehler",
    0xE6: "Ausführung fehlgeschlagen",
}

MOD_LCTRL = 0x01
MOD_LSHIFT = 0x02
MOD_LALT = 0x04
MOD_LGUI = 0x08
MOD_RCTRL = 0x10
MOD_RSHIFT = 0x20
MOD_RALT = 0x40
MOD_RGUI = 0x80

MAX_ABS = 4095


class Ch9329Error(Exception):
    """Basisklasse für Protokoll- und Gerätefehler."""


class Ch9329ProtocolError(Ch9329Error):
    """Antwort fehlt, ist unvollständig oder hat ein ungültiges Format."""


class Ch9329StatusError(Ch9329Error):
    """Die Firmware hat einen Fehlerstatus (E1–E6) gemeldet."""

    def __init__(self, status: int, message: str | None = None):
        self.status = status
        name = STATUS_NAMES.get(status, "unbekannter Fehler")
        super().__init__(message or f"CH9329-Fehler 0x{status:02X}: {name}")


@dataclass(frozen=True)
class Frame:
    addr: int
    cmd: int
    data: bytes


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def encode_frame(cmd: int, data: bytes = b"", addr: int = DEFAULT_ADDR) -> bytes:
    if not 0 <= cmd <= 0xFF:
        raise ValueError("CMD außerhalb 0..255")
    if len(data) > MAX_DATA:
        raise ValueError("CH9329-Nutzdaten länger als 64 Bytes")
    body = bytes([0x57, 0xAB, addr & 0xFF, cmd, len(data)]) + bytes(data)
    return body + bytes([checksum(body)])


def parse_frame(raw: bytes) -> Frame:
    if len(raw) < 6:
        raise Ch9329ProtocolError(f"Frame zu kurz ({len(raw)} Bytes)")
    if raw[:2] != HEADER:
        raise Ch9329ProtocolError(f"falscher Header: {raw[:2].hex(' ')}")
    length = raw[4]
    expected = 6 + length
    if len(raw) != expected:
        raise Ch9329ProtocolError(
            f"Frame-Länge {len(raw)} passt nicht zu LEN={length} (erwartet {expected})"
        )
    if checksum(raw[:-1]) != raw[-1]:
        raise Ch9329ProtocolError("Prüfsumme der Antwort falsch")
    return Frame(addr=raw[2], cmd=raw[3], data=bytes(raw[5:5 + length]))


def response_data(raw: bytes, request_cmd: int) -> bytes:
    """Wertet eine Antwort auf request_cmd aus und liefert die Nutzdaten."""
    frame = parse_frame(raw)
    if request_cmd == CMD_GET_INFO:
        if frame.cmd == (CMD_GET_INFO | 0x80) and len(frame.data) == 8:
            return frame.data
        if frame.cmd == (CMD_GET_INFO | 0xC0) and len(frame.data) == 1:
            raise Ch9329StatusError(frame.data[0])
        raise Ch9329ProtocolError(
            f"unerwartete GET_INFO-Antwort: CMD=0x{frame.cmd:02X} LEN={len(frame.data)}"
        )
    if frame.cmd == (request_cmd | 0x80):
        if len(frame.data) != 1:
            raise Ch9329ProtocolError(
                f"Erfolgsantwort auf 0x{request_cmd:02X} hat LEN={len(frame.data)}"
            )
        if frame.data[0] != STATUS_OK:
            raise Ch9329StatusError(frame.data[0])
        return frame.data
    if frame.cmd == (request_cmd | 0xC0):
        if len(frame.data) != 1:
            raise Ch9329ProtocolError(
                f"Fehlerantwort auf 0x{request_cmd:02X} hat LEN={len(frame.data)}"
            )
        raise Ch9329StatusError(frame.data[0])
    raise Ch9329ProtocolError(
        f"Antwort CMD=0x{frame.cmd:02X} passt nicht zu Anfrage 0x{request_cmd:02X}"
    )


def keyboard_report(modifiers: int, keycodes: list[int] | tuple[int, ...]) -> bytes:
    if not 0 <= modifiers <= 0xFF:
        raise ValueError("Modifier-Maske außerhalb 0..255")
    if len(keycodes) > 6:
        raise ValueError("Boot-Keyboard unterstützt höchstens 6 Tasten gleichzeitig")
    keys = [int(k) & 0xFF for k in keycodes]
    if any(k == 0 for k in keys):
        raise ValueError("Keycode 0 ist reserviert (leerer Slot)")
    keys += [0] * (6 - len(keys))
    return bytes([modifiers & 0xFF, 0x00, *keys])


def abs_mouse_payload(buttons: int, x: int, y: int, wheel: int = 0) -> bytes:
    if not 0 <= buttons <= 0x07:
        raise ValueError("Maus-Buttons außerhalb 0..7")
    if not 0 <= x <= MAX_ABS or not 0 <= y <= MAX_ABS:
        raise ValueError(f"Absolute Mauskoordinaten außerhalb 0..{MAX_ABS}")
    if not -128 <= wheel <= 127:
        raise ValueError("Wheel außerhalb -128..127")
    return bytes([
        0x02,
        buttons,
        x & 0xFF,
        (x >> 8) & 0xFF,
        y & 0xFF,
        (y >> 8) & 0xFF,
        wheel & 0xFF,
    ])


def rel_mouse_payload(buttons: int, dx: int, dy: int, wheel: int = 0) -> bytes:
    if not 0 <= buttons <= 0x07:
        raise ValueError("Maus-Buttons außerhalb 0..7")
    if not -127 <= dx <= 127 or not -127 <= dy <= 127:
        raise ValueError("Relative Mausbewegung außerhalb -127..127")
    if not -128 <= wheel <= 127:
        raise ValueError("Wheel außerhalb -128..127")
    return bytes([
        0x01,
        buttons,
        dx & 0xFF,
        dy & 0xFF,
        wheel & 0xFF,
    ])


@dataclass(frozen=True)
class Info:
    version: int
    usb_ready: bool
    leds: int
    sleeping: bool
    raw: bytes

    def as_dict(self) -> dict:
        return {
            "version": f"0x{self.version:02x}",
            "usb_ready": self.usb_ready,
            "leds": self.leds,
            "sleeping": self.sleeping,
        }


def parse_info(data: bytes) -> Info:
    if len(data) != 8:
        raise Ch9329ProtocolError(f"GET_INFO lieferte {len(data)} statt 8 Bytes")
    return Info(
        version=data[0],
        usb_ready=data[1] == 0x01,
        leds=data[2] & 0x07,
        sleeping=data[3] == 0x03,
        raw=data,
    )
