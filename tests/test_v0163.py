"""Tester för 0.16.3: runda hål ser runda ut i simuleringen."""
import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pyqtgraph.opengl")
from cnccam.gui.simgl import surface_normals  # noqa: E402

LIGHT = np.array([0.45, -0.55, 0.70]) / np.linalg.norm([0.45, -0.55, 0.70])


def surface_shade(z, dx, dy):
    """Ljuset på ytan från en lampa snett framifrån (1,0 = plan yta)."""
    lam = np.maximum(surface_normals(z, dx, dy) @ LIGHT, 0)
    return 0.55 + 0.45 * lam / LIGHT[2]


def _hole(res=0.19, R=8.0, depth=3.0):
    n = int(30 / res)
    c = (np.arange(n) + 0.5) * res - 15
    X, Y = np.meshgrid(c, c, indexing="ij")
    r = np.hypot(X, Y)
    return np.where(r < R, -depth, 0.0).astype(np.float32), r, res, np.arctan2(Y, X)


def _old_shade(zt, dx, dy):
    gx, gy = np.gradient(zt, dx, dy)
    return np.clip(1.0 - 0.35 * gx + 0.25 * gy, 0.55, 1.15)


def test_wall_shading_follows_circle_not_grid():
    """Förr: ljuset räknades på rutnätets trappa, så väggen blev randig och
    långa raka trappsteg (överst/nederst i hålet) såg ut som platta sidor."""
    z, r, res, a = _hole()
    wall = (r > 8 - res) & (r < 8 + res)
    ang = a[wall]
    new = surface_shade(z, res, res)[wall]
    old = _old_shade(z, res, res)[wall]
    # Granne till granne längs väggen: små skillnader i stället för hopp
    def roughness(v):
        idx = np.argsort(ang)
        return np.mean(np.abs(np.diff(v[idx])))
    assert roughness(new) < 0.25 * roughness(old)        # 0,007 mot 0,08


def test_flat_surface_keeps_full_light():
    z = np.zeros((50, 50), np.float32)
    assert np.allclose(surface_shade(z, 0.1, 0.1), 1.0, atol=0.01)
