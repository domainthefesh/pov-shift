@echo off
setlocal
cd /d "%~dp0"
if /i "%~1"=="--exe" goto packaged
if exist ".venv\Scripts\python.exe" if exist "frontend\dist\index.html" (
  ".venv\Scripts\python.exe" -m studio --open
  exit /b
)
:packaged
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
echo First-time source setup is documented in README.md.
pause
exit /b 1
