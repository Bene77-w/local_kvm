import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from crashcart_mediator import daemon
from crashcart_mediator.client import send_request, socket_path
from crashcart_mediator.preview import PreviewProcess, preview_enabled
from crashcart_mediator.serial_port import Ch9329Client
from tests.helpers import FakeCapture, FakeCh9329ComPort, fixture_image


class PreviewEnabledTests(unittest.TestCase):
    def test_enabled_with_x11_or_wayland_display(self):
        self.assertTrue(preview_enabled({"DISPLAY": ":0"}))
        self.assertTrue(preview_enabled({"WAYLAND_DISPLAY": "wayland-0"}))

    def test_disabled_without_display(self):
        self.assertFalse(preview_enabled({}))

    def test_disabled_by_environment_even_with_display(self):
        for value in ("0", "false", "off", "no", "OFF"):
            with self.subTest(value=value):
                self.assertFalse(
                    preview_enabled({"DISPLAY": ":0", "CRASHCART_PREVIEW": value})
                )


class _FakeProcess:
    def __init__(self):
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


class PreviewProcessTests(unittest.TestCase):
    def test_start_spawns_preview_module_with_snapshot_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            process = _FakeProcess()
            captured: dict = {}

            def fake_popen(cmd, **kwargs):
                captured["cmd"] = cmd
                captured["kwargs"] = kwargs
                return process

            preview = PreviewProcess(
                "http://127.0.0.1:18080/snapshot",
                tmp,
                env={"DISPLAY": ":0", "PYTHONPATH": "/alt"},
                popen=fake_popen,
            )
            self.assertTrue(preview.start())
            cmd = captured["cmd"]
            self.assertEqual(cmd[:3], [sys.executable, "-m", "crashcart_mediator.preview"])
            self.assertIn("--snapshot-url", cmd)
            self.assertIn("http://127.0.0.1:18080/snapshot", cmd)
            self.assertIn("--lock-file", cmd)
            self.assertIn(str(Path(tmp) / "preview.lock"), cmd)
            kwargs = captured["kwargs"]
            self.assertTrue(kwargs["start_new_session"])
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            child_env = kwargs["env"]
            package_parent = str(Path(daemon.__file__).resolve().parent.parent)
            self.assertTrue(child_env["PYTHONPATH"].startswith(package_parent))
            self.assertTrue((Path(tmp) / "preview.log").exists())
            self.assertTrue(preview.running)

            preview.stop()
            self.assertTrue(process.terminated)
            self.assertFalse(preview.running)

    def test_disabled_without_display_does_not_spawn(self):
        with tempfile.TemporaryDirectory() as tmp:
            popen = mock.Mock()
            preview = PreviewProcess(
                "http://127.0.0.1:8080/snapshot", tmp, env={}, popen=popen
            )
            self.assertFalse(preview.start())
            popen.assert_not_called()
            preview.stop()

    def test_start_failure_is_non_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            def failing_popen(*args, **kwargs):
                raise OSError("kein Display")

            preview = PreviewProcess(
                "http://127.0.0.1:8080/snapshot",
                tmp,
                env={"DISPLAY": ":0"},
                popen=failing_popen,
            )
            self.assertFalse(preview.start())
            preview.stop()


class _FakeProductionCapture(FakeCapture):
    snapshot_url = "http://127.0.0.1:18080/snapshot"


class _FakePreview:
    instances: list["_FakePreview"] = []

    def __init__(self, snapshot_url, state_dir):
        self.snapshot_url = snapshot_url
        self.state_dir = state_dir
        self.started = False
        self.stopped = False
        _FakePreview.instances.append(self)

    def start(self):
        self.started = True
        return True

    def stop(self):
        self.stopped = True


class ProductionDaemonPreviewTests(unittest.TestCase):
    def test_production_daemon_starts_and_stops_preview(self):
        _FakePreview.instances = []
        with tempfile.TemporaryDirectory() as tmp:
            capture = _FakeProductionCapture([fixture_image("desktop_valid.png")])
            client = Ch9329Client(FakeCh9329ComPort())
            with mock.patch.object(daemon, "UstreamerCapture", return_value=capture), \
                    mock.patch.object(daemon, "open_serial_client", return_value=client), \
                    mock.patch.object(daemon, "PreviewProcess", _FakePreview):
                thread = threading.Thread(
                    target=daemon.run_production_daemon, args=(tmp,), daemon=True
                )
                thread.start()
                try:
                    path = socket_path(tmp)
                    deadline = time.monotonic() + 3.0
                    while not path.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(path.exists())
                    self.assertEqual(len(_FakePreview.instances), 1)
                    preview = _FakePreview.instances[0]
                    self.assertTrue(preview.started)
                    self.assertEqual(preview.snapshot_url, capture.snapshot_url)

                    send_request(
                        "stop", {}, controller="test", state_dir=tmp,
                        auto_start=False, timeout=5.0,
                    )
                finally:
                    thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            preview = _FakePreview.instances[0]
            self.assertTrue(preview.stopped)


if __name__ == "__main__":
    unittest.main()
