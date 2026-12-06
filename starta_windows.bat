@echo off
REM Startar POcam direkt ur mappen (utan att installera).
REM Vill du ha POcam i Start-menyn: kor installera_windows.bat i stallet.
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
    echo Forbereder POcam forsta gangen, tar nagra minuter...
    py -3 -m venv venv || python -m venv venv
    venv\Scripts\python -m pip install --upgrade pip
)
venv\Scripts\python -m cnccam.deps
if errorlevel 1 (
    echo Kunde inte installera det POcam behover. Se meddelandena ovan.
    pause
    exit /b 1
)
REM Kraschar POcam: kor felsok_windows.bat, och se %USERPROFILE%\.cnccam\logs
start "" venv\Scripts\pythonw -m cnccam %*
