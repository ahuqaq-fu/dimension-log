"""外部 AI 脚本 / 代理向次元记录本地服务 (127.0.0.1:18765) 自动上报 Token 的示例。"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict, Optional

API_BASE = "http://127.0.0.1:18765"


def report_token_usage(
    model: str,
    input_tokens: int,
    output_tokens: int,
    note: str = "",
    timestamp: Optional[str] = None,
    api_base: str = API_BASE,
) -> Dict[str, Any]:
    """向次元记录上报一次 AI 模型 Token 消耗。

    参数:
        model: 模型名称，如 "GPT-4o" / "Claude 3.7 Sonnet" / "Gemini 2.5 Pro" / "DeepSeek-R1"
        input_tokens: 输入 Token 数
        output_tokens: 输出 Token 数
        note: 可选备注信息
        timestamp: 可选 ISO 时间字符串（不传则使用当前时间）
    """
    payload: Dict[str, Any] = {
        "model": model,
        "input_tokens": int(input_tokens),
        "output_tokens": int(output_tokens),
        "source": "api",
        "note": note,
    }
    if timestamp:
        payload["timestamp"] = timestamp

    req = urllib.request.Request(
        url=f"{api_base}/api/log",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def query_stats(model: Optional[str] = None, api_base: str = API_BASE) -> Dict[str, Any]:
    """查询当前次元记录汇总统计。"""
    url = f"{api_base}/api/stats"
    if model:
        from urllib.parse import urlencode

        url = f"{url}?{urlencode({'model': model})}"
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


if __name__ == "__main__":
    print("正在向次元记录上报一条示例 Token 消耗...")
    res = report_token_usage(
        model="Gemini 2.5 Pro",
        input_tokens=15800,
        output_tokens=6200,
        note="上报示例脚本测试",
    )
    print("上报结果:", json.dumps(res, ensure_ascii=False, indent=2))

    stats = query_stats()
    data = stats.get("data", {})
    print(f"当前本月总量: {data.get('month_total', 0):,} tokens | 今日总量: {data.get('today_total', 0):,} tokens")
