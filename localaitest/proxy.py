"""Metering reverse proxy.

Sits between a client (our API driver or an agent) and the LLM server. Every request
and response passes through unchanged (SSE streams are relayed line by line), while
the proxy records timings, token usage and the full exchange.
"""

from __future__ import annotations

import http.client
import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .llmparse import ResponseAccumulator, api_kind, estimate_tokens, is_token_event, sse_data

HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
               "trailers", "transfer-encoding", "upgrade", "content-length", "host", "accept-encoding"}
SECRET_HEADERS = {"authorization", "x-api-key", "api-key", "proxy-authorization", "cookie"}


def request_metrics(rec: dict) -> dict:
    """Per-request speed numbers; server-reported timings win over our own clock."""
    u = rec["response"]["usage"]
    t = rec["timing"]
    timings = rec["response"].get("timings") or {}
    prompt = u.get("prompt_tokens")
    completion = u.get("completion_tokens")
    cached = u.get("cached_tokens") or 0
    estimated = False
    if completion is None:
        completion = estimate_tokens(rec["response"]["text"] + rec["response"]["reasoning"]
                                     + "".join(tc.get("arguments", "") for tc in rec["response"]["tool_calls"]))
        estimated = True
    m: dict[str, Any] = {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cached_tokens": cached or None,
        "reasoning_tokens": u.get("reasoning_tokens"),
        "context_tokens": (prompt or 0) + (completion or 0) if prompt is not None else None,
        "ttft_s": t.get("ttft_s"),
        "total_s": t.get("total_s"),
        "tokens_estimated": estimated,
    }
    if timings.get("prompt_per_second") or timings.get("predicted_per_second"):
        m["prompt_tps"] = timings.get("prompt_per_second")
        m["gen_tps"] = timings.get("predicted_per_second")
        m["prompt_tokens_processed"] = timings.get("prompt_n")
        if timings.get("cache_n") is not None and not m["cached_tokens"]:
            m["cached_tokens"] = timings.get("cache_n")
        if timings.get("draft_n"):  # speculative decoding
            m["draft_tokens"] = timings["draft_n"]
            m["draft_accepted"] = timings.get("draft_n_accepted")
        m["speed_source"] = "server"
        return m
    m["speed_source"] = "measured"
    ttft, gen_s = t.get("ttft_s"), t.get("gen_s")
    processed = (prompt - cached) if prompt is not None else None
    m["prompt_tokens_processed"] = processed
    m["prompt_tps"] = round(processed / ttft, 2) if processed and ttft and ttft > 0.02 else None
    if rec["streamed"] and completion and completion > 1 and gen_s and gen_s > 0:
        m["gen_tps"] = round((completion - 1) / gen_s, 2)
    elif not rec["streamed"] and completion and t.get("total_s"):
        m["gen_tps"] = round(completion / t["total_s"], 2)  # includes prompt time: lower bound
        m["speed_source"] = "measured-nonstream"
    else:
        m["gen_tps"] = None
    return m


class Recorder:
    """Collects records; writes them to the current run folder's conversation.jsonl."""

    def __init__(self, save_raw: bool = False):
        self._lock = threading.Lock()
        self._records: list[dict] = []
        self._log: Path | None = None
        self._raw_dir: Path | None = None
        self._seq = 0
        self.save_raw = save_raw

    def start_run(self, run_dir: Path) -> None:
        with self._lock:
            self._records = []
            self._seq = 0
            self._log = run_dir / "conversation.jsonl"
            self._raw_dir = run_dir / "raw_streams" if self.save_raw else None

    def end_run(self) -> list[dict]:
        with self._lock:
            recs, self._records, self._log = self._records, [], None
            return recs

    def add(self, rec: dict, raw: bytes | None) -> None:
        with self._lock:
            self._seq += 1
            rec["seq"] = self._seq
            rec["metrics"] = request_metrics(rec) if rec["kind"] != "other" else {}
            self._records.append(rec)
            if self._log:
                with self._log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if self._raw_dir and raw:
                self._raw_dir.mkdir(exist_ok=True)
                (self._raw_dir / f"{self._seq:04d}.txt").write_bytes(raw)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: "MeteringProxy._Server"

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet
        pass

    def do_GET(self) -> None: self._forward()
    def do_POST(self) -> None: self._forward()
    def do_PUT(self) -> None: self._forward()
    def do_DELETE(self) -> None: self._forward()
    def do_PATCH(self) -> None: self._forward()
    def do_HEAD(self) -> None: self._forward()
    def do_OPTIONS(self) -> None: self._forward()

    def _read_body(self) -> bytes:
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks = []
            while True:
                size = int(self.rfile.readline().strip().split(b";")[0] or b"0", 16)
                if size == 0:
                    self.rfile.readline()
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.readline()
            return b"".join(chunks)
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _send_chunk(self, data: bytes) -> bool:
        if not data:
            return True
        try:
            self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return False

    def _forward(self) -> None:
        srv = self.server
        body = self._read_body()
        kind = api_kind(self.path)
        req_json: Any = None
        if body:
            try:
                req_json = json.loads(body)
            except (json.JSONDecodeError, UnicodeDecodeError):
                req_json = None

        target = srv.upstream_prefix.rstrip("/") + self.path
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
        headers["Accept-Encoding"] = "identity"
        headers["Host"] = srv.upstream_netloc
        if body:
            headers["Content-Length"] = str(len(body))

        conn_cls = http.client.HTTPSConnection if srv.upstream_scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(srv.upstream_host, srv.upstream_port, timeout=srv.upstream_timeout)
        t0 = time.perf_counter()
        started = time.time()
        acc = ResponseAccumulator(kind)
        raw = bytearray()
        t_headers = t_first_token = t_last_token = None
        status = 502
        client_ok = True
        error = None
        streamed = False
        try:
            conn.request(self.command, target, body=body or None, headers=headers)
            resp = conn.getresponse()
            t_headers = time.perf_counter()
            status = resp.status
            ctype = resp.getheader("Content-Type", "")
            streamed = "text/event-stream" in ctype
            self.send_response(status)
            for k, v in resp.getheaders():
                if k.lower() not in HOP_HEADERS:
                    self.send_header(k, v)
            no_body = self.command == "HEAD" or status in (204, 304)
            if not no_body:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            if not no_body:
                if streamed:
                    while True:
                        line = resp.readline()
                        if not line:
                            break
                        raw += line
                        obj = sse_data(line)
                        if obj is not None:
                            now = time.perf_counter()
                            if is_token_event(obj):
                                if t_first_token is None:
                                    t_first_token = now
                                t_last_token = now
                            acc.feed_event(obj)
                        if client_ok:
                            client_ok = self._send_chunk(line)
                else:
                    while True:
                        chunk = resp.read1(65536)
                        if not chunk:
                            break
                        raw += chunk
                        if client_ok:
                            client_ok = self._send_chunk(chunk)
                    t_first_token = t_last_token = time.perf_counter()
                    try:
                        acc.feed_body(json.loads(raw))
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        pass
                if client_ok:
                    try:
                        self.wfile.write(b"0\r\n\r\n")
                        self.wfile.flush()
                    except OSError:
                        client_ok = False
        except (OSError, http.client.HTTPException) as e:
            error = f"{type(e).__name__}: {e}"
            if t_headers is None:
                try:
                    msg = json.dumps({"error": {"message": f"proxy: upstream failed: {error}"}}).encode()
                    self.send_response(502)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(msg)))
                    self.end_headers()
                    self.wfile.write(msg)
                except OSError:
                    pass
        finally:
            conn.close()
        t_end = time.perf_counter()
        if not client_ok:
            self.close_connection = True

        result = acc.result()
        if status >= 400 and not result["error"]:
            result["error"] = raw[:4000].decode("utf-8", "replace")
        rec = {
            "kind": kind,
            "started_at": started,
            "method": self.command,
            "path": self.path,
            "status": status,
            "streamed": streamed,
            "client_disconnected": not client_ok,
            "proxy_error": error,
            "request": req_json if req_json is not None else (body[:2000].decode("utf-8", "replace") if body else None),
            "response": result,
            "timing": {
                "headers_s": round(t_headers - t0, 4) if t_headers else None,
                "ttft_s": round(t_first_token - t0, 4) if t_first_token else None,
                "gen_s": round(t_last_token - t_first_token, 4) if t_first_token and t_last_token else None,
                "total_s": round(t_end - t0, 4),
            },
        }
        if kind == "other":
            rec["response"] = {"text": "", "reasoning": "", "tool_calls": [], "usage": {}, "status": status}
            if self.command == "GET" or len(raw) < 20000:
                try:
                    rec["response"]["body"] = json.loads(raw) if raw else None
                except (json.JSONDecodeError, UnicodeDecodeError):
                    rec["response"]["body"] = raw[:2000].decode("utf-8", "replace")
        srv.recorder.add(rec, bytes(raw) if srv.recorder.save_raw else None)


class MeteringProxy:
    class _Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True
        upstream_scheme: str
        upstream_host: str
        upstream_port: int
        upstream_netloc: str
        upstream_prefix: str
        upstream_timeout: float
        recorder: Recorder

        def handle_error(self, request, client_address) -> None:
            exc = sys.exc_info()[1]
            if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
                return  # client closed a keep-alive connection: normal when an agent exits
            super().handle_error(request, client_address)

    def __init__(self, upstream_base_url: str, recorder: Recorder, timeout_s: float = 3600.0):
        u = urlsplit(upstream_base_url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError(f"Bad upstream URL: {upstream_base_url}")
        self.recorder = recorder
        self.upstream_base_url = upstream_base_url
        self._srv = self._Server(("127.0.0.1", 0), _Handler)
        self._srv.upstream_scheme = u.scheme
        self._srv.upstream_host = u.hostname
        self._srv.upstream_port = u.port or (443 if u.scheme == "https" else 80)
        self._srv.upstream_netloc = u.netloc
        self._srv.upstream_prefix = u.path.rstrip("/")
        self._srv.upstream_timeout = timeout_s
        self._srv.recorder = recorder
        self._thread = threading.Thread(target=self._srv.serve_forever, name="metering-proxy", daemon=True)

    @property
    def url(self) -> str:
        host, port = self._srv.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> "MeteringProxy":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
