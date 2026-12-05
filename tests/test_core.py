"""次元记录 (Dimension Log) 核心与 UI 自动化回归测试套件。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core.api_server import LocalAPIServer
from core.config import ConfigManager
from core.logger import clear_logs, close_logging, get_logger, init_logging, read_recent_logs
from core.pricing import PricingEngine
from core.single_instance import SingleInstanceGuard, notify_existing_instance_wakeup
from core.storage import TokenStorage
from core.wallpaper import WallpaperManager


class TestDimensionLogCore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = ConfigManager(self.root)
        self.storage = TokenStorage(self.config)

    def tearDown(self) -> None:
        close_logging()
        self._tmp.cleanup()

    def test_storage_dedup_and_all_months_history(self) -> None:
        now = datetime.now()
        self.storage.record_tokens(
            model="Antigravity (Gemini)",
            input_tokens=10000,
            output_tokens=2000,
            cached_tokens=8000,
            timestamp=now,
            external_id="ext-1",
            session_id="sess-a",
        )
        # 相同 external_id 幂等去重
        self.storage.record_tokens(
            model="Antigravity (Gemini)",
            input_tokens=10000,
            output_tokens=2000,
            cached_tokens=8000,
            timestamp=now,
            external_id="ext-1",
            session_id="sess-a",
        )
        stats = self.storage.get_dashboard_stats()
        self.assertEqual(stats["month_total"], 12000)
        self.assertEqual(stats["month_requests"], 1)
        history = self.storage.get_all_months_history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["total_tokens"], 12000)

    def test_pricing_cache_savings(self) -> None:
        engine = PricingEngine(self.config.get("pricing") or {})
        cost_with_cache, saved = engine.calc_cost_usd(
            model_name="Gemini 2.5 Pro",
            input_tokens=1_000_000,
            output_tokens=100_000,
            cached_tokens=800_000,
        )
        self.assertGreater(cost_with_cache, 0.0)
        self.assertGreater(saved, 0.0)
        self.assertTrue(engine.format_money(1.0, "CNY").startswith("￥"))

    def test_rolling_logger(self) -> None:
        log_path = init_logging(self.config.partition_root)
        self.assertTrue(log_path.parent.exists())
        get_logger("test").info("hello_dimension_log_test")
        content = read_recent_logs(50)
        self.assertIn("hello_dimension_log_test", content)
        self.assertTrue(clear_logs())

    def test_api_security_and_wakeup(self) -> None:
        woke = threading.Event()
        srv = LocalAPIServer(
            storage=self.storage,
            host="127.0.0.1",
            port=0,
            on_wakeup=woke.set,
        )
        self.assertTrue(srv.start())
        try:
            port = srv.bound_port
            # 非本机 Origin 必须拦截返回 403
            bad_req = Request(
                f"http://127.0.0.1:{port}/api/health",
                headers={"Origin": "https://evil.example.com"},
            )
            with self.assertRaises(HTTPError) as ctx:
                urlopen(bad_req, timeout=2)
            self.assertEqual(ctx.exception.code, 403)

            # 本机 /api/wakeup 正常触发唤醒回调
            self.assertTrue(notify_existing_instance_wakeup("127.0.0.1", port))
            self.assertTrue(woke.wait(timeout=1.5))
        finally:
            srv.stop()

    def test_single_instance_guard(self) -> None:
        name = f"Local\\DimensionLog_TestMutex_{os.getpid()}"
        g1 = SingleInstanceGuard(name)
        g2 = SingleInstanceGuard(name)
        try:
            self.assertTrue(g1.acquire())
            self.assertFalse(g2.acquire())
            self.assertTrue(g2.already_running)
        finally:
            g2.release()
            g1.release()

    def test_wallpaper_cache_release(self) -> None:
        wm = WallpaperManager(self.config)
        img = wm.render_window_backdrop(0, 0, 400, 300, 0, 0, 1280, 720)
        self.assertGreater(img.size[0], 0)
        self.assertGreater(img.size[1], 0)
        self.assertIsNotNone(wm._cached_blurred_img)
        wm.release_dashboard_cache()
        self.assertIsNone(wm._cached_blurred_img)


class TestDimensionLogUISmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_windows_and_dialogs_construct(self) -> None:
        from ui.dashboard import DashboardWindow
        from ui.dialogs import ArchiveBrowserDialog, SettingsDialog, WallpaperDialog
        from ui.taskbar_dock import TaskbarDockWidget
        from ui.tray_flyout import TrayFlyoutWindow

        with tempfile.TemporaryDirectory() as td:
            cfg = ConfigManager(Path(td))
            init_logging(cfg.partition_root)
            storage = TokenStorage(cfg)
            wm = WallpaperManager(cfg)

            dash = DashboardWindow(cfg, storage, wm)
            self.assertEqual(dash.btn_refresh.text(), "刷新")
            self.assertEqual(dash.btn_wallpaper.text(), "壁纸")
            self.assertEqual(dash.btn_settings.text(), "设置")

            wp_dlg = WallpaperDialog(cfg, wm, dash)
            self.assertEqual(wp_dlg.windowTitle(), "壁纸设置")

            set_dlg = SettingsDialog(cfg, storage, None, initial_tab="logs", parent=dash)
            self.assertEqual(set_dlg.tabs.count(), 5)
            self.assertEqual(set_dlg.tabs.currentIndex(), 2)

            arch_dlg = ArchiveBrowserDialog(storage, dash)
            self.assertEqual(arch_dlg.windowTitle(), "历史月度对比")

            flyout = TrayFlyoutWindow(cfg, storage, wallpaper_mgr=wm)
            dock = TaskbarDockWidget(cfg)
            self.assertIsNotNone(flyout)
            self.assertIsNotNone(dock)
            close_logging()


if __name__ == "__main__":
    unittest.main(verbosity=2)
