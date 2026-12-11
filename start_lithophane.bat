@echo off
setlocal
cd /d "%~dp0"

rem 1) Python finden: erst virtuelle Umgebung, dann systemweites Python
set "PYEXE="
if exist ".venv\Scripts\python.exe" set "PYEXE=.venv\Scripts\python.exe"
if not defined PYEXE (
    where python >nul 2>nul
    if not errorlevel 1 set "PYEXE=python"
)

if not defined PYEXE (
    echo Python wurde nicht gefunden.
    echo.
    echo Bitte Python von https://www.python.org/downloads/ installieren
    echo und dabei die Option "Add python.exe to PATH" aktivieren.
    echo.
    pause
    exit /b 1
)

rem 2) Pruefen, ob alle noetigen Pakete installiert sind
"%PYEXE%" -c "import cadquery, numpy, PIL" >nul 2>"%TEMP%\lithophane_start.log"
if errorlevel 1 (
    echo Der Lithophan-Generator konnte nicht gestartet werden.
    echo.
    echo Fehlermeldung:
    type "%TEMP%\lithophane_start.log"
    echo.
    echo Loesung: Eingabeaufforderung im Projektordner oeffnen und dort ausfuehren:
    echo     pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

rem 3) GUI starten (ohne Konsolenfenster)
start "" "%PYEXE%" main.py
exit /b 0
