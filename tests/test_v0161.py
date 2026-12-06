"""Tester för 0.16.1: nollning mot kanter, hemkörning och upplåsning efter larm."""
import pytest

from cnccam.sender import GrblSender, ZeroGuard, homing_info, move_description
from tests.fake_grbl import FakeGrbl
from tests.test_sender import wait, events


class SettingsGrbl(FakeGrbl):
    def _exec(self, line):
        if line == "$$":
            self.lines.append(line)
            self.out += b"$20=0\r\n$21=1\r\n$22=0\r\n$23=3\r\nok\r\n"
            return
        super()._exec(line)


@pytest.fixture
def sender():
    s = GrblSender()
    yield s
    s.disconnect()


def test_settings_are_read_quietly(sender):
    g = SettingsGrbl()
    sender.connect(g, wait_welcome=1)
    events(sender)
    sender.request_settings()
    wait(lambda: 23 in sender.settings)
    assert sender.settings[22] == 0 and sender.settings[21] == 1
    assert not any("$22" in e.text for e in events(sender))
    # $$ som användaren skriver själv syns i loggen
    sender.send_line("$$")
    wait(lambda: g.lines.count("$$") == 2)
    wait(lambda: any("$22" in e.text for e in events(sender)))


def test_unlock_after_hard_limit_resets_first(sender):
    g = FakeGrbl()
    sender.connect(g, wait_welcome=1)
    with g.lock:
        g.out += b"ALARM:1\r\n[MSG:Reset to continue]\r\n"
    wait(lambda: sender.need_reset)
    sender.unlock()
    # GRBL tar inte emot $X före återställningen: först 0x18, sedan $X
    wait(lambda: "$X" in g.lines)
    assert b"\x18" in g.realtime and not sender.need_reset


def test_unlock_without_hard_limit_sends_x_only(sender):
    g = FakeGrbl()
    sender.connect(g, wait_welcome=1)
    sender.unlock()
    wait(lambda: "$X" in g.lines)
    assert b"\x18" not in g.realtime


def test_homing_info():
    assert homing_info({})[0] is None
    on, text = homing_info({22: 0})
    assert on is False and "$22=0" in text
    on, text = homing_info({22: 1, 23: 3})
    assert on and "X mot minus" in text and "Y mot minus" in text and "Z mot plus" in text


def test_move_description():
    t = move_description((61.1, 31.1, 5))
    assert "61.1 mm åt vänster" in t and "31.1 mm framåt" in t
    assert "höger" in move_description((-5, 0, 0))
    assert "redan" in move_description((0, 0, 0))


def test_zero_guard_refuses_second_edge_without_moving():
    """Fallet från verkligheten: alla kantknappar trycktes utan att jogga emellan
    och nollpunkten hamnade på X 61,1 / Y 31,1."""
    g = ZeroGuard()
    assert g.check("X", 10.0, "zero") == ""
    g.done("X", 10.0, "zero", "nollad här")
    msg = g.check("X", 10.0, "low")
    assert "inte flyttats" in msg
    # Samma knapp igen (t.ex. ändrat papper) är ok
    g.done("X", 10.0, "low", "vänster kant")
    assert g.check("X", 10.0, "low") == ""
    # Efter joggning är det ok
    assert g.check("X", 70.0, "high") == ""
    # Y påverkas inte av X
    assert g.check("Y", 10.0, "high") == ""
