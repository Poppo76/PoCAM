@echo off
REM Tar bort POcam (programmet och genvagarna). Installningarna behalls om du inte svarar ja.
set "POCAM_PS=%~dp0installera_windows.ps1"
cd /d "%TEMP%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%POCAM_PS%" -Avinstallera
