# 次元记录 (Dimension Log) v2.7 使用说明

**次元记录 (Dimension Log)** 是一款专为 Windows 10/11 打造的桌面级 AI Token 与费用监测分析工具，部署于 `E:\次元记录\`。

## 核心特性
- **单击即唤大屏 + 单实例防多开**：左键单击系统托盘图标或任务栏悬浮胶囊即可直接唤起/切换主大屏；悬停 0.5 秒弹出快速面板；按 `Win + 空格` 全局秒唤；内置 Windows 命名互斥锁，重复点击快捷方式会自动唤起已有大屏，绝不多开重复进程。
- **清爽第一大屏 + 独立壁纸 + 统一设置中心**：
  - **主大屏顶栏**仅保留核心高频入口：`全部模型筛选`、`刷新`、`壁纸`、`历史对比`、`设置`。
  - **壁纸**独立成窗：大屏与托盘均支持实时跟随 **Wallpaper Engine** 当前正在使用的壁纸（自动监听切换），也支持「跟随系统」或各自选图。
  - **设置**一站整合：**会话明细**（逐轮下钻与缓存节省）、**导入与录入**（手动录入 + 批量 JSON/CSV 导入 + 全量同步）、**运行日志**（滚动诊断日志 + 14 大采集源状态）、**费用与采集源**、**分区与热键**。
- **15 大本机 AI 工具自动增量采集**：Antigravity、Gemini CLI、DeepSeek Harness (DSH `.zstd`)、OpenAI Codex、GitHub Copilot、OpenCode、Claude Code、Cursor、Cline / Roo / Kilo Code、Windsurf、Continue、Aider、OpenClaw、LM Studio、**WorkBuddy**，支持 Prompt Cache 命中节省估算与近两月动态模型过滤。
- **任务栏胶囊防消失**：任务栏开启自动隐藏或 Explorer 重启后，胶囊沿用最后一次可见位置并自动恢复显示，不再被系统托盘矩形带出屏幕。
- **大屏窗口控制**：顶栏新增 `最小化 / 最大化-还原 / 大屏全屏` 按钮；支持双击标题栏切换最大化、`F11` 切换全屏、`Esc` 退出全屏；从托盘唤起时自动恢复此前的最大化/全屏状态。
- **极简历史月度对比与独立数据分区**：默认数据位于 `Partition_Data/`（`active/` 按月分库、`prev_month/` 上月快照、`archive/` 上上月 SHA256 校验 ZIP 归档、`logs/` 滚动诊断日志）；大屏隐藏 15 秒后自动释放全屏壁纸缓存降低后台内存。

## 快捷操作与发布目录
- **唤起方式**：单击系统托盘图标 / 单击任务栏胶囊 / 全局热键 `Win + 空格`（可在设置中切换为 `Alt + 空格`）。
- **本地 HTTP 上报接口**：`POST http://127.0.0.1:18765/api/log`（拦截跨站 Origin，参考 [上报示例_report_token.py](scripts/上报示例_report_token.py)）。
- **独立安装包与便携包**：位于 `E:\次元记录\安装包\`，安装与卸载均严格保护 `Partition_Data/` 历史数据与 `config.json`。
- **自动化回归测试**：在 `E:\次元记录\` 下运行 `python -m unittest discover -s tests -v`。
