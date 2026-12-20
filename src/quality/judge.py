"""Quality validation: Claude Code (`claude -p`) as a read-only judge, or a template for manual review."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from config.jsonc import write_json
from core.workspace import list_files

from .checks import extract_json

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

DEFAULT_TOOLS = "Read,Grep,Glob"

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


@dataclass
class JudgedRun:
    """What the judge needs to know about a run."""
    title: str
    mode: str
    prompt: str
    rubric: str
    expected: str | None = None
    checks: list[dict] = field(default_factory=list)
    status: str | None = None
    tools: str | None = None  # the task's judge_tools


@dataclass
class Judge:
    """Claude Code as a judge. `enabled=False` leaves every run for manual review."""
    cmd: str = "claude"
    model: str | None = None
    enabled: bool = True
    timeout_s: float = 1200

    @property
    def available(self) -> bool:
        return shutil.which(self.cmd) is not None

    def __str__(self) -> str:
        return f"claude ({self.cmd}{' ' + self.model if self.model else ''})" if self.enabled else "none"

    def review(self, run_dir: Path, run: JudgedRun, log: Callable[[str], None] = print) -> dict:
        """Score a run; falls back to a manual template when there is no verdict."""
        if not self.enabled:
            return write_manual(run_dir, run)
        prompt = build_prompt(run_dir, run)
        (run_dir / "judge_prompt.md").write_text(prompt, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in JUDGE_UNSET_ENV}
        try:
            p = subprocess.run(self._args(run), input=prompt, cwd=run_dir, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=self.timeout_s, env=env)
        except subprocess.TimeoutExpired:
            log("      judge: timeout")
            return write_manual(run_dir, run, "judge-timeout")
        except OSError as e:
            log(f"      judge: cannot start {self.cmd}: {e}")
            return write_manual(run_dir, run, "judge-unavailable")
        (run_dir / "judge_output.json").write_text(p.stdout or "", encoding="utf-8")
        verdict = parse_verdict(p.stdout)
        if verdict is None:
            log(f"      judge: no usable verdict (exit {p.returncode}) {(p.stderr or '')[-200:]}")
            return write_manual(run_dir, run, "judge-failed")
        quality = {**verdict, "status": "judged", "judge": self.cmd + (f" --model {self.model}" if self.model else "")}
        write_json(run_dir / "quality.json", quality)
        _write_verdict_md(run_dir / "quality.md", run.title, verdict)
        return quality

    def _args(self, run: JudgedRun) -> list[str]:
        tools = run.tools or DEFAULT_TOOLS
        args = [shutil.which(self.cmd) or self.cmd, "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
                "--tools", tools, "--allowedTools", tools, "--max-turns", "60"]
        return args + (["--model", self.model] if self.model else [])


def parse_verdict(stdout: str) -> dict | None:
    """The judge's verdict from `claude -p --output-format json` output."""
    try:
        outer = json.loads(stdout)
        data = outer.get("structured_output")
        if data is None and isinstance(outer.get("result"), str):
            data = extract_json(outer["result"])
    except (ValueError, AttributeError, TypeError):
        return None
    return data if isinstance(data, dict) and "score" in data else None


def write_manual(run_dir: Path, run: JudgedRun, reason: str = "manual") -> dict:
    """No score yet: leave a template to fill in by hand."""
    quality = {"score": None, "pass": None, "status": reason, "judge": None}
    write_json(run_dir / "quality.json", quality)
    md = run_dir / "quality.md"
    if not md.exists():
        md.write_text(MANUAL_TEMPLATE.format(title=run.title, rubric=run.rubric or "(no rubric)"), encoding="utf-8")
    return quality


def _write_verdict_md(path: Path, title: str, v: dict) -> None:
    md = [f"# Quality — {title}\n", f"**Score:** {v['score']}/10 · **Pass:** {v.get('pass')}\n", v.get("summary", ""),
          "\n## Strengths", *[f"- {s}" for s in v.get("strengths", [])],
          "\n## Issues", *[f"- {s}" for s in v.get("issues", [])], "\n*Judged by Claude Code.*"]
    path.write_text("\n".join(md), encoding="utf-8")


def build_prompt(run_dir: Path, run: JudgedRun) -> str:
    checks_txt = "\n".join(f"- [{'x' if c['passed'] else ' '}] {c['name']} — {c['detail']}" for c in run.checks) or "(none)"
    files = sorted(p.name for p in run_dir.iterdir())
    expected = f"Reference answer:\n<expected>\n{run.expected}\n</expected>" if run.expected else ""
    web = " Verify facts on the web where it matters." if "Web" in (run.tools or "") else ""
    return f"""You are grading one test run of a LOCAL LLM benchmark. Be strict and fair.

Test: {run.title} (mode: {run.mode})
The run folder (your current directory) contains: {', '.join(files)}.
- prompt.md: the exact task given to the model
- answer.md (bare-model tests): the model's replies; final_reply.md (agent tests): only the agent's last chat message
- chat_log.md: the full LLM conversation (large for agent runs — search it rather than reading it all)
- workspace/: files the model produced. For agent tasks this IS the deliverable (the implementation, or files such
  as workspace/answer.md the task asked for) — inspect the important source files; ignore node_modules, bin, obj, .venv
- checks.json: automatic check results

Task given to the model:
<task>
{run.prompt[:12000]}
</task>

Rubric:
<rubric>
{run.rubric or 'Judge correctness, completeness, quality and adherence to the task.'}
</rubric>
{expected}

Automatic checks (already run, status {run.status}):
{checks_txt}

{list_files(run_dir / 'workspace')}
Do not modify anything.{web}
Do NOT grade from the agent's or model's own description of its work: verify it. For implementation tasks you must open
and review the key source files yourself (entry point, core logic, tests, templates/styles, README) before scoring, and
say in the summary which files you reviewed. Then score 0-10 where 10 is excellent, 5 is mediocre/partially done,
0 is missing or wrong. "pass" means the result is acceptable for the task. Give concrete strengths and issues.
Ignore speed; grade only the result."""
