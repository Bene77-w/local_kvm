import unittest

from crashcart_mediator.geometry import (
    chunk_relative,
    scale_dimensions,
    screenshot_to_abs,
)
from crashcart_mediator.protocol import (
    CMD_GET_INFO,
    CMD_KB_GENERAL,
    CMD_MS_ABS,
    CMD_MS_REL,
    Ch9329ProtocolError,
    Ch9329StatusError,
    abs_mouse_payload,
    encode_frame,
    keyboard_report,
    parse_frame,
    parse_info,
    rel_mouse_payload,
    response_data,
)
from crashcart_mediator.serial_port import Ch9329Client

from tests.helpers import FakeCh9329ComPort


class ProtocolGoldenTests(unittest.TestCase):
    def test_encode_golden_keyboard_a(self):
        frame = encode_frame(CMD_KB_GENERAL, keyboard_report(0, [0x04]))
        self.assertEqual(frame, bytes.fromhex("57 AB 00 02 08 00 00 04 00 00 00 00 00 10"))

    def test_encode_release_keyboard(self):
        frame = encode_frame(CMD_KB_GENERAL, keyboard_report(0, []))
        self.assertEqual(frame, bytes.fromhex("57 AB 00 02 08 00 00 00 00 00 00 00 00 0C"))

    def test_encode_get_info(self):
        self.assertEqual(encode_frame(CMD_GET_INFO), bytes.fromhex("57 AB 00 01 00 03"))

    def test_encode_abs_mouse_golden(self):
        payload = abs_mouse_payload(0x01, 0x0140, 0x0215, 0)
        frame = encode_frame(CMD_MS_ABS, payload)
        self.assertEqual(frame, bytes.fromhex("57 AB 00 04 07 02 01 40 01 15 02 00 68"))

    def test_encode_rel_mouse_golden(self):
        payload = rel_mouse_payload(0x01, 0, 0, 0)
        self.assertEqual(
            encode_frame(CMD_MS_REL, payload),
            bytes.fromhex("57 AB 00 05 05 01 01 00 00 00 0E"),
        )

    def test_parse_frame_bad_checksum(self):
        raw = bytearray.fromhex("57 AB 00 82 01 00 85")
        raw[-1] ^= 0xFF
        with self.assertRaises(Ch9329ProtocolError):
            parse_frame(bytes(raw))

    def test_response_data_success_and_errors(self):
        reply = encode_frame(0x82, b"\x00")
        self.assertEqual(response_data(reply, CMD_KB_GENERAL), b"\x00")
        error = encode_frame(0xC2, b"\xE4")
        with self.assertRaises(Ch9329StatusError) as ctx:
            response_data(error, CMD_KB_GENERAL)
        self.assertEqual(ctx.exception.status, 0xE4)
        info = parse_info(response_data(encode_frame(0x81, bytes([0x31, 1, 3, 3, 0, 0, 0, 0])), CMD_GET_INFO))
        self.assertEqual(info.version, 0x31)
        self.assertTrue(info.usb_ready)
        self.assertEqual(info.leds, 3)
        self.assertTrue(info.sleeping)

    def test_payload_validation(self):
        with self.assertRaises(ValueError):
            keyboard_report(0, [1, 2, 3, 4, 5, 6, 7])
        with self.assertRaises(ValueError):
            abs_mouse_payload(0, 4096, 0)
        with self.assertRaises(ValueError):
            rel_mouse_payload(0, 128, 0)


class ClientFakeComTests(unittest.TestCase):
    def test_client_roundtrip(self):
        port = FakeCh9329ComPort()
        client = Ch9329Client(port)
        info = client.get_info()
        self.assertTrue(info.usb_ready)
        client.keyboard(0, [0x04])
        client.abs_mouse(1, 100, 200, 0)
        client.rel_mouse(0, -5, 7, 0)
        self.assertEqual(
            port.received_frames[1],
            bytes.fromhex("57 AB 00 02 08 00 00 04 00 00 00 00 00 10"),
        )
        self.assertEqual(port.keyboard_reports[-1], bytes([0, 0, 4, 0, 0, 0, 0, 0]))
        self.assertEqual(port.abs_reports[-1][0:2], bytes([0x02, 0x01]))
        self.assertEqual(port.rel_reports[-1][0:2], bytes([0x01, 0x00]))

    def test_client_maps_device_error(self):
        port = FakeCh9329ComPort(usb_ready=False)
        client = Ch9329Client(port)
        with self.assertRaises(Ch9329StatusError) as ctx:
            client.keyboard(0, [0x04])
        self.assertEqual(ctx.exception.status, 0xE6)


    def test_client_resyncs_after_stray_byte(self):
        port = FakeCh9329ComPort()
        client = Ch9329Client(port, timeout=0.2)
        port.inject_line_noise(b"\x00")
        self.assertTrue(client.get_info().usb_ready)
        # Der Takt bleibt erhalten: die nächste Anfrage liest ihre eigene Antwort.
        self.assertTrue(client.get_info().usb_ready)
        client.keyboard(0, [])

    def test_client_skips_late_answer_of_other_command(self):
        port = FakeCh9329ComPort()
        client = Ch9329Client(port, timeout=0.2)
        port.inject_line_noise(encode_frame(CMD_KB_GENERAL | 0x80, b"\x00"))
        self.assertEqual(client.get_info().version, 0x31)

    def test_stale_answer_of_same_command_does_not_confirm_next_request(self):
        # Eine verspätete Bestätigung eines früheren Tastaturbefehls darf die
        # E6-Antwort auf die Freigabe nicht verdecken.
        port = FakeCh9329ComPort()
        client = Ch9329Client(port, timeout=0.2)
        port.inject_stale_input(encode_frame(CMD_KB_GENERAL | 0x80, b"\x00"))
        port.e6_when = lambda cmd, payload: cmd == CMD_KB_GENERAL
        with self.assertRaises(Ch9329StatusError) as ctx:
            client.keyboard(0, [])
        self.assertEqual(ctx.exception.status, 0xE6)

    def test_client_skips_frame_with_bad_checksum(self):
        port = FakeCh9329ComPort()
        client = Ch9329Client(port, timeout=0.2)
        corrupt = bytearray(encode_frame(CMD_GET_INFO | 0x80, bytes(8)))
        corrupt[-1] ^= 0xFF
        port.inject_line_noise(bytes(corrupt))
        self.assertTrue(client.get_info().usb_ready)


class CoordinateTests(unittest.TestCase):
    def test_scale_dimensions(self):
        self.assertEqual(scale_dimensions(1920, 1080), (1280, 720))
        self.assertEqual(scale_dimensions(1920, 1200), (1280, 800))
        self.assertEqual(scale_dimensions(1024, 768), (1024, 768))
        self.assertEqual(scale_dimensions(640, 480), (640, 480))

    def test_screenshot_to_abs_corners(self):
        self.assertEqual(screenshot_to_abs(0, 0, 1280, 720), (0, 0))
        self.assertEqual(screenshot_to_abs(1279, 719, 1280, 720), (4095, 4095))
        self.assertEqual(screenshot_to_abs(640, 360, 1280, 720), (2049, 2050))
        with self.assertRaises(ValueError):
            screenshot_to_abs(1280, 0, 1280, 720)
        with self.assertRaises(ValueError):
            screenshot_to_abs(-1, 0, 1280, 720)

    def test_chunk_relative(self):
        self.assertEqual(chunk_relative(0, 0), [])
        self.assertEqual(chunk_relative(127, -127), [(127, -127)])
        steps = chunk_relative(300, -130)
        self.assertEqual(sum(sx for sx, _ in steps), 300)
        self.assertEqual(sum(sy for _, sy in steps), -130)
        self.assertTrue(all(-127 <= sx <= 127 and -127 <= sy <= 127 for sx, sy in steps))
        self.assertEqual(len(steps), 3)


if __name__ == "__main__":
    unittest.main()
