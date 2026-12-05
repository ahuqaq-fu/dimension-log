@echo off
chcp 65001 >nul
setlocal

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
cd /d "%APP_DIR%"

where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw "%APP_DIR%\main.py" %*
) else (
    start "" python "%APP_DIR%\main.py" %*
)
endlocal
