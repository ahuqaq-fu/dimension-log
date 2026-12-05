"""SQLite 分月存储、多模型聚合统计、上月快照与上上月 ZIP 压缩归档引擎。"""

from __future__ import annotations

import calendar
import hashlib
import json
import random
import re
import sqlite3
import threading
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import ConfigManager
from core.pricing import PricingEngine


_RE_CACHED = re.compile(r"(?:cached|cacheRead)=(\d+)")
_RE_SESS_NOTE = re.compile(r"(?:conv|session)=([A-Za-z0-9_-]+)")


def _extract_cached_tokens(row: Dict[str, Any]) -> int:
    val = int(row.get("cached_tokens") or 0)
    if val > 0:
        return val
    note = str(row.get("note") or "")
    m = _RE_CACHED.search(note)
    return int(m.group(1)) if m else 0


def _extract_session_id(row: Dict[str, Any]) -> str:
    sid = str(row.get("session_id") or "").strip()
    if sid:
        return sid
    ext = str(row.get("external_id") or "").strip()
    if ext:
        parts = ext.split(":")
        if len(parts) >= 3:
            if parts[0] == "agy" and len(parts) >= 4:
                return f"agy:{parts[2][:12]}"
            if parts[0] == "dsh":
                return f"dsh:{parts[1][:16]}"
            if parts[0] in ("gemini_cli", "codex", "claude_code"):
                return f"{parts[0]}:{parts[1][:12]}"
    note = str(row.get("note") or "")
    m = _RE_SESS_NOTE.search(note)
    if m:
        return f"{row.get('source') or 'chat'}:{m.group(1)[:12]}"
    day = str(row.get("iso_time") or "")[:10] or "unknown"
    return f"{row.get('source') or 'manual'}:{day}"


def month_key_of(dt: datetime) -> str:
    return f"{dt.year:04d}-{dt.month:02d}"


def shift_month(year: int, month: int, delta_months: int) -> Tuple[int, int]:
    idx = (year * 12 + (month - 1)) + delta_months
    return idx // 12, (idx % 12) + 1


def prev_month_key(key: str, steps: int = 1) -> str:
    y, m = map(int, key.split("-"))
    ny, nm = shift_month(y, m, -steps)
    return f"{ny:04d}-{nm:02d}"


def parse_month_key(key: str) -> Tuple[int, int]:
    y, m = key.split("-")
    return int(y), int(m)


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class TokenStorage:
    """次元记录数据引擎，管理热区 SQLite、上月快照与历史 ZIP 归档。"""

    def __init__(self, config: ConfigManager) -> None:
        self.config = config
        self._lock = threading.RLock()
        self.config.ensure_partition_dirs()

    # ------------------------------------------------------------------
    # 路径辅助
    # ------------------------------------------------------------------
    def active_db_path(self, m_key: str) -> Path:
        return self.config.active_dir / f"tokens_{m_key}.db"

    def prev_summary_path(self, m_key: str) -> Path:
        return self.config.prev_month_dir / f"summary_{m_key}.json"

    def archive_zip_path(self, m_key: str) -> Path:
        return self.config.archive_dir / f"tokens_{m_key}.zip"

    def _connect(self, db_path: Path) -> sqlite3.Connection:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS token_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER NOT NULL,
                iso_time TEXT NOT NULL,
                model TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                cached_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'manual',
                session_id TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                external_id TEXT
            )
            """
        )
        # 兼容旧库自动迁移 external_id / cached_tokens / session_id 字段
        cols = {row[1] for row in conn.execute("PRAGMA table_info(token_logs)").fetchall()}
        if "external_id" not in cols:
            conn.execute("ALTER TABLE token_logs ADD COLUMN external_id TEXT")
        if "cached_tokens" not in cols:
            conn.execute("ALTER TABLE token_logs ADD COLUMN cached_tokens INTEGER NOT NULL DEFAULT 0")
        if "session_id" not in cols:
            conn.execute("ALTER TABLE token_logs ADD COLUMN session_id TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_token_logs_ts ON token_logs(ts)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_token_logs_model_ts ON token_logs(model, ts)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_token_logs_session ON token_logs(session_id)")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_token_logs_ext_id "
            "ON token_logs(external_id) WHERE external_id IS NOT NULL"
        )
        return conn

    # ------------------------------------------------------------------
    # 写入接口
    # ------------------------------------------------------------------
    def record_tokens(
        self,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: Optional[int] = None,
        timestamp: Optional[datetime | float | int | str] = None,
        source: str = "manual",
        note: str = "",
        external_id: Optional[str] = None,
        cached_tokens: int = 0,
        session_id: str = "",
    ) -> Dict[str, Any]:
        """写入一条 AI Token 消耗记录（提供 external_id 时自动去重）。"""
        model = (model or "Unknown").strip() or "Unknown"
        inp = max(0, int(input_tokens or 0))
        out = max(0, int(output_tokens or 0))
        cached = max(0, min(inp, int(cached_tokens or 0)))
        tot = max(0, int(total_tokens)) if total_tokens is not None else (inp + out)
        if tot == 0 and (inp + out) > 0:
            tot = inp + out
        if inp == 0 and out == 0 and tot > 0:
            inp = tot

        dt = self._coerce_datetime(timestamp)
        ts = int(dt.timestamp())
        iso_time = dt.strftime("%Y-%m-%dT%H:%M:%S")
        m_key = month_key_of(dt)
        ext_id = (str(external_id).strip() or None) if external_id is not None else None
        sid = str(session_id or "").strip()

        with self._lock:
            self.config.ensure_partition_dirs()
            db_path = self.active_db_path(m_key)
            with closing(self._connect(db_path)) as conn:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO token_logs (
                        ts, iso_time, model, input_tokens, output_tokens, cached_tokens,
                        total_tokens, source, session_id, note, external_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (ts, iso_time, model, inp, out, cached, tot, source, sid, note or "", ext_id),
                )
                conn.commit()
                row_id = cur.lastrowid
                inserted = cur.rowcount > 0

            # 若写入的是上个月的数据，实时刷新上月快照
            now_key = month_key_of(datetime.now())
            if inserted and m_key == prev_month_key(now_key, 1):
                self._write_month_summary_snapshot(m_key)

        return {
            "id": row_id,
            "inserted": inserted,
            "month": m_key,
            "ts": ts,
            "iso_time": iso_time,
            "model": model,
            "input_tokens": inp,
            "output_tokens": out,
            "cached_tokens": cached,
            "total_tokens": tot,
            "source": source,
            "session_id": sid,
            "note": note or "",
            "external_id": ext_id,
        }

    def record_batch(self, rows: List[Dict[str, Any]]) -> int:
        """批量写入 Token 记录，按月份自动分库；携带 external_id 时自动幂等去重。"""
        grouped: Dict[str, List[Tuple[int, str, str, int, int, int, int, str, str, str, Optional[str]]]] = {}
        for item in rows:
            model = (item.get("model") or "Unknown").strip() or "Unknown"
            inp = max(0, int(item.get("input_tokens") or 0))
            out = max(0, int(item.get("output_tokens") or 0))
            cached = max(0, min(inp, int(item.get("cached_tokens") or 0)))
            tot_raw = item.get("total_tokens")
            tot = max(0, int(tot_raw)) if tot_raw is not None else (inp + out)
            if inp == 0 and out == 0 and tot > 0:
                inp = tot
            if tot <= 0:
                continue
            dt = self._coerce_datetime(item.get("timestamp"))
            m_key = month_key_of(dt)
            ext_raw = item.get("external_id")
            ext_id = (str(ext_raw).strip() or None) if ext_raw is not None else None
            sid = str(item.get("session_id") or "").strip()
            grouped.setdefault(m_key, []).append(
                (
                    int(dt.timestamp()),
                    dt.strftime("%Y-%m-%dT%H:%M:%S"),
                    model,
                    inp,
                    out,
                    cached,
                    tot,
                    str(item.get("source") or "batch"),
                    sid,
                    str(item.get("note") or ""),
                    ext_id,
                )
            )

        total_inserted = 0
        now_key = month_key_of(datetime.now())
        prev_key = prev_month_key(now_key, 1)
        touched_prev = False

        with self._lock:
            self.config.ensure_partition_dirs()
            for m_key, batch in grouped.items():
                db_path = self.active_db_path(m_key)
                with closing(self._connect(db_path)) as conn:
                    before = conn.total_changes
                    conn.executemany(
                        """
                        INSERT OR IGNORE INTO token_logs (
                            ts, iso_time, model, input_tokens, output_tokens, cached_tokens,
                            total_tokens, source, session_id, note, external_id
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        batch,
                    )
                    conn.commit()
                    added = conn.total_changes - before
                    total_inserted += added
                    if added > 0 and m_key == prev_key:
                        touched_prev = True

            if touched_prev:
                self._write_month_summary_snapshot(prev_key)
        return total_inserted

    @staticmethod
    def _coerce_datetime(value: Optional[datetime | float | int | str]) -> datetime:
        if value is None:
            return datetime.now()
        if isinstance(value, datetime):
            if value.tzinfo is not None:
                return value.astimezone().replace(tzinfo=None)
            return value
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value))
        if isinstance(value, str):
            text = value.strip()
            if text.isdigit():
                return datetime.fromtimestamp(float(text))
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone().replace(tzinfo=None)
            return dt
        return datetime.now()

    # ------------------------------------------------------------------
    # 按月生命周期维护：上月快照 + 上上月及更早月份 ZIP 归档
    # ------------------------------------------------------------------
    def _summarize_db(self, db_path: Path, m_key: str) -> Dict[str, Any]:
        models: Dict[str, Dict[str, int]] = {}
        daily: Dict[str, int] = {}
        total_tokens = 0
        input_tokens = 0
        output_tokens = 0
        request_count = 0

        if db_path.exists():
            with closing(self._connect(db_path)) as conn:
                rows = conn.execute(
                    "SELECT iso_time, model, input_tokens, output_tokens, total_tokens FROM token_logs ORDER BY ts ASC"
                ).fetchall()
            for r in rows:
                t = int(r["total_tokens"])
                i = int(r["input_tokens"])
                o = int(r["output_tokens"])
                m = str(r["model"])
                day_str = str(r["iso_time"])[:10]

                total_tokens += t
                input_tokens += i
                output_tokens += o
                request_count += 1

                entry = models.setdefault(
                    m,
                    {"total_tokens": 0, "input_tokens": 0, "output_tokens": 0, "request_count": 0},
                )
                entry["total_tokens"] += t
                entry["input_tokens"] += i
                entry["output_tokens"] += o
                entry["request_count"] += 1

                daily[day_str] = daily.get(day_str, 0) + t

        return {
            "month": m_key,
            "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "total_tokens": total_tokens,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "request_count": request_count,
            "models": models,
            "daily": daily,
        }

    def _write_month_summary_snapshot(self, m_key: str) -> Optional[Path]:
        db_path = self.active_db_path(m_key)
        if not db_path.exists():
            return None
        summary = self._summarize_db(db_path, m_key)
        # 上月快照仅保存总量与分模型月总量（不暴露明细）
        snapshot = {
            "month": summary["month"],
            "generated_at": summary["generated_at"],
            "total_tokens": summary["total_tokens"],
            "input_tokens": summary["input_tokens"],
            "output_tokens": summary["output_tokens"],
            "request_count": summary["request_count"],
            "models": summary["models"],
        }
        target = self.prev_summary_path(m_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    def archive_month(self, m_key: str, remove_hot_db: bool = True) -> Optional[Path]:
        """将指定月份的热库打包为 tokens_YYYY-MM.zip（含明细 JSON、汇总与 SHA256 校验）。"""
        with self._lock:
            db_path = self.active_db_path(m_key)
            if not db_path.exists():
                return None

            with closing(self._connect(db_path)) as conn:
                db_rows = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT ts, iso_time, model, input_tokens, output_tokens, total_tokens, source, note, external_id
                        FROM token_logs ORDER BY ts ASC, id ASC
                        """
                    ).fetchall()
                ]

            zip_path = self.archive_zip_path(m_key)
            # 若历史归档已存在，合并记录并按 external_id 去重防止覆盖或重复
            existing_records: List[Dict[str, Any]] = []
            if zip_path.exists():
                try:
                    loaded = self.load_archive(m_key)
                    existing_records = loaded.get("records", [])
                except Exception:
                    existing_records = []

            seen_ext = {r.get("external_id") for r in existing_records if r.get("external_id")}
            seen_sig = {
                (
                    int(r.get("ts", 0)),
                    str(r.get("model", "")),
                    int(r.get("input_tokens", 0)),
                    int(r.get("output_tokens", 0)),
                    int(r.get("total_tokens", 0)),
                    str(r.get("source", "")),
                    str(r.get("note", "")),
                )
                for r in existing_records
                if not r.get("external_id")
            }
            merged_new: List[Dict[str, Any]] = []
            for r in db_rows:
                ext = r.get("external_id")
                if ext:
                    if ext in seen_ext:
                        continue
                    seen_ext.add(ext)
                else:
                    sig = (
                        int(r.get("ts", 0)),
                        str(r.get("model", "")),
                        int(r.get("input_tokens", 0)),
                        int(r.get("output_tokens", 0)),
                        int(r.get("total_tokens", 0)),
                        str(r.get("source", "")),
                        str(r.get("note", "")),
                    )
                    if sig in seen_sig:
                        continue
                    seen_sig.add(sig)
                merged_new.append(r)
            all_records = existing_records + merged_new
            all_records.sort(key=lambda x: int(x.get("ts", 0)))

            # 重算汇总
            models: Dict[str, Dict[str, int]] = {}
            daily: Dict[str, int] = {}
            tot = inp = out = 0
            for r in all_records:
                t = int(r["total_tokens"])
                i = int(r["input_tokens"])
                o = int(r["output_tokens"])
                m = str(r["model"])
                d = str(r["iso_time"])[:10]
                tot += t
                inp += i
                out += o
                me = models.setdefault(
                    m,
                    {"total_tokens": 0, "input_tokens": 0, "output_tokens": 0, "request_count": 0},
                )
                me["total_tokens"] += t
                me["input_tokens"] += i
                me["output_tokens"] += o
                me["request_count"] += 1
                daily[d] = daily.get(d, 0) + t

            summary = {
                "month": m_key,
                "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "total_tokens": tot,
                "input_tokens": inp,
                "output_tokens": out,
                "request_count": len(all_records),
                "models": models,
                "daily": daily,
            }

            records_bytes = json.dumps(all_records, ensure_ascii=False, indent=2).encode("utf-8")
            summary_bytes = json.dumps(summary, ensure_ascii=False, indent=2).encode("utf-8")
            manifest = {
                "schema_version": 1,
                "app": "Dimension Log (次元记录)",
                "month": m_key,
                "archived_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "record_count": len(all_records),
                "total_tokens": tot,
                "input_tokens": inp,
                "output_tokens": out,
                "sha256_records": _sha256_bytes(records_bytes),
                "sha256_summary": _sha256_bytes(summary_bytes),
            }
            manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

            zip_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_zip = zip_path.with_suffix(".zip.tmp")
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
                zf.writestr("records.json", records_bytes)
                zf.writestr("summary.json", summary_bytes)
                zf.writestr("manifest.json", manifest_bytes)

            # 写入后立即验证压缩包完整性
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                if zf.testzip() is not None:
                    raise IOError(f"归档文件校验失败: {tmp_zip}")
                check_records = zf.read("records.json")
                if _sha256_bytes(check_records) != manifest["sha256_records"]:
                    raise IOError(f"归档 SHA256 校验失败: {m_key}")

            tmp_zip.replace(zip_path)

            if remove_hot_db and db_path.exists():
                db_path.unlink()

            # 若存在过期的 prev_month 快照，也一并清理
            old_prev = self.prev_summary_path(m_key)
            if old_prev.exists():
                old_prev.unlink()

            return zip_path

    def run_monthly_maintenance(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """执行月度生命周期维护：
        1. 当月 (M0)：保持热库 active/tokens_M0.db。
        2. 上月 (M1)：更新 prev_month/summary_M1.json 总量快照（保留热库供跨月近 7 天查询）。
        3. 上上月及更早 (<= M2)：自动压缩归档为 archive/tokens_YYYY-MM.zip 并清理热库。
        """
        ref = now or datetime.now()
        m0 = month_key_of(ref)
        m1 = prev_month_key(m0, 1)
        m2 = prev_month_key(m0, 2)

        archived: List[str] = []
        refreshed_prev: Optional[str] = None

        with self._lock:
            self.config.ensure_partition_dirs()
            # 确保当月热库已初始化
            with closing(self._connect(self.active_db_path(m0))):
                pass

            # 扫描 active/ 目录中所有分月数据库
            for db_file in sorted(self.config.active_dir.glob("tokens_*.db")):
                m_key = db_file.stem.replace("tokens_", "")
                if len(m_key) != 7 or "-" not in m_key:
                    continue
                if m_key == m1:
                    self._write_month_summary_snapshot(m1)
                    refreshed_prev = m1
                elif m_key <= m2:
                    if self.archive_month(m_key, remove_hot_db=True):
                        archived.append(m_key)

            # 清理 prev_month/ 下早于上月的残留快照
            for snap in list(self.config.prev_month_dir.glob("summary_*.json")):
                s_key = snap.stem.replace("summary_", "")
                if s_key < m1:
                    snap.unlink(missing_ok=True)

        return {
            "current_month": m0,
            "prev_month": m1,
            "archive_cutoff": m2,
            "refreshed_prev_snapshot": refreshed_prev,
            "archived_months": archived,
        }

    # ------------------------------------------------------------------
    # 归档查阅与按需解压调用
    # ------------------------------------------------------------------
    def list_archives(self) -> List[Dict[str, Any]]:
        """列出所有历史压缩归档及其元信息。"""
        items: List[Dict[str, Any]] = []
        with self._lock:
            if not self.config.archive_dir.exists():
                return items
            for zp in sorted(self.config.archive_dir.glob("tokens_*.zip"), reverse=True):
                m_key = zp.stem.replace("tokens_", "")
                meta: Dict[str, Any] = {
                    "month": m_key,
                    "path": str(zp),
                    "size_bytes": zp.stat().st_size,
                    "record_count": 0,
                    "total_tokens": 0,
                    "archived_at": "",
                    "models": {},
                    "valid": False,
                }
                try:
                    with zipfile.ZipFile(zp, "r") as zf:
                        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                        summary = json.loads(zf.read("summary.json").decode("utf-8"))
                        meta["record_count"] = int(manifest.get("record_count", 0))
                        meta["total_tokens"] = int(manifest.get("total_tokens", 0))
                        meta["archived_at"] = str(manifest.get("archived_at", ""))
                        meta["sha256_records"] = str(manifest.get("sha256_records", ""))
                        meta["models"] = summary.get("models", {})
                        meta["valid"] = True
                except Exception:
                    meta["valid"] = False
                items.append(meta)
        return items

    def load_archive(self, m_key: str) -> Dict[str, Any]:
        """按需从 ZIP 归档中读取并验证完整数据（用于应用内直接查阅调用）。"""
        zp = self.archive_zip_path(m_key)
        if not zp.exists():
            raise FileNotFoundError(f"未找到 {m_key} 的压缩归档: {zp}")
        with zipfile.ZipFile(zp, "r") as zf:
            manifest_bytes = zf.read("manifest.json")
            summary_bytes = zf.read("summary.json")
            records_bytes = zf.read("records.json")

        manifest = json.loads(manifest_bytes.decode("utf-8"))
        summary = json.loads(summary_bytes.decode("utf-8"))
        records = json.loads(records_bytes.decode("utf-8"))

        sha_ok = (
            _sha256_bytes(records_bytes) == manifest.get("sha256_records")
            and _sha256_bytes(summary_bytes) == manifest.get("sha256_summary")
        )
        return {
            "month": m_key,
            "zip_path": str(zp),
            "sha256_verified": sha_ok,
            "manifest": manifest,
            "summary": summary,
            "records": records,
        }

    def extract_archive(self, m_key: str, target_dir: Optional[str | Path] = None) -> Path:
        """将指定月份的 ZIP 归档解压到目标目录，方便外部脚本或用户查阅调用。"""
        zp = self.archive_zip_path(m_key)
        if not zp.exists():
            raise FileNotFoundError(f"未找到 {m_key} 的压缩归档: {zp}")
        dest = Path(target_dir) if target_dir else (self.config.archive_dir / "extracted" / m_key)
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zp, "r") as zf:
            zf.extractall(dest)
        return dest

    def get_all_months_history(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """汇总记录以来的所有月份（归档 ZIP + 上月快照 + 活跃热库），按月份升序返回以供直观对比。"""
        ref = now or datetime.now()
        m0 = month_key_of(ref)
        m1 = prev_month_key(m0, 1)
        pricing = PricingEngine(self.config.get("pricing"))

        by_month: Dict[str, Dict[str, Any]] = {}

        with self._lock:
            # 1. 历史压缩归档 ZIP
            for arch in self.list_archives():
                mk = arch["month"]
                models_raw = arch.get("models") or {}
                m_map: Dict[str, int] = {}
                cost_usd = 0.0
                for mn, mv in models_raw.items():
                    if isinstance(mv, dict):
                        tot = int(mv.get("total_tokens", 0))
                        inp = int(mv.get("input_tokens", 0))
                        out = int(mv.get("output_tokens", 0))
                        c, _ = pricing.calc_cost_usd(mn, inp, out, 0)
                        cost_usd += c
                    else:
                        tot = int(mv or 0)
                    if tot > 0:
                        m_map[mn] = tot
                by_month[mk] = {
                    "month": mk,
                    "status": "已归档",
                    "is_archived": True,
                    "total_tokens": int(arch.get("total_tokens", 0)),
                    "request_count": int(arch.get("record_count", 0)),
                    "cost_usd": cost_usd,
                    "models_map": m_map,
                }

            # 2. 上月快照 JSON
            for snap in self.config.prev_month_dir.glob("summary_*.json"):
                mk = snap.stem.replace("summary_", "")
                try:
                    data = json.loads(snap.read_text(encoding="utf-8"))
                except Exception:
                    continue
                m_map = {}
                cost_usd = 0.0
                for mn, mv in (data.get("models") or {}).items():
                    if isinstance(mv, dict):
                        tot = int(mv.get("total_tokens", 0))
                        inp = int(mv.get("input_tokens", 0))
                        out = int(mv.get("output_tokens", 0))
                        c, _ = pricing.calc_cost_usd(mn, inp, out, 0)
                        cost_usd += c
                    else:
                        tot = int(mv or 0)
                    if tot > 0:
                        m_map[mn] = tot
                by_month[mk] = {
                    "month": mk,
                    "status": "上月" if mk == m1 else "快照",
                    "is_archived": self.archive_zip_path(mk).exists(),
                    "total_tokens": int(data.get("total_tokens", 0)),
                    "request_count": int(data.get("request_count", 0)),
                    "cost_usd": cost_usd,
                    "models_map": m_map,
                }

            # 3. 热区 SQLite（优先级最高，精准含缓存成本）
            for db_file in self.config.active_dir.glob("tokens_*.db"):
                mk = db_file.stem.replace("tokens_", "")
                if len(mk) != 7 or "-" not in mk:
                    continue
                m_map = {}
                total_tok = 0
                req_cnt = 0
                cost_usd = 0.0
                with closing(self._connect(db_file)) as conn:
                    rows = conn.execute(
                        "SELECT model, input_tokens, output_tokens, cached_tokens, total_tokens, note FROM token_logs"
                    ).fetchall()
                for r in rows:
                    rd = dict(r)
                    t = int(rd["total_tokens"])
                    if t <= 0:
                        continue
                    mn = str(rd["model"])
                    total_tok += t
                    req_cnt += 1
                    m_map[mn] = m_map.get(mn, 0) + t
                    c, _ = pricing.calc_cost_usd(
                        mn, int(rd["input_tokens"]), int(rd["output_tokens"]), _extract_cached_tokens(rd)
                    )
                    cost_usd += c
                if total_tok > 0 or mk == m0:
                    status = "本月" if mk == m0 else ("上月" if mk == m1 else "已记录")
                    by_month[mk] = {
                        "month": mk,
                        "status": status,
                        "is_archived": self.archive_zip_path(mk).exists(),
                        "total_tokens": total_tok,
                        "request_count": req_cnt,
                        "cost_usd": cost_usd,
                        "models_map": m_map,
                    }

        ordered = [by_month[k] for k in sorted(by_month.keys()) if by_month[k]["total_tokens"] > 0]
        prev_total: Optional[int] = None
        for item in ordered:
            tot = int(item["total_tokens"])
            if prev_total is not None and prev_total > 0:
                item["mom_diff"] = tot - prev_total
                item["mom_pct"] = round((tot - prev_total) / prev_total * 100.0, 1)
            else:
                item["mom_diff"] = None
                item["mom_pct"] = None
            prev_total = tot

            m_map = item.pop("models_map")
            sorted_m = sorted(m_map.items(), key=lambda kv: kv[1], reverse=True)
            item["models"] = [
                {
                    "model": mn,
                    "total_tokens": mv,
                    "share_pct": round(mv / tot * 100.0, 1) if tot > 0 else 0.0,
                    "color": self.config.get_model_color(mn),
                }
                for mn, mv in sorted_m
            ]
            item["top_model"] = sorted_m[0][0] if sorted_m else "—"
            item["top_share_pct"] = item["models"][0]["share_pct"] if item["models"] else 0.0
            item["cost_str"] = pricing.format_money(item["cost_usd"])
        return ordered

    # ------------------------------------------------------------------
    # 多维度聚合统计查询
    # ------------------------------------------------------------------
    @staticmethod
    def _months_in_range(start_dt: datetime, end_dt: datetime) -> List[str]:
        """动态计算起止时间覆盖的所有月份键（升序）。"""
        months: List[str] = []
        y, m = start_dt.year, start_dt.month
        end_y, end_m = end_dt.year, end_dt.month
        while (y, m) <= (end_y, end_m):
            months.append(f"{y:04d}-{m:02d}")
            y, m = shift_month(y, m, 1)
        return months

    def _fetch_rows_between(
        self,
        start_ts: int,
        end_ts: int,
        month_keys: List[str],
        model_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        seen = set()
        for m_key in month_keys:
            if m_key in seen:
                continue
            seen.add(m_key)
            db_path = self.active_db_path(m_key)
            if db_path.exists():
                with closing(self._connect(db_path)) as conn:
                    if model_filter:
                        cur = conn.execute(
                            """
                            SELECT ts, iso_time, model, input_tokens, output_tokens, cached_tokens,
                                   total_tokens, source, session_id, note, external_id
                            FROM token_logs
                            WHERE ts >= ? AND ts <= ? AND model = ?
                            ORDER BY ts ASC
                            """,
                            (start_ts, end_ts, model_filter),
                        )
                    else:
                        cur = conn.execute(
                            """
                            SELECT ts, iso_time, model, input_tokens, output_tokens, cached_tokens,
                                   total_tokens, source, session_id, note, external_id
                            FROM token_logs
                            WHERE ts >= ? AND ts <= ?
                            ORDER BY ts ASC
                            """,
                            (start_ts, end_ts),
                        )
                    results.extend(dict(r) for r in cur.fetchall())
                continue

            # 若热库已归档清理，自动从压缩归档 ZIP 按需读取命中时间段的记录
            zip_path = self.archive_zip_path(m_key)
            if zip_path.exists():
                try:
                    loaded = self.load_archive(m_key)
                    for rec in loaded.get("records", []):
                        ts_v = int(rec.get("ts", 0))
                        if ts_v < start_ts or ts_v > end_ts:
                            continue
                        if model_filter and rec.get("model") != model_filter:
                            continue
                        results.append(rec)
                except Exception:
                    continue
        return results

    def get_prev_month_summary(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """获取上个月总量快照（仅总量与各模型上月总量，不返回明细）。"""
        ref = now or datetime.now()
        m1 = prev_month_key(month_key_of(ref), 1)
        snap_path = self.prev_summary_path(m1)

        if not snap_path.exists() and self.active_db_path(m1).exists():
            self._write_month_summary_snapshot(m1)

        if snap_path.exists():
            try:
                data = json.loads(snap_path.read_text(encoding="utf-8"))
                return {
                    "month": m1,
                    "has_data": int(data.get("total_tokens", 0)) > 0,
                    "total_tokens": int(data.get("total_tokens", 0)),
                    "input_tokens": int(data.get("input_tokens", 0)),
                    "output_tokens": int(data.get("output_tokens", 0)),
                    "request_count": int(data.get("request_count", 0)),
                    "models": {
                        k: int(v.get("total_tokens", 0)) if isinstance(v, dict) else int(v)
                        for k, v in data.get("models", {}).items()
                    },
                }
            except Exception:
                pass

        return {
            "month": m1,
            "has_data": False,
            "total_tokens": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "request_count": 0,
            "models": {},
        }

    def _compute_all_time_total(self, model_filter: Optional[str] = None) -> int:
        """汇总所有历史月份（热区 DB + 上月快照 + 历史压缩归档），按月去重不重复计算。"""
        month_totals: Dict[str, int] = {}

        # 1. 历史归档 ZIP
        for arch in self.list_archives():
            m_key = arch["month"]
            if model_filter:
                me = arch.get("models", {}).get(model_filter)
                val = int(me.get("total_tokens", 0)) if isinstance(me, dict) else int(me or 0)
            else:
                val = int(arch.get("total_tokens", 0))
            month_totals[m_key] = val

        # 2. 上月快照 JSON
        for snap in self.config.prev_month_dir.glob("summary_*.json"):
            m_key = snap.stem.replace("summary_", "")
            try:
                data = json.loads(snap.read_text(encoding="utf-8"))
                if model_filter:
                    me = data.get("models", {}).get(model_filter)
                    val = int(me.get("total_tokens", 0)) if isinstance(me, dict) else int(me or 0)
                else:
                    val = int(data.get("total_tokens", 0))
                month_totals[m_key] = val
            except Exception:
                continue

        # 3. 热区 SQLite（优先级最高，覆盖同月快照）
        for db_file in self.config.active_dir.glob("tokens_*.db"):
            m_key = db_file.stem.replace("tokens_", "")
            with closing(self._connect(db_file)) as conn:
                if model_filter:
                    row = conn.execute(
                        "SELECT COALESCE(SUM(total_tokens), 0) AS s FROM token_logs WHERE model = ?",
                        (model_filter,),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT COALESCE(SUM(total_tokens), 0) AS s FROM token_logs"
                    ).fetchone()
                month_totals[m_key] = int(row["s"]) if row else 0

        return sum(month_totals.values())

    def get_dashboard_stats(
        self,
        model_filter: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """一次性聚合大屏所需的全部统计指标。"""
        ref = now or datetime.now()
        m0 = month_key_of(ref)
        m1 = prev_month_key(m0, 1)
        filter_name = model_filter if (model_filter and model_filter != "全部模型") else None

        y, m = ref.year, ref.month
        days_in_month = calendar.monthrange(y, m)[1]
        month_start = datetime(y, m, 1, 0, 0, 0)
        month_end = datetime(y, m, days_in_month, 23, 59, 59)

        today_start = datetime(y, m, ref.day, 0, 0, 0)
        now_ts = int(ref.timestamp())
        ts_5h_ago = int((ref - timedelta(hours=5)).timestamp())
        ts_24h_start = int((ref.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)).timestamp())
        ts_7d_ago = int((ref - timedelta(days=7)).timestamp())

        with self._lock:
            # 拉取当月全部记录（全模型，用于模型卡片与筛选器列表）
            month_rows_all = self._fetch_rows_between(
                int(month_start.timestamp()),
                int(month_end.timestamp()),
                [m0],
                model_filter=None,
            )

            # 动态覆盖近 7 天所跨越的全部月份（热库不存在时自动回退读取 ZIP 归档）
            rolling_months = self._months_in_range(ref - timedelta(days=7), ref)
            rolling_7d_all = self._fetch_rows_between(
                ts_7d_ago,
                now_ts,
                rolling_months,
                model_filter=None,
            )

            prev_summary = self.get_prev_month_summary(ref)
            all_time_total = self._compute_all_time_total(filter_name)
            archives = self.list_archives()

        # 收集所有出现过的模型列表
        discovered_models = set(prev_summary["models"].keys())
        for r in month_rows_all:
            discovered_models.add(r["model"])
        for r in rolling_7d_all:
            discovered_models.add(r["model"])

        # 按筛选器过滤当月/近7天行
        month_rows = [r for r in month_rows_all if not filter_name or r["model"] == filter_name]
        rolling_7d = [r for r in rolling_7d_all if not filter_name or r["model"] == filter_name]

        # 1. 当月总量 / 今日总量 / 5h / 7d / 费用 / 缓存命中 / 实时速率
        pricing = PricingEngine(self.config.get("pricing"))

        month_total = 0
        month_input = 0
        month_output = 0
        month_cached = 0
        month_cost_usd = 0.0
        month_cache_saved_usd = 0.0
        month_requests = len(month_rows)

        today_ts = int(today_start.timestamp())
        today_total = 0
        today_cost_usd = 0.0
        today_requests = 0

        for r in month_rows:
            t = int(r["total_tokens"])
            inp = int(r["input_tokens"])
            out = int(r["output_tokens"])
            cached = _extract_cached_tokens(r)
            c_usd, s_usd = pricing.calc_cost_usd(r["model"], inp, out, cached)
            month_total += t
            month_input += inp
            month_output += out
            month_cached += min(inp, cached)
            month_cost_usd += c_usd
            month_cache_saved_usd += s_usd
            if int(r["ts"]) >= today_ts:
                today_total += t
                today_cost_usd += c_usd
                today_requests += 1

        month_cache_hit_rate = (month_cached / month_input * 100.0) if month_input > 0 else 0.0

        ts_5m_ago = int((ref - timedelta(minutes=5)).timestamp())
        ts_1h_ago = int((ref - timedelta(hours=1)).timestamp())
        last_5h_total = 0
        last_5h_cost_usd = 0.0
        last_7d_total = 0
        last_5m_total = 0
        last_1h_total = 0
        for r in rolling_7d:
            t = int(r["total_tokens"])
            ts_v = int(r["ts"])
            last_7d_total += t
            if ts_v >= ts_5h_ago:
                last_5h_total += t
                c_usd, _ = pricing.calc_cost_usd(
                    r["model"], int(r["input_tokens"]), int(r["output_tokens"]), _extract_cached_tokens(r)
                )
                last_5h_cost_usd += c_usd
            if ts_v >= ts_1h_ago:
                last_1h_total += t
            if ts_v >= ts_5m_ago:
                last_5m_total += t

        live_rate_tok_per_min = round(last_5m_total / 5.0, 1)
        live_rate_1h_tok_per_min = round(last_1h_total / 60.0, 1)
        live_rate_tok_per_sec = round(last_5m_total / 300.0, 1)

        # 2. 近 24 小时每小时消耗量
        base_hour = ref.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
        hourly_24h: List[Dict[str, Any]] = []
        hour_buckets: Dict[int, Dict[str, Any]] = {}
        for i in range(24):
            h_dt = base_hour + timedelta(hours=i)
            bucket = {
                "label": h_dt.strftime("%H:00"),
                "date_hour": h_dt.strftime("%m-%d %H:00"),
                "total": 0,
                "input": 0,
                "output": 0,
                "by_model": {},
            }
            hourly_24h.append(bucket)
            hour_buckets[i] = bucket

        for r in rolling_7d:
            ts_val = int(r["ts"])
            if ts_val < ts_24h_start:
                continue
            idx = (ts_val - ts_24h_start) // 3600
            if 0 <= idx < 24:
                b = hour_buckets[idx]
                t = int(r["total_tokens"])
                b["total"] += t
                b["input"] += int(r["input_tokens"])
                b["output"] += int(r["output_tokens"])
                bm = b["by_model"]
                bm[r["model"]] = bm.get(r["model"], 0) + t

        # 3. 整月每日趋势
        daily_month: List[Dict[str, Any]] = []
        for day in range(1, days_in_month + 1):
            daily_month.append(
                {
                    "day": day,
                    "date": f"{y:04d}-{m:02d}-{day:02d}",
                    "total": 0,
                    "input": 0,
                    "output": 0,
                    "requests": 0,
                    "by_model": {},
                }
            )
        for r in month_rows:
            day_idx = int(str(r["iso_time"])[8:10]) - 1
            if 0 <= day_idx < days_in_month:
                d_item = daily_month[day_idx]
                t = int(r["total_tokens"])
                d_item["total"] += t
                d_item["input"] += int(r["input_tokens"])
                d_item["output"] += int(r["output_tokens"])
                d_item["requests"] += 1
                bm = d_item["by_model"]
                bm[r["model"]] = bm.get(r["model"], 0) + t

        # 4. 多模型 5h / 周量 / 月量 / 费用 / 缓存命中独立统计
        per_model_map: Dict[str, Dict[str, Any]] = {}
        for m_name in discovered_models:
            per_model_map[m_name] = {
                "model": m_name,
                "color": self.config.get_model_color(m_name),
                "last_5h": 0,
                "week": 0,
                "month": 0,
                "month_input": 0,
                "month_output": 0,
                "month_cached": 0,
                "month_cost_usd": 0.0,
                "month_cache_saved_usd": 0.0,
                "month_requests": 0,
                "prev_month": int(prev_summary["models"].get(m_name, 0)),
                "share_pct": 0.0,
                "cache_hit_rate": 0.0,
                "month_cost_str": pricing.format_money(0.0),
            }

        for r in month_rows_all:
            item = per_model_map[r["model"]]
            inp = int(r["input_tokens"])
            out = int(r["output_tokens"])
            cached = _extract_cached_tokens(r)
            c_usd, s_usd = pricing.calc_cost_usd(r["model"], inp, out, cached)
            item["month"] += int(r["total_tokens"])
            item["month_input"] += inp
            item["month_output"] += out
            item["month_cached"] += min(inp, cached)
            item["month_cost_usd"] += c_usd
            item["month_cache_saved_usd"] += s_usd
            item["month_requests"] += 1

        for r in rolling_7d_all:
            item = per_model_map[r["model"]]
            t = int(r["total_tokens"])
            item["week"] += t
            if int(r["ts"]) >= ts_5h_ago:
                item["last_5h"] += t

        all_month_sum = sum(v["month"] for v in per_model_map.values())
        # 严格过滤：仅保留「当月」或「上月」有实际消耗的模型（两个月内均未使用的不展示）
        model_breakdown = [
            item
            for item in sorted(
                per_model_map.values(),
                key=lambda x: (x["month"], x["prev_month"], x["week"]),
                reverse=True,
            )
            if (item["month"] > 0 or item["prev_month"] > 0)
        ]
        for item in model_breakdown:
            item["share_pct"] = (item["month"] / all_month_sum * 100.0) if all_month_sum > 0 else 0.0
            item["cache_hit_rate"] = (
                (item["month_cached"] / item["month_input"] * 100.0) if item["month_input"] > 0 else 0.0
            )
            item["month_cost_str"] = pricing.format_money(item["month_cost_usd"])

        active_two_month_models = [item["model"] for item in model_breakdown]

        # 预算 / 限额告警检查
        budget_alerts: List[str] = []
        p_cfg = self.config.get("pricing") or {}
        daily_budget_cny = float(p_cfg.get("daily_budget_cny") or 0.0)
        monthly_budget_cny = float(p_cfg.get("monthly_budget_cny") or 0.0)
        today_cny = pricing.convert(today_cost_usd, "CNY")
        month_cny = pricing.convert(month_cost_usd, "CNY")
        if daily_budget_cny > 0 and today_cny >= daily_budget_cny * 0.85:
            level = "已超额" if today_cny >= daily_budget_cny else "接近上限"
            budget_alerts.append(f"今日估算花费 ￥{today_cny:.2f} / 预算 ￥{daily_budget_cny:.2f}（{level}）")
        if monthly_budget_cny > 0 and month_cny >= monthly_budget_cny * 0.85:
            level = "已超额" if month_cny >= monthly_budget_cny else "接近上限"
            budget_alerts.append(f"本月估算花费 ￥{month_cny:.2f} / 预算 ￥{monthly_budget_cny:.2f}（{level}）")

        # 5. 上月对比数据（支持筛选单模型或全局对比）
        if filter_name:
            prev_total_for_compare = int(prev_summary["models"].get(filter_name, 0))
        else:
            prev_total_for_compare = int(prev_summary["total_tokens"])

        diff_tokens = month_total - prev_total_for_compare
        diff_pct: Optional[float] = None
        if prev_total_for_compare > 0:
            diff_pct = (diff_tokens / prev_total_for_compare) * 100.0

        per_model_compare: List[Dict[str, Any]] = []
        for item in model_breakdown:
            curr_m = item["month"]
            prev_m = item["prev_month"]
            d_val = curr_m - prev_m
            d_pct = ((d_val / prev_m) * 100.0) if prev_m > 0 else None
            per_model_compare.append(
                {
                    "model": item["model"],
                    "color": item["color"],
                    "current_month": curr_m,
                    "prev_month": prev_m,
                    "diff": d_val,
                    "diff_pct": d_pct,
                }
            )

        return {
            "generated_at": ref.strftime("%Y-%m-%d %H:%M:%S"),
            "current_month": m0,
            "prev_month": m1,
            "model_filter": filter_name or "全部模型",
            "available_models": active_two_month_models,
            "all_time_total": all_time_total,
            "month_total": month_total,
            "month_input": month_input,
            "month_output": month_output,
            "month_cached": month_cached,
            "month_cache_hit_rate": round(month_cache_hit_rate, 1),
            "month_requests": month_requests,
            "today_total": today_total,
            "today_requests": today_requests,
            "last_5h_total": last_5h_total,
            "last_7d_total": last_7d_total,
            "currency": pricing.currency,
            "month_cost_usd": round(month_cost_usd, 6),
            "today_cost_usd": round(today_cost_usd, 6),
            "last_5h_cost_usd": round(last_5h_cost_usd, 6),
            "month_cache_saved_usd": round(month_cache_saved_usd, 6),
            "month_cost_str": pricing.format_money(month_cost_usd),
            "today_cost_str": pricing.format_money(today_cost_usd),
            "last_5h_cost_str": pricing.format_money(last_5h_cost_usd),
            "month_cache_saved_str": pricing.format_money(month_cache_saved_usd),
            "live_rate_tok_per_min": live_rate_tok_per_min,
            "live_rate_1h_tok_per_min": live_rate_1h_tok_per_min,
            "live_rate_tok_per_sec": live_rate_tok_per_sec,
            "budget_alerts": budget_alerts,
            "hourly_24h": hourly_24h,
            "daily_month": daily_month,
            "model_breakdown": model_breakdown,
            "prev_month_summary": {
                "month": m1,
                "total_tokens": prev_total_for_compare,
                "all_models_total": int(prev_summary["total_tokens"]),
                "request_count": int(prev_summary["request_count"]),
                "diff_tokens": diff_tokens,
                "diff_pct": diff_pct,
                "models": prev_summary["models"],
                "per_model_compare": per_model_compare,
            },
            "archive_count": len(archives),
            "partition_path": str(self.config.partition_root),
        }

    # ------------------------------------------------------------------
    # 单会话下钻明细查询 (Per-Session Drill-Down)
    # ------------------------------------------------------------------
    def list_sessions(
        self,
        month_key: Optional[str] = None,
        model_filter: Optional[str] = None,
        limit: int = 120,
    ) -> List[Dict[str, Any]]:
        """按会话聚合当月/指定月记录，支持按模型筛选并按最近活跃排序。"""
        m_key = month_key or month_key_of(datetime.now())
        filter_name = model_filter if (model_filter and model_filter != "全部模型") else None
        pricing = PricingEngine(self.config.get("pricing"))

        y, m = parse_month_key(m_key)
        days = calendar.monthrange(y, m)[1]
        start_ts = int(datetime(y, m, 1, 0, 0, 0).timestamp())
        end_ts = int(datetime(y, m, days, 23, 59, 59).timestamp())

        with self._lock:
            rows = self._fetch_rows_between(start_ts, end_ts, [m_key], model_filter=filter_name)

        grouped: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            sid = _extract_session_id(r)
            inp = int(r["input_tokens"])
            out = int(r["output_tokens"])
            cached = _extract_cached_tokens(r)
            tot = int(r["total_tokens"])
            ts_v = int(r["ts"])
            iso_v = str(r["iso_time"])
            model = str(r["model"])
            c_usd, s_usd = pricing.calc_cost_usd(model, inp, out, cached)

            entry = grouped.get(sid)
            if entry is None:
                entry = {
                    "session_id": sid,
                    "month": m_key,
                    "source": str(r.get("source") or "manual"),
                    "models_count": {},
                    "turn_count": 0,
                    "start_ts": ts_v,
                    "last_ts": ts_v,
                    "start_time": iso_v,
                    "last_time": iso_v,
                    "input_tokens": 0,
                    "cached_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "cost_usd": 0.0,
                    "cache_saved_usd": 0.0,
                }
                grouped[sid] = entry

            entry["turn_count"] += 1
            entry["input_tokens"] += inp
            entry["cached_tokens"] += min(inp, cached)
            entry["output_tokens"] += out
            entry["total_tokens"] += tot
            entry["cost_usd"] += c_usd
            entry["cache_saved_usd"] += s_usd
            mc = entry["models_count"]
            mc[model] = mc.get(model, 0) + tot
            if ts_v < entry["start_ts"]:
                entry["start_ts"] = ts_v
                entry["start_time"] = iso_v
            if ts_v > entry["last_ts"]:
                entry["last_ts"] = ts_v
                entry["last_time"] = iso_v

        sessions = sorted(grouped.values(), key=lambda x: x["last_ts"], reverse=True)[:limit]
        for s in sessions:
            mc = s.pop("models_count")
            sorted_m = sorted(mc.items(), key=lambda kv: kv[1], reverse=True)
            s["primary_model"] = sorted_m[0][0] if sorted_m else "Unknown"
            s["models"] = [k for k, _ in sorted_m]
            s["color"] = self.config.get_model_color(s["primary_model"])
            s["cache_hit_rate"] = round(
                (s["cached_tokens"] / s["input_tokens"] * 100.0) if s["input_tokens"] > 0 else 0.0, 1
            )
            s["cost_str"] = pricing.format_money(s["cost_usd"])
            s["cache_saved_str"] = pricing.format_money(s["cache_saved_usd"])
        return sessions

    def get_session_turns(self, session_id: str, month_key: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取指定会话内按时间排列的逐轮明细。"""
        m_key = month_key or month_key_of(datetime.now())
        pricing = PricingEngine(self.config.get("pricing"))
        y, m = parse_month_key(m_key)
        days = calendar.monthrange(y, m)[1]
        start_ts = int(datetime(y, m, 1, 0, 0, 0).timestamp())
        end_ts = int(datetime(y, m, days, 23, 59, 59).timestamp())

        with self._lock:
            rows = self._fetch_rows_between(start_ts, end_ts, [m_key], model_filter=None)

        turns: List[Dict[str, Any]] = []
        for r in rows:
            if _extract_session_id(r) != session_id:
                continue
            inp = int(r["input_tokens"])
            out = int(r["output_tokens"])
            cached = _extract_cached_tokens(r)
            tot = int(r["total_tokens"])
            c_usd, s_usd = pricing.calc_cost_usd(r["model"], inp, out, cached)
            turns.append(
                {
                    "ts": int(r["ts"]),
                    "iso_time": str(r["iso_time"]).replace("T", " "),
                    "model": str(r["model"]),
                    "input_tokens": inp,
                    "cached_tokens": min(inp, cached),
                    "output_tokens": out,
                    "total_tokens": tot,
                    "cache_hit_rate": round((min(inp, cached) / inp * 100.0) if inp > 0 else 0.0, 1),
                    "cost_usd": round(c_usd, 6),
                    "cost_str": pricing.format_money(c_usd),
                    "cache_saved_str": pricing.format_money(s_usd),
                    "source": str(r.get("source") or ""),
                    "note": str(r.get("note") or ""),
                }
            )
        return turns

    # ------------------------------------------------------------------
    # 演示数据生成器（覆盖当月 + 上月 + 上上月自动归档）
    # ------------------------------------------------------------------
    def generate_demo_data(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """生成跨三个月的多模型演示数据，并自动触发上月快照与上上月 ZIP 归档。"""
        ref = now or datetime.now()
        rng = random.Random(42)
        models = [
            ("Claude 3.7 Sonnet", 1.35),
            ("Gemini 2.5 Pro", 1.15),
            ("GPT-4o", 0.95),
            ("DeepSeek-R1", 0.75),
        ]
        rows: List[Dict[str, Any]] = []

        # 1. 上上个月数据 -> 将被维护任务打包为 ZIP 归档
        m2_y, m2_m = shift_month(ref.year, ref.month, -2)
        m2_days = calendar.monthrange(m2_y, m2_m)[1]
        for d in range(1, m2_days + 1):
            for m_name, weight in models:
                if rng.random() < 0.72:
                    dt = datetime(m2_y, m2_m, d, rng.randint(9, 23), rng.randint(0, 59))
                    inp = int(rng.randint(8_000, 38_000) * weight)
                    out = int(rng.randint(3_000, 18_000) * weight)
                    rows.append(
                        {
                            "model": m_name,
                            "input_tokens": inp,
                            "output_tokens": out,
                            "total_tokens": inp + out,
                            "timestamp": dt,
                            "source": "demo",
                            "note": "历史演示数据",
                        }
                    )

        # 2. 上个月数据 -> 生成上月总量快照，并保留跨月近 7 天查询能力
        m1_y, m1_m = shift_month(ref.year, ref.month, -1)
        m1_days = calendar.monthrange(m1_y, m1_m)[1]
        for d in range(1, m1_days + 1):
            for m_name, weight in models:
                calls = rng.randint(1, 3)
                for _ in range(calls):
                    dt = datetime(m1_y, m1_m, d, rng.randint(8, 23), rng.randint(0, 59))
                    inp = int(rng.randint(6_000, 32_000) * weight)
                    out = int(rng.randint(2_500, 14_000) * weight)
                    rows.append(
                        {
                            "model": m_name,
                            "input_tokens": inp,
                            "output_tokens": out,
                            "total_tokens": inp + out,
                            "timestamp": dt,
                            "source": "demo",
                            "note": "上月演示数据",
                        }
                    )

        # 3. 当月 1 号至今天数据
        for d in range(1, ref.day + 1):
            for m_name, weight in models:
                calls = rng.randint(2, 4)
                for _ in range(calls):
                    max_hour = ref.hour if d == ref.day else 23
                    dt = datetime(ref.year, ref.month, d, rng.randint(0, max_hour), rng.randint(0, 59))
                    if dt > ref:
                        dt = ref - timedelta(minutes=rng.randint(1, 30))
                    inp = int(rng.randint(9_000, 42_000) * weight)
                    out = int(rng.randint(3_500, 19_000) * weight)
                    rows.append(
                        {
                            "model": m_name,
                            "input_tokens": inp,
                            "output_tokens": out,
                            "total_tokens": inp + out,
                            "timestamp": dt,
                            "source": "demo",
                            "note": "当月演示数据",
                        }
                    )

        # 4. 补齐近 24 小时及近 5 小时密集记录，让 24h 柱状图与 5h 卡片更饱满
        for h_offset in range(24):
            h_dt = ref - timedelta(hours=h_offset, minutes=rng.randint(0, 45))
            for m_name, weight in models:
                if rng.random() < (0.85 if h_offset < 5 else 0.55):
                    inp = int(rng.randint(5_000, 22_000) * weight)
                    out = int(rng.randint(2_000, 11_000) * weight)
                    rows.append(
                        {
                            "model": m_name,
                            "input_tokens": inp,
                            "output_tokens": out,
                            "total_tokens": inp + out,
                            "timestamp": h_dt,
                            "source": "demo",
                            "note": "近24h活跃演示",
                        }
                    )

        inserted = self.record_batch(rows)
        maint = self.run_monthly_maintenance(now=ref)
        return {"inserted": inserted, "maintenance": maint}
