"""基于 QPainter 自绘的 24 小时柱状图、整月每日趋势折线图及多模型 5h/周/月独立进度卡片。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ui import format_tokens, format_tokens_exact


class HourlyBarChart(QWidget):
    """近 24 小时每小时 Token 消耗柱状图（自绘 + 鼠标悬浮详情）。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._data: List[Dict[str, Any]] = []
        self._accent = QColor("#38BDF8")
        self._hover_idx: int = -1
        self._bar_rects: List[QRectF] = []
        self.setMinimumHeight(185)
        self.setMouseTracking(True)

    def set_data(self, hourly_data: List[Dict[str, Any]], accent_hex: str = "#38BDF8") -> None:
        self._data = hourly_data or []
        self._accent = QColor(accent_hex)
        self._hover_idx = -1
        self.update()

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover_idx = -1
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802
        pos = event.position()
        hit = -1
        for i, rect in enumerate(self._bar_rects):
            hit_rect = QRectF(rect.x() - 2, 16, rect.width() + 4, self.height() - 38)
            if hit_rect.contains(pos):
                hit = i
                break
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()
        if 0 <= hit < len(self._data):
            item = self._data[hit]
            lines = [
                f"时段: {item.get('date_hour', item.get('label', ''))}",
                f"总消耗: {format_tokens_exact(item.get('total', 0))} tokens",
                f"输入: {format_tokens_exact(item.get('input', 0))}  |  输出: {format_tokens_exact(item.get('output', 0))}",
            ]
            by_model = item.get("by_model") or {}
            if by_model:
                top_m = sorted(by_model.items(), key=lambda kv: kv[1], reverse=True)[:4]
                lines.append("— 模型分布 —")
                for m_name, m_val in top_m:
                    lines.append(f"  {m_name}: {format_tokens_exact(m_val)}")
            QToolTip.showText(event.globalPosition().toPoint(), "\n".join(lines), self)
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        left, right, top, bottom = 46, 12, 16, 26
        plot_w = max(10, w - left - right)
        plot_h = max(10, h - top - bottom)

        # Y 轴与网格
        values = [int(d.get("total", 0)) for d in self._data]
        max_val = max(values) if values else 0
        scale_max = max(max_val * 1.15, 100.0)

        grid_pen = QPen(QColor(255, 255, 255, 22), 1)
        label_font = QFont("Microsoft YaHei UI", 8)
        painter.setFont(label_font)

        for step in range(4):
            ratio = step / 3.0
            y = top + plot_h - ratio * plot_h
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(left, y), QPointF(left + plot_w, y))

            painter.setPen(QColor(180, 195, 220, 165))
            val_text = format_tokens(scale_max * ratio)
            painter.drawText(QRectF(0, y - 8, left - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val_text)

        self._bar_rects = []
        count = len(self._data)
        if count == 0:
            painter.setPen(QColor(180, 195, 220, 140))
            painter.drawText(QRectF(left, top, plot_w, plot_h), Qt.AlignmentFlag.AlignCenter, "暂无近 24 小时数据")
            return

        slot_w = plot_w / count
        bar_w = max(4.0, slot_w * 0.58)
        peak_val = max(values) if values else 0

        for idx, item in enumerate(self._data):
            val = int(item.get("total", 0))
            cx = left + (idx + 0.5) * slot_w
            bar_h = (val / scale_max) * plot_h if val > 0 else 2.0
            bar_h = max(2.0 if val > 0 else 1.5, bar_h)
            rect = QRectF(cx - bar_w / 2, top + plot_h - bar_h, bar_w, bar_h)
            self._bar_rects.append(rect)

            is_hover = idx == self._hover_idx
            is_peak = val > 0 and val == peak_val

            if is_hover:
                painter.fillRect(
                    QRectF(left + idx * slot_w, top, slot_w, plot_h),
                    QColor(255, 255, 255, 16),
                )

            grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            if val <= 0:
                grad.setColorAt(0.0, QColor(255, 255, 255, 35))
                grad.setColorAt(1.0, QColor(255, 255, 255, 15))
            elif is_hover or is_peak:
                top_c = QColor("#7DD3FC") if is_hover else QColor("#F59E0B")
                bot_c = QColor(self._accent)
                bot_c.setAlpha(200)
                grad.setColorAt(0.0, top_c)
                grad.setColorAt(1.0, bot_c)
            else:
                top_c = QColor(self._accent)
                top_c.setAlpha(235)
                bot_c = QColor(self._accent).darker(145)
                bot_c.setAlpha(155)
                grad.setColorAt(0.0, top_c)
                grad.setColorAt(1.0, bot_c)

            path = QPainterPath()
            radius = min(4.0, bar_w / 2.0, bar_h / 2.0)
            path.addRoundedRect(rect, radius, radius)
            painter.fillPath(path, grad)

            # 每隔 4 小时绘制 X 轴标签 + 最后一个
            if idx % 4 == 0 or idx == count - 1:
                painter.setPen(QColor(180, 195, 220, 175))
                lbl = str(item.get("label", ""))[:5]
                painter.drawText(
                    QRectF(cx - 22, top + plot_h + 4, 44, 18),
                    Qt.AlignmentFlag.AlignCenter,
                    lbl,
                )


class DailyTrendChart(QWidget):
    """整月每日 Token 消耗折线面积图（自绘 + 鼠标十字准星提示）。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._data: List[Dict[str, Any]] = []
        self._accent = QColor("#A78BFA")
        self._hover_idx: int = -1
        self._points: List[QPointF] = []
        self.setMinimumHeight(185)
        self.setMouseTracking(True)

    def set_data(self, daily_data: List[Dict[str, Any]], accent_hex: str = "#A78BFA") -> None:
        self._data = daily_data or []
        self._accent = QColor(accent_hex)
        self._hover_idx = -1
        self.update()

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover_idx = -1
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802
        pos = event.position()
        hit = -1
        best_dist = 18.0
        for i, pt in enumerate(self._points):
            dist = abs(pos.x() - pt.x())
            if dist < best_dist:
                best_dist = dist
                hit = i
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()

        if 0 <= hit < len(self._data):
            item = self._data[hit]
            lines = [
                f"日期: {item.get('date', '')}",
                f"当日消耗: {format_tokens_exact(item.get('total', 0))} tokens",
                f"调用次数: {item.get('requests', 0)} 次  (入 {format_tokens(item.get('input', 0))} / 出 {format_tokens(item.get('output', 0))})",
            ]
            by_model = item.get("by_model") or {}
            if by_model:
                top_m = sorted(by_model.items(), key=lambda kv: kv[1], reverse=True)[:4]
                lines.append("— 模型分布 —")
                for m_name, m_val in top_m:
                    lines.append(f"  {m_name}: {format_tokens_exact(m_val)}")
            QToolTip.showText(event.globalPosition().toPoint(), "\n".join(lines), self)
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        left, right, top, bottom = 46, 14, 16, 26
        plot_w = max(10, w - left - right)
        plot_h = max(10, h - top - bottom)

        values = [int(d.get("total", 0)) for d in self._data]
        max_val = max(values) if values else 0
        scale_max = max(max_val * 1.15, 100.0)

        grid_pen = QPen(QColor(255, 255, 255, 22), 1)
        painter.setFont(QFont("Microsoft YaHei UI", 8))

        for step in range(4):
            ratio = step / 3.0
            y = top + plot_h - ratio * plot_h
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(left, y), QPointF(left + plot_w, y))
            painter.setPen(QColor(180, 195, 220, 165))
            painter.drawText(
                QRectF(0, y - 8, left - 6, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                format_tokens(scale_max * ratio),
            )

        self._points = []
        count = len(self._data)
        if count == 0:
            painter.setPen(QColor(180, 195, 220, 140))
            painter.drawText(QRectF(left, top, plot_w, plot_h), Qt.AlignmentFlag.AlignCenter, "暂无本月每日数据")
            return

        step_x = plot_w / max(1, count - 1)
        for i, item in enumerate(self._data):
            val = int(item.get("total", 0))
            x = left + i * step_x
            y = top + plot_h - (val / scale_max) * plot_h
            self._points.append(QPointF(x, y))

        # 面积渐变填充
        area_path = QPainterPath()
        area_path.moveTo(QPointF(self._points[0].x(), top + plot_h))
        for pt in self._points:
            area_path.lineTo(pt)
        area_path.lineTo(QPointF(self._points[-1].x(), top + plot_h))
        area_path.closeSubpath()

        area_grad = QLinearGradient(0, top, 0, top + plot_h)
        c1 = QColor(self._accent)
        c1.setAlpha(105)
        c2 = QColor(self._accent)
        c2.setAlpha(8)
        area_grad.setColorAt(0.0, c1)
        area_grad.setColorAt(1.0, c2)
        painter.fillPath(area_path, area_grad)

        # 主折线
        line_path = QPainterPath()
        line_path.moveTo(self._points[0])
        for pt in self._points[1:]:
            line_path.lineTo(pt)
        line_pen = QPen(self._accent, 2.2)
        line_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        line_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(line_pen)
        painter.drawPath(line_path)

        # 数据点与悬浮准星
        for i, pt in enumerate(self._points):
            val = int(self._data[i].get("total", 0))
            if i == self._hover_idx:
                cross_pen = QPen(QColor(255, 255, 255, 90), 1, Qt.PenStyle.DashLine)
                painter.setPen(cross_pen)
                painter.drawLine(QPointF(pt.x(), top), QPointF(pt.x(), top + plot_h))
                painter.setPen(QPen(QColor("#FFFFFF"), 2))
                painter.setBrush(self._accent)
                painter.drawEllipse(pt, 4.8, 4.8)
            elif val > 0:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self._accent.lighter(120))
                painter.drawEllipse(pt, 2.6, 2.6)

            day_num = int(self._data[i].get("day", i + 1))
            if day_num in (1, 5, 10, 15, 20, 25, count):
                painter.setPen(QColor(180, 195, 220, 175))
                painter.drawText(
                    QRectF(pt.x() - 16, top + plot_h + 4, 32, 18),
                    Qt.AlignmentFlag.AlignCenter,
                    f"{day_num}日",
                )


class _MiniProgressBar(QWidget):
    """自绘圆角渐变进度条，用于展示 5h / 周 / 月消耗占比。"""

    def __init__(self, color_hex: str, ratio: float, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._color = QColor(color_hex)
        self._ratio = max(0.0, min(1.0, float(ratio)))
        self.setFixedHeight(7)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        bg_path = QPainterPath()
        bg_path.addRoundedRect(r, 3.5, 3.5)
        p.fillPath(bg_path, QColor(255, 255, 255, 26))

        if self._ratio > 0:
            fw = max(6.0, self.width() * self._ratio)
            fg_rect = QRectF(0, 0, min(self.width(), fw), self.height())
            fg_path = QPainterPath()
            fg_path.addRoundedRect(fg_rect, 3.5, 3.5)
            grad = QLinearGradient(fg_rect.topLeft(), fg_rect.topRight())
            grad.setColorAt(0.0, self._color)
            grad.setColorAt(1.0, self._color.lighter(130))
            p.fillPath(fg_path, grad)


class ModelUsageCard(QFrame):
    """单个 AI 模型的 5 小时 / 周量 / 月量独立进度卡片。"""

    clicked = pyqtSignal(str)

    def __init__(
        self,
        item: Dict[str, Any],
        quotas: Dict[str, int],
        selected: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.model_name = str(item.get("model", "Unknown"))
        color = str(item.get("color", "#38BDF8"))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        border_color = color if selected else "rgba(255, 255, 255, 34)"
        bg_color = "rgba(255, 255, 255, 24)" if selected else "rgba(18, 25, 42, 145)"
        self.setStyleSheet(
            f"""
            QFrame#ModelUsageCard {{
                background-color: {bg_color};
                border: 1px solid {border_color};
                border-radius: 14px;
            }}
            QFrame#ModelUsageCard:hover {{
                background-color: rgba(255, 255, 255, 28);
                border: 1px solid {color};
            }}
            """
        )
        self.setObjectName("ModelUsageCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        # 头部：色点 + 模型名 + 占比标签
        header = QHBoxLayout()
        header.setSpacing(8)

        dot = QLabel("●")
        dot.setStyleSheet(f"color: {color}; font-size: 12px; background: transparent;")
        header.addWidget(dot)

        name_lbl = QLabel(self.model_name)
        name_lbl.setStyleSheet("color: #F8FAFC; font-size: 13px; font-weight: 700; background: transparent;")
        header.addWidget(name_lbl, 1)

        share_lbl = QLabel(f"{item.get('share_pct', 0.0):.1f}%")
        share_lbl.setStyleSheet(
            f"color: {color}; background-color: rgba(255,255,255,18); "
            "border-radius: 8px; padding: 2px 7px; font-size: 11px; font-weight: 600;"
        )
        header.addWidget(share_lbl)
        layout.addLayout(header)

        q_5h = max(1, int(quotas.get("5h", 200_000)))
        q_wk = max(1, int(quotas.get("week", 2_000_000)))
        q_mo = max(1, int(quotas.get("month", 8_000_000)))

        v_5h = int(item.get("last_5h", 0))
        v_wk = int(item.get("week", 0))
        v_mo = int(item.get("month", 0))

        self._add_metric_row(layout, "5小时", v_5h, v_5h / max(q_5h, v_5h), color)
        self._add_metric_row(layout, "近7天周量", v_wk, v_wk / max(q_wk, v_wk), color)
        self._add_metric_row(layout, "本月总量", v_mo, v_mo / max(q_mo, v_mo), color)

        # 底部次要元信息：估算花费、缓存命中率 & 上月/调用次数
        prev_m = int(item.get("prev_month", 0))
        reqs = int(item.get("month_requests", 0))
        cost_str = str(item.get("month_cost_str") or "")
        hit_rate = float(item.get("cache_hit_rate") or 0.0)
        parts = []
        if cost_str:
            parts.append(f"约 {cost_str}")
        if hit_rate > 0:
            parts.append(f"缓存 {hit_rate:.0f}%")
        parts.append(f"{reqs} 次")
        parts.append(f"上月 {format_tokens(prev_m)}")
        footer = QLabel("  ·  ".join(parts))
        footer.setStyleSheet("color: rgba(203, 213, 225, 185); font-size: 11px; background: transparent;")
        layout.addWidget(footer)

    @staticmethod
    def _add_metric_row(parent_layout: QVBoxLayout, label: str, value: int, ratio: float, color: str) -> None:
        row = QHBoxLayout()
        row.setSpacing(6)
        l_lbl = QLabel(label)
        l_lbl.setStyleSheet("color: rgba(226, 232, 240, 195); font-size: 11px; background: transparent;")
        v_lbl = QLabel(format_tokens(value))
        v_lbl.setToolTip(f"{format_tokens_exact(value)} tokens")
        v_lbl.setStyleSheet("color: #F8FAFC; font-size: 12px; font-weight: 600; background: transparent;")
        row.addWidget(l_lbl)
        row.addStretch(1)
        row.addWidget(v_lbl)
        parent_layout.addLayout(row)
        parent_layout.addWidget(_MiniProgressBar(color, ratio))

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.model_name)
        super().mousePressEvent(event)


class MonthlyCompareChart(QWidget):
    """记录以来的所有月份对比柱状图（点击任意柱子选中该月查看对比）。"""

    month_selected = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._items: List[Dict[str, Any]] = []
        self._selected_month: str = ""
        self._hover_idx: int = -1
        self._slot_rects: List[QRectF] = []
        self.setMinimumHeight(195)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_data(self, months_data: List[Dict[str, Any]], selected_month: str = "") -> None:
        self._items = months_data or []
        if selected_month:
            self._selected_month = selected_month
        elif self._items:
            self._selected_month = str(self._items[-1].get("month", ""))
        self._hover_idx = -1
        self.update()

    def set_selected_month(self, month_key: str) -> None:
        self._selected_month = month_key
        self.update()

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover_idx = -1
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802
        pos = event.position()
        hit = -1
        for i, rect in enumerate(self._slot_rects):
            if rect.contains(pos):
                hit = i
                break
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()
        if 0 <= hit < len(self._items):
            it = self._items[hit]
            mom = it.get("mom_pct")
            mom_s = f"{'+' if mom >= 0 else ''}{mom:.1f}%" if mom is not None else "首个记录月"
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"{it['month']} ({it.get('status', '')})\n"
                f"总消耗: {format_tokens_exact(it.get('total_tokens', 0))} tokens\n"
                f"估算花费: {it.get('cost_str', '')}  |  较上月: {mom_s}\n"
                f"点击查看该月详细模型占比",
                self,
            )
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            for i, rect in enumerate(self._slot_rects):
                if rect.contains(pos) and i < len(self._items):
                    mk = str(self._items[i].get("month", ""))
                    self._selected_month = mk
                    self.update()
                    self.month_selected.emit(mk)
                    return
        super().mousePressEvent(event)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        left, right, top, bottom = 18, 18, 28, 44
        plot_w = max(10, w - left - right)
        plot_h = max(10, h - top - bottom)

        self._slot_rects = []
        n = len(self._items)
        if n == 0:
            p.setPen(QColor(148, 163, 184, 180))
            p.setFont(QFont("Microsoft YaHei UI", 10))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, "暂无历史月度记录")
            return

        # 底部基线
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.drawLine(QPointF(left, top + plot_h), QPointF(left + plot_w, top + plot_h))

        values = [int(it.get("total_tokens", 0)) for it in self._items]
        max_val = max(values) if values else 1
        scale_max = max(max_val * 1.12, 1.0)

        slot_w = plot_w / n
        bar_w = min(64.0, max(22.0, slot_w * 0.44))

        for i, it in enumerate(self._items):
            mk = str(it.get("month", ""))
            val = int(it.get("total_tokens", 0))
            is_sel = mk == self._selected_month
            is_hov = i == self._hover_idx

            slot_rect = QRectF(left + i * slot_w, top - 16, slot_w, plot_h + bottom + 10)
            self._slot_rects.append(slot_rect)

            if is_sel or is_hov:
                hl = QPainterPath()
                hl.addRoundedRect(
                    QRectF(left + i * slot_w + 4, top - 18, slot_w - 8, plot_h + bottom + 12),
                    10.0,
                    10.0,
                )
                p.fillPath(hl, QColor(56, 189, 248, 36 if is_sel else 18))
                if is_sel:
                    p.setPen(QPen(QColor(56, 189, 248, 130), 1.0))
                    p.drawPath(hl)

            cx = left + (i + 0.5) * slot_w
            bar_h = max(10.0, (val / scale_max) * plot_h) if val > 0 else 4.0
            bar_rect = QRectF(cx - bar_w / 2, top + plot_h - bar_h, bar_w, bar_h)

            grad = QLinearGradient(bar_rect.topLeft(), bar_rect.bottomLeft())
            if is_sel:
                grad.setColorAt(0.0, QColor("#38BDF8"))
                grad.setColorAt(1.0, QColor("#6366F1"))
            elif is_hov:
                grad.setColorAt(0.0, QColor("#7DD3FC"))
                grad.setColorAt(1.0, QColor("#3B82F6"))
            else:
                grad.setColorAt(0.0, QColor(148, 163, 184, 185))
                grad.setColorAt(1.0, QColor(71, 85, 105, 160))

            bpath = QPainterPath()
            bpath.addRoundedRect(bar_rect, 7.0, 7.0)
            p.fillPath(bpath, grad)

            # 柱顶数值
            p.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold if is_sel else QFont.Weight.Normal))
            p.setPen(QColor("#F8FAFC" if is_sel else "#CBD5E1"))
            p.drawText(
                QRectF(cx - slot_w / 2, bar_rect.top() - 20, slot_w, 18),
                Qt.AlignmentFlag.AlignCenter,
                format_tokens(val),
            )

            # 底部月份与状态
            p.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold if is_sel else QFont.Weight.Normal))
            p.setPen(QColor("#7DD3FC" if is_sel else "#E2E8F0"))
            p.drawText(
                QRectF(cx - slot_w / 2, top + plot_h + 5, slot_w, 17),
                Qt.AlignmentFlag.AlignCenter,
                mk,
            )
            p.setFont(QFont("Microsoft YaHei UI", 8))
            p.setPen(QColor("#94A3B8"))
            p.drawText(
                QRectF(cx - slot_w / 2, top + plot_h + 22, slot_w, 15),
                Qt.AlignmentFlag.AlignCenter,
                str(it.get("status", "")),
            )
