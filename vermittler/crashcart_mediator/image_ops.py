"""Bildverarbeitung: Platzhalter-Erkennung, Skalierung und Bildvergleich."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from .geometry import MAX_SCREENSHOT_WIDTH, scale_dimensions

_PLACEHOLDER_SIZE = (64, 36)
_DIFF_SIZE = (64, 36)


def is_placeholder(image: Image.Image) -> bool:
    """Erkennt schwarze oder grüne Platzhalter-Frames des MS2109."""
    thumb = image.convert("RGB").resize(_PLACEHOLDER_SIZE)
    pixels = list(thumb.getdata())
    count = len(pixels)
    if count == 0:
        return True
    dark = 0
    green = 0
    luminance_sum = 0.0
    luminance_sq_sum = 0.0
    for red, green_channel, blue in pixels:
        if max(red, green_channel, blue) <= 32:
            dark += 1
        if (
            green_channel >= 80
            and green_channel >= red + 30
            and green_channel >= blue + 30
        ):
            green += 1
        luminance = 0.299 * red + 0.587 * green_channel + 0.114 * blue
        luminance_sum += luminance
        luminance_sq_sum += luminance * luminance
    mean = luminance_sum / count
    variance = max(0.0, luminance_sq_sum / count - mean * mean)
    stddev = variance ** 0.5

    dark_fraction = dark / count
    if dark_fraction >= 0.95 and mean <= 10:
        return True
    if dark_fraction >= 0.99 and mean <= 24 and stddev <= 8:
        return True
    if green / count >= 0.95 and stddev <= 45:
        return True
    return False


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


def difference_ratio(first: Image.Image, second: Image.Image) -> float:
    """Anteil der deutlich unterschiedlichen Pixel zwischen zwei Bildern (0..1)."""
    a = first.convert("RGB").resize(_DIFF_SIZE)
    b = second.convert("RGB").resize(_DIFF_SIZE)
    a_pixels = list(a.getdata())
    b_pixels = list(b.getdata())
    count = len(a_pixels)
    if count == 0:
        return 0.0
    changed = 0
    for (ar, ag, ab), (br, bg, bb) in zip(a_pixels, b_pixels):
        if max(abs(ar - br), abs(ag - bg), abs(ab - bb)) > 24:
            changed += 1
    return changed / count
