@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

if not exist "%~dp0scripts\serve.py" goto incomplete
if not exist "%~dp0service\app.py" goto incomplete
if not exist "%~dp0testbench\index.html" goto incomplete

rem 便携包优先使用随包 Python；源码工作区使用项目虚拟环境。
set "PYTHON=%~dp0runtime\python.exe"
if exist "%PYTHON%" goto launch
set "PYTHON=%~dp0.venv\Scripts\python.exe"
if exist "%PYTHON%" goto launch
goto incomplete

:launch
"%PYTHON%" -u "%~dp0scripts\serve.py"
if errorlevel 1 (
  echo.
  echo 启动失败。详细日志在 .nutrition-agent-workspaces\launcher-logs
  pause
)
exit /b 0

:incomplete
echo.
echo ============================================================
echo  安装包不完整，缺少运行所需的文件
echo ============================================================
echo.
echo 当前运行目录：
echo   %~dp0
echo.
echo 未找到可用 Python：便携包需包含 runtime\python.exe，源码目录需包含 .venv\Scripts\python.exe。
echo.
echo 如果运行的是 ZIP 便携包，请先完整解压整个 ZIP，再运行包根目录的 启动.bat。
echo 如果运行的是源码目录，请先创建 .venv 并安装项目依赖，或在 PowerShell 执行：
echo   .\.venv\Scripts\python.exe -u .\scripts\serve.py
echo.
pause
exit /b 1
