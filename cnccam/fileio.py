"""Säker läsning och skrivning av programmets egna filer.

``write_text`` skriver först till en tillfällig fil i samma mapp och byter
sedan namn på den. Kraschar datorn eller tar disken slut mitt i, finns den
gamla filen kvar hel i stället för en halv.

``backup_broken`` sparar en kopia av en fil som inte går att läsa innan den
skrivs över med standardvärden, så att innehållet går att rädda.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


def write_text(path: str | Path, text: str) -> None:
    """Skriv hela filen eller ingenting."""
    path = Path(path)
    if path.is_symlink():
        path = path.resolve()        # byt ut filen som länken pekar på, inte länken
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            shutil.copymode(path, tmp)
        elif os.name == "posix":
            mask = os.umask(0)
            os.umask(mask)
            os.chmod(tmp, 0o666 & ~mask)     # mkstemp ger 0600
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def backup_broken(path: str | Path) -> Path | None:
    """Kopiera en trasig fil till ``namn.json.bak``. None om det inte gick."""
    path = Path(path)
    bak = path.with_name(path.name + ".bak")
    try:
        shutil.copyfile(path, bak)
    except OSError:
        return None
    return bak
