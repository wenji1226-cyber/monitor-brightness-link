@echo off
setlocal
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
title Monitor Brightness Remote 8770
echo Starting brightness server...
echo.
"%PY%" "brightness_server.py"
echo.
echo Server exited with code %ERRORLEVEL%.
echo If it exited instantly, read the error above.
pause
