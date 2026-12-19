@echo off
rem Double-click to install the dependencies (first run only) and start ds4-to-xinput.
cd /d "%~dp0"

set "PY=python"
where python >nul 2>nul || set "PY=py"
%PY% --version >nul 2>nul || (
    echo Python was not found. Install it from https://www.python.org/downloads/
    pause
    exit /b 1
)

%PY% -c "import pygame, vgamepad" >nul 2>nul || %PY% -m pip install -r requirements.txt
%PY% ds4_to_xinput.py %*
pause
