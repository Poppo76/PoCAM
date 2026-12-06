"""Installera om delarna i requirements.txt när filen ändrats (efter en uppdatering).

Körs av startskripten: python -m cnccam.deps. Använder bara standardbiblioteket.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    req = root / "requirements.txt"
    if not req.exists():
        return 0
    want = hashlib.sha1(req.read_bytes()).hexdigest()
    stamp = Path(sys.prefix) / ".requirements"
    try:
        have = stamp.read_text().strip()
    except OSError:
        have = ""
    if have == want:
        return 0
    print("Installerar det POcam behöver (tar några minuter)...")
    r = subprocess.call([sys.executable, "-m", "pip", "install", "-r", str(req)])
    if r == 0:
        stamp.write_text(want)
    return r


if __name__ == "__main__":
    sys.exit(main())
