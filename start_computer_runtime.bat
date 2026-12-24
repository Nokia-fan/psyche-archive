@echo off
chcp 65001 > nul
set "PYTHON_EXE=C:\Users\<user>\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"

title Psyche Computer Runtime · Windows 独立执行层与控制台

echo ==================================================================
echo   正在启动 Psyche 电脑执行层 (Computer Runtime)...
echo   三大后端: 文件沙箱 ^| PowerShell Job Object ^| Playwright Edge ^| Cua Driver
echo   Web UI 控制台: http://127.0.0.1:8765/ui
echo ==================================================================

if exist "%PYTHON_EXE%" (
    "%PYTHON_EXE%" -m computer_runtime serve --workspace ./runtime_workspace --data-dir ./runtime_data --port 8765 %*
) else (
    python -m computer_runtime serve --workspace ./runtime_workspace --data-dir ./runtime_data --port 8765 %*
)

pause
