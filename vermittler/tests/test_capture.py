import os
import socket
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from crashcart_mediator.capture import UstreamerCapture
from crashcart_mediator.errors import MediatorError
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

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            if send_header:
                self.send_header("X-UStreamer-Online", "true")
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

    def test_missing_device_fails(self):
        capture = UstreamerCapture(device="/nicht/vorhanden/video0", startup_timeout=0.1)
        with self.assertRaises(MediatorError) as ctx:
            capture.start()
        self.assertEqual(ctx.exception.kind, "hardware")


if __name__ == "__main__":
    unittest.main()
