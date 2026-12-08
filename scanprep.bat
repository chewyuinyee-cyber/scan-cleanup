@echo off
rem Drag scan files onto this file, or run:  scanprep.bat scan1.ply scan2.ply -o merged.stl
setlocal
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Run setup.ps1 first.
  pause
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0scanprep.py" %*
set CODE=%ERRORLEVEL%
if "%~1"=="" pause
echo.
echo Done. Press a key to close.
pause >nul
exit /b %CODE%
