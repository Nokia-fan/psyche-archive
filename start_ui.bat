@echo off
chcp 65001 > nul
set "PYTHON_EXE=C:\Users\<user>\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"

title 精神分析智能体 · 认知动力学实验室舱 (Mind Studio)

echo ==================================================================
echo   正在启动精神分析智能体 Mind Studio 可视化工作台...
echo   100%% 零外网依赖 ^| 多线程非阻塞 ^| 4大自动化实验演练剧本
echo ==================================================================

if exist "%PYTHON_EXE%" (
    "%PYTHON_EXE%" run.py --server %*
) else (
    python run.py --server %*
)

pause
