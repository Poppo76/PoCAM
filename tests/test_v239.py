"""2.3.9: verktygets 3D-form ger inga NaN-normaler (RuntimeWarning i pyqtgraph)."""
import warnings

import numpy as np
import pytest


def _tools():
    from cnccam.tools import Tool
    return [Tool("plan"), Tool("kula", type="ball", diameter=3.0),
            Tool("v", type="vbit", angle=30, tip=0.0), Tool("v2", type="vbit", tip=0.2),
            Tool("plan6", diameter=6.0, shank=6.0)]


def test_clean_mesh_drops_degenerate_faces():
    pytest.importorskip("pyqtgraph")
    from cnccam.gui.simview import clean_mesh
    v = np.array([[0, 0, 0], [0, 0, 0], [1, 0, 0], [0, 1, 0]], float)
    f = np.array([[0, 1, 2], [0, 2, 3], [1, 1, 3]])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        verts, faces, n = clean_mesh(v, f)
    assert faces.tolist() == [[0, 2, 3]]
    assert np.isfinite(n).all()
    assert n[1].tolist() == [0, 0, 0]          # hörn utan triangel
    assert abs(n[0, 2] - 1) < 1e-6


def test_tool_mesh_no_nan_normals():
    pytest.importorskip("pyqtgraph")
    from cnccam.gui.simview import tool_mesh
    for t in _tools():
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            md = tool_mesh(t)
            n = md.vertexNormals()
            fn = md.faceNormals()
            md.vertexNormals(indexed="faces")
        assert np.isfinite(n).all(), t.type
        assert ((fn ** 2).sum(axis=1) > 0).all(), t.type
