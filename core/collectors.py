"""本机多 AI 客户端 Token 自动增量采集引擎 (v2.0)。

支持 7 大本地 AI 工具的实时增量监控与历史回填（基于 external_id 幂等去重，含缓存与会话 ID）：
1. Antigravity: ~/.gemini/antigravity*/brain/*/.system_generated/logs/transcript.jsonl
2. Gemini CLI: ~/.gemini/tmp/*/chats/session-*.jsonl
3. DeepSeek Harness (DSH): ~/.dsh/sessions/**/session.v4.jsonl.zstd (及 *.jsonl)
4. OpenAI Codex: ~/.codex/sessions/**/rollout-*.jsonl
5. GitHub Copilot: ~/.copilot/data.db 及 ~/.copilot/session-state/**/*.jsonl
6. OpenCode: ~/.local/share/opencode/opencode.db
7. Claude Code: ~/.claude/projects/**/*.jsonl
15. WorkBuddy: ~/.workbuddy/logs/**/*.log（agent.model_call.completed 事件）
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.config import ConfigManager
from core.logger import get_logger
from core.storage import TokenStorage

_log = get_logger("collectors")

try:
    from compression import zstd as _stdlib_zstd  # Python 3.14+ 内置
except ImportError:
    _stdlib_zstd = None

try:
    import zstandard as _thirdparty_zstd  # Python 3.10~3.13 可选回退
except ImportError:
    _thirdparty_zstd = None


# Antigravity 内部模型 ID → 可读名称片段。
# 按「具体 → 通用」顺序做子串匹配：命中后只替换该片段，ID 剩余后缀（如 -high / -thinking / -preview）
# 仍交给通用规则拼接，因此 gemini-4-neon-high 之类的历史标签保持不变。
_ANTIGRAVITY_NAME_RULES: Tuple[Tuple[str, str], ...] = (
    # Google
    ("gemini-4-neon-medium", "Gemini 4 Neon Medium"),
    ("gemini-4-neon-high", "Gemini 4 Neon High"),
    ("gemini-4-neon-low", "Gemini 4 Neon Low"),
    ("gemini-4-neon", "Gemini 4 Neon"),
    ("gemini-4-pro", "Gemini 4 Pro"),
    ("gemini-4-flash", "Gemini 4 Flash"),
    ("gemini-3.5-pro", "Gemini 3.5 Pro"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite"),
    ("gemini-3.5-flash", "Gemini 3.5 Flash"),
    ("gemini-3-pro", "Gemini 3 Pro"),
    ("gemini-3-flash", "Gemini 3 Flash"),
    ("gemini-2.5-pro", "Gemini 2.5 Pro"),
    ("gemini-2.5-flash-lite", "Gemini 2.5 Flash Lite"),
    ("gemini-2.5-flash", "Gemini 2.5 Flash"),
    ("gemini", "Gemini"),
    ("gemma-3", "Gemma 3"),
    ("gemma", "Gemma"),
    # Anthropic
    ("claude-opus-4-1", "Claude Opus 4.1"),
    ("claude-opus-4", "Claude Opus 4"),
    ("claude-sonnet-4-5", "Claude Sonnet 4.5"),
    ("claude-sonnet-4", "Claude Sonnet 4"),
    ("claude-haiku-4-5", "Claude Haiku 4.5"),
    ("claude-haiku-4", "Claude Haiku 4"),
    ("claude-3-7-sonnet", "Claude 3.7 Sonnet"),
    ("claude-3-5-sonnet", "Claude 3.5 Sonnet"),
    ("claude-3-5-haiku", "Claude 3.5 Haiku"),
    ("claude", "Claude"),
    # OpenAI
    ("gpt-oss-120b", "GPT-OSS 120B"),
    ("gpt-oss-20b", "GPT-OSS 20B"),
    ("gpt-oss", "GPT-OSS"),
    ("gpt-6-luna", "GPT-6 Luna"),
    ("gpt-6-codex", "GPT-6 Codex"),
    ("gpt-6-mini", "GPT-6 Mini"),
    ("gpt-6-nano", "GPT-6 Nano"),
    ("gpt-6", "GPT-6"),
    ("gpt-5.3-codex", "GPT-5.3 Codex"),
    ("gpt-5.2-codex", "GPT-5.2 Codex"),
    ("gpt-5.1-codex", "GPT-5.1 Codex"),
    ("gpt-5-codex", "GPT-5 Codex"),
    ("gpt-5-pro", "GPT-5 Pro"),
    ("gpt-5-mini", "GPT-5 Mini"),
    ("gpt-5-nano", "GPT-5 Nano"),
    ("gpt-5.2", "GPT-5.2"),
    ("gpt-5.1", "GPT-5.1"),
    ("gpt-5", "GPT-5"),
    ("gpt-4.1", "GPT-4.1"),
    ("gpt-4o", "GPT-4o"),
    ("gpt-4", "GPT-4"),
    ("o4-mini", "o4-mini"),
    ("o3-pro", "o3 Pro"),
    ("o3-mini", "o3-mini"),
    ("o3", "o3"),
    ("o1-pro", "o1 Pro"),
    ("o1", "o1"),
    ("codex", "Codex"),
    # DeepSeek
    ("deepseek-v4.1-flash", "DeepSeek V4.1 Flash"),
    ("deepseek-v4-pro", "DeepSeek V4 Pro"),
    ("deepseek-v4", "DeepSeek V4"),
    ("deepseek-v3.2", "DeepSeek V3.2"),
    ("deepseek-v3.1", "DeepSeek V3.1"),
    ("deepseek-v3", "DeepSeek V3"),
    ("deepseek-flash", "DeepSeek Flash"),
    ("deepseek-r2", "DeepSeek R2"),
    ("deepseek-r1", "DeepSeek R1"),
    ("deepseek-coder", "DeepSeek Coder"),
    ("deepseek", "DeepSeek"),
    # 国产模型
    ("qwen3.8-max", "Qwen3.8 Max"),
    ("qwen3.8-flash", "Qwen3.8 Flash"),
    ("qwen3.8", "Qwen3.8"),
    ("qwen3-max", "Qwen3 Max"),
    ("qwen3-coder", "Qwen3 Coder"),
    ("qwen3-vl", "Qwen3 VL"),
    ("qwen3", "Qwen3"),
    ("qwen-max", "Qwen Max"),
    ("qwen-plus", "Qwen Plus"),
    ("qwen-turbo", "Qwen Turbo"),
    ("qwen", "Qwen"),
    ("glm-5", "GLM-5"),
    ("glm-4.6", "GLM-4.6"),
    ("glm-4.5", "GLM-4.5"),
    ("glm-4", "GLM-4"),
    ("chatglm", "ChatGLM"),
    ("glm", "GLM"),
    ("minimax-m3", "MiniMax M3"),
    ("minimax-m2", "MiniMax M2"),
    ("minimax-m1", "MiniMax M1"),
    ("minimax", "MiniMax"),
    ("kimi-k2-turbo", "Kimi K2 Turbo"),
    ("kimi-k2", "Kimi K2"),
    ("kimi", "Kimi"),
    ("moonshot", "Moonshot"),
    ("doubao", "Doubao"),
    ("hunyuan", "Hunyuan"),
    ("ernie", "ERNIE"),
    ("yi-large", "Yi Large"),
    ("yi-lightning", "Yi Lightning"),
    ("step-3", "Step 3"),
    ("step-2", "Step 2"),
    ("baichuan", "Baichuan"),
    ("internlm", "InternLM"),
    ("sensenova", "SenseNova"),
    # 其他海外厂商
    ("grok-code-fast", "Grok Code Fast"),
    ("grok-4-fast", "Grok 4 Fast"),
    ("grok-4", "Grok 4"),
    ("grok-3-mini", "Grok 3 Mini"),
    ("grok-3", "Grok 3"),
    ("grok-2", "Grok 2"),
    ("grok", "Grok"),
    ("llama-4-maverick", "Llama 4 Maverick"),
    ("llama-4-scout", "Llama 4 Scout"),
    ("llama-4", "Llama 4"),
    ("llama-3.3", "Llama 3.3"),
    ("llama-3.1", "Llama 3.1"),
    ("llama", "Llama"),
    ("phi-4", "Phi-4"),
    ("phi-3.5", "Phi-3.5"),
    ("phi-3", "Phi-3"),
    ("magistral", "Magistral"),
    ("codestral", "Codestral"),
    ("devstral", "Devstral"),
    ("mixtral", "Mixtral"),
    ("mistral-large", "Mistral Large"),
    ("mistral-medium", "Mistral Medium"),
    ("mistral-small", "Mistral Small"),
    ("mistral", "Mistral"),
    ("nova-premier", "Nova Premier"),
    ("nova-pro", "Nova Pro"),
    ("nova-lite", "Nova Lite"),
    ("nova-micro", "Nova Micro"),
    ("command-r-plus", "Command R Plus"),
    ("command-r", "Command R"),
    ("command", "Command"),
    ("jamba", "Jamba"),
    ("reka", "Reka"),
    ("composer", "Composer"),
)


def _prettify_model_fragment(text: str) -> str:
    """把模型 ID 的残余片段（后缀/前缀）转成首字母大写的可读形式，纯数字段保持原样。"""
    parts: List[str] = []
    for chunk in re.split(r"[-_]+", text or ""):
        chunk = chunk.strip(" .:/@")
        if not chunk:
            continue
        parts.append(chunk if re.match(r"^\d", chunk) else chunk.capitalize())
    return " ".join(parts)


def _pretty_antigravity_model(raw: str) -> str:
    """将 Antigravity 内部模型标识转换为人类可读名称。"""
    text = (raw or "").strip()
    if not text:
        return "Antigravity"
    lower = text.lower()
    for pattern, pretty in _ANTIGRAVITY_NAME_RULES:
        if pattern in lower:
            idx = lower.index(pattern)
            head = _prettify_model_fragment(text[:idx])
            tail = _prettify_model_fragment(text[idx + len(pattern):])
            readable = " ".join(p for p in (head, pretty, tail) if p)
            return f"Antigravity ({readable})"
    readable = _prettify_model_fragment(text)
    return f"Antigravity ({readable or text})"


def has_zstd_support() -> bool:
    """检查当前 Python 环境是否具备 Zstd 解压能力（3.14+ 内置或 zstandard 包）。"""
    return (_stdlib_zstd is not None) or (_thirdparty_zstd is not None)


def _iter_zstd_lines(file_path: Path) -> Iterable[bytes]:
    """流式逐行读取 .zstd 文件，兼顾 Python 3.14 内置库与低版本回退。"""
    if _stdlib_zstd is not None:
        with _stdlib_zstd.open(file_path, "rb") as fp:
            for line in fp:
                yield line
        return
    if _thirdparty_zstd is not None:
        import io

        dctx = _thirdparty_zstd.ZstdDecompressor()
        with file_path.open("rb") as raw_fp:
            with dctx.stream_reader(raw_fp) as reader:
                for line in io.BufferedReader(reader):
                    yield line
        return
    raise RuntimeError("当前 Python (<3.14) 未安装 zstandard 库，无法解析 DSH .zstd 会话日志，请运行 pip install zstandard")


def _connect_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    """安全只读连接外部工具的 SQLite 数据库（兼容 WAL 模式，绝不写入外部库）。"""
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


class AutoCollectorService:
    """后台增量采集 15 大本机 AI 客户端 Token 消耗（含缓存与会话追踪）。"""

    def __init__(
        self,
        config: ConfigManager,
        storage: TokenStorage,
        on_new_records: Optional[Callable[[int], None]] = None,
    ) -> None:
        self.config = config
        self.storage = storage
        self.on_new_records = on_new_records

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._state: Dict[str, Dict[str, Any]] = {}
        self.warnings: List[str] = []
        self._source_status: Dict[str, Dict[str, Any]] = {}
        self._last_sync_at: str = ""
        self._load_state()

    def get_source_status(self) -> Dict[str, Any]:
        """返回最近一次各采集源的运行状态与错误摘要，供设置→运行日志页展示。"""
        return {
            "last_sync_at": self._last_sync_at,
            "sources": dict(self._source_status),
            "warnings": list(self.warnings),
        }

    @property
    def state_path(self) -> Path:
        return self.config.partition_root / "collector_state.json"

    def _load_state(self) -> None:
        if self.state_path.exists():
            try:
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._state = data
            except Exception:
                self._state = {}

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(self._state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    @staticmethod
    def _stat_sig(path: Path) -> Optional[Dict[str, int]]:
        try:
            st = path.stat()
            return {"mtime_ns": int(st.st_mtime_ns), "size": int(st.st_size)}
        except OSError:
            return None

    def _file_changed(self, path: Path) -> Optional[Dict[str, int]]:
        sig = self._stat_sig(path)
        if sig is None:
            return None
        # 若存在伴生 -wal 文件，一并纳入变更感知（适用于 SQLite WAL 模式）
        wal = Path(str(path) + "-wal")
        if wal.exists():
            wsig = self._stat_sig(wal)
            if wsig:
                sig["wal_mtime_ns"] = wsig["mtime_ns"]
                sig["wal_size"] = wsig["size"]
        prev = self._state.get(str(path))
        if (
            prev
            and prev.get("mtime_ns") == sig["mtime_ns"]
            and prev.get("size") == sig["size"]
            and prev.get("wal_mtime_ns") == sig.get("wal_mtime_ns")
            and prev.get("wal_size") == sig.get("wal_size")
        ):
            return None
        return sig

    # ------------------------------------------------------------------
    # 1. Antigravity 自身 transcript.jsonl 增量字节偏移采集
    # ------------------------------------------------------------------
    def _collect_antigravity(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        home = Path.home()

        for product in ("antigravity", "antigravity-cli", "antigravity-ide"):
            brain_dir = home / ".gemini" / product / "brain"
            if not brain_dir.exists():
                continue
            for tf in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
                sig = self._file_changed(tf) if not force_all else self._stat_sig(tf)
                if sig is None:
                    continue
                conv_id = tf.parent.parent.parent.name
                prev_entry = {} if force_all else (self._state.get(str(tf)) or {})
                prev_offset = int(prev_entry.get("offset", 0))
                if prev_offset > sig["size"] or prev_offset < 0:
                    prev_offset = 0
                try:
                    new_offset = prev_offset
                    with tf.open("rb") as fp:
                        if prev_offset > 0:
                            fp.seek(prev_offset)
                        while True:
                            line_start = fp.tell()
                            raw_line = fp.readline()
                            if not raw_line:
                                break
                            if not raw_line.endswith(b"\n"):
                                new_offset = line_start
                                break
                            new_offset = fp.tell()
                            if b"PLANNER_RESPONSE" not in raw_line:
                                continue
                            try:
                                obj = json.loads(raw_line)
                            except Exception:
                                continue
                            if obj.get("type") != "PLANNER_RESPONSE":
                                continue
                            inp_uncached = int(obj.get("input_tokens") or 0)
                            cache_read = int(obj.get("cache_read_tokens") or 0)
                            out_tok = int(obj.get("output_tokens") or 0)
                            inp_total = inp_uncached + cache_read
                            total_tok = inp_total + out_tok
                            if total_tok <= 0:
                                continue

                            step_idx = obj.get("step_index")
                            raw_model = str(obj.get("model") or "")
                            model_label = _pretty_antigravity_model(raw_model)
                            ts_val = obj.get("created_at") or tf.stat().st_mtime
                            rows.append(
                                {
                                    "model": model_label,
                                    "input_tokens": inp_total,
                                    "output_tokens": out_tok,
                                    "cached_tokens": cache_read,
                                    "total_tokens": total_tok,
                                    "timestamp": ts_val,
                                    "source": "antigravity",
                                    "session_id": f"agy:{conv_id[:12]}",
                                    "note": f"conv={conv_id[:8]} cached={cache_read}",
                                    "external_id": f"agy:{product}:{conv_id}:{step_idx}",
                                }
                            )
                    updated_sigs[str(tf)] = {**sig, "offset": new_offset}
                except Exception:
                    continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 2. Gemini CLI session-*.jsonl 增量字节偏移采集
    # ------------------------------------------------------------------
    def _collect_gemini_cli(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        tmp_root = Path.home() / ".gemini" / "tmp"
        if not tmp_root.exists():
            return rows, updated_sigs

        for sf in tmp_root.glob("*/chats/session-*.jsonl"):
            sig = self._file_changed(sf) if not force_all else self._stat_sig(sf)
            if sig is None:
                continue
            prev_entry = {} if force_all else (self._state.get(str(sf)) or {})
            prev_offset = int(prev_entry.get("offset", 0))
            if prev_offset > sig["size"] or prev_offset < 0:
                prev_offset = 0
            session_id = str(prev_entry.get("session_id") or sf.stem)

            latest_by_msg: Dict[str, Dict[str, Any]] = {}
            try:
                new_offset = prev_offset
                with sf.open("rb") as fp:
                    if prev_offset > 0:
                        fp.seek(prev_offset)
                    first_line = prev_offset == 0
                    while True:
                        line_start = fp.tell()
                        raw_line = fp.readline()
                        if not raw_line:
                            break
                        if not raw_line.endswith(b"\n"):
                            new_offset = line_start
                            break
                        new_offset = fp.tell()
                        if first_line:
                            first_line = False
                            try:
                                head = json.loads(raw_line)
                                if isinstance(head, dict) and head.get("sessionId"):
                                    session_id = str(head["sessionId"])
                            except Exception:
                                pass
                            continue
                        if b'"tokens"' not in raw_line or b'"gemini"' not in raw_line:
                            continue
                        try:
                            obj = json.loads(raw_line)
                        except Exception:
                            continue
                        if obj.get("type") != "gemini":
                            continue
                        tok = obj.get("tokens")
                        if not isinstance(tok, dict):
                            continue
                        msg_id = str(obj.get("id") or "")
                        if not msg_id:
                            continue
                        inp = int(tok.get("input") or 0)
                        out_main = int(tok.get("output") or 0)
                        thoughts = int(tok.get("thoughts") or 0)
                        tool_tok = int(tok.get("tool") or 0)
                        cached = int(tok.get("cached") or 0)
                        out_total = out_main + thoughts + tool_tok
                        total_tok = int(tok.get("total") or 0) or (inp + out_total)
                        if total_tok <= 0:
                            continue

                        raw_model = str(obj.get("model") or "gemini").strip()
                        latest_by_msg[msg_id] = {
                            "model": f"Gemini CLI ({raw_model})",
                            "input_tokens": inp,
                            "output_tokens": out_total,
                            "cached_tokens": cached,
                            "total_tokens": total_tok,
                            "timestamp": obj.get("timestamp") or sf.stat().st_mtime,
                            "source": "gemini_cli",
                            "session_id": f"gemini:{session_id[:12]}",
                            "note": f"session={session_id[:8]} cached={cached} thoughts={thoughts}",
                            "external_id": f"gemini_cli:{session_id}:{msg_id}",
                        }
                rows.extend(latest_by_msg.values())
                updated_sigs[str(sf)] = {**sig, "offset": new_offset, "session_id": session_id}
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 3. DeepSeek Harness (.dsh) 会话采集（zstd + jsonl）
    # ------------------------------------------------------------------
    def _collect_dsh(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        dsh_root = Path.home() / ".dsh" / "sessions"
        if not dsh_root.exists():
            return rows, updated_sigs

        candidates = list(dsh_root.rglob("*.zstd")) + list(dsh_root.rglob("*.jsonl"))
        has_zstd_files = any(p.suffix == ".zstd" for p in candidates)
        if has_zstd_files and not has_zstd_support():
            warn = "检测到 DSH .zstd 日志但当前环境缺少 zstandard 库，请升级至 Python 3.14+ 或运行 pip install zstandard"
            if warn not in self.warnings:
                self.warnings.append(warn)
        for sf in candidates:
            if not sf.is_file():
                continue
            if sf.suffix == ".zstd" and not has_zstd_support():
                continue
            sig = self._file_changed(sf) if not force_all else self._stat_sig(sf)
            if sig is None:
                continue

            session_tag = sf.parent.name
            try:
                line_iter = _iter_zstd_lines(sf) if sf.suffix == ".zstd" else sf.open("rb")
                try:
                    for raw_line in line_iter:
                        if b"assistant/message" not in raw_line or b"totalTokens" not in raw_line:
                            continue
                        try:
                            obj = json.loads(raw_line)
                        except Exception:
                            continue
                        if obj.get("type") != "assistant/message":
                            continue
                        data = obj.get("data") or {}
                        usage = data.get("usage") or {}
                        tot = int(usage.get("totalTokens") or 0)
                        cache_r = int(usage.get("cacheReadTokens") or 0)
                        cache_w = int(usage.get("cacheWriteTokens") or 0)
                        inp = int(usage.get("inputTokens") or 0) + cache_r + cache_w
                        out = int(usage.get("outputTokens") or 0)
                        if tot <= 0:
                            tot = inp + out
                        if tot <= 0:
                            continue

                        msg = data.get("message") or {}
                        src = msg.get("source") or {}
                        raw_model = str(src.get("model") or "deepseek").strip()
                        msg_id = str(msg.get("id") or f"seq-{obj.get('seq')}")
                        t_ms = obj.get("time")
                        ts_val = (float(t_ms) / 1000.0) if t_ms else sf.stat().st_mtime

                        rows.append(
                            {
                                "model": f"DSH ({raw_model})",
                                "input_tokens": inp,
                                "output_tokens": out,
                                "cached_tokens": cache_r,
                                "total_tokens": tot,
                                "timestamp": ts_val,
                                "source": "dsh",
                                "session_id": f"dsh:{session_tag[:16]}",
                                "note": f"turn={data.get('turn', 0)} cacheRead={cache_r}",
                                "external_id": f"dsh:{session_tag}:{msg_id}",
                            }
                        )
                finally:
                    if hasattr(line_iter, "close"):
                        line_iter.close()
                updated_sigs[str(sf)] = sig
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 4. OpenAI Codex (~/.codex/sessions & archived_sessions) 增量采集
    # ------------------------------------------------------------------
    def _collect_codex(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        codex_roots = [
            Path.home() / ".codex" / "sessions",
            Path.home() / ".codex" / "archived_sessions",
        ]
        files: List[Path] = []
        for cr in codex_roots:
            if cr.exists():
                files.extend(p for p in cr.rglob("*.jsonl") if p.is_file())
        if not files:
            return rows, updated_sigs

        for cf in files:
            sig = self._file_changed(cf) if not force_all else self._stat_sig(cf)
            if sig is None:
                continue
            prev_entry = {} if force_all else (self._state.get(str(cf)) or {})
            prev_offset = int(prev_entry.get("offset", 0))
            if prev_offset > sig["size"] or prev_offset < 0:
                prev_offset = 0
            session_id = str(prev_entry.get("session_id") or cf.stem)
            cur_model = str(prev_entry.get("last_model") or "codex")

            try:
                new_offset = prev_offset
                with cf.open("rb") as fp:
                    if prev_offset > 0:
                        fp.seek(prev_offset)
                    while True:
                        line_start = fp.tell()
                        raw_line = fp.readline()
                        if not raw_line:
                            break
                        if not raw_line.endswith(b"\n"):
                            new_offset = line_start
                            break
                        new_offset = fp.tell()
                        if (
                            b"session_meta" not in raw_line
                            and b"turn_context" not in raw_line
                            and b"token_count" not in raw_line
                        ):
                            continue
                        try:
                            obj = json.loads(raw_line)
                        except Exception:
                            continue
                        etype = obj.get("type")
                        payload = obj.get("payload") or {}
                        if etype == "session_meta":
                            sid = payload.get("session_id") or payload.get("id")
                            if sid:
                                session_id = str(sid)
                        elif etype == "turn_context":
                            m = payload.get("model")
                            if m:
                                cur_model = str(m).strip()
                        elif etype == "event_msg" and payload.get("type") == "token_count":
                            info = payload.get("info") or {}
                            last_u = info.get("last_token_usage") or {}
                            if not isinstance(last_u, dict) or not last_u:
                                continue
                            inp = int(last_u.get("input_tokens") or 0)
                            cached = int(last_u.get("cached_input_tokens") or 0)
                            out = int(last_u.get("output_tokens") or 0)
                            tot = int(last_u.get("total_tokens") or 0) or (inp + out)
                            if tot <= 0:
                                continue
                            ordinal = obj.get("ordinal") or obj.get("timestamp")
                            rows.append(
                                {
                                    "model": f"Codex ({cur_model})",
                                    "input_tokens": inp,
                                    "output_tokens": out,
                                    "cached_tokens": cached,
                                    "total_tokens": tot,
                                    "timestamp": obj.get("timestamp") or cf.stat().st_mtime,
                                    "source": "codex",
                                    "session_id": f"codex:{session_id[:12]}",
                                    "note": f"session={session_id[:8]} cached={cached}",
                                    "external_id": f"codex:{session_id}:{ordinal}",
                                }
                            )
                updated_sigs[str(cf)] = {
                    **sig,
                    "offset": new_offset,
                    "session_id": session_id,
                    "last_model": cur_model,
                }
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 5. GitHub Copilot (~/.copilot/data.db & session-state) 只读采集
    # ------------------------------------------------------------------
    def _collect_copilot(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        cop_root = Path.home() / ".copilot"
        if not cop_root.exists():
            return rows, updated_sigs

        db_path = cop_root / "data.db"
        if db_path.exists():
            sig = self._file_changed(db_path) if not force_all else self._stat_sig(db_path)
            if sig is not None:
                try:
                    with closing(_connect_readonly_sqlite(db_path)) as conn:
                        tables = {
                            r[0]
                            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                        }
                        if "session_context_usage" in tables:
                            sess_models: Dict[str, str] = {}
                            if "sessions" in tables:
                                for sr in conn.execute("SELECT id, model FROM sessions").fetchall():
                                    if sr["model"]:
                                        sess_models[str(sr["id"])] = str(sr["model"])
                            last_by_sess: Dict[str, int] = {}
                            q = conn.execute(
                                "SELECT id, session_id, ts_ms, current_tokens FROM session_context_usage ORDER BY session_id, ts_ms ASC, id ASC"
                            ).fetchall()
                            for r in q:
                                sid = str(r["session_id"] or "")
                                cur_tok = int(r["current_tokens"] or 0)
                                prev_tok = last_by_sess.get(sid, 0)
                                delta = cur_tok - prev_tok if cur_tok >= prev_tok else cur_tok
                                last_by_sess[sid] = cur_tok
                                if delta <= 0:
                                    continue
                                m_name = sess_models.get(sid, "copilot")
                                ts_ms = r["ts_ms"]
                                ts_val = (float(ts_ms) / 1000.0) if ts_ms else db_path.stat().st_mtime
                                rows.append(
                                    {
                                        "model": f"Copilot ({m_name})",
                                        "input_tokens": delta,
                                        "output_tokens": 0,
                                        "cached_tokens": 0,
                                        "total_tokens": delta,
                                        "timestamp": ts_val,
                                        "source": "copilot",
                                        "session_id": f"copilot:{sid[:12]}",
                                        "note": f"ctx={cur_tok}",
                                        "external_id": f"copilot_db:{r['id']}",
                                    }
                                )
                    updated_sigs[str(db_path)] = sig
                except Exception:
                    pass

        ss_dir = cop_root / "session-state"
        if ss_dir.exists():
            for jf in ss_dir.rglob("*.jsonl"):
                if not jf.is_file():
                    continue
                sig = self._file_changed(jf) if not force_all else self._stat_sig(jf)
                if sig is None:
                    continue
                try:
                    with jf.open("rb") as fp:
                        for idx, raw_line in enumerate(fp):
                            if b"token" not in raw_line.lower() and b"usage" not in raw_line.lower():
                                continue
                            try:
                                obj = json.loads(raw_line)
                            except Exception:
                                continue
                            usage = obj.get("usage") or (obj.get("data") or {}).get("usage")
                            if not isinstance(usage, dict):
                                continue
                            inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
                            out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
                            cached = int(usage.get("cached_tokens") or usage.get("cache_read_input_tokens") or 0)
                            tot = int(usage.get("total_tokens") or 0) or (inp + out)
                            if tot <= 0:
                                continue
                            m = str(obj.get("model") or (obj.get("data") or {}).get("model") or "copilot")
                            rows.append(
                                {
                                    "model": f"Copilot ({m})",
                                    "input_tokens": inp,
                                    "output_tokens": out,
                                    "cached_tokens": cached,
                                    "total_tokens": tot,
                                    "timestamp": obj.get("timestamp") or jf.stat().st_mtime,
                                    "source": "copilot",
                                    "session_id": f"copilot:{jf.stem[:12]}",
                                    "note": f"cached={cached}",
                                    "external_id": f"copilot_ss:{jf.stem}:{idx}",
                                }
                            )
                    updated_sigs[str(jf)] = sig
                except Exception:
                    continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 6. OpenCode (~/.local/share/opencode/opencode.db) 只读采集
    # ------------------------------------------------------------------
    def _collect_opencode(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        home = Path.home()
        db_candidates = [
            home / ".local" / "share" / "opencode" / "opencode.db",
            home / "AppData" / "Local" / "opencode" / "opencode.db",
            home / "AppData" / "Roaming" / "opencode" / "opencode.db",
        ]
        for db_path in db_candidates:
            if not db_path.exists():
                continue
            sig = self._file_changed(db_path) if not force_all else self._stat_sig(db_path)
            if sig is None:
                continue
            try:
                with closing(_connect_readonly_sqlite(db_path)) as conn:
                    tables = {
                        r[0]
                        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    }
                    covered_sessions = set()
                    if "session_message" in tables:
                        for mr in conn.execute(
                            "SELECT id, session_id, time_created, data FROM session_message"
                        ).fetchall():
                            try:
                                payload = json.loads(mr["data"] or "{}")
                            except Exception:
                                continue
                            tok = payload.get("tokens")
                            if not isinstance(tok, dict):
                                continue
                            cache_obj = tok.get("cache") if isinstance(tok.get("cache"), dict) else {}
                            cache_r = int(cache_obj.get("read") or tok.get("cache_read") or 0)
                            cache_w = int(cache_obj.get("write") or tok.get("cache_write") or 0)
                            inp = int(tok.get("input") or 0) + cache_r + cache_w
                            out = int(tok.get("output") or 0) + int(tok.get("reasoning") or 0)
                            tot = inp + out
                            if tot <= 0:
                                continue
                            sid = str(mr["session_id"] or "")
                            covered_sessions.add(sid)
                            raw_m = str(payload.get("modelID") or payload.get("model") or "opencode")
                            t_raw = mr["time_created"]
                            ts_val = (float(t_raw) / 1000.0) if (t_raw and float(t_raw) > 1e11) else (float(t_raw) if t_raw else db_path.stat().st_mtime)
                            rows.append(
                                {
                                    "model": f"OpenCode ({raw_m})",
                                    "input_tokens": inp,
                                    "output_tokens": out,
                                    "cached_tokens": cache_r,
                                    "total_tokens": tot,
                                    "timestamp": ts_val,
                                    "source": "opencode",
                                    "session_id": f"opencode:{sid[:12]}",
                                    "note": f"cached={cache_r}",
                                    "external_id": f"opencode_msg:{mr['id']}",
                                }
                            )
                    if "session_v2" in tables:
                        for sr in conn.execute(
                            """
                            SELECT id, model, tokens_input, tokens_output, tokens_reasoning,
                                   tokens_cache_read, tokens_cache_write, time_updated, time_created
                            FROM session_v2
                            """
                        ).fetchall():
                            sid = str(sr["id"] or "")
                            if sid in covered_sessions:
                                continue
                            cache_r = int(sr["tokens_cache_read"] or 0)
                            cache_w = int(sr["tokens_cache_write"] or 0)
                            inp = int(sr["tokens_input"] or 0) + cache_r + cache_w
                            out = int(sr["tokens_output"] or 0) + int(sr["tokens_reasoning"] or 0)
                            tot = inp + out
                            if tot <= 0:
                                continue
                            raw_m = str(sr["model"] or "opencode")
                            t_raw = sr["time_updated"] or sr["time_created"]
                            ts_val = (float(t_raw) / 1000.0) if (t_raw and float(t_raw) > 1e11) else (float(t_raw) if t_raw else db_path.stat().st_mtime)
                            rows.append(
                                {
                                    "model": f"OpenCode ({raw_m})",
                                    "input_tokens": inp,
                                    "output_tokens": out,
                                    "cached_tokens": cache_r,
                                    "total_tokens": tot,
                                    "timestamp": ts_val,
                                    "source": "opencode",
                                    "session_id": f"opencode:{sid[:12]}",
                                    "note": f"cached={cache_r}",
                                    "external_id": f"opencode_s2:{sid}:{t_raw}",
                                }
                            )
                updated_sigs[str(db_path)] = sig
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 7. Claude Code (~/.claude/projects & ~/.config/claude/projects) 增量采集
    # ------------------------------------------------------------------
    def _collect_claude_code(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        cc_roots = [
            Path.home() / ".claude" / "projects",
            Path.home() / ".config" / "claude" / "projects",
        ]
        files: List[Path] = []
        for r in cc_roots:
            if r.exists():
                files.extend(p for p in r.rglob("*.jsonl") if p.is_file())
        if not files:
            return rows, updated_sigs

        for jf in files:
            sig = self._file_changed(jf) if not force_all else self._stat_sig(jf)
            if sig is None:
                continue
            prev_entry = {} if force_all else (self._state.get(str(jf)) or {})
            prev_offset = int(prev_entry.get("offset", 0))
            if prev_offset > sig["size"] or prev_offset < 0:
                prev_offset = 0
            try:
                new_offset = prev_offset
                with jf.open("rb") as fp:
                    if prev_offset > 0:
                        fp.seek(prev_offset)
                    while True:
                        line_start = fp.tell()
                        raw_line = fp.readline()
                        if not raw_line:
                            break
                        if not raw_line.endswith(b"\n"):
                            new_offset = line_start
                            break
                        new_offset = fp.tell()
                        if b'"usage"' not in raw_line or b'"assistant"' not in raw_line:
                            continue
                        try:
                            obj = json.loads(raw_line)
                        except Exception:
                            continue
                        if obj.get("type") != "assistant":
                            continue
                        msg = obj.get("message") or {}
                        u = msg.get("usage") or {}
                        if not isinstance(u, dict):
                            continue
                        cache_r = int(u.get("cache_read_input_tokens") or 0)
                        cache_w = int(u.get("cache_creation_input_tokens") or 0)
                        inp = int(u.get("input_tokens") or 0) + cache_r + cache_w
                        out = int(u.get("output_tokens") or 0)
                        tot = inp + out
                        if tot <= 0:
                            continue
                        sid = str(obj.get("sessionId") or jf.stem)
                        mid = str(obj.get("uuid") or msg.get("id") or new_offset)
                        raw_m = str(msg.get("model") or "claude")
                        rows.append(
                            {
                                "model": f"Claude Code ({raw_m})",
                                "input_tokens": inp,
                                "output_tokens": out,
                                "cached_tokens": cache_r,
                                "total_tokens": tot,
                                "timestamp": obj.get("timestamp") or jf.stat().st_mtime,
                                "source": "claude_code",
                                "session_id": f"claude:{sid[:12]}",
                                "note": f"cached={cache_r}",
                                "external_id": f"claude_code:{sid}:{mid}",
                            }
                        )
                updated_sigs[str(jf)] = {**sig, "offset": new_offset}
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 8. Cursor (~/.cursor/projects & %APPDATA%/Cursor/User/globalStorage)
    # ------------------------------------------------------------------
    def _collect_cursor(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        home = Path.home()
        appdata = Path(os.environ.get("APPDATA", ""))

        # 8a) ~/.cursor/projects/**/*.jsonl
        c_proj = home / ".cursor" / "projects"
        if c_proj.exists():
            for jf in c_proj.rglob("*.jsonl"):
                if not jf.is_file():
                    continue
                sig = self._file_changed(jf) if not force_all else self._stat_sig(jf)
                if sig is None:
                    continue
                try:
                    with jf.open("rb") as fp:
                        for idx, raw_line in enumerate(fp):
                            if b"token" not in raw_line.lower() and b"usage" not in raw_line.lower():
                                continue
                            try:
                                obj = json.loads(raw_line)
                            except Exception:
                                continue
                            u = obj.get("usage") or (obj.get("message") or {}).get("usage")
                            if not isinstance(u, dict):
                                continue
                            cache_r = int(u.get("cache_read_input_tokens") or u.get("cached_tokens") or 0)
                            inp = int(u.get("input_tokens") or u.get("prompt_tokens") or 0) + cache_r
                            out = int(u.get("output_tokens") or u.get("completion_tokens") or 0)
                            tot = int(u.get("total_tokens") or 0) or (inp + out)
                            if tot <= 0:
                                continue
                            m = str(obj.get("model") or (obj.get("message") or {}).get("model") or "cursor")
                            rows.append(
                                {
                                    "model": f"Cursor ({m})",
                                    "input_tokens": inp,
                                    "output_tokens": out,
                                    "cached_tokens": cache_r,
                                    "total_tokens": tot,
                                    "timestamp": obj.get("timestamp") or jf.stat().st_mtime,
                                    "source": "cursor",
                                    "session_id": f"cursor:{jf.stem[:12]}",
                                    "note": f"cached={cache_r}",
                                    "external_id": f"cursor_jl:{jf.stem}:{idx}",
                                }
                            )
                    updated_sigs[str(jf)] = sig
                except Exception:
                    continue

        # 8b) %APPDATA%/Cursor/User/globalStorage/state.vscdb (只读解析 composer bubble tokenCount)
        vscdb = appdata / "Cursor" / "User" / "globalStorage" / "state.vscdb"
        if vscdb.exists():
            sig = self._file_changed(vscdb) if not force_all else self._stat_sig(vscdb)
            if sig is not None:
                try:
                    with closing(_connect_readonly_sqlite(vscdb)) as conn:
                        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                        if "cursorDiskKV" in tables:
                            q = conn.execute(
                                "SELECT key, value FROM cursorDiskKV WHERE key LIKE 'bubbleId:%'"
                            ).fetchall()
                            for r in q:
                                raw_v = r["value"]
                                if not raw_v or ("tokenCount" not in str(raw_v) and "usage" not in str(raw_v)):
                                    continue
                                try:
                                    obj = json.loads(raw_v)
                                except Exception:
                                    continue
                                tc = obj.get("tokenCount") or obj.get("usage")
                                if not isinstance(tc, dict):
                                    continue
                                inp = int(tc.get("inputTokens") or tc.get("input_tokens") or 0)
                                out = int(tc.get("outputTokens") or tc.get("output_tokens") or 0)
                                cached = int(tc.get("cachedTokens") or tc.get("cacheReadTokens") or 0)
                                tot = inp + out
                                if tot <= 0:
                                    continue
                                m = str(obj.get("modelType") or (obj.get("modelInfo") or {}).get("modelName") or "cursor")
                                k_str = str(r["key"])
                                parts = k_str.split(":")
                                sid = parts[1][:12] if len(parts) > 1 else "composer"
                                ts_ms = obj.get("createdAt") or obj.get("timingInfo", {}).get("clientEndTime")
                                ts_val = (float(ts_ms) / 1000.0) if (ts_ms and float(ts_ms) > 1e11) else vscdb.stat().st_mtime
                                rows.append(
                                    {
                                        "model": f"Cursor ({m})",
                                        "input_tokens": inp,
                                        "output_tokens": out,
                                        "cached_tokens": cached,
                                        "total_tokens": tot,
                                        "timestamp": ts_val,
                                        "source": "cursor",
                                        "session_id": f"cursor:{sid}",
                                        "note": f"cached={cached}",
                                        "external_id": f"cursor_kv:{k_str}",
                                    }
                                )
                    updated_sigs[str(vscdb)] = sig
                except Exception:
                    pass
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 9. Cline / Roo Code / Kilo Code (VS Code / Cursor / Windsurf / Trae 插件)
    # ------------------------------------------------------------------
    def _collect_cline_family(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        appdata = Path(os.environ.get("APPDATA", ""))
        if not appdata.exists():
            return rows, updated_sigs

        ext_map = (
            ("saoudrizwan.claude-dev", "Cline"),
            ("rooveterinaryinc.roo-cline", "Roo Code"),
            ("kilocode.kilo-code", "Kilo Code"),
        )
        for ide in ("Code", "Code - Insiders", "Cursor", "Windsurf", "Trae", "Kiro"):
            gs = appdata / ide / "User" / "globalStorage"
            if not gs.exists():
                continue
            for ext_id, brand in ext_map:
                tasks_dir = gs / ext_id / "tasks"
                if not tasks_dir.exists():
                    continue
                for ui_f in tasks_dir.glob("*/ui_messages.json"):
                    sig = self._file_changed(ui_f) if not force_all else self._stat_sig(ui_f)
                    if sig is None:
                        continue
                    task_id = ui_f.parent.name
                    try:
                        arr = json.loads(ui_f.read_text(encoding="utf-8", errors="ignore"))
                        if not isinstance(arr, list):
                            continue
                        for idx, item in enumerate(arr):
                            if not isinstance(item, dict) or item.get("say") != "api_req_started":
                                continue
                            raw_text = item.get("text")
                            if not raw_text:
                                continue
                            try:
                                info = json.loads(raw_text) if isinstance(raw_text, str) else raw_text
                            except Exception:
                                continue
                            if not isinstance(info, dict):
                                continue
                            cache_r = int(info.get("cacheReads") or 0)
                            cache_w = int(info.get("cacheWrites") or 0)
                            inp = int(info.get("tokensIn") or 0) + cache_r + cache_w
                            out = int(info.get("tokensOut") or 0)
                            tot = inp + out
                            if tot <= 0:
                                continue
                            model_id = str(info.get("model") or info.get("apiProtocol") or brand)
                            ts_ms = item.get("ts")
                            ts_val = (float(ts_ms) / 1000.0) if (ts_ms and float(ts_ms) > 1e11) else ui_f.stat().st_mtime
                            rows.append(
                                {
                                    "model": f"{brand} ({model_id})",
                                    "input_tokens": inp,
                                    "output_tokens": out,
                                    "cached_tokens": cache_r,
                                    "total_tokens": tot,
                                    "timestamp": ts_val,
                                    "source": brand.lower().replace(" ", "_"),
                                    "session_id": f"{brand.lower().replace(' ', '')}:{task_id[:12]}",
                                    "note": f"ide={ide} cached={cache_r}",
                                    "external_id": f"cline:{ide}:{ext_id}:{task_id}:{idx}",
                                }
                            )
                        updated_sigs[str(ui_f)] = sig
                    except Exception:
                        continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 10. Windsurf / Codeium (~/.codeium/windsurf)
    # ------------------------------------------------------------------
    def _collect_windsurf(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        ws_root = Path.home() / ".codeium" / "windsurf"
        if not ws_root.exists():
            return rows, updated_sigs
        for jf in ws_root.rglob("*.jsonl"):
            if not jf.is_file():
                continue
            sig = self._file_changed(jf) if not force_all else self._stat_sig(jf)
            if sig is None:
                continue
            try:
                with jf.open("rb") as fp:
                    for idx, raw_line in enumerate(fp):
                        if b"token" not in raw_line.lower() and b"usage" not in raw_line.lower():
                            continue
                        try:
                            obj = json.loads(raw_line)
                        except Exception:
                            continue
                        u = obj.get("usage") or obj.get("tokenUsage")
                        if not isinstance(u, dict):
                            continue
                        inp = int(u.get("input_tokens") or u.get("inputTokens") or u.get("prompt_tokens") or 0)
                        out = int(u.get("output_tokens") or u.get("outputTokens") or u.get("completion_tokens") or 0)
                        cached = int(u.get("cached_tokens") or u.get("cacheReadTokens") or 0)
                        tot = int(u.get("total_tokens") or u.get("totalTokens") or 0) or (inp + out)
                        if tot <= 0:
                            continue
                        m = str(obj.get("model") or "windsurf")
                        rows.append(
                            {
                                "model": f"Windsurf ({m})",
                                "input_tokens": inp,
                                "output_tokens": out,
                                "cached_tokens": cached,
                                "total_tokens": tot,
                                "timestamp": obj.get("timestamp") or jf.stat().st_mtime,
                                "source": "windsurf",
                                "session_id": f"windsurf:{jf.stem[:12]}",
                                "note": f"cached={cached}",
                                "external_id": f"windsurf:{jf.stem}:{idx}",
                            }
                        )
                updated_sigs[str(jf)] = sig
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 11. Continue (~/.continue/sessions/*.json)
    # ------------------------------------------------------------------
    def _collect_continue(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        c_dir = Path.home() / ".continue" / "sessions"
        if not c_dir.exists():
            return rows, updated_sigs
        for sf in c_dir.glob("*.json"):
            if not sf.is_file() or sf.name == "sessions.json":
                continue
            sig = self._file_changed(sf) if not force_all else self._stat_sig(sf)
            if sig is None:
                continue
            try:
                data = json.loads(sf.read_text(encoding="utf-8", errors="ignore"))
                sid = str(data.get("sessionId") or sf.stem)
                history = data.get("history") or []
                for idx, item in enumerate(history):
                    if not isinstance(item, dict):
                        continue
                    msg = item.get("message") or {}
                    u = item.get("usage") or msg.get("usage")
                    if not isinstance(u, dict):
                        continue
                    inp = int(u.get("promptTokens") or u.get("input_tokens") or 0)
                    out = int(u.get("completionTokens") or u.get("output_tokens") or 0)
                    cached = int(u.get("cachedTokens") or 0)
                    tot = inp + out
                    if tot <= 0:
                        continue
                    m = str(item.get("model") or msg.get("model") or "continue")
                    rows.append(
                        {
                            "model": f"Continue ({m})",
                            "input_tokens": inp,
                            "output_tokens": out,
                            "cached_tokens": cached,
                            "total_tokens": tot,
                            "timestamp": item.get("timestamp") or sf.stat().st_mtime,
                            "source": "continue",
                            "session_id": f"continue:{sid[:12]}",
                            "note": f"cached={cached}",
                            "external_id": f"continue:{sid}:{idx}",
                        }
                    )
                updated_sigs[str(sf)] = sig
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 12. Aider (~/.aider.analytics.jsonl)
    # ------------------------------------------------------------------
    def _collect_aider(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        cand = Path.home() / ".aider.analytics.jsonl"
        if not cand.exists():
            return rows, updated_sigs
        sig = self._file_changed(cand) if not force_all else self._stat_sig(cand)
        if sig is None:
            return rows, updated_sigs
        try:
            with cand.open("rb") as fp:
                for idx, raw_line in enumerate(fp):
                    if b"tokens" not in raw_line.lower():
                        continue
                    try:
                        obj = json.loads(raw_line)
                    except Exception:
                        continue
                    props = obj.get("properties") if isinstance(obj.get("properties"), dict) else obj
                    inp = int(props.get("prompt_tokens") or props.get("input_tokens") or 0)
                    out = int(props.get("completion_tokens") or props.get("output_tokens") or 0)
                    tot = inp + out
                    if tot <= 0:
                        continue
                    m = str(props.get("main_model") or props.get("model") or "aider")
                    rows.append(
                        {
                            "model": f"Aider ({m})",
                            "input_tokens": inp,
                            "output_tokens": out,
                            "cached_tokens": 0,
                            "total_tokens": tot,
                            "timestamp": obj.get("time") or cand.stat().st_mtime,
                            "source": "aider",
                            "session_id": f"aider:{str(obj.get('time') or '')[:10]}",
                            "note": "",
                            "external_id": f"aider:{idx}:{obj.get('time')}",
                        }
                    )
            updated_sigs[str(cand)] = sig
        except Exception:
            pass
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 13. OpenClaw (~/.openclaw/agents/*/sessions/*.jsonl)
    # ------------------------------------------------------------------
    def _collect_openclaw(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        oc_root = Path.home() / ".openclaw" / "agents"
        if not oc_root.exists():
            return rows, updated_sigs
        for jf in oc_root.glob("*/sessions/*.jsonl"):
            if not jf.is_file():
                continue
            sig = self._file_changed(jf) if not force_all else self._stat_sig(jf)
            if sig is None:
                continue
            try:
                with jf.open("rb") as fp:
                    for idx, raw_line in enumerate(fp):
                        if b"usage" not in raw_line:
                            continue
                        try:
                            obj = json.loads(raw_line)
                        except Exception:
                            continue
                        msg = obj.get("message") or obj
                        u = msg.get("usage")
                        if not isinstance(u, dict):
                            continue
                        cache_r = int(u.get("cacheRead") or u.get("cache_read_input_tokens") or 0)
                        inp = int(u.get("input") or u.get("input_tokens") or 0) + cache_r
                        out = int(u.get("output") or u.get("output_tokens") or 0)
                        tot = int(u.get("totalTokens") or u.get("total_tokens") or 0) or (inp + out)
                        if tot <= 0:
                            continue
                        m = str(msg.get("model") or "openclaw")
                        rows.append(
                            {
                                "model": f"OpenClaw ({m})",
                                "input_tokens": inp,
                                "output_tokens": out,
                                "cached_tokens": cache_r,
                                "total_tokens": tot,
                                "timestamp": obj.get("timestamp") or jf.stat().st_mtime,
                                "source": "openclaw",
                                "session_id": f"openclaw:{jf.stem[:12]}",
                                "note": f"cached={cache_r}",
                                "external_id": f"openclaw:{jf.stem}:{obj.get('id') or idx}",
                            }
                        )
                updated_sigs[str(jf)] = sig
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 14. LM Studio (~/.lmstudio/conversations/*.conversation.json)
    # ------------------------------------------------------------------
    def _collect_lmstudio(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        lm_dir = Path.home() / ".lmstudio" / "conversations"
        if not lm_dir.exists():
            return rows, updated_sigs
        for cf in lm_dir.glob("*.json"):
            if not cf.is_file():
                continue
            sig = self._file_changed(cf) if not force_all else self._stat_sig(cf)
            if sig is None:
                continue
            try:
                data = json.loads(cf.read_text(encoding="utf-8", errors="ignore"))
                msgs = data.get("messages") or []
                for idx, m_obj in enumerate(msgs):
                    if not isinstance(m_obj, dict):
                        continue
                    versions = m_obj.get("versions") or [m_obj]
                    for v_idx, ver in enumerate(versions):
                        if not isinstance(ver, dict):
                            continue
                        stats = ver.get("stats") or {}
                        inp = int(stats.get("promptTokensCount") or 0)
                        out = int(stats.get("predictedTokensCount") or 0)
                        tot = inp + out
                        if tot <= 0:
                            continue
                        model_id = str((ver.get("senderInfo") or {}).get("name") or data.get("lastUsedModel") or "local")
                        rows.append(
                            {
                                "model": f"LM Studio ({model_id})",
                                "input_tokens": inp,
                                "output_tokens": out,
                                "cached_tokens": 0,
                                "total_tokens": tot,
                                "timestamp": data.get("updatedAt") or cf.stat().st_mtime,
                                "source": "lmstudio",
                                "session_id": f"lmstudio:{cf.stem[:12]}",
                                "note": "local",
                                "external_id": f"lmstudio:{cf.stem}:{idx}:{v_idx}",
                            }
                        )
                updated_sigs[str(cf)] = sig
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 15. WorkBuddy (~/.workbuddy/logs/**/*.log)
    # ------------------------------------------------------------------
    def _collect_workbuddy(self, force_all: bool = False) -> tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        """采集 WorkBuddy 模型调用日志中的 token 用量。

        WorkBuddy 会在 ~/.workbuddy/logs/YYYY-MM-DD/*.log 中写入
        `agent.model_call.completed` 事件，包含 model / input_tokens /
        output_tokens / cached_read_tokens / event_id 等字段。
        """
        rows: List[Dict[str, Any]] = []
        updated_sigs: Dict[str, Dict[str, Any]] = {}
        log_root = Path.home() / ".workbuddy" / "logs"
        if not log_root.exists():
            return rows, updated_sigs

        for lf in sorted(log_root.glob("**/*.log")):
            sig = self._stat_sig(lf) if force_all else self._file_changed(lf)
            if sig is None:
                continue
            prev_entry = {} if force_all else (self._state.get(str(lf)) or {})
            prev_offset = int(prev_entry.get("offset", 0))
            if prev_offset > sig["size"] or prev_offset < 0:
                prev_offset = 0
            new_offset = prev_offset

            try:
                with lf.open("rb") as fp:
                    fp.seek(prev_offset)
                    while True:
                        line_start = fp.tell()
                        raw_line = fp.readline()
                        if not raw_line:
                            break
                        if not raw_line.endswith(b"\n"):
                            new_offset = line_start
                            break
                        new_offset = fp.tell()
                        if b"agent.model_call.completed" not in raw_line:
                            continue

                        text = raw_line.decode("utf-8", errors="replace")
                        timestamp: Any = lf.stat().st_mtime
                        match = re.match(
                            r"\[(\d{1,2}/\d{1,2}/\d{4},\s*\d{1,2}:\d{2}:\d{2}\s*[AP]M\.\d+)\]",
                            text,
                        )
                        if match:
                            try:
                                timestamp = datetime.strptime(
                                    match.group(1), "%m/%d/%Y, %I:%M:%S %p.%f"
                                ).timestamp()
                            except Exception:
                                pass

                        brace = text.find("{")
                        if brace < 0:
                            continue
                        try:
                            obj = json.loads(text[brace:])
                        except Exception:
                            continue
                        if not isinstance(obj, dict) or obj.get("event_name") != "agent.model_call.completed":
                            continue

                        inp = int(obj.get("input_tokens") or 0)
                        out = int(obj.get("output_tokens") or 0)
                        cached = int(obj.get("cached_read_tokens") or 0)
                        total = int(obj.get("total_tokens") or 0) or (inp + out)
                        if total <= 0:
                            continue

                        event_id = str(obj.get("event_id") or "")
                        conv = str(obj.get("conversation_id") or "")
                        model = str(obj.get("model") or "workbuddy").strip()
                        rows.append(
                            {
                                "model": f"WorkBuddy ({model})",
                                "input_tokens": inp,
                                "output_tokens": out,
                                "cached_tokens": cached,
                                "total_tokens": total,
                                "timestamp": timestamp,
                                "source": "workbuddy",
                                "session_id": f"workbuddy:{conv[:12]}" if conv else "workbuddy:local",
                                "note": f"event={event_id[:12]} cached={cached}",
                                "external_id": f"workbuddy:{event_id or lf.name + ':' + str(line_start)}",
                            }
                        )
                updated_sigs[str(lf)] = {**sig, "offset": new_offset}
            except Exception:
                continue
        return rows, updated_sigs

    # ------------------------------------------------------------------
    # 统一同步与后台轮询线程
    # ------------------------------------------------------------------
    def sync_once(self, force_all: bool = False) -> Dict[str, Any]:
        """执行一次全源增量采集，写入独立分区并刷新上月快照/历史归档。"""
        cfg_col = self.config.get("collectors") or {}
        if not cfg_col.get("enabled", True) and not force_all:
            return {"inserted": 0, "by_source": {}, "warnings": list(self.warnings)}

        with self._lock:
            all_rows: List[Dict[str, Any]] = []
            merged_sigs: Dict[str, Dict[str, Any]] = {}
            found_counts: Dict[str, int] = {}

            collectors_map = (
                ("antigravity", self._collect_antigravity),
                ("gemini_cli", self._collect_gemini_cli),
                ("dsh", self._collect_dsh),
                ("codex", self._collect_codex),
                ("copilot", self._collect_copilot),
                ("opencode", self._collect_opencode),
                ("claude_code", self._collect_claude_code),
                ("cursor", self._collect_cursor),
                ("cline_roo_kilo", self._collect_cline_family),
                ("windsurf", self._collect_windsurf),
                ("continue_dev", self._collect_continue),
                ("aider", self._collect_aider),
                ("openclaw", self._collect_openclaw),
                ("lmstudio", self._collect_lmstudio),
                ("workbuddy", self._collect_workbuddy),
            )
            for key, fn in collectors_map:
                if not cfg_col.get(key, True):
                    self._source_status[key] = {"enabled": False, "scanned": 0, "error": ""}
                    continue
                try:
                    r, s = fn(force_all=force_all)
                    all_rows.extend(r)
                    merged_sigs.update(s)
                    found_counts[key] = len(r)
                    self._source_status[key] = {"enabled": True, "scanned": len(r), "error": ""}
                except Exception as exc:
                    found_counts[key] = 0
                    self._source_status[key] = {"enabled": True, "scanned": 0, "error": str(exc)}
                    _log.warning("采集源 [%s] 扫描失败: %s", key, exc)

            inserted = 0
            if all_rows:
                inserted = self.storage.record_batch(all_rows)

            if merged_sigs:
                self._state.update(merged_sigs)
                self._save_state()

            self._last_sync_at = time.strftime("%Y-%m-%d %H:%M:%S")
            if inserted > 0:
                _log.info("增量同步完成: 新增 %d 条记录 (扫描 %d 条, 涉及 %d 个文件)", inserted, len(all_rows), len(merged_sigs))
                self.storage.run_monthly_maintenance()
                if self.on_new_records:
                    try:
                        self.on_new_records(inserted)
                    except Exception as exc:
                        _log.warning("新记录回调异常: %s", exc)

            return {
                "inserted": inserted,
                "scanned_records": len(all_rows),
                "scanned_files": len(merged_sigs),
                "by_source": found_counts,
                "warnings": list(self.warnings),
            }

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="DimensionLog-AutoCollector",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    def _loop(self) -> None:
        try:
            self.sync_once(force_all=False)
        except Exception as exc:
            _log.exception("后台采集初始同步异常: %s", exc)

        while not self._stop_event.is_set():
            cfg_col = self.config.get("collectors") or {}
            interval = max(3, int(cfg_col.get("poll_interval_sec", 8)))
            if self._stop_event.wait(interval):
                break
            try:
                self.sync_once(force_all=False)
            except Exception as exc:
                _log.warning("后台轮询采集异常: %s", exc)
