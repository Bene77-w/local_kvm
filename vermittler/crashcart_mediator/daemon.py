"""Daemon: einziger Prozess mit Zugriff auf Capture-Stick und COM-Port."""

from __future__ import annotations

import fcntl
import inspect
import json
import os
import select
import signal
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .capture import UstreamerCapture
from .errors import MediatorError
from .mediator import Mediator, ScreenView, never_cancelled
from .preview import PreviewProcess
from .serial_port import open_serial_client

READ_ONLY_ACTIONS = {"screenshot", "wait_change", "wait_stable", "info"}
# So lange wartet das Beenden darauf, dass eine abgebrochene Aktion den Port freigibt.
SHUTDOWN_LOCK_TIMEOUT = 5.0
ACCEPT_POLL_INTERVAL = 0.2
ACTION_METHODS = {
    "type": "type_text",
    "release": "release_all",
}

# Eingaben, nach denen `screenshot: true` auf die Reaktion wartet und ein Bild liefert.
OBSERVABLE_ACTIONS = {
    "key", "keys", "repeat", "type", "click", "double_click", "right_click", "move",
    "scroll", "rmove", "rclick", "drag",
}
ACTION_PARAMS = {
    "screenshot": ("timeout", "output", "region"),
    "key": ("spec", "hold", "count", "interval"),
    "keys": ("steps",),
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
for _action in OBSERVABLE_ACTIONS:
    ACTION_PARAMS[_action] += ("screenshot",)


class MediatorDaemon:
    """Nimmt Anfragen parallel an und führt sie nacheinander aus.

    Jede Verbindung läuft in einem eigenen Thread, damit eine Not-Freigabe
    (`release`) eine laufende Aktion abbrechen kann, statt hinter ihr zu warten.
    Mediator und Lease werden nur unter `_execution_lock` benutzt.
    """

    def __init__(
        self,
        mediator: Mediator,
        state_dir: str | Path,
        lease_timeout: float = 300.0,
        preview: PreviewProcess | None = None,
        lock_fd: int | None = None,
    ):
        self.mediator = mediator
        self.state_dir = Path(state_dir)
        self.socket_path = self.state_dir / "mediator.sock"
        self.lock_path = self.state_dir / "daemon.lock"
        self.lease_timeout = lease_timeout
        self.active_controller: str | None = None
        self.last_activity = 0.0
        self.preview = preview
        self._lock_fd = lock_fd
        self._execution_lock = threading.Lock()
        # Jede Not-Freigabe erhöht den Zähler; eine Aktion bricht ab, sobald er sich ändert.
        self._abort_generation = 0
        self._abort_lock = threading.Lock()
        self._views: dict[str | None, ScreenView] = {}
        self._stopping = False
        self._stop_requested = threading.Event()

    def _abort_running_action(self) -> None:
        with self._abort_lock:
            self._abort_generation += 1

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
            inspect.signature(method).bind(**params)
        except TypeError as exc:
            raise MediatorError(f"ungültige Parameter für {action}: {exc}", "invalid") from exc
        return method(**params)

    def handle_request(
        self, request: dict, client_gone: Callable[[], bool] = never_cancelled
    ) -> dict:
        action = request.get("action")
        params = request.get("params") or {}
        controller = request.get("controller")
        if (
            not isinstance(action, str)
            or not isinstance(params, dict)
            or not isinstance(controller, (str, type(None)))
        ):
            raise MediatorError("ungültiges Anfrageformat", "invalid")
        if action == "release":
            # Not-Freigabe: laufende Aktion sofort abbrechen statt hinter ihr zu warten.
            self._abort_running_action()
        # Generation bei Annahme festhalten: auch Anfragen, die schon auf den Lock
        # warten, gelten durch eine spätere Not-Freigabe als abgebrochen.
        with self._abort_lock:
            generation = self._abort_generation
        with self._execution_lock:
            if self._stopping:
                raise MediatorError("Vermittler-Daemon wird beendet", "cancelled")

            def cancelled() -> bool:
                return self._abort_generation != generation or client_gone()

            self.mediator.view = self._views.setdefault(controller, ScreenView())
            self.mediator.is_cancelled = cancelled
            try:
                return self._handle_locked(action, params, controller)
            finally:
                self.mediator.is_cancelled = never_cancelled

    def _handle_locked(self, action: str, params: dict, controller: str | None) -> dict:
        if action == "release":
            # Ohne Kennung erlaubt und ohne die Lease zu übernehmen.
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
        if action == "stop":
            # Beenden schaltet den Capture-Stream ab: nur der steuernde Agent darf es.
            self.mediator.release_all(raise_on_error=False)
            self._stopping = True
            return {"stopped": True}
        observe = params.pop("screenshot", False)
        if not isinstance(observe, bool):
            raise MediatorError("screenshot muss true oder false sein", "invalid")
        before = self.mediator.frame_before_input() if observe else None
        result = self._dispatch(action, params)
        if observe:
            # Die Eingabe ist schon wirksam: ein Fehler beim Bild darf sie nicht
            # als gescheitert melden, sonst wiederholt der Agent sie.
            try:
                result["screenshot"] = self.mediator.settle_and_screenshot(before)
            except Exception as exc:  # auch OSError, z. B. Platte voll
                kind = exc.kind if isinstance(exc, MediatorError) else "internal"
                result["screenshot"] = {"error": str(exc), "kind": kind}
        now = time.monotonic()
        if mutating:
            self.active_controller = controller
            self.last_activity = now
        elif self.active_controller == controller:
            self.last_activity = now
        return result

    def _acquire_lock(self) -> None:
        if self._lock_fd is None:
            self._lock_fd = acquire_daemon_lock(self.lock_path)

    def _release_lock(self) -> None:
        if self._lock_fd is not None:
            release_daemon_lock(self._lock_fd)
            self._lock_fd = None

    def _cleanup(self) -> None:
        # Laufende Aktion abbrechen und abwarten, damit Freigabe und Schließen
        # nicht mitten in deren Befehle am COM-Port geraten.
        self._abort_running_action()
        locked = self._execution_lock.acquire(timeout=SHUTDOWN_LOCK_TIMEOUT)
        self._stopping = True
        try:
            # Kinder vor dem Lock beenden: ein Nachfolger soll weder Port noch Vorschau belegt finden.
            if self.preview is not None:
                self.preview.stop()
            if locked:
                self.mediator.release_all(raise_on_error=False)
                try:
                    self.mediator.client.close()
                except Exception:  # noqa: BLE001 - Aufräumen darf nicht scheitern
                    pass
            # Ohne Lock hängt eine Aktion noch am COM-Port: nicht dazwischenfunken.
            # Gedrückte Tasten gibt der Firmware-Watchdog nach 2 s frei, den Port
            # schließt das Prozessende.
            self.mediator.capture.stop()
            self.mediator.discard_screenshots()
        finally:
            if locked:
                self._execution_lock.release()
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError:
                pass
        self._release_lock()

    def _serve_connection(self, connection: socket.socket) -> None:
        with connection:
            stop_after_reply = False
            try:
                connection.settimeout(30.0)
                request = _read_request(connection)
                if request is None:
                    return
                try:
                    result = self.handle_request(
                        request, client_gone=lambda: _client_disconnected(connection)
                    )
                    response = {"ok": True, "result": result}
                    stop_after_reply = request.get("action") == "stop"
                except MediatorError as exc:
                    response = {"ok": False, "error": str(exc), "kind": exc.kind}
                except Exception as exc:  # noqa: BLE001 - interne Fehler sauber melden
                    response = {"ok": False, "error": f"interner Fehler: {exc}", "kind": "internal"}
            except MediatorError as exc:
                response = {"ok": False, "error": str(exc), "kind": exc.kind}
            except OSError:
                return
            try:
                connection.sendall((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
            except OSError:
                pass
            finally:
                # Erst nach der Antwort beenden, sonst verliert der Aufrufer die Bestätigung.
                if stop_after_reply:
                    self._stop_requested.set()

    def serve_forever(self) -> None:
        self._acquire_lock()
        if self.socket_path.exists():
            self.socket_path.unlink()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(self.socket_path))
            os.chmod(self.socket_path, 0o600)
            server.listen(8)
            server.settimeout(ACCEPT_POLL_INTERVAL)
            while not self._stop_requested.is_set():
                try:
                    connection, _ = server.accept()
                except TimeoutError:
                    continue
                threading.Thread(
                    target=self._serve_connection, args=(connection,), daemon=True
                ).start()
        finally:
            server.close()
            self._cleanup()


def acquire_daemon_lock(lock_path: Path) -> int:
    """Sperrt das Zustandsverzeichnis für genau einen Daemon; liefert den Deskriptor."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        raise MediatorError("Vermittler-Daemon läuft bereits", "busy") from exc
    return fd


def release_daemon_lock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _read_request(connection: socket.socket) -> dict | None:
    """Liest eine JSON-Zeile; None, wenn der Client ohne Anfrage schließt."""
    data = bytearray()
    while b"\n" not in data:
        chunk = connection.recv(4096)
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > 1024 * 1024:
            raise MediatorError("Anfrage zu groß", "invalid")
    if not data:
        return None
    try:
        request = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediatorError(f"ungültiges JSON: {exc}", "invalid") from exc
    if not isinstance(request, dict):
        raise MediatorError("ungültiges JSON: kein Objekt", "invalid")
    return request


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

    old_handlers: dict[signal.Signals, Any] = {}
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
    state_dir = Path(state_dir)
    # Signale vor dem Anlegen von Ressourcen umlenken, damit auch ein SIGTERM
    # während des Capture-Starts aufräumt.
    with _stop_signals_raise_keyboard_interrupt():
        lock_fd = acquire_daemon_lock(state_dir / "daemon.lock")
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
            release_daemon_lock(lock_fd)
            raise
        daemon = MediatorDaemon(
            Mediator(client, capture, state_dir), state_dir, preview=preview, lock_fd=lock_fd
        )
        daemon.serve_forever()
