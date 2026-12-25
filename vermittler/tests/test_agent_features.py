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

    def test_keys_runs_steps_and_waits_for_reaction(self):
        result = self.request("keys", steps=["ps", "right:2", "cross"], screenshot=True)
        reports = [report[2] for report in self.port.keyboard_reports]
        self.assertEqual(reports, [0x48, 0, 0x4F, 0, 0x4F, 0, 0x28, 0])
        self.assertEqual([step["step"] for step in result["steps"]], ["ps", "right:2", "cross"])
        self.assertTrue(Path(result["screenshot"]["path"]).exists())

    def test_keys_stops_at_the_step_whose_image_does_not_settle(self):
        wait_stable = self.mediator.wait_stable

        def unstable_after_second_step(**kwargs):
            if len(self.port.keyboard_reports) >= 4:
                raise MediatorError("Timeout: Bild wurde nicht stabil", "timeout")
            return wait_stable(**kwargs)

        self.mediator.wait_stable = unstable_after_second_step
        with self.assertRaises(MediatorError) as ctx:
            self.request("keys", steps=["up", "down", "Return"])
        self.assertEqual(ctx.exception.kind, "timeout")
        self.assertIn("Schritt 2 von 3 (down)", str(ctx.exception))
        self.assertNotIn(0x28, [report[2] for report in self.port.keyboard_reports])

    def test_keys_checks_all_steps_before_pressing_any(self):
        for steps in (
            [], "up", ["up", 5], ["up", "gibtsnicht"], ["up", "down:0"], ["up", "down:101"],
            ["up:²"], ["up"] * 51,
        ):
            with self.subTest(steps=steps), self.assertRaises(MediatorError) as ctx:
                self.request("keys", steps=steps)
            self.assertEqual(ctx.exception.kind, "invalid")
        self.assertEqual(self.port.keyboard_reports, [])

    def test_new_screenshot_survives_a_clock_set_back(self):
        for _ in range(20):
            self.request("screenshot", timeout=1.0)
        with mock.patch("crashcart_mediator.mediator.time.time", return_value=1_600_000_000):
            shot = self.request("screenshot", timeout=1.0)
        self.assertTrue(Path(shot["path"]).exists())

    def test_keys_needs_an_image_before_the_first_press(self):
        self.capture.frames.clear()
        self.capture.set(fixture_image("placeholder_black.jpg"))
        with mock.patch("crashcart_mediator.mediator.KEYS_SIGNAL_TIMEOUT", 0.05):
            with self.assertRaises(MediatorError) as ctx:
                self.request("keys", steps=["up", "Return"])
        self.assertEqual(ctx.exception.kind, "timeout")
        self.assertIn("Bildsignal", str(ctx.exception))
        self.assertFalse(any(report[2] for report in self.port.keyboard_reports))

    def test_emergency_release_ends_keys_while_waiting_for_the_image(self):
        wait_stable = self.mediator.wait_stable

        def release_arrives(**kwargs):
            self.daemon._abort_running_action()  # wie eine eintreffende Not-Freigabe
            return wait_stable(**kwargs)

        self.mediator.wait_stable = release_arrives
        with self.assertRaises(MediatorError) as ctx:
            self.request("keys", steps=["up", "Return"])
        self.assertEqual(ctx.exception.kind, "cancelled")
        self.assertNotIn(0x28, [report[2] for report in self.port.keyboard_reports])

    def test_only_recent_screenshots_are_kept_until_the_daemon_ends(self):
        # Auch im Ordner der automatischen Bilder bleibt eine eigene Datei liegen.
        own = self.mediator.screenshots_dir / "screenshot-bios.png"
        self.request("screenshot", timeout=1.0, output=str(own))
        paths = [Path(self.request("screenshot", timeout=1.0)["path"]) for _ in range(23)]
        self.assertEqual([path.exists() for path in paths], [False] * 3 + [True] * 20)

        self.daemon._cleanup()
        self.assertFalse(any(path.exists() for path in paths))
        self.assertTrue(own.exists())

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

    def test_playstation_buttons_are_keys(self):
        for name, usage in {
            "cross": 0x28, "circle": 0x29, "triangle": 0x3A, "square": 0x3B,
            "options": 0x3C, "share": 0x46, "ps": 0x48,
        }.items():
            with self.subTest(name=name):
                self.assertEqual(parse_key_spec(name), (0, [usage]))


if __name__ == "__main__":
    unittest.main()
