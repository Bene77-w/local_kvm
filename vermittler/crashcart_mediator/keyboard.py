"""Tastaturlayouts (US/DE) und Tastenangaben für den Vermittler."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from .protocol import (
    MOD_LALT,
    MOD_LCTRL,
    MOD_LGUI,
    MOD_LSHIFT,
    MOD_RALT,
    MOD_RCTRL,
    MOD_RGUI,
    MOD_RSHIFT,
)

MODIFIERS = {
    "ctrl": MOD_LCTRL,
    "control": MOD_LCTRL,
    "lctrl": MOD_LCTRL,
    "rctrl": MOD_RCTRL,
    "rightctrl": MOD_RCTRL,
    "shift": MOD_LSHIFT,
    "lshift": MOD_LSHIFT,
    "rshift": MOD_RSHIFT,
    "rightshift": MOD_RSHIFT,
    "alt": MOD_LALT,
    "lalt": MOD_LALT,
    "altgr": MOD_RALT,
    "ralt": MOD_RALT,
    "rightalt": MOD_RALT,
    "meta": MOD_LGUI,
    "super": MOD_LGUI,
    "win": MOD_LGUI,
    "gui": MOD_LGUI,
    "cmd": MOD_LGUI,
    "lwin": MOD_LGUI,
    "rwin": MOD_RGUI,
    "rightwin": MOD_RGUI,
}

KEY_TOKENS = {
    "enter": 0x28,
    "return": 0x28,
    "esc": 0x29,
    "escape": 0x29,
    "backspace": 0x2A,
    "bksp": 0x2A,
    "tab": 0x2B,
    "space": 0x2C,
    "minus": 0x2D,
    "equal": 0x2E,
    "leftbracket": 0x2F,
    "rightbracket": 0x30,
    "backslash": 0x31,
    "semicolon": 0x33,
    "apostrophe": 0x34,
    "quote": 0x34,
    "grave": 0x35,
    "backtick": 0x35,
    "comma": 0x36,
    "period": 0x37,
    "dot": 0x37,
    "slash": 0x38,
    "capslock": 0x39,
    "f1": 0x3A,
    "f2": 0x3B,
    "f3": 0x3C,
    "f4": 0x3D,
    "f5": 0x3E,
    "f6": 0x3F,
    "f7": 0x40,
    "f8": 0x41,
    "f9": 0x42,
    "f10": 0x43,
    "f11": 0x44,
    "f12": 0x45,
    "printscreen": 0x46,
    "scrolllock": 0x47,
    "pause": 0x48,
    "insert": 0x49,
    "home": 0x4A,
    "pageup": 0x4B,
    "delete": 0x4C,
    "del": 0x4C,
    "end": 0x4D,
    "pagedown": 0x4E,
    "right": 0x4F,
    "left": 0x50,
    "down": 0x51,
    "up": 0x52,
    "numlock": 0x53,
    # Ziffernblock: viele BIOS ändern Werte mit kpplus/kpminus.
    "kpdivide": 0x54,
    "kpmultiply": 0x55,
    "kpminus": 0x56,
    "kpplus": 0x57,
    "kpenter": 0x58,
    **{f"kp{digit}": 0x59 + (digit - 1) % 10 for digit in range(10)},
    "kpdot": 0x63,
    "nonusbackslash": 0x64,
    "menu": 0x65,
    "application": 0x65,
    # Controllertasten der PS4, gemessen an Systemsoftware 13.52. L1–R3 haben keine Taste.
    "cross": 0x28,
    "circle": 0x29,
    "triangle": 0x3A,
    "square": 0x3B,
    "options": 0x3C,
    "share": 0x46,
    "ps": 0x48,
}

Chords = tuple[tuple[int, int], ...]

_LETTERS = {chr(ord("a") + i): 0x04 + i for i in range(26)}
_BASE_KEYS = {
    **{str(digit): 0x1E + (digit - 1) % 10 for digit in range(10)},
    " ": 0x2C, "\n": 0x28, "\t": 0x2B,
}


def _build_layout(
    letters: dict[str, int], keys: dict[int, dict[str, int]], dead: dict[str, Chords]
) -> Mapping[str, Chords]:
    """Baut eine Zeichentabelle aus Buchstaben, Ziffern und Zeichen je Modifier."""
    table: dict[str, Chords] = {ch: ((0, usage),) for ch, usage in {**_BASE_KEYS, **letters}.items()}
    table.update({ch.upper(): ((MOD_LSHIFT, usage),) for ch, usage in letters.items()})
    for mods, chars in keys.items():
        table.update({ch: ((mods, usage),) for ch, usage in chars.items()})
    table.update(dead)
    return MappingProxyType(table)


_SHIFTED_DIGITS_US = dict(zip("!@#$%^&*()", range(0x1E, 0x28), strict=True))
_SHIFTED_DIGITS_DE = dict(zip('!"§$%&/()=', range(0x1E, 0x28), strict=True))
_SPACE = (0, 0x2C)

LAYOUTS = {
    "us": _build_layout(
        _LETTERS,
        {
            0: {"-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30, "\\": 0x31,
                ";": 0x33, "'": 0x34, "`": 0x35, ",": 0x36, ".": 0x37, "/": 0x38},
            MOD_LSHIFT: {"_": 0x2D, "+": 0x2E, "{": 0x2F, "}": 0x30, "|": 0x31,
                         ":": 0x33, '"': 0x34, "~": 0x35, "<": 0x36, ">": 0x37, "?": 0x38,
                         **_SHIFTED_DIGITS_US},
        },
        {},
    ),
    "de": _build_layout(
        {**_LETTERS, "y": 0x1D, "z": 0x1C},
        {
            0: {"ß": 0x2D, "ü": 0x2F, "+": 0x30, "#": 0x31, "ö": 0x33, "ä": 0x34,
                ",": 0x36, ".": 0x37, "-": 0x38, "<": 0x64},
            MOD_LSHIFT: {"?": 0x2D, "Ü": 0x2F, "*": 0x30, "'": 0x31, "Ö": 0x33, "Ä": 0x34,
                         "°": 0x35, ";": 0x36, ":": 0x37, "_": 0x38, ">": 0x64,
                         **_SHIFTED_DIGITS_DE},
            MOD_RALT: {"€": 0x08, "µ": 0x10, "@": 0x14, "{": 0x24, "[": 0x25, "]": 0x26,
                       "}": 0x27, "\\": 0x2D, "~": 0x30, "|": 0x64},
        },
        {
            # Tottasten: das Zeichen erscheint erst mit der folgenden Leertaste.
            "^": ((0, 0x35), _SPACE),
            "`": ((MOD_LSHIFT, 0x2E), _SPACE),
            "´": ((0, 0x2E), _SPACE),
            "£": ((MOD_RALT | MOD_LSHIFT, 0x20),),
        },
    ),
}


def get_layout(name: str) -> Mapping[str, Chords]:
    """Liefert die unveränderliche Zeichentabelle eines Layouts."""
    try:
        return LAYOUTS[name.lower()]
    except KeyError:
        raise ValueError(f"unbekanntes Tastaturlayout: {name!r} (erlaubt: us, de)") from None


def text_chords(layout: str, text: str) -> list[tuple[int, int]]:
    mapping = get_layout(layout)
    chords: list[tuple[int, int]] = []
    for char in text:
        try:
            chords.extend(mapping[char])
        except KeyError:
            raise ValueError(
                f"Zeichen {char!r} wird im Layout {layout!r} nicht unterstützt"
            ) from None
    return chords


def parse_key_spec(spec: str, layout: str = "us") -> tuple[int, list[int]]:
    """Parst z. B. 'ctrl+alt+Delete' in Modifier-Maske und HID-Usages.

    Einzelne Zeichen folgen dem Layout des Ziels (im Layout de ergibt `z` die
    Taste rechts neben T); benannte Tasten wie `minus` oder `F2` sind physische
    Tasten und vom Layout unabhängig. Modifier allein sind erlaubt (`super`
    öffnet das Startmenü, `shift` weckt den Bildschirm).
    """
    if not spec or not spec.strip():
        raise ValueError("Tastenangabe ist leer")
    if spec == "+":
        spec = "plus"
    elif spec.endswith("++"):
        spec = spec[:-2] + "+plus"
    table = get_layout(layout)
    modifiers = 0
    keys: list[int] = []
    for raw in spec.split("+"):
        raw_token = raw.strip()
        token = raw_token.lower()
        if not token:
            raise ValueError(f"ungültige Tastenangabe: {spec!r}")
        if token in MODIFIERS:
            modifiers |= MODIFIERS[token]
            continue
        if token == "plus" or len(raw_token) == 1:
            char = "+" if token == "plus" else raw_token
            chords = table.get(char)
            if chords is None:
                raise ValueError(f"unbekannte Taste im Layout {layout!r}: {raw!r}")
            if len(chords) != 1:
                raise ValueError(
                    f"{char!r} ist im Layout {layout!r} eine Tottaste; mit `type` senden"
                )
            extra_modifiers, usage = chords[0]
        else:
            if token not in KEY_TOKENS:
                raise ValueError(f"unbekannte Taste: {raw!r}")
            extra_modifiers, usage = 0, KEY_TOKENS[token]
        modifiers |= extra_modifiers
        if usage in keys:
            raise ValueError(f"Taste mehrfach angegeben: {raw!r}")
        keys.append(usage)
    if len(keys) > 6:
        raise ValueError("höchstens 6 Tasten gleichzeitig")
    return modifiers, keys
