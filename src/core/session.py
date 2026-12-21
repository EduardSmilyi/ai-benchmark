"""Running a plan against a connection: one results folder per session, one subfolder per run."""

from __future__ import annotations

import json
import platform
import re
import time
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from config.connection import Connection
from config.jsonc import write_json
from config.plan import Plan
from config.task import Task, render
from config.values import ConfigError
from drivers import create_driver
from llm.metrics import aggregate_requests, count_names
from llm.proxy import MeteringProxy
from llm.recorder import Recorder
from quality.checks import run_checks
from quality.judge import Judge, JudgedRun
from reporting import chatlog
from reporting.summary import write_summary

from . import generators
from .models import DriverResult, RunContext
from .workspace import scan_workspace

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def log(msg: str) -> None:
    print(msg, flush=True)


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-") or "run"


def planned_runs(tasks: list[Task]) -> Iterator[tuple[str, Task]]:
    """(run folder name, task) in order, with repeats as _r1, _r2 …"""
    n = 0
    for task in tasks:
        for rep in range(1, task.repeat + 1):
            n += 1
            yield f"{n:02d}_{safe_name(task.id)}" + (f"_r{rep}" if task.repeat > 1 else ""), task


def model_info(conn: Connection) -> dict:
    """Model id and context window from /v1/models; empty when the server does not tell."""
    if not conn.models_url:
        return {}
    try:
        key = conn.api_key
    except ConfigError:
        key = None
    try:
        req = urllib.request.Request(conn.models_url, headers={"Authorization": f"Bearer {key}"} if key else {})
        with urllib.request.urlopen(req, timeout=10) as r:
            models = (json.loads(r.read() or b"null") or {}).get("data") or []
    except Exception:  # noqa: BLE001 - only informative
        return {}
    if not models:
        return {}
    chosen = next((m for m in models if m.get("id") == conn.settings.get("model")), models[0])
    ctx = chosen.get("max_context_length") or chosen.get("context_length") or (chosen.get("limit") or {}).get("context")
    return {"model_id": chosen.get("id"), "context_window": ctx, "model_raw": chosen}


@dataclass
class Session:
    conn: Connection
    plan: Plan
    tasks: list[Task]
    label: str
    out_dir: Path
    judge: Judge
    cli_args: dict = field(default_factory=dict)
    params: dict = field(default_factory=dict)  # request parameters from the command line
    save_raw: bool = False

    def __post_init__(self) -> None:
        self.label = safe_name(self.label)
        self.started = datetime.now()
        self.dir = self.out_dir / f"{self.conn.mode}_{self.started:%Y-%m-%d_%H-%M-%S}_{self.label}"
        self.recorder = Recorder(save_raw=self.save_raw)
        self.proxy: MeteringProxy | None = None
        self.model: dict = {}
        self.runs: list[dict] = []

    # ------------------------------------------------------------------ session
    def run(self) -> int:
        self._check_health()
        self.model = model_info(self.conn)
        if self.conn.context_window:
            self.model["context_window"] = self.conn.context_window
        self.dir.mkdir(parents=True, exist_ok=False)
        log(f"Session folder: {self.dir}")
        log(f"Model: {self.model.get('model_id', '?')}  context: {self.model.get('context_window', '?')}")
        if self.conn.proxy:
            self.proxy = MeteringProxy(self.conn.upstream_url, self.recorder).start()
            log(f"Metering proxy: {self.proxy.url} -> {self.conn.upstream_url}")
        self._write_session("running")
        driver = create_driver(self.conn)
        status = "completed"
        try:
            for name, task in planned_runs(self.tasks):
                self.runs.append(self._run_one(driver, task, name))
                self._write_session("running")
        except KeyboardInterrupt:
            status = "interrupted"
            log("\nInterrupted — partial results are kept.")
        finally:
            if self.proxy:
                self.proxy.stop()
            self._write_session(status)
        log(f"\nSummary: {self.dir / 'summary.md'}")
        return 130 if status == "interrupted" else 0

    def _check_health(self) -> None:
        url = self.conn.health_url
        if not url:
            return
        try:
            urllib.request.urlopen(url, timeout=15).close()
        except Exception as e:  # noqa: BLE001
            raise ConfigError(f"Health check failed for {url}: {e}. Is the LLM server running?") from e

    def _write_session(self, status: str) -> None:
        info = {
            "label": self.label,
            "mode": self.conn.mode,
            "started": self.started.strftime(TIME_FORMAT),
            "status": status,
            "connection": {"name": self.conn.name, "file": str(self.conn.path), "config": self.conn.redacted()},
            "plan": {"name": self.plan.name, "file": str(self.plan.path), "description": self.plan.description},
            "tests": [t.summary() for t in self.tasks],
            "cli": self.cli_args,
            "judge": str(self.judge),
            "model_id": self.model.get("model_id"),
            "context_window": self.model.get("context_window"),
            "model_info": self.model.get("model_raw"),
            "proxy": self.proxy.url if self.proxy else None,
            "host": {"platform": platform.platform(), "python": platform.python_version(), "machine": platform.machine(),
                     "processor": platform.processor()},
        }
        write_json(self.dir / "session.json", info)
        write_summary(self.dir, info, self.runs)

    # ------------------------------------------------------------------ one run
    def _run_one(self, driver, task: Task, name: str) -> dict:
        run_dir = self.dir / name
        ws = run_dir / "workspace"
        ws.mkdir(parents=True)
        log(f"\n[{name}] {task.title}  (timeout {task.timeout_min:g} min)")
        generators.prepare(task)
        self._write_task(run_dir, task, name, ws)
        ctx = RunContext(run_dir=run_dir, workspace=ws, proxy_url=self.proxy.url if self.proxy else None,
                         timeout_s=task.timeout_min * 60, max_turns=task.max_turns, params=self.params, log=log)
        self.recorder.start_run(run_dir)
        started, t0 = datetime.now(), time.perf_counter()
        try:
            res = driver.run(task, ctx)
        except KeyboardInterrupt:
            res = DriverResult(status="interrupted", error="interrupted by user")
            self._finish(task, name, run_dir, res, time.perf_counter() - t0, started)
            raise
        return self._finish(task, name, run_dir, res, time.perf_counter() - t0, started)

    def _write_task(self, run_dir: Path, task: Task, name: str, ws: Path) -> None:
        """prompt.md for people, run.json for judging the run again later."""
        prompt = render(task.prompt, task, {"workspace": str(ws)})
        md = [f"# {task.title}\n"]
        if task.system:
            md.append(f"## System\n\n{render(task.system, task)}\n")
        md.append(f"## Prompt\n\n{prompt}\n")
        md += [f"## Turn {i}\n\n{render(t, task)}\n" for i, t in enumerate(task.turns, 2)]
        (run_dir / "prompt.md").write_text("\n".join(md), encoding="utf-8")
        write_json(run_dir / "run.json", {
            "run": name, "test": task.summary(), "title": task.title, "mode": self.conn.mode, "prompt": prompt,
            "rubric": task.rubric, "expected": task.expected, "checks": task.checks})

    def _finish(self, task: Task, name: str, run_dir: Path, res: DriverResult, wall: float, started: datetime) -> dict:
        """Write logs, run checks and the judge, and collect all metrics of the run."""
        interrupted = res.status == "interrupted"
        ws = run_dir / "workspace"
        records = self.recorder.end_run()
        (run_dir / "chat_log.md").write_text(chatlog.render(records, f"{name} · {task.title}"), encoding="utf-8")
        if res.answer and self.conn.mode == "acp":
            (run_dir / "final_reply.md").write_text(res.answer, encoding="utf-8")
        req = aggregate_requests(records, self.model.get("context_window"))
        if not records and res.agent_usage:  # not proxied: use the agent's own numbers
            req.update({k: v for k, v in res.agent_usage.items() if v is not None})
            req["speed_source"] = ["agent"]
        log(f"    {res.status} in {wall:.1f}s · {req['llm_requests']} LLM requests · "
            f"read {req['read_speed_tps_avg']} t/s · gen {req['gen_speed_tps_avg']} t/s · peak ctx {req['context_tokens_peak']}"
            + (f" · {res.error[:200]}" if res.error else ""))
        checks = run_checks(task.checks, res, run_dir, ws, log) if task.checks and not interrupted else []
        run = {
            "run": name, "test_id": task.id, "title": task.title, "status": res.status, "error": res.error,
            "started": started.strftime(TIME_FORMAT), "wall_time_s": round(wall, 2),
            "exit_code": res.exit_code, "agent_turns": res.agent_turns,
            "tool_calls_by_agent": count_names(res.tool_calls), "tool_errors": res.tool_errors,
            **req, **scan_workspace(ws),
            "checks_passed": sum(c["passed"] for c in checks) if checks else None,
            "checks_total": len(checks) or None,
            "output_tps_wall": round(req["output_tokens_total"] / wall, 2) if wall and req["output_tokens_total"] else None,
            "agent_usage": res.agent_usage or None, **{f"x_{k}": v for k, v in res.extra.items()},
        }
        run["tool_calls_total"] = run["tool_calls_total"] or len(res.tool_calls)
        if self.judge.enabled and not interrupted:
            log("    judging with Claude Code…")
        judge = Judge(enabled=False) if interrupted else self.judge
        record_quality(run, judge.review(run_dir, JudgedRun(
            title=task.title, mode=self.conn.mode, prompt=render(task.prompt, task), rubric=task.rubric,
            expected=task.expected, checks=checks, status=res.status, tools=task.vars.get("judge_tools")), log))
        write_json(run_dir / "metrics.json", run)
        return run


def record_quality(run: dict, quality: dict) -> None:
    """Copy the verdict into the run's metrics."""
    run["quality_score"] = quality.get("score")
    run["quality_pass"] = quality.get("pass")
    run["quality_status"] = quality.get("status")
    if quality.get("score") is not None:
        log(f"    quality {quality['score']}/10 — {str(quality.get('summary', ''))[:150]}")
