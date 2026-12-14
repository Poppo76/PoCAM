"""Ångra och gör om (Ctrl+Z / Ctrl+Y).

Historiken sparar hela projektet som text (samma JSON som .cncp-filen) efter
varje ändring. Det är enkelt och säkert: allt som sparas i ett projekt går att
ångra, oavsett vilken knapp eller dialog som ändrade det, och ett ångrat
läge är alltid ett projekt som går att öppna.

``token`` är den inlästa filen (ritning, 3D-modell, bild eller kretskort).
När en ny fil öppnas börjar historiken om, så att Ångra aldrig försöker
lägga tillbaka banor och former som hörde till en annan fil.
"""
from __future__ import annotations


class History:
    def __init__(self, limit: int = 100):
        self.limit = limit
        self._undo: list[str] = []
        self._redo: list[str] = []
        self.current: str | None = None
        self.token = None

    def reset(self, state: str | None, token=None):
        """Börja om: ``state`` är läget nu, inget att ångra."""
        self._undo.clear()
        self._redo.clear()
        self.current = state
        self.token = token

    def record(self, state: str, token=None) -> bool:
        """Spara läget efter en ändring. True om något nytt gick att ångra."""
        if self.current is None or token != self.token:
            self.reset(state, token)
            return False
        if state == self.current:
            return False
        self._undo.append(self.current)
        if len(self._undo) > self.limit:
            del self._undo[0]
        self._redo.clear()
        self.current = state
        return True

    def replace_current(self, state: str):
        """Läget efter ett ångrat steg, så som programmet själv skriver det."""
        self.current = state

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> str | None:
        if not self._undo:
            return None
        self._redo.append(self.current)
        self.current = self._undo.pop()
        return self.current

    def redo(self) -> str | None:
        if not self._redo:
            return None
        self._undo.append(self.current)
        self.current = self._redo.pop()
        return self.current
