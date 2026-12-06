#!/usr/bin/env bash
# Startar POcam direkt ur mappen (utan att installera). Vill du ha POcam i startmenyn:
# kör ./installera_linux.sh i stället.
cd "$(dirname "$(readlink -f "$0")")"
if [ ! -x venv/bin/python ]; then
    echo "Förbereder POcam första gången (tar några minuter)..."
    python3 -m venv venv || { echo "Installera python3-venv först: sudo apt install python3-venv"; exit 1; }
    venv/bin/python -m pip install --upgrade pip
fi
# Installera om delarna när requirements.txt ändrats (t.ex. efter en uppdatering)
venv/bin/python -m cnccam.deps || exit 1
exec venv/bin/python -m cnccam "$@"
