@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
pushd "%~dp0"
if not exist "web\dist\index.html" (
  call "%~dp0build_web.bat"
  if errorlevel 1 goto failed
)
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import PySide6, yt_dlp, keyring, requests, websocket, mutagen" >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" web_app.py %*
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo TwitchTune Web could not start.
popd
pause
exit /b 1
