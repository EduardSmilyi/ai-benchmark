"""Parsing of OpenAI-style and Anthropic-style LLM responses (streamed SSE or plain JSON)."""

from __future__ import annotations

import json
from typing import Any


def api_kind(path: str) -> str:
    p = path.split("?", 1)[0].rstrip("/")
    if p.endswith("/messages/count_tokens"):
        return "other"
    if p.endswith("/messages"):
        return "anthropic"
    if p.endswith("/chat/completions"):
        return "openai"
    if p.endswith("/responses"):
        return "responses"
    if p.endswith("/completions"):
        return "openai-text"
    return "other"


def sse_data(line: bytes | str) -> Any | None:
    """JSON payload of one SSE 'data:' line, or None."""
    if isinstance(line, bytes):
        line = line.decode("utf-8", "replace")
    line = line.strip()
    if not line.startswith("data:"):
        return None
    payload = line[5:].strip()
    if not payload or payload == "[DONE]":
        return None
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return None


def is_token_event(obj: Any) -> bool:
    """True when a stream event carries generated output (text, reasoning or tool input)."""
    if not isinstance(obj, dict):
        return False
    t = obj.get("type")
    if t == "content_block_delta":
        return True
    if t and t.startswith("response.") and t.endswith(".delta"):
        return True
    for ch in obj.get("choices") or []:
        d = ch.get("delta") or {}
        if d.get("content") or d.get("reasoning_content") or d.get("reasoning") or d.get("tool_calls"):
            return True
        if ch.get("text"):
            return True
    return False


class ResponseAccumulator:
    """Builds text / reasoning / tool calls / usage from stream events or a whole JSON body."""

    def __init__(self, kind: str):
        self.kind = kind
        self.text: list[str] = []
        self.reasoning: list[str] = []
        self.tool_calls: dict[Any, dict] = {}
        self.usage: dict[str, Any] = {}
        self.timings: dict[str, Any] | None = None
        self.stop_reason: str | None = None
        self.model: str | None = None
        self.error: Any = None
        self._blocks: dict[int, dict] = {}

    # ---- streaming
    def feed_event(self, obj: Any) -> None:
        if not isinstance(obj, dict):
            return
        if obj.get("error"):
            self.error = obj["error"]
        if obj.get("timings"):
            self.timings = obj["timings"]
        if self.kind == "anthropic":
            self._feed_anthropic(obj)
        elif self.kind == "responses":
            self._feed_responses(obj)
        else:
            self._feed_openai(obj)

    def _feed_openai(self, obj: dict) -> None:
        self.model = obj.get("model") or self.model
        if obj.get("usage"):
            self.usage.update(obj["usage"])
        for ch in obj.get("choices") or []:
            d = ch.get("delta") or ch.get("message") or {}
            if ch.get("text"):
                self.text.append(ch["text"])
            if d.get("content"):
                c = d["content"]
                self.text.append(c if isinstance(c, str) else json.dumps(c))
            r = d.get("reasoning_content") or d.get("reasoning")
            if r:
                self.reasoning.append(r if isinstance(r, str) else json.dumps(r))
            for i, tc in enumerate(d.get("tool_calls") or []):
                idx = tc.get("index", i)
                slot = self.tool_calls.setdefault(idx, {"id": None, "name": "", "arguments": ""})
                slot["id"] = tc.get("id") or slot["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    a = fn["arguments"]
                    slot["arguments"] += a if isinstance(a, str) else json.dumps(a)
            if ch.get("finish_reason"):
                self.stop_reason = ch["finish_reason"]

    def _feed_anthropic(self, obj: dict) -> None:
        t = obj.get("type")
        if t == "message_start":
            msg = obj.get("message") or {}
            self.model = msg.get("model") or self.model
            self.usage.update(msg.get("usage") or {})
        elif t == "content_block_start":
            blk = obj.get("content_block") or {}
            self._blocks[obj.get("index", 0)] = blk
            if blk.get("type") == "tool_use":
                self.tool_calls[obj.get("index", 0)] = {"id": blk.get("id"), "name": blk.get("name", ""), "arguments": ""}
            elif blk.get("type") == "text" and blk.get("text"):
                self.text.append(blk["text"])
        elif t == "content_block_delta":
            d = obj.get("delta") or {}
            dt = d.get("type")
            if dt == "text_delta":
                self.text.append(d.get("text", ""))
            elif dt == "thinking_delta":
                self.reasoning.append(d.get("thinking", ""))
            elif dt == "input_json_delta":
                slot = self.tool_calls.setdefault(obj.get("index", 0), {"id": None, "name": "", "arguments": ""})
                slot["arguments"] += d.get("partial_json", "")
        elif t == "message_delta":
            self.usage.update(obj.get("usage") or {})
            self.stop_reason = (obj.get("delta") or {}).get("stop_reason") or self.stop_reason

    def _feed_responses(self, obj: dict) -> None:
        t = obj.get("type", "")
        if t == "response.output_text.delta":
            self.text.append(obj.get("delta", ""))
        elif t.startswith("response.reasoning") and t.endswith(".delta"):
            self.reasoning.append(obj.get("delta", ""))
        elif t == "response.completed":
            resp = obj.get("response") or {}
            self.usage.update(resp.get("usage") or {})
            self.model = resp.get("model") or self.model

    # ---- whole body
    def feed_body(self, body: Any) -> None:
        if not isinstance(body, dict):
            return
        if body.get("error"):
            self.error = body["error"]
        if body.get("timings"):
            self.timings = body["timings"]
        self.model = body.get("model") or self.model
        self.usage.update(body.get("usage") or {})
        if self.kind == "anthropic":
            for i, blk in enumerate(body.get("content") or []):
                bt = blk.get("type")
                if bt == "text":
                    self.text.append(blk.get("text", ""))
                elif bt == "thinking":
                    self.reasoning.append(blk.get("thinking", ""))
                elif bt == "tool_use":
                    self.tool_calls[i] = {"id": blk.get("id"), "name": blk.get("name"),
                                          "arguments": json.dumps(blk.get("input", {}), ensure_ascii=False)}
            self.stop_reason = body.get("stop_reason")
        elif self.kind == "responses":
            for item in body.get("output") or []:
                for c in item.get("content") or []:
                    if c.get("type") in ("output_text", "text"):
                        self.text.append(c.get("text", ""))
        else:
            for ch in body.get("choices") or []:
                msg = ch.get("message") or {}
                if ch.get("text"):
                    self.text.append(ch["text"])
                if msg.get("content"):
                    self.text.append(msg["content"] if isinstance(msg["content"], str) else json.dumps(msg["content"]))
                r = msg.get("reasoning_content") or msg.get("reasoning")
                if r:
                    self.reasoning.append(r if isinstance(r, str) else json.dumps(r))
                for i, tc in enumerate(msg.get("tool_calls") or []):
                    fn = tc.get("function") or {}
                    args = fn.get("arguments", "")
                    self.tool_calls[i] = {"id": tc.get("id"), "name": fn.get("name", ""),
                                          "arguments": args if isinstance(args, str) else json.dumps(args)}
                self.stop_reason = ch.get("finish_reason") or self.stop_reason

    # ---- results
    def result(self) -> dict:
        return {
            "model": self.model,
            "text": "".join(self.text),
            "reasoning": "".join(self.reasoning),
            "tool_calls": [self.tool_calls[k] for k in sorted(self.tool_calls, key=str)],
            "usage": normalize_usage(self.usage, self.kind),
            "usage_raw": self.usage,
            "timings": self.timings,
            "stop_reason": self.stop_reason,
            "error": self.error,
        }


def normalize_usage(u: dict, kind: str) -> dict:
    """{prompt_tokens, completion_tokens, cached_tokens, reasoning_tokens} (None when unknown)."""
    if not u:
        return {"prompt_tokens": None, "completion_tokens": None, "cached_tokens": None, "reasoning_tokens": None}
    if "input_tokens" in u and "prompt_tokens" not in u:
        cache_read = u.get("cache_read_input_tokens") or 0
        cache_create = u.get("cache_creation_input_tokens") or 0
        details = u.get("input_tokens_details") or {}
        cached = cache_read or details.get("cached_tokens") or 0
        prompt = (u.get("input_tokens") or 0) + (cache_read + cache_create if kind == "anthropic" else 0)
        out_details = u.get("output_tokens_details") or {}
        return {
            "prompt_tokens": prompt,
            "completion_tokens": u.get("output_tokens"),
            "cached_tokens": cached or None,
            "reasoning_tokens": out_details.get("reasoning_tokens"),
        }
    pd = u.get("prompt_tokens_details") or {}
    cd = u.get("completion_tokens_details") or {}
    return {
        "prompt_tokens": u.get("prompt_tokens"),
        "completion_tokens": u.get("completion_tokens"),
        "cached_tokens": pd.get("cached_tokens") or u.get("cached_tokens"),
        "reasoning_tokens": cd.get("reasoning_tokens"),
    }


def estimate_tokens(text: str) -> int:
    return max(0, round(len(text) / 4))
