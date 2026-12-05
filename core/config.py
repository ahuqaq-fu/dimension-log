"""配置管理与独立数据分区目录解析。"""

from __future__ import annotations

import hashlib
import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict


DEFAULT_MODEL_COLORS: Dict[str, str] = {
    "Antigravity": "#38BDF8",
    "Gemini CLI": "#60A5FA",
    "DSH": "#8B5CF6",
    "DSH-Hub": "#A78BFA",
    "Codex": "#10B981",
    "Copilot": "#2DD4BF",
    "OpenCode": "#F472B6",
    "Claude Code": "#F59E0B",
    "Cursor": "#3B82F6",
    "Cline": "#FB923C",
    "Roo Code": "#F97316",
    "Kilo Code": "#EAB308",
    "Windsurf": "#06B6D4",
    "Continue": "#22C55E",
    "Aider": "#84CC16",
    "OpenClaw": "#EC4899",
    "LM Studio": "#6366F1",
    "WorkBuddy": "#22D3EE",
    "Ollama": "#94A3B8",
    # ---- 模型家族配色（get_model_color 按子串匹配，通用名必须排在具体名之后）----
    "GPT-OSS": "#FDBA74",
    "GPT-6": "#10B981",
    "GPT-5": "#10B981",
    "GPT-4o": "#10B981",
    "GPT-4.5": "#6EE7B7",
    "GPT-4.1": "#34D399",
    "GPT-4": "#059669",
    "GPT-3.5": "#A7F3D0",
    "o3": "#059669",
    "o4-mini": "#14B8A6",
    "o1": "#0F766E",
    "Claude": "#F59E0B",
    "Gemini": "#38BDF8",
    "Gemma": "#4ADE80",
    "LearnLM": "#CBD5E1",
    "DeepSeek": "#8B5CF6",
    "Qwen": "#EC4899",
    "QVQ": "#F0ABFC",
    "MiniMax": "#F43F5E",
    "GLM": "#14B8A6",
    "Kimi": "#F43F5E",
    "Moonshot": "#FB7185",
    "Doubao": "#0EA5E9",
    "Hunyuan": "#06B6D4",
    "Grok": "#A3E635",
    "Llama": "#818CF8",
    "Phi-4": "#38BDF8",
    "Phi-3": "#7DD3FC",
    "Mistral": "#FB7185",
    "Mixtral": "#FDA4AF",
    "Magistral": "#F9A8D4",
    "Codestral": "#FBCFE8",
    "Nova": "#FBBF24",
    "Command": "#93C5FD",
    "Cohere": "#60A5FA",
    "Jamba": "#FACC15",
    "ERNIE": "#F87171",
    "Wenxin": "#FCA5A5",
    "Baichuan": "#FDBA74",
    "InternLM": "#A5B4FC",
    "SenseNova": "#C4B5FD",
    "Reka": "#86EFAC",
    "Composer": "#D8B4FE",
    "Embedding": "#94A3B8",
}

FALLBACK_PALETTE = [
    "#38BDF8",
    "#34D399",
    "#F59E0B",
    "#A78BFA",
    "#F472B6",
    "#2DD4BF",
    "#FB7185",
    "#818CF8",
    "#FBBF24",
    "#4ADE80",
]


def get_app_root() -> Path:
    """解析应用根目录（兼容源码运行与 PyInstaller 独立 EXE 冻结模式）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def default_config(app_root: Path | None = None) -> Dict[str, Any]:
    root = app_root or get_app_root()
    default_partition = root / "Partition_Data"
    return {
        "data_partition_path": str(default_partition),
        "api_host": "127.0.0.1",
        "api_port": 18765,
        "hotkey_mode": "win_space",  # "win_space" | "alt_space"
        "dock_position": {"x": None, "y": None},
        "dock_pinned_to_taskbar": True,
        "dock_locked": True,
        "show_taskbar_capsule": True,
        "dock_hover_delay_ms": 500,
        "dashboard_geometry": {"x": None, "y": None, "w": 1180, "h": 760},
        "wallpaper_mode": "wallpaper_engine",  # "wallpaper_engine" | "system" | "custom"
        "custom_wallpaper_path": "",
        "wallpaper_blur_radius": 18,
        "wallpaper_overlay_alpha": 150,
        "wallpaper_sync_desktop": True,
        "flyout_wallpaper_mode": "wallpaper_engine",  # "wallpaper_engine" | "follow_dashboard" | "custom" | "solid"
        "flyout_custom_wallpaper_path": "",
        "flyout_blur_radius": 12,
        "flyout_overlay_alpha": 132,
        "we_exe_path": "",
        "we_workshop_dir": "",
        "we_current_wallpaper_project": "",
        "we_current_wallpaper_preview": "",
        "model_colors": deepcopy(DEFAULT_MODEL_COLORS),
        "model_quotas": {
            "5h": 200_000,
            "week": 2_000_000,
            "month": 8_000_000,
        },
        "pricing": {
            "currency": "CNY",  # "CNY" | "USD"
            "usd_to_cny": 7.25,
            "daily_budget_cny": 0.0,  # >0 时启用每日花费预警
            "monthly_budget_cny": 0.0,  # >0 时启用月度花费预警
            "custom_prices": {},
        },
        "collectors": {
            "enabled": True,
            "poll_interval_sec": 15,
            "antigravity": True,
            "gemini_cli": True,
            "dsh": True,
            "codex": True,
            "copilot": True,
            "opencode": True,
            "claude_code": True,
            "cursor": True,
            "cline_roo_kilo": True,
            "windsurf": True,
            "continue_dev": True,
            "aider": True,
            "openclaw": True,
            "lmstudio": True,
            "workbuddy": True,
        },
    }


class ConfigManager:
    """负责 config.json 的持久化读写与独立分区目录结构初始化。"""

    def __init__(self, app_root: Path | str | None = None) -> None:
        self.app_root = Path(app_root) if app_root else get_app_root()
        self.config_path = self.app_root / "config.json"
        self.data: Dict[str, Any] = default_config(self.app_root)
        self.load()
        self.ensure_partition_dirs()

    def load(self) -> Dict[str, Any]:
        defaults = default_config(self.app_root)
        if self.config_path.exists():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    merged = deepcopy(defaults)
                    for k, v in loaded.items():
                        if isinstance(v, dict) and isinstance(merged.get(k), dict):
                            merged[k].update(v)
                        else:
                            merged[k] = v
                    self.data = merged
            except Exception:
                self.data = defaults
        else:
            self.data = defaults
            self.save()
        return self.data

    def save(self) -> None:
        self.app_root.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any, autosave: bool = True) -> None:
        self.data[key] = value
        if autosave:
            self.save()

    @property
    def partition_root(self) -> Path:
        raw = self.data.get("data_partition_path") or str(self.app_root / "Partition_Data")
        return Path(raw)

    @property
    def active_dir(self) -> Path:
        return self.partition_root / "active"

    @property
    def prev_month_dir(self) -> Path:
        return self.partition_root / "prev_month"

    @property
    def archive_dir(self) -> Path:
        return self.partition_root / "archive"

    def ensure_partition_dirs(self) -> None:
        """创建独立数据分区的 active / prev_month / archive 目录。"""
        for path in (self.partition_root, self.active_dir, self.prev_month_dir, self.archive_dir):
            path.mkdir(parents=True, exist_ok=True)

    def set_partition_path(self, new_path: str | Path) -> Path:
        target = Path(new_path)
        self.data["data_partition_path"] = str(target)
        self.ensure_partition_dirs()
        self.save()
        return target

    def get_model_color(self, model_name: str) -> str:
        colors: Dict[str, str] = self.data.setdefault("model_colors", deepcopy(DEFAULT_MODEL_COLORS))
        if model_name in colors:
            return colors[model_name]
        # 按名称模糊匹配常见前缀
        lower = model_name.lower()
        for k, v in colors.items():
            if k.lower() in lower or lower in k.lower():
                return v
        # 稳定哈希分配颜色并缓存
        digest = int(hashlib.md5(model_name.encode("utf-8")).hexdigest()[:8], 16)
        chosen = FALLBACK_PALETTE[digest % len(FALLBACK_PALETTE)]
        colors[model_name] = chosen
        return chosen
