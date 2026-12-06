@echo off
REM Installerar (eller uppdaterar) POcam for den har anvandaren. Kraver inte admin.
REM Programmet hamnar i %LOCALAPPDATA%\POcam, med genvag i Start-menyn och pa skrivbordet.
REM Installningar, verktyg, material och maskiner behalls vid uppdatering.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installera_windows.ps1" %*
if errorlevel 1 (
    echo.
    echo Installationen misslyckades. Se meddelandena ovan.
)
pause
