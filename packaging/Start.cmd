@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || goto missing
if not exist "RailVehicle-Lab.exe" goto missing
if not exist "_internal\app.py" goto missing
if not exist "_internal\python3*.dll" goto missing
echo 正在启动铁道车辆实验室，请保留此窗口。结束时按 Ctrl+C。
"RailVehicle-Lab.exe"
set "rc=%errorlevel%"
if "%rc%"=="0" exit /b 0
if "%rc%"=="130" exit /b 0
echo 启动器退出，代码 %rc%。若已有服务，请打开原窗口显示的本机地址。
echo 请运行 Diagnose.cmd 检查文件，日志位于 "%LOCALAPPDATA%\RailVehicle-Lab\logs"
pause
exit /b %rc%
:missing
echo 未找到完整运行环境。请右键 ZIP 选择全部解压，在新目录运行 Start.cmd，勿单独移动 EXE。
pause
exit /b 2
