"""Fehlertypen und Exit-Codes des Vermittlers."""

from __future__ import annotations

EXIT_CODES = {
    "internal": 1,
    "invalid": 2,
    "timeout": 3,
    "hardware": 4,
    "busy": 5,
}


class MediatorError(Exception):
    def __init__(self, message: str, kind: str = "internal"):
        super().__init__(message)
        self.kind = kind
        self.exit_code = EXIT_CODES.get(kind, 1)
