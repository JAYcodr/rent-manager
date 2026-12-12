@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo   租房管家 - Windows 文件夹版打包
echo ============================================
echo.

python --version >nul 2>&1
if errorlevel 1 goto :no_python

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 goto :old_python

echo [1/3] 检查 PyInstaller...
python -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    echo     未安装 PyInstaller，正在安装...
    python -m pip install pyinstaller
    if errorlevel 1 goto :failed
)

echo [2/3] 正在打包，请稍候...
echo     提示：打包前请关闭正在运行的 租房管家.exe
echo     注意：重新打包会重建 dist\租房管家_文件夹版，
echo           请先备份其中的 rent.db 和 exports\。
REM collect-submodules：确保阶段 B 迁入的 rentmgr 包被打进 _internal
python -m PyInstaller --noconfirm --clean --onedir --windowed --name "租房管家_文件夹版" --collect-submodules rentmgr main.py
if errorlevel 1 goto :failed

if exist "dist\租房管家_文件夹版\租房管家_文件夹版.exe" (
    ren "dist\租房管家_文件夹版\租房管家_文件夹版.exe" "租房管家.exe"
)
if exist "README.txt" copy /Y "README.txt" "dist\租房管家_文件夹版\README.txt" >nul
if exist "notify_config.json" copy /Y "notify_config.json" "dist\租房管家_文件夹版\notify_config.json" >nul

echo [3/3] 打包完成。
echo.
echo 程序位置：%~dp0dist\租房管家_文件夹版\租房管家.exe
echo 数据位置：rent.db 和 exports\ 在该文件夹中，不能只复制 exe。
echo 如果已有租房数据，请先备份原文件夹中的 rent.db 和 exports\。
echo. 
pause
exit /b 0

:no_python
echo [错误] 未找到可用的 Python。
echo 请安装 Python 3.10 或更高版本，并在安装时勾选：
echo     Add Python to PATH
echo 安装后重新运行本脚本。
echo.
pause
exit /b 1

:old_python
echo [错误] Python 版本过低。
echo 本项目需要 Python 3.10 或更高版本。
echo 请升级 Python 后重新运行本脚本。
echo.
pause
exit /b 1

:failed
echo.
echo [错误] 打包失败，请查看上方显示的日志。
echo 常见原因：未安装依赖、文件被占用、网络无法下载 PyInstaller。
pause
exit /b 1
