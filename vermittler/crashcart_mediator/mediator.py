"""Kernlogik des Vermittlers: Screenshots, Tastatur, Maus, Warten."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from PIL import Image

from .capture import Capture
from .errors import MediatorError, NoSignalError
from .geometry import (
    MAX_SCREENSHOT_WIDTH,
    chunk_relative,
    scale_dimensions,
    screenshot_to_abs,
)
from .image_ops import (
    difference_ratio,
    has_visible_change,
    image_signature,
    is_placeholder,
    save_screenshot,
)
from .keyboard import get_layout, parse_key_spec, text_chords
from .protocol import Ch9329Error, Ch9329StatusError
from .serial_port import Ch9329Client

BUTTON_BITS = {"left": 0x01, "right": 0x02, "middle": 0x04}
T = TypeVar("T")
MAX_SCROLL_AMOUNT = 1000
MAX_KEY_COUNT = 100
MAX_KEY_STEPS = 50
# So viele automatisch benannte Screenshots bleiben liegen, bis der Daemon endet.
KEPT_SCREENSHOTS = 20
_AUTOMATIC_SCREENSHOT = re.compile(r"screenshot-\d+-\d+\.png")
# So lange wartet `keys` vor jedem Schritt auf ein Bild, ohne das es nichts prüfen könnte.
KEYS_SIGNAL_TIMEOUT = 2.0
MAX_RELATIVE_DISTANCE = 20000

# Gedrückte Zustände vor dem Freigabe-Watchdog der Firmware (2 s) erneut senden.
HOLD_REFRESH_INTERVAL = 0.5
# So lange versucht repeat, eine nicht bestätigte Freigabe nachzuholen.
RELEASE_CONFIRM_TIMEOUT = 1.0
# Klicks nur, solange der Bildschirm dem gelieferten Screenshot entspricht.
# 128×72 Felder: ein Mauszeiger ändert wenige Felder, ein aufgeklapptes Menü
# (ca. 140×70 px bei 1920×1080) rund 0,4 % aller Felder.
STALE_SIGNATURE_SIZE = (128, 72)
STALE_SCREENSHOT_THRESHOLD = 0.003


def _finite_number(
    value: object,
    name: str,
    *,
    minimum: float | None = 0.0,
    allow_minimum: bool = True,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise MediatorError(f"{name} muss eine endliche Zahl sein", "invalid")
    if minimum is not None:
        if allow_minimum:
            if value < minimum:
                raise MediatorError(f"{name} muss mindestens {minimum} sein", "invalid")
        elif value <= minimum:
            raise MediatorError(f"{name} muss größer als {minimum} sein", "invalid")
    return float(value)


def _integer(value: object, name: str, *, minimum: int | None = None,
             maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise MediatorError(f"{name} muss eine ganze Zahl sein", "invalid")
    if minimum is not None and value < minimum:
        raise MediatorError(f"{name} muss mindestens {minimum} sein", "invalid")
    if maximum is not None and value > maximum:
        raise MediatorError(f"{name} darf höchstens {maximum} sein", "invalid")
    return value


def _text(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise MediatorError(f"{name} muss ein Text sein", "invalid")
    return value


def never_cancelled() -> bool:
    return False


@dataclass(frozen=True)
class DeliveredScreenshot:
    """Bezugsbild für Koordinaten: zuletzt an den Agenten ausgelieferter Screenshot."""

    signature: Image.Image
    width: int
    height: int


@dataclass
class ScreenView:
    """Bezugsbilder eines Agenten: Klick-Geometrie und Vergleichsbasis für `wait change`.

    Der Daemon hält eine Sicht je Agentenkennung, damit der Screenshot eines
    zuschauenden Agenten nicht die Klickprüfung des steuernden verschiebt.
    """

    screenshot: DeliveredScreenshot | None = None
    wait_baseline: Image.Image | None = None


class Mediator:
    def __init__(
        self,
        client: Ch9329Client,
        capture: Capture,
        state_dir: str | Path,
        max_screenshot_width: int = MAX_SCREENSHOT_WIDTH,
    ):
        self.client = client
        self.capture = capture
        self.state_dir = Path(state_dir)
        self.screenshots_dir = self.state_dir / "screenshots"
        self.max_screenshot_width = max_screenshot_width
        self._layout = "us"
        # Vom Daemon je Anfrage gesetzt: Sicht des anfragenden Agenten und Abbruchprüfung
        # (Client hat die Verbindung geschlossen oder eine Not-Freigabe kam).
        self.view = ScreenView()
        self.is_cancelled: Callable[[], bool] = never_cancelled
        self._abs_x = 2048
        self._abs_y = 2048
        self._screenshot_counter = 0

    # ------------------------------------------------------------------ Fehler/Guard

    @contextmanager
    def _guard(self):
        try:
            yield
        except BaseException:
            self._safe_release_all()
            raise

    @staticmethod
    def _hardware(description: str, command: Callable[..., T], *args: object) -> T:
        """Führt einen CH9329-Befehl aus und meldet Geräte-/Portfehler als `hardware`."""
        try:
            return command(*args)
        except Ch9329Error as exc:
            raise MediatorError(f"{description} fehlgeschlagen: {exc}", "hardware") from exc
        except OSError as exc:
            raise MediatorError(f"COM-Port-Fehler: {exc}", "hardware") from exc

    # Eingaben prüfen vor jedem Report auf Abbruch, damit nach einer Not-Freigabe
    # nichts mehr gedrückt oder bewegt wird; Freigabe-Reports (release=True) gehen immer.
    def _kb(self, modifiers: int, keys: list[int] | tuple[int, ...], *, release: bool = False) -> None:
        if not release:
            self._check_cancelled()
        self._hardware("Tastaturbefehl", self.client.keyboard, modifiers, keys)

    def _abs(self, buttons: int, x: int, y: int, wheel: int = 0, *, release: bool = False) -> None:
        if not release:
            self._check_cancelled()
        self._hardware("Mausbefehl (absolut)", self.client.abs_mouse, buttons, x, y, wheel)

    def _rel(self, buttons: int, dx: int, dy: int, wheel: int = 0, *, release: bool = False) -> None:
        if not release:
            self._check_cancelled()
        self._hardware("Mausbefehl (relativ)", self.client.rel_mouse, buttons, dx, dy, wheel)

    def release_all(self, raise_on_error: bool = True) -> dict:
        errors: list[str] = []
        actions = (
            ("Tastatur", lambda: self._kb(0, [], release=True)),
            ("relative Maus", lambda: self._rel(0, 0, 0, 0, release=True)),
            ("absolute Maus", lambda: self._abs(0, self._abs_x, self._abs_y, 0, release=True)),
        )
        for name, action in actions:
            try:
                action()
            except Exception as exc:  # noqa: BLE001 - Freigabe versucht alle Interfaces
                errors.append(f"{name}: {exc}")
        if errors and raise_on_error:
            raise MediatorError("Freigabe fehlgeschlagen: " + "; ".join(errors), "hardware")
        return {"released": not errors, "errors": errors}

    def _safe_release_all(self) -> None:
        try:
            self.release_all(raise_on_error=False)
        except Exception:  # noqa: BLE001 - ursprünglichen Fehler nicht verdecken
            pass

    def _check_cancelled(self) -> None:
        if self.is_cancelled():
            raise MediatorError(
                "Aktion abgebrochen: Client hat die Verbindung getrennt oder Not-Freigabe", "cancelled"
            )

    def _hold(self, seconds: float, refresh: Callable[[], None] | None = None) -> None:
        """Wartet abbrechbar; frischt einen gedrückten Zustand vor dem Firmware-Watchdog auf."""
        now = time.monotonic()
        deadline = now + seconds
        next_refresh = now + HOLD_REFRESH_INTERVAL
        while True:
            self._check_cancelled()
            now = time.monotonic()
            if now >= deadline:
                return
            if refresh is not None and now >= next_refresh:
                refresh()
                next_refresh = now + HOLD_REFRESH_INTERVAL
            time.sleep(min(0.05, deadline - now))

    # ------------------------------------------------------------------ Bild/Capture

    def _fetch_signal_frame(self, timeout: float) -> Image.Image | None:
        """Holt ein Bild; None, solange kein Bildsignal anliegt (Platzhalter oder offline)."""
        try:
            frame = self.capture.fetch(timeout=timeout)
        except NoSignalError:
            return None
        return None if is_placeholder(frame) else frame

    def _wait_valid_frame(self, timeout: float = 10.0, interval: float = 0.05) -> Image.Image:
        deadline = time.monotonic() + max(0.0, timeout)
        last_error: MediatorError | None = None
        while True:
            remaining = deadline - time.monotonic()
            try:
                frame = self._fetch_signal_frame(timeout=max(0.2, min(2.0, remaining)))
            except MediatorError as exc:
                last_error = exc
            else:
                if frame is not None:
                    return frame
                last_error = MediatorError(
                    "kein gültiges Bildsignal (nur Platzhalter-Frames)", "timeout"
                )
            if time.monotonic() >= deadline:
                raise last_error
            self._hold(interval)

    def _screen_coordinates(self, *points: tuple[float, float]) -> list[tuple[int, int]]:
        """Rechnet Screenshot-Koordinaten um, wenn der Bildschirm noch dem Screenshot entspricht."""
        points = tuple(
            (_finite_number(x, "x", minimum=None), _finite_number(y, "y", minimum=None))
            for x, y in points
        )
        delivered = self.view.screenshot
        if delivered is None:
            raise MediatorError(
                "Koordinaten beziehen sich auf einen Screenshot: erst `screenshot` holen", "stale"
            )
        frame = self._wait_valid_frame(timeout=2.0)
        size = scale_dimensions(frame.width, frame.height, self.max_screenshot_width)
        if size != (delivered.width, delivered.height):
            raise MediatorError(
                f"Bildauflösung hat gewechselt ({delivered.width}×{delivered.height} → "
                f"{size[0]}×{size[1]}): erst neuen Screenshot holen",
                "stale",
            )
        ratio = difference_ratio(delivered.signature, frame, size=STALE_SIGNATURE_SIZE)
        if ratio > STALE_SCREENSHOT_THRESHOLD:
            raise MediatorError(
                f"Bildschirm hat sich seit dem letzten Screenshot geändert ({ratio:.1%}): "
                "erst neuen Screenshot holen",
                "stale",
            )
        try:
            return [screenshot_to_abs(x, y, delivered.width, delivered.height) for x, y in points]
        except ValueError as exc:
            raise MediatorError(str(exc), "invalid") from exc

    def screenshot(
        self,
        timeout: float = 10.0,
        output: str | None = None,
        region: list[float] | None = None,
    ) -> dict:
        """Speichert das aktuelle Bild; mit `region` einen Ausschnitt in voller Auflösung.

        `region` ist `[x, y, Breite, Höhe]` im Raum des letzten Screenshots, also
        dieselben Koordinaten wie für Klicks. Ein Ausschnitt dient nur zum Lesen
        kleiner Schrift und ändert den Klickbezug nicht.
        """
        timeout = _finite_number(timeout, "timeout", allow_minimum=False)
        if output is not None:
            output = _text(output, "output")
        box = self._region_box(region) if region is not None else None
        frame = self._wait_valid_frame(timeout=timeout)
        path = Path(output) if output else self._screenshot_path()
        if box is None:
            return self._deliver_screenshot(frame, path)
        shown_width, shown_height = scale_dimensions(frame.width, frame.height, self.max_screenshot_width)
        delivered = self.view.screenshot
        if delivered is None or (shown_width, shown_height) != (delivered.width, delivered.height):
            raise MediatorError("Bildauflösung hat gewechselt: erst neuen Screenshot holen", "stale")
        scale = frame.width / shown_width
        x, y, w, h = box
        crop = frame.crop(
            (
                math.floor(x * scale),
                math.floor(y * scale),
                min(frame.width, math.ceil((x + w) * scale)),
                min(frame.height, math.ceil((y + h) * scale)),
            )
        )
        width, height = save_screenshot(crop, path, max_width=crop.width)
        self.discard_screenshots(just_saved=path)
        return {
            "path": str(path.resolve()),
            "width": width,
            "height": height,
            "region": [x, y, w, h],
            "scale": scale,
        }

    def _screenshot_path(self) -> Path:
        self._screenshot_counter += 1
        name = f"screenshot-{int(time.time() * 1000)}-{self._screenshot_counter}.png"
        return self.screenshots_dir / name

    def discard_screenshots(self, just_saved: Path | None = None) -> None:
        """Löscht automatisch benannte Screenshots; mit `just_saved` nur die ältesten.

        Eigene Dateien (`output`) bleiben. Das eben gespeicherte Bild bleibt auch,
        wenn sein Zeitstempel nach einer Uhrumstellung der älteste ist.
        """
        paths = sorted(
            path
            for path in self.screenshots_dir.glob("screenshot-*.png")
            if _AUTOMATIC_SCREENSHOT.fullmatch(path.name) and path != just_saved
        )
        for path in paths[: 1 - KEPT_SCREENSHOTS] if just_saved else paths:
            try:
                path.unlink()
            except OSError:
                pass  # Aufräumen darf weder Screenshot noch Beenden scheitern lassen

    def _deliver_screenshot(self, frame: Image.Image, path: Path) -> dict:
        """Speichert das Bild und macht es zum Bezug für Klicks und `wait change`."""
        width, height = save_screenshot(frame, path, self.max_screenshot_width)
        self.discard_screenshots(just_saved=path)
        self.view.screenshot = DeliveredScreenshot(
            image_signature(frame, STALE_SIGNATURE_SIZE), width, height
        )
        self.view.wait_baseline = image_signature(frame)
        return {"path": str(path.resolve()), "width": width, "height": height}

    def _region_box(self, region: object) -> tuple[float, float, float, float]:
        if not isinstance(region, (list, tuple)) or len(region) != 4:
            raise MediatorError("region braucht vier Zahlen: x y Breite Höhe", "invalid")
        x, y = (_finite_number(value, name) for value, name in zip(region[:2], "xy", strict=True))
        w, h = (
            _finite_number(value, name, allow_minimum=False)
            for value, name in zip(region[2:], ("Breite", "Höhe"), strict=True)
        )
        delivered = self.view.screenshot
        if delivered is None:
            raise MediatorError("region bezieht sich auf einen Screenshot: erst `screenshot` holen", "stale")
        if x + w > delivered.width or y + h > delivered.height:
            raise MediatorError(
                f"region liegt außerhalb des Screenshots {delivered.width}×{delivered.height}", "invalid"
            )
        return x, y, w, h

    def frame_before_input(self) -> Image.Image | None:
        """Vergleichsbild für `settle_and_screenshot`; None ohne Bild, die Eingabe geht trotzdem."""
        try:
            return self._fetch_signal_frame(timeout=2.0)
        except MediatorError:
            return None

    def _settle(
        self,
        before: Image.Image | None,
        change_timeout: float = 1.0,
        stable_timeout: float = 10.0,
    ) -> dict[str, bool]:
        """Wartet nach einer Eingabe auf die Reaktion des Ziels.

        Erst bis zu `change_timeout` auf eine größere Bildänderung (das Ziel
        reagiert oft verzögert), dann auf ein stehendes Bild. Meldet, was davon
        eingetreten ist.
        """
        if before is not None:
            self.view.wait_baseline = image_signature(before)
        observed: dict[str, bool] = {}
        for name, wait, timeout in (
            ("changed", self.wait_change, change_timeout),
            ("stable", self.wait_stable, stable_timeout),
        ):
            try:
                wait(timeout=timeout)
                observed[name] = True
            except MediatorError as exc:
                if exc.kind != "timeout":
                    raise
                observed[name] = False
        return observed

    def settle_and_screenshot(self, before: Image.Image | None) -> dict:
        """Wartet auf die Reaktion des Ziels und holt auf jeden Fall einen Screenshot.

        `changed` vergleicht zusätzlich das volle Bild mit `before`, damit auch
        ein einzelner Wert zählt.
        """
        observed = self._settle(before)
        after = self._wait_valid_frame()
        if not observed["changed"]:
            observed["changed"] = before is None or has_visible_change(before, after)
        return {**self._deliver_screenshot(after, self._screenshot_path()), **observed}

    # ------------------------------------------------------------------ Tastatur

    def layout(self, layout: str | None = None) -> dict:
        if layout is not None:
            layout = _text(layout, "layout")
            try:
                get_layout(layout)
            except ValueError as exc:
                raise MediatorError(str(exc), "invalid") from exc
            self._layout = layout.lower()
        return {"layout": self._layout}

    def _press_and_release(self, modifiers: int, keys: list[int], hold: float) -> None:
        self._kb(modifiers, keys)
        try:
            self._hold(hold, refresh=lambda: self._kb(modifiers, keys))
        finally:
            self._kb(0, [], release=True)

    def key(self, spec: str, hold: float = 0.08, count: int = 1, interval: float = 0.05) -> dict:
        """Drückt eine Taste oder Kombination `count`-mal, z. B. `Down` fünfmal im BIOS-Menü."""
        try:
            modifiers, keys = parse_key_spec(_text(spec, "spec"), self._layout)
        except ValueError as exc:
            raise MediatorError(str(exc), "invalid") from exc
        hold = _finite_number(hold, "hold")
        count = _integer(count, "count", minimum=1, maximum=MAX_KEY_COUNT)
        interval = _finite_number(interval, "interval")
        with self._guard():
            for index in range(count):
                if index:
                    self._hold(interval)
                self._press_and_release(modifiers, keys, hold)
        return {"spec": spec, "modifiers": modifiers, "keys": keys, "count": count}

    def _parse_step(self, step: object) -> tuple[str, int]:
        """Zerlegt `right:8` in Taste und Anzahl und prüft beides."""
        spec = _text(step, "Schritt")
        name, _, count = spec.rpartition(":")
        presses = 1
        if name and count.isdecimal():
            spec, presses = name, int(count)
        try:
            parse_key_spec(spec, self._layout)
        except ValueError as exc:
            raise MediatorError(str(exc), "invalid") from exc
        return spec, _integer(presses, "Anzahl", minimum=1, maximum=MAX_KEY_COUNT)

    def keys(self, steps: list[str]) -> dict:
        """Sendet eine Tastenfolge, z. B. einen festen Menüweg `ps`, `up`, `right:8`.

        Nach jedem Schritt wartet sie auf ein stehendes Bild. Bleibt es aus oder
        fehlt das Bildsignal, endet die Folge dort. Ob das Bild das erwartete ist,
        prüft sie nicht: Reagiert das Ziel erst nach über einer Sekunde, geht der
        nächste Schritt noch an das alte Bild.
        """
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_KEY_STEPS:
            raise MediatorError(f"steps braucht 1 bis {MAX_KEY_STEPS} Schritte", "invalid")
        parsed = [self._parse_step(step) for step in steps]
        done = []
        for number, (step, (spec, count)) in enumerate(zip(steps, parsed, strict=True), start=1):
            try:
                before = self._wait_valid_frame(timeout=KEYS_SIGNAL_TIMEOUT)
                self.key(spec, count=count)
                observed = self._settle(before)
                if not observed["stable"]:
                    raise MediatorError("Bild steht danach nicht still", "timeout")
            except MediatorError as exc:
                raise MediatorError(
                    f"Folge endet bei Schritt {number} von {len(steps)} ({step}): {exc}", exc.kind
                ) from exc
            done.append({"step": step, "changed": observed["changed"]})
        return {"steps": done}

    @staticmethod
    def _is_transient_e6(exc: MediatorError) -> bool:
        """CH9329 meldet 0xE6, während das Ziel-USB beim Neustart enummeriert."""
        cause = exc.__cause__
        return isinstance(cause, Ch9329StatusError) and cause.status == 0xE6

    def _release_keyboard_confirmed(self) -> bool:
        """Sendet die Tastatur-Freigabe; False, wenn das Ziel-USB sie gerade ablehnt (E6)."""
        try:
            self._kb(0, [], release=True)
        except MediatorError as exc:
            if not self._is_transient_e6(exc):
                raise
            return False
        return True

    def repeat(
        self,
        spec: str,
        duration: float,
        interval: float = 0.15,
        hold: float = 0.05,
    ) -> dict:
        """Drückt eine Taste wiederholt; gezählt wird nur ein Druck mit bestätigter Freigabe."""
        try:
            modifiers, keys = parse_key_spec(_text(spec, "spec"), self._layout)
        except ValueError as exc:
            raise MediatorError(str(exc), "invalid") from exc
        duration = _finite_number(duration, "duration", allow_minimum=False)
        interval = _finite_number(interval, "interval")
        hold = _finite_number(hold, "hold")
        count = 0
        failed = 0
        release_pending = False
        last_error: MediatorError | None = None
        deadline = time.monotonic() + duration
        with self._guard():
            while True:
                if release_pending:
                    release_pending = not self._release_keyboard_confirmed()
                if not release_pending:
                    try:
                        self._kb(modifiers, keys)
                    except MediatorError as exc:
                        if not self._is_transient_e6(exc):
                            raise
                        failed += 1
                        last_error = exc
                    else:
                        self._hold(hold, refresh=lambda: self._kb(modifiers, keys))
                        if self._release_keyboard_confirmed():
                            count += 1
                        else:
                            release_pending = True
                            failed += 1
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._hold(min(interval, remaining))
            confirm_deadline = time.monotonic() + RELEASE_CONFIRM_TIMEOUT
            while release_pending:
                if time.monotonic() >= confirm_deadline:
                    raise MediatorError(
                        f"Freigabe von {spec} nicht bestätigt (Ziel-USB meldet E6)", "hardware"
                    )
                self._hold(0.05)
                release_pending = not self._release_keyboard_confirmed()
        if count == 0 and last_error is not None:
            raise last_error
        return {"spec": spec, "count": count, "failed": failed}

    def type_text(
        self,
        text: str,
        layout: str | None = None,
        hold: float = 0.02,
        delay: float = 0.0,
    ) -> dict:
        text = _text(text, "text")
        target_layout = self._layout if layout is None else _text(layout, "layout").lower()
        hold = _finite_number(hold, "hold")
        delay = _finite_number(delay, "delay")
        try:
            chords = text_chords(target_layout, text)
        except ValueError as exc:
            raise MediatorError(str(exc), "invalid") from exc
        self._layout = target_layout
        with self._guard():
            for modifiers, usage in chords:
                self._press_and_release(modifiers, [usage], hold)
                self._hold(delay)
        return {
            "text": text,
            "layout": self._layout,
            "characters": len(text),
            "reports": len(chords),
        }

    # ------------------------------------------------------------------ Maus

    def _button_bit(self, button: str) -> int:
        try:
            return BUTTON_BITS[_text(button, "button").lower()]
        except KeyError:
            raise MediatorError(
                f"unbekannte Maustaste: {button!r} (erlaubt: left, right, middle)", "invalid"
            ) from None

    def _place_abs(self, abs_x: int, abs_y: int) -> None:
        """Setzt den Zeiger sicher auf die absolute Position.

        Linux verwirft Absolutwerte, die dem letzten Report gleichen. Hat die
        relative Maus den Zeiger inzwischen bewegt, bliebe er sonst dort stehen;
        der um eine Einheit versetzte Report davor erzwingt die Bewegung.
        """
        self._abs(0, abs_x ^ 1, abs_y ^ 1)
        self._abs(0, abs_x, abs_y)
        self._abs_x, self._abs_y = abs_x, abs_y

    def move(self, x: float, y: float) -> dict:
        [(abs_x, abs_y)] = self._screen_coordinates((x, y))
        with self._guard():
            self._place_abs(abs_x, abs_y)
        return {"x": x, "y": y, "abs": [abs_x, abs_y]}

    def _click_abs(self, abs_x: int, abs_y: int, button_bit: int, hold: float) -> None:
        self._place_abs(abs_x, abs_y)
        self._abs(button_bit, abs_x, abs_y, 0)
        try:
            self._hold(hold, refresh=lambda: self._abs(button_bit, abs_x, abs_y, 0))
        finally:
            self._abs(0, abs_x, abs_y, 0, release=True)

    def click(self, x: float, y: float, button: str = "left", hold: float = 0.05) -> dict:
        hold = _finite_number(hold, "hold")
        button_bit = self._button_bit(button)
        [(abs_x, abs_y)] = self._screen_coordinates((x, y))
        with self._guard():
            self._click_abs(abs_x, abs_y, button_bit, hold)
        return {"x": x, "y": y, "button": button.lower(), "abs": [abs_x, abs_y]}

    def double_click(
        self,
        x: float,
        y: float,
        button: str = "left",
        hold: float = 0.05,
        interval: float = 0.08,
    ) -> dict:
        interval = _finite_number(interval, "interval")
        hold = _finite_number(hold, "hold")
        button_bit = self._button_bit(button)
        # Einmal prüfen: der erste Klick darf das Bild verändern (z. B. Markierung).
        [(abs_x, abs_y)] = self._screen_coordinates((x, y))
        with self._guard():
            self._click_abs(abs_x, abs_y, button_bit, hold)
            self._hold(interval)
            self._click_abs(abs_x, abs_y, button_bit, hold)
        return {"x": x, "y": y, "button": button.lower(), "count": 2, "abs": [abs_x, abs_y]}

    def right_click(self, x: float, y: float, hold: float = 0.05) -> dict:
        return self.click(x, y, button="right", hold=hold)

    def scroll(self, amount: int) -> dict:
        amount = _integer(amount, "amount", minimum=-MAX_SCROLL_AMOUNT, maximum=MAX_SCROLL_AMOUNT)
        # Ein Report je Raste wie bei einer echten Maus: GTK verschluckt nach einer
        # Zeigerbewegung den ersten Radreport, ein Sammelreport ginge ganz verloren.
        step = 1 if amount > 0 else -1
        with self._guard():
            self._place_abs(self._abs_x, self._abs_y)
            for _ in range(abs(amount)):
                self._abs(0, self._abs_x, self._abs_y, step)
        return {"amount": amount, "abs": [self._abs_x, self._abs_y]}

    def rmove(self, dx: int, dy: int) -> dict:
        dx = _integer(dx, "dx", minimum=-MAX_RELATIVE_DISTANCE, maximum=MAX_RELATIVE_DISTANCE)
        dy = _integer(dy, "dy", minimum=-MAX_RELATIVE_DISTANCE, maximum=MAX_RELATIVE_DISTANCE)
        steps = chunk_relative(dx, dy)
        with self._guard():
            for step_x, step_y in steps:
                self._rel(0, step_x, step_y, 0)
        return {"dx": dx, "dy": dy, "steps": len(steps)}

    def rclick(self, dx: int, dy: int, button: str = "left", hold: float = 0.05) -> dict:
        button_bit = self._button_bit(button)
        hold = _finite_number(hold, "hold")
        dx = _integer(dx, "dx", minimum=-MAX_RELATIVE_DISTANCE, maximum=MAX_RELATIVE_DISTANCE)
        dy = _integer(dy, "dy", minimum=-MAX_RELATIVE_DISTANCE, maximum=MAX_RELATIVE_DISTANCE)
        steps = chunk_relative(dx, dy)
        with self._guard():
            for step_x, step_y in steps:
                self._rel(0, step_x, step_y, 0)
            self._rel(button_bit, 0, 0, 0)
            try:
                self._hold(hold, refresh=lambda: self._rel(button_bit, 0, 0, 0))
            finally:
                self._rel(0, 0, 0, 0, release=True)
        return {"dx": dx, "dy": dy, "button": button.lower(), "steps": len(steps)}

    def drag(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        button: str = "left",
        duration: float = 0.3,
    ) -> dict:
        duration = _finite_number(duration, "duration")
        button_bit = self._button_bit(button)
        (start_x, start_y), (end_x, end_y) = self._screen_coordinates((x1, y1), (x2, y2))
        steps = max(2, min(50, int(max(duration, 0.05) / 0.03) + 1))
        with self._guard():
            current_x, current_y = start_x, start_y
            self._place_abs(current_x, current_y)
            self._abs(button_bit, current_x, current_y, 0)
            try:
                for index in range(1, steps + 1):
                    current_x = round(start_x + (end_x - start_x) * index / steps)
                    current_y = round(start_y + (end_y - start_y) * index / steps)
                    self._abs(button_bit, current_x, current_y, 0)
                    self._hold(duration / steps)
            finally:
                self._abs(0, current_x, current_y, 0, release=True)
                self._abs_x, self._abs_y = current_x, current_y
        return {
            "from": [x1, y1],
            "to": [x2, y2],
            "button": button.lower(),
            "abs_from": [start_x, start_y],
            "abs_to": [end_x, end_y],
        }

    # ------------------------------------------------------------------ Warten / Info

    def wait_change(
        self,
        timeout: float = 30.0,
        interval: float = 0.1,
        threshold: float = 0.002,
    ) -> dict:
        timeout = _finite_number(timeout, "timeout", allow_minimum=False)
        interval = _finite_number(interval, "interval", allow_minimum=False)
        threshold = _finite_number(threshold, "threshold")
        if not 0.0 <= threshold <= 1.0:
            raise MediatorError("threshold muss zwischen 0 und 1 liegen", "invalid")
        baseline = self.view.wait_baseline
        if baseline is None:
            baseline = image_signature(self._wait_valid_frame(timeout=min(timeout, 5.0)))
        start = time.monotonic()
        deadline = start + timeout
        while time.monotonic() < deadline:
            frame = self._fetch_signal_frame(max(0.2, min(2.0, deadline - time.monotonic())))
            if frame is None:
                self._hold(interval)
                continue
            ratio = difference_ratio(baseline, frame)
            if ratio > threshold:
                self.view.wait_baseline = image_signature(frame)
                width, height = scale_dimensions(frame.width, frame.height, self.max_screenshot_width)
                return {
                    "changed": True,
                    "difference": ratio,
                    "width": width,
                    "height": height,
                    "elapsed": time.monotonic() - start,
                }
            self._hold(interval)
        raise MediatorError("Timeout: Bild hat sich nicht geändert", "timeout")

    def wait_stable(
        self,
        timeout: float = 30.0,
        interval: float = 0.1,
        stable_frames: int = 3,
        threshold: float = 0.002,
    ) -> dict:
        timeout = _finite_number(timeout, "timeout", allow_minimum=False)
        interval = _finite_number(interval, "interval", allow_minimum=False)
        threshold = _finite_number(threshold, "threshold")
        if not 0.0 <= threshold <= 1.0:
            raise MediatorError("threshold muss zwischen 0 und 1 liegen", "invalid")
        stable_frames = _integer(stable_frames, "stable_frames", minimum=2)
        start = time.monotonic()
        deadline = start + timeout
        previous: Image.Image | None = None
        stable_comparisons = 0
        while time.monotonic() < deadline:
            frame = self._fetch_signal_frame(max(0.2, min(2.0, deadline - time.monotonic())))
            if frame is None:
                previous = None
                stable_comparisons = 0
                self._hold(interval)
                continue
            signature = image_signature(frame)
            if previous is not None and difference_ratio(previous, signature) <= threshold:
                stable_comparisons += 1
            else:
                stable_comparisons = 0
            previous = signature
            if stable_comparisons >= stable_frames - 1:
                self.view.wait_baseline = signature
                width, height = scale_dimensions(frame.width, frame.height, self.max_screenshot_width)
                return {
                    "stable": True,
                    "width": width,
                    "height": height,
                    "elapsed": time.monotonic() - start,
                }
            self._hold(interval)
        raise MediatorError("Timeout: Bild wurde nicht stabil", "timeout")

    def _capture_status(self) -> dict:
        """Zustand von Stream und Bildsignal, ohne zu warten: Diagnose bei schwarzem Bild."""
        try:
            frame = self.capture.fetch(timeout=2.0)
        except NoSignalError:
            return {"signal": "offline"}
        except MediatorError as exc:
            return {"signal": "error", "error": str(exc)}
        signal = "placeholder" if is_placeholder(frame) else "ok"
        return {"signal": signal, "resolution": [frame.width, frame.height]}

    def info(self) -> dict:
        result = self._hardware("GET_INFO", self.client.get_info).as_dict()
        result.update(
            {
                "capture": self._capture_status(),
                "stream_url": self.capture.stream_url,
                "layout": self._layout,
                "last_screenshot_size": (
                    [self.view.screenshot.width, self.view.screenshot.height]
                    if self.view.screenshot
                    else None
                ),
                "abs_position": [self._abs_x, self._abs_y],
            }
        )
        return result
