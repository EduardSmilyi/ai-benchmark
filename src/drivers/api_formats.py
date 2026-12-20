"""Request building for the two chat API formats. Responses are parsed in llm/parsing.py."""

from __future__ import annotations

import base64
import json
import mimetypes
from pathlib import Path
from typing import Any


def parse_args(arguments: str | None) -> Any | None:
    """Tool-call arguments as JSON, or None when the model wrote invalid JSON."""
    try:
        return json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return None


def _image(path: Path) -> tuple[str, str]:
    """(MIME type, base64 data)."""
    return mimetypes.guess_type(path.name)[0] or "image/png", base64.b64encode(path.read_bytes()).decode()


class OpenAIFormat:
    name = "openai"
    endpoint = "/chat/completions"

    @staticmethod
    def auth_headers(key: str | None) -> dict:
        return {"Authorization": f"Bearer {key}"} if key else {}

    @staticmethod
    def body(model: str, system: str | None, messages: list[dict], tools: list[dict], stream: bool, params: dict) -> dict:
        if system:
            messages = [{"role": "system", "content": system}, *messages]
        body = {"model": model, "messages": messages, "stream": stream, **params}
        if stream:
            body["stream_options"] = {"include_usage": True}
        if tools:
            body["tools"] = [t if "function" in t else {"type": "function", "function": t} for t in tools]
        return body

    @staticmethod
    def user_message(text: str, images: list[Path]) -> dict:
        if not images:
            return {"role": "user", "content": text}
        blocks = [{"type": "image_url", "image_url": {"url": "data:{};base64,{}".format(*_image(i))}} for i in images]
        return {"role": "user", "content": [*blocks, {"type": "text", "text": text}]}

    @staticmethod
    def assistant_message(text: str, calls: list[dict]) -> dict:
        msg: dict = {"role": "assistant", "content": text or None}
        if calls:
            msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                  "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for c in calls]
        return msg

    @staticmethod
    def tool_messages(calls: list[dict], outputs: list[str]) -> list[dict]:
        return [{"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": out}
                for c, out in zip(calls, outputs)]


class AnthropicFormat:
    name = "anthropic"
    endpoint = "/messages"

    @staticmethod
    def auth_headers(key: str | None) -> dict:
        headers = {"anthropic-version": "2023-06-01"}
        if key:
            headers |= {"x-api-key": key, "Authorization": f"Bearer {key}"}
        return headers

    @staticmethod
    def body(model: str, system: str | None, messages: list[dict], tools: list[dict], stream: bool, params: dict) -> dict:
        body = {"model": model, "messages": messages, "stream": stream, "max_tokens": 8192, **params}
        if system:
            body["system"] = system
        if tools:
            functions = [t.get("function", t) for t in tools]
            body["tools"] = [{"name": f["name"], "description": f.get("description", ""),
                              "input_schema": f.get("parameters") or f.get("input_schema") or {"type": "object"}}
                             for f in functions]
        return body

    @staticmethod
    def user_message(text: str, images: list[Path]) -> dict:
        if not images:
            return {"role": "user", "content": text}
        blocks = []
        for image in images:
            mime, data = _image(image)
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
        return {"role": "user", "content": [*blocks, {"type": "text", "text": text}]}

    @staticmethod
    def assistant_message(text: str, calls: list[dict]) -> dict:
        content: list[dict] = [{"type": "text", "text": text}] if text or not calls else []
        content += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": parse_args(c["arguments"]) or {}}
                    for c in calls]
        return {"role": "assistant", "content": content}

    @staticmethod
    def tool_messages(calls: list[dict], outputs: list[str]) -> list[dict]:
        return [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": c["id"], "content": out}
                                             for c, out in zip(calls, outputs)]}]


FORMATS = {f.name: f for f in (OpenAIFormat, AnthropicFormat)}
