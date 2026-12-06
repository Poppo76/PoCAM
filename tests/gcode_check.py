"""En liten GRBL-tolk för tester: kontrollerar att G-koden är giltig för GRBL 1.1
och ger tillbaka verktygets bana (bågar uppdelade i korta bitar)."""
from __future__ import annotations

import math
import re

ALLOWED_G = {0, 1, 2, 3, 4, 10, 17, 21, 38, 54, 90, 94}
ALLOWED_M = {0, 2, 3, 5, 6}
WORD = re.compile(r"([A-Z])\s*(-?\d+(?:\.\d+)?)")


def run(gcode: str):
    """Kör G-koden. Ger (punkter [(x, y, z, kind)], fel [str])."""
    errors = []
    x = y = z = 0.0
    known = False
    motion = None
    feed = None
    spindle_on = False
    pts = []
    for n, raw in enumerate(gcode.splitlines(), 1):
        if len(raw) > 79:
            errors.append(f"rad {n}: längre än 79 tecken")
        if any(ord(c) > 126 for c in raw):
            errors.append(f"rad {n}: tecken utanför ASCII")
        line = re.sub(r"\(.*?\)", "", raw).strip().upper()
        if not line:
            continue
        if "(" in line or ")" in line:
            errors.append(f"rad {n}: trasig kommentar")
        words = WORD.findall(line)
        if "".join(a + b for a, b in words).replace(" ", "") != line.replace(" ", ""):
            errors.append(f"rad {n}: okänt innehåll: {raw}")
        vals = {}
        if any(l == "G" and int(float(v)) in (10, 38) for l, v in words):
            continue          # probe / nollställning: ingen vanlig rörelse
        if any(l == "M" and int(float(v)) == 6 for l, v in words):
            spindle_on = False
        for letter, v in words:
            if letter == "G":
                g = int(float(v))
                if g not in ALLOWED_G:
                    errors.append(f"rad {n}: G{g} stöds inte")
                if g in (0, 1, 2, 3):
                    motion = g
            elif letter == "M":
                mm = int(float(v))
                if mm not in ALLOWED_M:
                    errors.append(f"rad {n}: M{mm} stöds inte")
                spindle_on = mm == 3 or (spindle_on and mm not in (2, 5))
            else:
                vals[letter] = float(v)
        if "F" in vals:
            feed = vals["F"]
        if not any(k in vals for k in "XYZ"):
            continue
        if motion is None:
            errors.append(f"rad {n}: rörelse utan G0/G1")
            continue
        nx, ny, nz = vals.get("X", x), vals.get("Y", y), vals.get("Z", z)
        if motion in (1, 2, 3):
            if feed is None:
                errors.append(f"rad {n}: G{motion} utan matning (F)")
            if not spindle_on:
                errors.append(f"rad {n}: fräser med spindeln avstängd")
        if motion in (2, 3):
            if "I" not in vals and "J" not in vals:
                errors.append(f"rad {n}: båge utan I/J")
                continue
            cx, cy = x + vals.get("I", 0.0), y + vals.get("J", 0.0)
            r0 = math.hypot(x - cx, y - cy)
            r1 = math.hypot(nx - cx, ny - cy)
            # GRBL: fel 33 om radierna skiljer mer än 0,005 mm och 0,1 %
            if abs(r0 - r1) > 0.005 and abs(r0 - r1) > 0.001 * r0:
                errors.append(f"rad {n}: bågens radie stämmer inte ({r0:.4f}/{r1:.4f})")
            a0 = math.atan2(y - cy, x - cx)
            a1 = math.atan2(ny - cy, nx - cx)
            sweep = a1 - a0
            if motion == 3 and sweep <= 0:
                sweep += 2 * math.pi
            if motion == 2 and sweep >= 0:
                sweep -= 2 * math.pi
            k = max(2, int(abs(sweep) * r0 / 0.05))
            for i in range(1, k + 1):
                a = a0 + sweep * i / k
                pts.append((cx + r0 * math.cos(a), cy + r0 * math.sin(a), z + (nz - z) * i / k, "G1"))
        else:
            pts.append((nx, ny, nz, "G0" if motion == 0 else "G1"))
        x, y, z = nx, ny, nz
        known = True
    return pts, errors
