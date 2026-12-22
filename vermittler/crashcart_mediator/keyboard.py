"""Tastaturlayouts (US/DE) und Tastenangaben für den Vermittler."""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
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
    "nonusbackslash": 0x64,
}

_LETTER_USAGE = {
    chr(ord("a") + i): 0x04 + i for i in range(26)
}
_DIGIT_USAGE = {
    "1": 0x1E, "2": 0x1F, "3": 0x20, "4": 0x21, "5": 0x22,
    "6": 0x23, "7": 0x24, "8": 0x25, "9": 0x26, "0": 0x27,
}


def _single(mods: int, usage: int) -> tuple[tuple[int, int], ...]:
    return ((mods, usage),)


def _us_layout() -> dict[str, tuple[tuple[int, int], ...]]:
    layout: dict[str, tuple[tuple[int, int], ...]] = {}
    for ch, usage in _LETTER_USAGE.items():
        layout[ch] = _single(0, usage)
        layout[ch.upper()] = _single(MOD_LSHIFT, usage)
    for ch, usage in _DIGIT_USAGE.items():
        layout[ch] = _single(0, usage)
    shifted_digits = {
        "!": "1", "@": "2", "#": "3", "$": "4", "%": "5",
        "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
    }
    for ch, digit in shifted_digits.items():
        layout[ch] = _single(MOD_LSHIFT, _DIGIT_USAGE[digit])
    unshifted_punct = {
        "-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30, "\\": 0x31,
        ";": 0x33, "'": 0x34, "`": 0x35, ",": 0x36, ".": 0x37, "/": 0x38,
    }
    shifted_punct = {
        "_": 0x2D, "+": 0x2E, "{": 0x2F, "}": 0x30, "|": 0x31,
        ":": 0x33, '"': 0x34, "~": 0x35, "<": 0x36, ">": 0x37, "?": 0x38,
    }
    for ch, usage in unshifted_punct.items():
        layout[ch] = _single(0, usage)
    for ch, usage in shifted_punct.items():
        layout[ch] = _single(MOD_LSHIFT, usage)
    layout[" "] = _single(0, 0x2C)
    layout["\n"] = _single(0, 0x28)
    layout["\t"] = _single(0, 0x2B)
    return layout


def _de_layout() -> dict[str, tuple[tuple[int, int], ...]]:
    return {
    '\t': ((0x00, 0x2B),),
    '\n': ((0x00, 0x28),),
    ' ': ((0x00, 0x2C),),
    '!': ((0x02, 0x1E),),
    '"': ((0x02, 0x1F),),
    '#': ((0x00, 0x31),),
    '$': ((0x02, 0x21),),
    '%': ((0x02, 0x22),),
    '&': ((0x02, 0x23),),
    "'": ((0x02, 0x31),),
    '(': ((0x02, 0x25),),
    ')': ((0x02, 0x26),),
    '*': ((0x02, 0x30),),
    '+': ((0x00, 0x30),),
    ',': ((0x00, 0x36),),
    '-': ((0x00, 0x38),),
    '.': ((0x00, 0x37),),
    '/': ((0x02, 0x24),),
    '0': ((0x00, 0x27),),
    '1': ((0x00, 0x1E),),
    '2': ((0x00, 0x1F),),
    '3': ((0x00, 0x20),),
    '4': ((0x00, 0x21),),
    '5': ((0x00, 0x22),),
    '6': ((0x00, 0x23),),
    '7': ((0x00, 0x24),),
    '8': ((0x00, 0x25),),
    '9': ((0x00, 0x26),),
    ':': ((0x02, 0x37),),
    ';': ((0x02, 0x36),),
    '<': ((0x00, 0x64),),
    '=': ((0x02, 0x27),),
    '>': ((0x02, 0x64),),
    '?': ((0x02, 0x2D),),
    '@': ((0x40, 0x14),),
    'A': ((0x02, 0x04),),
    'B': ((0x02, 0x05),),
    'C': ((0x02, 0x06),),
    'D': ((0x02, 0x07),),
    'E': ((0x02, 0x08),),
    'F': ((0x02, 0x09),),
    'G': ((0x02, 0x0A),),
    'H': ((0x02, 0x0B),),
    'I': ((0x02, 0x0C),),
    'J': ((0x02, 0x0D),),
    'K': ((0x02, 0x0E),),
    'L': ((0x02, 0x0F),),
    'M': ((0x02, 0x10),),
    'N': ((0x02, 0x11),),
    'O': ((0x02, 0x12),),
    'P': ((0x02, 0x13),),
    'Q': ((0x02, 0x14),),
    'R': ((0x02, 0x15),),
    'S': ((0x02, 0x16),),
    'T': ((0x02, 0x17),),
    'U': ((0x02, 0x18),),
    'V': ((0x02, 0x19),),
    'W': ((0x02, 0x1A),),
    'X': ((0x02, 0x1B),),
    'Y': ((0x02, 0x1D),),
    'Z': ((0x02, 0x1C),),
    '[': ((0x40, 0x25),),
    '\\': ((0x40, 0x2D),),
    ']': ((0x40, 0x26),),
    '^': ((0x00, 0x35), (0x00, 0x2C),),
    '_': ((0x02, 0x38),),
    '`': ((0x02, 0x2E), (0x00, 0x2C),),
    'a': ((0x00, 0x04),),
    'b': ((0x00, 0x05),),
    'c': ((0x00, 0x06),),
    'd': ((0x00, 0x07),),
    'e': ((0x00, 0x08),),
    'f': ((0x00, 0x09),),
    'g': ((0x00, 0x0A),),
    'h': ((0x00, 0x0B),),
    'i': ((0x00, 0x0C),),
    'j': ((0x00, 0x0D),),
    'k': ((0x00, 0x0E),),
    'l': ((0x00, 0x0F),),
    'm': ((0x00, 0x10),),
    'n': ((0x00, 0x11),),
    'o': ((0x00, 0x12),),
    'p': ((0x00, 0x13),),
    'q': ((0x00, 0x14),),
    'r': ((0x00, 0x15),),
    's': ((0x00, 0x16),),
    't': ((0x00, 0x17),),
    'u': ((0x00, 0x18),),
    'v': ((0x00, 0x19),),
    'w': ((0x00, 0x1A),),
    'x': ((0x00, 0x1B),),
    'y': ((0x00, 0x1D),),
    'z': ((0x00, 0x1C),),
    '{': ((0x40, 0x24),),
    '|': ((0x40, 0x64),),
    '}': ((0x40, 0x27),),
    '~': ((0x40, 0x30),),
    '£': ((0x42, 0x20),),
    '§': ((0x02, 0x20),),
    '°': ((0x02, 0x35),),
    '´': ((0x00, 0x2E), (0x00, 0x2C),),
    'µ': ((0x40, 0x10),),
    'Ä': ((0x02, 0x34),),
    'Ö': ((0x02, 0x33),),
    'Ü': ((0x02, 0x2F),),
    'ß': ((0x00, 0x2D),),
    'ä': ((0x00, 0x34),),
    'ö': ((0x00, 0x33),),
    'ü': ((0x00, 0x2F),),
    '€': ((0x40, 0x08),),
    }


LAYOUTS = {"us": _us_layout, "de": _de_layout}


@lru_cache(maxsize=None)
def _layout_table(key: str) -> Mapping[str, tuple[tuple[int, int], ...]]:
    return MappingProxyType(LAYOUTS[key]())


def get_layout(name: str) -> Mapping[str, tuple[tuple[int, int], ...]]:
    """Liefert die (einmal aufgebaute, unveränderliche) Zeichentabelle eines Layouts."""
    key = name.lower()
    if key not in LAYOUTS:
        raise ValueError(f"unbekanntes Tastaturlayout: {name!r} (erlaubt: us, de)")
    return _layout_table(key)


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
    Tasten und vom Layout unabhängig.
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
    if not keys:
        raise ValueError(f"keine Nicht-Modifier-Taste in {spec!r}")
    if len(keys) > 6:
        raise ValueError("höchstens 6 Tasten gleichzeitig")
    return modifiers, keys
