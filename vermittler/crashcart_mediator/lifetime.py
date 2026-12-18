"""Kindprozesse an die Lebensdauer des Daemons koppeln (Linux)."""

from __future__ import annotations

import ctypes
import signal

_PR_SET_PDEATHSIG = 1


def die_with_parent() -> None:
    """preexec_fn für Popen: der Kindprozess erhält SIGTERM, sobald der Daemon stirbt.

    Deckt auch SIGKILL des Daemons ab, bei dem kein Aufräumcode mehr läuft;
    sonst blieben ustreamer (Port, /dev/video*) und das Vorschaufenster verwaist.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_PDEATHSIG) fehlgeschlagen")
