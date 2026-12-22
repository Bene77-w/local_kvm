import tempfile
import unittest
from pathlib import Path

from crashcart_mediator.errors import MediatorError
from crashcart_mediator.image_ops import (
    difference_ratio,
    is_placeholder,
    save_screenshot,
    scale_for_agent,
)
from PIL import Image

from tests.helpers import fixture_image, make_daemon_mediator


class PlaceholderTests(unittest.TestCase):
    def test_stored_placeholder_frames(self):
        self.assertTrue(is_placeholder(fixture_image("placeholder_black.jpg")))
        self.assertTrue(is_placeholder(fixture_image("placeholder_green.jpg")))
        self.assertTrue(is_placeholder(fixture_image("placeholder_black_observed.png")))

    def test_valid_stored_frames_are_not_placeholders(self):
        for name in ("desktop_valid.png", "dark_valid.png", "green_valid.png", "dark_text_valid.png"):
            with self.subTest(name=name):
                self.assertFalse(is_placeholder(fixture_image(name)))

    def test_dark_screens_with_little_content_are_valid(self):
        # Boot-Phasen zeigen oft nur eine Zeile oder einen Cursor auf Schwarz;
        # das ist ein echtes Bild, kein Platzhalter.
        from PIL import ImageDraw

        def black_with(draw_content):
            image = Image.new("RGB", (1920, 1080))
            draw_content(ImageDraw.Draw(image))
            return image

        cases = {
            "Cursor": lambda d: d.rectangle([8, 8, 15, 23], fill=(170, 170, 170)),
            "GRUB-Zeile": lambda d: d.text((0, 0), "Loading Linux 6.1.0 ...", fill=(170, 170, 170)),
            "dunkelblauer Text": lambda d: d.text((0, 0), "Booting from USB", fill=(0, 0, 170)),
        }
        for name, draw_content in cases.items():
            with self.subTest(name=name):
                self.assertFalse(is_placeholder(black_with(draw_content)))
        self.assertTrue(is_placeholder(Image.new("RGB", (1920, 1080), (7, 7, 7))))

    def test_scaling_and_difference(self):
        image = fixture_image("desktop_valid.png")
        scaled = scale_for_agent(image)
        self.assertEqual(scaled.size, (1280, 720))
        self.assertEqual(difference_ratio(image, image), 0.0)
        other = fixture_image("green_valid.png")
        self.assertGreater(difference_ratio(image, other), 0.01)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shot.png"
            width, height = save_screenshot(image, path)
            self.assertEqual((width, height), (1280, 720))
            with Image.open(path) as saved:
                self.assertEqual(saved.size, (1280, 720))


class ScreenshotMediatorTests(unittest.TestCase):
    def test_screenshot_skips_placeholder_frames(self):
        frames = [
            fixture_image("placeholder_black.jpg"),
            fixture_image("placeholder_green.jpg"),
            fixture_image("desktop_valid.png"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            mediator, port, capture = make_daemon_mediator(tmp, frames)
            result = mediator.screenshot(timeout=1.0)
            self.assertEqual(result["width"], 1280)
            self.assertEqual(result["height"], 720)
            self.assertEqual(capture.calls, 3)
            path = Path(result["path"])
            self.assertTrue(path.exists())
            with Image.open(path) as image:
                self.assertEqual(image.size, (1280, 720))
                self.assertFalse(is_placeholder(image))
            # Screenshot darf keinen Tastatur-/Mausbefehl senden
            self.assertEqual(port.parsed_commands, [])

    def test_screenshot_timeout_on_placeholders(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, _, _ = make_daemon_mediator(
                tmp, [fixture_image("placeholder_black.jpg")]
            )
            with self.assertRaises(MediatorError) as ctx:
                mediator.screenshot(timeout=0.08)
            self.assertEqual(ctx.exception.kind, "timeout")

    def test_wait_change_and_stable(self):
        desktop = fixture_image("desktop_valid.png")
        other = fixture_image("green_valid.png")
        with tempfile.TemporaryDirectory() as tmp:
            mediator, _, capture = make_daemon_mediator(tmp, [desktop])
            mediator.screenshot(timeout=1.0)
            capture.set(other)
            changed = mediator.wait_change(timeout=1.0, interval=0.01)
            self.assertTrue(changed["changed"])
            self.assertGreater(changed["difference"], 0.01)

            # Stabiles Bild: erst Platzhalter, dann dreimal dasselbe gültige Bild
            frames = [
                fixture_image("placeholder_black.jpg"),
                desktop,
                desktop,
                desktop,
            ]
            mediator2, _, _ = make_daemon_mediator(tmp, frames)
            stable = mediator2.wait_stable(timeout=1.0, interval=0.01, stable_frames=3)
            self.assertTrue(stable["stable"])
            self.assertEqual((stable["width"], stable["height"]), (1280, 720))

            capture.set(other)
            with self.assertRaises(MediatorError) as ctx:
                mediator.wait_change(timeout=0.08, interval=0.01)
            self.assertEqual(ctx.exception.kind, "timeout")


if __name__ == "__main__":
    unittest.main()
