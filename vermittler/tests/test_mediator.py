import tempfile
import unittest

from crashcart_mediator.errors import MediatorError, NoSignalError
from crashcart_mediator.protocol import CMD_KB_GENERAL, CMD_MS_ABS, CMD_MS_REL
from PIL import Image, ImageDraw

from tests.helpers import fixture_image, make_daemon_mediator


def with_rectangle(image: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    """Kopie mit einem gefüllten Rechteck, z. B. Mauszeiger oder aufgeklapptes Menü."""
    changed = image.copy()
    ImageDraw.Draw(changed).rectangle(box, fill=(250, 40, 40))
    return changed


class MediatorInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        desktop = fixture_image("desktop_valid.png")
        self.mediator, self.port, self.capture = make_daemon_mediator(self.tmp.name, [desktop])
        self.mediator.screenshot(timeout=1.0)
        self.port.keyboard_reports.clear()
        self.port.abs_reports.clear()
        self.port.rel_reports.clear()
        self.port.parsed_commands.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def test_key_combination_and_release(self):
        result = self.mediator.key("ctrl+alt+Delete", hold=0)
        self.assertEqual(result["keys"], [0x4C])
        self.assertEqual(
            self.port.keyboard_reports,
            [bytes([0x05, 0, 0x4C, 0, 0, 0, 0, 0]), bytes(8)],
        )

    def test_key_uses_session_layout(self):
        # Ziel mit deutscher Belegung: `key y` muss die Y-Taste (Usage 0x1D) drücken.
        self.mediator.layout("de")
        self.mediator.key("y", hold=0)
        self.assertEqual(self.port.keyboard_reports[0], bytes([0, 0, 0x1D, 0, 0, 0, 0, 0]))

    def test_key_error_releases_all(self):
        def fail(cmd, payload):
            return cmd == CMD_KB_GENERAL and payload != bytes(8)

        self.port.fail_when = fail
        with self.assertRaises(MediatorError):
            self.mediator.key("a", hold=0)
        # Nach dem Fehler müssen Freigabeframes versucht worden sein
        commands = [cmd for cmd, _ in self.port.parsed_commands]
        self.assertIn(CMD_KB_GENERAL, commands)
        self.assertIn(CMD_MS_REL, commands)
        self.assertEqual(self.port.rel_reports[-1], bytes([0x01, 0, 0, 0, 0]))
        self.assertEqual(self.port.abs_reports[-1][1] & 0x07, 0)

    def test_repeat_keys(self):
        result = self.mediator.repeat("F2", duration=0.08, interval=0.01, hold=0)
        self.assertGreaterEqual(result["count"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(len(self.port.keyboard_reports), result["count"] * 2)
        for index in range(0, len(self.port.keyboard_reports), 2):
            self.assertEqual(self.port.keyboard_reports[index][2], 0x3B)
            self.assertEqual(self.port.keyboard_reports[index + 1], bytes(8))

    def test_repeat_skips_transient_e6(self):
        remaining = {"count": 2}

        def transient_e6(cmd, payload):
            if cmd == CMD_KB_GENERAL and payload != bytes(8) and remaining["count"] > 0:
                remaining["count"] -= 1
                return True
            return False

        self.port.e6_when = transient_e6
        result = self.mediator.repeat("F2", duration=0.08, interval=0.005, hold=0)
        self.assertGreaterEqual(result["count"], 1)
        self.assertEqual(result["failed"], 2)
        self.assertEqual(remaining["count"], 0)
        self.assertEqual(len(self.port.keyboard_reports), result["count"] * 2)
        self.assertEqual(self.port.keyboard_reports[0][2], 0x3B)

    def test_repeat_fails_if_no_attempt_succeeds(self):
        self.port.usb_ready = False
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.repeat("F2", duration=0.02, interval=0.005, hold=0)
        self.assertEqual(ctx.exception.kind, "hardware")
        self.assertIn("0xE6", str(ctx.exception))

    def test_type_text_switches_layout_in_session(self):
        self.mediator.type_text("yz", layout="us", hold=0)
        # US: y=0x1C, z=0x1D, dazwischen jeweils Release
        down_reports = self.port.keyboard_reports[0::2]
        self.assertEqual([r[2] for r in down_reports], [0x1C, 0x1D])

        self.mediator.type_text("yz", layout="de", hold=0)
        down_reports = self.port.keyboard_reports[4::2]
        self.assertEqual([r[2] for r in down_reports], [0x1D, 0x1C])

        self.port.keyboard_reports.clear()
        self.mediator.type_text("ä@", hold=0)
        down_reports = self.port.keyboard_reports[0::2]
        self.assertEqual(down_reports[0][2], 0x34)
        self.assertEqual(down_reports[1][0:3], bytes([0x40, 0, 0x14]))
        self.assertEqual(self.mediator.layout(), {"layout": "de"})

    def test_type_unsupported_char_sends_nothing(self):
        before = len(self.port.keyboard_reports)
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.type_text("aä", layout="us", hold=0)
        self.assertEqual(ctx.exception.kind, "invalid")
        self.assertEqual(len(self.port.keyboard_reports), before)

    def test_click_coordinate_conversion(self):
        result = self.mediator.click(640, 360, hold=0)
        self.assertEqual(result["abs"], [2049, 2050])
        # versetzt anfahren, Ziel, links drücken, loslassen
        self.assertEqual([r[1] for r in self.port.abs_reports], [0, 0, 1, 0])
        self.assertEqual(self._abs_positions(), [(2048, 2051)] + [(2049, 2050)] * 3)

    def _abs_positions(self):
        return [(r[2] | (r[3] << 8), r[4] | (r[5] << 8)) for r in self.port.abs_reports]

    def test_absolute_move_works_after_relative_move(self):
        # Linux verwirft einen Absolutwert, der dem letzten gleicht: Ohne den
        # versetzten Report bliebe der Zeiger an der relativen Position stehen.
        self.mediator.move(300, 300)
        self.mediator.rmove(200, 0)
        last = self._abs_positions()[-1]
        self.port.abs_reports.clear()
        self.mediator.move(300, 300)
        nudge, target = self._abs_positions()
        self.assertEqual(target, last)
        self.assertNotEqual(nudge[0], target[0])
        self.assertNotEqual(nudge[1], target[1])

    def test_double_and_right_click(self):
        self.mediator.double_click(10, 20, hold=0, interval=0)
        self.assertEqual(sum(1 for r in self.port.abs_reports if r[1] == 0x01), 2)
        self.mediator.right_click(10, 20, hold=0)
        self.assertEqual(self.port.abs_reports[-2][1], 0x02)
        self.assertEqual(self.port.abs_reports[-1][1], 0x00)

    def test_scroll_sends_one_notch_per_report_and_keeps_position(self):
        self.mediator.move(1279, 719)
        for amount, wheel in ((3, 0x01), (-5, 0xFF)):
            with self.subTest(amount=amount):
                self.port.abs_reports.clear()
                result = self.mediator.scroll(amount)
                self.assertEqual(result["abs"], [4095, 4095])
                notches = [r for r in self.port.abs_reports if r[6]]
                self.assertEqual([r[6] for r in notches], [wheel] * abs(amount))
                self.assertEqual(self._abs_positions()[-1], (4095, 4095))
                self.assertFalse(any(r[1] for r in self.port.abs_reports))

    def test_relative_move_and_click(self):
        self.mediator.rmove(300, -130)
        self.assertEqual(len(self.port.rel_reports), 3)
        total_x = sum(r[2] - 256 if r[2] > 127 else r[2] for r in self.port.rel_reports)
        total_y = sum(r[3] - 256 if r[3] > 127 else r[3] for r in self.port.rel_reports)
        self.assertEqual((total_x, total_y), (300, -130))
        self.assertEqual(self.port.rel_reports[-1][1], 0)

        self.port.rel_reports.clear()
        self.mediator.rclick(10, 0, button="right", hold=0)
        self.assertEqual(len(self.port.rel_reports), 3)
        self.assertEqual(self.port.rel_reports[-2][1], 0x02)
        self.assertEqual(self.port.rel_reports[-1][1], 0x00)

    def test_drag_holds_and_releases_button(self):
        self.mediator.drag(100, 100, 500, 300, duration=0.05)
        buttons = [r[1] for r in self.port.abs_reports]
        self.assertEqual(buttons[:3], [0x00, 0x00, 0x01])
        self.assertIn(0x01, buttons[3:-1])
        self.assertEqual(buttons[-1], 0x00)

    def test_release_command(self):
        self.mediator.release_all()
        self.assertEqual(self.port.keyboard_reports[-1], bytes(8))
        self.assertEqual(self.port.rel_reports[-1], bytes([0x01, 0, 0, 0, 0]))
        self.assertEqual(self.port.abs_reports[-1][1], 0x00)

    def test_mouse_error_releases_buttons(self):
        def fail(cmd, payload):
            return cmd == CMD_MS_ABS and (payload[1] & 0xFF) != 0

        self.port.fail_when = fail
        with self.assertRaises(MediatorError):
            self.mediator.click(100, 100, hold=0)
        self.assertEqual(self.port.keyboard_reports[-1], bytes(8))
        self.assertEqual(self.port.rel_reports[-1], bytes([0x01, 0, 0, 0, 0]))
        self.assertEqual(self.port.abs_reports[-1][1], 0x00)

    def test_drag_error_releases_button(self):
        calls = {"count": 0}

        def fail(cmd, payload):
            if cmd == CMD_MS_ABS and (payload[1] & 0xFF) != 0:
                calls["count"] += 1
                return calls["count"] >= 2
            return False

        self.port.fail_when = fail
        with self.assertRaises(MediatorError):
            self.mediator.drag(100, 100, 200, 200, duration=0.02)
        self.assertEqual(self.port.abs_reports[-1][1], 0x00)
        self.assertEqual(self.port.rel_reports[-1], bytes([0x01, 0, 0, 0, 0]))

    def test_input_limits_and_wait_validation(self):
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.scroll(1001)
        self.assertEqual(ctx.exception.kind, "invalid")
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.rmove(20001, 0)
        self.assertEqual(ctx.exception.kind, "invalid")
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.wait_change(interval=-0.1)
        self.assertEqual(ctx.exception.kind, "invalid")
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.wait_change(threshold=2.0)
        self.assertEqual(ctx.exception.kind, "invalid")
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.screenshot(timeout=float("inf"))
        self.assertEqual(ctx.exception.kind, "invalid")

    def test_wait_propagates_capture_hardware_error(self):
        self.capture.current = None
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.wait_change(timeout=1.0, interval=0.01)
        self.assertEqual(ctx.exception.kind, "hardware")

    # ---------------------------------------------------- Koordinaten gegen den Screenshot

    def test_release_during_screen_check_prevents_click(self):
        # Not-Freigabe trifft ein, während die Klickprüfung ein frisches Bild holt.
        cancelled = []
        original_fetch = self.capture.fetch

        def fetch_then_cancel(timeout=3.0):
            cancelled.append(True)
            return original_fetch(timeout)

        self.capture.fetch = fetch_then_cancel
        self.mediator.is_cancelled = lambda: bool(cancelled)
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.click(10, 10)
        self.assertEqual(ctx.exception.kind, "cancelled")
        # Nur die Freigabe an der bisherigen Position, kein Bewegen, kein Drücken.
        unchanged = bytes([0x02, 0x00, 0x00, 0x08, 0x00, 0x08, 0x00])
        self.assertEqual(set(self.port.abs_reports), {unchanged})

    def test_release_after_first_report_stops_further_mouse_input(self):
        # Not-Freigabe trifft ein, sobald der erste Report gesendet ist: danach
        # darf nichts mehr bewegt oder gedrückt werden, nur noch freigegeben.
        actions = {
            "click": lambda: self.mediator.click(10, 10),
            "drag": lambda: self.mediator.drag(10, 10, 200, 200),
            "rclick": lambda: self.mediator.rclick(300, 0),
            "rmove": lambda: self.mediator.rmove(500, 0),
            "scroll": lambda: self.mediator.scroll(300),
        }
        for name, action in actions.items():
            with self.subTest(action=name):
                self.port.abs_reports.clear()
                self.port.rel_reports.clear()
                self.port.parsed_commands.clear()
                self.mediator.is_cancelled = lambda: len(self.port.parsed_commands) >= 1
                try:
                    with self.assertRaises(MediatorError) as ctx:
                        action()
                finally:
                    self.mediator.is_cancelled = lambda: False
                self.assertEqual(ctx.exception.kind, "cancelled")
                effective = [
                    report
                    for report in self.port.abs_reports + self.port.rel_reports
                    if report[1] != 0 or report[0] == 0x01 and report[2:] != bytes(3)
                ]
                # Höchstens der erste Report wirkte; danach kein Tastendruck, kein Schritt.
                self.assertLessEqual(len(effective), 1, effective)
                self.assertFalse(any(report[1] for report in self.port.abs_reports + self.port.rel_reports))

    def test_click_is_refused_when_screen_changed_since_screenshot(self):
        # LightDM-Fall: Menü klappt auf (ca. 140×70 px bei 1920×1080), Klick ohne neuen Screenshot
        self.capture.set(with_rectangle(fixture_image("desktop_valid.png"), (1780, 24, 1919, 94)))
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.click(1220, 44, hold=0)
        self.assertEqual(ctx.exception.kind, "stale")
        self.assertEqual(ctx.exception.exit_code, 6)
        self.assertEqual(self.port.abs_reports, [])

    def test_click_tolerates_moved_mouse_pointer(self):
        self.capture.set(with_rectangle(fixture_image("desktop_valid.png"), (900, 500, 920, 520)))
        self.mediator.click(640, 360, hold=0)
        self.assertEqual(self.port.abs_reports[-1][1], 0x00)

    def test_click_needs_a_screenshot_first(self):
        mediator, port, _ = make_daemon_mediator(self.tmp.name, [fixture_image("desktop_valid.png")])
        with self.assertRaises(MediatorError) as ctx:
            mediator.click(10, 10, hold=0)
        self.assertEqual(ctx.exception.kind, "stale")
        self.assertEqual(port.abs_reports, [])

    def test_wait_stable_after_mode_change_does_not_shift_click_coordinates(self):
        self.capture.set(fixture_image("desktop_valid.png").resize((1024, 768)))
        self.mediator.wait_stable(timeout=1.0, interval=0.01)
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.click(500, 350, hold=0)
        self.assertEqual(ctx.exception.kind, "stale")
        self.mediator.screenshot(timeout=1.0)
        result = self.mediator.click(500, 350, hold=0)
        self.assertEqual(result["abs"], [2001, 1869])

    def test_double_click_checks_screen_once(self):
        # Der erste Klick darf das Bild verändern (Markierung), der zweite gehört dazu.
        original_click = self.mediator._click_abs

        def click_then_highlight(*args, **kwargs):
            original_click(*args, **kwargs)
            self.capture.set(fixture_image("dark_text_valid.png"))

        self.mediator._click_abs = click_then_highlight
        self.mediator.double_click(10, 20, hold=0, interval=0)
        self.assertEqual(sum(1 for r in self.port.abs_reports if r[1] == 0x01), 2)

    # ---------------------------------------------------- Halten, Abbruch, Freigabe

    def test_long_hold_is_refreshed_before_firmware_watchdog(self):
        self.mediator.key("a", hold=1.1)
        presses = [r for r in self.port.keyboard_reports if r[2] == 0x04]
        self.assertGreaterEqual(len(presses), 3)
        self.assertEqual(self.port.keyboard_reports[-1], bytes(8))

    def test_cancelled_typing_stops_and_releases(self):
        calls = {"count": 0}

        def cancel_after_some_checks():
            calls["count"] += 1
            return calls["count"] > 3

        self.mediator.is_cancelled = cancel_after_some_checks
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.type_text("abcdefghijklmnop", hold=0.01)
        self.assertEqual(ctx.exception.kind, "cancelled")
        typed = [r for r in self.port.keyboard_reports if r != bytes(8)]
        self.assertLess(len(typed), 16)
        self.assertEqual(self.port.keyboard_reports[-1], bytes(8))

    def test_repeat_counts_press_only_with_confirmed_release(self):
        remaining = {"release_failures": 1}

        def release_fails_once(cmd, payload):
            if cmd == CMD_KB_GENERAL and payload == bytes(8) and remaining["release_failures"]:
                remaining["release_failures"] -= 1
                return True
            return False

        self.port.e6_when = release_fails_once
        result = self.mediator.repeat("F2", duration=0.05, interval=0.005, hold=0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(self.port.keyboard_reports[-1], bytes(8))
        presses = sum(1 for r in self.port.keyboard_reports if r[2] == 0x3B)
        self.assertEqual(result["count"], presses - 1)

    def test_repeat_fails_when_release_is_never_confirmed(self):
        def release_always_fails(cmd, payload):
            return cmd == CMD_KB_GENERAL and payload == bytes(8)

        self.port.e6_when = release_always_fails
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.repeat("F2", duration=0.02, interval=0.005, hold=0)
        self.assertEqual(ctx.exception.kind, "hardware")
        self.assertIn("Freigabe", str(ctx.exception))

    # ---------------------------------------------------- Bildsignal

    def test_offline_capture_counts_as_missing_signal(self):
        def offline(timeout=3.0):
            raise NoSignalError("ustreamer meldet kein Signal")

        self.capture.fetch = offline
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.screenshot(timeout=0.3)
        self.assertEqual(ctx.exception.kind, "timeout")
        with self.assertRaises(MediatorError) as ctx:
            self.mediator.wait_stable(timeout=0.3, interval=0.01)
        self.assertEqual(ctx.exception.kind, "timeout")

    def test_info(self):
        info = self.mediator.info()
        self.assertEqual(info["stream_url"], self.capture.stream_url)
        self.assertTrue(info["usb_ready"])
        self.assertEqual(info["layout"], "us")
        self.assertEqual(info["last_screenshot_size"], [1280, 720])


if __name__ == "__main__":
    unittest.main()
