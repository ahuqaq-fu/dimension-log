<#
.SYNOPSIS
    在 E 盘创建并挂载 2GB 动态扩展 VHDX 独立 NTFS 数据分区（默认盘符 T:），
    用于隔离存放「次元记录 (Dimension Log)」的 AI Token 历史数据库与压缩归档。
.NOTES
    需以管理员身份运行 PowerShell 执行。
#>

param(
    [string]$VhdxPath = "E:\次元记录\DimensionLog_Partition.vhdx",
    [uint64]$SizeBytes = 2GB,
    [string]$DriveLetter = "T",
    [string]$VolumeLabel = "DimensionLog"
)

$ErrorActionPreference = "Stop"

# 严格校验盘符与卷标，防止非法参数传入 diskpart / PowerShell
if ($DriveLetter -notmatch '^[A-Za-z]$') {
    throw "无效的盘符参数: $DriveLetter（必须是单个英文字母，如 T）"
}
$DriveLetter = $DriveLetter.ToUpper()
if ($VolumeLabel -notmatch '^[A-Za-z0-9_\- ]{1,32}$') {
    throw "无效的卷标名称: $VolumeLabel"
}
if ($VhdxPath -match '["\r\n]') {
    throw "VHDX 路径包含非法字符"
}

# 检查管理员权限
$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    Write-Host "[提示] 创建和挂载独立 VHDX 分区需要管理员权限，正在请求提权..." -ForegroundColor Yellow
    $argList = @(
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", "`"$PSCommandPath`"",
        "-VhdxPath", "`"$VhdxPath`"",
        "-DriveLetter", "`"$DriveLetter`"",
        "-VolumeLabel", "`"$VolumeLabel`""
    )
    Start-Process powershell -Verb RunAs -ArgumentList $argList
    exit
}

$parentDir = Split-Path -Parent $VhdxPath
if (-not (Test-Path $parentDir)) {
    New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
}

if (Test-Path $VhdxPath) {
    Write-Host "[信息] 检测到已存在 VHDX 虚拟磁盘，正在挂载: $VhdxPath" -ForegroundColor Cyan
    Mount-DiskImage -ImagePath $VhdxPath | Out-Null
} else {
    Write-Host "[1/4] 正在创建 2GB 动态扩展 VHDX: $VhdxPath ..." -ForegroundColor Cyan
    # 优先使用 Hyper-V/Storage Cmdlet，若系统未安装 Hyper-V 模块则回退 diskpart
    if (Get-Command New-VHD -ErrorAction SilentlyContinue) {
        New-VHD -Path $VhdxPath -SizeBytes $SizeBytes -Dynamic | Out-Null
        $disk = Mount-VHD -Path $VhdxPath -PassThru | Get-Disk
        Initialize-Disk -Number $disk.Number -PartitionStyle GPT -PassThru | Out-Null
        $part = New-Partition -DiskNumber $disk.Number -UseMaximumSize -DriveLetter $DriveLetter
        Format-Volume -Partition $part -FileSystem NTFS -NewFileSystemLabel $VolumeLabel -Confirm:$false | Out-Null
    } else {
        $sizeMB = [int]($SizeBytes / 1MB)
        $dpScript = @"
create vdisk file="$VhdxPath" maximum=$sizeMB type=expandable
select vdisk file="$VhdxPath"
attach vdisk
convert gpt
create partition primary
format fs=ntfs label="$VolumeLabel" quick
assign letter=$DriveLetter
"@
        $tmpFile = Join-Path $env:TEMP "dimensionlog_diskpart.txt"
        Set-Content -Path $tmpFile -Value $dpScript -Encoding ASCII
        diskpart /s $tmpFile
        Remove-Item $tmpFile -Force -ErrorAction SilentlyContinue
    }
}

$dataRoot = "${DriveLetter}:\DimensionLog_Data"
foreach ($sub in @("active", "prev_month", "archive")) {
    New-Item -ItemType Directory -Path (Join-Path $dataRoot $sub) -Force | Out-Null
}

Write-Host ""
Write-Host "=====================================================" -ForegroundColor Green
Write-Host " 独立数据分区挂载完成！" -ForegroundColor Green
Write-Host " 数据目录: $dataRoot" -ForegroundColor Green
Write-Host " 请在 次元记录 -> 壁纸/WE联动 -> 独立分区与热键 中" -ForegroundColor White
Write-Host " 将独立数据分区路径设置为: $dataRoot" -ForegroundColor Yellow
Write-Host "=====================================================" -ForegroundColor Green
Pause
