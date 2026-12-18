"""Koordinaten- und Bildgrößenumrechnung für Screenshots und CH9329."""

from __future__ import annotations

from .protocol import MAX_ABS

MAX_SCREENSHOT_WIDTH = 1280


def scale_dimensions(width: int, height: int, max_width: int = MAX_SCREENSHOT_WIDTH) -> tuple[int, int]:
    if width <= 0 or height <= 0:
        raise ValueError("Bildmaße müssen positiv sein")
    if width <= max_width:
        return width, height
    scaled_height = max(1, round(height * max_width / width))
    return max_width, scaled_height


def screenshot_to_abs(x: float, y: float, width: int, height: int) -> tuple[int, int]:
    """Rechnet Screenshot-Koordinaten auf den CH9329-Raum 0..4095 um."""
    if width <= 0 or height <= 0:
        raise ValueError("Screenshot-Maße müssen positiv sein")
    if not (0 <= x <= width - 1) or not (0 <= y <= height - 1):
        raise ValueError(
            f"Koordinate ({x}, {y}) liegt außerhalb des Screenshots 0..{width - 1} x 0..{height - 1}"
        )
    abs_x = round(x * MAX_ABS / (width - 1)) if width > 1 else 0
    abs_y = round(y * MAX_ABS / (height - 1)) if height > 1 else 0
    return max(0, min(MAX_ABS, abs_x)), max(0, min(MAX_ABS, abs_y))


def chunk_relative(dx: int, dy: int, max_step: int = 127) -> list[tuple[int, int]]:
    """Zerlegt eine relative Mausbewegung in Schritte innerhalb ±max_step."""
    if max_step <= 0 or max_step > 127:
        raise ValueError("max_step muss zwischen 1 und 127 liegen")
    steps: list[tuple[int, int]] = []
    remaining_x = int(dx)
    remaining_y = int(dy)
    while remaining_x != 0 or remaining_y != 0:
        step_x = max(-max_step, min(max_step, remaining_x))
        step_y = max(-max_step, min(max_step, remaining_y))
        steps.append((step_x, step_y))
        remaining_x -= step_x
        remaining_y -= step_y
    return steps
