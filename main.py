"""次元记录 (Dimension Log) 应用主入口。

负责单实例互斥、滚动诊断日志、配置与独立分区存储、按月生命周期维护、
本地 HTTP 上报与唤醒服务、全局热键桥接、任务栏悬浮胶囊与系统托盘。
"""

from __future__ import annotations

import argparse
import ctypes
import sys
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

# 确保源码与 PyInstaller 冻结模式下应用根目录均正确解析
if getattr(sys, "frozen", False):
    APP_ROOT = Path(sys.executable).resolve().parent
else:
    APP_ROOT = Path(__file__).resolve().parent
    if str(APP_ROOT) not in sys.path:
        sys.path.insert(0, str(APP_ROOT))

from core import __version__
from core.api_server import LocalAPIServer
from core.collectors import AutoCollectorService
from core.config import ConfigManager
from core.hotkey import GlobalHotkeyListener
from core.logger import close_logging, get_logger, init_logging
from core.single_instance import SingleInstanceGuard, notify_existing_instance_wakeup
from core.storage import TokenStorage
from core.wallpaper import WallpaperManager
from ui.dashboard import DashboardWindow
from ui.taskbar_dock import TaskbarDockWidget, is_autostart_enabled, set_autostart_enabled
from ui.tray_flyout import TrayFlyoutWindow, TrayHoverController


class SignalBridge(QObject):
    """跨线程安全信号桥接（热键线程 & HTTP 服务线程 -> Qt 主线程）。"""

    hotkey_triggered = pyqtSignal()
    data_updated = pyqtSignal()
    wakeup_requested = pyqtSignal()


def create_app_icon() -> QIcon:
    """优先加载专属 ICO 图标（兼容打包内嵌路径），缺失时动态绘制高分屏矢量图标。"""
    candidates = [APP_ROOT / "assets" / "dimension_log.ico"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "dimension_log.ico")
    for ico_path in candidates:
        if ico_path.exists():
            icon = QIcon(str(ico_path))
            if not icon.isNull():
                return icon

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    grad = QLinearGradient(0, 0, 64, 64)
    grad.setColorAt(0.0, QColor("#0284C7"))
    grad.setColorAt(0.55, QColor("#6366F1"))
    grad.setColorAt(1.0, QColor("#9333EA"))
    p.setBrush(grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 16, 16)

    p.setPen(QColor("#FFFFFF"))
    font = p.font()
    font.setPointSize(26)
    font.setBold(True)
    p.setFont(font)
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "✦")
    p.end()
    return QIcon(pix)


def main() -> int:
    # 为 Windows 任务栏绑定独立 AppUserModelID，使其显示次元记录专属图标并支持「固定到任务栏」
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DimensionLog.App.1")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="次元记录 (Dimension Log)")
    parser.add_argument("--minimized", action="store_true", help="启动后仅驻留托盘与任务栏，不自动展开大屏")
    args, qt_args = parser.parse_known_args()

    # 0. 初始化配置与单实例互斥锁（防止重复多开，二次点击直接唤起已有大屏）
    config = ConfigManager(APP_ROOT)
    guard = SingleInstanceGuard()
    if not guard.acquire():
        if not args.minimized:
            notify_existing_instance_wakeup(
                host=str(config.get("api_host", "127.0.0.1")),
                port=int(config.get("api_port", 18765)),
                api_secret=str(config.get("api_secret") or ""),
            )
        guard.release()
        return 0

    init_logging(config.partition_root)
    log = get_logger("main")
    log.info("次元记录 v%s 启动（minimized=%s, partition=%s）", __version__, args.minimized, config.partition_root)

    # Windows 高 DPI 缩放适配
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication([sys.argv[0]] + qt_args)
    app.setApplicationName("次元记录")
    app.setOrganizationName("DimensionLog")
    app.setQuitOnLastWindowClosed(False)

    app_icon = create_app_icon()
    app.setWindowIcon(app_icon)

    # 1. 初始化核心引擎
    storage = TokenStorage(config)
    storage.run_monthly_maintenance()
    wallpaper_mgr = WallpaperManager(config)

    bridge = SignalBridge()

    # 2. 创建主大屏、托盘悬停浮窗与可选悬浮胶囊
    dashboard = DashboardWindow(config, storage, wallpaper_mgr)
    dashboard.setWindowIcon(app_icon)

    flyout = TrayFlyoutWindow(config, storage, app_icon, wallpaper_mgr=wallpaper_mgr)
    flyout.setWindowIcon(app_icon)

    dock = TaskbarDockWidget(config)
    dock.setWindowIcon(app_icon)

    # 3. 连接交互信号
    dashboard.stats_refreshed.connect(dock.update_summary)
    dashboard.stats_refreshed.connect(flyout.refresh_data)
    dashboard.wallpaper_settings_changed.connect(flyout.refresh_backdrop)

    flyout.open_dashboard.connect(dashboard.show_and_focus)
    flyout.open_sessions.connect(lambda: (dashboard.show_and_focus(), dashboard.open_settings("sessions")))
    flyout.open_record.connect(lambda: (dashboard.show_and_focus(), dashboard.open_settings("import")))
    flyout.open_wallpaper.connect(lambda: (dashboard.show_and_focus(), dashboard.open_wallpaper_settings()))
    flyout.open_settings.connect(lambda: (dashboard.show_and_focus(), dashboard.open_settings("logs")))
    flyout.open_archive.connect(lambda: (dashboard.show_and_focus(), dashboard.open_archive_browser()))
    flyout.sync_requested.connect(dashboard.refresh_all)

    dock.hover_wakeup.connect(lambda: flyout.popup_near_anchor(dock.frameGeometry()))
    dock.toggle_dashboard.connect(dashboard.toggle_visibility)
    dock.open_record.connect(lambda: (dashboard.show_and_focus(), dashboard.open_settings("import")))
    dock.open_wallpaper.connect(lambda: (dashboard.show_and_focus(), dashboard.open_wallpaper_settings()))
    dock.open_settings.connect(lambda: (dashboard.show_and_focus(), dashboard.open_settings("sessions")))
    dock.open_archive.connect(lambda: (dashboard.show_and_focus(), dashboard.open_archive_browser()))
    dock.quit_app.connect(app.quit)
    dashboard.hover_delay_changed.connect(dock.set_hover_delay)

    # 同步初始统计至浮窗与胶囊
    init_stats = storage.get_dashboard_stats()
    dock.update_summary(init_stats)
    flyout.refresh_data(init_stats)

    # 4. 启动本地 HTTP Token 上报与单实例唤醒服务
    api_server = LocalAPIServer(
        storage=storage,
        host=str(config.get("api_host", "127.0.0.1")),
        port=int(config.get("api_port", 18765)),
        on_data_updated=bridge.data_updated.emit,
        on_wakeup=bridge.wakeup_requested.emit,
        api_secret=str(config.get("api_secret") or ""),
    )
    api_server.start()
    bridge.data_updated.connect(dashboard.refresh_data)
    bridge.wakeup_requested.connect(lambda: (flyout.hide(), dashboard.show_and_focus()))

    # 4.5 启动本机 14 大 AI 日志自动采集服务
    collector = AutoCollectorService(
        config=config,
        storage=storage,
        on_new_records=lambda _count: bridge.data_updated.emit(),
    )
    dashboard.set_collector(collector)
    collector.start()

    # 5. 启动 Win32 全局低级热键监听（Win+空格 / Alt+空格）
    hotkey_listener = GlobalHotkeyListener(
        on_trigger=bridge.hotkey_triggered.emit,
        mode=str(config.get("hotkey_mode", "win_space")),
    )
    hotkey_listener.start()
    bridge.hotkey_triggered.connect(dashboard.toggle_visibility)
    dashboard.hotkey_mode_changed.connect(hotkey_listener.set_mode)

    # 6. 定时按月生命周期维护（每 30 分钟检查一次跨月快照与上上月 ZIP 归档）
    maint_timer = QTimer()
    maint_timer.setInterval(30 * 60 * 1000)
    maint_timer.timeout.connect(lambda: (storage.run_monthly_maintenance(), dashboard.refresh_data()))
    maint_timer.start()

    # 6.5 实时监听 Wallpaper Engine / 系统壁纸变更（每 5 秒轻量检查，仅可见时重绘）
    wallpaper_mgr.poll_wallpaper_changed()

    def _check_live_wallpaper() -> None:
        if wallpaper_mgr.poll_wallpaper_changed():
            if dashboard.isVisible():
                dashboard.update_backdrop()
            if flyout.isVisible():
                flyout.refresh_backdrop()

    wp_watch_timer = QTimer()
    wp_watch_timer.setInterval(5000)
    wp_watch_timer.timeout.connect(_check_live_wallpaper)
    wp_watch_timer.start()

    # 7. 系统托盘图标、单击唤起大屏、0.5s 悬停浮窗与右键菜单
    tray = QSystemTrayIcon(app_icon, app)
    tray.setToolTip("次元记录 (Dimension Log) · 单击唤起大屏 · 悬停弹出快速面板")
    tray_menu = QMenu()

    act_show = QAction("显示 / 隐藏大屏 (Win + 空格)", tray_menu)
    act_show.triggered.connect(lambda: (flyout.hide(), dashboard.toggle_visibility()))
    tray_menu.addAction(act_show)

    act_wp = QAction("壁纸设置", tray_menu)
    act_wp.triggered.connect(lambda: (flyout.hide(), dashboard.show_and_focus(), dashboard.open_wallpaper_settings()))
    tray_menu.addAction(act_wp)

    act_arch = QAction("历史对比", tray_menu)
    act_arch.triggered.connect(lambda: (flyout.hide(), dashboard.show_and_focus(), dashboard.open_archive_browser()))
    tray_menu.addAction(act_arch)

    act_cfg = QAction("设置（会话 / 导入 / 日志）", tray_menu)
    act_cfg.triggered.connect(lambda: (flyout.hide(), dashboard.show_and_focus(), dashboard.open_settings("sessions")))
    tray_menu.addAction(act_cfg)

    tray_menu.addSeparator()

    act_toggle_capsule = QAction("显示任务栏悬浮胶囊", tray_menu)
    act_toggle_capsule.setCheckable(True)
    act_toggle_capsule.setChecked(bool(config.get("show_taskbar_capsule", False)))

    def _on_toggle_capsule(checked: bool) -> None:
        config.set("show_taskbar_capsule", checked, autosave=True)
        if checked:
            dock.snap_to_taskbar(save=False)
            dock.show()
        else:
            dock.hide()

    act_toggle_capsule.toggled.connect(_on_toggle_capsule)
    dock.hide_capsule.connect(lambda: act_toggle_capsule.setChecked(False))
    tray_menu.addAction(act_toggle_capsule)

    act_autostart = QAction("开机自动启动", tray_menu)
    act_autostart.setCheckable(True)
    act_autostart.setChecked(is_autostart_enabled())
    act_autostart.toggled.connect(lambda checked: set_autostart_enabled(checked, APP_ROOT))
    tray_menu.addAction(act_autostart)

    tray_menu.addSeparator()

    act_exit = QAction("退出次元记录", tray_menu)
    act_exit.triggered.connect(app.quit)
    tray_menu.addAction(act_exit)

    tray.setContextMenu(tray_menu)

    def _on_tray_activated(reason: QSystemTrayIcon.ActivationReason) -> None:
        # 左键单击或双击系统托盘图标：直接唤起 / 切换主大屏
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            flyout.hide()
            dashboard.toggle_visibility()

    tray.activated.connect(_on_tray_activated)
    tray.show()
    dock.set_tray_icon(tray)

    # 启动托盘图标 0.5 秒悬停监听控制器（同时识别任务栏胶囊锚点，避免与胶囊悬停互搏闪退）
    hover_controller = TrayHoverController(
        tray=tray,
        flyout=flyout,
        hover_delay_ms=int(config.get("dock_hover_delay_ms", 500)),
        dock=dock,
    )
    dashboard.hover_delay_changed.connect(hover_controller.set_hover_delay)
    hover_controller.start()

    # 8. 退出清理
    def _cleanup() -> None:
        log.info("次元记录正在退出并释放资源")
        hover_controller.stop()
        collector.stop()
        hotkey_listener.stop()
        api_server.stop()
        flyout.hide()
        tray.hide()
        config.save()
        guard.release()
        close_logging()

    app.aboutToQuit.connect(_cleanup)

    # 9. 按配置决定是否显示任务栏悬浮胶囊，启动时展开主大屏（或 --minimized 仅驻留托盘）
    if bool(config.get("show_taskbar_capsule", False)):
        dock.show()
    if not args.minimized:
        dashboard.show_and_focus()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
