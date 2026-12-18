@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || goto missing
if not exist "RailVehicle-Lab.exe" goto missing
if not exist "_internal\app.py" goto missing
if not exist "_internal\python3*.dll" goto missing
echo 正在核验解压文件、运行环境、模块及三维资源。
"RailVehicle-Lab.exe" --check
set "rc=%errorlevel%"
echo 诊断退出码 %rc% （0 表示文件和模块检查通过）
echo 日志目录 "%LOCALAPPDATA%\RailVehicle-Lab\logs"
pause
exit /b %rc%
:missing
echo 未找到完整运行环境。请右键 ZIP 选择全部解压，在新目录运行 Start.cmd，勿单独移动 EXE。
pause
exit /b 2
