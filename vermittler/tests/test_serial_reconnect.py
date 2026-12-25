"""COM-Port-Verlust gegen ein echtes Pseudoterminal: pyserial und termios laufen mit."""

import os
import select
import tempfile
import threading
import time
import tty
import unittest
from pathlib import Path

from crashcart_mediator.daemon import MediatorDaemon
from crashcart_mediator.errors import MediatorError
from crashcart_mediator.mediator import Mediator
from crashcart_mediator.serial_port import open_serial_client

from tests.helpers import FakeCapture, FakeCh9329ComPort, fixture_image


class PluggableEsp32:
    """Fake-Firmware hinter einem Gerätepfad, der wie `/dev/serial/by-id` gleich bleibt."""

    def __init__(self, path: Path):
        self.path = path
        self.firmware = FakeCh9329ComPort()
        self.plug()

    def plug(self) -> None:
        self._master, slave = os.openpty()
        tty.setraw(slave)
        self.path.symlink_to(os.ttyname(slave))
        self._unplugged = threading.Event()
        self._thread = threading.Thread(target=self._serve, args=(slave,), daemon=True)
        self._thread.start()

    def unplug(self) -> None:
        self.path.unlink()
        self._unplugged.set()
        self._thread.join(timeout=3.0)

    def _serve(self, slave: int) -> None:
        # Der Slave bleibt hier offen, sonst meldet der Master EIO, bevor der Vermittler öffnet.
        try:
            while not self._unplugged.is_set():
                if select.select([self._master], [], [], 0.01)[0]:
                    self.firmware.write(os.read(self._master, 256))
                    os.write(self._master, self.firmware.read(256))
        finally:
            os.close(slave)
            os.close(self._master)


class SerialReconnectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.esp32 = PluggableEsp32(Path(tmp.name) / "usb-1a86_test")
        self.addCleanup(lambda: self.esp32.path.is_symlink() and self.esp32.unplug())
        client = open_serial_client(str(self.esp32.path))
        self.addCleanup(client.close)
        capture = FakeCapture([fixture_image("desktop_valid.png")])
        self.daemon = MediatorDaemon(Mediator(client, capture, tmp.name), tmp.name)

    def request(self, action: str, **params) -> dict:
        return self.daemon.handle_request(
            {"action": action, "params": params, "controller": "agent-a"}
        )

    def assert_hardware_error(self, action: str, **params) -> None:
        with self.assertRaises(MediatorError) as ctx:
            self.request(action, **params)
        self.assertEqual(ctx.exception.exit_code, 4)

    def pressed_keys(self) -> list[int]:
        return [report[2] for report in self.esp32.firmware.keyboard_reports if report[2]]

    def test_unplugged_port_is_hardware_error_and_reopens_after_replug(self):
        self.assertTrue(self.request("info")["usb_ready"])
        self.esp32.unplug()
        self.assert_hardware_error("info")
        self.assert_hardware_error("info")

        self.esp32.plug()
        self.assertTrue(self.request("info")["usb_ready"])

    def test_input_hitting_replugged_port_is_reported_and_not_repeated(self):
        self.request("key", spec="a", hold=0)
        self.esp32.unplug()
        self.esp32.plug()

        # Der Vermittler hält noch den alten Port: melden, nicht heimlich nachholen.
        self.assert_hardware_error("key", spec="b", hold=0)
        self.request("key", spec="c", hold=0)
        self.assertEqual(self.pressed_keys(), [0x04, 0x06])

    def test_replug_while_key_is_held_releases_without_pressing_again(self):
        errors: list[MediatorError] = []

        def hold_key():
            try:
                self.request("key", spec="a", hold=30)
            except MediatorError as exc:
                errors.append(exc)

        holder = threading.Thread(target=hold_key, daemon=True)
        holder.start()
        deadline = time.monotonic() + 3.0
        while not self.pressed_keys() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.esp32.unplug()
        presses = self.pressed_keys()
        self.assertTrue(presses)
        self.esp32.plug()
        holder.join(timeout=3.0)

        self.assertEqual([exc.exit_code for exc in errors], [4])
        self.assertEqual(self.pressed_keys(), presses)
        self.assertEqual(self.esp32.firmware.keyboard_reports[-1], bytes(8))


if __name__ == "__main__":
    unittest.main()
