"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from config.connection import load_connection
from config.plan import build_tasks, load_plan
from config.values import ConfigError
from core.rejudge import rejudge
from core.session import Session, planned_runs
from quality.judge import Judge
from version import __version__

EPILOG = """examples:
  python src mcp --connection benchmarks/connections/mcp_strata_openai.jsonc --plan benchmarks/plans/mcp_quick.json --label qwen4
  python src acp --connection benchmarks/connections/acp_opencode.jsonc --plan benchmarks/plans/acp_default.json --label qwen4-opencode --judge claude
  python src list --plan benchmarks/plans/acp_default.json
  python src judge results/mcp_2026-12-16_10-00-00_qwen4
"""


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--connection", "-c", required=True, help="connection JSONC file (comments allowed)")
    p.add_argument("--plan", "-p", required=True, help="test plan JSON file")
    p.add_argument("--label", "-l", required=True, help="label used in the session folder name")
    p.add_argument("--only", help="comma-separated test ids or tags to run")
    p.add_argument("--repeat", type=int, help="run every test N times (overrides the plan)")
    p.add_argument("--timeout-min", type=float, help="timeout per test in minutes (overrides the plan)")
    p.add_argument("--judge", choices=["auto", "claude", "none"], default="auto",
                   help="quality validation: claude = Claude Code judge, none = leave for manual review, "
                        "auto = claude when the claude command exists (default)")
    p.add_argument("--judge-cmd", default="claude", help="command for the judge (default: claude)")
    p.add_argument("--judge-model", help="model for the judge, e.g. opus or sonnet")
    p.add_argument("--out", "-o", default="results", help="results root folder (default: results)")
    p.add_argument("--save-raw", action="store_true", help="also save raw HTTP response streams")
    p.add_argument("--dry-run", action="store_true", help="validate files and show what would run")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ai-benchmark", description="Benchmark local LLM setups.",
                                 epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="command", required=True)

    m = sub.add_parser("mcp", help="test the bare model over its HTTP API", epilog=EPILOG,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _common(m)
    m.add_argument("--temperature", type=float, help="sampling temperature")
    m.add_argument("--max-tokens", type=int, help="max output tokens per response")
    m.add_argument("--reasoning-effort", help="reasoning_effort sent to the API (e.g. none, low, high)")
    m.add_argument("--no-stream", action="store_true", help="disable streaming (TTFT and read speed become unavailable)")
    m.add_argument("--param", action="append", default=[], metavar="KEY=JSON",
                   help="extra request parameter, e.g. --param top_p=0.9 (repeatable)")

    a = sub.add_parser("acp", help="test the model driven by an agent (opencode acp, Claude Code, …)", epilog=EPILOG,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _common(a)
    a.add_argument("--max-turns", type=int, help="max agent turns (drivers that support it)")
    a.add_argument("--agent-model", help="model passed to the agent (drivers that support it)")
    a.add_argument("--no-proxy", action="store_true", help="do not meter through the proxy; use the agent's own numbers")

    ls = sub.add_parser("list", help="list the tests of a plan")
    ls.add_argument("--plan", "-p", required=True)

    j = sub.add_parser("judge", help="(re)judge a finished session with Claude Code")
    j.add_argument("session", help="session folder")
    j.add_argument("--only", help="comma-separated test ids or run folder names")
    j.add_argument("--force", action="store_true", help="also re-judge runs that already have a score")
    j.add_argument("--judge-cmd", default="claude")
    j.add_argument("--judge-model")
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    commands = {"list": _list, "judge": _judge, "mcp": _benchmark, "acp": _benchmark}
    try:
        return commands[args.command](args)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def _split(value: str | None) -> list[str] | None:
    return [s.strip() for s in value.split(",")] if value else None


def _list(args: argparse.Namespace) -> int:
    plan = load_plan(args.plan)
    print(f"{plan.name} ({plan.mode}) — {plan.description}")
    for t in build_tasks(plan):
        tags = f", tags {','.join(t.tags)}" if t.tags else ""
        print(f"  {t.id:<24} {t.title}  [timeout {t.timeout_min:g} min, repeat {t.repeat}, checks {len(t.checks)}{tags}]")
    return 0


def _judge(args: argparse.Namespace) -> int:
    return rejudge(Path(args.session), Judge(args.judge_cmd, args.judge_model), _split(args.only), args.force)


def _benchmark(args: argparse.Namespace) -> int:
    conn, plan = load_connection(args.connection), load_plan(args.plan)
    for what, item in (("connection", conn), ("plan", plan)):
        if item.mode != args.command:
            raise ConfigError(f"{item.path.name} is a '{item.mode}' {what}; use it with the '{item.mode}' command")
    if args.command == "acp":
        if args.agent_model:
            conn.agent["model"] = args.agent_model
        if args.no_proxy:
            conn.proxy = False
    tasks = build_tasks(plan, _task_overrides(args), _split(args.only))
    if not tasks:
        raise ConfigError("No tests selected")
    session = Session(conn, plan, tasks, args.label, Path(args.out).resolve(), _make_judge(args), cli_args=vars(args),
                      params=_request_params(args) if args.command == "mcp" else {}, save_raw=args.save_raw)
    if args.dry_run:
        _print_dry_run(session)
        return 0
    return session.run()


def _task_overrides(args: argparse.Namespace) -> dict:
    values = {"repeat": args.repeat, "timeout_min": args.timeout_min, "max_turns": getattr(args, "max_turns", None)}
    return {k: v for k, v in values.items() if v}


def _request_params(args: argparse.Namespace) -> dict:
    params: dict = {}
    if args.temperature is not None:
        params["temperature"] = args.temperature
    if args.max_tokens:
        params["max_tokens"] = args.max_tokens
    if args.reasoning_effort:
        params["reasoning_effort"] = args.reasoning_effort
    if args.no_stream:
        params["stream"] = False
    for item in args.param:
        key, sep, value = item.partition("=")
        if not sep:
            raise ConfigError(f"--param needs KEY=VALUE: {item}")
        try:
            params[key] = json.loads(value)
        except json.JSONDecodeError:
            params[key] = value
    return params


def _make_judge(args: argparse.Namespace) -> Judge:
    judge = Judge(args.judge_cmd, args.judge_model)
    if args.judge == "claude" and not judge.available:
        raise ConfigError(f"--judge claude: '{args.judge_cmd}' not found on PATH")
    judge.enabled = args.judge != "none" and judge.available
    return judge


def _print_dry_run(session: Session) -> None:
    conn = session.conn
    target = (f"{conn.api['format']} {conn.api['base_url']}" if conn.mode == "mcp" else f"driver {conn.agent['driver']}")
    print(f"Connection: {conn.name} ({conn.path})  mode {conn.mode}  {target}")
    print(f"Plan: {session.plan.name}  ({len(session.tasks)} tests)   judge: {'claude' if session.judge.enabled else 'none'}"
          f"   params: {session.params or '-'}")
    print(f"Session folder would be: {session.dir}")
    for name, t in planned_runs(session.tasks):
        print(f"  {name}: {t.title} (timeout {t.timeout_min:g} min, {len(t.checks)} checks)")
