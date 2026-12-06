"""Bildimport: gör en relief eller litofan av en gråskalebild, eller rita om en
logga (svartvit bild) till konturer.

Relief och litofan blir en 3D-modell (STL) som fräses med 3D-grovfräsning och
3D-finish, precis som en vanlig modell. Vektoriseringen blir en DXF med slutna
konturer som kan V-carvas, fickfräsas eller profilfräsas.

Båda sparas som filer bredvid bilden, så att projektet kan öppnas igen.
"""
from __future__ import annotations

import math
import struct
from pathlib import Path

import numpy as np

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")

RELIEF = "relief"
LITHOPHANE = "litho"
VECTOR = "vector"


def load_gray(path: str | Path, max_px: int = 1200) -> tuple[np.ndarray, np.ndarray]:
    """Läs bilden som gråskala 0 (svart) – 1 (vit). Returnerar (grå, alfa).

    Rad 0 är bildens överkant. Genomskinliga pixlar räknas som vita (bakgrund).
    """
    from PIL import Image, ImageOps
    im = Image.open(str(path))
    im = ImageOps.exif_transpose(im)
    if max(im.size) > max_px:
        k = max_px / max(im.size)
        im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    rgba = np.asarray(im.convert("RGBA"), dtype=np.float64) / 255.0
    rgb, alpha = rgba[..., :3], rgba[..., 3]
    gray = rgb @ np.array([0.299, 0.587, 0.114])
    gray = gray * alpha + (1.0 - alpha)
    return gray, alpha


def blur(img: np.ndarray, sigma_px: float) -> np.ndarray:
    if sigma_px <= 0:
        return img
    from scipy.ndimage import gaussian_filter
    return gaussian_filter(img, sigma_px, mode="nearest")


def heightmap(gray: np.ndarray, mode: str, depth: float, invert: bool = False,
              min_thickness: float = 0.8, smooth_px: float = 0.7, gamma: float = 1.0) -> np.ndarray:
    """Höjd i mm för varje pixel, 0 = lägsta punkten.

    relief: ljust = högt (vänd med ``invert``). Höjden går 0 … depth.
    litofan: mörkt = tjockt, för att släppa igenom mindre ljus. Tunnast
    ``min_thickness`` där bilden är vit, ``depth`` där den är svart.
    """
    g = np.clip(blur(gray, smooth_px), 0.0, 1.0)
    if gamma != 1.0:
        g = g ** gamma
    if mode == LITHOPHANE:
        t = 1.0 - g if not invert else g
        return min_thickness + t * max(depth - min_thickness, 0.0)
    t = g if not invert else 1.0 - g
    return t * depth


def heightfield_triangles(h: np.ndarray, width: float, step: float | None = None) -> np.ndarray:
    """Sluten triangelmodell (N, 3, 3) av en höjdkarta: ovansida, sidor och botten.

    ``h`` har rad 0 överst i bilden. Modellen är ``width`` mm bred, höjden i Y
    följer bildens proportioner. Botten ligger i Z = 0 och toppen i Z = h.max().
    """
    ny, nx = h.shape
    px = width / max(nx - 1, 1)
    if step and step > px * 1.01:
        # Glesa ut rutnätet så att modellen inte blir onödigt stor
        k = step / px
        from scipy.ndimage import zoom
        h = zoom(h, 1.0 / k, order=1)
        ny, nx = h.shape
        px = width / max(nx - 1, 1)
    height = px * (ny - 1)
    xs = np.arange(nx) * px
    ys = height - np.arange(ny) * px              # rad 0 överst → största Y
    X, Y = np.meshgrid(xs, ys)
    top = np.stack([X, Y, h], axis=-1)
    bot = np.stack([X, Y, np.zeros_like(h)], axis=-1)

    def quads(P, flip):
        a, b, c, d = P[:-1, :-1], P[:-1, 1:], P[1:, 1:], P[1:, :-1]
        t1 = np.stack([a, d, c], axis=-2) if not flip else np.stack([a, c, d], axis=-2)
        t2 = np.stack([a, c, b], axis=-2) if not flip else np.stack([a, b, c], axis=-2)
        return np.concatenate([t1.reshape(-1, 3, 3), t2.reshape(-1, 3, 3)])

    tris = [quads(top, False), quads(bot, True)]
    # Sidorna: band mellan kanten på ovansidan och botten
    for edge_t, edge_b in ((top[0], bot[0]), (top[-1][::-1], bot[-1][::-1]),
                           (top[::-1, 0], bot[::-1, 0]), (top[:, -1], bot[:, -1])):
        a, b = edge_t[:-1], edge_t[1:]
        c, d = edge_b[1:], edge_b[:-1]
        tris.append(np.stack([a, b, c], axis=1))
        tris.append(np.stack([a, c, d], axis=1))
    return np.concatenate(tris)


def write_stl(path: str | Path, tris: np.ndarray) -> None:
    """Skriv en binär STL."""
    tris = np.asarray(tris, dtype=np.float32)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.where(ln > 0, n / np.maximum(ln, 1e-12), 0).astype(np.float32)
    rec = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"] = n
    rec["v"] = tris
    with open(path, "wb") as f:
        f.write(b"CNC CAM relief".ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        f.write(rec.tobytes())


def make_relief(image_path: str | Path, out_path: str | Path, width: float, depth: float,
                mode: str = RELIEF, invert: bool = False, min_thickness: float = 0.8,
                smooth_px: float = 0.7, detail: float = 0.25, base: float = 0.0) -> tuple[float, float, float]:
    """Gör relief/litofan som STL. ``detail`` = minsta avstånd mellan punkterna i mm.
    ``base`` = extra platta under reliefen (mm). Returnerar modellens storlek."""
    px_needed = max(50, int(math.ceil(width / max(detail, 0.05))) + 1)
    gray, _ = load_gray(image_path, max_px=min(2000, px_needed))
    h = heightmap(gray, mode, depth, invert, min_thickness, smooth_px) + base
    tris = heightfield_triangles(h, width, step=detail)
    write_stl(out_path, tris)
    lo, hi = tris.reshape(-1, 3).min(axis=0), tris.reshape(-1, 3).max(axis=0)
    return tuple(float(v) for v in (hi - lo))


# --------------------------------------------------------------------------- vektorisering

def trace(gray: np.ndarray, width: float, threshold: float = 0.5, invert: bool = False,
          smooth_px: float = 1.0, simplify: float = 0.05, min_area: float = 0.5):
    """Rita om de mörka delarna av bilden till slutna konturer (shapely-geometri i mm).

    Med ``invert`` tas de ljusa delarna i stället. Kanterna hittas med
    delpixelnoggrannhet (marching squares) och förenklas med ``simplify`` mm.
    """
    import contourpy
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from shapely.validation import make_valid

    ny, nx = gray.shape
    px = width / max(nx, 1)
    ink = 1.0 - gray if not invert else gray.copy()
    ink = blur(ink, smooth_px)
    # En ram av "papper" runt bilden, så att alla konturer blir slutna
    pad = np.zeros((ny + 2, nx + 2))
    pad[1:-1, 1:-1] = ink
    level = 1.0 - threshold if not invert else threshold
    gen = contourpy.contour_generator(z=pad, line_type="Separate")
    rings = []
    for line in gen.lines(level):
        if len(line) < 4:
            continue
        x = (line[:, 0] - 0.5) * px
        y = (ny - (line[:, 1] - 0.5)) * px         # rad 0 överst → största Y
        poly = Polygon(np.column_stack([x, y]))
        if not poly.is_valid:
            poly = make_valid(poly)
        if poly.area < min_area * 0.25:
            continue
        rings.append(poly)
    # Jämn-udda: en kontur inuti en annan är ett hål, inuti hålet en ö, osv.
    rings.sort(key=lambda p: -p.area)
    result = None
    for p in rings:
        result = p if result is None else result.symmetric_difference(p)
    if result is None or result.is_empty:
        return None
    result = unary_union(result).buffer(0)
    if simplify > 0:
        result = result.simplify(simplify, preserve_topology=True)
    from .toolpath import polygons_of
    parts = [q for q in polygons_of(result) if q.area >= min_area]
    if not parts:
        return None
    return unary_union(parts)


def write_dxf(path: str | Path, geom) -> int:
    """Skriv konturerna som slutna polylinjer i en DXF (mm). Returnerar antalet."""
    import ezdxf
    from .toolpath import polygons_of
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    n = 0
    for poly in polygons_of(geom):
        for ring in [poly.exterior, *poly.interiors]:
            pts = list(ring.coords)[:-1]
            if len(pts) >= 3:
                msp.add_lwpolyline(pts, close=True)
                n += 1
    doc.saveas(str(path))
    return n


def make_vector(image_path: str | Path, out_path: str | Path, width: float, threshold: float = 0.5,
                invert: bool = False, smooth_px: float = 1.0, simplify: float = 0.05,
                min_area: float = 0.5) -> int:
    gray, _ = load_gray(image_path, max_px=1500)
    geom = trace(gray, width, threshold, invert, smooth_px, simplify, min_area)
    if geom is None:
        raise ValueError("Hittade inga former i bilden. Prova ett annat tröskelvärde "
                         "eller kryssa i \"Ta de ljusa delarna\".")
    return write_dxf(out_path, geom)


def auto_threshold(gray: np.ndarray) -> float:
    """Otsus metod: tröskeln som skiljer mörkt från ljust bäst."""
    hist, edges = np.histogram(gray.ravel(), bins=256, range=(0, 1))
    w = np.cumsum(hist)
    m = np.cumsum(hist * (edges[:-1] + edges[1:]) / 2)
    tot_w, tot_m = w[-1], m[-1]
    w1 = tot_w - w
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (m / w - (tot_m - m) / w1) ** 2 * w * w1
    between = np.nan_to_num(between)
    best = np.flatnonzero(between >= between.max() * 0.999)
    if len(best) == 0:
        return 0.5
    # Rent svartvit bild: alla trösklar mellan svart och vitt är lika bra, ta mitten
    t = float((edges[best[0] + 1] + edges[best[-1] + 1]) / 2)
    return min(max(t, 0.15), 0.85)
