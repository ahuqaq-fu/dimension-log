"""WorkBuddy token 采集源回归测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core.collectors import AutoCollectorService
from core.config import ConfigManager
from core.storage import TokenStorage

SAMPLE = (
    '[12/5/2026, 5:24:56 PM.970] [Info] [pid=6528] '
    '{"model":"hy4flash-free","input_tokens":31754,"output_tokens":117,'
    '"total_tokens":31871,"cached_read_tokens":28672,'
    '"event_id":"01a24585-5a0d-796c-8b65-f5260487ed7b",'
    '"event_name":"agent.model_call.completed",'
    '"service":"agent-cli","conversation_id":"46fecdab-cd13-4b45-a238-cea465fcc108"}\n'
)


class TestWorkBuddyCollector(unittest.TestCase):
    def test_workbuddy_log_is_collected_and_deduped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            logs = home / ".workbuddy" / "logs" / "2026-12-05"
            logs.mkdir(parents=True)
            (logs / "session.log").write_text(SAMPLE, encoding="utf-8")

            config = ConfigManager(root / "app")
            storage = TokenStorage(config)
            service = AutoCollectorService(config, storage)

            with patch("pathlib.Path.home", return_value=home):
                first = service.sync_once(force_all=True)
                second = service.sync_once(force_all=True)

            self.assertGreaterEqual(first["inserted"], 1)
            self.assertEqual(second["inserted"], 0)
            self.assertEqual(first["by_source"].get("workbuddy"), 1)
            stats = storage.get_dashboard_stats()
            self.assertEqual(stats["month_total"], 31871)


if __name__ == "__main__":
    unittest.main()
