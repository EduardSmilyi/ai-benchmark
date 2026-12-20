"""Shared fixtures. No test needs an LLM: servers and agents are small local fakes."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from config.connection import load_connection
from config.task import Task
from core.models import RunContext

ROOT = Path(__file__).parent.parent


@pytest.fixture
def write(tmp_path):
    """write(name, content) -> path; content that is not a string is saved as JSON."""
    def _write(name, content):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        return p
    return _write


@pytest.fixture
def make_task():
    def _make(prompt="Do it", **kw):
        defaults = dict(id="t", title="T", file=Path("t.md"), meta={}, system=None, turns=[], tools=None,
                        tool_results={}, images=[], expected=None, rubric="", checks=[])
        return Task(prompt=prompt, **{**defaults, **kw})
    return _make


@pytest.fixture
def make_ctx(tmp_path):
    def _make(**kw):
        ws = tmp_path / "run" / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        defaults = dict(run_dir=ws.parent, workspace=ws, proxy_url=None, timeout_s=20, max_turns=None, params={},
                        log=lambda _msg: None)
        return RunContext(**{**defaults, **kw})
    return _make


@pytest.fixture
def agent_connection(write):
    def _make(driver, command, **agent):
        return load_connection(write("agent.json", {
            "mode": "acp", "proxy": False, "agent": {"driver": driver, "command": command, **agent}}))
    return _make


class FakeLLM:
    """HTTP server that answers with queued (status, content type, body) replies and keeps the requests."""

    def __init__(self):
        fake = self
        self.replies, self.requests = [], []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _handle(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.requests.append({"path": self.path, "headers": dict(self.headers),
                                      "body": json.loads(body) if body else None})
                status, ctype, data = fake.replies.pop(0)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def json(self, data, status=200):
        self.replies.append((status, "application/json", json.dumps(data).encode()))

    def sse(self, *events):
        data = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        self.replies.append((200, "text/event-stream", data.encode()))


@pytest.fixture
def llm():
    fake = FakeLLM()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()
