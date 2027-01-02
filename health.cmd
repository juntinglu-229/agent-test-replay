@echo off
pushd "%~dp0" || exit /b 1
where python.exe >nul 2>nul
if errorlevel 1 (
  echo ERROR: Python 3.11+ is required on PATH. No install attempted.
  popd
  exit /b 1
)
python.exe -B "%~dp0scripts\delivery_launcher.py" health %*
set "REPLAY_RC=%ERRORLEVEL%"
popd
exit /b %REPLAY_RC%
