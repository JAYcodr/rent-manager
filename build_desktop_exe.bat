@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo   租房管家 - 新桌面端 (pywebview + Vue) 打包
echo ============================================
echo.

python --version >nul 2>&1
if errorlevel 1 goto :no_python

npm --version >nul 2>&1
if errorlevel 1 goto :no_node

echo [1/3] 构建前端 (frontend/dist)...
pushd frontend
call npm ci
if errorlevel 1 (
    popd
    goto :failed
)
call npm run build
if errorlevel 1 (
    popd
    goto :failed
)
popd

echo [2/3] 安装依赖并打包桌面端...
python -m pip install -r requirements-desktop.txt pyinstaller
if errorlevel 1 goto :failed

REM 使用 installer\desktop.spec：已配置 pywebview/clr 收集、前端资源与图标
python -m PyInstaller --noconfirm --clean installer\desktop.spec
if errorlevel 1 goto :failed

if not exist "dist\租房管家_桌面版\租房管家.exe" goto :failed
copy /Y "docs\RentManager-Guide.pdf" "dist\租房管家_桌面版\租房管家使用说明书.pdf" >nul || exit /b 1
if exist "README.txt" copy /Y "README.txt" "dist\租房管家_桌面版\README.txt" >nul
if exist "notify_config.example.json" copy /Y "notify_config.example.json" "dist\租房管家_桌面版\notify_config.example.json" >nul

echo [3/3] 文件夹版完成：%~dp0dist\租房管家_桌面版\租房管家.exe
echo.
echo 如果要生成安装包（单文件 EXE）：
echo   1) 安装 Inno Setup 6.5+；
echo   2) 把 WebView2 standalone 安装器下载到 installer\vendor\；
echo   3) 运行 ISCC.exe installer\rentmgr.iss。
echo   或者直接推送 v* 标签，由 GitHub Actions 自动构建并上传 Release。
pause
exit /b 0

:no_python
echo [错误] 未找到 Python 3.10+。
pause
exit /b 1

:no_node
echo [错误] 未找到 Node.js / npm，无法构建前端界面。
pause
exit /b 1

:failed
echo [错误] 打包失败，请查看上方日志。
pause
exit /b 1
