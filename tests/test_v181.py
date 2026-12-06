"""1.8.1: kretskort fräses inte djupare än inställt.

* Z nollställs med en långsam andra sökning, så att nollan hamnar där sonden
  fick kontakt och inte där maskinen stannade efter inbromsningen.
* Med höjdkarta mäts Z efter ett fräsbyte på höjdkartans nollpunkt. Förut
  mättes det på bytesplatsen, och då blev djupet fel med så mycket som ytan
  skiljde mellan de två punkterna.
* Kretskortsguiden minns förra gångens val (djup, fräs, varv).
"""
import math
import re

import pytest

from cnccam import pcb
from cnccam import probe as pr
from cnccam.gcode import write_gcode
from cnccam.project import Machine, Project, Stock, ISOLATE, CLEAR_COPPER
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate_all

from test_v019 import TOP, OUTLINE, DRILL_TXT

COPPER = 0.06


def surface(x, y):
    """Kopparytan i maskinkoordinater: lutar och buktar ca 0,15 mm över kortet."""
    return -30.0 + 0.004 * x - 0.003 * y + 0.05 * math.sin(x / 9.0)


class Grbl:
    """Liten GRBL-modell med det som spelar roll för djupet:

    * G38.2 bromsar in efter kontakten: maskinen stannar v²/2a längre ner,
      PRB visar kontaktpunkten och G10 L20 räknar från där den stannade.
    * Fräsarna är olika långa, så Z måste mätas om efter ett byte.
    """

    def __init__(self, accel_z=100.0, tool_length=20.0):
        self.pos = [-100.0, -60.0, -5.0]        # maskinkoordinater (spindeln)
        self.wco = [0.0, 0.0, 0.0]
        self.rel = False
        self.accel = accel_z
        self.length = tool_length
        self.plate = 0.0                        # det som ligger under fräsen
        self.prb = []
        self.op = ""
        self.cuts = []                          # (bearbetning, djup under ytan)

    def tip(self):
        return self.pos[2] - self.length

    def run(self, code, on_pause=None):
        for raw in code.splitlines():
            line = raw.strip()
            c = re.match(r"\(\s*Bearbetning: (.*?)\s*\)", line)
            if c:
                self.op = c.group(1)
                continue
            if line.startswith("(") or not line:
                continue
            line = re.sub(r"\(.*?\)", "", line).replace(" ", "")
            if line == "M0":
                if on_pause:
                    on_pause(self)
                continue
            if "G91" in line:
                self.rel = True
            if "G90" in line:
                self.rel = False
            w = dict((k, float(v)) for k, v in re.findall(r"([XYZFIJPL])(-?[\d.]+)", line))
            if line.startswith("G10L20"):
                for i, a in enumerate("XYZ"):
                    if a in w:
                        self.wco[i] = self.pos[i] - w[a]
                continue
            tgt = list(self.pos)
            for i, a in enumerate("XYZ"):
                if a in w:
                    tgt[i] = self.pos[i] + w[a] if self.rel else w[a] + self.wco[i]
            if "G38.2" in line:
                hit = surface(self.pos[0], self.pos[1]) + self.plate + self.length
                assert self.pos[2] > hit and tgt[2] <= hit, "sonden får ingen kontakt"
                v = w["F"] / 60.0
                self.prb.append((self.pos[0], self.pos[1], hit))
                self.pos[2] = hit - v * v / (2 * self.accel)     # inbromsningen
                continue
            if re.match(r"G[0-3](?!\d)", line) or any(a in w for a in "XYZ"):
                self.pos = tgt
                if re.match(r"G[123](?!\d)", line) and self.tip() < surface(*self.pos[:2]):
                    self.cuts.append((self.op, surface(*self.pos[:2]) - self.tip()))


@pytest.fixture
def board(tmp_path):
    d = tmp_path / "kort"
    d.mkdir()
    (d / "kort-F_Cu.gtl").write_text(TOP)
    (d / "kort-Edge_Cuts.gm1").write_text(OUTLINE)
    (d / "kort.drl").write_text(DRILL_TXT)
    return pcb.load_board(pcb.find_files(d / "kort-F_Cu.gtl"))


def _pcb_job(board, tmp_path):
    lib = ToolLibrary(tmp_path / "tools.json")
    opts = pcb.PcbOptions(iso_depth=COPPER, clear_copper=True, drill=False, cut_out=False)
    p, drawing, _ = pcb.make_project(board, lib, opts)
    p.machine.toolchange = "probe"
    p.machine.change_x, p.machine.change_y = 0.0, 0.0      # bytet i hörnet
    p.machine.probe_plate = 15.0
    tps = [tp for tp in generate_all(p, drawing, lib)
           if tp.operation.kind in (CLEAR_COPPER, ISOLATE)]
    # Rensning med planfräs först, sedan isolering med V-fräs: ett fräsbyte
    assert [tp.operation.kind for tp in tps] == [CLEAR_COPPER, ISOLATE]
    return p, tps


def _measure_map(p, tps, grbl):
    area = pr.probe_area(tps, p.stock)
    grid = pr.make_grid(*area, 4.0)
    grbl.prb.clear()
    grbl.run(pr.probe_gcode(grid, p))
    log = "\n".join(f"[PRB:{x:.4f},{y:.4f},{z:.4f}:1]" for x, y, z in grbl.prb)
    p.probe_map = pr.apply_log(grid, log)
    p.probe_apply = True


def test_probe_is_two_stage_and_slow():
    m = Machine()
    lines = m.probe_lines()
    assert lines[0].startswith("G91 G38.2 Z-") and lines[-1] == "G90"
    assert lines[1] == "G0 Z1" and lines[2].startswith("G38.2 Z-2 F")
    slow = float(lines[2].split("F")[1])
    assert slow <= 20
    # Inbromsningen efter den långsamma sökningen är försumbar
    assert (slow / 60) ** 2 / (2 * m.accel_z) < 0.001
    assert m.probe_lines(compact=True)[0].startswith("G91G38.2Z-")
    # Den långsamma är aldrig snabbare än den snabba
    m.probe_feed, m.probe_feed_slow = 10, 50
    assert float(m.probe_lines()[2].split("F")[1]) == 10


def test_touch_plate_zero_is_at_contact():
    """Mät Z med touch plate: Z0 hamnar på ytan, inte inbromsningen längre ner."""
    from cnccam.sender import touch_plate_commands
    p = Project(stock=Stock(50, 50, 1.6))
    g = Grbl()
    g.plate = 15.0
    g.pos = [-120.0, -70.0, 10.0]
    g.run("\n".join(touch_plate_commands(p, 15.0)))
    tip_at_zero = g.wco[2] - g.length            # fräsens spets när Z = 0
    assert tip_at_zero == pytest.approx(surface(-120, -70), abs=0.001)


def test_pcb_depth_follows_copper_after_tool_change(board, tmp_path):
    """Hela vägen: höjdkarta, rensning, fräsbyte med touch plate, isolering.
    Isoleringen ska gå 0,06 mm under kopparen överallt, fast ytan buktar."""
    p, tps = _pcb_job(board, tmp_path)
    g = Grbl(tool_length=20.0)
    _measure_map(p, tps, g)
    code = write_gcode(tps, p)
    # Fräsbytet: touch plate läggs på höjdkartans nollpunkt, inte på bytesplatsen
    ref = p.probe_reference()
    ox, oy, _ = p.stock.origin()
    assert f"G0 X{ref[0] - ox:g} Y{ref[1] - oy:g}" in code

    pauses = []

    def pause(grbl):
        # Bytet har tre pauser: sätt i fräsen (3 mm längre), lägg plattan, ta bort den
        pauses.append(grbl.op)
        k = len(pauses)
        if k == 1:
            grbl.length = 23.0
        grbl.plate = 15.0 if k == 2 else 0.0
    g.run(code, on_pause=pause)
    assert len(pauses) == 3
    iso = [d for op, d in g.cuts if op.startswith("Isolering")]
    clear = [d for op, d in g.cuts if op.startswith("Rensa")]
    assert iso and clear
    assert max(iso) == pytest.approx(COPPER, abs=0.004)
    assert min(iso) == pytest.approx(COPPER, abs=0.004)
    assert max(clear) == pytest.approx(COPPER, abs=0.004)


def test_toolchange_without_map_unchanged():
    from cnccam.gcode import toolchange_block
    from cnccam.tools import default_tools
    p = Project(stock=Stock(50, 50, 1.6))
    p.machine.change_x, p.machine.change_y = 10, 20
    out = toolchange_block(default_tools()[0], 2, p, "probe")
    assert "G0 X10 Y20" in out and out.count("M0") == 2
    assert p.probe_reference() is None


def test_pcb_options_remembered():
    o = pcb.PcbOptions(iso_depth=0.06, iso_passes=3, clear_copper=True, sides="both")
    back = pcb.options_from_json(pcb.options_to_json(o))
    assert back == o
    assert pcb.options_from_json("") == pcb.PcbOptions()
    assert pcb.options_from_json("trasig {") == pcb.PcbOptions()
    assert pcb.options_from_json('{"iso_depth": "x", "iso_passes": 4, "okand": 1}').iso_passes == 4


def test_isolation_depth_is_exactly_the_setting(board, tmp_path):
    """Inget extra djup läggs till: G-koden går till -djupet, varken mer eller mindre."""
    lib = ToolLibrary(tmp_path / "tools.json")
    for depth in (0.04, 0.06, 0.1):
        opts = pcb.PcbOptions(iso_depth=depth, iso_passes=3, clear_copper=True)
        p, drawing, _ = pcb.make_project(board, lib, opts)
        tps = [tp for tp in generate_all(p, drawing, lib)
               if tp.operation.kind in (CLEAR_COPPER, ISOLATE)]
        zs = []
        for tp in tps:                       # en fil per fräs, som när man sparar
            code = write_gcode([tp], p)
            zs += [float(z) for z in re.findall(r"Z(-?[\d.]+)", code)]
        assert min(zs) == pytest.approx(-depth)


def test_sender_refuses_z_zero_away_from_map_reference(monkeypatch):
    """Skicka-fönstret: med höjdkarta får Z (knappen Z = 0 eller touch plate) bara
    nollställas på kartans första punkt. Annars erbjuds en körning dit."""
    from types import SimpleNamespace
    from cnccam.gui import machine as gm
    p = Project(stock=Stock(60, 40, 1.6))
    sent, asked = [], []
    me = SimpleNamespace(main=SimpleNamespace(project=p),
                         sender=SimpleNamespace(status=SimpleNamespace(wpos=(0.0, 0.0, 3.0)),
                                                send_line=sent.append),
                         _append=lambda t: None)
    check = gm.MachineWindow._at_map_reference
    assert check(me)                               # ingen höjdkarta: alltid ok
    p.probe_map = {"x0": 4.0, "y0": 5.0, "x1": 30, "y1": 20, "nx": 2, "ny": 2,
                   "z": [[0, 0], [0, 0]]}
    monkeypatch.setattr(gm.QMessageBox, "question",
                        lambda *a, **k: asked.append(a) or gm.QMessageBox.Yes)
    assert not check(me) and asked
    assert sent == ["G91G0Z5", "G90G0X4Y5"]
    me.sender.status.wpos = (4.1, 4.9, 3.0)        # framme vid punkten
    assert check(me)
    p.probe_apply = False                          # kartan avslagen: ingen spärr
    me.sender.status.wpos = (0.0, 0.0, 3.0)
    assert check(me)
