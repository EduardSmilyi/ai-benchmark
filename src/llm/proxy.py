"""Metering reverse proxy.

Sits between a client (our API driver or an agent) and the LLM server. Every request
and response passes through unchanged (SSE streams are relayed line by line), while
the proxy records timings, token usage and the full exchange.
"""

from __future__ import annotations

import http.client
import json
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import SplitResult, urlsplit

from .parsing import ResponseAccumulator, api_kind, is_token_event, sse_data
from .recorder import Recorder

# Not forwarded: they describe one connection, or are set by the proxy itself.
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
               "trailers", "transfer-encoding", "upgrade", "content-length", "host", "accept-encoding"}


def _try_json(data: bytes) -> Any | None:
    try:
        return json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


@dataclass
class _Exchange:
    """What the proxy learns about one request while relaying it."""
    kind: str
    acc: ResponseAccumulator
    started_at: float = field(default_factory=time.time)
    t0: float = field(default_factory=time.perf_counter)
    t_headers: float | None = None
    t_first_token: float | None = None
    t_last_token: float | None = None
    status: int = 502
    streamed: bool = False
    client_ok: bool = True
    error: str | None = None
    raw: bytearray = field(default_factory=bytearray)

    def mark_token(self) -> None:
        self.t_last_token = time.perf_counter()
        if self.t_first_token is None:
            self.t_first_token = self.t_last_token

    def timing(self) -> dict:
        def since(start: float | None, end: float | None) -> float | None:
            return round(end - start, 4) if start and end else None

        return {
            "headers_s": since(self.t0, self.t_headers),
            "ttft_s": since(self.t0, self.t_first_token),
            "gen_s": since(self.t_first_token, self.t_last_token),
            "total_s": since(self.t0, time.perf_counter()),
        }

    def response(self, method: str) -> dict:
        if self.kind == "other":  # not an LLM call (model list, health, token counting …)
            out = {"text": "", "reasoning": "", "tool_calls": [], "usage": {}, "status": self.status}
            if method == "GET" or len(self.raw) < 20000:
                body = _try_json(self.raw) if self.raw else None
                out["body"] = body if body is not None or not self.raw else self.raw[:2000].decode("utf-8", "replace")
            return out
        out = self.acc.result()
        if self.status >= 400 and not out["error"]:
            out["error"] = self.raw[:4000].decode("utf-8", "replace")
        return out


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, upstream: SplitResult, recorder: Recorder, timeout_s: float):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.upstream, self.recorder, self.timeout_s = upstream, recorder, timeout_s

    def connect(self) -> http.client.HTTPConnection:
        cls = http.client.HTTPSConnection if self.upstream.scheme == "https" else http.client.HTTPConnection
        return cls(self.upstream.hostname, self.upstream.port, timeout=self.timeout_s)

    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], OSError):
            return  # client closed a keep-alive connection: normal when an agent exits
        super().handle_error(request, client_address)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _Server

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet
        pass

    def _forward(self) -> None:
        body = self._read_body()
        kind = api_kind(self.path)
        ex = _Exchange(kind, ResponseAccumulator(kind))
        conn = self.server.connect()
        try:
            conn.request(self.command, self.server.upstream.path.rstrip("/") + self.path, body=body or None,
                         headers=self._upstream_headers(body))
            self._relay(conn.getresponse(), ex)
        except (OSError, http.client.HTTPException) as e:
            ex.error = f"{type(e).__name__}: {e}"
            if ex.t_headers is None:
                self._send_bad_gateway(ex.error)
        finally:
            conn.close()
        if not ex.client_ok:
            self.close_connection = True
        self._record(body, ex)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _forward

    # ---- request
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

    def _upstream_headers(self, body: bytes) -> dict[str, str]:
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
        headers["Accept-Encoding"] = "identity"
        headers["Host"] = self.server.upstream.netloc
        if body:
            headers["Content-Length"] = str(len(body))
        return headers

    # ---- response
    def _relay(self, resp: http.client.HTTPResponse, ex: _Exchange) -> None:
        ex.t_headers = time.perf_counter()
        ex.status = resp.status
        ex.streamed = "text/event-stream" in resp.getheader("Content-Type", "")
        self.send_response(resp.status)
        for k, v in resp.getheaders():
            if k.lower() not in HOP_HEADERS:
                self.send_header(k, v)
        if self.command == "HEAD" or resp.status in (204, 304):
            self.end_headers()
            return
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        if ex.streamed:
            self._relay_stream(resp, ex)
        else:
            self._relay_body(resp, ex)
        self._write(b"0\r\n\r\n", ex)

    def _relay_stream(self, resp: http.client.HTTPResponse, ex: _Exchange) -> None:
        keep_raw = self.server.recorder.save_raw or ex.kind == "other" or ex.status >= 400
        while line := resp.readline():
            if keep_raw:
                ex.raw += line
            event = sse_data(line)
            if event is not None:
                if is_token_event(event):
                    ex.mark_token()
                ex.acc.feed_event(event)
            self._send_chunk(line, ex)

    def _relay_body(self, resp: http.client.HTTPResponse, ex: _Exchange) -> None:
        while chunk := resp.read1(65536):
            ex.raw += chunk
            self._send_chunk(chunk, ex)
        ex.mark_token()
        ex.acc.feed_body(_try_json(ex.raw))

    def _send_chunk(self, data: bytes, ex: _Exchange) -> None:
        self._write(b"%x\r\n%s\r\n" % (len(data), data), ex)

    def _write(self, data: bytes, ex: _Exchange) -> None:
        """Send to the client. If it has gone away, keep reading upstream so the record is complete."""
        if not ex.client_ok:
            return
        try:
            self.wfile.write(data)
            self.wfile.flush()
        except OSError:
            ex.client_ok = False

    def _send_bad_gateway(self, error: str) -> None:
        msg = json.dumps({"error": {"message": f"proxy: upstream failed: {error}"}}).encode()
        try:
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
        except OSError:
            pass

    def _record(self, body: bytes, ex: _Exchange) -> None:
        request = _try_json(body) if body else None
        if request is None and body:
            request = body[:2000].decode("utf-8", "replace")
        recorder = self.server.recorder
        recorder.add({
            "kind": ex.kind,
            "started_at": ex.started_at,
            "method": self.command,
            "path": self.path,
            "status": ex.status,
            "streamed": ex.streamed,
            "client_disconnected": not ex.client_ok,
            "proxy_error": ex.error,
            "request": request,
            "response": ex.response(self.command),
            "timing": ex.timing(),
        }, bytes(ex.raw) if recorder.save_raw else None)


class MeteringProxy:
    def __init__(self, upstream_base_url: str, recorder: Recorder, timeout_s: float = 3600.0):
        upstream = urlsplit(upstream_base_url)
        if upstream.scheme not in ("http", "https") or not upstream.hostname:
            raise ValueError(f"Bad upstream URL: {upstream_base_url}")
        self._srv = _Server(upstream, recorder, timeout_s)
        self._thread = threading.Thread(target=self._srv.serve_forever, name="metering-proxy", daemon=True)

    @property
    def url(self) -> str:
        host, port = self._srv.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> MeteringProxy:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()
