@echo off
setlocal
cd /d "%~dp0"
if exist "dist\POV-Shift-Studio.next.exe" (
  move /y "dist\POV-Shift-Studio.next.exe" "dist\POV-Shift-Studio.exe" >nul
  if errorlevel 1 (
    echo Save your work and press Ctrl+C in the running Studio console, then start Studio again.
    pause
    exit /b 1
  )
)
if exist "dist\POV-Shift-Studio.exe" (
  "dist\POV-Shift-Studio.exe"
  exit /b
)
if not exist ".venv\Scripts\python.exe" goto setup
if not exist "frontend\dist\index.html" goto setup
".venv\Scripts\python.exe" -m studio --open
exit /b
:setup
echo First-time source setup is documented in README.md.
pause
