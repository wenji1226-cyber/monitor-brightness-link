@echo off
setlocal
echo Stopping brightness server on port 8770...
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8770" ^| findstr "LISTENING"') do (
  taskkill /f /pid %%p
)
echo Done.
timeout /t 2 >nul
