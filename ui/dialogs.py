"""壁纸设置弹窗、统一设置中心（会话明细/导入录入/运行日志/费用采集/分区热键）、极简历史月度对比弹窗。"""

from __future__ import annotations

import csv
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QDateTime, QSize, Qt
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.config import ConfigManager, DEFAULT_MODEL_COLORS
from core.logger import clear_logs, get_log_file_path, read_recent_logs
from core.storage import TokenStorage
from core.wallpaper import WallpaperManager
from ui import format_tokens, format_tokens_exact
from ui.charts import MonthlyCompareChart


DIALOG_QSS = """
QDialog {
    background-color: #0F172A;
    color: #F1F5F9;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
}
QLabel {
    color: #E2E8F0;
}
QTabWidget::pane {
    border: 1px solid rgba(255, 255, 255, 28);
    border-radius: 10px;
    background-color: rgba(30, 41, 59, 170);
    padding: 8px;
}
QTabBar::tab {
    background-color: rgba(30, 41, 59, 150);
    color: #94A3B8;
    padding: 8px 15px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #1E293B;
    color: #38BDF8;
    border: 1px solid rgba(56, 189, 248, 120);
    border-bottom: none;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateTimeEdit {
    background-color: #1E293B;
    color: #F8FAFC;
    border: 1px solid rgba(148, 163, 184, 70);
    border-radius: 7px;
    padding: 6px 10px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateTimeEdit:focus {
    border: 1px solid #38BDF8;
}
QPlainTextEdit {
    background-color: #0B1220;
    color: #CBD5E1;
    border: 1px solid rgba(148, 163, 184, 55);
    border-radius: 8px;
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 11px;
    padding: 8px;
}
QPushButton {
    background-color: #1E293B;
    color: #F8FAFC;
    border: 1px solid rgba(148, 163, 184, 75);
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #334155;
    border-color: #38BDF8;
}
QPushButton#PrimaryBtn {
    background-color: #0284C7;
    border-color: #38BDF8;
    color: #FFFFFF;
}
QPushButton#PrimaryBtn:hover {
    background-color: #0369A1;
}
QPushButton#AccentBtn {
    background-color: #7C3AED;
    border-color: #A78BFA;
    color: #FFFFFF;
}
QPushButton#AccentBtn:hover {
    background-color: #6D28D9;
}
QListWidget, QTableWidget {
    background-color: #0B1220;
    color: #E2E8F0;
    border: 1px solid rgba(148, 163, 184, 55);
    border-radius: 8px;
    gridline-color: rgba(148, 163, 184, 30);
}
QHeaderView::section {
    background-color: #1E293B;
    color: #CBD5E1;
    padding: 6px;
    border: none;
    font-weight: 600;
}
"""


class WallpaperDialog(QDialog):
    """独立壁纸设置弹窗（直接从主大屏「壁纸」按钮打开）：大屏壁纸、托盘壁纸与 Wallpaper Engine 联动。"""

    def __init__(
        self,
        config: ConfigManager,
        wallpaper_mgr: WallpaperManager,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.wallpaper_mgr = wallpaper_mgr
        self.settings_changed = False
        self._we_items: List[Dict[str, Any]] = []

        self.setWindowTitle("壁纸设置")
        self.resize(740, 600)
        self.setStyleSheet(DIALOG_QSS)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        tabs = QTabWidget()
        tabs.addTab(self._build_wallpaper_tab(), "大屏与托盘")
        tabs.addTab(self._build_we_tab(), "Wallpaper Engine 联动")
        root.addWidget(tabs, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)
        apply_btn = QPushButton("保存并应用")
        apply_btn.setObjectName("PrimaryBtn")
        apply_btn.clicked.connect(self._on_save)
        btn_row.addWidget(close_btn)
        btn_row.addWidget(apply_btn)
        root.addLayout(btn_row)

    def _build_wallpaper_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(11)

        form = QFormLayout()
        form.setSpacing(10)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("跟随壁纸引擎（实时）", "wallpaper_engine")
        self.mode_combo.addItem("跟随系统", "system")
        self.mode_combo.addItem("自定义本地壁纸", "custom")
        cur_mode = self.config.get("wallpaper_mode", "wallpaper_engine")
        idx = self.mode_combo.findData(cur_mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        form.addRow("大屏背景模式:", self.mode_combo)

        custom_row = QHBoxLayout()
        self.custom_path_edit = QLineEdit(str(self.config.get("custom_wallpaper_path") or ""))
        self.custom_path_edit.setPlaceholderText("选择本地 PNG / JPG / WEBP 图片作为壁纸...")
        browse_img_btn = QPushButton("选择图片...")
        browse_img_btn.clicked.connect(self._browse_custom_wallpaper)
        custom_row.addWidget(self.custom_path_edit, 1)
        custom_row.addWidget(browse_img_btn)
        form.addRow("自定义壁纸文件:", custom_row)

        self.sync_desktop_cb = QCheckBox("选择自定义壁纸时同步设为 Windows 桌面壁纸")
        self.sync_desktop_cb.setChecked(bool(self.config.get("wallpaper_sync_desktop", True)))
        form.addRow("", self.sync_desktop_cb)

        self.blur_slider = QSlider(Qt.Orientation.Horizontal)
        self.blur_slider.setRange(0, 36)
        self.blur_slider.setValue(int(self.config.get("wallpaper_blur_radius", 18)))
        self.blur_val_lbl = QLabel(f"{self.blur_slider.value()} px")
        self.blur_slider.valueChanged.connect(lambda v: self.blur_val_lbl.setText(f"{v} px"))
        blur_row = QHBoxLayout()
        blur_row.addWidget(self.blur_slider, 1)
        blur_row.addWidget(self.blur_val_lbl)
        form.addRow("大屏模糊半径:", blur_row)

        self.alpha_slider = QSlider(Qt.Orientation.Horizontal)
        self.alpha_slider.setRange(60, 225)
        self.alpha_slider.setValue(int(self.config.get("wallpaper_overlay_alpha", 150)))
        self.alpha_val_lbl = QLabel(f"{int(self.alpha_slider.value() / 255 * 100)}%")
        self.alpha_slider.valueChanged.connect(lambda v: self.alpha_val_lbl.setText(f"{int(v / 255 * 100)}%"))
        alpha_row = QHBoxLayout()
        alpha_row.addWidget(self.alpha_slider, 1)
        alpha_row.addWidget(self.alpha_val_lbl)
        form.addRow("大屏磨砂浓度:", alpha_row)

        lay.addLayout(form)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background-color: rgba(148, 163, 184, 55); margin: 4px 0;")
        lay.addWidget(sep)

        fly_title = QLabel("托盘")
        fly_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #7DD3FC;")
        lay.addWidget(fly_title)

        fly_form = QFormLayout()
        fly_form.setSpacing(9)

        self.flyout_mode_combo = QComboBox()
        self.flyout_mode_combo.addItem("跟随壁纸引擎（实时）", "wallpaper_engine")
        self.flyout_mode_combo.addItem("跟随系统", "follow_dashboard")
        self.flyout_mode_combo.addItem("自定义图片", "custom")
        self.flyout_mode_combo.addItem("深色纯色", "solid")
        f_idx = self.flyout_mode_combo.findData(self.config.get("flyout_wallpaper_mode", "wallpaper_engine"))
        if f_idx >= 0:
            self.flyout_mode_combo.setCurrentIndex(f_idx)
        fly_form.addRow("托盘背景模式:", self.flyout_mode_combo)

        fly_img_row = QHBoxLayout()
        self.flyout_custom_path_edit = QLineEdit(str(self.config.get("flyout_custom_wallpaper_path") or ""))
        self.flyout_custom_path_edit.setPlaceholderText("选择本地 PNG / JPG / WEBP 图片...")
        fly_browse_btn = QPushButton("选择图片...")
        fly_browse_btn.clicked.connect(self._browse_flyout_wallpaper)
        fly_img_row.addWidget(self.flyout_custom_path_edit, 1)
        fly_img_row.addWidget(fly_browse_btn)
        fly_form.addRow("托盘图片:", fly_img_row)

        self.flyout_blur_slider = QSlider(Qt.Orientation.Horizontal)
        self.flyout_blur_slider.setRange(0, 36)
        self.flyout_blur_slider.setValue(int(self.config.get("flyout_blur_radius", 12)))
        self.flyout_blur_lbl = QLabel(f"{self.flyout_blur_slider.value()} px")
        self.flyout_blur_slider.valueChanged.connect(lambda v: self.flyout_blur_lbl.setText(f"{v} px"))
        fb_row = QHBoxLayout()
        fb_row.addWidget(self.flyout_blur_slider, 1)
        fb_row.addWidget(self.flyout_blur_lbl)
        fly_form.addRow("托盘模糊半径:", fb_row)

        self.flyout_alpha_slider = QSlider(Qt.Orientation.Horizontal)
        self.flyout_alpha_slider.setRange(40, 230)
        self.flyout_alpha_slider.setValue(int(self.config.get("flyout_overlay_alpha", 132)))
        self.flyout_alpha_lbl = QLabel(f"{int(self.flyout_alpha_slider.value() / 255 * 100)}%")
        self.flyout_alpha_slider.valueChanged.connect(lambda v: self.flyout_alpha_lbl.setText(f"{int(v / 255 * 100)}%"))
        fa_row = QHBoxLayout()
        fa_row.addWidget(self.flyout_alpha_slider, 1)
        fa_row.addWidget(self.flyout_alpha_lbl)
        fly_form.addRow("托盘磨砂浓度:", fa_row)

        lay.addLayout(fly_form)

        live_we = self.wallpaper_mgr.get_live_we_wallpaper_info()
        we_title = str(live_we.get("title") or "").strip()
        tip_text = (
            f"当前壁纸引擎：{we_title} · 在 Wallpaper Engine 中更换壁纸后，大屏与托盘会自动实时跟随。"
            if we_title
            else "提示：大屏和托盘默认实时跟随 Wallpaper Engine 当前壁纸，也可随时切换为「跟随系统」或自定义图片。"
        )
        tip = QLabel(tip_text)
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #94A3B8; font-size: 12px; padding: 7px; background: rgba(15,23,42,140); border-radius: 8px;")
        lay.addWidget(tip)
        lay.addStretch(1)
        return w

    def _build_we_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        det_exe, det_ws = self.wallpaper_mgr.detect_wallpaper_engine()

        exe_row = QHBoxLayout()
        self.we_exe_edit = QLineEdit(str(self.config.get("we_exe_path") or det_exe))
        self.we_exe_edit.setPlaceholderText("例如 C:\\Program Files (x86)\\Steam\\steamapps\\common\\wallpaper_engine\\wallpaper64.exe")
        exe_btn = QPushButton("浏览...")
        exe_btn.clicked.connect(self._browse_we_exe)
        exe_row.addWidget(QLabel("WE 程序:"))
        exe_row.addWidget(self.we_exe_edit, 1)
        exe_row.addWidget(exe_btn)
        lay.addLayout(exe_row)

        ws_row = QHBoxLayout()
        self.we_ws_edit = QLineEdit(str(self.config.get("we_workshop_dir") or det_ws))
        self.we_ws_edit.setPlaceholderText("例如 ...\\steamapps\\workshop\\content\\431960")
        ws_btn = QPushButton("浏览...")
        ws_btn.clicked.connect(self._browse_we_ws)
        scan_btn = QPushButton("扫描壁纸库")
        scan_btn.setObjectName("PrimaryBtn")
        scan_btn.clicked.connect(self._scan_we_list)
        ws_row.addWidget(QLabel("工坊目录:"))
        ws_row.addWidget(self.we_ws_edit, 1)
        ws_row.addWidget(ws_btn)
        ws_row.addWidget(scan_btn)
        lay.addLayout(ws_row)

        self.we_list = QListWidget()
        self.we_list.setIconSize(QSize(96, 54))
        self.we_list.setSpacing(4)
        lay.addWidget(self.we_list, 1)

        action_row = QHBoxLayout()
        self.we_status_lbl = QLabel("选中列表中任意壁纸，点击右侧按钮即可联动 Wallpaper Engine 切换桌面、大屏与托盘背景。")
        self.we_status_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
        apply_we_btn = QPushButton("一键联动切换此壁纸")
        apply_we_btn.setObjectName("AccentBtn")
        apply_we_btn.clicked.connect(self._apply_selected_we)
        action_row.addWidget(self.we_status_lbl, 1)
        action_row.addWidget(apply_we_btn)
        lay.addLayout(action_row)

        self._scan_we_list()
        return w

    def _browse_custom_wallpaper(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择本地壁纸图片",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            self.custom_path_edit.setText(path)
            idx = self.mode_combo.findData("custom")
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)

    def _browse_flyout_wallpaper(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择托盘图片",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            self.flyout_custom_path_edit.setText(path)
            idx = self.flyout_mode_combo.findData("custom")
            if idx >= 0:
                self.flyout_mode_combo.setCurrentIndex(idx)

    def _browse_we_exe(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 Wallpaper Engine 主程序",
            "",
            "Executable (wallpaper64.exe wallpaper32.exe *.exe)",
        )
        if path:
            self.we_exe_edit.setText(path)

    def _browse_we_ws(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择 Wallpaper Engine 创意工坊目录 (431960)")
        if folder:
            self.we_ws_edit.setText(folder)

    def _scan_we_list(self) -> None:
        self.config.set("we_exe_path", self.we_exe_edit.text().strip(), autosave=False)
        self.config.set("we_workshop_dir", self.we_ws_edit.text().strip(), autosave=False)
        self.we_list.clear()
        self._we_items = self.wallpaper_mgr.scan_we_wallpapers()

        if not self._we_items:
            self.we_status_lbl.setText("暂未扫描到 Wallpaper Engine 壁纸，请确认上方路径是否正确。")
            return

        self.we_status_lbl.setText(f"已扫描到 {len(self._we_items)} 个 Wallpaper Engine 壁纸项目。")
        for item in self._we_items:
            li = QListWidgetItem(f"{item['title']}   [{item['type']}]")
            li.setData(Qt.ItemDataRole.UserRole, item)
            prev = item.get("preview_path")
            if prev and Path(prev).exists():
                pix = QPixmap(prev)
                if not pix.isNull():
                    li.setIcon(QIcon(pix.scaled(96, 54, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)))
            self.we_list.addItem(li)

    def _apply_selected_we(self) -> None:
        cur = self.we_list.currentItem()
        if not cur:
            QMessageBox.information(self, "提示", "请先在列表中选中一个 Wallpaper Engine 壁纸。")
            return
        self.config.set("we_exe_path", self.we_exe_edit.text().strip(), autosave=False)
        self.config.set("we_workshop_dir", self.we_ws_edit.text().strip(), autosave=True)
        data = cur.data(Qt.ItemDataRole.UserRole)
        ok, msg = self.wallpaper_mgr.apply_we_wallpaper(data["project_json"], data.get("preview_path", ""))
        if ok:
            idx = self.mode_combo.findData("wallpaper_engine")
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)
            f_idx = self.flyout_mode_combo.findData("wallpaper_engine")
            if f_idx >= 0:
                self.flyout_mode_combo.setCurrentIndex(f_idx)
            self.settings_changed = True
            QMessageBox.information(self, "壁纸联动成功", msg)
        else:
            QMessageBox.warning(self, "壁纸联动失败", msg)

    def _on_save(self) -> None:
        mode = self.mode_combo.currentData()
        custom_path = self.custom_path_edit.text().strip()
        sync_desktop = self.sync_desktop_cb.isChecked()

        self.config.set("wallpaper_blur_radius", self.blur_slider.value(), autosave=False)
        self.config.set("wallpaper_overlay_alpha", self.alpha_slider.value(), autosave=False)
        self.config.set("wallpaper_sync_desktop", sync_desktop, autosave=False)
        self.config.set("flyout_wallpaper_mode", self.flyout_mode_combo.currentData(), autosave=False)
        self.config.set("flyout_custom_wallpaper_path", self.flyout_custom_path_edit.text().strip(), autosave=False)
        self.config.set("flyout_blur_radius", self.flyout_blur_slider.value(), autosave=False)
        self.config.set("flyout_overlay_alpha", self.flyout_alpha_slider.value(), autosave=False)
        self.config.set("we_exe_path", self.we_exe_edit.text().strip(), autosave=False)
        self.config.set("we_workshop_dir", self.we_ws_edit.text().strip(), autosave=False)

        if mode == "custom" and custom_path:
            ok, msg = self.wallpaper_mgr.set_custom_wallpaper(custom_path, sync_desktop=sync_desktop)
            if not ok:
                QMessageBox.warning(self, "壁纸设置提示", msg)
        elif mode == "system":
            self.wallpaper_mgr.use_system_wallpaper()
        else:
            self.config.set("wallpaper_mode", mode, autosave=True)
            self.wallpaper_mgr.invalidate_cache()

        self.config.save()
        self.settings_changed = True
        self.accept()


class SettingsDialog(QDialog):
    """统一设置中心：整合会话明细、导入与录入、运行日志、费用与采集源、分区与热键。"""

    TAB_KEYS = ("sessions", "import", "logs", "pricing", "system")

    def __init__(
        self,
        config: ConfigManager,
        storage: TokenStorage,
        collector: Any = None,
        initial_tab: str = "sessions",
        initial_model: str = "全部模型",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.storage = storage
        self.collector = collector
        self._initial_model = initial_model

        self.settings_changed = False
        self.data_changed = False
        self.hotkey_changed = False
        self.partition_changed = False
        self._sessions: List[Dict[str, Any]] = []

        self.setWindowTitle("设置")
        self.resize(940, 640)
        self.setStyleSheet(DIALOG_QSS)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_sessions_tab(), "会话明细")
        self.tabs.addTab(self._build_import_tab(), "导入与录入")
        self.tabs.addTab(self._build_logs_tab(), "运行日志")
        self.tabs.addTab(self._build_pricing_collectors_tab(), "费用与采集源")
        self.tabs.addTab(self._build_system_tab(), "分区与热键")
        if initial_tab in self.TAB_KEYS:
            self.tabs.setCurrentIndex(self.TAB_KEYS.index(initial_tab))
        root.addWidget(self.tabs, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存设置")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(close_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

    # ------------------------------------------------------------------
    # Tab 1: 会话明细
    # ------------------------------------------------------------------
    def _build_sessions_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        bar = QHBoxLayout()
        bar.setSpacing(10)
        bar.addWidget(QLabel("月份:"))
        self.sess_month_combo = QComboBox()
        now_key = datetime.now().strftime("%Y-%m")
        months = [now_key]
        for db in sorted(self.storage.config.active_dir.glob("tokens_*.db"), reverse=True):
            mk = db.stem.replace("tokens_", "")
            if mk not in months:
                months.append(mk)
        for arch in self.storage.list_archives():
            mk = arch["month"]
            if mk not in months:
                months.append(mk)
        self.sess_month_combo.addItems(months)
        self.sess_month_combo.currentTextChanged.connect(self._reload_sessions)
        bar.addWidget(self.sess_month_combo)

        bar.addWidget(QLabel("模型:"))
        self.sess_model_combo = QComboBox()
        stats = self.storage.get_dashboard_stats()
        models = ["全部模型"] + list(stats.get("available_models", []))
        self.sess_model_combo.addItems(models)
        if self._initial_model in models:
            self.sess_model_combo.setCurrentText(self._initial_model)
        self.sess_model_combo.currentTextChanged.connect(self._reload_sessions)
        bar.addWidget(self.sess_model_combo)

        btn_reload = QPushButton("刷新")
        btn_reload.clicked.connect(self._reload_sessions)
        bar.addWidget(btn_reload)

        bar.addStretch(1)
        self.sess_count_lbl = QLabel("0 个会话")
        self.sess_count_lbl.setStyleSheet("color: #7DD3FC; font-weight: 700;")
        bar.addWidget(self.sess_count_lbl)
        lay.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_w = QWidget()
        left_lay = QVBoxLayout(left_w)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.addWidget(QLabel("会话列表（按最近活跃排序）"))
        self.session_list = QListWidget()
        self.session_list.currentItemChanged.connect(self._on_select_session)
        left_lay.addWidget(self.session_list, 1)
        splitter.addWidget(left_w)

        right_w = QWidget()
        right_lay = QVBoxLayout(right_w)
        right_lay.setContentsMargins(0, 0, 0, 0)

        self.session_summary = QLabel("请在左侧选择一个会话查看逐轮 Token、缓存命中与估算花费")
        self.session_summary.setWordWrap(True)
        self.session_summary.setStyleSheet(
            "background-color: #1E293B; border-radius: 8px; padding: 10px; font-size: 12px; color: #F8FAFC;"
        )
        right_lay.addWidget(self.session_summary)

        self.turns_table = QTableWidget(0, 8)
        self.turns_table.setHorizontalHeaderLabels(
            ["时间", "模型", "输入", "缓存命中", "命中率", "输出", "总计", "估算花费"]
        )
        self.turns_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        right_lay.addWidget(self.turns_table, 1)
        splitter.addWidget(right_w)
        splitter.setSizes([300, 580])
        lay.addWidget(splitter, 1)

        self._reload_sessions()
        return w

    def _reload_sessions(self) -> None:
        self.session_list.clear()
        m_key = self.sess_month_combo.currentText()
        m_filter = self.sess_model_combo.currentText()
        self._sessions = self.storage.list_sessions(month_key=m_key, model_filter=m_filter, limit=150)
        self.sess_count_lbl.setText(f"共 {len(self._sessions)} 个会话")

        if not self._sessions:
            self.session_summary.setText("当前筛选条件下暂无会话记录。")
            self.turns_table.setRowCount(0)
            return

        for s in self._sessions:
            last_short = str(s["last_time"])[5:16].replace("T", " ")
            label = (
                f"{s['primary_model']}\n"
                f"  {s['session_id']} · {s['turn_count']}轮 · {format_tokens(s['total_tokens'])} · "
                f"{s['cost_str']} · 缓存{s['cache_hit_rate']:.0f}% ({last_short})"
            )
            li = QListWidgetItem(label)
            li.setData(Qt.ItemDataRole.UserRole, s)
            self.session_list.addItem(li)

        if self.session_list.count() > 0:
            self.session_list.setCurrentRow(0)

    def _on_select_session(self, current: Optional[QListWidgetItem], _prev: Any) -> None:
        if not current:
            return
        s = current.data(Qt.ItemDataRole.UserRole)
        turns = self.storage.get_session_turns(s["session_id"], month_key=s["month"])
        self.session_summary.setText(
            f"会话: {s['session_id']}   |   主模型: {s['primary_model']}   |   共 {s['turn_count']} 轮\n"
            f"总消耗: {format_tokens_exact(s['total_tokens'])} tokens（入 {format_tokens(s['input_tokens'])} / 缓存 {format_tokens(s['cached_tokens'])} ({s['cache_hit_rate']:.1f}%) / 出 {format_tokens(s['output_tokens'])}）\n"
            f"估算花费: {s['cost_str']}   |   Prompt Cache 节省: {s['cache_saved_str']}   |   活跃时段: {s['start_time'].replace('T', ' ')} ~ {s['last_time'].replace('T', ' ')}"
        )

        self.turns_table.setRowCount(len(turns))
        for idx, t in enumerate(reversed(turns)):
            self.turns_table.setItem(idx, 0, QTableWidgetItem(t["iso_time"]))
            self.turns_table.setItem(idx, 1, QTableWidgetItem(t["model"]))
            self.turns_table.setItem(idx, 2, QTableWidgetItem(format_tokens_exact(t["input_tokens"])))
            self.turns_table.setItem(idx, 3, QTableWidgetItem(format_tokens_exact(t["cached_tokens"])))
            self.turns_table.setItem(idx, 4, QTableWidgetItem(f"{t['cache_hit_rate']:.1f}%"))
            self.turns_table.setItem(idx, 5, QTableWidgetItem(format_tokens_exact(t["output_tokens"])))
            self.turns_table.setItem(idx, 6, QTableWidgetItem(format_tokens_exact(t["total_tokens"])))
            self.turns_table.setItem(idx, 7, QTableWidgetItem(t["cost_str"]))

    # ------------------------------------------------------------------
    # Tab 2: 导入与录入
    # ------------------------------------------------------------------
    def _build_import_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(14)

        # 卡片 A：批量导入 & 本机同步
        imp_card = QFrame()
        imp_card.setStyleSheet(
            "QFrame { background-color: rgba(15, 23, 42, 165); border: 1px solid rgba(56, 189, 248, 70); border-radius: 10px; }"
        )
        imp_lay = QVBoxLayout(imp_card)
        imp_lay.setContentsMargins(14, 12, 14, 12)
        imp_lay.setSpacing(8)

        t1 = QLabel("数据导入与本机同步")
        t1.setStyleSheet("font-size: 13px; font-weight: 700; color: #7DD3FC; background: transparent;")
        imp_lay.addWidget(t1)

        desc = QLabel("支持批量导入外部 JSON / CSV 账单文件（含 model、input_tokens、output_tokens、timestamp 字段），或一键重新全量扫描本机 14 大 AI 工具日志。")
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size: 12px; color: #CBD5E1; background: transparent;")
        imp_lay.addWidget(desc)

        act_row = QHBoxLayout()
        act_row.setSpacing(10)
        btn_import_file = QPushButton("导入 JSON / CSV 文件...")
        btn_import_file.setObjectName("PrimaryBtn")
        btn_import_file.clicked.connect(self._on_import_file)
        act_row.addWidget(btn_import_file)

        btn_sync_local = QPushButton("全量同步本机 AI 日志")
        btn_sync_local.clicked.connect(self._on_force_sync_local)
        act_row.addWidget(btn_sync_local)

        btn_demo = QPushButton("生成跨月演示数据")
        btn_demo.setObjectName("AccentBtn")
        btn_demo.clicked.connect(self._on_generate_demo)
        act_row.addWidget(btn_demo)
        act_row.addStretch(1)
        imp_lay.addLayout(act_row)
        lay.addWidget(imp_card)

        # 卡片 B：手动单条录入
        man_card = QFrame()
        man_card.setStyleSheet(
            "QFrame { background-color: rgba(15, 23, 42, 165); border: 1px solid rgba(148, 163, 184, 45); border-radius: 10px; }"
        )
        man_lay = QVBoxLayout(man_card)
        man_lay.setContentsMargins(14, 12, 14, 12)
        man_lay.setSpacing(10)

        t2 = QLabel("手动录入单条 Token 消耗")
        t2.setStyleSheet("font-size: 13px; font-weight: 700; color: #F8FAFC; background: transparent;")
        man_lay.addWidget(t2)

        form = QFormLayout()
        form.setSpacing(9)

        self.rec_model_combo = QComboBox()
        self.rec_model_combo.setEditable(True)
        existing = list(DEFAULT_MODEL_COLORS.keys())
        stats = self.storage.get_dashboard_stats()
        for m in stats.get("available_models", []):
            if m not in existing:
                existing.insert(0, m)
        self.rec_model_combo.addItems(existing)
        form.addRow("AI 模型名称:", self.rec_model_combo)

        self.rec_input_spin = QSpinBox()
        self.rec_input_spin.setRange(0, 500_000_000)
        self.rec_input_spin.setSingleStep(1000)
        self.rec_input_spin.setValue(12500)
        form.addRow("输入 Token (Input):", self.rec_input_spin)

        self.rec_output_spin = QSpinBox()
        self.rec_output_spin.setRange(0, 500_000_000)
        self.rec_output_spin.setSingleStep(1000)
        self.rec_output_spin.setValue(4800)
        form.addRow("输出 Token (Output):", self.rec_output_spin)

        self.rec_dt_edit = QDateTimeEdit(QDateTime.currentDateTime())
        self.rec_dt_edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.rec_dt_edit.setCalendarPopup(True)
        form.addRow("记录时间:", self.rec_dt_edit)

        self.rec_note_edit = QLineEdit()
        self.rec_note_edit.setPlaceholderText("可选备注，例如：代码重构 / 翻译 / 对话调试")
        form.addRow("备注说明:", self.rec_note_edit)
        man_lay.addLayout(form)

        m_foot = QHBoxLayout()
        self.rec_status_lbl = QLabel("")
        self.rec_status_lbl.setStyleSheet("color: #34D399; font-size: 12px; background: transparent;")
        btn_add = QPushButton("立即录入此记录")
        btn_add.setObjectName("PrimaryBtn")
        btn_add.clicked.connect(self._on_add_manual_record)
        m_foot.addWidget(self.rec_status_lbl, 1)
        m_foot.addWidget(btn_add)
        man_lay.addLayout(m_foot)
        lay.addWidget(man_card)
        lay.addStretch(1)
        return w

    def _on_import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择要导入的 Token 记录文件",
            "",
            "数据文件 (*.json *.csv)",
        )
        if not path:
            return
        p = Path(path)
        rows: List[Dict[str, Any]] = []
        try:
            if p.suffix.lower() == ".json":
                raw = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(raw, dict):
                    raw = raw.get("records") or raw.get("data") or [raw]
                if isinstance(raw, list):
                    for item in raw:
                        if isinstance(item, dict) and item.get("model"):
                            rows.append(
                                {
                                    "model": str(item.get("model")).strip(),
                                    "input_tokens": int(item.get("input_tokens") or 0),
                                    "output_tokens": int(item.get("output_tokens") or 0),
                                    "cached_tokens": int(item.get("cached_tokens") or 0),
                                    "total_tokens": item.get("total_tokens"),
                                    "timestamp": item.get("timestamp") or item.get("iso_time"),
                                    "source": str(item.get("source") or "import"),
                                    "note": str(item.get("note") or p.name),
                                    "session_id": str(item.get("session_id") or ""),
                                    "external_id": item.get("external_id"),
                                }
                            )
            elif p.suffix.lower() == ".csv":
                with p.open("r", encoding="utf-8-sig", newline="") as fp:
                    for item in csv.DictReader(fp):
                        model = str(item.get("model") or item.get("模型") or "").strip()
                        if not model:
                            continue
                        rows.append(
                            {
                                "model": model,
                                "input_tokens": int(float(item.get("input_tokens") or item.get("输入") or 0)),
                                "output_tokens": int(float(item.get("output_tokens") or item.get("输出") or 0)),
                                "cached_tokens": int(float(item.get("cached_tokens") or item.get("缓存") or 0)),
                                "timestamp": item.get("timestamp") or item.get("iso_time") or item.get("时间"),
                                "source": "import",
                                "note": str(item.get("note") or item.get("备注") or p.name),
                                "session_id": str(item.get("session_id") or ""),
                                "external_id": item.get("external_id") or None,
                            }
                        )
            inserted = self.storage.record_batch(rows) if rows else 0
            if inserted > 0:
                self.storage.run_monthly_maintenance()
                self.data_changed = True
                self._reload_sessions()
            QMessageBox.information(self, "导入完成", f"从 {p.name} 解析 {len(rows)} 条记录，成功入库 {inserted} 条。")
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", f"解析文件失败：{exc}")

    def _on_force_sync_local(self) -> None:
        if self.collector is None:
            QMessageBox.information(self, "提示", "当前采集服务未就绪。")
            return
        res = self.collector.sync_once(force_all=True)
        inserted = int(res.get("inserted", 0))
        scanned = int(res.get("scanned_records", 0))
        if inserted > 0:
            self.data_changed = True
            self._reload_sessions()
        self._reload_logs()
        QMessageBox.information(self, "本机同步完成", f"本次全量扫描 {scanned} 条记录，新增入库 {inserted} 条。")

    def _on_add_manual_record(self) -> None:
        model = self.rec_model_combo.currentText().strip()
        if not model:
            QMessageBox.warning(self, "提示", "请输入或选择一个 AI 模型名称。")
            return
        inp = self.rec_input_spin.value()
        out = self.rec_output_spin.value()
        if inp + out <= 0:
            QMessageBox.warning(self, "提示", "输入与输出 Token 总和需大于 0。")
            return
        dt = self.rec_dt_edit.dateTime().toPyDateTime()
        self.storage.record_tokens(
            model=model,
            input_tokens=inp,
            output_tokens=out,
            timestamp=dt,
            source="manual",
            note=self.rec_note_edit.text().strip(),
        )
        self.storage.run_monthly_maintenance()
        self.data_changed = True
        self._reload_sessions()
        self.rec_status_lbl.setText(f"✓ 已录入 {model}：{format_tokens(inp + out)} tokens")

    def _on_generate_demo(self) -> None:
        res = self.storage.generate_demo_data()
        maint = res.get("maintenance", {})
        archived = maint.get("archived_months", [])
        msg = (
            f"已生成 {res.get('inserted', 0)} 条多模型跨月演示记录。\n"
            f"· 上月快照已生成: {maint.get('prev_month')}\n"
            f"· 上上月已自动压缩归档: {', '.join(archived) if archived else '已就绪'}"
        )
        self.data_changed = True
        self._reload_sessions()
        QMessageBox.information(self, "演示数据生成成功", msg)

    # ------------------------------------------------------------------
    # Tab 3: 运行日志与采集状态
    # ------------------------------------------------------------------
    def _build_logs_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        self.log_status_lbl = QLabel("采集状态加载中...")
        self.log_status_lbl.setWordWrap(True)
        self.log_status_lbl.setStyleSheet(
            "background-color: rgba(15, 23, 42, 175); border: 1px solid rgba(56, 189, 248, 65); "
            "border-radius: 8px; padding: 9px 12px; font-size: 12px; color: #E2E8F0;"
        )
        lay.addWidget(self.log_status_lbl)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        lay.addWidget(self.log_view, 1)

        btn_bar = QHBoxLayout()
        btn_refresh = QPushButton("刷新日志")
        btn_refresh.setObjectName("PrimaryBtn")
        btn_refresh.clicked.connect(self._reload_logs)
        btn_open_dir = QPushButton("打开日志目录")
        btn_open_dir.clicked.connect(self._open_log_dir)
        btn_clear = QPushButton("清空日志")
        btn_clear.clicked.connect(self._clear_logs)
        btn_bar.addWidget(btn_refresh)
        btn_bar.addWidget(btn_open_dir)
        btn_bar.addWidget(btn_clear)
        btn_bar.addStretch(1)
        lay.addLayout(btn_bar)

        self._reload_logs()
        return w

    def _reload_logs(self) -> None:
        if self.collector is not None and hasattr(self.collector, "get_source_status"):
            st = self.collector.get_source_status()
            sources = st.get("sources") or {}
            enabled_cnt = sum(1 for v in sources.values() if v.get("enabled"))
            err_items = [f"{k}: {v['error']}" for k, v in sources.items() if v.get("error")]
            last_t = st.get("last_sync_at") or "尚未完成首次扫描"
            if err_items:
                summary = f"上次同步: {last_t}   |   启用采集源: {enabled_cnt}   |   异常 ({len(err_items)}): " + " ; ".join(err_items[:3])
            else:
                summary = f"上次同步: {last_t}   |   启用采集源: {enabled_cnt}   |   全部正常（无异常）"
            self.log_status_lbl.setText(summary)
        else:
            log_p = get_log_file_path()
            self.log_status_lbl.setText(f"诊断日志文件: {log_p if log_p else '未初始化'}")

        self.log_view.setPlainText(read_recent_logs(300))
        sb = self.log_view.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _open_log_dir(self) -> None:
        log_p = get_log_file_path()
        target = log_p.parent if log_p else (self.config.partition_root / "logs")
        target.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
        except Exception:
            pass

    def _clear_logs(self) -> None:
        clear_logs()
        self._reload_logs()

    # ------------------------------------------------------------------
    # Tab 4: 费用预算与采集源
    # ------------------------------------------------------------------
    def _build_pricing_collectors_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(12)

        p_cfg = self.config.get("pricing") or {}
        form = QFormLayout()
        form.setSpacing(10)

        self.currency_combo = QComboBox()
        self.currency_combo.addItem("人民币 (CNY ￥)", "CNY")
        self.currency_combo.addItem("美元 (USD $)", "USD")
        cur_idx = self.currency_combo.findData(str(p_cfg.get("currency", "CNY")).upper())
        if cur_idx >= 0:
            self.currency_combo.setCurrentIndex(cur_idx)
        form.addRow("费用显示币种:", self.currency_combo)

        self.fx_spin = QDoubleSpinBox()
        self.fx_spin.setRange(1.0, 20.0)
        self.fx_spin.setSingleStep(0.05)
        self.fx_spin.setDecimals(2)
        self.fx_spin.setValue(float(p_cfg.get("usd_to_cny", 7.25)))
        form.addRow("美元兑人民币汇率:", self.fx_spin)

        self.daily_budget_spin = QDoubleSpinBox()
        self.daily_budget_spin.setRange(0.0, 100000.0)
        self.daily_budget_spin.setSingleStep(10.0)
        self.daily_budget_spin.setPrefix("￥ ")
        self.daily_budget_spin.setSpecialValueText("关闭预警 (0)")
        self.daily_budget_spin.setValue(float(p_cfg.get("daily_budget_cny", 0.0)))
        form.addRow("每日预算告警线:", self.daily_budget_spin)

        self.monthly_budget_spin = QDoubleSpinBox()
        self.monthly_budget_spin.setRange(0.0, 1000000.0)
        self.monthly_budget_spin.setSingleStep(50.0)
        self.monthly_budget_spin.setPrefix("￥ ")
        self.monthly_budget_spin.setSpecialValueText("关闭预警 (0)")
        self.monthly_budget_spin.setValue(float(p_cfg.get("monthly_budget_cny", 0.0)))
        form.addRow("每月预算告警线:", self.monthly_budget_spin)

        lay.addLayout(form)

        col_title = QLabel("已启用的 14 大本机 AI 自动采集源（每 8 秒增量同步，幂等去重）：")
        col_title.setStyleSheet("font-weight: 700; color: #7DD3FC; margin-top: 4px;")
        lay.addWidget(col_title)

        c_cfg = self.config.get("collectors") or {}
        self.collector_cbs: Dict[str, QCheckBox] = {}
        sources = (
            ("antigravity", "Antigravity"),
            ("gemini_cli", "Gemini CLI"),
            ("dsh", "DeepSeek Harness (DSH)"),
            ("codex", "OpenAI Codex"),
            ("copilot", "GitHub Copilot"),
            ("opencode", "OpenCode"),
            ("claude_code", "Claude Code"),
            ("cursor", "Cursor"),
            ("cline_roo_kilo", "Cline / Roo / Kilo Code"),
            ("windsurf", "Windsurf / Codeium"),
            ("continue_dev", "Continue"),
            ("aider", "Aider"),
            ("openclaw", "OpenClaw"),
            ("lmstudio", "LM Studio"),
            ("workbuddy", "WorkBuddy"),
        )
        col_grid = QGridLayout()
        col_grid.setSpacing(6)
        for idx, (key, label) in enumerate(sources):
            cb = QCheckBox(label)
            cb.setChecked(bool(c_cfg.get(key, True)))
            self.collector_cbs[key] = cb
            col_grid.addWidget(cb, idx // 2, idx % 2)
        lay.addLayout(col_grid)

        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------
    # Tab 5: 独立分区与热键
    # ------------------------------------------------------------------
    def _build_system_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)

        part_row = QHBoxLayout()
        self.partition_edit = QLineEdit(str(self.config.partition_root))
        part_browse = QPushButton("更改目录...")
        part_browse.clicked.connect(self._browse_partition)
        part_open = QPushButton("打开目录")
        part_open.clicked.connect(self._open_partition_dir)
        part_row.addWidget(self.partition_edit, 1)
        part_row.addWidget(part_browse)
        part_row.addWidget(part_open)
        form.addRow("独立数据分区路径:", part_row)

        self.hotkey_combo = QComboBox()
        self.hotkey_combo.addItem("Win + 空格（默认，低级钩子拦截）", "win_space")
        self.hotkey_combo.addItem("Alt + 空格（保留系统 Win+空格 输入法切换）", "alt_space")
        hk_idx = self.hotkey_combo.findData(self.config.get("hotkey_mode", "win_space"))
        if hk_idx >= 0:
            self.hotkey_combo.setCurrentIndex(hk_idx)
        form.addRow("全局唤醒热键:", self.hotkey_combo)

        self.hover_spin = QSpinBox()
        self.hover_spin.setRange(100, 1500)
        self.hover_spin.setSingleStep(50)
        self.hover_spin.setSuffix(" ms")
        self.hover_spin.setValue(int(self.config.get("dock_hover_delay_ms", 500)))
        form.addRow("托盘悬停弹出延迟:", self.hover_spin)

        api_url = f"http://{self.config.get('api_host', '127.0.0.1')}:{self.config.get('api_port', 18765)}/api/log"
        api_lbl = QLineEdit(api_url)
        api_lbl.setReadOnly(True)
        form.addRow("本地 Token 上报接口:", api_lbl)

        lay.addLayout(form)

        vhdx_tip = QLabel(
            f"独立数据分区说明：\n"
            f"· 当前数据分区位于 {self.config.partition_root}（内含 active / prev_month / archive / logs 四个区域）。\n"
            f"· 如需挂载操作系统级独立盘符分区（如 T: 盘），可右键以管理员身份运行 scripts\\创建独立数据分区_VHDX.ps1，再将上方路径指向该盘目录。"
        )
        vhdx_tip.setWordWrap(True)
        vhdx_tip.setStyleSheet("color: #CBD5E1; font-size: 12px; padding: 10px; background: rgba(15,23,42,160); border-radius: 8px;")
        lay.addWidget(vhdx_tip)
        lay.addStretch(1)
        return w

    def _browse_partition(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择独立数据分区根目录")
        if folder:
            self.partition_edit.setText(folder)

    def _open_partition_dir(self) -> None:
        p = Path(self.partition_edit.text().strip() or str(self.config.partition_root))
        p.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(p))  # type: ignore[attr-defined]
        except Exception:
            pass

    def _on_save(self) -> None:
        old_hk = self.config.get("hotkey_mode", "win_space")
        old_part = str(self.config.partition_root)

        self.config.set("dock_hover_delay_ms", self.hover_spin.value(), autosave=False)

        pricing = dict(self.config.get("pricing") or {})
        pricing["currency"] = self.currency_combo.currentData()
        pricing["usd_to_cny"] = float(self.fx_spin.value())
        pricing["daily_budget_cny"] = float(self.daily_budget_spin.value())
        pricing["monthly_budget_cny"] = float(self.monthly_budget_spin.value())
        self.config.set("pricing", pricing, autosave=False)

        collectors = dict(self.config.get("collectors") or {})
        for key, cb in self.collector_cbs.items():
            collectors[key] = cb.isChecked()
        self.config.set("collectors", collectors, autosave=False)

        new_hk = self.hotkey_combo.currentData()
        self.config.set("hotkey_mode", new_hk, autosave=False)
        if new_hk != old_hk:
            self.hotkey_changed = True

        new_part = self.partition_edit.text().strip()
        if new_part and new_part != old_part:
            self.config.set_partition_path(new_part)
            self.partition_changed = True

        self.config.save()
        self.settings_changed = True
        self.accept()


class ArchiveBrowserDialog(QDialog):
    """极简历史月度对比弹窗：一图看懂记录以来的所有月份对比，点击任意月份即看详情。"""

    def __init__(self, storage: TokenStorage, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._months: List[Dict[str, Any]] = []
        self._selected_month: str = ""

        self.setWindowTitle("历史月度对比")
        self.resize(760, 560)
        self.setStyleSheet(DIALOG_QSS)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.overview_lbl = QLabel("加载记录以来的全部月份...")
        self.overview_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #F8FAFC;")
        head.addWidget(self.overview_lbl, 1)

        maint_btn = QPushButton("刷新归档")
        maint_btn.clicked.connect(self._run_maint)
        head.addWidget(maint_btn)
        root.addLayout(head)

        chart_card = QFrame()
        chart_card.setStyleSheet(
            "QFrame { background-color: rgba(30, 41, 59, 175); border: 1px solid rgba(148, 163, 184, 50); border-radius: 12px; }"
        )
        cc_lay = QVBoxLayout(chart_card)
        cc_lay.setContentsMargins(14, 10, 14, 8)
        cc_lay.setSpacing(4)
        hint_lbl = QLabel("点击任意月份柱子，即可切换查看该月对比与模型占比")
        hint_lbl.setStyleSheet("font-size: 11px; color: #94A3B8; background: transparent;")
        cc_lay.addWidget(hint_lbl)

        self.compare_chart = MonthlyCompareChart()
        self.compare_chart.month_selected.connect(self._select_month)
        cc_lay.addWidget(self.compare_chart, 1)
        root.addWidget(chart_card, 5)

        detail_card = QFrame()
        detail_card.setStyleSheet(
            "QFrame { background-color: rgba(30, 41, 59, 175); border: 1px solid rgba(148, 163, 184, 50); border-radius: 12px; }"
        )
        dc_lay = QVBoxLayout(detail_card)
        dc_lay.setContentsMargins(14, 12, 14, 12)
        dc_lay.setSpacing(10)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)
        self.kpi_tot_title, self.kpi_tot_val, self.kpi_tot_sub, c1 = self._make_simple_kpi("当月总消耗", "#38BDF8")
        self.kpi_mom_title, self.kpi_mom_val, self.kpi_mom_sub, c2 = self._make_simple_kpi("较上月变化", "#34D399")
        self.kpi_top_title, self.kpi_top_val, self.kpi_top_sub, c3 = self._make_simple_kpi("主力模型", "#A78BFA")
        for c in (c1, c2, c3):
            kpi_row.addWidget(c, 1)
        dc_lay.addLayout(kpi_row)

        self.models_scroll = QScrollArea()
        self.models_scroll.setWidgetResizable(True)
        self.models_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.models_box = QWidget()
        self.models_box.setStyleSheet("background: transparent;")
        self.models_lay = QVBoxLayout(self.models_box)
        self.models_lay.setContentsMargins(0, 2, 4, 2)
        self.models_lay.setSpacing(7)
        self.models_scroll.setWidget(self.models_box)
        dc_lay.addWidget(self.models_scroll, 1)

        root.addWidget(detail_card, 6)

        foot = QHBoxLayout()
        self.extract_btn = QPushButton("导出该月归档...")
        self.extract_btn.setVisible(False)
        self.extract_btn.clicked.connect(self._on_extract)
        foot.addWidget(self.extract_btn)
        foot.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("PrimaryBtn")
        close_btn.clicked.connect(self.accept)
        foot.addWidget(close_btn)
        root.addLayout(foot)

        self._reload_history()

    @staticmethod
    def _make_simple_kpi(title: str, accent: str) -> tuple[QLabel, QLabel, QLabel, QFrame]:
        box = QFrame()
        box.setStyleSheet(
            "QFrame { background-color: rgba(15, 23, 42, 165); border: 1px solid rgba(255, 255, 255, 22); border-radius: 10px; }"
        )
        lay = QVBoxLayout(box)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(2)
        t = QLabel(title)
        t.setStyleSheet("color: #94A3B8; font-size: 11px; background: transparent;")
        v = QLabel("—")
        v.setStyleSheet(f"color: {accent}; font-size: 17px; font-weight: 800; background: transparent;")
        s = QLabel("")
        s.setStyleSheet("color: #CBD5E1; font-size: 11px; background: transparent;")
        lay.addWidget(t)
        lay.addWidget(v)
        lay.addWidget(s)
        return t, v, s, box

    def _reload_history(self) -> None:
        self._months = self.storage.get_all_months_history()
        if not self._months:
            self.overview_lbl.setText("暂无历史月度记录")
            self.compare_chart.set_data([])
            self.extract_btn.setVisible(False)
            return

        grand_total = sum(int(m["total_tokens"]) for m in self._months)
        peak = max(self._months, key=lambda x: int(x["total_tokens"]))
        self.overview_lbl.setText(
            f"已记录 {len(self._months)} 个月   ·   累计总消耗 {format_tokens(grand_total)}   ·   峰值月份 {peak['month']}（{format_tokens(peak['total_tokens'])}）"
        )

        if not self._selected_month or all(m["month"] != self._selected_month for m in self._months):
            self._selected_month = self._months[-1]["month"]
        self.compare_chart.set_data(self._months, selected_month=self._selected_month)
        self._render_selected_month()

    def _select_month(self, month_key: str) -> None:
        self._selected_month = month_key
        self._render_selected_month()

    def _render_selected_month(self) -> None:
        item = next((m for m in self._months if m["month"] == self._selected_month), None)
        if not item:
            return

        mk = item["month"]
        self.kpi_tot_title.setText(f"{mk} 总消耗（{item['status']}）")
        self.kpi_tot_val.setText(format_tokens(item["total_tokens"]))
        self.kpi_tot_val.setToolTip(f"{format_tokens_exact(item['total_tokens'])} tokens")
        self.kpi_tot_sub.setText(f"约 {item['cost_str']} · {item['request_count']} 次")

        mom_pct = item.get("mom_pct")
        mom_diff = item.get("mom_diff")
        if mom_pct is None:
            self.kpi_mom_val.setText("首个记录月")
            self.kpi_mom_val.setStyleSheet("color: #7DD3FC; font-size: 16px; font-weight: 800; background: transparent;")
            self.kpi_mom_sub.setText("暂无更早月份可对比")
        else:
            up = mom_pct >= 0
            arrow = "↑" if up else "↓"
            col = "#F59E0B" if up else "#34D399"
            self.kpi_mom_val.setText(f"{arrow} {abs(mom_pct):.1f}%")
            self.kpi_mom_val.setStyleSheet(f"color: {col}; font-size: 17px; font-weight: 800; background: transparent;")
            sign = "+" if (mom_diff or 0) >= 0 else ""
            self.kpi_mom_sub.setText(f"差值 {sign}{format_tokens(mom_diff or 0)}")

        top_m = str(item.get("top_model") or "—")
        short_top = top_m if len(top_m) <= 22 else (top_m[:20] + "…")
        self.kpi_top_val.setText(short_top)
        self.kpi_top_val.setToolTip(top_m)
        self.kpi_top_sub.setText(f"占当月 {item.get('top_share_pct', 0.0):.1f}%")

        self.extract_btn.setVisible(bool(item.get("is_archived")))
        self.extract_btn.setText(f"导出 {mk} 归档文件...")

        while self.models_lay.count():
            ch = self.models_lay.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()

        models = item.get("models") or []
        if not models:
            lbl = QLabel("该月暂无模型明细。")
            lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
            self.models_lay.addWidget(lbl)
        else:
            for m_info in models:
                row_f = QFrame()
                row_f.setStyleSheet("QFrame { background: transparent; }")
                rl = QVBoxLayout(row_f)
                rl.setContentsMargins(2, 2, 2, 2)
                rl.setSpacing(4)

                top_r = QHBoxLayout()
                c_hex = m_info["color"]
                name_l = QLabel(f"●  {m_info['model']}")
                name_l.setStyleSheet("color: #F1F5F9; font-size: 12px; font-weight: 600; background: transparent;")
                val_l = QLabel(f"{format_tokens(m_info['total_tokens'])}   ({m_info['share_pct']:.1f}%)")
                val_l.setStyleSheet(f"color: {c_hex}; font-size: 12px; font-weight: 700; background: transparent;")
                top_r.addWidget(name_l, 1)
                top_r.addWidget(val_l)
                rl.addLayout(top_r)

                bar_bg = QFrame()
                bar_bg.setFixedHeight(7)
                bar_bg.setStyleSheet("background-color: rgba(255, 255, 255, 20); border-radius: 3px;")
                bl = QHBoxLayout(bar_bg)
                bl.setContentsMargins(0, 0, 0, 0)
                bl.setSpacing(0)
                w_pct = max(2, int(round(m_info["share_pct"])))
                fill = QFrame()
                fill.setFixedHeight(7)
                fill.setStyleSheet(f"background-color: {c_hex}; border-radius: 3px;")
                bl.addWidget(fill, w_pct)
                if 100 - w_pct > 0:
                    bl.addStretch(100 - w_pct)
                rl.addWidget(bar_bg)
                self.models_lay.addWidget(row_f)
            self.models_lay.addStretch(1)

    def _on_extract(self) -> None:
        if not self._selected_month:
            return
        folder = QFileDialog.getExistingDirectory(self, f"选择 {self._selected_month} 归档导出目录")
        if not folder:
            return
        try:
            dest = self.storage.extract_archive(self._selected_month, Path(folder) / f"DimensionLog_{self._selected_month}")
            QMessageBox.information(self, "导出完成", f"已解压导出至：\n{dest}")
            try:
                os.startfile(str(dest))  # type: ignore[attr-defined]
            except Exception:
                pass
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))

    def _run_maint(self) -> None:
        self.storage.run_monthly_maintenance()
        self._reload_history()
