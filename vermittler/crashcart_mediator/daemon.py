"""Daemon: einziger Prozess mit Zugriff auf Capture-Stick und COM-Port."""

from __future__ import annotations

import fcntl
import json
import os
import socket
import time
from pathlib import Path

from .capture import UstreamerCapture
from .errors import MediatorError
from .mediator import Mediator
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
        self._stop_requested = False
        self._lock_fd: int | None = None

    def _check_controller(self, action: str, controller: str, params: dict) -> None:
        if action in READ_ONLY_ACTIONS:
            return
        if action == "layout" and "layout" not in params:
            return
        now = time.monotonic()
        if self.active_controller is None:
            self.active_controller = controller
            self.last_activity = now
            return
        if self.active_controller != controller:
            if now - self.last_activity < self.lease_timeout:
                raise MediatorError(
                    f"anderer steuernder Agent aktiv: {self.active_controller}", "busy"
                )
            self.active_controller = controller
        self.last_activity = now

    def _dispatch(self, action: str, params: dict) -> dict:
        if action not in ACTION_PARAMS:
            raise MediatorError(f"unbekannte Aktion: {action}", "invalid")
        unknown = set(params) - set(ACTION_PARAMS[action])
        if unknown:
            raise MediatorError(
                f"unbekannte Parameter für {action}: {', '.join(sorted(unknown))}", "invalid"
            )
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
        controller = request.get("controller") or "default"
        if not isinstance(action, str) or not isinstance(params, dict) or not isinstance(controller, str):
            raise MediatorError("ungültiges Anfrageformat", "invalid")
        if action == "stop":
            self.mediator.release_all(raise_on_error=False)
            self._stop_requested = True
            return {"stopped": True}
        if action == "release_controller":
            if self.active_controller == controller:
                self.active_controller = None
                return {"released": True}
            return {"released": False, "active_controller": self.active_controller}
        self._check_controller(action, controller, params)
        return self._dispatch(action, params)

    def _acquire_lock(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            raise MediatorError("Vermittler-Daemon läuft bereits", "busy") from exc
        self._lock_fd = fd

    def _cleanup(self) -> None:
        try:
            self.mediator.release_all(raise_on_error=False)
        finally:
            try:
                self.mediator.capture.stop()
            finally:
                try:
                    self.mediator.client.close()
                except Exception:  # noqa: BLE001 - Aufräumen darf nicht scheitern
                    pass
                if self.socket_path.exists():
                    try:
                        self.socket_path.unlink()
                    except OSError:
                        pass
                if self._lock_fd is not None:
                    try:
                        fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
                    finally:
                        os.close(self._lock_fd)
                        self._lock_fd = None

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
                        try:
                            result = self.handle_request(request)
                            response = {"ok": True, "result": result}
                        except MediatorError as exc:
                            response = {"ok": False, "error": str(exc), "kind": exc.kind}
                        except Exception as exc:  # noqa: BLE001 - interne Fehler sauber melden
                            response = {"ok": False, "error": f"interner Fehler: {exc}", "kind": "internal"}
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


def run_production_daemon(state_dir: str | Path) -> None:
    capture = UstreamerCapture()
    capture.start()
    client = open_serial_client()
    mediator = Mediator(client, capture, state_dir)
    daemon = MediatorDaemon(mediator, state_dir)
    daemon.serve_forever()
