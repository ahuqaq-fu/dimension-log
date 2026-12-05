"""仿 Windows 11 OneDrive 风格的托盘悬停弹出浮窗（停留 0.5s 触发）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from core.config import ConfigManager
from core.storage import TokenStorage
from core.wallpaper import WallpaperManager
from ui import format_tokens, format_tokens_exact, pil_to_qpixmap
from ui.charts import HourlyBarChart


FLYOUT_QSS = """
QWidget#TrayFlyoutRoot {
    color: #F3F4F6;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
}
QFrame#InnerCard {
    background-color: rgba(16, 22, 36, 138);
    border: 1px solid rgba(255, 255, 255, 30);
    border-radius: 12px;
}
QFrame#CompareStrip {
    background-color: rgba(15, 23, 42, 185);
    border: 1px solid rgba(34, 211, 238, 85);
    border-radius: 8px;
}
QPushButton#HeaderIconBtn {
    background: transparent;
    color: #D1D5DB;
    border: none;
    border-radius: 6px;
    font-size: 15px;
    padding: 4px 6px;
}
QPushButton#HeaderIconBtn:hover {
    background-color: rgba(255, 255, 255, 20);
    color: #FFFFFF;
}
QPushButton#PrevTogglePill {
    background-color: rgba(34, 211, 238, 28);
    color: #22D3EE;
    border: 1px solid rgba(34, 211, 238, 80);
    border-radius: 7px;
    padding: 3px 8px;
    font-size: 11px;
    font-weight: 700;
}
QPushButton#PrevTogglePill:hover {
    background-color: rgba(34, 211, 238, 48);
}
QPushButton#CyanPrimaryBtn {
    background-color: #00F0FF;
    color: #082F49;
    border: none;
    border-radius: 6px;
    padding: 9px 18px;
    font-size: 13px;
    font-weight: 800;
}
QPushButton#CyanPrimaryBtn:hover {
    background-color: #38F6FF;
}
QPushButton#CyanPrimaryBtn:pressed {
    background-color: #06D6E8;
}
QPushButton#LinkBtn {
    background: transparent;
    color: #22D3EE;
    border: none;
    font-size: 12px;
    font-weight: 600;
    padding: 2px 6px;
}
QPushButton#LinkBtn:hover {
    color: #67E8F9;
    text-decoration: underline;
}
QPushButton#BottomNavBtn {
    background: transparent;
    color: #E5E7EB;
    border: none;
    border-radius: 8px;
    padding: 8px 4px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#BottomNavBtn:hover {
    background-color: rgba(255, 255, 255, 16);
    color: #FFFFFF;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollBar:vertical {
    background: rgba(255, 255, 255, 10);
    width: 5px;
    border-radius: 2px;
}
QScrollBar::handle:vertical {
    background: rgba(156, 163, 175, 110);
    border-radius: 2px;
    min-height: 20px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


class _ModelMiniRow(QFrame):
    """浮窗内单个 AI 模型的紧凑 5h / 周 / 月进度行。"""

    def __init__(self, item: Dict[str, Any], max_month: int, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        color = str(item.get("color", "#38BDF8"))
        name = str(item.get("model", "Unknown"))
        v_5h = int(item.get("last_5h", 0))
        v_wk = int(item.get("week", 0))
        v_mo = int(item.get("month", 0))
        ratio = (v_mo / max(1, max_month)) if max_month > 0 else 0.0

        self.setStyleSheet(
            "QFrame { background-color: rgba(255, 255, 255, 10); border-radius: 7px; }"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(9, 6, 9, 6)
        lay.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(6)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {color}; font-size: 10px; background: transparent;")
        lbl_name = QLabel(name)
        lbl_name.setStyleSheet("color: #F3F4F6; font-size: 12px; font-weight: 700; background: transparent;")
        lbl_mo = QLabel(format_tokens(v_mo))
        lbl_mo.setToolTip(f"本月: {format_tokens_exact(v_mo)} tokens")
        lbl_mo.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 700; background: transparent;")
        top.addWidget(dot)
        top.addWidget(lbl_name, 1)
        top.addWidget(lbl_mo)
        lay.addLayout(top)

        # 进度条 + 5h/周量/费用说明
        bot = QHBoxLayout()
        bot.setSpacing(8)
        cost_s = str(item.get("month_cost_str") or "")
        hit_r = float(item.get("cache_hit_rate") or 0.0)
        sub_txt = f"5h: {format_tokens(v_5h)}  ·  周: {format_tokens(v_wk)}"
        if cost_s:
            sub_txt += f"  ·  {cost_s}"
        sub = QLabel(sub_txt)
        sub.setStyleSheet("color: #9CA3AF; font-size: 10px; background: transparent;")
        pct_txt = f"缓存{hit_r:.0f}%" if hit_r > 0 else f"{item.get('share_pct', 0.0):.1f}%"
        pct = QLabel(pct_txt)
        pct.setStyleSheet("color: #9CA3AF; font-size: 10px; background: transparent;")
        bot.addWidget(sub, 1)
        bot.addWidget(pct)
        lay.addLayout(bot)

        bar_bg = QFrame()
        bar_bg.setFixedHeight(4)
        bar_bg.setStyleSheet("background-color: rgba(255, 255, 255, 22); border-radius: 2px;")
        bar_lay = QHBoxLayout(bar_bg)
        bar_lay.setContentsMargins(0, 0, 0, 0)
        bar_lay.setSpacing(0)
        fill = QFrame()
        fill.setFixedHeight(4)
        fill.setStyleSheet(f"background-color: {color}; border-radius: 2px;")
        fill_weight = max(2, int(round(ratio * 100))) if v_mo > 0 else 0
        if fill_weight > 0:
            bar_lay.addWidget(fill, fill_weight)
        if 100 - fill_weight > 0:
            bar_lay.addStretch(100 - fill_weight)
        lay.addWidget(bar_bg)


class TrayFlyoutWindow(QWidget):
    """仿 OneDrive 弹出面板的次元记录快速预览浮窗。"""

    open_dashboard = pyqtSignal()
    open_sessions = pyqtSignal()
    open_record = pyqtSignal()
    open_wallpaper = pyqtSignal()
    open_settings = pyqtSignal()
    open_archive = pyqtSignal()
    sync_requested = pyqtSignal()

    def __init__(
        self,
        config: ConfigManager,
        storage: TokenStorage,
        app_icon: Optional[QIcon] = None,
        wallpaper_mgr: Optional[WallpaperManager] = None,
    ) -> None:
        super().__init__()
        self.config = config
        self.storage = storage
        self.wallpaper_mgr = wallpaper_mgr
        self._app_icon = app_icon
        self._compare_visible = False
        self._menu_open = False
        self._latest_stats: Dict[str, Any] = {}
        self._backdrop_pixmap: Optional[QPixmap] = None
        self._active_anchor: Optional[QRect] = None

        self.setObjectName("TrayFlyoutRoot")
        self.setWindowTitle("次元记录 · 快速面板")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(406)
        self.setMinimumHeight(495)
        self.setMaximumHeight(640)
        self.setStyleSheet(FLYOUT_QSS)

        self._fade_anim = QPropertyAnimation(self, b"windowOpacity")
        self._fade_anim.setDuration(150)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._init_ui()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 10)
        root.setSpacing(10)

        # 1. 顶部标题区（对齐 OneDrive 顶栏样式）
        header_row = QHBoxLayout()
        header_row.setSpacing(10)

        icon_lbl = QLabel()
        icon_lbl.setFixedSize(26, 26)
        if self._app_icon and not self._app_icon.isNull():
            icon_lbl.setPixmap(self._app_icon.pixmap(26, 26))
        else:
            icon_lbl.setText("✦")
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_lbl.setStyleSheet("color: #38BDF8; font-size: 18px; font-weight: 800;")
        header_row.addWidget(icon_lbl)

        title_lbl = QLabel("次元记录 - AI Token")
        title_lbl.setStyleSheet("color: #FFFFFF; font-size: 14px; font-weight: 700;")
        header_row.addWidget(title_lbl, 1)

        btn_sync = QPushButton("↻")
        btn_sync.setObjectName("HeaderIconBtn")
        btn_sync.setToolTip("立即同步 Antigravity / Gemini / DSH")
        btn_sync.clicked.connect(self._on_sync_click)
        header_row.addWidget(btn_sync)

        btn_cfg = QPushButton("⚙")
        btn_cfg.setObjectName("HeaderIconBtn")
        btn_cfg.setToolTip("打开设置（会话明细 / 导入 / 日志 / 采集源）")
        btn_cfg.clicked.connect(lambda: (self.hide(), self.open_settings.emit()))
        header_row.addWidget(btn_cfg)

        root.addLayout(header_row)

        # 状态副标题行（绿色勾选圆点）
        status_row = QHBoxLayout()
        status_row.setSpacing(7)
        check_dot = QLabel("✓")
        check_dot.setFixedSize(16, 16)
        check_dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        check_dot.setStyleSheet(
            "background-color: #22C55E; color: #052E16; border-radius: 8px; font-size: 10px; font-weight: 900;"
        )
        self.status_text = QLabel("已实时同步 · 14 大本地 AI 工具")
        self.status_text.setStyleSheet("color: #D1D5DB; font-size: 12px;")
        status_row.addWidget(check_dot)
        status_row.addWidget(self.status_text, 1)
        root.addLayout(status_row)

        # 2. 中央深色卡片（对齐 OneDrive 中间内容卡片）
        card = QFrame()
        card.setObjectName("InnerCard")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(14, 12, 14, 12)
        card_lay.setSpacing(9)

        # 卡片顶部汇总 + 可点击上月对比按钮（次要指标独立占整行避免被右侧按钮截断）
        top_kpi = QHBoxLayout()
        top_kpi.setSpacing(8)
        kpi_left = QVBoxLayout()
        kpi_left.setSpacing(2)
        self.month_title = QLabel("本月总消耗")
        self.month_title.setStyleSheet("color: #CBD5E1; font-size: 11px; font-weight: 600; background: transparent;")
        self.month_val = QLabel("0")
        self.month_val.setStyleSheet("color: #FFFFFF; font-size: 22px; font-weight: 800; background: transparent;")
        kpi_left.addWidget(self.month_title)
        kpi_left.addWidget(self.month_val)
        top_kpi.addLayout(kpi_left, 1)

        self.prev_pill_btn = QPushButton("上月 0 ▾")
        self.prev_pill_btn.setObjectName("PrevTogglePill")
        self.prev_pill_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_pill_btn.clicked.connect(self._toggle_compare)
        top_kpi.addWidget(self.prev_pill_btn, 0, Qt.AlignmentFlag.AlignTop)
        card_lay.addLayout(top_kpi)

        self.today_sub = QLabel("今日 0  ·  缓存 0%  ·  0/m")
        self.today_sub.setStyleSheet("color: #CBD5E1; font-size: 11px; background: transparent;")
        card_lay.addWidget(self.today_sub)

        # 可折叠的上个月对比条
        self.compare_strip = QFrame()
        self.compare_strip.setObjectName("CompareStrip")
        self.compare_strip.setVisible(False)
        cs_lay = QVBoxLayout(self.compare_strip)
        cs_lay.setContentsMargins(10, 7, 10, 7)
        cs_lay.setSpacing(3)
        self.compare_lbl = QLabel("上月对比加载中...")
        self.compare_lbl.setWordWrap(True)
        self.compare_lbl.setStyleSheet("color: #E0F2FE; font-size: 11px;")
        cs_lay.addWidget(self.compare_lbl)
        card_lay.addWidget(self.compare_strip)

        # 迷你 24 小时柱状图
        chart_lbl = QLabel("近 24 小时每小时 Token 消耗")
        chart_lbl.setStyleSheet("color: #D1D5DB; font-size: 11px; font-weight: 600;")
        card_lay.addWidget(chart_lbl)

        self.mini_hourly = HourlyBarChart()
        self.mini_hourly.setFixedHeight(106)
        card_lay.addWidget(self.mini_hourly)

        # 多模型 5h / 周 / 月独立列表（占满卡片下方空间，彻底避免按钮遮挡）
        models_head = QHBoxLayout()
        models_lbl = QLabel("各 AI 模型用量（5h / 周 / 月）")
        models_lbl.setStyleSheet("color: #D1D5DB; font-size: 11px; font-weight: 600;")
        models_hint = QLabel("单击图标唤起大屏")
        models_hint.setStyleSheet("color: #6B7280; font-size: 10px;")
        models_head.addWidget(models_lbl)
        models_head.addStretch(1)
        models_head.addWidget(models_hint)
        card_lay.addLayout(models_head)

        self.models_scroll = QScrollArea()
        self.models_scroll.setWidgetResizable(True)
        self.models_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.models_scroll.setMinimumHeight(165)
        self.models_box = QWidget()
        self.models_box.setStyleSheet("background: transparent;")
        self.models_lay = QVBoxLayout(self.models_box)
        self.models_lay.setContentsMargins(0, 0, 4, 4)
        self.models_lay.setSpacing(6)
        self.models_scroll.setWidget(self.models_box)
        card_lay.addWidget(self.models_scroll, 1)

        root.addWidget(card, 1)

        # 3. 底部横线 + 快捷操作栏（显示大屏移至右键菜单，界面更清爽无遮挡）
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background-color: rgba(255, 255, 255, 24);")
        root.addWidget(divider)

        nav_row = QHBoxLayout()
        nav_row.setContentsMargins(2, 2, 2, 0)
        nav_row.setSpacing(6)

        for emoji, text, sig in (
            ("🖥", "打开大屏", self.open_dashboard),
            ("🖼", "壁纸", self.open_wallpaper),
            ("📊", "历史对比", self.open_archive),
            ("⚙", "设置", self.open_settings),
        ):
            btn = QPushButton(f"{emoji}\n{text}")
            btn.setObjectName("BottomNavBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, s=sig: (self.hide(), s.emit()))
            nav_row.addWidget(btn, 1)

        root.addLayout(nav_row)

    def _on_sync_click(self) -> None:
        self.status_text.setText("正在同步本机 AI 会话日志...")
        self.sync_requested.emit()
        QTimer.singleShot(500, self.refresh_data)

    def _toggle_compare(self) -> None:
        self._compare_visible = not self._compare_visible
        self.compare_strip.setVisible(self._compare_visible)
        self._update_compare_text()

    def _update_compare_text(self) -> None:
        if not self._latest_stats:
            return
        prev = self._latest_stats.get("prev_month_summary", {})
        diff = int(prev.get("diff_tokens", 0))
        pct = prev.get("diff_pct")
        sign = "+" if diff >= 0 else ""
        pct_s = f"{sign}{pct:.1f}%" if pct is not None else "新增"
        lines = [
            f"本月 ({self._latest_stats.get('current_month')}) {format_tokens(self._latest_stats.get('month_total', 0))}  "
            f"vs  上月 ({prev.get('month')}) {format_tokens(prev.get('total_tokens', 0))}  [{pct_s}]"
        ]
        for c in (prev.get("per_model_compare") or [])[:3]:
            lines.append(
                f"· {c['model']}: 本月 {format_tokens(c['current_month'])} / 上月 {format_tokens(c['prev_month'])}"
            )
        self.compare_lbl.setText("\n".join(lines))

    def refresh_data(self, stats: Optional[Dict[str, Any]] = None) -> None:
        data = stats if stats is not None else self.storage.get_dashboard_stats()
        self._latest_stats = data

        self.status_text.setText("已实时同步 · 14 大本地 AI 工具")
        self.month_title.setText(
            f"{data['current_month']} 本月总消耗  ·  估算 {data.get('month_cost_str', '')}"
        )
        self.month_val.setText(format_tokens(data["month_total"]))
        self.month_val.setToolTip(
            f"{format_tokens_exact(data['month_total'])} tokens · 估算 {data.get('month_cost_str', '')}"
        )
        hit_r = float(data.get("month_cache_hit_rate", 0.0))
        rate_m = float(data.get("live_rate_tok_per_min", 0.0))
        rate_1h = float(data.get("live_rate_1h_tok_per_min", 0.0))
        r_show = rate_m if rate_m > 0 else rate_1h
        self.today_sub.setText(
            f"今日 {format_tokens(data['today_total'])} ({data.get('today_cost_str', '')}) · 缓存 {hit_r:.0f}% · {format_tokens(r_show)}/m"
        )

        prev = data["prev_month_summary"]
        arrow = "▴" if self._compare_visible else "▾"
        self.prev_pill_btn.setText(f"上月 {format_tokens(prev['total_tokens'])} {arrow}")

        self.mini_hourly.set_data(data["hourly_24h"], accent_hex="#22D3EE")

        while self.models_lay.count():
            child = self.models_lay.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        breakdown: List[Dict[str, Any]] = data.get("model_breakdown") or []
        # 严格仅展示两个月之内（本月或上月）有使用记录的模型
        active_models = [
            m for m in breakdown
            if (int(m.get("month", 0)) > 0 or int(m.get("prev_month", 0)) > 0)
        ]
        max_mo = max((int(m["month"]) for m in active_models), default=1)
        if max_mo <= 0:
            max_mo = max((int(m["prev_month"]) for m in active_models), default=1)

        if not active_models:
            empty = QLabel("近两个月暂无模型使用记录。")
            empty.setStyleSheet("color: #9CA3AF; font-size: 11px; padding: 12px;")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.models_lay.addWidget(empty)
        else:
            for item in active_models[:8]:
                self.models_lay.addWidget(_ModelMiniRow(item, max_mo))
            self.models_lay.addStretch(1)

        if self._compare_visible:
            self._update_compare_text()

    def popup_near_anchor(self, anchor_rect: Optional[QRect] = None) -> None:
        """在指定托盘图标或任务栏胶囊上方平滑弹出（完整支持多屏/负坐标与不同 DPI 缩放）。"""
        self._active_anchor = QRect(anchor_rect) if (anchor_rect and anchor_rect.isValid()) else None
        self.refresh_data()
        target_screen = None
        if anchor_rect and anchor_rect.isValid():
            target_screen = QGuiApplication.screenAt(anchor_rect.center())
        if target_screen is None:
            target_screen = QGuiApplication.screenAt(QCursor.pos())
        if target_screen is None:
            target_screen = QGuiApplication.primaryScreen()
        if not target_screen:
            self.show()
            return

        avail = target_screen.availableGeometry()
        w = self.width()
        h = min(560, max(460, avail.height() - 28))
        self.resize(w, h)

        if anchor_rect and anchor_rect.isValid() and anchor_rect.width() > 0:
            cx = anchor_rect.center().x()
            x = cx - w // 2
            # 若任务栏在顶部则贴靠下方，否则贴靠任务栏上方
            if anchor_rect.top() <= avail.top() + 12:
                y = avail.top() + 8
            else:
                y = min(anchor_rect.top() - h - 8, avail.bottom() - h - 8)
        else:
            x = avail.right() - w - 12
            y = avail.bottom() - h - 10

        # 严格钳制在当前目标屏幕的工作区边界内（兼容负坐标副屏）
        x = max(avail.left() + 8, min(avail.right() - w - 8, x))
        y = max(avail.top() + 8, min(avail.bottom() - h - 8, y))
        self.move(x, y)
        self.update_backdrop(target_screen)

        if not self.isVisible():
            self.setWindowOpacity(0.0)
            self.show()
            self.raise_()
            self._fade_anim.stop()
            self._fade_anim.setStartValue(0.0)
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.start()
        else:
            self.raise_()

    def refresh_backdrop(self) -> None:
        """壁纸设置修改后立即清除缓存并重绘托盘浮窗背景。"""
        if self.wallpaper_mgr is not None:
            self.wallpaper_mgr.invalidate_cache()
        self.update_backdrop()

    def update_backdrop(self, target_screen: Any = None) -> None:
        if self.wallpaper_mgr is None:
            self._backdrop_pixmap = None
            return
        screen = target_screen or self.screen() or QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
        if not screen:
            return
        sg = screen.geometry()
        wg = self.geometry()
        if wg.width() <= 0 or wg.height() <= 0:
            return
        img = self.wallpaper_mgr.render_flyout_backdrop(
            win_x=wg.x(),
            win_y=wg.y(),
            win_w=wg.width(),
            win_h=wg.height(),
            screen_x=sg.x(),
            screen_y=sg.y(),
            screen_w=sg.width(),
            screen_h=sg.height(),
        )
        self._backdrop_pixmap = pil_to_qpixmap(img) if img is not None else None
        self.update()

    def moveEvent(self, event: Any) -> None:  # noqa: N802
        super().moveEvent(event)
        if self.isVisible():
            self.update_backdrop()

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.isVisible():
            self.update_backdrop()

    def contextMenuEvent(self, event: Any) -> None:  # noqa: N802
        """浮窗内任意区域右键菜单：提供「显示大屏」等快捷入口。"""
        self._menu_open = True
        try:
            menu = QMenu(self)
            menu.setStyleSheet(
                """
                QMenu {
                    background-color: #1F2023;
                    color: #F3F4F6;
                    border: 1px solid rgba(56, 189, 248, 120);
                    border-radius: 8px;
                    padding: 4px;
                }
                QMenu::item {
                    padding: 7px 18px;
                    border-radius: 5px;
                }
                QMenu::item:selected {
                    background-color: #0284C7;
                }
                """
            )
            act_dash = menu.addAction("显示大屏 (Win + 空格)")
            act_wp = menu.addAction("壁纸设置")
            act_arch = menu.addAction("历史对比")
            menu.addSeparator()
            act_sync = menu.addAction("立即同步本机 AI 日志")
            act_sess = menu.addAction("设置 · 会话明细")
            act_rec = menu.addAction("设置 · 导入与录入")
            act_cfg = menu.addAction("设置 · 日志与系统设置")

            chosen = menu.exec(event.globalPos())
            if chosen == act_dash:
                self.hide()
                self.open_dashboard.emit()
            elif chosen == act_wp:
                self.hide()
                self.open_wallpaper.emit()
            elif chosen == act_arch:
                self.hide()
                self.open_archive.emit()
            elif chosen == act_sync:
                self._on_sync_click()
            elif chosen == act_sess:
                self.hide()
                self.open_sessions.emit()
            elif chosen == act_rec:
                self.hide()
                self.open_record.emit()
            elif chosen == act_cfg:
                self.hide()
                self.open_settings.emit()
        finally:
            self._menu_open = False

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)

        if self._backdrop_pixmap and not self._backdrop_pixmap.isNull():
            p.setClipPath(path)
            p.drawPixmap(QRect(0, 0, self.width(), self.height()), self._backdrop_pixmap)
            # 顶部柔和玻璃反光层
            shine = QLinearGradient(0, 0, 0, 90)
            shine.setColorAt(0.0, QColor(255, 255, 255, 30))
            shine.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(0, 0, self.width(), 90), shine)
            p.setClipping(False)
            p.setPen(QPen(QColor(255, 255, 255, 62), 1.15))
            p.drawPath(path)
        else:
            # 经典深色 Fluent 纯色背景
            p.fillPath(path, QColor(31, 32, 35, 248))
            p.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
            p.drawPath(path)


class TrayHoverController:
    """监听鼠标经过系统托盘固定图标（停留 0.5s 弹出浮窗，移开自动收起）。"""

    def __init__(
        self,
        tray: QSystemTrayIcon,
        flyout: TrayFlyoutWindow,
        hover_delay_ms: int = 500,
        leave_grace_ms: int = 380,
        dock: Optional[QWidget] = None,
    ) -> None:
        self.tray = tray
        self.flyout = flyout
        self.dock = dock
        self.hover_delay_ms = max(100, int(hover_delay_ms))
        self.leave_grace_ms = max(150, int(leave_grace_ms))

        self._over_tray = False
        self._dwell_elapsed = 0
        self._leave_elapsed = 0
        self._last_anchor: Optional[QRect] = None

        self._idle_poll_ms = 150
        self._active_poll_ms = 60
        self._poll_ms = self._idle_poll_ms
        self._timer = QTimer()
        self._timer.setInterval(self._poll_ms)
        self._timer.timeout.connect(self._tick)

    def _set_poll_rate(self, active: bool) -> None:
        target = self._active_poll_ms if active else self._idle_poll_ms
        if self._poll_ms != target:
            self._poll_ms = target
            self._timer.setInterval(target)

    def set_hover_delay(self, ms: int) -> None:
        self.hover_delay_ms = max(100, min(2000, int(ms)))

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def _get_tray_rect_logical(self) -> Optional[QRect]:
        rect = self.tray.geometry()
        if not rect.isValid() or rect.width() <= 0 or rect.height() <= 0:
            return None
        # 多屏兼容：先校验托盘坐标是否位于任意屏幕的虚拟桌面范围内，仅越界时再按 DPR 折算
        ref_screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if ref_screen:
            vg = ref_screen.virtualGeometry()
            dpr = max(1.0, float(ref_screen.devicePixelRatio()))
            if dpr > 1.05 and not vg.adjusted(-40, -40, 40, 40).contains(rect.center()):
                rect = QRect(
                    int(round(rect.x() / dpr)),
                    int(round(rect.y() / dpr)),
                    int(round(rect.width() / dpr)),
                    int(round(rect.height() / dpr)),
                )
            # 过滤掉被折叠进 ^ 溢出区或无效的超大/左上角伪坐标，避免鼠标经过屏幕他处误触闪现
            if rect.width() > 96 or rect.height() > 96:
                return None
            if rect.x() <= 2 and rect.y() <= 2:
                return None
        return rect

    def _in_bridge_corridor(self, pos: QPoint, anchor_rect: Optional[QRect]) -> bool:
        """判断鼠标是否处于浮窗、触发锚点（托盘图标或任务栏胶囊）或两者过渡通道内，避免误收起闪现。"""
        if not self.flyout.isVisible():
            return False
        fg = self.flyout.frameGeometry()
        if fg.adjusted(-8, -8, 8, 8).contains(pos):
            return True
        anchors: List[QRect] = []
        if anchor_rect and anchor_rect.isValid():
            anchors.append(anchor_rect)
        active_anc = getattr(self.flyout, "_active_anchor", None)
        if active_anc and active_anc.isValid():
            anchors.append(active_anc)
        if self.dock is not None and self.dock.isVisible():
            anchors.append(self.dock.frameGeometry())
        for anc in anchors:
            if anc.adjusted(-6, -6, 6, 6).contains(pos):
                return True
            left = min(fg.left(), anc.left()) - 12
            right = max(fg.right(), anc.right()) + 12
            top = fg.bottom() - 4
            bottom = anc.bottom() + 6
            if left <= pos.x() <= right and top <= pos.y() <= bottom:
                return True
        return False

    def _tick(self) -> None:
        pos = QCursor.pos()
        tray_rect = self._get_tray_rect_logical()
        in_tray = bool(tray_rect and tray_rect.adjusted(-4, -4, 4, 4).contains(pos))

        if in_tray:
            self._set_poll_rate(True)
            self._last_anchor = tray_rect
            self._leave_elapsed = 0
            if not self.flyout.isVisible():
                self._dwell_elapsed += self._poll_ms
                if self._dwell_elapsed >= self.hover_delay_ms:
                    self._dwell_elapsed = 0
                    self.flyout.popup_near_anchor(tray_rect)
            return

        # 鼠标不在托盘图标上，清零停留计时
        self._dwell_elapsed = 0

        if self.flyout.isVisible():
            self._set_poll_rate(True)
            if getattr(self.flyout, "_menu_open", False):
                self._leave_elapsed = 0
                return
            anchor = tray_rect or self._last_anchor
            if self._in_bridge_corridor(pos, anchor):
                self._leave_elapsed = 0
            else:
                self._leave_elapsed += self._poll_ms
                if self._leave_elapsed >= self.leave_grace_ms:
                    self._leave_elapsed = 0
                    self.flyout.hide()
                    self._set_poll_rate(False)
        else:
            self._set_poll_rate(False)
