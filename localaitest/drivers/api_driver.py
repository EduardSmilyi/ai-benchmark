"""mcp mode: talk to the bare model over its HTTP API (OpenAI or Anthropic format)."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from ..config import Connection
from ..llmparse import ResponseAccumulator, sse_data
from ..testcase import TestCase, render
from . import DriverResult, RunContext

MAX_TOOL_ROUNDS = 8
EXT_BY_LANG = {"python": ".py", "py": ".py", "csharp": ".cs", "cs": ".cs", "c#": ".cs", "javascript": ".js",
               "js": ".js", "typescript": ".ts", "ts": ".ts", "json": ".json", "html": ".html", "css": ".css",
               "bash": ".sh", "sh": ".sh", "powershell": ".ps1", "sql": ".sql", "rust": ".rs", "go": ".go",
               "java": ".java", "cpp": ".cpp", "c": ".c", "yaml": ".yaml"}


def client_base_url(conn: Connection, proxy_url: str | None) -> str:
    base = conn.api["base_url"].rstrip("/")
    if not proxy_url:
        return base
    return proxy_url.rstrip("/") + urlsplit(base).path.rstrip("/")


def upstream_origin(base_url: str) -> str:
    u = urlsplit(base_url)
    return f"{u.scheme}://{u.netloc}"


def save_code_blocks(text: str, workspace: Path, prefix: str) -> list[str]:
    saved = []
    for i, m in enumerate(re.finditer(r"```([\w#+.-]*)[^\n]*\n(.*?)```", text, re.S), 1):
        lang = m.group(1).lower()
        ext = EXT_BY_LANG.get(lang, ".txt")
        name = f"{prefix}_block{i}{ext}"
        (workspace / name).write_text(m.group(2), encoding="utf-8")
        saved.append(name)
    return saved


class ApiDriver:
    def __init__(self, conn: Connection):
        self.conn = conn
        self.fmt = conn.api["format"]

    # ------------------------------------------------------------------ http
    def _post(self, url: str, body: dict, timeout: float) -> dict:
        key = self.conn.api_key
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json"}
        if self.fmt == "anthropic":
            headers["anthropic-version"] = "2023-06-01"
            if key:
                headers["x-api-key"] = key
                headers["Authorization"] = f"Bearer {key}"
        elif key:
            headers["Authorization"] = f"Bearer {key}"
        headers.update(self.conn.api.get("headers") or {})
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        acc = ResponseAccumulator("anthropic" if self.fmt == "anthropic" else "openai")
        try:
            with urllib.request.urlopen(req, timeout=max(5.0, timeout)) as resp:
                if "text/event-stream" in resp.headers.get("Content-Type", ""):
                    for line in resp:
                        obj = sse_data(line)
                        if obj is not None:
                            acc.feed_event(obj)
                else:
                    acc.feed_body(json.loads(resp.read() or b"{}"))
        except urllib.error.HTTPError as e:
            detail = e.read()[:4000].decode("utf-8", "replace")
            raise RuntimeError(f"HTTP {e.code}: {detail}") from e
        return acc.result()

    # ------------------------------------------------------------------ message building
    def _user_message(self, text: str, images: list[Path]) -> dict:
        if not images:
            return {"role": "user", "content": text}
        blocks: list[dict] = []
        for img in images:
            mime = mimetypes.guess_type(img.name)[0] or "image/png"
            data = base64.b64encode(img.read_bytes()).decode()
            if self.fmt == "anthropic":
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
            else:
                blocks.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}})
        blocks.append({"type": "text", "text": text})
        return {"role": "user", "content": blocks}

    def _tools(self, tc: TestCase) -> list[dict] | None:
        if not tc.tools:
            return None
        if self.fmt == "openai":
            return [t if "function" in t else {"type": "function", "function": t} for t in tc.tools]
        out = []
        for t in tc.tools:
            fn = t.get("function", t)
            out.append({"name": fn["name"], "description": fn.get("description", ""),
                        "input_schema": fn.get("parameters") or fn.get("input_schema") or {"type": "object"}})
        return out

    @staticmethod
    def _tool_output(tc: TestCase, name: str, args: str) -> str:
        res = tc.tool_results.get(name)
        if res is None:
            return json.dumps({"error": f"unknown tool {name}"})
        if isinstance(res, dict) and "by_args" in res:  # {"by_args": [{"match": {...}, "result": ...}], "default": ...}
            try:
                parsed = json.loads(args or "{}")
            except json.JSONDecodeError:
                parsed = {}
            for opt in res["by_args"]:
                if all(str(parsed.get(k, "")).lower() == str(v).lower() for k, v in opt.get("match", {}).items()):
                    return json.dumps(opt["result"], ensure_ascii=False)
            return json.dumps(res.get("default", {"error": "no data"}), ensure_ascii=False)
        return res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)

    # ------------------------------------------------------------------ run
    def run(self, tc: TestCase, ctx: RunContext) -> DriverResult:
        result = DriverResult()
        base = client_base_url(self.conn, ctx.proxy_url)
        url = base + ("/messages" if self.fmt == "anthropic" else "/chat/completions")
        params = {**self.conn.api.get("params", {}), **tc.params, **ctx.params}
        stream = params.pop("stream", True)
        deadline = time.monotonic() + ctx.timeout_s
        tools = self._tools(tc)
        system = render(tc.system, tc) if tc.system else None
        messages: list[dict] = []
        if system and self.fmt == "openai":
            messages.append({"role": "system", "content": system})
        user_turns = [render(tc.prompt, tc)] + [render(t, tc) for t in tc.turns]
        transcript = []
        try:
            for turn_no, user_text in enumerate(user_turns, 1):
                messages.append(self._user_message(user_text, tc.images if turn_no == 1 else []))
                transcript.append(f"## User (turn {turn_no})\n\n{user_text}\n")
                for _round in range(MAX_TOOL_ROUNDS + 1):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        result.status = "timeout"
                        raise TimeoutError("test timeout reached")
                    body = {"model": self.conn.api["model"], "messages": messages, "stream": stream, **params}
                    if self.fmt == "openai" and stream:
                        body["stream_options"] = {"include_usage": True}
                    if self.fmt == "anthropic":
                        body.setdefault("max_tokens", 8192)
                        if system:
                            body["system"] = system
                    if tools:
                        body["tools"] = tools
                    resp = self._post(url, body, remaining)
                    if resp.get("error"):
                        raise RuntimeError(f"model error: {resp['error']}")
                    calls = resp["tool_calls"] if tools else []
                    if self.fmt == "openai":
                        am: dict = {"role": "assistant", "content": resp["text"] or None}
                        if calls:
                            am["tool_calls"] = [{"id": c.get("id") or f"call_{i}", "type": "function",
                                                 "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                                for i, c in enumerate(calls)]
                        messages.append(am)
                    else:
                        content: list[dict] = []
                        if resp["text"]:
                            content.append({"type": "text", "text": resp["text"]})
                        for i, c in enumerate(calls):
                            try:
                                inp = json.loads(c["arguments"] or "{}")
                            except json.JSONDecodeError:
                                inp = {}
                            content.append({"type": "tool_use", "id": c.get("id") or f"toolu_{i}", "name": c["name"], "input": inp})
                        messages.append({"role": "assistant", "content": content or [{"type": "text", "text": ""}]})
                    if resp["reasoning"]:
                        transcript.append(f"<details><summary>reasoning</summary>\n\n{resp['reasoning']}\n\n</details>\n")
                    if resp["text"]:
                        transcript.append(f"## Assistant (turn {turn_no})\n\n{resp['text']}\n")
                    if not calls:
                        result.answers.append(resp["text"])
                        break
                    tool_msgs = []
                    for i, c in enumerate(calls):
                        out = self._tool_output(tc, c["name"], c["arguments"])
                        try:
                            parsed_args = json.loads(c["arguments"] or "{}")
                        except json.JSONDecodeError:
                            parsed_args = c["arguments"]
                            result.tool_errors += 1
                        result.tool_calls.append({"name": c["name"], "input": parsed_args, "turn": turn_no})
                        transcript.append(f"**tool call `{c['name']}`** `{c['arguments']}` → `{out[:500]}`\n")
                        if self.fmt == "openai":
                            tool_msgs.append({"role": "tool", "tool_call_id": messages[-1]["tool_calls"][i]["id"],
                                              "name": c["name"], "content": out})
                        else:
                            tool_msgs.append({"type": "tool_result", "tool_use_id": messages[-1]["content"][-len(calls) + i]["id"],
                                              "content": out})
                    if self.fmt == "openai":
                        messages.extend(tool_msgs)
                    else:
                        messages.append({"role": "user", "content": tool_msgs})
                else:
                    result.answers.append("")
                    result.error = "too many tool rounds"
            result.agent_turns = len(user_turns)
        except TimeoutError as e:
            result.status, result.error = "timeout", str(e)
        except Exception as e:  # noqa: BLE001 - a failed test must not stop the session
            result.status, result.error = "error", f"{type(e).__name__}: {e}"
        result.answer = result.answers[-1] if result.answers else ""
        (ctx.run_dir / "answer.md").write_text("\n".join(transcript), encoding="utf-8")
        saved = []
        for i, a in enumerate(result.answers, 1):
            saved += save_code_blocks(a, ctx.workspace, f"turn{i}")
        result.extra["code_blocks_saved"] = saved
        return result
