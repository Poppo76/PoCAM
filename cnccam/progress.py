"""Förlopp och avbrott för långa beräkningar.

Beräkningen av banorna körs i en egen tråd (se jobs.py och gui/main_window.py).
Tråden sätter en ``Reporter`` för sig själv; beräkningskoden anropar ``check()``
och ``step()`` här och där. Utan reporter (t.ex. i tester eller när koden körs
direkt) gör anropen ingenting.
"""
from __future__ import annotations

import threading
import time


class Cancelled(Exception):
    """Användaren tryckte Avbryt."""


class Reporter:
    def __init__(self, callback=None):
        self.callback = callback          # callback(andel 0..1, text)
        self.cancel_requested = False
        self.n_steps = 1
        self.done_steps = 0
        self.text = ""
        self._last = 0.0

    def cancel(self):
        self.cancel_requested = True

    def begin(self, n_steps: int):
        self.n_steps = max(1, n_steps)
        self.done_steps = 0

    def start_step(self, text: str):
        self.text = text
        self._emit(0.0, force=True)

    def end_step(self):
        self.done_steps += 1
        self._emit(0.0, force=True)

    def _emit(self, frac: float, force: bool = False):
        # Högst 20 uppdateringar i sekunden (varje uppdatering går till gränssnittet)
        now = time.monotonic()
        if not force and frac > 0 and now - self._last < 0.05:
            return
        self._last = now
        if self.callback is not None:
            total = (self.done_steps + min(max(frac, 0.0), 1.0)) / self.n_steps
            self.callback(min(total, 1.0), self.text)


_local = threading.local()


def set_reporter(r: Reporter | None) -> None:
    _local.r = r


def current() -> Reporter | None:
    return getattr(_local, "r", None)


def check() -> None:
    """Avbryt om användaren bett om det."""
    r = getattr(_local, "r", None)
    if r is not None and r.cancel_requested:
        raise Cancelled()


def step(frac: float) -> None:
    """Hur långt det aktuella steget har kommit (0..1). Kollar också avbrott."""
    r = getattr(_local, "r", None)
    if r is None:
        return
    if r.cancel_requested:
        raise Cancelled()
    r._emit(frac)
