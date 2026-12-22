"""Bildverarbeitung: Platzhalter-Erkennung, Skalierung und Bildvergleich."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops

from .geometry import MAX_SCREENSHOT_WIDTH, scale_dimensions

_PLACEHOLDER_SIZE = (64, 36)
_DIFF_SIZE = (64, 36)
_NO_SIGNAL_ASSET = Path(__file__).with_name("assets") / "no_signal.png"
# Der schwarze MS2109-Platzhalter ist gleichförmig dunkel (gemessen: Wert 7).
# Schon ein Cursor oder eine kurze Textzeile hebt sich davon ab; deshalb wird
# auf dem vollen Bild gezählt, ein verkleinertes Vorschaubild mittelt sie weg.
_DARK_LEVEL = 40
_MIN_CONTENT_PIXELS = 8


@lru_cache(maxsize=1)
def _no_signal_signature() -> tuple[float, ...] | None:
    try:
        with Image.open(_NO_SIGNAL_ASSET) as template:
            grayscale = template.convert("L")
            if grayscale.size != _PLACEHOLDER_SIZE:
                grayscale = grayscale.resize(_PLACEHOLDER_SIZE)
            return tuple(float(value) for value in grayscale.getdata())
    except OSError:
        return None


def image_signature(image: Image.Image, size: tuple[int, int] = _DIFF_SIZE) -> Image.Image:
    return image.convert("RGB").resize(size)


def _is_no_signal_match(luminance: list[float]) -> bool:
    template = _no_signal_signature()
    if template is None or len(template) != len(luminance):
        return False
    count = len(luminance)
    mean_image = sum(luminance) / count
    mean_template = sum(template) / count
    numerator = 0.0
    variance_image = 0.0
    variance_template = 0.0
    absolute_difference = 0.0
    for value, reference in zip(luminance, template, strict=True):
        diff_image = value - mean_image
        diff_template = reference - mean_template
        numerator += diff_image * diff_template
        variance_image += diff_image * diff_image
        variance_template += diff_template * diff_template
        absolute_difference += abs(value - reference)
    denominator = (variance_image * variance_template) ** 0.5
    if denominator <= 0:
        return False
    correlation = numerator / denominator
    mad = absolute_difference / count / 255.0
    return mad <= 0.02 and correlation >= 0.8


def is_placeholder(image: Image.Image) -> bool:
    """Erkennt schwarze, grüne oder „NO SIGNAL“-Platzhalter-Frames des MS2109."""
    rgb = image.convert("RGB")
    if _is_uniformly_dark(rgb):
        return True
    thumb = rgb.resize(_PLACEHOLDER_SIZE)
    pixels = list(thumb.getdata())
    count = len(pixels)
    if count == 0:
        return True
    green = 0
    luminance: list[float] = []
    luminance_sum = 0.0
    luminance_sq_sum = 0.0
    for red, green_channel, blue in pixels:
        if (
            green_channel >= 80
            and green_channel >= red + 30
            and green_channel >= blue + 30
        ):
            green += 1
        value = 0.299 * red + 0.587 * green_channel + 0.114 * blue
        luminance.append(value)
        luminance_sum += value
        luminance_sq_sum += value * value
    mean = luminance_sum / count
    variance = max(0.0, luminance_sq_sum / count - mean * mean)
    if green / count >= 0.95 and variance ** 0.5 <= 45:
        return True
    return _is_no_signal_match(luminance)


def _is_uniformly_dark(rgb: Image.Image) -> bool:
    """True, wenn kaum ein Pixel heller als der schwarze Platzhalter ist."""
    red, green, blue = rgb.split()
    brightest_channel = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    bright_pixels = sum(brightest_channel.histogram()[_DARK_LEVEL + 1:])
    return bright_pixels < _MIN_CONTENT_PIXELS


def scale_for_agent(image: Image.Image, max_width: int = MAX_SCREENSHOT_WIDTH) -> Image.Image:
    rgb = image.convert("RGB")
    width, height = scale_dimensions(rgb.width, rgb.height, max_width)
    if (width, height) == rgb.size:
        return rgb.copy()
    return rgb.resize((width, height), Image.Resampling.LANCZOS)


def save_screenshot(image: Image.Image, path: str | Path, max_width: int = MAX_SCREENSHOT_WIDTH) -> tuple[int, int]:
    scaled = scale_for_agent(image, max_width)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    scaled.save(destination, format="PNG")
    return scaled.width, scaled.height


def difference_ratio(
    first: Image.Image, second: Image.Image, size: tuple[int, int] = _DIFF_SIZE
) -> float:
    """Anteil der deutlich unterschiedlichen Pixel zwischen zwei Bildern (0..1)."""
    a = first.convert("RGB").resize(size)
    b = second.convert("RGB").resize(size)
    a_pixels = list(a.getdata())
    b_pixels = list(b.getdata())
    count = len(a_pixels)
    if count == 0:
        return 0.0
    changed = 0
    for (ar, ag, ab), (br, bg, bb) in zip(a_pixels, b_pixels, strict=True):
        if max(abs(ar - br), abs(ag - bg), abs(ab - bb)) > 24:
            changed += 1
    return changed / count
