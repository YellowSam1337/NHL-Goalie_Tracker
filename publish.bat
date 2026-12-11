@echo off
title Publishing to GitHub
setlocal enabledelayedexpansion
pushd "%~dp0"

rem ------------------------------------------------------------------ python
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"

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

rem --------------------------------------------------------------------- git
set "GIT="
git --version >nul 2>&1
if not errorlevel 1 set "GIT=git"

rem Fall back to the Git that ships inside GitHub Desktop.
if not defined GIT (
  for /f "usebackq delims=" %%G in (`powershell -NoProfile -Command "$g = Get-ChildItem $env:LOCALAPPDATA\GitHubDesktop\app-*\resources\app\git\cmd\git.exe -ErrorAction SilentlyContinue | Sort-Object { [version]($_.FullName -replace '.*app-([0-9.]+).*','$1') } | Select-Object -Last 1; if ($g) { $g.FullName }"`) do set "GIT=%%G"
)

if not defined GIT (
  echo.
  echo Git was not found.
  echo Install GitHub Desktop or Git for Windows, then run this file again.
  echo.
  popd
  pause
  exit /b 1
)

"%GIT%" rev-parse --git-dir >nul 2>&1
if errorlevel 1 (
  echo.
  echo This folder is not a git repository yet.
  echo Open GitHub Desktop, add this folder, and publish it once.
  echo.
  popd
  pause
  exit /b 1
)

rem Branch name, read from git so a rename doesn't break this script.
"%GIT%" rev-parse --abbrev-ref HEAD > "%TEMP%\gt-branch.txt" 2>nul
set /p BRANCH=<"%TEMP%\gt-branch.txt"
del "%TEMP%\gt-branch.txt" >nul 2>&1
if not defined BRANCH set "BRANCH=main"

for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "Get-Date -Format 'yyyy-MM-dd HH:mm'"`) do set "STAMP=%%D"

echo Using Python: %PY%
echo Using Git:    %GIT%
echo Branch:       !BRANCH!
echo.

rem ------------------------------------------------------------------- sync
rem The nightly GitHub Action also pushes to this branch. Fast-forward to it
rem first so the push at the end is not rejected.
echo Syncing with GitHub...
"%GIT%" pull --ff-only origin !BRANCH! >nul 2>&1
if errorlevel 1 (
  echo.
  echo Could not fast-forward from GitHub.
  echo The daily update has commits this PC does not have yet. Commit or
  echo stash any local changes, then run this file again.
  echo.
  popd
  pause
  exit /b 1
)

echo ============================================
echo   Step 1 of 4: downloading shot data
echo ============================================
"%PY%" "%~dp0pipeline\collect.py"
if errorlevel 1 goto :failed

echo.
echo ============================================
echo   Step 2 of 4: writing site data
echo ============================================
"%PY%" "%~dp0pipeline\export.py"
if errorlevel 1 goto :failed

echo.
echo ============================================
echo   Step 3 of 4: checking the data
echo ============================================
"%PY%" "%~dp0pipeline\verify.py"
if errorlevel 1 (
  echo.
  echo The audit found a problem, so nothing was published.
  echo Run check-data.bat to see the FAIL lines, fix them, and try again.
  goto :failed
)

echo.
echo ============================================
echo   Step 4 of 4: committing and pushing
echo ============================================
rem Stage only the files the site and pipeline actually use. A blanket
rem `git add -A` once committed a stray empty file; explicit paths keep
rem preview harnesses and temp files out of the repository.
"%GIT%" add index.html board.html goalies.html about.html stats.html stats_template.html assets data pipeline .github .gitignore README.md publish.bat run-pipeline.bat check-data.bat CNAME robots.txt sitemap.xml favicon.ico e572fee69d0c665a0fd3fed76d025d34.txt
"%GIT%" diff --cached --quiet
if errorlevel 1 (
  rem Name the commit after what actually changed.
  set "MSG=Site update !STAMP!"
  "%GIT%" diff --cached --name-only | findstr /b /c:"data/" >nul
  if not errorlevel 1 set "MSG=Data refresh !STAMP!"
  "%GIT%" commit -m "!MSG!"
  if errorlevel 1 goto :failed
) else (
  echo Nothing new to commit - the data is unchanged.
)

"%GIT%" push origin !BRANCH!
if errorlevel 1 (
  echo.
  echo The commit is saved on this PC, but the push did not go through.
  echo Open GitHub Desktop and click "Push origin", or check your connection.
  goto :failed
)

echo.
echo Published. GitHub Pages rebuilds in about a minute:
echo   https://nhlgoalietracker.com/
echo.
popd
pause
exit /b 0

:failed
set "RC=%errorlevel%"
echo.
echo Stopped (exit code %RC%). Scroll up to see the error.
popd
pause
exit /b 1
