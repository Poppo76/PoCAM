"""Användarens egna material och maskiner (som verktygsbiblioteket).

Sparas i ~/.cnccam/materials.json och ~/.cnccam/machines.json. De inbyggda
materialen och maskinerna finns alltid kvar; ändrar man ett inbyggt sparas
ändringen som en egen version med samma nyckel (och kan återställas).
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, fields, replace
from pathlib import Path

from .fileio import backup_broken, write_text
from .materials import BUILTIN_MATERIALS, MATERIALS, Material


def data_dir() -> Path:
    return Path.home() / ".cnccam"


def materials_path() -> Path:
    return data_dir() / "materials.json"


def machines_path() -> Path:
    return data_dir() / "machines.json"


def new_key(name: str, taken) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:20] or "eget"
    key = base
    while key in taken:
        key = f"{base}_{uuid.uuid4().hex[:4]}"
    return key


# ------------------------------------------------------------------ material

def _material_from_dict(d: dict) -> Material:
    known = {f.name for f in fields(Material)}
    return Material(**{k: v for k, v in d.items() if k in known})


def load_materials(path: Path | None = None) -> dict[str, Material]:
    """Läs användarens material och lägg dem i MATERIALS (på plats, så att alla
    som importerat MATERIALS ser dem). Ger hela biblioteket."""
    path = path or materials_path()
    user = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for d in data.get("materials", []):
                m = _material_from_dict(d)
                user[m.key] = m
        except (OSError, ValueError, TypeError, AttributeError):
            backup_broken(path)          # skrivs annars över nästa gång man sparar
            user = {}
    MATERIALS.clear()
    MATERIALS.update(BUILTIN_MATERIALS)
    MATERIALS.update(user)
    return MATERIALS


def save_materials(materials: dict[str, Material], path: Path | None = None) -> None:
    """Spara biblioteket: egna material och ändrade inbyggda. Uppdaterar MATERIALS."""
    path = path or materials_path()
    keep = [asdict(m) for k, m in materials.items()
            if k not in BUILTIN_MATERIALS or BUILTIN_MATERIALS[k] != m]
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, json.dumps({"materials": keep}, indent=2, ensure_ascii=False))
    MATERIALS.clear()
    MATERIALS.update(BUILTIN_MATERIALS)
    MATERIALS.update({m["key"]: _material_from_dict(m) for m in keep})
    # Behåll användarens ordning
    order = list(materials)
    items = sorted(MATERIALS.items(), key=lambda kv: order.index(kv[0])
                   if kv[0] in order else len(order))
    MATERIALS.clear()
    MATERIALS.update(items)


def clone_material(m: Material, taken) -> Material:
    name = f"{m.name} (kopia)"
    return replace(m, key=new_key(name, taken), name=name)


# ------------------------------------------------------------------ maskiner

def user_machines(path: Path | None = None) -> dict:
    from .project import Machine
    path = path or machines_path()
    out = {}
    if not path.exists():
        return out
    try:
        items = json.loads(path.read_text(encoding="utf-8")).get("machines", [])
    except (OSError, ValueError, AttributeError):
        backup_broken(path)
        return out
    known = {f.name for f in fields(Machine)}
    for d in items:
        try:
            m = Machine(**{k: v for k, v in d.items() if k in known})
        except TypeError:
            continue
        out[m.profile] = m
    return out


def save_machines(machines: dict, path: Path | None = None) -> None:
    """Spara egna maskiner och ändrade inbyggda."""
    from .project import builtin_machine_profiles
    path = path or machines_path()
    builtin = builtin_machine_profiles()
    keep = [asdict(m) for k, m in machines.items() if k not in builtin or builtin[k] != m]
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, json.dumps({"machines": keep}, indent=2, ensure_ascii=False))


def clone_machine(m, taken):
    name = f"{m.name} (kopia)"
    return replace(m, name=name, profile=new_key(name, taken))
