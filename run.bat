@echo off
chcp 65001 > nul
set "PYTHON_EXE=C:\Users\<user>\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"

if exist "%PYTHON_EXE%" (
    "%PYTHON_EXE%" run.py %*
) else (
    python run.py %*
)
