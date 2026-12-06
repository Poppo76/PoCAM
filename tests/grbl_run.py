"""Kör G-kod genom låtsas-CNC:n (cnccam.grblsim) rad för rad, som en sändare.

Ger tillbaka svaren (error/ALARM) och verktygets verkliga bana i
arbetskoordinater, så att testerna kan kontrollera att filen går igenom GRBL
utan fel och att den fräser samma sak som simuleringen visar."""
from __future__ import annotations

from dataclasses import dataclass, field

from cnccam.grblsim import GrblSim


@dataclass
class Run:
    errors: list[str] = field(default_factory=list)      # "rad 12: error:20  G43 H1"
    alarms: list[str] = field(default_factory=list)
    pauses: int = 0
    moves: list[tuple] = field(default_factory=list)     # (x0, y0, z0, x1, y1, z1, rapid)


class _Recorder(GrblSim):
    def __init__(self):
        super().__init__(log=lambda *_: None, speed=1e6)
        self.trace: list[tuple] = []

    def _gcode(self, line):
        n = len(self.queue)
        err = super()._gcode(line)
        if err in (0, None):
            # Nya rörelser i kön: spara dem i arbetskoordinater
            for item in list(self.queue)[n:]:
                if item[0] == "move":
                    self.trace.append(([tuple(p) for p in item[1]], self.motion == 0,
                                       tuple(self.wco)))
        return err


def stream(gcode: str, plate: float = 0.0, max_ticks: int = 200000) -> Run:
    """Skicka G-koden till låtsas-CNC:n en rad i taget och vänta på svar.
    Pauser (M0) fortsätts direkt (~), som när operatören trycker Start."""
    sim = _Recorder()
    sim.plate = plate
    # Som operatören: X0 Y0 i materialets hörn och Z0 på ovansidan (låtsasytan)
    from cnccam.grblsim import surface_z
    x0, y0 = -200.0, -120.0
    sim.wco = [x0, y0, surface_z(x0, y0)]
    sim.mpos = [x0, y0, sim.wco[2] + 10.0]
    sim.out.clear()
    run = Run()
    for n, raw in enumerate(gcode.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        sim.receive((line + "\n").encode("ascii", "replace"))
        reply = None
        for _ in range(max_ticks):
            sim.tick(1.0)
            if sim.hold:
                run.pauses += 1
                sim.receive(b"~")
            while sim.out:
                r = sim.out.popleft().strip()
                if r.startswith("ALARM"):
                    run.alarms.append(f"rad {n}: {r}  {line}")
                if r == "ok" or r.startswith("error"):
                    reply = r
            if reply is not None:
                break
        if reply is None:
            run.errors.append(f"rad {n}: inget svar  {line}")
        elif reply != "ok":
            run.errors.append(f"rad {n}: {reply}  {line}")
    # Kör klart och gör om kön till rörelser (bågar redan uppdelade av "GRBL")
    for _ in range(max_ticks):
        if not sim.queue and sim.cur is None:
            break
        sim.tick(10.0)
        if sim.hold:
            sim.receive(b"~")
    start = None
    for pts, rapid, wco in sim.trace:
        for p in pts:
            q = tuple(a - b for a, b in zip(p, wco))
            if start is not None:
                run.moves.append((*start, *q, rapid))
            start = q
    return run
