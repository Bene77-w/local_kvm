"""Optionales Vorschaufenster für den Capture-Stream des Vermittlers."""

from __future__ import annotations

import argparse
import fcntl
import http.client
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Mapping, Protocol

from .lifetime import die_with_parent

PREVIEW_DISABLED_VALUES = {"0", "false", "off", "no"}
DEFAULT_TITLE = "Local KVM – Capture"
DEFAULT_INTERVAL = 0.1
DEFAULT_WIDTH = 480
DEFAULT_HEIGHT = 270
MIN_WIDTH = 160
MIN_HEIGHT = 90


class _Process(Protocol):
    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


def preview_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Vorschau ist an, sofern ein Display verfügbar und sie nicht deaktiviert ist."""
    values = os.environ if env is None else env
    if values.get("CRASHCART_PREVIEW", "").strip().lower() in PREVIEW_DISABLED_VALUES:
        return False
    return bool(values.get("DISPLAY") or values.get("WAYLAND_DISPLAY"))


class PreviewProcess:
    """Startet und beendet das Vorschaufenster als eigenen Prozess."""

    def __init__(
        self,
        snapshot_url: str,
        state_dir: str | Path,
        *,
        env: Mapping[str, str] | None = None,
        popen: Callable[..., _Process] | None = None,
    ):
        self.snapshot_url = snapshot_url
        self.state_dir = Path(state_dir)
        self._env = dict(os.environ if env is None else env)
        self._popen = popen or subprocess.Popen
        self._process: _Process | None = None

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def command(self) -> list[str]:
        return [
            sys.executable,
            "-m",
            "crashcart_mediator.preview",
            "--snapshot-url",
            self.snapshot_url,
            "--lock-file",
            str(self.state_dir / "preview.lock"),
        ]

    def start(self) -> bool:
        if not preview_enabled(self._env):
            return False
        if self._process is not None:
            if self._process.poll() is None:
                return True
            self._process = None
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            log_file = open(self.state_dir / "preview.log", "ab", buffering=0)
        except OSError:
            return False
        try:
            child_env = dict(self._env)
            package_parent = str(Path(__file__).resolve().parent.parent)
            existing = child_env.get("PYTHONPATH")
            child_env["PYTHONPATH"] = package_parent + (
                os.pathsep + existing if existing else ""
            )
            process = self._popen(
                self.command(),
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=log_file,
                start_new_session=True,
                env=child_env,
                preexec_fn=die_with_parent,
            )
        except OSError as exc:
            try:
                log_file.write(f"Vorschau-Start fehlgeschlagen: {exc}\n".encode())
            except OSError:
                pass
            return False
        finally:
            log_file.close()
        self._process = process
        # Kindprozess automatisch einsammeln, falls das Fenster geschlossen wird.
        threading.Thread(target=process.wait, daemon=True).start()
        return True

    def stop(self) -> None:
        process = self._process
        self._process = None
        if process is None:
            return
        if process.poll() is not None:
            return
        try:
            process.terminate()
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
        except OSError:
            pass


def _acquire_lock(path: Path) -> int | None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def run_preview(
    snapshot_url: str,
    *,
    title: str = DEFAULT_TITLE,
    interval: float = DEFAULT_INTERVAL,
) -> int:
    """Zeigt Snapshots des laufenden ustreamer in einem resizbaren GTK-Fenster."""
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

    stop_event = threading.Event()
    state: dict[str, object] = {"pixbuf": None, "closed": False}

    window = Gtk.Window()
    window.set_title(title)
    window.set_default_size(DEFAULT_WIDTH, DEFAULT_HEIGHT)
    window.set_size_request(MIN_WIDTH, MIN_HEIGHT)
    window.set_resizable(True)

    try:
        display = Gdk.Display.get_default()
        monitor = None
        if display is not None:
            monitor = display.get_primary_monitor() or display.get_monitor(0)
        if monitor is not None:
            geometry = monitor.get_geometry()
            x = geometry.x + max(0, geometry.width - DEFAULT_WIDTH - 40)
            window.move(x, geometry.y + 40)
    except Exception:  # noqa: BLE001 - Fensterposition ist rein kosmetisch
        pass

    area = Gtk.DrawingArea()
    area.set_hexpand(True)
    area.set_vexpand(True)
    window.add(area)

    def on_draw(_widget, cr):
        width = area.get_allocated_width()
        height = area.get_allocated_height()
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        pixbuf = state["pixbuf"]
        if pixbuf is None or width <= 0 or height <= 0:
            return False
        pix_width = pixbuf.get_width()
        pix_height = pixbuf.get_height()
        if pix_width <= 0 or pix_height <= 0:
            return False
        scale = min(width / pix_width, height / pix_height)
        draw_width = pix_width * scale
        draw_height = pix_height * scale
        cr.save()
        cr.translate((width - draw_width) / 2.0, (height - draw_height) / 2.0)
        cr.scale(scale, scale)
        Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
        cr.paint()
        cr.restore()
        return False

    area.connect("draw", on_draw)

    def update_frame(data: bytes):
        if state["closed"]:
            return False
        try:
            loader = GdkPixbuf.PixbufLoader()
            loader.write(data)
            loader.close()
            pixbuf = loader.get_pixbuf()
        except Exception:  # noqa: BLE001 - kaputte Einzelframes ignorieren
            return False
        if pixbuf is not None:
            state["pixbuf"] = pixbuf
            area.queue_draw()
        return False

    def fetch_loop():
        while not stop_event.is_set():
            started = time.monotonic()
            try:
                with urllib.request.urlopen(snapshot_url, timeout=1.0) as response:
                    online = response.headers.get("X-UStreamer-Online") is not None
                    data = response.read() if online else b""
                if data and not stop_event.is_set():
                    GLib.idle_add(update_frame, data)
            except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError):
                stop_event.wait(0.5)
                continue
            delay = interval - (time.monotonic() - started)
            if delay > 0:
                stop_event.wait(delay)

    def on_destroy(_widget):
        state["closed"] = True
        stop_event.set()
        Gtk.main_quit()

    window.connect("destroy", on_destroy)
    window.show_all()
    threading.Thread(target=fetch_loop, daemon=True).start()
    try:
        Gtk.main()
    finally:
        stop_event.set()
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Capture-Vorschaufenster des Vermittlers")
    parser.add_argument("--snapshot-url", required=True, help="ustreamer-Snapshot-URL")
    parser.add_argument("--title", default=DEFAULT_TITLE, help="Fenstertitel")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL, help="Abrufintervall in s")
    parser.add_argument("--lock-file", default=None, help="Sperrdatei für Einzelinstanz")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    lock_fd = None
    if args.lock_file:
        lock_fd = _acquire_lock(Path(args.lock_file))
        if lock_fd is None:
            return 0
    try:
        return run_preview(
            args.snapshot_url,
            title=args.title,
            interval=max(0.02, args.interval),
        )
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


if __name__ == "__main__":
    raise SystemExit(main())
