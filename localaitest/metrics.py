"""Aggregating per-request numbers into per-run and per-session metrics."""

from __future__ import annotations

import os
from pathlib import Path
from statistics import mean
from typing import Any

SKIP_DIRS = {"node_modules", ".git", "bin", "obj", "dist", ".astro", ".venv", "venv", "__pycache__",
             ".next", ".cache", "build", "target", ".idea", ".vs", "staticfiles"}
CODE_EXT = {".py", ".cs", ".csproj", ".sln", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".astro", ".html",
            ".css", ".scss", ".json", ".md", ".toml", ".yml", ".yaml", ".sh", ".ps1", ".sql", ".vue", ".svelte",
            ".java", ".go", ".rs", ".c", ".cpp", ".h", ".hpp", ".txt", ".cfg", ".ini", ".xml"}


def _vals(records: list[dict], key: str) -> list[float]:
    return [r["metrics"][key] for r in records if r["metrics"].get(key) is not None]


def _stat(values: list[float], fn) -> float | None:
    return round(fn(values), 3) if values else None


def aggregate_requests(records: list[dict], context_window: int | None) -> dict:
    llm = [r for r in records if r["kind"] != "other"]
    ok = [r for r in llm if r["status"] < 400 and not r["proxy_error"]]
    prompt_tps = _vals(ok, "prompt_tps")
    gen_tps = _vals(ok, "gen_tps")
    ttft = _vals(ok, "ttft_s")
    ctx = _vals(ok, "context_tokens")
    tool_calls: dict[str, int] = {}
    for r in ok:
        for tc in r["response"].get("tool_calls") or []:
            name = tc.get("name") or "?"
            tool_calls[name] = tool_calls.get(name, 0) + 1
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
        "read_speed_tps_max": _stat(prompt_tps, max),
        "read_speed_tps_avg": _stat(prompt_tps, mean),
        "gen_speed_tps_max": _stat(gen_tps, max),
        "gen_speed_tps_avg": _stat(gen_tps, mean),
        "ttft_s_avg": _stat(ttft, mean),
        "ttft_s_max": _stat(ttft, max),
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


def scan_workspace(ws: Path) -> dict:
    files = 0
    lines = 0
    by_ext: dict[str, int] = {}
    if ws.is_dir():
        for root, dirs, names in os.walk(ws):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for n in names:
                p = Path(root) / n
                ext = p.suffix.lower()
                if ext not in CODE_EXT:
                    continue
                files += 1
                try:
                    with p.open("rb") as f:
                        c = sum(1 for _ in f)
                except OSError:
                    c = 0
                lines += c
                by_ext[ext] = by_ext.get(ext, 0) + c
    return {"files": files, "lines": lines, "lines_by_ext": dict(sorted(by_ext.items(), key=lambda kv: -kv[1]))}


SUMMARY_COLUMNS = [
    "status", "wall_time_s", "quality_score", "checks_passed", "checks_total",
    "read_speed_tps_avg", "read_speed_tps_max", "gen_speed_tps_avg", "gen_speed_tps_max",
    "ttft_s_avg", "context_tokens_peak", "context_used_pct", "input_tokens_total", "output_tokens_total",
    "reasoning_share_pct", "llm_requests", "llm_requests_failed", "agent_turns", "tool_calls_total",
    "tool_errors", "files", "lines",
]


def session_aggregate(runs: list[dict]) -> dict:
    def col(key: str) -> list[float]:
        return [r[key] for r in runs if isinstance(r.get(key), (int, float)) and not isinstance(r.get(key), bool)]

    total_checks = sum(col("checks_total"))
    return {
        "runs": len(runs),
        "runs_ok": sum(1 for r in runs if r.get("status") == "ok"),
        "wall_time_s_total": round(sum(col("wall_time_s")), 1),
        "quality_score_avg": _stat(col("quality_score"), mean),
        "checks_pass_rate_pct": round(100 * sum(col("checks_passed")) / total_checks, 1) if total_checks else None,
        "read_speed_tps_avg": _stat(col("read_speed_tps_avg"), mean),
        "read_speed_tps_max": _stat(col("read_speed_tps_max"), max),
        "gen_speed_tps_avg": _stat(col("gen_speed_tps_avg"), mean),
        "gen_speed_tps_max": _stat(col("gen_speed_tps_max"), max),
        "ttft_s_avg": _stat(col("ttft_s_avg"), mean),
        "context_tokens_peak": _stat(col("context_tokens_peak"), max),
        "input_tokens_total": sum(col("input_tokens_total")),
        "output_tokens_total": sum(col("output_tokens_total")),
    }


def flatten_for_summary(run: dict) -> dict[str, Any]:
    return {k: run.get(k) for k in SUMMARY_COLUMNS}
