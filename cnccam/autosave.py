"""Automatisk sparning: det osparade arbetet ligger alltid på disken.

Medan man arbetar skrivs projektet till ``~/.cnccam/autosave`` några sekunder
efter varje ändring. Den egna projektfilen (.cncp) rörs aldrig: den ändras bara
när man trycker Spara. Kraschar POcam eller datorn frågar nästa start om
arbetet ska tas tillbaka. Sparar man, eller stänger som vanligt, tas filen bort.

Varje öppet POcam har en egen fil och ett eget lås (QLockFile). Därför kan två
fönster vara öppna samtidigt utan att det ena tar det andras arbete: bara filer
vars program inte längre körs erbjuds.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from .fileio import write_text

KEEP_DAYS = 30          # äldre filer som ingen velat ha tas bort


def folder() -> Path:
    return Path.home() / ".cnccam" / "autosave"


@dataclass
class Saved:
    """Ett osparat projekt från en körning som inte avslutades."""
    file: Path
    project: str                  # projektets JSON
    project_path: str = ""        # projektfilen det hörde till ("" = aldrig sparat)
    time: str = ""                # ISO-tid

    @property
    def name(self) -> str:
        if self.project_path:
            return Path(self.project_path).name
        try:
            d = json.loads(self.project)
        except ValueError:
            return "Nytt projekt"
        src = d.get("drawing_path") or d.get("model_path")
        return Path(src).name if src else "Nytt projekt"

    def when(self) -> str:
        try:
            return _dt.datetime.fromisoformat(self.time).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return "?"


class AutoSave:
    """Den här körningens fil. Skriver aldrig samma läge två gånger."""

    def __init__(self, base: Path | None = None):
        self.base = Path(base) if base else folder()
        self.id = uuid.uuid4().hex[:12]
        self.file = self.base / f"{self.id}.json"
        self._lock = None
        self._last: tuple | None = None
        self.error = ""

    def write(self, project_json: str, project_path="") -> bool:
        """Skriv läget. False om det inte gick (felet finns i ``error``)."""
        key = (project_json, str(project_path or ""))
        if key == self._last:
            return True
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            if self._lock is None:
                self._lock = _try_lock(self.file)
            write_text(self.file, json.dumps(
                {"time": _dt.datetime.now().isoformat(timespec="seconds"),
                 "project_path": key[1], "project": project_json}, ensure_ascii=False))
        except OSError as e:
            self.error = str(e)
            return False
        self._last, self.error = key, ""
        return True

    def clear(self):
        """Arbetet är sparat (eller bortvalt): filen behövs inte."""
        self._last = None
        _unlink(self.file)

    def close(self):
        self.clear()
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None


def _lock_path(file: Path) -> Path:
    return file.with_suffix(".lock")


def _try_lock(file: Path):
    """Låset för en fil, eller None om ett POcam som körs har det."""
    from PySide6.QtCore import QLockFile
    lock = QLockFile(str(_lock_path(file)))
    lock.setStaleLockTime(0)      # gäller tills programmet slutar, hur länge det än kör
    return lock if lock.tryLock(0) else None


def _unlink(p: Path):
    try:
        p.unlink(missing_ok=True)
    except OSError:
        pass


def find(base: Path | None = None) -> list[Saved]:
    """Osparade projekt från körningar som inte avslutades, det senaste först."""
    base = Path(base) if base else folder()
    out = []
    now = _dt.datetime.now().timestamp()
    for f in base.glob("*.json"):
        lock = _try_lock(f)
        if lock is None:
            continue                       # hör till ett POcam som är öppet nu
        try:
            if now - f.stat().st_mtime > KEEP_DAYS * 86400:
                _unlink(f)
                continue
            d = json.loads(f.read_text(encoding="utf-8"))
            json.loads(d["project"])
            out.append(Saved(f, d["project"], d.get("project_path") or "", d.get("time") or ""))
        except (OSError, ValueError, KeyError, TypeError):
            try:
                os.replace(f, f.with_suffix(".trasig"))
            except OSError:
                pass
        finally:
            lock.unlock()
    out.sort(key=lambda s: s.time, reverse=True)
    return out


def discard(saved: Saved):
    _unlink(saved.file)
