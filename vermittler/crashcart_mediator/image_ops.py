"""Bildverarbeitung: Platzhalter-Erkennung, Skalierung und Bildvergleich."""

from __future__ import annotations

import statistics
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from .geometry import MAX_SCREENSHOT_WIDTH, scale_dimensions

_THUMB_SIZE = (64, 36)
_NO_SIGNAL_ASSET = Path(__file__).with_name("assets") / "no_signal.png"
# Der schwarze MS2109-Platzhalter ist gleichförmig dunkel (gemessen: Wert 7).
# Schon ein Cursor oder eine kurze Textzeile hebt sich davon ab; deshalb wird
# auf dem vollen Bild gezählt, ein verkleinertes Vorschaubild mittelt sie weg.
_DARK_LEVEL = 40
_MIN_CONTENT_PIXELS = 8
# Ein Bildfeld gilt als verändert, wenn ein Farbkanal um mehr als diesen Wert abweicht.
_CHANGE_LEVEL = 24
# Auf dem vollen Bild genügt weniger: Ein stehendes Bild liefert der MS2109 pixelgleich,
# und eine dezente graue Auswahl im BIOS soll als Änderung zählen.
_VISIBLE_LEVEL = 8


@lru_cache(maxsize=1)
def _no_signal_template() -> Image.Image | None:
    try:
        with Image.open(_NO_SIGNAL_ASSET) as template:
            return template.convert("L").resize(_THUMB_SIZE)
    except OSError:
        return None


def _brightest_channel(rgb: Image.Image) -> Image.Image:
    red, green, blue = rgb.split()
    return ImageChops.lighter(ImageChops.lighter(red, green), blue)


def _pixels_above(gray: Image.Image, level: int) -> int:
    return sum(gray.histogram()[level + 1:])


def image_signature(image: Image.Image, size: tuple[int, int] = _THUMB_SIZE) -> Image.Image:
    return image.convert("RGB").resize(size)


def _is_green(thumb: Image.Image) -> bool:
    pixels = list(thumb.getdata())
    green = sum(1 for r, g, b in pixels if g >= 80 and g >= r + 30 and g >= b + 30)
    return green >= 0.95 * len(pixels) and ImageStat.Stat(thumb.convert("L")).stddev[0] <= 45


def _is_no_signal(thumb: Image.Image) -> bool:
    """Vergleicht mit dem gespeicherten „NO SIGNAL“-Bild (Helligkeit und Form)."""
    template = _no_signal_template()
    if template is None:
        return False
    luma = thumb.convert("L")
    if ImageStat.Stat(ImageChops.difference(luma, template)).mean[0] / 255 > 0.02:
        return False
    try:
        return statistics.correlation(list(luma.getdata()), list(template.getdata())) >= 0.8
    except statistics.StatisticsError:  # gleichförmiges Bild: keine Form vergleichbar
        return False


def is_placeholder(image: Image.Image) -> bool:
    """Erkennt schwarze, grüne oder „NO SIGNAL“-Platzhalter-Frames des MS2109."""
    rgb = image.convert("RGB")
    if _pixels_above(_brightest_channel(rgb), _DARK_LEVEL) < _MIN_CONTENT_PIXELS:
        return True
    thumb = rgb.resize(_THUMB_SIZE)
    return _is_green(thumb) or _is_no_signal(thumb)


def save_screenshot(
    image: Image.Image, path: str | Path, max_width: int = MAX_SCREENSHOT_WIDTH
) -> tuple[int, int]:
    """Speichert das Bild auf höchstens max_width skaliert als PNG; liefert die Maße."""
    rgb = image.convert("RGB")
    size = scale_dimensions(rgb.width, rgb.height, max_width)
    scaled = rgb if size == rgb.size else rgb.resize(size, Image.Resampling.LANCZOS)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    scaled.save(destination, format="PNG")
    return size


def has_visible_change(first: Image.Image, second: Image.Image) -> bool:
    """Erkennt auf dem vollen Bild auch kleine Änderungen, z. B. eine einzelne Ziffer.

    `difference_ratio` mittelt solche Änderungen beim Verkleinern weg.
    """
    if first.size != second.size:
        return True
    difference = ImageChops.difference(first.convert("RGB"), second.convert("RGB"))
    return _pixels_above(_brightest_channel(difference), _VISIBLE_LEVEL) >= _MIN_CONTENT_PIXELS


def difference_ratio(
    first: Image.Image, second: Image.Image, size: tuple[int, int] = _THUMB_SIZE
) -> float:
    """Anteil der deutlich unterschiedlichen Bildfelder zwischen zwei Bildern (0..1)."""
    difference = ImageChops.difference(image_signature(first, size), image_signature(second, size))
    return _pixels_above(_brightest_channel(difference), _CHANGE_LEVEL) / (size[0] * size[1])
