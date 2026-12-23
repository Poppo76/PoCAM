"""Skicka G-kod direkt till GRBL 1.1 via USB (serieport).

Sändaren körs i en egen tråd och pratar med GRBL så här:

* **Teckenräkning**: GRBL har en mottagarbuffert på 128 tecken. Vi håller
  reda på hur många tecken som skickats men inte kvitterats ("ok"/"error"),
  och skickar nästa rad bara om den får plats. Det ger jämn fart utan att
  bufferten svämmar över (samma metod som GRBL:s egen stream.py).
* **Realtidskommandon** (skickas direkt, räknas inte): ``?`` status,
  ``!`` paus (feed hold), ``~`` fortsätt, Ctrl-X (0x18) mjuk återställning =
  nödstopp, 0x85 avbryt joggning.
* **Status** frågas efter fem gånger per sekund: läge (Idle, Run, Hold,
  Alarm …), position och om sonden har kontakt.
* **Fel**: vid ``error:N`` pausas maskinen och sändningen, så att man kan
  välja att fortsätta eller stoppa. Vid ``ALARM`` stoppas sändningen.
* **Tappad USB**: läs- eller skrivfel gör att anslutningen markeras som bruten
  och sändningen stoppas. GRBL kör då klart det som redan låg i dess buffert
  och stannar.

GUI:t läser händelser från ``events`` (en kö) med en timer, så att inget
Qt-anrop görs från tråden.
"""
from __future__ import annotations

import queue
import re
import threading
import time
from dataclasses import dataclass

RX_BUFFER = 127          # GRBL:s buffert är 128 tecken, en marginal
STATUS_INTERVAL = 0.2    # sekunder mellan statusfrågor

RT_STATUS = b"?"
RT_HOLD = b"!"
RT_RESUME = b"~"
RT_RESET = b"\x18"
RT_JOG_CANCEL = b"\x85"
# Overrides i GRBL 1.1: ändra matning, snabbrörelser och varvtal medan jobbet körs
RT_FEED = {0: b"\x90", 10: b"\x91", -10: b"\x92", 1: b"\x93", -1: b"\x94"}
RT_RAPID = {100: b"\x95", 50: b"\x96", 25: b"\x97"}
RT_SPINDLE = {0: b"\x99", 10: b"\x9a", -10: b"\x9b", 1: b"\x9c", -1: b"\x9d"}

ERRORS = {
    1: "G-kodord saknar värde", 2: "Felaktigt talformat", 3: "Okänt $-kommando",
    5: "Hemkörning är inte påslagen ($22)", 8: "Kommandot kräver läge Idle",
    9: "G-kod är låst under larm eller joggning. Tryck Lås upp", 15: "Joggning utanför arbetsområdet",
    16: "Felaktigt joggkommando", 20: "Okänd eller ej stödd G-kod (t.ex. M6)",
    22: "Matning (F) saknas", 33: "Båge går inte ihop (fel radie)", 36: "Okänt ord i G-koden",
}
ALARMS = {
    1: "Gränsbrytare utlöst (hard limit). Kontrollera maskinen, sedan Lås upp eller Hemkör",
    2: "Rörelse utanför arbetsområdet (soft limit)",
    3: "Återställd under rörelse. Positionen kan vara fel, hemkör eller nollställ igen",
    4: "Sonden hade redan kontakt innan mätningen började",
    5: "Sonden fick ingen kontakt. Kontrollera klämman och kabeln",
    8: "Hemkörningen hittade inte brytaren",
    9: "Hemkörningen hittade inte brytaren",
}

STATUS_RE = re.compile(r"^<([^|>]+)\|(.*)>$")


def clean_line(line: str) -> str:
    """Ta bort kommentarer och mellanslag (sparar plats i GRBL:s buffert)."""
    line = re.sub(r"\([^)]*\)", "", line)
    line = line.split(";", 1)[0]
    return line.strip().upper().replace(" ", "")


def comment_of(line: str) -> str:
    m = re.findall(r"\(([^)]*)\)", line)
    return " ".join(x.strip() for x in m)


@dataclass
class Program:
    """G-kod förberedd för sändning: rena rader och vad som ska visas vid M0."""
    lines: list[str]
    source_index: list[int]
    pause_text: dict[int, str]
    name: str = ""

    @staticmethod
    def from_text(text: str, name: str = "") -> "Program":
        lines, idx, pause = [], [], {}
        notes: list[str] = []          # kommentarer sedan förra kodraden
        for i, raw in enumerate(text.splitlines()):
            c = comment_of(raw)
            ln = clean_line(raw)
            if not ln or ln.startswith("%"):     # % (början/slut på filen) förstår inte GRBL
                if c:
                    notes.append(c)
                continue
            if re.search(r"M0*0(?!\d)", ln):
                # M0: visa kommentarerna före pausen som instruktion
                pause[len(lines)] = " ".join(notes) or "Programmet pausar. Tryck Fortsätt."
            lines.append(ln)
            idx.append(i)
            notes = [c] if c else []
        return Program(lines, idx, pause, name)


@dataclass
class Status:
    state: str = "Frånkopplad"
    mpos: tuple[float, float, float] = (0.0, 0.0, 0.0)
    wpos: tuple[float, float, float] = (0.0, 0.0, 0.0)
    wco: tuple[float, float, float] = (0.0, 0.0, 0.0)
    feed: float = 0.0
    spindle: float = 0.0
    probe: bool = False          # sonden har kontakt (Pn:P)
    pins: str = ""
    ov: tuple[int, int, int] = (100, 100, 100)   # matning, snabbrörelse, spindel (%)


@dataclass
class Event:
    kind: str                    # "log", "status", "error", "alarm", "pause", "done", "disconnected", "probe", "connected"
    text: str = ""
    data: object = None


class GrblSender:
    """Anslutning till GRBL. ``port`` kan vara ett portnamn eller ett eget objekt
    med read/write/close (används i testerna)."""

    def __init__(self):
        self.ser = None
        self.events: "queue.Queue[Event]" = queue.Queue()
        self.status = Status()
        self._lock = threading.Lock()
        self._sent: list[int] = []         # längder på okvitterade rader
        self._sent_lines: list[int] = []   # programrad för varje okvitterad rad (-1 = manuell)
        self._manual: list[str] = []       # manuella kommandon som väntar
        self.program: Program | None = None
        self.next_line = 0
        self.acked = 0
        self.streaming = False
        self.paused = False                # sändningen stoppad (fel eller användaren)
        self.probes: list[tuple[float, float, float, bool]] = []
        self._thread = None
        self._stop = threading.Event()
        self._last_status = 0.0
        self.connected = False
        self.version = ""
        self.settings: dict[int, float] = {}   # GRBL:s $-inställningar (efter request_settings)
        self.need_reset = False            # larm 1/2: GRBL kräver återställning före $X
        self.last_alarm = 0
        self._unlock_after_reset = False
        self._quiet_pending = False        # nästa "$$" frågas tyst (loggas inte)
        self._quiet = False

    # ------------------------------------------------------------ anslutning
    @staticmethod
    def list_ports() -> list[tuple[str, str]]:
        try:
            from serial.tools import list_ports
        except ImportError:
            return []
        out = []
        for p in list_ports.comports():
            out.append((p.device, f"{p.device}  {p.description or ''}".strip()))
        return out

    def connect(self, port, baud: int = 115200, wait_welcome: float = 3.0):
        if isinstance(port, str):
            import serial
            self.ser = serial.serial_for_url(port, baud, timeout=0.05, write_timeout=1.0)
        else:
            self.ser = port
        self._stop.clear()
        self._reset_counters()
        # Inget från förra anslutningen får leva kvar (det kan vara en annan maskin)
        self.version = ""
        self.settings = {}
        self.need_reset = False
        self.last_alarm = 0
        self._unlock_after_reset = False
        self._quiet_pending = self._quiet = False
        self.connected = True
        self.status = Status(state="Ansluter")
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        # En Arduino startar om när porten öppnas: vänta på välkomstraden
        t0 = time.time()
        while not self.version and time.time() - t0 < wait_welcome and self.connected:
            time.sleep(0.02)
        if not self.version and self.connected:
            # Ingen välkomstrad (kortet startade inte om): väck GRBL med en ny rad
            self._write(b"\r\n")
        self.events.put(Event("connected", self.version or "GRBL"))

    def disconnect(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        try:
            if self.ser:
                self.ser.close()
        except Exception:
            pass
        self.ser = None
        self.connected = False
        self.streaming = False
        self.status = Status()

    def _reset_counters(self):
        with self._lock:
            self._sent.clear()
            self._sent_lines.clear()
            self._manual.clear()

    # ------------------------------------------------------------ kommandon
    def realtime(self, b: bytes):
        self._write(b)

    def hold(self):
        self.realtime(RT_HOLD)

    def resume(self):
        """Fortsätt efter paus, M0 eller fel."""
        self.paused = False
        self.realtime(RT_RESUME)

    def _halt_stream(self):
        """Sluta skicka programrader direkt (under låset, så att tråden inte hinner
        skicka en rad till efter återställningen)."""
        with self._lock:
            self.streaming = False
            self.paused = False
            self.program = None
            self._sent.clear()
            self._sent_lines.clear()
            self._manual.clear()

    def emergency_stop(self):
        """Nödstopp: mjuk återställning. Stoppar rörelse och spindel direkt."""
        self._halt_stream()
        self.realtime(RT_RESET)
        self.events.put(Event("log", "NÖDSTOPP: GRBL återställd. Positionen kan ha tappats, "
                                     "kontrollera nollpunkten."))

    def stop(self, wait: float = 3.0):
        """Stoppa programmet snällt: paus, vänta tills maskinen står still, sedan
        återställning. Återställning under rörelse ger larm 3 och tappad position;
        efter en färdig paus (Hold:0) behåller GRBL positionen.

        Förr väntade programmet alltid 0,3 s. Med 5000 mm/min och 200 mm/s² tar
        inbromsningen ca 0,4 s, så maskinen kunde fortfarande röra sig."""
        moving = self.status.state.startswith(("Run", "Jog", "Hold:1"))
        self._halt_stream()
        if moving:
            self.realtime(RT_HOLD)
            t0 = time.time()
            while time.time() - t0 < wait and self.connected:
                st = self.status.state
                if time.time() - t0 > 0.3 and (st.startswith("Hold:0") or st.startswith("Idle")):
                    break
                time.sleep(0.02)
        self.realtime(RT_RESET)
        self.events.put(Event("log", "Programmet stoppat."))

    def send_line(self, line: str):
        """Manuellt kommando (jogg, nollställning, $X …). Köas och skickas med teckenräkning."""
        ln = clean_line(line) if not line.startswith("$") else line.strip()
        if not ln:
            return
        with self._lock:
            self._manual.append(ln)

    def request_settings(self):
        """Fråga GRBL om inställningarna ($$) utan att fylla loggen. Svaret
        hamnar i ``settings`` (t.ex. settings[22] = 1 om hemkörning är på)."""
        with self._lock:
            self._quiet_pending = True
            self._manual.append("$$")

    def unlock(self):
        """Lås upp efter larm. Efter gränsbrytare eller soft limit (larm 1 och 2)
        tar GRBL inte emot något förrän den återställts ("Reset to continue"),
        så då återställs den först och $X skickas när den startat om."""
        if self.need_reset:
            self._halt_stream()
            self._unlock_after_reset = True
            self.realtime(RT_RESET)
        else:
            self.send_line("$X")

    def jog(self, dx=0.0, dy=0.0, dz=0.0, feed=1000.0):
        parts = "".join(f"{a}{v:.3f}" for a, v in (("X", dx), ("Y", dy), ("Z", dz)) if v)
        if parts:
            self.send_line(f"$J=G91G21{parts}F{feed:.0f}")

    def jog_cancel(self):
        self.realtime(RT_JOG_CANCEL)

    def feed_override(self, step: int):
        """Matning: +10, -10, +1 eller -1 procent, 0 = tillbaka till 100 %."""
        if step in RT_FEED:
            self.realtime(RT_FEED[step])

    def spindle_override(self, step: int):
        """Varvtal: +10, -10, +1 eller -1 procent, 0 = tillbaka till 100 %."""
        if step in RT_SPINDLE:
            self.realtime(RT_SPINDLE[step])

    def rapid_override(self, pct: int):
        """Snabbrörelser: 100, 50 eller 25 procent."""
        if pct in RT_RAPID:
            self.realtime(RT_RAPID[pct])

    def start(self, program: Program, start_line: int = 0):
        if not self.connected:
            raise RuntimeError("Inte ansluten")
        self.program = program
        self.next_line = start_line
        self.acked = start_line
        self.paused = False
        self.probes = []
        self.streaming = True

    # ------------------------------------------------------------ tråden
    def _write(self, b: bytes) -> bool:
        if self.ser is None:
            return False
        try:
            self.ser.write(b)
            return True
        except Exception as e:      # USB utdragen
            self._lost(e)
            return False

    def _lost(self, e):
        if not self.connected:
            return
        self.connected = False
        was = self.streaming
        self.streaming = False
        self.status = Status()
        line = self.acked
        self.events.put(Event("disconnected",
                              f"Anslutningen bröts ({e})." +
                              (f" Programmet var på rad {line}. GRBL kör klart det som låg i "
                               "bufferten och stannar. Spindeln kan fortsätta snurra – stäng av "
                               "den på maskinen." if was else "")))
        self._stop.set()

    def _run(self):
        buf = b""
        while not self._stop.is_set():
            try:
                data = self.ser.read(256)
            except Exception as e:
                self._lost(e)
                return
            if data:
                buf += data
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    self._handle(raw.decode("ascii", "replace").strip())
            now = time.time()
            if now - self._last_status >= STATUS_INTERVAL:
                self._last_status = now
                if not self._write(RT_STATUS):
                    return
            self._pump()
            self._check_done()
            if not data:
                time.sleep(0.005)

    def _pump(self):
        """Skicka så många rader som får plats i GRBL:s buffert."""
        while True:
            with self._lock:
                if self._manual:
                    ln, src = self._manual[0], -1
                elif self.streaming and not self.paused and self.program and \
                        self.next_line < len(self.program.lines):
                    ln, src = self.program.lines[self.next_line], self.next_line
                else:
                    return
                n = len(ln) + 1
                # En för lång rad skickas ensam när bufferten är tom (GRBL svarar
                # med fel), annars skulle sändningen stå still för alltid
                if sum(self._sent) + n > RX_BUFFER and self._sent:
                    return
                if src < 0:
                    self._manual.pop(0)
                    if ln == "$$" and self._quiet_pending:
                        self._quiet_pending = False
                        self._quiet = True
                        src = -3
                else:
                    self.next_line += 1
                self._sent.append(n)
                self._sent_lines.append(src)
                # Skriv under låset: ett nödstopp kan då inte hamna mellan att
                # raden valts och att den skickas
                ok = self._write((ln + "\n").encode("ascii", "replace"))
            if not ok:
                return

    def _check_done(self):
        """Programmet är klart när alla rader är skickade och besvarade (ok eller
        error) och sändningen inte är pausad. Förr räknades bara "ok" på sista
        raden, så efter ett fel där blev programmet aldrig klart."""
        with self._lock:
            p = self.program
            if not self.streaming or self.paused or p is None or \
                    self.next_line < len(p.lines) or any(s >= 0 for s in self._sent_lines):
                return
            self.streaming = False
            self.acked = len(p.lines)
        self.events.put(Event("done", p.name, list(self.probes)))

    def _ack(self) -> int:
        with self._lock:
            if not self._sent:
                return -2
            self._sent.pop(0)
            return self._sent_lines.pop(0)

    def _handle(self, line: str):
        if not line:
            return
        if line.startswith("<"):
            self._parse_status(line)
            return
        if line == "ok":
            src = self._ack()
            if src == -3:
                self._quiet = False
            if src >= 0:
                self.acked = src + 1
                if self.program and src in self.program.pause_text:
                    self.events.put(Event("pause", self.program.pause_text[src]))
                self._check_done()
            return
        if line.startswith("error"):
            src = self._ack()
            if src == -3:
                self._quiet = False
            try:
                code = int(line.split(":")[1])
            except (IndexError, ValueError):
                code = 0
            text = ERRORS.get(code, "")
            where = ""
            if src >= 0 and self.program:
                where = f" på rad {self.program.source_index[src] + 1} ({self.program.lines[src]})"
                # Pausa maskinen och sändningen: användaren väljer fortsätt eller stopp
                self.paused = True
                self.realtime(RT_HOLD)
            self.events.put(Event("error", f"{line}{where}: {text}".rstrip(": "), src))
            return
        if line.startswith("ALARM"):
            try:
                code = int(line.split(":")[1])
            except (IndexError, ValueError):
                code = 0
            was = self.streaming
            self.streaming = False
            self.paused = False
            self.last_alarm = code
            if code in (1, 2):
                self.need_reset = True
            self._reset_counters()
            self.events.put(Event("alarm", f"{line}: {ALARMS.get(code, 'Larm')}"
                                  + (" – programmet stoppades." if was else ""), code))
            return
        if line.startswith("[PRB:"):
            m = re.match(r"\[PRB:(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)(?:,[^:]*)?:([01])\]", line)
            if m:
                p = (float(m.group(1)), float(m.group(2)), float(m.group(3)), m.group(4) == "1")
                self.probes.append(p)
                self.events.put(Event("probe", line, p))
            return
        if line.startswith("Grbl") or line.startswith("GrblHAL"):
            self.version = line
            self.need_reset = False
            self._quiet = False
            with self._lock:
                was = self.streaming
                self.streaming = False
                self.paused = False
            self._reset_counters()
            self.events.put(Event("log", line))
            if was:
                # GRBL startade om av sig själv mitt i programmet. Förr skickades
                # resten av raderna till en maskin som tappat nollpunkt och spindel.
                self.events.put(Event("alarm", "GRBL startade om mitt i programmet "
                                      "(strömavbrott, störning eller återställning). Programmet "
                                      "stoppades. Positionen kan vara fel: nollställ X, Y och Z "
                                      "igen innan du fortsätter.", "restart"))
            if self._unlock_after_reset:
                self._unlock_after_reset = False
                self.send_line("$X")
            return
        if "Reset to continue" in line:
            self.need_reset = True
        m = re.match(r"^\$(\d+)=(-?[\d.]+)", line)
        if m:
            self.settings[int(m.group(1))] = float(m.group(2))
            if self._quiet:
                return
        self.events.put(Event("log", line))

    def _parse_status(self, line: str):
        m = STATUS_RE.match(line)
        if not m:
            return
        st = self.status
        st.state = m.group(1)
        st.probe = False
        st.pins = ""
        mpos = wpos = None
        for part in m.group(2).split("|"):
            if ":" not in part:
                continue
            k, v = part.split(":", 1)
            try:
                nums = tuple(float(x) for x in v.split(",")) if k in ("MPos", "WPos", "WCO", "FS", "F") else None
            except ValueError:
                nums = None
            if k == "MPos" and nums:
                mpos = nums[:3]
            elif k == "WPos" and nums:
                wpos = nums[:3]
            elif k == "WCO" and nums:
                st.wco = nums[:3]
            elif k == "FS" and nums:
                st.feed, st.spindle = nums[0], nums[1] if len(nums) > 1 else 0.0
            elif k == "F" and nums:
                st.feed = nums[0]
            elif k == "Ov":
                try:
                    o = tuple(int(float(x)) for x in v.split(","))
                    if len(o) == 3:
                        st.ov = o
                except ValueError:
                    pass
            elif k == "Pn":
                st.pins = v
                st.probe = "P" in v
        if mpos is not None:
            st.mpos = mpos
            st.wpos = tuple(a - b for a, b in zip(mpos, st.wco))
        elif wpos is not None:
            st.wpos = wpos
            st.mpos = tuple(a + b for a, b in zip(wpos, st.wco))
        self.events.put(Event("status", st.state, st))


# ---------------------------------------------------------------- färdiga kommandon

def zero_commands(axes: str) -> list[str]:
    """Nollställ valda axlar på nuvarande position (arbetskoordinater G54)."""
    return ["G10L20P1" + "".join(f"{a}0" for a in axes.upper())]


def touch_plate_commands(project, plate: float | None = None) -> list[str]:
    """Mät Z med touch plate och nollställ så att Z = 0 är materialets ovansida
    (eller undersidan om nollpunkten är vald där)."""
    m = project.machine
    plate = m.probe_plate if plate is None else plate
    _, _, oz = project.stock.origin()
    top = -oz
    f = lambda v: f"{v:.3f}".rstrip("0").rstrip(".")
    return [*m.probe_lines(compact=True),
            f"G10L20P1Z{f(top + plate)}",
            "G91G0Z5",
            "G90"]


def _f(v: float) -> str:
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def edge_zero_command(axis: str, side: str, stock, tool_d: float, paper: float = 0.0) -> str:
    """Fräsen nuddar en kant av materialet (utifrån). Sätt X eller Y så att
    nollpunkten hamnar rätt, med fräsens radie och pappret inräknade.

    ``side`` är "low" (vänster kant för X, främre/nedre kant för Y) eller "high"
    (höger respektive bakre/övre kant).
    """
    axis = axis.upper()
    ox, oy, _ = stock.origin()
    size, o = (stock.width, ox) if axis == "X" else (stock.height, oy)
    off = tool_d / 2 + paper
    edge = -off if side == "low" else size + off      # fräsens mitt i materialets koordinater
    return f"G10L20P1{axis}{_f(edge - o)}"


def center_zero_command(axis: str, m_low: float, m_high: float, m_now: float, stock) -> str:
    """Mitten mellan två uppmätta kanter (maskinkoordinater). Fräsradie och
    papper tar ut varandra. Sätt axeln så att mitten blir materialets mitt."""
    axis = axis.upper()
    ox, oy, _ = stock.origin()
    size, o = (stock.width, ox) if axis == "X" else (stock.height, oy)
    mid = (m_low + m_high) / 2
    return f"G10L20P1{axis}{_f(m_now - mid + size / 2 - o)}"


def move_description(wpos) -> str:
    """Hur långt och åt vilket håll fräsen åker till X0 Y0 (för en kontrollfråga)."""
    x, y = wpos[0], wpos[1]
    parts = []
    if abs(x) >= 0.05:
        parts.append(f"{abs(x):.1f} mm åt {'vänster (X−)' if x > 0 else 'höger (X+)'}")
    if abs(y) >= 0.05:
        parts.append(f"{abs(y):.1f} mm {'framåt, mot dig (Y−)' if y > 0 else 'bakåt, från dig (Y+)'}")
    return " och ".join(parts) if parts else "ingenstans (den står redan på X0 Y0)"


def homing_info(settings: dict) -> tuple[bool | None, str]:
    """(påslagen, förklaring) för hemkörning utifrån GRBL:s $22 och $23.
    påslagen är None om inställningarna inte är kända."""
    if 22 not in settings:
        return None, ""
    if not int(settings[22]) & 1:
        return False, (
            "Hemkörning är avstängd i maskinen ($22=0), så Hemkör gör ingenting (GRBL svarar "
            "error:5).\n\nUtan hemkörning vet maskinen inte var den står: maskinkoordinaterna "
            "börjar på 0 där fräsen stod när maskinen slogs på. Gränsbrytarna fungerar ändå "
            "som skydd (larm 1 om fräsen kör in i en).\n\nDu behöver inte hemköra. Jogga till "
            "materialet och nolla X, Y och Z där, som vanligt.")
    d = int(settings.get(23, 0))
    dirs = ", ".join(f"{a} mot {'minus' if d & (1 << i) else 'plus'}" for i, a in enumerate("XYZ"))
    return True, (
        f"Fräsen kör först upp i Z och sedan mot gränsbrytarna ({dirs}, enligt $23), nuddar dem "
        "och backar lite. Det är meningen att den ska nudda brytarna.\n\nKör den åt fel håll: "
        "tryck NÖDSTOPP och ändra $23. Nollpunkten (X, Y, Z) behöver sättas om efteråt om du "
        "inte använder fasta koordinater.")


class ZeroGuard:
    """Håller reda på var X/Y senast sattes. Om fräsen inte flyttats sedan dess
    kan den inte samtidigt nudda en annan kant (eller stå på nollpunkten), så
    då är det ett feltryck och ska inte flytta nollpunkten igen."""

    TOL = 0.05

    def __init__(self):
        self.last: dict[str, tuple[float, str, str]] = {}   # axel -> (maskinpos, sort, text)

    def check(self, axis: str, mpos: float, kind: str) -> str:
        prev = self.last.get(axis)
        if prev and abs(prev[0] - mpos) < self.TOL and prev[1] != kind:
            return (f"Fräsen har inte flyttats sedan {axis} sattes ({prev[2]}). Den kan inte stå "
                    f"på två ställen samtidigt, så {axis} ändrades inte. Jogga fräsen dit först "
                    "och tryck sedan.")
        return ""

    def done(self, axis: str, mpos: float, kind: str, text: str):
        self.last[axis] = (mpos, kind, text)


# ---------------------------------------------------------------- starta från rad
def resume_text(text: str, line_no: int, safe_z: float | None = None) -> tuple[str, str]:
    """G-kod som startar på filens rad ``line_no`` (1 = första raden), t.ex.
    efter ett avbrott. Läget före raden (mm/tum, absolut/relativ, matning,
    spindel) skrivs först, sedan åker fräsen på säker höjd till där den var och
    går ner med matning. Returnerar (text, beskrivning som en lista meningar)."""
    from .gcodeimport import _gnum, _rapid_height, _strip, _words
    lines = text.splitlines()
    line_no = max(1, min(line_no, len(lines)))
    inch = False
    absolute = True
    feed = 0.0
    rpm = 0.0
    spindle = None
    coolant = None
    motion = "0"
    pos = {"X": 0.0, "Y": 0.0, "Z": None}
    for raw in lines[:line_no - 1]:
        ln = _strip(raw)
        if not ln or ln.startswith("$"):
            continue
        words = _words(ln)
        gs = [_gnum(v) for a, v in words if a == "G"]
        ms = [_gnum(v) for a, v in words if a == "M"]
        vals = {a: float(v) for a, v in words if a not in "GMN"}
        skip_xyz = any(g in ("28", "30", "53", "92", "10") or g.startswith("38") for g in gs)
        for g in gs:
            if g == "20":
                inch = True
            elif g == "21":
                inch = False
            elif g == "90":
                absolute = True
            elif g == "91":
                absolute = False
            elif g in ("0", "1", "2", "3"):
                motion = g
        for m in ms:
            if m in ("3", "4"):
                spindle = "M" + m
            elif m in ("5", "2", "30"):
                spindle = None
            elif m in ("7", "8"):
                coolant = "M" + m
            elif m == "9":
                coolant = None
        if "F" in vals:
            feed = vals["F"]
        if "S" in vals:
            rpm = vals["S"]
        if skip_xyz:
            if any(g.startswith("38") for g in gs):
                pos["Z"] = None          # efter en mätning är Z okänd: börja från säker höjd
            continue
        for a in "XYZ":
            if a in vals:
                if absolute or pos[a] is None:
                    pos[a] = vals[a]
                else:
                    pos[a] += vals[a]
    if safe_z is None:
        safe_z = _rapid_height(text)
    f = _f
    head = [f"(Startar från rad {line_no})",
            "G20" if inch else "G21", "G90", "G17"]
    if feed:
        head.append(f"F{f(feed)}")
    head.append(f"G0 Z{f(safe_z)}")
    if spindle:
        head.append(f"{spindle} S{f(rpm)}" if rpm else spindle)
        head.append("G4 P2")                  # låt spindeln komma upp i varv
    if coolant:
        head.append(coolant)
    head.append(f"G0 X{f(pos['X'])} Y{f(pos['Y'])}")
    z = pos["Z"]
    if z is not None and z < safe_z:
        head.append(f"G0 Z{f(min(safe_z, z + (0.04 if inch else 1.0)))}")
        if feed:
            head.append(f"G1 Z{f(z)} F{f(max(1.0, feed / 3))}")
            head.append(f"F{f(feed)}")
        else:
            head.append(f"G0 Z{f(z)}")
    if not absolute:
        head.append("G91")
    if motion in ("0", "1"):
        head.append(f"G{motion}")
    body = lines[line_no - 1:]
    if motion in ("2", "3"):
        # Raden kan bygga på ett tidigare G2/G3, men efter uppstarten ovan gäller
        # G0/G1: skriv ut bågen på första raden med koordinater
        for i, raw in enumerate(body):
            words = _words(_strip(raw))
            gs = {_gnum(v) for a, v in words if a == "G"}
            if gs & {"0", "1", "2", "3", "80"}:
                break
            if any(a in "XYZIJ" for a, _ in words) and \
                    not gs & {"10", "28", "30", "92"}:
                body[i] = f"G{motion} {raw.lstrip()}"
                break
    desc = [f"Börjar på rad {line_no}: {lines[line_no - 1].strip()}",
            f"Fräsen åker först upp till Z {f(safe_z)} och sedan till X {f(pos['X'])} Y {f(pos['Y'])}."]
    if z is not None and z < safe_z:
        desc.append(f"Sedan går den ner till Z {f(z)} med matning.")
    desc.append(f"Spindeln startas ({spindle} S{f(rpm)})." if spindle else
                "Spindeln är AV på den raden.")
    return "\n".join(head + body) + "\n", desc
