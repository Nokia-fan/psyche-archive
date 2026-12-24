@echo off
chcp 65001 > nul
cd /d "%~dp0"
set "PYTHON_EXE=C:\Users\<user>\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
"%PYTHON_EXE%" -X utf8 -u start_psyche_services.py %*
pause
