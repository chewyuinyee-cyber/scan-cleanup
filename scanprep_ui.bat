@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.ps1 first.
  pause
  exit /b 1
)
rem Uploads, cleaned scans and results are large: keep them on E: (change here if needed).
if not defined SCANPREP_DATA set "SCANPREP_DATA=E:\yuinsworks-scanprep"
rem Temporary files (uploads in progress) go to the data drive too: C: is nearly full.
if not exist "%SCANPREP_DATA%\.tmp" mkdir "%SCANPREP_DATA%\.tmp"
set "TMP=%SCANPREP_DATA%\.tmp"
set "TEMP=%SCANPREP_DATA%\.tmp"
echo YUINSWORKS Scan Prep - http://127.0.0.1:8600
echo Job data: %SCANPREP_DATA%
echo Keep this window open. Press Ctrl+C to stop.
rem Open the browser only once the server answers (loading Open3D takes a few seconds).
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "for($i=0;$i -lt 90;$i++){try{Invoke-WebRequest http://127.0.0.1:8600/api/info -UseBasicParsing -TimeoutSec 2 | Out-Null; Start-Process 'http://127.0.0.1:8600'; break}catch{Start-Sleep 1}}"
".venv\Scripts\python.exe" -m uvicorn backend.scanprep_server:app --host 127.0.0.1 --port 8600
pause
