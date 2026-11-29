@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
where npm >nul 2>&1
if errorlevel 1 (
  echo Node.js and npm are needed to build TwitchTune Web.
  popd
  exit /b 1
)
call npm --prefix web ci
if errorlevel 1 goto failed
call npm --prefix web run build
if errorlevel 1 goto failed
popd
exit /b 0
:failed
popd
exit /b 1
