"""Session summary files: summary.json, summary.csv, summary.md."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .metrics import SUMMARY_COLUMNS, session_aggregate


def _fmt(v) -> str:
    if v is None:
        return "–"
    if isinstance(v, float):
        return f"{v:.2f}" if abs(v) < 1000 else f"{v:.0f}"
    return str(v)


def write_summary(session_dir: Path, session: dict, runs: list[dict]) -> dict:
    agg = session_aggregate(runs)
    data = {"session": session, "aggregate": agg, "runs": runs}
    (session_dir / "summary.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    cols = ["run", "test_id"] + SUMMARY_COLUMNS
    with (session_dir / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in runs:
            w.writerow([r.get(c) for c in cols])

    md = [f"# {session['label']} · {session['mode']} · {session['started']}\n",
          f"- Connection: `{session['connection']['name']}` ({session['connection']['file']})",
          f"- Model: `{session.get('model_id') or '?'}` · context window {session.get('context_window') or '?'}",
          f"- Test plan: `{session['plan']['name']}` ({session['plan']['file']})",
          f"- Judge: {session.get('judge')}",
          f"- Status: {session.get('status', 'running')}\n",
          "## Totals\n",
          "| runs | ok | wall time (s) | quality avg | checks pass % | read t/s avg / max | gen t/s avg / max | TTFT avg (s) | peak context | input tok | output tok |",
          "|---|---|---|---|---|---|---|---|---|---|---|",
          f"| {agg['runs']} | {agg['runs_ok']} | {_fmt(agg['wall_time_s_total'])} | {_fmt(agg['quality_score_avg'])} | "
          f"{_fmt(agg['checks_pass_rate_pct'])} | {_fmt(agg['read_speed_tps_avg'])} / {_fmt(agg['read_speed_tps_max'])} | "
          f"{_fmt(agg['gen_speed_tps_avg'])} / {_fmt(agg['gen_speed_tps_max'])} | {_fmt(agg['ttft_s_avg'])} | "
          f"{_fmt(agg['context_tokens_peak'])} | {_fmt(agg['input_tokens_total'])} | {_fmt(agg['output_tokens_total'])} |\n",
          "## Runs\n",
          "| run | status | time (s) | quality | checks | read t/s avg / max | gen t/s avg / max | TTFT (s) | peak ctx (%) | in / out tok | reasoning % | LLM req | turns | tool calls (err) | files / lines |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        md.append(
            f"| [{r['run']}]({r['run']}/) | {r.get('status')} | {_fmt(r.get('wall_time_s'))} | {_fmt(r.get('quality_score'))} | "
            f"{_fmt(r.get('checks_passed'))}/{_fmt(r.get('checks_total'))} | "
            f"{_fmt(r.get('read_speed_tps_avg'))} / {_fmt(r.get('read_speed_tps_max'))} | "
            f"{_fmt(r.get('gen_speed_tps_avg'))} / {_fmt(r.get('gen_speed_tps_max'))} | {_fmt(r.get('ttft_s_avg'))} | "
            f"{_fmt(r.get('context_tokens_peak'))} ({_fmt(r.get('context_used_pct'))}) | "
            f"{_fmt(r.get('input_tokens_total'))} / {_fmt(r.get('output_tokens_total'))} | {_fmt(r.get('reasoning_share_pct'))} | "
            f"{_fmt(r.get('llm_requests'))} | {_fmt(r.get('agent_turns'))} | {_fmt(r.get('tool_calls_total'))} ({_fmt(r.get('tool_errors'))}) | "
            f"{_fmt(r.get('files'))} / {_fmt(r.get('lines'))} |")
    errors = [r for r in runs if r.get("error")]
    if errors:
        md.append("\n## Errors\n")
        md += [f"- **{r['run']}**: {str(r['error'])[:500]}" for r in errors]
    md.append("\nSpeeds: *read* = prompt processing (tokens/s), *gen* = generation (tokens/s). "
              "Server-reported timings are used when the server sends them, otherwise the proxy's own clock.")
    (session_dir / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return agg
