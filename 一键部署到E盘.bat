@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

set "SRC_DIR=%~dp0"
if "%SRC_DIR:~-1%"=="\" set "SRC_DIR=%SRC_DIR:~0,-1%"
set "TARGET_DIR=E:\次元记录"

echo ==================================================
echo   次元记录 (Dimension Log) 一键部署到 E 盘
echo ==================================================
echo.

if /I not "%SRC_DIR%"=="%TARGET_DIR%" (
    echo [1/4] 正在复制项目文件到 %TARGET_DIR% ...
    if not exist "%TARGET_DIR%" mkdir "%TARGET_DIR%"
    robocopy "%SRC_DIR%" "%TARGET_DIR%" /E /XD __pycache__ .git Partition_Data /XF *.pyc >nul
    if errorlevel 8 (
        echo [错误] 文件复制失败，请检查 E 盘写入权限。
        pause
        exit /b 1
    )
) else (
    echo [1/4] 当前已在 %TARGET_DIR%，跳过复制步骤。
)

echo [2/4] 正在检查并安装 Python 依赖 (PyQt6 / Pillow) ...
python -m pip install -r "%TARGET_DIR%\requirements.txt"
if errorlevel 1 (
    echo [警告] 依赖安装返回非零状态，请确认本机已安装 Python 3.10+ 且网络可用。
    pause
    exit /b 1
)

echo [3/4] 正在创建桌面与开始菜单快捷方式（支持直接固定到任务栏） ...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source; " ^
    "if (-not $pyw) { $pyw = (Get-Command python).Source }; " ^
    "$ws = New-Object -ComObject WScript.Shell; " ^
    "$desk = Join-Path ([Environment]::GetFolderPath('Desktop')) '次元记录.lnk'; " ^
    "$prog = Join-Path ([Environment]::GetFolderPath('Programs')) '次元记录.lnk'; " ^
    "foreach ($dest in @($desk, $prog)) { " ^
    "  $sc = $ws.CreateShortcut($dest); " ^
    "  $sc.TargetPath = $pyw; " ^
    "  $sc.Arguments = '\"%TARGET_DIR%\main.py\"'; " ^
    "  $sc.WorkingDirectory = '%TARGET_DIR%'; " ^
    "  $sc.IconLocation = '%TARGET_DIR%\assets\dimension_log.ico,0'; " ^
    "  $sc.Description = '次元记录 (Dimension Log) AI Token 监控工具'; " ^
    "  $sc.Save() " ^
    "}"

echo [4/4] 正在启动 次元记录 ...
call "%TARGET_DIR%\启动_次元记录.bat"

echo.
echo 部署完成！桌面快捷方式「次元记录」已创建。
timeout /t 3 >nul
endlocal
