<#
.SYNOPSIS
    次元记录 (Dimension Log) 新版本固定切换流程：
    1. 停止旧版运行进程
    2. 清理临时缓存（保留 Partition_Data 与 config.json）
    3. 刷新桌面、开始菜单（可固定到开始界面/任务栏）与开机自启快捷方式
    4. 直接打开最新版主界面（不再仅最小化隐藏）
#>

$ErrorActionPreference = "Stop"

$AppDir = "E:\次元记录"
$MainPy = Join-Path $AppDir "main.py"
$IcoPath = Join-Path $AppDir "assets\dimension_log.ico"
$Pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $Pyw) { $Pyw = (Get-Command python).Source }

# 1. 停止旧版进程
Get-Process pythonw -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Get-Process -Name "次元记录" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 500

# 2. 清理字节码缓存
Get-ChildItem -Path $AppDir -Directory -Recurse -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# 3. 刷新固定快捷方式（桌面 / 开始菜单 / 开机自启）
$ws = New-Object -ComObject WScript.Shell
$deskLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) '次元记录.lnk'
$progLnk = Join-Path ([Environment]::GetFolderPath('Programs')) '次元记录.lnk'
$startLnk = Join-Path ([Environment]::GetFolderPath('Startup')) '次元记录.lnk'

foreach ($dest in @($deskLnk, $progLnk)) {
    $sc = $ws.CreateShortcut($dest)
    $sc.TargetPath = $Pyw
    $sc.Arguments = "`"$MainPy`""
    $sc.WorkingDirectory = $AppDir
    $sc.IconLocation = "$IcoPath,0"
    $sc.Description = "次元记录 (Dimension Log) AI Token 监控工具"
    $sc.Save()
}

$scAuto = $ws.CreateShortcut($startLnk)
$scAuto.TargetPath = $Pyw
$scAuto.Arguments = "`"$MainPy`" --minimized"
$scAuto.WorkingDirectory = $AppDir
$scAuto.IconLocation = "$IcoPath,0"
$scAuto.Description = "次元记录 (Dimension Log) 开机静默驻留托盘"
$scAuto.Save()

# 4. 检测当前是否处于真实交互桌面 (Default)：若是则直接拉起主界面，否则不留下隔离桌面的僵尸进程阻塞真实桌面
$desktopName = @'
import ctypes
from ctypes import wintypes
u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
u32.GetThreadDesktop.argtypes = [wintypes.DWORD]
u32.GetThreadDesktop.restype = ctypes.c_void_p
u32.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
buf = ctypes.create_unicode_buffer(128)
n = wintypes.DWORD(0)
h = u32.GetThreadDesktop(k32.GetCurrentThreadId())
u32.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), ctypes.byref(n))
print(buf.value)
'@ | python -

if ($desktopName -eq "Default") {
    Start-Process -FilePath "explorer.exe" -ArgumentList "`"$progLnk`""
    Start-Sleep -Seconds 3
    $h = Invoke-RestMethod -Uri "http://127.0.0.1:18765/api/health" -TimeoutSec 3
    Write-Output ("OPENED_OK: " + ($h | ConvertTo-Json -Compress))
} else {
    Write-Output ("SKIP_LAUNCH_ON_ISOLATED_DESKTOP: " + $desktopName)
}
Write-Output ("START_MENU_LNK: " + $progLnk)
Write-Output ("DESKTOP_LNK: " + $deskLnk)
Write-Output ("STARTUP_LNK: " + $startLnk)
