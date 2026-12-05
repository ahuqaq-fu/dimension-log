"""任务栏固定悬浮胶囊小组件：贴合 Windows 任务栏置顶固定、悬停唤醒、锁定位与开机自启管理。"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PyQt6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QMenu, QWidget

from core.config import ConfigManager
from ui import format_tokens


HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
GW_HWNDNEXT = 2


if sys.platform == "win32":
    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    _user32 = ctypes.windll.user32
    _user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _user32.FindWindowW.restype = wintypes.HWND
    _user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    _user32.FindWindowExW.restype = wintypes.HWND
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL


def _startup_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "次元记录.lnk"


def is_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    return _startup_shortcut_path().exists()


def set_autostart_enabled(enabled: bool, app_root: Path) -> bool:
    if sys.platform != "win32":
        return False
    lnk = _startup_shortcut_path()
    if not enabled:
        lnk.unlink(missing_ok=True)
        return True

    if getattr(sys, "frozen", False):
        target = str(Path(sys.executable).resolve())
        arguments = "--minimized"
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        target = str(pythonw if pythonw.exists() else Path(sys.executable))
        main_py = str(app_root / "main.py")
        arguments = f'"{main_py}" --minimized'

    def _ps_quote(text: str) -> str:
        return "'" + str(text).replace("'", "''") + "'"

    ico = str(app_root / "assets" / "dimension_log.ico")
    ps_cmd = (
        f"$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk))}); "
        f"$sc.TargetPath = {_ps_quote(target)}; "
        f"$sc.Arguments = {_ps_quote(arguments)}; "
        f"$sc.WorkingDirectory = {_ps_quote(str(app_root))}; "
        f"$sc.Description = '次元记录 (Dimension Log)'; "
        + (f"$sc.IconLocation = {_ps_quote(ico + ',0')}; " if Path(ico).exists() else "")
        + "$sc.Save()"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except Exception:
        return False


class TaskbarDockWidget(QWidget):
    """固定贴靠在 Windows 任务栏上的紧凑毛玻璃悬浮胶囊。"""

    hover_wakeup = pyqtSignal()
    toggle_dashboard = pyqtSignal()
    open_record = pyqtSignal()
    open_wallpaper = pyqtSignal()
    open_settings = pyqtSignal()
    open_archive = pyqtSignal()
    hide_capsule = pyqtSignal()
    quit_app = pyqtSignal()

    def __init__(self, config: ConfigManager) -> None:
        super().__init__()
        self.config = config
        self._tray_icon: Optional[Any] = None
        self._hovered = False
        self._dragging = False
        self._press_global: Optional[QPoint] = None
        self._drag_offset: Optional[QPoint] = None
        self._locked = bool(self.config.get("dock_locked", True))
        self._pinned = bool(self.config.get("dock_pinned_to_taskbar", True))
        self._top_tick_count = 0
        # 任务栏自动隐藏时 Shell_TrayWnd 会移出屏幕，缓存最后一次可见矩形避免胶囊消失
        self._last_tray_rect: Optional[QRect] = None
        self._last_notify_rect: Optional[QRect] = None

        self.setWindowTitle("次元记录 · 任务栏胶囊")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedHeight(32)
        self.setMinimumWidth(196)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(int(self.config.get("dock_hover_delay_ms", 280)))
        self._hover_timer.timeout.connect(self._on_hover_timeout)

        # 无焦点 Win32 HWND_TOPMOST 保活（仅在可见时运行，隐藏时自动停止，零后台开销）
        self._top_timer = QTimer(self)
        self._top_timer.setInterval(1200)
        self._top_timer.timeout.connect(self._keep_pinned_on_taskbar)

        self._init_ui()
        if self._pinned:
            self.snap_to_taskbar()
        else:
            self._restore_position()

    def _init_ui(self) -> None:
        lay = QHBoxLayout(self)
        lay.setContentsMargins(11, 3, 13, 3)
        lay.setSpacing(7)

        self.dot_lbl = QLabel("✦")
        self.dot_lbl.setStyleSheet("color: #38BDF8; font-size: 13px; font-weight: 800; background: transparent;")
        lay.addWidget(self.dot_lbl)

        self.name_lbl = QLabel("次元记录")
        self.name_lbl.setStyleSheet(
            'color: #F8FAFC; font-family: "Microsoft YaHei UI"; font-size: 12px; font-weight: 700; background: transparent;'
        )
        lay.addWidget(self.name_lbl)

        sep = QLabel("|")
        sep.setStyleSheet("color: rgba(148, 163, 184, 130); font-size: 11px; background: transparent;")
        lay.addWidget(sep)

        self.token_lbl = QLabel("今日 0")
        self.token_lbl.setStyleSheet(
            'color: #7DD3FC; font-family: "Microsoft YaHei UI"; font-size: 12px; font-weight: 700; background: transparent;'
        )
        lay.addWidget(self.token_lbl)

        self._refresh_tooltip(0, 0)

    def _refresh_tooltip(self, today_t: int, month_t: int) -> None:
        lock_state = "已固定锁定在任务栏（右键可解锁拖拽）" if self._locked else "已解锁，按住可拖拽位置（右键可重新锁定）"
        self.setToolTip(
            f"次元记录 (Dimension Log)\n"
            f"今日消耗: {format_tokens(today_t)} tokens  |  本月累计: {format_tokens(month_t)} tokens\n"
            f"悬停或单击唤醒大屏 · {lock_state}"
        )

    def set_tray_icon(self, tray_icon: Any) -> None:
        self._tray_icon = tray_icon
        if self._pinned:
            self.snap_to_taskbar(save=False)

    def set_hover_delay(self, ms: int) -> None:
        self._hover_timer.setInterval(max(80, min(1500, int(ms))))

    def update_summary(self, stats: Dict[str, Any]) -> None:
        today_t = int(stats.get("today_total", 0))
        month_t = int(stats.get("month_total", 0))
        new_text = f"今日 {format_tokens(today_t)}"
        self._refresh_tooltip(today_t, month_t)
        if new_text == self.token_lbl.text():
            return
        self.token_lbl.setText(new_text)
        # 仅在目标宽度确实变化超过 2px 时才微调胶囊位置，杜绝定时数据刷新导致闪烁
        target_w = max(self.sizeHint().width(), 196)
        if abs(target_w - self.width()) > 2:
            if self._pinned:
                self.snap_to_taskbar(save=False)
            else:
                self.resize(target_w, self.height())

    # ------------------------------------------------------------------
    # Windows 任务栏精确贴靠与 HWND_TOPMOST 保活
    # ------------------------------------------------------------------
    def _detect_taskbar_rects_logical(self) -> Optional[Tuple[QRect, Optional[QRect]]]:
        """检测任务栏逻辑坐标；自动隐藏时沿用最后一次可见位置，避免胶囊被带出屏幕。"""
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return None
        dpr = max(1.0, float(screen.devicePixelRatio()))
        sg = screen.geometry()

        tray_q: Optional[QRect] = None
        notify_q: Optional[QRect] = None

        if sys.platform == "win32":
            try:
                tray_hwnd = _user32.FindWindowW("Shell_TrayWnd", None)
                if tray_hwnd:
                    r_tray = _RECT()
                    if _user32.GetWindowRect(tray_hwnd, ctypes.byref(r_tray)):
                        tw = r_tray.right - r_tray.left
                        th = r_tray.bottom - r_tray.top
                        if tw > 100 and th > 20:
                            cand = QRect(
                                int(round(r_tray.left / dpr)),
                                int(round(r_tray.top / dpr)),
                                int(round(tw / dpr)),
                                int(round(th / dpr)),
                            )
                            # 自动隐藏时 Shell_TrayWnd 会被移出屏幕；只接受与屏幕有实质交集的矩形
                            if cand.intersects(sg) and cand.top() < sg.bottom() - 8 and cand.height() >= 24:
                                tray_q = cand
                                notify_hwnd = _user32.FindWindowExW(tray_hwnd, None, "TrayNotifyWnd", None)
                                if notify_hwnd:
                                    r_not = _RECT()
                                    if _user32.GetWindowRect(notify_hwnd, ctypes.byref(r_not)):
                                        nw = r_not.right - r_not.left
                                        nh = r_not.bottom - r_not.top
                                        if nw > 20 and nh > 16:
                                            nq = QRect(
                                                int(round(r_not.left / dpr)),
                                                int(round(r_not.top / dpr)),
                                                int(round(nw / dpr)),
                                                int(round(nh / dpr)),
                                            )
                                            if nq.intersects(sg):
                                                notify_q = nq
            except Exception:
                pass

        if tray_q is not None:
            self._last_tray_rect = tray_q
            self._last_notify_rect = notify_q
            return tray_q, notify_q

        # 任务栏自动隐藏/未就绪：沿用最后一次可见位置，杜绝胶囊消失
        if self._last_tray_rect is not None and self._last_tray_rect.intersects(sg):
            return self._last_tray_rect, self._last_notify_rect

        # 回退方案：使用屏幕全区域与可用工作区差值计算底部任务栏区域
        full = screen.geometry()
        avail = screen.availableGeometry()
        bar_h = full.bottom() - avail.bottom()
        if bar_h < 24:
            bar_h = 40
        fallback = QRect(full.x(), full.bottom() - bar_h + 1, full.width(), bar_h)
        self._last_tray_rect = fallback
        self._last_notify_rect = None
        return fallback, None

    def _get_tray_icon_left_logical(self, tray_rect: QRect) -> Optional[int]:
        """若本应用系统托盘图标位于任务栏可见区，返回其逻辑左边界作为额外避让参考。"""
        if self._tray_icon is None:
            return None
        try:
            r = self._tray_icon.geometry()
            if not r.isValid() or r.width() <= 0 or r.height() <= 0:
                return None
            screen = QGuiApplication.primaryScreen()
            if screen:
                dpr = max(1.0, float(screen.devicePixelRatio()))
                vg = screen.virtualGeometry()
                if dpr > 1.05 and not vg.adjusted(-40, -40, 40, 40).contains(r.center()):
                    r = QRect(
                        int(round(r.x() / dpr)),
                        int(round(r.y() / dpr)),
                        int(round(r.width() / dpr)),
                        int(round(r.height() / dpr)),
                    )
            # 仅采纳处于任务栏右半区的有效托盘图标坐标
            if tray_rect.left() + tray_rect.width() // 2 < r.left() < tray_rect.right():
                return int(r.left())
        except Exception:
            pass
        return None

    def _compute_pinned_geometry(self) -> Optional[Tuple[int, int, int, int]]:
        """纯计算任务栏安全贴靠坐标（绝不在计算中调用 adjustSize 触发窗口闪烁）。"""
        detected = self._detect_taskbar_rects_logical()
        if not detected:
            return None
        tray_rect, notify_rect = detected
        h = min(34, max(28, tray_rect.height() - 10))
        w = max(self.sizeHint().width(), 196)
        y = tray_rect.y() + max(0, (tray_rect.height() - h) // 2)

        # Windows 11 的 TrayNotifyWnd 左边界常不包含折叠箭头「^」(约 32~40px)，
        # 额外预留 64px 避让间距，彻底杜绝胶囊遮挡系统托盘图标。
        right_bound: Optional[int] = None
        if notify_rect and notify_rect.left() > tray_rect.left() + w + 80:
            right_bound = notify_rect.left()

        icon_left = self._get_tray_icon_left_logical(tray_rect)
        if icon_left is not None:
            right_bound = min(right_bound, icon_left) if right_bound is not None else icon_left

        if right_bound is not None:
            x = right_bound - w - 64
        else:
            x = tray_rect.right() - w - 380

        x = max(tray_rect.left() + 8, min(tray_rect.right() - w - 8, x))
        return x, y, w, h

    def snap_to_taskbar(self, save: bool = True) -> None:
        """精确贴靠固定到 Windows 任务栏内部（仅当几何变化时才移动/缩放，避免闪烁）。"""
        geo = self._compute_pinned_geometry()
        if not geo:
            return
        x, y, w, h = geo
        if self.height() != h:
            self.setFixedHeight(h)
        if abs(self.width() - w) > 1:
            self.resize(w, h)
        if abs(self.x() - x) > 1 or abs(self.y() - y) > 1:
            self.move(x, y)
        self._pinned = True
        self.config.set("dock_pinned_to_taskbar", True, autosave=False)
        if save:
            self._save_position()
        self._keep_pinned_on_taskbar()

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._top_timer.isActive():
            self._top_timer.start()
        if self._pinned:
            QTimer.singleShot(0, lambda: self.snap_to_taskbar(save=False))

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        super().hideEvent(event)
        # 用户主动隐藏时停表；系统原因导致的隐藏保留看门狗以便自动恢复
        if not bool(self.config.get("show_taskbar_capsule", True)):
            self._top_timer.stop()

    def _restore_position(self) -> None:
        pos = self.config.get("dock_position") or {}
        x, y = pos.get("x"), pos.get("y")
        if x is not None and y is not None:
            self.move(int(x), int(y))
            return
        self.snap_to_taskbar(save=True)

    def _save_position(self) -> None:
        p = self.pos()
        self.config.set("dock_position", {"x": p.x(), "y": p.y()}, autosave=True)

    @staticmethod
    def _is_above_taskbar(hwnd: int) -> bool:
        """判断当前胶囊窗口 Z 序是否已位于任务栏 (Shell_TrayWnd) 上方，避免重复 SetWindowPos 引发闪烁。"""
        if sys.platform != "win32":
            return True
        try:
            tray_hwnd = _user32.FindWindowW("Shell_TrayWnd", None)
            if not tray_hwnd:
                return True
            # 若前台窗口覆盖整个主屏（如全屏视频/游戏），不强行置顶打扰
            fg = _user32.GetForegroundWindow()
            if fg and fg != tray_hwnd and fg != hwnd:
                r_fg = _RECT()
                screen = QGuiApplication.primaryScreen()
                if screen and _user32.GetWindowRect(fg, ctypes.byref(r_fg)):
                    dpr = max(1.0, float(screen.devicePixelRatio()))
                    sg = screen.geometry()
                    if (r_fg.right - r_fg.left) >= int(sg.width() * dpr) - 2 and (r_fg.bottom - r_fg.top) >= int(sg.height() * dpr) - 2:
                        return True
            cur = _user32.GetWindow(hwnd, GW_HWNDNEXT)
            steps = 0
            while cur and steps < 64:
                if cur == tray_hwnd:
                    return True
                cur = _user32.GetWindow(cur, GW_HWNDNEXT)
                steps += 1
        except Exception:
            return True
        return False

    def _keep_pinned_on_taskbar(self) -> None:
        if not self.isVisible():
            # 系统或任务栏重启导致的隐藏可自动恢复；用户主动隐藏由配置控制
            if bool(self.config.get("show_taskbar_capsule", True)) and self._pinned:
                self.show()
            return
        # 每 ~4.8 秒静默复核一次系统托盘左边界，仅当真实偏移 > 6px 才移动
        self._top_tick_count += 1
        if self._pinned and not self._dragging and self._top_tick_count % 4 == 0:
            geo = self._compute_pinned_geometry()
            if geo:
                tx, ty, tw, th = geo
                if abs(self.x() - tx) > 6 or abs(self.y() - ty) > 2 or abs(self.width() - tw) > 2:
                    if self.height() != th:
                        self.setFixedHeight(th)
                    if abs(self.width() - tw) > 2:
                        self.resize(tw, th)
                    self.move(tx, ty)
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                # 仅当任务栏真正盖住胶囊时才补一次置顶，且去掉 SWP_SHOWWINDOW 杜绝周期性闪烁
                if not self._is_above_taskbar(hwnd):
                    _user32.SetWindowPos(
                        hwnd,
                        HWND_TOPMOST,
                        0,
                        0,
                        0,
                        0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                    )
                return
            except Exception:
                pass
        self.raise_()

    # ------------------------------------------------------------------
    # 鼠标悬停 / 点击 / 拖拽 / 右键菜单
    # ------------------------------------------------------------------
    def _on_hover_timeout(self) -> None:
        if self._hovered and not self._dragging:
            self.hover_wakeup.emit()

    def enterEvent(self, event: Any) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        self._hover_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hovered = False
        self._hover_timer.stop()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._hover_timer.stop()
            self._press_global = event.globalPosition().toPoint()
            self._drag_offset = self._press_global - self.frameGeometry().topLeft()
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802
        if self._press_global is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            if self._locked:
                event.accept()
                return
            cur = event.globalPosition().toPoint()
            if (cur - self._press_global).manhattanLength() > 5:
                self._dragging = True
            if self._dragging and self._drag_offset is not None:
                self.move(cur - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._press_global is not None:
            was_dragging = self._dragging
            self._press_global = None
            self._drag_offset = None
            self._dragging = False
            if was_dragging:
                self._pinned = False
                self.config.set("dock_pinned_to_taskbar", False, autosave=False)
                self._save_position()
            else:
                self.toggle_dashboard.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event: Any) -> None:  # noqa: N802
        self._hover_timer.stop()
        menu = QMenu(self)
        menu.setStyleSheet(
            """
            QMenu {
                background-color: #0F172A;
                color: #F8FAFC;
                border: 1px solid rgba(56, 189, 248, 120);
                border-radius: 8px;
                padding: 4px;
            }
            QMenu::item {
                padding: 6px 18px;
                border-radius: 5px;
            }
            QMenu::item:selected {
                background-color: #0284C7;
            }
            """
        )
        act_toggle = menu.addAction("打开 / 隐藏大屏")
        act_wp = menu.addAction("壁纸设置")
        act_arch = menu.addAction("历史对比")
        act_cfg = menu.addAction("设置（会话 / 导入 / 日志）")
        menu.addSeparator()

        act_snap = menu.addAction("贴靠固定在任务栏（系统托盘左侧）")
        lock_text = "✓ 已锁定位置（点击解锁拖拽）" if self._locked else "锁定当前位置"
        act_lock = menu.addAction(lock_text)
        act_hide = menu.addAction("隐藏此胶囊（仅留托盘图标）")

        auto_on = is_autostart_enabled()
        act_auto = menu.addAction("✓ 开机自动启动并驻留任务栏" if auto_on else "开启开机自动启动并驻留任务栏")

        menu.addSeparator()
        act_quit = menu.addAction("退出次元记录")

        chosen = menu.exec(event.globalPos())
        if chosen == act_toggle:
            self.toggle_dashboard.emit()
        elif chosen == act_wp:
            self.open_wallpaper.emit()
        elif chosen == act_arch:
            self.open_archive.emit()
        elif chosen == act_cfg:
            self.open_settings.emit()
        elif chosen == act_snap:
            self._locked = True
            self.config.set("dock_locked", True, autosave=False)
            self.snap_to_taskbar(save=True)
        elif chosen == act_lock:
            self._locked = not self._locked
            self.config.set("dock_locked", self._locked, autosave=True)
        elif chosen == act_hide:
            self.hide_capsule.emit()
        elif chosen == act_auto:
            set_autostart_enabled(not auto_on, self.config.app_root)
        elif chosen == act_quit:
            self.quit_app.emit()

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        radius = rect.height() / 2.0
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        grad = QLinearGradient(0, 0, self.width(), self.height())
        if self._hovered:
            grad.setColorAt(0.0, QColor(18, 36, 68, 238))
            grad.setColorAt(1.0, QColor(36, 28, 78, 238))
            border_c = QColor(125, 211, 252, 235)
        else:
            grad.setColorAt(0.0, QColor(15, 23, 42, 218))
            grad.setColorAt(1.0, QColor(24, 30, 56, 218))
            border_c = QColor(56, 189, 248, 125) if self._pinned else QColor(148, 163, 184, 110)

        p.fillPath(path, grad)
        p.setPen(QPen(border_c, 1.15))
        p.drawPath(path)
