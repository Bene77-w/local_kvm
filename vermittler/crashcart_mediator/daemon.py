"""Daemon: einziger Prozess mit Zugriff auf Capture-Stick und COM-Port."""

from __future__ import annotations

import fcntl
import json
import os
import select
import signal
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .capture import UstreamerCapture
from .errors import MediatorError
from .mediator import Mediator, never_cancelled
from .preview import PreviewProcess
from .serial_port import open_serial_client

READ_ONLY_ACTIONS = {"screenshot", "wait_change", "wait_stable", "info"}
ACTION_METHODS = {
    "type": "type_text",
    "release": "release_all",
}

ACTION_PARAMS = {
    "screenshot": ("timeout", "output"),
    "key": ("spec", "hold"),
    "repeat": ("spec", "duration", "interval", "hold"),
    "type": ("text", "layout", "hold", "delay"),
    "layout": ("layout",),
    "click": ("x", "y", "button", "hold"),
    "double_click": ("x", "y", "button", "hold", "interval"),
    "right_click": ("x", "y", "hold"),
    "move": ("x", "y"),
    "scroll": ("amount",),
    "rmove": ("dx", "dy"),
    "rclick": ("dx", "dy", "button", "hold"),
    "drag": ("x1", "y1", "x2", "y2", "button", "duration"),
    "release": (),
    "wait_change": ("timeout", "interval", "threshold"),
    "wait_stable": ("timeout", "interval", "stable_frames", "threshold"),
    "info": (),
    "release_controller": (),
    "stop": (),
}


class MediatorDaemon:
    def __init__(
        self,
        mediator: Mediator,
        state_dir: str | Path,
        lease_timeout: float = 300.0,
    ):
        self.mediator = mediator
        self.state_dir = Path(state_dir)
        self.socket_path = self.state_dir / "mediator.sock"
        self.lock_path = self.state_dir / "daemon.lock"
        self.lease_timeout = lease_timeout
        self.active_controller: str | None = None
        self.last_activity = 0.0
        self.preview: PreviewProcess | None = None
        self._stop_requested = False
        self._lock_fd: int | None = None

    def _validate_action_params(self, action: str, params: dict) -> None:
        if action not in ACTION_PARAMS:
            raise MediatorError(f"unbekannte Aktion: {action}", "invalid")
        unknown = set(params) - set(ACTION_PARAMS[action])
        if unknown:
            raise MediatorError(
                f"unbekannte Parameter für {action}: {', '.join(sorted(unknown))}", "invalid"
            )

    def _is_mutating(self, action: str, params: dict) -> bool:
        if action in READ_ONLY_ACTIONS:
            return False
        if action == "layout" and "layout" not in params:
            return False
        return True

    def _dispatch(self, action: str, params: dict) -> dict:
        method_name = ACTION_METHODS.get(action, action)
        method = getattr(self.mediator, method_name, None)
        if method is None:
            raise MediatorError(f"Aktion nicht verfügbar: {action}", "invalid")
        try:
            return method(**params)
        except TypeError as exc:
            raise MediatorError(f"ungültige Parameter für {action}: {exc}", "invalid") from exc

    def handle_request(self, request: dict) -> dict:
        action = request.get("action")
        params = request.get("params") or {}
        controller = request.get("controller")
        if (
            not isinstance(action, str)
            or not isinstance(params, dict)
            or not isinstance(controller, (str, type(None)))
        ):
            raise MediatorError("ungültiges Anfrageformat", "invalid")
        if action == "stop":
            self.mediator.release_all(raise_on_error=False)
            self._stop_requested = True
            return {"stopped": True}
        if action == "release":
            # Not-Freigabe: immer erlaubt, ohne Kennung und ohne die Lease zu übernehmen.
            self._validate_action_params(action, params)
            return self._dispatch(action, params)
        if action == "release_controller":
            if self.active_controller == controller:
                self.active_controller = None
                return {"released": True}
            return {"released": False, "active_controller": self.active_controller}
        self._validate_action_params(action, params)
        mutating = self._is_mutating(action, params)
        if mutating and not controller:
            raise MediatorError(
                "Eingaben brauchen eine Agentenkennung: --controller oder "
                "CRASHCART_CONTROLLER setzen",
                "invalid",
            )
        now = time.monotonic()
        if mutating and self.active_controller not in (None, controller):
            if now - self.last_activity < self.lease_timeout:
                raise MediatorError(
                    f"anderer steuernder Agent aktiv: {self.active_controller}", "busy"
                )
        result = self._dispatch(action, params)
        now = time.monotonic()
        if mutating:
            self.active_controller = controller
            self.last_activity = now
        elif self.active_controller == controller:
            self.last_activity = now
        return result

    def _acquire_lock(self) -> None:
        if self._lock_fd is not None:
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            raise MediatorError("Vermittler-Daemon läuft bereits", "busy") from exc
        self._lock_fd = fd

    def _release_lock(self) -> None:
        if self._lock_fd is not None:
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(self._lock_fd)
                self._lock_fd = None

    def _cleanup(self) -> None:
        # Kinder vor dem Lock beenden: ein Nachfolger soll weder Port noch Vorschau belegt finden.
        if self.preview is not None:
            self.preview.stop()
        mediator = self.mediator
        if mediator is not None:
            try:
                mediator.release_all(raise_on_error=False)
            finally:
                try:
                    mediator.capture.stop()
                finally:
                    try:
                        mediator.client.close()
                    except Exception:  # noqa: BLE001 - Aufräumen darf nicht scheitern
                        pass
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError:
                pass
        self._release_lock()

    def serve_forever(self) -> None:
        self._acquire_lock()
        if self.socket_path.exists():
            self.socket_path.unlink()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(self.socket_path))
            os.chmod(self.socket_path, 0o600)
            server.listen(8)
            while not self._stop_requested:
                connection, _ = server.accept()
                with connection:
                    try:
                        connection.settimeout(30.0)
                        data = bytearray()
                        while b"\n" not in data:
                            chunk = connection.recv(4096)
                            if not chunk:
                                break
                            data.extend(chunk)
                            if len(data) > 1024 * 1024:
                                raise MediatorError("Anfrage zu groß", "invalid")
                        if not data:
                            continue
                        try:
                            request = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
                            if not isinstance(request, dict):
                                raise ValueError("kein Objekt")
                        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                            raise MediatorError(f"ungültiges JSON: {exc}", "invalid") from exc
                        self.mediator.is_cancelled = lambda: _client_disconnected(connection)
                        try:
                            result = self.handle_request(request)
                            response = {"ok": True, "result": result}
                        except MediatorError as exc:
                            response = {"ok": False, "error": str(exc), "kind": exc.kind}
                        except Exception as exc:  # noqa: BLE001 - interne Fehler sauber melden
                            response = {"ok": False, "error": f"interner Fehler: {exc}", "kind": "internal"}
                        finally:
                            self.mediator.is_cancelled = never_cancelled
                        connection.sendall(
                            (json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8")
                        )
                    except (OSError, MediatorError) as exc:
                        try:
                            response = {"ok": False, "error": str(exc), "kind": getattr(exc, "kind", "invalid")}
                            connection.sendall(
                                (json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8")
                            )
                        except OSError:
                            pass
        finally:
            server.close()
            self._cleanup()


def _client_disconnected(connection: socket.socket) -> bool:
    """True, sobald der Client die Verbindung geschlossen hat (z. B. Strg+C in der CLI)."""
    # select statt MSG_DONTWAIT: bei gesetztem Socket-Timeout wartet recv sonst darauf.
    readable, _, _ = select.select([connection], [], [], 0)
    if not readable:
        return False
    try:
        return connection.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True


@contextmanager
def _stop_signals_raise_keyboard_interrupt() -> Iterator[None]:
    """SIGTERM/SIGINT beenden den Daemon über den normalen Aufräumpfad."""

    def stop_on_signal(_signum, _frame):
        raise KeyboardInterrupt

    old_handlers: dict[int, object] = {}
    for signal_number in (signal.SIGTERM, signal.SIGINT):
        try:
            old_handlers[signal_number] = signal.getsignal(signal_number)
            signal.signal(signal_number, stop_on_signal)
        except ValueError:
            # Nicht im Hauptthread (z. B. Tests): Signale nicht umlenken.
            old_handlers.pop(signal_number, None)
    try:
        yield
    finally:
        for signal_number, old_handler in old_handlers.items():
            signal.signal(signal_number, old_handler)


def run_production_daemon(state_dir: str | Path) -> None:
    daemon = MediatorDaemon(None, state_dir)
    # Signale vor dem Anlegen von Ressourcen umlenken, damit auch ein SIGTERM
    # während des Capture-Starts aufräumt.
    with _stop_signals_raise_keyboard_interrupt():
        daemon._acquire_lock()
        capture: UstreamerCapture | None = None
        client = None
        preview: PreviewProcess | None = None
        try:
            capture = UstreamerCapture()
            capture.start()
            client = open_serial_client()
            preview = PreviewProcess(capture.snapshot_url, state_dir)
            preview.start()
        except BaseException:
            if preview is not None:
                preview.stop()
            if client is not None:
                try:
                    client.close()
                except Exception:  # noqa: BLE001 - Aufräumen darf nicht scheitern
                    pass
            if capture is not None:
                capture.stop()
            daemon._release_lock()
            raise
        daemon.mediator = Mediator(client, capture, state_dir)
        daemon.preview = preview
        daemon.serve_forever()
