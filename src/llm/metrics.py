"""Speed and token numbers: per LLM request, and aggregated per run."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from statistics import mean
from typing import Any

from .parsing import estimate_tokens


def stat(values: list[float], fn: Callable) -> float | None:
    return round(fn(values), 3) if values else None


def count_names(calls: Iterable[dict]) -> dict[str, int]:
    """How often each tool was called."""
    return dict(Counter(c.get("name") or "?" for c in calls))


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


def _vals(records: list[dict], key: str) -> list[float]:
    return [r["metrics"][key] for r in records if r["metrics"].get(key) is not None]


def aggregate_requests(records: list[dict], context_window: int | None) -> dict:
    llm = [r for r in records if r["kind"] != "other"]
    ok = [r for r in llm if r["status"] < 400 and not r["proxy_error"]]
    prompt_tps = _vals(ok, "prompt_tps")
    gen_tps = _vals(ok, "gen_tps")
    ttft = _vals(ok, "ttft_s")
    ctx = _vals(ok, "context_tokens")
    tool_calls = count_names(call for r in ok for call in r["response"].get("tool_calls") or [])
    out_tokens = sum(_vals(ok, "completion_tokens"))
    reasoning = sum(_vals(ok, "reasoning_tokens"))
    reasoning_chars = sum(len(r["response"].get("reasoning") or "") for r in ok)
    text_chars = sum(len(r["response"].get("text") or "") for r in ok)
    peak_ctx = max(ctx) if ctx else None
    draft = sum(_vals(ok, "draft_tokens"))
    return {
        "draft_accept_pct": round(100 * sum(_vals(ok, "draft_accepted")) / draft, 1) if draft else None,
        "llm_requests": len(llm),
        "llm_requests_failed": len(llm) - len(ok),
        "other_requests": len(records) - len(llm),
        "read_speed_tps_max": stat(prompt_tps, max),
        "read_speed_tps_avg": stat(prompt_tps, mean),
        "gen_speed_tps_max": stat(gen_tps, max),
        "gen_speed_tps_avg": stat(gen_tps, mean),
        "ttft_s_avg": stat(ttft, mean),
        "ttft_s_max": stat(ttft, max),
        "context_tokens_peak": peak_ctx,
        "context_window": context_window,
        "context_used_pct": round(100 * peak_ctx / context_window, 2) if peak_ctx and context_window else None,
        "input_tokens_total": sum(_vals(ok, "prompt_tokens")),
        "input_tokens_processed_total": sum(_vals(ok, "prompt_tokens_processed")),
        "cached_tokens_total": sum(_vals(ok, "cached_tokens")),
        "output_tokens_total": out_tokens,
        "reasoning_tokens_total": reasoning or None,
        "reasoning_share_pct": (round(100 * reasoning / out_tokens, 1) if reasoning and out_tokens
                                else round(100 * reasoning_chars / (reasoning_chars + text_chars), 1)
                                if reasoning_chars + text_chars else None),
        "llm_time_s_total": round(sum(_vals(ok, "total_s")), 2),
        "tool_calls_by_model": tool_calls,
        "tool_calls_total": sum(tool_calls.values()),
        "tokens_estimated": any(r["metrics"].get("tokens_estimated") for r in ok),
        "speed_source": sorted({r["metrics"].get("speed_source") for r in ok if r["metrics"].get("speed_source")}),
    }
