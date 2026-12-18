"""Unix-Socket-Client für den Vermittler-Daemon inklusive Auto-Start."""

from __future__ import annotations

import json
import math
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from .errors import MediatorError

SOCKET_NAME = "mediator.sock"
LOG_NAME = "daemon.log"
LOCK_NAME = "daemon.lock"
DEFAULT_CONTROLLER = "default"


class _ConnectFailed(Exception):
    pass


def default_state_dir() -> Path:
    env = os.environ.get("CRASHCART_STATE_DIR")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "state"
    return base / "os-install-crashcart"


def resolve_state_dir(explicit: str | None = None) -> Path:
    return Path(explicit).expanduser() if explicit else default_state_dir()


def socket_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / SOCKET_NAME


def _log_tail(log_path: Path, max_bytes: int = 1000) -> str:
    try:
        data = log_path.read_bytes()
    except OSError:
        return ""
    return data[-max_bytes:].decode("utf-8", errors="replace").strip()


def spawn_daemon(state_dir: Path) -> subprocess.Popen[bytes]:
    log_path = state_dir / LOG_NAME
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        log_file = open(log_path, "ab", buffering=0)
    except OSError as exc:
        raise MediatorError(f"Daemon-Log nicht beschreibbar: {exc}", "hardware") from exc
    env = os.environ.copy()
    package_parent = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = package_parent + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    try:
        return subprocess.Popen(
            [sys.executable, "-m", "crashcart_mediator", "serve", "--state-dir", str(state_dir)],
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            start_new_session=True,
            env=env,
        )
    except OSError as exc:
        raise MediatorError(f"Daemon-Start fehlgeschlagen: {exc}", "hardware") from exc
    finally:
        log_file.close()


def _exchange_once(sock_path: Path, payload: dict, timeout: float) -> dict:
    try:
        if not math.isfinite(timeout) or timeout <= 0:
            raise MediatorError("Timeout muss eine positive, endliche Zahl sein", "invalid")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    except OverflowError as exc:
        raise MediatorError(f"ungültiger Timeout: {exc}", "invalid") from exc
    try:
        try:
            sock.settimeout(timeout)
            sock.connect(str(sock_path))
        except OverflowError as exc:
            raise MediatorError(f"ungültiger Timeout: {exc}", "invalid") from exc
        except (FileNotFoundError, ConnectionRefusedError, OSError) as exc:
            raise _ConnectFailed(exc) from exc
        try:
            sock.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            chunks = bytearray()
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.extend(data)
                if b"\n" in data:
                    break
        except socket.timeout as exc:
            raise MediatorError("Timeout beim Warten auf den Vermittler", "timeout") from exc
        except OSError as exc:
            raise MediatorError(f"Verbindungsfehler zum Vermittler: {exc}", "hardware") from exc
        line = bytes(chunks).split(b"\n", 1)[0]
    finally:
        sock.close()
    try:
        response = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediatorError(f"ungültige Daemon-Antwort: {exc}", "hardware") from exc
    if not isinstance(response, dict):
        raise MediatorError("ungültige Daemon-Antwort: kein JSON-Objekt", "hardware")
    return response


def send_request(
    action: str,
    params: dict | None = None,
    controller: str | None = None,
    state_dir: str | Path | None = None,
    timeout: float = 120.0,
    auto_start: bool = True,
    startup_timeout: float = 12.0,
) -> dict:
    if not math.isfinite(timeout) or timeout <= 0:
        raise MediatorError("Timeout muss eine positive, endliche Zahl sein", "invalid")
    if not math.isfinite(startup_timeout) or startup_timeout <= 0:
        raise MediatorError("startup_timeout muss positiv und endlich sein", "invalid")
    directory = resolve_state_dir(str(state_dir) if state_dir else None)
    sock_path = socket_path(directory)
    payload = {
        "action": action,
        "params": params or {},
        "controller": controller or os.environ.get("CRASHCART_CONTROLLER", DEFAULT_CONTROLLER),
    }
    process: subprocess.Popen[bytes] | None = None
    deadline = time.monotonic() + startup_timeout
    while True:
        try:
            response = _exchange_once(sock_path, payload, timeout)
            break
        except _ConnectFailed as exc:
            if not auto_start:
                raise MediatorError(f"Vermittler-Daemon läuft nicht: {exc}", "hardware") from exc
            if process is None:
                process = spawn_daemon(directory)
            exit_code = process.poll()
            if exit_code is not None:
                tail = _log_tail(directory / LOG_NAME)
                if "läuft bereits" not in tail:
                    raise MediatorError(
                        f"Vermittler-Daemon-Start fehlgeschlagen (Exit {exit_code}): {tail}",
                        "hardware",
                    )
            if time.monotonic() >= deadline:
                tail = _log_tail(directory / LOG_NAME)
                raise MediatorError(
                    f"Vermittler-Daemon nicht erreichbar: {exc}; Log: {tail}", "hardware"
                ) from exc
            time.sleep(0.05)
    if not response.get("ok"):
        raise MediatorError(
            str(response.get("error", "unbekannter Fehler")),
            str(response.get("kind", "internal")),
        )
    result = response.get("result", {})
    if not isinstance(result, dict):
        raise MediatorError("ungültige Daemon-Antwort: result ist kein Objekt", "hardware")
    return result
