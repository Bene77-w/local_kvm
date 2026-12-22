"""CLI des Vermittlers: JSON-Ausgabe und Exit-Codes."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, NoReturn

from .client import send_request
from .daemon import run_production_daemon
from .errors import MediatorError


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        print(json.dumps({"ok": False, "error": message, "kind": "invalid"}, ensure_ascii=False))
        raise SystemExit(2)


def _finite_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"ungültige Zahl: {value!r}") from exc
    if not math.isfinite(number):
        raise argparse.ArgumentTypeError(f"Zahl muss endlich sein: {value!r}")
    return number


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def _run_request(
    args: argparse.Namespace,
    action: str,
    params: dict[str, Any] | None = None,
    timeout: float = 60.0,
    auto_start: bool = True,
) -> int:
    controller = args.controller
    state_dir = args.state_dir
    params = params or {}
    socket_timeout = max(120.0, timeout + 60.0)
    try:
        result = send_request(
            action,
            params=params,
            controller=controller,
            state_dir=state_dir,
            timeout=socket_timeout,
            auto_start=auto_start,
        )
    except MediatorError as exc:
        _emit({"ok": False, "error": str(exc), "kind": exc.kind})
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001 - CLI soll maschinenlesbar bleiben
        _emit({"ok": False, "error": f"interner Fehler: {exc}", "kind": "internal"})
        return 1
    _emit({"ok": True, **result})
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = JsonArgumentParser(add_help=False)
    common.add_argument(
        "--controller",
        default=os.environ.get("CRASHCART_CONTROLLER") or None,
        help="Kennung des steuernden Agenten; Pflicht für Eingaben "
        "(Standard: $CRASHCART_CONTROLLER)",
    )
    common.add_argument(
        "--state-dir",
        default=None,
        help="Zustandsverzeichnis (Standard: $CRASHCART_STATE_DIR oder XDG-State)",
    )

    parser = JsonArgumentParser(
        prog="crashcart",
        description="Vermittler für das portable OS-Install-Crashcart",
    )
    sub = parser.add_subparsers(dest="command", required=True, parser_class=JsonArgumentParser)

    p = sub.add_parser("screenshot", parents=[common], help="aktuellen Screenshot speichern")
    p.add_argument("--output", default=None, help="Zielpfad (PNG)")
    p.add_argument("--timeout", type=_finite_float, default=10.0, help="Wartezeit auf gültiges Bild")
    p.set_defaults(
        handler=lambda a: _run_request(
            a,
            "screenshot",
            {
                "timeout": a.timeout,
                **({"output": str(Path(a.output).expanduser().resolve())} if a.output else {}),
            },
            timeout=a.timeout,
        )
    )

    p = sub.add_parser("key", parents=[common], help="Taste oder Tastenkombination senden")
    p.add_argument("spec", help="z. B. Return, ctrl+alt+Delete, F2")
    p.add_argument("--hold", type=_finite_float, default=0.08)
    p.set_defaults(handler=lambda a: _run_request(a, "key", {"spec": a.spec, "hold": a.hold}))

    p = sub.add_parser("repeat", parents=[common], help="Taste über einen Zeitraum wiederholen")
    p.add_argument("spec")
    p.add_argument("--duration", type=_finite_float, required=True)
    p.add_argument("--interval", type=_finite_float, default=0.15)
    p.add_argument("--hold", type=_finite_float, default=0.05)
    p.set_defaults(
        handler=lambda a: _run_request(
            a,
            "repeat",
            {"spec": a.spec, "duration": a.duration, "interval": a.interval, "hold": a.hold},
            timeout=a.duration + 10.0,
        )
    )

    p = sub.add_parser("type", parents=[common], help="Text tippen")
    p.add_argument("text")
    p.add_argument("--layout", choices=["us", "de"], default=None)
    p.add_argument("--hold", type=_finite_float, default=0.04)
    p.add_argument("--delay", type=_finite_float, default=0.0)
    p.set_defaults(
        handler=lambda a: _run_request(
            a,
            "type",
            {
                "text": a.text,
                **({"layout": a.layout} if a.layout else {}),
                "hold": a.hold,
                "delay": a.delay,
            },
            timeout=max(60.0, len(a.text) * 0.2 + 10.0),
        )
    )

    p = sub.add_parser("layout", parents=[common], help="Tastaturlayout abfragen/setzen")
    p.add_argument("layout", nargs="?", choices=["us", "de"], default=None)
    p.set_defaults(
        handler=lambda a: _run_request(
            a, "layout", {"layout": a.layout} if a.layout else {}
        )
    )

    for name in ("click", "double-click", "right-click", "move"):
        p = sub.add_parser(name, parents=[common], help=f"{name} über absolute Koordinaten")
        p.add_argument("x", type=int)
        p.add_argument("y", type=int)
        if name in ("click", "double-click"):
            p.add_argument("--button", choices=["left", "right", "middle"], default="left")
        if name == "click":
            p.add_argument("--hold", type=_finite_float, default=0.05)
        if name == "double-click":
            p.add_argument("--hold", type=_finite_float, default=0.05)
            p.add_argument("--interval", type=_finite_float, default=0.08)
        if name == "right-click":
            p.add_argument("--hold", type=_finite_float, default=0.05)
        action = name.replace("-", "_")
        p.set_defaults(
            handler=lambda a, action=action: _run_request(a, action, _coords_params(a, action))
        )

    p = sub.add_parser("scroll", parents=[common], help="scrollen (positiv = hoch)")
    p.add_argument("amount", type=int)
    p.set_defaults(handler=lambda a: _run_request(a, "scroll", {"amount": a.amount}))

    p = sub.add_parser("rmove", parents=[common], help="Maus relativ bewegen (BIOS/UEFI)")
    p.add_argument("dx", type=int)
    p.add_argument("dy", type=int)
    p.set_defaults(handler=lambda a: _run_request(a, "rmove", {"dx": a.dx, "dy": a.dy}))

    p = sub.add_parser("rclick", parents=[common], help="relativ bewegen und klicken (BIOS/UEFI)")
    p.add_argument("dx", type=int)
    p.add_argument("dy", type=int)
    p.add_argument("--button", choices=["left", "right", "middle"], default="left")
    p.add_argument("--hold", type=_finite_float, default=0.05)
    p.set_defaults(
        handler=lambda a: _run_request(
            a, "rclick", {"dx": a.dx, "dy": a.dy, "button": a.button, "hold": a.hold}
        )
    )

    p = sub.add_parser("drag", parents=[common], help="Maus ziehen (absolut)")
    p.add_argument("x1", type=int)
    p.add_argument("y1", type=int)
    p.add_argument("x2", type=int)
    p.add_argument("y2", type=int)
    p.add_argument("--button", choices=["left", "right", "middle"], default="left")
    p.add_argument("--duration", type=_finite_float, default=0.3)
    p.set_defaults(
        handler=lambda a: _run_request(
            a,
            "drag",
            {
                "x1": a.x1, "y1": a.y1, "x2": a.x2, "y2": a.y2,
                "button": a.button, "duration": a.duration,
            },
            timeout=a.duration + 10.0,
        )
    )

    p = sub.add_parser("release", parents=[common], help="alle Tasten und Maustasten freigeben")
    p.set_defaults(handler=lambda a: _run_request(a, "release", {}))

    p = sub.add_parser("wait", parents=[common], help="auf Bildänderung oder stabiles Bild warten")
    p.add_argument("mode", choices=["change", "stable"])
    p.add_argument("--timeout", type=_finite_float, default=30.0)
    p.add_argument("--interval", type=_finite_float, default=0.1)
    p.set_defaults(
        handler=lambda a: _run_request(
            a,
            f"wait_{a.mode}",
            {"timeout": a.timeout, "interval": a.interval},
            timeout=a.timeout,
        )
    )

    p = sub.add_parser("info", parents=[common], help="Firmware-Status abfragen")
    p.set_defaults(handler=lambda a: _run_request(a, "info", {}))

    p = sub.add_parser("release-controller", parents=[common], help="Steuerungs-Lease freigeben")
    p.set_defaults(handler=lambda a: _run_request(a, "release_controller", {}))

    p = sub.add_parser("stop", parents=[common], help="Vermittler-Daemon beenden")
    p.set_defaults(handler=lambda a: _run_request(a, "stop", {}, auto_start=False))

    p = sub.add_parser("serve", parents=[common], help="Daemon im Vordergrund starten (intern)")
    p.set_defaults(handler=lambda a: _serve(a))
    return parser


def _coords_params(args: argparse.Namespace, action: str) -> dict[str, Any]:
    params: dict[str, Any] = {"x": args.x, "y": args.y}
    if action in ("click", "double_click"):
        params["button"] = args.button
        params["hold"] = args.hold
    if action == "double_click":
        params["interval"] = args.interval
    if action == "right_click":
        params["hold"] = args.hold
    return params


def _serve(args: argparse.Namespace) -> int:
    from .client import resolve_state_dir

    state_dir = resolve_state_dir(args.state_dir)
    try:
        run_production_daemon(state_dir)
    except MediatorError as exc:
        print(f"Vermittler-Daemon: {exc}", file=sys.stderr, flush=True)
        return exc.exit_code
    except KeyboardInterrupt:
        return 0
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except MediatorError as exc:
        _emit({"ok": False, "error": str(exc), "kind": exc.kind})
        return exc.exit_code
    except BrokenPipeError:
        return 1
    except KeyboardInterrupt:
        # Der Daemon bemerkt die getrennte Verbindung, bricht ab und gibt alles frei.
        _emit({"ok": False, "error": "abgebrochen", "kind": "cancelled"})
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI soll maschinenlesbar bleiben
        _emit({"ok": False, "error": f"interner Fehler: {exc}", "kind": "internal"})
        return 1
