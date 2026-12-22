import unittest

from crashcart_mediator.keyboard import parse_key_spec, text_chords
from crashcart_mediator.protocol import (
    MOD_LALT,
    MOD_LCTRL,
    MOD_LGUI,
    MOD_LSHIFT,
    MOD_RALT,
)


class KeyboardLayoutTests(unittest.TestCase):
    def test_us_layout_examples(self):
        self.assertEqual(text_chords("us", "a"), [(0, 0x04)])
        self.assertEqual(text_chords("us", "A"), [(MOD_LSHIFT, 0x04)])
        self.assertEqual(text_chords("us", "@"), [(MOD_LSHIFT, 0x1F)])
        self.assertEqual(text_chords("us", "y"), [(0, 0x1C)])
        self.assertEqual(text_chords("us", "z"), [(0, 0x1D)])
        self.assertEqual(text_chords("us", "!"), [(MOD_LSHIFT, 0x1E)])

    def test_de_layout_letters_and_specials(self):
        self.assertEqual(text_chords("de", "y"), [(0, 0x1D)])
        self.assertEqual(text_chords("de", "z"), [(0, 0x1C)])
        self.assertEqual(text_chords("de", "ä"), [(0, 0x34)])
        self.assertEqual(text_chords("de", "ö"), [(0, 0x33)])
        self.assertEqual(text_chords("de", "ü"), [(0, 0x2F)])
        self.assertEqual(text_chords("de", "ß"), [(0, 0x2D)])
        self.assertEqual(text_chords("de", "@"), [(MOD_RALT, 0x14)])
        self.assertEqual(text_chords("de", "€"), [(MOD_RALT, 0x08)])
        self.assertEqual(text_chords("de", "|"), [(MOD_RALT, 0x64)])
        self.assertEqual(text_chords("de", "^"), [(0, 0x35), (0, 0x2C)])

    def test_unsupported_char(self):
        with self.assertRaises(ValueError):
            text_chords("us", "ä")
        with self.assertRaises(ValueError):
            text_chords("fr", "a")

    def test_text_chords_sequence(self):
        chords = text_chords("us", "ab")
        self.assertEqual(chords, [(0, 0x04), (0, 0x05)])


class KeySpecTests(unittest.TestCase):
    def test_combination(self):
        modifiers, keys = parse_key_spec("ctrl+alt+Delete")
        self.assertEqual(modifiers, MOD_LCTRL | MOD_LALT)
        self.assertEqual(keys, [0x4C])

    def test_single_keys(self):
        self.assertEqual(parse_key_spec("F2"), (0, [0x3B]))
        self.assertEqual(parse_key_spec("enter"), (0, [0x28]))
        self.assertEqual(parse_key_spec("ctrl+c"), (MOD_LCTRL, [0x06]))
        self.assertEqual(parse_key_spec("A"), (MOD_LSHIFT, [0x04]))

    def test_modifier_alone(self):
        self.assertEqual(parse_key_spec("shift"), (MOD_LSHIFT, []))
        self.assertEqual(parse_key_spec("super"), (MOD_LGUI, []))
        self.assertEqual(parse_key_spec("ctrl+alt"), (MOD_LCTRL | MOD_LALT, []))

    def test_plus_and_shifted_symbols(self):
        self.assertEqual(parse_key_spec("plus"), (MOD_LSHIFT, [0x2E]))
        self.assertEqual(parse_key_spec("ctrl++"), (MOD_LCTRL | MOD_LSHIFT, [0x2E]))
        self.assertEqual(parse_key_spec("?"), (MOD_LSHIFT, [0x38]))

    def test_single_characters_follow_target_layout(self):
        # Auf einem deutsch belegten Ziel muss `key y` ein y ergeben, nicht z.
        self.assertEqual(parse_key_spec("y", "de"), (0, [0x1D]))
        self.assertEqual(parse_key_spec("ctrl+z", "de"), (MOD_LCTRL, [0x1C]))
        self.assertEqual(parse_key_spec("ctrl+z"), (MOD_LCTRL, [0x1D]))
        self.assertEqual(parse_key_spec("@", "de"), (MOD_RALT, [0x14]))
        self.assertEqual(parse_key_spec("plus", "de"), (0, [0x30]))
        self.assertEqual(parse_key_spec("ä", "de"), (0, [0x34]))
        # Benannte Tasten sind physisch und vom Layout unabhängig.
        self.assertEqual(parse_key_spec("minus", "de"), (0, [0x2D]))

    def test_dead_keys_and_foreign_characters_are_refused(self):
        with self.assertRaisesRegex(ValueError, "Tottaste"):
            parse_key_spec("^", "de")
        with self.assertRaises(ValueError):
            parse_key_spec("ä")

    def test_invalid(self):
        with self.assertRaises(ValueError):
            parse_key_spec("ctrl+")
        with self.assertRaises(ValueError):
            parse_key_spec("nichtvorhanden")
        with self.assertRaises(ValueError):
            parse_key_spec("a+b+c+d+e+f+g")
        with self.assertRaises(ValueError):
            parse_key_spec("a+a")


if __name__ == "__main__":
    unittest.main()
