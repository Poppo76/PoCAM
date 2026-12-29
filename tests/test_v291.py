"""2.9.1: bågen för in- och utkörning är mindre och stannar inom materialet."""
import numpy as np
import pytest
from shapely.geometry import Point, Polygon

from cnccam.geometry import Drawing, Shape
from cnccam.project import PROFILE, Operation, Project
from cnccam.tools import FLAT, Tool
from cnccam.toolpath import generate


def rect(x0, y0, w, h):
    return Shape(np.array([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h), (x0, y0)],
                          float), True)


def run(d, margins, **kw):
    """Profil runt en 65 x 31 mm del med marginalerna (vänster, nere, höger, uppe)."""
    left, low, right, up = margins
    p = Project()
    p.stock.width, p.stock.height, p.stock.thickness = left + 65 + right, low + 31 + up, 4
    s = rect(left, low, 65, 31)
    op = Operation(PROFILE, "t", shape_ids=[0], depth=4, **{"lead_in": True, "tabs": 4, **kw})
    tp = generate(op, Tool("t", FLAT, d, 2, 10000, 300, 80, 0.5, 0.4), Drawing([s]), p)
    cut = [(m.x, m.y) for m in tp.moves if m.z < 0]
    part = Polygon(s.points)
    dist = [part.distance(Point(c)) for c in cut]
    assert min(dist) >= d / 2 - 0.01                     # skär aldrig i delen
    edge = min(min(x, y, p.stock.width - x, p.stock.height - y) for x, y in cut) - d / 2
    return tp, max(dist) - d / 2, edge                   # så långt ut från spåret når bågen


@pytest.mark.parametrize("d", [0.3, 1.0, 2.0, 3.175])
def test_automatic_arc_is_small_and_inside_the_stock(d):
    tp, out, edge = run(d, (5, 5, 5, 5))
    assert not tp.warnings
    assert out == pytest.approx(max(d / 2, min(d, 0.5)), abs=0.01)
    assert edge >= 0


def test_own_radius_is_kept_when_it_fits_and_shrinks_at_the_edge():
    assert run(2.0, (10, 10, 10, 10), lead_radius=3)[1] == pytest.approx(3, abs=0.01)
    tp, out, edge = run(3.175, (5, 5, 5, 5), lead_radius=3)
    assert not tp.warnings and edge >= 0
    assert out == pytest.approx(1.5, abs=0.01)


def test_arc_moves_to_a_side_with_room():
    # Bara plats upptill: närmaste sidan (nere) ligger för nära kanten
    tp, out, edge = run(3.175, (3.2, 3.2, 3.2, 10))
    assert not tp.warnings
    assert out == pytest.approx(3.175 / 2, abs=0.01) and edge >= 0
    assert max(m.y for m in tp.moves if m.z < 0) > 3.2 + 31 + 3.175 / 2 + 1


def test_no_room_anywhere_gives_a_warning_and_no_arc():
    tp, out, edge = run(3.175, (3.2, 3.2, 3.2, 3.2))
    assert out == pytest.approx(0, abs=0.01) and edge >= 0
    assert any("fick inte plats" in w for w in tp.warnings)
