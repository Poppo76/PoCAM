"""Utseendet i simuleringen: ljus, material, bakgrund, bord och skugga (2.8).

Ljuset räknas per bildpunkt i grafikkortet (egna shaders), med två lampor som
följer kameran, blänk för metall och plast och ådring för trä. Normaler och
skuggning i fördjupningar räknas i numpy tillsammans med ytan.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyqtgraph.opengl as gl
from OpenGL import GL
from pyqtgraph.opengl import shaders

from .glbase import GLView
from PySide6.QtGui import QColor

_VERT = """
uniform mat4 u_mvp;
uniform mat3 u_normal;
attribute vec4 a_position;
attribute vec3 a_normal;
attribute vec4 a_color;
varying vec4 v_color;
varying vec3 v_normal;
varying vec3 v_pos;
void main() {
    v_normal = u_normal * a_normal;
    v_color = a_color;
    v_pos = a_position.xyz;
    gl_Position = u_mvp * a_position;
}
"""

_FRAG = """
#ifdef GL_ES
precision highp float;
#endif
uniform float u_look[4];      // ådring, blänk, blänkets skärpa, borstad yta
varying vec4 v_color;
varying vec3 v_normal;
varying vec3 v_pos;

float hash(vec2 p) {
    p = fract(p * vec2(0.1031, 0.1130));
    p += dot(p, p.yx + 33.33);
    return fract((p.x + p.y) * p.x);
}
float noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
               mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
}
void main() {
    if (v_color.a < 0.5) discard;              // genomfräst: man ser bordet
    vec3 n = normalize(v_normal);
    if (!gl_FrontFacing && n.z < 0.0) n = -n;
    vec3 base = v_color.rgb;
    if (u_look[0] > 0.0) {
        // Årsringar längs X, som i en planka, och fina fibrer
        vec2 q = vec2(v_pos.x * 0.03, v_pos.y * 0.22 + v_pos.z * 0.30) + 40.0;
        float w = q.y + 1.5 * noise(q) + 0.35 * noise(q * vec2(2.0, 3.0) + 11.0);
        float ring = fract(w * 1.3);
        ring = ring * ring * (1.0 - smoothstep(0.86, 1.0, ring));
        float fibre = noise(vec2(v_pos.x * 0.5 + 90.0, (v_pos.y + v_pos.z * 1.3) * 7.0 + 90.0));
        base *= 1.0 - u_look[0] * (0.75 * ring + 0.45 * fibre);
    }
    if (u_look[3] > 0.0)
        base *= 1.0 - u_look[3] * noise(vec2(v_pos.x * 0.8 + 70.0, v_pos.y * 7.0 + 70.0));
    // Lamporna sitter vid kameran: huvudljus uppe till vänster, svagt motljus till höger
    vec3 key = normalize(vec3(-0.45, 0.65, 0.62));
    vec3 fill = normalize(vec3(0.80, 0.05, 0.45));
    float a = max(dot(n, key), 0.0);
    float b = max(dot(n, fill), 0.0);
    vec3 light = vec3(0.34, 0.35, 0.38) * (0.8 + 0.2 * n.y)
               + vec3(0.70, 0.67, 0.61) * a + vec3(0.12, 0.14, 0.18) * b
               + vec3(0.17, 0.17, 0.17) * max(n.z, 0.0);
    vec3 h = normalize(key + vec3(0.0, 0.0, 1.0));
    float s = pow(max(dot(n, h), 0.0), u_look[2]) * u_look[1];
    gl_FragColor = vec4(min(base * light + vec3(s), 1.0), 1.0);
}
"""

_BG_VERT = """
attribute vec4 a_position;
attribute vec4 a_color;
varying vec4 v_color;
void main() {
    v_color = a_color;
    gl_Position = vec4(a_position.xy, 0.999, 1.0);
}
"""

_BG_FRAG = """
#ifdef GL_ES
precision mediump float;
#endif
varying vec4 v_color;
void main() { gl_FragColor = v_color; }
"""


@dataclass(frozen=True)
class Look:
    """Hur ett material ser ut: orörd yta, fräst yta och ytans karaktär."""
    top: tuple
    cut: tuple
    grain: float = 0.0
    shine: float = 0.0
    sharp: float = 20.0
    brushed: float = 0.0

    def shader(self):
        return _program((self.grain, self.shine, self.sharp, self.brushed))


# ådring, blänk, blänkets skärpa, borstad yta, hur mycket mörkare en fräst yta är
_KINDS = {
    "wood": (0.20, 0.03, 12.0, 0.0, 0.90),
    "hardwood": (0.30, 0.05, 16.0, 0.0, 0.88),
    "plywood": (0.13, 0.03, 12.0, 0.0, 0.88),
    "plastic": (0.0, 0.35, 45.0, 0.0, 0.92),
    "hdpe": (0.0, 0.18, 25.0, 0.0, 0.94),
    "foam": (0.0, 0.0, 8.0, 0.0, 0.95),
    "pcb": (0.0, 0.30, 30.0, 0.05, 1.0),
    "aluminium": (0.0, 0.38, 28.0, 0.12, 0.93),
    "brass": (0.0, 0.40, 28.0, 0.10, 0.93),
}


def look_for(key: str | None) -> Look:
    """Utseendet för ett material i biblioteket. Egna material får sin egen färg."""
    from ..materials import get_material
    mat = get_material(key)
    c = QColor(mat.color)
    top = (c.redF(), c.greenF(), c.blueF()) if c.isValid() else (0.85, 0.73, 0.54)
    grain, shine, sharp, brushed, dark = _KINDS.get(mat.key, (0.0, 0.08, 20.0, 0.0, 0.92))
    cut = (top[0] * dark, top[1] * dark * 0.98, top[2] * dark * 0.92)
    if mat.key == "pcb":
        cut = (0.80, 0.78, 0.56)              # glasfiber under kopparen
    return Look(top, cut, grain, shine, sharp, brushed)


STEEL = Look((0.78, 0.80, 0.84), (0.78, 0.80, 0.84), 0.0, 0.55, 40.0, 0.0)
PAINT = Look((1.0, 0.55, 0.15), (1.0, 0.55, 0.15), 0.0, 0.2, 25.0, 0.0)
_programs: dict = {}


def _program(vals):
    if vals not in _programs:
        _programs[vals] = shaders.ShaderProgram(
            "pocam-%g-%g-%g-%g" % vals,
            [shaders.VertexShader(_VERT), shaders.FragmentShader(_FRAG)],
            uniforms={"u_look": [float(v) for v in vals]})
    return _programs[vals]


def rgba(colors) -> np.ndarray:
    """Färger 0–1 som bytes (en fjärdedel så mycket att skicka till grafikkortet)."""
    return (np.clip(colors, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def mesh_data(verts, faces, normals, colors=None):
    """MeshData med färdiga normaler (pyqtgraph räknar dem långsamt)."""
    md = gl.MeshData()
    md._vertexes = np.ascontiguousarray(verts, np.float32)
    md._faces = np.ascontiguousarray(faces, np.uint32)
    md._vertexNormals = np.ascontiguousarray(normals, np.float32)
    if colors is not None:
        c = np.asarray(colors)
        md._vertexColors = np.ascontiguousarray(c if c.dtype == np.uint8 else rgba(c))
    return md


def view_widget():
    """3D-fönstret med kantutjämning."""
    w = GLView()
    f = w.format()
    f.setSamples(4)
    w.setFormat(f)
    return w


def background(dark: bool):
    """Mjuk toning bakom allt."""
    top, bot = ((0.25, 0.29, 0.35), (0.09, 0.10, 0.13)) if dark else \
        ((0.93, 0.95, 0.97), (0.66, 0.70, 0.75))
    v = np.array([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], np.float32)
    c = np.array([(*bot, 1), (*bot, 1), (*top, 1), (*top, 1)], np.float32)
    sh = _programs.get("bg")
    if sh is None:
        sh = _programs["bg"] = shaders.ShaderProgram(
            "pocam-bg", [shaders.VertexShader(_BG_VERT), shaders.FragmentShader(_BG_FRAG)])
    it = gl.GLMeshItem(meshdata=mesh_data(v, [(0, 1, 2), (0, 2, 3)], np.zeros_like(v), c),
                       shader=sh, glOptions={GL.GL_DEPTH_TEST: False, GL.GL_BLEND: False,
                                             GL.GL_CULL_FACE: False})
    it.setDepthValue(-1000)
    return it


def shadow(w: float, h: float, z: float, size: float, strength: float = 0.5):
    """Mjuk skugga på bordet runt materialet (w × h)."""
    n = 10
    rings, cols = [], []
    ang = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    for k in range(n + 1):
        f = k / n
        d = f * size
        x = np.where(np.cos(ang) >= 0, w, 0) + d * np.cos(ang)
        y = np.where(np.sin(ang) >= 0, h, 0) + d * np.sin(ang)
        rings.append(np.column_stack([x, y, np.full(len(ang), z)]))
        cols.append(np.tile((0, 0, 0, strength * (1 - f) ** 2), (len(ang), 1)))
    m = len(ang)
    faces = []
    for k in range(n):
        a = k * m + np.arange(m)
        b = k * m + (np.arange(m) + 1) % m
        faces += [np.column_stack([a, b, b + m]), np.column_stack([a, b + m, a + m])]
    faces.append(np.column_stack([np.zeros(m - 2, int), np.arange(1, m - 1), np.arange(2, m)]))
    v = np.concatenate(rings)
    it = gl.GLMeshItem(meshdata=mesh_data(v, np.concatenate(faces), np.zeros_like(v),
                                          np.concatenate(cols)),
                       shader=None, glOptions="translucent")
    it.setDepthValue(-10)
    return it


def table(w: float, h: float, z: float, dark: bool, margin: float):
    """Bordet (offerskivan) under materialet, med ett svagt rutnät på 10 mm."""
    x0, y0, x1, y1 = -margin, -margin, w + margin, h + margin
    c = (0.20, 0.22, 0.26, 1) if dark else (0.78, 0.80, 0.83, 1)
    v = np.array([(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)], np.float32)
    plate = gl.GLMeshItem(meshdata=mesh_data(v, [(0, 1, 2), (0, 2, 3)], np.tile((0, 0, 1), (4, 1)),
                                             np.tile(c, (4, 1))), shader=None)
    plate.setDepthValue(-30)
    pts = []
    for x in np.arange(np.ceil(x0 / 10) * 10, x1, 10):
        pts += [(x, y0, z), (x, y1, z)]
    for y in np.arange(np.ceil(y0 / 10) * 10, y1, 10):
        pts += [(x0, y, z), (x1, y, z)]
    items = [plate]
    if pts:
        lc = (1, 1, 1, 0.10) if dark else (0, 0, 0, 0.10)
        p = np.array(pts, float)
        p[:, 2] += 0.02
        grid = gl.GLLinePlotItem(pos=p, color=lc, mode="lines", glOptions="translucent")
        grid.setDepthValue(-20)
        items.append(grid)
    return items


# ------------------------------------------------------------------ höjdkartans yta
def surface_normals(zt: np.ndarray, dx: float, dy: float, sigma: float = 1.0) -> np.ndarray:
    """Normaler (X, Y, 3) för höjdkartan ``zt`` [X, Y].

    Höjdkartan är ett rutnät, så en rund vägg blir en trappa av små raka bitar.
    Lutningen räknas därför på en lätt utjämnad höjd (ca en ruta), annars blir
    runda väggar randiga."""
    from scipy.ndimage import gaussian_filter
    zs = gaussian_filter(zt, sigma, mode="nearest") if sigma > 0 else zt
    gx, gy = np.gradient(zs, dx, dy)
    out = np.empty(zt.shape + (3,), np.float32)
    inv = 1.0 / np.sqrt(1.0 + gx * gx + gy * gy)
    out[..., 0] = -gx * inv
    out[..., 1] = -gy * inv
    out[..., 2] = inv
    return out


def hollow_shade(zt: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """Mörkare nere i fickor och hörn, dit mindre ljus når (0,45–1)."""
    from scipy.ndimage import uniform_filter, zoom
    k = max(1, int(round(0.35 / max(dx, dy))))        # glest räcker: skuggan är mjuk
    nx, ny = zt.shape[0] // k * k, zt.shape[1] // k * k
    if nx < 4 * k or ny < 4 * k:
        return np.ones(zt.shape, np.float32)
    small = zt[:nx, :ny].reshape(nx // k, k, ny // k, k).mean(axis=(1, 3))
    dark = np.zeros_like(small)
    for mm, amp in ((1.0, 0.28), (4.0, 0.27)):
        size = max(3, int(round(2 * mm / (k * max(dx, dy)))) | 1)
        # Medelhöjden runt om jämfört med punkten själv, i förhållande till avståndet
        near = uniform_filter(uniform_filter(small, size, mode="nearest"), size, mode="nearest")
        dark += amp * np.clip((near - small) / mm, 0.0, 1.0)
    full = zoom(1.0 - dark, (zt.shape[0] / dark.shape[0], zt.shape[1] / dark.shape[1]), order=1,
                mode="nearest", grid_mode=True)
    return full.astype(np.float32)


class BlockMesh:
    """Materialet som ett helt block: ovansidan (höjdkartan) och de fyra sidorna."""

    def __init__(self, xs, ys, width: float, height: float, bottom: float):
        nx, ny = len(xs), len(ys)
        self.shape = nx, ny
        x = np.array(xs, np.float32)
        y = np.array(ys, np.float32)
        x[0], x[-1], y[0], y[-1] = 0.0, width, 0.0, height         # ända ut till kanten
        n = nx * ny
        rim = [(np.arange(nx), np.zeros(nx, int), (0, -1, 0)),
               (np.full(ny, nx - 1), np.arange(ny), (1, 0, 0)),
               (np.arange(nx)[::-1], np.full(nx, ny - 1), (0, 1, 0)),
               (np.zeros(ny, int), np.arange(ny)[::-1], (-1, 0, 0))]
        self.rim = np.concatenate([i * ny + j for i, j, _ in rim])
        m = len(self.rim)
        self.n, self.m = n, m
        self.verts = np.empty((n + 2 * m, 3), np.float32)
        top = self.verts[:n].reshape(nx, ny, 3)
        top[..., 0] = x[:, None]
        top[..., 1] = y[None, :]
        self.verts[n:n + m, :2] = self.verts[self.rim, :2]
        self.verts[n + m:, :2] = self.verts[self.rim, :2]
        self.verts[n + m:, 2] = bottom
        self.normals = np.empty_like(self.verts)
        side = np.concatenate([np.tile(np.array(v, np.float32), (len(i), 1)) for i, _, v in rim])
        self.normals[n:n + m] = side
        self.normals[n + m:] = side
        a = (np.arange(nx - 1)[:, None] * ny + np.arange(ny - 1)).ravel().astype(np.uint32)
        faces = np.empty((2 * len(a), 3), np.uint32)
        faces[0::2] = np.column_stack([a, a + ny, a + ny + 1])
        faces[1::2] = np.column_stack([a, a + ny + 1, a + 1])
        walls, k = [], n
        for i, _, _v in rim:
            q = np.arange(k, k + len(i) - 1)
            walls += [np.column_stack([q, q + m, q + m + 1]), np.column_stack([q, q + m + 1, q + 1])]
            k += len(i)
        self.faces = np.concatenate([faces, np.concatenate(walls).astype(np.uint32)])

    def data(self, zt: np.ndarray, normals: np.ndarray, colors: np.ndarray, side_color):
        """``colors`` är (X, Y, 4), 0–1. Sidorna får ``side_color``."""
        n, m = self.n, self.m
        verts, nrm = self.verts.copy(), self.normals.copy()
        verts[:n, 2] = zt.ravel()
        nrm[:n] = normals.reshape(-1, 3)
        rz = verts[self.rim, 2]
        verts[n:n + m, 2] = rz
        c = np.empty((n + 2 * m, 4), np.uint8)
        c[:n] = rgba(colors).reshape(-1, 4)
        c[n:] = rgba(np.array((*side_color, 1.0)))
        c[n + m:, :3] = (c[n + m:, :3] * 0.72).astype(np.uint8)       # mörkare ner mot bordet
        gone = c[self.rim, 3] < 128
        c[n:n + m, 3][gone] = 0
        c[n + m:, 3][gone] = 0
        return mesh_data(verts, self.faces, nrm, c)
