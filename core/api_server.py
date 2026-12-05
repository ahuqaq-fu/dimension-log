"""本地轻量 HTTP 服务（默认 127.0.0.1:18765），提供 Token 上报与统计查询。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, urlparse

from core.logger import get_logger
from core.storage import TokenStorage

_log = get_logger("api_server")


class LocalAPIServer:
    """后台线程运行的本地 HTTP API 服务（禁用跨站 CORS，防网页恶意注入）。"""

    MAX_BODY_BYTES = 2 * 1024 * 1024

    def __init__(
        self,
        storage: TokenStorage,
        host: str = "127.0.0.1",
        port: int = 18765,
        on_data_updated: Optional[Callable[[], None]] = None,
        on_wakeup: Optional[Callable[[], None]] = None,
        api_secret: str = "",
    ) -> None:
        self.storage = storage
        self.host = host
        self.port = int(port)
        self.on_data_updated = on_data_updated
        self.on_wakeup = on_wakeup
        self.api_secret = (api_secret or "").strip()
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def bound_port(self) -> int:
        if self._server:
            return int(self._server.server_address[1])
        return self.port

    def start(self) -> bool:
        if self._server is not None:
            return True

        storage = self.storage
        callback = self.on_data_updated
        wakeup_cb = self.on_wakeup
        api_secret = self.api_secret
        max_body = self.MAX_BODY_BYTES

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                # 静默控制台日志，避免无控制台模式下输出异常
                return

            def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _check_security(self) -> bool:
                """拦截浏览器跨站请求（防恶意网页向本地端口注入伪造 Token）及校验可选密钥。"""
                origin = (self.headers.get("Origin") or "").strip()
                if origin:
                    parsed_o = urlparse(origin)
                    if parsed_o.hostname not in ("127.0.0.1", "localhost", "::1"):
                        self._send_json(403, {"ok": False, "error": "Forbidden cross-origin request"})
                        return False
                if api_secret:
                    token = (self.headers.get("X-DimensionLog-Token") or "").strip()
                    if token != api_secret:
                        self._send_json(401, {"ok": False, "error": "Unauthorized"})
                        return False
                return True

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(403)
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                if not self._check_security():
                    return
                parsed = urlparse(self.path)
                if parsed.path == "/api/health":
                    self._send_json(200, {"status": "ok", "app": "Dimension Log"})
                    return
                if parsed.path == "/api/stats":
                    qs = parse_qs(parsed.query)
                    model = qs.get("model", [None])[0]
                    stats = storage.get_dashboard_stats(model_filter=model)
                    self._send_json(200, {"ok": True, "data": stats})
                    return
                if parsed.path == "/api/archives":
                    self._send_json(200, {"ok": True, "archives": storage.list_archives()})
                    return
                if parsed.path == "/api/sessions":
                    qs = parse_qs(parsed.query)
                    model = qs.get("model", [None])[0]
                    month = qs.get("month", [None])[0]
                    self._send_json(200, {"ok": True, "sessions": storage.list_sessions(month_key=month, model_filter=model)})
                    return
                self._send_json(404, {"ok": False, "error": "Not Found"})

            def do_POST(self) -> None:  # noqa: N802
                if not self._check_security():
                    return
                parsed = urlparse(self.path)
                if parsed.path == "/api/wakeup":
                    if wakeup_cb:
                        wakeup_cb()
                    self._send_json(200, {"ok": True, "action": "wakeup"})
                    return
                if parsed.path != "/api/log":
                    self._send_json(404, {"ok": False, "error": "Not Found"})
                    return

                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length < 0 or length > max_body:
                        self._send_json(413, {"ok": False, "error": "Payload too large"})
                        return
                    raw = self.rfile.read(length) if length > 0 else b"{}"
                    payload = json.loads(raw.decode("utf-8"))
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": f"无效 JSON: {exc}"})
                    return

                try:
                    if isinstance(payload, list):
                        count = storage.record_batch(payload)
                        if callback:
                            callback()
                        self._send_json(200, {"ok": True, "inserted": count})
                        return

                    if not isinstance(payload, dict):
                        self._send_json(400, {"ok": False, "error": "请求体必须是 JSON 对象或数组"})
                        return

                    model = str(payload.get("model") or "").strip()
                    if not model:
                        self._send_json(400, {"ok": False, "error": "缺少必填字段 model"})
                        return

                    record = storage.record_tokens(
                        model=model,
                        input_tokens=int(payload.get("input_tokens") or 0),
                        output_tokens=int(payload.get("output_tokens") or 0),
                        total_tokens=(
                            int(payload["total_tokens"])
                            if payload.get("total_tokens") is not None
                            else None
                        ),
                        timestamp=payload.get("timestamp"),
                        source=str(payload.get("source") or "api"),
                        note=str(payload.get("note") or ""),
                        external_id=payload.get("external_id"),
                        cached_tokens=int(payload.get("cached_tokens") or 0),
                        session_id=str(payload.get("session_id") or ""),
                    )
                    if callback:
                        callback()
                    self._send_json(200, {"ok": True, "record": record})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

        try:
            self._server = ThreadingHTTPServer((self.host, self.port), Handler)
            self._server.daemon_threads = True
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                name="DimensionLog-APIServer",
                daemon=True,
            )
            self._thread.start()
            _log.info("本地 HTTP 服务已启动: http://%s:%d", self.host, self.port)
            return True
        except OSError as exc:
            _log.warning("本地 HTTP 服务绑定失败 (%s:%d): %s", self.host, self.port, exc)
            self._server = None
            return False

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
            self._thread = None
