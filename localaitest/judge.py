"""Quality validation: Claude Code (`claude -p`) as a read-only judge, or a template for manual review."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "number", "minimum": 0, "maximum": 10},
        "pass": {"type": "boolean"},
        "summary": {"type": "string"},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "issues": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["score", "pass", "summary", "strengths", "issues"],
    "additionalProperties": False,
}

# Variables that would send the judge to the local model or break a nested Claude Code run.
JUDGE_UNSET_ENV = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_MODEL", "ANTHROPIC_SMALL_FAST_MODEL",
                   "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                   "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT")

MANUAL_TEMPLATE = """# Manual quality review — {title}

Score (0-10):
Pass (yes/no):

## Strengths
-

## Issues
-

## Rubric
{rubric}
"""


def write_manual(run_dir: Path, title: str, rubric: str, reason: str = "manual") -> dict:
    q = {"score": None, "pass": None, "status": reason, "judge": None}
    (run_dir / "quality.json").write_text(json.dumps(q, indent=2), encoding="utf-8")
    md = run_dir / "quality.md"
    if not md.exists():
        md.write_text(MANUAL_TEMPLATE.format(title=title, rubric=rubric or "(no rubric)"), encoding="utf-8")
    return q


def _workspace_listing(ws: Path, mode: str, limit: int = 250) -> str:
    """File list of the workspace (dependency/build folders skipped) for the judge prompt."""
    from .metrics import SKIP_DIRS
    if not ws.is_dir():
        return "workspace/ is empty."
    files = []
    for p in sorted(ws.rglob("*")):
        rel = p.relative_to(ws)
        if p.is_file() and not any(part in SKIP_DIRS for part in rel.parts[:-1]) and rel.name not in ("db.sqlite3",):
            files.append(f"  workspace/{rel.as_posix()} ({p.stat().st_size} B)")
    if not files:
        return "workspace/ contains no files."
    more = f"\n  … and {len(files) - limit} more" if len(files) > limit else ""
    return "Files in workspace/ (dependency and build folders omitted):\n" + "\n".join(files[:limit]) + more


def claude_available(cmd: str = "claude") -> bool:
    return shutil.which(cmd) is not None


def judge_run(run_dir: Path, meta: dict, *, cmd: str = "claude", model: str | None = None,
              timeout_s: float = 1200, log=print) -> dict:
    """meta: title, prompt, rubric, expected, mode, checks, metrics (all from the run)."""
    checks_txt = "\n".join(f"- [{'x' if c['passed'] else ' '}] {c['name']} — {c['detail']}" for c in meta.get("checks", [])) or "(none)"
    files = sorted(p.name for p in run_dir.iterdir())
    prompt = f"""You are grading one test run of a LOCAL LLM benchmark. Be strict and fair.

Test: {meta['title']} (mode: {meta['mode']})
The run folder (your current directory) contains: {', '.join(files)}.
- prompt.md: the exact task given to the model
- answer.md (bare-model tests): the model's replies; final_reply.md (agent tests): only the agent's last chat message
- chat_log.md: the full LLM conversation (large for agent runs — search it rather than reading it all)
- workspace/: files the model produced. For agent tasks this IS the deliverable (the implementation, or files such
  as workspace/answer.md the task asked for) — inspect the important source files; ignore node_modules, bin, obj, .venv
- checks.json: automatic check results

Task given to the model:
<task>
{meta['prompt'][:12000]}
</task>

Rubric:
<rubric>
{meta.get('rubric') or 'Judge correctness, completeness, quality and adherence to the task.'}
</rubric>
{"Reference answer:" + chr(10) + "<expected>" + chr(10) + meta['expected'] + chr(10) + "</expected>" if meta.get('expected') else ''}

Automatic checks (already run, status {meta.get('status')}):
{checks_txt}

{_workspace_listing(run_dir / 'workspace', meta['mode'])}
Do not modify anything.{' Verify facts on the web where it matters.' if 'Web' in (meta.get('judge_tools') or '') else ''}
Do NOT grade from the agent's or model's own description of its work: verify it. For implementation tasks you must open
and review the key source files yourself (entry point, core logic, tests, templates/styles, README) before scoring, and
say in the summary which files you reviewed. Then score 0-10 where 10 is excellent, 5 is mediocre/partially done,
0 is missing or wrong. "pass" means the result is acceptable for the task. Give concrete strengths and issues.
Ignore speed; grade only the result."""
    tools = meta.get("judge_tools") or "Read,Grep,Glob"
    args = [shutil.which(cmd) or cmd, "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
            "--tools", tools, "--allowedTools", tools, "--max-turns", "60"]
    if model:
        args += ["--model", model]
    env = {k: v for k, v in os.environ.items() if k not in JUDGE_UNSET_ENV}
    (run_dir / "judge_prompt.md").write_text(prompt, encoding="utf-8")
    try:
        p = subprocess.run(args, input=prompt, cwd=run_dir, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout_s, env=env)
    except subprocess.TimeoutExpired:
        log("      judge: timeout")
        return write_manual(run_dir, meta["title"], meta.get("rubric", ""), "judge-timeout")
    except OSError as e:
        log(f"      judge: cannot start {cmd}: {e}")
        return write_manual(run_dir, meta["title"], meta.get("rubric", ""), "judge-unavailable")
    (run_dir / "judge_output.json").write_text(p.stdout or "", encoding="utf-8")
    data = None
    try:
        outer = json.loads(p.stdout)
        data = outer.get("structured_output")
        if data is None and isinstance(outer.get("result"), str):
            from .checks import extract_json
            data = extract_json(outer["result"])
    except (json.JSONDecodeError, ValueError, AttributeError):
        pass
    if not isinstance(data, dict) or "score" not in data:
        log(f"      judge: no usable verdict (exit {p.returncode}) {(p.stderr or '')[-200:]}")
        return write_manual(run_dir, meta["title"], meta.get("rubric", ""), "judge-failed")
    q = {**data, "status": "judged", "judge": f"{cmd}{' --model ' + model if model else ''}"}
    (run_dir / "quality.json").write_text(json.dumps(q, indent=2, ensure_ascii=False), encoding="utf-8")
    md = [f"# Quality — {meta['title']}\n", f"**Score:** {data['score']}/10 · **Pass:** {data['pass']}\n",
          data.get("summary", ""), "\n## Strengths", *[f"- {s}" for s in data.get("strengths", [])],
          "\n## Issues", *[f"- {s}" for s in data.get("issues", [])], "\n*Judged by Claude Code.*"]
    (run_dir / "quality.md").write_text("\n".join(md), encoding="utf-8")
    return q
