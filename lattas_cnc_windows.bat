@echo off
REM Startar latsas-CNC:n (testa Skicka utan maskin).
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
    echo Forbereder POcam forsta gangen, tar nagra minuter...
    py -3 -m venv venv || python -m venv venv
    venv\Scripts\python -m pip install --upgrade pip
)
venv\Scripts\python -m cnccam.deps
venv\Scripts\python -m cnccam.grblsim %*
