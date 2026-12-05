"""多模型 Token 单价表与多币种费用 / 缓存命中省钱核算引擎 (v2.2 扩充模型目录)。

单价单位统一为：美元 / 每百万 Token (USD per 1M tokens)：
- input: 未命中缓存的输入单价
- cached_input: 命中 Prompt Cache 的输入单价
- output: 输出（含思考推理）单价
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple


# 按关键词优先级从具体到通用匹配（小写子串，空格自动转为连字符）
# 规则按「具体 → 通用」排列，命中即返回，新增型号务必插在同族通用规则之前。
# 行尾标注「估算」= 官方未公开单价（或为订阅制），按同档模型等价折算；
# 需要精确数字时可在 设置 → 费用 → 自定义单价 里覆盖，无需改代码。
DEFAULT_PRICING_RULES: Tuple[Tuple[str, Dict[str, float]], ...] = (
    # ---------------- Google Gemini / Gemma 系列 ----------------
    ("gemini-4-neon", {"input": 2.50, "cached_input": 0.25, "output": 15.00}),
    ("gemini-4-pro", {"input": 3.00, "cached_input": 0.30, "output": 18.00}),  # 估算
    ("gemini-4-flash", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("gemini-4", {"input": 2.50, "cached_input": 0.25, "output": 15.00}),
    ("gemini-3.5-pro", {"input": 1.50, "cached_input": 0.30, "output": 10.00}),
    ("gemini-3.5-flash-lite", {"input": 0.075, "cached_input": 0.019, "output": 0.30}),
    ("gemini-3.5-flash", {"input": 0.15, "cached_input": 0.038, "output": 0.60}),
    ("gemini-3-pro", {"input": 1.25, "cached_input": 0.31, "output": 10.00}),
    ("gemini-3-flash", {"input": 0.15, "cached_input": 0.038, "output": 0.60}),
    ("gemini-2.5-pro", {"input": 1.25, "cached_input": 0.31, "output": 10.00}),
    ("gemini-2.5-flash-lite", {"input": 0.075, "cached_input": 0.019, "output": 0.30}),
    ("gemini-2.5-flash", {"input": 0.15, "cached_input": 0.038, "output": 0.60}),
    ("gemini-2.0-flash", {"input": 0.10, "cached_input": 0.025, "output": 0.40}),
    ("gemini-flash-lite", {"input": 0.075, "cached_input": 0.019, "output": 0.30}),
    ("gemini-embedding", {"input": 0.025, "cached_input": 0.0, "output": 0.0}),
    ("learnlm", {"input": 0.0, "cached_input": 0.0, "output": 0.0}),  # Gemini CLI 免费实验模型
    ("gemma-3", {"input": 0.10, "cached_input": 0.025, "output": 0.40}),  # 估算（托管 Gemma）
    ("gemma", {"input": 0.05, "cached_input": 0.01, "output": 0.20}),  # 估算
    ("gemini", {"input": 0.50, "cached_input": 0.125, "output": 2.00}),
    # ---------------- DeepSeek 系列 ----------------
    ("deepseek-v4.1-flash", {"input": 0.14, "cached_input": 0.014, "output": 0.56}),
    ("deepseek-v4-pro", {"input": 0.55, "cached_input": 0.07, "output": 2.19}),
    ("deepseek-v4", {"input": 0.27, "cached_input": 0.04, "output": 1.10}),
    ("deepseek-v3.2", {"input": 0.27, "cached_input": 0.07, "output": 1.10}),  # 估算
    ("deepseek-v3.1", {"input": 0.27, "cached_input": 0.07, "output": 1.10}),  # 估算
    ("deepseek-flash", {"input": 0.14, "cached_input": 0.014, "output": 0.56}),
    ("deepseek-r2", {"input": 0.55, "cached_input": 0.14, "output": 2.19}),  # 估算
    ("deepseek-r1", {"input": 0.55, "cached_input": 0.14, "output": 2.19}),
    ("deepseek-reasoner", {"input": 0.55, "cached_input": 0.14, "output": 2.19}),
    ("deepseek-coder", {"input": 0.14, "cached_input": 0.014, "output": 0.28}),
    ("deepseek-v3", {"input": 0.27, "cached_input": 0.07, "output": 1.10}),
    ("deepseek-chat", {"input": 0.27, "cached_input": 0.07, "output": 1.10}),
    ("deepseek", {"input": 0.27, "cached_input": 0.07, "output": 1.10}),
    # ---------------- OpenAI / Codex / o 系列 ----------------
    ("gpt-6-luna", {"input": 2.50, "cached_input": 0.25, "output": 10.00}),
    ("gpt-6-codex", {"input": 2.50, "cached_input": 0.25, "output": 10.00}),  # 估算
    ("gpt-6-mini", {"input": 0.50, "cached_input": 0.05, "output": 2.00}),  # 估算
    ("gpt-6-nano", {"input": 0.15, "cached_input": 0.015, "output": 0.60}),  # 估算
    ("gpt-6", {"input": 2.50, "cached_input": 0.25, "output": 10.00}),
    ("gpt-5.3-codex", {"input": 1.75, "cached_input": 0.18, "output": 7.00}),
    ("gpt-5.2-codex", {"input": 1.50, "cached_input": 0.15, "output": 6.00}),  # 估算
    ("gpt-5.1-codex", {"input": 1.25, "cached_input": 0.125, "output": 10.00}),
    ("gpt-5-codex", {"input": 1.25, "cached_input": 0.125, "output": 10.00}),
    ("gpt-5.2", {"input": 1.75, "cached_input": 0.175, "output": 14.00}),  # 估算
    ("gpt-5.1", {"input": 1.25, "cached_input": 0.125, "output": 10.00}),
    ("gpt-5-pro", {"input": 15.00, "cached_input": 1.50, "output": 120.00}),
    ("gpt-5-nano", {"input": 0.10, "cached_input": 0.01, "output": 0.40}),
    ("gpt-5-mini", {"input": 0.30, "cached_input": 0.03, "output": 1.20}),
    ("gpt-5", {"input": 2.00, "cached_input": 0.20, "output": 8.00}),
    ("gpt-4.5", {"input": 75.00, "cached_input": 18.75, "output": 150.00}),
    ("gpt-4.1-nano", {"input": 0.10, "cached_input": 0.025, "output": 0.40}),
    ("gpt-4.1-mini", {"input": 0.40, "cached_input": 0.10, "output": 1.60}),
    ("gpt-4.1", {"input": 2.00, "cached_input": 0.50, "output": 8.00}),
    ("gpt-4o-mini", {"input": 0.15, "cached_input": 0.075, "output": 0.60}),
    ("gpt-4o", {"input": 2.50, "cached_input": 1.25, "output": 10.00}),
    ("gpt-4-turbo", {"input": 10.00, "cached_input": 2.50, "output": 30.00}),
    ("gpt-4", {"input": 30.00, "cached_input": 7.50, "output": 60.00}),
    ("gpt-3.5-turbo", {"input": 0.50, "cached_input": 0.25, "output": 1.50}),
    ("gpt-3.5", {"input": 1.50, "cached_input": 0.75, "output": 2.00}),  # 估算
    ("gpt-oss-120b", {"input": 0.15, "cached_input": 0.0, "output": 0.60}),  # 估算（开放权重托管价）
    ("gpt-oss-20b", {"input": 0.05, "cached_input": 0.0, "output": 0.20}),  # 估算
    ("gpt-oss", {"input": 0.10, "cached_input": 0.0, "output": 0.40}),  # 估算
    ("o4-mini", {"input": 1.10, "cached_input": 0.275, "output": 4.40}),
    ("o3-pro", {"input": 20.00, "cached_input": 5.00, "output": 80.00}),
    ("o3-mini", {"input": 1.10, "cached_input": 0.55, "output": 4.40}),
    ("o3-deep-research", {"input": 10.00, "cached_input": 2.50, "output": 40.00}),
    ("o3", {"input": 2.00, "cached_input": 0.50, "output": 8.00}),
    ("o1-pro", {"input": 150.00, "cached_input": 37.50, "output": 600.00}),
    ("o1", {"input": 15.00, "cached_input": 7.50, "output": 60.00}),
    ("codex-mini", {"input": 1.50, "cached_input": 0.375, "output": 6.00}),
    ("codex", {"input": 2.00, "cached_input": 0.25, "output": 8.00}),
    ("computer-use-preview", {"input": 2.50, "cached_input": 1.25, "output": 10.00}),
    ("text-embedding-3-large", {"input": 0.13, "cached_input": 0.0, "output": 0.0}),
    ("text-embedding-3-small", {"input": 0.02, "cached_input": 0.0, "output": 0.0}),
    # ---------------- Anthropic / Claude 系列 ----------------
    ("claude-opus-4", {"input": 15.00, "cached_input": 1.50, "output": 75.00}),
    ("claude-4-opus", {"input": 15.00, "cached_input": 1.50, "output": 75.00}),
    ("claude-opus", {"input": 15.00, "cached_input": 1.50, "output": 75.00}),
    ("claude-sonnet-4", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-4-sonnet", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-4", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-3-7", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-3.7", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-3-5-sonnet", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-3.5-sonnet", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-haiku-4", {"input": 1.00, "cached_input": 0.10, "output": 5.00}),
    ("claude-3-5-haiku", {"input": 0.80, "cached_input": 0.08, "output": 4.00}),
    ("claude-3.5-haiku", {"input": 0.80, "cached_input": 0.08, "output": 4.00}),
    ("claude-3-haiku", {"input": 0.25, "cached_input": 0.03, "output": 1.25}),
    ("claude-haiku", {"input": 0.80, "cached_input": 0.08, "output": 4.00}),
    ("claude-3-opus", {"input": 15.00, "cached_input": 1.50, "output": 75.00}),
    ("claude-instant", {"input": 1.63, "cached_input": 0.41, "output": 5.51}),
    ("claude-2", {"input": 8.00, "cached_input": 2.00, "output": 11.00}),
    ("claude", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    # ---------------- 通义千问 Qwen / 智谱 GLM / MiniMax / Kimi / 豆包 / 混元 ----------------
    ("qwen3.8-max", {"input": 0.80, "cached_input": 0.16, "output": 3.20}),
    ("qwen3.8-flash", {"input": 0.07, "cached_input": 0.014, "output": 0.28}),
    ("qwen3.8", {"input": 0.50, "cached_input": 0.10, "output": 2.00}),  # 估算
    ("qwen3-max", {"input": 0.80, "cached_input": 0.16, "output": 3.20}),  # 估算
    ("qwen3-vl", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("qwen3-coder", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    ("qwen3", {"input": 0.25, "cached_input": 0.05, "output": 1.00}),  # 估算
    ("qwen-coder", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("qwen-vl-max", {"input": 0.20, "cached_input": 0.04, "output": 0.80}),  # 估算
    ("qwen-vl-plus", {"input": 0.10, "cached_input": 0.02, "output": 0.40}),  # 估算
    ("qwen-max", {"input": 0.80, "cached_input": 0.16, "output": 3.20}),
    ("qwen-plus", {"input": 0.25, "cached_input": 0.05, "output": 1.00}),
    ("qwen-turbo", {"input": 0.06, "cached_input": 0.015, "output": 0.24}),
    ("qwen-long", {"input": 0.07, "cached_input": 0.014, "output": 0.28}),  # 估算
    ("qvq", {"input": 0.25, "cached_input": 0.05, "output": 1.00}),  # 估算
    ("qwen", {"input": 0.20, "cached_input": 0.04, "output": 0.80}),
    ("minimax-m3", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    ("minimax-m2", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    ("minimax-m1", {"input": 0.55, "cached_input": 0.11, "output": 2.20}),
    ("minimax-text", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("minimax", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    ("abab", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算（MiniMax 早期系列）
    ("glm-5", {"input": 0.60, "cached_input": 0.12, "output": 2.40}),
    ("glm-4.6", {"input": 0.60, "cached_input": 0.11, "output": 2.20}),
    ("glm-4.5-air", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    ("glm-4.5v", {"input": 0.60, "cached_input": 0.12, "output": 2.40}),  # 估算
    ("glm-4.5", {"input": 0.60, "cached_input": 0.12, "output": 2.40}),  # 估算
    ("glm-4-air", {"input": 0.15, "cached_input": 0.03, "output": 0.60}),  # 估算
    ("glm-4-plus", {"input": 0.60, "cached_input": 0.12, "output": 2.40}),  # 估算
    ("glm-4-long", {"input": 0.15, "cached_input": 0.03, "output": 0.60}),  # 估算
    ("glm-4v", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),  # 估算
    ("glm-4", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),
    ("glm-z1", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),  # 估算
    ("chatglm", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),
    ("glm", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),
    ("kimi-k2-turbo", {"input": 0.60, "cached_input": 0.15, "output": 2.50}),  # 估算
    ("kimi-k2", {"input": 0.60, "cached_input": 0.15, "output": 2.50}),
    ("kimi-latest", {"input": 0.60, "cached_input": 0.15, "output": 2.50}),  # 估算
    ("kimi", {"input": 0.60, "cached_input": 0.15, "output": 2.50}),
    ("moonshot-v1", {"input": 0.60, "cached_input": 0.15, "output": 2.50}),
    ("moonshot", {"input": 0.60, "cached_input": 0.15, "output": 2.50}),
    ("doubao-seed", {"input": 0.15, "cached_input": 0.03, "output": 0.60}),  # 估算
    ("doubao-pro", {"input": 0.11, "cached_input": 0.02, "output": 0.42}),  # 估算
    ("doubao-lite", {"input": 0.04, "cached_input": 0.01, "output": 0.16}),  # 估算
    ("doubao", {"input": 0.15, "cached_input": 0.03, "output": 0.60}),
    ("hunyuan-turbo", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("hunyuan-large", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),  # 估算
    ("hunyuan-t1", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("hunyuan", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    # ---------------- xAI Grok / Meta Llama / Mistral / 其他厂商 / 本地开源 ----------------
    ("grok-code-fast", {"input": 0.20, "cached_input": 0.05, "output": 1.50}),
    ("grok-4-fast", {"input": 0.20, "cached_input": 0.05, "output": 0.50}),
    ("grok-4", {"input": 3.00, "cached_input": 0.75, "output": 15.00}),
    ("grok-3-mini", {"input": 0.30, "cached_input": 0.075, "output": 1.50}),
    ("grok-3", {"input": 3.00, "cached_input": 0.75, "output": 15.00}),
    ("grok-2", {"input": 2.00, "cached_input": 0.50, "output": 10.00}),
    ("grok", {"input": 2.00, "cached_input": 0.50, "output": 10.00}),
    ("codestral", {"input": 0.30, "cached_input": 0.08, "output": 0.90}),
    ("devstral", {"input": 0.30, "cached_input": 0.08, "output": 0.90}),
    ("magistral", {"input": 2.00, "cached_input": 0.50, "output": 5.00}),
    ("ministral", {"input": 0.10, "cached_input": 0.03, "output": 0.30}),  # 估算
    ("mixtral", {"input": 0.30, "cached_input": 0.08, "output": 0.90}),  # 估算
    ("mistral-large", {"input": 2.00, "cached_input": 0.50, "output": 6.00}),
    ("mistral-medium", {"input": 0.40, "cached_input": 0.10, "output": 2.00}),
    ("mistral-small", {"input": 0.10, "cached_input": 0.03, "output": 0.30}),
    ("mistral-saba", {"input": 0.35, "cached_input": 0.09, "output": 1.05}),
    ("mistral", {"input": 0.50, "cached_input": 0.12, "output": 1.50}),
    ("llama-4", {"input": 0.20, "cached_input": 0.05, "output": 0.80}),  # 估算
    ("llama-3.3", {"input": 0.15, "cached_input": 0.04, "output": 0.60}),  # 估算
    ("llama-3.1", {"input": 0.15, "cached_input": 0.04, "output": 0.60}),  # 估算
    ("llama", {"input": 0.15, "cached_input": 0.04, "output": 0.60}),
    ("phi-4", {"input": 0.10, "cached_input": 0.025, "output": 0.40}),  # 估算
    ("phi-3.5", {"input": 0.05, "cached_input": 0.01, "output": 0.20}),  # 估算
    ("phi-3", {"input": 0.05, "cached_input": 0.01, "output": 0.20}),  # 估算
    ("nova-premier", {"input": 1.60, "cached_input": 0.40, "output": 6.40}),
    ("nova-pro", {"input": 0.80, "cached_input": 0.20, "output": 3.20}),
    ("nova-lite", {"input": 0.06, "cached_input": 0.015, "output": 0.24}),
    ("nova-micro", {"input": 0.035, "cached_input": 0.009, "output": 0.14}),
    ("command-r-plus", {"input": 2.50, "cached_input": 0.625, "output": 10.00}),
    ("command-r", {"input": 0.15, "cached_input": 0.0375, "output": 0.60}),
    ("command", {"input": 0.15, "cached_input": 0.04, "output": 0.60}),  # 估算
    ("jamba", {"input": 0.20, "cached_input": 0.05, "output": 0.40}),
    ("ernie-4.5", {"input": 0.50, "cached_input": 0.10, "output": 2.00}),  # 估算
    ("ernie-x1", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("ernie", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("wenxin", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("yi-lightning", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("yi-large", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),  # 估算
    ("yi-vision", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("step-3", {"input": 0.50, "cached_input": 0.10, "output": 2.00}),  # 估算
    ("step-2", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),  # 估算
    ("step-1", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("baichuan", {"input": 0.14, "cached_input": 0.03, "output": 0.56}),  # 估算
    ("internlm", {"input": 0.10, "cached_input": 0.02, "output": 0.40}),  # 估算
    ("sensenova", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("sensechat", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),  # 估算
    ("reka", {"input": 0.30, "cached_input": 0.08, "output": 1.20}),  # 估算
    ("composer", {"input": 0.50, "cached_input": 0.125, "output": 2.50}),  # 估算（Cursor 自研模型）
    ("text-embedding", {"input": 0.10, "cached_input": 0.0, "output": 0.0}),
    # 本地运行时兜底：上面的家族规则都没命中时按 0 计（本地推理不产生 API 费用）。
    # 注意 pattern 必须写连字符——resolve_rates 会把模型名里的空格转成 "-"，
    # 旧版写成 "lm studio" 带空格，因此永远匹配不上，一直走兜底价。
    # Ollama 同理但无法在此兜底：任何含 "ollama" 的名字都含子串 "llama"，
    # 会先被 llama 家族规则命中（本地模型按 API 等价单价折算，与 LM Studio 行为一致）；
    # 若要真正按 0 计，在 设置 → 费用 → 自定义单价 里加 "ollama": {input/cached_input/output: 0} 即可。
    ("lm-studio", {"input": 0.0, "cached_input": 0.0, "output": 0.0}),
)

FALLBACK_PRICE: Dict[str, float] = {"input": 0.50, "cached_input": 0.10, "output": 2.00}

CURRENCY_SYMBOLS: Dict[str, str] = {
    "CNY": "￥",
    "USD": "$",
    "EUR": "€",
    "JPY": "¥",
}


class PricingEngine:
    """根据模型名、输入/缓存/输出 Token 数计算美元花费与缓存节省金额。"""

    def __init__(self, pricing_cfg: Optional[Dict[str, Any]] = None) -> None:
        self.cfg = pricing_cfg or {}

    @property
    def currency(self) -> str:
        c = str(self.cfg.get("currency", "CNY")).upper()
        return c if c in CURRENCY_SYMBOLS else "CNY"

    @property
    def usd_to_cny(self) -> float:
        try:
            v = float(self.cfg.get("usd_to_cny", 7.25))
            return v if v > 0 else 7.25
        except Exception:
            return 7.25

    def exchange_rate(self, currency: Optional[str] = None) -> float:
        cur = (currency or self.currency).upper()
        if cur == "USD":
            return 1.0
        if cur == "CNY":
            return self.usd_to_cny
        if cur == "EUR":
            return 0.92
        if cur == "JPY":
            return 152.0
        return self.usd_to_cny

    def resolve_rates(self, model_name: str) -> Dict[str, float]:
        """按自定义覆盖 -> 内置规则 -> 兜底单价匹配模型每百万 Token 单价 (USD)。"""
        raw = (model_name or "").strip()
        overrides = self.cfg.get("custom_prices") or {}
        if raw in overrides and isinstance(overrides[raw], dict):
            ov = overrides[raw]
            return {
                "input": float(ov.get("input", FALLBACK_PRICE["input"])),
                "cached_input": float(ov.get("cached_input", FALLBACK_PRICE["cached_input"])),
                "output": float(ov.get("output", FALLBACK_PRICE["output"])),
            }

        lower = raw.lower().replace(" ", "-")
        for key, rate in overrides.items():
            if isinstance(rate, dict) and key.lower() in lower:
                return {
                    "input": float(rate.get("input", FALLBACK_PRICE["input"])),
                    "cached_input": float(rate.get("cached_input", FALLBACK_PRICE["cached_input"])),
                    "output": float(rate.get("output", FALLBACK_PRICE["output"])),
                }

        # OpenRouter / Gemini CLI 等的免费档模型（形如 xxx:free、xxx-free）不计费；
        # 放在自定义单价之后，保证用户手填的 custom_prices 优先级最高。
        if ":free" in lower or lower.endswith("-free") or lower.endswith("(free)"):
            return {"input": 0.0, "cached_input": 0.0, "output": 0.0}

        for pattern, rate in DEFAULT_PRICING_RULES:
            if pattern in lower:
                return rate
        return FALLBACK_PRICE

    def calc_cost_usd(
        self,
        model_name: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
    ) -> Tuple[float, float]:
        """返回 (实际花费 USD, 缓存节省 USD)。"""
        rates = self.resolve_rates(model_name)
        inp = max(0, int(input_tokens or 0))
        out = max(0, int(output_tokens or 0))
        cached = max(0, min(inp, int(cached_tokens or 0)))
        uncached_inp = inp - cached

        cost_usd = (
            uncached_inp * rates["input"]
            + cached * rates["cached_input"]
            + out * rates["output"]
        ) / 1_000_000.0

        saved_usd = max(0.0, cached * (rates["input"] - rates["cached_input"]) / 1_000_000.0)
        return cost_usd, saved_usd

    def convert(self, usd_amount: float, currency: Optional[str] = None) -> float:
        return float(usd_amount or 0.0) * self.exchange_rate(currency)

    def format_money(self, usd_amount: float, currency: Optional[str] = None) -> str:
        cur = (currency or self.currency).upper()
        sym = CURRENCY_SYMBOLS.get(cur, "￥")
        val = self.convert(usd_amount, cur)
        if abs(val) >= 1000:
            return f"{sym}{val:,.1f}"
        if abs(val) >= 1:
            return f"{sym}{val:.2f}"
        if abs(val) >= 0.01:
            return f"{sym}{val:.3f}"
        if val == 0:
            return f"{sym}0.00"
        return f"{sym}{val:.4f}"
