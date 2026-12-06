"""En låtsas-GRBL för tester av sändaren: 128 teckens buffert, ok/error, status och sond."""
import re
import threading


class FakeGrbl:
    RX = 128

    def __init__(self, surface=lambda x, y: 0.0, welcome=True):
        self.lock = threading.Lock()
        self.inbuf = b""          # tecken som GRBL tagit emot men inte behandlat
        self.out = b"Grbl 1.1h ['$' for help]\r\n" if welcome else b""
        self.overflow = False
        self.max_used = 0
        self.lines: list[str] = []
        self.pos = [0.0, 0.0, 0.0]
        self.wco = [0.0, 0.0, 0.0]
        self.state = "Idle"
        self.surface = surface
        self.relative = False
        self.dead = False
        self.realtime: list[bytes] = []

    # serieportens gränssnitt
    def write(self, b: bytes):
        if self.dead:
            raise OSError("USB borttagen")
        with self.lock:
            for ch in b:
                c = bytes([ch])
                if c in (b"?", b"!", b"~", b"\x18", b"\x85"):
                    self.realtime.append(c)
                    if c == b"?":
                        m = self.pos
                        self.out += (f"<{self.state}|MPos:{m[0]:.3f},{m[1]:.3f},{m[2]:.3f}|FS:0,0"
                                     f"|WCO:{self.wco[0]:.3f},{self.wco[1]:.3f},{self.wco[2]:.3f}>\r\n").encode()
                    elif c == b"!":
                        self.state = "Hold:0"
                    elif c == b"~":
                        self.state = "Idle"
                    elif c == b"\x18":
                        self.inbuf = b""
                        self.out += b"\r\nGrbl 1.1h ['$' for help]\r\n"
                    continue
                self.inbuf += c
            self.max_used = max(self.max_used, len(self.inbuf))
            if len(self.inbuf) > self.RX:
                self.overflow = True
        return len(b)

    def read(self, n: int) -> bytes:
        if self.dead:
            raise OSError("USB borttagen")
        with self.lock:
            # behandla en rad per läsning (GRBL är långsammare än USB)
            if b"\n" in self.inbuf:
                raw, self.inbuf = self.inbuf.split(b"\n", 1)
                self._exec(raw.decode().strip())
            data, self.out = self.out[:n], self.out[n:]
        return data

    def close(self):
        pass

    def _exec(self, line: str):
        if not line:
            return
        self.lines.append(line)
        if line == "BAD":
            self.out += b"error:20\r\n"
            return
        if line.startswith("$J="):
            line = line[3:]
        if "G91" in line:
            self.relative = True
        if "G90" in line:
            self.relative = False
        if "G38.2" in line:
            x, y = self.pos[0], self.pos[1]
            self.pos[2] = self.surface(x, y)
            self.out += f"[PRB:{x:.3f},{y:.3f},{self.pos[2]:.3f}:1]\r\nok\r\n".encode()
            return
        if line.startswith("G10L20P1"):
            for a, v in re.findall(r"([XYZ])(-?[\d.]+)", line[8:]):
                i = "XYZ".index(a)
                self.wco[i] = self.pos[i] - float(v)
            self.out += b"ok\r\n"
            return
        for a, v in re.findall(r"([XYZ])(-?[\d.]+)", line):
            i = "XYZ".index(a)
            if self.relative:
                self.pos[i] += float(v)
            else:
                self.pos[i] = float(v) + self.wco[i]
        self.out += b"ok\r\n"
