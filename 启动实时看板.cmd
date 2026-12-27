@echo off
setlocal
pushd "%~dp0"
title Token Pulse
where python.exe >nul 2>nul
if errorlevel 1 (
    py -3 -B "app\dashboard.py"
) else (
    python.exe -B "app\dashboard.py"
)
if errorlevel 1 (
    echo Please check Python 3.10+ and keep the app folder next to Token.html.
    pause
)
popd
endlocal

