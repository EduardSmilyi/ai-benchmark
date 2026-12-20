"""Running a test plan session."""

from __future__ import annotations

import json
import platform
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import chatlog, generators, judge
from .checks import run_checks
from .config import Connection, ConfigError, TestPlan
from .drivers import DriverResult, RunContext, get_driver
from .metrics import aggregate_requests, scan_workspace
from .proxy import MeteringProxy, Recorder
from .report import write_summary
from .testcase import TestCase, apply_settings, parse_test_file, render


def log(msg: str) -> None:
    print(msg, flush=True)


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-") or "run"


def build_tests(plan: TestPlan, cli_overrides: dict, only: list[str] | None) -> list[TestCase]:
    tests = []
    for e in plan.entries:
        tc = apply_settings(parse_test_file(e.file), plan.defaults, e.overrides, cli_overrides)
        if only and tc.id not in only and not any(t in only for t in tc.tags):
            continue
        if not tc.enabled and not only:
            continue
        tests.append(tc)
    ids = [t.id for t in tests]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise ConfigError(f"Duplicate test ids in plan: {sorted(dup)} (give an 'id' override in the plan)")
    if only:
        missing = [o for o in only if o not in ids and not any(o in t.tags for t in tests)]
        if missing:
            raise ConfigError(f"--only: no test with id/tag {missing}")
    return tests


def http_get_json(url: str, headers: dict | None = None, timeout: float = 10) -> dict | None:
    try:
        req = urllib.request.Request(url, headers=headers or {})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except Exception:  # noqa: BLE001
        return None


def upstream_for(conn: Connection) -> str | None:
    if conn.mode == "mcp":
        u = urlsplit(conn.api["base_url"])
        return f"{u.scheme}://{u.netloc}"
    return conn.agent.get("upstream_base_url")


def model_info(conn: Connection) -> dict:
    headers = {}
    if conn.mode == "mcp":
        url = conn.api["base_url"].rstrip("/") + "/models"
    else:
        base = (conn.agent.get("upstream_base_url") or "").rstrip("/")
        url = (base + ("/models" if base.endswith("/v1") else "/v1/models")) if base else None
    try:
        key = conn.api_key
    except ConfigError:
        key = None
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = http_get_json(url, headers) if url else None
    models = (data or {}).get("data") or []
    want = conn.api.get("model") if conn.mode == "mcp" else conn.agent.get("model")
    chosen = next((m for m in models if m.get("id") == want), models[0] if models else None)
    if not chosen:
        return {}
    ctx = chosen.get("max_context_length") or chosen.get("context_length") or (chosen.get("limit") or {}).get("context")
    return {"model_id": chosen.get("id"), "context_window": ctx, "model_raw": chosen}


class Session:
    def __init__(self, conn: Connection, plan: TestPlan, tests: list[TestCase], label: str, out_dir: Path,
                 judge_mode: str, judge_cmd: str, judge_model: str | None, cli_args: dict, params: dict,
                 save_raw: bool = False):
        self.conn, self.plan, self.tests = conn, plan, tests
        self.label = safe_name(label)
        self.started = datetime.now()
        self.dir = out_dir / f"{self.label}_{conn.mode}_{self.started:%Y-%m-%d_%H-%M-%S}"
        self.judge_mode, self.judge_cmd, self.judge_model = judge_mode, judge_cmd, judge_model
        self.cli_args, self.params = cli_args, params
        self.recorder = Recorder(save_raw=save_raw)
        self.proxy: MeteringProxy | None = None
        self.runs: list[dict] = []
        self.meta: dict = {}

    # ------------------------------------------------------------------
    def health_check(self) -> None:
        if not self.conn.health_url:
            return
        if http_get_json(self.conn.health_url, timeout=15) is None:
            try:
                urllib.request.urlopen(self.conn.health_url, timeout=15).read()
            except Exception as e:  # noqa: BLE001
                raise ConfigError(f"Health check failed for {self.conn.health_url}: {e}. Is the LLM server running?")

    def session_info(self, status: str) -> dict:
        return {
            "label": self.label,
            "mode": self.conn.mode,
            "started": self.started.strftime("%Y-%m-%d %H:%M:%S"),
            "status": status,
            "connection": {"name": self.conn.name, "file": str(self.conn.path), "config": self.conn.redacted()},
            "plan": {"name": self.plan.name, "file": str(self.plan.path), "description": self.plan.description},
            "tests": [t.summary() for t in self.tests],
            "cli": self.cli_args,
            "judge": self.judge_mode if self.judge_mode != "claude" else f"claude ({self.judge_cmd}{' ' + self.judge_model if self.judge_model else ''})",
            "model_id": self.meta.get("model_id"),
            "context_window": self.meta.get("context_window"),
            "model_info": self.meta.get("model_raw"),
            "proxy": self.proxy.url if self.proxy else None,
            "host": {"platform": platform.platform(), "python": sys.version.split()[0], "machine": platform.machine(),
                     "processor": platform.processor()},
        }

    def write_session(self, status: str) -> None:
        info = self.session_info(status)
        (self.dir / "session.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
        write_summary(self.dir, info, self.runs)

    # ------------------------------------------------------------------
    def run(self) -> int:
        self.health_check()
        self.meta = model_info(self.conn)
        if self.conn.context_window:
            self.meta["context_window"] = self.conn.context_window
        self.dir.mkdir(parents=True, exist_ok=False)
        log(f"Session folder: {self.dir}")
        log(f"Model: {self.meta.get('model_id', '?')}  context: {self.meta.get('context_window', '?')}")
        if self.conn.proxy:
            self.proxy = MeteringProxy(upstream_for(self.conn), self.recorder).start()
            log(f"Metering proxy: {self.proxy.url} -> {upstream_for(self.conn)}")
        self.write_session("running")
        driver_cls = get_driver(self.conn.mode, self.conn.agent.get("driver"))
        driver = driver_cls(self.conn)
        status = "completed"
        n = 0
        try:
            for tc in self.tests:
                for rep in range(1, tc.repeat + 1):
                    n += 1
                    name = f"{n:02d}_{safe_name(tc.id)}" + (f"_r{rep}" if tc.repeat > 1 else "")
                    self.runs.append(self.run_one(driver, tc, name))
                    self.write_session("running")
        except KeyboardInterrupt:
            status = "interrupted"
            log("\nInterrupted — partial results are kept.")
        finally:
            if self.proxy:
                self.proxy.stop()
            self.write_session(status)
        log(f"\nSummary: {self.dir / 'summary.md'}")
        return 130 if status == "interrupted" else 0

    def run_one(self, driver, tc: TestCase, name: str) -> dict:
        run_dir = self.dir / name
        ws = run_dir / "workspace"
        ws.mkdir(parents=True)
        log(f"\n[{name}] {tc.title}  (timeout {tc.timeout_min:g} min)")
        generators.prepare(tc)
        prompt = render(tc.prompt, tc, {"workspace": str(ws)})
        prompt_md = [f"# {tc.title}\n"]
        if tc.system:
            prompt_md.append(f"## System\n\n{render(tc.system, tc)}\n")
        prompt_md.append(f"## Prompt\n\n{prompt}\n")
        for i, t in enumerate(tc.turns, 2):
            prompt_md.append(f"## Turn {i}\n\n{render(t, tc)}\n")
        (run_dir / "prompt.md").write_text("\n".join(prompt_md), encoding="utf-8")
        (run_dir / "run.json").write_text(json.dumps({
            "run": name, "test": tc.summary(), "title": tc.title, "mode": self.conn.mode, "prompt": prompt,
            "rubric": tc.rubric, "expected": tc.expected, "checks": tc.checks}, indent=2, ensure_ascii=False), encoding="utf-8")

        ctx = RunContext(run_dir=run_dir, workspace=ws, proxy_url=self.proxy.url if self.proxy else None,
                         timeout_s=tc.timeout_min * 60, max_turns=tc.max_turns, params=self.params, log=log)
        self.recorder.start_run(run_dir)
        t0 = time.perf_counter()
        started = datetime.now()
        try:
            res: DriverResult = driver.run(tc, ctx)
        except KeyboardInterrupt:
            res = DriverResult(status="interrupted", error="interrupted by user")
            self._finish(tc, name, run_dir, ws, res, time.perf_counter() - t0, started, judge_it=False)
            raise
        return self._finish(tc, name, run_dir, ws, res, time.perf_counter() - t0, started)

    def _finish(self, tc: TestCase, name: str, run_dir: Path, ws: Path, res: DriverResult, wall: float,
                started: datetime, judge_it: bool = True) -> dict:
        records = self.recorder.end_run()
        (run_dir / "chat_log.md").write_text(chatlog.render(records, f"{name} · {tc.title}"), encoding="utf-8")
        if res.answer and self.conn.mode == "acp":
            (run_dir / "final_reply.md").write_text(res.answer, encoding="utf-8")
        req = aggregate_requests(records, self.meta.get("context_window"))
        if not records and res.agent_usage:
            req.update({k: v for k, v in res.agent_usage.items() if v is not None})
            req["speed_source"] = ["agent"]
        log(f"    {res.status} in {wall:.1f}s · {req['llm_requests']} LLM requests · "
            f"read {req['read_speed_tps_avg']} t/s · gen {req['gen_speed_tps_avg']} t/s · peak ctx {req['context_tokens_peak']}"
            + (f" · {res.error[:200]}" if res.error else ""))
        checks = run_checks(tc.checks, res, run_dir, ws, log) if tc.checks and res.status != "interrupted" else []
        ws_stats = scan_workspace(ws)
        run = {
            "run": name, "test_id": tc.id, "title": tc.title, "status": res.status, "error": res.error,
            "started": started.strftime("%Y-%m-%d %H:%M:%S"), "wall_time_s": round(wall, 2),
            "exit_code": res.exit_code, "agent_turns": res.agent_turns,
            "tool_calls_by_agent": _count_names(res.tool_calls), "tool_errors": res.tool_errors,
            **req, **ws_stats,
            "checks_passed": sum(1 for c in checks if c["passed"]) if checks else None,
            "checks_total": len(checks) if checks else None,
            "output_tps_wall": round(req["output_tokens_total"] / wall, 2) if wall and req.get("output_tokens_total") else None,
            "agent_usage": res.agent_usage or None, **{f"x_{k}": v for k, v in res.extra.items()},
        }
        if not run["tool_calls_total"] and res.tool_calls:
            run["tool_calls_total"] = len(res.tool_calls)
        if judge_it and self.judge_mode == "claude":
            log("    judging with Claude Code…")
            q = judge.judge_run(run_dir, {"title": tc.title, "mode": self.conn.mode, "prompt": render(tc.prompt, tc),
                                          "rubric": tc.rubric, "expected": tc.expected, "checks": checks,
                                          "status": res.status, "judge_tools": tc.vars.get("judge_tools")},
                              cmd=self.judge_cmd, model=self.judge_model, log=log)
        else:
            q = judge.write_manual(run_dir, tc.title, tc.rubric)
        run["quality_score"] = q.get("score")
        run["quality_pass"] = q.get("pass")
        run["quality_status"] = q.get("status")
        if q.get("score") is not None:
            log(f"    quality {q['score']}/10 — {str(q.get('summary', ''))[:150]}")
        (run_dir / "metrics.json").write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
        return run


def _count_names(calls: list[dict]) -> dict:
    out: dict[str, int] = {}
    for c in calls:
        out[c.get("name") or "?"] = out.get(c.get("name") or "?", 0) + 1
    return out


def rejudge(session_dir: Path, judge_cmd: str, judge_model: str | None, only: list[str] | None, force: bool) -> int:
    summary_file = session_dir / "summary.json"
    if not summary_file.is_file():
        raise ConfigError(f"{session_dir} is not a session folder (no summary.json)")
    data = json.loads(summary_file.read_text(encoding="utf-8"))
    runs = data["runs"]
    for run in runs:
        rd = session_dir / run["run"]
        if only and run["test_id"] not in only and run["run"] not in only:
            continue
        if run.get("quality_score") is not None and not force:
            continue
        meta = json.loads((rd / "run.json").read_text(encoding="utf-8"))
        checks = json.loads((rd / "checks.json").read_text(encoding="utf-8")) if (rd / "checks.json").exists() else []
        log(f"[{run['run']}] judging…")
        q = judge.judge_run(rd, {"title": meta["title"], "mode": meta["mode"], "prompt": meta["prompt"],
                                 "rubric": meta.get("rubric"), "expected": meta.get("expected"), "checks": checks,
                                 "status": run.get("status"),
                                 "judge_tools": (meta.get("test") or {}).get("vars", {}).get("judge_tools")},
                        cmd=judge_cmd, model=judge_model, log=log)
        run["quality_score"], run["quality_pass"], run["quality_status"] = q.get("score"), q.get("pass"), q.get("status")
        log(f"    quality {q.get('score')}/10")
        (rd / "metrics.json").write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
    write_summary(session_dir, data["session"], runs)
    log(f"Summary updated: {session_dir / 'summary.md'}")
    return 0
