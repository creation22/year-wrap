@echo off
setlocal
rem Year Wrap: the whole thing is this one double-click. It finds Python,
rem starts the local server, and your browser opens on the page, which counts
rem your year by itself the first time.
cd /d "%~dp0"

set "PY="

rem The py launcher first: it is a real program, and it knows where every
rem installed Python lives.
py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=py -3"

rem A bare python on PATH may be the Microsoft Store stub, which opens the
rem Store instead of running anything, so it counts only if it executes code.
if not defined PY (
  python -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  python3 -c "import sys" >nul 2>&1
  if not errorlevel 1 set "PY=python3"
)

if not defined PY (
  echo.
  echo   Year Wrap could not find Python on this computer.
  echo.
  echo   Install it from https://www.python.org/downloads/ and tick
  echo   "Add python.exe to PATH" in the installer, then run this again.
  echo.
  pause
  exit /b 1
)

rem Codex keeps its sessions compressed, and nothing in the standard library
rem reads that format, so without this package those sessions are skipped.
rem Say it here and start anyway: a question nobody is sitting there to answer
rem would hold the whole thing up, and the page repeats this on its first card.
%PY% -c "import zstandard" >nul 2>&1
if errorlevel 1 (
  echo.
  echo   Note: your Codex sessions are compressed and will be left out.
  echo   To include them, run this once, then scan again from the page:
  echo.
  echo       %PY% -m pip install zstandard
)

echo.
echo   Starting Year Wrap. Your browser opens in a moment.
echo   Leave this window open while you use the page.
echo.
%PY% serve.py %*
if errorlevel 1 (
  echo.
  echo   Year Wrap stopped with an error. The lines above say why.
  pause
)
endlocal
