@echo off
REM Startar POcam med ett synligt fonster som visar alla meddelanden och fel.
REM Anvand den har om POcam kraschar: fonstret stangs inte, sa du kan lasa felet.
REM Loggfilen finns ocksa i %%USERPROFILE%%\.cnccam\logs\pocam.log
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
    echo Python-miljon saknas. Kor installera_windows.bat eller starta_windows.bat forst.
    pause
    exit /b 1
)
echo Startar POcam i felsokningslage...
echo.
venv\Scripts\python.exe -X faulthandler -m cnccam %*
echo.
echo POcam avslutades (kod %%errorlevel%%).
echo Loggfilen: %%USERPROFILE%%\.cnccam\logs\pocam.log
echo Skicka garna loggfilen och texten ovan om nagot gick fel.
pause
