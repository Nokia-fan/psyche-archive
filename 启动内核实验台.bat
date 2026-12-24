@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHON_EXE=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"
"%PYTHON_EXE%" -B -X utf8 -u -m tools.native_kernel_web --open %*
if errorlevel 1 pause
