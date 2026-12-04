@echo off
title Checking goalie data
setlocal

set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" "%~dp0pipeline\verify.py"
echo.
pause
