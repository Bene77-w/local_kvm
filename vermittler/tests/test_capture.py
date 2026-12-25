import os
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from crashcart_mediator.capture import UstreamerCapture
from crashcart_mediator.errors import MediatorError, NoSignalError

from tests.helpers import FIXTURES

FAKE_USTREAMER = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import http.server
    import os
    import sys

    port = 0
    for arg in sys.argv[1:]:
        if arg.startswith("--port="):
            port = int(arg.split("=", 1)[1])
    data = open(os.environ["FAKE_SNAPSHOT_FILE"], "rb").read()
    send_header = os.environ.get("FAKE_NO_HEADER") != "1"
    online = os.environ.get("FAKE_ONLINE", "true")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            if send_header:
                self.send_header("X-UStreamer-Online", online)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    http.server.HTTPServer(("127.0.0.1", port), Handler).serve_forever()
    """
)

EXIT_USTREAMER = "#!/usr/bin/env python3\nimport sys\nsys.exit(1)\n"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # Zombie zählt als beendet (Elternprozess existiert nicht mehr, init räumt ab).
    try:
        with open(f"/proc/{pid}/stat") as stat:
            return stat.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return False


def _make_script(directory: Path, body: str) -> Path:
    script = directory / "fake_ustreamer.py"
    script.write_text(body)
    script.chmod(0o755)
    return script


class CaptureTests(unittest.TestCase):
    def test_start_fetch_stop_with_fake_ustreamer(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = _make_script(tmp_path, FAKE_USTREAMER)
            device = tmp_path / "video"
            device.write_bytes(b"")
            capture = UstreamerCapture(
                device=str(device),
                binary=str(script),
                port=_free_port(),
                startup_timeout=3.0,
            )
            with mock.patch.dict(
                os.environ, {"FAKE_SNAPSHOT_FILE": str(FIXTURES / "placeholder_black.jpg")}
            ):
                capture.start()
                try:
                    image = capture.fetch()
                    self.assertEqual(image.size, (1920, 1080))
                finally:
                    capture.stop()
            with self.assertRaises(MediatorError) as ctx:
                capture.fetch()
            self.assertEqual(ctx.exception.kind, "hardware")

    def test_without_configured_port_two_captures_run_side_by_side(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = _make_script(tmp_path, FAKE_USTREAMER)
            device = tmp_path / "video"
            device.write_bytes(b"")
            env = {
                "FAKE_SNAPSHOT_FILE": str(FIXTURES / "placeholder_black.jpg"),
                "CRASHCART_USTREAMER_PORT": "",
            }
            with mock.patch.dict(os.environ, env):
                captures = [
                    UstreamerCapture(device=str(device), binary=str(script)) for _ in range(2)
                ]
                try:
                    for capture in captures:
                        capture.start()
                    self.assertNotEqual(captures[0].port, captures[1].port)
                    for capture in captures:
                        self.assertEqual(capture.fetch().size, (1920, 1080))
                finally:
                    for capture in captures:
                        capture.stop()

    def test_configured_port_is_kept(self):
        with mock.patch.dict(os.environ, {"CRASHCART_USTREAMER_PORT": "18080"}):
            self.assertEqual(
                UstreamerCapture().stream_url, "http://127.0.0.1:18080/stream"
            )

    def test_start_fails_when_process_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = _make_script(tmp_path, EXIT_USTREAMER)
            device = tmp_path / "video"
            device.write_bytes(b"")
            capture = UstreamerCapture(
                device=str(device),
                binary=str(script),
                port=_free_port(),
                startup_timeout=1.0,
            )
            with self.assertRaises(MediatorError) as ctx:
                capture.start()
            self.assertEqual(ctx.exception.kind, "hardware")

    def test_start_rejects_foreign_snapshot_without_ustreamer_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script = _make_script(tmp_path, FAKE_USTREAMER)
            device = tmp_path / "video"
            device.write_bytes(b"")
            capture = UstreamerCapture(
                device=str(device),
                binary=str(script),
                port=_free_port(),
                startup_timeout=0.3,
            )
            with mock.patch.dict(
                os.environ,
                {
                    "FAKE_SNAPSHOT_FILE": str(FIXTURES / "placeholder_black.jpg"),
                    "FAKE_NO_HEADER": "1",
                },
            ):
                with self.assertRaises(MediatorError) as ctx:
                    capture.start()
            self.assertEqual(ctx.exception.kind, "hardware")

    def _fake_capture(self, tmp_path: Path, startup_timeout: float = 3.0) -> UstreamerCapture:
        script = _make_script(tmp_path, FAKE_USTREAMER)
        device = tmp_path / "video"
        device.write_bytes(b"")
        return UstreamerCapture(
            device=str(device), binary=str(script), port=_free_port(),
            startup_timeout=startup_timeout,
        )

    def test_offline_snapshot_is_reported_as_missing_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            capture = self._fake_capture(Path(tmp))
            with mock.patch.dict(
                os.environ,
                {
                    "FAKE_SNAPSHOT_FILE": str(FIXTURES / "desktop_valid.png"),
                    "FAKE_ONLINE": "false",
                },
            ):
                # Kein HDMI-Signal ist kein Hardwaredefekt: der Start gelingt.
                capture.start()
                try:
                    with self.assertRaises(NoSignalError):
                        capture.fetch()
                finally:
                    capture.stop()

    def test_damaged_snapshot_counts_as_missing_signal(self):
        # An echter Hardware kam direkt nach dem Streamstart ein kaputtes Bild und
        # brach `wait stable` mit einem Hardwarefehler ab.
        with tempfile.TemporaryDirectory() as tmp:
            capture = self._fake_capture(Path(tmp))
            good = FIXTURES / "desktop_valid.png"
            with mock.patch.dict(os.environ, {"FAKE_SNAPSHOT_FILE": str(good)}):
                capture.start()
                try:
                    damaged = (good.read_bytes()[:2000], True)
                    with (
                        mock.patch.object(capture, "_snapshot_bytes", return_value=damaged),
                        self.assertRaisesRegex(NoSignalError, "kein gültiges Bild"),
                    ):
                        capture.fetch()
                    capture.fetch()  # das nächste heile Bild geht wieder
                finally:
                    capture.stop()

    def test_ustreamer_dies_with_killed_daemon(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            capture = self._fake_capture(tmp_path)
            owner = textwrap.dedent(
                f"""\
                import sys, time
                from crashcart_mediator.capture import UstreamerCapture
                capture = UstreamerCapture(
                    device={capture.device!r}, binary={capture.binary!r}, port={capture.port},
                    startup_timeout=3.0,
                )
                capture.start()
                print(capture._process.pid, flush=True)
                time.sleep(60)
                """
            )
            env = {
                **os.environ,
                "FAKE_SNAPSHOT_FILE": str(FIXTURES / "desktop_valid.png"),
                "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
            }
            daemon = subprocess.Popen(
                [sys.executable, "-c", owner], stdout=subprocess.PIPE, env=env, text=True
            )
            try:
                child_pid = int(daemon.stdout.readline())
                daemon.send_signal(signal.SIGKILL)
                daemon.wait(timeout=5)
                deadline = time.monotonic() + 3.0
                while _process_alive(child_pid) and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertFalse(_process_alive(child_pid))
            finally:
                daemon.kill()
                daemon.stdout.close()

    def test_missing_device_fails(self):
        capture = UstreamerCapture(device="/nicht/vorhanden/video0", startup_timeout=0.1)
        with self.assertRaises(MediatorError) as ctx:
            capture.start()
        self.assertEqual(ctx.exception.kind, "hardware")


if __name__ == "__main__":
    unittest.main()
