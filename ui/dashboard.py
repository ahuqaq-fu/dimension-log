"""无边框圆角毛玻璃主大屏：壁纸与刷新置顶、KPI、上月对比面板、24h/整月图表与多模型卡片。"""

from __future__ import annotations

import ctypes
import gc
import sys
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QGuiApplication,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from core.config import ConfigManager
from core.storage import TokenStorage
from core.wallpaper import WallpaperManager, trim_process_memory
from ui import format_tokens, format_tokens_exact, pil_to_qpixmap
from ui.charts import DailyTrendChart, HourlyBarChart, ModelUsageCard
from ui.dialogs import (
    ArchiveBrowserDialog,
    SettingsDialog,
    WallpaperDialog,
)


DASHBOARD_QSS = """
QWidget#DashboardRoot {
    color: #F8FAFC;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
}
QFrame#GlassPanel {
    background-color: rgba(15, 23, 42, 138);
    border: 1px solid rgba(255, 255, 255, 32);
    border-radius: 16px;
}
QFrame#KpiCard {
    background-color: rgba(15, 23, 42, 148);
    border: 1px solid rgba(255, 255, 255, 34);
    border-radius: 14px;
}
QFrame#PrevMonthCard {
    background-color: rgba(30, 41, 72, 165);
    border: 1px solid rgba(56, 189, 248, 115);
    border-radius: 14px;
}
QFrame#PrevMonthCard:hover {
    background-color: rgba(38, 56, 98, 195);
    border: 1px solid rgba(125, 211, 252, 220);
}
QFrame#ComparePanel {
    background-color: rgba(12, 20, 38, 185);
    border: 1px solid rgba(56, 189, 248, 95);
    border-radius: 14px;
}
QPushButton#TopBtn {
    background-color: rgba(255, 255, 255, 22);
    color: #F1F5F9;
    border: 1px solid rgba(255, 255, 255, 35);
    border-radius: 9px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#TopBtn:hover {
    background-color: rgba(56, 189, 248, 55);
    border-color: rgba(125, 211, 252, 180);
}
QPushButton#PrimaryTopBtn {
    background-color: rgba(2, 132, 199, 205);
    color: #FFFFFF;
    border: 1px solid rgba(125, 211, 252, 175);
    border-radius: 9px;
    padding: 6px 13px;
    font-size: 12px;
    font-weight: 700;
}
QPushButton#PrimaryTopBtn:hover {
    background-color: rgba(3, 105, 161, 235);
}
QPushButton#CloseTopBtn {
    background-color: rgba(255, 255, 255, 18);
    color: #CBD5E1;
    border: 1px solid rgba(255, 255, 255, 28);
    border-radius: 9px;
    padding: 6px 10px;
    font-size: 12px;
    font-weight: 700;
}
QPushButton#CloseTopBtn:hover {
    background-color: rgba(239, 68, 68, 185);
    color: #FFFFFF;
    border-color: rgba(248, 113, 113, 210);
}
QPushButton#WinCtrlBtn {
    background-color: rgba(255, 255, 255, 18);
    color: #CBD5E1;
    border: 1px solid rgba(255, 255, 255, 28);
    border-radius: 9px;
    padding: 5px 0px;
    min-width: 32px;
    font-size: 14px;
    font-weight: 700;
}
QPushButton#WinCtrlBtn:hover {
    background-color: rgba(56, 189, 248, 65);
    color: #FFFFFF;
    border-color: rgba(125, 211, 252, 190);
}
QPushButton#FullscreenCtrlBtn {
    background-color: rgba(2, 132, 199, 75);
    color: #E0F2FE;
    border: 1px solid rgba(56, 189, 248, 120);
    border-radius: 9px;
    padding: 5px 0px;
    min-width: 32px;
    font-size: 14px;
    font-weight: 700;
}
QPushButton#FullscreenCtrlBtn:hover {
    background-color: rgba(2, 132, 199, 150);
    color: #FFFFFF;
    border-color: rgba(125, 211, 252, 210);
}
QComboBox#ModelFilter {
    background-color: rgba(15, 23, 42, 185);
    color: #F8FAFC;
    border: 1px solid rgba(255, 255, 255, 42);
    border-radius: 9px;
    padding: 5px 12px;
    min-width: 145px;
    font-size: 12px;
    font-weight: 600;
}
QComboBox#ModelFilter::drop-down {
    border: none;
    width: 22px;
}
QComboBox#ModelFilter QAbstractItemView {
    background-color: #0F172A;
    color: #F8FAFC;
    selection-background-color: #0284C7;
    border: 1px solid rgba(148, 163, 184, 90);
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollBar:vertical {
    background: rgba(255, 255, 255, 12);
    width: 7px;
    border-radius: 3px;
}
QScrollBar::handle:vertical {
    background: rgba(148, 163, 184, 110);
    border-radius: 3px;
    min-height: 24px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


class ClickableFrame(QFrame):
    clicked = pyqtSignal()

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class DashboardWindow(QWidget):
    """次元记录主大屏窗口。"""

    stats_refreshed = pyqtSignal(dict)
    hotkey_mode_changed = pyqtSignal(str)
    hover_delay_changed = pyqtSignal(int)
    wallpaper_settings_changed = pyqtSignal()

    def __init__(
        self,
        config: ConfigManager,
        storage: TokenStorage,
        wallpaper_mgr: WallpaperManager,
    ) -> None:
        super().__init__()
        self.config = config
        self.storage = storage
        self.wallpaper_mgr = wallpaper_mgr

        self._backdrop_pixmap: Optional[QPixmap] = None
        self._drag_pos: Optional[QPoint] = None
        self._compare_expanded = False
        self._current_filter = "全部模型"
        self._latest_stats: Dict[str, Any] = {}
        self._collector: Any = None
        # 进入全屏前的最大化状态，退出全屏时恢复
        self._zoom_before_fullscreen = "normal"
        # 最近一次非最小化缩放状态，供从托盘唤起时恢复
        self._last_zoom_state = "normal"

        # 大屏隐藏 8 秒后释放壁纸缓存并回收闲置内存页
        self._cache_release_timer = QTimer(self)
        self._cache_release_timer.setSingleShot(True)
        self._cache_release_timer.setInterval(8_000)
        self._cache_release_timer.timeout.connect(self._release_hidden_backdrop)

        self.setObjectName("DashboardRoot")
        self.setWindowTitle("次元记录 · Dimension Log")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(940, 620)
        self.setStyleSheet(DASHBOARD_QSS)

        self._init_ui()
        self._restore_geometry()
        self.refresh_data()

        # F11 全屏 / Esc 退出全屏（窗口级快捷键，不影响输入框）
        self._shortcut_fullscreen = QShortcut(QKeySequence("F11"), self)
        self._shortcut_fullscreen.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_fullscreen.activated.connect(self.toggle_fullscreen)
        self._shortcut_escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._shortcut_escape.setContext(Qt.ShortcutContext.WindowShortcut)
        self._shortcut_escape.activated.connect(self._exit_fullscreen)

    # ------------------------------------------------------------------
    # UI 布局构建
    # ------------------------------------------------------------------
    def _init_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 12)
        outer.setSpacing(12)

        # 1. 顶部导航栏（支持拖拽移动窗口）
        header_bar = QHBoxLayout()
        header_bar.setSpacing(10)

        brand_box = QVBoxLayout()
        brand_box.setSpacing(1)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.title_lbl = QLabel("✦ 次元记录")
        self.title_lbl.setStyleSheet("font-size: 19px; font-weight: 800; color: #F8FAFC; letter-spacing: 1px;")
        self.month_badge = QLabel("2026-12")
        self.month_badge.setStyleSheet(
            "background-color: rgba(56, 189, 248, 45); color: #7DD3FC; "
            "border: 1px solid rgba(56, 189, 248, 120); border-radius: 8px; "
            "padding: 2px 8px; font-size: 11px; font-weight: 700;"
        )
        title_row.addWidget(self.title_lbl)
        title_row.addWidget(self.month_badge)
        title_row.addStretch(1)
        brand_box.addLayout(title_row)
        header_bar.addLayout(brand_box)

        header_bar.addStretch(1)

        self.model_filter = QComboBox()
        self.model_filter.setObjectName("ModelFilter")
        self.model_filter.addItem("全部模型")
        self.model_filter.currentTextChanged.connect(self._on_filter_changed)
        header_bar.addWidget(self.model_filter)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setObjectName("PrimaryTopBtn")
        self.btn_refresh.setToolTip("立即同步本机 AI 日志并刷新统计")
        self.btn_refresh.clicked.connect(self.refresh_all)
        header_bar.addWidget(self.btn_refresh)

        self.btn_wallpaper = QPushButton("壁纸")
        self.btn_wallpaper.setObjectName("TopBtn")
        self.btn_wallpaper.setToolTip("大屏、托盘与 Wallpaper Engine 壁纸设置")
        self.btn_wallpaper.clicked.connect(self.open_wallpaper_settings)
        header_bar.addWidget(self.btn_wallpaper)

        self.btn_archive = QPushButton("历史对比")
        self.btn_archive.setObjectName("TopBtn")
        self.btn_archive.clicked.connect(self.open_archive_browser)
        header_bar.addWidget(self.btn_archive)

        self.btn_settings = QPushButton("设置")
        self.btn_settings.setObjectName("TopBtn")
        self.btn_settings.setToolTip("会话明细 · 导入与录入 · 运行日志 · 费用采集 · 分区与热键")
        self.btn_settings.clicked.connect(lambda: self.open_settings("sessions"))
        header_bar.addWidget(self.btn_settings)

        # 窗口控制：最小化 / 最大化-还原 / 大屏全屏
        self.btn_minimize = QPushButton("—")
        self.btn_minimize.setObjectName("WinCtrlBtn")
        self.btn_minimize.setToolTip("最小化到任务栏（单击胶囊或 Win+空格 可唤起）")
        self.btn_minimize.clicked.connect(self.showMinimized)
        header_bar.addWidget(self.btn_minimize)

        self.btn_maximize = QPushButton("□")
        self.btn_maximize.setObjectName("WinCtrlBtn")
        self.btn_maximize.setToolTip("最大化 / 还原（也可双击标题栏）")
        self.btn_maximize.clicked.connect(self.toggle_maximize)
        header_bar.addWidget(self.btn_maximize)

        self.btn_fullscreen = QPushButton("⛶")
        self.btn_fullscreen.setObjectName("FullscreenCtrlBtn")
        self.btn_fullscreen.setToolTip("大屏全屏 / 退出全屏（F11）")
        self.btn_fullscreen.clicked.connect(self.toggle_fullscreen)
        header_bar.addWidget(self.btn_fullscreen)

        self.btn_hide = QPushButton("✕")
        self.btn_hide.setObjectName("CloseTopBtn")
        self.btn_hide.setToolTip("隐藏大屏（单击托盘图标或按 Win+空格 可随时唤起）")
        self.btn_hide.clicked.connect(self.hide)
        header_bar.addWidget(self.btn_hide)

        outer.addLayout(header_bar)

        # 空数据引导条（仅当无任何数据时显示）
        self.empty_banner = QFrame()
        self.empty_banner.setStyleSheet(
            "QFrame { background-color: rgba(124, 58, 237, 55); border: 1px solid rgba(167, 139, 250, 125); border-radius: 12px; }"
        )
        eb_lay = QHBoxLayout(self.empty_banner)
        eb_lay.setContentsMargins(14, 9, 14, 9)
        eb_lbl = QLabel("当前独立分区尚无 Token 记录：你可以立即生成跨月多模型演示数据，或通过本地 18765 端口 / 手动录入开始统计。")
        eb_lbl.setStyleSheet("color: #EDE9FE; font-size: 12px;")
        eb_demo = QPushButton("一键生成演示数据")
        eb_demo.setObjectName("PrimaryTopBtn")
        eb_demo.clicked.connect(self._quick_generate_demo)
        eb_lay.addWidget(eb_lbl, 1)
        eb_lay.addWidget(eb_demo)
        self.empty_banner.setVisible(False)
        outer.addWidget(self.empty_banner)

        # 预算告警条（仅触发预算阈值时显示）
        self.budget_banner = QFrame()
        self.budget_banner.setStyleSheet(
            "QFrame { background-color: rgba(245, 158, 11, 52); border: 1px solid rgba(251, 191, 36, 155); border-radius: 11px; }"
        )
        bb_lay = QHBoxLayout(self.budget_banner)
        bb_lay.setContentsMargins(14, 7, 14, 7)
        self.budget_lbl = QLabel("")
        self.budget_lbl.setStyleSheet("color: #FEF3C7; font-size: 12px; font-weight: 700;")
        bb_lay.addWidget(self.budget_lbl, 1)
        self.budget_banner.setVisible(False)
        outer.addWidget(self.budget_banner)

        # 2. 核心 KPI 卡片行（含可点击的「上个月」卡片）
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)

        self.kpi_all_val, self.kpi_all_sub, card_all = self._make_kpi_card("总消耗量 (历史累计)", "#38BDF8")
        self.kpi_month_val, self.kpi_month_sub, card_month = self._make_kpi_card("本月总消耗", "#A78BFA")
        self.kpi_today_val, self.kpi_today_sub, card_today = self._make_kpi_card("今日消耗", "#34D399")
        self.kpi_5h_val, self.kpi_5h_sub, card_5h = self._make_kpi_card("近 5 小时 / 近 7 天", "#F59E0B")

        # 可点击的「上个月」卡片（仅显示上月总量 + 点击展开对比）
        self.prev_card = ClickableFrame()
        self.prev_card.setObjectName("PrevMonthCard")
        self.prev_card.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_card.clicked.connect(self._toggle_compare_panel)
        pc_lay = QVBoxLayout(self.prev_card)
        pc_lay.setContentsMargins(14, 11, 14, 11)
        pc_lay.setSpacing(4)
        pc_top = QHBoxLayout()
        self.kpi_prev_title = QLabel("上个月")
        self.kpi_prev_title.setStyleSheet("color: #7DD3FC; font-size: 12px; font-weight: 700; background: transparent;")
        self.kpi_prev_toggle = QLabel("点击对比 ▾")
        self.kpi_prev_toggle.setStyleSheet(
            "color: #E0F2FE; background-color: rgba(56, 189, 248, 55); "
            "border-radius: 6px; padding: 1px 6px; font-size: 10px; font-weight: 700;"
        )
        pc_top.addWidget(self.kpi_prev_title)
        pc_top.addStretch(1)
        pc_top.addWidget(self.kpi_prev_toggle)
        pc_lay.addLayout(pc_top)

        self.kpi_prev_val = QLabel("0")
        self.kpi_prev_val.setStyleSheet("color: #FFFFFF; font-size: 22px; font-weight: 800; background: transparent;")
        pc_lay.addWidget(self.kpi_prev_val)

        self.kpi_prev_sub = QLabel("上月仅显示总量 · 点击查看环比")
        self.kpi_prev_sub.setStyleSheet("color: rgba(186, 230, 253, 210); font-size: 11px; background: transparent;")
        pc_lay.addWidget(self.kpi_prev_sub)

        for card in (card_all, card_month, card_today, card_5h, self.prev_card):
            kpi_row.addWidget(card, 1)
        outer.addLayout(kpi_row)

        # 3. 可折叠的「上个月 vs 本月 对比」面板
        self.compare_panel = QFrame()
        self.compare_panel.setObjectName("ComparePanel")
        self.compare_panel.setVisible(False)
        self.compare_layout = QVBoxLayout(self.compare_panel)
        self.compare_layout.setContentsMargins(16, 12, 16, 12)
        self.compare_layout.setSpacing(8)
        outer.addWidget(self.compare_panel)

        # 4. 中部双图表区域（24h 每小时柱状图 + 整月每日折线图）
        charts_row = QHBoxLayout()
        charts_row.setSpacing(12)

        left_panel = QFrame()
        left_panel.setObjectName("GlassPanel")
        lp_lay = QVBoxLayout(left_panel)
        lp_lay.setContentsMargins(14, 12, 14, 10)
        lp_lay.setSpacing(6)
        lp_head = QHBoxLayout()
        lp_title = QLabel("近 24 小时 · 每小时消耗量")
        lp_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #F8FAFC; background: transparent;")
        self.hourly_hint = QLabel("悬停柱体查看各模型详情")
        self.hourly_hint.setStyleSheet("font-size: 11px; color: rgba(148, 163, 184, 210); background: transparent;")
        lp_head.addWidget(lp_title)
        lp_head.addStretch(1)
        lp_head.addWidget(self.hourly_hint)
        lp_lay.addLayout(lp_head)
        self.hourly_chart = HourlyBarChart()
        lp_lay.addWidget(self.hourly_chart, 1)

        right_panel = QFrame()
        right_panel.setObjectName("GlassPanel")
        rp_lay = QVBoxLayout(right_panel)
        rp_lay.setContentsMargins(14, 12, 14, 10)
        rp_lay.setSpacing(6)
        rp_head = QHBoxLayout()
        self.daily_title = QLabel("整月每日消耗趋势")
        self.daily_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #F8FAFC; background: transparent;")
        self.daily_hint = QLabel("展示整月 1~31 日每天使用量")
        self.daily_hint.setStyleSheet("font-size: 11px; color: rgba(148, 163, 184, 210); background: transparent;")
        rp_head.addWidget(self.daily_title)
        rp_head.addStretch(1)
        rp_head.addWidget(self.daily_hint)
        rp_lay.addLayout(rp_head)
        self.daily_chart = DailyTrendChart()
        rp_lay.addWidget(self.daily_chart, 1)

        charts_row.addWidget(left_panel, 1)
        charts_row.addWidget(right_panel, 1)
        outer.addLayout(charts_row, 5)

        # 5. 下部多模型独立统计区（5h / 周量 / 月量）
        models_panel = QFrame()
        models_panel.setObjectName("GlassPanel")
        mp_lay = QVBoxLayout(models_panel)
        mp_lay.setContentsMargins(14, 10, 14, 10)
        mp_lay.setSpacing(8)

        mp_head = QHBoxLayout()
        mp_title = QLabel("多模型分开记录 · 5 小时 / 周量 / 月量独立监控")
        mp_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #F8FAFC; background: transparent;")
        self.models_count_lbl = QLabel("点击任意模型卡片可切换单模型视图")
        self.models_count_lbl.setStyleSheet("font-size: 11px; color: rgba(148, 163, 184, 210); background: transparent;")
        mp_head.addWidget(mp_title)
        mp_head.addStretch(1)
        mp_head.addWidget(self.models_count_lbl)
        mp_lay.addLayout(mp_head)

        self.models_scroll = QScrollArea()
        self.models_scroll.setWidgetResizable(True)
        self.models_container = QWidget()
        self.models_container.setStyleSheet("background: transparent;")
        self.models_grid = QGridLayout(self.models_container)
        self.models_grid.setContentsMargins(2, 2, 2, 2)
        self.models_grid.setSpacing(10)
        self.models_scroll.setWidget(self.models_container)
        mp_lay.addWidget(self.models_scroll, 1)

        outer.addWidget(models_panel, 4)

        # 6. 底部状态栏 + 窗口缩放手柄
        footer = QHBoxLayout()
        footer.setSpacing(12)
        self.status_lbl = QLabel("独立分区就绪")
        self.status_lbl.setStyleSheet("font-size: 11px; color: rgba(203, 213, 225, 195);")
        footer.addWidget(self.status_lbl, 1)

        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)
        grip.setStyleSheet("background: transparent;")
        footer.addWidget(grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        outer.addLayout(footer)

    @staticmethod
    def _make_kpi_card(title: str, accent: str) -> tuple[QLabel, QLabel, QFrame]:
        card = QFrame()
        card.setObjectName("KpiCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 11, 14, 11)
        lay.setSpacing(4)

        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("color: rgba(203, 213, 225, 210); font-size: 12px; font-weight: 600; background: transparent;")
        val_lbl = QLabel("0")
        val_lbl.setStyleSheet(f"color: {accent}; font-size: 22px; font-weight: 800; background: transparent;")
        sub_lbl = QLabel("—")
        sub_lbl.setStyleSheet("color: rgba(148, 163, 184, 215); font-size: 11px; background: transparent;")

        lay.addWidget(t_lbl)
        lay.addWidget(val_lbl)
        lay.addWidget(sub_lbl)
        return val_lbl, sub_lbl, card

    # ------------------------------------------------------------------
    # 数据刷新与上月对比面板渲染
    # ------------------------------------------------------------------
    def set_collector(self, collector: Any) -> None:
        self._collector = collector

    def refresh_all(self) -> None:
        if self._collector is not None:
            import threading

            threading.Thread(
                target=self._collector.sync_once,
                kwargs={"force_all": False},
                daemon=True,
            ).start()
        self.wallpaper_mgr.invalidate_cache()
        self.update_backdrop()
        self.refresh_data()

    def refresh_data(self) -> None:
        stats = self.storage.get_dashboard_stats(model_filter=self._current_filter)
        self._latest_stats = stats

        # 更新模型筛选下拉框（静默阻断信号避免循环触发）
        available = ["全部模型"] + list(stats.get("available_models", []))
        self.model_filter.blockSignals(True)
        current_items = [self.model_filter.itemText(i) for i in range(self.model_filter.count())]
        if current_items != available:
            self.model_filter.clear()
            self.model_filter.addItems(available)
        if self._current_filter in available:
            self.model_filter.setCurrentText(self._current_filter)
        else:
            self._current_filter = "全部模型"
            self.model_filter.setCurrentIndex(0)
        self.model_filter.blockSignals(False)

        # 空数据引导条与预算告警条
        is_empty = stats["all_time_total"] == 0 and stats["month_total"] == 0
        self.empty_banner.setVisible(is_empty)

        alerts = stats.get("budget_alerts") or []
        self.budget_banner.setVisible(bool(alerts))
        if alerts:
            self.budget_lbl.setText("⚠ 预算提醒：" + "   |   ".join(alerts))

        self.month_badge.setText(stats["current_month"])
        self.btn_archive.setText("历史对比")

        # KPI 赋值（含估算花费、缓存命中省钱与实时速率）
        self.kpi_all_val.setText(format_tokens(stats["all_time_total"]))
        self.kpi_all_val.setToolTip(f"{format_tokens_exact(stats['all_time_total'])} tokens")
        hit_r = float(stats.get("month_cache_hit_rate", 0.0))
        saved_s = stats.get("month_cache_saved_str", "￥0.00")
        self.kpi_all_sub.setText(f"本月缓存命中 {hit_r:.1f}% · 省 {saved_s}")

        self.kpi_month_val.setText(format_tokens(stats["month_total"]))
        self.kpi_month_val.setToolTip(
            f"{format_tokens_exact(stats['month_total'])} tokens · 估算 {stats.get('month_cost_str', '')}"
        )
        self.kpi_month_sub.setText(
            f"估算 {stats.get('month_cost_str', '')} · 入 {format_tokens(stats['month_input'])} / 出 {format_tokens(stats['month_output'])}"
        )

        self.kpi_today_val.setText(format_tokens(stats["today_total"]))
        self.kpi_today_val.setToolTip(
            f"{format_tokens_exact(stats['today_total'])} tokens · 今日估算 {stats.get('today_cost_str', '')}"
        )
        self.kpi_today_sub.setText(f"估算 {stats.get('today_cost_str', '')} · 今日 {stats['today_requests']} 次调用")

        self.kpi_5h_val.setText(format_tokens(stats["last_5h_total"]))
        self.kpi_5h_val.setToolTip(
            f"近5h: {format_tokens_exact(stats['last_5h_total'])} · 约 {stats.get('last_5h_cost_str', '')}"
        )
        rate_m = float(stats.get("live_rate_tok_per_min", 0.0))
        rate_1h = float(stats.get("live_rate_1h_tok_per_min", 0.0))
        rate_show = rate_m if rate_m > 0 else rate_1h
        rate_label = "5m速率" if rate_m > 0 else "1h速率"
        self.kpi_5h_sub.setText(f"周 {format_tokens(stats['last_7d_total'])} · {rate_label} {format_tokens(rate_show)}/m")

        # 上个月卡片（只展示总量 + 环比提示）
        prev = stats["prev_month_summary"]
        self.kpi_prev_title.setText(f"上个月 ({prev['month']})")
        self.kpi_prev_val.setText(format_tokens(prev["total_tokens"]))
        self.kpi_prev_val.setToolTip(f"上月总消耗: {format_tokens_exact(prev['total_tokens'])} tokens")
        diff_pct = prev.get("diff_pct")
        if diff_pct is None:
            self.kpi_prev_sub.setText("上月总量快照 · 点击展开对比")
        else:
            arrow = "↑" if diff_pct >= 0 else "↓"
            self.kpi_prev_sub.setText(f"本月环比 {arrow} {abs(diff_pct):.1f}% · 点击对比")

        # 刷新图表
        accent = (
            self.config.get_model_color(self._current_filter)
            if self._current_filter != "全部模型"
            else "#38BDF8"
        )
        self.hourly_chart.set_data(stats["hourly_24h"], accent_hex=accent)
        self.daily_title.setText(f"{stats['current_month']} 整月每日消耗趋势")
        self.daily_chart.set_data(
            stats["daily_month"],
            accent_hex=accent if self._current_filter != "全部模型" else "#A78BFA",
        )

        # 刷新多模型 5h/周/月 进度卡片
        self._rebuild_model_cards(stats["model_breakdown"])

        # 若对比面板已展开，同步更新对比内容
        if self._compare_expanded:
            self._populate_compare_panel(stats)

        # 底部状态栏
        hk_label = "Win + 空格" if self.config.get("hotkey_mode", "win_space") == "win_space" else "Alt + 空格"
        wp_mode_map = {
            "system": "桌面壁纸无缝衔接",
            "custom": "自定义壁纸衔接",
            "wallpaper_engine": "Wallpaper Engine 联动",
        }
        wp_label = wp_mode_map.get(self.config.get("wallpaper_mode", "system"), "桌面壁纸衔接")
        api_port = self.config.get("api_port", 18765)
        self.status_lbl.setText(
            f"独立分区: {stats['partition_path']}   |   14 源采集已就绪（含 Codex/Claude/Cursor/Cline/Windsurf/DSH/Gemini 等）   |   热键: {hk_label}   |   127.0.0.1:{api_port}"
        )

        self.stats_refreshed.emit(stats)

    def _rebuild_model_cards(self, breakdown: List[Dict[str, Any]]) -> None:
        while self.models_grid.count():
            child = self.models_grid.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        quotas = self.config.get("model_quotas") or {"5h": 200_000, "week": 2_000_000, "month": 8_000_000}
        active_items = [m for m in breakdown if (int(m.get("month", 0)) > 0 or int(m.get("prev_month", 0)) > 0)]
        if not active_items:
            empty_lbl = QLabel("近两个月（本月与上月）暂无模型使用记录，点击右上角「+ 录入 / 演示」或使用任意已接入 AI 工具即可自动统计。")
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_lbl.setStyleSheet("color: rgba(148, 163, 184, 180); padding: 24px; font-size: 12px;")
            self.models_grid.addWidget(empty_lbl, 0, 0)
            self.models_count_lbl.setText("近两月 0 个活跃模型")
            return

        cols = 3 if self.width() >= 1060 else 2
        for idx, item in enumerate(active_items):
            card = ModelUsageCard(
                item=item,
                quotas=quotas,
                selected=(item["model"] == self._current_filter),
            )
            card.clicked.connect(self._on_model_card_clicked)
            self.models_grid.addWidget(card, idx // cols, idx % cols)

        self.models_count_lbl.setText(f"近两月活跃模型 {len(active_items)} 个（未使用的已自动隐藏） · 点击卡片可筛选")

    def _toggle_compare_panel(self) -> None:
        self._compare_expanded = not self._compare_expanded
        self.compare_panel.setVisible(self._compare_expanded)
        self.kpi_prev_toggle.setText("收起对比 ▴" if self._compare_expanded else "点击对比 ▾")
        if self._compare_expanded and self._latest_stats:
            self._populate_compare_panel(self._latest_stats)

    def _populate_compare_panel(self, stats: Dict[str, Any]) -> None:
        while self.compare_layout.count():
            item = self.compare_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())

        prev = stats["prev_month_summary"]
        curr_m = stats["current_month"]
        prev_m = prev["month"]
        diff_tokens = prev["diff_tokens"]
        diff_pct = prev["diff_pct"]

        head = QHBoxLayout()
        title = QLabel(f"上个月对比分析：{curr_m}（本月） vs {prev_m}（上月总量）")
        title.setStyleSheet("font-size: 13px; font-weight: 700; color: #7DD3FC; background: transparent;")
        head.addWidget(title)
        head.addStretch(1)

        sign = "+" if diff_tokens >= 0 else ""
        pct_str = f" ({sign}{diff_pct:.1f}%)" if diff_pct is not None else " (上月无基数)"
        delta_color = "#F59E0B" if diff_tokens > 0 else "#34D399"
        summary_lbl = QLabel(
            f"本月 {format_tokens(stats['month_total'])}  vs  上月 {format_tokens(prev['total_tokens'])}   "
            f"|   差值 {sign}{format_tokens(diff_tokens)}{pct_str}"
        )
        summary_lbl.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {delta_color}; background: transparent;")
        head.addWidget(summary_lbl)
        self.compare_layout.addLayout(head)

        # 分模型对比横排卡片
        grid = QGridLayout()
        grid.setSpacing(8)
        compares = prev.get("per_model_compare", [])[:6]
        if not compares:
            lbl = QLabel("暂无分模型月度对比数据。")
            lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
            self.compare_layout.addWidget(lbl)
            return

        for idx, c in enumerate(compares):
            box = QFrame()
            box.setStyleSheet(
                "QFrame { background-color: rgba(255, 255, 255, 16); border-radius: 10px; "
                "border: 1px solid rgba(255, 255, 255, 22); }"
            )
            bl = QVBoxLayout(box)
            bl.setContentsMargins(10, 7, 10, 7)
            bl.setSpacing(3)

            r1 = QHBoxLayout()
            m_lbl = QLabel(f"● {c['model']}")
            m_lbl.setStyleSheet(f"color: {c['color']}; font-size: 12px; font-weight: 700; background: transparent;")
            d_pct = c["diff_pct"]
            d_val = c["diff"]
            if d_pct is None:
                badge_txt = "新增" if c["current_month"] > 0 else "持平"
                badge_col = "#38BDF8"
            else:
                badge_txt = f"{'+' if d_val >= 0 else ''}{d_pct:.1f}%"
                badge_col = "#F59E0B" if d_val > 0 else "#34D399"
            b_lbl = QLabel(badge_txt)
            b_lbl.setStyleSheet(f"color: {badge_col}; font-size: 11px; font-weight: 700; background: transparent;")
            r1.addWidget(m_lbl)
            r1.addStretch(1)
            r1.addWidget(b_lbl)
            bl.addLayout(r1)

            r2 = QLabel(
                f"本月 {format_tokens(c['current_month'])}  /  上月 {format_tokens(c['prev_month'])}"
            )
            r2.setStyleSheet("color: #E2E8F0; font-size: 11px; background: transparent;")
            bl.addWidget(r2)

            grid.addWidget(box, idx // 3, idx % 3)

        self.compare_layout.addLayout(grid)

    @staticmethod
    def _clear_layout(layout: Any) -> None:
        while layout.count():
            child = layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
            elif child.layout():
                DashboardWindow._clear_layout(child.layout())

    # ------------------------------------------------------------------
    # 交互回调
    # ------------------------------------------------------------------
    def _on_filter_changed(self, text: str) -> None:
        self._current_filter = text or "全部模型"
        self.refresh_data()

    def _on_model_card_clicked(self, model_name: str) -> None:
        if self._current_filter == model_name:
            self._current_filter = "全部模型"
        else:
            self._current_filter = model_name
        self.refresh_data()

    def _quick_generate_demo(self) -> None:
        self.storage.generate_demo_data()
        self.refresh_data()

    def open_wallpaper_settings(self) -> None:
        dlg = WallpaperDialog(self.config, self.wallpaper_mgr, self)
        if dlg.exec() and dlg.settings_changed:
            self.wallpaper_settings_changed.emit()
            self.update_backdrop()

    def open_settings(self, initial_tab: str = "sessions") -> None:
        dlg = SettingsDialog(
            config=self.config,
            storage=self.storage,
            collector=self._collector,
            initial_tab=initial_tab,
            initial_model=self._current_filter,
            parent=self,
        )
        dlg.exec()
        if dlg.settings_changed or dlg.data_changed:
            if dlg.hotkey_changed:
                self.hotkey_mode_changed.emit(str(self.config.get("hotkey_mode", "win_space")))
            self.hover_delay_changed.emit(int(self.config.get("dock_hover_delay_ms", 500)))
            if dlg.partition_changed:
                self.storage.run_monthly_maintenance()
            self.refresh_all()

    def open_archive_browser(self) -> None:
        dlg = ArchiveBrowserDialog(self.storage, self)
        dlg.exec()
        self.refresh_data()

    # ------------------------------------------------------------------
    # 窗口控制：最小化 / 最大化-还原 / 大屏全屏
    # ------------------------------------------------------------------
    def _is_zoomed(self) -> bool:
        return bool(self.isMaximized() or self.isFullScreen())

    def _sync_window_buttons(self) -> None:
        """根据当前窗口状态刷新按钮图标与提示（含系统级 Win+↑ / F11 触发的状态变化）。"""
        if self.isMaximized():
            self.btn_maximize.setText("❐")
            self.btn_maximize.setToolTip("还原窗口（也可双击标题栏）")
        else:
            self.btn_maximize.setText("□")
            self.btn_maximize.setToolTip("最大化 / 还原（也可双击标题栏）")
        if self.isFullScreen():
            self.btn_fullscreen.setText("⤡")
            self.btn_fullscreen.setToolTip("退出全屏（F11）")
        else:
            self.btn_fullscreen.setText("⛶")
            self.btn_fullscreen.setToolTip("大屏全屏 / 退出全屏（F11）")

    def toggle_maximize(self) -> None:
        """最大化 / 还原；若处于全屏则先退出全屏。"""
        if self.isFullScreen():
            self.showNormal()
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._sync_window_buttons()
        self.update_backdrop()

    def toggle_fullscreen(self) -> None:
        """大屏全屏 / 退出全屏；从最大化进入全屏时，退出后恢复最大化。"""
        if self.isFullScreen():
            self.showNormal()
            if self._zoom_before_fullscreen == "maximized":
                self.showMaximized()
        else:
            self._zoom_before_fullscreen = "maximized" if self.isMaximized() else "normal"
            self.showFullScreen()
        self._sync_window_buttons()
        self.update_backdrop()

    def _exit_fullscreen(self) -> None:
        if self.isFullScreen():
            self.toggle_fullscreen()

    def changeEvent(self, event: Any) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            # 兼容系统快捷键（Win+↑/↓、F11）等外部触发的状态切换
            if self.isFullScreen():
                self._last_zoom_state = "fullscreen"
            elif self.isMaximized():
                self._last_zoom_state = "maximized"
            elif not self.isMinimized():
                self._last_zoom_state = "normal"
            if hasattr(self, "btn_maximize"):
                self._sync_window_buttons()
            if self.isVisible():
                QTimer.singleShot(0, self.update_backdrop)

    def mouseDoubleClickEvent(self, event: Any) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 72:
            self.toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    # ------------------------------------------------------------------
    # 壁纸裁剪渲染、隐藏释放缓存 & 窗口拖拽/缩放/记忆位置
    # ------------------------------------------------------------------
    def _release_hidden_backdrop(self) -> None:
        if not self.isVisible():
            self._backdrop_pixmap = None
            self.wallpaper_mgr.release_dashboard_cache()
            gc.collect()
            trim_process_memory()
    def _restore_geometry(self) -> None:
        geo = self.config.get("dashboard_geometry") or {}
        w = max(940, int(geo.get("w") or 1180))
        h = max(620, int(geo.get("h") or 760))
        screen = QGuiApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            w = min(w, max(940, avail.width() - 40))
            h = min(h, max(620, avail.height() - 40))
            x = geo.get("x")
            y = geo.get("y")
            if x is None or y is None:
                x = avail.x() + (avail.width() - w) // 2
                y = avail.y() + (avail.height() - h) // 2
            self.setGeometry(int(x), int(y), w, h)
        else:
            self.resize(w, h)

    def _save_geometry(self) -> None:
        # 最大化/全屏时的 geometry 是屏幕尺寸，不能写回普通窗口位置
        if self._is_zoomed():
            return
        g = self.geometry()
        self.config.set(
            "dashboard_geometry",
            {"x": g.x(), "y": g.y(), "w": g.width(), "h": g.height()},
            autosave=True,
        )

    def update_backdrop(self) -> None:
        screen = self.screen() or QGuiApplication.primaryScreen()
        if not screen:
            return
        sg = screen.geometry()
        wg = self.geometry()
        if wg.width() <= 0 or wg.height() <= 0:
            return
        img = self.wallpaper_mgr.render_window_backdrop(
            win_x=wg.x(),
            win_y=wg.y(),
            win_w=wg.width(),
            win_h=wg.height(),
            screen_x=sg.x(),
            screen_y=sg.y(),
            screen_w=sg.width(),
            screen_h=sg.height(),
        )
        self._backdrop_pixmap = pil_to_qpixmap(img)
        self.update()

    def show_and_focus(self) -> None:
        self._cache_release_timer.stop()
        self.refresh_data()
        # 确保窗口坐标仍在有效屏幕范围内
        if QGuiApplication.screenAt(self.geometry().center()) is None:
            self._restore_geometry()
        # 先按普通状态显示，再套用此前的最大化/全屏状态
        self.showNormal()
        self.update_backdrop()
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                u32 = ctypes.windll.user32
                u32.ShowWindow(hwnd, 9)  # SW_RESTORE
                # 短暂置顶再还原普通层级，确保穿透 Windows 11 前台锁立即弹出到最前
                u32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
                u32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
                u32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        if self._last_zoom_state == "fullscreen":
            self.showFullScreen()
        elif self._last_zoom_state == "maximized":
            self.showMaximized()
        self._sync_window_buttons()
        if self._is_zoomed():
            self.update_backdrop()
        self.raise_()
        self.activateWindow()

    def toggle_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.show_and_focus()

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        self._cache_release_timer.stop()
        self.update_backdrop()

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        super().hideEvent(event)
        self._cache_release_timer.start()

    def moveEvent(self, event: Any) -> None:  # noqa: N802
        super().moveEvent(event)
        self.update_backdrop()

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.update_backdrop()

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if (
            not self._is_zoomed()
            and event.button() == Qt.MouseButton.LeftButton
            and event.position().y() <= 72
        ):
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802
        if self._drag_pos is not None:
            self._drag_pos = None
            self._save_geometry()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        # 最大化/全屏时铺满屏幕，不绘制圆角（否则四角会出现透明缺口）
        zoomed = self._is_zoomed()
        if zoomed:
            rect = QRectF(0, 0, self.width(), self.height())
            clip_path = QPainterPath()
            clip_path.addRect(rect)
        else:
            rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
            clip_path = QPainterPath()
            clip_path.addRoundedRect(rect, 20.0, 20.0)
        painter.setClipPath(clip_path)

        if self._backdrop_pixmap and not self._backdrop_pixmap.isNull():
            painter.drawPixmap(QRect(0, 0, self.width(), self.height()), self._backdrop_pixmap)
        else:
            grad = QLinearGradient(0, 0, self.width(), self.height())
            grad.setColorAt(0.0, QColor(14, 22, 40, 235))
            grad.setColorAt(1.0, QColor(24, 30, 56, 235))
            painter.fillRect(self.rect(), grad)

        # 顶部微妙的玻璃高光反射层
        shine = QLinearGradient(0, 0, 0, 110)
        shine.setColorAt(0.0, QColor(255, 255, 255, 34))
        shine.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(QRectF(0, 0, self.width(), 110), shine)

        # 外圈毛玻璃柔光描边
        painter.setClipping(False)
        border_pen = QPen(QColor(255, 255, 255, 62), 1.2)
        painter.setPen(border_pen)
        painter.drawPath(clip_path)
