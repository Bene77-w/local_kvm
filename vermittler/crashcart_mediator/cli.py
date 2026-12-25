"""CLI des Vermittlers: JSON-Ausgabe und Exit-Codes."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, NoReturn

from .client import resolve_state_dir, send_request
from .daemon import ACTION_PARAMS, OBSERVABLE_ACTIONS, run_production_daemon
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


def _socket_timeout(params: dict[str, Any]) -> float:
    """Großzügige Obergrenze für die Antwortzeit; danach gilt der Daemon als hängend."""
    text = params.get("text", "")
    expected = (
        params.get("timeout", 0.0)
        + params.get("duration", 0.0)
        + params.get("count", 1) * (0.1 + params.get("hold", 0.0) + params.get("interval", 0.0))
        + len(text) * (0.1 + params.get("hold", 0.0) + params.get("delay", 0.0))
        + len(params.get("steps", ())) * 40.0
        + (15.0 if params.get("screenshot") else 0.0)
    )
    # Ungültige (negative) Werte meldet der Daemon; hier nur nicht kürzer warten.
    return 120.0 + max(0.0, expected)


def _run_request(args: argparse.Namespace) -> int:
    action = f"wait_{args.mode}" if args.action == "wait" else args.action
    params = {
        name: value
        for name, value in vars(args).items()
        if name in ACTION_PARAMS[action] and value is not None
    }
    if params.get("output"):
        # Relativ zum Aufrufer, nicht zum Arbeitsverzeichnis des Daemons.
        params["output"] = str(Path(params["output"]).expanduser().resolve())
    else:
        params.pop("output", None)  # leer: Standardpfad im Zustandsverzeichnis
    try:
        result = send_request(
            action,
            params=params,
            controller=args.controller,
            state_dir=args.state_dir,
            timeout=_socket_timeout(params),
            auto_start=action != "stop",
        )
    except MediatorError as exc:
        _emit({"ok": False, "error": str(exc), "kind": exc.kind})
        return exc.exit_code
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

    def command(name: str, help_text: str) -> argparse.ArgumentParser:
        """Unterbefehl, dessen Argumente gleichnamig an die Daemon-Aktion gehen."""
        p = sub.add_parser(name, parents=[common], help=help_text)
        action = name.replace("-", "_")
        p.set_defaults(handler=_run_request, action=action)
        if action in OBSERVABLE_ACTIONS:
            p.add_argument(
                "--screenshot",
                action="store_true",
                default=None,
                help="danach auf die Reaktion warten und einen Screenshot liefern",
            )
        return p

    def button(p: argparse.ArgumentParser) -> None:
        p.add_argument("--button", choices=["left", "right", "middle"], default="left")

    def hold(p: argparse.ArgumentParser, default: float = 0.05) -> None:
        p.add_argument("--hold", type=_finite_float, default=default)

    p = command("screenshot", "aktuellen Screenshot speichern")
    p.add_argument("--output", default=None, help="Zielpfad (PNG)")
    p.add_argument("--timeout", type=_finite_float, default=10.0, help="Wartezeit auf gültiges Bild")
    p.add_argument(
        "--region",
        nargs=4,
        type=_finite_float,
        metavar=("X", "Y", "BREITE", "HOEHE"),
        help="Ausschnitt in voller Auflösung, Koordinaten wie beim Klicken",
    )

    p = command("key", "Taste oder Tastenkombination senden")
    p.add_argument("spec", help="z. B. Return, ctrl+alt+Delete, F2")
    hold(p, 0.08)
    p.add_argument("--count", type=int, default=1, help="so oft drücken, z. B. Down --count 5")
    p.add_argument("--interval", type=_finite_float, default=0.05, help="Pause zwischen den Drücken")

    p = command("keys", "Tastenfolge senden, nach jedem Schritt auf ein stehendes Bild warten")
    p.add_argument("steps", nargs="+", metavar="TASTE[:ANZAHL]", help="z. B. ps up right:8 cross")

    p = command("repeat", "Taste über einen Zeitraum wiederholen")
    p.add_argument("spec")
    p.add_argument("--duration", type=_finite_float, required=True)
    p.add_argument("--interval", type=_finite_float, default=0.15)
    hold(p)

    p = command("type", "Text tippen")
    p.add_argument("text")
    p.add_argument("--layout", choices=["us", "de"], default=None)
    hold(p, 0.02)
    p.add_argument("--delay", type=_finite_float, default=0.0)

    p = command("layout", "Tastaturlayout abfragen/setzen")
    p.add_argument("layout", nargs="?", choices=["us", "de"], default=None)

    for name in ("click", "double-click", "right-click", "move"):
        p = command(name, f"{name} über absolute Koordinaten")
        p.add_argument("x", type=int)
        p.add_argument("y", type=int)
        if name in ("click", "double-click"):
            button(p)
        if name != "move":
            hold(p)
        if name == "double-click":
            p.add_argument("--interval", type=_finite_float, default=0.08)

    p = command("scroll", "scrollen (positiv = hoch)")
    p.add_argument("amount", type=int)

    p = command("rmove", "Maus relativ bewegen (BIOS/UEFI)")
    p.add_argument("dx", type=int)
    p.add_argument("dy", type=int)

    p = command("rclick", "relativ bewegen und klicken (BIOS/UEFI)")
    p.add_argument("dx", type=int)
    p.add_argument("dy", type=int)
    button(p)
    hold(p)

    p = command("drag", "Maus ziehen (absolut)")
    for name in ("x1", "y1", "x2", "y2"):
        p.add_argument(name, type=int)
    button(p)
    p.add_argument("--duration", type=_finite_float, default=0.3)

    command("release", "alle Tasten und Maustasten freigeben")

    p = command("wait", "auf Bildänderung oder stabiles Bild warten")
    p.add_argument("mode", choices=["change", "stable"])
    p.add_argument("--timeout", type=_finite_float, default=30.0)
    p.add_argument("--interval", type=_finite_float, default=0.1)

    command("info", "Firmware-Status abfragen")
    command("release-controller", "Steuerungs-Lease freigeben")
    command("stop", "Vermittler-Daemon beenden")

    p = sub.add_parser("serve", parents=[common], help="Daemon im Vordergrund starten (intern)")
    p.set_defaults(handler=_serve)
    return parser


def _serve(args: argparse.Namespace) -> int:
    try:
        run_production_daemon(resolve_state_dir(args.state_dir))
    except MediatorError as exc:
        print(f"Vermittler-Daemon: {exc}", file=sys.stderr, flush=True)
        return exc.exit_code
    except KeyboardInterrupt:
        pass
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
