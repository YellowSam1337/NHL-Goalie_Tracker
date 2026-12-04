@echo off
title Building shot-level data
setlocal
pushd "%~dp0"

set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"

rem Make sure a usable Python is actually available before doing any work.
"%PY%" -c "import sys" >nul 2>&1
if errorlevel 1 (
  echo.
  echo Python was not found.
  echo Install Python 3.12 or add it to PATH, then run this file again.
  echo.
  popd
  pause
  exit /b 1
)

echo Using Python: %PY%
echo.
echo ============================================
echo   Step 1 of 2: downloading shot data
echo ============================================
"%PY%" "%~dp0pipeline\collect.py"
if errorlevel 1 goto :failed

echo.
echo ============================================
echo   Step 2 of 2: writing site data
echo ============================================
"%PY%" "%~dp0pipeline\export.py"
if errorlevel 1 goto :failed

echo.
echo All done. Open index.html for the site (the Goalie Stats tab has the shot maps).
popd
pause
exit /b 0

:failed
set "RC=%errorlevel%"
echo.
echo Something went wrong (exit code %RC%). Scroll up to see the error.
popd
pause
exit /b 1
