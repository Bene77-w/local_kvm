import contextlib
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from crashcart_mediator import cli
from crashcart_mediator.client import send_request, socket_path
from crashcart_mediator.daemon import MediatorDaemon
from crashcart_mediator.errors import MediatorError
from tests.helpers import fixture_image, make_daemon_mediator


class DaemonSocketTests(unittest.TestCase):
    def test_socket_serializes_and_enforces_controller(self):
        with tempfile.TemporaryDirectory() as tmp:
            desktop = fixture_image("desktop_valid.png")
            mediator, port, capture = make_daemon_mediator(tmp, [desktop])
            daemon = MediatorDaemon(mediator, tmp)
            thread = threading.Thread(target=daemon.serve_forever, daemon=True)
            thread.start()
            try:
                path = socket_path(tmp)
                deadline = time.monotonic() + 3.0
                while not path.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(path.exists())

                shot = send_request(
                    "screenshot", {"timeout": 1.0}, controller="agent-a",
                    state_dir=tmp, auto_start=False, timeout=5.0,
                )
                self.assertEqual(shot["width"], 1280)

                up = send_request(
                    "key", {"spec": "a", "hold": 0}, controller="agent-a",
                    state_dir=tmp, auto_start=False, timeout=5.0,
                )
                self.assertEqual(up["spec"], "a")

                with self.assertRaises(MediatorError) as ctx:
                    send_request(
                        "key", {"spec": "b", "hold": 0}, controller="agent-b",
                        state_dir=tmp, auto_start=False, timeout=5.0,
                    )
                self.assertEqual(ctx.exception.kind, "busy")

                # Nur steuernde Aktionen sind gesperrt; read-only geht weiterhin
                shot_b = send_request(
                    "screenshot", {"timeout": 1.0}, controller="agent-b",
                    state_dir=tmp, auto_start=False, timeout=5.0,
                )
                self.assertEqual(shot_b["height"], 720)

                released = send_request(
                    "release_controller", {}, controller="agent-a",
                    state_dir=tmp, auto_start=False, timeout=5.0,
                )
                self.assertTrue(released["released"])
                result = send_request(
                    "layout", {"layout": "de"}, controller="agent-b",
                    state_dir=tmp, auto_start=False, timeout=5.0,
                )
                self.assertEqual(result["layout"], "de")
                typed = send_request(
                    "type", {"text": "a", "hold": 0}, controller="agent-b",
                    state_dir=tmp, auto_start=False, timeout=5.0,
                )
                self.assertEqual(typed["text"], "a")
                released_all = send_request(
                    "release", {}, controller="agent-b",
                    state_dir=tmp, auto_start=False, timeout=5.0,
                )
                self.assertTrue(released_all["released"])

                stopped = send_request(
                    "stop", {}, controller="agent-a",
                    state_dir=tmp, auto_start=False, timeout=5.0,
                )
                self.assertTrue(stopped["stopped"])
            finally:
                thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertTrue(capture.stopped)
            self.assertTrue(port.closed)
            self.assertFalse(Path(socket_path(tmp)).exists())


class CliTests(unittest.TestCase):
    def _run(self, argv, side_effect=None, return_value=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with mock.patch.object(cli, "send_request") as patched:
                if side_effect is not None:
                    patched.side_effect = side_effect
                else:
                    patched.return_value = return_value or {}
                code = cli.main(argv)
        return code, out.getvalue(), patched

    def test_success_json_and_exit_code(self):
        code, output, patched = self._run(
            ["screenshot", "--state-dir", "/tmp/x"],
            return_value={"path": "/tmp/x/a.png", "width": 1280, "height": 720},
        )
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["width"], 1280)
        self.assertEqual(patched.call_args.args[0], "screenshot")

    def test_error_json_and_exit_code(self):
        code, output, _ = self._run(
            ["info"], side_effect=MediatorError("keine Hardware", "hardware")
        )
        self.assertEqual(code, 4)
        payload = json.loads(output)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["kind"], "hardware")

    def test_timeout_exit_code(self):
        code, output, _ = self._run(
            ["wait", "stable", "--timeout", "1"],
            side_effect=MediatorError("Timeout", "timeout"),
        )
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(output)["kind"], "timeout")

    def test_cli_actions_are_forwarded(self):
        cases = [
            (["double-click", "10", "20"], "double_click"),
            (["right-click", "10", "20"], "right_click"),
            (["layout", "de"], "layout"),
            (["rclick", "5", "-5", "--button", "middle"], "rclick"),
            (["drag", "1", "2", "3", "4"], "drag"),
            (["repeat", "F2", "--duration", "2"], "repeat"),
            (["scroll", "-3"], "scroll"),
            (["wait", "change", "--timeout", "2"], "wait_change"),
        ]
        for argv, expected_action in cases:
            with self.subTest(argv=argv):
                code, output, patched = self._run(argv, return_value={})
                self.assertEqual(code, 0)
                self.assertTrue(json.loads(output)["ok"])
                self.assertEqual(patched.call_args.args[0], expected_action)


if __name__ == "__main__":
    unittest.main()
