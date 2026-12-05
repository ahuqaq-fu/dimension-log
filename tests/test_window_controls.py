"""主大屏窗口控制（最小化 / 最大化 / 全屏）状态机回归测试。

不依赖真实 GUI 事件循环，用替身对象驱动 DashboardWindow 的未绑定方法，
验证状态切换与几何保存策略。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core import __version__
from ui.dashboard import DashboardWindow


class _WindowStateFake:
    """模拟 QWidget 的窗口状态 API 与相关按钮。"""

    def __init__(self, maximized: bool = False, fullscreen: bool = False) -> None:
        self._maximized = maximized
        self._fullscreen = fullscreen
        self._zoom_before_fullscreen = "normal"
        self._last_zoom_state = "normal"
        self.btn_maximize = MagicMock()
        self.btn_fullscreen = MagicMock()
        self.showNormal = MagicMock(side_effect=self._do_show_normal)
        self.showMaximized = MagicMock(side_effect=self._do_show_maximized)
        self.showFullScreen = MagicMock(side_effect=self._do_show_fullscreen)
        self.update_backdrop = MagicMock()
        self._is_zoomed = lambda: bool(self._maximized or self._fullscreen)
        self._sync_window_buttons = lambda: DashboardWindow._sync_window_buttons(self)

    def isMaximized(self) -> bool:
        return self._maximized

    def isFullScreen(self) -> bool:
        return self._fullscreen

    def _do_show_normal(self) -> None:
        self._maximized = False
        self._fullscreen = False
        self._last_zoom_state = "normal"

    def _do_show_maximized(self) -> None:
        self._maximized = True
        self._fullscreen = False
        self._last_zoom_state = "maximized"

    def _do_show_fullscreen(self) -> None:
        self._fullscreen = True
        self._maximized = False
        self._last_zoom_state = "fullscreen"


class TestWindowControls(unittest.TestCase):
    def test_version_bumped_to_2_7(self) -> None:
        self.assertEqual(__version__, "2.7.0")

    def test_toggle_maximize_from_normal_then_restore(self) -> None:
        fake = _WindowStateFake()
        DashboardWindow.toggle_maximize(fake)
        self.assertTrue(fake.isMaximized())
        DashboardWindow.toggle_maximize(fake)
        self.assertFalse(fake.isMaximized())

    def test_toggle_fullscreen_from_normal_then_exit(self) -> None:
        fake = _WindowStateFake()
        DashboardWindow.toggle_fullscreen(fake)
        self.assertTrue(fake.isFullScreen())
        self.assertEqual(fake._zoom_before_fullscreen, "normal")
        DashboardWindow.toggle_fullscreen(fake)
        self.assertFalse(fake.isFullScreen())
        self.assertFalse(fake.isMaximized())

    def test_exit_fullscreen_restores_prior_maximized(self) -> None:
        fake = _WindowStateFake(maximized=True)
        DashboardWindow.toggle_fullscreen(fake)
        self.assertTrue(fake.isFullScreen())
        self.assertEqual(fake._zoom_before_fullscreen, "maximized")
        DashboardWindow.toggle_fullscreen(fake)
        self.assertFalse(fake.isFullScreen())
        self.assertTrue(fake.isMaximized())

    def test_maximize_button_exits_fullscreen_first(self) -> None:
        fake = _WindowStateFake(fullscreen=True)
        DashboardWindow.toggle_maximize(fake)
        self.assertFalse(fake.isFullScreen())
        self.assertTrue(fake.isMaximized())

    def test_save_geometry_skipped_when_zoomed(self) -> None:
        fake = _WindowStateFake(maximized=True)
        config = MagicMock()
        fake.config = config
        geom = MagicMock()
        geom.x.return_value = 10
        geom.y.return_value = 20
        geom.width.return_value = 1920
        geom.height.return_value = 1080
        fake.geometry = MagicMock(return_value=geom)
        DashboardWindow._save_geometry(fake)
        config.set.assert_not_called()

        fake._maximized = False
        DashboardWindow._save_geometry(fake)
        config.set.assert_called_once()
        self.assertEqual(
            config.set.call_args.args[1],
            {"x": 10, "y": 20, "w": 1920, "h": 1080},
        )


if __name__ == "__main__":
    unittest.main()
