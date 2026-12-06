"""Tester för 0.17: matning efter ingrepp (spånförtunning och fullt spår)."""
import copy
import time
from pathlib import Path

import numpy as np
import pytest

from cnccam import feedadapt
from cnccam.feedadapt import adapt_feeds, feed_factor
from cnccam.gcode import write_gcode
from cnccam.geometry import Drawing, Shape, load_drawing
from cnccam.project import Operation, Project, Stock, POCKET, PROFILE, FINISH3D
from cnccam.simulation import simulate
from cnccam.tools import Tool, ToolLibrary
from cnccam.toolpath import FEED, PLUNGE, RAPID, Move, Toolpath, generate, generate_all

from gcode_check import run

EX = Path(__file__).parent.parent / "examples"


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


@pytest.fixture(autouse=True)
def fresh_cache():
    feedadapt._CACHE.clear()
    yield
    feedadapt._CACHE.clear()


def _project(w=60, h=40, t=5):
    return Project(stock=Stock(w, h, t))


def _two_passes(ae, tool=None, f=600):
    tool = tool or Tool("f")
    mv = [Move(RAPID, 2, 10, 5), Move(PLUNGE, 2, 10, -1, 100), Move(FEED, 58, 10, -1, f),
          Move(RAPID, 58, 10, 5), Move(RAPID, 2, 10 + ae, 5), Move(PLUNGE, 2, 10 + ae, -1, 100),
          Move(FEED, 58, 10 + ae, -1, f)]
    return Toolpath(Operation(POCKET, tool.id), tool, 10000, mv)


def _feeds_between(tp, y, x=30.0):
    """Matningen mitt på passet längs y (vid x)."""
    return [b.f for a, b in zip(tp.moves, tp.moves[1:])
            if b.kind == FEED and abs(a.y - y) < 1e-6 and abs(b.y - y) < 1e-6
            and min(a.x, b.x) <= x <= max(a.x, b.x)]


def _typical_feed(tp):
    """Matningen som gäller för störst del av sträckan."""
    from collections import Counter
    c = Counter()
    for a, b in zip(tp.moves, tp.moves[1:]):
        if b.kind == FEED:
            c[b.f] += np.hypot(b.x - a.x, b.y - a.y)
    return c.most_common(1)[0][0]


def test_feed_factor_matches_chip_thinning_table():
    k = feed_factor([0.1, 0.2, 0.3, 0.5, 1.0], boost_max=3.0, slot_feed=0.8)
    assert k == pytest.approx([1.67, 1.25, 1.09, 1.0, 0.8], abs=0.01)
    assert feed_factor([0.0], boost_max=1.5)[0] == 1.5          # aldrig mer än gränsen


@pytest.mark.parametrize("frac,expect", [(0.2, 1.2), (0.3, 1.0), (0.1, 1.5)])
def test_light_pass_is_measured_and_boosted(frac, expect):
    """Andra passet tar en remsa på frac·D: matningen höjs enligt spånförtunningen
    (nedåt till närmaste steg på 0,1). Första passet är fullt spår i en lättare bana."""
    tp = _two_passes(frac * 3.175)
    p = _project()
    adapt_feeds([tp], p)
    first = _feeds_between(tp, 10)
    second = _feeds_between(tp, 10 + frac * 3.175)
    assert np.median(second) == pytest.approx(600 * expect, abs=1)
    assert np.median(first) == pytest.approx(600 * p.machine.slot_feed, abs=1)


def test_path_geometry_and_result_unchanged(lib):
    d = load_drawing(EX / "hjarta.svg")
    p = Project(stock=Stock(80, 80, 6))
    t = lib.get("flat3175")
    tp = generate(Operation(POCKET, t.id, shape_ids=[0], depth=3, strategy="adaptive"), t, d, p)
    before = copy.deepcopy(tp)
    adapt_feeds([tp], p)
    hm0 = simulate([before], p.stock, resolution=0.2)
    hm1 = simulate([tp], p.stock, resolution=0.2)
    assert np.allclose(hm0.z, hm1.z, atol=1e-4)                  # samma material bort
    feeds = [m.f for m in tp.moves if m.kind == FEED]
    base = max(m.f for m in before.moves if m.kind == FEED)
    assert max(feeds) <= base * p.machine.feed_boost + 1
    m = p.machine
    t0 = before.estimate_seconds(m.rapid_rate, m.accel, m.limits())
    t1 = tp.estimate_seconds(m.rapid_rate, m.accel, m.limits())
    assert t1 < 0.85 * t0                                        # 11,2 -> 7,8 min
    # Ramper och nedmatning ändras inte
    assert [m.f for m in tp.moves if m.kind == PLUNGE] == \
        [m.f for m in before.moves if m.kind == PLUNGE]


def test_profile_in_full_slot_keeps_its_feed(lib):
    d = load_drawing(EX / "skylt.dxf")
    d.translate(5, 5)
    p = Project(stock=Stock(70, 50, 6))
    t = lib.get("flat3175")
    outer = max(range(len(d.shapes)), key=lambda i: np.ptp(d.shapes[i].points[:, 0]))
    tp = generate(Operation(PROFILE, t.id, shape_ids=[outer], depth=6, tabs=4), t, d, p)
    base = {m.f for m in tp.moves if m.kind == FEED}
    adapt_feeds([tp], p)
    assert min(m.f for m in tp.moves if m.kind == FEED) >= min(base)


def test_offset_pocket_slows_in_first_ring(lib):
    d = Drawing([Shape(np.array([(10, 10), (40, 10), (40, 30), (10, 30), (10, 10)], float),
                       closed=True)])
    p = _project()
    t = lib.get("flat3175")
    tp = generate(Operation(POCKET, t.id, shape_ids=[0], depth=1, stepdown=1), t, d, p)
    adapt_feeds([tp], p)
    f = {m.f for m in tp.moves if m.kind == FEED}
    assert min(f) == pytest.approx(t.feed * 0.8, abs=1)          # spårvarvet
    assert t.feed in f                                            # resten 40 %: oförändrat


def test_later_operation_sees_earlier_material_removal(lib):
    """En finfräsning längs väggen efter en ficka tar en smal remsa: höjs."""
    sq = np.array([(10, 10), (40, 10), (40, 30), (10, 30), (10, 10)], float)
    d = Drawing([Shape(sq, closed=True)])
    p = _project()
    t = lib.get("flat3175")
    pocket = generate(Operation(POCKET, t.id, shape_ids=[0], depth=1, stepdown=1,
                                allowance=0.3), t, d, p)
    finish = generate(Operation(PROFILE, t.id, shape_ids=[0], depth=1, stepdown=1,
                                side="inside", ramp=False), t, d, p)
    alone = copy.deepcopy(finish)
    adapt_feeds([pocket, finish], p)
    adapt_feeds([alone], p)
    assert _typical_feed(finish) == pytest.approx(t.feed * 1.5)   # 0,3 mm remsa
    assert _typical_feed(alone) <= t.feed                         # orört material: fullt spår


def test_switches_off(lib):
    tp = _two_passes(0.3)
    p = _project()
    p.machine.feed_adapt = False
    before = [(m.x, m.y, m.f) for m in tp.moves]
    adapt_feeds([tp], p)
    assert [(m.x, m.y, m.f) for m in tp.moves] == before
    tp = _two_passes(0.3)
    tp.operation.adapt_feed = False
    adapt_feeds([tp], _project())
    assert [(m.x, m.y, m.f) for m in tp.moves] == before


def test_ball_tools_are_not_changed(lib):
    t = lib.get("ball3175")
    tp = _two_passes(0.3, tool=t)
    before = [m.f for m in tp.moves]
    adapt_feeds([tp], _project())
    assert [m.f for m in tp.moves] == before


def test_short_boosts_are_not_made_and_feed_steps_are_few():
    tp = _two_passes(0.3 * 3.175)
    adapt_feeds([tp], _project())
    feeds = [b.f for b in tp.moves if b.kind == FEED]
    changes = sum(1 for a, b in zip(feeds, feeds[1:]) if a != b)
    assert changes <= 4


def test_cache_returns_same_result_fast(lib):
    d = load_drawing(EX / "hjarta.svg")
    p = Project(stock=Stock(80, 80, 6))
    t = lib.get("flat3175")
    op = Operation(POCKET, t.id, shape_ids=[0], depth=3, strategy="adaptive")
    a = generate(op, t, d, p)
    adapt_feeds([a], p)
    b = generate(op, t, d, p)
    t0 = time.perf_counter()
    adapt_feeds([b], p)
    assert time.perf_counter() - t0 < 0.3
    assert [(m.x, m.y, m.z, m.f) for m in a.moves] == [(m.x, m.y, m.z, m.f) for m in b.moves]


def test_generate_all_and_gcode(lib):
    d = load_drawing(EX / "hjarta.svg")
    p = Project(stock=Stock(80, 80, 6))
    t = lib.get("flat3175")
    p.operations = [Operation(POCKET, t.id, shape_ids=[0], depth=3, strategy="adaptive")]
    tps = generate_all(p, d, lib)
    assert getattr(tps[0], "feed_adapted", False)
    g = write_gcode(tps, p)
    assert "Matning efter ingrepp" in g
    pts, errors = run(g)
    assert not errors
    fs = {float(w[1:]) for line in g.splitlines() if not line.startswith("(")
          for w in line.split() if w.startswith("F")}
    assert max(fs) <= t.feed * 1.5 + 1 and len(fs) > 2
