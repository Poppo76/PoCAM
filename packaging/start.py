"""Startfilen i den installerade versionen (Windows och Linux, utan egen Python).

    POcam [fil]                 programmet
    POcam --lats-cnc            låtsas-CNC:n (testa Skicka utan maskin)
    POcam --sjalvtest [fil]     provar det viktigaste och skriver resultatet till filen
"""
import sys


def main():
    args = sys.argv[1:]
    if args[:1] == ["--lats-cnc"]:
        from pathlib import Path
        from cnccam import grblsim
        rest = args[1:]
        if "--log" not in rest:      # programmappen går inte alltid att skriva i
            d = Path.home() / ".cnccam"
            d.mkdir(parents=True, exist_ok=True)
            rest += ["--log", str(d / "cnc_logg.txt")]
        grblsim.main(rest)
    elif args[:1] == ["--sjalvtest"]:
        from cnccam import selftest
        sys.exit(selftest.main(args[1:]))
    else:
        from cnccam.__main__ import main as run
        run()


if __name__ == "__main__":
    main()
