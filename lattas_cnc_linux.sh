#!/usr/bin/env bash
# Startar låtsas-CNC:n (testa Skicka utan maskin).
cd "$(dirname "$(readlink -f "$0")")"
if [ ! -x venv/bin/python ]; then
    echo "Förbereder POcam första gången (tar några minuter)..."
    python3 -m venv venv || { echo "Installera python3-venv först: sudo apt install python3-venv"; exit 1; }
    venv/bin/python -m pip install --upgrade pip
fi
venv/bin/python -m cnccam.deps || exit 1
exec venv/bin/python -m cnccam.grblsim "$@"
