@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHON_EXE=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"
"%PYTHON_EXE%" -B -X utf8 -u -m tools.calibration_workbench --open %*
exit /b %errorlevel%
