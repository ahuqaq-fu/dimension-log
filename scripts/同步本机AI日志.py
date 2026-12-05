"""手动执行一次本机 Antigravity / Gemini CLI / DeepSeek Harness (DSH) 日志全量同步。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core.collectors import AutoCollectorService
from core.config import ConfigManager
from core.storage import TokenStorage


def main() -> None:
    force = "--force" in sys.argv
    cfg = ConfigManager(APP_ROOT)
    st = TokenStorage(cfg)
    collector = AutoCollectorService(cfg, st)
    res = collector.sync_once(force_all=force)
    stats = st.get_dashboard_stats()
    print("同步结果:", json.dumps(res, ensure_ascii=False, indent=2))
    print(f"历史总消耗: {stats['all_time_total']:,} | 本月: {stats['month_total']:,} | 上月: {stats['prev_month_summary']['total_tokens']:,}")
    print("分模型统计:")
    for m in stats["model_breakdown"]:
        print(
            f"  - {m['model']}: 5h={m['last_5h']:,} | 周={m['week']:,} | 本月={m['month']:,} | 上月={m['prev_month']:,}"
        )


if __name__ == "__main__":
    main()
