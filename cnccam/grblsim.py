"""Låtsas-CNC: ett litet program som beter sig som en GRBL 1.1-maskin.

Starta med::

    python -m cnccam.grblsim            # fönster
    python -m cnccam.grblsim --nogui    # bara text i terminalen

Programmet lyssnar på TCP-port 23000. I POcam väljer du porten
``socket://localhost:23000`` under Skicka > Anslut. Allt som kommer in loggas
(på skärmen och i filen ``cnc_logg.txt``), och "maskinen" rör sig i den fart
G-koden säger (eller fortare med hastighetsväljaren).

Den gör det GRBL gör, så långt det behövs för att testa en sändare:
* 128 teckens mottagarbuffert (varnar om sändaren skickar för mycket),
  högst 79 tecken per rad (annars error:11), bågar delade som med $12=0.002,
  planeringskö på 15 rörelser och "ok"/"error:N" som GRBL.
* Realtidskommandon ``?`` ``!`` ``~`` Ctrl-X och jogg-avbrott.
* $$ (med inställningarna från en LUNYEE 3018 Pro Ultra), $X, $H, $J=, $G, $#, $I.
* G0 G1 G2 G3 G4 G10 L20 G38.2 G90 G91 G17 G21 G54 G94 M0 M2 M3 M5 M30 S F.
  M6 och andra okända koder ger error:20 som på riktigt.
* Sonden (G38.2) får kontakt mot en låtsasyta som lutar lite, så att en
  höjdkarta får något att mäta.
"""
from __future__ import annotations

import math
import re
import socket
import threading
import time
from collections import deque
from pathlib import Path

PORT = 23000
RX_SIZE = 128
LINE_MAX = 80                 # GRBL:s radbuffert (LINE_BUFFER_SIZE)
ARC_TOL = 0.002               # $12: bågar delas i raka bitar med högst så här stort fel
PLANNER = 15

SETTINGS = """$0=10
$1=25
$2=0
$3=6
$4=0
$5=0
$6=0
$10=1
$11=0.010
$12=0.002
$13=0
$20=0
$21=1
$22=0
$23=3
$24=25.000
$25=500.000
$26=250
$27=2.000
$30=12000
$31=0
$32=0
$100=800.000
$101=800.000
$102=800.000
$110=5000.000
$111=2000.000
$112=300.000
$120=200.000
$121=200.000
$122=50.000
$130=300.000
$131=180.000
$132=80.000"""

WORD_RE = re.compile(r"([A-Z])(-?\d*\.?\d+)")


def surface_z(x: float, y: float) -> float:
    """Låtsasytan som sonden känner (maskinkoordinater): lite lutning och en buckla."""
    return -30.0 + 0.004 * x - 0.003 * y + 0.08 * math.sin(x / 25.0) * math.cos(y / 30.0)


class GrblSim:
    """Själva maskinen. Oberoende av hur bytes kommer in (TCP eller test)."""

    def __init__(self, log=print, speed: float = 1.0):
        self.log = log
        self.speed = speed
        self.out = deque()                  # rader att skicka till datorn
        self.lock = threading.RLock()
        self.rx = bytearray()
        self.queue: deque = deque()         # planerade rörelser
        self.plate = 0.0                    # touch plate under fräsen (mm), 0 = ingen
        self.reset(first=True)

    # ------------------------------------------------------------ tillstånd
    def reset(self, first=False):
        with self.lock:
            moving = not first and (self.state in ("Run", "Jog") or self.queue)
            self.rx.clear()
            self.queue.clear()
            self.mpos = [0.0, 0.0, 0.0] if first else self.mpos
            self.wco = [0.0, 0.0, 0.0] if first else self.wco
            self.absolute = True
            self.motion = 0
            self.feed = 0.0
            self.feed_set = 0.0
            self.spindle = 0.0
            self.spindle_on = False
            self.hold = False
            self.ov = [100, 100, 100]       # matning, snabbrörelse, spindel (%)
            self.cur = None                 # pågående rörelse
            self.state = "Alarm" if moving else "Idle"
            self.lines_in = 0
            self.overflow = False
            self.send("")
            self.send("Grbl 1.1h ['$' for help]")
            if moving:
                self.send("ALARM:3")
                self.log("!! Återställd under rörelse -> ALARM:3 (lås upp med $X)")

    def send(self, line: str):
        self.out.append(line + "\r\n")

    def wpos(self):
        return [a - b for a, b in zip(self.mpos, self.wco)]

    def status_line(self) -> str:
        m = self.mpos
        st = "Hold:0" if self.hold else self.state
        return (f"<{st}|MPos:{m[0]:.3f},{m[1]:.3f},{m[2]:.3f}|Bf:{PLANNER - len(self.queue)},"
                f"{RX_SIZE - len(self.rx)}|FS:{self.feed:.0f},"
                f"{self.spindle * self.ov[2] / 100 if self.spindle_on else 0:.0f}"
                f"|WCO:{self.wco[0]:.3f},{self.wco[1]:.3f},{self.wco[2]:.3f}"
                f"|Ov:{self.ov[0]},{self.ov[1]},{self.ov[2]}>")

    # ------------------------------------------------------------ in
    def receive(self, data: bytes):
        with self.lock:
            for ch in data:
                if ch == 0x3F:                       # ?
                    self.send(self.status_line())
                elif ch == 0x21:                     # !
                    if self.state in ("Run", "Jog") or self.queue:
                        self.hold = True
                        self.log("|| Paus (feed hold)")
                elif ch == 0x7E:                     # ~
                    if self.hold:
                        self.hold = False
                        self.log("|> Fortsätter")
                elif ch == 0x18:                     # Ctrl-X
                    self.log("!! Mjuk återställning (nödstopp)")
                    self.reset()
                elif ch == 0x85:                     # jogg-avbrott
                    if self.state == "Jog":
                        self.queue.clear()
                        self.cur = None
                        self.state = "Idle"
                elif 0x90 <= ch <= 0x9D:             # overrides (GRBL 1.1)
                    self._override(ch)
                elif ch >= 0x80:
                    pass
                else:
                    self.rx.append(ch)
                    if len(self.rx) > RX_SIZE and not self.overflow:
                        self.overflow = True
                        self.log(f"!! BUFFERTEN SVÄMMADE ÖVER ({len(self.rx)} tecken > {RX_SIZE}). "
                                 "Sändaren skickar för mycket på en gång.")

    def _override(self, ch: int):
        ov = self.ov
        if ch == 0x90:
            ov[0] = 100
        elif ch in (0x91, 0x92, 0x93, 0x94):
            ov[0] = max(10, min(200, ov[0] + {0x91: 10, 0x92: -10, 0x93: 1, 0x94: -1}[ch]))
        elif ch in (0x95, 0x96, 0x97):
            ov[1] = {0x95: 100, 0x96: 50, 0x97: 25}[ch]
        elif ch == 0x99:
            ov[2] = 100
        elif ch in (0x9A, 0x9B, 0x9C, 0x9D):
            ov[2] = max(10, min(200, ov[2] + {0x9A: 10, 0x9B: -10, 0x9C: 1, 0x9D: -1}[ch]))

    # ------------------------------------------------------------ klocka
    def tick(self, dt: float):
        """Kör maskinen dt sekunder: läs rader in i planeraren och flytta verktyget."""
        with self.lock:
            # Parsern tar nya rader när det finns plats i planeraren
            while b"\n" in self.rx and len(self.queue) < PLANNER and not self._blocking():
                i = self.rx.index(b"\n")
                raw = bytes(self.rx[:i]).decode("ascii", "replace").strip()
                del self.rx[:i + 1]
                if raw:
                    self._line(raw)
            if self.hold:
                return
            t = dt * self.speed
            while t > 0:
                if self.cur is None:
                    if not self.queue:
                        if self.state in ("Run", "Jog"):
                            self.state = "Idle"
                        return
                    self.cur = self.queue.popleft()
                    if self.cur[0] == "pause":
                        self.cur = None
                        self.hold = True
                        self.log("|| M0: pausar, väntar på Fortsätt (~)")
                        return
                    if self.cur[0] == "dwell":
                        self.cur = ["dwell", self.cur[1]]
                kind = self.cur[0]
                if kind == "dwell":
                    used = min(t, self.cur[1])
                    self.cur[1] -= used
                    t -= used
                    if self.cur[1] <= 1e-9:
                        self.cur = None
                    continue
                if kind == "probe":
                    self._do_probe(self.cur)
                    self.cur = None
                    continue
                # Rörelse längs punktlista
                _, pts, feed = self.cur
                feed = feed * (self.ov[1] if feed >= 5000.0 else self.ov[0]) / 100.0
                self.feed = feed
                step = feed / 60.0 * t
                while pts and step > 0:
                    tx, ty, tz = pts[0]
                    d = math.dist(self.mpos, (tx, ty, tz))
                    if d <= step:
                        self.mpos = [tx, ty, tz]
                        step -= d
                        pts.pop(0)
                    else:
                        f = step / d
                        self.mpos = [a + (b - a) * f for a, b in zip(self.mpos, (tx, ty, tz))]
                        step = 0
                t = step * 60.0 / feed if feed > 0 else 0
                if not pts:
                    self.cur = None
                    if not self.queue:
                        self.feed = 0.0
                else:
                    t = 0

    def _blocking(self) -> bool:
        # G38.2 och G10 väntar tills rörelserna före är klara
        return bool(self.queue and self.queue[-1][0] in ("probe", "sync"))

    # ------------------------------------------------------------ G-kod
    def _line(self, raw: str):
        self.lines_in += 1
        self.log(f"{self.lines_in:6d}  {raw}")
        line = re.sub(r"\([^)]*\)", "", raw).split(";")[0].upper().replace(" ", "")
        if not line:
            self.send("ok")
            return
        if line.startswith("$"):
            self._dollar(line)
            return
        if len(line) >= LINE_MAX:
            # GRBL räknar utan mellanslag och kommentarer; längre rader körs inte
            self.send("error:11")
            self.log("   -> error:11 (för lång rad)")
            return
        if self.state == "Alarm":
            self.send("error:9")
            self.log("   -> error:9 (låst av larm, skicka $X)")
            return
        err = self._gcode(line)
        if err == -1:
            return                          # G38.2: ok skickas när mätningen är klar
        if err:
            self.send(f"error:{err}")
            self.log(f"   -> error:{err}")
        else:
            self.send("ok")

    def _dollar(self, line: str):
        if line == "$$":
            for s in SETTINGS.splitlines():
                self.send(s)
        elif line == "$X":
            self.state = "Idle"
            self.send("[MSG:Caution: Unlocked]")
        elif line == "$H":
            self.send("error:5")
            return
        elif line == "$I":
            self.send("[VER:1.1h.20190825:POcam låtsas-CNC]")
            self.send("[OPT:V,15,128]")
        elif line == "$G":
            g = "G90" if self.absolute else "G91"
            self.send(f"[GC:G{self.motion} G54 G17 G21 {g} G94 M{3 if self.spindle_on else 5} M9 T0 "
                      f"F{self.feed:.0f} S{self.spindle:.0f}]")
        elif line == "$#":
            w = self.wco
            self.send(f"[G54:{w[0]:.3f},{w[1]:.3f},{w[2]:.3f}]")
            self.send("[TLO:0.000]")
            self.send("[PRB:0.000,0.000,0.000:0]")
        elif line.startswith("$J="):
            if self.state not in ("Idle", "Jog"):
                self.send("error:8")
                return
            body = line[3:]
            words = dict(WORD_RE.findall(body))
            rel = "G91" in body
            if "F" not in words:
                self.send("error:22")
                return
            target = list(self.mpos)
            for i, a in enumerate("XYZ"):
                if a in words:
                    v = float(words[a])
                    target[i] = (target[i] + v) if rel else (v + self.wco[i])
            self.queue.append(("move", [tuple(target)], float(words["F"])))
            self.state = "Jog"
        elif re.match(r"^\$\d+=", line):
            pass        # inställningar sparas inte
        else:
            self.send("error:3")
            return
        self.send("ok")

    def _target(self, words, base):
        t = list(base)
        for i, a in enumerate("XYZ"):
            if a in words:
                v = words[a]
                t[i] = (t[i] + v) if not self.absolute else (v + self.wco[i])
        return t

    def _gcode(self, line: str) -> int:
        words = WORD_RE.findall(line)
        if not words and line:
            return 36
        gs = [float(v) for k, v in words if k == "G"]
        ms = [float(v) for k, v in words if k == "M"]
        vals = {k: float(v) for k, v in words if k not in "GM"}
        # Samma koder som GRBL 1.1 känner till (allt annat ger error:20)
        for g in gs:
            if g not in (0, 1, 2, 3, 4, 10, 17, 18, 19, 20, 21, 28, 28.1, 30, 30.1, 38.2,
                         38.3, 38.4, 38.5, 40, 43.1, 49, 53, 54, 55, 56, 57, 58, 59, 61,
                         80, 90, 91, 91.1, 92, 92.1, 93, 94):
                return 20
        for m in ms:
            if m not in (0, 1, 2, 3, 4, 5, 8, 9, 30, 56):
                return 20
        if 28 in gs or 30 in gs:
            return 0                # hemläge: simuleras inte (rörelsen hoppas över)
        if "F" in vals:
            self.feed_set = vals["F"]
        if "S" in vals:
            self.spindle = vals["S"]
        for g in gs:
            if g == 90:
                self.absolute = True
            elif g == 91:
                self.absolute = False
        base = self.queue[-1][1][-1] if self.queue and self.queue[-1][0] == "move" else \
            (self.cur[1][-1] if self.cur and self.cur[0] == "move" and self.cur[1] else self.mpos)
        if 10 in gs:
            if vals.get("L") != 20:
                return 3
            self._sync()
            for i, a in enumerate("XYZ"):
                if a in vals:
                    self.wco[i] = self.mpos[i] - vals[a]
            return 0
        if 4 in gs:
            self.queue.append(("dwell", vals.get("P", 0.0)))
            self.state = "Run"
            return 0
        if 38.2 in gs:
            if "F" not in vals and not getattr(self, "feed_set", 0):
                return 22
            tgt = self._target(vals, base)
            self.queue.append(("probe", tgt, vals.get("F", getattr(self, "feed_set", 100))))
            self.state = "Run"
            return -1
        motion = next((int(g) for g in gs if g in (0, 1, 2, 3)), None)
        if motion is not None:
            self.motion = motion
        for m in ms:
            if m in (3, 4):
                self.spindle_on = True
                self.log(f"   spindel PÅ S{self.spindle:.0f}")
            elif m == 5:
                self.spindle_on = False
            elif m in (0, 1):
                self.queue.append(("pause",))
            elif m in (2, 30):
                self.spindle_on = False
                self.log("   programslut")
        if any(a in vals for a in "XYZ"):
            tgt = self._target(vals, base)
            if self.motion == 0:
                feed = 5000.0
            else:
                feed = getattr(self, "feed_set", 0)
                if not feed:
                    return 22
            pts = [tuple(tgt)]
            if self.motion in (2, 3):
                pts = self._arc(base, tgt, vals, self.motion == 3)
                if pts is None:
                    return 33
            self.queue.append(("move", pts, feed))
            self.state = "Run"
        return 0

    def _arc(self, a, b, vals, ccw):
        if "R" in vals:
            from .gcodeimport import _r_center
            c = _r_center(a[0], a[1], b[0], b[1], vals["R"], not ccw)
            if c is None:
                return None
            cx, cy = c
        else:
            cx, cy = a[0] + vals.get("I", 0.0), a[1] + vals.get("J", 0.0)
        r0 = math.hypot(a[0] - cx, a[1] - cy)
        r1 = math.hypot(b[0] - cx, b[1] - cy)
        if abs(r0 - r1) > 0.005 and abs(r0 - r1) > 0.001 * r0:
            return None
        a0 = math.atan2(a[1] - cy, a[0] - cx)
        a1 = math.atan2(b[1] - cy, b[0] - cx)
        da = a1 - a0
        if ccw and da <= 0:
            da += 2 * math.pi
        if not ccw and da >= 0:
            da -= 2 * math.pi
        # Som GRBL ($12): bitarna så korta att felet mot bågen är högst ARC_TOL
        seg = 2 * math.acos(max(-1.0, 1 - ARC_TOL / r0)) if r0 > ARC_TOL else math.pi
        n = max(2, int(math.ceil(abs(da) / max(seg, 1e-6))))
        return [(cx + r0 * math.cos(a0 + da * k / n), cy + r0 * math.sin(a0 + da * k / n),
                 a[2] + (b[2] - a[2]) * k / n) for k in range(1, n + 1)]

    def _sync(self):
        """Kör klart allt i kön direkt (förenkling: G10 väntar in rörelserna)."""
        guard = 0
        while (self.queue or self.cur) and guard < 100000:
            self.tick(10.0)
            guard += 1
            if self.hold:
                break

    def _do_probe(self, p):
        _, tgt, feed = p
        x, y = self.mpos[0], self.mpos[1]
        z_hit = surface_z(x, y) + self.plate
        if self.mpos[2] <= z_hit:
            self.log("!! Sonden hade redan kontakt -> ALARM:4")
            self.send("ALARM:4")
            self.state = "Alarm"
            self.queue.clear()
            return
        if tgt[2] > z_hit:
            self.mpos = list(tgt)
            self.send(f"[PRB:{x:.3f},{y:.3f},{tgt[2]:.3f}:0]")
            self.send("ALARM:5")
            self.log("!! Sonden fick ingen kontakt -> ALARM:5")
            self.state = "Alarm"
            self.queue.clear()
            return
        self.mpos = [x, y, z_hit]
        self.send(f"[PRB:{x:.3f},{y:.3f},{z_hit:.3f}:1]")
        self.send("ok")
        self.log(f"   sond: kontakt vid Z{z_hit:.3f} (maskin)")


# ---------------------------------------------------------------- TCP-server

class Server:
    def __init__(self, sim: GrblSim, port: int = PORT, log=print):
        self.sim = sim
        self.port = port
        self.log = log
        self.client = None
        self.running = True

    def start(self):
        threading.Thread(target=self._serve, daemon=True).start()
        threading.Thread(target=self._clock, daemon=True).start()

    def _clock(self):
        last = time.time()
        while self.running:
            time.sleep(0.01)
            now = time.time()
            self.sim.tick(now - last)
            last = now
            c = self.client
            if c is not None:
                data = b""
                with self.sim.lock:
                    while self.sim.out:
                        data += self.sim.out.popleft().encode("utf-8")
                if data:
                    try:
                        c.sendall(data)
                    except OSError:
                        pass
            else:
                with self.sim.lock:
                    self.sim.out.clear()

    def _serve(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", self.port))
        srv.listen(1)
        self.log(f"Låtsas-CNC lyssnar på socket://localhost:{self.port}")
        while self.running:
            conn, addr = srv.accept()
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.log(f"== Ansluten från {addr[0]}:{addr[1]}")
            with self.sim.lock:
                self.sim.send("")
                self.sim.send("Grbl 1.1h ['$' for help]")
            self.client = conn
            try:
                while True:
                    data = conn.recv(4096)
                    if not data:
                        break
                    self.sim.receive(data)
            except OSError:
                pass
            self.client = None
            conn.close()
            self.log("== Frånkopplad")


# ---------------------------------------------------------------- program

def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Låtsas-CNC (GRBL 1.1) för att testa sändning")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--nogui", action="store_true", help="bara text, inget fönster")
    ap.add_argument("--speed", type=float, default=1.0, help="snabbare än verkligheten, t.ex. 10")
    ap.add_argument("--log", default="cnc_logg.txt", help="loggfil")
    a = ap.parse_args(argv)
    logf = open(a.log, "a", encoding="utf-8")

    def filelog(text):
        stamp = time.strftime("%H:%M:%S")
        logf.write(f"{stamp} {text}\n")
        logf.flush()

    if a.nogui:
        def log(text):
            print(text, flush=True)
            filelog(text)
        sim = GrblSim(log, a.speed)
        Server(sim, a.port, log).start()
        print("Tryck Ctrl+C för att avsluta.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return
    from .gui.simwindow import run_window
    run_window(a.port, a.speed, filelog, Path(a.log).resolve())


if __name__ == "__main__":
    main()
