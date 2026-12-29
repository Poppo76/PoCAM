"""Ikoner ritade som SVG direkt i koden (inga bildfiler behövs).

Alla ikoner är 24 × 24 med linjer i stil med moderna ikonpaket. `{c}` är
huvudfärgen och `{a}` accentfärgen.
"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap

INK = "#37474f"
GREEN = "#2e7d32"
BLUE = "#1e88e5"
ORANGE = "#ef6c00"
PURPLE = "#7b1fa2"
WOOD = "#d9b98a"

_S = 'fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"'

ICONS = {
    # --- rita
    "draw_line": '<path d="M5 19L19 5" {S}/><circle cx="5" cy="19" r="2.2" fill="{a}"/>'
                 '<circle cx="19" cy="5" r="2.2" fill="{a}"/>',
    "draw_rect": '<rect x="4" y="6" width="16" height="12" rx="1" {S}/>'
                 '<circle cx="4" cy="18" r="2" fill="{a}"/><circle cx="20" cy="6" r="2" fill="{a}"/>',
    "draw_circle": '<circle cx="12" cy="12" r="8" {S}/><circle cx="12" cy="12" r="1.8" fill="{a}"/>'
                   '<path d="M12 12h8" fill="none" stroke="{a}" stroke-width="1.6" stroke-linecap="round"/>',
    "draw_clamp": '<rect x="3" y="9" width="18" height="6" rx="1" {S}/>'
                  '<path d="M8 9V4M16 9V4M6 4h12" {S}/>'
                  '<circle cx="12" cy="12" r="1.8" fill="{a}"/>',
    # --- verktygsfält
    "guide": '<path d="M12 2.5l2.6 5.6 6.1.7-4.5 4.2 1.2 6-5.4-3-5.4 3 1.2-6L3.3 8.8l6.1-.7z" '
             'fill="{a}" stroke="{a}" stroke-width="1.2" stroke-linejoin="round"/>',
    "new": '<path d="M6 2.8h8l4.5 4.5v13.9H6z" {S}/><path d="M14 2.8v4.5h4.5" {S}/>'
           '<path d="M12.2 11v6M9.2 14h6" fill="none" stroke="{a}" stroke-width="2" stroke-linecap="round"/>',
    "open": '<path d="M3 6.5h6l2 2.2h10v10.8H3z" {S}/><path d="M3 11h18" {S}/>',
    "save": '<path d="M4 4h13l3 3v13H4z" {S}/><path d="M8 4v5h8V4" {S}/>'
            '<rect x="7.5" y="13" width="9" height="5" rx="1" fill="{a}"/>',
    "material": '<path d="M3 9l9-4.5L21 9v6l-9 4.5L3 15z" fill="' + WOOD + '" stroke="{c}" '
                'stroke-width="1.5" stroke-linejoin="round"/><path d="M3 9l9 4.5L21 9M12 13.5v6" '
                'fill="none" stroke="{c}" stroke-width="1.5" stroke-linejoin="round"/>',
    "model": '<path d="M12 2.8l8 4.6v9.2l-8 4.6-8-4.6V7.4z" {S}/><path d="M4 7.4l8 4.6 8-4.6M12 12v9.2" {S}/>'
             '<circle cx="12" cy="12" r="1.8" fill="{a}"/>',
    "tools": '<path d="M10 2.5h4v6h-4z" {S}/><path d="M10 8.5h4l-.5 9.5L12 21.5 10.5 18z" {S}/>'
             '<path d="M10.3 11.5l3.4 1.6M10.4 14.5l3.2 1.5" fill="none" stroke="{a}" stroke-width="1.6" stroke-linecap="round"/>',
    "select": '<path d="M5 3.5l12.5 7.2-5.6 1.4 3.4 6.4-2.6 1.4-3.4-6.4L5 17.5z" fill="{a}" '
              'stroke="{c}" stroke-width="1.4" stroke-linejoin="round"/>',
    "fit": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5" {S}/><rect x="8" y="8" width="8" height="8" rx="1" fill="{a}" opacity=".85"/>',
    "generate": '<path d="M4 18.5c2.5-6 5-9 8-9s5.5 3 8 9" fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/><path d="M12 3v6.5M9 6.5l3 3 3-3" fill="none" stroke="{a}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
    "simulate": '<circle cx="12" cy="12" r="9.2" fill="none" stroke="{c}" stroke-width="1.8"/>'
                '<path d="M10 8l6 4-6 4z" fill="{a}" stroke="{a}" stroke-width="1.2" stroke-linejoin="round"/>',
    "export": '<path d="M12 3.5v11M7.5 10l4.5 4.5 4.5-4.5" fill="none" stroke="{a}" stroke-width="2.2" '
              'stroke-linecap="round" stroke-linejoin="round"/>'
              '<path d="M4 15.5v4.5h16v-4.5" {S}/>',
    "help": '<circle cx="12" cy="12" r="9.2" fill="none" stroke="{c}" stroke-width="1.8"/>'
            '<path d="M9.5 9.5a2.6 2.6 0 115 .9c-.6 1-2.5 1.6-2.5 3.1" fill="none" stroke="{a}" '
            'stroke-width="2" stroke-linecap="round"/><circle cx="12" cy="17.2" r="1.2" fill="{a}"/>',
    # --- bearbetningar
    "profile": '<rect x="6" y="6" width="12" height="12" rx="2" fill="' + WOOD + '" stroke="{c}" stroke-width="1.4"/>'
               '<rect x="3" y="3" width="18" height="18" rx="4" fill="none" stroke="{a}" stroke-width="2" '
               'stroke-dasharray="3 2.2"/>',
    "pocket": '<rect x="3" y="3" width="18" height="18" rx="2.5" fill="' + WOOD + '" stroke="{c}" stroke-width="1.4"/>'
              '<rect x="6.5" y="6.5" width="11" height="11" rx="1.5" fill="#8d6e63"/>'
              '<path d="M9 9h6v6H9.8v-4.4h3.6v2.6" fill="none" stroke="{a}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>',
    "drill": '<circle cx="12" cy="12" r="8.5" fill="' + WOOD + '" stroke="{c}" stroke-width="1.4"/>'
             '<circle cx="12" cy="12" r="4" fill="#5d4037"/>'
             '<path d="M12 1.5v5M12 17.5v5M1.5 12h5M17.5 12h5" fill="none" stroke="{a}" stroke-width="1.8" stroke-linecap="round"/>',
    "vcarve": '<path d="M2 6h20v12H2z" fill="' + WOOD + '" stroke="{c}" stroke-width="1.4"/>'
              '<path d="M5.5 6l3.2 9 3.3-9 3.3 9 3.2-9" fill="#6d4c41" stroke="{a}" stroke-width="1.8" stroke-linejoin="round"/>',
    "chamfer": '<path d="M3 20V8.5L8.5 3H21v17z" fill="' + WOOD + '" stroke="{c}" stroke-width="1.4" stroke-linejoin="round"/>'
               '<path d="M3 8.5L8.5 3" fill="none" stroke="{a}" stroke-width="3" stroke-linecap="round"/>',
    "isolate": '<rect x="3" y="3" width="18" height="18" rx="2" fill="#c87533" stroke="{c}" stroke-width="1.4"/>'
               '<path d="M3 9h7v6h11M10 3v6" fill="none" stroke="{a}" stroke-width="1.8"/>',
    "clearcopper": '<rect x="3" y="3" width="18" height="18" rx="2" fill="#9e9e9e" stroke="{c}" stroke-width="1.4"/>'
                   '<path d="M6 8h6v5h6" fill="none" stroke="#c87533" stroke-width="3"/>'
                   '<path d="M15 4l5 5" stroke="{a}" stroke-width="1.8"/>',
    "rotl": '<path d="M7 9.5A7 7 0 1 1 6 15" fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
            '<path d="M3.5 5.5l3.5 4 4-3" fill="none" stroke="{a}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
    "rotr": '<path d="M17 9.5A7 7 0 1 0 18 15" fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
            '<path d="M20.5 5.5l-3.5 4-4-3" fill="none" stroke="{a}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
    "rotany": '<path d="M4 19.5h16M4 19.5L16 7" fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
              '<path d="M11 19.5a7 7 0 0 0-2.1-5" fill="none" stroke="{a}" stroke-width="2"/>',
    "language": '<circle cx="12" cy="12" r="8.5" fill="none" stroke="{c}" stroke-width="1.6"/>'
                '<ellipse cx="12" cy="12" rx="3.8" ry="8.5" fill="none" stroke="{a}" stroke-width="1.5"/>'
                '<path d="M3.5 12h17M5 7.5h14M5 16.5h14" stroke="{a}" stroke-width="1.3"/>',
    "move": '<path d="M12 3v18M3 12h18" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
            '<path d="M9 6l3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3M18 9l3 3-3 3" fill="none" stroke="{a}" '
            'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    "center": '<rect x="3" y="3" width="18" height="18" rx="2" fill="none" stroke="{c}" stroke-width="1.5"/>'
              '<rect x="8" y="8" width="8" height="8" rx="1" fill="{a}"/>'
              '<path d="M12 3v3M12 18v3M3 12h3M18 12h3" stroke="{c}" stroke-width="1.5"/>',
    "machine": '<path d="M4 20.5h16" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>'
               '<path d="M5 20V5.5h14V20" fill="none" stroke="{c}" stroke-width="1.8" stroke-linejoin="round"/>'
               '<path d="M5 8.5h14" stroke="{c}" stroke-width="1.6"/>'
               '<rect x="9.5" y="7" width="5" height="5" rx="1" fill="{a}"/>'
               '<path d="M12 12v4" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
               '<rect x="7" y="17" width="10" height="2" rx=".5" fill="' + WOOD + '"/>',
    "pcb": '<rect x="2.5" y="4" width="19" height="16" rx="1.5" fill="#2e7d32" stroke="{c}" stroke-width="1.4"/>'
           '<path d="M6 8h5v4h7M6 16h4l2-2h6" fill="none" stroke="#ffcc80" stroke-width="1.6"/>'
           '<circle cx="6" cy="8" r="1.5" fill="#ffcc80"/><circle cx="18" cy="12" r="1.5" fill="#ffcc80"/>'
           '<circle cx="6" cy="16" r="1.5" fill="#ffcc80"/><circle cx="18" cy="14" r="1.2" fill="#ffcc80"/>',
    "text": '<path d="M4.5 5.5h15M12 5.5v14M8.5 19.5h7" fill="none" stroke="{c}" stroke-width="2.2" stroke-linecap="round"/>'
            '<path d="M17 14.5l2.5-2.5 2 2-2.5 2.5z" fill="{a}"/>',
    "rough3d": '<path d="M2.5 20.5h19v-4h-4v-4h-4v-4h-4v-4h-4v12" fill="' + WOOD + '" stroke="{c}" '
               'stroke-width="1.4" stroke-linejoin="round"/>'
               '<path d="M6.5 6.5l11 11" fill="none" stroke="{a}" stroke-width="1.6" stroke-dasharray="2 2"/>',
    "finish3d": '<path d="M2.5 20.5V14c3-6 6-8.5 9.5-8.5s6.5 2.5 9.5 8.5v6.5z" fill="' + WOOD + '" stroke="{c}" '
                'stroke-width="1.4" stroke-linejoin="round"/>'
                '<path d="M5 13.5c2.5-4 4.8-5.6 7-5.6s4.5 1.6 7 5.6" fill="none" stroke="{a}" stroke-width="1.6"/>',
    # --- flikar
    "tab2d": '<rect x="3.5" y="3.5" width="17" height="17" rx="2" {S}/>'
             '<path d="M3.5 12h17M12 3.5v17" fill="none" stroke="{a}" stroke-width="1.2"/>',
    "tab3d": '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z" {S}/><path d="M4 7.5L12 12l8-4.5M12 12v9" '
             'fill="none" stroke="{a}" stroke-width="1.6"/>',
    "tabsim": '<path d="M3 15h18v5H3z" fill="' + WOOD + '" stroke="{c}" stroke-width="1.4"/>'
              '<path d="M10 3h4v8l-2 3.5-2-3.5z" fill="#b0bec5" stroke="{c}" stroke-width="1.4" stroke-linejoin="round"/>'
              '<path d="M7 15c1.5-1 3-1.3 5-1.3s3.5.3 5 1.3" fill="none" stroke="{a}" stroke-width="1.6"/>',
    "send": '<rect x="3" y="14" width="18" height="6.5" rx="1.5" fill="' + WOOD + '" stroke="{c}" stroke-width="1.4"/>'
            '<path d="M12 3.5v8M8.5 7l3.5-3.5L15.5 7" fill="none" stroke="{a}" stroke-width="2.2" '
            'stroke-linecap="round" stroke-linejoin="round"/>'
            '<circle cx="7" cy="17.2" r="1.1" fill="{a}"/>',
    "flip": '<rect x="3" y="7" width="7.5" height="10" rx="1" fill="' + WOOD + '" stroke="{c}" stroke-width="1.4"/>'
            '<rect x="13.5" y="7" width="7.5" height="10" rx="1" fill="none" stroke="{c}" stroke-width="1.4" stroke-dasharray="2 1.5"/>'
            '<path d="M12 3v18" stroke="{a}" stroke-width="1.6" stroke-dasharray="2.5 1.5"/>'
            '<circle cx="6.7" cy="12" r="1.3" fill="{a}"/><circle cx="17.3" cy="12" r="1.3" fill="{a}"/>',
    "rotate": '<rect x="7" y="7" width="10" height="10" rx="1" fill="' + WOOD + '" stroke="{c}" stroke-width="1.4"/>'
              '<path d="M4 12a8 8 0 0 1 13.5-5.8" fill="none" stroke="{a}" stroke-width="1.8" stroke-linecap="round"/>'
              '<path d="M18.5 3.2v3.6h-3.6" fill="none" stroke="{a}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
    "probe": '<path d="M3 18.5c3-1.5 6 1 9-.5s6-2 9-.5" fill="none" stroke="{c}" stroke-width="1.6"/>'
             '<path d="M10 3h4v7l-2 3.5-2-3.5z" fill="#b0bec5" stroke="{c}" stroke-width="1.4" stroke-linejoin="round"/>'
             '<circle cx="5" cy="15" r="1.2" fill="{a}"/><circle cx="12" cy="16.5" r="1.2" fill="{a}"/>'
             '<circle cx="19" cy="16" r="1.2" fill="{a}"/>',
    # --- övrigt
    "up": '<path d="M6 14l6-6 6 6" fill="none" stroke="{c}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
    "down": '<path d="M6 10l6 6 6-6" fill="none" stroke="{c}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
    "nest": '<rect x="2.5" y="2.5" width="19" height="19" rx="1.5" {S}/>'
            '<path d="M5.5 5.5h5v8h-5zM12.5 5.5h6v3.5h-6zM5.5 15.5h8v3h-8zM15.5 11h3v7.5h-3z" fill="{a}"/>',
    "clearfile": '<path d="M6 2.8h8l4.5 4.5v13.9H6z" {S}/><path d="M9.5 11l5 5M14.5 11l-5 5" '
                 'fill="none" stroke="{a}" stroke-width="2.2" stroke-linecap="round"/>',
    "delete": '<path d="M5 7h14M10 7V4.5h4V7M7 7l1 13h8l1-13" {S}/>'
              '<path d="M10.5 10.5v6M13.5 10.5v6" fill="none" stroke="{a}" stroke-width="1.6" stroke-linecap="round"/>',
    "refresh": '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3" {S}/>'
               '<path d="M18.5 3v4.5H14" fill="none" stroke="{a}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
}

# Accentfärg per ikon
ACCENT = {
    "draw_line": BLUE, "draw_rect": BLUE, "draw_circle": BLUE,
    "guide": "#fbc02d", "new": GREEN, "open": BLUE, "save": BLUE, "material": ORANGE,
    "model": PURPLE, "tools": ORANGE, "select": BLUE, "fit": "#90caf9", "simulate": GREEN, "generate": ORANGE,
    "export": GREEN, "help": BLUE, "language": BLUE, "move": BLUE, "center": GREEN, "profile": BLUE, "pocket": ORANGE, "drill": "#e53935",
    "vcarve": PURPLE, "chamfer": "#00897b", "isolate": "#1565c0", "machine": ORANGE, "rotl": BLUE, "rotr": BLUE, "rotany": BLUE, "clearcopper": "#1565c0", "pcb": GREEN, "text": PURPLE, "rough3d": ORANGE, "finish3d": GREEN,
    "send": GREEN, "flip": BLUE, "rotate": BLUE, "probe": ORANGE, "tab2d": BLUE, "tab3d": PURPLE, "tabsim": GREEN, "up": INK, "down": INK, "delete": "#e53935", "clearfile": "#e53935",
    "refresh": GREEN, "nest": ORANGE,
}


def svg(name: str, color: str | None = None, accent: str | None = None) -> str:
    if color is None:
        from .theme import col
        color = col("ink")
    body = ICONS[name].replace("{S}", _S).replace("{c}", color).replace("{a}", accent or ACCENT.get(name, GREEN))
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'


@lru_cache(maxsize=None)
def app_icon() -> QIcon:
    """POcams logga (fönster, aktivitetsfält)."""
    from pathlib import Path
    base = Path(__file__).parent / "assets"
    ic = QIcon(str(base / "pocam.svg"))
    if ic.isNull():
        ic = QIcon(str(base / "pocam.png"))
    return ic


def icon(name: str, color: str | None = None, accent: str | None = None) -> QIcon:
    """QIcon ritad i flera storlekar så att den blir skarp på alla skärmar."""
    from PySide6.QtSvg import QSvgRenderer
    renderer = QSvgRenderer(QByteArray(svg(name, color, accent).encode()))
    ic = QIcon()
    for size in (16, 24, 32, 48, 64):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        renderer.render(p, QRectF(0, 0, size, size))
        p.end()
        ic.addPixmap(pm)
    return ic
