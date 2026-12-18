import contextlib
import io
import json
import os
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
                self.assertEqual(port.keyboard_reports[-1], bytes(8))
                self.assertEqual(port.rel_reports[-1], bytes([0x01, 0, 0, 0, 0]))
                self.assertEqual(port.abs_reports[-1][1], 0x00)
            finally:
                thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertTrue(capture.stopped)
            self.assertTrue(port.closed)
            self.assertFalse(Path(socket_path(tmp)).exists())


class DaemonControllerAndSerializationTests(unittest.TestCase):
    def test_invalid_command_does_not_claim_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, _, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            daemon = MediatorDaemon(mediator, tmp)
            with self.assertRaises(MediatorError) as ctx:
                daemon.handle_request(
                    {"action": "layout", "params": {"layout": "fr"}, "controller": "b"}
                )
            self.assertEqual(ctx.exception.kind, "invalid")
            result = daemon.handle_request(
                {"action": "layout", "params": {"layout": "de"}, "controller": "a"}
            )
            self.assertEqual(result["layout"], "de")
            with self.assertRaises(MediatorError) as ctx:
                daemon.handle_request(
                    {"action": "key", "params": {"spec": "a", "hold": 0}, "controller": "b"}
                )
            self.assertEqual(ctx.exception.kind, "busy")
            self.assertFalse(
                daemon.handle_request(
                    {"action": "release_controller", "params": {}, "controller": "b"}
                )["released"]
            )
            self.assertTrue(
                daemon.handle_request(
                    {"action": "release_controller", "params": {}, "controller": "a"}
                )["released"]
            )

    def test_lease_expires_and_read_only_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, _, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            daemon = MediatorDaemon(mediator, tmp, lease_timeout=0.2)
            daemon.handle_request(
                {"action": "key", "params": {"spec": "a", "hold": 0}, "controller": "a"}
            )
            time.sleep(0.12)
            daemon.handle_request(
                {"action": "screenshot", "params": {"timeout": 1.0}, "controller": "a"}
            )
            time.sleep(0.12)
            with self.assertRaises(MediatorError) as ctx:
                daemon.handle_request(
                    {"action": "key", "params": {"spec": "b", "hold": 0}, "controller": "b"}
                )
            self.assertEqual(ctx.exception.kind, "busy")
            time.sleep(0.12)
            daemon.handle_request(
                {"action": "key", "params": {"spec": "b", "hold": 0}, "controller": "b"}
            )

    def test_inputs_are_serialized_over_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, _, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            original_key = mediator.key
            intervals: list[tuple[float, float]] = []

            def slow_key(spec, hold=0.08):
                started = time.monotonic()
                try:
                    return original_key(spec, hold=hold)
                finally:
                    intervals.append((started, time.monotonic()))

            mediator.key = slow_key
            daemon = MediatorDaemon(mediator, tmp)
            thread = threading.Thread(target=daemon.serve_forever, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 3.0
                while not socket_path(tmp).exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                results: list[dict] = []

                def send(spec: str):
                    results.append(
                        send_request(
                            "key", {"spec": spec, "hold": 0}, controller="same",
                            state_dir=tmp, auto_start=False, timeout=5.0,
                        )
                    )

                threads = [
                    threading.Thread(target=send, args=("a",)),
                    threading.Thread(target=send, args=("b",)),
                ]
                for item in threads:
                    item.start()
                for item in threads:
                    item.join(timeout=5.0)
                self.assertEqual(len(results), 2)
                intervals.sort()
                self.assertEqual(len(intervals), 2)
                self.assertLessEqual(intervals[0][1], intervals[1][0] + 1e-6)
                send_request(
                    "stop", {}, controller="same", state_dir=tmp, auto_start=False, timeout=5.0
                )
            finally:
                thread.join(timeout=3.0)

    def test_second_daemon_cannot_acquire_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, _, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            first = MediatorDaemon(mediator, tmp)
            second = MediatorDaemon(mediator, tmp)
            first._acquire_lock()
            try:
                with self.assertRaises(MediatorError) as ctx:
                    second._acquire_lock()
                self.assertEqual(ctx.exception.kind, "busy")
            finally:
                first._release_lock()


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

    def test_argparse_error_is_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["screenshot", "--timeout", "inf"])
        self.assertEqual(ctx.exception.code, 2)
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["kind"], "invalid")

    def test_relative_output_is_resolved_from_caller_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = os.getcwd()
            os.chdir(tmp)
            try:
                code, output, patched = self._run(
                    ["screenshot", "--output", "bild.png"],
                    return_value={"path": str(Path(tmp) / "bild.png"), "width": 1, "height": 1},
                )
            finally:
                os.chdir(previous)
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(output)["ok"])
            params = patched.call_args.kwargs["params"]
            self.assertEqual(params["output"], str(Path(tmp) / "bild.png"))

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
