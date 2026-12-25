import contextlib
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from crashcart_mediator import cli
from crashcart_mediator.client import send_request, socket_path
from crashcart_mediator.daemon import MediatorDaemon
from crashcart_mediator.errors import EXIT_CODES, MediatorError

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

                # Beenden schaltet den Capture-Stream ab: nur der steuernde Agent darf es.
                with self.assertRaises(MediatorError) as ctx:
                    send_request(
                        "stop", {}, controller="agent-a",
                        state_dir=tmp, auto_start=False, timeout=5.0,
                    )
                self.assertEqual(ctx.exception.kind, "busy")
                with self.assertRaises(MediatorError) as ctx:
                    send_request("stop", {}, state_dir=tmp, auto_start=False, timeout=5.0)
                self.assertEqual(ctx.exception.kind, "invalid")
                stopped = send_request(
                    "stop", {}, controller="agent-b",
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


def _start_daemon(tmp: str, mediator) -> tuple[MediatorDaemon, threading.Thread]:
    daemon = MediatorDaemon(mediator, tmp)
    thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    thread.start()
    deadline = time.monotonic() + 3.0
    while not socket_path(tmp).exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    return daemon, thread


class DaemonCancellationTests(unittest.TestCase):
    def test_closed_client_aborts_running_input_and_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, port, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            _, thread = _start_daemon(tmp, mediator)
            try:
                # Wie Strg+C in der CLI: Anfrage senden, Verbindung schließen.
                client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                client.connect(str(socket_path(tmp)))
                request = {
                    "action": "repeat",
                    "params": {"spec": "F2", "duration": 30, "interval": 0.01, "hold": 0},
                    "controller": "agent-a",
                }
                client.sendall((json.dumps(request) + "\n").encode())
                time.sleep(0.2)
                client.close()

                started = time.monotonic()
                info = send_request(
                    "info", {}, controller="agent-a", state_dir=tmp,
                    auto_start=False, timeout=5.0,
                )
                self.assertTrue(info["usb_ready"])
                self.assertLess(time.monotonic() - started, 1.0)
                self.assertEqual(port.keyboard_reports[-1], bytes(8))
                presses_after_abort = len(port.keyboard_reports)
                time.sleep(0.1)
                self.assertEqual(len(port.keyboard_reports), presses_after_abort)
            finally:
                send_request("stop", {}, controller="agent-a", state_dir=tmp,
                             auto_start=False, timeout=5.0)
                thread.join(timeout=3.0)


class DaemonEmergencyReleaseTests(unittest.TestCase):
    def test_release_from_second_client_aborts_running_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, port, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            _, thread = _start_daemon(tmp, mediator)
            outcome: dict = {}

            def hold_key():
                try:
                    send_request(
                        "key", {"spec": "a", "hold": 30}, controller="agent-a",
                        state_dir=tmp, auto_start=False, timeout=40.0,
                    )
                except MediatorError as exc:
                    outcome["error"] = exc

            holder = threading.Thread(target=hold_key)
            holder.start()
            try:
                deadline = time.monotonic() + 3.0
                while not port.keyboard_reports and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(port.keyboard_reports)

                started = time.monotonic()
                released = send_request(
                    "release", {}, state_dir=tmp, auto_start=False, timeout=5.0
                )
                self.assertTrue(released["released"])
                # Wartet nicht die 30 s Haltezeit ab.
                self.assertLess(time.monotonic() - started, 2.0)
                holder.join(timeout=3.0)
                self.assertFalse(holder.is_alive())
                self.assertEqual(outcome["error"].kind, "cancelled")
                self.assertEqual(port.keyboard_reports[-1], bytes(8))
            finally:
                send_request("stop", {}, controller="agent-a", state_dir=tmp,
                             auto_start=False, timeout=5.0)
                thread.join(timeout=3.0)
                holder.join(timeout=3.0)


class DaemonAbortOrderTests(unittest.TestCase):
    def test_input_queued_before_release_is_cancelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, port, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            daemon = MediatorDaemon(mediator, tmp)
            outcome: dict = {}

            def queued_key():
                try:
                    daemon.handle_request(
                        {"action": "key", "params": {"spec": "a", "hold": 0}, "controller": "a"}
                    )
                except MediatorError as exc:
                    outcome["error"] = exc

            # Eine laufende Aktion hält den Lock, ein zweiter key wartet bereits.
            daemon._execution_lock.acquire()
            waiter = threading.Thread(target=queued_key)
            waiter.start()
            time.sleep(0.1)
            daemon._abort_running_action()  # wie eine eintreffende Not-Freigabe
            daemon._execution_lock.release()
            waiter.join(timeout=3.0)
            self.assertEqual(outcome["error"].kind, "cancelled")
            self.assertFalse(any(report[2] for report in port.keyboard_reports))

    def test_cleanup_without_lock_leaves_com_port_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, port, capture = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            daemon = MediatorDaemon(mediator, tmp)
            daemon._execution_lock.acquire()  # Aktion hängt am COM-Port
            try:
                with mock.patch("crashcart_mediator.daemon.SHUTDOWN_LOCK_TIMEOUT", 0.05):
                    daemon._cleanup()
            finally:
                daemon._execution_lock.release()
            self.assertEqual(port.parsed_commands, [])
            self.assertFalse(port.closed)
            self.assertTrue(capture.stopped)


class DaemonScreenViewTests(unittest.TestCase):
    def test_observer_screenshot_does_not_reset_controller_click_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            desktop = fixture_image("desktop_valid.png")
            mediator, port, capture = make_daemon_mediator(tmp, [desktop])
            daemon = MediatorDaemon(mediator, tmp)
            daemon.handle_request(
                {"action": "screenshot", "params": {"timeout": 1.0}, "controller": "a"}
            )
            # Das Bild ändert sich, ein zuschauender Agent holt einen Screenshot.
            capture.set(fixture_image("green_valid.png"))
            daemon.handle_request(
                {"action": "screenshot", "params": {"timeout": 1.0}, "controller": "watcher"}
            )
            # Der steuernde Agent hat das neue Bild nie gesehen: sein Klick ist veraltet.
            with self.assertRaises(MediatorError) as ctx:
                daemon.handle_request(
                    {"action": "click", "params": {"x": 10, "y": 10}, "controller": "a"}
                )
            self.assertEqual(ctx.exception.kind, "stale")
            self.assertEqual(port.abs_reports, [])


class _InProcessDaemon:
    """Wie ein gestarteter Daemon-Prozess, läuft aber als Thread mit Fake-Hardware."""

    def __init__(self, tmp: str):
        mediator, _, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
        self.daemon = MediatorDaemon(mediator, tmp)
        self.exit_code: int | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            self.daemon.serve_forever()
            self.exit_code = 0
        except MediatorError as exc:
            self.exit_code = exc.exit_code

    def poll(self):
        return self.exit_code


class ClientAutoStartTests(unittest.TestCase):
    def test_concurrent_first_calls_start_one_daemon(self):
        with tempfile.TemporaryDirectory() as tmp:
            spawned: list[_InProcessDaemon] = []

            def spawn(directory):
                time.sleep(0.1)  # Startzeit des echten Prozesses
                process = _InProcessDaemon(str(directory))
                spawned.append(process)
                return process

            results: list[dict] = []
            errors: list[Exception] = []

            def first_call():
                try:
                    results.append(send_request(
                        "info", {}, state_dir=tmp, timeout=5.0, startup_timeout=3.0
                    ))
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            with mock.patch("crashcart_mediator.client.spawn_daemon", side_effect=spawn):
                callers = [threading.Thread(target=first_call) for _ in range(3)]
                for caller in callers:
                    caller.start()
                for caller in callers:
                    caller.join(timeout=10.0)
            try:
                self.assertEqual(errors, [])
                self.assertEqual(len(results), 3)
                self.assertEqual(len(spawned), 1)
            finally:
                send_request(
                    "stop", {}, controller="test", state_dir=tmp, auto_start=False, timeout=5.0
                )
                for process in spawned:
                    process.thread.join(timeout=3.0)

    def test_start_waits_while_previous_daemon_still_holds_lock(self):
        # Direkt nach `stop` hat der alte Daemon den Socket schon geschlossen,
        # räumt aber noch auf und hält den Lock: der neue Start endet mit busy.
        with tempfile.TemporaryDirectory() as tmp:
            class _LockBusyProcess:
                def poll(self):
                    return EXIT_CODES["busy"]

            spawned: list[object] = []

            def spawn(directory):
                process = _LockBusyProcess() if not spawned else _InProcessDaemon(str(directory))
                spawned.append(process)
                return process

            with mock.patch("crashcart_mediator.client.spawn_daemon", side_effect=spawn):
                result = send_request("info", {}, state_dir=tmp, timeout=5.0, startup_timeout=3.0)
            try:
                self.assertIn("usb_ready", result)
                self.assertEqual(len(spawned), 2)
            finally:
                send_request(
                    "stop", {}, controller="test", state_dir=tmp, auto_start=False, timeout=5.0
                )
                spawned[-1].thread.join(timeout=3.0)

    def test_failed_daemon_start_reports_its_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            class _ExitedProcess:
                def poll(self):
                    return 4

            def spawn(directory):
                (Path(directory) / "daemon.log").write_text("Capture-Gerät nicht gefunden\n")
                return _ExitedProcess()

            with mock.patch("crashcart_mediator.client.spawn_daemon", side_effect=spawn):
                with self.assertRaises(MediatorError) as ctx:
                    send_request("info", {}, state_dir=tmp, timeout=5.0, startup_timeout=1.0)
            self.assertEqual(ctx.exception.kind, "hardware")
            self.assertIn("Capture-Gerät nicht gefunden", str(ctx.exception))


class DaemonControllerAndSerializationTests(unittest.TestCase):
    def test_input_requires_controller_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, port, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            daemon = MediatorDaemon(mediator, tmp)
            # Lesen geht ohne Kennung, Eingaben nicht: zwei Agenten ohne Kennung
            # würden sich sonst unbemerkt gegenseitig steuern.
            daemon.handle_request({"action": "screenshot", "params": {"timeout": 1.0}})
            with self.assertRaises(MediatorError) as ctx:
                daemon.handle_request({"action": "key", "params": {"spec": "a", "hold": 0}})
            self.assertEqual(ctx.exception.kind, "invalid")
            self.assertIn("CRASHCART_CONTROLLER", str(ctx.exception))
            self.assertEqual(port.keyboard_reports, [])

    def test_emergency_release_works_without_identity_and_keeps_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, port, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            daemon = MediatorDaemon(mediator, tmp)
            daemon.handle_request(
                {"action": "key", "params": {"spec": "a", "hold": 0}, "controller": "a"}
            )
            reports_before = len(port.keyboard_reports)
            # Freigeben darf jeder, auch ohne Kennung (z. B. ein Mensch nach
            # einem Fehler); die Steuerung bleibt beim aktiven Agenten.
            daemon.handle_request({"action": "release", "params": {}})
            self.assertGreater(len(port.keyboard_reports), reports_before)
            self.assertEqual(port.keyboard_reports[-1][0], 0)
            self.assertEqual(daemon.active_controller, "a")

    def test_wrong_parameter_types_are_invalid_not_internal(self):
        with tempfile.TemporaryDirectory() as tmp:
            mediator, port, _ = make_daemon_mediator(tmp, [fixture_image("desktop_valid.png")])
            daemon = MediatorDaemon(mediator, tmp)
            for action, params in (
                ("type", {"text": 5}),
                ("key", {"spec": ["a"]}),
                ("layout", {"layout": 1}),
                ("key", {}),
            ):
                with self.subTest(action=action, params=params):
                    with self.assertRaises(MediatorError) as ctx:
                        daemon.handle_request(
                            {"action": action, "params": params, "controller": "a"}
                        )
                    self.assertEqual(ctx.exception.kind, "invalid")
            self.assertEqual(port.keyboard_reports, [])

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

    def test_cli_arguments_become_action_params(self):
        cases = [
            (["click", "10", "20"], "click", {"x": 10, "y": 20, "button": "left", "hold": 0.05}),
            (["move", "1", "2"], "move", {"x": 1, "y": 2}),
            (["layout"], "layout", {}),
            (["wait", "stable", "--timeout", "2"], "wait_stable", {"timeout": 2.0, "interval": 0.1}),
            (["type", "ab"], "type", {"text": "ab", "hold": 0.02, "delay": 0.0}),
            (
                ["key", "Down", "--count", "5", "--screenshot"],
                "key",
                {"spec": "Down", "hold": 0.08, "count": 5, "interval": 0.05, "screenshot": True},
            ),
            (["keys", "ps", "right:8"], "keys", {"steps": ["ps", "right:8"]}),
            (
                ["screenshot", "--region", "1", "2", "30", "40"],
                "screenshot",
                {"timeout": 10.0, "region": [1.0, 2.0, 30.0, 40.0]},
            ),
        ]
        for argv, action, params in cases:
            with self.subTest(argv=argv):
                code, _, patched = self._run(argv, return_value={})
                self.assertEqual(code, 0)
                self.assertEqual(patched.call_args.args[0], action)
                self.assertEqual(patched.call_args.kwargs["params"], params)

    def test_cli_edge_cases_keep_previous_behaviour(self):
        _, _, patched = self._run(["screenshot", "--output", ""], return_value={})
        self.assertNotIn("output", patched.call_args.kwargs["params"])
        # Ungültiger Timeout geht an den Daemon (Exit 2), der Socket wartet trotzdem.
        _, _, patched = self._run(["screenshot", "--timeout=-121"], return_value={})
        self.assertGreaterEqual(patched.call_args.kwargs["timeout"], 120.0)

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
