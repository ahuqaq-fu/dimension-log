"""次元记录 (Dimension Log) PyQt6 界面组件与绘图工具。"""

from __future__ import annotations

from PIL import Image
from PyQt6.QtGui import QImage, QPixmap


def format_tokens(value: int | float) -> str:
    """将 Token 数量格式化为紧凑易读文本。"""
    n = int(round(value or 0))
    abs_n = abs(n)
    sign = "-" if n < 0 else ""
    if abs_n >= 1_000_000_000:
        return f"{sign}{abs_n / 1_000_000_000:.2f}B"
    if abs_n >= 1_000_000:
        return f"{sign}{abs_n / 1_000_000:.2f}M"
    if abs_n >= 10_000:
        return f"{sign}{abs_n / 1_000:.1f}K"
    if abs_n >= 1_000:
        return f"{sign}{abs_n:,}"
    return f"{sign}{abs_n}"


def format_tokens_exact(value: int | float) -> str:
    return f"{int(round(value or 0)):,}"


def pil_to_qpixmap(pil_image: Image.Image) -> QPixmap:
    """将 Pillow Image (RGBA/RGB) 安全转换为 PyQt6 QPixmap。"""
    rgba = pil_image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(
        data,
        rgba.width,
        rgba.height,
        rgba.width * 4,
        QImage.Format.Format_RGBA8888,
    )
    # copy() 确保脱离局部 bytes 生命周期，避免悬空内存
    return QPixmap.fromImage(qimg.copy())
