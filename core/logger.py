"""轻量级滚动诊断日志模块（写入 Partition_Data/logs/dimension_log.log）。"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

_LOGGER_NAME = "DimensionLog"
_LOG_FILE_PATH: Optional[Path] = None


def init_logging(partition_root: Path) -> Path:
    """初始化滚动文件日志（单文件上限 1 MB，最多保留 3 个轮转副本）。"""
    global _LOG_FILE_PATH
    log_dir = Path(partition_root) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "dimension_log.log"
    _LOG_FILE_PATH = log_file

    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    # 避免重复挂载同一文件的 handler
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass

    handler = RotatingFileHandler(
        filename=str(log_file),
        maxBytes=1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    return log_file


def get_logger(module: str = "") -> logging.Logger:
    if module:
        return logging.getLogger(f"{_LOGGER_NAME}.{module}")
    return logging.getLogger(_LOGGER_NAME)


def get_log_file_path() -> Optional[Path]:
    return _LOG_FILE_PATH


def read_recent_logs(max_lines: int = 300) -> str:
    """读取最近 N 行诊断日志供设置页展示。"""
    p = _LOG_FILE_PATH
    if not p or not p.exists():
        return "暂无运行日志。"
    try:
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        if not lines:
            return "暂无运行日志。"
        return "\n".join(lines[-max(20, int(max_lines)):])
    except Exception as exc:
        return f"读取日志失败: {exc}"


def close_logging() -> None:
    """关闭并释放日志文件句柄（退出或切换数据分区时调用）。"""
    logger = logging.getLogger(_LOGGER_NAME)
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass


def clear_logs() -> bool:
    """清空当前日志文件。"""
    p = _LOG_FILE_PATH
    if not p:
        return False
    try:
        with p.open("w", encoding="utf-8") as fp:
            fp.write("")
        get_logger("logger").info("用户已手动清空运行日志")
        return True
    except Exception:
        return False
