"""Bedienhilfen für Agents: Warten+Screenshot, Ausschnitt, Mehrfachtaste, Status."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from crashcart_mediator.daemon import MediatorDaemon
from crashcart_mediator.errors import MediatorError, NoSignalError
from crashcart_mediator.keyboard import parse_key_spec
from PIL import Image

from tests.helpers import fixture_image, make_daemon_mediator


class AgentFeatureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mediator, self.port, self.capture = make_daemon_mediator(
            self.tmp.name, [fixture_image("desktop_valid.png")]
        )
        self.daemon = MediatorDaemon(self.mediator, self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def request(self, action, **params):
        return self.daemon.handle_request(
            {"action": action, "params": params, "controller": "agent"}
        )

    def test_key_with_screenshot_waits_and_returns_image(self):
        result = self.request("key", spec="Down", hold=0, screenshot=True)
        shot = result["screenshot"]
        self.assertTrue(Path(shot["path"]).exists())
        self.assertEqual((shot["width"], shot["height"]), (1280, 720))
        self.assertTrue(shot["stable"])
        # Unverändertes Bild: keine Änderung beobachtet, trotzdem ein Screenshot.
        self.assertFalse(shot["changed"])
        # Der Screenshot setzt den Klickbezug wie ein normaler.
        self.request("click", x=10, y=10)

    def _react_with(self, image):
        """Das Ziel zeigt `image`, sobald eine Taste ankommt."""
        press = self.mediator.client.keyboard

        def keyboard(modifiers, keys):
            self.capture.set(image)
            return press(modifiers, keys)

        self.mediator.client.keyboard = keyboard

    def test_changed_reports_a_single_digit(self):
        # An echter Hardware blieb eine neue Ziffer im 64×36-Vergleichsbild unsichtbar.
        self.capture.frames.clear()
        digit = fixture_image("desktop_valid.png").convert("RGB")
        x, y = 900, 500
        r, g, b = digit.getpixel((x, y))
        digit.paste((255 - r, 255 - g, 255 - b), (x, y, x + 3, y + 12))
        self._react_with(digit)
        shot = self.request("key", spec="7", hold=0, screenshot=True)["screenshot"]
        self.assertTrue(shot["changed"])

    def test_changed_works_without_a_previous_screenshot(self):
        self.capture.frames.clear()
        self._react_with(Image.new("RGB", (1920, 1080), (200, 30, 30)))
        shot = self.request("key", spec="Return", hold=0, screenshot=True)["screenshot"]
        self.assertTrue(shot["changed"])

    def test_missing_image_before_input_does_not_block_the_input(self):
        self.capture.frames.clear()
        self.capture.set(fixture_image("placeholder_black.jpg"))
        self._react_with(fixture_image("desktop_valid.png"))
        result = self.request("key", spec="shift", hold=0, screenshot=True)
        self.assertEqual(self.port.keyboard_reports, [bytes([0x02]) + bytes(7), bytes(8)])
        self.assertTrue(result["screenshot"]["changed"])

    def test_screenshot_failure_does_not_fail_the_input(self):
        self.capture.frames.clear()
        self.capture.set(fixture_image("placeholder_black.jpg"))
        self.mediator.settle_and_screenshot = lambda before: self.mediator.screenshot(timeout=0.05)
        result = self.request("key", spec="a", hold=0, screenshot=True)
        self.assertEqual(result["keys"], [0x04])
        self.assertEqual(result["screenshot"]["kind"], "timeout")
        self.assertEqual(self.port.keyboard_reports[-1], bytes(8))

    def test_unwritable_screenshot_does_not_fail_the_input(self):
        failure = OSError(28, "No space left on device")
        with mock.patch("crashcart_mediator.mediator.save_screenshot", side_effect=failure):
            result = self.request("key", spec="a", hold=0, screenshot=True)
        self.assertEqual(result["screenshot"]["kind"], "internal")
        self.assertIn("No space left", result["screenshot"]["error"])
        self.assertEqual(self.daemon.active_controller, "agent")

    def test_changed_describes_the_delivered_image(self):
        # Das Ziel reagiert erst, nachdem das Bild schon als stehend galt.
        self.capture.frames.clear()
        late = Image.new("RGB", (1920, 1080), (200, 30, 30))
        wait_stable = self.mediator.wait_stable

        def stable_then_reaction(**kwargs):
            result = wait_stable(**kwargs)
            self.capture.frames[:] = [late]
            return result

        self.mediator.wait_stable = stable_then_reaction
        shot = self.request("key", spec="Return", hold=0, screenshot=True)["screenshot"]
        with Image.open(shot["path"]) as saved:
            self.assertEqual(saved.convert("RGB").getpixel((5, 5)), (200, 30, 30))
        self.assertTrue(shot["changed"])

    def test_changed_reports_a_faint_highlight(self):
        self.capture.frames.clear()
        faint = Image.new("RGB", (1920, 1080), (60, 60, 60))
        self.capture.set(faint)
        marked = faint.copy()
        marked.paste((72, 72, 72), (100, 100, 700, 150))
        self._react_with(marked)
        shot = self.request("key", spec="Down", hold=0, screenshot=True)["screenshot"]
        self.assertTrue(shot["changed"])

    def test_tiny_region_still_yields_a_pixel(self):
        self.request("screenshot", timeout=1.0)
        part = self.request("screenshot", timeout=1.0, region=[10, 10, 0.2, 0.2])
        self.assertEqual((part["width"], part["height"]), (1, 1))

    def test_screenshot_flag_must_be_boolean(self):
        with self.assertRaises(MediatorError) as ctx:
            self.request("key", spec="a", hold=0, screenshot="ja")
        self.assertEqual(ctx.exception.kind, "invalid")

    def test_key_count_presses_repeatedly(self):
        result = self.request("key", spec="Down", hold=0, count=3, interval=0)
        self.assertEqual(result["count"], 3)
        down = bytes([0, 0, 0x51, 0, 0, 0, 0, 0])
        self.assertEqual(self.port.keyboard_reports, [down, bytes(8)] * 3)
        for count in (0, 101, 1.5):
            with self.subTest(count=count), self.assertRaises(MediatorError) as ctx:
                self.request("key", spec="Down", hold=0, count=count)
            self.assertEqual(ctx.exception.kind, "invalid")

    def test_region_screenshot_is_full_resolution_and_keeps_click_reference(self):
        with self.assertRaises(MediatorError) as ctx:
            self.request("screenshot", timeout=1.0, region=[0, 0, 10, 10])
        self.assertEqual(ctx.exception.kind, "stale")
        self.request("screenshot", timeout=1.0)
        part = self.request("screenshot", timeout=1.0, region=[640, 360, 320, 180])
        self.assertEqual((part["width"], part["height"]), (480, 270))
        self.assertEqual(part["scale"], 1.5)
        expected = fixture_image("desktop_valid.png").crop((960, 540, 1440, 810))
        with Image.open(part["path"]) as saved:
            self.assertEqual(saved.convert("RGB").tobytes(), expected.tobytes())
        self.assertEqual(self.request("info")["last_screenshot_size"], [1280, 720])
        for region in ([1200, 0, 100, 10], [0, 0, 0, 10], [0, 0, 10]):
            with self.subTest(region=region), self.assertRaises(MediatorError) as ctx:
                self.request("screenshot", timeout=1.0, region=region)
            self.assertEqual(ctx.exception.kind, "invalid")

    def test_info_reports_capture_signal(self):
        self.assertEqual(
            self.request("info")["capture"], {"signal": "ok", "resolution": [1920, 1080]}
        )
        self.capture.set(fixture_image("placeholder_green.jpg"))
        self.assertEqual(self.request("info")["capture"]["signal"], "placeholder")

        def offline(timeout=3.0):
            raise NoSignalError("offline")

        self.capture.fetch = offline
        self.assertEqual(self.request("info")["capture"], {"signal": "offline"})

        def stopped(timeout=3.0):
            raise MediatorError("ustreamer läuft nicht", "hardware")

        self.capture.fetch = stopped
        self.assertEqual(
            self.request("info")["capture"],
            {"signal": "error", "error": "ustreamer läuft nicht"},
        )


class BiosKeyTests(unittest.TestCase):
    def test_keypad_and_menu_keys(self):
        self.assertEqual(parse_key_spec("kpplus"), (0, [0x57]))
        self.assertEqual(parse_key_spec("kpminus"), (0, [0x56]))
        self.assertEqual(parse_key_spec("kpenter"), (0, [0x58]))
        self.assertEqual(parse_key_spec("kp1"), (0, [0x59]))
        self.assertEqual(parse_key_spec("kp0"), (0, [0x62]))
        self.assertEqual(parse_key_spec("menu"), (0, [0x65]))


if __name__ == "__main__":
    unittest.main()
