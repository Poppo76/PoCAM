"""Tester av G-kodsändaren mot en låtsas-GRBL."""
import time

import pytest

from cnccam.sender import GrblSender, Program, clean_line, touch_plate_commands, zero_commands
from cnccam.project import Project, Stock
from tests.fake_grbl import FakeGrbl


def wait(cond, timeout=10.0):
    t0 = time.time()
    while not cond():
        if time.time() - t0 > timeout:
            raise TimeoutError
        time.sleep(0.01)


def events(s):
    out = []
    while not s.events.empty():
        out.append(s.events.get())
    return out


@pytest.fixture
def sender():
    s = GrblSender()
    yield s
    s.disconnect()


def test_clean_and_pause_text():
    assert clean_line("G1 X1.5 Y2 (kommentar) F300 ; mer") == "G1X1.5Y2F300"
    p = Program.from_text("(Hej)\nG0 Z5\n(Satt i fräsen)\n(Tryck Start)\nM0\nM05\nG1 X1 F100\nM2\n")
    assert p.lines == ["G0Z5", "M0", "M05", "G1X1F100", "M2"]
    assert p.pause_text == {1: "Satt i fräsen Tryck Start"}
    assert p.source_index[1] == 4


def test_stream_with_character_counting(sender):
    g = FakeGrbl()
    sender.connect(g, wait_welcome=1)
    assert sender.version.startswith("Grbl")
    text = "\n".join(f"G1 X{i * 0.123:.3f} Y{i * 0.5:.3f} Z-0.1 F800" for i in range(400))
    sender.start(Program.from_text(text, "test"))
    wait(lambda: not sender.streaming)
    ev = events(sender)
    assert any(e.kind == "done" for e in ev)
    assert len([l for l in g.lines if l.startswith("G1")]) == 400
    assert not g.overflow and g.max_used > 60     # bufferten används men svämmar aldrig över
    wait(lambda: sender.status.wpos[0] == pytest.approx(399 * 0.123, abs=1e-3), 3)


def test_error_pauses_and_resume(sender):
    g = FakeGrbl()
    sender.connect(g, wait_welcome=1)
    sender.start(Program.from_text("G0 X1\nBAD\nG0 X2\nG0 X3\n"))
    wait(lambda: sender.paused)
    ev = events(sender)
    err = [e for e in ev if e.kind == "error"]
    assert err and "rad 2" in err[0].text and "M6" in err[0].text
    assert b"!" in g.realtime
    sender.resume()
    wait(lambda: not sender.streaming)
    assert g.lines[-1] == "G0X3"


def test_lost_usb(sender):
    g = FakeGrbl()
    sender.connect(g, wait_welcome=1)
    text = "\n".join(f"G1 X{i} F100" for i in range(2000))
    sender.start(Program.from_text(text))
    wait(lambda: len(g.lines) > 20)
    g.dead = True
    # Händelsen läggs i kön strax efter att connected blivit False: vänta på den
    ev = []
    wait(lambda: ev.extend(events(sender)) or any(e.kind == "disconnected" for e in ev))
    assert not sender.connected
    lost = [e for e in ev if e.kind == "disconnected"]
    assert lost and "rad" in lost[0].text
    assert not sender.streaming


def test_emergency_stop(sender):
    g = FakeGrbl()
    sender.connect(g, wait_welcome=1)
    sender.start(Program.from_text("\n".join(f"G1 X{i} F100" for i in range(3000))))
    wait(lambda: len(g.lines) > 10)
    sender.emergency_stop()
    assert b"\x18" in g.realtime and not sender.streaming
    n = len(g.lines)
    time.sleep(0.2)
    assert len(g.lines) <= n + 1


def test_zero_and_touch_plate(sender):
    g = FakeGrbl(surface=lambda x, y: -31.2)
    sender.connect(g, wait_welcome=1)
    p = Project(stock=Stock(50, 50, 6))
    p.machine.probe_plate = 15.0
    for c in touch_plate_commands(p):
        sender.send_line(c)
    wait(lambda: g.wco[2] != 0.0 and not g.inbuf)
    # Plattan är 15 mm: kontakt vid -31.2 betyder att ytan (Z0) ligger 15 mm lägre
    assert g.wco[2] == pytest.approx(-31.2 - 15)
    sender.jog(dx=10, feed=500)
    for c in zero_commands("xy"):
        sender.send_line(c)
    wait(lambda: g.wco[0] == pytest.approx(10))


def test_probe_program_collects_map(sender):
    from cnccam import probe as pr
    g = FakeGrbl(surface=lambda x, y: -20 + 0.01 * x)
    sender.connect(g, wait_welcome=1)
    p = Project(stock=Stock(40, 20, 1.6))
    grid = pr.make_grid(0, 0, 40, 20, 10)
    prog = Program.from_text(pr.probe_gcode(grid, p), "matning")
    assert 8 in prog.pause_text or any("Start" in t for t in prog.pause_text.values())
    sender.start(prog)
    wait(lambda: not sender.streaming, 20)
    ev = events(sender)
    done = [e for e in ev if e.kind == "done"]
    assert done and len(done[0].data) == 2 + 15
    log = "\n".join(f"[PRB:{x},{y},{z}:1]" for x, y, z, ok in done[0].data)
    m = pr.apply_log(grid, log)
    assert pr.dz_at(m, 40, 0) == pytest.approx(0.4, abs=1e-3)


def test_send_to_fake_cnc_over_tcp(sender, lib_tmp=None):
    """Hela vägen: verktygsbana -> G-kod -> sändare -> låtsas-CNC via TCP."""
    import socket as so
    from cnccam.grblsim import GrblSim, Server
    from cnccam.gcode import build_jobs
    from cnccam.geometry import load_drawing
    from cnccam.project import Operation, PROFILE
    from cnccam.tools import default_tools
    from cnccam.toolpath import generate
    from pathlib import Path
    s0 = so.socket()
    s0.bind(("127.0.0.1", 0))
    port = s0.getsockname()[1]
    s0.close()
    log = []
    sim = GrblSim(log.append, speed=500)
    Server(sim, port, log.append).start()
    time.sleep(0.2)
    d = load_drawing(Path(__file__).parent.parent / "examples" / "skylt.dxf")
    d.move_to_origin()
    d.translate(5, 5)
    x0, y0, x1, y1 = d.bounds()
    p = Project(stock=Stock(x1 + 5, y1 + 5, 6))
    t = default_tools()[0]
    tp = generate(Operation(PROFILE, t.id, shape_ids=[0], depth=2, tabs=2), t, d, p)
    (path, text, _), = build_jobs([tp], p, "del.nc", for_sender=True)
    sender.connect(f"socket://127.0.0.1:{port}", wait_welcome=2)
    prog = Program.from_text(text)
    sender.start(prog)
    wait(lambda: not sender.streaming, 30)
    ev = events(sender)
    assert any(e.kind == "done" for e in ev), [e.text for e in ev if e.kind != "status"]
    assert not any(e.kind in ("error", "alarm") for e in ev)
    assert not sim.overflow and sim.lines_in >= len(prog.lines)
    wait(lambda: sim.state == "Idle" and not sim.queue, 30)
    assert sim.wpos()[0] == pytest.approx(0, abs=1e-3)      # programmet slutar i X0 Y0


def test_edge_and_center_zero_commands():
    from cnccam.sender import edge_zero_command, center_zero_command
    s = Stock(100, 60, 6)                       # nollpunkt nedre vänstra hörnet
    # Fräs 3.175 mm + papper 0.1 mot vänster kant: fräsens mitt är 1.6875 mm utanför
    assert edge_zero_command("X", "low", s, 3.175, 0.1) == "G10L20P1X-1.688"
    assert edge_zero_command("y", "high", s, 3.175, 0.1) == "G10L20P1Y61.688"
    s.origin_xy = "c"
    assert edge_zero_command("X", "low", s, 6, 0) == "G10L20P1X-53"
    s.origin_xy = "tr"
    assert edge_zero_command("X", "high", s, 6, 0) == "G10L20P1X3"
    assert edge_zero_command("Y", "low", s, 6, 0) == "G10L20P1Y-63"
    # Mitten: kanter vid -150 och -48 (maskin), fräsen står nu vid -100
    s.origin_xy = "bl"
    assert center_zero_command("X", -150, -48, -100, s) == "G10L20P1X49"
    s.origin_xy = "c"
    assert center_zero_command("X", -150, -48, -99, s) == "G10L20P1X0"


def test_edge_zero_on_fake_grbl(sender):
    from cnccam.sender import edge_zero_command
    g = FakeGrbl(surface=lambda x, y: -31.2)
    sender.connect(g, wait_welcome=1)
    sender.jog(dx=-20, feed=500)
    wait(lambda: not g.inbuf)
    sender.send_line(edge_zero_command("X", "low", Stock(100, 60, 6), 3.0, 0.0))
    # Maskinen står i -20, fräsens mitt ska vara X = -1.5: arbetsnollan ligger i -18.5
    wait(lambda: g.wco[0] == pytest.approx(-18.5))
