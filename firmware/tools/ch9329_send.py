#!/usr/bin/env python3
"""Kleines CH9329-UART-Testwerkzeug für Hardwaretests am ESP32-S3."""

from __future__ import annotations

import argparse
import sys
import time

try:
    import serial
except ImportError:  # pragma: no cover - Hinweis für die CLI
    print("pyserial fehlt; z. B. mit 'source ~/esp/esp-idf/export.sh' nutzen", file=sys.stderr)
    raise SystemExit(2) from None

DEFAULT_PORT = "/dev/ttyACM0"
BAUD_RATE = 9600
FRAME_GAP = 0.05

KEYCODES = {
    "a": 0x04, "b": 0x05, "c": 0x06, "d": 0x07, "e": 0x08, "f": 0x09,
    "g": 0x0A, "h": 0x0B, "i": 0x0C, "j": 0x0D, "k": 0x0E, "l": 0x0F,
    "m": 0x10, "n": 0x11, "o": 0x12, "p": 0x13, "q": 0x14, "r": 0x15,
    "s": 0x16, "t": 0x17, "u": 0x18, "v": 0x19, "w": 0x1A, "x": 0x1B,
    "y": 0x1C, "z": 0x1D,
    "enter": 0x28, "esc": 0x29, "backspace": 0x2A, "tab": 0x2B,
    "space": 0x2C, "delete": 0x4C, "right": 0x4F, "left": 0x50,
    "down": 0x51, "up": 0x52,
    "f1": 0x3A, "f2": 0x3B, "f3": 0x3C, "f4": 0x3D, "f5": 0x3E,
    "f6": 0x3F, "f7": 0x40, "f8": 0x41, "f9": 0x42, "f10": 0x43,
    "f11": 0x44, "f12": 0x45,
}


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def make_frame(cmd: int, data: bytes = b"", addr: int = 0) -> bytes:
    body = bytes([0x57, 0xAB, addr, cmd, len(data)]) + data
    return body + bytes([checksum(body)])


def valid_frame(frame: bytes) -> bool:
    return (
        len(frame) >= 6
        and frame[0:2] == b"\x57\xab"
        and len(frame) == 6 + frame[4]
        and checksum(frame[:-1]) == frame[-1]
    )


def send_frame(port: serial.Serial, payload: bytes, expect_reply: bool = True) -> bytes:
    port.reset_input_buffer()
    port.write(payload)
    port.flush()
    if not expect_reply:
        time.sleep(FRAME_GAP)
        return b""
    deadline = time.monotonic() + 0.5
    reply = b""
    while time.monotonic() < deadline:
        chunk = port.read(1)
        if not chunk:
            continue
        reply += chunk
        if len(reply) >= 2 and reply[0:2] != b"\x57\xab":
            break
        if len(reply) >= 5 and len(reply) >= 6 + reply[4]:
            break
    return reply


def response_status(reply: bytes, request_cmd: int) -> int | None:
    """Gibt den Statuscode zurück, oder None bei ungültiger/fehlender Antwort."""
    if not valid_frame(reply) or reply[4] != 1:
        return None
    if reply[3] not in (request_cmd | 0x80, request_cmd | 0xC0):
        return None
    if reply[3] == (request_cmd | 0x80) and reply[5] != 0:
        return None
    return reply[5]


def keyboard_report(mods: int, keycode: int | None) -> bytes:
    keys = [0] * 6
    if keycode is not None:
        keys[0] = keycode
    return bytes([mods, 0x00, *keys])


def cmd_info(args: argparse.Namespace) -> int:
    with serial.Serial(args.port, BAUD_RATE, timeout=0.02) as port:
        reply = send_frame(port, make_frame(0x01))
    if not valid_frame(reply) or reply[3] != 0x81 or reply[4] != 8:
        print(f"unerwartete Antwort: {reply.hex(' ')}", file=sys.stderr)
        return 1
    version, usb, leds, sleep = reply[5], reply[6], reply[7], reply[8]
    print(
        f"version=0x{version:02x} usb_ready={usb == 1} "
        f"leds=0x{leds:02x} sleep=0x{sleep:02x} raw={reply.hex(' ')}"
    )
    return 0


def cmd_key(args: argparse.Namespace) -> int:
    name = args.key.lower()
    if name not in KEYCODES:
        print(f"unbekannte Taste: {args.key}", file=sys.stderr)
        return 2
    keycode = KEYCODES[name]
    with serial.Serial(args.port, BAUD_RATE, timeout=0.02) as port:
        down = send_frame(port, make_frame(0x02, keyboard_report(0, keycode)))
        time.sleep(args.hold)
        up = send_frame(port, make_frame(0x02, keyboard_report(0, None)))
    print(f"down={down.hex(' ')} up={up.hex(' ')}")
    if response_status(down, 0x02) != 0 or response_status(up, 0x02) != 0:
        print("Tastenbefehl wurde nicht bestätigt", file=sys.stderr)
        return 1
    return 0


def cmd_repeat(args: argparse.Namespace) -> int:
    name = args.key.lower()
    if name not in KEYCODES:
        print(f"unbekannte Taste: {args.key}", file=sys.stderr)
        return 2
    keycode = KEYCODES[name]
    deadline = time.monotonic() + args.duration
    count = 0
    failed = False
    release = b""
    with serial.Serial(args.port, BAUD_RATE, timeout=0.02) as port:
        try:
            while time.monotonic() < deadline:
                down = send_frame(port, make_frame(0x02, keyboard_report(0, keycode)))
                time.sleep(args.hold)
                up = send_frame(port, make_frame(0x02, keyboard_report(0, None)))
                count += 1
                if response_status(down, 0x02) != 0 or response_status(up, 0x02) != 0:
                    failed = True
                    break
                time.sleep(args.interval)
        finally:
            release = send_frame(port, make_frame(0x02, keyboard_report(0, None)))
    if failed or response_status(release, 0x02) != 0:
        print(f"Wiederholung fehlgeschlagen nach {count} Versuchen", file=sys.stderr)
        return 1
    print(f"{count} Wiederholungen von {name}")
    return 0


def cmd_raw(args: argparse.Namespace) -> int:
    payload = bytes.fromhex(args.hex)
    with serial.Serial(args.port, BAUD_RATE, timeout=0.02) as port:
        reply = send_frame(port, payload, expect_reply=not args.no_reply)
    if args.no_reply:
        print("(keine Antwort erwartet)")
        return 0
    print(reply.hex(" ") if reply else "(keine Antwort)")
    if not valid_frame(reply):
        print("ungültige oder fehlende Antwort", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=DEFAULT_PORT)
    sub = parser.add_subparsers(dest="command", required=True)

    info = sub.add_parser("info", help="GET_INFO abfragen")
    info.set_defaults(func=cmd_info)

    key = sub.add_parser("key", help="eine Taste tippen")
    key.add_argument("key")
    key.add_argument("--hold", type=float, default=0.05)
    key.set_defaults(func=cmd_key)

    repeat = sub.add_parser("repeat", help="eine Taste über einen Zeitraum wiederholt drücken")
    repeat.add_argument("key")
    repeat.add_argument("--duration", type=float, default=8.0)
    repeat.add_argument("--interval", type=float, default=0.15)
    repeat.add_argument("--hold", type=float, default=0.05)
    repeat.set_defaults(func=cmd_repeat)

    raw = sub.add_parser("raw", help="ein vollständiges Frame senden")
    raw.add_argument("hex")
    raw.add_argument("--no-reply", action="store_true")
    raw.set_defaults(func=cmd_raw)

    args = parser.parse_args()
    try:
        return args.func(args)
    except serial.SerialException as exc:
        print(f"UART-Fehler: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
