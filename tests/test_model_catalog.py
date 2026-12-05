"""模型目录（单价表 / 配色表 / Antigravity 别名）回归自检。

三道防线：
1. 遮蔽检查：单价表任一条目，用它自己的 pattern 去匹配，必须命中它本身，
   否则说明前面存在更宽泛的规则把它吃掉了（顺序写错）。
2. 历史价检查：v2.5.2 已入库的真实模型标签，重算单价必须与旧表完全一致，
   保证升级后历史花费数字不漂移。
3. 标签稳定性：Antigravity 已有记录的模型 ID，可读标签必须保持原样，
   否则同一个模型会在图表里裂成两条。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from core.collectors import _pretty_antigravity_model  # noqa: E402
from core.config import DEFAULT_MODEL_COLORS  # noqa: E402
from core.pricing import DEFAULT_PRICING_RULES, FALLBACK_PRICE, PricingEngine  # noqa: E402


# v2.5.2 原始单价表（升级前快照，用于历史价回归比对）
LEGACY_PRICING_RULES = (
    ("gemini-4-neon", {"input": 2.50, "cached_input": 0.25, "output": 15.00}),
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
    ("gemini", {"input": 0.50, "cached_input": 0.125, "output": 2.00}),
    ("deepseek-v4.1-flash", {"input": 0.14, "cached_input": 0.014, "output": 0.56}),
    ("deepseek-v4-pro", {"input": 0.55, "cached_input": 0.07, "output": 2.19}),
    ("deepseek-v4", {"input": 0.27, "cached_input": 0.04, "output": 1.10}),
    ("deepseek-flash", {"input": 0.14, "cached_input": 0.014, "output": 0.56}),
    ("deepseek-r1", {"input": 0.55, "cached_input": 0.14, "output": 2.19}),
    ("deepseek-reasoner", {"input": 0.55, "cached_input": 0.14, "output": 2.19}),
    ("deepseek-v3", {"input": 0.27, "cached_input": 0.07, "output": 1.10}),
    ("deepseek-chat", {"input": 0.27, "cached_input": 0.07, "output": 1.10}),
    ("deepseek", {"input": 0.27, "cached_input": 0.07, "output": 1.10}),
    ("gpt-6-luna", {"input": 2.50, "cached_input": 0.25, "output": 10.00}),
    ("gpt-6", {"input": 2.50, "cached_input": 0.25, "output": 10.00}),
    ("gpt-5-nano", {"input": 0.10, "cached_input": 0.01, "output": 0.40}),
    ("gpt-5-mini", {"input": 0.30, "cached_input": 0.03, "output": 1.20}),
    ("gpt-5.3-codex", {"input": 1.75, "cached_input": 0.18, "output": 7.00}),
    ("gpt-5", {"input": 2.00, "cached_input": 0.20, "output": 8.00}),
    ("gpt-4.1-nano", {"input": 0.10, "cached_input": 0.025, "output": 0.40}),
    ("gpt-4.1-mini", {"input": 0.40, "cached_input": 0.10, "output": 1.60}),
    ("gpt-4.1", {"input": 2.00, "cached_input": 0.50, "output": 8.00}),
    ("gpt-4o-mini", {"input": 0.15, "cached_input": 0.075, "output": 0.60}),
    ("gpt-4o", {"input": 2.50, "cached_input": 1.25, "output": 10.00}),
    ("o4-mini", {"input": 1.10, "cached_input": 0.275, "output": 4.40}),
    ("o3-pro", {"input": 20.00, "cached_input": 5.00, "output": 80.00}),
    ("o3-mini", {"input": 1.10, "cached_input": 0.55, "output": 4.40}),
    ("o3", {"input": 2.00, "cached_input": 0.50, "output": 8.00}),
    ("o1", {"input": 15.00, "cached_input": 7.50, "output": 60.00}),
    ("codex", {"input": 2.00, "cached_input": 0.25, "output": 8.00}),
    ("claude-opus-4", {"input": 15.00, "cached_input": 1.50, "output": 75.00}),
    ("claude-4-opus", {"input": 15.00, "cached_input": 1.50, "output": 75.00}),
    ("claude-opus", {"input": 15.00, "cached_input": 1.50, "output": 75.00}),
    ("claude-sonnet-4", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-4-sonnet", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-4", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-3-7", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-3.7", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("claude-haiku-4", {"input": 1.00, "cached_input": 0.10, "output": 5.00}),
    ("claude-3-5-haiku", {"input": 0.80, "cached_input": 0.08, "output": 4.00}),
    ("claude-3.5-haiku", {"input": 0.80, "cached_input": 0.08, "output": 4.00}),
    ("claude-haiku", {"input": 0.80, "cached_input": 0.08, "output": 4.00}),
    ("claude", {"input": 3.00, "cached_input": 0.30, "output": 15.00}),
    ("qwen3.8-max", {"input": 0.80, "cached_input": 0.16, "output": 3.20}),
    ("qwen3.8-flash", {"input": 0.07, "cached_input": 0.014, "output": 0.28}),
    ("qwen3-coder", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    ("qwen-max", {"input": 0.80, "cached_input": 0.16, "output": 3.20}),
    ("qwen-plus", {"input": 0.25, "cached_input": 0.05, "output": 1.00}),
    ("qwen-turbo", {"input": 0.06, "cached_input": 0.015, "output": 0.24}),
    ("qwen", {"input": 0.20, "cached_input": 0.04, "output": 0.80}),
    ("minimax-m3", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    ("minimax", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    ("glm-5", {"input": 0.60, "cached_input": 0.12, "output": 2.40}),
    ("glm-4", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),
    ("glm", {"input": 0.40, "cached_input": 0.08, "output": 1.60}),
    ("kimi-k2", {"input": 0.60, "cached_input": 0.15, "output": 2.50}),
    ("kimi", {"input": 0.60, "cached_input": 0.15, "output": 2.50}),
    ("moonshot", {"input": 0.60, "cached_input": 0.15, "output": 2.50}),
    ("doubao", {"input": 0.15, "cached_input": 0.03, "output": 0.60}),
    ("hunyuan", {"input": 0.30, "cached_input": 0.06, "output": 1.20}),
    ("grok-4", {"input": 3.00, "cached_input": 0.75, "output": 15.00}),
    ("grok-3", {"input": 3.00, "cached_input": 0.75, "output": 15.00}),
    ("grok", {"input": 2.00, "cached_input": 0.50, "output": 10.00}),
    ("codestral", {"input": 0.30, "cached_input": 0.08, "output": 0.90}),
    ("devstral", {"input": 0.30, "cached_input": 0.08, "output": 0.90}),
    ("mistral", {"input": 0.50, "cached_input": 0.12, "output": 1.50}),
    ("llama", {"input": 0.15, "cached_input": 0.04, "output": 0.60}),
    ("lm studio", {"input": 0.0, "cached_input": 0.0, "output": 0.0}),
    ("ollama", {"input": 0.0, "cached_input": 0.0, "output": 0.0}),
)

# 升级前 Partition_Data 里真实出现过的模型标签（含 2026-11 / 2026-12 两个库）
RECORDED_LABELS = (
    "DSH (deepseek-v4.1-flash)",
    "DSH (deepseek-flash)",
    "DSH (gpt-6-luna)",
    "DSH (deepseek-v4-pro)",
    "DSH (qwen3.8-max)",
    "DSH (minimax-m3)",
    "DSH (qwen3.8-flash)",
    "DSH (gemini-3-flash-preview)",
    "Antigravity (Gemini 4 Neon High)",
    "Antigravity (Gemini 4 Neon Low)",
    "Antigravity (Qwen3.8 Max)",
    "Gemini CLI (gemini-3.5-flash-lite)",
    "Gemini CLI (gemini-flash-lite-latest)",
    "Codex (gpt-6-luna)",
)

# 升级前 _pretty_antigravity_model 对已入库 ID 的输出
LEGACY_AGY_LABELS = {
    "gemini-4-neon-high": "Antigravity (Gemini 4 Neon High)",
    "gemini-4-neon-low": "Antigravity (Gemini 4 Neon Low)",
    "gemini-4-neon-medium": "Antigravity (Gemini 4 Neon Medium)",
    "gemini-4-neon": "Antigravity (Gemini 4 Neon)",
    "qwen3.8-max": "Antigravity (Qwen3.8 Max)",
}


def _legacy_rates(model_name: str) -> dict:
    lower = (model_name or "").strip().lower().replace(" ", "-")
    for pattern, rate in LEGACY_PRICING_RULES:
        if pattern in lower:
            return rate
    return FALLBACK_PRICE


class TestPricingCatalog(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = PricingEngine({})

    def test_no_rule_is_shadowed(self) -> None:
        """每条规则用自己的 pattern 查询，必须命中自己，不能被前面的规则截胡。"""
        shadowed = []
        for idx, (pattern, rate) in enumerate(DEFAULT_PRICING_RULES):
            got = self.engine.resolve_rates(pattern)
            if got is not rate:
                winner = next(
                    (p for p, r in DEFAULT_PRICING_RULES[:idx] if p in pattern.lower()), "?"
                )
                shadowed.append(f"{pattern} 被 {winner} 遮蔽")
        self.assertEqual(shadowed, [])

    def test_no_duplicate_pattern(self) -> None:
        patterns = [p for p, _ in DEFAULT_PRICING_RULES]
        dupes = sorted({p for p in patterns if patterns.count(p) > 1})
        self.assertEqual(dupes, [])

    def test_recorded_labels_keep_legacy_price(self) -> None:
        """历史数据里的模型标签，单价必须与 v2.5.2 完全一致。"""
        drifted = []
        for label in RECORDED_LABELS:
            new = self.engine.resolve_rates(label)
            old = _legacy_rates(label)
            if new != old:
                drifted.append(f"{label}: {old} -> {new}")
        self.assertEqual(drifted, [])

    def test_legacy_patterns_keep_price(self) -> None:
        """旧表覆盖过的模型名，新旧解析结果必须一致（只增不改）。"""
        allowed_diffs = {
            # 有意修复：旧 pattern "lm studio" 带空格永远匹配不上，未知本地模型被兜底价高估
            "lm studio",
        }
        changed = []
        for pattern, _old_rate in LEGACY_PRICING_RULES:
            if pattern in allowed_diffs:
                continue
            new_rate = self.engine.resolve_rates(pattern)
            old_rate = _legacy_rates(pattern)
            if new_rate != old_rate:
                changed.append(f"{pattern}: {old_rate} -> {new_rate}")
        self.assertEqual(changed, [])

    def test_free_and_local_models_cost_zero(self) -> None:
        zero = {"input": 0.0, "cached_input": 0.0, "output": 0.0}
        for name in (
            "gemini-2.0-flash-exp:free",
            "deepseek/deepseek-chat:free",
            "grok-code-fast-1:free",
            "LM Studio (my-local-model)",
            "LM Studio (unknown-local-llm)",
        ):
            self.assertEqual(self.engine.resolve_rates(name), zero, name)

    def test_local_runtime_still_priced_by_family(self) -> None:
        """本地运行时若跑的是已知家族模型，仍按该家族的 API 等价单价折算（保持旧行为）。"""
        self.assertEqual(self.engine.resolve_rates("Ollama (llama-3.1-8b)"), self.engine.resolve_rates("llama"))
        self.assertEqual(self.engine.resolve_rates("LM Studio (qwen2.5-coder)"), self.engine.resolve_rates("qwen"))

    def test_lm_studio_zero_rule_now_reachable(self) -> None:
        """回归：旧版 "lm studio" 带空格永远匹配不上，未知本地模型会被兜底价高估。"""
        self.assertEqual(_legacy_rates("LM Studio (my-local-model)"), FALLBACK_PRICE)
        self.assertEqual(
            self.engine.resolve_rates("LM Studio (my-local-model)"),
            {"input": 0.0, "cached_input": 0.0, "output": 0.0},
        )

    def test_custom_price_still_wins_over_free(self) -> None:
        engine = PricingEngine({"custom_prices": {"my-model:free": {"input": 1.0, "cached_input": 0.5, "output": 2.0}}})
        self.assertEqual(engine.resolve_rates("my-model:free")["input"], 1.0)

    def test_new_models_are_recognized(self) -> None:
        """抽查新增型号：不能落到兜底价。"""
        for name in (
            "claude-sonnet-4-5",
            "claude-opus-4-1",
            "claude-haiku-4-5",
            "claude-3-5-sonnet-20241022",
            "claude-3-haiku-20240307",
            "anthropic.claude-3-opus-20240229-v1:0",
            "gpt-5.1-codex-max",
            "gpt-5-pro",
            "gpt-oss-120b",
            "gpt-4-turbo-2024-04-09",
            "o3-deep-research",
            "codex-mini-latest",
            "text-embedding-3-large",
            "deepseek-v3.2-exp",
            "deepseek-coder",
            "qwen3-max-preview",
            "qwen3-vl-plus",
            "glm-4.6",
            "glm-4.5-air",
            "minimax-m2",
            "kimi-k2-turbo-preview",
            "grok-code-fast-1",
            "grok-4-fast",
            "mistral-large-latest",
            "magistral-medium",
            "llama-4-maverick",
            "phi-4-mini",
            "amazon-nova-pro-v1:0",
            "command-r-plus-08-2024",
            "jamba-1.5-large",
            "ernie-4.5-turbo",
            "composer-1",
            "learnlm-2.0-pro-experimental",
            "gemma-3-27b-it",
        ):
            # 用身份判断：部分规则的单价数值恰好与兜底价相同（如 ernie-4.5），不能只比值
            self.assertIsNot(self.engine.resolve_rates(name), FALLBACK_PRICE, name)


class TestAntigravityLabels(unittest.TestCase):
    def test_recorded_labels_unchanged(self) -> None:
        for raw, expected in LEGACY_AGY_LABELS.items():
            self.assertEqual(_pretty_antigravity_model(raw), expected, raw)

    def test_new_ids_readable(self) -> None:
        cases = {
            "claude-sonnet-4-5": "Antigravity (Claude Sonnet 4.5)",
            "claude-sonnet-4-5-thinking": "Antigravity (Claude Sonnet 4.5 Thinking)",
            "claude-opus-4-1": "Antigravity (Claude Opus 4.1)",
            "gpt-oss-120b": "Antigravity (GPT-OSS 120B)",
            "gpt-6-luna": "Antigravity (GPT-6 Luna)",
            "deepseek-v4.1-flash": "Antigravity (DeepSeek V4.1 Flash)",
            "glm-5": "Antigravity (GLM-5)",
            "minimax-m3": "Antigravity (MiniMax M3)",
            "kimi-k2": "Antigravity (Kimi K2)",
            "grok-code-fast-1": "Antigravity (Grok Code Fast 1)",
            "gemini-3-pro-preview": "Antigravity (Gemini 3 Pro Preview)",
            "gemini-4-neon-high-thinking": "Antigravity (Gemini 4 Neon High Thinking)",
            "": "Antigravity",
        }
        for raw, expected in cases.items():
            self.assertEqual(_pretty_antigravity_model(raw), expected, raw)

    def test_label_price_not_fallback(self) -> None:
        """Antigravity 标签生成后，仍要能被单价表识别。"""
        engine = PricingEngine({})
        for raw in ("claude-sonnet-4-5", "gpt-oss-120b", "deepseek-v4.1-flash", "glm-5", "qwen3.8-max"):
            label = _pretty_antigravity_model(raw)
            self.assertNotEqual(engine.resolve_rates(label), FALLBACK_PRICE, label)


class TestColorCatalog(unittest.TestCase):
    def test_no_duplicate_key_semantics(self) -> None:
        keys = list(DEFAULT_MODEL_COLORS)
        self.assertEqual(len(keys), len(set(keys)))

    def test_hex_format(self) -> None:
        for k, v in DEFAULT_MODEL_COLORS.items():
            self.assertRegex(v, r"^#[0-9A-Fa-f]{6}$", k)

    def test_recorded_labels_keep_color(self) -> None:
        """已入库标签的配色不能被新增键抢走（否则图表颜色会跳变）。"""
        legacy_colors = {
            "Antigravity": "#38BDF8", "Gemini CLI": "#60A5FA", "DSH": "#8B5CF6",
            "DSH-Hub": "#A78BFA", "Codex": "#10B981", "Copilot": "#2DD4BF",
            "OpenCode": "#F472B6", "Claude Code": "#F59E0B", "Cursor": "#3B82F6",
            "Cline": "#FB923C", "Roo Code": "#F97316", "Kilo Code": "#EAB308",
            "Windsurf": "#06B6D4", "Continue": "#22C55E", "Aider": "#84CC16",
            "OpenClaw": "#EC4899", "LM Studio": "#6366F1", "Ollama": "#94A3B8",
            "GPT-6": "#10B981", "GPT-5": "#10B981", "GPT-4o": "#10B981",
            "GPT-4.1": "#34D399", "o3": "#059669", "o4-mini": "#14B8A6",
            "Claude": "#F59E0B", "Gemini": "#38BDF8", "DeepSeek": "#8B5CF6",
            "Qwen": "#EC4899", "MiniMax": "#F43F5E", "GLM": "#14B8A6",
            "Kimi": "#F43F5E", "Doubao": "#0EA5E9", "Grok": "#A3E635",
            "Llama": "#818CF8", "Mistral": "#FB7185",
        }

        def match(table: dict, name: str):
            lower = name.lower()
            for k, v in table.items():
                if k.lower() in lower or lower in k.lower():
                    return v
            return None

        for label in RECORDED_LABELS:
            self.assertEqual(match(DEFAULT_MODEL_COLORS, label), match(legacy_colors, label), label)


if __name__ == "__main__":
    unittest.main(verbosity=2)
