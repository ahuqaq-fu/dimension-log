# 次元记录 (Dimension Log)

AI 多模型 Token 独立分区监测工具 —— 任务栏驻留、悬停 0.5 秒弹出快速面板，实时统计各 AI 编程助手的 Token 消耗与费用。

## 下载

最新版请到 [Releases](../../releases/latest) 页面下载：

| 文件 | 说明 |
| --- | --- |
| `DimensionLog_v2.5.2_Setup.exe` | **推荐**。Windows 图形化安装向导，无需安装 Python |
| `DimensionLog_v2.5.2_Portable.zip` | 绿色版，解压即用，不写注册表 |
| `SHA256_checksums.txt` | 校验安装包完整性 |

> 资产名使用 ASCII 命名（GitHub 会剥离文件名中的中文字符），安装后程序与快捷方式名称仍为「次元记录」。
> 系统要求：Windows 10 / 11（64 位）。首次运行如出现 SmartScreen 提示，选择「更多信息 → 仍要运行」。

## 安装说明

1. 双击 `DimensionLog_v2.5.2_Setup.exe`；
2. 选择安装目录（默认优先 `E:\次元记录`，没有 E 盘时安装到用户目录）；
3. 按需勾选：桌面快捷方式、开始菜单、开机自启、安装后立即启动；
4. 点「立即安装」。

安装完成后会在任务栏出现 ✦ 图标：悬停 0.5 秒弹出快速面板，右键或 `Win + 空格` 打开完整大屏。

## 升级与卸载

- **升级**：直接运行新版安装包覆盖安装，历史 Token 数据（`Partition_Data`）与个人配置会自动保留；
- **卸载**：运行安装目录下的 `卸载_次元记录.bat`，会清理快捷方式、开机自启和卸载注册项，并保留历史数据。

## 支持统计的来源

Antigravity / Gemini CLI / Codex / GitHub Copilot / OpenCode / Claude Code / Cursor / Cline / Roo Code / Kilo Code / Windsurf / Continue / Aider / LM Studio 等本地日志。

## 校验文件完整性

```powershell
Get-FileHash .\DimensionLog_v2.5.2_Setup.exe -Algorithm SHA256
```

将输出与 `SHA256_checksums.txt` 中的值比对即可。

## 版本

- `v2.5.2` — 当前发布版本
