"""Readable chat_log.md from the proxied LLM requests and responses."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

MAX_BLOCK = 20000  # characters per message block in the readable log (full data is in conversation.jsonl)


def _clip(text: str) -> str:
    if len(text) <= MAX_BLOCK:
        return text
    return text[:MAX_BLOCK] + f"\n\n… [{len(text) - MAX_BLOCK} more characters, see conversation.jsonl]"


def _fence(text: str, lang: str = "") -> str:
    fence = "````" if "```" in text else "```"
    return f"{fence}{lang}\n{text}\n{fence}"


def _content_to_md(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for blk in content if isinstance(content, list) else [content]:
        if not isinstance(blk, dict):
            parts.append(str(blk))
            continue
        t = blk.get("type")
        if t in ("text", "input_text", "output_text"):
            parts.append(blk.get("text", ""))
        elif t == "thinking":
            parts.append("> *thinking:* " + blk.get("thinking", "").replace("\n", "\n> "))
        elif t in ("image", "image_url", "input_image"):
            parts.append("*[image]*")
        elif t == "tool_use":
            parts.append(f"**tool call `{blk.get('name')}`**\n" +
                         _fence(json.dumps(blk.get("input"), ensure_ascii=False, indent=2), "json"))
        elif t == "tool_result":
            inner = blk.get("content")
            inner_md = _content_to_md(inner) if not isinstance(inner, str) else inner
            flag = " (error)" if blk.get("is_error") else ""
            parts.append(f"**tool result{flag}**\n" + _fence(_clip(inner_md)))
        else:
            parts.append(_fence(json.dumps(blk, ensure_ascii=False)[:2000], "json"))
    return "\n\n".join(p for p in parts if p)


def _messages(req: dict) -> tuple[str | None, list[dict]]:
    """(system prompt, messages) of an OpenAI- or Anthropic-style request."""
    msgs = list(req.get("messages") or [])
    system = req.get("system")
    if isinstance(system, list):
        system = "\n\n".join(b.get("text", "") for b in system if isinstance(b, dict))
    if msgs and msgs[0].get("role") in ("system", "developer"):
        system = _content_to_md(msgs[0].get("content"))
        msgs = msgs[1:]
    if not msgs and req.get("input"):
        inp = req["input"]
        msgs = inp if isinstance(inp, list) else [{"role": "user", "content": inp}]
    return system, msgs


def _msg_md(m: dict) -> str:
    role = m.get("role", "?")
    body = _content_to_md(m.get("content"))
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function") or {}
        body += f"\n\n**tool call `{fn.get('name')}`**\n" + _fence(str(fn.get("arguments", "")), "json")
    if role == "tool":
        role = f"tool result ({m.get('name') or m.get('tool_call_id', '')})"
        body = _fence(_clip(body))
    return f"#### {role}\n\n{_clip(body)}\n"


def render(records: list[dict], title: str) -> str:
    out = [f"# Chat log — {title}\n",
           "Readable view of every LLM request made during this run. New messages are shown per request; "
           "the complete raw data is in `conversation.jsonl`.\n"]
    threads: dict[str, list[str]] = {}
    systems_shown: set[str] = set()
    for rec in records:
        if rec["kind"] == "other":
            continue
        req = rec["request"] if isinstance(rec["request"], dict) else {}
        system, msgs = _messages(req)
        sys_key = hashlib.sha1((system or "").encode("utf-8", "replace")).hexdigest()[:10]
        serial = [json.dumps(m, sort_keys=True, ensure_ascii=False) for m in msgs]
        prev = threads.get(sys_key, [])
        if prev and serial[:len(prev)] == prev:
            new = msgs[len(prev):]
            note = ""
        else:
            new = msgs
            note = " — new thread" if not prev else " — context changed (compaction or new thread)"
        threads[sys_key] = serial
        m = rec.get("metrics", {})
        when = datetime.fromtimestamp(rec["started_at"]).strftime("%H:%M:%S")
        out.append(f"\n---\n\n## Request {rec['seq']} · {when} · {req.get('model', '')}{note}\n")
        out.append(f"*prompt {m.get('prompt_tokens')} tok (cached {m.get('cached_tokens')}), "
                   f"output {m.get('completion_tokens')} tok, read {m.get('prompt_tps')} t/s, "
                   f"gen {m.get('gen_tps')} t/s, ttft {m.get('ttft_s')} s, total {m.get('total_s')} s, "
                   f"status {rec['status']}*\n")
        if system and sys_key not in systems_shown:
            systems_shown.add(sys_key)
            out.append("<details><summary>system prompt</summary>\n\n" + _fence(_clip(system)) + "\n\n</details>\n")
        if req.get("tools"):
            names = [(t.get("function") or t).get("name") for t in req["tools"]]
            out.append(f"*tools offered: {', '.join(str(n) for n in names)}*\n")
        for msg in new:
            out.append(_msg_md(msg))
        resp = rec["response"]
        out.append("#### assistant (response)\n")
        if resp.get("reasoning"):
            out.append("<details><summary>reasoning</summary>\n\n" + _fence(_clip(resp["reasoning"])) + "\n\n</details>\n")
        if resp.get("text"):
            out.append(_clip(resp["text"]) + "\n")
        for tc in resp.get("tool_calls") or []:
            out.append(f"**tool call `{tc.get('name')}`**\n" + _fence(_clip(tc.get("arguments", "")), "json") + "\n")
        if resp.get("error"):
            out.append("**error:**\n" + _fence(_clip(json.dumps(resp["error"], ensure_ascii=False)
                                                       if not isinstance(resp["error"], str) else resp["error"])) + "\n")
    return "\n".join(out)
