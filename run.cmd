@echo off
rem Year Wrap: start the local server and open the deck.
cd /d "%~dp0"
python serve.py %*
if errorlevel 1 (
  echo.
  echo Could not start. Check that Python is installed and on PATH.
  pause
)
